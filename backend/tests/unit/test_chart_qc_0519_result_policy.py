from __future__ import annotations

import json
import unittest


class ChartQc0519ResultPolicyTests(unittest.TestCase):
    def test_normalizes_0519_insufficient_detail_to_issue_public_view(self) -> None:
        from app.services.chart_qc_0519_result_policy import (
            CHART_QC_0519_PUBLIC_POLICY,
            normalize_chart_qc_0519_public_detail,
        )

        detail = {
            "trace": {
                "unit_outcomes": [
                    {
                        "unit_id": "chart_qc_0519_unit_1_4",
                        "unit_name": "操作",
                        "checkpoint_id": "1.4.2",
                        "rule_id": "chart_qc_0519_rule_1_4_2",
                        "rule_code": "1.4.2",
                        "rule_name": "操作记录及时完整",
                        "status": "insufficient",
                        "source": "completion_policy",
                        "missing_required_inputs": ["section:procedure_note:手术记录"],
                    }
                ],
                "outcome_summary": {"issue": 0, "insufficient": 1, "total_checkpoints": 1, "total_units": 1},
            },
            "findings": [
                {
                    "finding_id": "f1",
                    "finding_type": "insufficient",
                    "checkpoint_id": "1.4.2",
                    "conclusion_text": "缺少必看文书",
                    "evidence": [],
                }
            ],
            "aggregated_findings_json": json.dumps(
                [
                    {
                        "finding_id": "f1",
                        "finding_type": "insufficient",
                        "checkpoint_id": "1.4.2",
                    }
                ],
                ensure_ascii=False,
            ),
        }

        normalized = normalize_chart_qc_0519_public_detail(detail)

        outcome = normalized["trace"]["unit_outcomes"][0]
        self.assertEqual(outcome["status"], "issue")
        self.assertEqual(outcome["original_status"], "insufficient")
        self.assertEqual(outcome["conversion_policy"], CHART_QC_0519_PUBLIC_POLICY)
        self.assertIn("手术记录", outcome["rationale"])
        self.assertEqual(normalized["trace"]["outcome_summary"]["issue"], 1)
        self.assertEqual(normalized["trace"]["outcome_summary"]["insufficient"], 0)

        finding = normalized["findings"][0]
        self.assertEqual(finding["finding_type"], "issue")
        self.assertEqual(finding["original_finding_type"], "insufficient")
        self.assertIn("需复核", finding["conclusion"])
        self.assertIn("需复核", finding["conclusion_text"])
        self.assertNotIn("未找到可支持", finding["conclusion_text"])

        aggregated = json.loads(normalized["aggregated_findings_json"])
        self.assertEqual(aggregated[0]["finding_type"], "issue")

    def test_leaves_non_0519_insufficient_detail_unchanged(self) -> None:
        from app.services.chart_qc_0519_result_policy import normalize_chart_qc_0519_public_detail

        detail = {
            "trace": {
                "unit_outcomes": [
                    {
                        "unit_id": "other_unit",
                        "checkpoint_id": "1.4.2",
                        "rule_id": "other_rule_1_4_2",
                        "status": "insufficient",
                    }
                ],
                "outcome_summary": {"issue": 0, "insufficient": 1},
            },
            "findings": [{"finding_type": "insufficient", "checkpoint_id": "1.4.2"}],
        }

        normalized = normalize_chart_qc_0519_public_detail(detail)

        self.assertEqual(normalized["trace"]["unit_outcomes"][0]["status"], "insufficient")
        self.assertEqual(normalized["findings"][0]["finding_type"], "insufficient")

    def test_normalizes_persisted_external_result(self) -> None:
        from app.services.chart_qc_0519_result_policy import normalize_chart_qc_0519_external_result

        result = {
            "schema_version": "case_review_report/v1",
            "rule_results": [
                {
                    "rule_id": "chart_qc_0519_rule_3_1_1",
                    "rule_code": "3.1.1",
                    "status": "insufficient_info",
                    "result": "NULL",
                    "result_label": "证据不足",
                }
            ],
            "actionable_findings": [{"finding_type": "insufficient", "checkpoint_id": "3.1.1"}],
            "findings": [{"finding_type": "insufficient", "checkpoint_id": "3.1.1"}],
        }

        normalized = normalize_chart_qc_0519_external_result(result)

        self.assertEqual(normalized["rule_results"][0]["status"], "issue")
        self.assertEqual(normalized["rule_results"][0]["result"], "0")
        self.assertEqual(normalized["rule_results"][0]["original_status"], "insufficient_info")
        self.assertEqual(normalized["findings"][0]["finding_type"], "issue")

    def test_extraction_gap_public_text_does_not_claim_chart_content_missing(self) -> None:
        from app.services.chart_qc_0519_result_policy import normalize_chart_qc_0519_external_result

        normalized = normalize_chart_qc_0519_external_result(
            {
                "schema_version": "case_review_report/v1",
                "rule_results": [
                    {
                        "rule_id": "chart_qc_0519_rule_2_6_1",
                        "rule_code": "2.6.1",
                        "status": "insufficient_info",
                        "missing_required_inputs": ["extraction_gap:2.6.1:缺死亡病例讨论时间"],
                    }
                ],
            }
        )

        item = normalized["rule_results"][0]
        self.assertEqual(item["status"], "issue")
        self.assertIn("自动质控抽取缺口", item["reason"])
        self.assertIn("缺死亡病例讨论时间", item["reason"])
        self.assertNotIn("缺少必需病历内容", item["reason"])

    def test_uncertain_public_text_is_review_needed_not_missing(self) -> None:
        from app.services.chart_qc_0519_result_policy import normalize_chart_qc_0519_external_result

        normalized = normalize_chart_qc_0519_external_result(
            {
                "schema_version": "case_review_report/v1",
                "rule_results": [
                    {
                        "rule_id": "chart_qc_0519_rule_3_4_1",
                        "rule_code": "3.4.1",
                        "rule_name": "家属签字时有授权同意书和知情同意书，签署或填写规范",
                        "status": "insufficient_info",
                        "missing_required_inputs": ["uncertain:3.4.1:无法自动确认患方签名或授权委托书"],
                    }
                ],
            }
        )

        item = normalized["rule_results"][0]
        self.assertEqual(item["status"], "issue")
        self.assertIn("需复核", item["reason"])
        self.assertIn("无法自动确认患方签名或授权委托书", item["reason"])
        self.assertNotIn("缺少必需病历内容", item["reason"])
        self.assertNotIn("未找到可支持", item["reason"])

    def test_empty_0519_insufficient_fallback_does_not_quote_rule_text_as_missing(self) -> None:
        from app.services.chart_qc_0519_result_policy import normalize_chart_qc_0519_external_result

        normalized = normalize_chart_qc_0519_external_result(
            {
                "schema_version": "case_review_report/v1",
                "rule_results": [
                    {
                        "rule_id": "chart_qc_0519_rule_3_4_1",
                        "rule_code": "3.4.1",
                        "rule_name": "家属签字时有授权同意书和知情同意书，签署或填写规范",
                        "status": "insufficient_info",
                    }
                ],
            }
        )

        reason = normalized["rule_results"][0]["reason"]
        self.assertIn("需复核", reason)
        self.assertIn("签字、授权委托书或知情同意书是否齐全规范", reason)
        self.assertNotIn("未找到可支持", reason)
        self.assertNotIn("通过的依据", reason)

    def test_empty_0519_fallback_uses_checkpoint_specific_review_topic(self) -> None:
        from app.services.chart_qc_0519_result_policy import normalize_chart_qc_0519_external_result

        normalized = normalize_chart_qc_0519_external_result(
            {
                "schema_version": "case_review_report/v1",
                "rule_results": [
                    {
                        "rule_id": "chart_qc_0519_rule_3_1_2",
                        "rule_code": "3.1.2",
                        "rule_name": "检查检验等报告单齐全，粘贴格式规范",
                        "status": "insufficient_info",
                    },
                    {
                        "rule_id": "chart_qc_0519_rule_3_1_4",
                        "rule_code": "3.1.4",
                        "rule_name": "医师、患者或家属签字无遗漏",
                        "status": "insufficient_info",
                    },
                    {
                        "unit_id": "chart_qc_0519_unit_2_2",
                        "unit_name": "0519·三级查房制度",
                        "rule_id": "chart_qc_0519_rule_2_2_3",
                        "rule_code": "2.2.3",
                        "rule_name": "首次上级医师查房记录完整",
                        "status": "insufficient_info",
                    },
                ],
            }
        )

        first_reason = normalized["rule_results"][0]["reason"]
        second_reason = normalized["rule_results"][1]["reason"]
        third_reason = normalized["rule_results"][2]["reason"]
        self.assertIn("医嘱中的检查/检验项目是否均有对应报告单", first_reason)
        self.assertIn("出院记录、入院记录、病程记录、会诊记录、知情同意书的医师及患方签字是否齐全", second_reason)
        self.assertIn("首次上级医师查房是否在入院48小时内完成", third_reason)
        self.assertNotIn("病案首页字段是否完整准确", first_reason)
        self.assertNotIn("病案首页字段是否完整准确", second_reason)
        self.assertNotIn("病案首页字段是否完整准确", third_reason)

    def test_public_detail_sanitizes_stale_payload_reasoning(self) -> None:
        from app.services.chart_qc_0519_result_policy import normalize_chart_qc_0519_public_detail

        normalized = normalize_chart_qc_0519_public_detail(
            {
                "trace": {
                    "unit_outcomes": [
                        {
                            "unit_id": "chart_qc_0519_unit_3_3",
                            "checkpoint_id": "3.3.1",
                            "rule_id": "chart_qc_0519_rule_3_3_1",
                            "status": "pass",
                        }
                    ]
                },
                "findings": [
                    {
                        "finding_id": "f-cover",
                        "finding_type": "issue",
                        "_checkpoint_id": "3.3.1",
                        "dedupe_key": "0519·病历首页管理::3.3.1",
                        "conclusion": "[insufficient] 需复核：系统未能自动抽取入院时间、出院时间、实际住院天数",
                        "reasoning_path": (
                            "结论：[insufficient] 需复核：系统未能自动抽取入院时间、出院时间、实际住院天数。"
                        ),
                        "payload": {
                            "conclusion": "[insufficient] 缺失关键信息：信息不足",
                            "reasoning_path": "结论：[insufficient] 缺失关键信息：信息不足",
                        },
                    }
                ],
            }
        )

        payload = normalized["findings"][0]["payload"]
        self.assertIn("需复核", payload["conclusion"])
        self.assertIn("系统未能自动抽取", payload["reasoning_path"])
        self.assertNotIn("缺失关键信息：信息不足", json.dumps(normalized, ensure_ascii=False))

    def test_normalizes_unified_skill_run_case_detail_trace(self) -> None:
        from app.services.chart_qc_0519_result_policy import CHART_QC_0519_PUBLIC_POLICY
        from app.services.skill_run_router_service import _normalize_case_run_detail

        detail = _normalize_case_run_detail(
            {
                "run_id": "run-0519",
                "runner_scope": "case",
                "status": "success",
                "case_snapshot_version": None,
                "result_schema_version": "case_review_report/v1",
                "analysis_result_json": None,
                "derived_views_json": None,
                "derived_views_status": None,
                "platform_context_json": None,
                "error_text": None,
                "created_at": "2026-06-02T00:00:00Z",
                "started_at": "2026-06-02T00:00:00Z",
                "ended_at": "2026-06-02T00:00:01Z",
                "duration_ms": 1000,
                "warning_text": None,
                "trace_json": json.dumps(
                    {
                        "trace_version": "phase1_v2",
                        "run_type": "review",
                        "unit_outcomes": [
                            {
                                "unit_id": "chart_qc_0519_unit_1_1",
                                "unit_name": "0519·入院",
                                "checkpoint_id": "1.1.1",
                                "rule_id": "chart_qc_0519_rule_1_1_1",
                                "rule_code": "1.1.1",
                                "rule_name": "入院记录完整",
                                "status": "insufficient",
                                "raw_result": "insufficient_info",
                                "source": "llm",
                            }
                        ],
                        "outcome_summary": {
                            "total_units": 1,
                            "total_checkpoints": 1,
                            "pass": 0,
                            "na": 0,
                            "issue": 0,
                            "needs_plan": 0,
                            "insufficient": 1,
                            "skipped": 0,
                            "error": 0,
                        },
                    },
                    ensure_ascii=False,
                ),
            },
            {"capability_type": "chart_qc"},
        )

        outcome = detail["trace"]["unit_outcomes"][0]
        self.assertEqual(outcome["status"], "issue")
        self.assertEqual(outcome["original_status"], "insufficient")
        self.assertEqual(outcome["conversion_policy"], CHART_QC_0519_PUBLIC_POLICY)
        self.assertEqual(detail["trace"]["outcome_summary"]["issue"], 1)
        self.assertEqual(detail["trace"]["outcome_summary"]["insufficient"], 0)


if __name__ == "__main__":
    unittest.main()
