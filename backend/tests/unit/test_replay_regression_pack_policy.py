from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ReplayRegressionPackPolicyTests(unittest.TestCase):
    def test_replay_reasoning_variant_passes_resolved_policy_to_runtime_helper(self) -> None:
        from scripts.replay_regression_pack import replay_reasoning_variant

        reasoning_schema = {
            "deterministic_hint_policy": {
                "enabled": True,
                "hint_source": "document_field_hints",
                "fail_confidence_min": "medium",
                "pass_confidence_min": "high",
                "unresolved_action": "fallback_to_llm",
                "extra_key": "diagnostic smoke",
            },
            "reasoning_units": [
                {
                    "unit_id": "u1",
                    "unit_type": "review",
                    "section_selectors": [],
                    "checkpoints": [{"id": "SD-001", "source": "shandong_checklist"}],
                }
            ],
        }

        with tempfile.TemporaryDirectory() as tmp:
            base_dir = Path(tmp)
            variant_dir = base_dir / "base"
            variant_dir.mkdir()
            (variant_dir / "patient_facts.json").write_text("{}", encoding="utf-8")
            (variant_dir / "clinical_facts.json").write_text("{}", encoding="utf-8")
            (variant_dir / "document_sections.json").write_text("[]", encoding="utf-8")
            (variant_dir / "expected.json").write_text(json.dumps({"expectations": []}), encoding="utf-8")

            with patch(
                "app.graph.nodes.run_reasoning_units.execute_review_unit_standalone",
                return_value=([], [], []),
            ) as mock_execute, patch("app.graph.nodes.run_reasoning_units.logger.warning") as mock_warning:
                result = replay_reasoning_variant(
                    variant_dir,
                    base_dir=base_dir,
                    reasoning_schema=reasoning_schema,
                    clinical_intent="",
                    logic_notes="",
                )

        self.assertTrue(result["match"])
        policy = mock_execute.call_args.kwargs["deterministic_hint_policy"]
        self.assertTrue(policy["enabled"])
        self.assertEqual(policy["policy_source"], "policy")
        self.assertEqual(policy["fail_confidence_min"], "medium")
        self.assertEqual(policy["pass_confidence_min"], "high")
        self.assertEqual(mock_warning.call_count, 1)
        self.assertEqual(mock_warning.call_args.args[1]["caller"], "replay_regression_pack")
        self.assertEqual(mock_warning.call_args.args[1]["variant_name"], "base")


if __name__ == "__main__":
    unittest.main()
