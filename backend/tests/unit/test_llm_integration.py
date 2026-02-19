from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.llm.integration import llm_compile_skill, llm_extract_patient_facts
from app.tools.write_audit import build_audit_payload


class LLMIntegrationTests(unittest.TestCase):
    def test_extract_patient_facts_returns_missing_fields(self) -> None:
        output, meta = llm_extract_patient_facts(
            {
                "patient_context": {
                    "manual_notes": "",
                    "chief_complaint": "",
                    "known_allergies": "",
                    "comorbidities": [],
                },
                "parsed_text": "demo",
            }
        )

        self.assertIn("manual_notes", output["missing_fields"])
        self.assertIn("chief_complaint", output["missing_fields"])
        self.assertTrue(meta.get("prompt_hash"))
        self.assertEqual(meta.get("task"), "extract_patient_facts")

    def test_compile_skill_contains_llm_meta(self) -> None:
        output, meta = llm_compile_skill(
            {
                "clinical_intent": "test",
                "rule_templates": [{"rule": "x"}],
                "risk_mapping_rules": [{"risk": "high"}],
            }
        )
        self.assertEqual(output["intent"], "test")
        self.assertEqual(len(output["rules"]), 1)
        self.assertEqual(meta.get("task"), "compile_skill")

    def test_audit_payload_uses_llm_prompt_hashes(self) -> None:
        payload = build_audit_payload(
            run_id="run_test",
            report={"summary": "ok"},
            trace=[],
            skill_versions=["v1"],
            llm_events=[
                {"prompt_hash": "aaa", "model_name": "qwen3-32b", "model_version": "phase1"},
                {"prompt_hash": "bbb", "model_name": "qwen3-32b", "model_version": "phase1"},
            ],
        )
        self.assertEqual(payload["model_name"], "qwen3-32b")
        self.assertEqual(payload["model_version"], "phase1")
        self.assertTrue(payload["prompt_hash"])


if __name__ == "__main__":
    unittest.main()
