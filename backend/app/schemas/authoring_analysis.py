"""PR3 transient envelopes; no form/API DTO or persistent domain."""
from typing import Literal
import json
from pydantic import field_validator
from app.schemas.authoring_annotations import ValueModel, AnnotationProjection
from app.schemas.authoring_dependencies import (
    InputContractFact, SampleStructure, ConfirmedMapping, DependencyProjection,
)


class TargetDependencies(ValueModel):
    target_id: str
    contract: InputContractFact
    sample: SampleStructure
    mapping: ConfirmedMapping | None = None
    # Credential-free projection supplied by the existing exact call-contract
    # owner. JSON keeps this immutable without inventing a second card schema.
    capability_contract_json: str | None = None

    @field_validator('capability_contract_json')
    @classmethod
    def exact_contract(cls, value):
        if value is not None:
            from app.schemas.authoring_annotations import content_hash
            contract = json.loads(value)
            if (not isinstance(contract, dict) or contract.get('schema_version') != 1 or
                    not contract.get('skill_id') or not contract.get('version_id')):
                raise ValueError('exact capability contract identity required')
            if contract.get('callable') is True and contract.get('contract_hash') != content_hash(
                    {k: v for k, v in contract.items() if k != 'contract_hash'}):
                raise ValueError('exact capability contract hash mismatch')
        return value


class AnalysisUsage(ValueModel):
    logical_call_id: str
    request_hash: str
    finish_reason: str
    # Final HTTP usage only. All retry costs remain in the existing audit table,
    # joinable by logical_call_id; this is never advertised as total usage.
    final_usage_json: str
    audit_source_id: str
    prompt_hash: str
    input_hash: str


class TargetAnalysisEnvelope(ValueModel):
    projection: AnnotationProjection
    dependencies: DependencyProjection
    usage: AnalysisUsage | None = None


class TargetAnalysisState(ValueModel):
    target_id: str
    status: Literal['pending', 'running', 'completed', 'failed', 'cancelled', 'stale']
    reason_code: str | None = None
    attempt_id: str | None = None
    attempt_count: int = 0
    attempts_json: str = '[]'
    envelope: TargetAnalysisEnvelope
    model_analyzed: bool = False


class AnalysisState(ValueModel):
    analysis_id: str
    form_draft_id: str
    revision: int
    form_hash: str
    snapshot_hash: str
    dependency_hash: str
    status: Literal['ready', 'running', 'completed', 'partial', 'cancelled', 'stale', 'failed']
    scope: tuple[str, ...]
    full_scope: bool
    started_at: float
    deadline: float
    targets: tuple[TargetAnalysisState, ...]
    # Present only for complete selected scope, never for failure/empty targets.
    message: str | None = None
