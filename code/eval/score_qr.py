"""Requirement 9.1 — decode rate and speed of the QR identity path.

Takes the real QR images from resource/qr/, composites them onto real book
covers from resource/pic/, degrades them the way a kiosk camera actually
would, and measures how often vision/qr_reader.read_qr() gets the right
value back.

Run:  python code/eval/score_qr.py
Writes code/eval/qr_decode.csv alongside a summary on stdout.

HONESTY NOTE: these are composited, not photographed. Real cards under the
real rig will be worse — print contrast, focus, and the kiosk's lighting
all cost something. Treat this as a ceiling and a robustness sweep, and
re-run against real photographs once the cards are printed and the Pi is
assembled. The script needs no changes for that: point PHOTOS at a folder
of real captures whose filenames contain the expected id.

What makes the number meaningful either way is that a QR cannot decode to
the WRONG value -- Reed-Solomon either recovers the exact payload or
fails. So every non-decode below is a "please reposition", never a
mis-identified book. That is the property the title OCR never had.
"""
from __future__ import annotations
import csv
import io
import random
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code" / "raspberry"))
from vision.qr_reader import read_qr  # noqa: E402

QR_DIR = ROOT / "resource" / "qr"
PHOTOS = ROOT / "resource" / "pic" / "Islamic book in CU library"
OUT_CSV = Path(__file__).parent / "qr_decode.csv"

# Card width as a fraction of frame width. The kiosk camera sits ~30 cm above
# a plate, so a 5 cm card lands near 0.15; smaller values stand in for a
# card further away or a wider field of view.
SIZES = [0.08, 0.12, 0.18, 0.25]
ANGLES = [0, 15, 30, 45, 90]
BLURS = [0, 3, 7, 11]            # gaussian kernel: focus/motion blur
BRIGHTNESS = [1.0, 0.6, 0.35]    # multiplier: normal, dim, badly lit

random.seed(7)  # reproducible sample


def load_card(png: Path, px: int) -> np.ndarray:
    img = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise RuntimeError(f"could not read {png}")
    img = cv2.resize(img, (px, px), interpolation=cv2.INTER_NEAREST)
    # Quiet zone: a QR needs white margin around it to be found at all, and
    # the printed cards will have one.
    pad = max(4, px // 12)
    out = np.full((px + 2 * pad, px + 2 * pad), 255, np.uint8)
    out[pad:pad + px, pad:pad + px] = img
    return cv2.cvtColor(out, cv2.COLOR_GRAY2BGR)


def place(scene: np.ndarray, card: np.ndarray, angle: float) -> np.ndarray:
    out = scene.copy()
    if angle:
        h, w = card.shape[:2]
        d = int((h ** 2 + w ** 2) ** 0.5)
        pad = np.full((d, d, 3), 255, np.uint8)
        oy, ox = (d - h) // 2, (d - w) // 2
        pad[oy:oy + h, ox:ox + w] = card
        M = cv2.getRotationMatrix2D((d / 2, d / 2), angle, 1.0)
        card = cv2.warpAffine(pad, M, (d, d), borderValue=(255, 255, 255))
    ch, cw = card.shape[:2]
    H, W = out.shape[:2]
    if ch >= H or cw >= W:
        return out
    # Lower-left-ish, where a card resting in a cover corner would sit.
    y = int(H * 0.55) - ch // 2
    x = int(W * 0.30) - cw // 2
    y, x = max(0, min(y, H - ch)), max(0, min(x, W - cw))
    out[y:y + ch, x:x + cw] = card
    return out


def degrade(img: np.ndarray, blur: int, brightness: float) -> np.ndarray:
    if blur:
        img = cv2.GaussianBlur(img, (blur, blur), 0)
    if brightness != 1.0:
        img = cv2.convertScaleAbs(img, alpha=brightness, beta=0)
    return img


def main() -> int:
    cards = sorted(QR_DIR.glob("CU-*.png"))
    scenes = sorted(PHOTOS.glob("*.jpg"))
    if not cards or not scenes:
        print(f"missing inputs:\n  {QR_DIR}\n  {PHOTOS}", file=sys.stderr)
        return 1

    # Downscale scenes once to the gateway's real OCR capture size, so the
    # pixel budget the decoder gets matches production rather than a 12 MP
    # phone photo that would flatter the result.
    loaded = []
    for p in scenes[:6]:
        img = cv2.imread(str(p))
        if img is None:
            continue
        # 2304 = width of the Camera Module 3 capture mode (config.CAMERA_SENSOR_SIZE).
        img = cv2.resize(img, (2304, int(2304 * img.shape[0] / img.shape[1])))
        loaded.append((p.name, img))

    rows = []
    for size in SIZES:
        for angle in ANGLES:
            for blur in BLURS:
                for bright in BRIGHTNESS:
                    scene_name, scene = random.choice(loaded)
                    card_path = random.choice(cards)
                    expected = card_path.stem
                    px = int(scene.shape[1] * size)
                    frame = place(scene, load_card(card_path, px), angle)
                    frame = degrade(frame, blur, bright)

                    t0 = time.monotonic()
                    res = read_qr(frame)
                    ms = (time.monotonic() - t0) * 1000

                    rows.append({
                        "expected": expected, "got": res["bookid"] or "",
                        "reason": res["reason"] or "",
                        "variant": res.get("variant") or "",
                        "correct": res["bookid"] == expected,
                        "wrong_value": bool(res["bookid"]) and res["bookid"] != expected,
                        "size_frac": size, "angle_deg": angle,
                        "blur_px": blur, "brightness": bright,
                        "decode_ms": round(ms, 1), "scene": scene_name,
                    })

    n = len(rows)
    ok = sum(r["correct"] for r in rows)
    wrong = sum(r["wrong_value"] for r in rows)
    times = [r["decode_ms"] for r in rows]

    print(f"\nQR DECODE RATE  —  {n} composited trials "
          f"({len(cards)} real cards, {len(loaded)} real covers)")
    print("=" * 68)
    print(f"  decoded correctly   {ok:3d} / {n}   {100 * ok / n:5.1f}%")
    print(f"  decoded WRONG value {wrong:3d} / {n}   {100 * wrong / n:5.1f}%   "
          f"{'<-- would be a misidentified book' if wrong else '(Reed-Solomon makes this ~impossible)'}")
    print(f"  no decode           {n - ok - wrong:3d} / {n}   "
          f"{100 * (n - ok - wrong) / n:5.1f}%   -> kiosk says 'reposition'")
    print(f"\n  decode time  mean {sum(times) / n:.0f} ms   "
          f"min {min(times):.0f}   max {max(times):.0f}   "
          f"(~{1000 / (sum(times) / n):.1f} fps)")

    def sweep(key, label):
        print(f"\n  by {label}:")
        for v in sorted({r[key] for r in rows}):
            g = [r for r in rows if r[key] == v]
            got = sum(r["correct"] for r in g)
            bar = "#" * round(20 * got / len(g))
            print(f"    {str(v):>6}  {100 * got / len(g):5.1f}%  {bar:<20} ({got}/{len(g)})")

    sweep("size_frac", "card size (fraction of frame width)")
    sweep("angle_deg", "rotation")
    sweep("blur_px", "blur")
    sweep("brightness", "brightness")

    with io.open(OUT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"\nper-trial results -> {OUT_CSV.relative_to(ROOT)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
