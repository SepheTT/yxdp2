from __future__ import annotations

import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
PACK_SCRIPT = ROOT / "scripts" / "run_agent_platform_regression_tests.sh"

REQUIRED_TARGETS = [
    "backend.tests.unit.test_default_agent_preflight_service",
    "backend.tests.unit.test_chat_reference_retrieval",
    "backend.tests.unit.test_tool_runtime_schema_golden",
    "backend.tests.unit.test_tool_runtime_orchestration_tools",
    "backend.tests.unit.test_tool_runtime_network_tools",
    "backend.tests.unit.test_sandbox_dispatch_context",
    "backend.tests.unit.test_deep_agent_runtime.TestAgentNetworkPolicyPermissions",
    "backend.tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner",
    "backend.tests.unit.test_deep_agent_runtime.TestAgentLoopContextPreservation",
]

REQUIRED_TEST_METHODS = {
    "backend/tests/unit/test_default_agent_preflight_service.py": [
        "test_simple_short_question_routes_direct_chat",
        "test_code_generation_request_routes_agent",
    ],
    "backend/tests/unit/test_chat_reference_retrieval.py": [
        "test_preflight_direct_chat_bypasses_default_agent",
        "test_pinned_skill_bypasses_default_agent_even_when_flag_on",
    ],
    "backend/tests/unit/test_tool_runtime_network_tools.py": [
        "test_build_tool_set_hides_web_search_when_provider_disabled",
        "test_web_fetch_trace_preview_redacts_fetched_body",
        "test_web_search_trace_preview_summarizes_results",
    ],
    "backend/tests/unit/test_tool_runtime_orchestration_tools.py": [
        "test_registry_denies_orchestration_tools_for_ordinary_skill",
        "test_run_skill_rejects_default_agent_self_call",
        "test_list_skills_repeat_guard_short_circuits_before_db_query",
    ],
    "backend/tests/unit/test_deep_agent_runtime.py": [
        "test_tool_runtime_web_search_does_not_create_sandbox",
        "test_tool_runtime_write_file_starts_sandbox_once_and_collects_artifact",
        "test_tool_runtime_required_coverage_finalizes_without_sandbox_for_host_tools",
        "test_tool_runtime_missing_network_policy_defaults_to_network_disabled",
        "test_deep_agent_missing_network_policy_defaults_to_network_disabled",
    ],
    "backend/tests/unit/test_tool_runtime_schema_golden.py": [
        "test_literal_schema_golden_matches_prompt_contract",
    ],
    "backend/tests/unit/test_sandbox_dispatch_context.py": [
        "test_task_state_isolated_per_dispatch_context",
    ],
}


class TestAgentPlatformRegressionPack(unittest.TestCase):
    def test_pack_lists_required_unit_targets(self) -> None:
        output = subprocess.check_output(
            [str(PACK_SCRIPT), "--list"],
            cwd=ROOT,
            text=True,
        )
        listed_targets = [line.strip() for line in output.splitlines() if line.strip()]

        self.assertEqual(listed_targets, REQUIRED_TARGETS)

    def test_required_regression_cases_still_exist(self) -> None:
        for relative_path, method_names in REQUIRED_TEST_METHODS.items():
            source = (ROOT / relative_path).read_text(encoding="utf-8")
            with self.subTest(file=relative_path):
                for method_name in method_names:
                    self.assertIn(f"def {method_name}", source)


if __name__ == "__main__":
    unittest.main()
