"""Optional known-collection catalog (the library's own cataloging
spreadsheet), turning cover OCR from open transcription into closed-set
matching when available. Falls back to pure open transcription if
config.CATALOG_PATH doesn't exist yet — nothing else breaks.
"""
from __future__ import annotations
import logging
import re
from pathlib import Path

import config

log = logging.getLogger("catalog")

_entries: list[dict] | None = None
_warned = False

# A trailing Thai-language parenthetical is the cataloger's own confidence/
# scope note (e.g. "(อ่านชื่อเรื่องได้ระดับความมั่นใจปานกลาง)" = "read with
# medium confidence"), not part of the title — strip it rather than offer
# it to the model as literal title text.
_TRAILING_THAI_NOTE = re.compile(r"\s*\([^()]*[฀-๿][^()]*\)\s*$")


def _clean_title(raw) -> str | None:
    if not raw:
        return None
    cleaned = _TRAILING_THAI_NOTE.sub("", str(raw).strip()).strip()
    # Rows where the cataloger couldn't read the cover at all have the
    # whole "title" replaced by a Thai note (fully stripped above) or by
    # an em-dash placeholder — neither is a usable match candidate.
    if not cleaned or cleaned in ("—", "-"):
        return None
    return cleaned


def load_catalog() -> list[dict]:
    """Each entry: {"id": <photo-number-as-cataloged>, "title": <Arabic
    title>, "title_translit": <Thai transliteration or None>}."""
    global _entries, _warned
    if _entries is not None:
        return _entries

    path = Path(config.CATALOG_PATH)
    if not path.exists():
        if not _warned:
            log.info("No catalog at %s — cover OCR uses open transcription.", path)
            _warned = True
        _entries = []
        return _entries

    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb[wb.sheetnames[0]]
    entries = []
    for row in ws.iter_rows(min_row=4, max_row=ws.max_row, values_only=True):
        if len(row) < 3:
            continue
        seq, title_raw, translit_raw = row[0], row[1], row[2]
        title = _clean_title(title_raw)
        if not seq or not title:
            continue
        translit = str(translit_raw).strip() if translit_raw and str(translit_raw).strip() not in ("—", "-") else None
        entries.append({"id": str(seq).strip(), "title": title, "title_translit": translit})

    _entries = entries
    log.info("Loaded %d catalog entries from %s", len(_entries), path)
    return _entries


def catalog_prompt_block(max_entries: int = 500) -> str:
    """A compact numbered list for the OCR prompt. Caps at max_entries so
    a very large collection doesn't blow out the prompt — fine for a
    special collection this size; a much bigger one would need real
    retrieval (embeddings) instead of inlining the whole list."""
    entries = load_catalog()
    if not entries:
        return ""
    lines = [f"{i + 1}. {e['title']}" for i, e in enumerate(entries[:max_entries])]
    return (
        "\n\nThis photo is very likely one of these known titles already "
        "in the collection (it could also be a new acquisition not on "
        "this list — don't force a match that isn't really there):\n"
        + "\n".join(lines)
    )


def find_by_title(title: str | None) -> dict | None:
    """Exact (whitespace-normalized) match, used to recover the
    collection's own id instead of inventing a slug for a book that's
    already cataloged under a stable number."""
    if not title:
        return None
    norm = " ".join(title.split())
    for entry in load_catalog():
        if " ".join(entry["title"].split()) == norm:
            return entry
    return None
