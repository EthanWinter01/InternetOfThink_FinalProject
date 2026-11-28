"""Req. 7.2 — the AI-service step. Uses Claude's vision input + tool use
so the model returns structured JSON directly instead of free text we'd
have to parse ourselves.
"""
from __future__ import annotations
import base64
import time
import cv2
import numpy as np
import anthropic

import config
from vision.catalog import catalog_prompt_block

_client: anthropic.Anthropic | None = None

_TOOL = {
    "name": "record_book_reading",
    "description": "Record what was read from the book's tag or cover.",
    "input_schema": {
        "type": "object",
        "properties": {
            "book_id": {
                "type": ["string", "null"],
                "description": "The printed book-id code read from the white tag sticker, exactly as printed. Null if no tag is visible.",
            },
            "title": {
                "type": ["string", "null"],
                "description": (
                    "The book title read from the cover. Null if a tag was read "
                    "instead. If a candidate list of known titles was given and "
                    "one genuinely matches this cover, return that exact string "
                    "— but never force a match that isn't really there just "
                    "because a list was offered."
                ),
            },
            "confidence": {
                "type": "number",
                "description": "0.0-1.0 confidence that the reading above is correct and complete.",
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
        "required": ["confidence"],
    },
}


_SYSTEM_PROMPT = (
    "You read printed tags and book covers for a university library's "
    "self-service book check-in kiosk. You must always respond by calling "
    "record_book_reading — never reply with plain text, even to say you "
    "can't read something; a low confidence with a reason is how you say that. "
    "Be literal: report exactly the characters printed, never guess at a "
    "plausible real title or code when the text is actually unclear — a "
    "null/low-confidence answer is correct and useful here, a confident "
    "wrong guess is not. Many covers are classical Islamic texts (Qur'an, "
    "Hadith collections, tafsir, fiqh) in Arabic, often gold calligraphic "
    "lettering on dark leather, sometimes stylized enough that even a "
    "fluent reader would hesitate — that's expected, not a sign you're "
    "doing something wrong. Whenever your confidence is below about 0.6, "
    "always fill in reason_if_unclear with the SPECIFIC, concrete reason "
    "(e.g. out of focus, glare, ornate/ambiguous script, apparent rotation, "
    "low light, partial obstruction) — this is used to diagnose and tune "
    "the camera and image pipeline, so a vague reason is not useful."
)


def _get_client() -> anthropic.Anthropic:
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


def read_book_label(image_bgr: np.ndarray, tagged: bool) -> dict:
    """Sends the (already OpenCV-cropped) region to Claude and returns
    {"book_id", "title", "confidence", "latency_s"}."""
    ok, buf = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise RuntimeError("failed to JPEG-encode the crop for OCR")
    b64 = base64.b64encode(buf.tobytes()).decode("ascii")

    kind = "a small printed book-id code on a white sticker taped to the book" if tagged \
        else "a book cover — there is no tag sticker visible, so read the title instead"
    candidates = "" if tagged else catalog_prompt_block()
    prompt = (
        f"This image shows {kind}. Call record_book_reading with what you read. "
        "Be literal — report exactly the characters printed, don't guess at a real "
        "book title if the text is unclear."
        f"{candidates}"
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
            result.setdefault("book_id", None)
            result.setdefault("title", None)
            result.setdefault("reason_if_unclear", None)
            result["latency_s"] = latency_s
            return result

    # Model didn't call the tool — treat as a failed read rather than crash.
    return {
        "book_id": None, "title": None, "confidence": 0.0,
        "reason_if_unclear": "model did not return a structured reading",
        "latency_s": latency_s,
    }
