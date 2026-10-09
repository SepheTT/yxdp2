"""Immutable annotation value contracts. Snapshots are not form persistence DTOs.

All host objects are deeply immutable. Model objects contain no authority,
coordinates, replacements, or provenance. Quotes locate requirements, not KB
Evidence Tokens. No model/DB/runtime imports belong here.
"""
from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator

Section = Literal['purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes']
Category = Literal['platform_limit', 'contradiction', 'data_dependency',
                   'fixed_quantity', 'human_followup', 'output_format', 'basis_scope', 'other']


def content_hash(value) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode='json')
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()


class ValueModel(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)


class Location(ValueModel):
    section: Section
    step_id: str | None = Field(default=None, min_length=1, max_length=128)
    field_key: str = Field(min_length=1, max_length=128)


class SourceField(Location):
    text: str


class RelatedLocation(Location):
    quote: str = Field(min_length=1, max_length=4000)


class AnalysisTarget(ValueModel):
    target_id: str = Field(min_length=1, max_length=128)
    fields: tuple[SourceField, ...] = Field(min_length=1)
    # Full related originals selected by the caller's fixed dependency table.
    context: tuple[SourceField, ...] = ()

    @model_validator(mode='after')
    def unique_locations(self):
        locations = [Location(**f.model_dump(include={'section', 'step_id', 'field_key'}))
                     for f in (*self.fields, *self.context)]
        if len(set(locations)) != len(locations):
            raise ValueError('duplicate target/context location')
        if len({(f.section, f.step_id) for f in self.fields}) != 1:
            raise ValueError('one analysis target must belong to one section/card')
        return self


class RuleParam(ValueModel):
    name: str
    value: str


class RequirementSpan(ValueModel):
    # Host code-point coordinates, checked against the original. Not model offsets.
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    quote: str = Field(min_length=1)


class RuleCheck(ValueModel):
    """Trusted owner result, not an inference from words or catalog labels.

    confirmed_requirement is an adapter boundary for future form owners; PR1
    provides no natural-language confirmation mechanism. Withdrawal means
    triggered=False. Unavailable/unverified checks cannot create platform issues.
    """
    code: str = Field(min_length=1)
    owner_ref: str = Field(min_length=1)
    location: Location
    status: Literal['verified', 'unavailable', 'unverified'] = 'verified'
    triggered: bool
    proof: Literal['validator', 'confirmed_requirement'] = 'validator'
    requirement_ref: str | None = None
    span: RequirementSpan | None = None
    params: tuple[RuleParam, ...] = ()
    resource_access: Literal['allowed', 'denied', 'not_applicable'] = 'not_applicable'

    @model_validator(mode='before')
    @classmethod
    def redact_denied_resource(cls, value, info: ValidationInfo):
        # Do not retain unauthorized names even in snapshot/evaluation envelopes.
        if isinstance(value, dict) and value.get('resource_access') == 'denied':
            value = dict(value, params=(RuleParam(name='resource_label', value='资源'),))
        elif info.mode == 'json' and isinstance(value, dict) and isinstance(value.get('params'), list):
            # A before-validator routes this nested JSON array through Python
            # validation. Restore only the tuple representation; retain strict
            # Python input and all parameter/authority checks.
            value = dict(value, params=tuple(value['params']))
        return value

    @model_validator(mode='after')
    def check_proof(self):
        if len({p.name for p in self.params}) != len(self.params):
            raise ValueError('duplicate rule parameter')
        if self.proof == 'confirmed_requirement' and not self.requirement_ref:
            raise ValueError('confirmed requirement needs its host source reference')
        return self


class PlatformSnapshot(ValueModel):
    status: Literal['verified', 'unavailable', 'unverified']
    catalog_revision: str | None = None
    checks: tuple[RuleCheck, ...] = ()


class RouteProvenance(ValueModel):
    provider_id: str
    model_id: str
    config_version: int
    api_base_fingerprint: str
    model_name: str | None = None
    technical_config_fingerprint: str | None = None
    route_fingerprint: str | None = None


class AnalysisSnapshot(ValueModel):
    schema_version: Literal['authoring_annotations_snapshot_v1'] = 'authoring_annotations_snapshot_v1'
    form_draft_id: str = Field(min_length=1)
    revision: int = Field(ge=0)
    mode: Literal['ability', 'workflow']
    processing_kind: str
    targets: tuple[AnalysisTarget, ...] = Field(min_length=1)
    dependency_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    platform_snapshot: PlatformSnapshot
    route_provenance: RouteProvenance | None = None  # None for deterministic-only checks.

    @model_validator(mode='after')
    def valid_source_identity(self):
        if len({t.target_id for t in self.targets}) != len(self.targets):
            raise ValueError('duplicate target identity')
        originals = {}
        for target in self.targets:
            for field in (*target.fields, *target.context):
                loc = Location(**field.model_dump(include={'section', 'step_id', 'field_key'}))
                if self.mode == 'ability' and loc.step_id is not None:
                    raise ValueError('ability snapshot cannot have step_id')
                if loc in originals and originals[loc] != field.text:
                    raise ValueError('conflicting original text for a location')
                originals[loc] = field.text
        owned = [Location(**f.model_dump(include={'section', 'step_id', 'field_key'}))
                 for t in self.targets for f in t.fields]
        if len(set(owned)) != len(owned):
            raise ValueError('a location cannot belong to two targets')
        for check in self.platform_snapshot.checks:
            if check.location not in originals:
                raise ValueError('rule location is outside snapshot')
            if check.span:
                s = check.span
                text = originals[check.location]
                if s.end <= s.start or text[s.start:s.end] != s.quote or s.end > len(text):
                    raise ValueError('rule span does not round-trip to original')
        return self

    @property
    def form_hash(self) -> str:
        fields = [f for t in self.targets for f in t.fields]
        owned = {(f.section, f.step_id, f.field_key) for f in fields}
        context = {(f.section, f.step_id or '', f.field_key): f for t in self.targets for f in t.context
                   if (f.section, f.step_id, f.field_key) not in owned}
        return content_hash(dict(mode=self.mode, processing_kind=self.processing_kind,
            fields=[f.model_dump(mode='json') for f in fields],
            context=[context[k].model_dump(mode='json') for k in sorted(context)]))

    @property
    def snapshot_hash(self) -> str:
        return content_hash(self)


class ModelAnnotation(RelatedLocation):
    kind: Literal['must_fix', 'suggestion']
    category: Category
    problem: str = Field(min_length=1, max_length=2000)
    advice: str = Field(min_length=1, max_length=2000)
    cannot_do_id: str | None = Field(default=None, min_length=1, max_length=128)
    related_locations: tuple[RelatedLocation, ...] = Field(default=(), max_length=12)


class RequiredInformation(RelatedLocation):
    label: str = Field(min_length=1, max_length=256)
    reason: str | None = Field(default=None, max_length=2000)


class ModelAnnotationOutput(ValueModel):
    annotations: tuple[ModelAnnotation, ...] = Field(default=(), max_length=12)
    required_information: tuple[RequiredInformation, ...] = Field(default=(), max_length=12)


class Utf16Range(ValueModel):
    start_utf16: int = Field(ge=0)
    end_utf16: int = Field(ge=0)


class Anchor(ValueModel):
    status: Literal['unique', 'ambiguous', 'missing', 'field_only']
    start_utf16: int | None = None
    end_utf16: int | None = None
    matches: tuple[Utf16Range, ...] = ()


class RuleEvidence(ValueModel):
    code: str
    owner_ref: str
    fact_hash: str


class Annotation(Location):
    id: str
    quote: str
    kind: Literal['must_fix', 'suggestion']
    category: Category
    problem: str
    advice: str
    cannot_do_id: str | None = None
    source: Literal['platform', 'model', 'dependency_compare']
    anchor: Anchor
    related_locations: tuple[RelatedLocation, ...] = ()
    rule_evidence: RuleEvidence | None = None


class CannotDoItem(ValueModel):
    id: str
    category: Category = 'platform_limit'
    scope: Location
    predicate_ref: str
    fact_hash: str
    template_key: str
    params: tuple[RuleParam, ...]
    check: RuleCheck


class AnnotationProjection(ValueModel):
    form_draft_id: str
    revision: int
    form_hash: str
    snapshot_hash: str
    dependency_hash: str
    target_id: str
    platform_snapshot: PlatformSnapshot
    route_provenance: RouteProvenance | None
    annotations: tuple[Annotation, ...]
    required_information: tuple[RequiredInformation, ...] = ()
    unprojected_checks: tuple[RuleCheck, ...] = ()
    unavailable_checks: tuple[RuleCheck, ...] = ()
