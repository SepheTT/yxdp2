from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.graph.nodes.parse_pdf import parse_pdf


class TestParsePdfTextFile(unittest.TestCase):
    def test_text_file_is_parsed_without_pdf_router(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as handle:
            handle.write("主诉：咳嗽发热。")
            file_path = Path(handle.name)

        try:
            state = {
                "runtime_options": {},
                "files": [
                    {
                        "file_id": "file-1",
                        "stored_path": str(file_path),
                        "original_name": "fixture.txt",
                    }
                ],
                "patient_context": {},
            }

            result = parse_pdf(state)

            self.assertIn("主诉：咳嗽发热。", result["parsed_text"])
            self.assertEqual(result["parsed_pages"][0]["source"], "text_file")
            self.assertFalse(result.get("errors"))
        finally:
            file_path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
