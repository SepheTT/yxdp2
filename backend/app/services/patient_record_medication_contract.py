"""Versioned medication-list contract. Navigation is not citation permission."""
from dataclasses import dataclass
from typing import Any, TypedDict

SCHEMA_VERSION = 4
CATALOG_GAP_NOTE = '药名未收录于当前词表，待院内药品目录补充'
REFERENCE_ONLY_ROLES = ('administration_record', 'narrative_mention')
REFERENCE_ONLY_NOTE = '仅供参考，可能不全'
GATING_ROLES = ('order', 'discharge_medication')
IDENTITY_FIELDS = ('encounter_id', 'version_id', 'parse_run_id', 'structure_id', 'generation_id', 'file_sha256')


@dataclass(frozen=True)
class MedicationScope:
    encounter_id: str
    version_id: str
    parse_run_id: str
    structure_id: str
    generation_id: str
    file_sha256: str
    expected_page_count: int | None
    source_kind: str = 'pdf'
    manifest_ref: str | None = None
    expected_detail_count: int | None = None

    def __post_init__(self):
        valid_source = (self.source_kind=='pdf' and type(self.expected_page_count) is int and self.expected_page_count>=1
            and self.manifest_ref is None and self.expected_detail_count is None) or (
            self.source_kind=='mda_medcase' and self.expected_page_count is None and
            isinstance(self.manifest_ref,str) and len(self.manifest_ref)==64 and
            all(c in '0123456789abcdef' for c in self.manifest_ref) and
            type(self.expected_detail_count) is int and self.expected_detail_count>=1)
        if any(not getattr(self, k) for k in IDENTITY_FIELDS) or not valid_source:
            raise ValueError('invalid_frozen_medication_scope')


class MedicationList(TypedDict):
    schema_version: int
    list_id: str
    encounter_id: str
    version_id: str
    parse_run_id: str
    structure_id: str
    generation_id: str
    file_sha256: str
    projection_version: str
    catalog_ref: dict
    computed_at: str
    status: str
    items: list[dict[str, Any]]
    unresolved_items: list[dict[str, Any]]
    excluded_items: list[dict[str, Any]]
    total: int
    catalog_gap: int
    next_cursor: None
    coverage: dict
    limitations: list[dict]
    source_policy: dict
    row_decisions: list[dict]
    span_decisions: list[dict]


def validate_medication_list(result):
    required = (*IDENTITY_FIELDS, 'schema_version', 'list_id', 'projection_version', 'catalog_ref', 'computed_at',
                'status', 'items', 'unresolved_items', 'excluded_items', 'total', 'next_cursor', 'coverage', 'limitations',
                'source_policy', 'row_decisions', 'span_decisions', 'catalog_gap')
    his = result.get('source_kind')=='mda_medcase'
    if any(k not in result for k in required) or result['schema_version'] != (5 if his else SCHEMA_VERSION):
        raise ValueError('medication_list_header_invalid')
    if any(not result[k] for k in IDENTITY_FIELDS):
        raise ValueError('medication_list_identity_missing')
    items = [i for b in ('items', 'unresolved_items', 'excluded_items') for i in result[b]]
    ids = [i['item_id'] for i in items]
    if len(ids) != len(set(ids)) or result['total'] != len(items) or result['next_cursor'] is not None:
        raise ValueError('medication_list_count_or_identity_invalid')
    gaps = [i for i in items if i.get('catalog_gap')]
    if (result['catalog_gap'] != len(gaps) or result['coverage'].get('catalog_gap') != len(gaps) or
            sorted(result['coverage'].get('catalog_gap_item_ids', [])) != sorted(i['item_id'] for i in gaps)):
        raise ValueError('medication_catalog_gap_count_invalid')
    for i in items:
        if bool(i.get('catalog_gap')) != (i.get('classification_reason') == 'catalog_gap'):
            raise ValueError('medication_catalog_gap_invalid')
    for i in gaps:
        if (i not in result['unresolved_items'] or i.get('classification') != 'undetermined' or
                not i.get('name') or i.get('catalog_gap_note') != CATALOG_GAP_NOTE or
                not any(x.get('code') == 'catalog_gap' and i['item_id'] in x.get('item_ids', []) and
                        x.get('detail') == CATALOG_GAP_NOTE for x in result['limitations'])):
            raise ValueError('medication_catalog_gap_invalid')
    for role, coverage in result['coverage']['sources'].items():
        if coverage.get('catalog_gap') != sum(i.get('source_role') == role for i in gaps):
            raise ValueError('medication_catalog_gap_count_invalid')
    if result['coverage']['status'] == 'partial' and result['status'] != 'partial':
        raise ValueError('incomplete_coverage_requires_partial')
    partitioned = [iid for values in result['partitions'].values() for iid in values]
    if sorted(ids) != sorted(partitioned):
        raise ValueError('medication_partition_membership_invalid')
    for i in items:
        if not i.get('sources'):
            raise ValueError('medication_source_missing')
        reference = i.get('source_role') in REFERENCE_ONLY_ROLES
        if i.get('reference_only') is not reference or i.get('reference_note') != (REFERENCE_ONLY_NOTE if reference else None):
            raise ValueError('medication_reference_policy_invalid')
        base_sources=i['sources'] + [s for refs in i.get('field_sources', {}).values() for s in refs]
        daily_sources=[s for d in i.get('daily_expansions',[]) for s in d.get('sources',[])]
        for s in base_sources + daily_sources:
            if any(s.get(k) != result[k] for k in ('version_id', 'parse_run_id', 'generation_id')):
                raise ValueError('medication_source_scope_invalid')
            if his:
                if s.get('page_no') is not None: raise ValueError('medication_source_scope_invalid')
                if s.get('raw_only'):
                    if (s.get('unit_id') or s.get('detail_id') not in result['coverage']['expected_detail_ids'] or
                            i not in result['unresolved_items'] or i.get('quality')!='needs_review'):
                        raise ValueError('medication_source_scope_invalid')
                else:
                    from app.schemas.patient_record_snapshots import SourceLocator
                    loc=SourceLocator.model_validate(s.get('locator'))
                    if (loc.unit_id!=s.get('unit_id') or loc.version_id!=result['version_id'] or
                            loc.parse_run_id!=result['parse_run_id'] or loc.snapshot_sha256!=result['file_sha256'] or
                            loc.manifest_sha256!=result['manifest_ref'] or not loc.record_document_id or
                            loc.detail_id not in result['coverage']['expected_detail_ids']):raise ValueError('medication_source_scope_invalid')
                    if s in base_sources and i.get('detail_id') and loc.detail_id!=i['detail_id']:
                        raise ValueError('medication_source_scope_invalid')
            elif not s.get('unit_id') or type(s.get('page_no')) is not int or s['page_no']<1 or s.get('locator'):
                raise ValueError('medication_source_scope_invalid')
            if s.get('citation_eligible'):
                raise ValueError('navigation_source_cannot_authorize_citation')
        if i.get('source_role') == 'billing' and any(i.get(f) is not None for f in ('dose', 'unit', 'administration_time', 'recorded_execution_time')):
            raise ValueError('billing_is_not_administration')
        if i.get('event_time_raw') and i.get('administration_time'):
            raise ValueError('event_time_cannot_fill_administration_time')
        if i.get('source_role') != 'order' and i.get('group_id'):
            raise ValueError('group_cannot_cross_source_partition')
        if i.get('quality') == 'parsed' and (i.get('issues') or 'needs_review' in i.get('fact_quality', [])):
            raise ValueError('source_quality_cannot_be_upgraded')
        for f, refs in i.get('field_sources', {}).items():
            if i.get(f) is not None and not refs:
                raise ValueError('medication_field_source_missing')
    for role, policy in result['source_policy'].items():
        reference = role in REFERENCE_ONLY_ROLES
        if (policy.get('reference_only') is not reference or policy.get('gates_acceptance') is not (role in GATING_ROLES) or
                policy.get('note') != (REFERENCE_ONLY_NOTE if reference else None) or
                result['coverage']['sources'][role].get('source_policy') != policy):
            raise ValueError('medication_reference_policy_invalid')
    for role in REFERENCE_ONLY_ROLES:
        if role not in result['source_policy'] or not any(x.get('source_role') == role and x.get('reference_only') is True and
                x.get('detail') == REFERENCE_ONLY_NOTE for x in result['limitations']):
            raise ValueError('medication_reference_policy_invalid')
    for d in result['row_decisions'] + ([] if his else result['span_decisions']):
        if not d.get('item_ids') or any(iid not in ids for iid in d['item_ids']):
            raise ValueError('medication_decision_dangling')
    if result['coverage']['silent_dropping'] != 0:
        raise ValueError('medication_input_without_decision')
    row_keys = {tuple(d['row_key']) for d in result['row_decisions']}
    if any(tuple(k) not in row_keys for k in result['coverage']['expected_row_keys']):
        raise ValueError('medication_input_without_decision')
    if his:
        decisions=result['detail_decisions']; coverage=result['coverage']
        expected=coverage['expected_detail_ids']; actual=[d['detail_id'] for d in decisions]
        if (len(expected)!=result['expected_detail_count'] or len(set(actual))!=len(actual) or sorted(expected)!=sorted(actual)
                or coverage['expected_page_count'] is not None):raise ValueError('medication_input_without_decision')
        by_item={i['item_id']:i for i in items}
        base_ids=[]
        for d in decisions:
            if d['data_type'] in ('MEDICATION','TREATMENT') and (len(d['item_ids'])!=1 or d['item_ids'][0] not in ids):raise ValueError('medication_input_without_decision')
            if d['data_type'] in ('MEDICATION','TREATMENT'):
                base_ids+=d['item_ids']
                if by_item[d['item_ids'][0]].get('detail_id')!=d['detail_id']:raise ValueError('medication_input_without_decision')
            if d['data_type'] in ('V_MEDICATION','V_TREATMENT') and (d['item_ids'] or d['status'] not in ('attached','ambiguous','orphan','unsupported')):raise ValueError('medication_input_without_decision')
        if len(base_ids)!=len(set(base_ids)):raise ValueError('medication_input_without_decision')
        attached={d['detail_id']:d for d in decisions if d.get('role')=='daily_expansion' and d['status']=='attached'}
        actual_daily={}
        for i in items:
            for d in i.get('daily_expansions',[]):
                if d['detail_id'] in actual_daily or d['detail_id'] not in attached or d['order_detail_ids']!=[i['detail_id']]:
                    raise ValueError('medication_input_without_decision')
                actual_daily[d['detail_id']]=d
        if set(actual_daily)!=set(attached):raise ValueError('medication_input_without_decision')
        for u in coverage['input_spans']:
            spans=[d for d in result['span_decisions'] if d['unit_id']==u['unit_id'] and d.get('status') in ('processed','deferred','empty')]
            for a,b in u['expected_ranges']:
                if any(not any(d['char_start']<=n<d['char_end'] for d in spans) for n in range(a,b)):raise ValueError('medication_input_without_decision')
        return result
    for u in result['coverage']['input_spans']:
        spans = [d for d in result['span_decisions'] if d['unit_id'] == u['unit_id']]
        for a, b in u['expected_ranges']:
            if any(not any(d['char_start'] <= n < d['char_end'] for d in spans) for n in range(a, b)):
                raise ValueError('medication_input_without_decision')
    return result
