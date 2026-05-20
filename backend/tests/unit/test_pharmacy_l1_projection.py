from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.graph.nodes.extract_patient_facts import (  # noqa: E402
    _normalize_lab_results,
    build_pharmacy_core_v0,
    validate_pharmacy_core_v0_consistency,
)
from app.nlp.medical_ner import enrich_patient_facts_with_ner  # noqa: E402


class PharmacyL1ProjectionTests(unittest.TestCase):
    def test_builds_pharmacy_core_from_normalized_patient_facts(self) -> None:
        chunks = [
            {
                "chunk_id": "case_1",
                "page_no": 1,
                "global_page_no": 1,
                "paragraph_id": "p1",
                "text": "患者男，67岁，体重70kg。给予奥美拉唑 20mg bid 口服。肌酐 120 umol/L。ALT 33 U/L。",
            }
        ]
        pharmacy_core = build_pharmacy_core_v0(
            parsed_text="性别：男 年龄：67岁 体重：70kg 入院时间：2026-01-01 出院时间：2026-01-10",
            patient_context={},
            case_basic={},
            chunks=chunks,
            medications=[
                {
                    "name": "奥美拉唑",
                    "dose": "20mg",
                    "frequency": "bid",
                    "route": "口服",
                    "start": "",
                    "stop": "",
                    "source": "discharge",
                },
                {"name": "头孢呋辛", "dose": "0.75g", "frequency": "bid", "route": "静滴", "source": "住院医嘱"},
                {"name": "阿司匹林", "dose": "", "frequency": "", "route": "", "source": "segment_llm"},
            ],
            discharge_medications=[
                {"name": "泮托拉唑", "dose": "40mg", "frequency": "qd", "route": "口服"},
            ],
            lab_results=[
                {"item": "肌酐", "value": "120", "unit": "umol/L", "time": "入院"},
                {"item": "ALT", "value": "33", "unit": "U/L", "time": "入院", "reference_range": "0-40", "abnormal_flag": "normal"},
                {"item": "钙离子", "value": "1.2", "unit": "mmol/L", "time": "入院"},
                {"item": "超敏肌钙蛋白I", "value": "0.01", "unit": "ng/ml", "time": "入院"},
                {"item": "N-端脑利钠肽前体", "value": "200", "unit": "pg/ml", "time": "入院"},
                {"item": "透明管型(H.CAST)", "value": "阴性", "unit": "", "time": "入院"},
                {"item": "普通备注", "value": "阴性", "unit": "", "time": ""},
            ],
        )

        self.assertEqual(pharmacy_core["schema_version"], "pharmacy_l1_core_v0")
        self.assertEqual(pharmacy_core["patient_basics"]["age_years"], 67.0)
        self.assertEqual(pharmacy_core["patient_basics"]["sex"], "male")
        self.assertEqual(pharmacy_core["patient_basics"]["weight_kg"], 70.0)
        self.assertEqual(pharmacy_core["encounter_context"]["encounter_phase"], "discharge")

        orders = pharmacy_core["medication_orders"]
        self.assertEqual(len(orders), 4)
        self.assertEqual(orders[0]["raw_name"], "奥美拉唑")
        self.assertEqual(orders[0]["dose_value"], 20.0)
        self.assertEqual(orders[0]["dose_unit"].lower(), "mg")
        self.assertEqual(orders[0]["phase"], "discharge")
        self.assertTrue(orders[0]["source_refs"])
        self.assertLessEqual(len(orders[0]["source_refs"][0]["quote"]), 80)
        self.assertEqual(orders[1]["phase"], "inpatient_active")
        self.assertEqual(orders[3]["raw_name"], "泮托拉唑")
        self.assertEqual(orders[3]["phase"], "discharge")

        lab_names = [item["name"] for item in pharmacy_core["key_labs"]]
        self.assertEqual(lab_names, ["肌酐", "ALT", "钙离子"])
        alt_lab = pharmacy_core["key_labs"][1]
        self.assertEqual(alt_lab["reference_range"], "0-40")
        self.assertEqual(alt_lab["abnormal_flag"], "normal")
        self.assertNotIn("missing_renal_function_lab", pharmacy_core["missingness"])
        missing_order = next(
            item for item in pharmacy_core["missingness"]
            if item.get("key") == "missing_medication_order_core_fields"
        )
        self.assertEqual(missing_order["status"], "unknown")
        self.assertEqual(missing_order["related_path"], "patient_facts.pharmacy_core.medication_orders.med_3")
        self.assertIn("阿司匹林", missing_order["detail"])
        self.assertIn("dose, frequency, route", missing_order["detail"])

    def test_missingness_when_core_patient_and_renal_facts_absent(self) -> None:
        pharmacy_core = build_pharmacy_core_v0(
            parsed_text="患者使用阿司匹林。",
            patient_context={},
            case_basic={},
            chunks=[],
            medications=[{"name": "阿司匹林", "dose": "", "frequency": "", "route": ""}],
            lab_results=[],
        )

        missing_keys = {item["key"] for item in pharmacy_core["missingness"]}
        self.assertIn("missing_age", missing_keys)
        self.assertIn("missing_sex", missing_keys)
        self.assertIn("missing_weight", missing_keys)
        self.assertIn("missing_renal_function_lab", missing_keys)
        for item in pharmacy_core["missingness"]:
            self.assertEqual(set(item.keys()), {"key", "status", "related_path", "detail", "source_refs"})
            self.assertEqual(item["status"], "unknown")

    def test_consistency_validator_detects_single_sided_medication_mutation(self) -> None:
        patient_facts = {
            "medications": [{"name": "奥美拉唑", "dose": "20mg", "frequency": "bid", "route": "口服"}],
            "discharge_medications": [{"name": "泮托拉唑", "dose": "40mg", "frequency": "qd", "route": "口服"}],
            "lab_results": [{"item": "肌酐", "value": "120", "unit": "umol/L", "time": "入院"}],
        }
        patient_facts["pharmacy_core"] = build_pharmacy_core_v0(
            parsed_text="",
            patient_context={},
            case_basic={},
            chunks=[],
            medications=patient_facts["medications"],
            discharge_medications=patient_facts["discharge_medications"],
            lab_results=patient_facts["lab_results"],
        )

        self.assertEqual(validate_pharmacy_core_v0_consistency(patient_facts), [])

        patient_facts["medications"].append({"name": "阿司匹林", "dose": "100mg", "frequency": "qd", "route": "口服"})
        errors = validate_pharmacy_core_v0_consistency(patient_facts)

        self.assertTrue(any("阿司匹林" in error for error in errors), errors)

    def test_ner_enrichment_rejects_post_projection_mutation(self) -> None:
        with self.assertRaisesRegex(ValueError, "before pharmacy_core projection"):
            enrich_patient_facts_with_ner(
                {"medications": [], "pharmacy_core": {"medication_orders": []}},
                "患者使用阿司匹林。",
            )

    def test_lab_reference_range_and_abnormal_flag_survive_normalization_path(self) -> None:
        normalized_labs = _normalize_lab_results([
            {
                "item": "ALT",
                "value": "55",
                "unit": "U/L",
                "time": "入院",
                "reference_range": "0-40",
                "abnormal_flag": "high",
            }
        ])

        pharmacy_core = build_pharmacy_core_v0(
            parsed_text="",
            patient_context={},
            case_basic={},
            chunks=[],
            medications=[],
            lab_results=normalized_labs,
        )

        self.assertEqual(pharmacy_core["key_labs"][0]["reference_range"], "0-40")
        self.assertEqual(pharmacy_core["key_labs"][0]["abnormal_flag"], "high")

    def test_finalize_records_pharmacy_core_consistency_warning(self) -> None:
        from app.graph.nodes.finalize_run import finalize_run  # noqa: E402

        executed: list[tuple[str, tuple]] = []

        def _record_execute(_conn: object, query: str, params: tuple) -> None:
            executed.append((" ".join(query.split()), params))

        state = {
            "run_id": "run-pharmacy-drift",
            "flags": {},
            "errors": [],
            "warnings": [],
            "patient_facts": {
                "medications": [
                    {"name": "奥美拉唑", "dose": "20mg", "frequency": "bid", "route": "口服"},
                    {"name": "阿司匹林", "dose": "100mg", "frequency": "qd", "route": "口服"},
                ],
                "lab_results": [],
                "pharmacy_core": {
                    "schema_version": "pharmacy_l1_core_v0",
                    "medication_orders": [{"raw_name": "奥美拉唑", "source_refs": []}],
                    "key_labs": [],
                },
            },
            "clinical_decision_facts": {},
            "resolved_rule_assets": [],
            "reference_scope": {"doc_ids": []},
            "resolved_data_sources": [],
            "report": {"overall_summary": "done", "overall_risk_level": "low"},
        }

        with patch("app.graph.nodes.finalize_run.execute", side_effect=_record_execute):
            finalize_run(state, object(), datetime.now(timezone.utc))

        params = executed[0][1]
        warnings = json.loads(params[5])
        self.assertEqual(params[0], "success")
        self.assertEqual(warnings[0]["type"], "pharmacy_core_consistency_drift")
        self.assertEqual(warnings[0]["node"], "finalize")
        self.assertTrue(any("阿司匹林" in issue for issue in warnings[0]["issues"]))
        self.assertIn("pharmacy_core_consistency_errors", state)


if __name__ == "__main__":
    unittest.main()
