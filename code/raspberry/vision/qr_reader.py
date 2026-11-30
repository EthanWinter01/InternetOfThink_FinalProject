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

Retry passes (Pi-camera frames, not phone photos)
-------------------------------------------------
On the rig the card is lit from close up by the WS2812B ring, so a raw frame
can fail on a glare hotspot, a shadowed corner, sensor noise or a card seen
at an angle when the camera is tilted. Only when the raw frame fails, we try
progressively heavier, still-cheap variants:

  raw          the colour frame as captured             (always)
  clahe_aruco  greyscale + local contrast equalisation (evens glare and
               shadow), read with OpenCV's ArUco-based QR detector — more
               tolerant of perspective and damaged finder patterns
  crop*        if any pass LOCATED a code but couldn't read it: crop around
               it, enlarge, and retry (plain / Otsu-binarised / ArUco)

None of this can make a QR decode to a wrong value — error correction still
decides — it only turns more "couldn't read" into a correct read. The
two-codes refusal applies on every pass.
"""
from __future__ import annotations
import cv2
import numpy as np

_detectors: dict[str, object] = {}


def _get_detector(kind: str = "std"):
    """"std" = cv2.QRCodeDetector, "aruco" = cv2.QRCodeDetectorAruco
    (OpenCV >= 4.8). Returns None if the ArUco variant isn't available."""
    if kind not in _detectors:
        if kind == "aruco":
            cls = getattr(cv2, "QRCodeDetectorAruco", None)
            _detectors[kind] = cls() if cls is not None else None
        else:
            _detectors[kind] = cv2.QRCodeDetector()
    return _detectors[kind]


def _decode(det, img: np.ndarray) -> tuple[set[str], np.ndarray | None]:
    """One decode attempt: multi first (so two codes can be refused), then
    the single-code path, which occasionally finds a lone code the multi
    path misses. Returns (distinct decoded values, located corner points)."""
    located = None
    try:
        ok, infos, pts, _ = det.detectAndDecodeMulti(img)
    except cv2.error:
        ok, infos, pts = False, [], None
    if pts is not None and len(pts) > 0:
        located = np.asarray(pts, dtype=np.float32).reshape(-1, 2)
    values = {v.strip() for v in (infos or []) if v and v.strip()} if ok else set()
    if values:
        return values, located

    try:
        value, pts1, _ = det.detectAndDecode(img)
    except cv2.error:
        value, pts1 = "", None
    if value and value.strip():
        return {value.strip()}, located
    if located is None and pts1 is not None and len(pts1) > 0:
        located = np.asarray(pts1, dtype=np.float32).reshape(-1, 2)
    return set(), located


def _clahe_gray(img_bgr: np.ndarray, clip: float = 3.0) -> np.ndarray:
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY) if img_bgr.ndim == 3 else img_bgr
    return cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8)).apply(gray)


def _full_frame_variants(frame_bgr: np.ndarray):
    """Lazily yields (name, image, detector) — later variants are only
    computed if earlier ones failed."""
    yield "raw", frame_bgr, _get_detector("std")
    # Deliberately NOT the standard detector on the CLAHE frame: equalising
    # a noisy full frame creates many false finder-pattern candidates, and
    # cv2.QRCodeDetector's multi search then explodes combinatorially —
    # measured at up to 57 s on a single frame. The ArUco-based detector
    # handles the same image in ~1 s and recovered nearly all of the extra
    # reads in testing, so it's the only full-frame retry.
    aruco = _get_detector("aruco")
    if aruco is not None:
        yield "clahe_aruco", _clahe_gray(frame_bgr), aruco


def _crop_variants(frame_bgr: np.ndarray, pts: np.ndarray):
    """Crop around a located-but-unreadable code, enlarge it so each QR
    module spans several pixels, and retry."""
    h, w = frame_bgr.shape[:2]
    x0, y0 = pts.min(axis=0)
    x1, y1 = pts.max(axis=0)
    size = max(x1 - x0, y1 - y0, 1.0)
    m = 0.35 * size  # keep the quiet zone around the code
    xa, ya = int(max(0, x0 - m)), int(max(0, y0 - m))
    xb, yb = int(min(w, x1 + m)), int(min(h, y1 + m))
    if xb - xa < 20 or yb - ya < 20:
        return
    crop = frame_bgr[ya:yb, xa:xb]
    scale = min(3.0, max(1.0, 800.0 / max(crop.shape[:2])))
    if scale > 1.0:
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    gray = _clahe_gray(crop, clip=2.0)
    yield "crop", gray, _get_detector("std")
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    _, otsu = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    yield "crop_otsu", otsu, _get_detector("std")
    aruco = _get_detector("aruco")
    if aruco is not None:
        yield "crop_aruco", gray, aruco


def read_qr(frame_bgr: np.ndarray) -> dict:
    """Returns {"bookid": str | None, "reason": str | None, "variant": str | None}.

    `reason` is set only when bookid is None, and goes straight into
    scan_event.note so the dashboard can tell "no code at all" apart from
    "two codes" or "found one but couldn't read it". `variant` names the
    pass that decoded it (see module docstring).
    """
    located = None

    def outcome(values: set[str], name: str) -> dict | None:
        # If two books — or a book and a neighbouring card — are both in
        # frame we have to refuse, not silently pick one of them.
        if len(values) > 1:
            return {"bookid": None, "reason": "multiple_qr_in_frame", "variant": name}
        if len(values) == 1:
            return {"bookid": next(iter(values)), "reason": None, "variant": name}
        return None

    for name, img, det in _full_frame_variants(frame_bgr):
        values, pts = _decode(det, img)
        result = outcome(values, name)
        if result:
            return result
        if located is None and pts is not None:
            located = pts  # same size as the frame, so already in frame coords

    if located is not None:
        for name, img, det in _crop_variants(frame_bgr, located):
            values, _ = _decode(det, img)
            result = outcome(values, name)
            if result:
                return result
        # A QR-shaped pattern was located but wouldn't decode on any pass —
        # typically heavy blur, a glare hotspot over the code, or the card
        # lying at too steep an angle.
        return {"bookid": None, "reason": "qr_found_but_unreadable", "variant": None}

    return {"bookid": None, "reason": "no_qr_found", "variant": None}
