"""Delivery obligations, source targeting and budgets; no model calls."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from app.services.agent_composable_delivery_service import (
    freeze_delivery_requirement, publication_outcome, combined_outcome,
    request_scope, independent_request_scope,
)
from app.services.agent_controlled_excerpt_contract_service import (
    COMPOSABLE_DELIVERY_CONTRACT_VERSION as VERSION,
    COMPOSABLE_REVIEW_DECISIONS_CONTRACT_VERSION as OLD,
    controlled_contract_policy, controlled_contract_limits,
)
from app.services import agent_controlled_excerpt_tool_service as tool


class DeliveryBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.docs = [
            {"source_document_id": "a", "document_title": "甲共识(2012更新版).pdf"},
            {"source_document_id": "b", "document_title": "乙指南.pdf"},
        ]
        self.policy = controlled_contract_policy(VERSION)

    def test_explanation_is_default_and_mixed_request_is_not_excerpt(self):
        for text in ["剂量和频次是多少", "请给原文并解释", "引用原文后比较两个建议", "请说明原文", "只要原文，然后告诉我怎么做", "只要原文并给出结论"]:
            self.assertEqual("explanation", freeze_delivery_requirement(text, self.docs)["mode"])

    def test_only_explicit_literal_delivery_is_excerpt(self):
        for text in ["只要原文摘录", "请仅摘录相关原文，不要解释", "Only quote the source text, no explanation"]:
            self.assertEqual("excerpt", freeze_delivery_requirement(text, self.docs)["mode"])

    def test_named_source_is_distinct_from_authorized_scope(self):
        result = freeze_delivery_requirement("根据《甲共识（2012更新版）》回答", self.docs)
        self.assertEqual(["a"], result["target_document_ids"])
        self.assertEqual(2, len(self.docs))

    def test_deictic_source_uses_explicit_history_not_medical_claim(self):
        result = freeze_delivery_requirement("该共识的方案是什么", self.docs,
            history=[{"role": "user", "content": "根据《甲共识(2012更新版)》回答"}])
        self.assertEqual(["a"], result["target_document_ids"])
        self.assertNotIn("evidence", result)

    def test_history_can_resolve_a_single_title_but_not_multiple_assistant_sources(self):
        for content, ambiguous in [("依据《乙指南》的段落", False), ("引用《乙指南》及《甲共识(2012更新版)》", True)]:
            result = freeze_delivery_requirement("该指南如何说明", self.docs,
                [{"role": "assistant", "content": content}])
            self.assertEqual(ambiguous, result["needs_clarification"])
            self.assertNotIn("evidence", result)
            if not ambiguous:
                self.assertEqual(["b"], result["target_document_ids"])

    def test_ambiguous_or_unavailable_named_source_needs_clarification(self):
        for text in ["该共识的方案是什么", "根据《丙指南》回答"]:
            self.assertTrue(freeze_delivery_requirement(text, self.docs)["needs_clarification"])

    def test_multiple_explicit_sources_are_preserved(self):
        self.assertEqual(["a", "b"], freeze_delivery_requirement(
            "比较《甲共识(2012更新版)》与《乙指南》", self.docs)["target_document_ids"])

    def test_reference_cannot_jump_over_an_intervening_topic(self):
        result = freeze_delivery_requirement("该共识怎么说", self.docs, [
            {"role":"user","content":"根据《甲共识(2012更新版)》回答"},
            {"role":"assistant","content":"已经回答。"},
            {"role":"user","content":"请写一首关于海洋的诗。"},
            {"role":"assistant","content":"海面泛着蓝色的光。"},
        ])
        self.assertTrue(result["needs_clarification"])
        self.assertEqual([], result["target_document_ids"])

    def test_new_task_requires_disjoint_complete_original_request_clause(self):
        request = "请查资料中的操作步骤。\n请用 Skill 做一张图。\n请查另一资料中的实验限制。"
        first = request.splitlines()[0]; second = request.splitlines()[2]
        scope = request_scope(request, first)
        self.assertEqual((0,len(first)), scope)
        self.assertEqual((request.index(second),len(request)), independent_request_scope(request, second, [list(scope)]))
        for reformulation in ["换词查操作", "操作", first, request]:
            self.assertIsNone(independent_request_scope(request,reformulation,[list(scope)]))

    def test_unrelated_parent_tool_rounds_do_not_consume_local_model_budget(self):
        state={"local_start_parent_round":3,"parent_model_round":12,"tool_action_count":4,
               "unrelated_parent_rounds":[6,7,8,9],"reading_budget":{"action_count":2}}
        counts=tool._completion_loop_budget(state,self.policy)
        self.assertEqual(5,counts["local_model_calls"])
        self.assertEqual(11,counts["remaining_local_models"])
        self.assertEqual(36,counts["remaining_parent_models"])

    def test_requery_reserves_full_explain_review_chain(self):
        state = {"delivery_mode": "explanation", "read_units": [{}], "local_start_parent_round": 0,
                 "parent_model_round": 14, "tool_action_count": 10}
        self.assertNotIn("query", tool._allowed_actions_for_state("completed", state, self.policy))
        self.assertIn("local_model_calls", tool._completion_filter_diagnostics(state, self.policy)["blocked_actions"]["query"])

    def test_global_answer_requires_bound_whole_request_coverage_verdict(self):
        direct={"status":"published","review":{"answer_support":"direct"}}
        self.assertEqual("partial",combined_outcome([direct]))
        self.assertEqual("partial",combined_outcome([direct,direct],delivery_coverage="partial"))
        self.assertEqual("answered",combined_outcome([direct],"publication_only",delivery_coverage="complete"))
        self.assertEqual("partial",combined_outcome([direct],"required",delivery_coverage="complete"))

    def test_new_contract_does_not_enable_v23_or_increase_limits(self):
        self.assertEqual(controlled_contract_limits(OLD), controlled_contract_limits(VERSION))
        self.assertFalse(self.policy.get("candidate_delta_revision", False))
        self.assertFalse(self.policy.get("review_failure_diagnostics", False))

    def test_new_query_requires_entire_explanation_chain_before_admission(self):
        self.assertEqual({"query"}, tool._expected_actions([], self.policy, current_round=40))
        self.assertEqual(set(), tool._expected_actions([], self.policy, current_round=44))
        self.assertEqual({"query"}, tool._expected_actions([], self.policy, current_round=44, delivery_mode="excerpt"))
        self.assertEqual({"query"}, tool._expected_actions([], controlled_contract_policy(OLD), current_round=47))

    def test_explanation_does_not_offer_select_but_can_reuse_units(self):
        state = {"delivery_mode": "explanation", "read_units": [{"candidate_id": "unit:1"}],
            "local_start_parent_round": 0, "parent_model_round": 1, "tool_action_count": 1}
        actions = tool._allowed_actions_for_state("query", state, self.policy)
        self.assertIn("explain", actions)
        self.assertNotIn("select", actions)

    def test_excerpt_still_offers_select(self):
        state = {"delivery_mode": "excerpt", "read_units": [{}], "local_start_parent_round": 0,
                 "parent_model_round": 1, "tool_action_count": 1}
        self.assertIn("select", tool._allowed_actions_for_state("query", state, self.policy))

    def test_published_excerpt_is_not_answered(self):
        self.assertEqual("excerpt_only", publication_outcome({"status": "published", "mode": "controlled_full_unit_excerpt"}))

    def test_partial_or_missing_does_not_become_whole_document_absence(self):
        self.assertEqual("insufficient_evidence", publication_outcome({"status": "no_qualified_excerpt"}))
        self.assertEqual("partial", publication_outcome({"status": "published", "review": {"answer_support": "partial"}}))

    def test_later_failure_keeps_supported_partial_and_excerpt_cannot_hide_gap(self):
        direct = {"status": "published", "review": {"answer_support": "direct"}}
        self.assertEqual("partial", combined_outcome([direct, {"status": "retrieval_failed"}]))
        self.assertEqual("partial", combined_outcome([direct], failed_local_count=1))
        self.assertEqual("insufficient_evidence", combined_outcome([
            {"status": "published"}, {"status": "no_qualified_excerpt"}]))
        self.assertEqual("needs_clarification", combined_outcome([{"status": "clarification_required"}]))

    def test_protocol_qualified_does_not_override_unresolved_semantic_review(self):
        self.assertEqual("partial", combined_outcome(
            [{"status": "published", "review": {"answer_support": "direct"}}], "required"))


class GenericScopeResolutionTests(unittest.TestCase):
    Q01 = "根据知识库资料，奥美拉唑口服制剂的适应证有哪些？请列出对应的依据来源。"
    Q03 = "LPRD患者的饮食和生活方式调整有哪些具体建议？请根据知识库资料回答并提供来源。"
    Q12 = "请根据胆道外科抗菌药物规范化应用共识，分别说明I级和II级急性胆道感染的经验方案、开始用药时机及疗程；如有特殊菌血症条件请保留。"

    def setUp(self):
        self.docs = [
            {"source_document_id": "a", "document_title": "甲共识(2012更新版).pdf"},
            {"source_document_id": "b", "document_title": "甲共识(2019更新版).pdf"},
            {"source_document_id": "c", "document_title": "乙指南.pdf"},
            {"source_document_id": "d", "document_title": "胆道外科抗菌药物规范化应用专家共识(2019版).pdf"},
        ]

    def test_generic_scope_does_not_request_a_document_name(self):
        for question in [self.Q01, self.Q03, "根据资料回答：适应证有哪些？",
                         "根据资料回答：指南和共识的建议有哪些？",
                         "依据全部已授权资料回答", "依据已授权的全部资料回答",
                         "参照知识库中的资料，说明建议", "根据所有资料回答"]:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, self.docs)
                self.assertFalse(result["needs_clarification"])
                self.assertEqual([], result["target_document_ids"])
                self.assertEqual("explanation", result["mode"])

    def test_source_verb_with_generic_noun_is_not_a_named_source(self):
        # Only a quoted title or a library title names a document. A source
        # verb before a generic noun or an unquoted unknown name stays generic
        # scope and never clarifies.
        for question in ["比较这两份资料", "所依据指南", "给出依据和对应资料",
                         self.Q12, "根据知识库资料及胆道外科抗菌药物规范化应用共识回答",
                         "根据知识库资料 及胆道外科抗菌药物规范化应用共识回答",
                         "根据资料，参照未知共识回答", "根据资料管理指南回答",
                         "根据2024版知识库资料回答", "根据特定资料回答"]:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, self.docs)
                self.assertFalse(result["needs_clarification"])
                self.assertEqual([], result["target_document_ids"])
        for question, expected in [("比较《甲共识(2012更新版)》与《乙指南》这两份资料", ["a", "c"]),
                                   ("所依据指南为《乙指南》", ["c"]),
                                   ("给出依据和对应资料，依据乙指南回答", ["c"])]:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, self.docs)
                self.assertFalse(result["needs_clarification"])
                self.assertEqual(expected, result["target_document_ids"])
        for question in ["所依据指南为《丙指南》", "给出依据和对应资料《不存在的资料》"]:
            with self.subTest(question=question):
                self.assertTrue(freeze_delivery_requirement(question, self.docs)["needs_clarification"])

    def test_generic_scope_keeps_exact_titles_and_multiple_versions(self):
        for question, expected in [
            ("根据知识库资料及《乙指南》回答", ["c"]),
            ("根据全部已授权资料，比较《甲共识(2012更新版)》与《甲共识(2019更新版)》", ["a", "b"]),
            ("根据知识库资料，依据甲共识(2019更新版)回答", ["b"]),
        ]:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, self.docs)
                self.assertFalse(result["needs_clarification"])
                self.assertEqual(expected, result["target_document_ids"])

    def test_scope_words_are_not_unquoted_document_titles(self):
        docs = self.docs + [{"source_document_id": "generic", "document_title": "知识库资料.pdf"}]
        generic = freeze_delivery_requirement(self.Q01, docs)
        self.assertFalse(generic["needs_clarification"])
        self.assertEqual([], generic["target_document_ids"])
        exact = freeze_delivery_requirement("根据《知识库资料》回答", docs)
        self.assertFalse(exact["needs_clarification"])
        self.assertEqual(["generic"], exact["target_document_ids"])

    def test_frozen_43_document_scope_reproduction(self):
        fixture = Path(__file__).resolve().parents[1] / "fixtures" / "deep_retrieval_a4_frozen_scope.json"
        snapshot = json.loads(fixture.read_text())
        cases, documents = snapshot["cases"], snapshot["documents"]
        self.assertEqual(["Q01", "Q03", "Q12"], [case["case_id"] for case in cases])
        self.assertEqual(43, len(documents))
        for case in cases:
            with self.subTest(case_id=case["case_id"]):
                self.assertTrue(case["before_needs_clarification"])
                result = freeze_delivery_requirement(case["question"], documents)
                self.assertFalse(result["needs_clarification"])
                self.assertEqual([], result["target_document_ids"])

    def test_unresolved_specific_names_are_not_generic_scope(self):
        for question in ["根据《不存在的资料》回答", "根据知识库资料及《不存在的资料》回答",
                         "根据甲共识(2012更新版)(2024版)回答",
                         "根据知识库资料，依据《甲共识(2024更新版)》回答"]:
            with self.subTest(question=question):
                self.assertTrue(freeze_delivery_requirement(question, self.docs)["needs_clarification"])

    def test_generic_scope_does_not_resolve_duplicate_titles(self):
        docs = self.docs + [{"source_document_id": "duplicate", "document_title": "乙指南.pdf"}]
        for question in ["根据《乙指南》回答", "根据知识库资料，依据乙指南回答"]:
            with self.subTest(question=question):
                self.assertTrue(freeze_delivery_requirement(question, docs)["needs_clarification"])

    def test_generic_scope_preserves_nearby_history_only(self):
        question = "根据知识库资料，该共识的建议是什么？"
        recent = [{"role": "user", "content": "根据《甲共识(2012更新版)》回答"}]
        result = freeze_delivery_requirement(question, self.docs, recent)
        self.assertFalse(result["needs_clarification"])
        self.assertEqual(["a"], result["target_document_ids"])
        for history in [[], recent + [{"role": "user", "content": "请写一首诗"}]]:
            with self.subTest(history=history):
                self.assertTrue(freeze_delivery_requirement(question, self.docs, history)["needs_clarification"])

    def test_selected_scope_stays_empty_or_within_frozen_set(self):
        for question in ["根据所选资料回答", "根据已选资料回答", "根据选中的资料回答"]:
            with self.subTest(question=question):
                empty = freeze_delivery_requirement(question, self.docs, selected_document_ids=[])
                self.assertTrue(empty["needs_clarification"])
                self.assertEqual([], empty["target_document_ids"])
                selected = freeze_delivery_requirement(question, self.docs, selected_document_ids=["c"])
                self.assertFalse(selected["needs_clarification"])
                self.assertEqual(["c"], selected["target_document_ids"])
        result = freeze_delivery_requirement(self.Q01, self.docs, selected_document_ids=["c"])
        self.assertFalse(result["needs_clarification"])
        self.assertEqual([], result["target_document_ids"])
        conflict = freeze_delivery_requirement("根据所选资料和《甲共识(2012更新版)》回答",
                                              self.docs, selected_document_ids=["c"])
        self.assertTrue(conflict["needs_clarification"])
        self.assertEqual(["c"], conflict["target_document_ids"])


class DeliveryStateTransitions(unittest.TestCase):
    def fixture(self, mode="explanation"):
        from backend.tests.unit.test_composable_candidate_reference_protocol import CandidateReferenceProtocolTests
        from app.services.agent_runtime_contracts import canonical_sha256
        f = CandidateReferenceProtocolTests().fixture(VERSION)
        f.policy = controlled_contract_policy(VERSION)
        f.contract["document_context"]["delivery_requirement"] = {
            "schema_version": "composable-delivery-requirement/v1", "mode": mode,
            "target_document_ids": [], "needs_clarification": False,
        }
        f.invocation["frozen_target_json"]["composable_qfo_contract_hash"] = canonical_sha256(f.contract)
        state = f.prior[0]["_host_state"]
        state["delivery_mode"] = mode
        f.prior[0]["_host_state_hash"] = canonical_sha256(state)
        f.prior[0]["allowed_actions"] = sorted(tool._allowed_actions_for_state("query", state, f.policy))
        return f

    def explain(self, f):
        return f.step({"action": "explain", "explanation_segments": [
            {"text": "资料中的完整事实。", "evidence_refs": ["unit:first"]}]})

    def review(self, f, candidate, verdict="supported"):
        from app.services.agent_runtime_contracts import canonical_sha256
        projection = {**f.invocation["host_context"], "schema_version": "agent-terminal-input-budget/v2",
                      "dispatched_review_context_hash": candidate["reviewer_context"]["review_context_hash"]}
        projection["context_hash"] = canonical_sha256({k: v for k, v in projection.items() if k != "context_hash"})
        f.invocation["host_context"] = projection
        return f.step({"action": "review", "answer_support": "direct" if verdict == "supported" else "partial",
                       "applicability_boundary": "within_source_scope", "segment_verdicts": [verdict],
                       "segment_support_bases":["source_text"]})

    def test_real_explain_review_publishes_and_preserves_units_without_query_reset(self):
        f = self.fixture()
        candidate = self.explain(f)
        self.assertEqual("default-agent-controlled-excerpt-tool/v22", candidate["reviewer_context"]["tool_contract_version"])
        result = self.review(f, candidate)
        self.assertEqual("published", result["publication_result"]["publication"]["status"], result)
        self.assertIn("query", result["allowed_actions"])
        self.assertIn("find", result["allowed_actions"])
        self.assertIn("explain", result["allowed_actions"])
        self.assertEqual(["unit:first"], [u["candidate_id"] for u in result["_host_state"]["read_units"]])
        self.assertIsNone(result["_host_state"].get("pending_explanation"))
        self.assertFalse(result["terminal"])
        rows = [{"status": "succeeded", "effect_committed": True, "result_json": r} for r in f.prior]
        restored = tool._prior_results(object(), f.invocation, f.policy, rows_override=rows)
        self.assertEqual(3, len(restored))
        self.assertIn("query", tool._expected_actions(restored, f.policy, current_round=3))
        with patch.object(tool, "_prior_results", return_value=restored):
            tool.assert_composable_local_model_round(object(), run_id="r", attempt_id="a",
                frozen_target=f.invocation["frozen_target_json"], next_round=20)

    def test_illegal_select_does_not_publish_and_keeps_explanation_available(self):
        f = self.fixture()
        result = f.step({"action": "select", "select_refs": ["unit:first"]})
        self.assertNotIn("publication_result", result)
        self.assertIn("explain", result["allowed_actions"])

    def test_literal_select_retains_scope_and_future_reading_without_query(self):
        f = self.fixture("excerpt")
        result = f.step({"action": "select", "select_refs": ["unit:first"]})
        self.assertEqual("published", result["publication_result"]["publication"]["status"])
        self.assertIn("find", result["allowed_actions"])
        self.assertIn("query", result["allowed_actions"])
        self.assertFalse(result["terminal"])

    def test_rejected_candidate_cannot_restart_or_select_under_new_query_text(self):
        f = self.fixture()
        rejected = self.review(f, self.explain(f), "unknown")
        self.assertIn("revise", rejected["allowed_actions"])
        for args in [{"action": "query", "query_text": "完全不同的名字"}, {"action": "select", "select_refs": ["unit:first"]}]:
            result = f.step(args)
            self.assertNotEqual("published", (result.get("publication_result") or {}).get("publication", {}).get("status"))
            self.assertNotIn("query", result["allowed_actions"])
            self.assertNotIn("select", result["allowed_actions"])

    def test_old_contract_still_restores_local_reset(self):
        from app.services.agent_runtime_contracts import canonical_sha256
        f = self.fixture("excerpt")
        result = f.step({"action": "select", "select_refs": ["unit:first"]})
        old_policy = controlled_contract_policy(OLD)
        old_rows = copy.deepcopy(f.prior)
        for row in old_rows:
            row["contract_version"] = old_policy["tool_contract_version"]
        restored = tool._prior_results(object(), f.invocation, old_policy,
            rows_override=[{"status": "succeeded", "effect_committed": True, "result_json": r} for r in old_rows])
        self.assertEqual([], restored)

    def test_impossible_query_or_ambiguous_reference_never_calls_retrieval(self):
        from app.services.agent_runtime_contracts import canonical_sha256
        for ambiguous in (False, True):
            f = self.fixture()
            f.prior = []
            f.contract["document_context"]["delivery_requirement"]["needs_clarification"] = ambiguous
            f.invocation["frozen_target_json"]["composable_qfo_contract_hash"] = canonical_sha256(f.contract)
            with patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates") as retrieve:
                result = f.step({"action": "query"}, round_number=47 if not ambiguous else 1)
            retrieve.assert_not_called()
            pub = result["publication_result"]["publication"]
            self.assertEqual("clarification_required" if ambiguous else "completion_budget_exhausted", pub["status"])
            self.assertNotIn("输入预算", pub["body_markdown"])

    def test_generic_scope_query_reaches_retrieval(self):
        from app.services.agent_runtime_contracts import canonical_sha256
        snapshot = json.loads((Path(__file__).resolve().parents[1] / "fixtures" /
                               "deep_retrieval_a4_frozen_scope.json").read_text())
        for case in snapshot["cases"]:
            with self.subTest(case_id=case["case_id"]):
                f = self.fixture()
                f.prior = []
                f.invocation["frozen_target_json"]["execution_request"] = case["question"]
                f.contract["document_context"]["delivery_requirement"] = freeze_delivery_requirement(
                    case["question"], snapshot["documents"])
                f.invocation["frozen_target_json"]["composable_qfo_contract_hash"] = canonical_sha256(f.contract)
                with patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
                           return_value=([], {"retrieval_status": "failed"})) as retrieve:
                    result = f.step({"action": "query"}, round_number=1)
                retrieve.assert_called_once()
                self.assertEqual("retrieval_failed", result["publication_result"]["publication"]["status"])

    def test_repeated_query_feedback_is_bounded_and_preserves_prior_publication(self):
        f = self.fixture()
        published = self.review(f, self.explain(f))
        first = self.query(f,"换词再查")
        self.assertIn("explain", first["allowed_actions"])
        second = self.query(f,"换另一个任务名")
        self.assertEqual(2,second["_host_state"]["query_no_progress_count"])
        self.assertNotIn("query",second["allowed_actions"])
        self.assertIn("find",second["allowed_actions"])
        self.assertIn("explain",second["allowed_actions"])
        self.assertEqual(0,second["_host_state"]["local_start_parent_round"])
        self.assertEqual(5,second["completion_loop"]["budget"]["local_model_calls"])
        self.assertEqual("published", published["publication_result"]["publication"]["status"])

    def test_success_remeasures_continuation_and_never_overwrites_publication(self):
        f = self.fixture("excerpt")
        with patch.object(tool, "_next_model_input_bytes", return_value=10**9):
            result = f.step({"action": "select", "select_refs": ["unit:first"]})
        self.assertEqual("published", result["publication_result"]["publication"]["status"])
        self.assertEqual([], result["allowed_actions"])
        self.assertIn("continuation_unavailable", result)
        self.assertFalse(result["terminal"])

    def test_new_unread_range_after_success_keeps_old_units(self):
        f = self.fixture()
        self.review(f, self.explain(f))
        self.query(f,"重复检索1")
        self.query(f,"重复检索2")
        from app.services.document_source_reading_service import _hash_payload
        identity = {"session_id": f.prior[-1]["_host_state"]["authorization_binding_id"]}
        # The fixture reader below substitutes storage, while anchor issuance
        # still validates the real signed identity/handle relation.
        open_ref = _hash_payload(identity)
        found = f.step({"action": "find", "literal_keyword": "第二步", "evidence_gap": "另一所问要素"}, extra_patches={
            "find_bound_units": {"status": "matched", "matches": [{"open_ref": open_ref, "preview": "第二步", "_host_identity": identity}]},
        })
        self.assertIn("read", found["allowed_actions"])
        opened = f.step({"action": "read", "read_ref": open_ref, "evidence_gap": "读取尚未掌握的原文"}, extra_patches={
            "open_bound_units": {"status": "opened", "complete_units": [f.second]},
        })
        self.assertEqual(2, len(opened["units"]))
        self.assertEqual(0,opened['_host_state']['query_no_progress_count'])
        self.assertIn("explain", opened["allowed_actions"])
        self.assertIn("query", opened["allowed_actions"])

    def test_adopted_excerpt_is_reauthorized_deduplicated_and_cannot_restart(self):
        from contextlib import ExitStack
        f = self.fixture("excerpt")
        first = f.step({"action": "select", "select_refs": ["unit:first"]})
        invocation = {**f.invocation, "invocation_id": "repeat", "host_current_round": 3,
                      "args_json": {"action": "select", "select_refs": ["unit:first"]}}
        with ExitStack() as stack:
            stack.enter_context(patch.object(tool, "_prior_results", return_value=copy.deepcopy(f.prior)))
            stack.enter_context(patch.object(tool, "get_settings", return_value=f.base._settings()))
            authorize = stack.enter_context(patch.object(tool, "revalidate_selected_query_units", side_effect=lambda *a, **k: k["selected_candidates"]))
            stack.enter_context(patch("app.services.chat_content_work_context_service._current_evidence_rows", return_value=({}, [{"result_json": first}])))
            result = tool.execute_controlled_excerpt_tool(object(), invocation)
        authorize.assert_called_once()
        self.assertEqual("already_adopted", result["status"])
        self.assertNotIn("publication_result", result)
        self.assertIn("query", result["allowed_actions"])
        self.assertEqual(first["publication_result"]["publication"]["publication_hash"], result["reused_publication_hash"])

    def test_different_invalid_action_does_not_falsely_count_as_repeated_query(self):
        f = self.fixture()
        f.step({"action": "select", "select_refs": ["unit:first"]})
        result = self.query(f,"新查证")
        self.assertNotIn("publication_result", result)
        self.assertIn("explain", result["allowed_actions"])

    def query(self, f, query, *, round_number=None, unit=None):
        unit=unit or f.first
        with patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",return_value=([unit],{"retrieval_status":"complete"})):
            return f.step({"action":"query","query_text":query},round_number=round_number,extra_patches={
                "revalidate_query_candidates_before_model":[unit],
                "prepare_small_document_query_read":None,
                "prepare_query_read":{"status":"ok","citeable_units":[unit]},
                "issue_browse_start":{"cursor_ref":"cursor-start","evidence_role":"navigation_only","complete_unit":False,"_host_identity":{"cursor":"start"}},
                "read_bound_projection_availability":{"doc_id":unit['doc_id'],"projected_unit_count":9,"excluded_unit_count":2,"whole_source_coverage_proven":False},
            })

    def test_completed_first_task_then_skill_gap_then_independent_semantic_query(self):
        from app.services.agent_runtime_contracts import canonical_sha256
        f=self.fixture()
        request="请查第一份资料的原理。\n请执行绘图 Skill。\n请查第二份资料的限制。"
        f.invocation['frozen_target_json']['execution_request']=request
        first=request.splitlines()[0];second=request.splitlines()[2]
        f.prior[0]['_host_state']['request_scope']=[0,len(first)]
        f.prior[0]['_host_state_hash']=canonical_sha256(f.prior[0]['_host_state'])
        published=self.review(f,self.explain(f))
        saved=copy.deepcopy(published['publication_result']['publication'])
        fresh=self.query(f,second,round_number=10,unit=f.second)
        self.assertEqual('query',fresh['phase'])
        self.assertEqual([request.index(second),len(request)],fresh['_host_state']['request_scope'])
        self.assertEqual(9,fresh['_host_state']['local_start_parent_round'])
        self.assertEqual(1,fresh['completion_loop']['budget']['local_model_calls'])
        self.assertEqual(15,fresh['completion_loop']['budget']['remaining_local_models'])
        self.assertEqual(38,fresh['completion_loop']['budget']['remaining_parent_models'])
        self.assertEqual(saved,published['publication_result']['publication'])

    def test_independent_request_can_reuse_units_without_another_retrieval(self):
        from app.services.agent_runtime_contracts import canonical_sha256
        f=self.fixture()
        request="请查操作条件。\n请解释这些条件如何限制操作。"
        f.invocation['frozen_target_json']['execution_request']=request
        first,second=request.splitlines()
        f.prior[0]['_host_state']['request_scope']=[0,len(first)]
        f.prior[0]['_host_state_hash']=canonical_sha256(f.prior[0]['_host_state'])
        self.review(f,self.explain(f))
        with patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates') as retrieve:
            candidate=f.step({'action':'explain','request_part':second,'explanation_segments':[
                {'text':f.first['text'],'evidence_refs':['unit:first']}]},round_number=12)
        retrieve.assert_not_called()
        self.assertIn('reviewer_context',candidate)
        self.assertEqual(second,candidate['reviewer_context']['question'])
        self.assertEqual(1,candidate['completion_loop']['budget']['local_model_calls'])
        self.assertEqual(1,candidate['_host_state']['tool_action_count'])

    def test_completed_exhausted_task_exposes_only_bound_new_request_parts(self):
        from app.services.agent_runtime_contracts import canonical_sha256
        f=self.fixture("excerpt")
        first, second = "请摘录操作条件。", "请摘录操作限制。"
        f.invocation['frozen_target_json']['execution_request']=first+'\n'+second
        state=f.prior[0]['_host_state']
        state.update(request_scope=[0,len(first)], parent_model_round=13, tool_action_count=14)
        f.prior[0]['_host_state_hash']=canonical_sha256(state)
        completed=f.step({'action':'select','select_refs':['unit:first']},round_number=14)
        self.assertTrue(completed['local_completion'])
        self.assertEqual([second],completed['next_request_parts'])
        self.assertIn('query',completed['next_task_actions'])
        fresh=self.query(f,second,round_number=16,unit=f.second)
        self.assertEqual(1,fresh['completion_loop']['budget']['local_model_calls'])
        rows=[{'status':'succeeded','effect_committed':True,'result_json':r} for r in f.prior]
        restored=tool._prior_results(object(),f.invocation,f.policy,rows_override=rows)
        self.assertEqual([fresh],restored)
        self.assertEqual(len(rows),len(tool._prior_results(object(),f.invocation,f.policy,rows_override=rows,all_tasks=True)))

    def test_invalid_new_request_arguments_cannot_refresh_local_budget(self):
        from app.services.agent_runtime_contracts import canonical_sha256
        f=self.fixture('excerpt')
        first,second='请摘录条件。','请摘录限制。'
        f.invocation['frozen_target_json']['execution_request']=first+'\n'+second
        f.prior[0]['_host_state']['request_scope']=[0,len(first)]
        f.prior[0]['_host_state_hash']=canonical_sha256(f.prior[0]['_host_state'])
        completed=f.step({'action':'select','select_refs':['unit:first']})
        result=f.step({'action':'query','request_part':second,'query_text':second,'unexpected':True})
        self.assertEqual(completed['_host_state']['request_scope'],result['_host_state']['request_scope'])
        self.assertEqual(completed['_host_state']['local_start_parent_round'],result['_host_state']['local_start_parent_round'])

    def test_non_json_review_distinguishes_negative_fact_read_gap_and_whole_source_absence(self):
        from app.services.document_source_limited_explanation_service import bind_review_decisions
        from app.services.agent_runtime_contracts import canonical_sha256
        for text,basis,allowed in [('原文明确不推荐本项操作。','source_text',True),
                                   ('本轮已读范围未取得支持。','bounded_read_result',False),
                                   ('整份文档没有此项内容。','whole_source_coverage',False)]:
            with self.subTest(basis=basis):
                f=self.fixture()
                state=f.prior[0]['_host_state']
                state['source_availability']=[{'doc_id':f.first['doc_id'],'projected_unit_count':9,'excluded_unit_count':2}]
                f.prior[0]['_host_state_hash']=canonical_sha256(state)
                candidate=f.step({'action':'explain','explanation_segments':[{'text':text,'evidence_refs':['unit:first']}]})
                context=candidate['reviewer_context']
                self.assertNotIn('json_review',context)
                from backend.tests.unit.test_chat_review_recovery import bind_dispatch
                bind_dispatch(f,context)
                args={'answer_support':'partial','applicability_boundary':'within_source_scope',
                      'segment_verdicts':['supported'],'segment_support_bases':[basis]}
                result=f.step({'action':'review',**args})
                self.assertEqual(allowed,(result.get('publication_result') or {}).get('publication',{}).get('status')=='published')
                with self.assertRaisesRegex(ValueError,'review_decisions_invalid'):
                    bind_review_decisions(context,{**args,'segment_support_bases':[{}]},
                        dispatched_review_context_hash=context['review_context_hash'])

    def test_v24_completion_coverage_is_bound_to_frozen_candidate_and_publications(self):
        import hashlib
        from types import SimpleNamespace
        f=self.fixture()
        candidate='普通任务结果。'
        with patch.object(tool,'get_settings',return_value=SimpleNamespace(jwt_secret='x'*64)):
            preflight=tool.composable_completion_preflight_context(run_id=f.invocation['run_id'],
                attempt_id=f.invocation['attempt_id'],frozen_target=f.invocation['frozen_target_json'],
                candidate_text=candidate,candidate_text_hash=hashlib.sha256(candidate.encode()).hexdigest(),
                current_round=1,tool_rows=[])
            self.assertIn('delivery_review',preflight['review_context'])
            persisted={'response_json':{'composable_completion_preflight':preflight['_host_preflight_state']}}
            invocation={**f.invocation,'host_current_round':2,'args_json':{'action':'completion_review',
                'completion_token':preflight['review_context']['completion_token'],'evidence_requirement':'not_required',
                'delivery_coverage':'partial'}}
            with patch.object(tool,'fetch_one',return_value=persisted):
                result=tool.execute_controlled_excerpt_tool(object(),invocation)
                self.assertEqual('partial',result['completion_preflight']['delivery_coverage'])
                from app.services.agent_composable_delivery_service import bound_delivery_verdict
                row={'status':'succeeded','effect_committed':True,'result_json':result}
                args={'publications_hash':result['completion_preflight']['publications_hash'],
                      'candidate_hash':result['completion_preflight']['candidate_text_hash']}
                self.assertEqual(('not_required','partial'),bound_delivery_verdict([row],**args))
                self.assertEqual(('',''),bound_delivery_verdict([row],**{**args,'publications_hash':'stale'}))
                self.assertEqual(('',''),bound_delivery_verdict([row],**{**args,'candidate_hash':'stale'}))
                tampered=copy.deepcopy(row);tampered['result_json']['completion_preflight']['delivery_coverage']='complete'
                self.assertEqual(('',''),bound_delivery_verdict([tampered],**args))
                changed=copy.deepcopy(persisted)
                changed['response_json']['composable_completion_preflight']['candidate_text']='篡改的候选'
                with patch.object(tool,'fetch_one',return_value=changed),self.assertRaisesRegex(Exception,'binding_invalid'):
                    tool.execute_controlled_excerpt_tool(object(),invocation)
                del invocation['args_json']['delivery_coverage']
                with self.assertRaisesRegex(Exception,'args_invalid'):
                    tool.execute_controlled_excerpt_tool(object(),invocation)

    def test_current_host_coverage_binds_review_and_exhaustive_absence_cannot_publish(self):
        import json
        from types import SimpleNamespace
        from app.services.agent_runtime_contracts import canonical_sha256
        from backend.tests.unit.test_chat_review_recovery import bind_dispatch
        for basis, allowed in [('source_text',True),('bounded_read_result',False),('whole_source_coverage',False)]:
            with self.subTest(basis=basis):
                f=self.fixture()
                state=f.prior[0]['_host_state']
                state['source_availability']=[{'doc_id':f.first['doc_id'],'projected_unit_count':9,
                    'excluded_unit_count':2,'whole_source_coverage_proven':False}]
                f.prior[0]['_host_state_hash']=canonical_sha256(state)
                candidate=f.step({'action':'explain','explanation_segments':[
                    {'text':f.first['text'],'evidence_refs':['unit:first']}]},extra_patches={
                    'get_settings':SimpleNamespace(document_source_quote_experiment_enabled=True,default_agent_json_review_enabled=True)})
                context=candidate['reviewer_context']
                coverage=context['evidence']['source_coverage']
                self.assertEqual(2,coverage['sources'][0]['excluded_unit_count'])
                self.assertEqual(8,coverage['sources'][0]['unread_projected_unit_count'])
                self.assertEqual(coverage,context['json_review']['source_view']['source_coverage'])
                bind_dispatch(f,context)
                response={'action':'review','answer_support':'partial','applicability_boundary':'within_source_scope',
                    'segment_checks':[{'source_span_ids':['u1s1'],'verdict':'supported','support_basis':basis}]}
                result=f.step({'action':'review','review_json':json.dumps(response)})
                published=(result.get('publication_result') or {}).get('publication',{}).get('status')=='published'
                self.assertEqual(allowed,published,result)
                if not allowed:self.assertIn('revise',result['allowed_actions'])

    def test_budget_diagnostics_distinguish_counts_reading_and_input(self):
        f = self.fixture()
        state = copy.deepcopy(f.prior[-1]["_host_state"])
        state.update(parent_model_round=46, local_start_parent_round=31, tool_action_count=15)
        state["reading_budget"].update(action_count=12, consumed_bytes=48000)
        detail = tool._completion_filter_diagnostics(state, f.policy)
        self.assertIn("parent_model_calls_with_finish_reserve", detail["blocked_actions"]["explain"])
        self.assertIn("local_model_calls", detail["blocked_actions"]["explain"])
        self.assertIn("tool_actions", detail["blocked_actions"]["explain"])
        self.assertIn("reading_actions", detail["blocked_actions"]["find"])
        self.assertIn("source_text_bytes", detail["blocked_actions"]["find"])
        self.assertNotEqual("single_input_capacity", detail["reason"])


if __name__ == "__main__":
    unittest.main()
