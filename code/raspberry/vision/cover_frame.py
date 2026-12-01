"""Finding and straightening the book cover in a camera frame — no network, no OCR.

Why this exists: the camera plane is mechanically tilted and slack, so the frame
that decoded the QR is often crooked and may not contain the whole cover. Before
paying for an OCR read, the gateway takes frames at a few tilt angles, scores each
one here (cheap), straightens the best, and only that goes to OCR.

analyze(frame)   -> {score, quad, clipped, area_frac, sharpness, skew_deg}
cover_score(f)   -> analyze(f)["score"], 0..1
straighten(f)    -> the cover as an upright rectangle (or the frame, unchanged, if no cover is found)
"""
from __future__ import annotations
import cv2
import numpy as np

_WORK_EDGE = 640          # analysis is done on a frame shrunk to this long edge
# A shape smaller than this share of the frame is not trusted to be "the cover". Measured on a
# real bench photo (pink print on beige board, cable, tape): edge detection there found a 16 %
# strip, never the whole sheet. A wrong crop would hurt OCR, so an untrusted shape means "no
# cover found" and the frame goes to OCR unchanged.
_MIN_AREA_FRAC = 0.20
_BORDER_PX = 3            # a hull point this close to the border = the cover runs off the frame


def _order(pts: np.ndarray) -> np.ndarray:
    """Corners as top-left, top-right, bottom-right, bottom-left."""
    pts = np.asarray(pts, dtype="float32").reshape(4, 2)
    s, d = pts.sum(axis=1), np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], dtype="float32")


def _skew_deg(quad: np.ndarray) -> float:
    """How far the cover's top and bottom edges are from horizontal, in degrees
    (positive = clockwise), averaged over the two edges and wrapped to +-45."""
    angs = []
    for a, b in ((quad[0], quad[1]), (quad[3], quad[2])):
        angs.append(np.degrees(np.arctan2(b[1] - a[1], b[0] - a[0])))
    ang = float(np.mean(angs))
    return (ang + 45.0) % 90.0 - 45.0


def _sharpness(gray: np.ndarray, quad: np.ndarray | None) -> float:
    """0..1, Laplacian variance inside the cover (or the whole frame with no quad)."""
    if quad is not None:
        x, y, w, h = cv2.boundingRect(quad.astype("int32"))
        gray = gray[max(0, y):y + h, max(0, x):x + w]
    if gray.size == 0:
        return 0.0
    return float(min(1.0, cv2.Laplacian(gray, cv2.CV_64F).var() / 400.0))


def analyze(frame_bgr: np.ndarray) -> dict:
    h, w = frame_bgr.shape[:2]
    scale = min(1.0, _WORK_EDGE / max(h, w))
    small = cv2.resize(frame_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else frame_bgr
    sh, sw = small.shape[:2]
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 40, 120)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=2)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    best, best_area, best_clipped = None, 0.0, False
    for c in contours:
        hull = cv2.convexHull(c)
        area = cv2.contourArea(hull)
        if area < _MIN_AREA_FRAC * sw * sh or area <= best_area:
            continue
        peri = cv2.arcLength(hull, True)
        quad = None
        for eps in (0.02, 0.03, 0.045, 0.06, 0.08):
            approx = cv2.approxPolyDP(hull, eps * peri, True)
            if len(approx) == 4:
                quad = approx.reshape(4, 2)
                break
        if quad is None:
            continue
        pts = hull.reshape(-1, 2)
        clipped = bool((pts[:, 0] <= _BORDER_PX).any() or (pts[:, 1] <= _BORDER_PX).any()
                       or (pts[:, 0] >= sw - 1 - _BORDER_PX).any() or (pts[:, 1] >= sh - 1 - _BORDER_PX).any())
        best, best_area, best_clipped = _order(quad), area, clipped

    sharp = _sharpness(gray, best)
    if best is None:
        return {"score": round(0.1 * sharp, 3), "quad": None, "clipped": True,
                "area_frac": 0.0, "sharpness": round(sharp, 3), "skew_deg": 0.0}

    area_frac = best_area / float(sw * sh)
    skew = _skew_deg(best)
    score = (0.35 * (0.0 if best_clipped else 1.0) + 0.25 * min(1.0, area_frac / 0.5)
             + 0.25 * sharp + 0.15 * (1.0 - min(abs(skew), 45.0) / 45.0))
    return {"score": round(float(score), 3), "quad": (best / scale).tolist(), "clipped": best_clipped,
            "area_frac": round(float(area_frac), 3), "sharpness": round(sharp, 3), "skew_deg": round(skew, 1)}


def cover_score(frame_bgr: np.ndarray) -> float:
    return analyze(frame_bgr)["score"]


def straighten(frame_bgr: np.ndarray, info: dict | None = None) -> np.ndarray:
    """The cover warped to an upright rectangle. A cover that runs off the frame
    cannot be warped (its far corners are missing), so it is only de-rotated; with
    no cover found the frame is returned unchanged — never worse than not trying."""
    info = info or analyze(frame_bgr)
    quad = info.get("quad")
    if quad is None:
        return frame_bgr
    quad = np.array(quad, dtype="float32")
    if not info.get("clipped"):
        top, bottom = np.linalg.norm(quad[1] - quad[0]), np.linalg.norm(quad[2] - quad[3])
        left, right = np.linalg.norm(quad[3] - quad[0]), np.linalg.norm(quad[2] - quad[1])
        out_w, out_h = int(round((top + bottom) / 2)), int(round((left + right) / 2))
        if out_w >= 64 and out_h >= 64:
            dst = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], dtype="float32")
            return cv2.warpPerspective(frame_bgr, cv2.getPerspectiveTransform(quad, dst), (out_w, out_h))
    skew = info.get("skew_deg", 0.0)
    if abs(skew) < 2.0:
        return frame_bgr
    h, w = frame_bgr.shape[:2]
    rot = cv2.getRotationMatrix2D((w / 2, h / 2), skew, 1.0)     # positive angle = counter-clockwise: undoes a clockwise skew
    return cv2.warpAffine(frame_bgr, rot, (w, h), borderMode=cv2.BORDER_REPLICATE)
