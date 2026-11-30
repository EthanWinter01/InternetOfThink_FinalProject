"""Capture-time vision, deliberately split into paths that cost very
different amounts:

  scan_frame()        QR only. Milliseconds, free. Runs on EVERY trigger.
  read_cover_title()  Claude OCR (req. 7.2). ~3s, ~$0.01 — so it only runs
                      when a copy is new, or in the background to verify
                      one we already know.  ["poor"/basic mode]
  research_cover()    Claude OCR + web corroboration, per-field confidence
                      and source URLs. ~31s, ~$0.19 — registration only,
                      and only when the operator asked for it. ["rich" mode]

Keeping them separate is what makes the kiosk feel instant for books it has
seen before: the patron waits on a QR decode, never on an API round trip.
Which of the two Claude paths a registration uses is an operator setting
read from the database at scan time, not a constant here — see
db.supabase_rest.get_research_mode().
"""
from __future__ import annotations
import time
import numpy as np

import config
from vision.qr_reader import read_qr
from vision.claude_ocr import read_cover_title as _claude_read_title
from vision.cover_research import research_cover as _claude_research
from vision.preprocess import correct_camera_rotation, preprocess_for_ocr


def _maybe_rotate(frame_bgr: np.ndarray) -> np.ndarray:
    if config.CAMERA_ROTATION_DEGREES:
        return correct_camera_rotation(frame_bgr, config.CAMERA_ROTATION_DEGREES)
    return frame_bgr


def scan_frame(frame_bgr: np.ndarray) -> dict:
    """The fast path, run on every camera trigger. No network, no cost."""
    t0 = time.monotonic()
    qr = read_qr(_maybe_rotate(frame_bgr))
    elapsed_s = time.monotonic() - t0
    return {
        "bookid": qr["bookid"],
        "qr_reason": qr["reason"],
        # Which decode attempt succeeded ("raw", "clahe", "crop", ...) — 9.2 data
        # on how often the retry passes are what saved a scan.
        "qr_variant": qr.get("variant"),
        "scan_latency_s": elapsed_s,
        "fps": (1.0 / elapsed_s) if elapsed_s > 0 else None,
        "ts": time.time(),
    }


def read_cover_title(frame_bgr: np.ndarray) -> dict:
    """Claude's read of the cover. Fills in a new copy's title, and verifies
    a known one. Never used to identify a book — that is the QR's job."""
    prepared = preprocess_for_ocr(
        _maybe_rotate(frame_bgr),
        max_long_edge=config.OCR_MAX_LONG_EDGE,
        max_visual_tokens=config.OCR_MAX_VISUAL_TOKENS,
        sharpen_too=config.OCR_SHARPEN,
    )
    ocr = _claude_read_title(prepared)
    return {
        "title": ocr.get("title"),
        "title_th": ocr.get("title_th"),
        "title_en": ocr.get("title_en"),
        "meaning_th": ocr.get("meaning_th"),
        "meaning_en": ocr.get("meaning_en"),
        "confidence": ocr.get("confidence") or 0.0,
        "reason_if_unclear": ocr.get("reason_if_unclear"),
        "ocr_latency_s": ocr.get("latency_s"),
    }


def research_cover(frame_bgr: np.ndarray) -> dict:
    """The researched record: title/author/publisher, each with its own
    confidence and a source URL. Registration only — see cover_research.

    Note the missing preprocess_for_ocr(). The 20-cover comparison that
    justified this path fed Claude plain resized photos, so adding CLAHE and
    an unsharp mask here would make the live pipeline differ from the one
    the +0.12 number was measured on. Rig-mount rotation still applies: it's
    a fixed property of the camera, not an enhancement.
    """
    return _claude_research(_maybe_rotate(frame_bgr))
