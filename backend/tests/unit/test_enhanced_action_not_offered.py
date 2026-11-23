"""Constructed enhanced state: real admission, feedback and publication; no LLM."""
import copy
import json
import re
import unittest
from unittest.mock import patch

from backend.tests.unit import test_composable_delivery_boundary as fixtures
from backend.tests.unit.test_chat_review_recovery import bind_dispatch
from app.services.agent_composable_delivery_service import publication_outcome, source_coverage
from app.services import agent_controlled_excerpt_tool_service as service
from app.services import document_evidence_presentation_service as presentation
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_section_attribution_service import KEY as SECTION_KEY, enforce_review


class EnhancedActionNotOfferedTests(unittest.TestCase):
    def assert_guidance_actions_are_allowed(self, receipt):
        def guidance_text(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if key.startswith("_host_"):
                        continue
                    if isinstance(child, str) and (key == "instruction" or key.endswith("_guidance")):
                        yield child
                    else:
                        yield from guidance_text(child)
            elif isinstance(value, list):
                for child in value:
                    yield from guidance_text(child)

        # Recognize affirmative tool directions. Descriptions of closed
        # actions and statements about subsequent review are not directions.
        action = r"(?:Query|Find|Read|Open|Select|Explain|Revise|Review|Stop)"
        names = rf"{action}(?:/{action})*"
        directive = re.compile(
            rf"\b(?:[Uu]se|then|through|resubmit|or) ({names})\b|"
            rf"\b({names})(?= (?:the|a |an |relevant|supported|to |may |only |if |must |submits|without))"
        )
        offered = {
            name.lower() for value in guidance_text(receipt)
            for a, b in directive.findall(value) for name in (a or b).split("/")
        }
        self.assertLessEqual(offered, set(receipt["allowed_actions"]),
                             f"Named guidance actions: {sorted(offered)}")

    def fixture(self):
        f = fixtures.DeliveryStateTransitions().fixture()
        # Host closed semantic Query after no progress, while delivered units
        # remain available. This is a real state constraint, not mocked admission.
        state = f.prior[-1]["_host_state"]
        state["query_no_progress_count"] = 2
        f.prior[-1]["allowed_actions"] = ["explain", "find", "read", "stop"]
        f.prior[-1]["_host_state_hash"] = canonical_sha256(state)
        return f

    def test_unoffered_query_has_no_retrieval_then_corrected_candidate_is_reviewed(self):
        f = self.fixture()
        before = copy.deepcopy(f.prior[-1]["_host_state"]["read_units"])
        with patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates") as retrieve:
            rejected = f.step({"action": "query", "query_text": "多药说明书"})
        retrieve.assert_not_called()
        self.assertEqual("protocol_error_recoverable", rejected["status"])
        self.assertEqual("agent_controlled_tool_transition_invalid", rejected["protocol_error"]["code"])
        self.assertEqual("query", rejected["protocol_error"]["rejected_action"])
        self.assertFalse(rejected["protocol_error"]["side_effect_committed"])
        self.assertNotIn("query", rejected["allowed_actions"])
        self.assertEqual(rejected["allowed_actions"], rejected["protocol_error"]["current_allowed_actions"])
        self.assertEqual(before, rejected["_host_state"]["read_units"])
        self.assertNotIn("publication_result", rejected)
        bounded = source_coverage(rejected["_host_state"])["bounded_read_result_text"]
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": f.first["text"], "evidence_refs": ["unit:first"]},
            {"text": bounded, "evidence_refs": ["unit:first"]}]})
        self.assertEqual(["review", "stop"], candidate["allowed_actions"])
        self.assertNotIn("publication_result", candidate, "Explain alone cannot publish")
        bind_dispatch(f, candidate["reviewer_context"])
        reviewed = f.step({"action": "review", "answer_support": "partial",
            "applicability_boundary": "within_source_scope", "segment_verdicts": ["supported"] * 2,
            "segment_support_bases": ["source_text", "bounded_read_result"]})
        publication = reviewed["publication_result"]["publication"]
        self.assertEqual("published", publication["status"])
        self.assertEqual("partial", publication["review"]["answer_support"])
        self.assertIn(bounded, publication["body_markdown"])
        self.assertTrue(publication["sources"], "partial facts retain source citations")

    def test_repeated_unoffered_query_closes_honestly_without_retrieval(self):
        f = self.fixture()
        args = {"action": "query", "query_text": "same unavailable question"}
        with patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates") as retrieve:
            f.step(args)
            terminal = f.step(args)
        retrieve.assert_not_called()
        self.assertEqual([], terminal["allowed_actions"])
        self.assertEqual("agent_controlled_repeated_query_no_progress",
                         terminal["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertEqual("insufficient_evidence", publication_outcome(terminal["publication_result"]["publication"]))

    def test_closed_receipt_keeps_page_facts_without_navigation_instructions(self):
        f = self.fixture()
        first = f.first["page_no"]
        f.invocation["frozen_target_json"]["execution_request"] = f"请说明第{first}页。"
        state = copy.deepcopy(f.prior[0]["_host_state"])
        state["reading_converged_after_no_progress"] = True
        receipt = service._budgeted_result(
            object(), invocation=f.invocation, context=f.base.context, prior=f.prior,
            budget=service._reading_budget(f.prior, f.policy), policy=f.policy,
            phase="query", status="ok", allowed_actions=[], host_state=state,
        )
        pages = receipt["requested_page_reading"]
        self.assertEqual([first], pages["requested_pages"])
        self.assertEqual([first], pages["read_pages"])
        self.assertEqual([], pages["missing_pages"])
        self.assertNotIn("Find", pages.get("instruction", ""))
        self.assertNotIn("then Read", pages.get("instruction", ""))
        self.assertNotIn("read", receipt["allowed_actions"])
        self.assertIn("explain", receipt["allowed_actions"])
        self.assertIn("unit:first", {unit["unit_ref"] for unit in receipt["units"]})
        self.assertNotIn("publication_result", receipt)

    def test_closed_reading_does_not_reopen_after_unoffered_find(self):
        f = self.fixture()
        state = f.prior[-1]["_host_state"]
        state["reading_converged_after_no_progress"] = True
        f.prior[-1]["allowed_actions"] = ["explain", "stop"]
        f.prior[-1]["_host_state_hash"] = canonical_sha256(state)
        with patch.object(service, "find_bound_units") as find:
            result = f.step({"action": "find", "literal_keyword": "地高辛", "evidence_gap": "未解决条件"})
        find.assert_not_called()
        self.assertEqual([], result["allowed_actions"])
        self.assertEqual("agent_controlled_reading_no_progress_after_delivery",
                         result["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertEqual("execution_failed", publication_outcome(result["publication_result"]["publication"]))

    def test_page_and_section_guidance_follows_final_v24_actions(self):
        for reason in ("readable", "read_only", "round_budget", "no_progress", "input_capacity"):
            with self.subTest(reason=reason):
                f = self.fixture()
                page = f.first["page_no"]
                pages_text = f"第{page}页、第{page + 1}页" if reason == "read_only" else f"第{page}页"
                f.invocation["frozen_target_json"]["execution_request"] = f"请说明{pages_text}【测试】章节。"
                state = copy.deepcopy(f.prior[0]["_host_state"])
                if reason == "no_progress":
                    state["reading_converged_after_no_progress"] = True
                measure = service._next_model_input_bytes
                if reason == "input_capacity":
                    def measure(result, _):
                        return 200000 if {"find", "read"} & set(result["allowed_actions"]) else 50000
                with patch.object(service, "_next_model_input_bytes", side_effect=measure):
                    receipt = service._budgeted_result(
                        object(), invocation={**f.invocation, "host_current_round": 14 if reason == "round_budget" else 13 if reason == "read_only" else 12},
                        context={**f.base.context, SECTION_KEY: [
                            {"document_id": f.first["doc_id"], "section_label": "测试"},
                        ], presentation.CONTEXT_KEY: presentation.CURRENT_VERSION},
                        prior=f.prior, budget=service._reading_budget(f.prior, f.policy),
                        policy={**f.policy, "evidence_presentation": True,
                                "evidence_presentation_version": presentation.CURRENT_VERSION},
                        phase="query", status="ok", allowed_actions=[], host_state=state,
                    )
                pages = receipt["requested_page_reading"]
                self.assertEqual([page, page + 1] if reason == "read_only" else [page], pages["requested_pages"])
                self.assertEqual([page], pages["read_pages"])
                self.assertEqual([page + 1] if reason == "read_only" else [], pages["missing_pages"])
                self.assertIn("unit:first", {unit["unit_ref"] for unit in receipt["units"]})
                self.assertNotIn("publication_result", receipt)
                permitted = state["terminal_input_budget"]["read_action_permitted"]
                model_text = json.dumps(
                    {key: value for key, value in receipt.items() if not key.startswith("_host_")},
                    ensure_ascii=False,
                )
                if reason == "readable":
                    self.assertTrue(permitted)
                    self.assertIn("Find the unresolved condition", model_text)
                    self.assertIn("先用标题附近", model_text)
                elif reason == "read_only":
                    self.assert_guidance_actions_are_allowed(receipt)
                    self.assertIn("read", receipt["allowed_actions"])
                    self.assertNotIn("find", receipt["allowed_actions"])
                    self.assertIn("read_refs", receipt)
                    self.assertNotRegex(model_text, r"(?i)\b(?:find (?:the|a distinctive|ranks)|find/read may)\b")
                else:
                    self.assertEqual(["explain", "stop"], receipt["allowed_actions"])
                    self.assertFalse(permitted)
                    self.assert_guidance_actions_are_allowed(receipt)
                    self.assertIn("章节标题不能支持正文事实", model_text)
                    self.assertNotRegex(
                        model_text,
                        r"(?i)\b(?:find (?:the|a distinctive)|then read|continue reading|read relevant|"
                        r"find/read (?:may|only)|use (?:read|a still-unread|normal navigation)|"
                        r"read its handle)\b|先用标题附近|继续(?:允许的)?(?:阅读|读取)",
                    )
                    if reason == "input_capacity":
                        self.assertTrue(state["reading_closed_for_input_budget"])

    def test_closed_review_rejection_and_unchanged_revision_only_report_reading_facts(self):
        f = self.fixture()
        page = f.first["page_no"]
        f.invocation["frozen_target_json"]["execution_request"] = f"请说明第{page}页、第{page + 1}页【测试】章节。"
        context = {**f.base.context, SECTION_KEY: [
            {"document_id": f.first["doc_id"], "section_label": "测试"},
        ]}
        state = f.prior[-1]["_host_state"]
        state["phase"] = "review_rejected"
        state["rejected_explanation"] = {"candidate_hash": "candidate", "segments": [
            {"segment_id": "seg-1", "evidence_unit_refs": ["unit:first"], "text": "本章的断言"},
        ]}
        state["rejected_review"] = enforce_review(
            {"answer_support": "direct", "support_assessment": "complete", "segment_reviews": [
                {"segment_id": "seg-1", "verdict": "supported", "evidence_unit_refs": ["unit:first"]},
            ]}, state["rejected_explanation"],
            [{**context[SECTION_KEY][0], "units": [{"unit_ref": "unit:first", "membership": "outside_section"}],
              "coverage": {"complete": False}}],
        )
        self.assertTrue(state["rejected_review"]["section_attribution_issues"])
        invocation = {**f.invocation, "host_current_round": 14, "args_json": {"action": "revise"}}
        for recover in (False, True):
            with self.subTest(unchanged=recover):
                kwargs = dict(invocation=invocation, context=context, prior=f.prior,
                              budget=service._reading_budget(f.prior, f.policy), policy=f.policy)
                if recover:
                    receipt = service._recoverable_protocol_result(
                        object(), **kwargs, failure_kind="agent_controlled_revision_invalid",
                        failure_details={"reason": "unchanged_candidate"}, model_input_bytes=0,
                    )
                    self.assertEqual("unchanged_candidate", receipt["protocol_error"]["details"]["reason"])
                else:
                    receipt = service._budgeted_result(
                        object(), **kwargs, phase="review_rejected", status="ok",
                        allowed_actions=["revise", "stop"], host_state=copy.deepcopy(state),
                    )
                self.assertEqual(["revise", "stop"], receipt["allowed_actions"])
                self.assertFalse(receipt["_host_state"]["terminal_input_budget"]["read_action_permitted"])
                pages = receipt["requested_page_reading"]
                self.assertEqual([page, page + 1], pages["requested_pages"])
                self.assertEqual([page], pages["read_pages"])
                self.assertEqual([page + 1], pages["missing_pages"])
                self.assertIn("unit:first", {unit["unit_ref"] for unit in receipt["units"]})
                self.assertIn(f.first["text"], {unit["text"] for unit in receipt["units"]})
                model_text = json.dumps(
                    {key: value for key, value in receipt.items() if not key.startswith("_host_")},
                    ensure_ascii=False,
                )
                self.assertIn("outside_section", model_text)
                self.assert_guidance_actions_are_allowed(receipt)
                self.assertIn("Use Revise", receipt["answer_guidance"])
                self.assertIn("Revise supported", receipt["completion_loop"]["instruction"])
                self.assertNotRegex(model_text,
                    r"需读取|继续(?:允许的)?(?:阅读|读取)|先用标题附近|(?i:find/read (?:may|only)|then read)")

    def test_repeated_read_feedback_uses_final_budget_filtered_actions(self):
        f = self.fixture()
        # Three models remain: Read + Explain + Review fits; Find additionally
        # requires Read and no longer fits. Mirrors the original round 15.
        result = service._recoverable_protocol_result(
            object(), invocation={**f.invocation, "host_current_round": 13, "args_json": {"action": "find"}},
            context=f.base.context, prior=f.prior, budget=service._reading_budget(f.prior, f.policy),
            policy=f.policy, failure_kind="agent_controlled_repeated_read_request", model_input_bytes=0,
            failure_details={"request_hash": "first-repeated-keyword"})
        self.assertNotIn("find", result["allowed_actions"])
        self.assertIn("read", result["allowed_actions"])
        instruction = result["protocol_error"]["instruction"]
        self.assertIn("Find is closed", instruction)
        self.assertNotIn("Change the keyword when Find", instruction)
        self.assertIn("Use a still-unread Host-issued read_ref", instruction)
        self.assert_guidance_actions_are_allowed(result)

    def test_exhausted_model_budget_cannot_promise_recovery(self):
        f = self.fixture()
        result = service._recoverable_protocol_result(
            object(), invocation={**f.invocation, "host_current_round": 16, "args_json": {"action": "query"}},
            context=f.base.context, prior=f.prior, budget=service._reading_budget(f.prior, f.policy),
            policy=f.policy, failure_kind="agent_controlled_tool_transition_invalid", model_input_bytes=0)
        self.assertEqual([], result["allowed_actions"])
        self.assertEqual("agent_controlled_protocol_retry_budget_exhausted",
                         result["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertEqual("execution_failed", publication_outcome(result["publication_result"]["publication"]))
