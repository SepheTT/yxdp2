from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.api.internal.agent_runtime import finalize_assistant, host_start
from app.services.agent_runtime_phase6_host_service import (
    AgentHostPolicyError,
    _validated_states,
    create_host_run,
    start_host_round,
)


def capability_state() -> dict:
    return {
        "schema_version": "agent-runtime.v1", "enabled": True, "phase": "idle",
        "current_round": 0, "pending_round": None, "delivered_round": None,
        "pending_candidates": [], "delivered_candidates": [], "frozen_target": None,
        "terminal": False, "terminal_reason": None, "decision_path_committed": False,
        "capability_executed": False, "capability_outcome": None,
        "first_child_skill_id": None, "capability_retryable": False,
        "capability_failure_code": None, "unavailable_matches_seen": [],
    }


def orchestration_state() -> dict:
    return {
        "schema_version": "agent-runtime.v1", "max_child_runs": 2, "hard_cap": 2,
        "child_runs_started": 0, "max_list_skills_calls": 1, "list_skills_calls": 0,
        "list_skills_keywords_seen": [],
    }


def runtime_counters() -> dict:
    return {
        "schema_version": "agent-runtime.v1", "tool_calls_executed": 0,
        "protocol_errors": 0, "constrained_stall_rounds": 0, "extraction_done": False,
        "html_output_write_count": 0, "auto_bootstrap_written": False,
        "prewrite_rounds_since_extraction": 0, "shadow_llm_rounds": 0,
        "shadow_frame_total_tool_calls": 0, "shadow_work_tool_calls": 0,
        "shadow_task_ops": 0, "shadow_discovery_ops": 0, "shadow_child_skill_calls": 0,
        "shadow_unknown_tool_calls": 0, "shadow_model_tool_steps_traced": 0,
        "shadow_tool_results_succeeded": 0, "shadow_tool_results_failed": 0,
        "shadow_novel_work_results": 0, "shadow_repeated_work_results": 0,
        "last_tc_sig": None, "tc_repeat_count": 0, "shadow_work_result_digests": [],
    }


class AgentRuntimePhase6HostPolicyTests(unittest.TestCase):
    token = "python-service-token-at-least-32-characters"

    def test_host_state_rejects_unknown_fields_and_noncanonical_sets(self) -> None:
        capability = capability_state()
        capability["unknown"] = True
        with self.assertRaisesRegex(AgentHostPolicyError, "agent_host_capability_state_invalid"):
            _validated_states(capability, orchestration_state(), runtime_counters())

        orchestration = orchestration_state()
        orchestration["list_skills_keywords_seen"] = ["z", "a", "a"]
        with self.assertRaisesRegex(AgentHostPolicyError, "agent_host_canonical_set_invalid"):
            _validated_states(capability_state(), orchestration, runtime_counters())

    def test_disabled_host_and_invalid_round_fail_before_database_access(self) -> None:
        with self.assertRaisesRegex(AgentHostPolicyError, "agent_default_host_disabled"):
            create_host_run(
                object(), runtime_run_id="run-1", attempt_id="attempt-1",
                capability_state=capability_state(), orchestration_state=orchestration_state(),
                runtime_counters=runtime_counters(), frozen_target={"caller": "fixture"},
            )
        with self.assertRaisesRegex(AgentHostPolicyError, "agent_host_round_request_invalid"):
            start_host_round(
                object(), runtime_run_id="run-1", attempt_id="attempt-1",
                round_number=0, request_hash="bad",
            )

    def test_host_api_rejects_non_object_state_and_invalid_finalizer_contract(self) -> None:
        settings = SimpleNamespace(
            agent_runtime_python_service_token=self.token,
            agent_runtime_enabled=True,
        )
        body = {
            "attempt_id": "attempt-1", "capability_state": [],
            "orchestration_state": orchestration_state(), "runtime_counters": runtime_counters(),
            "frozen_target": {"caller": "fixture"},
        }
        with patch("app.api.internal.agent_runtime.get_settings", return_value=settings):
            with self.assertRaises(HTTPException) as invalid:
                host_start("run-1", body=body, authorization=f"Bearer {self.token}")
            self.assertEqual(invalid.exception.status_code, 422)

            with self.assertRaises(HTTPException) as finalizer:
                finalize_assistant(
                    "run-1", body={}, authorization=f"Bearer {self.token}",
                )
            self.assertEqual(finalizer.exception.status_code, 422)
            self.assertEqual(finalizer.exception.detail["code"], "agent_runtime_contract_invalid")


if __name__ == "__main__":
    unittest.main()
