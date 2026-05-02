from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.hybrid_contract import (
    get_hybrid_method_contract,
    hybrid_contract_payload_for_method,
    list_hybrid_method_contracts,
    validate_hybrid_method_contract,
)


class TestSkillNormalizerHybridContract(unittest.TestCase):
    def test_insurance_appeal_contract_defines_phase6_hybrid_bundle(self) -> None:
        contract = get_hybrid_method_contract("insurance_appeal")

        self.assertIsNotNone(contract)
        assert contract is not None
        self.assertEqual(contract.contract_id, "insurance_appeal_hybrid_v1")
        self.assertEqual(contract.method_type, "insurance_appeal")
        self.assertEqual(contract.status, "contract_defined")
        self.assertTrue(any(script.compatibility_scan_required for script in contract.scripts))
        self.assertTrue(
            any(reference.required and reference.dependency_type == "policy_kb" for reference in contract.references)
        )
        self.assertEqual(
            {output.kind for output in contract.artifact_schema.outputs},
            {"appeal_letter", "evidence_appendix", "structured_findings"},
        )
        self.assertEqual([], validate_hybrid_method_contract(contract))

    def test_payload_hides_internal_script_and_reference_ids(self) -> None:
        payload = hybrid_contract_payload_for_method("insurance_appeal")

        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload["label"], "医保申诉复合运行包 V1")
        self.assertEqual(payload["artifact_schema"]["label"], "医保申诉材料")
        self.assertNotIn("script_id", payload["scripts"][0])
        self.assertNotIn("reference_id", payload["references"][0])
        self.assertIn("申诉正文", {item["label"] for item in payload["artifact_schema"]["outputs"]})

    def test_no_contract_for_non_hybrid_publishable_types(self) -> None:
        self.assertIsNone(get_hybrid_method_contract("medication_analysis_case_review"))
        self.assertIsNone(hybrid_contract_payload_for_method("followup_plan"))

    def test_contract_registry_is_single_entry_for_phase6_pr1(self) -> None:
        contracts = list_hybrid_method_contracts()

        self.assertEqual(len(contracts), 1)
        self.assertEqual(contracts[0].method_type, "insurance_appeal")


if __name__ == "__main__":
    unittest.main()
