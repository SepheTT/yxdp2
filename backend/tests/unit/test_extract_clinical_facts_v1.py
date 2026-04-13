from __future__ import annotations

import unittest
from unittest.mock import patch

from app.graph.nodes.extract_clinical_facts_v1 import extract_clinical_facts_v1
from app.services.case_structured_facts_service import persist_case_structured_facts_snapshot


class TestExtractClinicalFactsV1(unittest.TestCase):
    def test_extract_clinical_facts_v1_emits_only_stable_views(self) -> None:
        state = {
            "patient_facts": {
                "chief_complaint": "头痛伴左侧乏力",
                "known_allergies": "",
                "allergies": "",
                "diagnoses": ["急性脑梗死", "高血压"],
                "comorbidities": ["房颤"],
                "medications": [
                    {"name": "阿司匹林", "dose": "100mg", "frequency": "qd"},
                    {"name": "阿托伐他汀", "dose": "20mg", "frequency": "qn"},
                ],
                "lab_results": [{"item": "LDL-C", "value": "1.4", "unit": "mmol/L", "time": "2024-01-02"}],
                "vitals": [],
                "procedures": ["CTA"],
                "course_events": [{"time": "2024-01-02", "event": "入院后启动抗血小板治疗"}],
                "clinical_flags": {
                    "has_gi_bleed_signal": True,
                    "has_pneumonia_or_infection_signal": False,
                    "has_worsening_neuro_signal": False,
                    "has_low_ldl_signal": True,
                },
                "document_profile": {
                    "medication_names": ["阿司匹林", "阿托伐他汀"],
                    "medication_lines": ["给予阿司匹林 100mg qd"],
                    "lab_lines": ["LDL-C 1.4 mmol/L"],
                    "procedure_lines": ["CTA"],
                    "course_events": ["2024-01-02 入院后启动抗血小板治疗"],
                    "focus_terms": ["脑梗死"],
                },
            },
            "errors": [],
            "warnings": [],
            "flags": {},
        }

        result = extract_clinical_facts_v1(state)
        clinical_facts = result["clinical_decision_facts"]
        clinical_typing = clinical_facts["clinical_typing"]
        missing_info = clinical_facts["missing_critical_info"]

        self.assertEqual(set(clinical_facts.keys()), {"clinical_typing", "missing_critical_info"})
        self.assertEqual(result["structured_facts_status"], "ready")
        self.assertIn("ischemic_stroke", clinical_typing["primary_problem_tags"])
        self.assertIn("atrial_fibrillation", clinical_typing["primary_problem_tags"])
        self.assertIn("possible_gi_bleeding", clinical_typing["acute_flags"])
        self.assertIn("antithrombotic_management", clinical_typing["therapy_context"])
        self.assertEqual(clinical_typing["stroke_type"], "ischemic")
        self.assertEqual(clinical_typing["af_present"], "yes")
        self.assertNotIn("drug_timelines", clinical_facts)
        self.assertNotIn("risk_events", clinical_facts)
        self.assertNotIn("clinical_phases", clinical_facts)
        missing_codes = {item["code"] for item in missing_info}
        self.assertIn("missing_renal_function_assessment", missing_codes)
        self.assertIn("missing_nihss_score", missing_codes)
        self.assertIn("missing_swallow_assessment", missing_codes)
        self.assertIn("missing_allergy_history", missing_codes)

    def test_extract_clinical_facts_v1_blocks_when_patient_facts_missing(self) -> None:
        state = {"patient_facts": {}, "errors": [], "warnings": [], "flags": {}}

        result = extract_clinical_facts_v1(state)

        self.assertEqual(result["structured_facts_status"], "failed")
        self.assertTrue(result["flags"]["blocked"])
        self.assertEqual(result["clinical_decision_facts"]["clinical_typing"], {})
        self.assertEqual(result["clinical_decision_facts"]["missing_critical_info"], [])

    def test_extract_clinical_facts_v1_blocks_when_stable_fact_building_raises(self) -> None:
        state = {
            "patient_facts": {"chief_complaint": "头晕"},
            "errors": [],
            "warnings": [],
            "flags": {},
        }

        with patch(
            "app.graph.nodes.extract_clinical_facts_v1._build_clinical_typing",
            side_effect=RuntimeError("typing exploded"),
        ):
            result = extract_clinical_facts_v1(state)

        self.assertEqual(result["structured_facts_status"], "partial")
        self.assertTrue(result["flags"]["blocked"])
        self.assertEqual(result["clinical_decision_facts"]["clinical_typing"], {})
        self.assertEqual(result["clinical_decision_facts"]["missing_critical_info"], [])
        self.assertTrue(any(item["node"] == "extract_clinical_facts_v1" for item in result["errors"]))

    def test_extract_clinical_facts_v1_ignores_excluded_hemorrhagic_text(self) -> None:
        state = {
            "patient_facts": {
                "chief_complaint": "右侧肢体无力",
                "known_allergies": "",
                "allergies": "",
                "diagnoses": ["急性脑梗死", "脑出血：多有高血压病史，活动中发病，有头痛"],
                "comorbidities": ["高血压"],
                "medications": [{"name": "阿司匹林", "dose": "100mg", "frequency": "qd"}],
                "lab_results": [],
                "vitals": [],
                "procedures": [],
                "course_events": [
                    {"time": "2024-12-01", "event": "MRI提示多发腔隙性脑梗死"},
                    {
                        "time": "2024-12-01",
                        "event": "脑出血：多有高血压病史，活动中发病，有头痛、恶心、呕吐，意识障碍，本病人可排除",
                    },
                ],
                "clinical_flags": {},
                "document_profile": {
                    "medication_names": ["阿司匹林"],
                    "medication_lines": ["给予阿司匹林 100mg qd"],
                    "lab_lines": [],
                    "procedure_lines": [],
                    "course_events": [
                        "MRI提示多发腔隙性脑梗死",
                        "脑出血：多有高血压病史，活动中发病，有头痛、恶心、呕吐，意识障碍，本病人可排除",
                    ],
                    "focus_terms": ["脑梗死"],
                },
            },
            "errors": [],
            "warnings": [],
            "flags": {},
        }

        result = extract_clinical_facts_v1(state)
        clinical_typing = result["clinical_decision_facts"]["clinical_typing"]

        self.assertEqual(clinical_typing["stroke_type"], "ischemic")
        self.assertIn("ischemic_stroke", clinical_typing["primary_problem_tags"])
        self.assertNotIn("hemorrhagic_stroke", clinical_typing["primary_problem_tags"])


class TestCaseStructuredFactsSnapshotService(unittest.TestCase):
    def test_ready_snapshot_upserts_and_clears_error(self) -> None:
        executed: list[tuple[str, tuple]] = []

        def _record_execute(_conn, query: str, params: tuple) -> None:
            executed.append((" ".join(query.split()), params))

        with (
            patch(
                "app.services.case_structured_facts_service.fetch_one",
                return_value=None,
            ),
            patch(
                "app.services.case_structured_facts_service.execute",
                side_effect=_record_execute,
            ),
        ):
            persist_case_structured_facts_snapshot(
                object(),
                case_id="case-1",
                case_version=1,
                run_id="run-1",
                patient_facts={"schema_version": "patient_facts_v1"},
                clinical_facts={"clinical_typing": {}, "missing_critical_info": []},
                structured_status="ready",
                error_text="",
            )

        self.assertEqual(len(executed), 2)
        self.assertIn("INSERT INTO case_structured_facts", executed[0][0])
        self.assertIn("UPDATE review_cases SET last_structured_at = %s, last_ingest_error_text = NULL", executed[1][0])

    def test_failed_snapshot_does_not_overwrite_existing_ready(self) -> None:
        executed: list[tuple[str, tuple]] = []

        def _record_execute(_conn, query: str, params: tuple) -> None:
            executed.append((" ".join(query.split()), params))

        with (
            patch(
                "app.services.case_structured_facts_service.fetch_one",
                return_value={"case_id": "case-1", "case_version": 1, "structured_status": "ready"},
            ),
            patch(
                "app.services.case_structured_facts_service.execute",
                side_effect=_record_execute,
            ),
        ):
            persist_case_structured_facts_snapshot(
                object(),
                case_id="case-1",
                case_version=2,
                run_id="run-2",
                patient_facts={"schema_version": "patient_facts_v1"},
                clinical_facts={"clinical_typing": {}, "missing_critical_info": []},
                structured_status="failed",
                error_text="clinical facts failed",
            )

        self.assertEqual(len(executed), 1)
        self.assertNotIn("INSERT INTO case_structured_facts", executed[0][0])
        self.assertIn("UPDATE review_cases SET last_ingest_error_text = %s", executed[0][0])
