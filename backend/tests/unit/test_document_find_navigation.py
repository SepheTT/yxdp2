"""Navigation tolerance and recovery tests; not medical semantic certification."""
from __future__ import annotations

import copy
from tests.support.document_source_qualification import mock_current_sources
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from backend.tests.unit import test_document_source_reading_service as reading_fixtures
from backend.tests.unit import test_composable_candidate_reference_protocol as loop_fixtures
from backend.tests.unit.test_chat_review_recovery import bind_dispatch
from app.services import document_source_reading_service as reading
from app.services import document_retrieval_gateway as gateway
from app.services import agent_controlled_excerpt_tool_service as controlled
from app.services.agent_controlled_excerpt_contract_service import COMPOSABLE_REVIEW_DECISIONS_CONTRACT_VERSION


class FindNavigationTests(unittest.TestCase):
    def setUp(self):
        mock_current_sources(self)

    def find(self, text, keyword):
        self.row = reading_fixtures._row(text=text)
        return reading.find_bound_units(
            object(), context=reading_fixtures._context(),
            authorization_context=SimpleNamespace(session_id="session-1"),
            keyword=keyword, budget=reading.ReadingBudget(),
            resolve_fn=reading_fixtures._resolver,
            fetch_fn=lambda *_: [copy.deepcopy(self.row)],
        )

    def test_layout_variations_return_exact_original_ranges_and_navigation_only(self):
        pairs = [
            ("条件：对于确实存在LPRD 而PPI治疗无应答者还", "对于确实存在LPRD而PPI治疗无应答者还"),
            ("先确认设备，然\n后重启服务。", "然后重启服务"),
            ("Use the\n supplied key.", "the supplied key"),
            ("间隔为 12\u00a0h，执行下一步。", "间隔为12h"),
            ("原文甲\u3000乙\u2009丙结束。", "甲乙丙"),
            ("甲乙丙", "甲 乙\n丙"),
        ]
        for text, keyword in pairs:
            with self.subTest(text=text):
                result = self.find(text, keyword)
                self.assertEqual("matched", result["status"])
                hit = result["matches"][0]
                self.assertEqual("layout_whitespace", hit["match_kind"])
                self.assertEqual("navigation_only", hit["evidence_role"])
                self.assertFalse(hit["complete_unit"])
                self.assertIn(text[hit["match_start"]:hit["match_end"]], hit["preview"])
                opened = reading.open_bound_units(
                    object(), context=reading_fixtures._context(),
                    authorization_context=SimpleNamespace(session_id="session-1"),
                    descriptors=result["matches"], selected_open_refs=[hit["open_ref"]],
                    budget=reading.ReadingBudget(), resolve_fn=reading_fixtures._resolver,
                    fetch_fn=lambda *_: [copy.deepcopy(self.row)],
                )
                self.assertEqual(text, opened["complete_units"][0]["text"])
                self.assertEqual(reading._text_hash(text), self.row["evidence_text_hash"])

    def test_literal_match_preferred_without_losing_original_offsets(self):
        result = self.find("甲 乙；第二处甲乙。", "甲乙")
        hit = result["matches"][0]
        self.assertEqual("literal", hit["match_kind"])
        self.assertEqual(7, hit["match_start"])
        self.assertEqual(9, hit["match_end"])

    def test_non_whitespace_differences_are_not_rewritten(self):
        for source, keyword in [("4 mg/h", "4mg/d"), ("10 mg", "1mg"),
                                ("不建议停药", "建议不停药"), ("x >= 3", "x>3"),
                                ("AB", "ab"), ("剂量４mg", "剂量4mg"),
                                ("甲乙", "甲\u200b乙")]:
            with self.subTest(keyword=keyword):
                result = self.find(source, keyword)
                self.assertEqual("no_match", result["status"])
                self.assertFalse(result["absence_inference_allowed"])

    def test_whitespace_only_keyword_is_rejected(self):
        for keyword in [" ", "\n\t", "\u00a0\u3000"]:
            with self.subTest(keyword=keyword), self.assertRaisesRegex(ValueError, "find_keyword_invalid"):
                self.find("任意文字", keyword)

    def test_layout_hit_does_not_allow_changed_source_hash_on_open(self):
        result = self.find("甲\n乙原文", "甲乙")
        changed = copy.deepcopy(self.row)
        changed["evidence_text"] = "甲乙伪造"
        with self.assertRaises(ValueError):
            reading.open_bound_units(
                object(), context=reading_fixtures._context(),
                authorization_context=SimpleNamespace(session_id="session-1"),
                descriptors=result["matches"], selected_open_refs=[result["matches"][0]["open_ref"]],
                budget=reading.ReadingBudget(), resolve_fn=reading_fixtures._resolver,
                fetch_fn=lambda *_: [changed],
            )

    def test_sql_tolerance_is_bound_to_exact_scope_and_literal_inputs(self):
        scope = reading_fixtures._scope().canonical_scopes[0]
        with patch.object(gateway, "fetch_all", return_value=[]) as query:
            gateway.fetch_evidence(object(), exact_chunk_ids=[], exact_evidence_scope=scope,
                                   literal_keyword="甲.*乙", literal_limit=9,
                                   literal_layout_whitespace=True)
        sql, params = query.call_args.args[1:]
        self.assertIn("TRANSLATE", sql)
        self.assertIn("c.doc_id=%s AND c.parse_run_id=%s AND c.projection_id=%s", sql)
        self.assertEqual(("doc-1", "parse-1", "projection-1"), params[:3])
        self.assertNotIn("甲.*乙", sql)
        self.assertIn("甲.*乙", params)


class FindNoProgressTests(unittest.TestCase):
    def setUp(self):
        self.f = loop_fixtures.CandidateReferenceProtocolTests().fixture(COMPOSABLE_REVIEW_DECISIONS_CONTRACT_VERSION)
        self.args = {"action": "find", "literal_keyword": "独立的不存在词", "evidence_gap": "需核对指定内容"}
        self.empty = {"find_bound_units": {"status": "no_match", "matches": [], "truncated": False, "has_more": False}}

    def converge(self):
        first = self.f.step(self.args, extra_patches=self.empty)
        self.assertEqual("no_match", first["status"])
        before = copy.deepcopy(first["_host_state"]["read_units"])
        second = self.f.step(self.args, extra_patches=self.empty)
        self.assertEqual("protocol_error_recoverable", second["status"])
        self.assertFalse(second["protocol_error"]["retry_permitted"])
        self.assertIn("Change", second["protocol_error"]["instruction"])
        self.assertEqual(before, second["_host_state"]["read_units"])
        result = self.f.step(self.args, extra_patches=self.empty)
        self.assertEqual("protocol_error_recoverable", result["status"])
        self.assertEqual("agent_controlled_reading_no_progress", result["protocol_error"]["code"])
        self.assertFalse(result["protocol_error"]["retry_permitted"])
        self.assertEqual(before, result["_host_state"]["read_units"])
        self.assertEqual(["explain", "select", "stop"], result["allowed_actions"])
        self.assertEqual(result["allowed_actions"], result["protocol_error"]["current_allowed_actions"])
        self.assertNotIn("publication_result", result)
        return result

    def review(self, candidate, *, supported):
        bind_dispatch(self.f, candidate["reviewer_context"])
        return self.f.step({"action": "review", "answer_support": "direct",
                           "applicability_boundary": "within_source_scope",
                           "segment_verdicts": ["supported" if supported else "unsupported"]})

    def test_identical_request_converges_with_evidence_then_requires_review_to_publish(self):
        self.converge()
        candidate = self.f.step({"action": "explain", "explanation_segments": [
            {"text": "资料中的完整事实。", "evidence_refs": ["unit:first"]},
        ]})
        self.assertEqual(["review", "stop"], candidate["allowed_actions"])
        self.assertNotIn("publication_result", candidate)
        self.assertEqual("published", self.review(candidate, supported=True)["publication_result"]["publication"]["status"])

    def test_further_navigation_after_convergence_cannot_restart_the_loop(self):
        self.converge()
        with patch.object(controlled, "find_bound_units") as find:
            final = self.f.step(self.args)
        find.assert_not_called()
        self.assertTrue(final["_host_state"]["qfo_closed_for_parent_turn"])
        self.assertEqual("agent_controlled_reading_no_progress", final["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertEqual("retrieval_failed", final["publication_result"]["publication"]["status"])
        self.assertNotEqual("published", final["publication_result"]["publication"]["status"])
        self.assertEqual(set(), controlled._expected_actions(self.f.prior, self.f.policy))

    def test_no_evidence_still_closes_without_fabricating_a_candidate(self):
        self.f.prior[-1]["_host_state"]["read_units"] = []
        for _ in range(3):
            result = self.f.step(self.args, extra_patches=self.empty)
        self.assertEqual("retrieval_failed", result["publication_result"]["publication"]["status"])

    def test_invalid_candidate_ref_cannot_reopen_reading_or_skip_review(self):
        self.converge()
        result = self.f.step({"action": "explain", "explanation_segments": [
            {"text": "资料事实。", "evidence_refs": ["unit:unissued"]},
        ]})
        self.assertEqual("agent_controlled_candidate_ref_not_issued", result["protocol_error"]["code"])
        self.assertEqual(["explain", "select", "stop"], result["allowed_actions"])
        self.assertNotIn("publication_result", result)

    def test_rejected_review_preserves_revision_and_cannot_bypass_review(self):
        self.converge()
        candidate = self.f.step({"action": "explain", "explanation_segments": [
            {"text": "资料中的事实。", "evidence_refs": ["unit:first"]},
        ]})
        rejected = self.review(candidate, supported=False)
        self.assertEqual(["revise", "stop"], rejected["allowed_actions"])
        self.assertNotIn("publication_result", rejected)

    def test_convergence_does_not_increase_exhausted_model_budget(self):
        self.f.step(self.args, extra_patches=self.empty)
        self.f.step(self.args, extra_patches=self.empty)
        result = self.f.step(self.args, round_number=16, extra_patches=self.empty)
        self.assertEqual([], result["allowed_actions"])
        self.assertNotEqual("published", result["publication_result"]["publication"]["status"])

    def test_feedback_does_not_block_a_corrected_lookup(self):
        self.f.step(self.args, extra_patches=self.empty)
        self.f.step(self.args, extra_patches=self.empty)
        result = self.f.step({**self.args, "literal_keyword": "另一个片段"}, extra_patches=self.empty)
        self.assertEqual("no_match", result["status"])
        self.assertIn("read", result["allowed_actions"])
        self.assertNotIn("publication_result", result)


if __name__ == "__main__":
    unittest.main()
