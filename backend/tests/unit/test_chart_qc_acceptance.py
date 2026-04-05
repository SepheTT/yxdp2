from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_MANIFEST = _BACKEND_DIR / "tests" / "fixtures" / "chart_qc_eval" / "sample_manifest.json"
_FIELD_MANIFEST = _BACKEND_DIR / "tests" / "fixtures" / "chart_qc_field_eval" / "sample_manifest.json"


class ChartQcAcceptanceTests(unittest.TestCase):
    def test_chart_qc_runtime_acceptance_is_green(self) -> None:
        from scripts.accept_chart_qc_runtime import run_acceptance

        report = run_acceptance(_MANIFEST)

        self.assertGreaterEqual(report["sample_count"], 2)
        self.assertEqual(report["failed_count"], 0)
        self.assertGreaterEqual(report["formal_rule_asset_rule_count"], 6)
        self.assertTrue(all(item["passed"] for item in report["samples"]))

    def test_chart_qc_field_runtime_acceptance_is_green(self) -> None:
        from scripts.accept_chart_qc_field_runtime import run_acceptance

        report = run_acceptance(_FIELD_MANIFEST)

        self.assertGreaterEqual(report["sample_count"], 2)
        self.assertEqual(report["failed_count"], 0)
        self.assertTrue(all(item["passed"] for item in report["samples"]))


class TestPlatformPrewarmNoFallback(unittest.TestCase):
    """Phase D: Verify that platform-preheated paths produce fallback=0.

    When platform prewarm files are present (scan_summary.json, batch_*.json,
    facts_contract_summary.json), the runtime should NOT trigger any legacy
    fallback.  Any ``legacy_fallback_used`` warning in a platform-preheated
    scenario is treated as a hard failure.
    """

    def test_migration_gate_rejects_any_fallback_for_prewarmed_run(self) -> None:
        """migration_gate default max_fallback=0 rejects even 1 legacy fallback warning."""
        from app.tools.migration_gate import _build_metrics, _evaluate_gate

        # Simulate a run with 1 legacy_fallback_used warning
        detail_with_fallback = {
            "status": "success",
            "findings": [{"finding_type": "issue"} for _ in range(10)],
            "warnings": [{"type": "legacy_fallback_used", "review_type": "stroke_medication_review"}],
            "skill_kb_citation_count": 5,
            "case_record_citation_count": 3,
            "citation_mix_ratio": 0.6,
        }
        metrics = _build_metrics(detail_with_fallback)
        self.assertEqual(metrics["legacy_fallback_used_count"], 1)

        # With the new default max_fallback=0, this must fail
        passed, failures = _evaluate_gate(metrics, min_findings=1, max_fallback=0)
        self.assertFalse(passed)
        self.assertTrue(
            any("legacy_fallback_used_count" in f for f in failures),
            f"Expected fallback failure in: {failures}",
        )

    def test_migration_gate_passes_when_zero_fallback(self) -> None:
        """migration_gate passes when no legacy fallback warnings exist."""
        from app.tools.migration_gate import _build_metrics, _evaluate_gate

        detail_clean = {
            "status": "success",
            "findings": [{"finding_type": "issue"} for _ in range(10)],
            "warnings": [],
            "skill_kb_citation_count": 5,
            "case_record_citation_count": 3,
            "citation_mix_ratio": 0.6,
        }
        metrics = _build_metrics(detail_clean)
        self.assertEqual(metrics["legacy_fallback_used_count"], 0)

        passed, failures = _evaluate_gate(metrics, min_findings=1, max_fallback=0)
        self.assertTrue(passed, f"Unexpected failures: {failures}")

    @patch("app.graph.nodes.run_skill_reasoning.llm_skill_reasoning")
    def test_successful_llm_produces_zero_fallback_warnings(
        self,
        mock_llm,
    ) -> None:
        """When LLM reasoning succeeds, no legacy_fallback_used warning should be emitted."""
        from app.graph.nodes.run_skill_reasoning import run_skill_reasoning

        mock_llm.return_value = (
            {
                "findings": [
                    {
                        "rule_id": "rule_1",
                        "finding_type": "issue",
                        "risk_level": "high",
                        "conclusion": "发现问题",
                        "reasoning_path": "推理路径",
                        "recommendation": "建议",
                        "evidence_queries": [],
                        "confidence_score": 0.9,
                    }
                ]
            },
            {"task": "skill_reasoning"},
        )

        state = {
            "review_types": ["stroke_medication_review"],
            "skill_dsl_bundle": {
                "stroke_medication_review": {
                    "rules": [
                        {
                            "rule_id": "rule_1",
                            "checkpoint": "核查1",
                            "rule_type": "decision",
                            "emits_finding": True,
                        }
                    ]
                }
            },
            "patient_facts": {
                "chief_complaint": "头痛",
                "text_length": 500,
                "document_profile": {"medication_names": ["阿司匹林"], "coverage": {}},
                "document_signals": {},
            },
            "runtime_options": {"strict_mode": True},
            "findings": [],
            "llm_events": [],
            "warnings": [],
            "missing_facts": [],
            "missing_facts_raw": {},
            "checked_facts": {},
        }

        out = run_skill_reasoning(state)

        # Verify findings were produced by LLM path
        self.assertGreaterEqual(len(out.get("findings") or []), 1)

        # The key assertion: no legacy_fallback_used warnings
        fallback_warnings = [
            w for w in (out.get("warnings") or [])
            if w.get("type") == "legacy_fallback_used"
        ]
        self.assertEqual(
            len(fallback_warnings), 0,
            f"Platform-preheated scenario should produce fallback=0 but got: {fallback_warnings}",
        )

    def test_acceptance_script_checks_platform_prewarm_fallback_zero(self) -> None:
        """Acceptance script should include platform_prewarm_fallback_zero flag for each sample."""
        from scripts.accept_chart_qc_runtime import run_acceptance

        report = run_acceptance(_MANIFEST)

        for sample in report["samples"]:
            self.assertIn(
                "platform_prewarm_fallback_zero",
                sample,
                f"Sample {sample.get('sample_id')} missing platform_prewarm_fallback_zero field",
            )
            # All acceptance samples use prewarm, so this should be True
            self.assertTrue(
                sample["platform_prewarm_fallback_zero"],
                f"Sample {sample.get('sample_id')} should have prewarm active",
            )
            # And the sample should still pass
            self.assertTrue(
                sample["passed"],
                f"Sample {sample.get('sample_id')} failed: {sample.get('failures')}",
            )


if __name__ == "__main__":
    unittest.main()
