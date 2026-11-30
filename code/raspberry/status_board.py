"""A small, thread-safe notice board of "when did each part last prove it works".

The gateway's threads (camera, sensor poll, MQTT handlers, scans) call the
mark_* methods; GET /api/status turns the board into JSON, and a one-line
summary goes into the journal every minute. That gives anyone — the website,
the selftest, Claude over SSH — one place to ask "is it all working?"
without poking each device.

Pure Python on purpose: no cv2/flask/GPIO imports, so it is unit-testable on
a laptop (see code/raspberry/tests/test_status_board.py).
"""
from __future__ import annotations
import threading
import time

# Staleness limits (seconds): older than this and a part is reported "stale".
FRESH = {
    "camera": 3.0,           # frame_reader runs ~25 fps
    "mpu": 5.0,              # polled every 1 s
    "hcsr04": 10.0,          # only a reading when an echo came back
    "node_light": 8.0,       # ESP32 publishes every 2 s
    "node_presence": 25.0,   # heartbeat every 10 s
    "node_actuator_state": 25.0,
    "node_status": 25.0,
}


class StatusBoard:
    def __init__(self, now=time.time):
        self._now = now
        self._lock = threading.Lock()
        self._started = now()
        self._seen: dict[str, float] = {}
        self._data: dict[str, dict] = {}
        self._counts: dict[str, int] = {}
        self.last_scan: dict | None = None

    # ---- writers -----------------------------------------------------
    def mark(self, key: str, data: dict | None = None) -> None:
        with self._lock:
            self._seen[key] = self._now()
            if data is not None:
                self._data[key] = data

    def count(self, key: str) -> None:
        with self._lock:
            self._counts[key] = self._counts.get(key, 0) + 1

    def set_last_scan(self, summary: dict) -> None:
        with self._lock:
            self.last_scan = {**summary, "at": self._now()}

    # ---- readers -----------------------------------------------------
    def last(self, key: str) -> dict | None:
        """A copy of the newest payload stored under `key`, or None."""
        with self._lock:
            d = self._data.get(key)
            return dict(d) if d is not None else None

    def age(self, key: str) -> float | None:
        with self._lock:
            t = self._seen.get(key)
        return None if t is None else round(self._now() - t, 2)

    def state(self, key: str) -> str:
        """"ok" (fresh), "stale" (seen, but too long ago) or "never"."""
        a = self.age(key)
        if a is None:
            return "never"
        return "ok" if a <= FRESH.get(key, 10.0) else "stale"

    def snapshot(self, extra: dict | None = None) -> dict:
        with self._lock:
            keys = list(self._seen)
            data = {k: dict(v) for k, v in self._data.items()}
            counts = dict(self._counts)
            last_scan = dict(self.last_scan) if self.last_scan else None
        parts = {}
        for key in sorted(set(keys) | set(FRESH)):
            parts[key] = {"state": self.state(key), "age_s": self.age(key), "last": data.get(key)}
        out = {
            "time": self._now(),
            "uptime_s": round(self._now() - self._started, 1),
            "parts": parts,
            "counts": counts,
            "last_scan": last_scan,
        }
        if extra:
            out.update(extra)
        return out

    def summary_line(self) -> str:
        """One journal line: 'camera=ok mpu=ok hcsr04=stale node_light=never ...'"""
        bits = [f"{k}={self.state(k)}" for k in FRESH]
        with self._lock:
            counts = dict(self._counts)
        no_echo = counts.get("hcsr04_no_echo", 0)
        if no_echo:
            bits.append(f"hcsr04_no_echo={no_echo}")
        return "health: " + " ".join(bits)
