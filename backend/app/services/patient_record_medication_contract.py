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
    expected_page_count: int

    def __post_init__(self):
        if any(not getattr(self, k) for k in IDENTITY_FIELDS) or self.expected_page_count < 1:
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
    if any(k not in result for k in required) or result['schema_version'] != SCHEMA_VERSION:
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
        for s in i['sources'] + [s for refs in i.get('field_sources', {}).values() for s in refs]:
            if any(s.get(k) != result[k] for k in ('version_id', 'parse_run_id', 'generation_id')) or not s.get('unit_id') or not s.get('page_no'):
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
    for d in result['row_decisions'] + result['span_decisions']:
        if not d.get('item_ids') or any(iid not in ids for iid in d['item_ids']):
            raise ValueError('medication_decision_dangling')
    if result['coverage']['silent_dropping'] != 0:
        raise ValueError('medication_input_without_decision')
    row_keys = {tuple(d['row_key']) for d in result['row_decisions']}
    if any(tuple(k) not in row_keys for k in result['coverage']['expected_row_keys']):
        raise ValueError('medication_input_without_decision')
    for u in result['coverage']['input_spans']:
        spans = [d for d in result['span_decisions'] if d['unit_id'] == u['unit_id']]
        for a, b in u['expected_ranges']:
            if any(not any(d['char_start'] <= n < d['char_end'] for d in spans) for n in range(a, b)):
                raise ValueError('medication_input_without_decision')
    return result
