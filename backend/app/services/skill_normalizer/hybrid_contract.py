from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


_INSURANCE_APPEAL = "insurance_appeal"
_ALLOWED_OUTPUT_KINDS = {"appeal_letter", "evidence_appendix", "structured_findings"}


@dataclass(frozen=True)
class HybridScriptSpec:
    script_id: str
    label: str
    purpose: str
    compatibility_scan_required: bool

    def to_payload(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "purpose": self.purpose,
            "compatibility_scan_required": self.compatibility_scan_required,
        }


@dataclass(frozen=True)
class HybridReferenceSpec:
    reference_id: str
    label: str
    dependency_type: str
    required: bool

    def to_payload(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "dependency_type": self.dependency_type,
            "required": self.required,
        }


@dataclass(frozen=True)
class HybridArtifactOutputSpec:
    kind: str
    label: str

    def to_payload(self) -> dict[str, str]:
        return {
            "kind": self.kind,
            "label": self.label,
        }


@dataclass(frozen=True)
class HybridArtifactSchemaSpec:
    schema_id: str
    label: str
    outputs: tuple[HybridArtifactOutputSpec, ...]
    required_sections: tuple[str, ...]

    def to_payload(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "outputs": [output.to_payload() for output in self.outputs],
            "required_sections": list(self.required_sections),
        }


@dataclass(frozen=True)
class HybridMethodContract:
    contract_id: str
    method_type: str
    label: str
    status: str
    scripts: tuple[HybridScriptSpec, ...]
    references: tuple[HybridReferenceSpec, ...]
    artifact_schema: HybridArtifactSchemaSpec
    publish_gate_requirements: dict[str, bool]

    def to_payload(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "method_type": self.method_type,
            "label": self.label,
            "status": self.status,
            "scripts": [script.to_payload() for script in self.scripts],
            "references": [reference.to_payload() for reference in self.references],
            "artifact_schema": self.artifact_schema.to_payload(),
            "publish_gate_requirements": dict(self.publish_gate_requirements),
        }


_INSURANCE_APPEAL_CONTRACT = HybridMethodContract(
    contract_id="insurance_appeal_hybrid_v1",
    method_type=_INSURANCE_APPEAL,
    label="医保申诉复合运行包 V1",
    status="contract_defined",
    scripts=(
        HybridScriptSpec(
            script_id="appeal_eligibility_scan",
            label="申诉适配性扫描",
            purpose="先检查拒付原因、病例证据和申诉材料是否具备基本一致性。",
            compatibility_scan_required=True,
        ),
    ),
    references=(
        HybridReferenceSpec(
            reference_id="payer_policy_kb",
            label="医保政策依据",
            dependency_type="policy_kb",
            required=True,
        ),
        HybridReferenceSpec(
            reference_id="case_evidence_appendix",
            label="病例证据附录",
            dependency_type="case_evidence",
            required=True,
        ),
    ),
    artifact_schema=HybridArtifactSchemaSpec(
        schema_id="insurance_appeal_artifact_v1",
        label="医保申诉材料",
        outputs=(
            HybridArtifactOutputSpec(kind="appeal_letter", label="申诉正文"),
            HybridArtifactOutputSpec(kind="evidence_appendix", label="证据附录"),
            HybridArtifactOutputSpec(kind="structured_findings", label="结构化问题点"),
        ),
        required_sections=("申诉理由", "病例证据", "政策依据", "建议补充材料"),
    ),
    publish_gate_requirements={
        "script_compatibility_scan_required": True,
        "policy_kb_dependency_required": True,
        "method_run_assertion_required": True,
    },
)

_CONTRACTS: tuple[HybridMethodContract, ...] = (_INSURANCE_APPEAL_CONTRACT,)
_CONTRACTS_BY_METHOD_TYPE = {contract.method_type: contract for contract in _CONTRACTS}
_CONTRACTS_BY_ID = {contract.contract_id: contract for contract in _CONTRACTS}


def list_hybrid_method_contracts() -> tuple[HybridMethodContract, ...]:
    return _CONTRACTS


def get_hybrid_method_contract(method_type: Optional[str]) -> Optional[HybridMethodContract]:
    return _CONTRACTS_BY_METHOD_TYPE.get(str(method_type or "").strip())


def get_hybrid_method_contract_by_id(contract_id: Optional[str]) -> Optional[HybridMethodContract]:
    return _CONTRACTS_BY_ID.get(str(contract_id or "").strip())


def hybrid_contract_payload_for_method(method_type: Optional[str]) -> Optional[dict[str, Any]]:
    contract = get_hybrid_method_contract(method_type)
    return contract.to_payload() if contract else None


def validate_hybrid_method_contract(contract: HybridMethodContract) -> list[str]:
    issues: list[str] = []
    if not contract.method_type:
        issues.append("method_type_missing")
    if not contract.scripts:
        issues.append("scripts_missing")
    for script in contract.scripts:
        if not script.compatibility_scan_required:
            issues.append(f"script_compatibility_scan_missing:{script.script_id}")

    policy_refs = [
        reference
        for reference in contract.references
        if reference.required and reference.dependency_type == "policy_kb"
    ]
    if not policy_refs:
        issues.append("policy_kb_dependency_missing")

    output_kinds = {output.kind for output in contract.artifact_schema.outputs}
    for output_kind in sorted(output_kinds - _ALLOWED_OUTPUT_KINDS):
        issues.append(f"artifact_output_kind_unsupported:{output_kind}")
    for required_kind in sorted(_ALLOWED_OUTPUT_KINDS):
        if required_kind not in output_kinds:
            issues.append(f"artifact_output_kind_missing:{required_kind}")

    if not contract.artifact_schema.required_sections:
        issues.append("artifact_required_sections_missing")

    if not contract.publish_gate_requirements.get("script_compatibility_scan_required"):
        issues.append("publish_gate_requires_script_scan_missing")
    if not contract.publish_gate_requirements.get("policy_kb_dependency_required"):
        issues.append("publish_gate_requires_policy_kb_missing")

    return issues


def validate_hybrid_method_contract_for_method(method_type: Optional[str]) -> list[str]:
    contract = get_hybrid_method_contract(method_type)
    if contract is None:
        return []
    return validate_hybrid_method_contract(contract)


__all__ = [
    "HybridArtifactOutputSpec",
    "HybridArtifactSchemaSpec",
    "HybridMethodContract",
    "HybridReferenceSpec",
    "HybridScriptSpec",
    "get_hybrid_method_contract",
    "get_hybrid_method_contract_by_id",
    "hybrid_contract_payload_for_method",
    "list_hybrid_method_contracts",
    "validate_hybrid_method_contract",
    "validate_hybrid_method_contract_for_method",
]
