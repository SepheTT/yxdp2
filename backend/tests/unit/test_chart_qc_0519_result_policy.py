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
        self.assertIn("不符合", finding["conclusion_text"])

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
