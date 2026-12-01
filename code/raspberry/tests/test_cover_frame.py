import unittest

import cv2
import numpy as np

from vision import cover_frame as cf


def _scene(angle_deg=0.0, size=(720, 1280), cover=(420, 560), center=None, blur=0):
    """Dark plate with a light 'cover' (text-like lines on it) rotated by angle_deg."""
    h, w = size
    img = np.full((h, w, 3), 55, np.uint8)
    cw, ch = cover
    cx, cy = center or (w // 2, h // 2)
    rect = ((cx, cy), (cw, ch), angle_deg)
    box = cv2.boxPoints(rect).astype(np.int32)
    cv2.fillConvexPoly(img, box, (225, 215, 235))
    for i in range(8):                                    # text-like strokes, rotated with the cover
        y = -ch // 2 + 40 + i * (ch - 80) // 8
        p1 = np.array([-cw // 2 + 40, y], float)
        p2 = np.array([cw // 2 - 40, y], float)
        r = np.radians(angle_deg)
        rot = np.array([[np.cos(r), -np.sin(r)], [np.sin(r), np.cos(r)]])
        a, b = (rot @ p1 + [cx, cy]).astype(int), (rot @ p2 + [cx, cy]).astype(int)
        cv2.line(img, tuple(a), tuple(b), (30, 30, 30), 5)
    if blur:
        img = cv2.GaussianBlur(img, (0, 0), blur)
    return img


class CoverFrame(unittest.TestCase):
    def test_finds_a_tilted_cover_and_its_skew(self):
        info = cf.analyze(_scene(angle_deg=12))
        self.assertIsNotNone(info["quad"])
        self.assertFalse(info["clipped"])
        self.assertAlmostEqual(abs(info["skew_deg"]), 12, delta=3)

    def test_straighten_makes_the_cover_upright_and_the_right_shape(self):
        img = _scene(angle_deg=15, cover=(420, 560))
        out = cf.straighten(img)
        self.assertAlmostEqual(out.shape[1] / out.shape[0], 420 / 560, delta=0.08)
        self.assertLess(abs(cf.analyze(out)["skew_deg"]), 3)

    def test_a_cover_running_off_the_frame_is_marked_clipped(self):
        info = cf.analyze(_scene(center=(640, 600), cover=(500, 700)))
        self.assertTrue(info["clipped"])

    def test_score_prefers_centred_and_sharp_over_clipped_or_blurred(self):
        good = cf.cover_score(_scene(angle_deg=4))
        clipped = cf.cover_score(_scene(center=(640, 600), cover=(500, 700)))
        blurred = cf.cover_score(_scene(angle_deg=4, blur=9))
        self.assertGreater(good, clipped)
        self.assertGreater(good, blurred)

    def test_no_cover_returns_the_frame_unchanged_with_a_low_score(self):
        flat = np.full((720, 1280, 3), 90, np.uint8)
        info = cf.analyze(flat)
        self.assertIsNone(info["quad"])
        self.assertLess(info["score"], 0.15)
        self.assertIs(cf.straighten(flat, info), flat)


if __name__ == "__main__":
    unittest.main()
