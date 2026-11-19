"""Constructed full Host chains; source/transport contracts, not model quality."""
import copy
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services import document_source_json_review_service as service
from app.services import document_source_limited_explanation_service as review
from app.services import agent_controlled_excerpt_tool_service as tool
from backend.tests.unit import test_composable_candidate_reference_protocol as fixtures
from backend.tests.unit.test_chat_review_recovery import bind_dispatch

VERSION = "default-agent-composable-review-decisions/v22"


def carrier(action):
    return {"action": action["action"], "review_json": json.dumps(action, ensure_ascii=False)}


def decision(ref="u1s1", verdict="supported"):
    return {"action": "review", "answer_support": "direct", "applicability_boundary": "within_source_scope",
        "segment_checks": [{"source_span_ids": [ref] if ref else [], "verdict": verdict}]}


class JsonReviewTests(unittest.TestCase):
    def test_explicit_page_requirement_blocks_early_answer_until_actual_read(self):
        from app.services.document_source_reading_service import ReadingBudget
        f = fixtures.CandidateReferenceProtocolTests().fixture(VERSION)
        f.second = {**f.second, "page_no": f.first["page_no"] + 1}
        f.second["source_identity"] = {**f.second["source_identity"], "page_no": f.second["page_no"]}
        first_page, second_page = f.first["page_no"], f.second["page_no"]
        f.invocation["frozen_target_json"]["execution_request"] = f"请依据第{first_page}页至第{second_page}页原文回答。"
        f.prior[0] = tool._budgeted_result(object(), invocation=f.invocation, context=f.base.context,
            prior=[], budget=ReadingBudget(max_total_bytes=48000,max_actions=12,action_count=1),
            policy=f.policy, phase="query",status="ok",allowed_actions=[],host_state=f.prior[0]["_host_state"])
        query = f.prior[0]
        self.assertEqual([second_page],query["requested_page_reading"]["missing_pages"])
        self.assertNotIn("explain",query["allowed_actions"])
        early=f.step({"action":"explain","explanation_segments":[{"text":"未读却称已读。","evidence_refs":["unit:first"]}]})
        self.assertEqual("protocol_error_recoverable",early["status"])
        self.assertNotIn("reviewer_context",early)
        found=f.step({"action":"find","literal_keyword":"第二步","evidence_gap":"续页未读"},extra_patches={
            "find_bound_units":{"status":"matched","matches":[{"open_ref":"open:second","page_no":second_page,"preview":"第二步","_host_identity":{}}]},
            "issue_anchor_window":{"cursor_ref":"cursor:around-second","_host_identity":{}}})
        self.assertNotIn("explain",found["allowed_actions"])
        self.assertEqual([second_page],found["requested_page_reading"]["missing_pages"])
        opened=f.step({"action":"read","read_ref":"open:second","evidence_gap":"读续页完整单元"},extra_patches={
            "open_bound_units":{"status":"opened","complete_units":[f.second]}})
        self.assertEqual([],opened["requested_page_reading"]["missing_pages"])
        self.assertIn("explain",opened["allowed_actions"])

    def test_two_unrelated_page_hits_do_not_satisfy_requested_continuation(self):
        from app.services.document_source_reading_service import ReadingBudget
        f=fixtures.CandidateReferenceProtocolTests().fixture(VERSION)
        f.invocation["frozen_target_json"]["execution_request"]="请依据第11页末至第12页连续原文回答。"
        state=copy.deepcopy(f.prior[0]["_host_state"])
        state["read_units"]=[dict(f.first,page_no=11),dict(f.second,page_no=12)]
        for unit in state["read_units"]:
            unit["source_identity"]={**unit["source_identity"],"page_no":unit["page_no"]}
        for windows, allowed in [([],False),([[11],[12]],False),([[11,12]],True)]:
            state["read_window_pages"]=windows
            result=tool._budgeted_result(object(),invocation=f.invocation,context=f.base.context,prior=[],
                budget=ReadingBudget(max_total_bytes=48000,max_actions=12,action_count=1),policy=f.policy,
                phase="query",status="ok",allowed_actions=[],host_state=copy.deepcopy(state))
            self.assertEqual([],result["requested_page_reading"]["missing_pages"])
            self.assertEqual(allowed,"explain" in result["allowed_actions"])
            self.assertEqual(allowed,result["requested_page_reading"]["continuous_window_read"])

    def test_page_locators_are_literal_bounded_navigation_not_medical_numbers(self):
        for text, expected in [("第11页末至第12页",[11,12]),("请看第 3～5 页",[3,4,5]),
            ("第2页与第4页",[2,4]),("治疗8～12周，每次20mg",[]),("第1至1000页",[])]:
            self.assertEqual(expected,tool._explicit_source_pages(text))

    def fixture(self, enabled=True):
        f = fixtures.CandidateReferenceProtocolTests().fixture(VERSION)
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": "资料中的完整事实。", "evidence_refs": ["unit:first"]}]}, extra_patches={
                "get_settings": SimpleNamespace(document_source_quote_experiment_enabled=True,
                    default_agent_json_review_enabled=enabled),
            })
        self.assertIn("reviewer_context", candidate, candidate)
        bind_dispatch(f, candidate["reviewer_context"])
        return f, candidate

    def test_default_off_and_native_v22_unchanged(self):
        from app.core.config import get_settings
        try:
            with patch.dict(os.environ, {"DEFAULT_AGENT_JSON_REVIEW_ENABLED": "false"}):
                get_settings.cache_clear()
                self.assertFalse(get_settings().default_agent_json_review_enabled)
        finally:
            get_settings.cache_clear()
        f, candidate = self.fixture(False)
        self.assertNotIn("json_review", candidate["reviewer_context"])
        result = f.step({"action": "review", "answer_support": "direct", "applicability_boundary": "within_source_scope",
                        "segment_verdicts": ["supported"]})
        self.assertEqual("published", result["publication_result"]["publication"]["status"])
        f, _ = self.fixture(False)
        self.assertNotEqual("published", f.step(carrier(decision()))["publication_result"]["publication"]["status"])

    def test_json_review_enters_actual_publication_and_preserves_frozen_text_hashes(self):
        f, candidate = self.fixture()
        original = copy.deepcopy(candidate)
        # Fixture returns default OFF on this next action, simulating reload.
        result = f.step(carrier(decision()))
        publication = result["publication_result"]["publication"]
        self.assertEqual("published", publication["status"], result)
        self.assertEqual(original, candidate)
        self.assertEqual(candidate["candidate"]["candidate_hash"], publication["review"]["candidate_hash"])
        self.assertEqual(candidate["reviewer_context"]["evidence_hash"], publication["review"]["evidence_hash"])
        self.assertEqual(candidate["candidate"]["segments"][0]["text"], publication["segments"][0]["text"])

    def test_format_recovery_is_optional_for_each_frozen_object(self):
        for question in ("这个用药标签有什么要求？", "收费规则要求什么？", "检验标本有什么要求？"):
            with self.subTest(question=question):
                f = fixtures.CandidateReferenceProtocolTests().fixture(VERSION)
                f.invocation["frozen_target_json"]["execution_request"] = question
                candidate = f.step(
                    {"action": "explain", "explanation_segments": [
                        {"text": "资料中的完整事实。", "evidence_refs": ["unit:first"]},
                    ]},
                    extra_patches={"get_settings": SimpleNamespace(
                        document_source_quote_experiment_enabled=True, default_agent_json_review_enabled=True,
                    )},
                )
                ctx = candidate["reviewer_context"]
                self.assertEqual(2, ctx["review_execution"]["max_attempts"])
                self.assertEqual("protocol_unavailable", ctx["review_execution"]["truncation_disposition"])
                self.assertEqual((1, 1, 0), tool._completion_action_costs(candidate["_host_state"], f.policy)["review"])
                bind_dispatch(f, ctx)
                self.assertEqual("published", f.step(carrier(decision()))["publication_result"]["publication"]["status"])

    def test_rejection_native_revision_complete_json_recheck_and_stale_review(self):
        for stale in (False, True):
            f, candidate = self.fixture()
            rejected = f.step(carrier(decision(verdict="unsupported")))
            self.assertEqual("candidate_rejected_revision_available", rejected["status"], rejected)
            revised = f.step({"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
                "explanation_segments": [{"text": "保留限定条件的事实。", "evidence_refs": ["unit:first"]}]})
            self.assertIn("json_review", revised["reviewer_context"], revised)
            self.assertNotIn("publication_result", revised)
            if not stale:
                bind_dispatch(f, revised["reviewer_context"])
            result = f.step(carrier(decision()))
            published = result["publication_result"]["publication"]
            self.assertEqual(not stale, published["status"] == "published", result)
            if not stale:
                self.assertEqual(revised["candidate"]["candidate_hash"], published["review"]["candidate_hash"])
                self.assertNotEqual(candidate["candidate"]["candidate_hash"], published["review"]["candidate_hash"])

    def test_no_progress_revision_does_not_request_new_review(self):
        f, candidate = self.fixture()
        f.step(carrier(decision(verdict="conflict")))
        result = f.step({"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
            "explanation_segments": [{"text": "资料中的完整事实。", "evidence_refs": ["unit:first"]}]})
        self.assertNotIn("reviewer_context", result)
        self.assertNotIn("publication_result", result)
        self.assertEqual("agent_controlled_revision_invalid", result["protocol_error"]["code"])
        self.assertEqual("unchanged_candidate", result["protocol_error"]["details"]["reason"])
        self.assertIn("identical", result["protocol_error"]["instruction"])
        self.assertEqual(candidate["candidate"], result["rejected_candidate"])
        self.assertTrue(result["_host_state"]["json_review_enabled"])
        repeated = f.step({"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
            "explanation_segments": [{"text": "资料中的完整事实。", "evidence_refs": ["unit:first"]}]})
        self.assertEqual("agent_controlled_revision_no_progress", repeated["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertNotEqual("published", repeated["publication_result"]["publication"]["status"])

    def test_changed_revision_after_no_progress_feedback_can_be_reviewed(self):
        f, candidate = self.fixture()
        f.step(carrier(decision(verdict="conflict")))
        args = {"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
                "explanation_segments": [{"text": "资料中的完整事实。", "evidence_refs": ["unit:first"]}]}
        f.step(args)
        revised = f.step({**args, "explanation_segments": [{"text": "修订后的事实。", "evidence_refs": ["unit:first"]}]})
        self.assertIn("reviewer_context", revised)
        self.assertNotEqual(candidate["candidate"]["candidate_hash"], revised["candidate"]["candidate_hash"])

    def test_strict_raw_json_stop_and_no_native_downgrade(self):
        good = json.dumps(decision())
        bad = [good[:-1], "```json\n" + good[:-1], good + good,
            "说明：\n```json\n" + good + "\n```", "```json\n" + good + "\n```\n继续说明",
            "```python\n" + good + "\n```", "```json\n" + good + "\n```\n```json\n" + good + "\n```",
            good.replace('"direct"', 'NaN'), good.replace('"action": "review"', '"action":"stop","action":"review"'),
            good.replace('"verdict": "supported"', '"verdict":"unknown","verdict":"supported"')]
        for raw in bad:
            f, _ = self.fixture()
            result = f.step({"action": "review", "review_json": raw})
            self.assertNotEqual("published", result["publication_result"]["publication"]["status"], raw)
        for args in ({"action": "review", "segment_verdicts": ["supported"], "answer_support": "direct",
                      "applicability_boundary": "within_source_scope"}, {"action": "stop"},
                     {"action": "stop", "review_json": good}):
            f, _ = self.fixture()
            result = f.step(args)
            self.assertEqual("limited_explanation_json_response_invalid", result["publication_result"]["retrieval_meta"]["failure_kind"])
        f, _ = self.fixture()
        self.assertNotEqual("published", f.step(carrier({"action": "stop"}))["publication_result"]["publication"]["status"])

    def test_shared_review_envelopes(self):
        cases = json.loads((Path(__file__).resolve().parents[3] / "agent-runtime/src/test/fixtures/json-review-envelopes.json").read_text())
        for item in cases:
            with self.subTest(item["name"]):
                f, candidate = self.fixture()
                ctx = candidate["reviewer_context"]
                args = {"action": "review", "review_json": item["text"]}
                if item["valid"]:
                    result = service.bind_json_review(ctx, args, dispatched_review_context_hash=ctx["review_context_hash"])
                    self.assertEqual("review", result["action"])
                    self.assertEqual(item["text"], args["review_json"])
                else:
                    with self.assertRaises(ValueError):
                        service.bind_json_review(ctx, args, dispatched_review_context_hash=ctx["review_context_hash"])

    def test_outer_slice_preserves_string_punctuation(self):
        body = json.dumps({"text": "``` { } \" \\ \n```"})
        for suffix in ("", "\n```\r\n"):
            self.assertEqual(body, service.json_review_body("```json\n" + body + suffix))

    def test_complete_json_envelope_preserves_content_and_checks_optional_segment_identity(self):
        for prefix, suffix in (("", ""), ("```json\n", ""), ("```json\n", "\n```"), (" \r\n```\r\n", "\r\n``` \r\n")):
            f, candidate = self.fixture()
            action = decision()
            action["segment_checks"][0]["segment_id"] = "segment-1"
            raw = prefix + json.dumps(action) + suffix
            result = f.step({"action": "review", "review_json": raw})
            self.assertEqual("published", result["publication_result"]["publication"]["status"], result)
            self.assertEqual(candidate["candidate"]["candidate_hash"], result["publication_result"]["publication"]["review"]["candidate_hash"])
        f, _ = self.fixture()
        action = decision()
        action["segment_checks"][0]["explanation"] = "must not be discarded"
        self.assertNotEqual("published", f.step(carrier(action))["publication_result"]["publication"]["status"])
        f = fixtures.CandidateReferenceProtocolTests().fixture(VERSION)
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": "第一个事实。", "evidence_refs": ["unit:first"]},
            {"text": "第二个事实。", "evidence_refs": ["unit:first"]},
        ]}, extra_patches={"get_settings": SimpleNamespace(document_source_quote_experiment_enabled=True,
            default_agent_json_review_enabled=True)})
        bind_dispatch(f, candidate["reviewer_context"])
        action = decision()
        action["segment_checks"] *= 2
        action["segment_checks"] = [dict(row, segment_id=key) for row,key in zip(action["segment_checks"], ["segment-2", "segment-1"])]
        result = f.step(carrier(action))
        self.assertEqual("limited_explanation_json_segment_identity_invalid", result["publication_result"]["retrieval_meta"]["failure_kind"])

    def test_missing_unknown_duplicate_spans_and_source_drift_fail_closed(self):
        for ids in ([], ["unknown"], ["u1s1", "u1s1"]):
            f, _ = self.fixture()
            action = decision()
            action["segment_checks"][0]["source_span_ids"] = ids
            result = f.step(carrier(action))
            self.assertNotEqual("published", result["publication_result"]["publication"]["status"])
        f, _ = self.fixture()
        with patch.object(tool, "_revalidate_scoped_candidates", side_effect=ValueError("source_hash_invalid")):
            self.assertNotEqual("published", f.step(carrier(decision()))["publication_result"]["publication"]["status"])

    def test_delivered_but_uncited_span_reaches_existing_revision_feedback(self):
        f = fixtures.CandidateReferenceProtocolTests().fixture(VERSION)
        f.prior[0]["_host_state"]["read_units"].append(f.second)
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": "完整事实。", "evidence_refs": ["unit:first"]}]}, extra_patches={
                "get_settings": SimpleNamespace(document_source_quote_experiment_enabled=True,
                    default_agent_json_review_enabled=True),
            })
        bind_dispatch(f, candidate["reviewer_context"])
        result = f.step(carrier(decision("u2s1")))
        self.assertEqual("candidate_rejected_revision_available", result["status"], result)
        self.assertIsNone(result["_host_state"]["rejected_review"])
        self.assertIsNotNone(result["_host_state"]["rejected_review_diagnostic"])
        self.assertEqual(["unit:first"], result["rejected_candidate"]["cited_unit_refs"])

    def test_complete_unicode_cross_page_text_and_position_binding(self):
        fixture = json.loads((Path(__file__).resolve().parents[3] / "agent-runtime/src/test/fixtures/host-review-v22.json").read_text())
        old = fixture["reviewer_context"]
        ctx = service.with_json_review(old)
        self.assertEqual(old["evidence"], ctx["evidence"])
        self.assertEqual(old["candidate"], ctx["candidate"])
        wire = review.project_isolated_review_model_request(ctx)
        self.assertIsNone(wire["tools"])
        self.assertIsNone(wire["parallel_tool_calls"])
        self.assertNotIn("Call document_source_quote", wire["messages"][0]["content"])
        self.assertNotIn("segment_verdicts", wire["messages"][0]["content"])
        body = json.loads(wire["messages"][1]["content"])
        for original, visible in zip(ctx["evidence"]["units"], body["evidence"]["units"]):
            self.assertEqual(original["text"], "".join(s["text"] for s in visible["text_spans"]))
        action = decision()
        action["segment_checks"][0]["source_span_ids"] = ["u1s1", "u2s1"]
        bound = service.bind_json_review(ctx, carrier(action), dispatched_review_context_hash=ctx["review_context_hash"])
        self.assertEqual(["unit-1", "unit-2"], bound["segment_reviews"][0]["evidence_refs"])
        altered = copy.deepcopy(ctx)
        altered["json_review"]["source_view"]["units"][0]["text_spans"][0]["text"] += "伪造"
        altered["review_context_hash"] = review._object_hash({k: v for k, v in altered.items() if k != "review_context_hash"})
        with self.assertRaisesRegex(ValueError, "json_contract_invalid"):
            review.project_isolated_review_agent_context(altered)

    def test_correct_span_identity_is_not_semantic_support_or_permission_to_expand_refs(self):
        fixture = json.loads((Path(__file__).resolve().parents[3] / "agent-runtime/src/test/fixtures/host-review-v22.json").read_text())
        old = fixture["reviewer_context"]
        # Candidate cites only prefix; the other complete fragment is read context.
        old["candidate"]["segments"][0]["evidence_unit_refs"] = ["unit-1"]
        old["candidate"]["cited_unit_refs"] = ["unit-1"]
        old["candidate"]["candidate_hash"] = review._object_hash({k: v for k, v in old["candidate"].items() if k != "candidate_hash"})
        old["candidate_hash"] = old["candidate"]["candidate_hash"]
        old["review_contract"]["candidate_hash"] = old["candidate_hash"]
        old["evidence"]["candidate_cited_unit_refs"] = ["unit-1"]
        old["evidence"]["units"][1]["usage"] = "read_context"
        old["evidence_hash"] = review._object_hash(old["evidence"])
        old["review_contract"]["evidence_hash"] = old["evidence_hash"]
        ctx = service.with_json_review(review.with_evidence_model_view(old))
        bound = service.bind_json_review(ctx, carrier(decision("u2s1")), dispatched_review_context_hash=ctx["review_context_hash"])
        with self.assertRaises(review.ReviewUnboundSegmentRefsError):
            review.validate_isolated_review_response(ctx, {k: v for k, v in bound.items() if k != "action"})
        # A model's wrong support decision on the real prefix is NOT detectable
        # by identity validation; retain this known semantic-risk boundary.
        bound = service.bind_json_review(ctx, carrier(decision("u1s1")), dispatched_review_context_hash=ctx["review_context_hash"])
        checked = review.validate_isolated_review_response(ctx, {k: v for k, v in bound.items() if k != "action"})
        self.assertTrue(review.review_allows_publication(checked))
