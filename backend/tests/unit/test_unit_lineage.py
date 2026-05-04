from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.graph.nodes._unit_lineage import record_unit_lineage
from app.graph.nodes.run_reasoning_units import _make_completion_finding


class TestUnitLineage(unittest.TestCase):
    def test_v2_lineage_uses_payload_metadata_without_source_unit(self) -> None:
        finding = record_unit_lineage(
            {"facts_contract_id": "chart_qc_inpatient_v2"},
            {"finding_type": "issue", "_source_unit": "legacy"},
            "unit-a",
            2,
        )

        self.assertNotIn("_source_unit", finding)
        self.assertNotIn("_source_unit_idx", finding)
        self.assertEqual(
            finding["payload_json"]["metadata"]["unit_lineage"],
            {"unit_id": "unit-a", "unit_idx": 2},
        )

    def test_legacy_lineage_keeps_source_unit_compatibility(self) -> None:
        state: dict = {}
        finding = record_unit_lineage(state, {"finding_type": "issue"}, "unit-a", 2)

        self.assertEqual(finding["_source_unit"], "unit-a")
        self.assertEqual(finding["_source_unit_idx"], 2)
        self.assertEqual(state["warnings"][0]["type"], "legacy_source_unit_lineage_compat")

    def test_completion_finding_honors_v2_lineage(self) -> None:
        finding = _make_completion_finding(
            unit_name="unit-a",
            review_type="chart_qc_case_review",
            unit_idx=3,
            checkpoint_id="cp-1",
            checkpoint_text="检查点",
            severity="严重",
            finding_type="issue",
            reasoning_path="reason",
            state={"facts_contract_id": "chart_qc_inpatient_v2"},
        )

        self.assertNotIn("_source_unit", finding)
        self.assertEqual(
            finding["payload_json"]["metadata"]["unit_lineage"],
            {"unit_id": "unit-a", "unit_idx": 3},
        )

    def test_aggregate_surface_uses_v2_payload_unit_lineage(self) -> None:
        from app.graph.nodes.aggregate_findings import _validate_aggregated

        validated = _validate_aggregated(
            [
                {
                    "finding_id": "f1",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "payload_json": {"metadata": {"unit_lineage": {"unit_id": "unit-v2", "unit_idx": 4}}},
                    "evidence": [{"source": "case", "quote": "证据"}],
                }
            ]
        )

        self.assertEqual(validated[0]["source_unit"], "unit-v2")
        self.assertEqual(validated[0]["source_unit_idx"], 4)


if __name__ == "__main__":
    unittest.main()
