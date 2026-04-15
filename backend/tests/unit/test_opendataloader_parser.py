from __future__ import annotations

import unittest

from app.parsing.opendataloader_parser import (
    _extract_pages_from_json_value,
    _extract_pages_from_markdown,
    _strip_markdown_page_markers,
)


class TestOpenDataLoaderParser(unittest.TestCase):
    def test_extract_pages_from_markdown_separator(self):
        markdown = (
            "\n\nODL_PAGE_BREAK_1\n\n"
            "# 第一页\n\n正文 A\n\n"
            "ODL_PAGE_BREAK_2\n\n"
            "## 第二页\n\n正文 B\n"
        )

        pages = _extract_pages_from_markdown(markdown)

        self.assertEqual([page["page_no"] for page in pages], [1, 2])
        self.assertEqual(pages[0]["text"], "# 第一页\n\n正文 A")
        self.assertEqual(pages[1]["text"], "## 第二页\n\n正文 B")
        self.assertEqual(
            _strip_markdown_page_markers(markdown),
            "# 第一页\n\n正文 A\n\n## 第二页\n\n正文 B",
        )

    def test_extract_pages_from_hierarchical_json_tree(self):
        raw = {
            "number of pages": 3,
            "kids": [
                {
                    "type": "heading",
                    "page number": 1,
                    "content": "第一页标题",
                },
                {
                    "type": "paragraph",
                    "kids": [
                        {"page number": 1, "content": "第一页正文"},
                        {"page number": 2, "content": "第二页正文"},
                    ],
                },
                {
                    "type": "picture",
                    "page number": 3,
                    "description": "第三页图片说明",
                },
            ],
        }

        pages, total_pages, ocr_pages = _extract_pages_from_json_value(raw)

        self.assertEqual(total_pages, 3)
        self.assertEqual(ocr_pages, 3)
        self.assertEqual([page["page_no"] for page in pages], [1, 2, 3])
        self.assertEqual(pages[0]["text"], "第一页标题\n\n第一页正文")
        self.assertEqual(pages[1]["text"], "第二页正文")
        self.assertEqual(pages[2]["text"], "第三页图片说明")

    def test_extract_pages_from_flat_element_list_groups_by_page(self):
        raw = [
            {"type": "heading", "page number": 1, "content": "第一页标题"},
            {"type": "paragraph", "page number": 1, "content": "第一页正文"},
            {"type": "paragraph", "page number": 2, "text": "第二页正文"},
        ]

        pages, total_pages, ocr_pages = _extract_pages_from_json_value(raw)

        self.assertEqual(total_pages, 2)
        self.assertEqual(ocr_pages, 2)
        self.assertEqual(pages[0]["text"], "第一页标题\n\n第一页正文")
        self.assertEqual(pages[1]["text"], "第二页正文")


if __name__ == "__main__":
    unittest.main()
