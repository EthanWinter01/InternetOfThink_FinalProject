"""Run from code/raspberry:  python -m unittest discover -s tests -t . -v"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# decision_engine imports the anthropic-backed OCR and the requests-backed DB module,
# which a dev machine may not have. Only title selection is tested here, so stub them.
for name in ("requests", "anthropic"):
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = types.ModuleType(name)
_pipeline = types.ModuleType("vision.pipeline")
_pipeline.scan_frame = _pipeline.read_cover_title = _pipeline.research_cover = lambda *a, **k: None
sys.modules.setdefault("vision.pipeline", _pipeline)

import config  # noqa: E402
import decision_engine as de  # noqa: E402

NO_COVER = {"quad": None, "clipped": True, "score": 0.1, "skew_deg": 0.0}


def img(v):
    return np.full((8, 8, 3), v, np.uint8)


def cand(v, tilt, score):
    return {"frame": img(v), "info": {**NO_COVER, "score": score}, "tilt_cmd": tilt, "tilt_measured": tilt - 2.0}


class TitleFrameTests(unittest.TestCase):
    def setUp(self):
        self.reads = []
        p = mock.patch.object(de, "_save_title_frame", lambda image: None)
        p.start(); self.addCleanup(p.stop)

    def ocr(self, *results):
        it = iter(results)

        def fake(image):
            self.reads.append(int(image[0, 0, 0]))
            return next(it)
        return mock.patch.object(de, "read_cover_title", fake)

    def test_confident_first_read_stops_at_one_paid_call(self):
        frames = lambda: [cand(10, 10, 0.9), cand(20, 0, 0.5)]
        with self.ocr({"title": "A", "confidence": 0.9}):
            best, meta, tried = de._read_title_best(img(99), frames)
        self.assertEqual((best["title"], tried, self.reads), ("A", 1, [10]))
        self.assertEqual(meta["tilt_cmd"], 10)

    def test_low_confidence_tries_the_next_frame_and_keeps_the_better_read(self):
        frames = lambda: [cand(10, 10, 0.9), cand(20, 0, 0.5), cand(30, -10, 0.4)]
        with self.ocr({"title": "weak", "confidence": 0.3}, {"title": "good", "confidence": 0.8}):
            best, meta, tried = de._read_title_best(img(99), frames)
        self.assertEqual((best["title"], tried, self.reads), ("good", 2, [10, 20]))
        self.assertEqual(meta["tilt_cmd"], 0)

    def test_never_more_than_two_paid_reads(self):
        frames = lambda: [cand(10, 10, 0.9), cand(20, 0, 0.5), cand(30, -10, 0.4)]
        with self.ocr({"title": None, "confidence": 0.1}, {"title": None, "confidence": 0.2}, {"title": "x", "confidence": 0.9}):
            best, _, tried = de._read_title_best(img(99), frames)
        self.assertEqual((tried, len(self.reads)), (2, 2))
        self.assertEqual(best["confidence"], 0.2)

    def test_no_provider_reads_the_qr_frame_like_before(self):
        with self.ocr({"title": "A", "confidence": 0.9}):
            best, meta, tried = de._read_title_best(img(99), None)
        self.assertEqual((tried, self.reads, meta["tilt_cmd"]), (1, [99], None))

    def test_a_failing_provider_falls_back_to_the_qr_frame(self):
        def boom():
            raise RuntimeError("camera busy")
        with self.ocr({"title": "A", "confidence": 0.9}):
            best, _, tried = de._read_title_best(img(99), boom)
        self.assertEqual((tried, self.reads), (1, [99]))

    def test_rich_mode_style_pick_returns_the_best_scored_frame_first(self):
        frames = lambda: [cand(10, 10, 0.9), cand(20, 0, 0.5)]
        picked = de._pick_title_frame(img(99), frames)
        self.assertEqual(int(picked[0][0][0, 0, 0]), 10)


if __name__ == "__main__":
    unittest.main()
