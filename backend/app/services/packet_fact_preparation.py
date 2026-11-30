"""Finite, source-bound material operations. No expressions or business rules.

Selection prepares material; it never changes the result-contract denominator.
Unknown fields stay in the candidate set and prevent a uniqueness proof.
"""
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import math
from typing import Literal

from pydantic import Field, model_validator

from app.services.fixed_calculation import CalculationPlan
from app.services.per_check_packet_contract import ContentModel, RuleLocator, FieldSelector, ReferenceSelector, digest

Scalar = str | int | float | bool


class ValueSet(ContentModel):
    values: list[Scalar] = Field(min_length=1)
    # Optional confirmed vocabulary distinguishes a known nonmember from an
    # unrecognized value. Both sets are positive exact-value declarations.
    known_values: list[Scalar] | None = None
    aliases: dict[str, Scalar] = Field(default_factory=dict)
    confirmed: Literal[True]
    source_locator: RuleLocator

    @model_validator(mode='after')
    def exact(self):
        if (len({digest(v) for v in self.values}) != len(self.values)
                or any(digest(v) not in {digest(x) for x in (self.known_values or self.values)} for v in self.aliases.values())
                or any(not k.strip() for k in self.aliases)):
            raise ValueError('packet_value_set_invalid')
        if self.known_values is not None and (len({digest(v) for v in self.known_values}) != len(self.known_values)
                or not {digest(v) for v in self.values} <= {digest(v) for v in self.known_values}):
            raise ValueError('packet_known_value_set_invalid')
        if any(isinstance(v, float) and not math.isfinite(v) for v in [*self.values, *(self.known_values or []), *self.aliases.values()]):
            raise ValueError('packet_value_set_nonfinite')
        return self


class RowSelection(ContentModel):
    data_types: list[str] = Field(min_length=1)
    name_field: str | None = None
    exact_names: ValueSet | None = None
    field_value_sets: dict[str, ValueSet] = Field(default_factory=dict)
    source_locator: RuleLocator
    raw_projection: dict | None = None

    @model_validator(mode='after')
    def selection(self):
        if (len(set(self.data_types)) != len(self.data_types)
                or any(not t.strip() for t in self.data_types)
                or self.exact_names is not None and not self.name_field):
            raise ValueError('packet_source_selection_invalid')
        if self.raw_projection is not None:
            from app.services.record_source_raw_entries import validate_projection
            validate_projection(self.raw_projection)
            if self.name_field != 'entry_text' or not set(self.data_types) <= {
                    t for s in self.raw_projection['selectors'] for t in s['data_types']}:
                raise ValueError('packet_raw_projection_binding_invalid')
        if 'PDF_TEXT_ENTRY' in self.data_types:
            from app.services.patient_record_pdf_text_entries import declared_document_types
            declared_document_types(dict(selections=[self.model_dump()]))
        return self


class PdfTableMapping(ContentModel):
    version: str = Field(min_length=1)
    document_types: list[str] = Field(min_length=1)
    field_bindings: dict[str, list[list[str]]]
    header_labels: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def mapping(self):
        from app.services.patient_record_pdf_source_rows import validate_mappings
        validate_mappings([self.model_dump()])
        if len(self.document_types) != len(set(self.document_types)):
            raise ValueError('pdf_table_mapping_invalid')
        return self


class SourceRows(ContentModel):
    selections: list[RowSelection] = Field(min_length=1)
    pdf_tables: list[PdfTableMapping] | None = None

    @model_validator(mode='after')
    def unique(self):
        types = [t for s in self.selections for t in s.data_types]
        if len(types) != len(set(types)):
            raise ValueError('packet_source_types_duplicate')
        if self.pdf_tables is not None:
            from app.services.patient_record_pdf_source_rows import validate_mappings
            validate_mappings([m.model_dump() for m in self.pdf_tables])
        if 'PDF_TABLE_ROW' in types:
            if not self.pdf_tables:
                raise ValueError('pdf_table_mapping_required')
            pdf = next(s for s in self.selections if 'PDF_TABLE_ROW' in s.data_types)
            if any(v.known_values is None for v in [*pdf.field_value_sets.values(), *([pdf.exact_names] if pdf.exact_names else [])]):
                raise ValueError('pdf_open_vocabulary_required')
        return self


class SourceSet(ContentModel):
    id: str = Field(min_length=1)
    record_source: Literal['source_rows']
    data_types: list[str] = Field(min_length=1)
    name_field: str | None = None
    display_label: str | None = None
    exact_names_ref: str | None = None
    field_value_sets: dict[str, str] = Field(default_factory=dict)
    unresolved_policy: Literal['retain_as_unknown']
    member_identity_fields: list[str] = Field(min_length=1)
    association_fields: list[str] = Field(min_length=1)
    source_locator: RuleLocator


class Operand(ContentModel):
    kind: Literal['verified_field', 'confirmed_parameter', 'host_summary']
    field: str | None = None
    parameter_ref: str | None = None
    calculation_ref: str | None = None
    unit: str | None = None
    time_role: str | None = None

    @model_validator(mode='after')
    def binding(self):
        expected = dict(verified_field='field', confirmed_parameter='parameter_ref', host_summary='calculation_ref')[self.kind]
        if not getattr(self, expected) or any(getattr(self, k) is not None for k in
                {'field', 'parameter_ref', 'calculation_ref'} - {expected}):
            raise ValueError('packet_operand_binding_invalid')
        return self


class Parameter(ContentModel):
    value: Scalar | dict[str, Scalar]
    unit: str | None = None
    time_role: str | None = None
    confirmed: Literal[True]
    source_locator: RuleLocator

    @model_validator(mode='after')
    def finite(self):
        values = self.value.values() if isinstance(self.value, dict) else [self.value]
        if any(isinstance(v, float) and not math.isfinite(v) for v in values):
            raise ValueError('packet_parameter_nonfinite')
        return self


class Calculation(ContentModel):
    id: str = Field(min_length=1)
    operation: Literal['count', 'distinct', 'min', 'max', 'date_difference', 'multiply', 'divide', 'unit_conversion', 'table_lookup', 'compare']
    source_set_ref: str
    operands: list[Operand]
    check_ids: list[str] = Field(min_length=1)
    unit: str | None = None
    time_role: str
    comparison: Literal['lt', 'le', 'eq', 'ge', 'gt'] | None = None
    window_ref: str | None = None
    source_locator: RuleLocator


SHAPES = ('verified_single_member', 'verified_multiple_dates', 'verified_same_date_repeat_members', 'undetermined')


class ScopeAnnotation(ContentModel):
    operation: Literal['verified_event_shape/v1']
    source_set_ref: str
    date_field: str
    date_role: str
    required_fields: list[str] = Field(min_length=1)
    repeat_member_field: str | None = None
    repeat_member_set_ref: str | None = None
    display_labels: dict[str, str]
    excluded_check_ids_by_shape: dict[str, list[str]]
    confirmed: Literal[True]
    source_locator: RuleLocator

    @model_validator(mode='after')
    def shape_mapping(self):
        if (set(self.display_labels) - set(SHAPES) or set(self.excluded_check_ids_by_shape) - set(SHAPES[:-1])
                or bool(self.repeat_member_field) != bool(self.repeat_member_set_ref)):
            raise ValueError('packet_scope_mapping_invalid')
        return self


class FullDocumentSource(ContentModel):
    """v2 full-document scope; keywords are optional and never select units."""
    mode: Literal['all_hits'] = 'all_hits'
    document_types: list[str] = Field(min_length=1, max_length=12)
    keywords: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode='after')
    def terms(self):
        for terms in (self.document_types,self.keywords):
            if len(set(terms))!=len(terms) or any(not t.strip() or len(t)>100 for t in terms):
                raise ValueError('packet_record_source_invalid')
        return self


class FullDocumentSelector(FieldSelector):
    record_source: FullDocumentSource


class Column(ContentModel):
    id: str = Field(min_length=1)
    purpose: str = Field(min_length=1)
    preserve: list[str] = Field(min_length=1)
    check_ids: list[str] = Field(min_length=1)
    selector: dict = Field(default_factory=lambda: dict(field_key='entire_input', scope='context', record_source=dict(mode='entire_input')))
    reading_scope: Literal['entire_input', 'document_types'] = 'entire_input'
    required: Literal[True] = True
    source_locator: RuleLocator

    @model_validator(mode='after')
    def content(self):
        if not self.id.strip() or not self.purpose.strip() or len(set(self.check_ids)) != len(self.check_ids) or any(not value.strip() for value in self.preserve):
            raise ValueError('packet_column_content_invalid')
        return self


class ClassificationSourceLookup(ContentModel):
    tool_name: Literal['read_drug_label']
    field_bindings: dict[str, str]
    sections: list[str] = Field(min_length=1, max_length=10)
    context_fields: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def capability(self):
        from app.services.tool_runtime.reference_data_tools import SCHEMAS
        schema = SCHEMAS[self.tool_name]['function']['parameters']
        allowed = set(schema['properties']) - {'sections'}
        if (not set(schema['required']) <= set(self.field_bindings)
                or not set(self.field_bindings) <= allowed
                or any(not k.strip() or not v.strip() for k,v in self.field_bindings.items())
                or any(len(values) != len(set(values)) or any(not v.strip() for v in values)
                    for values in (self.sections,self.context_fields))):
            raise ValueError('classification_source_lookup_invalid')
        return self


class TargetClassBinding(ContentModel):
    author_quote: str = Field(min_length=1)
    source_rows_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    source_ids: list[str] = Field(min_length=1)
    source_data_types: dict[str,list[str]]


class Classification(ContentModel):
    id: str = Field(min_length=1)
    class_name: str = Field(min_length=1)
    definition: str = Field(min_length=1)
    source_set_refs: list[str] = Field(min_length=1)
    identity_fields: list[str] = Field(min_length=1)
    check_ids: list[str] = Field(min_length=1)
    confirmed: Literal[True]
    source_locator: RuleLocator
    guideline_locators: list[ReferenceSelector]
    source_lookup: ClassificationSourceLookup
    purpose: Literal['target'] | None = None
    target_binding: TargetClassBinding | None = None
    definition_basis: Literal['drug_label'] | None = None

    @model_validator(mode='after')
    def declaration(self):
        if (any(not value.strip() for value in (self.id,self.class_name,self.definition))
                or any(len(values) != len(set(values)) or any(not v.strip() for v in values)
                    for values in (self.source_set_refs,self.identity_fields,self.check_ids))):
            raise ValueError('classification_declaration_invalid')
        if (self.definition_basis is None and not self.guideline_locators
                or self.definition_basis=='drug_label' and (self.guideline_locators or self.source_lookup.tool_name!='read_drug_label')):
            raise ValueError('classification_definition_basis_invalid')
        if ((self.purpose=='target') != (self.target_binding is not None)
                or self.target_binding and (self.target_binding.author_quote not in self.definition
                    or any(not value.strip() for value in self.target_binding.source_ids)
                    or len(set(self.target_binding.source_ids)) != len(self.target_binding.source_ids)
                    or set(self.target_binding.source_ids)!=set(self.target_binding.source_data_types)
                    or any(not types or any(not t.strip() for t in types) or len(types)!=len(set(types)) for types in self.target_binding.source_data_types.values())
                    or len([t for types in self.target_binding.source_data_types.values() for t in types]) != len({t for types in self.target_binding.source_data_types.values() for t in types}))):
            raise ValueError('classification_target_binding_invalid')
        return self


class ReferenceLookup(ContentModel):
    """Author-declared standard source: look each object up in a reference package.

    The adapter owns identity matching, delivery and receipts; this declaration
    only names it, the object fields it reads and the sections delivered.
    """
    id: str = Field(min_length=1, max_length=200)
    adapter: str = Field(min_length=1, max_length=100)
    matching_policy: Literal['exact/v1', 'source_unbound/v1']
    field_bindings: dict[str, str] = Field(max_length=10)
    sections: list[str] = Field(min_length=1, max_length=10)
    check_ids: list[str] = Field(min_length=1)
    # Checks whose only standard is this lookup: an unavailable entry blocks
    # the pair without a model call; combined checks still go to the model.
    standalone_check_ids: list[str] = Field(default_factory=list)
    source_locator: RuleLocator

    @model_validator(mode='after')
    def declaration(self):
        if ((self.matching_policy == 'exact/v1') != bool(self.field_bindings)
                or any(not k.strip() or not v.strip() for k, v in self.field_bindings.items())
                or any(len(values) != len(set(values)) or any(not v.strip() or len(v) > 100 for v in values)
                       for values in (self.sections, self.check_ids))
                or not set(self.standalone_check_ids) <= set(self.check_ids)
                or len(set(self.standalone_check_ids)) != len(self.standalone_check_ids)):
            raise ValueError('reference_lookup_declaration_invalid')
        return self


class FactPreparation(ContentModel):
    schema_version: Literal['fact_preparation/v1']
    value_sets: dict[str, ValueSet] = Field(default_factory=dict)
    parameters: dict[str, Parameter] = Field(default_factory=dict)
    source_sets: list[SourceSet] = Field(default_factory=list)
    columns: list[Column] = Field(default_factory=list)
    calculations: list[Calculation] = Field(default_factory=list)
    scope_annotation: ScopeAnnotation | None = None
    # Absent on historical declarations and snapshots, including model_dump.
    classifications: list[Classification] | None = None
    target_selection_schema: Literal['target-selection/v2'] | None = None
    calculation_plan: CalculationPlan | None = None
    reference_lookups: list[ReferenceLookup] | None = None

    @model_validator(mode='after')
    def bindings(self):
        sets = {s.id for s in self.source_sets}
        if len(sets) != len(self.source_sets) or len({c.id for c in self.columns}) != len(self.columns):
            raise ValueError('packet_preparation_duplicate_id')
        for s in self.source_sets:
            refs = [*s.field_value_sets.values(), *([s.exact_names_ref] if s.exact_names_ref else [])]
            if any(r not in self.value_sets for r in refs) or s.exact_names_ref and not s.name_field:
                raise ValueError('packet_source_set_binding_invalid')
            if 'PDF_TABLE_ROW' in s.data_types and any(self.value_sets[r].known_values is None for r in refs):
                raise ValueError('pdf_open_vocabulary_required')
        previous = {}
        for c in self.calculations:
            if c.id in previous or c.source_set_ref not in sets or c.window_ref and c.window_ref not in self.parameters:
                raise ValueError('packet_calculation_binding_invalid')
            for o in c.operands:
                if (o.kind == 'confirmed_parameter' and o.parameter_ref not in self.parameters
                        or o.kind == 'host_summary' and o.calculation_ref not in previous):
                    raise ValueError('packet_calculation_operand_invalid')
            arity = dict(count=(0, 1), distinct=(1,), min=(1,), max=(1,), date_difference=(2,),
                         multiply=(2,), divide=(2,), unit_conversion=(2,), table_lookup=(2,), compare=(2,))
            if len(c.operands) not in arity[c.operation] or (c.operation == 'compare') != (c.comparison is not None):
                raise ValueError('packet_calculation_arity_invalid')
            # Comparisons are terminal facts, never predicates in a host rule
            # chain. Lookup tables map source values to numeric facts only.
            if any(o.kind == 'host_summary' and previous[o.calculation_ref] == 'boolean' for o in c.operands):
                raise ValueError('packet_calculation_composition_invalid')
            if c.operation in ('count', 'distinct', 'min', 'max') and any(o.kind != 'verified_field' for o in c.operands):
                raise ValueError('packet_calculation_type_invalid')
            if c.operation == 'date_difference' and any(o.kind == 'host_summary' or
                    o.kind == 'confirmed_parameter' and not isinstance(self.parameters[o.parameter_ref].value, str) for o in c.operands):
                raise ValueError('packet_calculation_type_invalid')
            if c.operation in ('multiply', 'divide', 'unit_conversion', 'compare'):
                for o in c.operands:
                    if o.kind == 'confirmed_parameter':
                        numeric(self.parameters[o.parameter_ref].value)
            if c.operation == 'table_lookup':
                table = c.operands[1]
                if table.kind != 'confirmed_parameter':
                    raise ValueError('packet_calculation_type_invalid')
                value = self.parameters[table.parameter_ref].value
                if not isinstance(value, dict) or not value:
                    raise ValueError('packet_calculation_type_invalid')
                for v in value.values():
                    numeric(v)
            previous[c.id] = 'boolean' if c.operation == 'compare' else 'number'
        s = self.scope_annotation
        if s and (s.source_set_ref not in sets or s.repeat_member_set_ref and s.repeat_member_set_ref not in self.value_sets):
            raise ValueError('packet_scope_binding_invalid')
        if self.classifications is not None:
            if (not self.classifications or len({c.id for c in self.classifications}) != len(self.classifications)
                    or sum(c.purpose=='target' for c in self.classifications)>1
                    or any(not set(c.source_set_refs) <= sets for c in self.classifications if c.purpose!='target')):
                raise ValueError('classification_binding_invalid')
        if self.reference_lookups is not None and (not self.reference_lookups
                or len({r.id for r in self.reference_lookups}) != len(self.reference_lookups)):
            raise ValueError('reference_lookup_declaration_invalid')
        if self.target_selection_schema and not any(c.purpose == 'target' for c in self.classifications or []):
            raise ValueError('target_selection_without_classification')
        if self.columns:
            for c in self.columns:
                selector = (FullDocumentSelector if c.reading_scope=='document_types' else FieldSelector).model_validate(c.selector)
                if selector.scope != 'context' or selector.record_source is None or selector.record_source.mode not in ('all_hits','entire_input'):
                    raise ValueError('packet_column_all_hits_required')
                if c.reading_scope == 'document_types' and not selector.record_source.document_types:
                    raise ValueError('packet_column_document_types_required')
        return self


def canonical(value, values):
    """Exact, type-preserving membership. No trimming, substring or regex."""
    if isinstance(value, str) and value in values.get('aliases', {}):
        value = values['aliases'][value]
    return (value, True) if digest(value) in {digest(v) for v in values['values']} else (value, False)


def selected_fields(fields, spec, value_sets=None):
    """Return included/excluded/unknown; missing fields cannot prove exclusion."""
    value_sets = value_sets or {}
    selectors = dict(spec.get('field_value_sets') or {})
    if spec.get('exact_names_ref'):
        selectors[spec['name_field']] = spec['exact_names_ref']
    if spec.get('exact_names'):
        selectors[spec['name_field']] = spec['exact_names']
    normalized, unknown, mismatched = deepcopy(fields), [], []
    for field, ref in selectors.items():
        values = value_sets[ref] if isinstance(ref, str) else ref
        if (field not in fields or fields[field] is None or fields[field] == ''
                or not isinstance(fields[field], (str, int, float, bool))
                or isinstance(fields[field], float) and not math.isfinite(fields[field])):
            unknown.append(field)
            continue
        normalized[field], matched = canonical(fields[field], values)
        if not matched:
            if values.get('known_values') is not None and digest(normalized[field]) not in {digest(v) for v in values['known_values']}:
                unknown.append(field)
            else:
                mismatched.append(field)
    return ('excluded' if mismatched else 'unknown' if unknown else 'included'), normalized, unknown, mismatched


def iso_date(value):
    if not isinstance(value, str):
        return None
    try:
        # Only an explicit ISO source date; never borrow an execution date.
        return date.fromisoformat(value[:10]).isoformat() if len(value) == 10 or value[10:11] in ('T', ' ') else None
    except ValueError:
        return None


def prepare_sets(rows, spec, *, complete, available_data_types=None):
    result = {}
    for s in spec['source_sets']:
        members, excluded, identities = [], [], {}
        for row in rows:
            if row['data_type'] not in s['data_types']:
                excluded.append(dict(row_id=row['row_id'], reason='source_type_not_selected'))
                continue
            fields = row['raw_fields']
            state, normalized, unknown, mismatched = selected_fields(fields, s, spec['value_sets'])
            if state == 'excluded' and row.get('verified'):
                excluded.append(dict(row_id=row['row_id'], reason='exact_value_not_selected', fields=mismatched))
                continue
            missing_identity = [k for k in s['member_identity_fields'] if row.get(k, fields.get(k)) in (None, '')]
            identity = digest([row.get(k, fields.get(k)) for k in s['member_identity_fields']])
            member = dict(deepcopy(row), fields=normalized, selected=state, unknown_fields=unknown,
                missing_identity_fields=missing_identity, member_identity=identity,
                association=[normalized.get(k) for k in s['association_fields']])
            member['verified'] = bool(row.get('verified') and not missing_identity)
            if identity in identities:
                old = identities[identity]
                if old['fields'] != member['fields'] or old.get('sources') != member.get('sources'):
                    old['verified'] = member['verified'] = False
                    old['identity_conflict'] = member['identity_conflict'] = True
                else:
                    continue
            identities[identity] = member
            members.append(member)
        unavailable = (sorted(set(s['data_types']) - set(available_data_types))
            if available_data_types is not None else [])
        result[s['id']] = dict(spec=deepcopy(s), members=members, excluded=excluded,
            complete=complete and not unavailable)
        if unavailable:
            result[s['id']]['unavailable_data_types'] = unavailable
    return result


def related_members(prepared, obj):
    own_ids = {m['row_id'] for m in obj.get('members', [])}
    own = [m for m in prepared['members'] if m['row_id'] in own_ids]
    if not own:
        return [], True
    groups = [m['association'] for m in own if all(v is not None and v != '' for v in m['association'])]
    peers = [m for m in prepared['members'] if m in own or m['association'] in groups
             or any(all(a is None or a == '' or a == b for a, b in zip(m['association'], group)) for group in groups)]
    uncertain = len(groups) != len(own) or any(m['selected'] != 'included' or not m['verified']
        or any(v is None or v == '' for v in m['association']) for m in peers)
    return peers, uncertain


def event_shape(prepared, obj, annotation, value_sets):
    peers, unresolved = related_members(prepared, obj)
    own_ids = {m['row_id'] for m in obj.get('members', [])}
    own = [m for m in peers if m['row_id'] in own_ids]
    confirmed_groups = [m['association'] for m in own if m['verified'] and m['selected'] == 'included'
        and all(v is not None and v != '' for v in m['association'])]
    known, conflicts = [], []
    for m in peers:
        fields = m['fields']
        day = iso_date(fields.get(annotation['date_field']))
        verified = (m['verified'] and m['selected'] == 'included' and day is not None
            and m['association'] in confirmed_groups and all(v is not None and v != '' for v in m['association'])
            and all(k in fields and fields[k] is not None and fields[k] != '' for k in annotation['required_fields']))
        if verified:
            known.append((m, day))
        else:
            unresolved = True
        if m.get('identity_conflict'):
            conflicts.append(m['row_id'])
    dates = sorted({day for _, day in known})
    repeats = {}
    for m, day in known:
        ref = annotation.get('repeat_member_set_ref')
        if ref and canonical(m['fields'].get(annotation['repeat_member_field']), value_sets[ref])[1]:
            repeats.setdefault(day, []).append(m['row_id'])
    shape, witnesses = 'undetermined', []
    # Positive witnesses prove at least multiple even when unrelated rows remain unknown.
    if len(dates) >= 2:
        shape, witnesses = 'verified_multiple_dates', [next(m['row_id'] for m, d in known if d == day) for day in dates[:2]]
    elif any(len(set(ids)) >= 2 for ids in repeats.values()):
        shape = 'verified_same_date_repeat_members'
        witnesses = next(list(dict.fromkeys(ids))[:2] for ids in repeats.values() if len(set(ids)) >= 2)
    elif prepared['complete'] and not unresolved and len(peers) == len(known) == 1:
        shape, witnesses = 'verified_single_member', [known[0][0]['row_id']]
    if not own or len(confirmed_groups) != len(own):
        # Independent peer facts survive, but an unverified target cannot
        # inherit their membership in this evaluation unit.
        shape, witnesses, unresolved = 'undetermined', [], True
    body = dict(operation=annotation['operation'], object_id=obj['object_id'], shape=shape,
        display_label=annotation['display_labels'].get(shape, shape), date_role=annotation['date_role'],
        source_dates=dates, distinct_original_rows=len(peers), unresolved_peer=unresolved,
        enumeration_complete=prepared['complete'], witness_rows=witnesses, conflicts=conflicts,
        source_locator=annotation['source_locator'], member_evidence=deepcopy(peers),
        excluded_check_ids=deepcopy(annotation['excluded_check_ids_by_shape'].get(shape, [])))
    body['proof_hash'] = digest(body)
    return body


def numeric(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError('packet_calculation_type_invalid')
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('packet_calculation_type_invalid') from exc
    if not result.is_finite():
        raise ValueError('packet_calculation_type_invalid')
    return result


def fixed_operation(operation, values, comparison=None):
    """Closed arithmetic vocabulary. Values are already verified by the caller."""
    if operation == 'count':
        if values and not isinstance(values[0], list):
            raise ValueError('packet_calculation_type_invalid')
        return len(values[0]) if values else 0
    if operation == 'distinct':
        if not isinstance(values[0], list) or any(not isinstance(v, (str, int, float, bool)) for v in values[0]):
            raise ValueError('packet_calculation_type_invalid')
        return len({digest(v) for v in values[0]})
    if operation in ('min', 'max'):
        return float((min if operation == 'min' else max)(numeric(v) for v in values[0]))
    if operation == 'table_lookup':
        if isinstance(values[0], bool) or not isinstance(values[0], (str, int, float)) or not isinstance(values[1], dict):
            raise ValueError('packet_calculation_type_invalid')
        for v in values[1].values():
            numeric(v)
        return float(numeric(values[1][str(values[0])]))
    if operation == 'date_difference':
        from app.services.material_blocks.compute import time_difference
        return time_difference(str(values[0]), str(values[1]))['value']
    a, b = numeric(values[0]), numeric(values[1])
    if not a.is_finite() or not b.is_finite():
        raise ValueError('nonfinite_operand')
    if operation in ('multiply', 'unit_conversion'):
        return float(a * b)
    if operation == 'divide':
        return float(a / b)
    if operation == 'compare':
        return dict(lt=a < b, le=a <= b, eq=a == b, ge=a >= b, gt=a > b)[comparison]
    raise ValueError('packet_operation_unknown')


def calculate(spec, sets, obj, *, version_ref):
    receipts = {}
    for c in spec['calculations']:
        peers, unresolved = related_members(sets[c['source_set_ref']], obj)
        operands, gaps = [], []
        window = deepcopy(spec['parameters'].get(c.get('window_ref')))
        if window:
            bounds = window['value']
            if (not isinstance(bounds, dict) or set(bounds) != {'field', 'start', 'end'}
                    or not isinstance(bounds['field'], str) or not iso_date(bounds['start']) or not iso_date(bounds['end'])
                    or iso_date(bounds['start']) > iso_date(bounds['end']) or not window.get('time_role')):
                gaps.append('window_unverified')
            else:
                field, start, end = bounds['field'], iso_date(bounds['start']), iso_date(bounds['end'])
                if any(not iso_date(m['fields'].get(field)) for m in peers):
                    gaps.append('window_member_date_unknown')
                peers = [m for m in peers if iso_date(m['fields'].get(field)) is None
                    or start <= iso_date(m['fields'][field]) <= end]
        aggregate = c['operation'] in ('count', 'distinct', 'min', 'max')
        for o in c['operands']:
            if o['kind'] == 'verified_field':
                selected = peers if aggregate else [m for m in peers if m['row_id'] in {v['row_id'] for v in obj.get('members', [])}]
                verified = [m for m in selected if m['verified'] and m['selected'] == 'included' and o['field'] in m['fields']]
                values = [m['fields'][o['field']] for m in verified]
                if len(verified) != len(selected) or not verified or not aggregate and len(verified) != 1:
                    gaps.append('operand_unverified_or_ambiguous')
                operands.append(dict(deepcopy(o), value=values if aggregate else values[0] if len(values) == 1 else None,
                    sources=[dict(row_id=m['row_id'], sources=deepcopy(m['sources']), field=o['field']) for m in verified]))
            elif o['kind'] == 'confirmed_parameter':
                p = spec['parameters'][o['parameter_ref']]
                operands.append(dict(deepcopy(o), value=deepcopy(p['value']), parameter_source=deepcopy(p)))
            else:
                p = receipts[o['calculation_ref']]
                if p['status'] != 'verified':
                    gaps.append('summary_unverified')
                operands.append(dict(deepcopy(o), value=p['result'], summary_hash=p['calculation_hash']))
        if aggregate and (not sets[c['source_set_ref']]['complete'] or unresolved):
            gaps.append('aggregate_coverage_unknown')
        result = None
        output_unit = c.get('unit')
        try:
            if not gaps:
                values = [o['value'] for o in operands]
                result = fixed_operation(c['operation'], values if c['operands'] else [[m['row_id'] for m in peers]], c.get('comparison'))
                if c['operation'] == 'date_difference':
                    from app.services.material_blocks.compute import time_difference
                    unit = time_difference(str(values[0]), str(values[1]))['unit']
                    if output_unit is not None and output_unit != unit:
                        raise ValueError('date_unit_mismatch')
                    output_unit = unit
                if c['operation'] == 'unit_conversion' and (not output_unit or not c['operands'][0].get('unit')):
                    raise ValueError('conversion_units_missing')
                if isinstance(result, float) and not math.isfinite(result):
                    raise ValueError('nonfinite_result')
        except (ValueError, KeyError, TypeError, InvalidOperation, ArithmeticError):
            gaps.append('operation_inputs_invalid')
            result = None
        receipt = dict(operation=c['operation'], operation_version=1, declaration=deepcopy(c),
            result_type='boolean' if c['operation'] == 'compare' else 'number',
            version_ref=deepcopy(version_ref), object_id=obj['object_id'], check_ids=c['check_ids'],
            operands=operands, unit=output_unit, time_role=c['time_role'], window_ref=c.get('window_ref'), window=window,
            coverage_complete=sets[c['source_set_ref']]['complete'], witness_rows=[m['row_id'] for m in peers],
            result=result, status='unknown' if gaps else 'verified', unknown_reasons=gaps)
        receipt['calculation_hash'] = digest(receipt)
        receipts[c['id']] = receipt
    return receipts


def replay_calculation(receipt):
    if receipt.get('calculation_hash') != digest({k:v for k,v in receipt.items() if k != 'calculation_hash'}):
        raise ValueError('packet_calculation_hash_invalid')
    if receipt['status'] != 'verified':
        return None
    values = [o['value'] for o in receipt['operands']]
    if not values:
        values = [receipt['witness_rows']]
    result = fixed_operation(receipt['operation'], values, receipt['declaration'].get('comparison'))
    if result != receipt['result']:
        raise ValueError('packet_calculation_replay_mismatch')
    return result
