import os
import unittest

from app.parsing import vlm_ocr_parser


class VlmOcrParserBatchConfigTests(unittest.TestCase):
    def setUp(self):
        self._old_batch_pages = os.environ.get("VLM_OCR_BATCH_MAX_PAGES")

    def tearDown(self):
        if self._old_batch_pages is None:
            os.environ.pop("VLM_OCR_BATCH_MAX_PAGES", None)
        else:
            os.environ["VLM_OCR_BATCH_MAX_PAGES"] = self._old_batch_pages

    def test_split_batches_uses_configured_batch_page_limit(self):
        os.environ["VLM_OCR_BATCH_MAX_PAGES"] = "4"

        batches = vlm_ocr_parser._split_batches([(idx, 1) for idx in range(10)])

        self.assertEqual(batches, [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9]])


if __name__ == "__main__":
    unittest.main()
