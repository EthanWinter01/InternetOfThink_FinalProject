import sys
import types
import unittest
from unittest import mock

try:
    import requests  # noqa: F401
except ImportError:        # dev machines without the Pi's packages
    sys.modules["requests"] = types.ModuleType("requests")

import config
from db import supabase_rest


class SupabaseHeaders(unittest.TestCase):
    def test_new_secret_key_goes_in_apikey_only(self):
        with mock.patch.object(config, "SUPABASE_SERVICE_KEY", "sb_secret_abc"):
            h = supabase_rest._headers()
        self.assertEqual(h["apikey"], "sb_secret_abc")
        self.assertNotIn("Authorization", h)

    def test_legacy_jwt_key_is_also_sent_as_bearer(self):
        jwt = "aaa.bbb.ccc"
        with mock.patch.object(config, "SUPABASE_SERVICE_KEY", jwt):
            h = supabase_rest._headers()
        self.assertEqual(h["Authorization"], f"Bearer {jwt}")


if __name__ == "__main__":
    unittest.main()
