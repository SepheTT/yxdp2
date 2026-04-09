from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class ReasoningUnitWorkbenchFixTests(unittest.TestCase):
    def test_validate_completion_adds_missing_checkpoint_finding(self) -> None:
        from app.graph.nodes.run_reasoning_units import _validate_completion

        parsed_review = {
            "parsed_ok": True,
            "results": [
                {"id": "AT-01", "result": "pass", "evidence": "已用药", "detail": "符合", "severity": "不合理"},
            ],
            "findings": [],
        }
        unit = {
            "unit_name": "抗栓治疗审查",
            "checkpoints": [
                {"id": "AT-01", "check": "检查点1", "severity": "不合理"},
                {"id": "AT-02", "check": "检查点2", "severity": "严重不合理"},
            ],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "block",
            },
        }
        state = {"flags": {}, "warnings": []}

        findings = _validate_completion(parsed_review, unit, "stroke_medication_review", 0, state)

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["_checkpoint_id"], "AT-02")
        self.assertEqual(findings[0]["finding_type"], "insufficient_info")

    def test_validate_completion_platform_finding_not_downgraded_by_evidence_heuristic(self) -> None:
        """Platform findings (with _source_unit) must NOT be downgraded by the
        evidence-in-reasoning heuristic — even when reasoning lacks chart keywords.
        This matches bind_evidence / aggregate_findings / assess_findings behavior."""
        from app.graph.nodes.run_reasoning_units import _validate_completion

        parsed_review = {
            "parsed_ok": True,
            "results": [
                {"id": "AT-02", "result": "fail", "evidence": "", "detail": "未见原文", "severity": "严重不合理"},
            ],
            "findings": [
                {
                    "finding_type": "issue",
                    "risk_level": "high",
                    "title": "[抗栓治疗审查] AT-02: 未见原文",
                    "reasoning_path": "结论：[issue] 双抗疗程不足",  # no chart keywords
                    "review_type": "stroke_medication_review",
                    "_source_unit": "抗栓治疗审查",
                    "_source_unit_idx": 0,
                    "_checkpoint_id": "AT-02",
                    "_checkpoint_severity": "严重不合理",
                    "_checkpoint_evidence": "",
                    "evidence_queries": [],
                }
            ],
        }
        unit = {
            "unit_name": "抗栓治疗审查",
            "checkpoints": [{"id": "AT-02", "check": "检查点2", "severity": "严重不合理"}],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        state = {"flags": {}, "warnings": []}

        findings = _validate_completion(parsed_review, unit, "stroke_medication_review", 0, state)

        # Platform finding must keep its original type — no heuristic downgrade
        self.assertEqual(findings[0]["finding_type"], "issue")
        self.assertEqual(findings[0]["risk_level"], "high")

    def test_validate_completion_nonplatform_finding_still_downgraded(self) -> None:
        """Non-platform findings (no _source_unit) should still be downgraded
        when reasoning lacks chart evidence — legacy behavior preserved."""
        from app.graph.nodes.run_reasoning_units import _validate_completion

        parsed_review = {
            "parsed_ok": True,
            "results": [
                {"id": "AT-02", "result": "fail", "evidence": "", "detail": "未见原文", "severity": "严重不合理"},
            ],
            "findings": [
                {
                    "finding_type": "issue",
                    "risk_level": "high",
                    "title": "[抗栓治疗审查] AT-02: 未见原文",
                    "reasoning_path": "未见原文",  # no chart keywords, no _source_unit
                    "review_type": "stroke_medication_review",
                    # NO _source_unit — this is a legacy/rule-based finding
                    "_source_unit_idx": 0,
                    "_checkpoint_id": "AT-02",
                    "_checkpoint_severity": "严重不合理",
                    "_checkpoint_evidence": "",
                    "evidence_queries": [],
                }
            ],
        }
        unit = {
            "unit_name": "抗栓治疗审查",
            "checkpoints": [{"id": "AT-02", "check": "检查点2", "severity": "严重不合理"}],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        state = {"flags": {}, "warnings": []}

        findings = _validate_completion(parsed_review, unit, "stroke_medication_review", 0, state)

        # Non-platform: legacy downgrade still applies
        self.assertEqual(findings[0]["finding_type"], "insufficient_info")
        self.assertEqual(findings[0]["risk_level"], "low")

    def test_validate_completion_blocks_when_insufficient_not_allowed(self) -> None:
        from app.graph.nodes.run_reasoning_units import _validate_completion

        parsed_review = {
            "parsed_ok": True,
            "results": [
                {"id": "AT-03", "result": "insufficient_info", "evidence": "", "detail": "资料不足", "severity": "不合理"},
            ],
            "findings": [
                {
                    "finding_type": "insufficient_info",
                    "risk_level": "medium",
                    "title": "[抗栓治疗审查] AT-03: 资料不足",
                    "reasoning_path": "资料不足",
                    "review_type": "stroke_medication_review",
                    "_source_unit": "抗栓治疗审查",
                    "_source_unit_idx": 0,
                    "_checkpoint_id": "AT-03",
                    "_checkpoint_severity": "不合理",
                    "_checkpoint_evidence": "",
                    "evidence_queries": [],
                }
            ],
        }
        unit = {
            "unit_name": "抗栓治疗审查",
            "checkpoints": [{"id": "AT-03", "check": "检查点3", "severity": "不合理"}],
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": False,
                "missing_evidence_action": "downgrade_to_insufficient",
            },
        }
        state = {"flags": {}, "warnings": []}

        findings = _validate_completion(parsed_review, unit, "stroke_medication_review", 0, state)

        self.assertEqual(findings[0]["finding_type"], "issue")
        self.assertTrue(findings[0]["blocked"])
        self.assertTrue(state["flags"]["blocked"])

    def test_validate_document_completion_checks_min_sections(self) -> None:
        from app.graph.nodes.run_reasoning_units import _validate_document_completion

        doc_output = {
            "unit_name": "出院用药小结",
            "unit_type": "summary",
            "review_type": "stroke_medication_review",
            "unit_idx": 0,
            "output": {
                "title": "小结",
                "sections": [{"heading": "用药", "content": "阿司匹林"}],
            },
        }
        unit = {
            "unit_name": "出院用药小结",
            "completion_policy": {
                "all_checkpoints_required": False,
                "allow_insufficient_info": True,
                "missing_evidence_action": "block",
                "min_output_sections": 2,
            },
        }
        state = {"warnings": []}

        validated = _validate_document_completion(doc_output, unit, state)

        self.assertIn("error", validated)
        self.assertIn("章节数不足", validated["error"])
        self.assertEqual(len(state["warnings"]), 1)

    def test_validate_document_completion_requires_chart_quotes(self) -> None:
        from app.graph.nodes.run_reasoning_units import _validate_document_completion

        doc_output = {
            "unit_name": "出院用药小结",
            "unit_type": "summary",
            "review_type": "stroke_medication_review",
            "unit_idx": 0,
            "output": {
                "title": "小结",
                "sections": [{"heading": "用药", "content": "阿司匹林"}],
            },
        }
        unit = {
            "unit_name": "出院用药小结",
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "block",
                "min_output_sections": 1,
            },
        }
        state = {"warnings": []}

        validated = _validate_document_completion(doc_output, unit, state)

        self.assertIn("必须引用病历原文", validated["error"])
        self.assertEqual(len(state["warnings"]), 1)

    def test_validate_document_completion_accepts_section_quotes(self) -> None:
        from app.graph.nodes.run_reasoning_units import _validate_document_completion

        doc_output = {
            "unit_name": "出院用药小结",
            "unit_type": "summary",
            "review_type": "stroke_medication_review",
            "unit_idx": 0,
            "output": {
                "title": "小结",
                "sections": [
                    {"heading": "用药", "content": "阿司匹林", "evidence_quote": "长期医嘱：阿司匹林100mg qd"},
                    {"heading": "注意事项", "content": "观察出血", "evidence_quote": "病程记录：无活动性出血"},
                ],
            },
        }
        unit = {
            "unit_name": "出院用药小结",
            "completion_policy": {
                "all_checkpoints_required": True,
                "allow_insufficient_info": True,
                "missing_evidence_action": "block",
                "min_output_sections": 1,
            },
        }
        state = {"warnings": []}

        validated = _validate_document_completion(doc_output, unit, state)

        self.assertNotIn("error", validated)
        self.assertEqual(state["warnings"], [])

    @patch("app.graph.nodes.run_skill_reasoning.llm_skill_reasoning")
    def test_run_skill_reasoning_skips_platform_review_types(self, mock_llm_skill_reasoning) -> None:
        from app.graph.nodes.run_skill_reasoning import run_skill_reasoning

        mock_llm_skill_reasoning.return_value = (
            {
                "findings": [
                    {
                        "rule_id": "rule-rules",
                        "finding_type": "issue",
                        "risk_level": "medium",
                        "reasoning_path": "命中规则",
                        "recommendation": "建议调整",
                        "evidence_queries": [],
                        "confidence_score": 0.9,
                    }
                ]
            },
            {"task": "skill_reasoning"},
        )

        state = {
            "review_types": ["platform_rt", "rules_rt"],
            "skill_meta_bundle": {
                "platform_rt": {"reasoning_mode": "platform_prompt"},
                "rules_rt": {"reasoning_mode": "rule_based"},
            },
            "skill_dsl_bundle": {
                "platform_rt": {
                    "rules": [
                        {
                            "rule_id": "rule-platform",
                            "checkpoint": "平台检查项",
                            "rule_type": "decision",
                            "emits_finding": True,
                        }
                    ]
                },
                "rules_rt": {
                    "rules": [
                        {
                            "rule_id": "rule-rules",
                            "checkpoint": "规则检查项",
                            "rule_type": "decision",
                            "emits_finding": True,
                        }
                    ]
                },
            },
            "patient_facts": {
                "chief_complaint": "头晕",
                "text_length": 500,
                "document_profile": {"medication_names": ["阿司匹林"], "coverage": {}},
                "document_signals": {},
            },
            "runtime_options": {"strict_mode": True},
            "findings": [],
            "llm_events": [],
            "warnings": [],
            "missing_facts": [],
            "missing_facts_raw": {},
            "checked_facts": {},
        }

        out = run_skill_reasoning(state)

        self.assertEqual(mock_llm_skill_reasoning.call_count, 1)
        self.assertEqual(len(out["findings"]), 1)
        self.assertEqual(out["findings"][0]["review_type"], "rules_rt")

    @patch("app.graph.nodes.run_skill_reasoning.llm_skill_reasoning")
    def test_run_skill_reasoning_does_not_fallback_after_platform_execution(self, mock_llm_skill_reasoning) -> None:
        from app.graph.nodes.run_skill_reasoning import run_skill_reasoning

        mock_llm_skill_reasoning.return_value = ({"findings": []}, {"task": "skill_reasoning"})

        state = {
            "review_types": ["platform_rt", "rules_rt"],
            "skill_meta_bundle": {
                "platform_rt": {"reasoning_mode": "platform_prompt"},
                "rules_rt": {"reasoning_mode": "rule_based"},
            },
            "skill_dsl_bundle": {
                "rules_rt": {
                    "rules": [
                        {
                            "rule_id": "rule-rules",
                            "checkpoint": "规则检查项",
                            "rule_type": "decision",
                            "emits_finding": True,
                        }
                    ]
                }
            },
            "patient_facts": {
                "chief_complaint": "头晕",
                "text_length": 500,
                "document_profile": {"medication_names": ["阿司匹林"], "coverage": {}},
                "document_signals": {},
            },
            "runtime_options": {"strict_mode": True},
            "findings": [],
            "llm_events": [],
            "warnings": [],
            "missing_facts": [],
            "missing_facts_raw": {},
            "checked_facts": {},
            "platform_reasoning_executed": True,
        }

        out = run_skill_reasoning(state)

        self.assertEqual(out.get("findings"), [])
        self.assertFalse(any(w.get("type") == "legacy_fallback_used" for w in out.get("warnings", [])))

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

    @patch("app.graph.nodes.generate_report.llm_generate_report")
    def test_generate_report_keeps_platform_document_outputs_without_insufficient_fallback(
        self,
        mock_llm_generate_report,
    ) -> None:
        from app.graph.nodes.generate_report import generate_report

        mock_llm_generate_report.return_value = ({}, {"task": "generate_report"})

        state = {
            "findings": [],
            "flags": {"blocked": False, "insufficient_info": False},
            "review_types": ["discharge_summary_review"],
            "platform_document_outputs": [
                {
                    "unit_name": "出院用药小结",
                    "unit_type": "summary",
                    "output": {"title": "小结", "sections": [{"heading": "用药", "content": "阿司匹林"}]},
                }
            ],
            "llm_events": [],
        }

        out = generate_report(state)
        report = out["report"]

        self.assertEqual(report["final_outcome"], "normal")
        self.assertIn("platform_document_outputs", report)
        self.assertEqual(len(report["platform_document_outputs"]), 1)
        self.assertIn("平台文档输出", report["overall_summary"])


if __name__ == "__main__":
    unittest.main()
