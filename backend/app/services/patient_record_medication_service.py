"""Thin, fixed-generation medication service. No application config or writes.

Caller owns access control and a repeatable-read, read-only transaction. This is
not a registered tool and does not issue evidence/citation receipts.
"""
import copy
import json
import re
from datetime import datetime, timezone

from app.services.patient_record_medication_contract import (
    IDENTITY_FIELDS, SCHEMA_VERSION, MedicationScope, validate_medication_list,
    REFERENCE_ONLY_ROLES, REFERENCE_ONLY_NOTE, GATING_ROLES, CATALOG_GAP_NOTE,
)
from app.services.patient_record_medication_projection import (
    COMPLETE_PROJECTION_VERSION, SEMANTIC_FIELDS, identity, project_complete_medications,
)


def _decode(value, default):
    return json.loads(value) if isinstance(value, str) else value if value is not None else default


def load_medication_snapshot(conn, scope: MedicationScope):
    """SELECT a caller-frozen generation, never follow current-generation pointers."""
    for setting, expected in (('default_transaction_read_only', ('on',)), ('transaction_read_only', ('on',)),
                              ('transaction_isolation', ('repeatable read', 'serializable'))):
        value = conn.execute('SHOW ' + setting).fetchone()[setting]
        if value not in expected:
            raise ValueError('read_only_repeatable_snapshot_required:' + setting)
    v = conn.execute('SELECT version_id,encounter_id,file_sha256,status FROM encounter_versions WHERE version_id=%s', (scope.version_id,)).fetchone()
    if not v or v['status'] != 'active' or any(v[k] != getattr(scope, k) for k in ('version_id', 'encounter_id', 'file_sha256')):
        raise ValueError('medication_version_scope_mismatch')
    g = conn.execute('SELECT generation_id,version_id,parse_run_id,structure_id,status,input_hash,snapshot_json,coverage_json,failures_json FROM encounter_fact_generations WHERE generation_id=%s', (scope.generation_id,)).fetchone()
    if not g or any(g[k] != getattr(scope, k) for k in ('generation_id', 'version_id', 'parse_run_id', 'structure_id')):
        raise ValueError('medication_generation_scope_mismatch')
    frozen = _decode(g['snapshot_json'], {})
    if scope.source_kind=='mda_medcase':
        from app.services import patient_record_facts as fact_rules, patient_record_snapshots as his
        version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(scope.version_id,)).fetchone()
        if (version.get('source_kind')!='mda_medcase' or frozen.get('source_kind')!='mda_medcase' or
                frozen.get('manifest_ref')!=scope.manifest_ref or frozen.get('expected_detail_count')!=scope.expected_detail_count):
            raise ValueError('medication_frozen_transcription_unavailable')
        from app.services.patient_record_runtime_source import canonical_snapshot
        verified = canonical_snapshot(conn, version)
        if verified is None:
            live=his.load_snapshot(conn,version); directory=his.snapshot_directory(conn,version,live)
        else:
            live, directory = verified
        # v2's fact input omits the redundant row payload in unit.content. The
        # immutable original, every live unit, details and manifest are still
        # fully verified. This adapts source reading, not medication reasoning.
        live_units=live['units']
        if frozen.get('mapping_version')=='mda-structured-facts/v2' and frozen.get('unit_payload_policy')=='text_locator_only/v1':
            if any('content' in u for u in frozen['units']):raise ValueError('medication_source_scope_mismatch')
            live_units=[{k:v for k,v in u.items() if k!='content'} for u in live_units]
        if (live_units!=[{**u,'source':{**u['source'],'locator':{**u['source']['locator'],'record_document_id':None}}} for u in frozen['units']]
                or his.canonical_directory_items(directory['items'])!=his.canonical_directory_items(frozen['documents'])
                or live['payload'].data!=frozen.get('details') or live['manifest']!=frozen.get('source_manifest')):
            raise ValueError('medication_source_scope_mismatch')
        # Presentation metadata must not affect downstream projection/cursor hashes.
        frozen={**frozen,'documents':his.canonical_directory_items(frozen['documents'])}
        # Confirm every frozen source belongs to the pinned detail/unit universe.
        fact_rules.build_work(frozen)
    elif frozen.get('source_kind')=='mda_medcase':
        raise ValueError('medication_source_scope_mismatch')
    if 'units' not in frozen or 'documents' not in frozen:
        raise ValueError('medication_frozen_transcription_unavailable')
    facts = []
    # A pinned published generation remains the same input after a new pointer
    # supersedes it. Pending/failed superseded jobs have no publication coverage.
    published = g['status'] == 'published' or (frozen.get('terminology_context') is not None
        and g['status'] == 'superseded' and 'units' in _decode(g['coverage_json'], {}))
    if published:
        for f in conn.execute("SELECT * FROM encounter_facts WHERE generation_id=%s AND dimension='medication_order' ORDER BY occurrence_id", (scope.generation_id,)):
            f = dict(f); f['payload'] = _decode(f.pop('payload_json'), {})
            f['sources'] = []
            for s in conn.execute('SELECT * FROM encounter_fact_sources WHERE generation_id=%s AND occurrence_id=%s ORDER BY source_index', (scope.generation_id, f['occurrence_id'])):
                s = dict(s); payload = _decode(s.pop('payload_json'), {})
                f['sources'].append({**s, **payload})
            facts.append(f)
    return {**{k: getattr(scope, k) for k in IDENTITY_FIELDS}, 'input_hash': g['input_hash'],
            **({k:frozen[k] for k in ('source_kind','manifest_ref','source_manifest','expected_detail_count','details','mapping_version','processing_mode')} if scope.source_kind=='mda_medcase' else {}),
            'documents': frozen['documents'], 'units': frozen['units'], 'facts': facts,
            **({'terminology_context': frozen['terminology_context']} if frozen.get('terminology_context') is not None else {}),
            'facts_status': 'published' if published else 'unavailable',
            'failed_pages': frozen.get('failed_pages', []), 'page_count': scope.expected_page_count,
            'fact_coverage': _decode(g['coverage_json'], {}), 'fact_failures': _decode(g['failures_json'], []),
            'page_statuses': [] if scope.source_kind=='mda_medcase' else list(conn.execute('SELECT page_no,status,artifact_sha256 FROM document_parse_pages WHERE parse_run_id=%s ORDER BY page_no', (scope.parse_run_id,)))}


def medication_list_for_scope(conn, scope, catalog, *, computed_at=None, legacy=False):
    snapshot = load_medication_snapshot(conn, scope)
    if legacy:
        # Old consumer contexts cannot acquire new terminology at read time.
        snapshot.pop('terminology_context', None)
    return compute_medication_list(snapshot, catalog, computed_at=computed_at)


def _coverage(snapshot, projection):
    if snapshot.get('source_kind')=='mda_medcase':
        from app.services.patient_record_his_mapping import medication_coverage
        return medication_coverage(snapshot,projection)
    units = snapshot.get('units', [])
    decisions = {d['unit_id']: d for d in projection['unit_decisions']}
    statuses = {p['page_no']: p['status'] for p in snapshot.get('page_statuses', [])}
    failed = {p['page_no'] if isinstance(p, dict) else p for p in snapshot.get('failed_pages', [])}
    pages, docs, tables = [], [], []
    all_items = [i for b in ('items', 'excluded_items', 'unresolved_items') for i in projection[b]]
    expected = snapshot.get('page_count')
    for page in range(1, (expected or max((u['page_no'] for u in units), default=0)) + 1):
        us = [u for u in units if u['page_no'] == page]
        ds = [d for d in snapshot.get('documents', []) if d['start_page'] <= page <= d['end_page']]
        read = bool(us) and all(decisions[u['unit_id']]['read'] for u in us)
        page_text = ''.join(''.join((u.get('full_text') or '').split()) for u in us)
        mismatch = '心电图检查报告' in page_text and any(d.get('document_type') in ('麻醉记录', '麻醉小结') for d in ds)
        pages.append(dict(page_no=page, expected=True, read=read, failed=page in failed or statuses.get(page) in ('failed', 'error'),
            scan_risk=any(u.get('scan_origin') or u.get('table_scan_origin') for u in us),
            handwriting_risk=any(u.get('page_handwriting_signal') for u in us),
            handwriting_risk_status='reported' if any(u.get('page_handwriting_signal') is not None for u in us) else 'unknown',
            catalogue_type_mismatch=mismatch, document_type_verified=False,
            document_ids=[d['document_id'] for d in ds], unrecognised_document=not ds or any(d.get('type_status') not in ('确定', 'confirmed') for d in ds),
            parse_status=statuses.get(page, 'unknown'), units_expected=len(us), units_read=sum(decisions[u['unit_id']]['read'] for u in us),
            unsupported_units=[u['unit_id'] for u in us if decisions[u['unit_id']]['status'] not in ('read',)]))
    for d in snapshot.get('documents', []):
        ps = [p for p in pages if d['start_page'] <= p['page_no'] <= d['end_page']]
        docs.append(dict(document_id=d['document_id'], document_type=d.get('document_type'), expected_pages=[p['page_no'] for p in ps],
                         read_pages=[p['page_no'] for p in ps if p['read']], failed_pages=[p['page_no'] for p in ps if p['failed']],
                         scan_risk_pages=[p['page_no'] for p in ps if p['scan_risk']], type_status=d.get('type_status'),
                         processed_units=[uid for uid in d.get('unit_ids', []) if uid in decisions],
                         catalogue_type_mismatch_pages=[p['page_no'] for p in ps if p['catalogue_type_mismatch']]))
    for uid in sorted({r['unit_id'] for r in snapshot.get('rows', [])}):
        rows = [r for r in snapshot['rows'] if r['unit_id'] == uid and (r.get('name_raw', '').strip() or any(str(c or '').strip() for c in r.get('cells', [])))]
        ds = [d for d in projection['row_decisions'] if d['row_key'][1] == uid]
        is_ = [i for i in all_items if i.get('source_role') == 'order' and any(s.get('unit_id') == uid for s in i['sources'])]
        tables.append(dict(unit_id=uid, document_id=rows[0]['document_id'], page_no=rows[0]['page_no'],
            nonempty_rows=len(rows), decision_count=len(ds), drug_members=sum(i['classification'] == 'drug' for i in is_),
            non_drug_rows=sum(d['classification'] == 'non_drug' for d in ds), unresolved_rows=sum(d['classification'] == 'undetermined' for d in ds),
            unresolved_groups=len({i['group_id'] for i in is_ if i.get('group_id') and any(c.startswith('group_') for c in i['issues'])})))
    sources = {}
    roles = ('order', 'administration_record', 'narrative_mention', 'discharge_medication', 'billing')
    kinds = {'order': ('医嘱单',), 'administration_record': ('麻醉记录', '麻醉小结'),
             'narrative_mention': ('病程', '查房', '入院记录', '手术记录', '讨论'), 'discharge_medication': ('出院记录',), 'billing': ('费用清单',)}
    for role in roles:
        ds = [d for d in docs if any(k in d['document_type'] for k in kinds[role])]
        selected = [i for i in all_items if i.get('source_role') == role]
        sources[role] = dict(status='partial' if ds else 'not_found_in_catalogue',
            expected_pages=sorted({p for d in ds for p in d['expected_pages']}), read_pages=sorted({p for d in ds for p in d['read_pages']}),
            failed_pages=sorted({p for d in ds for p in d['failed_pages']}), returned_items=len(selected),
            unresolved_items=sum(i['classification'] == 'undetermined' for i in selected), needs_review_items=sum(i['quality'] == 'needs_review' for i in selected),
            completeness='not_established' if ds else 'absence_not_verified_by_catalogue_alone')
    # Audit physical rows and every nonempty character independently of recall.
    row_keys = {tuple(d['row_key']) for d in projection['row_decisions'] if d.get('item_ids')}
    missing_rows = [r for r in snapshot.get('rows', []) if (r.get('name_raw', '').strip() or
        any(str(c or '').strip() for c in r.get('cells', []))) and
        (r.get('document_id'), r['unit_id'], r['page_no'], r['row_no']) not in row_keys]
    order_units = {r['unit_id'] for r in snapshot.get('rows', [])}
    missing_spans, input_spans = [], []
    for u in units:
        if u['unit_id'] in order_units:
            continue
        text = u.get('full_text') or ''
        input_spans.append(dict(unit_id=u['unit_id'], page_no=u['page_no'],
            expected_ranges=[list(m.span()) for m in re.finditer(r'\S+', text)]))
        spans = [d for d in projection['span_decisions'] if d['unit_id'] == u['unit_id'] and d.get('item_ids')]
        absent = [n for n, c in enumerate(text) if not c.isspace() and
                  not any(d['char_start'] <= n < d['char_end'] for d in spans)]
        if absent:
            missing_spans.append(dict(unit_id=u['unit_id'], page_no=u['page_no'], char_positions=absent))
    # Rule screening cannot certify OCR or free narrative recall. Always state
    # that boundary rather than returning success because fact coverage is zero.
    return dict(status='partial', expected_page_count=expected, pages=pages, documents=docs, order_tables=tables, sources=sources,
                fact_extraction_coverage=copy.deepcopy(snapshot.get('fact_coverage', {})),
                fact_extraction_failures=copy.deepcopy(snapshot.get('fact_failures', [])),
                unit_decisions=copy.deepcopy(projection['unit_decisions']), scan_risk_semantics='risk_not_accuracy_measurement',
                silent_dropping=len(missing_rows)+len(missing_spans), missing_rows=missing_rows, missing_spans=missing_spans, input_spans=input_spans,
                expected_row_keys=[list((r.get('document_id'), r['unit_id'], r['page_no'], r['row_no'])) for r in snapshot.get('rows', [])
                    if r.get('name_raw', '').strip() or any(str(c or '').strip() for c in r.get('cells', []))])


def compute_medication_list(snapshot, catalog, *, computed_at=None):
    """Compute the entire list, never truncate or silently page a frozen result."""
    from app.services.patient_record_medication_projection import order_rows_from_transcription
    frozen = copy.deepcopy(snapshot)
    his=frozen.get('source_kind')=='mda_medcase'
    if not his and 'rows' not in frozen:
        frozen['rows'], extra = order_rows_from_transcription(frozen)
        frozen.setdefault('limitations', []).extend(extra)
    result = project_complete_medications(frozen, catalog)
    result.update(schema_version=5 if his else SCHEMA_VERSION, computed_at=computed_at or datetime.now(timezone.utc).isoformat(),
                  status='partial', next_cursor=None)
    stable = {k: frozen.get(k) for k in (*IDENTITY_FIELDS, 'input_hash', 'units', 'documents', 'rows', 'facts',
                                       'page_count', 'page_statuses', 'failed_pages', 'fact_coverage', 'fact_failures')}
    if frozen.get('terminology_context') is not None:
        stable['terminology_context'] = frozen['terminology_context']
    if his: stable.update({k:frozen[k] for k in ('source_kind','manifest_ref','details','mapping_version','processing_mode')})
    result['list_id'] = identity([stable, result['projection_version'] if his else COMPLETE_PROJECTION_VERSION, catalog['ref']])
    # Normalize optional fields without filling clinical values. Source identity
    # from the known snapshot is added only where the existing fact locator omits it.
    for bucket in ('items', 'unresolved_items', 'excluded_items'):
        for i in result[bucket]:
            for f in (*SEMANTIC_FIELDS, 'dose_raw', 'unit_raw', 'route_raw', 'frequency_raw', 'start_time_raw', 'stop_time_raw',
                      'start_time_precision', 'stop_time_precision', 'canonical_name', 'drug_code', 'group_id', 'group_member_index', 'quantity_raw', 'specification_raw'):
                i.setdefault(f, None)
            i.setdefault('dose_kind', 'unknown'); i.setdefault('group_raw', '')
            i['reference_only'] = i.get('source_role') in REFERENCE_ONLY_ROLES
            i['reference_note'] = REFERENCE_ONLY_NOTE if i['reference_only'] else None
            i['catalog_gap'] = bucket == 'unresolved_items' and i.get('classification_reason') == 'catalog_gap'
            i['catalog_gap_note'] = CATALOG_GAP_NOTE if i['catalog_gap'] else None
            if i['catalog_gap'] and 'catalog_gap' not in i['issues']:
                i['issues'].append('catalog_gap')
                i['quality'] = 'needs_review'
            for s in i['sources'] + [s for refs in i['field_sources'].values() for s in refs]:
                for k in ('version_id', 'parse_run_id', 'generation_id'):
                    s.setdefault(k, frozen.get(k))
                s['citation_eligible'] = False
    result['total'] = sum(len(result[b]) for b in ('items', 'unresolved_items', 'excluded_items'))
    result['coverage'] = _coverage(frozen, result)
    gaps = [i for i in result['unresolved_items'] if i['catalog_gap']]
    result['catalog_gap'] = result['coverage']['catalog_gap'] = len(gaps)
    result['coverage']['catalog_gap_item_ids'] = [i['item_id'] for i in gaps]
    for role, coverage in result['coverage']['sources'].items():
        coverage['catalog_gap'] = sum(i['source_role'] == role for i in gaps)
    if gaps:
        result['limitations'].append(dict(code='catalog_gap', count=len(gaps),
            item_ids=[i['item_id'] for i in gaps], detail=CATALOG_GAP_NOTE))
    result['source_policy'] = {role: dict(reference_only=role in REFERENCE_ONLY_ROLES,
        note=REFERENCE_ONLY_NOTE if role in REFERENCE_ONLY_ROLES else None,
        gates_acceptance=role in GATING_ROLES) for role in result['coverage']['sources']}
    for role, policy in result['source_policy'].items():
        result['coverage']['sources'][role].update(source_policy=copy.deepcopy(policy),
            reference_only=policy['reference_only'], reference_note=policy['note'], gates_acceptance=policy['gates_acceptance'])
    result['limitations'].extend(dict(code='reference_only', source_role=role, reference_only=True,
        detail=REFERENCE_ONLY_NOTE) for role in REFERENCE_ONLY_ROLES)
    result['limitations'].extend([
        {'code': 'narrative_recall_not_certified', 'detail': '规则按原文分区，未建立全文语义识别完整性。'},
        {'code': 'transcription_accuracy_not_certified', 'detail': '已读完与转录可信、药品判清是独立指标。'},
        {'code': 'catalogue_types_not_independently_verified'},
        {'code': 'navigation_only', 'detail': '出处可导航；未签发实际交付原文的引用回执。'},
        {'code': 'no_execution_merge_or_dose_accumulation'},
    ])
    if frozen.get('facts_status', 'published') != 'published':
        result['limitations'].append({'code': 'facts_unavailable'})
    if not his and not frozen.get('page_count'):
        result['limitations'].append({'code': 'expected_page_count_unknown'})
    result['empty_statement'] = ({'code': 'no_medication_record_found_within_confirmed_scope',
        'confirmed_scope': {'version_id': result['version_id'], 'read_pages': [p['page_no'] for p in result['coverage']['pages'] if p['read']]},
        'whole_encounter_absence_established': False} if not result['items'] else None)
    return validate_medication_list(result)
