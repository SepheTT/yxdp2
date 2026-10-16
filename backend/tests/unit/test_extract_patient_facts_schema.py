from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.skills_runtime.rule_engine import run_rules


REQUIRED_PATIENT_FACT_KEYS = {
    "schema_version",
    "manual_notes",
    "manual_notes_user",
    "chief_complaint",
    "known_allergies",
    "allergies",
    "comorbidities",
    "diagnoses",
    "medications",
    "lab_results",
    "vitals",
    "procedures",
    "course_events",
    "text_length",
    "document_profile",
    "clinical_flags",
    "document_signals",
    "missing_fields",
    "source_refs",
}


class TestExtractPatientFactsSchema(unittest.TestCase):
    @staticmethod
    def _mock_settings() -> SimpleNamespace:
        return SimpleNamespace(
            llm_enabled=False,
            llm_mock_mode=True,
            llm_api_key="",
            llm_api_base="http://127.0.0.1:8000",
            llm_task_model_overrides={},
        )

    @staticmethod
    def _direct_llm_settings() -> SimpleNamespace:
        return SimpleNamespace(
            llm_enabled=True,
            llm_mock_mode=False,
            llm_api_key="test-key",
            llm_api_base="http://127.0.0.1:8000",
            llm_task_model_overrides={},
            llm_timeout_seconds=90,
            model_registry_enabled="false",
        )

    def _build_state(self, *, parsed_text: str, manual_notes: str = "") -> dict:
        return {
            "patient_context": {
                "manual_notes": manual_notes,
                "chief_complaint": "",
                "known_allergies": "",
                "comorbidities": [],
            },
            "parsed_text": parsed_text,
            "chunks": [
                {
                    "chunk_id": "chunk-1",
                    "text": "2024-01-02 入院，给予阿司匹林 100mg qd，继续抗血小板治疗。",
                },
                {
                    "chunk_id": "chunk-2",
                    "text": "出院诊断：急性脑梗死；高血压。",
                },
            ],
            "llm_events": [],
            "flags": {},
        }



















class TestRuleEngineTopLevelViews(unittest.TestCase):
    def test_run_rules_uses_top_level_medications_for_compiled_skill_matching(self) -> None:
        patient_facts = {
            "chief_complaint": "脑梗死后用药复核",
            "known_allergies": "",
            "comorbidities": ["高血压"],
            "diagnoses": ["急性脑梗死"],
            "medications": [{"name": "阿司匹林"}],
            "course_events": [{"time": "2024-01-02", "event": "入院后启动阿司匹林"}],
            "text_length": 420,
            "missing_fields": [],
            "document_profile": {
                "coverage": {
                    "domain_hit_count": 2,
                    "diagnosis_count": 1,
                    "medication_count": 1,
                    "lab_line_count": 0,
                    "vital_line_count": 0,
                    "imaging_line_count": 0,
                    "procedure_line_count": 0,
                    "course_event_count": 1,
                },
                "diagnoses": [],
                "medication_names": [],
                "medication_lines": [],
                "course_events": [],
                "focus_terms": [],
            },
            "document_signals": {"meaningful_char_count": 180},
            "clinical_flags": {},
        }
        skill_dsl_bundle = {
            "stroke_medication_review": {
                "rules": [
                    {
                        "id": "aspirin_rule",
                        "check": "阿司匹林 剂量核验",
                        "condition": "阿司匹林用于脑梗死二级预防时需核验剂量",
                        "action": "核对阿司匹林适应证与剂量",
                        "severity": "C",
                    }
                ]
            }
        }

        findings = run_rules(
            ["stroke_medication_review"],
            patient_facts,
            False,
            skill_dsl_bundle=skill_dsl_bundle,
        )

        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["rule_id"], "aspirin_rule")
        self.assertEqual(findings[0]["review_type"], "stroke_medication_review")
        self.assertIn("阿司匹林", findings[0]["related_medications"])


if __name__ == "__main__":
    unittest.main()
