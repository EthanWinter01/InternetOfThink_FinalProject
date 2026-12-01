"""Is a book on the plate? — decided from the ultrasonic distance, not the PIR.

A PIR only sees a warm body moving; a book resting on the plate is invisible to
it. So the HC-SR04, fixed over the plate, decides, with time conditions that
make it hard to fool:

    EMPTY ──book-like for 0.6 s──▶ SETTLING ──still for 1.0 s──▶ SCANNING
      ▲                                                              │
      │                                                  scan_finished()
      └──── back at the floor for 1.5 s ◀──────────── PRESENT ◀──────┘

  * A reading only counts if it lies in a plausibility window around the
    calibrated empty-plate distance B: B-90 mm … B+10 mm. The sensor's wide
    cone sometimes catches a nearby wall or wire and reports ~35 mm instead of
    ~363 mm; that is outside the window, so it is ignored — it neither makes a
    book appear nor makes one vanish.
  * "Book-like" = at least ENTER mm closer than B. "Floor" = within EXIT mm of
    B. ENTER > EXIT is hysteresis, so a reading wobbling at the edge can't flicker.
  * It scans once per book: after the scan nothing fires until the plate has
    been seen empty again (or the distance steps by CHANGE mm, i.e. a different
    stack replaced it without the plate ever clearing).
  * While the hand is still moving the readings spread; the scan waits until
    they are within SPREAD mm for SETTLE seconds — about 1.6–2.5 s after the
    book lands.

Pure Python with an injectable clock, so every one of those rules is unit-tested
(tests/test_presence_logic.py) without a sensor.
"""
from __future__ import annotations
import json
import statistics
import time
from collections import deque
from pathlib import Path

EMPTY, SETTLING, SCANNING, PRESENT = "empty", "settling", "scanning", "present"
WAITING_PIR = "waiting_pir"   # a book has settled, but nobody was seen arriving recently (see PirGate)


class PirGate:
    """The PIR's job in the scan decision: "did a person recently arrive?".

    A PIR cannot see a book, but a book is put there by a person. So a settled book
    only gets scanned if the PIR saw someone ARRIVE (rising edge, nobody -> someone)
    within the last `window_s` seconds. The window is long on purpose (default 5 min,
    set from the Admin tab, 1-10 min): people often stand around a while after placing
    a book, and a short window would refuse a real one.

    It also tells the gateway whether the PIR has been quiet for a moment, so a scan
    can wait for the hand to leave the picture — but that wait always has a time limit
    (the PIR is noisy), see allows_hand_clear().
    """

    def __init__(self, now=time.monotonic):
        self._now = now
        self.present = False
        self._known = False            # has any PIR state been seen yet?
        self._last_arrival = None      # monotonic time of the last rising edge
        self._low_since = None         # when the PIR last went (or started) low

    def update(self, present: bool) -> bool:
        """Feed the PIR state. Returns True on a rising edge (an arrival)."""
        t = self._now()
        present = bool(present)
        # The ESP32 repeats its current state every 10 s, so only a low -> high change is an
        # arrival, and the very first message (nothing known before it) is not one.
        rising = present and self._known and not self.present
        if rising:
            self._last_arrival = t
        if present:
            self._low_since = None
        elif self.present or not self._known:
            self._low_since = t
        self.present = present
        self._known = True
        return rising

    def last_arrival_age_s(self):
        return None if self._last_arrival is None else self._now() - self._last_arrival

    def allows(self, window_s: float) -> bool:
        age = self.last_arrival_age_s()
        return age is not None and age <= window_s

    def quiet_for_s(self) -> float:
        """How long the PIR has been low (0 while it is high)."""
        if self.present or self._low_since is None:
            return 0.0
        return self._now() - self._low_since

    def snapshot(self, window_s: float) -> dict:
        age = self.last_arrival_age_s()
        return {"window_s": window_s, "present": self.present,
                "last_arrival_age_s": None if age is None else round(age, 1), "allows": self.allows(window_s)}


class BookDetector:
    def __init__(
        self, baseline_mm: float, *,
        enter_mm: float = 8.0, exit_mm: float = 4.0,
        max_book_mm: float = 90.0, above_tol_mm: float = 10.0,
        placed_hold_s: float = 0.6, settle_s: float = 1.0, settle_spread_mm: float = 3.0,
        rearm_empty_s: float = 1.5, change_mm: float = 12.0,
        calibrated: bool = False, now=time.monotonic,
    ):
        self.baseline_mm = float(baseline_mm)
        self.calibrated = calibrated
        self.enter_mm, self.exit_mm = enter_mm, exit_mm
        self.max_book_mm, self.above_tol_mm = max_book_mm, above_tol_mm
        self.placed_hold_s, self.settle_s, self.settle_spread_mm = placed_hold_s, settle_s, settle_spread_mm
        self.rearm_empty_s, self.change_mm = rearm_empty_s, change_mm
        self._now = now
        self._recent: deque = deque(maxlen=30)          # (t, d) valid readings, for filtered_mm()
        self._valid_hist: deque = deque(maxlen=50)      # was each recent feed() a valid reading?
        self.reset()

    # ---- control ---------------------------------------------------------
    def reset(self) -> None:
        """Back to EMPTY with all timers cleared (system lock, calibration)."""
        self.state = EMPTY
        self._cand_since = None
        self._buf: list = []
        self._empty_since = None
        self._change_since = None
        self._settled_mm = None
        self._last_scanned_mm = None

    def set_baseline(self, baseline_mm: float, calibrated: bool = True) -> None:
        self.baseline_mm = float(baseline_mm)
        self.calibrated = calibrated
        self.reset()

    def hold_for_pir(self) -> None:
        """The detector said "settled" but the PIR gate refused: wait. The book still
        has to stay: if the plate empties meanwhile, feed() returns to EMPTY."""
        if self.state == SCANNING:
            self.state = WAITING_PIR
            self._empty_since = None

    def release(self) -> bool:
        """The gate now allows it: WAITING_PIR -> SCANNING. The caller starts the scan."""
        if self.state == WAITING_PIR:
            self.state = SCANNING
            return True
        return False

    def scan_finished(self) -> None:
        """The scan the detector asked for is over (any outcome)."""
        if self.state == SCANNING:
            self.state = PRESENT
            self._empty_since = None
            self._change_since = None

    # ---- readings --------------------------------------------------------
    def is_valid(self, d) -> bool:
        return d is not None and self.baseline_mm - self.max_book_mm <= d <= self.baseline_mm + self.above_tol_mm

    def feed(self, d_mm) -> str | None:
        """One distance reading (mm, or None for 'no echo'). Returns an event the
        caller should act on, or None:
          "placed"   a book-like distance has held — settling begins (log only)
          "settled"  it is still — START A SCAN NOW
          "cancelled" it left again before it settled (log only)
          "removed"  the plate has been empty long enough — re-armed (log only)
        Call this every ~100 ms; timers are driven by the clock, not by reading count."""
        t = self._now()
        valid = self.is_valid(d_mm)
        self._valid_hist.append(valid)
        if valid:
            self._recent.append((t, d_mm))
        b = self.baseline_mm
        book_like = valid and d_mm <= b - self.enter_mm
        floor_like = valid and d_mm >= b - self.exit_mm

        if self.state == EMPTY:
            if book_like:
                if self._cand_since is None:
                    self._cand_since = t
                if t - self._cand_since >= self.placed_hold_s:
                    self._begin_settling(t)
                    return "placed"
            elif floor_like:
                self._cand_since = None      # clear evidence of an empty plate; a bad reading is not
            return None

        if self.state == SETTLING:
            if floor_like:
                self.state = EMPTY
                self._cand_since = None
                self._buf = []
                return "cancelled"
            if valid:
                self._buf.append((t, d_mm))
            self._buf = [(ts, d) for ts, d in self._buf if t - ts <= self.settle_s + 0.25]
            if valid and self._buf and t - self._buf[0][0] >= self.settle_s:
                ds = [d for _, d in self._buf]
                if max(ds) - min(ds) <= self.settle_spread_mm and statistics.median(ds) <= b - self.enter_mm:
                    med = statistics.median(ds)
                    if self._last_scanned_mm is not None and abs(med - self._last_scanned_mm) < self.change_mm:
                        # A hand waved over the same book: it is the same stack, don't scan it twice.
                        self.state = PRESENT
                        self._settled_mm = self._last_scanned_mm
                        return None
                    self.state = SCANNING
                    self._settled_mm = self._last_scanned_mm = med
                    return "settled"
            return None

        if self.state == PRESENT:
            if floor_like:
                if self._empty_since is None:
                    self._empty_since = t
                if t - self._empty_since >= self.rearm_empty_s:
                    self.state = EMPTY
                    self._cand_since = None
                    self._empty_since = None
                    self._change_since = None
                    self._last_scanned_mm = None
                    return "removed"
            elif valid:
                self._empty_since = None
                if self._settled_mm is not None and abs(d_mm - self._settled_mm) >= self.change_mm:
                    if self._change_since is None:
                        self._change_since = t
                    if t - self._change_since >= self.placed_hold_s:
                        self._begin_settling(t)
                        return "placed"
                else:
                    self._change_since = None
            return None

        if self.state == WAITING_PIR:
            # Waiting for the PIR gate. The book is only "gone" after the plate has been
            # seen empty for the same time as after a scan; then everything re-arms.
            if floor_like:
                if self._empty_since is None:
                    self._empty_since = t
                if t - self._empty_since >= self.rearm_empty_s:
                    self.state = EMPTY
                    self._cand_since = None
                    self._empty_since = None
                    self._last_scanned_mm = None
                    return "removed"
            elif valid:
                self._empty_since = None
            return None

        return None   # SCANNING: ignore readings until scan_finished()

    def _begin_settling(self, t) -> None:
        self.state = SETTLING
        self._buf = []
        self._cand_since = None
        self._change_since = None

    # ---- read-outs -------------------------------------------------------
    def filtered_mm(self, max_age_s: float = 1.5):
        """Median of the valid readings from the last max_age_s, or None."""
        t = self._now()
        ds = [d for ts, d in self._recent if t - ts <= max_age_s]
        return statistics.median(ds) if ds else None

    def thickness_mm(self):
        f = self.filtered_mm()
        return None if f is None else max(0.0, self.baseline_mm - f)

    def snapshot(self) -> dict:
        h = self._valid_hist
        return {
            "state": self.state, "baseline_mm": round(self.baseline_mm, 1), "calibrated": self.calibrated,
            "filtered_mm": None if self.filtered_mm() is None else round(self.filtered_mm(), 1),
            "thickness_mm": None if self.thickness_mm() is None else round(self.thickness_mm(), 1),
            "settled_mm": None if self._settled_mm is None else round(self._settled_mm, 1),
            "valid_ratio": round(sum(h) / len(h), 2) if h else None,
            "enter_mm": self.enter_mm, "exit_mm": self.exit_mm,
        }


# ---------------------------------------------------------------------------
# Empty-plate calibration
# ---------------------------------------------------------------------------

def calibrate(samples, *, min_valid: int = 30, band_mm: float = 15.0, max_spread_mm: float = 6.0,
              min_valid_frac: float = 0.8) -> dict:
    """Decide the empty-plate distance from a burst of readings (None = no echo).
    Returns {"ok": True, "baseline_mm", "spread_mm", "valid", "total"} or
    {"ok": False, "reason", ...}. It refuses unless the readings are clean: if the
    sensor flips between a near echo and the floor, a baseline would be a lie."""
    got = [d for d in samples if d is not None]
    total = len(samples)
    if len(got) < min_valid:
        return {"ok": False, "reason": f"only {len(got)} usable readings (need {min_valid}) — no echo: wiring, or nothing in range", "valid": len(got), "total": total}
    med = statistics.median(got)
    kept = [d for d in got if abs(d - med) <= band_mm]
    frac = len(kept) / total
    # An even split between two distances puts the median between them, where
    # nothing lies: that is the most unstable case of all, not an error.
    spread = (max(kept) - min(kept)) if kept else float("inf")
    out = {"valid": len(kept), "total": total, "spread_mm": round(spread, 1) if kept else None, "median_mm": round(med, 1)}
    if frac < min_valid_frac:
        return {"ok": False, "reason": f"readings are unstable: only {round(frac * 100)}% fall within ±{band_mm:.0f} mm of {med:.0f} mm — the beam is catching something off-axis; shroud the sensor or clear the plate", **out}
    if spread > max_spread_mm:
        return {"ok": False, "reason": f"readings wander by {spread:.1f} mm (limit {max_spread_mm:.0f}) — is something moving over the plate?", **out}
    return {"ok": True, "baseline_mm": round(statistics.median(kept), 1), **out}


def load_baseline(path: Path):
    """The saved empty-plate distance, or None."""
    try:
        v = float(json.loads(Path(path).read_text(encoding="utf-8"))["baseline_mm"])
        return v if v > 0 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_baseline(path: Path, result: dict) -> None:
    Path(path).write_text(json.dumps({"baseline_mm": result["baseline_mm"], "spread_mm": result.get("spread_mm"),
                                      "samples": result.get("valid"), "saved_at": time.time()}, indent=2), encoding="utf-8")
