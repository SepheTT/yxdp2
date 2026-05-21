from __future__ import annotations

import unittest

from app.graph.nodes.ingest_case import ingest_case


class IngestCaseReviewTypesTest(unittest.TestCase):
    def test_accepts_v1_case_skill_review_types(self) -> None:
        for review_type in (
            "medication_analysis_case_review",
            "pharma_education_case_review",
            "chart_qc_case_review",
            "followup_plan",
        ):
            state = {
                "run_id": "run-smoke",
                "files": [{"file_id": "file-smoke"}],
                "review_types": [review_type],
                "flags": {},
                "errors": [],
            }

            result = ingest_case(state)

            self.assertFalse(result["flags"].get("blocked"), review_type)
            self.assertEqual([], result["errors"], review_type)

    def test_allows_prescription_json_without_uploaded_files(self) -> None:
        state = {
            "run_id": "run-ppi-single",
            "runtime_adapter": "clinical_prescription_json",
            "files": [],
            "review_types": ["ppi_medication_review"],
            "flags": {},
            "errors": [],
        }

        result = ingest_case(state)

        self.assertFalse(result["flags"].get("blocked"))
        self.assertEqual([], result["errors"])


if __name__ == "__main__":
    unittest.main()
