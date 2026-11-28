"""Implements the borrow/return/fine flow exactly as specified in
Scehema+workflow.pdf, and is the one place that decides whether the
return gate opens (req. #8 — image processing changing system behavior).

Known simplification: there's no patron-identity sensor anymore (NFC was
ruled out — see the design doc's decisions log), so `name_borrow` has to
be supplied by whoever calls handle_scan() for a borrow (e.g. a name
typed into the webapp). A camera-triggered scan with no name_borrow is
treated as a return-only event, which matches this project's actual
focus ("book check-in").
"""
from __future__ import annotations
import re
import logging
from datetime import datetime

import config
import mqtt_topics
from db import db
from vision.catalog import find_by_title

log = logging.getLogger("decision_engine")


def slugify_title(title: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", title.strip().lower()).strip("-")
    return f"AUTO-{slug[:40]}" if slug else "AUTO-UNKNOWN"


def resolve_bookid(vision_result: dict) -> str:
    """Tagged books use the printed code directly. Untagged books first
    check the catalog (if one's loaded) for an exact title match, using
    the collection's own stable id — only falling back to a slug of the
    OCR'd title when there's no catalog or no match, so repeat scans of
    the same book keep landing on the same row until it gets a tag."""
    if vision_result.get("tagged") and vision_result.get("book_id"):
        return vision_result["book_id"].strip()
    title = vision_result.get("title") or "untitled"
    catalog_entry = find_by_title(title)
    if catalog_entry:
        return catalog_entry["id"]
    return slugify_title(title)


def compute_fine(duedate_iso: str, now: datetime | None = None) -> float:
    now = now or datetime.now()
    duedate = datetime.fromisoformat(duedate_iso)
    overdue_days = (now.date() - duedate.date()).days
    if overdue_days <= 0:
        return 0.0
    return overdue_days * config.FINE_PER_DAY_THB


def _publish_gate_open(mqttc) -> None:
    """Only ever publishes "open" — the ESP32 self-closes the latch after
    GATE_OPEN_DURATION_MS, so there's no "closed" command to send, and no
    risk of a stray "closed" message slamming a gate that's mid-open for
    an unrelated scan."""
    if mqttc is None:
        return
    mqttc.publish(
        mqtt_topics.ACTUATOR_CMD,
        {"gate": "open", "ts": datetime.now().timestamp()},
        qos=1,
    )


def handle_scan(mqttc, vision_result: dict, thickness_mm: float | None,
                 name_borrow: str | None = None) -> dict:
    """One call per camera trigger. Mirrors the PDF flowchart:
    not found -> register; available -> borrow (if a name was given);
    checkout -> return, with the fine branch if overdue.

    The gate command is published only AFTER the transaction commits
    (never from inside the `with` block) — otherwise a commit failure
    could leave the gate opened for a return the DB never recorded."""
    bookid = resolve_bookid(vision_result)
    should_open_gate = False

    with db.session() as conn:
        book = db.get_book(conn, bookid)

        if book is None:
            db.insert_book(conn, bookid, vision_result.get("title"), thickness_mm)
            outcome = {"action": "registered_new", "bookid": bookid, "book_status": "available"}

        elif book["book_status"] == "available":
            if not name_borrow:
                outcome = {"action": "available_no_borrower", "bookid": bookid}
            else:
                borrow_id = db.create_borrow(conn, bookid, name_borrow)
                db.set_book_status(conn, bookid, "checkout")
                outcome = {"action": "borrow_started", "bookid": bookid, "borrow_id": borrow_id}

        else:
            # book_status == "checkout" -> this scan is a return
            open_borrow = db.get_open_borrow(conn, bookid)
            if open_borrow is None:
                outcome = {"action": "checkout_no_open_loan", "bookid": bookid}
            else:
                fine = compute_fine(open_borrow["duedate"])
                if fine <= 0:
                    db.close_borrow(conn, open_borrow["borrow_id"], fine_thb=0)
                    db.set_book_status(conn, bookid, "available")
                    should_open_gate = True
                    outcome = {
                        "action": "return_ok", "bookid": bookid,
                        "borrow_id": open_borrow["borrow_id"], "fine": 0,
                    }
                else:
                    # Store the quoted fine on the still-open loan so the
                    # dashboard can show + later close against this exact
                    # number, instead of silently staying at 0 until paid.
                    db.set_borrow_fine(conn, open_borrow["borrow_id"], fine)
                    outcome = {
                        "action": "return_awaiting_payment", "bookid": bookid,
                        "borrow_id": open_borrow["borrow_id"], "fine": fine,
                    }

    if should_open_gate:
        _publish_gate_open(mqttc)
    return outcome


def confirm_fine_paid(mqttc, borrow_id: int) -> dict:
    """Webapp calls this once a librarian marks an overdue fine as paid —
    only then does the gate open for that return. Closes against the
    fine quoted at return time (set_borrow_fine, above), not a value
    recomputed now — so a payment made a day later still matches what
    the patron was told."""
    with db.session() as conn:
        row = conn.execute(
            "SELECT * FROM borrow WHERE borrow_id = ?", (borrow_id,)
        ).fetchone()
        if row is None or row["borrow_status"] != "open":
            return {"action": "noop"}
        fine = row["fine"] if row["fine"] and row["fine"] > 0 else compute_fine(row["duedate"])
        if fine <= 0:
            # Defense in depth: the dashboard only shows "Mark paid" for
            # fine > 0 rows, but this also stops a direct, unauthenticated
            # API/MQTT call from force-closing a loan that was never overdue.
            return {"action": "not_overdue", "borrow_id": borrow_id}
        db.close_borrow(conn, borrow_id, fine_thb=fine)
        db.set_book_status(conn, row["bookid"], "available")
    _publish_gate_open(mqttc)
    return {"action": "return_closed_after_fine", "borrow_id": borrow_id, "fine": fine}
