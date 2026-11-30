"""Rich mode: the researched cover record (req. 7.2, extended).

`claude_ocr.read_cover_title()` answers one question — what does the cover
say. This answers the question a librarian registering a copy actually has:
what IS this book, and how do I check that you're right.

Same photo, two extra things: Claude searches the web to corroborate what it
read, and every field comes back with its own confidence, its own provenance
(cover / web / both) and a URL the librarian can open. The librarian here
does not read Arabic, so a sourced record is worth more than a confident one.

Measured against the plain read over 20 random covers (code/eval/
batch_research.py, results in research_results.json):

  title confidence   +0.12 mean, 11/17 higher, 0/17 lower
  author             20/20      publisher 18/20
  at least one URL   20/20
  recovered          3/20 covers the plain read gave up on entirely

Cost is the catch: ~$0.19 and ~31s per call against ~$0.01 and ~3s. So this
runs ONLY on registration of a new copy, never on an ordinary borrow or
return, and only when the operator has switched the kiosk to rich mode.

`volume` is deliberately not a field: this collection keeps the volume inside
the title string (الأم (الجزء الأول)), and copy_label already distinguishes
two physical copies of the same title.
"""
from __future__ import annotations
import base64
import logging
import time
import cv2
import numpy as np
import anthropic

import config

log = logging.getLogger("cover_research")

_client: "anthropic.Anthropic | None" = None

# Every field is the same shape so the registration screen can render them
# through one component. `value` is nullable on purpose: a half-readable
# cover should yield a half-filled record, not an all-or-nothing answer.
_FIELD = {
    "type": ["object", "null"],
    "properties": {
        "value": {"type": ["string", "null"], "description": "The value, or null if not established."},
        "confidence": {"type": "number", "description": "0.0-1.0 for THIS field alone."},
        "source": {
            "type": "string",
            "enum": ["cover", "web", "cover+web", "unknown"],
            "description": "cover = read off the book. web = found by search. "
                           "cover+web = read off the cover AND corroborated online.",
        },
        "evidence_url": {"type": ["string", "null"], "description": "Page backing this, if any."},
        "note": {"type": ["string", "null"], "description": "Why uncertain, or what to check."},
    },
    "required": ["value", "confidence", "source"],
}

_TOOL = {
    "name": "record_book",
    "description": "Record what was established about this book, field by field.",
    "input_schema": {
        "type": "object",
        "properties": {
            "title": _FIELD,
            "author": _FIELD,
            "publisher": _FIELD,
            "overall_confidence": {"type": "number"},
            "readable": {
                "type": "boolean",
                "description": "False if the cover could not be read well enough to act on.",
            },
            "summary_for_librarian": {
                "type": "string",
                "description": "One or two sentences a non-Arabic-reader can act on.",
            },
        },
        "required": ["title", "author", "publisher", "overall_confidence",
                     "readable", "summary_for_librarian"],
    },
}

# Kept verbatim from the batch that produced the numbers above. The "make it
# checkable, not certain" framing is what keeps publisher honest (0.00-0.35
# with a note) on covers whose bottom third is unreadable, instead of being
# dragged up by a confident title.
_SYSTEM_PROMPT = (
    "You research library books from a photo of the cover, for a registration "
    "screen a librarian confirms. The librarian does not read Arabic, so your "
    "job is to make the record checkable, not to sound certain.\n"
    "Fill in every field you can and leave the rest null — a partial record is "
    "useful, a guessed one is not. Score each field on its own: a clearly "
    "printed publisher logo can be high confidence on a cover whose title you "
    "can barely read. Mark source as 'cover' for what you read off the book, "
    "'web' for what search told you, 'cover+web' when search corroborated your "
    "reading. Attach evidence_url wherever a page backs the field."
)

_EMPTY_FIELD = {"value": None, "confidence": 0.0, "source": "unknown",
                "evidence_url": None, "note": None}


def _get_client() -> "anthropic.Anthropic":
    global _client
    if _client is None:
        if not config.ANTHROPIC_API_KEY:
            raise RuntimeError("ANTHROPIC_API_KEY is not set — check raspberry/.env")
        # Measured 31s median / 45s max over 20 covers, so the 20s used for
        # the plain read would time out most calls. 90s leaves headroom for
        # a slow search round without hanging the registration screen
        # indefinitely; retries are off because a retry doubles both the
        # wait and the bill.
        _client = anthropic.Anthropic(
            api_key=config.ANTHROPIC_API_KEY, timeout=90.0, max_retries=0)
    return _client


def _encode(image_bgr: np.ndarray) -> str:
    """JPEG at the longest edge the batch was validated on. Full sensor
    resolution costs image tokens that bought no accuracy."""
    h, w = image_bgr.shape[:2]
    scale = 1400 / max(h, w)
    if scale < 1:
        image_bgr = cv2.resize(image_bgr, (int(w * scale), int(h * scale)),
                               interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise RuntimeError("failed to JPEG-encode the frame for research")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _field(record: dict, name: str) -> dict:
    """Normalise one field so the web page never has to null-check."""
    raw = record.get(name)
    if not isinstance(raw, dict):
        return dict(_EMPTY_FIELD)
    return {
        "value": raw.get("value") or None,
        "confidence": float(raw.get("confidence") or 0.0),
        "source": raw.get("source") or "unknown",
        "evidence_url": raw.get("evidence_url") or None,
        "note": raw.get("note") or None,
    }


def research_cover(image_bgr: np.ndarray) -> dict:
    """Read the cover, corroborate it online, and return a sourced record.

    Shape is stable whatever happens — a timeout, a refusal and a clean read
    all return the same keys, with `readable` and the per-field confidences
    carrying the bad news. Callers never have to branch on failure.
    """
    t0 = time.monotonic()
    blank = {
        "title": dict(_EMPTY_FIELD), "author": dict(_EMPTY_FIELD),
        "publisher": dict(_EMPTY_FIELD), "overall_confidence": 0.0,
        "readable": False, "summary_for_librarian": "", "searches": 0,
        "research_latency_s": 0.0, "model": config.ANTHROPIC_MODEL,
    }

    try:
        b64 = _encode(image_bgr)
        response = _get_client().messages.create(
            model=config.ANTHROPIC_MODEL,
            max_tokens=4096,
            system=_SYSTEM_PROMPT,
            # max_uses=8 was the figure the batch ran at; it used 5-8 on the
            # hard covers. An earlier run capped at 4 starved the search and
            # I drew the wrong conclusion from it, so this is a measured
            # floor rather than a guess.
            tools=[
                {"type": "web_search_20260209", "name": "web_search", "max_uses": 8},
                _TOOL,
            ],
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {
                    "type": "base64", "media_type": "image/jpeg", "data": b64}},
                {"type": "text", "text":
                    "Research this book cover, then call record_book with what "
                    "you established. Search the web to corroborate wherever "
                    "you can."},
            ]}],
        )
    except Exception as exc:                       # network, timeout, 4xx, 5xx
        log.warning("cover research failed: %s", exc)
        blank["summary_for_librarian"] = f"Research unavailable ({type(exc).__name__}). Enter the title by hand."
        blank["research_latency_s"] = round(time.monotonic() - t0, 2)
        return blank

    latency_s = round(time.monotonic() - t0, 2)
    record = next((dict(b.input) for b in response.content
                   if b.type == "tool_use" and b.name == "record_book"), None)
    searches = sum(1 for b in response.content
                   if b.type == "server_tool_use" and b.name == "web_search")

    if record is None:
        log.warning("research returned no structured record")
        blank.update(searches=searches, research_latency_s=latency_s,
                     summary_for_librarian="No structured record returned. Enter the title by hand.")
        return blank

    usage = response.usage
    return {
        "title": _field(record, "title"),
        "author": _field(record, "author"),
        "publisher": _field(record, "publisher"),
        "overall_confidence": float(record.get("overall_confidence") or 0.0),
        "readable": bool(record.get("readable", False)),
        "summary_for_librarian": record.get("summary_for_librarian") or "",
        "searches": searches,
        "research_latency_s": latency_s,
        "model": config.ANTHROPIC_MODEL,
        "input_tokens": getattr(usage, "input_tokens", None),
        "output_tokens": getattr(usage, "output_tokens", None),
    }
