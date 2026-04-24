from __future__ import annotations

import unittest

from app.qc_verifier.subtype_context import resolve_document_subtype_for_finding


class TestSubtypeContext(unittest.TestCase):
    def test_local_finding_fields_have_highest_priority(self):
        finding = {
            "document_subtype": "lab_report",
            "_document_subtype": "pathology_report",
            "finding_id": "f-1",
        }
        context = {"document_subtype_by_finding_id": {"f-1": "ecg_report"}}
        self.assertEqual(resolve_document_subtype_for_finding(finding, context), "lab_report")

    def test_private_local_field_beats_trigger_and_context(self):
        finding = {
            "_document_subtype": "imaging_report",
            "trigger_conditions": [{"document_subtype": "pathology_report"}],
            "finding_id": "f-1",
        }
        context = {"document_subtype_by_finding_id": {"f-1": "ecg_report"}}
        self.assertEqual(resolve_document_subtype_for_finding(finding, context), "imaging_report")

    def test_trigger_subtype_fields_beat_context_maps(self):
        finding = {
            "trigger_conditions": [{"subtype_hint": "ecg_report"}],
            "finding_id": "f-1",
        }
        context = {"document_subtype_by_finding_id": {"f-1": "lab_report"}}
        self.assertEqual(resolve_document_subtype_for_finding(finding, context), "ecg_report")

    def test_context_maps_are_used_by_explicit_keys_only(self):
        context = {
            "document_subtype_by_finding_id": {"f-1": "lab_report"},
            "document_subtype_by_section_id": {"s-1": "ecg_report"},
            "document_subtype_by_chart_document_id": {"c-1": "imaging_report"},
            "document_subtype_by_source_file_id": {"sf-1": "pathology_report"},
        }
        self.assertEqual(resolve_document_subtype_for_finding({"finding_id": "f-1"}, context), "lab_report")
        self.assertEqual(resolve_document_subtype_for_finding({"section_id": "s-1"}, context), "ecg_report")
        self.assertEqual(
            resolve_document_subtype_for_finding({"chart_document_id": "c-1"}, context),
            "imaging_report",
        )
        self.assertEqual(
            resolve_document_subtype_for_finding({"source_file_id": "sf-1"}, context),
            "pathology_report",
        )

    def test_blank_values_are_missing_and_unknown_report_is_preserved(self):
        self.assertIsNone(resolve_document_subtype_for_finding({"document_subtype": "  "}))
        self.assertIsNone(
            resolve_document_subtype_for_finding(
                {"finding_id": "f-1"},
                {"document_subtype_by_finding_id": {"f-1": ""}},
            )
        )
        self.assertEqual(resolve_document_subtype_for_finding({"_document_subtype": "unknown_report"}), "unknown_report")

    def test_missing_context_returns_none(self):
        self.assertIsNone(resolve_document_subtype_for_finding({"finding_id": "f-1"}))


if __name__ == "__main__":
    unittest.main()
