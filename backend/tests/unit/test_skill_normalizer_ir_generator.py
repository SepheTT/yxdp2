from __future__ import annotations

import sys
import unittest
from pathlib import Path

from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.ir_generator import generate
from app.services.skill_normalizer.models import IntentTuple, SourceSpec


class TestSkillNormalizerIRGenerator(unittest.TestCase):
    def test_generate_accepts_whitelisted_sections_facts_and_ops(self) -> None:
        intent = IntentTuple(
            task_goal="审核卒中患者抗栓方案",
            applicable_population="卒中住院患者",
            judgment_criteria=["判断抗栓主线是否匹配病因和病程阶段"],
            information_sources=["医嘱单", "病程记录"],
            evidence_basis="依据卒中指南",
        )
        source = SourceSpec(type="guideline_doc", doc_ids=["doc-1"])

        def fake_llm(*, prompt, context, output_model):  # noqa: ANN001
            self.assertIn("白名单", prompt)
            self.assertIn("allowed_fact_paths", context)
            return {
                "blueprint_version": "1.0",
                "review_goal": "审核卒中患者抗栓方案",
                "applies_to_include": "卒中住院患者",
                "clinical_lines": [
                    {
                        "name": "抗栓主线",
                        "judge": "判断抗栓主线是否匹配病因和病程阶段",
                        "applies_when": [
                            {
                                "path": "clinical_facts.clinical_typing.stroke_type",
                                "op": "truthy",
                                "on_high_confidence_fail": "na",
                                "on_low_confidence_fail": "skipped",
                                "reason_code": "stroke_type_missing",
                            }
                        ],
                        "sections_required": ["医嘱单", "病程记录"],
                        "facts_required": ["用药清单", "卒中分型"],
                    }
                ],
            }

        result = generate(intent, source, llm_invoke=fake_llm)
        self.assertEqual(result.review_goal, "审核卒中患者抗栓方案")
        self.assertEqual(result.clinical_lines[0].sections_required, ["医嘱单", "病程记录"])
        self.assertEqual(result.clinical_lines[0].facts_required, ["用药清单", "卒中分型"])

    def test_generate_rejects_non_whitelisted_output_via_pydantic(self) -> None:
        intent = IntentTuple(task_goal="审核抗菌药使用")
        source = SourceSpec(type="hospital_protocol", doc_ids=["doc-2"])

        def fake_llm(*, prompt, context, output_model):  # noqa: ANN001
            return {
                "blueprint_version": "1.0",
                "review_goal": "审核抗菌药使用",
                "applies_to_include": "住院患者",
                "clinical_lines": [
                    {
                        "name": "抗菌药主线",
                        "judge": "判断抗菌药方案是否合理",
                        "applies_when": [
                            {
                                "path": "patient_facts.unknown_field",
                                "op": "greater_than",
                                "value": 1,
                            }
                        ],
                        "sections_required": ["麻醉记录"],
                        "facts_required": ["不存在的结构化事实"],
                    }
                ],
            }

        with self.assertRaises(ValidationError):
            generate(intent, source, llm_invoke=fake_llm)


if __name__ == "__main__":
    unittest.main()
