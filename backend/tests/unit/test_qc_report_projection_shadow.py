from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from app.qc_report.projection import project_shadow_report


def _payload() -> dict:
    return {
        "compiler_version": "chart_qc_report_compiler_v1",
        "catalog_hash": "catalog-hash",
        "review_run_id": "rr-d",
        "qc_run_id": "rr-d::qc",
        "qc_findings": [
            {
                "qc_finding_id": "rr-d::synth::abc",
                "review_run_id": "rr-d",
                "qc_type": "content_qc",
                "rule_code": "ER-C",
                "subject_type": "document",
                "subject_ref": "doc-1",
                "chart_document_id": "doc-1",
                "source_file_id": "sf-1",
                "status": "pass",
                "verifier_status": "confirmed",
                "suppressed_by_rule_gate": False,
                "finding_payload": {"rule_code": "ER-C"},
            }
        ],
        "qc_evidence": [
            {
                "qc_evidence_id": "rr-d::synth::abc::qcev::1",
                "qc_finding_id": "rr-d::synth::abc",
                "source_file_id": "sf-1",
                "chart_document_id": "doc-1",
                "page_number": 1,
                "quote_text": "quote",
            }
        ],
        "qc_finding_targets": [
            {
                "qc_finding_target_id": "rr-d::synth::abc::target::1",
                "qc_finding_id": "rr-d::synth::abc",
                "chart_document_id": "doc-1",
                "source_file_id": "sf-1",
                "target_role": "primary",
            }
        ],
        "summary": {},
        "coverage": {},
        "unknown_documents": [],
        "warnings": [],
    }


class TestQcReportProjectionShadow(unittest.TestCase):
    @patch("app.qc_report.projection._write_sidecar", return_value="/tmp/sidecar.json")
    @patch("app.qc_report.projection.fetch_one", return_value={"qc_run_id": "existing-qc-run"})
    @patch("app.qc_report.projection.execute")
    def test_shadow_projection_cleanup_upsert_and_manifest(self, mock_execute, _mock_fetch_one, _mock_sidecar) -> None:
        result = project_shadow_report(_payload(), object())

        self.assertEqual(result["qc_run_id"], "existing-qc-run")
        sqls = [str(call.args[1]) for call in mock_execute.call_args_list]
        self.assertLess(next(i for i, sql in enumerate(sqls) if "DELETE FROM qc_finding_targets" in sql), next(i for i, sql in enumerate(sqls) if "INSERT INTO qc_finding(" in sql))
        self.assertIn("RETURNING qc_run_id", str(_mock_fetch_one.call_args.args[1]))
        self.assertIn("source_file_id = COALESCE(EXCLUDED.source_file_id, qc_run.source_file_id)", str(_mock_fetch_one.call_args.args[1]))
        self.assertEqual(_mock_fetch_one.call_args.args[2][6], "catalog-hash")
        first_finding_insert = next(i for i, sql in enumerate(sqls) if "INSERT INTO qc_finding(" in sql)
        self.assertLess(next(i for i, sql in enumerate(sqls) if "DELETE FROM qc_evidence" in sql), first_finding_insert)
        self.assertIn("ON CONFLICT (review_run_id, kind)", next(sql for sql in sqls if "INSERT INTO qc_projection_manifest" in sql))
        manifest_params = next(call.args[2] for call in mock_execute.call_args_list if "INSERT INTO qc_projection_manifest" in str(call.args[1]))
        self.assertEqual(manifest_params[1], "shadow")
        self.assertEqual(json.loads(manifest_params[3]), ["rr-d::synth::abc"])
        self.assertEqual(json.loads(manifest_params[4]), ["rr-d::synth::abc::qcev::1"])
        finding_params = next(call.args[2] for call in mock_execute.call_args_list if "INSERT INTO qc_finding(" in str(call.args[1]))
        self.assertEqual(finding_params[1], "existing-qc-run")
        self.assertFalse(any("INSERT INTO findings(" in sql or "INSERT INTO evidence_links(" in sql for sql in sqls))

    @patch("app.qc_report.projection._write_sidecar", side_effect=OSError("readonly"))
    @patch("app.qc_report.projection.fetch_one", return_value={"qc_run_id": "existing-qc-run"})
    @patch("app.qc_report.projection.execute")
    def test_sidecar_failure_keeps_db_projection_result(self, _mock_execute, _mock_fetch_one, _mock_sidecar) -> None:
        result = project_shadow_report(_payload(), object())

        self.assertIsNone(result["sidecar_path"])
        self.assertEqual(result["warnings"][0]["kind"], "compiler_shadow_sidecar_failure")

    @patch("app.qc_report.projection._write_sidecar", return_value="/tmp/sidecar.json")
    @patch("app.qc_report.projection.fetch_one", return_value={"qc_run_id": "existing-qc-run"})
    @patch("app.qc_report.projection.execute")
    def test_shadow_projection_preserves_existing_source_file_id_when_payload_has_none(
        self,
        _mock_execute,
        mock_fetch_one,
        _mock_sidecar,
    ) -> None:
        payload = _payload()
        for collection in ("qc_findings", "qc_evidence", "qc_finding_targets"):
            for row in payload[collection]:
                row["source_file_id"] = None

        project_shadow_report(payload, object())

        self.assertIn("source_file_id = COALESCE(EXCLUDED.source_file_id, qc_run.source_file_id)", str(mock_fetch_one.call_args.args[1]))
        self.assertIsNone(mock_fetch_one.call_args.args[2][2])


if __name__ == "__main__":
    unittest.main()
