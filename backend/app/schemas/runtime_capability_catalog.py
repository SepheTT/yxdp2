"""Discovery contracts only; these records are never runtime grants."""
from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Category = Literal['input', 'material', 'knowledge', 'computation', 'judgement', 'output', 'guarantee']
Verdict = Literal['canonical', 'merged', 'excluded', 'pending']


class CatalogModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class SourceKey(CatalogModel):
    source_id: str
    item_id: str
    environment: str = 'code'
    contract_revision: str | None = None

    def key(self) -> str:
        return json.dumps(self.model_dump(), sort_keys=True, separators=(',', ':'))


class EntryRef(CatalogModel):
    id: str
    version: int | str = 'catalog_metadata_v1'
    variant: str | None = None


class PolicyDecision(CatalogModel):
    source_key: SourceKey
    verdict: Verdict
    canonical_ref: str | None = None
    excluded_reason: str | None = None
    binding_scope: Literal['implementation', 'support', 'reference', 'deferred_composition', 'deferred_binding', 'snapshot_instance']
    decision_ref: str

    @model_validator(mode='after')
    def check_target(self):
        if self.verdict in ('canonical', 'merged') and not self.canonical_ref:
            raise ValueError('canonical/merged decision requires a resolved target')
        if self.verdict == 'excluded' and not self.excluded_reason:
            raise ValueError('excluded decision requires a reason')
        return self


class CatalogPolicy(CatalogModel):
    schema_version: Literal['runtime_capability_catalog_policy_v1']
    source_snapshot_sha256: str
    decision_status: Literal['confirmed']
    confirmed_at: str
    decision_ref: str
    baseline_counts: dict[str, int]
    confirmed_pending_counts: dict[str, int]
    source_catalogs: list[str]
    targets: dict[str, dict[str, str]]
    decisions: list[PolicyDecision]

    @model_validator(mode='after')
    def check_coverage(self):
        keys = [d.source_key.key() for d in self.decisions]
        if len(keys) != len(set(keys)):
            raise ValueError('duplicate source key')
        for d in self.decisions:
            if d.canonical_ref and d.canonical_ref not in self.targets:
                raise ValueError('unresolved canonical target: ' + d.canonical_ref)
        return self


class Explanation(CatalogModel):
    what: str = Field(min_length=1)
    when: str = Field(min_length=1)
    when_not: str = Field(min_length=1)
    example: str = Field(min_length=1)


class Availability(CatalogModel):
    available: bool
    reasons: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)


class LocalAcceptanceScope(CatalogModel):
    """A local trial approval must not become a deployment-wide approval."""
    environment: Literal['local_isolated', 'local_business']
    git_branch: str = Field(min_length=1)
    worktree: str = Field(min_length=1)
    pg_database: str = Field(min_length=1)
    pg_host: str = '127.0.0.1'
    pg_port: int = Field(default=5432, ge=1, le=65535)
    storage_root: str = Field(min_length=1)

    def key(self) -> str:
        return json.dumps(self.model_dump(), sort_keys=True, separators=(',', ':'))


class AcceptanceRef(CatalogModel):
    record_id: str
    kind: Literal['offline_contract', 'real_data', 'business_review', 'authoring_regression', 'consistency']
    entry_ref: EntryRef
    binding_ref: str
    status: Literal['passed', 'failed', 'pending', 'stale']
    code_revision: str | None = None
    implementation_hash: str | None = None
    dependencies: dict[str, str] = Field(default_factory=dict)
    dataset_ref: str | None = None
    protocol_ref: str | None = None
    result_ref: str | None = None
    result_hash: str | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
    approved_by: str | None = None
    approved_at: str | None = None
    approval_scope: LocalAcceptanceScope | None = None

    @model_validator(mode='after')
    def safe_pointer(self):
        # Deployment-relative reports, never arbitrary URLs or patient payloads.
        for value in (self.dataset_ref, self.protocol_ref, self.result_ref):
            if value and (value.startswith(('/', 'http:', 'https:', 'file:')) or '..' in value.split('/')):
                raise ValueError('acceptance pointer must be a safe repository-relative reference')
        return self


class AcceptanceIndex(CatalogModel):
    schema_version: Literal['runtime_capability_acceptance_v1']
    records: list[AcceptanceRef]

    @model_validator(mode='after')
    def unique_records(self):
        ids = [(r.record_id, r.approval_scope.key() if r.approval_scope else None) for r in self.records]
        if len(ids) != len(set(ids)):
            raise ValueError('duplicate acceptance record')
        return self


class Binding(CatalogModel):
    id: str
    variant: str | None = None
    implementation_hash: str | None = None
    runtime_mode: str | None = None
    protocol: str | None = None
    tool_name: str | None = None
    node_type: str | None = None
    adapter: str | None = None
    profile: str | None = None
    resource_ref: dict[str, str] | None = None
    connection_id: str | None = None
    operation_id: str | None = None
    effect: str = 'none'
    required_context: list[str] = Field(default_factory=list)
    selectable_as: list[str] = Field(default_factory=list)
    gate_refs: list[str] = Field(default_factory=list)
    inputs: Any = Field(default_factory=dict)
    parameters: dict[str, Any] = Field(default_factory=dict)
    outputs: Any = Field(default_factory=dict)
    budgets: dict[str, Any] = Field(default_factory=dict)
    evidence_boundary: str
    availability: Availability
    acceptance_refs: list[AcceptanceRef] = Field(default_factory=list)
    consistency_refs: list[AcceptanceRef] = Field(default_factory=list)


class CatalogEntry(EntryRef):
    category: Category
    kind: Literal['input_type', 'block', 'tool', 'node', 'template', 'resource', 'guarantee']
    label: str
    explanation: Explanation
    inputs: Any = Field(default_factory=dict)
    parameters: dict[str, Any] = Field(default_factory=dict)
    outputs: Any = Field(default_factory=dict)
    evidence_boundary: str
    dependencies: list[str] = Field(default_factory=list)
    composition: dict[str, Any] = Field(default_factory=dict)
    bindings: list[Binding]
    status: Literal['trial', 'accepted', 'unavailable']
    acceptance_stale: bool = False
    audience: list[str]
    visibility: Literal['public', 'admin_dev']
    selectable: bool
    availability: Availability
    acceptance_refs: list[AcceptanceRef]
    consistency_refs: list[AcceptanceRef] = Field(default_factory=list)
    metadata_gaps: list[str] = Field(default_factory=list)
    # Original payload is private assembly data; compatibility views slice it.
    legacy_view: str | None = Field(default=None, exclude=True)
    legacy_payload: dict[str, Any] = Field(default_factory=dict, exclude=True)

    @model_validator(mode='after')
    def check_identity_and_selection(self):
        if self.kind == 'template' and not self.variant:
            raise ValueError('template variant is required')
        if self.selectable and not (self.availability.available and any(
                b.availability.available and b.selectable_as for b in self.bindings)):
            raise ValueError('selectable entry requires an available declarable binding')
        return self


class RuntimeCapabilityCatalog(CatalogModel):
    schema_version: Literal['runtime_capability_catalog_v2']
    catalog_revision: str
    availability_scope: str
    selection_policy: dict[str, Any]
    categories: list[Category]
    entries: list[dict[str, Any]]
    resources: dict[str, Any]
    operations: dict[str, Any]
    input_types: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    material_blocks: list[dict[str, Any]]
    templates: list[dict[str, Any]]
    nodes: list[dict[str, Any]]
    workflow_contract: dict[str, Any]
    source_coverage: list[dict[str, Any]] | None = None
