"""F tests: real adapter projection -> backend ParseResult, no OCR/DB/model call."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from app.parsing.vlm_ocr_parser import _build_batch_result


class MineruResponseFidelityTests(unittest.TestCase):
    def _parse(self, md, content):
        # The two applications both use the `app` package: keep imports isolated.
        adapter = Path(__file__).resolve().parents[3] / "ocr-adapter"
        code = """
import json, sys
from app.backends.mineru_selfhost import _build_layout_details, _structured_content
md, content = json.load(sys.stdin)
layout, info = _build_layout_details(md, content, 1, ab_enabled=True)
print(json.dumps({'md_results': md, 'layout_details': layout,
    'data_info': {'num_pages': 1, **info},
    'structured_content': _structured_content(content, info)}))
"""
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=adapter,
            env={**os.environ, "PYTHONPATH": str(adapter), "PYTHONDONTWRITEBYTECODE": "1"},
            input=json.dumps([md, content]), text=True, capture_output=True, check=True,
        )
        payload = json.loads(result.stdout)
        parsed = _build_batch_result(
            data=payload, path=Path("constructed-not-opened.pdf"), total_pages=1,
            processed_pages=1, skipped_pages=0, elapsed_ms=0,
        )
        return parsed, payload

    def test_missing_condition_does_not_replace_actual_parse_text(self):
        md = "适用对象：成年人。前提：仅在检验合格后使用。操作：启动设备。"
        parsed, payload = self._parse(md, [{"type": "text", "page_idx": 0, "text": "操作：启动设备。"}])
        self.assertEqual(parsed.text, md)
        self.assertFalse(payload["structured_content"]["pagination_trusted"])

    def test_equal_table_is_readable_but_changed_value_is_not_adopted(self):
        md = "Field | Value\n--- | ---\nMarker | CB-29"
        for value in ["CB-29", "WRONG-99"]:
            with self.subTest(value=value):
                html = f"<table><tr><td>Field</td><td>Value</td></tr><tr><td>Marker</td><td>{value}</td></tr></table>"
                parsed, payload = self._parse(md, [{"type": "table", "page_idx": 0, "content": {"html": html}}])
                self.assertIn("CB-29", parsed.text)
                self.assertNotIn("WRONG-99", parsed.text)
                self.assertEqual(payload["structured_content"]["pagination_trusted"], value == "CB-29")
                # Comparison never rewrites either raw representation.
                self.assertEqual(payload["md_results"], md)
                self.assertEqual(payload["structured_content"]["tables"][0]["content"]["html"], html)
