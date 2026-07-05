from __future__ import annotations

import json
import unittest

from backend.tests.support.golden_utils import (
    LEGACY_BASELINE_PATH,
    iter_fixture_states,
    normalize_findings,
)


class TestAssetGoldenBaseline(unittest.TestCase):
    def test_legacy_engine_output_matches_recorded_baseline(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine

        recorded = json.loads(LEGACY_BASELINE_PATH.read_text(encoding="utf-8"))
        cases = recorded["cases"]
        self.assertGreaterEqual(len(cases), 2)
        self.assertTrue(
            {"indication", "drug_selection", "duplicate_medication", "dose_route_frequency", "ddi"}
            <= set(recorded["coverage_matrix"])
        )

        for case_key, state in iter_fixture_states():
            findings, summary = run_ppi_rule_engine(state)
            self.assertEqual(
                {
                    "schema_version": summary.get("schema_version"),
                    "patient_count": summary.get("patient_count"),
                    "finding_count": summary.get("finding_count"),
                },
                cases[case_key]["summary"],
                case_key,
            )
            self.assertEqual(normalize_findings(findings), cases[case_key]["findings"], case_key)


if __name__ == "__main__":
    unittest.main()
