"""Full capture-time vision pipeline: OpenCV tag detection (7.1) then
Claude OCR (7.2). Returns one dict ready to merge with the thickness
reading and publish as bookcheckin/vision/result.
"""
from __future__ import annotations
import time
import numpy as np

import config
from vision.tag_detector import detect_white_tag
from vision.claude_ocr import read_book_label
from vision.preprocess import correct_camera_rotation, preprocess_for_ocr


def run_vision_pipeline(frame_bgr: np.ndarray) -> dict:
    t0 = time.monotonic()

    # Rig-mount rotation correction happens first and on the FULL frame —
    # tag detection's geometry (and everything downstream) needs to see
    # the book right-side-up, not just the final OCR crop.
    if config.CAMERA_ROTATION_DEGREES:
        frame_bgr = correct_camera_rotation(frame_bgr, config.CAMERA_ROTATION_DEGREES)

    tag_result = detect_white_tag(frame_bgr)
    if tag_result is not None:
        crop, box = tag_result
        tagged = True
    else:
        crop, box = frame_bgr, None
        tagged = False

    ocr = read_book_label(preprocess_for_ocr(crop), tagged=tagged)

    # The OpenCV step can mistake a bare plate, a white cover, or a glare
    # patch for the tag sticker. When that happens Claude correctly comes
    # back with no book_id — retry once on the full frame (maybe it's an
    # untagged book after all) rather than accepting a dead-end tagged
    # read that resolve_bookid() would otherwise turn into "AUTO-untitled".
    if tagged and not ocr.get("book_id"):
        tagged = False
        box = None
        ocr = read_book_label(preprocess_for_ocr(frame_bgr), tagged=False)

    elapsed_s = time.monotonic() - t0

    return {
        "book_id": ocr.get("book_id"),
        "title": ocr.get("title"),
        "tagged": tagged,
        "tag_box": box,
        "confidence": ocr.get("confidence", 0.0),
        "reason_if_unclear": ocr.get("reason_if_unclear"),
        "ocr_latency_s": ocr.get("latency_s"),
        "pipeline_latency_s": elapsed_s,
        "fps": (1.0 / elapsed_s) if elapsed_s > 0 else None,
        "ts": time.time(),
    }
