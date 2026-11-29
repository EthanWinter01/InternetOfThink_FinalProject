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
    headers = {
        "apikey": config.SUPABASE_SERVICE_KEY,
        "Authorization": f"Bearer {config.SUPABASE_SERVICE_KEY}",
        "Content-Type": "application/json",
    }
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


def insert_scan_event(**fields) -> int | None:
    """Records one camera trigger. Returns the new row's id so a background
    title check can PATCH it later. Nulls are dropped so the table's own
    defaults apply."""
    if not enabled():
        return None
    payload = {k: v for k, v in fields.items() if v is not None}
    response = requests.post(
        _url("scan_event"),
        headers=_headers({"Prefer": "return=representation"}),
        json=payload,
        timeout=TIMEOUT_S,
    )
    response.raise_for_status()
    rows = response.json()
    return rows[0]["id"] if rows else None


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
