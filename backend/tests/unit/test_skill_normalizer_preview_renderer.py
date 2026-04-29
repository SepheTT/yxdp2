from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.blueprint.compiler import compile_blueprint
from app.blueprint.parser import parse_blueprint
from app.services.skill_normalizer.preview_renderer import render


_BLUEPRINT_YAML = """\
blueprint_version: "1.0"
review_goal: 围手术期抗菌药审查
applies_to:
  病种: 围手术期住院患者
clinical_lines:
  - name: 围手术期抗菌药主线
    judge: 判断围手术期抗菌药选择、时机和疗程是否合理
    applies_when:
      - path: patient_facts.lab_results
        op: truthy
        on_high_confidence_fail: na
        on_low_confidence_fail: skipped
        reason_code: lab_missing
    需要看的病历部分:
      必看: [医嘱单, 病程记录]
      参考: [检验报告]
    需要看的结构化事实:
      必看: [用药清单, 检验结果]
"""


class TestSkillNormalizerPreviewRenderer(unittest.TestCase):
    def test_render_returns_doctor_readable_preview_only(self) -> None:
        reasoning_schema = compile_blueprint(parse_blueprint(_BLUEPRINT_YAML)).reasoning_schema
        preview = render(
            reasoning_schema,
            warnings=[{"code": "numeric_threshold_downgraded", "affected_line_name": "围手术期抗菌药主线"}],
        )
        payload = preview.model_dump()
        serialized = json.dumps(payload, ensure_ascii=False)

        self.assertTrue(preview.trigger_conditions)
        self.assertTrue(preview.judgment_points)
        self.assertIn("医嘱单", preview.required_sections)
        self.assertIn("证据", preview.evidence_requirement)
        self.assertEqual(preview.degraded_markers[0].severity, "red")
        self.assertNotIn("section_selectors", serialized)
        self.assertNotIn("fact_selectors", serialized)
        self.assertNotIn("unit_id", serialized)


if __name__ == "__main__":
    unittest.main()
