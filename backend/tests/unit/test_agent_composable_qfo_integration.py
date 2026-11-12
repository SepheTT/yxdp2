from __future__ import annotations

import copy
import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.agent_controlled_excerpt_contract_service import (
    COMPOSABLE_QFO_SYSTEM_PROMPT,
    DOCTOR_TEST_CONTRACT_VERSION,
    composable_qfo_system_prompt,
)
from app.services.agent_controlled_excerpt_tool_service import (
    _contract,
    _prior_results,
    composable_completion_preflight_context,
    controlled_no_tool_recovery_context,
    execute_controlled_excerpt_tool,
)
from app.services.agent_default_finalizer_service import _requires_causal_tool_order
from app.services.agent_default_finalizer_service import _compose_composable_final_text
from app.services.agent_default_finalizer_service import render_composable_response_text
from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.chat_content_work_context_service import resolve_content_source
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.tool_runtime.orchestration_tools import _request_skill_selection_schema


class EnhancedCompletionRecoveryTests(unittest.TestCase):
    """Frozen reading/retry states; storage is synthetic, never a live model run."""

    def fixture(self):
        from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions
        return DeliveryStateTransitions().fixture()

    def completion(self, f, *, round_number=14, rows=None):
        from app.services import agent_controlled_excerpt_tool_service as tool
        rows = rows if rows is not None else [
            {"status": "succeeded", "effect_committed": True, "result_json": r} for r in f.prior
        ]
        candidate = "尚未核验的普通候选正文。"
        with patch.object(tool, "_completion_preflight_secret", return_value=b"enhanced-recovery-test"):
            preflight = tool.composable_completion_preflight_context(
                run_id=f.invocation["run_id"], attempt_id=f.invocation["attempt_id"],
                frozen_target=f.invocation["frozen_target_json"], candidate_text=candidate,
                candidate_text_hash=hashlib.sha256(candidate.encode()).hexdigest(),
                current_round=round_number - 1, tool_rows=rows,
            )
            invocation = {**f.invocation, "host_current_round": round_number,
                          "_test_prior_tool_rows": rows, "args_json": {
                              "action": "completion_review", "evidence_requirement": "required",
                              "delivery_coverage": "partial",
                              "completion_token": preflight["review_context"]["completion_token"],
                          }}
            with patch.object(tool, "fetch_one", return_value={"response_json": {
                "composable_completion_preflight": preflight["_host_preflight_state"],
            }}):
                return tool.execute_controlled_excerpt_tool(object(), invocation)

    def test_bad_refs_then_ordinary_prose_recovers_explain_without_reset_or_publication(self):
        f = self.fixture()
        state = f.prior[-1]["_host_state"]
        state.update(tool_action_count=11, parent_model_round=11)
        state["reading_budget"]["action_count"] = 11
        f.prior[-1]["_host_state_hash"] = canonical_sha256(state)
        rejected = f.step({"action": "explain", "explanation_segments": [
            {"text": "已有原文支持的事实。", "evidence_refs": ["unit:unissued"]},
        ]}, round_number=12)
        self.assertEqual("protocol_error_recoverable", rejected["status"])
        self.assertEqual(["unit:unissued"], rejected["protocol_error"]["details"]["invalid_refs"])
        before = copy.deepcopy(f.prior)
        result = self.completion(f)
        self.assertIn("explain", result["allowed_actions"])
        for text in ("Explain", "explanation_segments", "evidence_refs", "invalid_refs", "same candidate", "本轮未核实"):
            self.assertIn(text, result["instruction"])
        self.assertIn("do not Query just", result["instruction"])
        self.assertNotIn("publication_result", result)
        self.assertNotIn("output", result)
        self.assertEqual(before, f.prior)
        self.assertIn("invalid_refs", rejected["protocol_error"]["instruction"])
        self.assertIn("Do not Query", rejected["protocol_error"]["instruction"])

    def test_no_reading_task_still_only_allows_query(self):
        result = self.completion(self.fixture(), round_number=2, rows=[])
        self.assertEqual(["query"], result["allowed_actions"])
        self.assertIn("Use Query", result["instruction"])
        self.assertNotIn("publication_result", result)

    def test_unrelated_chat_tools_do_not_enter_reading_recovery_history(self):
        f = self.fixture()
        rows = [{"tool_name": "document_source_quote", "status": "succeeded",
                 "effect_committed": True, "result_json": f.prior[-1]},
                {"tool_name": "task_list", "status": "succeeded", "effect_committed": True,
                 "result_json": {"tasks": []}}]
        result = self.completion(f, round_number=3, rows=rows)
        self.assertIn("explain", result["allowed_actions"])
        self.assertNotIn("publication_result", result)

    def test_rejected_review_preserves_revision_path(self):
        from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions
        f = self.fixture()
        helper = DeliveryStateTransitions()
        helper.review(f, helper.explain(f), "unknown")
        result = self.completion(f, round_number=5)
        self.assertIn("revise", result["allowed_actions"])
        self.assertNotIn("explain", result["allowed_actions"])
        self.assertIn("Use Revise", result["instruction"])

    def test_completion_does_not_regrant_unaffordable_or_byte_filtered_actions(self):
        f = self.fixture()
        result = self.completion(f, round_number=15)
        self.assertNotIn("explain", result["allowed_actions"])
        self.assertNotIn("query", result["allowed_actions"])
        self.assertNotIn("publication_result", result)
        f.prior[-1]["allowed_actions"] = ["stop"]
        result = self.completion(f, round_number=3)
        self.assertEqual(["stop"], result["allowed_actions"])


class AgentComposableQfoIntegrationTests(unittest.TestCase):
    def test_table_question_prompt_separates_answer_from_audit_details(self):
        prompt = composable_qfo_system_prompt("Base prompt")
        for rule in (
            'A reference to "Table 1" selects the evidence scope',
            "Do not first repeat the raw row",
            "Never expose internal table/row/cell IDs",
            "If the user explicitly asks to quote, transcribe, compare cells",
            "Do not invent a relationship merely to make a direct answer possible",
            "never add a summary or polish after publication",
        ):
            self.assertIn(rule, prompt)

    def setUp(self) -> None:
        self.contract = {
            "schema_version": "default-agent-controlled-publication-contract/v1",
            "contract_version": DOCTOR_TEST_CONTRACT_VERSION,
            "mode": "controlled_limited_source_explanation",
            "state": "active",
            "chat_session_id": "chat-1",
            "actor_user_id": "user-1",
            "document_context": {"context_type": "knowledge_base_scope"},
            "limits": {
                "max_model_rounds": 8,
                "max_tool_actions": 8,
                "max_reading_actions": 7,
                "max_source_text_bytes": 24_000,
                "max_cumulative_model_input_bytes": 96_000,
            },
        }
        self.invocation = {
            "run_id": "run-1",
            "attempt_id": "attempt-1",
            "invocation_id": "invocation-1",
            "subject_user_id": "user-1",
            "resource_id": "chat-1",
            "args_json": {"action": "query", "query_text": "本轮资料子问题"},
            "frozen_target_json": {
                "execution_request": "混合任务的完整用户请求",
                "composable_qfo_enabled": True,
                "composable_qfo_contract": self.contract,
                "composable_qfo_contract_hash": canonical_sha256(self.contract),
            },
        }

    def test_ordinary_catalog_adds_qfo_without_removing_skill_tools(self) -> None:
        specs = get_default_agent_tool_specs(
            include_web_search=False,
            composable_qfo=True,
        )
        names = {item["name"] for item in specs}
        self.assertIn("document_source_quote", names)
        self.assertIn("list_skills", names)
        self.assertIn("run_skill", names)
        self.assertNotIn("search_skill_kb", names)
        qfo = next(item for item in specs if item["name"] == "document_source_quote")
        self.assertIn("query_text", qfo["parameters"]["properties"])
        self.assertEqual(30_000, qfo["timeout_ms"])

        dedicated = get_default_agent_tool_specs(
            include_web_search=False,
            controlled_contract=self.contract,
        )
        self.assertEqual(["document_source_quote"], [item["name"] for item in dedicated])

    def test_confirmation_can_carry_multiple_host_evidence_results(self) -> None:
        schema = _request_skill_selection_schema()["function"]["parameters"]
        alternatives = schema["properties"]["content_source"]["oneOf"]
        current_evidence = next(
            item
            for item in alternatives
            if item["properties"]["kind"].get("const") == "current_evidence"
        )
        self.assertEqual(["kind", "result_refs"], current_evidence["required"])
        self.assertEqual(1, current_evidence["properties"]["result_refs"]["minItems"])
        self.assertEqual(8, current_evidence["properties"]["result_refs"]["maxItems"])

    def test_composable_prompt_replaces_legacy_search_and_memory_fallback(self) -> None:
        base = (
            "preamble\n\nKnowledge base grounding policy:\n\n"
            "- use search_skill_kb\n- answer from model memory\n\n"
            "Web grounding policy:\n\n- web rule\n"
        )
        result = composable_qfo_system_prompt(base)
        self.assertNotIn("use search_skill_kb", result)
        self.assertNotIn("answer from model memory", result)
        self.assertIn("Composable knowledge-base reading", result)
        self.assertIn(COMPOSABLE_QFO_SYSTEM_PROMPT.strip(), result)
        self.assertIn("Web grounding policy", result)

    def test_candidate_concision_rules_reach_assembled_prompt_without_post_review_polish(self) -> None:
        # Prompt wiring only: this does not claim a live model obeys the rules.
        result = composable_qfo_system_prompt("base")
        for rule in (
            "State each distinct evidence gap once, together with its inspected scope",
            "Do not append the same negative after each quotation",
            "If it only repeats the answer or limitation, omit it",
            "Keep distinct gaps, drug identities, conditions, exceptions and conflicts separate",
            "Do not list unrelated source topics or table contents",
            "not another model call or another Query",
            "never add a summary or polish after publication",
        ):
            with self.subTest(rule=rule):
                self.assertIn(rule, result)

    def test_qfo_terminal_is_local_completion_in_ordinary_parent_turn(self) -> None:
        terminal = {
            "terminal": True,
            "terminal_reason": "default_agent_controlled_excerpt_v1",
            "phase": "select",
            "publication_result": {"publication": {"body_markdown": "原文"}},
        }
        with patch(
            "app.services.agent_controlled_excerpt_tool_service._execute_controlled_excerpt_tool",
            return_value=terminal,
        ), patch(
            "app.services.chat_content_work_context_service._current_evidence_rows",
            return_value=({}, []),
        ):
            result = execute_controlled_excerpt_tool(object(), self.invocation)
        self.assertFalse(result["terminal"])
        self.assertTrue(result["local_completion"])
        self.assertEqual("evidence_result_1", result["evidence_result_ref"])
        self.assertNotIn("terminal_reason", result)
        self.assertEqual(["query"], result["allowed_actions"])

    def test_composable_qfo_does_not_require_dedicated_page_output_selector(self) -> None:
        _contract_value, _context, policy = _contract(self.invocation)
        self.assertFalse(policy["delivery_mode_bound"])
        dedicated = copy.deepcopy(self.invocation)
        dedicated["frozen_target_json"] = {
            "controlled_publication_contract": self.contract,
            "controlled_publication_contract_hash": canonical_sha256(self.contract),
        }
        _contract_value, _context, dedicated_policy = _contract(dedicated)
        self.assertTrue(dedicated_policy["delivery_mode_bound"])

    def test_composable_qfo_batch_rejection_recovers_from_the_same_host_state(self) -> None:
        query_result = {
            "contract_version": "default-agent-controlled-excerpt-tool/v14",
            "phase": "query",
            "terminal": False,
            "_host_state": {
                "phase": "query",
                "read_units": [{"unit_ref": "unit:one"}],
                "open_descriptors": [],
                "browse_cursors": [{"cursor_ref": "cursor:next"}],
                "reading_budget": {"consumed_bytes": 0, "action_count": 1},
                "tool_action_count": 1,
            },
        }
        query_result["_host_state_hash"] = canonical_sha256(query_result["_host_state"])
        with patch(
            "app.services.agent_controlled_excerpt_tool_service._prior_results",
            return_value=[query_result],
        ):
            recovery = controlled_no_tool_recovery_context(
                object(),
                run_id="run-1",
                attempt_id="attempt-1",
                frozen_target=self.invocation["frozen_target_json"],
                current_round=2,
            )
        self.assertIsNotNone(recovery)
        self.assertTrue(recovery["recovery_permitted"])
        self.assertEqual(
            ["explain", "find", "read", "select", "stop"],
            recovery["allowed_actions"],
        )

    def test_new_local_query_starts_after_previous_qfo_completion(self) -> None:
        def result(phase: str, *, local_completion: bool = False) -> dict:
            state = {"phase": phase}
            if not local_completion:
                terminal_budget = {
                    "schema_version": "agent-terminal-input-budget-state/v1",
                    "current_model_payload_hash": "a" * 64,
                    "current_model_input_bytes": 100,
                    "cumulative_before_terminal": 100,
                    "next_terminal_input_bytes": 100,
                    "cumulative_after_terminal": 200,
                    "max_cumulative_model_input_bytes": 96_000,
                    "read_action_permitted": True,
                    "terminal_action_permitted": True,
                }
                terminal_budget["state_hash"] = canonical_sha256(terminal_budget)
                state["terminal_input_budget"] = terminal_budget
            return {
                "contract_version": "tool/v1",
                "phase": phase,
                "terminal": False,
                "_host_state": state,
                "_host_state_hash": canonical_sha256(state),
                **({"local_completion": True} if local_completion else {}),
            }

        first = result("query")
        completion = result("select", local_completion=True)
        second = result("query")
        with patch(
            "app.services.agent_controlled_excerpt_tool_service.fetch_all",
            return_value=[
                {"status": "succeeded", "effect_committed": True, "result_json": first},
                {"status": "succeeded", "effect_committed": True, "result_json": completion},
                {"status": "succeeded", "effect_committed": True, "result_json": second},
            ],
        ):
            results = _prior_results(
                object(), self.invocation, {
                    "tool_contract_version": "tool/v1",
                    "max_tool_actions": 8,
                    "completion_chain_budget": False,
                    "measured_terminal_input_budget": True,
                }
            )
        self.assertEqual([second], results)

    def test_composable_finalizer_uses_causal_receipt_order(self) -> None:
        host = {
            "frozen_target_json": {
                "composable_qfo_contract": copy.deepcopy(self.contract),
            }
        }
        self.assertTrue(_requires_causal_tool_order(host))

    def test_skill_current_evidence_is_host_restored_and_revalidated(self) -> None:
        publication = {
            "body_markdown": "完整核验原文",
            "publication_hash": "sha256:publication",
            "sources": [{"source_ref": "src-1", "document_name": "测试资料"}],
        }
        row = {
            "invocation_id": "invocation-1",
            "attempt_id": "attempt-1",
            "result_json": {
                "local_completion": True,
                "publication_result": {"publication": publication},
            },
            "frozen_target_json": {
                "composable_qfo_contract": copy.deepcopy(self.contract),
            },
        }
        guarded = {"publication": publication}
        with patch(
            "app.services.chat_content_work_context_service._current_evidence_rows",
            return_value=(row["frozen_target_json"], [row]),
        ), patch(
            "app.services.document_source_quote_publication_service.validate_controlled_excerpt_result_for_commit",
            return_value=guarded,
        ) as validate, patch(
            "app.services.document_source_quote_publication_service.revalidate_controlled_excerpt_sources_for_commit",
            return_value=guarded,
        ) as revalidate:
            result = resolve_content_source(
                object(),
                context=None,
                content_source={"kind": "current_evidence"},
                input_text="整理为课件",
                session_id="chat-1",
                user_id="user-1",
                role="admin",
                launch_contract=None,
                parent_run_id="run-1",
            )
        self.assertIn("完整核验原文", result["input_text"])
        self.assertEqual("current_evidence", result["persisted_context"]["kind"])
        self.assertEqual("run-1", result["persisted_context"]["parent_run_id"])
        self.assertEqual(["evidence_result_1"], result["persisted_context"]["result_refs"])
        self.assertEqual(
            ["invocation-1"], result["persisted_context"]["source_invocation_ids"]
        )
        self.assertEqual([], result.get("runtime_file_ids", []))
        validate.assert_called_once()
        revalidate.assert_called_once()

    def test_confirmed_skill_resolves_evidence_from_frozen_origin_turn(self) -> None:
        publication = {
            "body_markdown": "上一轮完整核验原文",
            "publication_hash": "sha256:publication",
            "sources": [{"source_ref": "src-1", "document_name": "测试资料"}],
        }
        row = {
            "invocation_id": "invocation-origin",
            "attempt_id": "attempt-origin",
            "result_json": {
                "local_completion": True,
                "publication_result": {"publication": publication},
            },
        }
        captured_authorization = []

        def revalidate(_conn, value, **kwargs):
            captured_authorization.append(kwargs["authorization_context"])
            return value

        with patch(
            "app.services.chat_content_work_context_service.fetch_one",
            return_value={"runtime_run_id": "run-origin"},
        ) as fetch_origin, patch(
            "app.services.chat_content_work_context_service._current_evidence_rows",
            return_value=(
                {"composable_qfo_contract": copy.deepcopy(self.contract)}, [row]
            ),
        ) as evidence_rows, patch(
            "app.services.document_source_quote_publication_service.validate_controlled_excerpt_result_for_commit",
            side_effect=lambda value, **_kwargs: value,
        ), patch(
            "app.services.document_source_quote_publication_service.revalidate_controlled_excerpt_sources_for_commit",
            side_effect=revalidate,
        ):
            result = resolve_content_source(
                object(),
                context={"schema_version": 1, "origin_turn_id": "chat-turn-origin"},
                content_source={
                    "kind": "current_evidence",
                    "result_refs": ["evidence_result_1"],
                },
                input_text="整理为课件",
                session_id="chat-1",
                user_id="user-1",
                role="admin",
                launch_contract=None,
                parent_run_id="run-confirmation",
            )
        self.assertEqual(
            ("chat-turn-origin", "chat-1"), fetch_origin.call_args.args[2]
        )
        self.assertEqual(
            "run-origin", evidence_rows.call_args.kwargs["parent_run_id"]
        )
        self.assertIn("上一轮完整核验原文", result["input_text"])
        self.assertEqual("run-origin", result["persisted_context"]["parent_run_id"])
        self.assertEqual(
            "chat-turn-origin", result["persisted_context"]["origin_turn_id"]
        )
        self.assertEqual("user_chat", captured_authorization[0].kind)
        self.assertEqual("chat-1", captured_authorization[0].session_id)
        self.assertIsNone(captured_authorization[0].persisted_run_id)

    def test_skill_can_select_multiple_causally_ordered_evidence_results(self) -> None:
        def row(index: int, body: str) -> dict:
            publication = {
                "body_markdown": body,
                "publication_hash": f"sha256:publication-{index}",
                "sources": [{"source_ref": f"src-{index}", "document_name": f"资料{index}"}],
            }
            return {
                "invocation_id": f"invocation-{index}",
                "attempt_id": "attempt-1",
                "result_json": {
                    "local_completion": True,
                    "publication_result": {"publication": publication},
                },
            }

        rows = [row(1, "第一份完整原文"), row(2, "第二份完整原文")]

        def validate(value, *, context):
            return value

        with patch(
            "app.services.chat_content_work_context_service._current_evidence_rows",
            return_value=(
                {"composable_qfo_contract": copy.deepcopy(self.contract)}, rows
            ),
        ), patch(
            "app.services.document_source_quote_publication_service.validate_controlled_excerpt_result_for_commit",
            side_effect=validate,
        ), patch(
            "app.services.document_source_quote_publication_service.revalidate_controlled_excerpt_sources_for_commit",
            side_effect=lambda _conn, value, **_kwargs: value,
        ):
            result = resolve_content_source(
                object(),
                context=None,
                content_source={
                    "kind": "current_evidence",
                    "result_refs": ["evidence_result_2", "evidence_result_1"],
                },
                input_text="将两份材料制作成课件",
                session_id="chat-1",
                user_id="user-1",
                role="admin",
                launch_contract=None,
                parent_run_id="run-1",
            )
        self.assertLess(
            result["input_text"].index("第一份完整原文"),
            result["input_text"].index("第二份完整原文"),
        )
        self.assertEqual(
            ["invocation-1", "invocation-2"],
            result["persisted_context"]["source_invocation_ids"],
        )
        self.assertEqual(
            ["evidence_result_1", "evidence_result_2"],
            result["persisted_context"]["result_refs"],
        )

    def test_skill_prompt_projects_large_internal_source_identity_only(self) -> None:
        internal_identity = "x" * 30_000
        publication = {
            "body_markdown": "完整核验原文",
            "publication_hash": "sha256:publication",
            "sources": [{
                "source_ref": "sha256:visible-source",
                "document_name": "测试资料.pdf",
                "page_no": 8,
                "locator": "table:one:row:two",
                "structural_ref": {"internal_membership": internal_identity},
            }],
        }
        row = {
            "invocation_id": "invocation-1",
            "attempt_id": "attempt-1",
            "result_json": {
                "local_completion": True,
                "publication_result": {"publication": publication},
            },
        }
        with patch(
            "app.services.chat_content_work_context_service._current_evidence_rows",
            return_value=(
                {"composable_qfo_contract": copy.deepcopy(self.contract)}, [row]
            ),
        ), patch(
            "app.services.document_source_quote_publication_service.validate_controlled_excerpt_result_for_commit",
            side_effect=lambda value, **_kwargs: value,
        ), patch(
            "app.services.document_source_quote_publication_service.revalidate_controlled_excerpt_sources_for_commit",
            side_effect=lambda _conn, value, **_kwargs: value,
        ):
            result = resolve_content_source(
                object(),
                context=None,
                content_source={
                    "kind": "current_evidence",
                    "result_refs": ["evidence_result_1"],
                },
                input_text="制作课件",
                session_id="chat-1",
                user_id="user-1",
                role="admin",
                launch_contract=None,
                parent_run_id="run-1",
            )
        self.assertIn("完整核验原文", result["input_text"])
        self.assertIn("sha256:visible-source", result["input_text"])
        self.assertNotIn(internal_identity, result["input_text"])
        self.assertEqual(
            internal_identity,
            result["persisted_context"]["source_citations"][0]["structural_ref"][
                "internal_membership"
            ],
        )

    def test_unknown_evidence_result_handle_fails_closed(self) -> None:
        with patch(
            "app.services.chat_content_work_context_service._current_evidence_rows",
            return_value=(
                {"composable_qfo_contract": copy.deepcopy(self.contract)}, []
            ),
        ):
            with self.assertRaisesRegex(ValueError, "所选核验资料结果不属于当前父任务"):
                resolve_content_source(
                    object(), context=None,
                    content_source={"kind": "current_evidence", "result_refs": ["evidence_result_9"]},
                    input_text="整理", session_id="chat-1", user_id="user-1", role="admin",
                    launch_contract=None, parent_run_id="run-1",
                )

    def test_mixed_composition_keeps_ordinary_text_and_exact_publication(self) -> None:
        publication = {
            "body_markdown": "逐字原文",
            "publication_hash": "sha256:publication",
        }
        final_text, ordinary = _compose_composable_final_text(
            candidate_text="主题：科室会议邀请\n请于周五参会。",
            publications=[publication],
            registry=HostReceiptRegistry(
                request_id="mixed-test", scope="system_kb", run_id="run-1"
            ),
            kb_events=[],
            candidate_preflight_approved=True,
        )
        self.assertIn("科室会议邀请", final_text)
        self.assertIn("逐字原文", final_text)
        self.assertEqual("ordinary_candidate", ordinary["kind"])

    def test_rejected_parent_candidate_does_not_contradict_valid_publication(self) -> None:
        publication = {
            "body_markdown": "经核验资料解释",
            "publication_hash": "sha256:publication",
        }
        with patch(
            "app.services.agent_default_finalizer_service._finalize_generic_candidate"
        ) as audit:
            audit.return_value.final_text = "本轮未形成可核验证据"
            audit.return_value.error_code = "kb_current_run_evidence_required"
            final_text, ordinary = _compose_composable_final_text(
                candidate_text="模型试图重述资料结论",
                publications=[publication],
                registry=HostReceiptRegistry(
                    request_id="mixed-test", scope="system_kb", run_id="run-1"
                ),
                kb_events=[],
            )
        self.assertIsNone(ordinary)
        self.assertEqual("## 资料结果\n\n经核验资料解释", final_text)

    def test_parent_cannot_copy_source_identity_into_ordinary_section(self) -> None:
        publication = {
            "mode": "controlled_full_unit_excerpt",
            "body_markdown": "经核验原文",
            "publication_hash": "sha256:publication",
            "sources": [{"document_title": "测试医学资料.pdf", "source_ref": "src-1"}],
            "excerpts": [{"text": "完整资料原文", "unit_ref": "unit-1"}],
        }
        final_text, ordinary = _compose_composable_final_text(
            candidate_text="测试医学资料已完成；另附会议邀请。",
            publications=[publication],
            registry=HostReceiptRegistry(
                request_id="mixed-test", scope="system_kb", run_id="run-1"
            ),
            kb_events=[],
        )
        self.assertIsNone(ordinary)
        self.assertEqual("## 资料结果\n\n经核验原文", final_text)

    def test_limited_explanation_never_reuses_parent_explanatory_prose(self) -> None:
        publication = {
            "mode": "controlled_limited_source_explanation",
            "body_markdown": "经隔离审核的资料解释",
            "publication_hash": "sha256:publication",
        }
        final_text, ordinary = _compose_composable_final_text(
            candidate_text="父模型再次解释资料条件。",
            publications=[publication],
            registry=HostReceiptRegistry(
                request_id="mixed-test", scope="system_kb", run_id="run-1"
            ),
            kb_events=[],
        )
        self.assertIsNone(ordinary)
        self.assertEqual("## 资料结果\n\n经隔离审核的资料解释", final_text)

    def test_unreviewed_candidate_is_withheld_with_or_without_publication(self) -> None:
        registry = HostReceiptRegistry(
            request_id="preflight-test", scope="system_kb", run_id="run-1"
        )
        for publications in ([], [{
            "mode": "controlled_limited_source_explanation",
            "body_markdown": "经隔离审核的资料解释",
            "publication_hash": "sha256:publication",
        }]):
            final_text, ordinary = _compose_composable_final_text(
                candidate_text="模型直接给出未核验的医学结论",
                publications=publications,
                registry=registry,
                kb_events=[],
            )
            self.assertIsNone(ordinary)
            self.assertNotIn("未核验的医学结论", final_text)

    def test_preflight_approved_independent_text_survives_explanation_publication(self) -> None:
        publication = {
            "mode": "controlled_limited_source_explanation",
            "body_markdown": "经隔离审核的资料解释",
            "publication_hash": "sha256:publication",
        }
        final_text, ordinary = _compose_composable_final_text(
            candidate_text="主题：周五科室会议邀请\n请于十五点参会。",
            publications=[publication],
            registry=HostReceiptRegistry(
                request_id="mixed-preflight", scope="system_kb", run_id="run-1"
            ),
            kb_events=[],
            candidate_preflight_approved=True,
        )
        self.assertIsNotNone(ordinary)
        self.assertIn("周五科室会议邀请", final_text)
        self.assertIn("经隔离审核的资料解释", final_text)

    def test_reviewed_ordinary_only_response_has_no_false_source_failure(self) -> None:
        final_text = render_composable_response_text(
            ordinary_text="请您明天上午九点准时参会，谢谢。",
            publications=[],
            failed_local_qfo_count=0,
        )
        self.assertIn("请您明天上午九点准时参会", final_text)
        self.assertNotIn("资料结果", final_text)
        self.assertNotIn("资料阅读没有形成", final_text)

    def test_failed_source_task_without_publication_remains_visible(self) -> None:
        final_text = render_composable_response_text(
            ordinary_text="资料任务未完成，您仍可继续普通对话。",
            publications=[],
            failed_local_qfo_count=1,
        )
        self.assertIn("资料结果", final_text)
        self.assertIn("未形成足以支持该问题", final_text)
        self.assertIn("不表示资料库证明该结论不存在", final_text)

    def test_completion_review_token_binds_candidate_and_routes_required_to_query(self) -> None:
        candidate = "奥美拉唑可用于某适应证。"
        with patch(
            "app.services.agent_controlled_excerpt_tool_service.get_settings",
            return_value=SimpleNamespace(jwt_secret="x" * 64),
        ):
            preflight = composable_completion_preflight_context(
                run_id="run-1",
                attempt_id="attempt-1",
                frozen_target=self.invocation["frozen_target_json"],
                candidate_text=candidate,
                candidate_text_hash=__import__("hashlib").sha256(candidate.encode()).hexdigest(),
                current_round=1,
                tool_rows=[],
            )
            token = preflight["review_context"]["completion_token"]
            self.assertTrue(token.startswith("v2."))
            self.assertLess(len(token), 64)
            persisted = {
                "response_json": {
                    "composable_completion_preflight": preflight["_host_preflight_state"]
                }
            }
            required = copy.deepcopy(self.invocation)
            required["host_current_round"] = 2
            required["args_json"] = {
                "action": "completion_review",
                "completion_token": token,
                "evidence_requirement": "required",
                "_host_terminal_input_budget": {
                    "schema_version": "agent-terminal-input-budget/v1"
                },
            }
            with patch(
                "app.services.agent_controlled_excerpt_tool_service.fetch_one",
                return_value=persisted,
            ):
                result = execute_controlled_excerpt_tool(object(), required)
            self.assertTrue(result["local_completion"])
            self.assertEqual(["query"], result["allowed_actions"])
            self.assertNotIn(candidate, str(result))

            approved = copy.deepcopy(required)
            approved["args_json"]["evidence_requirement"] = "not_required"
            with patch(
                "app.services.agent_controlled_excerpt_tool_service.fetch_one",
                return_value=persisted,
            ):
                result = execute_controlled_excerpt_tool(object(), approved)
            self.assertTrue(result["terminal"])
            self.assertEqual("terminate", result["control"])
            self.assertEqual(candidate, result["output"])

            tampered = copy.deepcopy(approved)
            tampered["run_id"] = "other-run"
            with self.assertRaisesRegex(Exception, "completion_review_binding_invalid"):
                with patch(
                    "app.services.agent_controlled_excerpt_tool_service.fetch_one",
                    return_value=persisted,
                ):
                    execute_controlled_excerpt_tool(object(), tampered)

            stale_round = copy.deepcopy(approved)
            stale_round["host_current_round"] = 3
            with self.assertRaisesRegex(Exception, "completion_review_binding_invalid"):
                with patch(
                    "app.services.agent_controlled_excerpt_tool_service.fetch_one",
                    return_value=persisted,
                ):
                    execute_controlled_excerpt_tool(object(), stale_round)

    def test_completion_review_after_committed_stop_terminates_with_host_status(self) -> None:
        candidate = "模型不得发布的资料结论"
        state = {"phase": "stop", "reason": "no_supported_unit"}
        stopped = {
            "status": "succeeded",
            "effect_committed": True,
            "result_json": {
                "contract_version": "default-agent-controlled-excerpt-tool/v14",
                "phase": "stop",
                "terminal": False,
                "local_completion": True,
                "_host_state": state,
                "_host_state_hash": canonical_sha256(state),
            },
        }
        with patch(
            "app.services.agent_controlled_excerpt_tool_service.get_settings",
            return_value=SimpleNamespace(jwt_secret="x" * 64),
        ):
            preflight = composable_completion_preflight_context(
                run_id="run-1", attempt_id="attempt-1",
                frozen_target=self.invocation["frozen_target_json"],
                candidate_text=candidate,
                candidate_text_hash=__import__("hashlib").sha256(candidate.encode()).hexdigest(),
                current_round=4, tool_rows=[stopped],
            )
            invocation = copy.deepcopy(self.invocation)
            invocation["host_current_round"] = 5
            invocation["_test_prior_tool_rows"] = [stopped]
            invocation["args_json"] = {
                "action": "completion_review",
                "completion_token": preflight["review_context"]["completion_token"],
                "evidence_requirement": "required",
            }
            persisted = {
                "response_json": {
                    "composable_completion_preflight": preflight["_host_preflight_state"]
                }
            }
            with patch(
                "app.services.agent_controlled_excerpt_tool_service.fetch_one",
                return_value=persisted,
            ):
                result = execute_controlled_excerpt_tool(object(), invocation)
        self.assertTrue(result["terminal"])
        self.assertEqual("terminate", result["control"])
        self.assertEqual("", result["output"])
        self.assertEqual(
            "evidence_unavailable_after_completed_reading", result["status"]
        )
        self.assertNotIn(candidate, str(result))

    def test_completion_review_after_guarded_publication_keeps_publication_and_withholds_candidate(self) -> None:
        candidate = "模型额外声称患者一定适用，禁止发布"
        state = {"phase": "review", "publication_status": "ready"}
        published = {
            "status": "succeeded",
            "effect_committed": True,
            "result_json": {
                "contract_version": "default-agent-controlled-excerpt-tool/v14",
                "phase": "review",
                "terminal": False,
                "local_completion": True,
                "publication_result": {
                    "publication": {
                        "mode": "controlled_limited_source_explanation",
                        "body_markdown": "经审核的资料解释",
                        "publication_hash": "sha256:publication",
                    }
                },
                "_host_state": state,
                "_host_state_hash": canonical_sha256(state),
            },
        }
        with patch(
            "app.services.agent_controlled_excerpt_tool_service.get_settings",
            return_value=SimpleNamespace(jwt_secret="x" * 64),
        ):
            preflight = composable_completion_preflight_context(
                run_id="run-1", attempt_id="attempt-1",
                frozen_target=self.invocation["frozen_target_json"],
                candidate_text=candidate,
                candidate_text_hash=__import__("hashlib").sha256(candidate.encode()).hexdigest(),
                current_round=4, tool_rows=[published],
            )
            invocation = copy.deepcopy(self.invocation)
            invocation["host_current_round"] = 5
            invocation["_test_prior_tool_rows"] = [published]
            invocation["args_json"] = {
                "action": "completion_review",
                "completion_token": preflight["review_context"]["completion_token"],
                "evidence_requirement": "publication_only",
            }
            persisted = {
                "response_json": {
                    "composable_completion_preflight": preflight["_host_preflight_state"]
                }
            }
            with patch(
                "app.services.agent_controlled_excerpt_tool_service.fetch_one",
                return_value=persisted,
            ):
                result = execute_controlled_excerpt_tool(object(), invocation)
        self.assertTrue(result["terminal"])
        self.assertEqual("terminate", result["control"])
        self.assertEqual("", result["output"])
        self.assertEqual(
            "guarded_evidence_result_finalized_candidate_withheld", result["status"]
        )
        self.assertEqual(
            "default_agent_composable_evidence_result_v1",
            result["terminal_reason"],
        )
        self.assertNotIn(candidate, str(result))

    def test_publication_only_cannot_hide_candidate_without_a_guarded_publication(self) -> None:
        candidate = "模型声称答案已发布"
        with patch(
            "app.services.agent_controlled_excerpt_tool_service.get_settings",
            return_value=SimpleNamespace(jwt_secret="x" * 64),
        ):
            preflight = composable_completion_preflight_context(
                run_id="run-1", attempt_id="attempt-1",
                frozen_target=self.invocation["frozen_target_json"],
                candidate_text=candidate,
                candidate_text_hash=__import__("hashlib").sha256(candidate.encode()).hexdigest(),
                current_round=1, tool_rows=[],
            )
            invocation = copy.deepcopy(self.invocation)
            invocation["host_current_round"] = 2
            invocation["args_json"] = {
                "action": "completion_review",
                "completion_token": preflight["review_context"]["completion_token"],
                "evidence_requirement": "publication_only",
            }
            persisted = {
                "response_json": {
                    "composable_completion_preflight": preflight["_host_preflight_state"]
                }
            }
            with patch(
                "app.services.agent_controlled_excerpt_tool_service.fetch_one",
                return_value=persisted,
            ):
                result = execute_controlled_excerpt_tool(object(), invocation)
            self.assertEqual("evidence_required", result["status"])
            self.assertFalse(result["terminal"])
            self.assertNotIn("output", result)
            self.assertEqual("agent_composable_completion_publication_only_without_publication",
                             result["protocol_error"]["code"])
            self.assertIn("Explain", result["protocol_error"]["instruction"])
            self.assertEqual(["query"], result["allowed_actions"])


if __name__ == "__main__":
    unittest.main()
