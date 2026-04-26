from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class SkillRuntimeLoadFindingsTests(unittest.TestCase):
    @patch(
        "app.skill_runtime.load_findings.fetch_one",
        return_value={
            "selected_skills_json": (
                '[{"skill_id":"skill-a","skill_version_id":"sv-a",'
                '"version_label":"A v1","review_type":"stroke_medication_review"}]'
            )
        },
    )
    @patch("app.skill_runtime.load_findings.fetch_all")
    def test_load_review_findings_attaches_frozen_skill_snapshot(
        self,
        mock_fetch_all,
        _mock_fetch_one,
    ) -> None:
        from app.skill_runtime.load_findings import load_review_findings

        mock_fetch_all.side_effect = [
            [
                {
                    "case_skill_run_id": "csr-a",
                    "review_run_id": "rr-1",
                    "skill_id": "skill-a",
                    "capability_type": "chart_qc",
                    "status": "succeeded",
                    "sequence_no": 0,
                    "attempt_no": 1,
                    "is_active": True,
                    "superseded_by": None,
                    "started_at": None,
                    "completed_at": None,
                    "error_text": None,
                    "catalog_hash": "catalog-1",
                }
            ],
            [],
        ]

        result = load_review_findings(object(), "rr-1")

        [row] = result["case_skill_runs"]
        self.assertEqual(row["skill_version_id"], "sv-a")
        self.assertEqual(row["version_label"], "A v1")
        self.assertEqual(row["review_type"], "stroke_medication_review")

    @patch("app.skill_runtime.load_findings.fetch_all")
    def test_load_review_artifacts_filters_active_attempts_and_parses_content(self, mock_fetch_all) -> None:
        from app.skill_runtime.load_findings import load_review_artifacts

        mock_fetch_all.return_value = [
            {
                "artifact_id": "art-1",
                "review_run_id": "rr-1",
                "case_skill_run_id": "csr-1",
                "artifact_kind": "pharma_education_card",
                "template_id": "tpl-1",
                "title": "用药教育卡",
                "status": "draft",
                "content_json": '{"sections":[{"title":"安全提醒"}]}',
                "created_at": "2026-04-26T00:00:00Z",
                "updated_at": "2026-04-26T00:00:00Z",
            }
        ]

        result = load_review_artifacts(object(), "rr-1")

        self.assertIn("csr.is_active = TRUE", mock_fetch_all.call_args.args[1])
        self.assertEqual(result[0]["content_json"]["sections"][0]["title"], "安全提醒")


if __name__ == "__main__":
    unittest.main()
