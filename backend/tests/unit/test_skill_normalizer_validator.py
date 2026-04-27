from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.validator import validate


class TestSkillNormalizerValidator(unittest.TestCase):
    def test_validate_flags_structural_and_semantic_prechecks(self) -> None:
        issues = validate(
            {
                "review_goal": "抗菌药方案审核",
                "clinical_lines": [
                    {
                        "name": "短 judge",
                        "judge": "太短",
                        "sections_required": [],
                        "applies_when": [
                            {
                                "path": "patient_facts.not_in_whitelist",
                                "op": "truthy",
                            }
                        ],
                    },
                    {
                        "name": "长 judge",
                        "judge": "A" * 501,
                        "sections_required": ["医嘱单"],
                        "applies_when": [],
                    },
                ],
            }
        )

        self.assertIn("clinical_line[短 judge].judge_too_short", issues)
        self.assertIn("clinical_line[短 judge].sections_required_empty", issues)
        self.assertIn(
            "clinical_line[短 judge].applies_when_path_not_allowed:patient_facts.not_in_whitelist",
            issues,
        )
        self.assertIn("clinical_line[长 judge].judge_too_long", issues)

    def test_validate_flags_empty_clinical_lines(self) -> None:
        issues = validate({"review_goal": "抗凝审核", "clinical_lines": []})
        self.assertEqual(issues, ["clinical_lines_empty"])


if __name__ == "__main__":
    unittest.main()
