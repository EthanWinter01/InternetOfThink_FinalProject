"""Req. 7.2 — the AI-service step. Uses Claude's vision input + tool use so
the model returns structured JSON directly instead of free text we'd have to
parse ourselves.

Reads the TITLE only. It used to also read a printed book-id off a sticker
and that value was used as the database key; identity is now the QR code's
job, so everything here exists to (a) fill in a new copy's title and (b)
flag a card sitting on the wrong book. A wrong answer is no longer able to
corrupt a loan, which is also why a confident-but-wrong read stopped being
the dangerous failure it was.
"""
from __future__ import annotations
import base64
import time
import cv2
import numpy as np
import anthropic

import config
from vision.catalog import catalog_prompt_block

_client: "anthropic.Anthropic | None" = None

_TOOL = {
    "name": "record_book_reading",
    "description": "Record the title read from the book's cover.",
    "input_schema": {
        "type": "object",
        "properties": {
            "title": {
                "type": ["string", "null"],
                "description": (
                    "The book title read from the cover, exactly as printed. "
                    "Null if it cannot be read. If a candidate list of known "
                    "titles was given and one genuinely matches this cover, "
                    "return that exact string — but never force a match that "
                    "isn't really there just because a list was offered."
                ),
            },
            "title_th": {
                "type": ["string", "null"],
                "description": (
                    "How the title above is READ ALOUD, written in Thai script "
                    "(ถอดเสียงเป็นอักษรไทย), so a Thai reader can pronounce it. "
                    "Example: بداية المجتهد -> บิดายะตุลมุจญ์ตะฮิด. This is a "
                    "reading, not a translation. Null if the title is null."
                ),
            },
            "title_en": {
                "type": ["string", "null"],
                "description": (
                    "How the title above is READ ALOUD, written in plain English "
                    "letters with no diacritics (romanization), so an English "
                    "reader can pronounce it. Example: بداية المجتهد -> Bidayat "
                    "al-Mujtahid. This is a reading, not a translation. If the "
                    "title is already in English, repeat it. Null if the title "
                    "is null."
                ),
            },
            "meaning_th": {
                "type": ["string", "null"],
                "description": (
                    "A short TRANSLATION of the title into Thai (คำแปลภาษาไทย): "
                    "what the title means. Example: بداية المجتهد ونهاية المقتصد "
                    "-> จุดเริ่มต้นของผู้ใช้ความพยายามและจุดสิ้นสุดของผู้ประหยัด. "
                    "Null if the title is null."
                ),
            },
            "meaning_en": {
                "type": ["string", "null"],
                "description": (
                    "A short TRANSLATION of the title into English: what the "
                    "title means. Example: بداية المجتهد ونهاية المقتصد -> The "
                    "Beginning for the Diligent Jurist and the End for the "
                    "Moderate. If the title is already English, repeat it. "
                    "Null if the title is null."
                ),
            },
            "confidence": {
                "type": "number",
                "description": "0.0-1.0 confidence that the title above is correct and complete.",
            },
            "reason_if_unclear": {
                "type": ["string", "null"],
                "description": (
                    "If confidence is below ~0.6, a short concrete reason why "
                    "(e.g. 'out of focus / motion blur', 'glare on the gold "
                    "lettering', 'ornate calligraphic script, letterforms "
                    "ambiguous', 'photo appears rotated/sideways', 'low light', "
                    "'text partially obscured'). Null when confidence is high — "
                    "don't invent a reason for a clean, legible read."
                ),
            },
        },
        # All four reading/translation fields are REQUIRED (each may still be null when the
        # title can't be read). Optional, the model sometimes left meaning_th out, so the
        # kiosk's Thai card had a reading but no translation while the English one had both.
        "required": ["title", "title_th", "title_en", "meaning_th", "meaning_en", "confidence"],
    },
}


_SYSTEM_PROMPT = (
    "You read book covers for a university library's self-service check-in "
    "kiosk. You must always respond by calling record_book_reading — never "
    "reply with plain text, even to say you can't read something; a low "
    "confidence with a reason is how you say that. "
    "Be literal: report exactly the characters printed, never guess at a "
    "plausible real title when the text is actually unclear — a null/low-"
    "confidence answer is correct and useful here, a confident wrong guess "
    "is not. Many covers are classical Islamic texts (Qur'an, Hadith "
    "collections, tafsir, fiqh) in Arabic, often gold calligraphic lettering "
    "on dark leather, sometimes stylized enough that even a fluent reader "
    "would hesitate — that's expected, not a sign you're doing something "
    "wrong. Whenever your confidence is below about 0.6, always fill in "
    "reason_if_unclear with the SPECIFIC, concrete reason (e.g. out of "
    "focus, glare, ornate/ambiguous script, apparent rotation, low light, "
    "partial obstruction) — this is used to diagnose and tune the camera "
    "and image pipeline, so a vague reason is not useful."
)


def _get_client() -> "anthropic.Anthropic":
    global _client
    if _client is None:
        if not config.ANTHROPIC_API_KEY:
            raise RuntimeError("ANTHROPIC_API_KEY is not set — check raspberry/.env")
        # SDK defaults are a 600s timeout and 2 retries — fine for a batch
        # job, bad for a kiosk where a hung call would block a scan (and,
        # combined with the scan lock in gateway_app.py, every scan after
        # it) for up to ~20 minutes.
        _client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, timeout=20.0, max_retries=1)
    return _client


def read_cover_title(image_bgr: np.ndarray) -> dict:
    """Sends the (already preprocessed) cover image to Claude and returns
    {"title", "confidence", "reason_if_unclear", "latency_s"}."""
    ok, buf = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise RuntimeError("failed to JPEG-encode the frame for OCR")
    b64 = base64.b64encode(buf.tobytes()).decode("ascii")

    prompt = (
        "This image shows a book cover. Call record_book_reading with the "
        "title you read. Be literal — report exactly the characters printed, "
        "don't guess at a real book title if the text is unclear. "
        "Also give title_th and title_en: how that same title is read aloud, "
        "in Thai script and in English letters (readings, not translations). "
        "And give meaning_th and meaning_en: a short translation of what the "
        "title means. All four describe the title you transcribed — never a "
        "guess at a different title."
        f"{catalog_prompt_block()}"
    )

    client = _get_client()
    t0 = time.monotonic()
    response = client.messages.create(
        model=config.ANTHROPIC_MODEL,
        # Sonnet uses extended thinking by default, which consumes tokens
        # from this same budget before the tool_use block — 256 was tuned
        # for Haiku and silently truncated before the tool call on Sonnet
        # (confirmed live: a real response used 444 thinking tokens alone).
        max_tokens=1024,
        system=_SYSTEM_PROMPT,
        tools=[_TOOL],
        # No tool_choice override: forcing {"type": "tool"/"any"} returns a
        # 400 on this model family ("not supported for this model") — this
        # was confirmed live when switching from Haiku to Sonnet, not just
        # read from docs. Default "auto" with a single tool offered and an
        # explicit system-prompt instruction to call it is reliable enough
        # in practice, and the loop below already handles the rare case
        # where the model responds without calling the tool at all.
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/jpeg", "data": b64},
                    },
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    )
    latency_s = time.monotonic() - t0

    for block in response.content:
        if block.type == "tool_use" and block.name == "record_book_reading":
            result = dict(block.input)
            result.setdefault("title", None)
            result.setdefault("title_th", None)
            result.setdefault("title_en", None)
            result.setdefault("meaning_th", None)
            result.setdefault("meaning_en", None)
            result.setdefault("reason_if_unclear", None)
            result["latency_s"] = latency_s
            return result

    # Model didn't call the tool — treat as a failed read rather than crash.
    return {
        "title": None, "confidence": 0.0,
        "reason_if_unclear": "model did not return a structured reading",
        "latency_s": latency_s,
    }
