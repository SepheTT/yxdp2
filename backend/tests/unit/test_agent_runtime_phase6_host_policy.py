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
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.agent_controlled_excerpt_contract_service import (
    CONTRACT_VERSION,
    DOCTOR_TEST_CONTRACT_VERSION,
    LEGACY_CONTRACT_VERSION,
    controlled_contract_limits,
    controlled_contract_policy,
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

    def test_native_opt_out_serialization_and_legacy_hash_compatibility(self):
        from app.services.agent_runtime_phase6_host_service import (
            _verify_row_hashes, capability_state_from_json, capability_state_to_json,
            default_capability_state, default_orchestration_state, default_runtime_counters,
        )
        for opt_out in (False, True):
            state = default_capability_state(frozen_target={"capability_native_opt_out": opt_out})
            self.assertEqual(state["native_path_user_selected"], opt_out)
            self.assertEqual(capability_state_to_json(capability_state_from_json(state)), state)
        self.assertFalse(default_capability_state()["native_path_user_selected"])
        legacy = default_capability_state()
        del legacy["native_path_user_selected"]
        self.assertFalse(capability_state_from_json(legacy).native_path_user_selected)
        orchestration, counters = default_orchestration_state(), default_runtime_counters()
        row = {
            "capability_state_json": legacy, "capability_state_hash": canonical_sha256(legacy),
            "orchestration_state_json": orchestration, "orchestration_state_hash": canonical_sha256(orchestration),
            "runtime_counters_json": counters, "runtime_counters_hash": canonical_sha256(counters),
            "frozen_target_json": {}, "frozen_target_hash": canonical_sha256({}), "current_round": 0,
        }
        _verify_row_hashes(row)
        for invalid in ({**legacy, "unknown": False}, {k: v for k, v in legacy.items() if k != "phase"}):
            with self.assertRaisesRegex(AgentHostPolicyError, "capability_state_invalid"):
                capability_state_from_json(invalid)
        row["capability_state_hash"] = "invalid"
        with self.assertRaisesRegex(AgentHostPolicyError, "agent_host_state_corrupt"):
            _verify_row_hashes(row)

    def test_native_opt_out_does_not_reserve_orchestration_budget(self):
        from app.services.agent_runtime_phase6_host_service import (
            default_capability_state, default_orchestration_state, default_runtime_counters, reserve_host_tool,
        )
        host = {
            "runtime_run_id": "run-1", "attempt_id": "attempt-1", "state": "active", "current_round": 1,
            "capability_state_json": default_capability_state(frozen_target={"capability_native_opt_out": True}),
            "orchestration_state_json": default_orchestration_state(), "runtime_counters_json": default_runtime_counters(),
        }
        module = "app.services.agent_runtime_phase6_host_service."
        for name in ("list_skills", "request_skill_selection", "run_skill"):
            with self.subTest(tool=name), patch(module + "fetch_one", return_value=host), patch(module + "_verify_row_hashes"), patch(module + "_write_host_states") as write:
                reserve_host_tool(object(), runtime_run_id="run-1", attempt_id="attempt-1", tool_name=name, args={})
                orchestration = write.call_args.kwargs["orchestration"]
                self.assertEqual(orchestration.list_skills_calls, 0)
                self.assertEqual(orchestration.child_runs_started, 0)
                self.assertEqual(write.call_args.kwargs["counters"].tool_calls_executed, 1)

    def test_composable_local_model_guard_runs_before_write_but_not_on_round_replay(self):
        from app.services.agent_controlled_excerpt_tool_service import AgentControlledExcerptToolError
        frozen = {"composable_qfo_enabled": True}
        capability = {**capability_state(), "current_round": 16}
        host = {
            "runtime_run_id": "run-1", "attempt_id": "attempt-1", "state": "active",
            "state_version": 1, "current_round": 16, "frozen_target_json": frozen,
            "frozen_target_hash": canonical_sha256(frozen),
            "capability_state_json": capability, "capability_state_hash": canonical_sha256(capability),
            "orchestration_state_json": orchestration_state(), "orchestration_state_hash": canonical_sha256(orchestration_state()),
            "runtime_counters_json": runtime_counters(), "runtime_counters_hash": canonical_sha256(runtime_counters()),
        }
        module = "app.services.agent_runtime_phase6_host_service."
        guard = "app.services.agent_controlled_excerpt_tool_service.assert_composable_local_model_round"
        with (patch(module + "fetch_one", side_effect=[host, None]),
              patch(module + "_write_host_states") as write,
              patch(guard, side_effect=AgentControlledExcerptToolError("agent_controlled_local_model_budget_exhausted")) as check):
            with self.assertRaisesRegex(AgentHostPolicyError, "local_model_budget_exhausted"):
                start_host_round(object(), runtime_run_id="run-1", attempt_id="attempt-1", round_number=17, request_hash="a"*64)
            check.assert_called_once()
            write.assert_not_called()
        saved = {"request_hash": "a"*64, "response_json": {"round": 16, "authorized": True}}
        with patch(module + "fetch_one", side_effect=[host, saved]), patch(guard) as check:
            result = start_host_round(object(), runtime_run_id="run-1", attempt_id="attempt-1", round_number=16, request_hash="a"*64)
            self.assertEqual(saved["response_json"], result)
            check.assert_not_called()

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

    def test_controlled_model_round_requires_measured_payload_and_hard_round_cap(self) -> None:
        capability = capability_state()
        orchestration = orchestration_state()
        counters = runtime_counters()
        frozen = {"controlled_publication_contract": {"contract_version": LEGACY_CONTRACT_VERSION}}
        row = {
            "runtime_run_id": "run-1",
            "attempt_id": "attempt-1",
            "state": "active",
            "state_version": 1,
            "current_round": 0,
            "capability_state_json": capability,
            "capability_state_hash": canonical_sha256(capability),
            "orchestration_state_json": orchestration,
            "orchestration_state_hash": canonical_sha256(orchestration),
            "runtime_counters_json": counters,
            "runtime_counters_hash": canonical_sha256(counters),
            "frozen_target_json": frozen,
            "frozen_target_hash": canonical_sha256(frozen),
        }

        with patch(
            "app.services.agent_runtime_phase6_host_service.fetch_one",
            return_value=row,
        ):
            with self.assertRaisesRegex(
                AgentHostPolicyError,
                "agent_controlled_publication_model_input_invalid",
            ):
                start_host_round(
                    object(), runtime_run_id="run-1", attempt_id="attempt-1",
                    round_number=1, request_hash="a" * 64,
                )
            with self.assertRaisesRegex(
                AgentHostPolicyError,
                "agent_controlled_publication_model_budget_exhausted",
            ):
                start_host_round(
                    object(), runtime_run_id="run-1", attempt_id="attempt-1",
                    round_number=5, request_hash="a" * 64,
                    payload_hash="b" * 64, input_bytes=1,
                )

        row["frozen_target_json"] = {
            "controlled_publication_contract": {"contract_version": CONTRACT_VERSION}
        }
        row["frozen_target_hash"] = canonical_sha256(row["frozen_target_json"])
        with patch(
            "app.services.agent_runtime_phase6_host_service.fetch_one",
            return_value=row,
        ):
            with self.assertRaisesRegex(
                AgentHostPolicyError,
                "agent_controlled_publication_model_budget_exhausted",
            ):
                start_host_round(
                    object(), runtime_run_id="run-1", attempt_id="attempt-1",
                    round_number=9, request_hash="a" * 64,
                    payload_hash="b" * 64, input_bytes=1,
                )

    def test_doctor_policy_records_cumulative_usage_but_enforces_each_request(self) -> None:
        policy = controlled_contract_policy(DOCTOR_TEST_CONTRACT_VERSION)
        self.assertFalse(policy["cumulative_model_input_limit_enabled"])
        self.assertEqual(192_000, policy["max_single_model_input_bytes"])
        self.assertEqual(16, policy["max_model_rounds"])
        self.assertEqual(
            "default-agent-controlled-excerpt-tool/v14",
            policy["tool_contract_version"],
        )
        limits = controlled_contract_limits(DOCTOR_TEST_CONTRACT_VERSION)
        self.assertFalse(limits["cumulative_model_input_limit_enabled"])

        capability = capability_state()
        host = {
            "runtime_run_id": "doctor-run",
            "attempt_id": "doctor-attempt",
            "state": "active",
            "state_version": 1,
            "current_round": 0,
            "capability_state_json": capability,
            "capability_state_hash": canonical_sha256(capability),
            "orchestration_state_json": orchestration_state(),
            "orchestration_state_hash": canonical_sha256(orchestration_state()),
            "runtime_counters_json": runtime_counters(),
            "runtime_counters_hash": canonical_sha256(runtime_counters()),
            "frozen_target_json": {
                "controlled_publication_contract": {
                    "contract_version": DOCTOR_TEST_CONTRACT_VERSION,
                }
            },
        }
        host["frozen_target_hash"] = canonical_sha256(host["frozen_target_json"])
        updated = {**host, "state_version": 2, "current_round": 1}
        with (
            patch(
                "app.services.agent_runtime_phase6_host_service.fetch_one",
                side_effect=[host, {"total": 150_000}, None, {"runtime_run_id": "doctor-run"}],
            ),
            patch(
                "app.services.agent_runtime_phase6_host_service._write_host_states",
                return_value=updated,
            ),
        ):
            response = start_host_round(
                object(),
                runtime_run_id="doctor-run",
                attempt_id="doctor-attempt",
                round_number=1,
                request_hash="a" * 64,
                payload_hash="b" * 64,
                input_bytes=80_000,
            )
        self.assertEqual(230_000, response["cumulative_input_bytes"])
        self.assertEqual(80_000, response["input_bytes"])

        with patch(
            "app.services.agent_runtime_phase6_host_service.fetch_one",
            side_effect=[host, {"total": 0}],
        ):
            with self.assertRaisesRegex(
                AgentHostPolicyError,
                "agent_controlled_publication_single_model_input_exhausted",
            ):
                start_host_round(
                    object(),
                    runtime_run_id="doctor-run",
                    attempt_id="doctor-attempt",
                    round_number=1,
                    request_hash="a" * 64,
                    payload_hash="b" * 64,
                    input_bytes=192_001,
                )

    def test_composable_qfo_records_real_input_without_applying_session_budget(self) -> None:
        capability = capability_state()
        capability["current_round"] = 39
        host = {
            "runtime_run_id": "composable-run",
            "attempt_id": "composable-attempt",
            "state": "active",
            "state_version": 1,
            "current_round": 39,
            "capability_state_json": capability,
            "capability_state_hash": canonical_sha256(capability),
            "orchestration_state_json": orchestration_state(),
            "orchestration_state_hash": canonical_sha256(orchestration_state()),
            "runtime_counters_json": runtime_counters(),
            "runtime_counters_hash": canonical_sha256(runtime_counters()),
            "frozen_target_json": {
                "composable_qfo_contract": {
                    "contract_version": DOCTOR_TEST_CONTRACT_VERSION,
                }
            },
        }
        host["frozen_target_hash"] = canonical_sha256(host["frozen_target_json"])
        updated = {**host, "state_version": 2, "current_round": 40}
        with (
            patch(
                "app.services.agent_runtime_phase6_host_service.fetch_one",
                side_effect=[host, {"total": 250_000}, None, {"runtime_run_id": "composable-run"}],
            ),
            patch(
                "app.services.agent_runtime_phase6_host_service._write_host_states",
                return_value=updated,
            ),
        ):
            response = start_host_round(
                object(),
                runtime_run_id="composable-run",
                attempt_id="composable-attempt",
                round_number=40,
                request_hash="a" * 64,
                payload_hash="b" * 64,
                input_bytes=180_000,
            )
        self.assertEqual(430_000, response["cumulative_input_bytes"])
        self.assertEqual(180_000, response["input_bytes"])

        with patch(
            "app.services.agent_runtime_phase6_host_service.fetch_one",
            side_effect=[host, {"total": 0}],
        ):
            with self.assertRaisesRegex(
                AgentHostPolicyError,
                "agent_composable_parent_single_model_input_exhausted",
            ):
                start_host_round(
                    object(), runtime_run_id="composable-run",
                    attempt_id="composable-attempt", round_number=40,
                    request_hash="a" * 64, payload_hash="b" * 64,
                    input_bytes=192_001,
                )

        with patch(
            "app.services.agent_runtime_phase6_host_service.fetch_one",
            return_value=host,
        ):
            with self.assertRaisesRegex(
                AgentHostPolicyError,
                "agent_composable_parent_model_attempts_exhausted",
            ):
                start_host_round(
                    object(), runtime_run_id="composable-run",
                    attempt_id="composable-attempt", round_number=49,
                    request_hash="a" * 64, payload_hash="b" * 64,
                    input_bytes=1,
                )


if __name__ == "__main__":
    unittest.main()
