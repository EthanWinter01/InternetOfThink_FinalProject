"""Does the researched record beat the plain cover read?

Runs the rich path (read cover -> search -> record title/author/publisher
with per-field confidence and sources) over a random sample, then compares
it against the plain-read baseline already captured in bulk_ocr_results.txt.

The question is not "does it produce more fields" -- it obviously does.
It is whether the title the librarian is asked to approve gets more
trustworthy: higher confidence when corroborated, and an honest blank
rather than a guess when it is not.

Run:   python code/eval/batch_research.py [N] [--all]
Out:   code/eval/research_results.json  (+ a summary table on stdout)

Costs roughly $0.18 per photo. The default sample of 20 is about $3.50.
`volume` is deliberately not extracted: that collection keeps volume inside
the title string, and copy_label already covers telling two copies apart.
"""
from __future__ import annotations
import base64
import io
import json
import os
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PICS = ROOT / "resource" / "pic" / "Islamic book in CU library"
BULK = ROOT / "bulk_ocr_results.txt"
OUT = Path(__file__).parent / "research_results.json"

SAMPLE_SIZE = 20
WORKERS = 4          # modest: enough to finish in minutes, gentle on rate limits
SEED = 20261130      # fixed so the sample is reproducible

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / "code" / "raspberry" / ".env")
except ImportError:
    pass

if not os.environ.get("ANTHROPIC_API_KEY"):
    sys.exit("No ANTHROPIC_API_KEY — put it in code/raspberry/.env")

import anthropic  # noqa: E402
import cv2  # noqa: E402

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")

FIELD = {
    "type": ["object", "null"],
    "properties": {
        "value": {"type": ["string", "null"], "description": "The value, or null if not established."},
        "confidence": {"type": "number", "description": "0.0-1.0 for THIS field alone."},
        "source": {"type": "string", "enum": ["cover", "web", "cover+web", "unknown"]},
        "evidence_url": {"type": ["string", "null"]},
        "note": {"type": ["string", "null"], "description": "Why uncertain, or what to check."},
    },
    "required": ["value", "confidence", "source"],
}

TOOL = {
    "name": "record_book",
    "description": "Record what was established about this book, field by field.",
    "input_schema": {
        "type": "object",
        "properties": {
            "title": FIELD, "author": FIELD, "publisher": FIELD,
            "overall_confidence": {"type": "number"},
            "readable": {"type": "boolean"},
            "summary_for_librarian": {"type": "string"},
        },
        "required": ["title", "author", "publisher", "overall_confidence",
                     "readable", "summary_for_librarian"],
    },
}

SYSTEM = (
    "You research library books from a photo of the cover, for a registration "
    "screen a librarian confirms. The librarian does not read Arabic, so your "
    "job is to make the record checkable, not to sound certain.\n"
    "Fill in every field you can and leave the rest null — a partial record is "
    "useful, a guessed one is not. Score each field on its own: a clearly "
    "printed publisher logo can be high confidence on a cover whose title you "
    "can barely read. Mark source as 'cover' for what you read off the book, "
    "'web' for what search told you, 'cover+web' when search corroborated your "
    "reading. Attach evidence_url wherever a page backs the field."
)


def load_baseline() -> dict[str, dict]:
    """Plain-read results from the earlier run, keyed by photo filename."""
    text = io.open(BULK, encoding="utf-8").read()
    out = {}
    for fn, payload in re.findall(r"=== (\S+\.jpg).*?===\s*(\{.*?\n\})", text, re.S):
        d = json.loads(payload)
        out[fn] = {"title": d.get("title"), "confidence": d.get("confidence") or 0.0}
    return out


def encode(path: Path) -> str:
    img = cv2.imread(str(path))
    if img is None:
        raise RuntimeError(f"unreadable image: {path.name}")
    h, w = img.shape[:2]
    scale = 1400 / max(h, w)
    if scale < 1:
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise RuntimeError(f"encode failed: {path.name}")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def research(client: anthropic.Anthropic, path: Path) -> dict:
    t0 = time.monotonic()
    response = client.messages.create(
        model=MODEL, max_tokens=4096, system=SYSTEM,
        tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": 8}, TOOL],
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": encode(path)}},
            {"type": "text", "text":
                "Research this book cover, then call record_book with what you "
                "established. Search the web to corroborate wherever you can."},
        ]}],
    )
    record = next((dict(b.input) for b in response.content
                   if b.type == "tool_use" and b.name == "record_book"), None)
    searches = [b.input.get("query") for b in response.content
                if b.type == "server_tool_use" and b.name == "web_search"]
    return {
        "photo": path.name,
        "record": record,
        "searches": len(searches),
        "latency_s": round(time.monotonic() - t0, 1),
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
    }


def field(rec: dict | None, name: str) -> dict:
    f = (rec or {}).get(name)
    return f if isinstance(f, dict) else {}


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    use_all = "--all" in sys.argv
    n = int(args[0]) if args else SAMPLE_SIZE

    baseline = load_baseline()
    photos = sorted(p for p in PICS.glob("*.jpg") if p.name in baseline)
    if not photos:
        sys.exit("no photos overlap with bulk_ocr_results.txt")

    random.seed(SEED)
    sample = photos if use_all else random.sample(photos, min(n, len(photos)))
    print(f"model   : {MODEL}")
    print(f"sample  : {len(sample)} of {len(photos)} photos (seed {SEED})")
    print(f"est cost: ~${0.18 * len(sample):.2f}\n")

    client = anthropic.Anthropic(timeout=300.0, max_retries=2)
    results, failures = [], []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(research, client, p): p for p in sample}
        for i, fut in enumerate(as_completed(futures), 1):
            p = futures[fut]
            try:
                r = fut.result()
                results.append(r)
                rec = r["record"] or {}
                t = field(rec, "title")
                print(f"[{i:2d}/{len(sample)}] {p.name}  "
                      f"title={t.get('confidence', 0):.2f} "
                      f"searches={r['searches']} {r['latency_s']}s")
            except Exception as e:
                failures.append((p.name, str(e)[:90]))
                print(f"[{i:2d}/{len(sample)}] {p.name}  FAILED: {str(e)[:70]}")

    if not results:
        print("\nevery request failed")
        return 1

    results.sort(key=lambda r: r["photo"])
    io.open(OUT, "w", encoding="utf-8").write(
        json.dumps({"model": MODEL, "seed": SEED, "results": results},
                   ensure_ascii=False, indent=2))

    # ---------------- comparison ----------------
    n_ok = len(results)
    print("\n" + "=" * 78)
    print("PLAIN READ  vs  RESEARCHED RECORD")
    print("=" * 78)
    print(f"{'photo':<26} {'plain':>6} {'rich':>6} {'Δ':>6}  {'author':^7}{'publ':^7} src")
    print("-" * 78)

    deltas, gained_author, gained_pub, with_src, declined = [], 0, 0, 0, 0
    for r in results:
        rec = r["record"] or {}
        base = baseline[r["photo"]]
        t, a, pub = field(rec, "title"), field(rec, "author"), field(rec, "publisher")
        tc = t.get("confidence") or 0.0
        bc = base["confidence"]
        # Only a like-for-like comparison counts: both sides must name a title.
        comparable = bool(t.get("value")) and bool(base["title"])
        if comparable:
            deltas.append(tc - bc)
        if a.get("value"):
            gained_author += 1
        if pub.get("value"):
            gained_pub += 1
        if any(field(rec, k).get("evidence_url") for k in ("title", "author", "publisher")):
            with_src += 1
        if not rec.get("readable", True) or not t.get("value"):
            declined += 1
        d = f"{tc - bc:+.2f}" if comparable else "  —"
        print(f"{r['photo']:<26} {bc:6.2f} {tc:6.2f} {d:>6}  "
              f"{'yes' if a.get('value') else ' - ':^7}{'yes' if pub.get('value') else ' - ':^7} "
              f"{t.get('source', '?')}")

    improved = sum(1 for d in deltas if d > 0.05)
    worse = sum(1 for d in deltas if d < -0.05)
    print("-" * 78)
    print(f"\nTITLE CONFIDENCE (on the {len(deltas)} photos where both named a title)")
    if deltas:
        print(f"  mean change      : {sum(deltas) / len(deltas):+.2f}")
        print(f"  higher than plain: {improved}/{len(deltas)}")
        print(f"  lower than plain : {worse}/{len(deltas)}")

    print(f"\nWHAT THE LIBRARIAN GETS ({n_ok} photos)")
    print(f"  author found        : {gained_author}/{n_ok}")
    print(f"  publisher found     : {gained_pub}/{n_ok}")
    print(f"  at least one source : {with_src}/{n_ok}   <- the checkable ones")
    print(f"  declined to guess   : {declined}/{n_ok}")

    lat = [r["latency_s"] for r in results]
    tok_in = sum(r["input_tokens"] for r in results)
    tok_out = sum(r["output_tokens"] for r in results)
    print(f"\nCOST / SPEED")
    print(f"  latency   median {sorted(lat)[len(lat) // 2]:.0f}s   max {max(lat):.0f}s")
    print(f"  tokens    in={tok_in:,} out={tok_out:,}")
    print(f"  est spend ~${tok_in / 1e6 * 3 + tok_out / 1e6 * 15:.2f} for {n_ok} photos")
    if failures:
        print(f"\n  {len(failures)} failed: " + ", ".join(f for f, _ in failures[:5]))
    print(f"\nfull records -> {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
