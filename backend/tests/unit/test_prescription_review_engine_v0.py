from __future__ import annotations

from tests.support.retrieval_gateway_fixture import GatewaySearchMock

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







if __name__ == "__main__":
    unittest.main()
