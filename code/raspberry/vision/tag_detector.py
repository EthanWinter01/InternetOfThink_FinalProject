"""Req. 7.1 — the OpenCV step, separate from and in addition to the
Claude API call in claude_ocr.py (two different rubric checkpoints).

Looks for the small white tag sticker by color + shape: a near-white,
low-saturation blob of plausible tag size and a roughly rectangular
(not sliver-thin) outline. If nothing matches, the caller falls back to
cropping the whole frame and reading the cover instead.
"""
from __future__ import annotations
import cv2
import numpy as np


def detect_white_tag(image_bgr: np.ndarray, min_area_frac: float = 0.004,
                      max_area_frac: float = 0.25, max_aspect: float = 4.0):
    """Returns (crop, box) for the best tag candidate, or None if no
    plausible tag-shaped white region was found. box = (x0, y0, x1, y1)."""
    h, w = image_bgr.shape[:2]
    frame_area = float(h * w)

    hsv = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2HSV)
    # Low saturation + high value = "looks white" regardless of the
    # overall exposure set by the LDR-driven supplemental light.
    mask = cv2.inRange(hsv, (0, 0, 170), (180, 60, 255))
    kernel = np.ones((5, 5), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    best_box = None
    best_area = 0.0
    for c in contours:
        area = cv2.contourArea(c)
        frac = area / frame_area
        if frac < min_area_frac or frac > max_area_frac:
            continue
        (_, _), (rw, rh), _ = cv2.minAreaRect(c)
        if min(rw, rh) < 1:
            continue
        aspect = max(rw, rh) / min(rw, rh)
        if aspect > max_aspect:
            continue  # too sliver-like to be the tag — likely a glare streak
        if area > best_area:
            best_area = area
            best_box = cv2.boundingRect(c)

    if best_box is None:
        return None

    x, y, bw, bh = best_box
    pad = int(0.15 * max(bw, bh))
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(w, x + bw + pad), min(h, y + bh + pad)
    return image_bgr[y0:y1, x0:x1], (x0, y0, x1, y1)


def deskew_full_cover(image_bgr: np.ndarray) -> np.ndarray:
    """No tag found — fall back to the whole frame. Placeholder hook for a
    perspective/deskew step later if the rig's capture angle needs it."""
    return image_bgr
