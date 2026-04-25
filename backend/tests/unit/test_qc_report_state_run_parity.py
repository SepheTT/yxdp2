from __future__ import annotations

import unittest
from unittest.mock import patch

from app.qc_report.compiler import _assemble_report, compile_report_from_run


def _inputs() -> dict:
    return {
        "review_run_id": "rr-parity",
        "qc_run_id": "rr-parity::qc",
        "catalog_hash": "catalog-hash",
        "case_id": "case-parity",
        "review_types": ["chart_qc"],
        "findings": [
            {
                "rule_code": "ER-C",
                "qc_type": "content_qc",
                "subject_type": "document",
                "subject_ref": "doc-1",
                "chart_document_id": "doc-1",
                "source_file_id": "sf-1",
                "status": "pass",
                "verifier_status": "confirmed",
                "evidence_anchors": [],
            }
        ],
        "findings_subject": {},
        "evidence_anchors": {},
        "findings_index": {},
        "coverage": {},
        "unknown_documents": [],
        "warnings": [],
    }


class TestQcReportStateRunParity(unittest.TestCase):
    def test_compile_from_run_replays_projected_rows(self) -> None:
        state_payload = _assemble_report(_inputs())

        def fake_fetch_one(_conn, query, params=()):
            if "FROM qc_run" in query:
                return {"qc_run_id": "rr-parity::qc", "review_run_id": "rr-parity", "rulebase_version": "catalog-hash"}
            if "FROM review_runs" in query:
                return {"run_id": "rr-parity", "case_id": "case-parity", "review_types_json": '["chart_qc"]'}
            return None

        def fake_fetch_all(_conn, query, params=()):
            if "FROM qc_finding_targets" in query:
                return state_payload["qc_finding_targets"]
            if "FROM qc_evidence" in query:
                return state_payload["qc_evidence"]
            if "FROM qc_finding" in query:
                return state_payload["qc_findings"]
            return []

        with patch("app.qc_report.compiler.fetch_one", side_effect=fake_fetch_one), patch(
            "app.qc_report.compiler.fetch_all",
            side_effect=fake_fetch_all,
        ):
            run_payload = compile_report_from_run("rr-parity::qc", object())

        self.assertEqual(
            [row["qc_finding_id"] for row in state_payload["qc_findings"]],
            [row["qc_finding_id"] for row in run_payload["qc_findings"]],
        )
        self.assertEqual(state_payload["summary"], run_payload["summary"])
        self.assertEqual(state_payload["catalog_hash"], run_payload["catalog_hash"])


if __name__ == "__main__":
    unittest.main()
