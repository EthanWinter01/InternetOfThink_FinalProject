import sys
import types
import unittest
from unittest import mock

try:
    import requests  # noqa: F401
except ImportError:        # dev machines without the Pi's packages
    sys.modules["requests"] = types.ModuleType("requests")

import config
from db import supabase_rest as sr


def _resp(rows):
    r = mock.Mock()
    r.json.return_value = rows
    r.raise_for_status.return_value = None
    return r


class ScanDedupe(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(config, "SUPABASE_URL", "https://x.supabase.co")
        k = mock.patch.object(config, "SUPABASE_SERVICE_KEY", "sb_secret_abc")
        p.start(); k.start()
        self.addCleanup(p.stop); self.addCleanup(k.stop)
        self.get = mock.patch.object(sr.requests, "get", create=True).start()
        self.post = mock.patch.object(sr.requests, "post", create=True).start()
        self.patch = mock.patch.object(sr.requests, "patch", create=True).start()
        self.patch.return_value = _resp([])
        self.addCleanup(mock.patch.stopall)

    def test_same_qr_still_pending_reuses_the_row(self):
        self.get.return_value = _resp([{"id": 17}])
        self.assertEqual(sr.insert_scan_event(raw_qr="CU-1", bookid="CU-1"), 17)
        self.post.assert_not_called()
        params = self.get.call_args.kwargs["params"]
        self.assertEqual(params["raw_qr"], "eq.CU-1")
        self.assertEqual(params["handled"], "eq.false")

    def test_regression_stale_unknown_row_is_refreshed_once_the_copy_is_known(self):
        """The bug a librarian actually hit: book A gets scanned before it is
        registered (bookid=NULL written), then registered, then re-scanned
        within the dedupe window to test borrowing. The second scan correctly
        resolves bookid=CU-1 -- that must reach the row, not be discarded in
        favour of the first scan's stale NULL, or the kiosk keeps showing
        "register this copy" for a book that is already registered."""
        self.get.return_value = _resp([{"id": 17}])
        result = sr.insert_scan_event(raw_qr="CU-1", bookid="CU-1", thickness_mm=12.0)
        self.assertEqual(result, 17)
        self.post.assert_not_called()
        self.patch.assert_called_once()
        self.assertEqual(self.patch.call_args.kwargs["params"], {"id": "eq.17"})
        sent = self.patch.call_args.kwargs["json"]
        self.assertEqual(sent["bookid"], "CU-1")
        self.assertEqual(sent["thickness_mm"], 12.0)

    def test_regression_stale_known_row_is_cleared_if_the_copy_reads_unknown_again(self):
        """The symmetric case: a row already carries a resolved bookid, and the
        very next scan of the same code can't find that copy. The stale
        bookid must be cleared (set to null), not left claiming a match that
        this scan did not make."""
        self.get.return_value = _resp([{"id": 17, "note": None}])
        sr.insert_scan_event(raw_qr="CU-1", note="unknown_qr")
        sent = self.patch.call_args.kwargs["json"]
        self.assertIsNone(sent["bookid"])
        self.assertEqual(sent["note"], "unknown_qr")

    def test_regression_title_mismatch_flag_survives_a_dedupe_refresh(self):
        """The bug one level under the first fix: refreshing a pending row used
        to copy `note` the same blunt way it copies `bookid` -- including
        clobbering it to None whenever the new scan had no note of its own.
        But note has two different writers: decision_engine's own outcome
        marker (safe to clear once superseded) and
        _verify_title_in_background's title_mismatch flag, set independently
        and after the fact on the SAME row. A known-copy scan never passes a
        note at all -- if title_mismatch had just landed, that silent clear
        would erase the one existing defense against a QR card on the wrong
        book. It must survive."""
        self.get.return_value = _resp([{"id": 17, "note": "title_mismatch"}])
        result = sr.insert_scan_event(bookid="CU-1", raw_qr="CU-1", thickness_mm=12.0)
        self.assertEqual(result, 17)
        sent = self.patch.call_args.kwargs["json"]
        self.assertEqual(sent["bookid"], "CU-1")
        self.assertNotIn("note", sent)

    def test_regression_stale_outcome_note_is_cleared_even_with_no_new_note(self):
        """The other half of the same fix: a row's OWN prior outcome marker
        (not an externally-added annotation) must still be cleared once a
        later scan supersedes it, even when that later scan passes no note of
        its own -- the known-copy branch never does. Otherwise an
        already-registered, available book would keep its stale
        note='unknown_qr' and the kiosk could still treat it as unregistered."""
        self.get.return_value = _resp([{"id": 17, "note": "unknown_qr"}])
        sr.insert_scan_event(bookid="CU-1", raw_qr="CU-1")
        sent = self.patch.call_args.kwargs["json"]
        self.assertIn("note", sent)
        self.assertIsNone(sent["note"])

    def test_handled_or_old_scan_gets_a_new_row(self):
        self.get.return_value = _resp([])
        self.post.return_value = _resp([{"id": 21}])
        self.assertEqual(sr.insert_scan_event(raw_qr="CU-1"), 21)
        self.post.assert_called_once()

    def test_unreadable_scan_is_never_deduplicated(self):
        self.post.return_value = _resp([{"id": 22}])
        self.assertEqual(sr.insert_scan_event(note="no_qr_found"), 22)
        self.get.assert_not_called()

    def test_lookup_failure_still_records_the_scan(self):
        self.get.side_effect = RuntimeError("network")
        self.post.return_value = _resp([{"id": 23}])
        self.assertEqual(sr.insert_scan_event(raw_qr="CU-1"), 23)


class ReadingColumnsFallback(unittest.TestCase):
    def setUp(self):
        for target, val in (("SUPABASE_URL", "https://x.supabase.co"), ("SUPABASE_SERVICE_KEY", "sb_secret_abc")):
            m = mock.patch.object(config, target, val); m.start(); self.addCleanup(m.stop)
        self.get = mock.patch.object(sr.requests, "get", create=True).start()
        self.post = mock.patch.object(sr.requests, "post", create=True).start()
        self.addCleanup(mock.patch.stopall)
        self.get.return_value = _resp([])

    def test_readings_are_sent_when_the_columns_exist(self):
        ok = _resp([{"id": 30}]); ok.status_code = 201
        self.post.return_value = ok
        self.assertEqual(sr.insert_scan_event(raw_qr="CU-9", ocr_title="ar", ocr_title_th="th", ocr_meaning_en="en"), 30)
        sent = self.post.call_args.kwargs["json"]
        self.assertEqual((sent["ocr_title_th"], sent["ocr_meaning_en"]), ("th", "en"))

    def test_missing_columns_do_not_lose_the_scan(self):
        bad = _resp([]); bad.status_code = 400
        good = _resp([{"id": 31}]); good.status_code = 201
        self.post.side_effect = [bad, good]
        self.assertEqual(sr.insert_scan_event(raw_qr="CU-9", ocr_title="ar", ocr_title_th="th"), 31)
        retry = self.post.call_args_list[1].kwargs["json"]
        self.assertEqual(retry, {"raw_qr": "CU-9", "ocr_title": "ar"})


if __name__ == "__main__":
    unittest.main()
