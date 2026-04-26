from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class SkillRuntimeDetectorTests(unittest.TestCase):
    def test_has_any_chart_qc_uses_review_level_selected_skills(self) -> None:
        from app.skill_runtime.detector import has_any_chart_qc_skill

        state = {
            "selected_skills": [
                {"skill_id": "pharma", "capability_type": "pharma_analysis"},
                {"skill_id": "chart", "capability_type": "chart_qc"},
            ],
            "current_capability_type": "pharma_analysis",
        }

        self.assertTrue(has_any_chart_qc_skill(state))

    def test_is_pure_chart_qc_rejects_empty_selected_skills(self) -> None:
        from app.skill_runtime.detector import is_pure_chart_qc_run

        self.assertFalse(is_pure_chart_qc_run({"selected_skills": []}))

    def test_detect_capability_prefers_current_skill(self) -> None:
        from app.skill_runtime.detector import detect_capability_type

        state = {
            "selected_skills": [{"skill_id": "chart", "capability_type": "chart_qc"}],
            "current_case_skill_run": {"capability_type": "pharma_analysis"},
        }

        self.assertEqual(detect_capability_type(state), "pharma_analysis")


if __name__ == "__main__":
    unittest.main()
