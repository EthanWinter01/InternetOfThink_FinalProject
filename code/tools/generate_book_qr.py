"""Generate one unique QR label per physical Arabic book copy.

ID format: CU-YY CC S NNN  (QR payload has no spaces, e.g. CU-69015007)
  YY  = 69  -> BE 2569, the year the collection was photographed/registered
  CC  = main category   (01 Islamic sciences, 02 Arabic language, 03 History, 09 Unidentified)
  S   = subcategory     (see CATEGORY_MAP)
  NNN = copy serial, unique across the whole collection

Source of truth: code/raspberry/catalog.xlsx (verified list of the 49 photographed books).
Outputs go to resource/qr/: per-copy PNG + SVG, books_manifest.json/.csv, print_sheet.html.
"""
from __future__ import annotations
import csv
import html
import io
import json
import sys
from pathlib import Path

import cv2
import openpyxl
import segno

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code" / "raspberry"))
from vision.catalog import _clean_title  # noqa: E402

CATALOG = ROOT / "code" / "raspberry" / "catalog.xlsx"
OUT = ROOT / "resource" / "qr"
YEAR = "69"

# Thai category column -> (CC, S, names)
CATEGORY_MAP = {
    "ตัฟซีร/อุลูมุลกุรอาน": ("01", "1", {"th": "ตัฟซีร/อุลูมุลกุรอาน", "en": "Tafsir & Qur'anic Sciences", "ar": "التفسير وعلوم القرآن"}),
    "หะดีษ": ("01", "2", {"th": "หะดีษ", "en": "Hadith", "ar": "الحديث"}),
    "มุศฏอละหฺหะดีษ": ("01", "3", {"th": "มุศฏอละหฺหะดีษ", "en": "Hadith Terminology", "ar": "مصطلح الحديث"}),
    "อะกีดะฮ์": ("01", "4", {"th": "อะกีดะฮ์", "en": "Aqidah (Creed)", "ar": "العقيدة"}),
    "ฟิกฮ์": ("01", "5", {"th": "ฟิกฮ์", "en": "Fiqh (Jurisprudence)", "ar": "الفقه"}),
    "อุศูลฟิกฮ์": ("01", "6", {"th": "อุศูลฟิกฮ์", "en": "Usul al-Fiqh", "ar": "أصول الفقه"}),
    "ตะซกิยะฮ์/ตะเศาวุฟ": ("01", "7", {"th": "ตะซกิยะฮ์/ตะเศาวุฟ", "en": "Tazkiyah & Tasawwuf", "ar": "التزكية والتصوف"}),
    "ดุอาอ์/ซิกิร": ("01", "8", {"th": "ดุอาอ์/ซิกิร", "en": "Du'a & Dhikr", "ar": "الأدعية والأذكار"}),
    "นะห์วฺ/ไวยากรณ์ (อื่นๆ)": ("02", "1", {"th": "นะห์วฺ/ไวยากรณ์", "en": "Arabic Grammar (Nahw)", "ar": "النحو"}),
    "สีเราะฮ์/ประวัติศาสตร์": ("03", "1", {"th": "สีเราะฮ์/ประวัติศาสตร์", "en": "Sirah & History", "ar": "السيرة والتاريخ"}),
    "ไม่ทราบ/ภาพไม่ชัด": ("09", "0", {"th": "ยังไม่ระบุ", "en": "Unidentified", "ar": "غير محدد"}),
}
MAIN_NAMES = {
    "01": {"th": "อิสลามศึกษา", "en": "Islamic Sciences", "ar": "العلوم الإسلامية"},
    "02": {"th": "ภาษาอาหรับ", "en": "Arabic Language", "ar": "اللغة العربية"},
    "03": {"th": "ประวัติศาสตร์", "en": "History", "ar": "التاريخ"},
    "09": {"th": "ยังไม่ระบุ", "en": "Unidentified", "ar": "غير محدد"},
}
UNKNOWN_TITLE_AR = "عنوان غير مؤكد"


def load_rows():
    ws = openpyxl.load_workbook(CATALOG, data_only=True).worksheets[0]
    rows = []
    for r in ws.iter_rows(min_row=4, values_only=True):
        if r[0] is None:
            continue
        rows.append(r)
    return rows


def build_entries(rows):
    entries = []
    for serial, r in enumerate(rows, start=1):
        cat_th = str(r[4]).strip()
        if cat_th not in CATEGORY_MAP:
            raise SystemExit(f"Unmapped category {cat_th!r} for photo {r[0]}")
        cc, s, sub_names = CATEGORY_MAP[cat_th]
        nnn = f"{serial:03d}"
        book_id = f"CU-{YEAR}{cc}{s}{nnn}"
        title_ar = _clean_title(r[1])
        entries.append({
            "id": book_id,
            "id_display": f"CU-{YEAR} {cc} {s} {nnn}",
            "year_be": 2500 + int(YEAR),
            "category_code": cc,
            "category": MAIN_NAMES[cc],
            "subcategory_code": s,
            "subcategory": sub_names,
            "serial": nnn,
            "title_ar": title_ar or UNKNOWN_TITLE_AR,
            "title_verified": title_ar is not None,
            "title_ar_raw": r[1],
            "title_th_meaning": r[3],
            "title_th_translit": r[2],
            "author": r[5],
            "author_death_ce": r[7],
            "source_photo": f"20260917_{r[0]}.jpg",
            "catalog_note": r[27],
        })
    return entries


def write_qr_files(entries):
    for e in entries:
        qr = segno.make(e["id"], error="m", micro=False)
        qr.save(OUT / f"{e['id']}.png", scale=12, border=4)
        qr.save(OUT / f"{e['id']}.svg", scale=4, border=4)


def verify_decode(entries):
    det = cv2.QRCodeDetector()
    bad = []
    for e in entries:
        img = cv2.imread(str(OUT / f"{e['id']}.png"))
        val, _, _ = det.detectAndDecode(img)
        if val != e["id"]:
            bad.append((e["id"], val))
    return bad


def write_manifest(entries):
    (OUT / "books_manifest.json").write_text(
        json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (OUT / "books_manifest.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "id_display", "category_code", "category_en", "subcategory_code",
                    "subcategory_en", "subcategory_th", "title_ar", "title_verified",
                    "title_th_meaning", "author", "source_photo"])
        for e in entries:
            w.writerow([e["id"], e["id_display"], e["category_code"], e["category"]["en"],
                        e["subcategory_code"], e["subcategory"]["en"], e["subcategory"]["th"],
                        e["title_ar"], e["title_verified"], e["title_th_meaning"],
                        e["author"] or "", e["source_photo"]])


def write_print_sheet(entries):
    cards = []
    for e in entries:
        svg = segno.make(e["id"], error="m").svg_inline(scale=3, border=2, dark="#1d1d1f")
        cc, s, nnn = e["category_code"], e["subcategory_code"], e["serial"]
        cards.append(f"""
      <div class="card">
        <div class="band">{html.escape(e['subcategory']['en'])}</div>
        <div class="qr">{svg}</div>
        <div class="id"><span>CU-</span><b>{YEAR}</b> <i>{cc}</i> <u>{s}</u> <em>{nnn}</em></div>
        <div class="title" dir="rtl" lang="ar">{html.escape(e['title_ar'])}</div>
        <div class="sub">{html.escape(e['subcategory']['th'])} · {html.escape(e['subcategory']['ar'])}</div>
      </div>""")
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Arabic Book QR Labels</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Naskh+Arabic:wght@500;700&family=IBM+Plex+Sans+Thai:wght@400;600&family=IBM+Plex+Mono:wght@500;700&display=swap">
<style>
  @page {{ size: A4; margin: 10mm; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: "IBM Plex Sans Thai", system-ui, sans-serif; color: #1d1d1f; background: #fff; }}
  header {{ padding: 6mm 2mm 4mm; border-bottom: 1px solid #ddd; margin-bottom: 4mm; }}
  header h1 {{ margin: 0; font-size: 14pt; }}
  header p {{ margin: 1mm 0 0; font-size: 8pt; color: #555; }}
  .legend b {{ color: #de5c8e; }} .legend i {{ color: #8a6d1d; font-style: normal; }}
  .legend u {{ text-decoration: none; color: #2f5d8a; }}
  .grid {{ display: grid; grid-template-columns: repeat(4, 45mm); gap: 3mm; justify-content: center; }}
  .card {{ width: 45mm; height: 62mm; border: 0.3mm dashed #bbb; border-radius: 2mm; padding: 2mm;
          display: flex; flex-direction: column; align-items: center; page-break-inside: avoid; overflow: hidden; }}
  .band {{ width: 100%; text-align: center; font-size: 6pt; letter-spacing: .08em; text-transform: uppercase;
          color: #fff; background: #de5c8e; border-radius: 1mm; padding: .6mm 0; }}
  .qr svg {{ width: 30mm; height: 30mm; display: block; margin: 1.5mm auto 1mm; }}
  .id {{ font-family: "IBM Plex Mono", monospace; font-size: 9pt; letter-spacing: .02em; }}
  .id span {{ color: #888; }} .id b {{ color: #de5c8e; }} .id i {{ color: #8a6d1d; font-style: normal; font-weight: 700; }}
  .id u {{ color: #2f5d8a; text-decoration: none; font-weight: 700; }} .id em {{ font-style: normal; font-weight: 700; }}
  .title {{ font-family: "Noto Naskh Arabic", serif; font-size: 8pt; line-height: 1.35; text-align: center;
           margin-top: 1mm; max-height: 11mm; overflow: hidden; }}
  .sub {{ font-size: 5.5pt; color: #666; margin-top: auto; text-align: center; }}
  @media print {{ header {{ display: none; }} }}
</style></head><body>
<header>
  <h1>Arabic Book QR Labels — {len(entries)} copies</h1>
  <p class="legend">ID = CU-<b>YY</b> <i>CC</i> <u>S</u> NNN · <b>69</b> = BE 2569 · <i>CC</i> 01 Islamic sciences / 02 Arabic language / 03 History / 09 Unidentified · <u>S</u> subcategory · NNN copy serial. Print at 100% scale, cut along the dashed lines.</p>
</header>
<div class="grid">{''.join(cards)}
</div>
</body></html>"""
    (OUT / "print_sheet.html").write_text(page, encoding="utf-8")


def main():
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    OUT.mkdir(parents=True, exist_ok=True)
    entries = build_entries(load_rows())
    ids = [e["id"] for e in entries]
    assert len(ids) == len(set(ids)), "duplicate IDs generated"
    write_qr_files(entries)
    write_manifest(entries)
    write_print_sheet(entries)
    bad = verify_decode(entries)
    print(f"Generated {len(entries)} labels in {OUT}")
    print(f"cv2 decode check: {len(entries) - len(bad)}/{len(entries)} OK")
    for b in bad:
        print("  FAILED:", b)
    for e in entries:
        print(f"  {e['id_display']}  {e['subcategory']['en']:<28} {e['title_ar']}")


if __name__ == "__main__":
    main()
