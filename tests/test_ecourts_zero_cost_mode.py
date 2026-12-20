import os
import unittest
from unittest.mock import patch

from services import ecourtsindia_api_service as ecourts


class ECourtsZeroCostModeTests(unittest.TestCase):
    def test_api_stays_off_without_separate_paid_consent(self):
        with patch.dict(os.environ, {
            "ECOURTSINDIA_API_KEY": "configured-key",
            "ECOURTSINDIA_API_ENABLED": "true",
            "ECOURTSINDIA_PAID_API_ALLOWED": "false",
        }, clear=False):
            self.assertFalse(ecourts.api_enabled())

    def test_api_requires_both_flags_and_key(self):
        with patch.dict(os.environ, {
            "ECOURTSINDIA_API_KEY": "configured-key",
            "ECOURTSINDIA_API_ENABLED": "true",
            "ECOURTSINDIA_PAID_API_ALLOWED": "true",
        }, clear=False):
            self.assertTrue(ecourts.api_enabled())

    def test_download_skips_paid_scan_without_consent(self):
        with patch.dict(os.environ, {
            "ECOURTSINDIA_API_KEY": "configured-key",
            "ECOURTSINDIA_API_ENABLED": "true",
            "ECOURTSINDIA_PAID_API_ALLOWED": "false",
        }, clear=False), patch.object(ecourts, "ensure_api_schema") as schema:
            result = ecourts.download_new_orders()
        schema.assert_not_called()
        self.assertFalse(result["enabled"])
        self.assertEqual(result["downloaded"], 0)


if __name__ == "__main__":
    unittest.main()
