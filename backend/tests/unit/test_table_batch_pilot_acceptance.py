from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook


def _write_desensitized_pilot_workbook(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "PPI明细"
    ws.append(["住院号", "患者姓名", "年龄", "药品名称", "剂量", "频次", "给药途径", "疗程", "诊断"])
    ws.append(["p-merge-1", "张三", "68", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "7天", "胃食管反流"])
    ws.append([None, None, None, "艾司奥美拉唑片", "20mg", "qd", "口服", "7天", "胃食管反流"])
    ws.append([None, None, None, "氯吡格雷片", "75mg", "qd", "口服", "30天", "冠心病"])
    ws.merge_cells("A2:A4")
    ws.merge_cells("B2:B4")
    ws.merge_cells("C2:C4")

    ws2 = wb.create_sheet("第二页")
    ws2.append(["导出时间", "2026-05-10"])
    ws2.append(["住院号", "患者姓名", "年龄", "药品名称", "剂量", "频次", "给药途径", "疗程", "诊断"])
    ws2.append(["p-sheet-2", "李四", "62", "泮托拉唑钠肠溶片", "40mg", "qd", "口服", "5天", "消化性溃疡"])
    ws2.append(["p-sheet-2", "李四", "62", "华法林片", "2.5mg", "qd", "口服", "30天", "房颤"])
    wb.save(path)


class TableBatchPilotAcceptanceTests(unittest.TestCase):
    def test_desensitized_workbook_reaches_v2_report_with_dual_evidence(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file
        from app.tools.bind_evidence import bind_evidence

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi-pilot.xlsx"
            _write_desensitized_pilot_workbook(path)
            sheet = parse_table_file(path, file_id="file-pilot", file_name="ppi-pilot.xlsx", parser_preset={})

        patients, metrics = build_table_patient_facts(sheet)
        sheet["parse_layer_pass_rate"].update(metrics)
        findings, summary = run_ppi_rule_engine({"table_patient_facts": patients})

        self.assertEqual(sheet["sheet_count"], 2)
        self.assertGreaterEqual(len(sheet["rows"]), 5)
        self.assertEqual(sheet["parser_diagnostics"]["required_column_hit_count"], 2)
        self.assertEqual(sheet["parser_diagnostics"]["required_column_count"], 2)
        self.assertEqual({patient["patient_id"] for patient in patients}, {"p-merge-1", "p-sheet-2"})
        self.assertTrue(
            any(
                item.get("evidence_subtype") == "fallback" and item.get("merged_from_coord") == "A2"
                for item in sheet["cell_provenance"]
            )
        )
        self.assertTrue(
            any(
                item.get("evidence_subtype") == "primary" and not item.get("merged_from_coord")
                for item in sheet["cell_provenance"]
            )
        )
        self.assertEqual(summary["patient_count"], 2)
        self.assertGreaterEqual(summary["finding_count"], 3)

        for finding in findings:
            finding["evidence"] = bind_evidence(
                finding,
                finding["_evidence_candidates"]
                + [
                    {
                        "_evidence_source": "kb",
                        "source_scope": "kb",
                        "source_kind": "kb",
                        "source_id": f"kb-doc::{finding['rule_id']}",
                        "source_chunk_id": f"chunk::{finding['rule_id']}",
                        "chunk_id": f"chunk::{finding['rule_id']}",
                        "doc_title": "PPI Pilot 规则来源",
                        "text": f"{finding['rule_id']} deterministic screening reference.",
                        "retrieval_score": 1.0,
                    }
                ],
            )

        state = {
            "run_id": "run-pilot-acceptance",
            "product_id": "clinical_table_batch_review",
            "runtime_adapter": "clinical_table_batch",
            "preloaded_skill_config": {"report_title": "PPI 表格规则筛查 Pilot 报告"},
            "files": [{"file_id": "file-pilot", "original_name": "ppi-pilot.xlsx", "size_bytes": 4096}],
            "expanded_table_sheet": sheet,
            "table_patient_facts": patients,
            "findings": findings,
            "flags": {},
            "errors": [],
        }
        report = generate_table_batch_report(state)["table_batch_report"]

        self.assertEqual(report["schema_version"], "v2")
        self.assertEqual(report["pilot_status"], "pilot_unsigned_by_clinician")
        self.assertEqual(report["watermark"], "Pilot 阶段，未完成临床签核")
        self.assertEqual(report["summary"]["total_patients"], 2)
        self.assertEqual(report["summary"]["total_prescriptions"], 5)
        self.assertEqual(report["summary"]["rules_triggered"]["duplicate_medication"], 1)
        self.assertGreaterEqual(report["summary"]["rules_triggered"]["ddi_pair_hit"], 2)
        for patient in report["patients"]:
            for hits in patient["rule_hits"].values():
                for hit in hits:
                    self.assertTrue(hit["evidence"]["table_cell_evidences"])
                    self.assertTrue(hit["evidence"]["kb_chunk_evidences"])
                    self.assertTrue(hit["needs_pharmacist_review"])
                    if hit["rule_group"] == "ddi_pair_hit":
                        self.assertIsInstance(hit["clinical_action"], dict)
                        self.assertTrue(hit["clinical_action"].get("mechanism"))
                        self.assertTrue(hit["clinical_action"].get("management"))
                    else:
                        self.assertIsNone(hit["clinical_action"])
                        self.assertIsInstance(hit["recommendation"], dict)
                        self.assertTrue(hit["recommendation"].get("text"))


if __name__ == "__main__":
    unittest.main()
