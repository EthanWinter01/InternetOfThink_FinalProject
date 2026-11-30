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


def fit_for_vision(image_bgr: np.ndarray, max_long_edge: int, max_visual_tokens: int,
                   patch: int = 28) -> np.ndarray:
    """Shrink (never enlarge) so the image fits the model's native vision
    limits: long edge <= max_long_edge and ceil(w/28)*ceil(h/28) <= max
    visual tokens. Doing it here with INTER_AREA (a proper averaging
    downscale) means the model sees exactly what we send, instead of the
    API resizing it after our sharpening/contrast work."""
    h, w = image_bgr.shape[:2]
    scale = min(1.0, max_long_edge / max(h, w))
    while True:
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        if -(-nw // patch) * -(-nh // patch) <= max_visual_tokens:
            break
        scale *= 0.97
    if scale >= 1.0:
        return image_bgr
    return cv2.resize(image_bgr, (nw, nh), interpolation=cv2.INTER_AREA)


def preprocess_for_ocr(image_bgr: np.ndarray, *, max_long_edge: int = 2576,
                       max_visual_tokens: int = 4784, sharpen_too: bool = False) -> np.ndarray:
    """Prepare a Pi-camera frame for Claude's cover read.

    Tuned for Camera Module 3 frames, not phone photos:
      1. Fit to the model's vision limits FIRST — averaging down also
         averages away sensor noise, so later steps have less to amplify.
      2. Gentle CLAHE (clip 1.5, down from 2.0) — still lifts gold-on-dark
         calligraphy, but boosts the noise in flat cover areas less.
      3. Unsharp mask only if asked. The Pi's ISP has already sharpened
         the frame; doing it again mostly adds halos around letterforms
         and grain in a dim box. Phone photos (pre-denoised by the phone)
         hid this, which is why it looked fine on the bench set.
    Rotation is handled separately (and earlier, on the full frame) — see
    correct_camera_rotation / correct_exif_orientation."""
    image_bgr = fit_for_vision(image_bgr, max_long_edge, max_visual_tokens)
    image_bgr = enhance_contrast(image_bgr, clip_limit=1.5)
    if sharpen_too:
        image_bgr = sharpen(image_bgr, amount=0.5, sigma=1.0)
    return image_bgr
