from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from openpyxl import Workbook


PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "method_packages" / "ppi_table_batch_v1"


def _write_sample_ppi_workbook(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "PPI明细"
    ws.append(["住院号", "患者姓名", "药品名称", "剂量", "频次", "给药途径", "诊断"])
    ws.append(["p-1", "张三", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"])
    ws.append(["p-1", "张三", "艾司奥美拉唑片", "20mg", "qd", "口服", "胃食管反流"])
    ws.append(["p-1", "张三", "氯吡格雷片", "75mg", "qd", "口服", "冠心病"])
    wb.save(path)


def _write_five_dimension_ppi_workbook(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "PPI明细"
    ws.append(["住院号", "患者姓名", "年龄", "药品名称", "剂量", "频次", "给药途径", "诊断"])
    ws.append(["p-indication", "张三", "45岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "头痛"])
    ws.append(["p-selection", "李四", "45岁", "雷贝拉唑钠肠溶片", "20mg", "qd", "口服", "胃食管反流；肝功能不全"])
    ws.append(["p-dose", "王五", "45岁", "泮托拉唑钠肠溶片", "100mg", "qd", "口服", "胃食管反流"])
    ws.append(["p-duplicate", "赵六", "45岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"])
    ws.append(["p-duplicate", "赵六", "45岁", "艾司奥美拉唑片", "20mg", "qd", "口服", "胃食管反流"])
    ws.append(["p-ddi", "钱七", "45岁", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"])
    ws.append(["p-ddi", "钱七", "45岁", "华法林片", "2.5mg", "qd", "口服", "房颤"])
    ws.append(["p-ok", "孙八", "45岁", "兰索拉唑肠溶片", "20mg", "qd", "口服", "胃食管反流"])
    wb.save(path)


class PrescriptionReviewEngineV0Tests(unittest.TestCase):
    def test_parse_table_file_emits_rows_with_table_cell_provenance(self) -> None:
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            _write_sample_ppi_workbook(path)
            sheet = parse_table_file(path, file_id="file-1", file_name="ppi.xlsx", parser_preset={})

        self.assertEqual(sheet["schema_version"], "table_sheet_v1")
        self.assertEqual(sheet["parser_version"], "ppi_table_parser_v1")
        self.assertEqual(len(sheet["rows"]), 3)
        first = sheet["rows"][0]
        self.assertEqual(first["mapped_values"]["patient_id"], "p-1")
        drug_cell = first["cell_evidence"]["medications.raw_name"]
        self.assertEqual(drug_cell["source_kind"], "table_cell")
        self.assertEqual(drug_cell["source_scope"], "case")
        self.assertEqual(drug_cell["source_id"], "file-1:UFBJ5piO57uG:C2")
        self.assertEqual(drug_cell["provenance"]["row_idx"], 2)
        self.assertEqual(drug_cell["provenance"]["sheet_name"], "PPI明细")
        self.assertEqual(drug_cell["provenance"]["col_letter"], "C")
        self.assertEqual(drug_cell["provenance"]["evidence_subtype"], "primary")

    def test_parse_table_file_honors_parser_preset_sheet_name(self) -> None:
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "说明"
            ws.append(["导出时间", "2026-05-10"])
            ppi = wb.create_sheet("PPI明细")
            ppi.append(["住院号", "药品名称", "剂量", "频次", "诊断"])
            ppi.append(["p-1", "奥美拉唑肠溶胶囊", "20mg", "qd", "胃食管反流"])
            wb.save(path)
            sheet = parse_table_file(
                path,
                file_id="file-1",
                file_name="ppi.xlsx",
                parser_preset={"sheet_name": "PPI明细"},
            )

        self.assertEqual(sheet["sheet_count"], 1)
        self.assertEqual(sheet["sheets"][0]["name"], "PPI明细")
        self.assertEqual(len(sheet["rows"]), 1)

    def test_parse_table_file_falls_back_when_configured_sheet_name_is_missing(self) -> None:
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "Sheet1"
            ws.append(["处方点评工作表", "", "", "", ""])
            ws.append(["序号", "患者ID", "诊断", "通用名称", "剂量"])
            ws.append(["1", "MRN-001", "胃食管反流", "奥美拉唑肠溶胶囊", "20mg"])
            wb.save(path)
            sheet = parse_table_file(
                path,
                file_id="file-1",
                file_name="ppi.xlsx",
                parser_preset={
                    "sheet_name": "处方点评工作表",
                    "sheet_strategy": "first_non_empty",
                    "column_mapping": {
                        "patient_id": ["序号"],
                        "patient_external_id": ["患者ID"],
                        "diagnoses": ["诊断"],
                        "medications.raw_name": ["通用名称"],
                        "medications.dose": ["剂量"],
                    },
                },
            )

        self.assertEqual(sheet["sheet_count"], 1)
        self.assertEqual(sheet["sheets"][0]["name"], "Sheet1")
        self.assertEqual(len(sheet["rows"]), 1)
        self.assertEqual(sheet["rows"][0]["mapped_values"]["patient_id"], "1")
        self.assertEqual(sheet["rows"][0]["mapped_values"]["patient_external_id"], "MRN-001")
        self.assertEqual(sheet["parser_warnings"][0]["code"], "sheet_name_fallback")
        self.assertEqual(sheet["parser_warnings"][0]["configured_sheet_name"], "处方点评工作表")
        self.assertEqual(sheet["parser_warnings"][0]["selected_sheet_name"], "Sheet1")

    def test_parse_table_file_ignores_sheet_name_for_csv(self) -> None:
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.csv"
            path.write_text(
                "住院号,药品名称,剂量,频次,诊断\n"
                "p-1,奥美拉唑肠溶胶囊,20mg,qd,胃食管反流\n",
                encoding="utf-8",
            )
            sheet = parse_table_file(
                path,
                file_id="file-csv",
                file_name="ppi.csv",
                parser_preset={"sheet_name": "PPI明细"},
            )

        self.assertEqual(sheet["sheet_count"], 1)
        self.assertEqual(sheet["sheets"][0]["name"], "Sheet1")
        self.assertEqual(len(sheet["rows"]), 1)
        self.assertEqual(sheet["rows"][0]["mapped_values"]["patient_id"], "p-1")

    def test_table_patient_facts_normalize_prescriptions(self) -> None:
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            _write_sample_ppi_workbook(path)
            sheet = parse_table_file(path, file_id="file-1", file_name="ppi.xlsx", parser_preset={})

        patients, metrics = build_table_patient_facts(sheet)

        self.assertEqual(len(patients), 1)
        patient = patients[0]
        self.assertEqual(patient["patient_id"], "p-1")
        self.assertEqual(len(patient["prescriptions"]), 3)
        self.assertIn("GERD", patient["indication_tags"])
        first = patient["prescriptions"][0]
        self.assertEqual(first["normalized"]["drug_class_normalized"], "PPI")
        self.assertEqual(first["normalized"]["dose_value"], 20)
        self.assertEqual(first["normalized"]["frequency_normalized"], "qd")
        self.assertEqual(first["normalized"]["route_normalized"], "oral")
        second = patient["prescriptions"][1]
        self.assertEqual(second["normalized"]["drug_name_normalized"], "艾司奥美拉唑")
        self.assertGreater(metrics["drug_class_normalization"], 0)

    def test_table_patient_facts_preserve_patient_external_id_metadata(self) -> None:
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "1",
                        "patient_external_id": "HOSP-001",
                        "patient_name": "张三",
                        "department": "消化内科",
                        "medications.raw_name": "奥美拉唑肠溶胶囊",
                        "diagnoses": "胃食管反流",
                    },
                    "cell_evidence": {},
                }
            ]
        }

        patients, _ = build_table_patient_facts(sheet)

        self.assertEqual(patients[0]["patient_id"], "1")
        self.assertEqual(patients[0]["patient_meta"]["patient_external_id"], "HOSP-001")

    def test_table_patient_facts_recognize_high_value_ppi_indication_synonyms(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        diagnoses_by_patient = {
            "p-esophagitis": ("食管炎", "GERD"),
            "p-erosive": ("糜烂性食管炎", "GERD"),
            "p-gerd": ("胃食管反流病", "GERD"),
            "p-ulcer": ("十二指肠球部溃疡", "peptic_ulcer"),
            "p-hp": ("幽门螺杆菌感染", "hp_eradication"),
            "p-bleed": ("柏油样便", "upper_gi_bleeding"),
            "p-zollinger": ("卓-艾综合征", "pathologic_hypersecretion"),
        }
        sheet = {
            "rows": [
                {
                    "row_idx": index,
                    "mapped_values": {
                        "patient_id": patient_id,
                        "medications.raw_name": "雷贝拉唑钠肠溶片",
                        "medications.dose": "10mg",
                        "medications.frequency": "qd",
                        "medications.route": "口服",
                        "diagnoses": diagnosis,
                    },
                    "cell_evidence": {},
                }
                for index, (patient_id, (diagnosis, _tag)) in enumerate(diagnoses_by_patient.items(), start=2)
            ]
        }

        patients, _ = build_table_patient_facts(sheet)
        tags_by_patient = {patient["patient_id"]: patient["indication_tags"] for patient in patients}
        for patient_id, (_diagnosis, tag) in diagnoses_by_patient.items():
            self.assertIn(tag, tags_by_patient[patient_id])

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": rule_pack["rules"],
                },
            },
        })

        self.assertFalse([
            finding for finding in findings
            if finding.get("rule_group") == "indication_missing"
        ])

    def test_table_patient_facts_use_package_dictionary_overrides(self) -> None:
        from app.skills_runtime.prescription_review_engine.facts import (
            build_table_patient_facts,
            load_builtin_clinical_dictionaries,
        )
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())
        dictionaries["drug_classes"]["classes"]["PPI"]["canonical_aliases"]["trialprazole"] = "试验拉唑"
        dictionaries["indication_concepts"]["concepts"]["trial_indication"] = {"keywords": ["试验适应证"]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "PPI明细"
            ws.append(["住院号", "患者姓名", "药品名称", "剂量", "频次", "给药途径", "诊断"])
            ws.append(["p-9", "李四", "trialprazole片", "10mg", "qd", "口服", "试验适应证"])
            wb.save(path)
            sheet = parse_table_file(path, file_id="file-override", file_name="ppi.xlsx", parser_preset={})

        patients, _ = build_table_patient_facts(sheet, clinical_dictionaries=dictionaries)

        prescription = patients[0]["prescriptions"][0]
        self.assertEqual(prescription["normalized"]["drug_class_normalized"], "PPI")
        self.assertEqual(prescription["normalized"]["drug_name_normalized"], "试验拉唑")
        self.assertIn("trial_indication", patients[0]["indication_tags"])

    def test_extract_table_facts_reads_package_dictionaries_from_state(self) -> None:
        from app.graph.nodes.extract_table_facts import extract_table_facts
        from app.skills_runtime.prescription_review_engine.facts import load_builtin_clinical_dictionaries
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        dictionaries = copy.deepcopy(load_builtin_clinical_dictionaries())
        dictionaries["drug_classes"]["classes"]["PPI"]["canonical_aliases"]["packageprazole"] = "包内拉唑"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "PPI明细"
            ws.append(["住院号", "患者姓名", "药品名称", "剂量", "频次", "给药途径", "诊断"])
            ws.append(["p-10", "王五", "packageprazole片", "10mg", "qd", "口服", "胃食管反流"])
            wb.save(path)
            sheet = parse_table_file(path, file_id="file-state", file_name="ppi.xlsx", parser_preset={})

        state = {
            "expanded_table_sheet": sheet,
            "skill_authoring_bundle": {
                "ppi_medication_review": {
                    "clinical_dictionaries": dictionaries,
                },
            },
            "flags": {},
            "errors": [],
        }
        result = extract_table_facts(state)

        self.assertFalse(result["flags"].get("blocked"))
        prescription = result["table_patient_facts"][0]["prescriptions"][0]
        self.assertEqual(prescription["normalized"]["drug_class_normalized"], "PPI")
        self.assertEqual(prescription["normalized"]["drug_name_normalized"], "包内拉唑")

    def test_ppi_rule_engine_emits_duplicate_and_ddi_with_table_cell_candidates(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            _write_sample_ppi_workbook(path)
            sheet = parse_table_file(path, file_id="file-1", file_name="ppi.xlsx", parser_preset={})
        patients, _ = build_table_patient_facts(sheet)

        findings, summary = run_ppi_rule_engine({"table_patient_facts": patients})

        self.assertEqual(summary["schema_version"], "per_patient_summary_v1")
        self.assertEqual(summary["finding_count"], 2)
        groups = {finding["rule_group"] for finding in findings}
        self.assertEqual(groups, {"duplicate_medication", "ddi_pair_hit"})
        for finding in findings:
            self.assertEqual(finding["finding_type"], "issue")
            self.assertIsNone(finding["recommendation"])
            self.assertIn(finding["rule_id"], finding["_rule_refs"])
            table_candidates = [
                item for item in finding["_evidence_candidates"]
                if item.get("source_kind") == "table_cell"
            ]
            self.assertTrue(table_candidates)
            self.assertTrue(all(item.get("source_scope") == "case" for item in table_candidates))

    def test_ppi_rule_engine_runs_package_rule_pack_bounded_ops(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            _write_sample_ppi_workbook(path)
            sheet = parse_table_file(path, file_id="file-1", file_name="ppi.xlsx", parser_preset={})
        patients, _ = build_table_patient_facts(sheet)

        findings, summary = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": rule_pack["rules"],
                },
            },
        })

        self.assertEqual(summary["finding_count"], 2)
        rule_ids = {finding["rule_id"] for finding in findings}
        self.assertEqual(rule_ids, {
            "ppi_duplicate_ppi_or_pcab_v1",
            "ppi_omeprazole_clopidogrel_ddi_v1",
        })
        for finding in findings:
            evaluation = finding["trigger_conditions"][0]["evaluation"]
            self.assertIsInstance(evaluation, dict)
            self.assertIn("conditions", evaluation)

    def test_ppi_rule_engine_activates_five_dimensions_with_negative_control(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi-five.xlsx"
            _write_five_dimension_ppi_workbook(path)
            sheet = parse_table_file(path, file_id="file-five", file_name="ppi-five.xlsx", parser_preset={})
        patients, _ = build_table_patient_facts(sheet)

        findings, summary = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": rule_pack["rules"],
                },
            },
        })

        self.assertEqual(summary["finding_count"], 5)
        groups_by_patient: dict[str, set[str]] = {}
        for finding in findings:
            groups_by_patient.setdefault(finding["patient_id"], set()).add(finding["rule_group"])
            self.assertIn(finding["dimension"], {"indication", "drug_selection", "duplicate_medication", "dose_route_frequency", "ddi"})
            self.assertEqual(finding["evidence_status"], "needs_evidence")
            self.assertIsInstance(finding["trigger_conditions"][0]["evaluation"], dict)
            self.assertTrue([
                item for item in finding["_evidence_candidates"]
                if item.get("source_kind") == "table_cell"
            ])

        self.assertEqual(groups_by_patient, {
            "p-indication": {"indication_missing"},
            "p-selection": {"drug_selection_review"},
            "p-dose": {"dose_out_of_range"},
            "p-duplicate": {"duplicate_medication"},
            "p-ddi": {"ddi_pair_hit"},
        })
        self.assertNotIn("p-ok", groups_by_patient)

    def test_ppi_rule_engine_rejects_unsupported_rule_pack_operator(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine

        with self.assertRaisesRegex(ValueError, "unsupported_rule_pack_operator:unsafe_rule:run_python"):
            run_ppi_rule_engine({
                "table_patient_facts": [],
                "skill_dsl_bundle": {
                    "ppi_medication_review": {
                        "rules": [
                            {
                                "rule_id": "unsafe_rule",
                                "runtime_enabled": True,
                                "evaluation": {
                                    "logic": "all",
                                    "conditions": [
                                        {"op": "run_python", "args": {}},
                                    ],
                                },
                            },
                        ],
                    },
                },
            })

    def test_report_consumes_engine_findings_after_evidence_binding(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file
        from app.tools.bind_evidence import bind_evidence

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            _write_sample_ppi_workbook(path)
            sheet = parse_table_file(path, file_id="file-1", file_name="ppi.xlsx", parser_preset={})
        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({"table_patient_facts": patients})

        for finding in findings:
            finding["evidence"] = bind_evidence(
                finding,
                finding["_evidence_candidates"]
                + [
                    {
                        "_evidence_source": "kb",
                        "source_scope": "kb",
                        "source_kind": "kb",
                        "source_id": "kb-doc-1",
                        "source_chunk_id": "chunk-1",
                        "chunk_id": "chunk-1",
                        "doc_title": "PPI rule source",
                        "text": f"{finding['rule_id']} reference text for screening.",
                        "retrieval_score": 0.9,
                    }
                ],
            )

        state = {
            "run_id": "run-ppi",
            "product_id": "clinical_table_batch_review",
            "runtime_adapter": "clinical_table_batch",
            "preloaded_skill_config": {"report_title": "PPI 表格规则筛查 Pilot 报告"},
            "files": [{"file_id": "file-1", "original_name": "ppi.xlsx", "size_bytes": 2048}],
            "expanded_table_sheet": sheet,
            "table_patient_facts": patients,
            "findings": findings,
            "flags": {},
            "errors": [],
        }
        result = generate_table_batch_report(state)
        report = result["table_batch_report"]

        self.assertEqual(report["summary"]["rules_triggered"]["duplicate_medication"], 1)
        self.assertEqual(report["summary"]["rules_triggered"]["ddi_pair_hit"], 1)
        duplicate_hit = report["patients"][0]["rule_hits"]["duplicate_medication"][0]
        self.assertTrue(duplicate_hit["evidence"]["table_cell_evidences"])
        self.assertTrue(duplicate_hit["evidence"]["kb_chunk_evidences"])
        self.assertIsNone(duplicate_hit["clinical_action"])
        self.assertIsNone(duplicate_hit["recommendation"])

    def test_retrieve_evidence_prefers_rule_asset_source_docs_for_rule_refs(self) -> None:
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        state = {
            "run_id": "run-ppi",
            "case_id": "case-1",
            "case_version": 1,
            "user_id": "user-1",
            "skill_ids_used": ["skill-1"],
            "chunks": [],
            "runtime_options": {"strict_mode": False},
            "findings": [
                {
                    "finding_id": "finding-1",
                    "finding_type": "issue",
                    "review_type": "ppi_medication_review",
                    "_rule_refs": ["ppi_duplicate_ppi_or_pcab_v1"],
                    "evidence_queries": ["PPI duplicate rule"],
                }
            ],
        }
        kb_hit = {
            "chunk_id": "chunk-rule",
            "doc_id": "doc-rule",
            "doc_title": "PPI rule source",
            "text": "ppi_duplicate_ppi_or_pcab_v1 reference text for screening.",
            "source_scope": "kb",
            "retrieval_score": 1.0,
        }

        with (
            patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path", return_value="pg_qdrant"),
            patch("app.graph.nodes.retrieve_evidence.check_kb_readiness", return_value={"ready": True}),
            patch("app.graph.nodes.retrieve_evidence.resolve_readable_doc_ids", return_value=["doc-rule"]),
            patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills", return_value=[]),
            patch("app.graph.nodes.retrieve_evidence.index_case_chunks"),
            patch("app.graph.nodes.retrieve_evidence.fetch_all", return_value=[{"kb_doc_id": "doc-rule"}]),
            patch(
                "app.graph.nodes.retrieve_evidence.get_settings",
                return_value=SimpleNamespace(
                    feature_linearrag=False,
                    vector_backend="mock",
                    llm_mock_mode=False,
                    evidence_rerank_strategy="bge",
                    evidence_rerank_top_k=8,
                    evidence_rerank_llm_fallback_enabled=False,
                ),
            ),
            patch("app.graph.nodes.retrieve_evidence.search_case_hybrid", return_value=[]),
            patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid", return_value=[kb_hit]) as search_kb,
            patch(
                "app.graph.nodes.retrieve_evidence._select_hits_with_rerank",
                return_value=([dict(kb_hit, _evidence_source="kb")], {"rationale": "test", "backend": "test", "strategy": "test"}),
            ),
        ):
            result = retrieve_evidence(state, object())

        self.assertEqual(search_kb.call_args.kwargs["doc_ids"], ["doc-rule"])
        candidates = result["findings"][0]["_evidence_candidates"]
        self.assertEqual(candidates[0]["chunk_id"], "chunk-rule")
        self.assertEqual(result["retrieval_trace"][0]["kb_scope"], "rule_asset_sources")

    def test_chart_qc_v2_retrieve_prefetches_rule_refs_before_long_retrieval(self) -> None:
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        class Conn:
            def __init__(self) -> None:
                self.commits = 0

            def commit(self) -> None:
                self.commits += 1

        conn = Conn()
        state = {
            "run_id": "run-chart-qc",
            "case_id": "case-1",
            "case_version": 1,
            "user_id": "user-1",
            "skill_ids_used": ["skill-chart-qc"],
            "current_capability_type": "chart_qc",
            "current_pipeline_step": {"step": "retrieve_evidence"},
            "chunks": [],
            "runtime_options": {"strict_mode": False},
            "findings": [
                {
                    "finding_id": "finding-1",
                    "finding_type": "issue",
                    "review_type": "chart_qc_case_review",
                    "_rule_refs": ["规则0016"],
                    "evidence_queries": ["入院记录 24小时"],
                },
                {
                    "finding_id": "finding-2",
                    "finding_type": "issue",
                    "review_type": "chart_qc_case_review",
                    "_rule_refs": ["规则0016"],
                    "evidence_queries": ["入院记录 超时"],
                },
            ],
        }
        kb_hit = {
            "chunk_id": "chunk-rule",
            "doc_id": "doc-rule",
            "doc_title": "山东病历书写规范",
            "text": "入院记录应在入院后24小时内完成。",
            "source_scope": "kb",
            "retrieval_score": 1.0,
        }

        def _assert_tx_closed_before_index(**_kwargs):
            self.assertGreaterEqual(conn.commits, 1)

        with (
            patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path", return_value="pg_qdrant"),
            patch("app.graph.nodes.retrieve_evidence.check_kb_readiness", return_value={"ready": True}),
            patch("app.graph.nodes.retrieve_evidence.resolve_readable_doc_ids", return_value=["doc-rule"]),
            patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills", return_value=[]),
            patch("app.graph.nodes.retrieve_evidence.index_case_chunks", side_effect=_assert_tx_closed_before_index),
            patch(
                "app.graph.nodes.retrieve_evidence.fetch_all",
                return_value=[{"rule_id": "规则0016", "kb_doc_id": "doc-rule"}],
            ) as mock_fetch_all,
            patch(
                "app.graph.nodes.retrieve_evidence.get_settings",
                return_value=SimpleNamespace(
                    feature_linearrag=False,
                    vector_backend="mock",
                    llm_mock_mode=False,
                    evidence_rerank_strategy="bge",
                    evidence_rerank_top_k=8,
                    evidence_rerank_llm_fallback_enabled=False,
                ),
            ),
            patch("app.graph.nodes.retrieve_evidence.search_case_hybrid", return_value=[]),
            patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid", return_value=[kb_hit]) as search_kb,
            patch(
                "app.graph.nodes.retrieve_evidence._select_hits_with_rerank",
                return_value=([dict(kb_hit, _evidence_source="kb")], {"rationale": "test", "backend": "test", "strategy": "test"}),
            ),
        ):
            result = retrieve_evidence(state, conn)

        self.assertEqual(conn.commits, 1)
        mock_fetch_all.assert_called_once()
        self.assertEqual(search_kb.call_count, 2)
        self.assertEqual(result["retrieval_trace"][0]["kb_scope"], "rule_asset_sources")
        self.assertEqual(result["retrieval_trace"][1]["kb_scope"], "rule_asset_sources")

    def test_bound_reference_docs_take_precedence_over_seed_ppi_rule_source(self) -> None:
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        state = {
            "run_id": "run-ppi",
            "case_id": "case-1",
            "case_version": 1,
            "user_id": "user-1",
            "skill_ids_used": ["skill-1"],
            "chunks": [],
            "runtime_options": {"strict_mode": False},
            "findings": [
                {
                    "finding_id": "finding-1",
                    "finding_type": "issue",
                    "review_type": "ppi_medication_review",
                    "_rule_refs": ["ppi_indication_required_v1"],
                    "evidence_queries": ["PPI indication rule"],
                }
            ],
        }
        kb_hit = {
            "chunk_id": "chunk-uploaded",
            "doc_id": "doc-uploaded",
            "doc_title": "质子泵抑制剂临床应用指导原则",
            "text": "PPI 适应证复核参考文本。",
            "source_scope": "kb",
            "retrieval_score": 1.0,
        }

        with (
            patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path", return_value="pg_qdrant"),
            patch("app.graph.nodes.retrieve_evidence.check_kb_readiness", return_value={"ready": True}),
            patch(
                "app.graph.nodes.retrieve_evidence.resolve_readable_doc_ids",
                return_value=["doc-uploaded", "seed-ppi-prescription-review-reference-kb"],
            ),
            patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills", return_value=["doc-uploaded"]),
            patch("app.graph.nodes.retrieve_evidence.index_case_chunks"),
            patch(
                "app.graph.nodes.retrieve_evidence.fetch_all",
                return_value=[{"kb_doc_id": "seed-ppi-prescription-review-reference-kb"}],
            ),
            patch(
                "app.graph.nodes.retrieve_evidence.get_settings",
                return_value=SimpleNamespace(
                    feature_linearrag=False,
                    vector_backend="mock",
                    llm_mock_mode=False,
                    evidence_rerank_strategy="bge",
                    evidence_rerank_top_k=8,
                    evidence_rerank_llm_fallback_enabled=False,
                ),
            ),
            patch("app.graph.nodes.retrieve_evidence.search_case_hybrid", return_value=[]),
            patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid", return_value=[kb_hit]) as search_kb,
            patch(
                "app.graph.nodes.retrieve_evidence._select_hits_with_rerank",
                return_value=([dict(kb_hit, _evidence_source="kb")], {"rationale": "test", "backend": "test", "strategy": "test"}),
            ),
        ):
            result = retrieve_evidence(state, object())

        self.assertEqual(search_kb.call_args.kwargs["doc_ids"], ["doc-uploaded"])
        self.assertEqual(result["retrieval_trace"][0]["kb_scope"], "selected_skills")

    def test_runtime_reference_scope_wins_when_runtime_and_rule_refs_exist(self) -> None:
        from app.graph.nodes.retrieve_evidence import _resolve_finding_kb_scope_doc_ids

        doc_ids, scope = _resolve_finding_kb_scope_doc_ids(
            runtime_reference_doc_ids=["doc-runtime"],
            selected_bound_doc_ids=["doc-selected"],
            fallback_bound_doc_ids=["doc-fallback"],
            rule_ref_doc_ids=["doc-rule"],
        )

        self.assertEqual(doc_ids, ["doc-runtime"])
        self.assertEqual(scope, "resolved_reference_scope")

    def test_rule_asset_doc_ids_respect_readable_scope(self) -> None:
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        state = {
            "run_id": "run-ppi",
            "case_id": "case-1",
            "case_version": 1,
            "user_id": "user-1",
            "skill_ids_used": ["skill-1"],
            "chunks": [],
            "runtime_options": {"strict_mode": False},
            "findings": [
                {
                    "finding_id": "finding-1",
                    "finding_type": "issue",
                    "review_type": "ppi_medication_review",
                    "_rule_refs": ["ppi_duplicate_ppi_or_pcab_v1"],
                    "evidence_queries": ["PPI duplicate rule"],
                }
            ],
        }

        with (
            patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path", return_value="pg_qdrant"),
            patch("app.graph.nodes.retrieve_evidence.check_kb_readiness", return_value={"ready": True}),
            patch("app.graph.nodes.retrieve_evidence.resolve_readable_doc_ids", return_value=["doc-readable"]),
            patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills", return_value=[]),
            patch("app.graph.nodes.retrieve_evidence.index_case_chunks"),
            patch("app.graph.nodes.retrieve_evidence.fetch_all", return_value=[{"kb_doc_id": "doc-not-readable"}]),
            patch(
                "app.graph.nodes.retrieve_evidence.get_settings",
                return_value=SimpleNamespace(
                    feature_linearrag=False,
                    vector_backend="mock",
                    llm_mock_mode=False,
                    evidence_rerank_strategy="bge",
                    evidence_rerank_top_k=8,
                    evidence_rerank_llm_fallback_enabled=False,
                ),
            ),
            patch("app.graph.nodes.retrieve_evidence.search_case_hybrid", return_value=[]),
            patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid") as search_kb,
            patch(
                "app.graph.nodes.retrieve_evidence._select_hits_with_rerank",
                return_value=([], {"rationale": "test", "backend": "test", "strategy": "test"}),
            ),
        ):
            result = retrieve_evidence(state, object())

        search_kb.assert_not_called()
        self.assertEqual(result["findings"][0].get("_evidence_candidates"), [])
        self.assertEqual(result["retrieval_trace"][0]["kb_scope"], "none")
        self.assertEqual(result["retrieval_trace"][0]["skill_kb_binding_count"], 0)


if __name__ == "__main__":
    unittest.main()
