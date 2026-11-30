"""Run from code/raspberry:  python -m unittest discover -s tests -t . -v"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from presence_logic import EMPTY, PRESENT, SCANNING, SETTLING, BookDetector, calibrate, load_baseline, save_baseline  # noqa: E402

B = 363.0     # empty-plate distance measured on the real rig


class Clock:
    t = 100.0
    def __call__(self): return self.t


def rig(**kw):
    c = Clock()
    return BookDetector(B, now=c, calibrated=True, **kw), c


def run(det, clock, readings, dt=0.1):
    """Feed readings 100 ms apart; return [(seconds_since_start, event)]."""
    t0, out = clock.t, []
    for d in readings:
        clock.t += dt
        ev = det.feed(d)
        if ev:
            out.append((round(clock.t - t0, 1), ev))
    return out


def seconds(s, d, dt=0.1):
    return [d] * round(s / dt)


class BookDetectorTests(unittest.TestCase):
    def test_empty_plate_does_nothing(self):
        det, c = rig()
        self.assertEqual(run(det, c, seconds(10, 363)), [])
        self.assertEqual(det.state, EMPTY)

    def test_book_placed_then_still_scans_once(self):
        det, c = rig()
        ev = run(det, c, seconds(1, 363) + seconds(5, 313))      # a 50 mm book lands
        names = [e for _, e in ev]
        self.assertEqual(names, ["placed", "settled"])           # exactly one scan request
        t_settled = dict((e, t) for t, e in ev)["settled"]
        self.assertTrue(1.5 <= t_settled - 1.0 <= 2.8, f"settled {t_settled - 1.0:.1f}s after landing")
        self.assertEqual(det.state, SCANNING)

    def test_no_second_scan_while_the_book_stays(self):
        det, c = rig()
        run(det, c, seconds(5, 313))
        det.scan_finished()
        self.assertEqual(det.state, PRESENT)
        self.assertEqual(run(det, c, seconds(120, 313)), [])      # two minutes of the same book

    def test_removal_rearms_and_next_book_scans(self):
        det, c = rig()
        run(det, c, seconds(5, 313)); det.scan_finished()
        ev = run(det, c, seconds(3, 363))                         # book lifted away
        self.assertEqual([e for _, e in ev], ["removed"])
        ev = run(det, c, seconds(5, 330))                         # a different book
        self.assertIn("settled", [e for _, e in ev])

    def test_near_echo_flips_are_ignored(self):
        """The 'swiping': the sensor sometimes reports ~35 mm instead of ~363 mm."""
        det, c = rig()
        flicker = ([363] * 3 + [35, 36, 35] + [363] * 4) * 30
        self.assertEqual(run(det, c, flicker), [])
        self.assertEqual(det.state, EMPTY)

    def test_near_echo_flips_do_not_cancel_a_real_book(self):
        det, c = rig()
        book_with_noise = ([313] * 7 + [35, 35, 36]) * 8
        self.assertIn("settled", [e for _, e in run(det, c, book_with_noise)])

    def test_far_outliers_are_ignored(self):
        det, c = rig()
        self.assertEqual(run(det, c, ([363] * 8 + [900, 1200]) * 20), [])

    def test_thin_object_below_the_threshold_never_triggers(self):
        det, c = rig()
        self.assertEqual(run(det, c, seconds(30, 358)), [])      # 5 mm: a sheet/cover, not a book

    def test_a_20mm_book_does_trigger(self):
        det, c = rig()
        self.assertIn("settled", [e for _, e in run(det, c, seconds(4, 343))])

    def test_hand_waving_over_the_plate_does_not_scan(self):
        det, c = rig()
        wave = []
        for i in range(60):                                       # distance sweeping 250..330 mm
            wave += [250 + (i * 7) % 80] * 2
        self.assertNotIn("settled", [e for _, e in run(det, c, wave)])   # never still long enough
        self.assertEqual(det.state, SETTLING)

    def test_scan_waits_for_the_hand_to_leave(self):
        det, c = rig()
        hand_settling = [330, 322, 318, 316, 314, 313] + [313] * 3 + [312, 313] * 20
        ev = run(det, c, hand_settling)
        self.assertEqual([e for _, e in ev][-1], "settled")
        self.assertGreater(dict((e, t) for t, e in ev)["settled"], 1.5)

    def test_unsettled_readings_never_scan_but_do_not_crash(self):
        det, c = rig()
        jitter = [300 + (i * 13) % 40 for i in range(400)]        # 300..340, never within 3 mm
        self.assertNotIn("settled", [e for _, e in run(det, c, jitter)])
        self.assertEqual(det.state, SETTLING)

    def test_cancelled_if_the_book_is_lifted_before_settling(self):
        det, c = rig()
        ev = run(det, c, seconds(1.0, 313) + seconds(2, 363))
        self.assertEqual([e for _, e in ev], ["placed", "cancelled"])
        self.assertEqual(det.state, EMPTY)

    def test_none_readings_are_ignored(self):
        det, c = rig()
        mixed = ([313, None, 313, None, 313]) * 20
        self.assertIn("settled", [e for _, e in run(det, c, mixed)])

    def test_swapping_books_without_clearing_the_plate_scans_again(self):
        det, c = rig()
        run(det, c, seconds(5, 313)); det.scan_finished()         # 50 mm book scanned
        ev = run(det, c, seconds(6, 283))                         # a 80 mm book replaces it directly
        self.assertEqual([e for _, e in ev][-1], "settled")

    def test_same_book_after_a_hand_wave_is_not_rescanned(self):
        det, c = rig()
        run(det, c, seconds(5, 313)); det.scan_finished()
        ev = run(det, c, seconds(1.5, 290) + seconds(5, 313))     # hand 23 mm above it, then away
        self.assertNotIn("settled", [e for _, e in ev])
        self.assertEqual(det.state, PRESENT)

    def test_reset_clears_everything(self):
        det, c = rig()
        run(det, c, seconds(5, 313))
        det.reset()
        self.assertEqual(det.state, EMPTY)
        self.assertIn("settled", [e for _, e in run(det, c, seconds(5, 313))])

    def test_readouts(self):
        det, c = rig()
        run(det, c, seconds(2, 313))
        self.assertAlmostEqual(det.filtered_mm(), 313)
        self.assertAlmostEqual(det.thickness_mm(), 50)
        s = det.snapshot()
        self.assertEqual(s["baseline_mm"], 363.0)
        self.assertTrue(s["calibrated"])
        self.assertEqual(s["valid_ratio"], 1.0)

    def test_thickness_is_none_without_valid_readings(self):
        det, c = rig()
        run(det, c, [None] * 10)
        self.assertIsNone(det.thickness_mm())


class CalibrationTests(unittest.TestCase):
    def test_clean_empty_plate(self):
        r = calibrate([363.0, 363.2, 362.9, 363.4] * 25)
        self.assertTrue(r["ok"], r)
        self.assertAlmostEqual(r["baseline_mm"], 363.1, delta=0.4)

    def test_refuses_when_the_sensor_flips_between_near_echo_and_floor(self):
        r = calibrate([363, 363, 35, 363, 35, 35, 363, 36] * 12)
        self.assertFalse(r["ok"])
        self.assertIn("unstable", r["reason"])

    def test_refuses_with_too_few_readings(self):
        r = calibrate([363.0] * 5 + [None] * 90)
        self.assertFalse(r["ok"])
        self.assertIn("usable", r["reason"])

    def test_refuses_when_readings_wander(self):
        r = calibrate([350 + (i % 14) for i in range(100)])
        self.assertFalse(r["ok"])
        self.assertIn("wander", r["reason"])

    def test_baseline_file_roundtrip(self):
        import tempfile
        p = Path(tempfile.mkdtemp()) / "calibration.json"
        self.assertIsNone(load_baseline(p))
        save_baseline(p, {"baseline_mm": 363.1, "spread_mm": 0.8, "valid": 95})
        self.assertEqual(load_baseline(p), 363.1)
        p.write_text("not json")
        self.assertIsNone(load_baseline(p))


if __name__ == "__main__":
    unittest.main()
