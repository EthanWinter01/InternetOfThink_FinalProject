"""Image preprocessing before OCR: rotation correction, contrast, sharpness.

Two different rotation problems live here, and they're not the same thing:
  - `correct_exif_orientation` fixes a FILE-LOADING quirk: cv2.imread()
    ignores EXIF orientation metadata, so a phone photo taken sideways (and
    tagged "rotate on display" in its EXIF) loads as raw, sideways pixels.
    Only relevant when loading from a JPEG file (bench testing with sample
    photos) — picamera2 frames from the real rig have no EXIF to ignore.
  - `correct_camera_rotation` fixes a RIG-MOUNTING problem: if the Camera
    Module 3 ends up mounted rotated relative to the book underneath it,
    a fixed correction (set once, via CAMERA_ROTATION_DEGREES) straightens
    every frame the same way. Defaults to 0 (no-op) until that's measured.
"""
from __future__ import annotations
import cv2
import numpy as np


def correct_exif_orientation(path: str) -> np.ndarray:
    """Load a JPEG respecting its EXIF orientation tag, returned as a BGR
    array. Use this (not cv2.imread) for sample/test photos from a phone;
    the live camera pipeline never needs it."""
    from PIL import Image, ImageOps

    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)  # no-op if there's no EXIF tag
        rgb = np.array(im.convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def correct_camera_rotation(image_bgr: np.ndarray, degrees: int) -> np.ndarray:
    """Fixed rig-mount rotation correction. `degrees` must be 0/90/180/270."""
    if degrees % 360 == 0:
        return image_bgr
    if degrees == 90:
        return cv2.rotate(image_bgr, cv2.ROTATE_90_CLOCKWISE)
    if degrees == 180:
        return cv2.rotate(image_bgr, cv2.ROTATE_180)
    if degrees == 270:
        return cv2.rotate(image_bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    raise ValueError(f"CAMERA_ROTATION_DEGREES must be 0/90/180/270, got {degrees}")


def enhance_contrast(image_bgr: np.ndarray, clip_limit: float = 2.0,
                      tile_grid_size: tuple[int, int] = (8, 8)) -> np.ndarray:
    """CLAHE (contrast-limited adaptive histogram equalization) on the L
    channel only, in LAB space — boosts local contrast (gold-on-dark
    calligraphy, faint printed tags) without blowing out color or
    over-brightening like a naive global equalization would."""
    lab = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2LAB)
    l_channel, a_channel, b_channel = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=tile_grid_size)
    l_channel = clahe.apply(l_channel)
    return cv2.cvtColor(cv2.merge((l_channel, a_channel, b_channel)), cv2.COLOR_LAB2BGR)


def sharpen(image_bgr: np.ndarray, amount: float = 0.8, sigma: float = 1.2) -> np.ndarray:
    """Unsharp mask: blur, then push the original away from the blur by
    `amount`. Deliberately conservative — over-sharpening adds halo/noise
    artifacts that can confuse OCR rather than help it."""
    blurred = cv2.GaussianBlur(image_bgr, (0, 0), sigmaX=sigma)
    return cv2.addWeighted(image_bgr, 1 + amount, blurred, -amount, 0)


def preprocess_for_ocr(image_bgr: np.ndarray) -> np.ndarray:
    """Contrast + sharpen, applied to whatever crop is about to be sent to
    Claude. Rotation is handled separately (and earlier, on the full
    frame) — see correct_camera_rotation / correct_exif_orientation."""
    image_bgr = enhance_contrast(image_bgr)
    image_bgr = sharpen(image_bgr)
    return image_bgr
