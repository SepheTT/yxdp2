from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.qc_verifier.catalog_verifier import evaluate_catalog_verifier


def _rule(rule_code: str, qc_type: str, **extra) -> dict:
    payload = {
        "rule_code": rule_code,
        "qc_type": qc_type,
        "rule_name": rule_code,
        "rule_summary": "summary",
        "severity": "minor",
        "applicability": {"scope": "listed_subtypes", "subtypes": ["lab_report"]},
        "is_active": True,
        "clinical_reviewer": "reviewer",
    }
    payload.update(extra)
    return payload


def _catalog(*rules: dict) -> dict:
    return {"version": "v", "catalog_hash": "h", "active_rules": list(rules), "inactive_rules": []}


def _state(*findings: dict) -> dict:
    return {
        "run_id": "rr-c2",
        "findings": list(findings),
        "document_sections_bundle": {
            "chart_qc": {
                "section_files": [
                    {
                        "index": 0,
                        "section_type": "lab_report",
                        "text": "血常规提示 WBC 18.5，患者否认发热。",
                        "chart_document_id": "doc-lab",
                        "source_file_id": "sf-lab",
                        "page_number": 5,
                    }
                ]
            }
        },
        "qc_verifier_context": {},
    }


def _shadow(rule_code: str, qc_type: str = "content_qc", *, subtype: str = "lab_report", verdict: str = "applicable") -> dict:
    return {
        "rule_code": rule_code,
        "qc_type": qc_type,
        "subject_type": "chart_document",
        "subject_ref": "doc-lab",
        "chart_document_id": "doc-lab",
        "source_file_id": "sf-lab",
        "shadow_subtype": subtype,
        "shadow_verdict": verdict,
        "suppressed_reason": None,
        "notes": None,
    }


class TestQcVerifierCatalogVerifier(unittest.TestCase):
    def test_formal_checker_outcomes_map(self) -> None:
        for outcome, expected_status in (("pass", "pass"), ("fail", "fail"), ("na", "na"), ("blocked", "blocked")):
            with self.subTest(outcome=outcome):
                finding = {
                    "finding_id": f"f-{outcome}",
                    "rule_code": "ER-F",
                    "chart_document_id": "doc-lab",
                    "checker_outcome": outcome,
                }
                payload = evaluate_catalog_verifier(
                    _state(finding),
                    _catalog(_rule("ER-F", "form_qc")),
                    [_shadow("ER-F", "form_qc")],
                )
                self.assertEqual(payload["verifier_findings"][0]["status"], expected_status)

    def test_er34_non_pathology_uses_pure_helper(self) -> None:
        rule = _rule("ER-34", "form_qc", na_is_suppressed=True, na_suppressed_reason="er34_subtype_not_applicable")
        with patch("app.qc_verifier.catalog_verifier.evaluate_er34_with_subtype", wraps=__import__(
            "app.qc_verifier.er34_evaluator",
            fromlist=["evaluate_er34_with_subtype"],
        ).evaluate_er34_with_subtype) as mock_helper:
            payload = evaluate_catalog_verifier(
                _state(),
                _catalog(rule),
                [_shadow("ER-34", "form_qc", subtype="lab_report")],
            )

        mock_helper.assert_called()
        row = payload["verifier_findings"][0]
        self.assertEqual(row["status"], "na")
        self.assertEqual(row["verifier_status"], "suppressed")
        self.assertEqual(row["suppressed_reason"], "er34_subtype_not_applicable")

    def test_content_no_candidate_emits_pass(self) -> None:
        payload = evaluate_catalog_verifier(
            _state(),
            _catalog(_rule("ER-C", "content_qc")),
            [_shadow("ER-C")],
        )

        row = payload["verifier_findings"][0]
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["verifier_status"], "confirmed")

    def test_current_capability_filters_chart_qc_rules(self) -> None:
        state = _state()
        state["current_capability_type"] = "pharma_analysis"
        payload = evaluate_catalog_verifier(
            state,
            _catalog(_rule("ER-C", "content_qc")),
            [_shadow("ER-C")],
        )

        self.assertEqual(payload["verifier_findings"], [])

    def test_mixed_catalog_evaluates_only_current_capability_rules(self) -> None:
        state = _state()
        state["current_case_skill_run"] = {"case_skill_run_id": "csr-pa", "capability_type": "pharma_analysis"}
        payload = evaluate_catalog_verifier(
            state,
            _catalog(
                _rule("ER-C", "content_qc", capability_type="chart_qc"),
                _rule("PA-C", "content_qc", capability_type="pharma_analysis"),
            ),
            [_shadow("ER-C"), _shadow("PA-C")],
        )

        rule_codes = {row["rule_code"] for row in payload["verifier_findings"]}
        self.assertEqual(rule_codes, {"PA-C"})

    def test_content_quote_mismatch_needs_review(self) -> None:
        finding = {
            "finding_id": "f-miss",
            "rule_code": "ER-C",
            "chart_document_id": "doc-lab",
            "confidence": 0.9,
            "evidence_quotes": [{"quote_text": "不存在的引文"}],
        }
        payload = evaluate_catalog_verifier(_state(finding), _catalog(_rule("ER-C", "content_qc")), [_shadow("ER-C")])

        row = payload["verifier_findings"][0]
        self.assertEqual(row["status"], "fail")
        self.assertEqual(row["verifier_status"], "needs_review")

    def test_content_low_confidence_suppresses(self) -> None:
        finding = {
            "finding_id": "f-low",
            "rule_code": "ER-C",
            "chart_document_id": "doc-lab",
            "confidence": 0.2,
            "evidence_quotes": [{"quote_text": "WBC 18.5"}],
        }
        payload = evaluate_catalog_verifier(_state(finding), _catalog(_rule("ER-C", "content_qc")), [_shadow("ER-C")])

        row = payload["verifier_findings"][0]
        self.assertEqual(row["status"], "na")
        self.assertEqual(row["verifier_status"], "suppressed")
        self.assertEqual(row["suppressed_reason"], "low_confidence")

    def test_cross_missing_required_document_blocks(self) -> None:
        rule = _rule("ER-X", "cross_document_qc", required_documents=["pathology_report", "lab_report"])
        payload = evaluate_catalog_verifier(
            _state(),
            _catalog(rule),
            [_shadow("ER-X", "cross_document_qc", subtype="lab_report")],
        )

        row = payload["verifier_findings"][0]
        self.assertEqual(row["status"], "blocked")
        self.assertEqual(row["verifier_status"], "suppressed")
        self.assertEqual(row["suppressed_reason"], "missing_required_doc:pathology_report")

    def test_negative_signal_changes_confirmed_to_needs_review(self) -> None:
        finding = {
            "finding_id": "f-neg",
            "rule_code": "ER-C",
            "chart_document_id": "doc-lab",
            "confidence": 0.9,
            "reasoning_path": "患者否认相关问题",
            "evidence_quotes": [{"quote_text": "WBC 18.5"}],
        }
        rule = _rule("ER-C", "content_qc", negative_signals=["否认"])
        payload = evaluate_catalog_verifier(_state(finding), _catalog(rule), [_shadow("ER-C")])

        self.assertEqual(payload["verifier_findings"][0]["verifier_status"], "needs_review")

    def test_duplicate_candidates_collapse(self) -> None:
        payload = evaluate_catalog_verifier(
            _state(),
            _catalog(_rule("ER-C", "content_qc")),
            [_shadow("ER-C"), _shadow("ER-C")],
        )

        self.assertEqual(len(payload["verifier_findings"]), 1)
        self.assertEqual(payload["verifier_summary"]["deduped_count"], 1)

    def test_source_suppression_provenance_is_copied(self) -> None:
        finding = {
            "finding_id": "f-prov",
            "rule_code": "ER-C",
            "chart_document_id": "doc-lab",
            "confidence": 0.2,
            "evidence_quotes": [{"quote_text": "WBC 18.5"}],
            "pre_suppress_finding_type": "issue",
            "suppressed_original_conclusion": "old",
        }
        payload = evaluate_catalog_verifier(_state(finding), _catalog(_rule("ER-C", "content_qc")), [_shadow("ER-C")])

        row = payload["verifier_findings"][0]
        self.assertEqual(row["pre_suppress_finding_type"], "issue")
        self.assertTrue(row["suppressed_by_rule_gate"])

    def test_unmapped_candidates_emit_warnings(self) -> None:
        missing_rule_code = {"finding_id": "f-no-rule", "chart_document_id": "doc-lab"}
        unknown_catalog_rule = {"finding_id": "f-unknown", "rule_code": "ER-UNKNOWN", "chart_document_id": "doc-lab"}

        payload = evaluate_catalog_verifier(
            _state(missing_rule_code, unknown_catalog_rule),
            _catalog(_rule("ER-C", "content_qc")),
            [_shadow("ER-C")],
        )

        warnings = payload["warnings"]
        self.assertEqual(warnings[0]["kind"], "unmapped_candidate_rule_code")
        self.assertEqual(warnings[0]["reason"], "missing_rule_code")
        self.assertIn(
            {
                "kind": "unmapped_candidate_rule_code",
                "reason": "catalog_rule_not_found",
                "rule_code": "ER-UNKNOWN",
                "count": 1,
            },
            warnings,
        )


if __name__ == "__main__":
    unittest.main()
