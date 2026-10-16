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
