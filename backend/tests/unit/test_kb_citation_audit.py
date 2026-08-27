from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.kb_citation_audit import (  # noqa: E402
    KB_CITATION_UNVERIFIED_NOTICE,
    KB_CITATION_UNVERIFIED_WARNING,
    audit_kb_citations,
)


def _success(*items: tuple[str, int | None]) -> dict:
    return {
        "query": "ppi",
        "status": "success",
        "results": [{"doc_title": title, "page_no": page} for title, page in items],
    }


class TestKbCitationAudit(unittest.TestCase):
    def test_standard_true_citation_with_page_is_preserved(self) -> None:
        outcome = audit_kb_citations("结论。\n依据：《PPI指南》第 3 页", [_success(("PPI指南", 3))])

        self.assertEqual(outcome.warnings, [])
        self.assertEqual(outcome.new_text, "结论。\n依据：《PPI指南》第 3 页")
        self.assertEqual(outcome.trace_step["returned"], [{"doc_title": "PPI指南", "page_no": 3}])
        self.assertTrue(outcome.trace_step["ok"])

    def test_multiple_true_citations_are_preserved(self) -> None:
        text = "依据：《PPI指南》第 3 页；参考：《中国药典》"
        outcome = audit_kb_citations(text, [_success(("PPI指南", 3), ("中国药典", None))])

        self.assertEqual(outcome.warnings, [])
        self.assertEqual(outcome.new_text, text)
        self.assertEqual(len(outcome.trace_step["verified"]), 2)

    def test_partial_fake_citation_strips_only_fake_title(self) -> None:
        text = "依据：《PPI指南》第 3 页；参考：《不存在指南》第 9 页"
        outcome = audit_kb_citations(text, [_success(("PPI指南", 3))])

        self.assertIn(KB_CITATION_UNVERIFIED_WARNING, outcome.warnings)
        self.assertIn("PPI指南", outcome.new_text)
        self.assertNotIn("不存在指南", outcome.new_text)
        self.assertEqual(outcome.trace_step["stripped"], [{"doc_title": "不存在指南", "page_no": 9}])

    def test_reference_variant_fake_citation_is_stripped(self) -> None:
        outcome = audit_kb_citations("参考：《不存在指南》", [_success(("PPI指南", 3))])

        self.assertIn(KB_CITATION_UNVERIFIED_NOTICE, outcome.new_text)
        self.assertNotIn("不存在指南", outcome.new_text)

    def test_according_to_variant_fake_citation_is_stripped(self) -> None:
        outcome = audit_kb_citations("根据《不存在指南》第 2 页", [_success(("PPI指南", 3))])

        self.assertIn(KB_CITATION_UNVERIFIED_WARNING, outcome.warnings)
        self.assertFalse(outcome.trace_step["ok"])

    def test_true_title_with_wrong_page_is_stripped(self) -> None:
        outcome = audit_kb_citations("依据：《PPI指南》第 4 页", [_success(("PPI指南", 3))])

        self.assertIn(KB_CITATION_UNVERIFIED_WARNING, outcome.warnings)
        self.assertEqual(outcome.trace_step["stripped"], [{"doc_title": "PPI指南", "page_no": 4}])

    def test_returned_title_without_page_does_not_verify_claimed_page(self) -> None:
        outcome = audit_kb_citations("依据：《PPI指南》第 1 页", [_success(("PPI指南", None))])

        self.assertIn(KB_CITATION_UNVERIFIED_WARNING, outcome.warnings)

    def test_no_page_citation_matches_title_only(self) -> None:
        outcome = audit_kb_citations("依据：《PPI指南》", [_success(("PPI指南", 7))])

        self.assertEqual(outcome.warnings, [])
        self.assertTrue(outcome.trace_step["ok"])

    def test_zero_search_with_citation_is_stripped(self) -> None:
        outcome = audit_kb_citations("依据：《PPI指南》第 3 页", [])

        self.assertIn(KB_CITATION_UNVERIFIED_WARNING, outcome.warnings)
        self.assertIn(KB_CITATION_UNVERIFIED_NOTICE, outcome.new_text)
        self.assertEqual(outcome.trace_step["search_count"], 0)

    def test_no_citation_and_no_search_is_noop_without_trace(self) -> None:
        outcome = audit_kb_citations("普通回答。", [])

        self.assertEqual(outcome.new_text, "普通回答。")
        self.assertEqual(outcome.warnings, [])
        self.assertIsNone(outcome.trace_step)

    def test_non_citation_book_title_is_not_touched(self) -> None:
        text = "在《中国药典》体系下，药品标准分层管理。"
        outcome = audit_kb_citations(text, [])

        self.assertEqual(outcome.new_text, text)
        self.assertEqual(outcome.warnings, [])

    def test_title_whitespace_and_fullwidth_colon_are_normalized(self) -> None:
        outcome = audit_kb_citations("来源：《PPI指南》", [_success(("　PPI指南　", None))])

        self.assertEqual(outcome.warnings, [])
        self.assertTrue(outcome.trace_step["ok"])

    def test_version_bracket_exact_title_matches(self) -> None:
        title = "PPI指南（2024版）"
        outcome = audit_kb_citations(f"依据：《{title}》", [_success((title, None))])

        self.assertEqual(outcome.warnings, [])

    def test_unique_title_without_date_prefix_matches_returned_title(self) -> None:
        returned = "【2024年2月发布】抗癫痫发作药物联合使用中国专家共识"
        cited = "抗癫痫发作药物联合使用中国专家共识"
        outcome = audit_kb_citations(f"依据：《{cited}》第 3 页", [_success((returned, 3))])

        self.assertEqual(outcome.warnings, [])
        self.assertTrue(outcome.trace_step["ok"])

    def test_semantic_bracket_prefix_cannot_be_omitted(self) -> None:
        outcome = audit_kb_citations(
            "依据：《用药指南》第 3 页",
            [_success(("【儿童版】用药指南.pdf", 3))],
        )

        self.assertIn(KB_CITATION_UNVERIFIED_WARNING, outcome.warnings)
        self.assertFalse(outcome.trace_step["ok"])

    def test_ambiguous_canonical_title_is_not_accepted(self) -> None:
        outcome = audit_kb_citations(
            "依据：《同名共识》",
            [
                _success(
                    ("科室A/【2024年发布】同名共识.pdf", 1),
                    ("科室B/【2025年发布】同名共识.pdf", 2),
                )
            ],
        )

        self.assertIn(KB_CITATION_UNVERIFIED_WARNING, outcome.warnings)

    def test_trace_step_contract_fields_are_stable(self) -> None:
        outcome = audit_kb_citations(
            "依据：《PPI指南》第 3 页",
            [_success(("PPI指南", 3)), {"query": "x", "status": "empty", "total": 0}, {"query": "y", "status": "error", "error": "search_error"}],
        )

        self.assertEqual(
            set(outcome.trace_step.keys()),
            {"step", "returned", "search_count", "empty_count", "error_count", "cited", "verified", "stripped", "ok"},
        )
        self.assertEqual(outcome.trace_step["search_count"], 3)
        self.assertEqual(outcome.trace_step["empty_count"], 1)
        self.assertEqual(outcome.trace_step["error_count"], 1)


if __name__ == "__main__":
    unittest.main()
