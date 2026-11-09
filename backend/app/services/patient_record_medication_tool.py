"""Slim navigation view of the frozen medication service; never mints evidence."""
from collections import Counter
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from app.core.database import get_conn
from app.services.patient_record_medication_contract import MedicationScope, REFERENCE_ONLY_NOTE
from app.services.patient_record_medication_projection import SEMANTIC_FIELDS, catalog_from_text, identity
from app.services.patient_record_medication_service import medication_list_for_scope

PARTITIONS = ('order', 'discharge_medication', 'administration_record', 'narrative_mention',
              'billing', 'prior', 'planned', 'negated', 'consented')
REFERENCE_PARTITIONS = frozenset(PARTITIONS[2:])
PRODUCT_ENTRY_FIELDS = ('approval_number', 'manufacturer', 'marketing_authorization_holder',
    'ingredient_qualifier', 'dosage_form', 'specifications', 'specification', 'specification_raw', 'strength')
ENTRY_FIELDS = tuple(dict.fromkeys((*PRODUCT_ENTRY_FIELDS, *SEMANTIC_FIELDS, 'canonical_name', 'drug_code', 'dose_kind',
    'dose_raw', 'unit_raw', 'route_raw', 'frequency_raw', 'start_time_raw', 'stop_time_raw',
    'start_time_precision', 'stop_time_precision', 'name_notes', 'quality', 'issues', 'field_quality',
    'classification', 'classification_reason', 'catalog_gap', 'catalog_gap_note', 'terminology', 'terminology_ref', 'name_raw')))


class MedicationInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    partition: Literal['order', 'discharge_medication', 'administration_record', 'narrative_mention',
                       'billing', 'prior', 'planned', 'negated', 'consented'] | None = None
    cursor: int = Field(0, ge=0, strict=True)
    page_size: int = Field(50, ge=1, le=100, strict=True)
    detail: bool = False


def load_list(context):
    if not context.get('generation_id') or not context.get('structure_id'):
        raise HTTPException(409, 'PATIENT_RECORD_MEDICATION_SNAPSHOT_UNAVAILABLE')
    resources = Path(__file__).resolve().parents[1] / 'retrieval/linearrag/resources'
    catalog = catalog_from_text((resources / 'drug_names.txt').read_text(),
                                (resources / 'drug_aliases.txt').read_text())
    # Receipts/QA bookkeeping use the caller's write transaction; the service
    # reads the fixed generation in its own read-only, repeatable snapshot.
    with get_conn() as snapshot_conn:
        snapshot_conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        snapshot_conn.execute('SET LOCAL default_transaction_read_only=on')
        if context.get('source_kind')=='mda_medcase':
            scope=MedicationScope(**{k:context[k] for k in ('encounter_id','version_id','parse_run_id','structure_id','generation_id','file_sha256')},
                expected_page_count=None,source_kind='mda_medcase',manifest_ref=context.get('manifest_ref'),
                expected_detail_count=context.get('expected_detail_count'))
            return medication_list_for_scope(snapshot_conn,scope,catalog)
        parse = snapshot_conn.execute('SELECT max(page_no) AS total_pages FROM document_parse_pages WHERE parse_run_id=%s',
            (context['parse_run_id'],)).fetchone()
        if not parse or not parse['total_pages']:
            raise HTTPException(409, 'PATIENT_RECORD_MEDICATION_SNAPSHOT_UNAVAILABLE')
        scope = MedicationScope(**{k: context[k] for k in
            ('encounter_id', 'version_id', 'parse_run_id', 'structure_id', 'generation_id', 'file_sha256')},
            expected_page_count=parse['total_pages'])
        result = medication_list_for_scope(snapshot_conn, scope, catalog, legacy='terminology_ref' not in context)
        if context.get('terminology_ref') is not None and context['terminology_ref'] != result['terminology_ref']:
            raise HTTPException(409, 'PATIENT_RECORD_TERMINOLOGY_CHANGED')
        return result


def material_list(context):
    """One frozen projection per host preparation, never a process/global cache.

    Tool dispatch still checks the caller and frozen binding on every page.
    This only avoids re-scanning the same generation for each output cursor.
    """
    from app.services.material_blocks.assembly import MATERIAL_CACHE, MATERIAL_FETCH
    cache = MATERIAL_CACHE.get() if MATERIAL_FETCH.get() else None
    if cache is None:
        return load_list(context)
    from app.services.patient_record_output_budget import encoded
    key = encoded({k: context.get(k) for k in ('general_run_id', 'user_id', 'encounter_id',
        'version_id', 'parse_run_id', 'generation_id', 'structure_id', 'file_sha256', 'terminology_ref')})
    if key not in cache:
        cache[key] = load_list(context)
    return cache[key]


def navigation(source):
    return {**{k: source[k] for k in ('version_id', 'parse_run_id', 'generation_id', 'unit_id',
        'page_no', 'row_no', 'cell_index', 'columns', 'char_start', 'char_end','locator','detail_id','raw_only') if k in source},
        'citation_eligible': False,
        'read_original': {k: source[k] for k in ('page_no', 'unit_id','locator','detail_id') if k in source},
    }


def entry_groups(result, args):
    partitions = result['partitions']
    selected_ids = set(partitions.get(args.partition, [])) if args.partition else set(
        partitions.get('order', []) + partitions.get('discharge_medication', []))
    all_items = [i for bucket in ('items', 'unresolved_items', 'excluded_items') for i in result[bucket]]
    groups = {}
    for item in all_items if args.partition else result['items']:
        if item['item_id'] not in selected_ids:
            continue
        fields = {k: item.get(k) for k in ENTRY_FIELDS if k not in PRODUCT_ENTRY_FIELDS or item.get(k) is not None}
        # Absent additive identity fields do not change historical navigation IDs.
        if fields.get('terminology'):
            from app.services.patient_record_terminology import compact_matches
            fields['terminology'] = compact_matches(fields['terminology'])
        if item['classification'] != 'drug':
            fields['name_raw'] = item.get('name_raw')
        key = identity([result['list_id'], fields])
        group = groups.setdefault(key, ({**fields, 'entry_id': key, 'citation_eligible': False,
            'reference_only': args.partition in REFERENCE_PARTITIONS,
            'reference_note': REFERENCE_ONLY_NOTE if args.partition in REFERENCE_PARTITIONS else None}, []))
        group[1].append(item)
    return list(groups.values())


def slim_list(result, args, *, groups=None):
    groups = entry_groups(result, args) if groups is None else groups
    entries = [{**fields, 'occurrences': [{**{k: item.get(k) for k in
        ('item_id', 'group_id', 'group_member_index', 'group_raw')},
        'sources': [navigation(s) for s in item['sources']]} for item in members]}
        for fields, members in groups]
    page = entries[args.cursor:args.cursor + args.page_size]
    partitions = result['partitions']
    all_items = [i for bucket in ('items', 'unresolved_items', 'excluded_items') for i in result[bucket]]
    summaries = {}
    for partition in PARTITIONS:
        ids = set(partitions.get(partition, []))
        members = [i for i in all_items if i['item_id'] in ids]
        summaries[partition] = dict(count=len(members), drug_count=sum(i['classification'] == 'drug' for i in members),
            undetermined_count=sum(i['classification'] == 'undetermined' for i in members),
            reference_only=partition in REFERENCE_PARTITIONS,
            reference_note=REFERENCE_ONLY_NOTE if partition in REFERENCE_PARTITIONS else None)
    def short_list(items):
        return {'count': len(items), 'items': [{k: i.get(k) for k in
            ('item_id', 'name', 'name_raw', 'source_role', 'classification_reason', 'catalog_gap_note')}
            for i in items[:5]]}
    coverage = result['coverage']
    # Keep completeness/risk claims, omit exhaustive row/character audit ledgers.
    slim_coverage = {k: coverage[k] for k in ('status', 'expected_page_count', 'silent_dropping',
        'scan_risk_semantics', 'catalog_gap','expected_detail_count','enumeration_status','base_medication_count','daily_medication_count') if k in coverage}
    if result.get('source_kind')=='mda_medcase':
        slim_coverage['detail_gaps']=[d for d in result['detail_decisions'] if d['status'] in ('ambiguous','orphan','unsupported','unresolved','deferred','empty')]
    slim_coverage['sources'] = {role: {k: v for k, v in source.items() if k not in ('expected_pages', 'read_pages')}
        for role, source in coverage['sources'].items()}
    for role in ('administration_record', 'narrative_mention', 'billing'):
        source = slim_coverage['sources'].get(role)
        if source is not None:
            source.update(reference_only=True, reference_note=REFERENCE_ONLY_NOTE,
                source_policy=dict(reference_only=True, note=REFERENCE_ONLY_NOTE, gates_acceptance=False))
    for key in ('read', 'failed', 'scan_risk', 'handwriting_risk', 'catalogue_type_mismatch', 'unrecognised_document'):
        slim_coverage[key + '_pages'] = [p['page_no'] for p in coverage.get('pages', []) if p.get(key)]
    limitations = []
    for code, count in Counter(x['code'] for x in result['limitations']).items():
        examples = [x for x in result['limitations'] if x['code'] == code]
        limitations.append(dict(code=code, count=count,
            examples=[{k: v for k, v in x.items() if k not in ('item_ids', 'excerpt', 'text')} for x in examples[:3]]))
    return dict(list_id=result['list_id'], terminology_ref=result.get('terminology_ref'), status=result['status'], partition=args.partition,
        items=page, total=len(entries), next_cursor=args.cursor + len(page) if args.cursor + len(page) < len(entries) else None,
        partitions=summaries, undetermined=short_list(result['unresolved_items']),
        catalog_gaps=short_list([i for i in result['unresolved_items'] if i.get('catalog_gap')]),
        coverage=slim_coverage, limitations=limitations,
        citation_policy='derived_navigation_only; call patient_record_read_original before citing')


def execute(context, args):
    return slim_list(load_list(context), args)


def bounded_list(result, args, *, material_sources=False):
    """Catalog default: semantic values, occurrence counts/pages, no audit ledger."""
    total = sum(len(result[key]) for key in ('items', 'unresolved_items', 'excluded_items'))
    full = slim_list(result, args.model_copy(update={'cursor': 0, 'page_size': max(1, total)}))
    return bounded_page(result, args, full, material_sources=material_sources)


def bounded_page(result, args, full, *, material_sources=False):
    from app.services.patient_record_output_budget import paginate
    items = []
    for entry in full['items']:
        if args.detail and not material_sources:
            items.append(entry)
            continue
        occurrences = entry['occurrences']
        items.append({**{k: entry.get(k) for k in ('entry_id', 'name', 'dose', 'unit', 'route', 'frequency',
            'start_time', 'stop_time', 'order_type', 'source_role', 'quality', 'issues', 'classification', 'catalog_gap',
            'name_raw', 'route_raw', 'frequency_raw', 'terminology', 'terminology_ref')},
            'groups': sorted({o['group_id'] for o in occurrences if o.get('group_id')}),
            'occurrences': {'count': len(occurrences),
                            'pages': sorted({s['page_no'] for o in occurrences for s in o['sources'] if s.get('page_no') is not None}),
                            **({'details':list(dict.fromkeys(s.get('locator',{}).get('detail_id') or s.get('detail_id') for o in occurrences for s in o['sources']))} if result.get('source_kind')=='mda_medcase' else {})},
            'citation_eligible': False, 'reference_only': entry['reference_only']})
    if material_sources:
        for item,entry in zip(items,full['items']):
            # Host-only locations from the same frozen medication projection.
            # Do not serialize the exhaustive occurrence/audit ledger merely
            # to find a page. The model never controls this projection flag.
            locations = {}
            for occurrence in entry['occurrences']:
                for source in occurrence['sources']:
                    key = tuple(source.get(k) for k in ('page_no','unit_id','char_start','char_end'))
                    locations.setdefault(key,{k:source[k] for k in ('page_no','unit_id','char_start','char_end','locator','detail_id') if k in source})
            item['sources'] = list(locations.values())[:8]
            item['source_locations_pending'] = max(0,len(locations)-8)
    coverage = full['coverage']
    return paginate('patient_record_medication_list', items,
        dict(list_id=full['list_id'], terminology_ref=full.get('terminology_ref'), status=full['status'], partition=args.partition, total=full['total'],
            partitions={k: {field: value for field, value in v.items() if field.endswith('count')}
                        for k, v in full['partitions'].items()},
            undetermined={'count': full['undetermined']['count']}, catalog_gaps={'count': full['catalog_gaps']['count']},
            coverage={k: coverage[k] for k in ('status', 'expected_page_count', 'silent_dropping',
                'expected_detail_count','base_medication_count','daily_medication_count','enumeration_status') if k in coverage},
            **({'source_kind':'mda_medcase','detail_gap_counts':dict(Counter(d['status'] for d in coverage.get('detail_gaps',[])))}
                if result.get('source_kind')=='mda_medcase' else {}),
            risk_page_counts={k: len(v) for k, v in coverage.items() if k.endswith('_pages')},
            limitations=[{'code': v['code'], 'count': v['count']} for v in full['limitations']],
            citation_policy=('仅供导航，必须按明细／单元读原文后引用；参考分区仅供参考，可能不全；partial 不证明完整。'
                if result.get('source_kind')=='mda_medcase' else '仅供导航，必须按页读原文后引用；参考分区仅供参考，可能不全；partial 不证明完整。')),
        args.cursor, args.page_size)


def medication_navigation(row):
    return dict(entry_id=row['entry_id'], name=row.get('name') or row.get('name_raw'),
        has_start=row.get('has_start', bool(row.get('start_time'))),
        has_stop=row.get('has_stop', bool(row.get('stop_time'))))


class SourceQAMedications:
    """Preparation-local grouping; project source locations only after selection."""
    def __init__(self, result):
        self.result = result
        self.groups = entry_groups(result, MedicationInput())
        self.navigation = [medication_navigation(fields) for fields, _ in self.groups]
        self.full = None
        self.selected_groups = None

    def name_candidates(self):
        # Host-only candidate names; public navigation and grouping IDs stay exact.
        return {fields['entry_id']: [fields.get(k) for k in ('name','name_raw','canonical_name') if fields.get(k)]
                for fields, _ in self.groups}

    def select(self, entry_ids):
        if not set(entry_ids) <= {r['entry_id'] for r in self.navigation}:
            raise ValueError('source_qa_lookup_entry_not_in_index')
        self.selected_groups = [g for g in self.groups if g[0]['entry_id'] in entry_ids]
        self.full = None

    def page(self, args, *, navigation_only=False):
        from app.services.patient_record_output_budget import paginate
        if navigation_only:
            return paginate('patient_record_medication_list', self.navigation,
                dict(list_id=self.result['list_id'], status=self.result['status'], total=len(self.navigation),
                    citation_policy='derived_navigation_only; read original before citing'),
                args.cursor, args.page_size)
        if self.selected_groups is None:
            raise ValueError('record_medications_not_selected')
        if self.full is None:
            # The host dispatch has already checkpointed and charged prefetch.
            self.full = slim_list(self.result, MedicationInput().model_copy(update={
                'page_size': max(1, len(self.selected_groups))}), groups=self.selected_groups)
        return bounded_page(self.result, args, self.full, material_sources=True)


def complete_material_entries(context, entries):
    """Opt-in host preparation: lossless occurrence/field locations, never evidence.

    Reuse the exact cached projection and entry identity of bounded_list. The
    model wire still uses the slim owner; only the new fanout host calls this.
    """
    from copy import deepcopy
    result = material_list(context)
    count = sum(len(result[k]) for k in ('items','unresolved_items','excluded_items'))
    full = slim_list(result, MedicationInput().model_copy(update={'page_size':max(1,count)}))
    by_entry = {e['entry_id']:e for e in full['items']}
    by_occurrence = {i['item_id']:i for bucket in ('items','unresolved_items','excluded_items') for i in result[bucket]}
    enriched = []
    for bounded in entries:
        full_entry = by_entry.get(bounded['entry_id'])
        if full_entry is None or full_entry.get('name') != bounded.get('name'):
            raise ValueError('record_object_navigation_identity_drift')
        item = deepcopy(bounded)
        sources, fields = [], {}
        for occurrence in full_entry['occurrences']:
            sources.extend(deepcopy(occurrence['sources']))
            original = by_occurrence[occurrence['item_id']]
            for field, locators in original.get('field_sources', {}).items():
                fields.setdefault(field, []).extend(navigation(s) for s in locators)
        item['sources'] = sources
        item['field_sources'] = fields
        item['source_locations_pending'] = 0
        enriched.append(item)
    return enriched
