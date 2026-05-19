from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.facts_contract_validator import validate_facts_contract  # noqa: E402
from app.services.skill_authoring_service import load_facts_contract_preset  # noqa: E402
from app.blueprint.validator import validate_compiled_schema  # noqa: E402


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

    def test_pharmacy_contract_accepts_pharmacy_core_paths(self) -> None:
        contract = load_facts_contract_preset("pharmacy_l1_core_v0_contract")

        blockers, _warnings = validate_facts_contract(contract)

        self.assertEqual(blockers, [])
        self.assertIn("patient_facts.pharmacy_core.medication_orders", contract["required_facts"])
        self.assertIn("patient_facts.pharmacy_core.key_labs", contract["required_facts"])

    def test_generic_contract_cannot_declare_pharmacy_core_paths(self) -> None:
        contract = {
            "contract_id": "generic_clinical_facts_contract_v1",
            "required_facts": ["patient_facts.pharmacy_core.medication_orders"],
        }

        blockers, _warnings = validate_facts_contract(contract)

        self.assertEqual(len(blockers), 1)
        self.assertIn("patient_facts.pharmacy_core.medication_orders", blockers[0]["message"])

    def test_generic_contract_cannot_declare_pharmacy_core_even_with_active_contract_hint(self) -> None:
        contract = {
            "contract_id": "generic_clinical_facts_contract_v1",
            "required_facts": ["patient_facts.pharmacy_core.medication_orders"],
        }

        blockers, _warnings = validate_facts_contract(
            contract,
            active_contract_ids=["pharmacy_l1_core_v0_contract"],
        )

        self.assertEqual(len(blockers), 1)
        self.assertIn("只有 pharmacy_l1_core_v0_contract", blockers[0]["message"])

    def test_pharmacy_contract_is_limited_to_pharmacy_core_paths(self) -> None:
        contract = {
            "contract_id": "pharmacy_l1_core_v0_contract",
            "required_facts": ["patient_facts.medications"],
        }

        blockers, _warnings = validate_facts_contract(contract)

        self.assertEqual(len(blockers), 1)
        self.assertIn("只能声明 patient_facts.pharmacy_core.*", blockers[0]["message"])

    def test_compiled_schema_pharmacy_paths_are_contract_scoped(self) -> None:
        schema = {
            "reasoning_units": [
                {
                    "unit_id": "u1",
                    "unit_name": "药学检查",
                    "checkpoints": [{"id": "c1"}],
                    "fact_selectors": [
                        {"path": "patient_facts.pharmacy_core.medication_orders", "alias": "orders"}
                    ],
                }
            ]
        }

        generic_errors = validate_compiled_schema(schema)
        pharmacy_errors = validate_compiled_schema(
            schema,
            active_contract_ids=["pharmacy_l1_core_v0_contract"],
        )

        self.assertTrue(any("unknown fact path" in item for item in generic_errors))
        self.assertEqual(pharmacy_errors, [])

    def test_compiled_schema_accepts_mixed_generic_and_pharmacy_contract_paths(self) -> None:
        schema = {
            "reasoning_units": [
                {
                    "unit_id": "u1",
                    "unit_name": "药学检查",
                    "checkpoints": [{"id": "c1"}],
                    "fact_selectors": [
                        {"path": "patient_facts.medications", "alias": "medications"},
                        {"path": "patient_facts.pharmacy_core.key_labs", "alias": "key_labs"},
                    ],
                }
            ]
        }

        errors = validate_compiled_schema(
            schema,
            active_contract_ids=[
                "generic_clinical_facts_contract_v1",
                "pharmacy_l1_core_v0_contract",
            ],
        )

        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
