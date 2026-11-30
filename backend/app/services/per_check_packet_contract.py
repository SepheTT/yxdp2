"""Declaration, immutable content and fail-closed executor admission."""
from copy import deepcopy
import hashlib
import json
from pathlib import PurePosixPath
from typing import Literal

from pydantic import BaseModel, Field, model_serializer, model_validator

MODE = 'per_check_packet/v1'
INTERNAL_KEY = '_packet_execution'
SOURCE_ENUMERATION_SUMMARY = 'source_enumeration_summary/v1'
CHECK_FIELDS = ('local_instructions', 'focus_fields', 'references', 'local_rule_ids',
                'aspects', 'input_scope', 'basis_policy')
# Authorable declarations only. output_contract / answer_scope_policy are host
# opt-ins frozen at admission; accepting them from a draft would forge policy.
CONTENT_FIELDS = ('packet_execution', 'shared_instructions', 'local_rules', 'object_scope',
                  'packet_runtime', 'answer_contract', 'judgement_policy', 'background_selection')


class ContentModel(BaseModel):
    model_config = {'extra': 'forbid', 'strict': True}

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        return {k: v for k, v in handler(self).items() if v is not None}


class PacketExecution(ContentModel):
    mode: Literal['per_check_packet/v1', 'per_check_packet/v2']
    packet_spec_version: Literal[1, 2]
    group_by: Literal['record'] | None = None
    page_unit: Literal['object_with_all_checks'] | None = None
    evidence_policy: Literal['layered_evidence/v1'] | None = None
    object_unit: Literal['source_row', 'calculation_segment'] | None = None

    @model_validator(mode='before')
    @classmethod
    def strict_version(cls, value):
        if isinstance(value, dict) and type(value.get('packet_spec_version')) is not int:
            raise ValueError('packet_spec_version_invalid')
        return value

    @model_validator(mode='after')
    def version_fields(self):
        if self.mode == 'per_check_packet/v1':
            if self.packet_spec_version != 1 or any(v is not None for v in (self.group_by, self.page_unit, self.evidence_policy, self.object_unit)):
                raise ValueError('packet_v1_fields_invalid')
        elif (self.packet_spec_version != 2 or self.group_by != 'record'
                or self.page_unit != 'object_with_all_checks' or self.evidence_policy != 'layered_evidence/v1'):
            raise ValueError('packet_v2_fields_required')
        return self


class RecordSource(ContentModel):
    mode: Literal['all_hits', 'entire_input'] | None = None
    document_types: list[str] = Field(default_factory=list, max_length=12)
    keywords: list[str] = Field(default_factory=list, max_length=12)
    association_document_types: list[str] | None = None
    association_keywords: list[str] | None = None

    @model_validator(mode='after')
    def validate_terms(self):
        for index, terms in enumerate((self.document_types, self.keywords, self.association_document_types, self.association_keywords)):
            if terms is not None and ((not terms and (index >= 2 or self.mode != 'entire_input')) or len(terms) > 12 or len(set(terms)) != len(terms)
                    or any(not t.strip() or len(t) > 100 for t in terms)):
                raise ValueError('packet_record_source_invalid')
        if self.association_keywords and not self.association_document_types:
            raise ValueError('packet_record_association_source_required')
        if self.mode != 'entire_input' and (not self.document_types or not self.keywords):
            raise ValueError('packet_record_source_invalid')
        if self.mode == 'entire_input' and any((self.document_types, self.keywords, self.association_document_types, self.association_keywords)):
            raise ValueError('packet_entire_input_cannot_filter')
        return self


class FieldSelector(ContentModel):
    field_key: str = Field(min_length=1, max_length=100)
    scope: Literal['object', 'related_objects', 'context']
    record_source: RecordSource | None = None

    @model_validator(mode='after')
    def context_source(self):
        if self.record_source is not None and (not self.field_key.strip() or self.scope != 'context'):
            raise ValueError('packet_record_context_selector_invalid')
        return self


class ReferenceRange(ContentModel):
    chunk_id: str = Field(min_length=1, max_length=160)
    unit_id: str = Field(min_length=1, max_length=160)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    page_no: int = Field(ge=1)
    order: int = Field(ge=0)

    @model_validator(mode='after')
    def valid_range(self):
        if self.end <= self.start:
            raise ValueError('reference_scope_range_invalid')
        return self


class ReferenceClause(ContentModel):
    title: str = Field(min_length=1, max_length=500)
    pages: list[int] = Field(min_length=1)
    chunk_ids: list[str] = Field(min_length=1)


class ConfirmedReferenceScope(ContentModel):
    schema_version: Literal['confirmed_reference_scope/v1']
    # The existing document identity owner supplies parse/projection/IR hashes;
    # file identity is pinned as well. The runtime rechecks every member.
    identity: dict
    ranges: list[ReferenceRange] = Field(min_length=1, max_length=10000)
    title: str = Field(min_length=1, max_length=500)
    clauses: list[ReferenceClause] | None = None
    scope_hash: str = Field(pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def valid_scope(self):
        value = self.model_dump()
        if (digest({k:v for k,v in value.items() if k != 'scope_hash'}) != self.scope_hash
                or len({r.chunk_id for r in self.ranges}) != len(self.ranges)):
            raise ValueError('reference_scope_invalid')
        if self.clauses is not None:
            ids = [c for clause in self.clauses for c in clause.chunk_ids]
            pages = {r.chunk_id:r.page_no for r in self.ranges}
            if (len(ids) != len(set(ids)) or set(ids) != set(pages)
                    or any(sorted(set(pages.get(c) for c in clause.chunk_ids)) != clause.pages for clause in self.clauses)):
                raise ValueError('reference_scope_clauses_invalid')
        identity = self.identity
        if (not isinstance(identity.get('exact'), dict)
                or any(not identity.get(k) for k in ('file_id','file_hash','document_ir_hash','projection_identity_hash','projection_hash'))
                or any(not identity['exact'].get(k) for k in ('doc_id','active_parse_run_id','active_projection_id'))):
            raise ValueError('reference_scope_identity_required')
        return self


class ReferenceSelector(ContentModel):
    doc_id: str = Field(min_length=1, max_length=160)
    section_path: list[str] | None = None
    confirmed_scope: ConfirmedReferenceScope | None = None

    @model_validator(mode='after')
    def validate_path(self):
        if not self.doc_id.strip() or self.section_path == [] or any(not p.strip() for p in self.section_path or []):
            raise ValueError('packet_reference_selector_invalid')
        if self.confirmed_scope and (self.section_path is not None
                or self.confirmed_scope.identity['exact']['doc_id'] != self.doc_id):
            raise ValueError('reference_scope_selector_invalid')
        return self


class InputScope(ContentModel):
    complete_object: bool
    fields: list[FieldSelector] | None = None


class BasisRequirement(ContentModel):
    all_of: list[Literal['object_original', 'reference_original', 'local_rule_original']]
    any_of: list[Literal['object_original', 'reference_original', 'local_rule_original']] | None = None

    @model_validator(mode='after')
    def validate_roles(self):
        if not self.all_of or any(len(v) != len(set(v)) for v in (self.all_of, self.any_of or [])):
            raise ValueError('packet_basis_policy_invalid')
        if self.any_of == []:
            raise ValueError('packet_basis_policy_invalid')
        return self


class BasisPolicy(ContentModel):
    issue: BasisRequirement
    no_concern: BasisRequirement
    not_applicable: BasisRequirement
    out_of_scope: BasisRequirement

    @model_validator(mode='after')
    def object_required(self):
        if any('object_original' not in getattr(self, code).all_of for code in
               ('issue', 'no_concern', 'not_applicable', 'out_of_scope')):
            raise ValueError('packet_policy_object_required')
        if (not {'reference_original', 'local_rule_original'} & set(self.issue.all_of)
                and (not self.issue.any_of or 'object_original' in self.issue.any_of)):
            raise ValueError('packet_policy_issue_basis_required')
        return self


class RuleLocator(ContentModel):
    path: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text_hash: str = Field(pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def validate_range(self):
        path = PurePosixPath(self.path)
        if path.is_absolute() or '..' in path.parts or '\\' in self.path or self.end <= self.start:
            raise ValueError('packet_rule_locator_invalid')
        return self


class LocalRule(ContentModel):
    rule_id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_.-]{0,99}$')
    label: str = Field(min_length=1)
    text: str = Field(min_length=1)
    check_ids: list[str] = Field(min_length=1)
    source_locator: RuleLocator

    @model_validator(mode='after')
    def validate_original(self):
        if (hashlib.sha256(self.text.encode()).hexdigest() != self.source_locator.text_hash
                or self.source_locator.end - self.source_locator.start != len(self.text)
                or len(self.check_ids) != len(set(self.check_ids))):
            raise ValueError('packet_rule_original_invalid')
        return self


class ObjectScope(ContentModel):
    mode: Literal['scope_first/v1']
    text: str = Field(min_length=1)
    source_locator: RuleLocator
    check_ids: list[str] = Field(min_length=1)
    input_scope: Literal['object_original_rows']

    @model_validator(mode='after')
    def original(self):
        if (not self.text.strip() or len(self.check_ids) != len(set(self.check_ids))
                or self.source_locator.text_hash != hashlib.sha256(self.text.encode()).hexdigest()
                or self.source_locator.end - self.source_locator.start != len(self.text)):
            raise ValueError('object_scope_original_invalid')
        return self


SCOPE_KEY = '_object_scope'


def validate_object_scope(version):
    """One explicit original, covering every check. No implicit title/focus scope."""
    cfg = object_value(version, 'skill_config')
    if 'object_scope' not in cfg:
        return None
    scope = ObjectScope.model_validate(cfg['object_scope']).model_dump()
    from app.services.check_items_contract import declaration, PER_OBJECT_MARKER
    contract = declaration(version)
    meta = object_value(version, 'authoring_meta')
    if (version.get('runtime_mode') != 'deep_agent' or version.get('execution_protocol') != 'tool_runtime_v1'
            or meta.get('evidence_required', version.get('evidence_required')) is not True
            or cfg.get('record_reading_contract') != PER_OBJECT_MARKER or contract is None):
        raise ValueError('object_scope_requires_per_object_runtime')
    if set(scope['check_ids']) != {c['check_id'] for c in contract['checks']}:
        raise ValueError('object_scope_all_checks_required')
    loc = scope['source_locator']
    if loc['path'] == 'logic_notes':
        original = version.get('logic_notes')
    else:
        # Only version bundle originals, never arbitrary host paths.
        if any(p.startswith('.') or p == 'secrets' for p in PurePosixPath(loc['path']).parts):
            raise ValueError('object_scope_source_invalid')
        original = next((f['content'] for f in version.get('bundle_files', [])
                         if f.get('path') == loc['path']), None)
        if original is None and version.get('bundle_root_path'):
            from pathlib import Path
            root = Path(version['bundle_root_path']).resolve()
            path = (root / loc['path']).resolve()
            if not path.is_relative_to(root):
                raise ValueError('object_scope_source_invalid')
            original = path.read_text() if path.is_file() else None
    if not isinstance(original, str) or original[loc['start']:loc['end']] != scope['text']:
        raise ValueError('object_scope_source_mismatch')
    return scope


def freeze_object_scope(version, *, run_id, content_hash):
    scope = validate_object_scope(version)
    if scope is None:
        return None
    if not run_id or not content_hash or not version.get('skill_version_id'):
        raise ValueError('object_scope_identity_required')
    frozen = dict(run_id=run_id, skill_version_id=version['skill_version_id'],
                  content_hash=content_hash, declaration=deepcopy(scope))
    frozen['snapshot_hash'] = digest(frozen)
    return frozen


def validate_scope_snapshot(snapshot, *, run_id, version_id, content_hash):
    if (not isinstance(snapshot, dict) or snapshot.get('run_id') != run_id
            or snapshot.get('skill_version_id') != version_id or snapshot.get('content_hash') != content_hash
            or digest({k:v for k,v in snapshot.items() if k != 'snapshot_hash'}) != snapshot.get('snapshot_hash')):
        raise ValueError('object_scope_snapshot_invalid')
    ObjectScope.model_validate(snapshot['declaration'])


class PacketCheckFields(ContentModel):
    local_instructions: str | None = None
    focus_fields: list[FieldSelector] | None = None
    references: list[ReferenceSelector] | None = None
    local_rule_ids: list[str] | None = None
    aspects: list[str] | None = None
    input_scope: InputScope | None = None
    basis_policy: BasisPolicy | None = None


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode()).hexdigest()


def object_value(version, name):
    raw = version.get(name, version.get(name + '_json'))
    return (json.loads(raw) if isinstance(raw, str) else raw) or {}


def packet_enabled(version):
    cfg = object_value(version, 'skill_config')
    plan = cfg.get('material_plan')
    material = plan.get('fact_preparation') if isinstance(plan, dict) else None
    has_plan = isinstance(material, dict) and 'calculation_plan' in material
    if 'packet_execution' not in cfg:
        if has_plan:
            raise ValueError('packet_fixed_calculation_v2_required')
        return False
    execution = PacketExecution.model_validate(cfg['packet_execution'])
    if has_plan != (execution.object_unit == 'calculation_segment'):
        raise ValueError('packet_fixed_calculation_object_unit_mismatch')
    return True


def validate_check_content(check):
    """Validate optional content without changing v1 roles or inventing defaults."""
    content = PacketCheckFields.model_validate({k: check[k] for k in CHECK_FIELDS if k in check}).model_dump()
    for key in ('local_rule_ids', 'aspects'):
        values = content.get(key) or []
        if any(not v.strip() for v in values) or len(values) != len(set(values)):
            raise ValueError('packet_check_content_invalid')
    return content


def validate_packet_declaration(version, *, field_catalog=None, authorized_doc_ids=None, validate_lookup_declarations=True):
    if not packet_enabled(version):
        return None
    from app.services.check_items_contract import declaration
    cfg = object_value(version, 'skill_config')
    contract = declaration(version)
    meta = object_value(version, 'authoring_meta')
    if (version.get('runtime_mode') != 'deep_agent' or version.get('execution_protocol') != 'tool_runtime_v1'
            or meta.get('evidence_required', version.get('evidence_required')) is not True):
        raise ValueError('packet_requires_evidence_tool_runtime')
    if contract is None or contract.get('schema_version') != 'check_items/v1':
        raise ValueError('packet_check_items_v1_required')
    # Bindings contain ids, not trustworthy effects. Until the packet executor
    # can authorize a read-only operation set, reject all managed operations.
    if cfg.get('external_operations') or version.get('external_operations'):
        raise ValueError('packet_external_operations_not_supported')
    tools = version.get('tool_runtime_tools', version.get('tool_runtime_tools_json')) or []
    tools = json.loads(tools) if isinstance(tools, str) else tools
    names = tools.get('enabled_tools', []) if isinstance(tools, dict) else tools
    if any(n in ('write_external_data', 'run_skill', 'run_workflow') for n in names):
        raise ValueError('packet_external_write_not_allowed')
    shared = cfg.get('shared_instructions')
    if shared is not None and not isinstance(shared, str):
        raise ValueError('packet_shared_instructions_invalid')
    raw_rules = cfg.get('local_rules', [])
    if not isinstance(raw_rules, list):
        raise ValueError('packet_local_rules_invalid')
    rules = [LocalRule.model_validate(r).model_dump() for r in raw_rules]
    rule_map = {r['rule_id']: r for r in rules}
    check_ids = {c['check_id'] for c in contract['checks']}
    if len(rules) != len(rule_map) or any(not set(r['check_ids']) <= check_ids for r in rules):
        raise ValueError('packet_rule_association_invalid')
    for check in contract['checks']:
        if set(check) - {'check_id', 'label', 'instruction', 'source_quote', 'assessed_basis_roles',
                         'scope_basis_roles', 'no_concern_basis_roles', *CHECK_FIELDS}:
            raise ValueError('packet_check_fields_invalid')
        content = validate_check_content(check)
        if not isinstance(check.get('source_quote'), str) or not check['source_quote'].strip():
            raise ValueError('packet_source_quote_required')
        if content.get('input_scope') is None:
            raise ValueError('packet_input_scope_required')
        for rid in content.get('local_rule_ids') or []:
            if rid not in rule_map or check['check_id'] not in rule_map[rid]['check_ids']:
                raise ValueError('packet_rule_association_invalid')
        # Pending policy/associations are content, never an evidence grant. PR1
        # freezes them; require_packet_executor prevents all consumption.
        selectors = (content.get('focus_fields') or []) + (content['input_scope'].get('fields') or [])
        if cfg['packet_execution']['mode'] != 'per_check_packet/v2' and any(
                r.get('confirmed_scope') is not None for r in content.get('references') or []):
            raise ValueError('reference_scope_requires_packet_v2')
        if cfg['packet_execution']['mode'] != 'per_check_packet/v2' and any(
                (s.get('record_source') or {}).get('mode') == 'entire_input' for s in selectors):
            raise ValueError('packet_entire_input_requires_v2')
        if any(s.get('record_source') for s in content.get('focus_fields') or []):
            raise ValueError('packet_record_context_input_scope_required')
        if any(s.get('record_source') for s in selectors) and contract['object_collection'] not in ('medication_entries', 'record_source_rows'):
            raise ValueError('packet_record_context_requires_record_adapter')
        if field_catalog is not None:
            for selector in selectors:
                if selector['field_key'] not in field_catalog.get(selector['scope'], ()):
                    raise ValueError('packet_selector_unknown')
        if authorized_doc_ids is not None:
            if any(r['doc_id'] not in authorized_doc_ids for r in content.get('references') or []):
                raise ValueError('packet_reference_outside_scope')
    from app.services.packet_v2_contract import enabled, validate
    if enabled(version):
        validate(version, contract, validate_lookup_declarations=validate_lookup_declarations)
    elif contract['object_collection'] == 'record_source_rows':
        raise ValueError('record_source_rows_requires_packet_v2')
    return deepcopy(contract)


def reject_external_packet_options(options):
    if isinstance(options, dict):
        owned = {INTERNAL_KEY, 'packet_execution', SCOPE_KEY, 'object_scope', '_packet_v2_preparation',
            '_packet_v2_stop_reason', '_packet_v2_blocked', '_packet_v2_plan', '_packet_fixed_coverage',
            '_packet_run_input_hash'}
        if owned.intersection(options):
            raise ValueError('packet_options_host_owned')
        for value in options.values():
            reject_external_packet_options(value)
    elif isinstance(options, (list, tuple)):
        for value in options:
            reject_external_packet_options(value)


def freeze_packet_version(version, *, run_id, references=(), field_catalog=None, content_hash, route_identity=None,
                          compact_coverage=False, validate_lookup_declarations=True):
    """The host supplies ACL-checked identities/catalog and the existing fingerprint."""
    if not packet_enabled(version):
        return None
    references = deepcopy(list(references))
    catalog = deepcopy(field_catalog or {})
    contract = validate_packet_declaration(version, field_catalog=catalog,
        authorized_doc_ids={r['doc_id'] for r in references}, validate_lookup_declarations=validate_lookup_declarations)
    cfg = object_value(version, 'skill_config')
    if not run_id or not version.get('skill_version_id') or not content_hash:
        raise ValueError('packet_version_identity_required')
    from app.services.result_display import display_for
    snapshot = dict(mode=MODE, packet_spec_version=1, execution_available=True,
        run_id=run_id, skill_version_id=version['skill_version_id'], content_hash=content_hash,
        skill_id=version.get('skill_id'),
        business_content={k: deepcopy(version[k]) for k in
            ('logic_notes', 'clinical_intent', 'system_prompt', 'prompt_template') if k in version},
        packet_spec=deepcopy(cfg['packet_execution']), shared_instructions=cfg.get('shared_instructions'),
        local_rules=deepcopy(cfg.get('local_rules', [])), object_scope=deepcopy(cfg.get('object_scope')), checks=contract['checks'],
        display=display_for(contract),
        object_collection=contract['object_collection'], input_schema=deepcopy(object_value(version, 'input_schema')),
        field_catalog=catalog, references=references, limits=dict(max_checks=100, max_pairs=10000))
    from app.services.packet_v2_contract import enabled, validate, MODE as V2
    if enabled(version):
        if not route_identity:
            raise ValueError('packet_frozen_route_required')
        if not route_identity.get('capacity_contract'):
            raise ValueError('packet_approved_route_capacity_required')
        snapshot.update(mode=V2, packet_spec_version=2, source_rows=deepcopy(contract['source_rows']),
            output_contract='packet-answer/v2',
            route_identity={k:deepcopy(v) for k,v in route_identity.items() if k != 'capacity_contract'},
            capacity_contract=deepcopy(route_identity['capacity_contract']),
            **validate(version, contract, validate_lookup_declarations=validate_lookup_declarations))
        from app.services.packet_v2_contract import validate_bridge_approval
        validate_bridge_approval(version, snapshot['runtime_config'], snapshot['route_identity'], snapshot['capacity_contract'])
        from app.services.packet_v2_contract import (
            ANSWER_REASON_POLICY, ANSWER_SCOPE_POLICY, CITATION_ROLE_POLICY, INPUT_PROJECTION,
            OUTPUT_PARSE_POLICY, freeze_tokenizer,
        )
        snapshot['answer_scope_policy'] = ANSWER_SCOPE_POLICY
        snapshot['input_projection'] = INPUT_PROJECTION
        snapshot['citation_role_policy'] = CITATION_ROLE_POLICY
        snapshot['output_parse_policy'] = OUTPUT_PARSE_POLICY
        if compact_coverage:
            snapshot['coverage_projection'] = SOURCE_ENUMERATION_SUMMARY
        snapshot['reason_before_label'] = True
        snapshot['answer_reason_policy'] = ANSWER_REASON_POLICY
        from app.services.packet_narrative_preparation import REQUEST_CONTRACT
        snapshot['narrative_request_contract'] = REQUEST_CONTRACT
        from app.services.packet_v2_background import ENCODING
        snapshot['background_encoding'] = ENCODING
        snapshot['tokenizer_artifact'] = freeze_tokenizer(version, snapshot['runtime_config'])
        from app.services.patient_record_snapshots import source_field_projection
        source_types = {typ for selection in snapshot['source_rows']['selections'] for typ in selection['data_types']}
        source_types.update(typ for source_set in snapshot['fact_preparation']['source_sets'] for typ in source_set['data_types'])
        source_fields = source_field_projection(source_types)
        if source_fields is not None:
            snapshot['source_field_projection'] = source_fields
        from app.services.packet_v2_contract import extract_profile
        snapshot['extract_profile'] = extract_profile(snapshot)
        if snapshot['fact_preparation'].get('classifications'):
            from app.services.packet_classification_preparation import POLICY as CLASSIFICATION_POLICY, NAME_INFERENCE_CONTRACT
            snapshot['classification_policy'] = CLASSIFICATION_POLICY
            snapshot['classification_request_contract'] = NAME_INFERENCE_CONTRACT
            from app.services.packet_classification_sources import TARGET_LABEL_MATCHING_KEY, TARGET_LABEL_MATCHING_POLICIES
            marker = object_value(version, 'authoring_meta').get(TARGET_LABEL_MATCHING_KEY)
            if marker is not None and any(d.get('purpose') == 'target' for d in snapshot['fact_preparation']['classifications']):
                if marker not in TARGET_LABEL_MATCHING_POLICIES:
                    raise ValueError('target_label_matching_policy_invalid')
                snapshot[TARGET_LABEL_MATCHING_KEY] = marker
            from app.services.packet_classification_preparation import PAGE_PROJECTION
            from app.services.patient_record_snapshots import classification_date_bindings
            snapshot['classification_projection'] = dict(schema_version=PAGE_PROJECTION, **classification_date_bindings())
        if ((snapshot.get('background_selection') or {}).get('mode') == 'author_relevant'
                and snapshot['background_selection']['candidate_source_set_refs']):
            from app.services.packet_v2_contract import selection_profile
            snapshot['selection_profile'] = selection_profile(snapshot)
    snapshot['packet_spec_hash'] = digest({k: v for k, v in snapshot.items() if k != 'run_id'})
    snapshot['snapshot_hash'] = digest(snapshot)
    return snapshot


def validate_packet_snapshot(snapshot, *, run_id, version_id):
    if (not isinstance(snapshot, dict) or snapshot.get('run_id') != run_id
            or snapshot.get('skill_version_id') != version_id
            or digest({k: v for k, v in snapshot.items() if k != 'snapshot_hash'}) != snapshot.get('snapshot_hash')
            or digest({k: v for k, v in snapshot.items() if k not in ('run_id', 'packet_spec_hash', 'snapshot_hash')}) != snapshot.get('packet_spec_hash')):
        raise ValueError('packet_snapshot_identity_invalid')
    if snapshot.get('mode') == 'per_check_packet/v2' and not snapshot.get('capacity_contract'):
        raise ValueError('packet_capacity_snapshot_required')
    if ('coverage_projection' in snapshot and (snapshot.get('mode') != 'per_check_packet/v2'
            or snapshot['coverage_projection'] != SOURCE_ENUMERATION_SUMMARY)):
        raise ValueError('packet_coverage_projection_invalid')
    spec = snapshot.get('packet_spec') or {}
    prep = snapshot.get('fact_preparation') or {}
    if ('calculation_plan' in prep) != (spec.get('object_unit') == 'calculation_segment'):
        raise ValueError('packet_fixed_calculation_object_unit_mismatch')
    calculation = prep.get('calculation_plan')
    if 'calculation_plan' in prep and (snapshot.get('mode') != 'per_check_packet/v2'
            or snapshot.get('object_collection') != 'record_source_rows'
            or not isinstance(calculation, dict)
            or calculation.get('schema_version') != 'fixed_calculation/v1'):
        raise ValueError('packet_fixed_calculation_snapshot_invalid')
    if calculation:
        from app.services.packet_fixed_calculation import validate_narrative_selectors
        validate_narrative_selectors(snapshot['checks'])
    if 'source_field_projection' in snapshot:
        from app.services.packet_source_fields import validate_projection
        validate_projection(snapshot['source_field_projection'])


def public_packet_snapshot(snapshot):
    if snapshot is None:
        return None
    return dict(mode=snapshot['mode'], execution_available=packet_executor_available(), packet_spec_version=snapshot['packet_spec_version'],
        packet_spec_hash=snapshot['packet_spec_hash'], limits=deepcopy(snapshot['limits']),
        checks=[dict(check_id=c['check_id'], label=c['label']) for c in snapshot['checks']])


def packet_executor_available():
    from app.services.per_check_packet_service import executor_available
    return executor_available()


def require_packet_executor(options):
    # Activation is exclusively the persisted run snapshot, never a live draft.
    if isinstance(options, dict) and INTERNAL_KEY in options:
        if not packet_executor_available():
            raise ValueError('packet_executor_not_available')
        frozen=options[INTERNAL_KEY]
        validate_packet_snapshot(frozen,run_id=frozen.get('run_id'),version_id=frozen.get('skill_version_id'))
        if frozen.get('object_collection') not in ('table_objects','medication_entries','record_source_rows'):
            raise ValueError('packet_input_adapter_not_available')
        if frozen.get('mode') != 'per_check_packet/v2' and any(c.get('local_rule_ids') or c.get('basis_policy') for c in frozen['checks']):
            raise ValueError('packet_pr4_policy_not_available')


def preview_packet_declaration(version):
    """Read-only content preview, including gaps; never claims input delivery."""
    cfg = object_value(version, 'skill_config')
    contract = object_value(version, 'output_schema').get('result_contract') or {}
    checks = contract.get('checks') or []
    gaps = []
    if not packet_enabled(version):
        gaps.append('packet_not_declared')
    if contract.get('schema_version') != 'check_items/v1':
        gaps.append('check_items_v1_required')
    for check in checks:
        for field in ('source_quote', 'input_scope'):
            if not check.get(field):
                gaps.append(check.get('check_id', '') + ':' + field + '_required')
    return dict(mode=MODE, execution_available=packet_executor_available(), structural_only=True, input_delivery='not_prepared',
        shared_instructions=deepcopy(cfg.get('shared_instructions')), local_rules=deepcopy(cfg.get('local_rules', [])),
        checks=deepcopy(checks), gaps=gaps, declaration_hash=digest(dict(config=cfg, contract=contract)))
