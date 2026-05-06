from __future__ import annotations

import unittest
from typing import Any
from unittest import mock

from app.graph.nodes.aggregate_findings import aggregate_findings


class TestAggregateSuppressedFilter(unittest.TestCase):
    def _run_aggregate(self, findings: list[dict[str, Any]], **state_overrides: Any) -> dict[str, Any]:
        state: dict[str, Any] = {
            "findings": findings,
            "gating_missing_info": [],
            "runtime_options": {
                "strict_high_risk_gate": True,
                "cross_bucket_dedup": True,
            },
            "warnings": [],
        }
        state.update(state_overrides)
        settings_mock = mock.MagicMock()
        settings_mock.strict_evidence_gate = True
        with mock.patch("app.core.config.get_settings", return_value=settings_mock):
            return aggregate_findings(state)

    def _finding(self, finding_id: str, finding_type: str, **extra: Any) -> dict[str, Any]:
        finding: dict[str, Any] = {
            "finding_id": finding_id,
            "finding_type": finding_type,
            "risk_level": "medium",
            "reasoning_path": f"{finding_id} reasoning",
            "recommendation": f"{finding_id} recommendation",
            "conclusion": f"{finding_id} conclusion",
            "missing_fact": f"{finding_id} missing fact",
            "_source_unit": "chart_qc_unit",
            "trigger_conditions": {
                "checkpoint_id": f"cp-{finding_id}",
                "rule_id": f"rule-{finding_id}",
            },
        }
        finding.update(extra)
        return finding

    def _ids_in_report_sections(self, state: dict[str, Any]) -> set[str]:
        found: set[str] = set()
        for bucket in state.get("report_sections", {}).values():
            for finding in bucket:
                finding_id = finding.get("finding_id")
                if finding_id:
                    found.add(finding_id)
        return found

    def _ids_in_aggregated_findings(self, state: dict[str, Any]) -> set[str]:
        return {
            finding.get("finding_id")
            for finding in state.get("aggregated_findings", [])
            if finding.get("finding_id")
        }

    def test_private_suppressed_sentinel_is_excluded_from_report_buckets(self) -> None:
        suppressed = self._finding(
            "f-private-suppressed",
            "issue",
            _suppressed_by_rule_gate=True,
        )

        result = self._run_aggregate([suppressed])

        self.assertNotIn("f-private-suppressed", self._ids_in_report_sections(result))
        self.assertNotIn("f-private-suppressed", self._ids_in_aggregated_findings(result))
        self.assertIn(suppressed, result["findings"])

    def test_public_suppressed_field_is_excluded_from_report_buckets(self) -> None:
        suppressed = self._finding(
            "f-public-suppressed",
            "needs_plan",
            suppressed_by_rule_gate=True,
        )

        result = self._run_aggregate([suppressed])

        self.assertNotIn("f-public-suppressed", self._ids_in_report_sections(result))
        self.assertNotIn("f-public-suppressed", self._ids_in_aggregated_findings(result))
        self.assertIn(suppressed, result["findings"])

    def test_suppression_does_not_depend_on_finding_type(self) -> None:
        findings = [
            self._finding("f-suppressed-issue", "issue", _suppressed_by_rule_gate=True),
            self._finding("f-suppressed-needs-plan", "needs_plan", _suppressed_by_rule_gate=True),
            self._finding("f-suppressed-insufficient", "insufficient", _suppressed_by_rule_gate=True),
            self._finding("f-suppressed-ok", "ok", _suppressed_by_rule_gate=True),
        ]

        result = self._run_aggregate(findings)

        self.assertEqual(set(), self._ids_in_report_sections(result))
        self.assertEqual(set(), self._ids_in_aggregated_findings(result))
        self.assertEqual(findings, result["findings"])

    def test_no_sentinel_findings_remain_in_original_buckets(self) -> None:
        findings = [
            self._finding("f-plain-issue", "issue"),
            self._finding("f-plain-needs-plan", "needs_plan"),
            self._finding("f-plain-insufficient", "insufficient"),
            self._finding("f-plain-ok", "ok"),
        ]

        result = self._run_aggregate(findings)
        sections = result["report_sections"]

        self.assertEqual(["f-plain-issue"], [f.get("finding_id") for f in sections["issue"]])
        self.assertEqual(["f-plain-needs-plan"], [f.get("finding_id") for f in sections["needs_plan"]])
        self.assertEqual(["f-plain-insufficient"], [f.get("finding_id") for f in sections["insufficient"]])
        self.assertEqual(["f-plain-ok"], [f.get("finding_id") for f in sections["ok"]])
        self.assertEqual(
            {"f-plain-issue", "f-plain-needs-plan", "f-plain-insufficient", "f-plain-ok"},
            self._ids_in_aggregated_findings(result),
        )

    def test_contract_audit_fields_are_injected_into_aggregated_findings(self) -> None:
        result = self._run_aggregate(
            [self._finding("f-chart-qc", "issue")],
            facts_contract_id="chart_qc_inpatient_v2",
            catalog_id="chart_qc_shandong_inpatient_v1",
            catalog_version="1.0.0",
            catalog_hash="sha256:catalog",
            report_template_id="chart_qc_inpatient_v1",
        )

        finding = result["aggregated_findings"][0]
        self.assertEqual(finding["facts_contract_id_at_run"], "chart_qc_inpatient_v2")
        self.assertEqual(finding["catalog_id_at_run"], "chart_qc_shandong_inpatient_v1")
        self.assertEqual(finding["catalog_version_at_run"], "1.0.0")
        self.assertEqual(finding["catalog_hash_at_run"], "sha256:catalog")
        self.assertEqual(finding["report_template_id_at_run"], "chart_qc_inpatient_v1")

    def test_truthy_non_boolean_sentinel_values_do_not_suppress(self) -> None:
        finding = self._finding(
            "f-truthy-string",
            "issue",
            _suppressed_by_rule_gate="true",
            suppressed_by_rule_gate="true",
        )

        result = self._run_aggregate([finding])

        self.assertIn("f-truthy-string", self._ids_in_report_sections(result))
        self.assertIn("f-truthy-string", self._ids_in_aggregated_findings(result))


if __name__ == "__main__":
    unittest.main()
