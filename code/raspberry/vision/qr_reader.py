"""Req. 7.1 — the OpenCV step. Replaces the old white-sticker detector:
cv2.QRCodeDetector locates AND decodes the code in one pass, so there is no
crop left to get wrong.

(The detector it replaces was measured picking glare smears and pale cover
areas over the real label — it handed Claude 53-66% of the frame and asked
it to find a tiny code in there. Locating the code is now the decoder's job,
not a heuristic's.)

This fails CLOSED on purpose. Reed-Solomon error correction means a QR either
decodes to exactly the value that was encoded or does not decode at all — it
essentially cannot hand back a wrong value. When this returns None the kiosk
asks the patron to reposition, which costs five seconds. The alternative, a
plausible-looking wrong id, silently corrupts a loan record instead.
"""
from __future__ import annotations
import cv2
import numpy as np

_detector: "cv2.QRCodeDetector | None" = None


def _get_detector() -> "cv2.QRCodeDetector":
    global _detector
    if _detector is None:
        _detector = cv2.QRCodeDetector()
    return _detector


def read_qr(frame_bgr: np.ndarray) -> dict:
    """Returns {"bookid": str | None, "reason": str | None}.

    `reason` is set only when bookid is None, and goes straight into
    scan_event.note so the dashboard can tell "no code at all" apart from
    "two codes" or "found one but couldn't read it".
    """
    det = _get_detector()

    # Multi-decode first. If two books — or a book and a neighbouring card —
    # are both in frame we have to refuse, not silently pick one of them.
    try:
        ok, infos, _, _ = det.detectAndDecodeMulti(frame_bgr)
    except cv2.error:
        ok, infos = False, []

    if ok:
        values = {v.strip() for v in infos if v and v.strip()}
        if len(values) > 1:
            return {"bookid": None, "reason": "multiple_qr_in_frame"}
        if len(values) == 1:
            return {"bookid": values.pop(), "reason": None}

    # detectAndDecodeMulti occasionally misses a lone code that the
    # single-code path still finds, so fall back instead of giving up.
    try:
        value, points, _ = det.detectAndDecode(frame_bgr)
    except cv2.error:
        value, points = "", None

    if value and value.strip():
        return {"bookid": value.strip(), "reason": None}
    if points is not None and len(points) > 0:
        # A QR-shaped pattern was located but wouldn't decode — typically
        # blur, glare, or the card lying at too steep an angle.
        return {"bookid": None, "reason": "qr_found_but_unreadable"}
    return {"bookid": None, "reason": "no_qr_found"}
