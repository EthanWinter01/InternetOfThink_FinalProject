"""Turns one camera trigger into one scan_event row. That is the whole job.

The borrow/return/fine transaction moved into Postgres functions (see
code/supabase/schema.sql) that the website calls AFTER a human confirms, so
there is exactly one place a loan can change — and the Pi is no longer one
of them. A scan on its own now changes no state at all, which is what makes
a misread recoverable instead of destructive.

What's left here is identification and reporting:
  QR unreadable        -> bookid null, raw_qr null   -> kiosk screen A
  QR decoded, unknown  -> bookid null, raw_qr set    -> kiosk screen B (register)
  QR decoded, known    -> bookid set                 -> kiosk screen C/D/E

scan_event.bookid is a foreign key, so an unrecognised QR value can only be
carried in raw_qr — which is also exactly how the website tells screen A
("no code") apart from screen B ("a code we don't know yet").
"""
from __future__ import annotations
import difflib
import logging
import threading

import cv2

import config
from db import supabase_rest
from vision import cover_frame
from vision.pipeline import scan_frame, read_cover_title, research_cover

log = logging.getLogger("decision_engine")

# One background title check at a time. A second trigger while one is still
# running skips verification rather than stacking up paid API calls.
_verify_lock = threading.Lock()


def _normalize(text: str) -> str:
    return " ".join(str(text).split())


# How much of the shorter title must appear verbatim inside the longer one
# before the two count as the same book. Measured on real pairs: titles that
# ARE the same book scored 0.76-1.00, titles that are genuinely different
# scored 0.25-0.60, so 0.70 sits in the gap. Calibrated on a small sample —
# widen it if the dashboard starts showing false mismatches.
TITLE_MATCH_COVERAGE = 0.70


def _titles_disagree(read_title: str, expected_title: str) -> bool:
    """Only a CLEAR disagreement counts — this raises a warning a human has
    to triage, so a false alarm has a real cost.

    Compares how much of the SHORTER title appears verbatim in the longer
    one, rather than overall similarity. Overall similarity cannot do this
    job: two lessons from the bench photos pull it in opposite directions.

      1. Claude often reads a short title and drops the trailing volume
         marker — "الأم" for a cover catalogued as "الأم (الجزء الأول)".
         Similarity scores that pair at just 0.36, so a similarity floor
         high enough to be useful would flag it as a mismatch.
      2. Classical titles share opening words. "صحيح البخاري" vs "صحيح
         مسلم" are different books but score 0.57; "فتح الباري" vs "فتح
         المجيد" score 0.70. A floor low enough to accept case 1 waves
         these straight through.

    Containment separates both cleanly, because in case 1 the whole short
    title reappears, while in case 2 only the shared first word does.
    """
    a, b = _normalize(read_title), _normalize(expected_title)
    if not a or not b:
        return False

    matcher = difflib.SequenceMatcher(None, a, b)
    longest = matcher.find_longest_match(0, len(a), 0, len(b)).size
    coverage = longest / min(len(a), len(b))
    return coverage < TITLE_MATCH_COVERAGE


def _verify_title_in_background(frame_bgr, event_id: int | None, expected_title: str | None) -> None:
    """Runs AFTER the kiosk screen is already up, so the patron never waits
    on it. Its only output is an annotation on the scan event for the
    dashboard — it can't block or reverse anything.

    This matters because the QR card is loose, not glued: nothing physical
    stops the wrong card ending up on the wrong book, and this is the check
    that notices."""
    if event_id is None or not config.VERIFY_TITLES:
        return

    def run():
        if not _verify_lock.acquire(blocking=False):
            log.debug("a title verification is already running — skipping this one")
            return
        try:
            ocr = read_cover_title(frame_bgr)
            fields = {
                "ocr_title": ocr["title"],
                "ocr_confidence": ocr["confidence"],
            }
            if (
                ocr["title"]
                and expected_title
                and ocr["confidence"] >= config.MIN_SCAN_CONFIDENCE
                and _titles_disagree(ocr["title"], expected_title)
            ):
                fields["note"] = "title_mismatch"
                log.warning(
                    "title mismatch on scan %s: QR says %r, cover reads %r",
                    event_id, expected_title, ocr["title"],
                )
            supabase_rest.update_scan_event(event_id, **fields)
        except Exception:
            log.exception("background title verification failed — scan itself is unaffected")
        finally:
            _verify_lock.release()

    threading.Thread(target=run, daemon=True).start()


def _save_title_frame(image) -> None:
    """Keep the frame that went to OCR so the framing can be looked at afterwards.
    Debug aid only: never lets a disk problem affect the scan."""
    try:
        config.TITLE_FRAME_PATH.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(config.TITLE_FRAME_PATH), image, [cv2.IMWRITE_JPEG_QUALITY, 85])
    except Exception:
        log.debug("could not save the title frame", exc_info=True)


def _pick_title_frame(frame_bgr, title_frames):
    """Frames to read the title from, best first, each straightened: [(image, meta)].
    meta = {"tilt_cmd", "tilt_measured", "score"}. With no provider (or if it fails)
    the QR frame itself is the only candidate, which is the old behaviour."""
    cands = []
    if title_frames is not None:
        try:
            cands = list(title_frames() or [])
        except Exception:
            log.exception("could not collect title frames — reading the QR frame instead")
    if not cands:
        return [(frame_bgr, {"tilt_cmd": None, "tilt_measured": None, "score": None})]
    return [(cover_frame.straighten(c["frame"], c["info"]),
             {"tilt_cmd": c["tilt_cmd"], "tilt_measured": c["tilt_measured"], "score": c["info"]["score"]})
            for c in cands]


def _read_title_best(frame_bgr, title_frames):
    """OCR the best-scored frame; if the read is not confident, try the next-best one.
    AT MOST TWO paid reads. Returns (ocr_result, meta, frames_tried).

    Each attempt is its own try/except: without this, a failure on the SECOND
    frame would raise past a perfectly good first result and discard it --
    the caller's outer try/except would then fall back to an empty title even
    though a usable one was already in hand."""
    cands = _pick_title_frame(frame_bgr, title_frames)
    best, best_meta, tried = None, None, 0
    for image, meta in cands[:2]:
        try:
            ocr = read_cover_title(image)
        except Exception:
            log.exception("a title read failed (tilt %s) — trying the next frame if there is one",
                          meta.get("tilt_cmd"))
            tried += 1
            continue
        tried += 1
        if best is None or (ocr.get("confidence") or 0.0) > (best.get("confidence") or 0.0):
            best, best_meta = ocr, meta
            _save_title_frame(image)
        if (ocr.get("confidence") or 0.0) >= config.MIN_SCAN_CONFIDENCE and ocr.get("title"):
            break
    if best is None:
        raise RuntimeError(f"all {tried} title read(s) failed — see the exception(s) above")
    return best, best_meta, tried


def _handle_unknown_qr(frame_bgr, scan: dict, bookid: str,
                       thickness_mm: float | None, title_frames=None) -> dict:
    """Register-a-new-copy path, in whichever depth the operator selected.

    basic — one cover read. Title and confidence only, ~3s.
    rich  — the same read, corroborated online, returning author, publisher,
            a confidence per field and a URL behind each. ~30s. Measured to
            raise title confidence (+0.12 mean, never lower) and to name 3
            in 20 covers that basic mode could not name at all; the cost is
            ~$0.19 a call, which is why it is opt-in.

    The research blob goes on the SCAN, not on a book row — at this moment
    the copy does not exist yet. The website renders it for confirmation and
    passes the confirmed values to register_copy().
    """
    mode = supabase_rest.get_research_mode()

    if mode == "rich":
        # Write the scan BEFORE researching, not after. Research takes ~30s,
        # and inserting afterwards would leave the kiosk on its idle screen
        # for that whole time and then snap straight to a filled-in form --
        # the patron gets no acknowledgement that their book was even seen.
        # So: insert immediately so the screen reacts at QR speed, then PATCH
        # the record in when it arrives. The website listens for that update.
        event_id = supabase_rest.insert_scan_event(
            raw_qr=bookid,
            thickness_mm=thickness_mm,
            note="researching",
        )

        # research_cover() always returns its own safe "blank" record on
        # failure (timeout, refusal, malformed response) -- it never raises.
        # The one thing in this branch that CAN still throw is the PATCH
        # below: a Supabase network blip here, previously unguarded, left
        # the row stuck at note="researching" forever, since nothing else
        # was ever going to write to it again. The kiosk's "still
        # searching" screen (keyed on exactly that note) would then hang
        # indefinitely with no way to recover short of a human editing the
        # row by hand.
        # Rich mode researches ONE frame (it is the ~$0.19 call): the best-scored one.
        best_image, best_meta = _pick_title_frame(frame_bgr, title_frames)[0]
        _save_title_frame(best_image)
        record = research_cover(best_image)
        title_field = record["title"]
        try:
            supabase_rest.update_scan_event(
                event_id,
                # ocr_title/ocr_confidence stay populated in rich mode too, so the
                # dashboard, the title-mismatch check and the 9.1 scorer keep
                # working against one field regardless of mode.
                ocr_title=title_field["value"],
                ocr_confidence=title_field["confidence"],
                research=record,
                note="unknown_qr",
            )
        except Exception:
            log.exception("could not save the researched record for scan %s — "
                           "unsticking it with a plain unknown_qr note so the "
                           "kiosk falls back to manual entry instead of hanging",
                           event_id)
            try:
                supabase_rest.update_scan_event(event_id, note="unknown_qr")
            except Exception:
                log.exception("could not even unstick scan %s — it will stay on "
                               "the researching screen until a human intervenes",
                               event_id)
        log.info("scan -> unknown QR %r, researched %r (%d searches, %.0fs)",
                 bookid, title_field["value"], record["searches"],
                 record["research_latency_s"])
        return {**scan, "outcome": "unknown_qr", "scan_event_id": event_id,
                "thickness_mm": thickness_mm, "research_mode": "rich",
                "ocr_title": title_field["value"],
                "ocr_confidence": title_field["confidence"],
                "title_tilt": best_meta["tilt_cmd"], "title_score": best_meta["score"],
                "ocr_latency_s": record["research_latency_s"]}

    # Unlike research_cover(), read_cover_title() has no internal try/except --
    # a Claude timeout/5xx here used to propagate all the way up to
    # gateway_app.py's broad catch-all, which never writes a scan_event at
    # all. On this, the default registration path, that meant a single API
    # hiccup made the whole scan vanish: no row, no kiosk feedback, nothing
    # for the patron or operator to act on or even notice. Caught here
    # instead, so a failed read still produces screen B with an empty,
    # manually-fillable title box -- exactly what an unreadable cover
    # already looks like to the kiosk.
    try:
        ocr, title_meta, tried = _read_title_best(frame_bgr, title_frames)
    except Exception:
        log.exception("cover read failed for unknown QR %r — registering "
                      "with no suggested title", bookid)
        ocr = {"title": None, "confidence": 0.0, "title_th": None, "title_en": None,
               "meaning_th": None, "meaning_en": None, "ocr_latency_s": None}
        title_meta, tried = {"tilt_cmd": None, "score": None}, 0

    event_id = supabase_rest.insert_scan_event(
        raw_qr=bookid,
        ocr_title=ocr["title"],
        ocr_title_th=ocr.get("title_th"),
        ocr_title_en=ocr.get("title_en"),
        ocr_meaning_th=ocr.get("meaning_th"),
        ocr_meaning_en=ocr.get("meaning_en"),
        ocr_confidence=ocr["confidence"],
        thickness_mm=thickness_mm,
        note="unknown_qr",
    )
    log.info("scan -> unknown QR %r, suggested title %r (TH %r, EN %r; means %r) from tilt %s, %d read(s)",
             bookid, ocr["title"], ocr.get("title_th"), ocr.get("title_en"), ocr.get("meaning_en"),
             title_meta["tilt_cmd"], tried)
    return {**scan, "outcome": "unknown_qr", "scan_event_id": event_id,
            "thickness_mm": thickness_mm, "research_mode": "basic",
            "title_tilt": title_meta["tilt_cmd"], "title_score": title_meta["score"], "title_frames_tried": tried,
            "ocr_title": ocr["title"], "ocr_confidence": ocr["confidence"],
            "ocr_title_th": ocr.get("title_th"), "ocr_title_en": ocr.get("title_en"),
            "ocr_meaning_th": ocr.get("meaning_th"), "ocr_meaning_en": ocr.get("meaning_en"),
            "ocr_latency_s": ocr.get("ocr_latency_s")}


def handle_scan(frame_bgr, thickness_mm: float | None, title_frames=None) -> dict:
    """One call per camera trigger. Returns a summary dict that the caller
    publishes to MQTT for InfluxDB.

    title_frames: optional callable returning candidate frames for reading the TITLE
    (gateway_app.collect_title_candidates). The QR frame is often crooked or cropped,
    so for a code we don't know yet the title is read from the best of several frames
    instead. Known copies keep the fast path (config.TITLE_SWEEP_ON_KNOWN to change)."""
    scan = scan_frame(frame_bgr)
    bookid = scan["bookid"]

    # --- No readable code: ask the patron to reposition. Nothing written. ---
    if bookid is None:
        event_id = supabase_rest.insert_scan_event(
            thickness_mm=thickness_mm,
            note=scan["qr_reason"],
        )
        return {**scan, "outcome": "unreadable", "scan_event_id": event_id,
                "thickness_mm": thickness_mm}

    # get_book() returns None both for "no such copy" and "Supabase isn't
    # configured". Those must not be conflated: treating the second as a new
    # copy would fire a paid OCR call on every single scan during local dev.
    if not supabase_rest.enabled():
        log.info("scan -> %s, but Supabase is not configured — nothing recorded", bookid)
        return {**scan, "outcome": "no_database", "thickness_mm": thickness_mm}

    book = supabase_rest.get_book(bookid)

    # --- A code we don't know yet: we need a title NOW, so pay for the read. ---
    #
    # This is the ONLY branch that reads a cover synchronously, and so the
    # only one where rich mode's ~30s is affordable: a registration already
    # waits on a human typing, where a borrow waits on nobody. The operator
    # chooses the depth from the website; basic is the default and the
    # fallback for anything unexpected.
    if book is None:
        return _handle_unknown_qr(frame_bgr, scan, bookid, thickness_mm, title_frames)

    # --- Known copy: the fast path. No API call before the screen appears. ---
    event_id = supabase_rest.insert_scan_event(
        bookid=bookid,
        raw_qr=bookid,
        thickness_mm=thickness_mm,
    )
    log.info("scan -> %s (%s) in %.0f ms", bookid, book.get("book_status"),
             scan["scan_latency_s"] * 1000)

    verify_image = frame_bgr
    if config.TITLE_SWEEP_ON_KNOWN and title_frames is not None and config.VERIFY_TITLES:
        verify_image = _pick_title_frame(frame_bgr, title_frames)[0][0]
    _verify_title_in_background(verify_image, event_id, book.get("title"))

    return {**scan, "outcome": "known", "scan_event_id": event_id,
            "thickness_mm": thickness_mm, "book_status": book.get("book_status")}
