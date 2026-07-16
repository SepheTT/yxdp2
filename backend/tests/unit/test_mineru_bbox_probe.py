from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "dev" / "mineru_bbox_probe.py"


def _load_probe_module():
    spec = importlib.util.spec_from_file_location("mineru_bbox_probe", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load mineru_bbox_probe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MineruBboxProbeTests(unittest.TestCase):
    def test_nested_v2_caption_exposes_table_number_token(self) -> None:
        probe = _load_probe_module()

        inspected = probe._inspect_content_list(
            [
                {
                    "type": "table",
                    "bbox": [1, 2, 3, 4],
                    "content": {
                        "html": "<table><tr><td>A</td></tr></table>",
                        "table_caption": [
                            {
                                "type": "paragraph",
                                "content": [
                                    {"type": "text", "content": "表 1 药物推荐"},
                                ],
                            }
                        ],
                    },
                }
            ]
        )

        self.assertEqual(inspected["table_number_tokens_detected"], ["表1"])
        self.assertEqual(inspected["tables_with_nested_content"], 1)
        self.assertEqual(inspected["table_html_tag_totals"], {"tr": 1, "td": 1, "th": 0})


if __name__ == "__main__":
    unittest.main()
