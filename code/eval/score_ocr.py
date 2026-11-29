"""Requirement 9.1 — agreement between the cover-title OCR and the manifest.

READ THIS BEFORE QUOTING THE NUMBER. The manifest titles were written by AI
from the same photographs this scores, so the result measures AGREEMENT
BETWEEN TWO AI READS, not accuracy. It is not a correctness figure and must
not be presented as one. What it legitimately shows is instability: two
independent reads of the same covers disagreeing on most of them is itself
an argument against using a title as an identifier. A real accuracy number
needs titles checked against the physical books by hand.

Compared against resource/qr/books_manifest.json, which maps every one of
the 49 bench photos to a title via `source_photo`. The mapping is sound --
unlike catalog.xlsx, whose photo-number column didn't line up with the
actual files -- but the titles themselves are AI-written, hence the warning
above.

Run:  python code/eval/score_ocr.py
Writes code/eval/ocr_accuracy.csv alongside a summary on stdout.

NOTE ON SCOPE: this scores the TITLE READ, which since the QR migration is
no longer how a book is identified — it fills in a new copy's title and
flags a card on the wrong book. The decode rate of the QR itself is the
other half of 9.1 and is measured by score_qr.py.
"""
from __future__ import annotations
import csv
import io
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BULK = ROOT / "bulk_ocr_results.txt"
MANIFEST = ROOT / "resource" / "qr" / "books_manifest.json"
OUT_CSV = Path(__file__).parent / "ocr_accuracy.csv"

# The confidence gate the gateway actually applies (config.MIN_SCAN_CONFIDENCE).
CONF_GATE = 0.6

# ---------------------------------------------------------------- scoring --
# Arabic orthography varies in ways that are not reading errors: the same
# title appears with or without diacritics, with أ/إ/آ written as bare ا,
# with ى for ي, and with decorative tatweel. Normalising these first means
# the score measures whether the MODEL READ THE BOOK, not whether two people
# typed it the same way.
_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_PUNCT = re.compile(r"[()\[\]{}«»\"'،,.:;/\\\-–—_|?!]+")


def normalize(text: str | None) -> str:
    if not text:
        return ""
    t = _DIACRITICS.sub("", str(text))
    t = (t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
           .replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي"))
    t = _PUNCT.sub(" ", t)
    return " ".join(t.split())


def tokens(text: str) -> set[str]:
    # "أو" (or) and "في" (in) show up as connective filler in one variant of
    # a title and not the other, so they're dropped rather than counted as
    # disagreement.
    stop = {"او", "في", "من", "علي", "ال"}
    return {w for w in normalize(text).split() if w and w not in stop}


def classify(read: str | None, truth: str) -> tuple[str, float]:
    """-> (verdict, coverage). Verdicts mirror the team's verdict_*.csv
    template: y / partial / n, plus 'no_read' when the model declined."""
    if not read:
        return "no_read", 0.0
    a, b = tokens(read), tokens(truth)
    if not a or not b:
        return "no_read", 0.0
    inter = len(a & b)
    jaccard = inter / len(a | b)
    coverage = inter / min(len(a), len(b))
    if jaccard >= 0.8:
        return "y", coverage
    # The whole of the shorter title is present in the longer one: the model
    # read the work correctly but dropped a volume marker or subtitle
    # (e.g. "الأم" for "الأم (الجزء الأول)"). Right book, incomplete answer.
    if coverage >= 0.7:
        return "partial", coverage
    return "n", coverage


# ------------------------------------------------------------------ input --
def load_bulk() -> list[dict]:
    text = io.open(BULK, encoding="utf-8").read()
    blocks = re.findall(r"=== (\S+\.jpg).*?===\s*(\{.*?\n\})", text, re.S)
    out = []
    for filename, payload in blocks:
        d = json.loads(payload)
        out.append({
            "photo": filename,
            "title": d.get("title"),
            "confidence": d.get("confidence") or 0.0,
            "ocr_latency_s": d.get("ocr_latency_s"),
            "pipeline_latency_s": d.get("pipeline_latency_s"),
            "fps": d.get("fps"),
            "reason": d.get("reason_if_unclear"),
        })
    return out


def load_truth() -> dict[str, dict]:
    entries = json.load(io.open(MANIFEST, encoding="utf-8"))
    return {e["source_photo"]: e for e in entries if e.get("source_photo")}


# ------------------------------------------------------------------- main --
def main() -> int:
    if not BULK.exists() or not MANIFEST.exists():
        print(f"missing input:\n  {BULK}\n  {MANIFEST}", file=sys.stderr)
        return 1

    scans, truth = load_bulk(), load_truth()
    rows, unscorable = [], []
    for s in scans:
        t = truth.get(s["photo"])
        if not t:
            continue
        row = {
            **s,
            "qr_id": t["id"],
            "truth_title": t.get("title_ar"),
            "truth_verified": bool(t.get("title_verified")),
            "accepted": s["confidence"] >= CONF_GATE,
        }
        # Five manifest rows carry the placeholder "عنوان غير مؤكد" ("title
        # not confirmed") with title_verified = false. There is no right
        # answer to compare against, so they're held out of the denominator
        # entirely — scoring them as wrong would understate accuracy by
        # blaming the model for a gap in the ground truth.
        if not row["truth_verified"]:
            row["verdict"], row["coverage"] = "unscorable", 0.0
            unscorable.append(row)
        else:
            row["verdict"], cov = classify(s["title"], t["title_ar"])
            row["coverage"] = round(cov, 3)
            rows.append(row)

    if not rows:
        print("no photos matched between the bulk run and the manifest", file=sys.stderr)
        return 1

    n = len(rows)
    count = lambda **kw: sum(1 for r in rows if all(r[k] == v for k, v in kw.items()))
    pct = lambda k: f"{100 * k / n:5.1f}%"

    read = [r for r in rows if r["verdict"] != "no_read"]
    correct = count(verdict="y")
    partial = count(verdict="partial")
    wrong = count(verdict="n")
    noread = count(verdict="no_read")

    print(f"\nOCR TITLE ACCURACY  —  {n} scorable photos "
          f"({len(unscorable)} held out, manifest title not verified)")
    print("=" * 66)
    print(f"  correct (y)        {correct:3d}   {pct(correct)}")
    print(f"  partial            {partial:3d}   {pct(partial)}   right work, dropped volume/subtitle")
    print(f"  wrong (n)          {wrong:3d}   {pct(wrong)}")
    print(f"  no read            {noread:3d}   {pct(noread)}   model declined rather than guess")
    print(f"  {'-' * 62}")
    print(f"  correct or partial {correct + partial:3d}   {pct(correct + partial)}")
    if read:
        print(f"  accuracy when it did answer: "
              f"{100 * (correct + partial) / len(read):.1f}%  ({correct + partial}/{len(read)})")

    # Does the confidence gate actually earn its place? If accepted reads are
    # mostly right and rejected ones mostly wrong, the threshold is doing
    # real work rather than just discarding data.
    acc = [r for r in rows if r["accepted"]]
    rej = [r for r in rows if not r["accepted"]]
    print(f"\nCONFIDENCE GATE (MIN_SCAN_CONFIDENCE = {CONF_GATE})")
    print("=" * 66)
    for label, group in (("accepted", acc), ("rejected", rej)):
        if not group:
            continue
        good = sum(1 for r in group if r["verdict"] in ("y", "partial"))
        print(f"  {label:9s} {len(group):3d} scans   "
              f"{100 * good / len(group):5.1f}% correct-or-partial  ({good}/{len(group)})")
    if acc:
        bad = [r for r in acc if r["verdict"] == "n"]
        print(f"  confident but wrong: {len(bad)} "
              f"({100 * len(bad) / len(acc):.1f}% of accepted) — the dangerous case")

    lat = [r["pipeline_latency_s"] for r in rows if r["pipeline_latency_s"]]
    fps = [r["fps"] for r in rows if r["fps"]]
    if lat:
        print(f"\nSPEED (for the fps half of 9.1)")
        print("=" * 66)
        print(f"  pipeline latency   median {statistics.median(lat):5.1f} s   "
              f"min {min(lat):.1f}   max {max(lat):.1f}")
        print(f"  effective fps      median {statistics.median(fps):5.3f}     "
              f"min {min(fps):.3f}   max {max(fps):.3f}")
        print("  (QR decode, which replaced this on the identity path, is ~0.157 s / 6.4 fps)")

    with io.open(OUT_CSV, "w", encoding="utf-8-sig", newline="") as f:
        rows = rows + unscorable
        w = csv.DictWriter(f, fieldnames=[
            "photo", "qr_id", "verdict", "coverage", "confidence", "accepted",
            "title", "truth_title", "truth_verified", "pipeline_latency_s", "fps", "reason",
        ])
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r["verdict"], -r["confidence"])):
            w.writerow({k: r.get(k) for k in w.fieldnames})
    print(f"\nper-photo results -> {OUT_CSV.relative_to(ROOT)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
