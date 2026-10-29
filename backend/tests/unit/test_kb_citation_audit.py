from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.kb_citation_audit import (  # noqa: E402
    KB_CITATION_UNVERIFIED_NOTICE,
    KB_CITATION_UNVERIFIED_WARNING,
    _normalize_title,
    audit_kb_citations,
)


def _success(*items: tuple[str, int | None]) -> dict:
    return {
        "query": "ppi",
        "status": "success",
        "results": [{"doc_title": title, "page_no": page} for title, page in items],
    }


class TestKbCitationAuditMisnamedDocument(unittest.TestCase):
    """A delivered quote names its document; a stripped basis says it needs review."""

    LABEL = "托莱西单抗注射液-信达生物制药（苏州）有限公司-150mg.pdf"

    def setUp(self) -> None:
        from app.services.knowledge_source_projection_service import HostReceiptRegistry
        self.registry = HostReceiptRegistry(request_id="r", run_id="r", scope="skill_kb")
        self.registry.mint(document_id="d1", document_name=self.LABEL, chunk_id="c1", page_no=4,
            excerpt="常见不良反应为上呼吸道感染、尿路感染和注射部位反应。", runtime_owner="tool_runtime",
            usage="citation", origin_run_id="r", channel="confirmed_label")

    def test_misnamed_title_with_delivered_quote_keeps_basis_under_real_title(self) -> None:
        text = '依据：《托莱西单抗注射液说明书》第4页；原文："常见不良反应为上呼吸道感染、尿路感染和注射部位反应"'
        outcome = audit_kb_citations(text, [], registry=self.registry)
        self.assertEqual(outcome.warnings, [])
        self.assertEqual(outcome.new_text, text.replace("托莱西单抗注射液说明书", self.LABEL))
        self.assertEqual(outcome.verified, ({"doc_title": _normalize_title(self.LABEL), "page_no": 4},))

    def test_misnamed_title_needs_a_delivered_quote_on_the_cited_page(self) -> None:
        for text in ("依据：《托莱西单抗注射液说明书》第4页",
                     '依据：《托莱西单抗注射液说明书》第9页；原文："常见不良反应为上呼吸道感染、尿路感染和注射部位反应"',
                     '依据：《托莱西单抗注射液说明书》第4页；原文："编造的原文"'):
            outcome = audit_kb_citations(text + "\n结论。", [], registry=self.registry)
            self.assertNotIn("托莱西单抗注射液说明书", outcome.new_text, text)
            self.assertNotIn(self.LABEL, outcome.new_text, text)

    def test_stripped_basis_line_is_marked_for_review_not_left_empty(self) -> None:
        text = ('依据：《国家基本药物目录(2026年版)》；原文："未收录"\n\n'
                '依据：《托莱西单抗注射液说明书》第4-6页；原文："编造" ；原文："另一句"\n原文：\n正文。')
        outcome = audit_kb_citations(text, [], registry=self.registry)
        self.assertEqual(outcome.warnings, [KB_CITATION_UNVERIFIED_WARNING])
        self.assertEqual(outcome.new_text, f"{KB_CITATION_UNVERIFIED_NOTICE}\n\n依据：出处未核实，待人工核对\n\n"
                                           "依据：出处未核实，待人工核对\n正文。")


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
        self.assertEqual(len(outcome.trace_step["verified"]), 1)

    def test_partial_fake_citation_strips_only_fake_title(self) -> None:
        text = "依据：《PPI指南》第 3 页；参考：《不存在指南》第 9 页"
        outcome = audit_kb_citations(text, [_success(("PPI指南", 3))])

        self.assertIn(KB_CITATION_UNVERIFIED_WARNING, outcome.warnings)
        self.assertIn("PPI指南", outcome.new_text)
        self.assertNotIn("不存在指南", outcome.new_text)
        self.assertEqual(outcome.trace_step["stripped"], [{"doc_title": "不存在指南", "page_no": 9}])

    def test_reference_without_page_or_quote_is_a_mention(self) -> None:
        outcome = audit_kb_citations("参考：《不存在指南》", [_success(("PPI指南", 3))])

        self.assertEqual(outcome.warnings, [])
        self.assertIn("不存在指南", outcome.new_text)
        self.assertEqual(outcome.verified, ())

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

    def test_short_title_uses_s1_matching(self) -> None:
        outcome = audit_kb_citations(
            "依据：《用药指南》第 3 页",
            [_success(("【儿童版】用药指南.pdf", 3))],
        )

        self.assertEqual(outcome.warnings, [])
        self.assertTrue(outcome.trace_step["ok"])

    def test_ambiguous_bare_title_is_only_a_mention(self) -> None:
        outcome = audit_kb_citations(
            "依据：《同名共识》",
            [
                _success(
                    ("科室A/【2024年发布】同名共识.pdf", 1),
                    ("科室B/【2025年发布】同名共识.pdf", 2),
                )
            ],
        )

        self.assertEqual(outcome.warnings, [])
        self.assertEqual(outcome.verified, ())

    def test_short_title_and_tolerant_quote_use_s1_matcher(self):
        event = {"status": "success", "results": [{
            "doc_title": "04_左乙拉西坦注射用浓溶液_汇宇_说明书.pdf", "page_no": 1,
            "content": "初始治疗剂量是10mg/kg，每日2次。"}]}
        text = '依据：《左乙拉西坦注射用浓溶液》第1页：“初始治疗剂量为10mg/kg,每日2次。”'
        outcome = audit_kb_citations(text, [event])
        self.assertEqual(outcome.new_text, text)
        self.assertEqual(len(outcome.verified), 1)

    def test_bare_short_titles_do_not_claim_evidence(self):
        text = '依据本次说明书（《左乙拉西坦注射用浓溶液》、《未返回的文件》）。'
        outcome = audit_kb_citations(text, [_success(('04_左乙拉西坦注射用浓溶液_汇宇_说明书.pdf', 1))])
        self.assertEqual(outcome.new_text, text)
        self.assertEqual(outcome.warnings, [])
        self.assertEqual(outcome.verified, ())
        self.assertEqual(len(outcome.trace_step['mentions']), 2)

    def test_forged_file_page_and_quote_are_removed(self):
        event = {"status": "success", "results": [{"doc_title": "用药指南.pdf", "page_no": 3,
                 "content": "初始治疗剂量是10mg/kg，每日2次。"}]}
        for claim in ('《伪造文件》第3页', '《用药指南》第99页',
                      '《用药指南》第3页：“初始治疗剂量是90mg/kg，每日2次。”',
                      '《用药指南》“初始治疗剂量是90mg/kg，每日2次。”',
                      '《用药指南》\n原文：完全虚构的药物配伍结论'):
            with self.subTest(claim=claim):
                outcome = audit_kb_citations('结论。\n依据：' + claim, [event])
                self.assertEqual(outcome.verified, ())
                self.assertIn(KB_CITATION_UNVERIFIED_NOTICE, outcome.new_text)
                self.assertNotIn('《', outcome.new_text)
                self.assertNotIn('90mg', outcome.new_text)
                self.assertNotIn('完全虚构', outcome.new_text)

    def test_different_quotes_at_same_locator_do_not_strip_valid_one(self):
        event = {"status": "success", "results": [{"doc_title": "用药指南.pdf", "page_no": 3,
                 "content": "初始治疗剂量是10mg/kg，每日2次。"}]}
        text = '依据：《用药指南》第3页：“初始治疗剂量是10mg/kg，每日2次。”\n依据：《用药指南》第3页：“初始治疗剂量是90mg/kg，每日2次。”'
        outcome = audit_kb_citations(text, [event])
        self.assertIn('10mg/kg', outcome.new_text)
        self.assertNotIn('90mg/kg', outcome.new_text)
        self.assertEqual(len(outcome.verified), 1)

    def test_later_paragraph_cannot_turn_title_mention_into_a_claim(self):
        text = '参考《未返回的指南》\n\n原文：“初始治疗剂量是10mg/kg，每日2次。”'
        outcome = audit_kb_citations(text, [])
        self.assertIn('《未返回的指南》', outcome.new_text)
        self.assertNotIn('10mg/kg', outcome.new_text)
        self.assertIn(KB_CITATION_UNVERIFIED_NOTICE, outcome.new_text)
        self.assertEqual(outcome.verified, ())


    def test_neutral_forged_quote_and_common_exit_share_rejection(self):
        from app.services.common_result_exit_service import submit_result
        event = {"status": "success", "results": [{"doc_title": "用药指南.pdf", "page_no": 3,
                 "content": "初始治疗剂量是10mg/kg，每日2次。"}]}
        text = '剂量：不合理。依据：《用药指南》第3页：“初始治疗剂量是90mg/kg，每日2次。”'
        source = dict(source_ref='served', document_id='doc', document_name='用药指南.pdf',
                      page_no=3, excerpt=event['results'][0]['content'], origin_run_id='run')
        result = submit_result({'output': text}, sources=[source], run_id='run')
        self.assertEqual(result['verification_status'], 'needs_manual')
        self.assertIn('citation_rejected', result['trace']['evidence_floor']['findings'][0]['gap_reasons'])
        audit = audit_kb_citations(result['output'], [event])
        self.assertNotIn('90mg/kg', audit.new_text)
        self.assertIn(KB_CITATION_UNVERIFIED_NOTICE, audit.new_text)


    def test_title_introduction_with_quoted_disclaimer_is_only_a_mention(self):
        text = '仅依据两份说明书（《注射用浓溶液》、《片及口服溶液》）。未明确写出的标注"说明书未提及/需人工核对"。'
        outcome = audit_kb_citations(text, [])
        self.assertEqual(outcome.new_text, text)
        self.assertEqual(outcome.verified, ())
        self.assertEqual(outcome.warnings, [])


    def test_trace_step_contract_fields_are_stable(self) -> None:
        outcome = audit_kb_citations(
            "依据：《PPI指南》第 3 页",
            [_success(("PPI指南", 3)), {"query": "x", "status": "empty", "total": 0}, {"query": "y", "status": "error", "error": "search_error"}],
        )

        self.assertEqual(
            set(outcome.trace_step.keys()),
            {"step", "returned", "search_count", "empty_count", "error_count", "cited", "verified", "stripped", "ok", "search_errors"},
        )
        self.assertEqual(outcome.trace_step["search_count"], 3)
        self.assertEqual(outcome.trace_step["empty_count"], 1)
        self.assertEqual(outcome.trace_step["error_count"], 1)


if __name__ == "__main__":
    unittest.main()
