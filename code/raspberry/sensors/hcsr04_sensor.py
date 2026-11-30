"""HC-SR04 ultrasonic distance sensor over two GPIO pins (BCM numbering).

Wiring (see code/README.md pin map):
  VCC -> Pi 5 pin 2 (5V)   TRIG -> GPIO23 (pin 16)   ECHO -> GPIO24 (pin 18)   GND -> pin 20

ECHO is a 5V output from the sensor; the Pi's GPIO inputs are only
3.3V-tolerant, so ECHO MUST go through a voltage divider (e.g. 1k
in series, then 2k to GND, tapped between them into GPIO24) before
reaching the Pi — skipping this risks damaging the GPIO pin permanently.
TRIG is fine driven directly at 3.3V; HC-SR04 accepts that as a valid
trigger high.

Needs: gpiozero (ships with Raspberry Pi OS). Only importable on the Pi
itself — it needs real GPIO hardware, so this module is not run on the
Windows dev machine.

Bench-tested with ECHO left unconnected (ahead of the box wiring being
finished): gpiozero's own DistanceSensor.distance blocked for well over
15s per call instead of timing out — a real hang, not a slow read. A
loose wire or a dead sensor on the actual kiosk would hit the exact same
case, so read_mm() can't call it directly: a dedicated thread owns the
sensor and keeps calling it, however long that takes, while read_mm()
always returns instantly from the last cached value (None until the
first good read ever lands).
"""
from __future__ import annotations
import threading
import time


class HCSR04Sensor:
    def __init__(self, trigger_pin: int = 23, echo_pin: int = 24, max_distance_m: float = 2.0):
        from gpiozero import DistanceSensor

        # queue_len=5 smooths the sensor's own flaky single-pulse reads
        # (HC-SR04 is noisier than the VL53L1X it replaced) without lagging
        # far behind a book actually being placed on the plate.
        self._sensor = DistanceSensor(
            echo=echo_pin, trigger=trigger_pin, max_distance=max_distance_m, queue_len=5,
        )
        self._lock = threading.Lock()
        self._latest_mm: float | None = None
        self._stop = False
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def _poll_loop(self) -> None:
        while not self._stop:
            try:
                mm = self._sensor.distance * 1000.0
            except Exception:
                mm = None
            with self._lock:
                self._latest_mm = mm
            # gpiozero hands back its cached median instantly when it is healthy, so
            # without a pause this loop spins a whole CPU core for nothing. 20 Hz is
            # faster than the 10 Hz the book detector samples at.
            time.sleep(0.05)

    def read_mm(self) -> float | None:
        """Always returns immediately — the last value the background
        thread managed to read, or None before the first one lands."""
        with self._lock:
            return self._latest_mm

    def close(self):
        self._stop = True
        self._sensor.close()


def thickness_from_range(baseline_mm: float, measured_mm: float) -> float:
    """Book thickness = the plate's known empty-range minus the range with
    a book on it. Clamped to 0 so sensor noise never reports a negative
    thickness."""
    return max(0.0, baseline_mm - measured_mm)
