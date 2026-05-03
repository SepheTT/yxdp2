from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.hybrid_contract import (
    HybridArtifactOutputSpec,
    HybridArtifactSchemaSpec,
    HybridMethodContract,
    HybridReferenceSpec,
    HybridScriptSpec,
    get_hybrid_method_contract,
    gate_status_label,
    hybrid_contract_payload_for_method,
    hybrid_gate_readiness_payload_for_method,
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
        self.assertEqual(payload["references"][0]["dependency_label"], "医保政策依据")
        self.assertIn("申诉正文", {item["label"] for item in payload["artifact_schema"]["outputs"]})

    def test_unknown_gate_status_label_stays_user_facing(self) -> None:
        self.assertEqual(gate_status_label("runtime_ready"), "待确认（runtime_ready）")
        self.assertEqual(gate_status_label(""), "待确认")

    def test_no_contract_for_non_hybrid_publishable_types(self) -> None:
        self.assertIsNone(get_hybrid_method_contract("medication_analysis_case_review"))
        self.assertIsNone(hybrid_contract_payload_for_method("followup_plan"))
        self.assertIsNone(hybrid_gate_readiness_payload_for_method("followup_plan"))

    def test_gate_readiness_defines_script_policy_and_artifact_checks(self) -> None:
        payload = hybrid_gate_readiness_payload_for_method("insurance_appeal")

        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload["status"], "contract_defined")
        self.assertEqual(payload["status_label"], "契约已定义")
        by_label = {item["label"]: item for item in payload["checks"]}
        self.assertEqual(
            set(by_label),
            {"脚本兼容性扫描", "医保政策依据校验", "输出物完整性"},
        )
        self.assertEqual(by_label["脚本兼容性扫描"]["status"], "contract_defined")
        self.assertEqual(by_label["脚本兼容性扫描"]["status_label"], "契约已定义")
        self.assertTrue(by_label["脚本兼容性扫描"]["blocking_before_publish"])
        self.assertEqual(by_label["输出物完整性"]["status"], "contract_defined")

    def test_validator_rejects_missing_script_scan_policy_kb_and_artifact_outputs(self) -> None:
        contract = HybridMethodContract(
            contract_id="bad_hybrid_v1",
            method_type="insurance_appeal",
            label="坏合约",
            status="contract_defined",
            scripts=(
                HybridScriptSpec(
                    script_id="unsafe_script",
                    label="未扫描脚本",
                    purpose="测试用脚本",
                    compatibility_scan_required=False,
                ),
            ),
            references=(
                HybridReferenceSpec(
                    reference_id="case_only",
                    label="病例证据",
                    dependency_type="case_evidence",
                    required=True,
                ),
            ),
            artifact_schema=HybridArtifactSchemaSpec(
                schema_id="bad_artifact_v1",
                label="坏输出物",
                outputs=(
                    HybridArtifactOutputSpec(kind="appeal_letter", label="申诉正文"),
                    HybridArtifactOutputSpec(kind="debug_json", label="调试输出"),
                ),
                required_sections=(),
            ),
            publish_gate_requirements={
                "script_compatibility_scan_required": False,
                "policy_kb_dependency_required": False,
            },
        )

        issues = set(validate_hybrid_method_contract(contract))

        self.assertIn("script_compatibility_scan_missing:unsafe_script", issues)
        self.assertIn("policy_kb_dependency_missing", issues)
        self.assertIn("artifact_output_kind_unsupported:debug_json", issues)
        self.assertIn("artifact_output_kind_missing:evidence_appendix", issues)
        self.assertIn("artifact_output_kind_missing:structured_findings", issues)
        self.assertIn("artifact_required_sections_missing", issues)
        self.assertIn("publish_gate_requires_script_scan_missing", issues)
        self.assertIn("publish_gate_requires_policy_kb_missing", issues)

    def test_contract_registry_is_single_entry_for_phase6_pr1(self) -> None:
        contracts = list_hybrid_method_contracts()

        self.assertEqual(len(contracts), 1)
        self.assertEqual(contracts[0].method_type, "insurance_appeal")


if __name__ == "__main__":
    unittest.main()
