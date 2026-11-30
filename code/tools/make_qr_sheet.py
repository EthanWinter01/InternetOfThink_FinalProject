"""Builds a print-ready A4 PDF of the QR labels, one per physical copy.

Run:  python code/tools/make_qr_sheet.py
Out:  resource/qr/QR_labels_A4.pdf   (+ the HTML it was rendered from)

WHY THIS EXISTS rather than using resource/qr/print_sheet.html directly:
that sheet inlines each QR as an <svg> whose drawing is larger than its
declared width/height and carries no viewBox, so the code renders clipped —
only the top-left finder square survives and nothing decodes. The sibling
.png files are correct (they are what score_qr.py measured at 94.6%), so
this builds the sheet from those instead.

SIZE: 48mm. Chosen from the measured decode curve in score_qr.py, where
anything at or above 0.12 of the camera's frame width decoded 100% of the
time and 0.08 fell to 78%. For a standard-lens Pi camera 20-30cm above the
plate the frame is roughly 260-390mm across, so 48mm keeps the card above
that threshold across the plausible range. Bigger is safer; if the rig ends
up further away than 30cm, raise QR_MM and re-run.
"""
from __future__ import annotations
import base64
import html
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[2]
QR_DIR = ROOT / "resource" / "qr"
MANIFEST = QR_DIR / "books_manifest.json"
OUT_HTML = QR_DIR / "QR_labels_A4.html"
OUT_PDF = QR_DIR / "QR_labels_A4.pdf"

QR_MM = 48           # the QR square itself
CARD_W_MM = 60
CARD_H_MM = 74
COLS = 3
UPSCALE = 4          # nearest-neighbour, so printed module edges stay hard

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "google-chrome", "chromium", "chromium-browser",
]


def find_browser() -> str | None:
    for c in CHROME_CANDIDATES:
        if Path(c).exists() or shutil.which(c):
            return c
    return None


def qr_data_uri(png: Path) -> str:
    """Upscaled with INTER_NEAREST: a QR is hard-edged squares, so nearest
    keeps them square. Any smoothing filter would blur module boundaries
    and cost decode margin at small print sizes."""
    img = cv2.imread(str(png), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise RuntimeError(f"unreadable: {png}")
    big = cv2.resize(img, None, fx=UPSCALE, fy=UPSCALE, interpolation=cv2.INTER_NEAREST)
    ok, buf = cv2.imencode(".png", big)
    if not ok:
        raise RuntimeError(f"failed to encode {png}")
    return "data:image/png;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


CSS = f"""
@page {{ size: A4; margin: 9mm; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: #fff; color: #111;
       font-family: "Segoe UI", system-ui, sans-serif; }}
.grid {{ display: grid; grid-template-columns: repeat({COLS}, {CARD_W_MM}mm);
        gap: 4mm; justify-content: center; }}
.card {{ width: {CARD_W_MM}mm; height: {CARD_H_MM}mm;
        border: 0.3mm dashed #bbb; border-radius: 2mm;
        padding: 2mm; display: flex; flex-direction: column;
        align-items: center; page-break-inside: avoid; overflow: hidden; }}
.band {{ width: 100%; text-align: center; font-size: 6pt; letter-spacing: .08em;
        text-transform: uppercase; color: #fff; background: #444;
        border-radius: 1mm; padding: .6mm 0; }}
/* pixelated: stop the printer's scaler from softening module edges */
.card img {{ width: {QR_MM}mm; height: {QR_MM}mm; display: block;
            margin: 1.6mm auto 1mm; image-rendering: pixelated; }}
.id {{ font-family: Consolas, ui-monospace, monospace; font-size: 9.5pt;
      font-weight: 700; letter-spacing: .03em; }}
.title {{ font-family: "Traditional Arabic", Tahoma, Arial, serif; font-size: 7.5pt;
         line-height: 1.3; text-align: center; margin-top: .6mm;
         max-height: 8mm; overflow: hidden; direction: rtl; }}
"""


def build_html(entries: list[dict]) -> str:
    cards = []
    for e in entries:
        png = QR_DIR / f"{e['id']}.png"
        if not png.exists():
            print(f"  ! no PNG for {e['id']}, skipped", file=sys.stderr)
            continue
        sub = e.get("subcategory", {}).get("en") or e.get("category", {}).get("en") or ""
        title = e.get("title_ar") or ""
        cards.append(
            '<div class="card">'
            f'<div class="band">{html.escape(sub)}</div>'
            f'<img src="{qr_data_uri(png)}" alt="{html.escape(e["id"])}">'
            f'<div class="id">{html.escape(e.get("id_display") or e["id"])}</div>'
            f'<div class="title" lang="ar">{html.escape(title)}</div>'
            "</div>"
        )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        "<title>Book Check-In QR Labels</title>"
        f"<style>{CSS}</style></head><body>"
        f'<div class="grid">{"".join(cards)}</div>'
        "</body></html>"
    )


def verify(entries: list[dict]) -> bool:
    """Re-decode every PNG that went onto the sheet. Catches a corrupted or
    mislabelled file before 49 of them get printed and stuck on books."""
    det = cv2.QRCodeDetector()
    bad = []
    for e in entries:
        png = QR_DIR / f"{e['id']}.png"
        if not png.exists():
            continue
        value, _, _ = det.detectAndDecode(cv2.imread(str(png)))
        if value.strip() != e["id"]:
            bad.append((e["id"], value.strip() or "(no decode)"))
    if bad:
        print(f"\n  {len(bad)} QR image(s) do NOT decode to their own id:", file=sys.stderr)
        for want, got in bad[:10]:
            print(f"    expected {want}  got {got}", file=sys.stderr)
        return False
    print(f"  verified: all {len(entries)} QR images decode to their own id")
    return True


def main() -> int:
    entries = json.load(io.open(MANIFEST, encoding="utf-8"))
    print(f"{len(entries)} copies in the manifest")

    if not verify(entries):
        return 1

    OUT_HTML.write_text(build_html(entries), encoding="utf-8")
    pages = -(-len(entries) // (COLS * 3))
    print(f"  wrote {OUT_HTML.name}  ({COLS} per row, ~{pages} A4 pages)")

    browser = find_browser()
    if not browser:
        print("\n  No Chrome/Edge found. Open the HTML and print to PDF at 100% scale.")
        return 0

    subprocess.run(
        [browser, "--headless=new", "--disable-gpu", "--no-sandbox",
         "--no-pdf-header-footer", "--virtual-time-budget=20000",
         f"--print-to-pdf={OUT_PDF}", OUT_HTML.as_uri()],
        check=True, capture_output=True, timeout=180,
    )
    print(f"  wrote {OUT_PDF.name}  ({OUT_PDF.stat().st_size // 1024} KB)")
    print(f"\nPrint at 100% / 'Actual size'. Any 'fit to page' scaling shrinks "
          f"the {QR_MM}mm code and costs decode margin.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
