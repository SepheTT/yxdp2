"""Unit tests for the LLM-driven section title classifier.

Mocks the LLM call and verifies that the classifier:
- reconciles raw LLM output into the same dict shape produced by the
  regex path (`scan_all_section_titles`);
- locates each anchor exactly once in the source text and derives
  ``char_pos`` relative to ``matched_keyword`` inside the anchor;
- drops items with missing / non-unique / not-found anchors;
- tolerates Markdown-fenced JSON responses;
- raises ``LLMSectionClassifierError`` when the response isn't a JSON
  array at all or when the LLM call itself throws.
"""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from app.services.document_section_llm_classifier import (
    LLMSectionClassifierError,
    classify_sections_with_llm,
)


SAMPLE_SCHEMA: dict = {
    "sections": [
        {
            "section_type": "病案首页",
            "keywords": ["病案首页", "住院病案首页"],
            "is_required": True,
            "is_multi_instance": False,
            "checklist_category": "病案首页",
            "semantic_roles": ["cover_page"],
        },
        {
            "section_type": "入院记录",
            "keywords": ["入院记录", "住院记录"],
            "is_required": True,
            "is_multi_instance": False,
            "checklist_category": "入院记录",
            "semantic_roles": [],
        },
        {
            "section_type": "日常病程记录",
            "keywords": ["日常病程记录", "病程记录"],
            "is_required": True,
            "is_multi_instance": True,
            "checklist_category": "日常病程记录",
        },
    ]
}


# Sample text with three distinct sections and a noisy "see also" mention
# that should NOT be picked up by the LLM (the mock won't emit it).
SAMPLE_TEXT = (
    "<<<PAGE 1>>>\n"
    "住院病案首页 姓名：张三 住院号：12345\n"
    "<<<PAGE 2>>>\n"
    "入院记录 主诉：发热 3 天 详见病程记录\n"
    "<<<PAGE 3>>>\n"
    "第一次日常病程记录 患者男 7 岁入院第 1 天\n"
    "<<<PAGE 4>>>\n"
    "第二次日常病程记录 今日肾穿刺术后第 1 天\n"
)


def _mock_llm(response_text: str):
    """Return a side_effect callable returning the given text once."""

    def _fn(messages, **kwargs):  # noqa: ARG001 — signature matches helper
        return response_text

    return _fn


class ClassifierHappyPathTest(unittest.TestCase):
    def test_all_valid_items_reconciled(self) -> None:
        llm_output = json.dumps(
            [
                {
                    "section_type": "病案首页",
                    "matched_keyword": "住院病案首页",
                    "instance_name": "住院病案首页 姓名：张三",
                    "anchor": "住院病案首页 姓名：张三",
                },
                {
                    "section_type": "入院记录",
                    "matched_keyword": "入院记录",
                    "instance_name": "入院记录 主诉：发热 3 天",
                    "anchor": "入院记录 主诉：发热 3 天",
                },
                {
                    "section_type": "日常病程记录",
                    "matched_keyword": "日常病程记录",
                    "instance_name": "第一次日常病程记录",
                    "anchor": "第一次日常病程记录",
                },
                {
                    "section_type": "日常病程记录",
                    "matched_keyword": "日常病程记录",
                    "instance_name": "第二次日常病程记录",
                    "anchor": "第二次日常病程记录",
                },
            ],
            ensure_ascii=False,
        )

        with patch(
            "app.services.general_task_service.call_llm_raw_messages",
            side_effect=_mock_llm(llm_output),
        ):
            result = classify_sections_with_llm(
                SAMPLE_TEXT, section_schema=SAMPLE_SCHEMA
            )

        self.assertEqual(len(result), 4)

        # Ordering: char_pos ascending.
        positions = [item["char_pos"] for item in result]
        self.assertEqual(positions, sorted(positions))

        # Schema fields are merged back in.
        first = result[0]
        self.assertEqual(first["section_type"], "病案首页")
        self.assertEqual(first["checklist_category"], "病案首页")
        self.assertEqual(first["semantic_roles"], ["cover_page"])
        self.assertTrue(first["is_required"])
        self.assertFalse(first["is_multi_instance"])
        self.assertEqual(first["matched_keyword"], "住院病案首页")

        # char_pos points at the start of matched_keyword inside the source.
        for item in result:
            kw = item["matched_keyword"]
            self.assertEqual(SAMPLE_TEXT[item["char_pos"] : item["char_pos"] + len(kw)], kw)

        # Multi-instance type keeps both instances.
        multi = [item for item in result if item["section_type"] == "日常病程记录"]
        self.assertEqual(len(multi), 2)
        self.assertTrue(all(item["is_multi_instance"] for item in multi))


class ClassifierToleranceTest(unittest.TestCase):
    def test_markdown_fence_is_stripped(self) -> None:
        fenced = (
            "Here is the JSON:\n"
            "```json\n"
            "[{\"section_type\": \"病案首页\", "
            "\"matched_keyword\": \"住院病案首页\", "
            "\"instance_name\": \"住院病案首页\", "
            "\"anchor\": \"住院病案首页 姓名：张三\"}]\n"
            "```"
        )
        with patch(
            "app.services.general_task_service.call_llm_raw_messages",
            side_effect=_mock_llm(fenced),
        ):
            result = classify_sections_with_llm(
                SAMPLE_TEXT, section_schema=SAMPLE_SCHEMA
            )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["section_type"], "病案首页")

    def test_empty_array_returns_empty_list(self) -> None:
        with patch(
            "app.services.general_task_service.call_llm_raw_messages",
            side_effect=_mock_llm("[]"),
        ):
            result = classify_sections_with_llm(
                SAMPLE_TEXT, section_schema=SAMPLE_SCHEMA
            )
        self.assertEqual(result, [])

    def test_unknown_section_type_is_skipped(self) -> None:
        llm_output = json.dumps(
            [
                {
                    "section_type": "非法类型",
                    "matched_keyword": "住院病案首页",
                    "instance_name": "x",
                    "anchor": "住院病案首页 姓名：张三",
                },
                {
                    "section_type": "病案首页",
                    "matched_keyword": "住院病案首页",
                    "instance_name": "住院病案首页",
                    "anchor": "住院病案首页 姓名：张三",
                },
            ],
            ensure_ascii=False,
        )
        with patch(
            "app.services.general_task_service.call_llm_raw_messages",
            side_effect=_mock_llm(llm_output),
        ):
            result = classify_sections_with_llm(
                SAMPLE_TEXT, section_schema=SAMPLE_SCHEMA
            )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["section_type"], "病案首页")


class ClassifierAnchorLocationTest(unittest.TestCase):
    def test_anchor_not_found_is_dropped(self) -> None:
        llm_output = json.dumps(
            [
                {
                    "section_type": "病案首页",
                    "matched_keyword": "住院病案首页",
                    "instance_name": "x",
                    "anchor": "THIS STRING DOES NOT APPEAR IN SOURCE",
                },
                {
                    "section_type": "入院记录",
                    "matched_keyword": "入院记录",
                    "instance_name": "入院记录",
                    "anchor": "入院记录 主诉：发热 3 天",
                },
            ],
            ensure_ascii=False,
        )
        with patch(
            "app.services.general_task_service.call_llm_raw_messages",
            side_effect=_mock_llm(llm_output),
        ):
            result = classify_sections_with_llm(
                SAMPLE_TEXT, section_schema=SAMPLE_SCHEMA
            )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["section_type"], "入院记录")

    def test_non_unique_anchor_is_dropped(self) -> None:
        # "日常病程记录" literally appears twice in SAMPLE_TEXT, so if an
        # LLM tries to use it as anchor it should be rejected.
        llm_output = json.dumps(
            [
                {
                    "section_type": "日常病程记录",
                    "matched_keyword": "日常病程记录",
                    "instance_name": "a",
                    "anchor": "日常病程记录",
                },
                {
                    "section_type": "日常病程记录",
                    "matched_keyword": "日常病程记录",
                    "instance_name": "b",
                    "anchor": "第二次日常病程记录",
                },
            ],
            ensure_ascii=False,
        )
        with patch(
            "app.services.general_task_service.call_llm_raw_messages",
            side_effect=_mock_llm(llm_output),
        ):
            result = classify_sections_with_llm(
                SAMPLE_TEXT, section_schema=SAMPLE_SCHEMA
            )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["instance_name"], "b")

    def test_char_pos_falls_back_to_anchor_start_when_keyword_missing(self) -> None:
        # Anchor that doesn't actually contain matched_keyword verbatim.
        # (Unusual, but defensive: we still return char_pos = anchor start.)
        source = "prefix 住院病案首页 suffix unique_anchor_here more text"
        llm_output = json.dumps(
            [
                {
                    "section_type": "病案首页",
                    "matched_keyword": "住院病案首页",
                    "instance_name": "x",
                    "anchor": "unique_anchor_here",
                }
            ],
            ensure_ascii=False,
        )
        with patch(
            "app.services.general_task_service.call_llm_raw_messages",
            side_effect=_mock_llm(llm_output),
        ):
            result = classify_sections_with_llm(
                source, section_schema=SAMPLE_SCHEMA
            )
        self.assertEqual(len(result), 1)
        expected_pos = source.find("unique_anchor_here")
        self.assertEqual(result[0]["char_pos"], expected_pos)


class ClassifierErrorTest(unittest.TestCase):
    def test_non_json_output_raises(self) -> None:
        with patch(
            "app.services.general_task_service.call_llm_raw_messages",
            side_effect=_mock_llm("Sorry, I could not find any sections."),
        ):
            with self.assertRaises(LLMSectionClassifierError):
                classify_sections_with_llm(
                    SAMPLE_TEXT, section_schema=SAMPLE_SCHEMA
                )

    def test_llm_call_exception_is_wrapped(self) -> None:
        def _boom(messages, **kwargs):  # noqa: ARG001
            raise RuntimeError("network exploded")

        with patch(
            "app.services.general_task_service.call_llm_raw_messages",
            side_effect=_boom,
        ):
            with self.assertRaises(LLMSectionClassifierError):
                classify_sections_with_llm(
                    SAMPLE_TEXT, section_schema=SAMPLE_SCHEMA
                )

    def test_empty_schema_returns_empty(self) -> None:
        result = classify_sections_with_llm(SAMPLE_TEXT, section_schema={})
        self.assertEqual(result, [])


class TestSystemPromptInstanceNameConstraint(unittest.TestCase):
    """P2-b: pin the instance_name anti-OCR-fragment clause in place.

    Real runs saw the LLM stuffing raw OCR substrings into instance_name
    (e.g. "式细胞计数法35BACT细菌计数1.0<1200/μl..."), which flowed into
    batch_*.json and polluted every downstream quality-control report.
    The system prompt now carries an explicit ban on copying long raw
    source text into instance_name; this test makes sure future prompt
    edits can't silently remove that ban.
    """

    def test_prompt_requires_semantic_instance_name(self) -> None:
        from app.services.document_section_llm_classifier import _SYSTEM_PROMPT

        # Hard ban phrasing
        self.assertIn("严禁", _SYSTEM_PROMPT)
        self.assertIn("OCR", _SYSTEM_PROMPT)
        # Length range is spelled out
        self.assertIn("10-40", _SYSTEM_PROMPT)
        # Explicit escape hatch ("通用名") so LLM isn't forced to paste raw
        # text when unsure.
        self.assertIn("通用名", _SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
