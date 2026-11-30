"""Run from code/raspberry:  python -m unittest discover -s tests -t . -v"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from status_board import FRESH, StatusBoard  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class StatusBoardTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.board = StatusBoard(now=self.clock)

    def test_never_seen(self):
        self.assertEqual(self.board.state("camera"), "never")
        self.assertIsNone(self.board.age("camera"))

    def test_fresh_then_stale(self):
        self.board.mark("camera")
        self.assertEqual(self.board.state("camera"), "ok")
        self.clock.t += FRESH["camera"] + 0.1
        self.assertEqual(self.board.state("camera"), "stale")

    def test_payload_is_kept_and_snapshot_lists_every_known_part(self):
        self.board.mark("mpu", {"tilt_deg": 12.5})
        snap = self.board.snapshot()
        self.assertEqual(snap["parts"]["mpu"]["last"], {"tilt_deg": 12.5})
        for key in FRESH:
            self.assertIn(key, snap["parts"])
        self.assertEqual(snap["parts"]["node_light"]["state"], "never")

    def test_counts_and_summary(self):
        self.board.mark("camera")
        self.board.count("hcsr04_no_echo")
        self.board.count("hcsr04_no_echo")
        line = self.board.summary_line()
        self.assertIn("camera=ok", line)
        self.assertIn("node_light=never", line)
        self.assertIn("hcsr04_no_echo=2", line)

    def test_last_scan_is_stamped(self):
        self.board.set_last_scan({"outcome": "unreadable"})
        self.assertEqual(self.board.snapshot()["last_scan"]["outcome"], "unreadable")
        self.assertEqual(self.board.snapshot()["last_scan"]["at"], 1000.0)

    def test_last_returns_a_copy_or_none(self):
        self.assertIsNone(self.board.last("node_actuator_state"))
        self.board.mark("node_actuator_state", {"tilt": 12})
        got = self.board.last("node_actuator_state")
        self.assertEqual(got, {"tilt": 12})
        got["tilt"] = 99
        self.assertEqual(self.board.last("node_actuator_state"), {"tilt": 12})

    def test_snapshot_does_not_expose_internal_state(self):
        self.board.mark("mpu", {"a": 1})
        snap = self.board.snapshot()
        snap["parts"]["mpu"]["last"]["a"] = 99
        self.assertEqual(self.board.snapshot()["parts"]["mpu"]["last"]["a"], 1)


if __name__ == "__main__":
    unittest.main()
