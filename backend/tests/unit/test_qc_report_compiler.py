from __future__ import annotations

import unittest

from app.qc_report.compiler import MissingReportInputsError, _assemble_report, compile_report_from_state


def _inputs() -> dict:
    return {
        "review_run_id": "rr-d",
        "qc_run_id": "rr-d::qc",
        "catalog_hash": "catalog-hash",
        "case_id": "case-1",
        "review_types": ["chart_qc"],
        "findings": [
            {
                "source_finding_id": "raw-1",
                "rule_code": "ER-C",
                "qc_type": "content_qc",
                "subject_type": "document",
                "subject_ref": "doc-1",
                "chart_document_id": "doc-1",
                "source_file_id": "sf-1",
                "status": "fail",
                "verifier_status": "confirmed",
                "finding_title": "content issue",
                "evidence_anchors": [{"source_file_id": "sf-1", "chart_document_id": "doc-1", "page_number": 2, "quote_text": "quote"}],
            },
            {
                "rule_code": "ER-PASS",
                "qc_type": "content_qc",
                "subject_type": "document",
                "subject_ref": "doc-2",
                "chart_document_id": "doc-2",
                "source_file_id": "sf-2",
                "status": "pass",
                "verifier_status": "confirmed",
                "evidence_anchors": [],
            },
        ],
        "findings_subject": {
            "rr-d::raw-1": {
                "subject_type": "document",
                "subject_ref": "doc-1",
                "chart_document_id": "doc-1",
                "chart_section_id": None,
                "source_file_id": "sf-1",
                "bundle_fingerprint": None,
                "targets": [{"chart_document_id": "doc-1", "source_file_id": "sf-1", "target_role": "primary"}],
            }
        },
        "evidence_anchors": {},
        "findings_index": {},
        "coverage": {},
        "unknown_documents": [],
        "warnings": [],
    }


class TestQcReportCompiler(unittest.TestCase):
    def test_compile_report_from_state_requires_inputs(self) -> None:
        with self.assertRaises(MissingReportInputsError):
            compile_report_from_state({"run_id": "rr-d"})

    def test_assemble_report_uses_legacy_and_synthetic_ids(self) -> None:
        payload = _assemble_report(_inputs())
        finding_ids = [row["qc_finding_id"] for row in payload["qc_findings"]]

        self.assertIn("rr-d::raw-1", finding_ids)
        self.assertTrue(any(item.startswith("rr-d::synth::") for item in finding_ids))
        self.assertEqual(payload["qc_run_id"], "rr-d::qc")
        self.assertEqual(payload["catalog_hash"], "catalog-hash")
        self.assertEqual(payload["qc_evidence"][0]["qc_evidence_id"], "rr-d::raw-1::qcev::1")
        self.assertEqual(payload["qc_finding_targets"][0]["qc_finding_target_id"], "rr-d::raw-1::target::1")

    def test_assemble_report_is_deterministic_across_input_order(self) -> None:
        left = _inputs()
        right = _inputs()
        right["findings"] = list(reversed(right["findings"]))

        self.assertEqual(_assemble_report(left)["qc_findings"], _assemble_report(right)["qc_findings"])


if __name__ == "__main__":
    unittest.main()
