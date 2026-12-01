"""Supabase access for the Pi, over plain PostgREST HTTP.

Deliberately NOT the `supabase` Python SDK. The Pi needs exactly three
calls, while the SDK pulls in realtime/auth/storage plus its own httpx
constraint — and anthropic 0.34.2 already pins httpx<0.28 (it passes a
`proxies` kwarg that newer httpx removed). Raw REST keeps the dependency
tree flat and makes failures readable. The website, being JavaScript, can
use supabase-js freely; this restriction is Python-side only.

Uses the SERVICE ROLE key, so it bypasses RLS. That key must never reach a
browser — it lives in raspberry/.env, which is gitignored and chmod 600.

Every call degrades to a no-op with one warning when Supabase isn't
configured yet, so the gateway still boots and streams on a dev machine.
"""
from __future__ import annotations
import logging
from datetime import datetime, timedelta, timezone
import requests

import config

log = logging.getLogger("supabase_rest")

_warned = False
TIMEOUT_S = 8.0


def enabled() -> bool:
    global _warned
    if config.SUPABASE_URL and config.SUPABASE_SERVICE_KEY:
        return True
    if not _warned:
        log.warning(
            "SUPABASE_URL/SUPABASE_SERVICE_KEY not set — scans are not being recorded."
        )
        _warned = True
    return False


def _url(path: str) -> str:
    return f"{config.SUPABASE_URL.rstrip('/')}/rest/v1/{path}"


def _headers(extra: dict | None = None) -> dict:
    key = config.SUPABASE_SERVICE_KEY
    headers = {"apikey": key, "Content-Type": "application/json"}
    # Legacy service_role keys are JWTs and go in Authorization too. The newer
    # "sb_secret_..." keys are NOT JWTs: sent as a Bearer token they are rejected
    # with 403, so they travel in the apikey header only.
    if key.count(".") == 2:
        headers["Authorization"] = f"Bearer {key}"
    if extra:
        headers.update(extra)
    return headers


def get_book(bookid: str) -> dict | None:
    """The registered copy with this QR value, or None if we've never seen it."""
    if not enabled():
        return None
    response = requests.get(
        _url("book"),
        headers=_headers(),
        params={"bookid": f"eq.{bookid}", "select": "*", "limit": "1"},
        timeout=TIMEOUT_S,
    )
    response.raise_for_status()
    rows = response.json()
    return rows[0] if rows else None


def get_research_mode() -> str:
    """Which cover-reading path registration should use: "basic" or "rich".

    The operator flips this from the website, so it is read fresh rather
    than cached — a toggle that takes effect "in a minute or two" would read
    as broken. That costs one small request, and only on registration of an
    unknown copy.

    Anything unexpected — unset, unreachable, a value we don't recognise —
    falls back to "basic". That is the fail-safe direction: rich mode spends
    ~$0.19 and ~30s per call, so an outage must not silently opt into it.
    """
    if not enabled():
        return "basic"
    try:
        response = requests.get(
            _url("app_setting"),
            headers=_headers(),
            params={"key": "eq.research_mode", "select": "value", "limit": "1"},
            timeout=TIMEOUT_S,
        )
        response.raise_for_status()
        rows = response.json()
        value = rows[0]["value"] if rows else None
    except Exception as exc:
        log.warning("could not read research_mode (%s) — using basic", exc)
        return "basic"
    if value not in ("basic", "rich"):
        if value is not None:
            log.warning("unknown research_mode %r — using basic", value)
        return "basic"
    return value


DUPLICATE_WINDOW_S = 60


# The only values decision_engine itself ever writes as a scan's OWN outcome
# marker. "title_mismatch" is deliberately NOT here: _verify_title_in_background
# sets it independently, after the row already exists, and a dedupe-refresh of
# that row must never erase it -- see _pending_scan() below.
OUTCOME_NOTES = {"researching", "unknown_qr"}


def _pending_scan(raw_qr: str | None) -> dict | None:
    """{"id", "note"} of a scan of the same QR that the kiosk has not handled yet
    and that is less than DUPLICATE_WINDOW_S old, else None. Scanning the same book
    again while its first scan is still on screen must not stack a second row. Once
    the kiosk has handled a scan (handled=true) the next scan is a new action (e.g.
    the return after a borrow) and gets its own row. Any lookup failure means "no
    duplicate": recording a scan matters more than de-duplicating it.

    `note` rides along so the caller can tell a scan's OWN stale outcome marker
    (safe to clear once a later scan supersedes it) apart from an annotation a
    different process added afterwards (not safe to clear just because this scan
    didn't ask for one)."""
    if not raw_qr:
        return None
    since = datetime.now(timezone.utc) - timedelta(seconds=DUPLICATE_WINDOW_S)
    try:
        response = requests.get(
            _url("scan_event"),
            headers=_headers(),
            params={"raw_qr": f"eq.{raw_qr}", "handled": "eq.false",
                    "created_at": f"gte.{since.isoformat()}",
                    "select": "id,note", "order": "id.desc", "limit": "1"},
            timeout=TIMEOUT_S,
        )
        response.raise_for_status()
        rows = response.json()
        return rows[0] if rows else None
    except Exception:
        log.warning("duplicate-scan lookup failed — recording the scan anyway", exc_info=True)
        return None


def insert_scan_event(**fields) -> int | None:
    """Records one camera trigger. Returns the new row's id so a background
    title check can PATCH it later. Nulls are dropped so the table's own
    defaults apply."""
    if not enabled():
        return None
    payload = {k: v for k, v in fields.items() if v is not None}
    pending = _pending_scan(payload.get("raw_qr"))
    if pending is not None:
        # The ground truth can have changed since that first row was written --
        # most commonly, the copy got registered in between (scan -> register ->
        # immediately re-scan to test borrowing is a completely normal sequence,
        # well within the 60s window). Reusing the id without refreshing its
        # content left the row's bookid stuck at NULL forever: an already-
        # registered, available book kept showing the "register this copy"
        # screen because THIS scan's correct, resolved bookid was silently
        # discarded in favour of the first scan's stale NULL one.
        #
        # bookid is always set explicitly (even to None): a copy that was known
        # a moment ago but reads as unknown now must have it cleared too, not
        # left showing the previous scan's answer.
        #
        # note is NOT simply copied the same way -- it was, briefly, and that
        # reopened the exact same bug one level down. _verify_title_in_background
        # can PATCH note="title_mismatch" onto this same row, independently and
        # after the fact; if a third scan then deduped onto it while this scan
        # provided no note of its own, it would silently erase that flag --
        # erasing the one existing defense against a QR card on the wrong book.
        # So: a note THIS scan provides always wins; failing that, only an
        # OUTCOME_NOTES value (this scan's own prior placeholder) gets cleared;
        # anything else -- an externally-added annotation -- is left alone.
        refresh = {**payload, "bookid": fields.get("bookid")}
        new_note = fields.get("note")
        if new_note is not None:
            refresh["note"] = new_note
        elif pending.get("note") in OUTCOME_NOTES:
            refresh["note"] = None
        log.info("scan of %s: row %s is still waiting for the kiosk — refreshing it instead of adding a duplicate",
                 payload.get("raw_qr"), pending["id"])
        try:
            update_scan_event(pending["id"], **refresh)
        except Exception:
            log.exception("could not refresh pending scan %s — the kiosk may show a stale screen", pending["id"])
        return pending["id"]
    response = _post_scan_event(payload)
    if response.status_code == 400 and any(k in payload for k in READING_COLUMNS):
        # The reading/translation columns come from migration_title_readings.sql.
        # If it has not been run yet, losing the extras is better than losing the scan.
        log.warning("scan_event has no reading columns yet (run migration_title_readings.sql) "
                    "— saving the scan without them")
        payload = {k: v for k, v in payload.items() if k not in READING_COLUMNS}
        response = _post_scan_event(payload)
    response.raise_for_status()
    rows = response.json()
    return rows[0]["id"] if rows else None


READING_COLUMNS = ("ocr_title_th", "ocr_title_en", "ocr_meaning_th", "ocr_meaning_en")


def _post_scan_event(payload: dict):
    return requests.post(
        _url("scan_event"),
        headers=_headers({"Prefer": "return=representation"}),
        json=payload,
        timeout=TIMEOUT_S,
    )


def insert_telemetry(points: list[dict]) -> None:
    """Downsampled copy of the sensor stream for the dashboard's charts.
    InfluxDB remains the real time-series store; this exists only because
    a backend-less browser page can't query InfluxDB (no CORS in 2.x OSS).

    Takes a list so one request covers a whole polling tick.
    """
    if not points or not enabled():
        return
    response = requests.post(
        _url("telemetry"),
        headers=_headers({"Prefer": "return=minimal"}),
        json=points,
        timeout=TIMEOUT_S,
    )
    response.raise_for_status()


def prune_telemetry(keep_days: int = 7) -> None:
    """Calls the SQL-side pruner so a long-running kiosk doesn't grow the
    display cache without bound."""
    if not enabled():
        return
    response = requests.post(
        _url("rpc/prune_telemetry"),
        headers=_headers(),
        json={"p_keep_days": keep_days},
        timeout=TIMEOUT_S,
    )
    response.raise_for_status()


def update_scan_event(event_id: int | None, **fields) -> None:
    """Used by the background title verification to attach its result to a
    scan the kiosk has usually already acted on."""
    if event_id is None or not enabled():
        return
    response = requests.patch(
        _url("scan_event"),
        headers=_headers({"Prefer": "return=minimal"}),
        params={"id": f"eq.{event_id}"},
        json=fields,
        timeout=TIMEOUT_S,
    )
    response.raise_for_status()
