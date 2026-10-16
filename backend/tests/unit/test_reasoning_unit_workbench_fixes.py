from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class ReasoningUnitWorkbenchFixTests(unittest.TestCase):
    def test_guardrails_do_not_zero_out_high_risk_platform_findings_with_default_confidence(self) -> None:
        from app.llm.guardrails import apply_output_guardrails

        findings = [
            {
                "finding_id": "f-platform-1",
                "finding_type": "needs_plan",
                "risk_level": "high",
                "confidence_score": 0.72,
                "reasoning_path": "结论：[needs_plan] 消化道出血后恢复抗血小板的时间点仍需明确",
                "recommendation": "建议在出院小结中明确门诊复评时点与恢复方案。",
                "_source_unit": "出血后抗栓再平衡",
            }
        ]

        guarded = apply_output_guardrails(findings, {})
        self.assertEqual(guarded[0]["finding_type"], "needs_plan")
        self.assertNotIn("_guardrail_warnings", guarded[0])











    @patch("app.api.v1.chart_studio.fetch_one")
    @patch("app.api.v1.chart_studio._check_skill_write_access")
    def test_validate_authoring_uses_explicit_null_reasoning_schema_override(
        self,
        mock_check_access,
        mock_fetch_one,
    ) -> None:
        from app.api.v1.chart_studio import validate_authoring
        from app.schemas.chart_studio import ValidateAuthoringRequest

        mock_check_access.return_value = None
        mock_fetch_one.side_effect = [
            {"skill_id": "skill-1"},
            {
                "skill_version_id": "ver-1",
                "compiled_dsl_json": json.dumps({"rules": []}, ensure_ascii=False),
                "validation_result": None,
                "section_schema_json": json.dumps(
                    {
                        "sections": [
                            {
                                "section_type": "入院记录",
                                "keywords": ["入院记录"],
                                "semantic_roles": ["admission_record"],
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                "facts_contract_json": json.dumps({}, ensure_ascii=False),
                "report_template_json": json.dumps({}, ensure_ascii=False),
                "reasoning_schema_json": json.dumps(
                    {
                        "reasoning_units": [
                            {"unit_id": "dup"},
                            {"unit_id": "dup"},
                        ]
                    },
                    ensure_ascii=False,
                ),
            },
            {"cnt": 0},
        ]

        response = validate_authoring(
            "skill-1",
            ValidateAuthoringRequest(reasoning_schema=None),
            conn=object(),
            current_user=SimpleNamespace(role="admin", user_id="u-1", is_department_head=False, department=None),
        )

        data = response["data"]
        self.assertFalse(any(item["code"] == "duplicate_unit_id" for item in data["blockers"]))











if __name__ == "__main__":
    unittest.main()
