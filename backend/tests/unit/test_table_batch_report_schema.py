from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch


class TableBatchReportSchemaTests(unittest.TestCase):
    def _state(self) -> dict:
        return {
            "run_id": "run-table-report",
            "product_id": "clinical_table_batch_review",
            "runtime_adapter": "clinical_table_batch",
            "preloaded_skill_config": {"report_title": "PPI 表格规则筛查 Pilot 报告"},
            "files": [{"file_id": "file-1", "original_name": "ppi.xlsx", "size_bytes": 2048}],
            "expanded_table_sheet": {
                "schema_version": "table_sheet_v1",
                "source_file_id": "file-1",
                "source_file_name": "ppi.xlsx",
                "sheets": [{"name": "Sheet1"}],
                "rows": [{"row_idx": 2}, {"row_idx": 3}],
                "parse_layer_pass_rate": {"column_mapping_hit": 95, "dose_split_accuracy": 88},
            },
            "table_patient_facts": [
                {
                    "patient_id": "patient-1",
                    "patient_meta": {"name": "张三", "department": "消化内科"},
                    "source_rows": [2, 3],
                    "prescriptions": [
                        {
                            "prescription_id": "rx-1",
                            "source_row_idx": 2,
                            "raw_columns": {"raw_name": "奥美拉唑"},
                            "normalized": {
                                "drug_class_normalized": "PPI",
                                "dose_value": 20,
                                "dose_unit": "mg",
                                "frequency_normalized": "qd",
                                "route_normalized": "oral",
                                "duration_days": 7,
                                "indication_tags": ["GERD"],
                            },
                        }
                    ],
                    "insufficient_facts": ["medications.frequency"],
                }
            ],
            "findings": [
                {
                    "finding_id": "f-1",
                    "patient_id": "patient-1",
                    "rule_group": "ddi_pair_hit",
                    "rule_id": "ppi_ddi_watchlist_v1",
                    "trigger_description": "rule_id=ppi_ddi_watchlist_v1 触发",
                    "involved_prescription_ids": ["rx-1"],
                    "involved_source_rows": [2],
                    "evidence": [
                        {
                            "evidence_id": "cell-1",
                            "source_kind": "table_cell",
                            "source_id": "file-1:U2hlZXQx:C2",
                            "provenance": {
                                "row_idx": 2,
                                "sheet_name": "Sheet1",
                                "col_letter": "C",
                                "col_name": "药品名称",
                                "raw_value": "奥美拉唑",
                            },
                        },
                        {
                            "evidence_id": "kb-1",
                            "source_kind": "kb_chunk",
                            "doc_title": "PPI rules",
                            "source_chunk_id": "chunk-1",
                            "rule_ref": "ppi_ddi_watchlist_v1",
                        },
                    ],
                }
            ],
            "flags": {},
            "errors": [],
        }

    def test_generate_table_batch_report_emits_v2_patient_schema(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report

        result = generate_table_batch_report(self._state())
        report = result["table_batch_report"]

        self.assertEqual(report["schema_version"], "v2")
        self.assertEqual(report["pilot_status"], "pilot_unsigned_by_clinician")
        self.assertEqual(report["report_title"], "PPI 表格规则筛查 Pilot 报告")
        self.assertEqual(report["summary"]["total_patients"], 1)
        self.assertEqual(report["summary"]["total_prescriptions"], 1)
        self.assertEqual(report["summary"]["rules_triggered"]["ddi_pair_hit"], 1)
        self.assertIn("indication_missing", report["summary"]["rules_triggered"])
        self.assertIn("drug_selection_review", report["summary"]["rules_triggered"])
        self.assertEqual(report["summary"]["rules_triggered"]["indication_extracted"], 1)
        self.assertTrue(report["human_facing_views"]["full_machine_readable_preserved"])
        self.assertEqual(len(report["human_facing_views"]["issue_only_table"]), 1)
        self.assertEqual(report["human_facing_views"]["business_summary"]["reviewed_prescription_count"], 1)
        self.assertEqual(report["human_facing_views"]["business_summary"]["rule_hit_prescription_count"], 1)
        self.assertEqual(report["human_facing_views"]["business_summary"]["rule_hit_patient_count"], 1)
        screening = report["human_facing_views"]["prescription_screening_table"][0]
        self.assertEqual(screening["screening_status"], "规则命中，需药师复核；部分规则未判断（信息不足）")
        self.assertEqual(screening["insufficient_facts"], ["medications.frequency"])
        self.assertIn("相互作用 DDI", report["human_facing_views"]["prescription_screening_table"][0]["issue_summary"])
        self.assertIn("药品组合", report["human_facing_views"]["prescription_screening_table"][0]["issue_summary"])
        self.assertTrue(report["human_facing_views"]["prescription_screening_table"][0]["issue_details"])
        self.assertEqual(report["human_facing_views"]["rule_hit_detail_table"][0]["serial_no"], "patient-1")
        self.assertEqual(report["human_facing_views"]["reason_analysis"][-1]["dimension"], "相互作用 DDI")
        self.assertTrue(report["human_facing_views"]["management_actions"])
        self.assertEqual(report["patients"][0]["patient_meta"]["name_masked"], "张***")
        self.assertNotIn("张三", json.dumps(report, ensure_ascii=False))
        ddi_hit = report["patients"][0]["rule_hits"]["ddi_pair_hit"][0]
        self.assertEqual(ddi_hit["llm_explanation"], None)
        self.assertEqual(ddi_hit["clinical_action"], None)
        self.assertEqual(ddi_hit["recommendation"], None)
        self.assertTrue(ddi_hit["needs_pharmacist_review"])
        no_hits = self._state()
        no_hits["findings"] = []
        no_hit_report = generate_table_batch_report(no_hits)["table_batch_report"]
        self.assertEqual(no_hit_report["human_facing_views"]["prescription_screening_table"][0]["screening_status"], "未判断（信息不足）")

    def test_generate_table_batch_report_emits_five_dimension_counters_and_issue_only_view(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report

        state = self._state()
        base = state["findings"][0]
        for group, rule_id, dimension in (
            ("indication_missing", "ppi_indication_required_v1", "indication"),
            ("drug_selection_review", "ppi_selection_special_population_v1", "drug_selection"),
            ("duplicate_medication", "ppi_duplicate_ppi_or_pcab_v1", "duplicate_medication"),
            ("dose_out_of_range", "ppi_dose_route_frequency_required_v1", "dose_route_frequency"),
        ):
            finding = dict(base)
            finding.update({
                "finding_id": f"finding-{group}",
                "rule_group": group,
                "rule_id": rule_id,
                "dimension": dimension,
            })
            state["findings"].append(finding)

        report = generate_table_batch_report(state)["table_batch_report"]

        self.assertEqual(report["summary"]["rules_triggered"], {
            "indication_missing": 1,
            "drug_selection_review": 1,
            "duplicate_medication": 1,
            "dose_out_of_range": 1,
            "ddi_pair_hit": 1,
            "indication_extracted": 1,
            "drug_class_categorized": 1,
        })
        patient = report["patients"][0]
        for group in ("indication_missing", "drug_selection_review", "duplicate_medication", "dose_out_of_range", "ddi_pair_hit"):
            self.assertEqual(len(patient["rule_hits"][group]), 1)
        issue_only = report["human_facing_views"]["issue_only_table"]
        self.assertEqual(len(issue_only), 1)
        self.assertEqual(issue_only[0]["rule_hit_count"], 5)
        self.assertEqual(issue_only[0]["rule_groups"]["indication_missing"], 1)
        self.assertEqual(len(report["patients"]), 1)

    def test_business_views_count_hit_prescriptions_and_external_patient_id(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report

        state = self._state()
        state["table_patient_facts"][0]["patient_meta"]["patient_external_id"] = "MRN-001"
        state["table_patient_facts"][0]["prescriptions"] = [
            {
                "prescription_id": "rx-1",
                "prescription_serial_no": "53416",
                "source_row_idx": 2,
                "raw_columns": {"raw_name": "奥美拉唑", "diagnoses": "胃食管反流"},
                "normalized": {"drug_class_normalized": "PPI"},
                "triggered_rule_finding_ids": ["f-1"],
            },
            {
                "prescription_id": "rx-2",
                "prescription_serial_no": "53417",
                "source_row_idx": 3,
                "raw_columns": {"raw_name": "华法林", "diagnoses": "房颤"},
                "normalized": {"drug_class_normalized": "interaction_watchlist"},
                "triggered_rule_finding_ids": ["f-1"],
            },
            {
                "prescription_id": "rx-3",
                "prescription_serial_no": "53418",
                "source_row_idx": 4,
                "raw_columns": {"raw_name": "维生素C", "diagnoses": "胃食管反流"},
                "normalized": {},
                "triggered_rule_finding_ids": [],
            },
        ]
        state["table_patient_facts"].append({
            "patient_id": "patient-2",
            "patient_meta": {"department": "消化内科"},
            "source_rows": [5],
            "prescriptions": [
                {
                    "prescription_id": "rx-ok",
                    "prescription_serial_no": "53419",
                    "source_row_idx": 5,
                    "raw_columns": {"raw_name": "兰索拉唑", "diagnoses": "胃食管反流"},
                    "normalized": {"drug_class_normalized": "PPI"},
                    "triggered_rule_finding_ids": [],
                }
            ],
        })

        report = generate_table_batch_report(state)["table_batch_report"]
        views = report["human_facing_views"]

        self.assertEqual(views["business_summary"]["reviewed_patient_count"], 2)
        self.assertEqual(views["business_summary"]["reviewed_prescription_count"], 4)
        self.assertEqual(views["business_summary"]["rule_hit_patient_count"], 1)
        self.assertEqual(views["business_summary"]["rule_hit_prescription_count"], 2)
        self.assertEqual(views["business_summary"]["rule_hit_rate_percent"], 50.0)
        self.assertEqual(views["prescription_screening_table"][0]["patient_id"], "MRN-001")
        self.assertEqual(views["prescription_screening_table"][0]["prescription_no"], "53416、53417、53418")
        self.assertIn("药品组合", views["prescription_screening_table"][0]["issue_summary"])
        self.assertTrue(views["rule_hit_detail_table"][0]["issue_details"])
        self.assertEqual(views["prescription_screening_table"][1]["patient_id"], "-")
        self.assertEqual(views["prescription_screening_table"][1]["screening_status"], "未命中规则")
        self.assertEqual(len(views["rule_hit_detail_table"]), 1)

    def test_capacity_limit_blocks_before_partial_report(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report

        state = self._state()
        state["expanded_table_sheet"]["rows"] = [{"row_idx": idx} for idx in range(1, 5002)]

        result = generate_table_batch_report(state)

        self.assertTrue(result["flags"]["blocked"])
        self.assertEqual(result["errors"][0]["error_type"], "table_batch_row_limit_exceeded")
        self.assertNotIn("table_batch_report", result)

    def test_evidence_limit_blocks_before_partial_report(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report

        state = self._state()
        state["findings"][0]["evidence"] = [
            {
                "evidence_id": f"cell-{idx}",
                "source_kind": "table_cell",
                    "source_id": f"file-1:U2hlZXQx:C{idx}",
                "provenance": {"row_idx": idx, "sheet_name": "Sheet1", "col_letter": "C"},
            }
            for idx in range(1, 52)
        ]

        result = generate_table_batch_report(state)

        self.assertTrue(result["flags"]["blocked"])
        self.assertEqual(result["errors"][0]["error_type"], "table_batch_evidence_limit_exceeded")
        self.assertNotIn("table_batch_report", result)

    def test_finalize_persists_table_batch_report_top_level(self) -> None:
        from app.graph.nodes.finalize_run import finalize_run
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report

        state = generate_table_batch_report(self._state())
        executed: list[tuple[str, tuple]] = []

        def _record_execute(_conn, query: str, params: tuple) -> None:
            executed.append((" ".join(query.split()), params))

        with patch("app.graph.nodes.finalize_run.execute", side_effect=_record_execute):
            finalize_run(state, object(), datetime.now(timezone.utc))

        params = executed[0][1]
        analysis_result = json.loads(params[7])
        self.assertEqual(params[6], "table_batch_report_v2")
        self.assertEqual(analysis_result["table_batch_report"]["schema_version"], "v2")
        self.assertNotIn("table_batch_report", analysis_result["report"])

    def test_finalize_blocks_oversized_analysis_result(self) -> None:
        from app.graph.nodes.finalize_run import finalize_run

        oversized_report = {
            "schema_version": "v2",
            "product_id": "clinical_table_batch_review",
            "runtime_adapter": "clinical_table_batch",
            "pilot_status": "pilot_unsigned_by_clinician",
            "report_title": "PPI 表格规则筛查 Pilot 报告",
            "generated_at": "2026-05-09T00:00:00+00:00",
            "run_id": "run-big",
            "source_file_id": "file-1",
            "summary": {},
            "patients": [{"patient_id": "patient-1", "padding": "x" * (5 * 1024 * 1024)}],
        }
        state = {
            "run_id": "run-big",
            "flags": {},
            "errors": [],
            "warnings": [],
            "table_batch_report": oversized_report,
            "report": {
                "final_outcome": "insufficient_info",
                "overall_summary": "ok",
                "table_batch_report": oversized_report,
            },
        }
        executed: list[tuple[str, tuple]] = []

        def _record_execute(_conn, query: str, params: tuple) -> None:
            executed.append((" ".join(query.split()), params))

        with patch("app.graph.nodes.finalize_run.execute", side_effect=_record_execute):
            finalize_run(state, object(), datetime.now(timezone.utc))

        params = executed[0][1]
        analysis_result = json.loads(params[7])
        errors = json.loads(params[4])
        self.assertEqual(params[0], "blocked")
        self.assertEqual(params[1], "blocked")
        self.assertEqual(params[6], "case_platform_v1")
        self.assertNotIn("table_batch_report", analysis_result)
        self.assertNotIn("table_batch_report", analysis_result["report"])
        self.assertEqual(analysis_result["report"]["final_outcome"], "blocked")
        self.assertEqual(errors[0]["error_type"], "table_batch_analysis_result_size_limit_exceeded")

    def test_export_service_renders_markdown_and_pdf(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
        from app.services.report_export_service import (
            render_table_batch_report_markdown,
            render_table_batch_report_pdf,
        )

        report = generate_table_batch_report(self._state())["table_batch_report"]
        markdown = render_table_batch_report_markdown(report)
        pdf = render_table_batch_report_pdf(report)

        self.assertIn("PPI 表格规则筛查 Pilot 报告", markdown)
        self.assertIn("### 一、点评结果概况", markdown)
        self.assertIn("### 二、处方筛查明细表", markdown)
        self.assertIn("| 序号 | 处方号 | 患者ID | 科室 | 诊断 | PPI药品名称及用法用量 | 筛查状态 | 具体复核点 |", markdown)
        self.assertIn("### 五、药师复核与管理动作", markdown)
        self.assertIn("需药师复核", markdown)
        self.assertIn("药品组合", markdown)
        self.assertNotIn("张三", markdown)
        self.assertTrue(pdf.startswith(b"%PDF"))

    def test_export_service_prefers_human_facing_issue_details(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
        from app.services.report_export_service import render_table_batch_report_markdown

        report = generate_table_batch_report(self._state())["table_batch_report"]
        row = report["human_facing_views"]["prescription_screening_table"][0]
        hit_row = report["human_facing_views"]["rule_hit_detail_table"][0]
        row["issue_summary"] = "相互作用 DDI: ppi_ddi_watchlist_v1"
        hit_row["issue_summary"] = "相互作用 DDI: ppi_ddi_watchlist_v1"
        row["issue_details"] = ["具体复核点：奥美拉唑与华法林同处方，需结合 INR 和出血风险复核"]
        hit_row["issue_details"] = ["具体复核点：奥美拉唑与华法林同处方，需结合 INR 和出血风险复核"]

        markdown = render_table_batch_report_markdown(report)

        self.assertIn("具体复核点", markdown)
        self.assertIn("需结合 INR 和出血风险复核", markdown)

    def test_doctor_markdown_uses_table_batch_renderer(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
        from app.services.report_service import export_report

        report = generate_table_batch_report(self._state())["table_batch_report"]
        detail = {
            "run_id": "run-table-report",
            "is_shared_safe": False,
            "analysis_result": {"table_batch_report": report},
        }

        with patch("app.services.report_service.get_review_detail", return_value=detail), patch(
            "app.services.report_service.export_doctor_markdown",
            side_effect=AssertionError("legacy doctor markdown should not be used"),
        ):
            text, content_type = export_report(object(), "run-table-report", "doctor_markdown")

        self.assertEqual(content_type, "text/markdown; charset=utf-8")
        self.assertIn("PPI 表格规则筛查 Pilot 报告", text)
        self.assertIn("### 三、规则命中处方明细表", text)
        self.assertIn("规则命中率", text)
        self.assertIn("需药师复核", text)
        self.assertNotIn("张三", text)

    def test_export_report_uses_refreshed_table_batch_detail_view(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
        from app.services.report_service import export_report

        report = generate_table_batch_report(self._state())["table_batch_report"]
        report["human_facing_views"] = {
            "prescription_screening_table": [{"issue_summary": "旧摘要"}],
            "rule_hit_detail_table": [{"issue_summary": "旧摘要"}],
        }
        detail = {
            "run_id": "run-table-report",
            "is_shared_safe": False,
            "analysis_result": {},
            "table_batch_report": report,
        }

        with patch("app.services.report_service.get_review_detail", return_value=detail):
            text, content_type = export_report(object(), "run-table-report", "doctor_markdown")

        self.assertEqual(content_type, "text/markdown; charset=utf-8")
        self.assertIn("具体复核点", text)
        self.assertIn("药品组合", text)
        self.assertNotIn("旧摘要", text)

    def test_doctor_markdown_hides_internal_seed_ppi_chunk_id(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
        from app.services.report_export_service import render_table_batch_report_markdown

        state = self._state()
        state["findings"][0]["evidence"][1]["source_chunk_id"] = "seed-ppi-prescription-review-reference-kb::chunk-1"
        report = generate_table_batch_report(state)["table_batch_report"]
        markdown = render_table_batch_report_markdown(report)

        self.assertNotIn("seed-ppi-prescription-review-reference-kb", markdown)
        self.assertIn("系统内置 PPI 规则依据", markdown)

    def test_shared_safe_doctor_markdown_hides_table_batch_details(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
        from app.services.report_service import export_report

        report = generate_table_batch_report(self._state())["table_batch_report"]
        detail = {
            "run_id": "run-table-report",
            "is_shared_safe": True,
            "analysis_result": {"table_batch_report": report},
        }

        with patch("app.services.report_service.get_review_detail", return_value=detail), patch(
            "app.services.report_service.export_doctor_markdown",
            side_effect=AssertionError("legacy doctor markdown should not be used"),
        ):
            text, content_type = export_report(object(), "run-table-report", "doctor_markdown")

        self.assertEqual(content_type, "text/markdown; charset=utf-8")
        self.assertIn("PPI 表格规则筛查 Pilot 报告", text)
        self.assertIn("共享视图", text)
        self.assertIn("Pilot status: pilot_unsigned_by_clinician", text)
        self.assertNotIn("处方筛查明细表", text)
        self.assertNotIn("patient-1", text)
        self.assertNotIn("奥美拉唑", text)
        self.assertNotIn("Sheet1", text)
        self.assertNotIn("PPI rules", text)
        self.assertNotIn("Run ID:", text)
        self.assertNotIn("Source file:", text)

    def test_export_report_loads_table_batch_report_from_run_analysis_result(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
        from app.services.report_service import export_report

        report = generate_table_batch_report(self._state())["table_batch_report"]
        detail = {
            "run_id": "run-table-report",
            "is_shared_safe": False,
        }

        with patch("app.services.report_service.get_review_detail", return_value=detail), patch(
            "app.services.report_service.fetch_one",
            return_value={"analysis_result_json": json.dumps({"table_batch_report": report}, ensure_ascii=False)},
        ), patch(
            "app.services.report_service.export_doctor_markdown",
            side_effect=AssertionError("legacy doctor markdown should not be used"),
        ):
            text, content_type = export_report(object(), "run-table-report", "doctor_markdown")

        self.assertEqual(content_type, "text/markdown; charset=utf-8")
        self.assertIn("Run ID: run-table-report", text)
        self.assertIn("Source file: file-1", text)
        self.assertIn("需药师复核", text)


if __name__ == "__main__":
    unittest.main()
