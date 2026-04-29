from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch


class ChartStudioDryRunPolicyTests(unittest.TestCase):
    def test_dry_run_returns_deterministic_policy_diagnostics(self) -> None:
        from app.api.v1.chart_studio import _DryRunUnitRequest, dry_run_unit

        reasoning_schema = {
            "schema_version": "reasoning_schema_v0",
            "deterministic_hint_policy": {
                "enabled": True,
                "hint_source": "document_field_hints",
                "fail_min_confidence": "medium",
                "unresolved_action": "fallback_to_llm",
            },
            "reasoning_units": [
                {
                    "unit_id": "u1",
                    "unit_name": "病案首页",
                    "unit_type": "review",
                    "checkpoints": [
                        {
                            "id": "SD-001",
                            "source": "shandong_checklist",
                            "check": "出院时间是否完整",
                            "severity": "严重缺陷",
                        }
                    ],
                }
            ],
        }
        version_row = {
            "skill_version_id": "ver-1",
            "reasoning_schema_json": json.dumps(reasoning_schema, ensure_ascii=False),
            "runtime_bundle_json": None,
            "authoring_bundle_json": None,
            "section_schema_json": None,
            "facts_contract_json": None,
            "report_template_json": None,
            "authoring_meta_json": None,
            "clinical_intent": "",
            "logic_notes": "",
            "skill_config_json": None,
            "runtime_adapter": None,
        }
        case_facts_row = {
            "patient_facts_json": "{}",
            "clinical_facts_json": "{}",
        }

        def fake_fetch_one(_conn, query: str, _params=()):
            if "FROM skill_versions" in query:
                return version_row
            if "SELECT applicable_review_type FROM skills" in query:
                return {"applicable_review_type": "chart_qc_case_review"}
            if "FROM case_structured_facts" in query:
                return case_facts_row
            return None

        with patch("app.api.v1.chart_studio._check_skill_write_access", return_value=None), patch(
            "app.api.v1.chart_studio.fetch_one", side_effect=fake_fetch_one
        ), patch(
            "app.graph.nodes.run_reasoning_units.execute_review_unit_standalone",
            return_value=([], [], []),
        ) as mock_execute, patch("app.graph.nodes.run_reasoning_units.logger.warning") as mock_warning:
            response = dry_run_unit(
                "skill-1",
                _DryRunUnitRequest(version_id="ver-1", unit_id="u1", case_id="case-1"),
                conn=object(),
                current_user=SimpleNamespace(role="admin", user_id="admin"),
            )

        data = response["data"]
        diagnostics = data["deterministic_hint_policy"]
        self.assertTrue(diagnostics["enabled"])
        self.assertEqual(diagnostics["policy_source"], "policy")
        self.assertIn(
            "deterministic_hint_policy.unknown_key",
            {item.get("code") for item in diagnostics["warnings"]},
        )
        self.assertIn("deterministic_hint_policy", mock_execute.call_args.kwargs)
        self.assertEqual(mock_warning.call_count, 1)
        self.assertEqual(mock_warning.call_args.args[1]["unit_id"], "u1")


if __name__ == "__main__":
    unittest.main()
