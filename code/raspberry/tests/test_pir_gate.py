"""Run from code/raspberry:  python -m unittest discover -s tests -t . -v"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from presence_logic import EMPTY, SCANNING, WAITING_PIR, BookDetector, PirGate  # noqa: E402
from tests.test_presence_logic import B, Clock, rig, run, seconds  # noqa: E402

BOOK = B - 30.0


class PirGateTests(unittest.TestCase):
    def gate(self):
        c = Clock()
        return PirGate(now=c), c

    def test_nothing_seen_means_no_scan(self):
        g, _ = self.gate()
        self.assertFalse(g.allows(300))
        self.assertIsNone(g.last_arrival_age_s())

    def test_first_message_is_not_an_arrival_but_a_later_rising_edge_is(self):
        g, c = self.gate()
        self.assertFalse(g.update(True))           # board was already high when we started listening
        self.assertFalse(g.allows(300))
        c.t += 5
        g.update(False)
        c.t += 5
        self.assertTrue(g.update(True))            # nobody -> someone
        self.assertTrue(g.allows(300))

    def test_heartbeat_repeats_are_not_arrivals(self):
        g, c = self.gate()
        g.update(False)
        c.t += 1
        g.update(True)
        c.t += 10
        self.assertFalse(g.update(True))           # the 10 s re-publish of "present"
        self.assertAlmostEqual(g.last_arrival_age_s(), 10, delta=0.01)

    def test_arrival_expires_after_the_window_and_the_window_is_adjustable(self):
        g, c = self.gate()
        g.update(False); c.t += 1; g.update(True); g.update(False)
        c.t += 200
        self.assertTrue(g.allows(300))
        self.assertFalse(g.allows(120))            # admin shortened the window to 2 min
        c.t += 150                                  # now 350 s old
        self.assertFalse(g.allows(300))
        self.assertTrue(g.allows(600))             # ... or lengthened it to 10 min

    def test_quiet_time_counts_from_when_it_went_low_and_is_zero_while_high(self):
        g, c = self.gate()
        g.update(False); c.t += 1
        g.update(True)
        self.assertEqual(g.quiet_for_s(), 0.0)
        c.t += 3
        g.update(False)
        c.t += 2.5
        self.assertAlmostEqual(g.quiet_for_s(), 2.5, delta=0.01)


class WaitingForPirTests(unittest.TestCase):
    def settle(self, det, c):
        events = run(det, c, seconds(4, BOOK))
        self.assertIn("settled", [e for _, e in events])
        self.assertEqual(det.state, SCANNING)

    def test_hold_and_release_then_the_scan_happens_once(self):
        det, c = rig()
        self.settle(det, c)
        det.hold_for_pir()
        self.assertEqual(det.state, WAITING_PIR)
        self.assertEqual(run(det, c, seconds(10, BOOK)), [])     # nothing fires while waiting
        self.assertTrue(det.release())
        self.assertEqual(det.state, SCANNING)
        self.assertFalse(det.release())                          # a second release does nothing
        det.scan_finished()
        self.assertEqual(run(det, c, seconds(10, BOOK)), [])     # same book: not scanned twice

    def test_book_taken_away_while_waiting_returns_to_empty(self):
        det, c = rig()
        self.settle(det, c)
        det.hold_for_pir()
        events = run(det, c, seconds(3, B))
        self.assertIn("removed", [e for _, e in events])
        self.assertEqual(det.state, EMPTY)
        self.assertFalse(det.release())                          # nothing to scan any more

    def test_a_noisy_reading_does_not_clear_the_wait(self):
        det, c = rig()
        self.settle(det, c)
        det.hold_for_pir()
        run(det, c, [35.0] * 30)                                 # wall/wire echo: outside the window, ignored
        self.assertEqual(det.state, WAITING_PIR)


if __name__ == "__main__":
    unittest.main()
