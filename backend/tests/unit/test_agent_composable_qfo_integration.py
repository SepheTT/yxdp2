from __future__ import annotations

import copy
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
    execute_controlled_excerpt_tool,
)
from app.services.agent_default_finalizer_service import _requires_causal_tool_order
from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.chat_content_work_context_service import resolve_content_source


class AgentComposableQfoIntegrationTests(unittest.TestCase):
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

        dedicated = get_default_agent_tool_specs(
            include_web_search=False,
            controlled_contract=self.contract,
        )
        self.assertEqual(["document_source_quote"], [item["name"] for item in dedicated])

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
        ):
            result = execute_controlled_excerpt_tool(object(), self.invocation)
        self.assertFalse(result["terminal"])
        self.assertTrue(result["local_completion"])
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
            "app.services.chat_content_work_context_service.fetch_one",
            return_value=row,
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
        self.assertEqual([], result.get("runtime_file_ids", []))
        validate.assert_called_once()
        revalidate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
