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
