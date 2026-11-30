"""Run from code/raspberry:  python -m unittest discover -s tests -t . -v"""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sensors.mpu6050_sensor import MPU6050Sensor, wrap180  # noqa: E402

M = MPU6050Sensor.__new__(MPU6050Sensor)    # tilt_deg needs no I2C hardware


def reading(a_deg, plane="xz", az_floor=0.0):
    """Gravity (1 g) swung to angle a_deg within the given plane."""
    a = math.radians(a_deg)
    if plane == "xz":
        return {"ax": math.sin(a), "ay": 0.0, "az": math.cos(a)}
    if plane == "yz":
        return {"ax": 0.0, "ay": math.sin(a), "az": math.cos(a)}
    return {"ax": math.cos(a), "ay": math.sin(a), "az": az_floor}      # "xy": board mounted on its side


class TiltTests(unittest.TestCase):
    def test_level_mount_each_plane(self):
        for plane in ("xz", "yz"):
            for a in (-30, -10, 0, 12, 30):
                self.assertAlmostEqual(M.tilt_deg(reading(a, plane), axis=plane), a, places=6, msg=f"{plane} {a}")

    def test_board_mounted_on_its_side_is_still_linear(self):
        """The real rig: gravity lies in the x-y plane (az ~ 0.09). The old formula
        compressed a 24 deg swing to ~10 deg; atan2 in the right plane does not."""
        for a in (-150, -135, -120):
            self.assertAlmostEqual(M.tilt_deg(reading(a, "xy", 0.0), axis="xy"), a, places=6)
        swing = M.tilt_deg(reading(-128, "xy"), axis="xy") - M.tilt_deg(reading(-152, "xy"), axis="xy")
        self.assertAlmostEqual(swing, 24.0, places=6)

    def test_vertical_mount_in_xz_is_linear_too(self):
        # gravity mostly along -x and slightly -z: board standing up, rotating about y
        lo = M.tilt_deg(reading(-100, "xz"), axis="xz")
        hi = M.tilt_deg(reading(-76, "xz"), axis="xz")
        self.assertAlmostEqual(hi - lo, 24.0, places=6)

    def test_legacy_axis_names(self):
        r = reading(17, "xz")
        self.assertAlmostEqual(M.tilt_deg(r, axis="x"), M.tilt_deg(r, axis="xz"))
        r = reading(17, "yz")
        self.assertAlmostEqual(M.tilt_deg(r, axis="y"), M.tilt_deg(r, axis="yz"))

    def test_sign_and_offset_make_level_read_zero(self):
        level_raw = -139.6
        r = reading(level_raw, "xy")
        self.assertAlmostEqual(M.tilt_deg(r, axis="xy", sign=1, offset_deg=-level_raw), 0.0, places=6)
        # inverted mount: raw angle falls as the plane tilts up
        up = reading(level_raw - 20, "xy")
        self.assertAlmostEqual(M.tilt_deg(up, axis="xy", sign=-1, offset_deg=level_raw), 20.0, places=6)

    def test_result_is_wrapped(self):
        self.assertAlmostEqual(M.tilt_deg(reading(170, "xy"), axis="xy", offset_deg=20), -170.0, places=6)

    def test_wrap180(self):
        self.assertEqual(wrap180(0), 0)
        self.assertEqual(wrap180(190), -170)
        self.assertEqual(wrap180(-190), 170)
        self.assertEqual(wrap180(360), 0)
        self.assertEqual(wrap180(180), -180)

    def test_unknown_plane_is_an_error_not_a_silent_zero(self):
        with self.assertRaises(KeyError):
            M.tilt_deg(reading(5), axis="zz")


if __name__ == "__main__":
    unittest.main()
