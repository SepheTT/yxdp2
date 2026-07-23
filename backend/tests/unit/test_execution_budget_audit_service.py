from __future__ import annotations

import unittest

from app.services.default_agent_constants import (
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
    DEFAULT_AGENT_VERSION_ID,
    DEFAULT_AGENT_VERSION_V1_ID,
)
from app.services.execution_budget_audit_service import (
    MANAGED_BOOTSTRAP_WRITE_PATHS,
    classify_historical_trace_step,
    classify_shadow_skill_family,
    classify_version_source,
    evaluate_shadow_family_readiness,
    extract_run_usage,
    percentile_summary,
    reconstruct_historical_usage,
)


class TestExecutionBudgetAuditService(unittest.TestCase):
    def test_percentiles_use_nearest_rank(self):
        summary = percentile_summary([1, 2, 3, 4, 5])

        self.assertEqual(summary["p50"], 3)
        self.assertEqual(summary["p90"], 5)
        self.assertEqual(summary["max"], 5)

    def test_historical_classification_keeps_internal_and_unknown_visible(self):
        trace = {
            "steps": [
                {"tool": "task_create", "args": {}, "result_preview": "{}"},
                {"tool": "list_skills", "args": {}, "result_preview": "{}"},
                {"tool": "run_skill", "args": {}, "result_preview": "{}"},
                {"tool": "read_file", "args": {}, "result_preview": "{}", "duration_ms": 1},
                {"tool": "evidence_token_contract_finalize"},
                {"tool": "unclassified_step"},
            ]
        }

        usage = reconstruct_historical_usage(trace)

        self.assertEqual(usage["frame_total_tool_calls"], 4)
        self.assertEqual(usage["task_ops"], 1)
        self.assertEqual(usage["discovery_ops"], 1)
        self.assertEqual(usage["child_skill_calls"], 1)
        self.assertEqual(usage["work_tool_calls"], 1)
        self.assertEqual(usage["runtime_internal_ops_observed"], 1)
        self.assertEqual(usage["unknown_trace_steps"], 1)
        self.assertEqual(classify_historical_trace_step({"tool": "write_file(auto)", "args": {}}), "internal")

    def test_exact_shadow_usage_wins_over_reconstruction(self):
        usage = extract_run_usage(
            {
                "steps": [{"tool": "unknown"}],
                "execution_budget_shadow": {
                    "usage": {"frame_total_tool_calls": 2, "task_ops": 2, "unknown_tool_calls": 0},
                    "classification": {"quality": "exact_model_calls_best_effort_internal_ops"},
                },
            }
        )

        self.assertEqual(usage["source"], "runtime_shadow_exact")
        self.assertEqual(usage["frame_total_tool_calls"], 2)
        self.assertEqual(usage["task_ops"], 2)

    def test_source_classification_is_evidence_based(self):
        default_agent = classify_version_source(
            {
                "skill_id": DEFAULT_AGENT_SKILL_ID,
                "skill_version_id": DEFAULT_AGENT_VERSION_ID,
                "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
            }
        )
        seed = classify_version_source({"source_type": "repo_seed_skill_template", "owner_user_id": "system"})
        imported = classify_version_source({"origin_listing_id": "listing-1", "owner_user_id": "system"})
        user = classify_version_source({"owner_user_id": "user-1"})
        unknown = classify_version_source({"owner_user_id": "system"})

        self.assertEqual(default_agent["source_class"], "platform_default_agent")
        self.assertEqual(default_agent["lifecycle"], "current")
        historical_default_agent = classify_version_source(
            {
                "skill_id": DEFAULT_AGENT_SKILL_ID,
                "skill_version_id": DEFAULT_AGENT_VERSION_V1_ID,
                "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
            }
        )
        self.assertEqual(historical_default_agent["source_class"], "platform_default_agent")
        self.assertEqual(historical_default_agent["lifecycle"], "history")
        self.assertEqual(seed["source_class"], "repo_managed_seed")
        self.assertEqual(imported["source_class"], "external_import")
        self.assertEqual(user["source_class"], "user_owned")
        self.assertEqual(unknown["source_class"], "unknown_intent")

    def test_shadow_skill_families_cover_calibration_groups(self):
        self.assertEqual(
            classify_shadow_skill_family({"skill_id": DEFAULT_AGENT_SKILL_ID, "skill_name": "Default Agent Chat"}),
            "default_agent",
        )
        self.assertEqual(classify_shadow_skill_family({"skill_name": "pptx-generator"}), "artifact_heavy")
        self.assertEqual(classify_shadow_skill_family({"skill_name": "病历质控new"}), "clinical_contract")
        self.assertEqual(classify_shadow_skill_family({"skill_name": "generic helper"}), "ordinary_tool_runtime")

    def test_shadow_readiness_requires_real_work_outside_default_agent(self):
        readiness = evaluate_shadow_family_readiness(
            [
                {"shadow_family": "default_agent", "work_tool_calls": 0},
                {"shadow_family": "ordinary_tool_runtime", "work_tool_calls": 1},
                {"shadow_family": "artifact_heavy", "work_tool_calls": 0},
                {"shadow_family": "clinical_contract", "work_tool_calls": 2},
            ]
        )

        self.assertFalse(readiness["ready"])
        self.assertEqual(readiness["missing_families"], ["artifact_heavy"])
        self.assertEqual(readiness["exact_success_shadow_family_work_sample_counts"]["clinical_contract"], 1)
        self.assertEqual(readiness["exact_success_shadow_family_work_call_counts"]["clinical_contract"], 2)

    def test_managed_bootstrap_audit_keeps_policy_overwriters_explicit(self):
        by_symbol = {row["symbol"]: row for row in MANAGED_BOOTSTRAP_WRITE_PATHS}

        self.assertIn("overwritten", by_symbol["default_agent_chat_service.ensure_default_agent_chat_skill"]["policy_semantics"])
        self.assertIn("overwritten", by_symbol["bootstrap._ensure_ppi_single_agentic_skill"]["policy_semantics"])


if __name__ == "__main__":
    unittest.main()
