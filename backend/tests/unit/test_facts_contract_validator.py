from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.facts_contract_validator import validate_facts_contract  # noqa: E402
from app.services.skill_authoring_service import load_facts_contract_preset  # noqa: E402


class FactsContractValidatorRuntimePathTests(unittest.TestCase):
    def test_generic_contract_declares_current_runtime_fact_paths(self) -> None:
        contract = load_facts_contract_preset("generic_clinical_facts_contract_v1")

        blockers, _warnings = validate_facts_contract(contract)

        self.assertEqual(blockers, [])
        self.assertIn("patient_facts.lab_results", contract["required_facts"])
        self.assertIn("clinical_facts.clinical_typing", contract["required_facts"])
        self.assertIn("clinical_facts.missing_critical_info", contract["required_facts"])
        self.assertNotIn("patient_facts.demographics", contract["required_facts"])
        self.assertNotIn("patient_facts.labs", contract["required_facts"])
        self.assertNotIn("clinical_decision_facts.medication_profile", contract["required_facts"])

    def test_runtime_fact_like_paths_must_be_supported(self) -> None:
        contract = {
            "required_facts": [
                "patient_facts.labs",
                "clinical_decision_facts.medication_profile",
                "document_sections_bundle",
            ],
            "fact_groups": [
                {
                    "key": "clinical_evidence",
                    "required_outputs": ["patient_facts.demographics"],
                }
            ],
        }

        blockers, _warnings = validate_facts_contract(contract)

        messages = "\n".join(blocker["message"] for blocker in blockers)
        self.assertEqual(len(blockers), 3)
        self.assertIn("patient_facts.labs", messages)
        self.assertIn("clinical_decision_facts.medication_profile", messages)
        self.assertIn("patient_facts.demographics", messages)


if __name__ == "__main__":
    unittest.main()
