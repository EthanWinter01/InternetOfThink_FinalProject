"""Can the cover research return PER-FIELD confidence and provenance?

The free-text probe showed Claude narrating its own uncertainty unprompted
("that date is my reading of the cover, and the Hijri date is partly hard to
read at this angle"). Useful to a reader, useless to a UI -- you can't colour
a badge from a sentence. This asks for the same thing as structured data.

Two questions it answers:
  1. On a PARTIALLY readable cover, does it fill in what it knows and leave
     the rest null, or does it refuse everything / invent the gaps?
  2. Does each field carry a usable confidence and a source, so the
     registration screen can show the librarian what to double-check?

Run:  python code/eval/probe_structured_research.py [photo.jpg]
Needs ANTHROPIC_API_KEY in code/raspberry/.env. Roughly $0.13 per run.
"""
from __future__ import annotations
import base64
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PICS = ROOT / "resource" / "pic" / "Islamic book in CU library"
# 114727 read at 0.55 last time: "the large title is stylized, ornate
# gold-on-navy calligraphy with ambiguous letterforms... the smaller author
# line is more legible and supports this reading" -- a genuinely partial read.
COVER = PICS / (sys.argv[1] if len(sys.argv) > 1 else "20260917_114727.jpg")

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / "code" / "raspberry" / ".env")
except ImportError:
    pass

if not os.environ.get("ANTHROPIC_API_KEY"):
    sys.exit("No ANTHROPIC_API_KEY — put it in code/raspberry/.env")

import anthropic  # noqa: E402
import cv2  # noqa: E402

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")

# Every field is the same shape, so the UI can render them uniformly and
# nothing is special-cased. `value` is nullable on purpose: a partially
# readable cover should yield a partial record, not an all-or-nothing answer.
FIELD = {
    "type": ["object", "null"],
    "properties": {
        "value": {"type": ["string", "null"], "description": "The value, or null if unknown."},
        "confidence": {"type": "number", "description": "0.0-1.0 for THIS field alone."},
        "source": {
            "type": "string",
            "enum": ["cover", "web", "cover+web", "unknown"],
            "description": "cover = read off the book. web = found by search. "
                           "cover+web = read off the cover AND corroborated online.",
        },
        "evidence_url": {"type": ["string", "null"], "description": "Page backing this, if any."},
        "note": {"type": ["string", "null"], "description": "Why uncertain, if it is."},
    },
    "required": ["value", "confidence", "source"],
}

TOOL = {
    "name": "record_book",
    "description": "Record what was established about this book, field by field.",
    "input_schema": {
        "type": "object",
        "properties": {
            "title": FIELD, "author": FIELD, "publisher": FIELD, "volume": FIELD,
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

SYSTEM = (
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


def encode(path: Path) -> str:
    img = cv2.imread(str(path))
    if img is None:
        sys.exit(f"could not read {path}")
    h, w = img.shape[:2]
    scale = 1400 / max(h, w)
    if scale < 1:
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return base64.b64encode(buf.tobytes()).decode("ascii")


def bar(c: float) -> str:
    return "#" * round(c * 10) + "." * (10 - round(c * 10))


def main() -> int:
    client = anthropic.Anthropic(timeout=240.0, max_retries=1)
    print(f"cover: {COVER.name}\n")

    response = client.messages.create(
        model=MODEL, max_tokens=4096, system=SYSTEM,
        tools=[
            {"type": "web_search_20260209", "name": "web_search", "max_uses": 10},
            TOOL,
        ],
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": encode(COVER)}},
            {"type": "text", "text":
                "Research this book cover, then call record_book with what you "
                "established. Search the web to corroborate wherever you can."},
        ]}],
    )

    searches = [b.input.get("query") for b in response.content
                if b.type == "server_tool_use" and b.name == "web_search"]
    record = next((dict(b.input) for b in response.content
                   if b.type == "tool_use" and b.name == "record_book"), None)

    print(f"web searches: {len(searches)}")
    for q in searches:
        print(f"   - {str(q)[:95]}")

    if not record:
        print("\nNo structured record returned.")
        for b in response.content:
            if b.type == "text":
                print(b.text[:600])
        return 1

    print("\n" + "=" * 66)
    print("STRUCTURED RECORD")
    print("=" * 66)
    print(f"readable            : {record.get('readable')}")
    print(f"overall_confidence  : {record.get('overall_confidence')}")
    print(f"\nsummary: {record.get('summary_for_librarian')}\n")

    filled = 0
    for name in ("title", "author", "publisher", "volume"):
        f = record.get(name)
        if not isinstance(f, dict):
            print(f"{name:<10} (omitted)")
            continue
        val, conf = f.get("value"), f.get("confidence") or 0.0
        if val:
            filled += 1
        print(f"{name:<10} {bar(conf)} {conf:.2f}  [{f.get('source')}]")
        print(f"           value: {val if val else '— unknown —'}")
        if f.get("evidence_url"):
            print(f"           source: {f['evidence_url'][:88]}")
        if f.get("note"):
            print(f"           note  : {f['note'][:160]}")
        print()

    print("=" * 66)
    print(f"fields filled: {filled}/4 — "
          + ("PARTIAL record (fills what it knows, nulls the rest)"
             if 0 < filled < 4 else
             "complete record" if filled == 4 else "nothing established"))
    u = response.usage
    print(f"tokens: in={u.input_tokens} out={u.output_tokens}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
