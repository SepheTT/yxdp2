from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.intent_parse import parse


class TestSkillNormalizerIntentParse(unittest.TestCase):
    def test_parse_keeps_missing_dimensions_as_none(self) -> None:
        def fake_llm(*, prompt, context, output_model):  # noqa: ANN001
            self.assertIn("严格 JSON", prompt)
            self.assertIn("医嘱单", context["nl_description"])
            return {
                "task_goal": "检查围手术期抗菌药是否合理",
                "applicable_population": "围手术期住院患者",
                "judgment_criteria": ["判断抗菌药选择、时机和疗程是否合理"],
                "information_sources": ["医嘱单", "病程记录"],
                "output_requirements": None,
                "evidence_basis": None,
            }

        result = parse(
            "请根据医嘱单和病程记录，检查围手术期抗菌药是否合理。",
            llm_invoke=fake_llm,
        )

        self.assertEqual(result.task_goal, "检查围手术期抗菌药是否合理")
        self.assertEqual(result.applicable_population, "围手术期住院患者")
        self.assertEqual(result.information_sources, ["医嘱单", "病程记录"])
        self.assertIsNone(result.output_requirements)
        self.assertIsNone(result.evidence_basis)


if __name__ == "__main__":
    unittest.main()
