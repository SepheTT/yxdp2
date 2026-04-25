from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class SkillRuntimeArtifactsTests(unittest.TestCase):
    @patch("app.skill_runtime.artifacts.utc_now_iso", return_value="2026-04-26T00:00:00Z")
    @patch("app.skill_runtime.artifacts.execute")
    @patch("app.skill_runtime.artifacts.fetch_all")
    def test_persist_platform_document_outputs_routes_to_matching_case_skill_run(
        self,
        mock_fetch_all,
        mock_execute,
        _mock_now,
    ) -> None:
        from app.skill_runtime.artifacts import persist_platform_document_outputs

        mock_fetch_all.return_value = [
            {
                "case_skill_run_id": "csr-chart",
                "review_run_id": "rr-1",
                "skill_id": "skill-chart",
                "capability_type": "chart_qc",
                "sequence_no": 0,
                "attempt_no": 1,
                "is_active": True,
            },
            {
                "case_skill_run_id": "csr-edu",
                "review_run_id": "rr-1",
                "skill_id": "skill-edu",
                "capability_type": "pharma_education",
                "sequence_no": 1,
                "attempt_no": 1,
                "is_active": True,
            },
        ]
        state = {
            "run_id": "rr-1",
            "selected_skills": [
                {
                    "skill_id": "skill-chart",
                    "review_type": "chart_qc_review",
                    "capability_type": "chart_qc",
                    "sequence_no": 0,
                },
                {
                    "skill_id": "skill-edu",
                    "review_type": "pharma_education_case_review",
                    "capability_type": "pharma_education",
                    "sequence_no": 1,
                },
            ],
            "skill_config_bundle": {
                "pharma_education_case_review": {
                    "artifact_contract": {
                        "emits_artifact": True,
                        "artifact_kind": "pharma_education_card",
                        "template_id": "tpl-edu",
                    }
                }
            },
            "platform_document_outputs": [
                {
                    "unit_name": "教育卡",
                    "unit_type": "education",
                    "review_type": "pharma_education_case_review",
                    "output": {
                        "title": "患者用药教育",
                        "sections": [{"title": "安全提醒"}],
                    },
                }
            ],
        }

        artifact_ids = persist_platform_document_outputs(object(), state)

        self.assertEqual(artifact_ids, ["rr-1::csr-edu::artifact::1"])
        insert_calls = [
            call
            for call in mock_execute.call_args_list
            if "INSERT INTO review_artifact" in call.args[1]
        ]
        self.assertEqual(len(insert_calls), 1)
        params = insert_calls[0].args[2]
        self.assertEqual(params[2], "csr-edu")
        self.assertEqual(params[3], "pharma_education_card")
        self.assertEqual(params[4], "tpl-edu")
        self.assertIn('"安全提醒"', params[7])


if __name__ == "__main__":
    unittest.main()
