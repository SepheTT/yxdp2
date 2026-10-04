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
    ws.append(["p-ok", "孙八", "45岁", "兰索拉唑肠溶片", "30mg", "qd", "口服", "胃食管反流"])
    wb.save(path)


class PrescriptionReviewEngineV0Tests(unittest.TestCase):
    def test_drug_alias_matching_does_not_match_short_english_substrings(self) -> None:
        from app.skills_runtime.prescription_review_engine.facts import canonical_drug_name, drug_class

        dictionaries = {
            "drug_classes": {"classes": {"antiplatelet": {"aliases": ["ASA"]}}},
            "drug_master": {"entries": []},
        }

        self.assertEqual(canonical_drug_name("basal insulin", dictionaries), "basal insulin")
        self.assertEqual(drug_class("basal insulin", dictionaries), "other")
        self.assertEqual(canonical_drug_name("ASA肠溶片", dictionaries), "ASA")
        self.assertEqual(drug_class("ASA肠溶片", dictionaries), "antiplatelet")

    def test_special_population_age_is_parsed_from_age_field_only(self) -> None:
        from app.skills_runtime.prescription_review_engine.facts import is_special_population

        dictionaries = {
            "special_population_flags": {"keywords": [], "elderly_age_min": 65},
        }

        self.assertFalse(is_special_population("55岁", "病史描述：70岁父亲陪同", clinical_dictionaries=dictionaries))
        self.assertTrue(is_special_population("70岁", "普通诊断", clinical_dictionaries=dictionaries))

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
            "p-sup": ("机械通气超过48h", "stress_ulcer_prophylaxis"),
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

    def test_table_patient_facts_use_kb_distilled_drug_master_aliases(self) -> None:
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "p-brand",
                        "medications.raw_name": "洛赛克MUPS",
                        "diagnoses": "胃食管反流",
                    },
                    "cell_evidence": {},
                },
                {
                    "row_idx": 3,
                    "mapped_values": {
                        "patient_id": "p-brand",
                        "medications.raw_name": "耐信片",
                        "diagnoses": "胃食管反流",
                    },
                    "cell_evidence": {},
                },
                {
                    "row_idx": 4,
                    "mapped_values": {
                        "patient_id": "p-brand",
                        "medications.raw_name": "富马酸伏诺拉生片",
                        "diagnoses": "胃食管反流",
                    },
                    "cell_evidence": {},
                },
            ]
        }

        patients, _ = build_table_patient_facts(sheet)

        normalized = [rx["normalized"] for rx in patients[0]["prescriptions"]]
        self.assertEqual(normalized[0]["drug_class_normalized"], "PPI")
        self.assertEqual(normalized[0]["drug_name_normalized"], "奥美拉唑")
        self.assertEqual(normalized[1]["drug_name_normalized"], "艾司奥美拉唑")
        self.assertEqual(normalized[2]["drug_class_normalized"], "P-CAB")
        self.assertEqual(normalized[2]["drug_name_normalized"], "伏诺拉生")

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
            self.assertTrue(finding["recommendation"])
            self.assertIsInstance(finding["payload"]["recommendation"], dict)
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

    def test_ppi_rule_engine_uses_kb_distilled_ddi_catalog_watchlist(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi-ddi.xlsx"
            workbook = Workbook()
            sheet_page = workbook.active
            sheet_page.title = "PPI明细"
            sheet_page.append(["住院号", "患者姓名", "药品名称", "剂量", "频次", "给药途径", "诊断"])
            sheet_page.append(["p-ddi-phenytoin", "张三", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"])
            sheet_page.append(["p-ddi-phenytoin", "张三", "苯妥英钠片", "100mg", "bid", "口服", "癫痫"])
            workbook.save(path)
            sheet = parse_table_file(path, file_id="file-ddi", file_name="ppi-ddi.xlsx", parser_preset={})
        patients, _ = build_table_patient_facts(sheet)

        findings, summary = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": rule_pack["rules"],
                },
            },
        })

        self.assertEqual(summary["finding_count"], 1)
        self.assertEqual(findings[0]["rule_id"], "ppi_high_risk_ddi_watchlist_v1")
        self.assertEqual(findings[0]["rule_group"], "ddi_pair_hit")
        clinical_action = findings[0]["payload"]["clinical_action"]
        self.assertEqual(clinical_action["severity"], "medium")
        self.assertIn("monitoring", clinical_action)
        self.assertTrue(findings[0]["payload"]["matched_assets"])

    def test_ppi_has_drug_pair_ddi_asset_does_not_attach_unrelated_catalog_entries(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi-ddi-boundary.xlsx"
            workbook = Workbook()
            sheet_page = workbook.active
            sheet_page.title = "PPI明细"
            sheet_page.append(["住院号", "患者姓名", "药品名称", "剂量", "频次", "给药途径", "诊断"])
            sheet_page.append(["p-ddi-boundary", "张三", "奥美拉唑肠溶胶囊", "20mg", "qd", "口服", "胃食管反流"])
            sheet_page.append(["p-ddi-boundary", "张三", "氯吡格雷片", "75mg", "qd", "口服", "冠心病"])
            sheet_page.append(["p-ddi-boundary", "张三", "华法林片", "2.5mg", "qd", "口服", "房颤"])
            workbook.save(path)
            sheet = parse_table_file(path, file_id="file-ddi-boundary", file_name="ppi-ddi-boundary.xlsx", parser_preset={})
        patients, _ = build_table_patient_facts(sheet)

        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": rule_pack["rules"],
                },
            },
        })

        clopidogrel_hits = [finding for finding in findings if finding["rule_id"] == "ppi_omeprazole_clopidogrel_ddi_v1"]
        self.assertEqual(len(clopidogrel_hits), 1)
        asset_ids = {
            asset.get("asset_id")
            for asset in clopidogrel_hits[0]["payload"]["matched_assets"]
            if asset.get("asset_type") == "ddi_catalog_entry"
        }
        self.assertEqual(asset_ids, {"clopidogrel"})
        self.assertNotIn("warfarin", asset_ids)

    def test_ppi_rule_engine_uses_kb_distilled_regimen_duration(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi-duration.xlsx"
            workbook = Workbook()
            sheet_page = workbook.active
            sheet_page.title = "PPI明细"
            sheet_page.append(["住院号", "患者姓名", "药品名称", "剂量", "频次", "给药途径", "诊断", "疗程"])
            sheet_page.append(["p-duration", "张三", "泮托拉唑钠肠溶片", "40mg", "qd", "口服", "胃溃疡", "7天"])
            workbook.save(path)
            sheet = parse_table_file(path, file_id="file-duration", file_name="ppi-duration.xlsx", parser_preset={})
        patients, _ = build_table_patient_facts(sheet)

        findings, summary = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": rule_pack["rules"],
                },
            },
        })

        self.assertEqual(summary["finding_count"], 1)
        self.assertEqual(findings[0]["rule_id"], "ppi_dose_route_frequency_required_v1")
        self.assertEqual(findings[0]["rule_group"], "dose_out_of_range")
        payload = findings[0]["payload"]
        self.assertIn("expected_vs_actual", payload)
        self.assertIn("实际疗程7天，短于推荐疗程范围28天-56天", payload["expected_vs_actual"]["reason"])
        self.assertTrue(payload["matched_assets"])
        self.assertTrue([
            item for item in findings[0]["_evidence_candidates"]
            if item.get("source_scope") == "kb" and item.get("structured_asset_ref")
        ])

    def test_ppi_rule_engine_flags_extreme_duration_when_specific_regimen_gap_exists(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi-duration-gap.xlsx"
            workbook = Workbook()
            sheet_page = workbook.active
            sheet_page.title = "PPI明细"
            sheet_page.append(["住院号", "患者姓名", "药品名称", "剂量", "频次", "给药途径", "诊断", "疗程"])
            sheet_page.append(["p-duration-gap", "张三", "艾司奥美拉唑镁肠溶片", "40mg", "qd", "口服", "胃溃疡", "500天"])
            workbook.save(path)
            sheet = parse_table_file(path, file_id="file-duration-gap", file_name="ppi-duration-gap.xlsx", parser_preset={})
        patients, _ = build_table_patient_facts(sheet)

        findings, summary = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": rule_pack["rules"],
                },
            },
        })

        self.assertEqual(summary["finding_count"], 1)
        finding = findings[0]
        self.assertEqual(finding["rule_id"], "ppi_dose_route_frequency_required_v1")
        expected_vs_actual = finding["payload"]["expected_vs_actual"]
        self.assertEqual(expected_vs_actual["actual"]["duration"], "500天")
        self.assertIn("实际疗程500天，长于推荐疗程", expected_vs_actual["reason"])
        self.assertTrue(expected_vs_actual["expected"]["duration"])
        self.assertTrue([
            item for item in finding["payload"]["matched_assets"]
            if item.get("asset_type") == "dose_regimen"
        ])

    def test_ppi_rule_engine_reports_multiple_any_condition_reasons(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi-multi-dose.xlsx"
            workbook = Workbook()
            sheet_page = workbook.active
            sheet_page.title = "PPI明细"
            sheet_page.append(["住院号", "患者姓名", "药品名称", "剂量", "频次", "给药途径", "诊断", "疗程"])
            sheet_page.append(["p-multi", "张三", "泮托拉唑钠肠溶片", "100mg", "qd", "口服", "胃溃疡", "7天"])
            workbook.save(path)
            sheet = parse_table_file(path, file_id="file-multi", file_name="ppi-multi-dose.xlsx", parser_preset={})
        patients, _ = build_table_patient_facts(sheet)

        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": rule_pack["rules"],
                },
            },
        })

        dose_hit = [finding for finding in findings if finding["rule_id"] == "ppi_dose_route_frequency_required_v1"][0]
        expected_vs_actual = dose_hit["payload"]["expected_vs_actual"]
        reasons = expected_vs_actual["reason"]
        self.assertIn("单次剂量", reasons)
        self.assertIn("疗程", reasons)
        self.assertGreaterEqual(len(expected_vs_actual["violations"]), 2)

    def test_ppi_duration_violation_survives_route_mismatch(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi-duration-route-mismatch.xlsx"
            workbook = Workbook()
            sheet_page = workbook.active
            sheet_page.title = "PPI明细"
            sheet_page.append(["住院号", "患者姓名", "药品名称", "剂量", "频次", "给药途径", "诊断", "疗程"])
            sheet_page.append(["p-duration-route", "李四", "雷贝拉唑钠肠溶片", "20mg", "qd", "注射", "胃溃疡", "840天"])
            workbook.save(path)
            sheet = parse_table_file(
                path,
                file_id="file-duration-route-mismatch",
                file_name="ppi-duration-route-mismatch.xlsx",
                parser_preset={},
            )
        # "注射" is an upper-level concept, not a definite disallowed route.
        # New runs retain the unjudged gap; pre-S6 replay retains its old result.
        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({"table_patient_facts": patients,
            "skill_dsl_bundle": {"ppi_medication_review": {"rules": rule_pack["rules"]}}})
        self.assertFalse(any(f["rule_id"] == "ppi_dose_route_frequency_required_v1" for f in findings))
        self.assertIn("medications.route", patients[0]["insufficient_facts"])
        self.assertTrue(any(g["op"] == "duration_outside_range" for g in patients[0]["not_judged"]))
        legacy_patients, _ = build_table_patient_facts(sheet, legacy=True)
        legacy_findings, _ = run_ppi_rule_engine({"table_patient_facts": legacy_patients,
            "skill_dsl_bundle": {"ppi_medication_review": {"rules": rule_pack["rules"]}}})
        dose_hit = [f for f in legacy_findings if f["rule_id"] == "ppi_dose_route_frequency_required_v1"][0]
        expected_vs_actual = dose_hit["payload"]["expected_vs_actual"]
        self.assertIn("实际疗程840天，长于推荐疗程56天", expected_vs_actual["reason"])
        self.assertIn("实际给药途径为注射", expected_vs_actual["reason"])

    def test_table_patient_facts_use_structured_sup_risk_factor_tag(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "p-sup-structured",
                        "medications.raw_name": "雷贝拉唑钠肠溶片",
                        "medications.dose": "10mg",
                        "medications.frequency": "qd",
                        "medications.route": "口服",
                        "diagnoses": "机械通气超过48h",
                    },
                    "cell_evidence": {},
                }
            ]
        }

        patients, _ = build_table_patient_facts(sheet)

        self.assertIn("stress_ulcer_prophylaxis", patients[0]["indication_tags"])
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

    def test_table_patient_facts_use_antithrombotic_gastroprotection_risk_model(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "p-antithrombotic-risk",
                        "age": "70岁",
                        "medications.raw_name": "泮托拉唑钠肠溶片",
                        "medications.dose": "40mg",
                        "medications.frequency": "qd",
                        "medications.route": "口服",
                        "diagnoses": "冠心病；房颤",
                    },
                    "cell_evidence": {},
                },
                {
                    "row_idx": 3,
                    "mapped_values": {
                        "patient_id": "p-antithrombotic-risk",
                        "age": "70岁",
                        "medications.raw_name": "阿司匹林肠溶片",
                        "medications.dose": "100mg",
                        "medications.frequency": "qd",
                        "medications.route": "口服",
                        "diagnoses": "冠心病；房颤",
                    },
                    "cell_evidence": {},
                },
                {
                    "row_idx": 4,
                    "mapped_values": {
                        "patient_id": "p-antithrombotic-risk",
                        "age": "70岁",
                        "medications.raw_name": "华法林钠片",
                        "medications.dose": "2.5mg",
                        "medications.frequency": "qd",
                        "medications.route": "口服",
                        "diagnoses": "冠心病；房颤",
                    },
                    "cell_evidence": {},
                },
            ]
        }

        patients, _ = build_table_patient_facts(sheet)
        classes = {
            rx["normalized"]["drug_class_normalized"]
            for rx in patients[0]["prescriptions"]
        }

        self.assertIn("antiplatelet", classes)
        self.assertIn("anticoagulant", classes)
        self.assertIn("antithrombotic_gastroprotection", patients[0]["indication_tags"])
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

    def test_ppi_rule_engine_uses_daily_dose_regimen_limit(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "p-daily-dose",
                        "medications.raw_name": "泮托拉唑钠肠溶片",
                        "medications.dose": "40mg",
                        "medications.frequency": "bid",
                        "medications.route": "口服",
                        "medications.duration": "28天",
                        "diagnoses": "胃溃疡",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "daily-dose:drug",
                            "text": "泮托拉唑钠肠溶片",
                        }
                    },
                }
            ]
        }
        patients, _ = build_table_patient_facts(sheet)
        daily_dose_rule = {
            "rule_id": "test_daily_dose_limit",
            "runtime_enabled": True,
            "emits_finding": True,
            "dimension": "dose_route_frequency",
            "rule_group": "dose_out_of_range",
            "finding_suffix": "daily_dose",
            "evaluation": {
                "logic": "all",
                "conditions": [
                    {"op": "daily_dose_outside_range", "args": {"drug_class": "PPI"}},
                ],
            },
        }

        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": [daily_dose_rule],
                },
            },
        })

        self.assertIn("test_daily_dose_limit", {finding["rule_id"] for finding in findings})

    def test_ppi_rule_engine_uses_administration_constraints(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "p-admin-constraint",
                        "medications.raw_name": "注射用兰索拉唑",
                        "medications.dose": "30mg",
                        "medications.frequency": "bid",
                        "medications.route": "静脉滴注",
                        "medications.duration": "10天",
                        "diagnoses": "伴有出血的十二指肠溃疡",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "admin-constraint:drug",
                            "text": "注射用兰索拉唑",
                        }
                    },
                }
            ]
        }
        patients, _ = build_table_patient_facts(sheet)
        admin_rule = {
            "rule_id": "test_administration_constraint",
            "runtime_enabled": True,
            "emits_finding": True,
            "dimension": "dose_route_frequency",
            "rule_group": "dose_out_of_range",
            "finding_suffix": "administration_constraint",
            "evaluation": {
                "logic": "all",
                "conditions": [
                    {"op": "administration_constraint_violation", "args": {"drug_class": "PPI"}},
                ],
            },
        }

        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": [admin_rule],
                },
            },
        })

        self.assertIn("test_administration_constraint", {finding["rule_id"] for finding in findings})

    def test_ppi_rule_engine_uses_administration_constraint_diluent_and_infusion_fields(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "p-admin-diluent",
                        "medications.raw_name": "注射用泮托拉唑钠",
                        "medications.dose": "40mg",
                        "medications.frequency": "bid",
                        "medications.route": "静脉滴注",
                        "medications.duration": "3天",
                        "medications.diluent": "5%葡萄糖注射液",
                        "medications.infusion_minutes": "90分钟",
                        "medications.reconstitution_elapsed_hours": "8小时",
                        "diagnoses": "伴有出血的十二指肠溃疡",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "admin-diluent:drug",
                            "text": "注射用泮托拉唑钠",
                        }
                    },
                }
            ]
        }
        patients, _ = build_table_patient_facts(sheet)
        admin_rule = {
            "rule_id": "test_administration_constraint_fields",
            "runtime_enabled": True,
            "emits_finding": True,
            "dimension": "dose_route_frequency",
            "rule_group": "dose_out_of_range",
            "finding_suffix": "administration_constraint_fields",
            "evaluation": {
                "logic": "all",
                "conditions": [
                    {"op": "administration_constraint_violation", "args": {"drug_class": "PPI"}},
                ],
            },
        }

        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": [admin_rule],
                },
            },
        })

        custom = [finding for finding in findings if finding["rule_id"] == "test_administration_constraint_fields"]
        self.assertEqual(len(custom), 1)
        payload = custom[0]["payload"]
        self.assertEqual(payload["expected_vs_actual"]["actual"]["diluent"], "5%葡萄糖注射液")
        self.assertIn("0.9%氯化钠注射液", payload["expected_vs_actual"]["expected"]["diluents"])
        violation_fields = {
            item["field"]
            for item in payload["expected_vs_actual"]["expected"]["violations"]
        }
        self.assertEqual(violation_fields, {"diluent", "infusion_minutes", "reconstitution_elapsed_hours"})

    def test_ppi_rule_engine_flags_hp_regimen_incomplete(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        sheet = {
            "rows": [
                {
                    "row_idx": 2,
                    "mapped_values": {
                        "patient_id": "p-hp-incomplete",
                        "medications.raw_name": "泮托拉唑钠肠溶片",
                        "medications.dose": "40mg",
                        "medications.frequency": "bid",
                        "medications.route": "口服",
                        "diagnoses": "幽门螺杆菌感染",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "hp:ppi",
                            "text": "泮托拉唑钠肠溶片",
                        }
                    },
                },
                {
                    "row_idx": 3,
                    "mapped_values": {
                        "patient_id": "p-hp-incomplete",
                        "medications.raw_name": "阿莫西林胶囊",
                        "medications.dose": "1g",
                        "medications.frequency": "bid",
                        "medications.route": "口服",
                        "diagnoses": "幽门螺杆菌感染",
                    },
                    "cell_evidence": {
                        "medications.raw_name": {
                            "source_kind": "table_cell",
                            "source_scope": "case",
                            "source_id": "hp:amoxicillin",
                            "text": "阿莫西林胶囊",
                        }
                    },
                },
            ]
        }

        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": rule_pack["rules"],
                },
            },
        })

        hp_findings = [finding for finding in findings if finding["rule_id"] == "ppi_hp_eradication_regimen_incomplete_v1"]
        self.assertEqual(len(hp_findings), 1)
        self.assertIn("PPI/P-CAB", hp_findings[0]["payload"]["expected_vs_actual"]["expected"]["components"])
        self.assertTrue(hp_findings[0]["payload"]["matched_assets"])
        self.assertIsInstance(hp_findings[0]["payload"]["recommendation"], dict)

    def test_ppi_rule_engine_does_not_flag_complete_hp_regimen(self) -> None:
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        rows = []
        for idx, drug in enumerate(["泮托拉唑钠肠溶片", "枸橼酸铋钾胶囊", "阿莫西林胶囊", "克拉霉素片"], start=2):
            rows.append({
                "row_idx": idx,
                "mapped_values": {
                    "patient_id": "p-hp-complete",
                    "medications.raw_name": drug,
                    "medications.dose": "1片",
                    "medications.frequency": "bid",
                    "medications.route": "口服",
                    "diagnoses": "幽门螺杆菌感染",
                },
                "cell_evidence": {
                    "medications.raw_name": {
                        "source_kind": "table_cell",
                        "source_scope": "case",
                        "source_id": f"hp-complete:{idx}",
                        "text": drug,
                    }
                },
            })
        patients, _ = build_table_patient_facts({"rows": rows})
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
            if finding["rule_id"] == "ppi_hp_eradication_regimen_incomplete_v1"
        ])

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
        self.assertIsInstance(duplicate_hit["recommendation"], dict)
        self.assertIn("remove_duplicate_acid_suppression", duplicate_hit["recommendation"]["action"])

    def test_report_dose_out_of_range_narrative_does_not_render_python_dict_repr(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file
        from app.tools.bind_evidence import bind_evidence

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi-dose-report.xlsx"
            workbook = Workbook()
            sheet_page = workbook.active
            sheet_page.title = "PPI明细"
            sheet_page.append(["住院号", "患者姓名", "药品名称", "剂量", "频次", "给药途径", "诊断", "疗程"])
            sheet_page.append(["p-dose-report", "张三", "泮托拉唑钠肠溶片", "100mg", "qd", "口服", "胃溃疡", "7天"])
            workbook.save(path)
            sheet = parse_table_file(path, file_id="file-dose-report", file_name="ppi-dose-report.xlsx", parser_preset={})
        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": rule_pack["rules"],
                },
            },
        })
        for finding in findings:
            finding["evidence"] = bind_evidence(finding, finding["_evidence_candidates"])
        report = generate_table_batch_report({
            "run_id": "run-dose-report",
            "product_id": "clinical_table_batch_review",
            "runtime_adapter": "clinical_table_batch",
            "preloaded_skill_config": {"report_title": "PPI 表格规则筛查 Pilot 报告"},
            "files": [{"file_id": "file-dose-report", "original_name": "ppi-dose-report.xlsx", "size_bytes": 2048}],
            "expanded_table_sheet": sheet,
            "table_patient_facts": patients,
            "findings": findings,
            "flags": {},
            "errors": [],
        })["table_batch_report"]

        summary = report["human_facing_views"]["rule_hit_detail_table"][0]["issue_summary"]
        self.assertNotIn("{'", summary)
        self.assertIn("实际：", summary)
        self.assertIn("期望：", summary)
        self.assertIn("疗程", summary)

    def test_report_hp_regimen_incomplete_narrative_lists_missing_components(self) -> None:
        from app.graph.nodes.generate_table_batch_report import generate_table_batch_report
        from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine
        from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts
        from app.tools.bind_evidence import bind_evidence

        rule_pack = json.loads((PACKAGE_ROOT / "source" / "rule_pack.json").read_text(encoding="utf-8"))
        rows = [
            {
                "row_idx": 2,
                "mapped_values": {
                    "patient_id": "p-hp-report",
                    "patient_name": "张三",
                    "medications.raw_name": "泮托拉唑钠肠溶片",
                    "medications.dose": "40mg",
                    "medications.frequency": "bid",
                    "medications.route": "口服",
                    "diagnoses": "幽门螺杆菌感染",
                },
                "cell_evidence": {
                    "medications.raw_name": {
                        "source_kind": "table_cell",
                        "source_scope": "case",
                        "source_id": "hp-report:ppi",
                        "text": "泮托拉唑钠肠溶片",
                    }
                },
            },
            {
                "row_idx": 3,
                "mapped_values": {
                    "patient_id": "p-hp-report",
                    "patient_name": "张三",
                    "medications.raw_name": "阿莫西林胶囊",
                    "medications.dose": "1g",
                    "medications.frequency": "bid",
                    "medications.route": "口服",
                    "diagnoses": "幽门螺杆菌感染",
                },
                "cell_evidence": {
                    "medications.raw_name": {
                        "source_kind": "table_cell",
                        "source_scope": "case",
                        "source_id": "hp-report:amoxicillin",
                        "text": "阿莫西林胶囊",
                    }
                },
            },
        ]
        sheet = {"schema_version": "table_sheet_v1", "rows": rows}
        patients, _ = build_table_patient_facts(sheet)
        findings, _ = run_ppi_rule_engine({
            "table_patient_facts": patients,
            "skill_dsl_bundle": {
                "ppi_medication_review": {
                    "rules": rule_pack["rules"],
                },
            },
        })
        for finding in findings:
            finding["evidence"] = bind_evidence(finding, finding["_evidence_candidates"])

        report = generate_table_batch_report({
            "run_id": "run-hp-report",
            "product_id": "clinical_table_batch_review",
            "runtime_adapter": "clinical_table_batch",
            "preloaded_skill_config": {"report_title": "PPI 表格规则筛查 Pilot 报告"},
            "files": [{"file_id": "file-hp-report", "original_name": "ppi-hp-report.xlsx", "size_bytes": 2048}],
            "expanded_table_sheet": sheet,
            "table_patient_facts": patients,
            "findings": findings,
            "flags": {},
            "errors": [],
        })["table_batch_report"]

        hp_rows = [
            row for row in report["human_facing_views"]["rule_hit_detail_table"]
            if "Hp 根除方案完整性" in str(row.get("issue_summary") or "")
        ]
        self.assertEqual(len(hp_rows), 1)
        summary = hp_rows[0]["issue_summary"]
        self.assertIn("Hp 根除方案完整性", summary)
        self.assertIn("缺少或需核对", summary)
        self.assertIn("铋剂", summary)
        self.assertIn("第2种 Hp 抗菌药", summary)

    def test_bind_evidence_preserves_structured_asset_ref_when_same_doc_generic_hit_exists(self) -> None:
        from app.tools.bind_evidence import bind_evidence

        finding = {
            "finding_id": "finding-structured",
            "finding_type": "issue",
            "target_medication": "奥美拉唑",
            "rule_id": "ppi_dose_route_frequency_required_v1",
        }
        generic_hit = {
            "_evidence_source": "kb",
            "source_scope": "kb",
            "source_kind": "kb",
            "source_id": "doc-1",
            "source_chunk_id": "doc-1::kb::1",
            "doc_title": "奥美拉唑说明书",
            "paragraph_id": "p1",
            "text": "奥美拉唑剂量疗程通用参考段落。",
            "retrieval_score": 2.0,
        }
        structured_hit = {
            "_evidence_source": "kb",
            "source_scope": "kb",
            "source_kind": "kb",
            "source_id": "doc-1",
            "source_chunk_id": "doc-1::kb::2",
            "doc_title": "奥美拉唑说明书",
            "paragraph_id": "p2",
            "text": "奥美拉唑胃溃疡疗程通常4至8周。",
            "retrieval_score": 0.8,
            "structured_asset_ref": {
                "asset_type": "dose_regimen",
                "asset_id": "omeprazole_oral_gastric_ulcer_adult_v1",
                "quote_hash": "sha256:structured",
            },
        }

        evidence = bind_evidence(finding, [generic_hit, structured_hit])
        structured = [item for item in evidence if item.get("structured_asset_ref")]
        self.assertEqual(len(structured), 1)
        self.assertEqual(structured[0]["structured_asset_ref"]["asset_id"], "omeprazole_oral_gastric_ulcer_adult_v1")
        self.assertEqual(structured[0]["quote_hash"], "sha256:structured")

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
