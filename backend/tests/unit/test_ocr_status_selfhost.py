import unittest

from app.services.ocr_adapter_status_service import _PROVIDER_LABELS, _safe_provider


class OcrStatusSelfhostTest(unittest.TestCase):
    def test_selfhost_has_label(self):
        self.assertIn("mineru_selfhost", _PROVIDER_LABELS)
        self.assertEqual(_safe_provider("mineru_selfhost"), "mineru_selfhost")


if __name__ == "__main__":
    unittest.main()
