"""S4 deterministic inventory of persisted material; no recognition/model work.

The caller freezes an explicit input list in a read-only repeatable-read transaction.
Recording is a separate, atomic, revalidated transaction writing only two queue tables.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path

from fastapi import HTTPException
from app.core.database import fetch_all, fetch_one, utc_now_iso
from app.core.storage import require_local_path
from app.schemas.auth import CurrentUser
from app.services import patient_record_access as access, terminology_store as vocabulary
from app.services.terminology_vocabulary import match_key, match_term

PARSER_VERSION = 'persisted-material-inventory/v1'
REF_KEYS = {'version_id', 'parse_run_id', 'document_id', 'unit_id', 'page_no', 'row_no',
            'cell_columns', 'char_start', 'char_end', 'file_id', 'file_hash', 'sheet',
            'coordinate', 'anchor', 'run_id', 'structure_id'}


def decode(value, default):
    return json.loads(value) if isinstance(value, str) else default if value is None else value


def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(part)
    return h.hexdigest()


def actor(conn, user_id):
    row = fetch_one(conn, 'SELECT * FROM users WHERE user_id=%s', (user_id,))
    if not row or not row['is_active']:
        raise HTTPException(403, 'TERMINOLOGY_ACTOR_INACTIVE')
    user = CurrentUser(user_id, row['role'], '', 'inventory', row.get('access_profile') or 'standard',
                       is_clinical_reviewer=row['is_clinical_reviewer'])
    access.require_reader(user)
    return user


def safe_ref(source):
    # Never propagate excerpt, source_text, patient labels or server paths.
    return {k: source[k] for k in sorted(REF_KEYS) if source.get(k) is not None}


class Inventory:
    def __init__(self):
        self.occurrences = {}
        self.gaps = []
        self.coverage = Counter()
        self.bindings = []

    def gap(self, code, source=None, count=1):
        self.gaps.append({'code': code, 'source_ref': safe_ref(source or {}), 'count': count})

    def add(self, raw, dimension, source, *, owner_id, scope_id, snapshot,
            generation_id=None, identity=None, origin='mapped_cell'):
        if not isinstance(raw, str) or not raw.strip():
            self.coverage['missing_fields'] += 1
            return
        if len(raw) > 80:
            self.gap('term_exceeds_short_term_limit', source)
            return
        ref = safe_ref(source)
        located = (ref.get('unit_id') and (ref.get('cell_columns') or
                   type(ref.get('char_start')) is int and type(ref.get('char_end')) is int)) or (
                   ref.get('file_id') and ref.get('sheet') and ref.get('anchor'))
        if not located:
            self.gap('field_without_physical_location', ref)
            return
        raw_hash = hashlib.sha256(raw.encode()).hexdigest()
        # Logical M3 document, generation and matcher do not define a physical word.
        physical = {k: ref.get(k) for k in ('version_id', 'parse_run_id', 'unit_id', 'page_no',
                    'row_no', 'cell_columns', 'char_start', 'char_end', 'file_id', 'file_hash', 'sheet', 'anchor')}
        key = vocabulary.content_hash([physical, dimension, raw_hash])
        result = match_term(raw, dimension, snapshot) if dimension != 'unclassified' else {
            'status': 'unclassified', 'concept_id': None, 'recognized': False}
        observation = {'generation_id': generation_id, 'parser_version': PARSER_VERSION,
                       'terminology_ref': snapshot.ref, 'status': result['status'],
                       'concept_id': result['concept_id'], 'identity': identity or {}, 'origin': origin}
        item = self.occurrences.setdefault(key, {'occurrence_key': key, 'scope_id': scope_id,
            'dimension': dimension, 'raw_text': raw, 'raw_hash': raw_hash, 'owner_id': owner_id,
            'source_kind': 'patient_record' if ref.get('version_id') else 'table_material',
            'version_id': ref.get('version_id'), 'parse_run_id': ref.get('parse_run_id'),
            'generation_id': generation_id, 'source_ref': ref, 'observations': []})
        if observation not in item['observations']:
            item['observations'].append(observation)

    def report(self, *, counts_only=False):
        rows = list(self.occurrences.values())
        return summarize(rows, gaps=self.gaps, coverage=dict(self.coverage), counts_only=counts_only)


def summarize(rows, *, gaps=None, coverage=None, counts_only=False):
    counts, unknown = Counter(), Counter()
    for row in rows:
        # Historical observations remain immutable; this report is the latest observation view.
        status = row['observations'][-1]['status']
        counts[(row['scope_id'], row['dimension'], status)] += 1
        if status in {'unknown', 'ambiguous', 'broader_only', 'unclassified'}:
            unknown[(row['scope_id'], row['dimension'], row['raw_text'], status)] += 1
    result = {'schema_version': 'terminology-inventory/v1', 'occurrence_count': len(rows),
              'recognized_count': sum(n for (_, _, s), n in counts.items() if s == 'matched'),
              'counts': [dict(hospital_scope=h, dimension=d, status=s, count=n)
                         for (h, d, s), n in sorted(counts.items())],
              'coverage': coverage or {}, 'gap_counts': {}}
    gc = Counter()
    for gap in gaps or []: gc[gap['code']] += gap['count']
    result['gap_counts'] = dict(sorted(gc.items()))
    if not counts_only:
        result['top_unknown_terms'] = [dict(hospital_scope=h, dimension=d, raw_text=t, status=s, count=n)
            for (h, d, t, s), n in sorted(unknown.items(), key=lambda x: (-x[1], x[0]))[:50]]
        result['occurrences'] = rows
        result['coverage_gaps'] = gaps or []
    return result


def _checked_json(row, code, keys=()):
    try:
        if not row.get('artifact_path') or file_hash(row['artifact_path']) != row['artifact_sha256']:
            raise ValueError()
        data = json.loads(Path(row['artifact_path']).read_text())
        if any(data[k] != row[k] for k in keys): raise ValueError()
        return data
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError(code) from None


def _version(conn, version_id, user):
    row = access.version(conn, version_id, user)
    if row['status'] != 'active': raise HTTPException(409, 'TERMINOLOGY_VERSION_INACTIVE')
    return row


def _source_fields(inv, fields, sources, field_columns, context, origin, unit_texts=None):
    for dim in ('frequency', 'route'):
        raw = fields.get(dim + '_raw') or fields.get(dim)
        if raw is None: continue
        for s in sources:
            ref = dict(s)
            if dim not in s.get('field_spans', {}): continue
            raw = s['field_spans'][dim]
            if field_columns.get(dim):
                ref['cell_columns'] = field_columns[dim]
            else:
                text = (unit_texts or {}).get(s.get('unit_id'))
                if text is None:
                    inv.gap('fact_unit_text_unavailable', ref); continue
                offset = s.get('start', 0)
                end = s.get('end')
                window = text[offset:end]
                if window.count(raw) != 1:
                    inv.gap('fact_term_without_unique_span', ref); continue
                start = offset + window.index(raw)
                ref.update(char_start=start, char_end=start + len(raw))
            inv.add(raw, dim, ref, origin=origin, **context)


def scan_patient(conn, inv, request, user):
    version_id = request['version_id']
    v = _version(conn, version_id, user)
    inv.coverage['requested_versions'] += 1
    base = {'version_id': version_id, 'parse_run_id': request.get('parse_run_id') or v['parse_run_id']}
    try:
        path = require_local_path(v)
        if file_hash(path) != v['file_sha256']:
            raise ValueError('source_file_hash_mismatch')
        run = fetch_one(conn, """SELECT * FROM document_parse_runs WHERE parse_run_id=%s
            AND source_document_id=%s AND source_file_id=%s AND source_file_sha256=%s
            AND parse_strategy='complete_transcription'""",
            (base['parse_run_id'], v['document_id'], v['file_id'], v['file_sha256']))
        if not run: raise ValueError('parse_binding_missing')
    except OSError:
        inv.gap('source_file_unavailable', base); return
    except ValueError as exc:
        inv.gap(str(exc), base); return
    selected = vocabulary.select_for_version(conn, version_id)
    context = dict(owner_id=v['uploaded_by'], scope_id=selected['identity']['scope_id']
                   if selected['identity']['scope_id'] != 'public' else 'unknown-source',
                   snapshot=selected['snapshot'], identity=selected['identity'], generation_id=request.get('generation_id'))
    pages = fetch_all(conn, 'SELECT * FROM document_parse_pages WHERE parse_run_id=%s ORDER BY page_no', (run['parse_run_id'],))
    good_pages = set()
    import fitz
    with fitz.open(path) as pdf:
        expected_pages = pdf.page_count
    inv.coverage['requested_pages'] += expected_pages
    for p in pages:
        ref = dict(base, page_no=p['page_no'])
        if p['status'] not in {'success', 'low_confidence', 'suspected_blank'}:
            inv.gap('page_not_successful', ref); continue
        try:
            _checked_json(p, 'page_artifact_corrupt')
            if p.get('raw_response_path') and file_hash(p['raw_response_path']) != p['raw_response_sha256']:
                raise ValueError('page_artifact_corrupt')
        except (OSError, ValueError): inv.gap('page_artifact_corrupt', ref); continue
        good_pages.add(p['page_no']); inv.coverage['scanned_pages'] += 1
    if len(pages) < expected_pages: inv.gap('missing_page_rows', base, expected_pages - len(pages))
    g = fetch_one(conn, 'SELECT * FROM encounter_fact_generations WHERE generation_id=%s AND version_id=%s AND parse_run_id=%s',
                  (request.get('generation_id'), version_id, run['parse_run_id']))
    if not g:
        inv.gap('generation_missing', base)
        _scan_unmapped_units(conn, inv, base, good_pages)
        return
    structure = fetch_one(conn, 'SELECT * FROM patient_record_structures WHERE structure_id=%s AND version_id=%s AND parse_run_id=%s',
                          (g['structure_id'], version_id, run['parse_run_id']))
    try:
        if not structure or structure['status'] != 'complete': raise ValueError('structure_unavailable')
        _checked_json(structure, 'structure_artifact_corrupt', ('version_id', 'parse_run_id', 'input_hash'))
        frozen = decode(g['snapshot_json'], {})
        if any(frozen.get(k) != g[k] for k in ('version_id', 'parse_run_id', 'structure_id')):
            raise ValueError('generation_snapshot_binding_invalid')
    except ValueError as exc: inv.gap(str(exc), base); return
    inv.bindings.append({'kind': 'patient_record', 'version_id': version_id, 'file_hash': v['file_sha256'],
        'parse_run_id': run['parse_run_id'], 'generation_id': g['generation_id'], 'input_hash': g['input_hash'],
        'structure_id': g['structure_id'], 'structure_hash': structure['artifact_sha256'],
        'pages': [(p['page_no'], p['status'], p['artifact_sha256']) for p in pages]})
    inv.coverage['scanned_generations'] += 1
    works = fetch_all(conn, 'SELECT * FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index', (g['generation_id'],))
    inv.bindings[-1]['work_hash'] = vocabulary.content_hash([g['snapshot_json'], g['state_json'],
        [{k: w[k] for k in ('input_json', 'result_json', 'status')} for w in works]])
    maps = decode(g['state_json'], {}).get('maps', {})
    atoms_by_location = {}
    for work in works:
        w = decode(work['input_json'], {})
        result = decode(work['result_json'], {})
        if work['status'] != 'complete': inv.gap('work_' + work['status'], base)
        for o in result.get('outcomes', []):
            if o['status'] in {'success', 'extracted'}:
                inv.coverage['extracted_outcomes'] += 1
            else:
                inv.gap('outcome_' + o['status'], base)
        mapping = maps.get(w.get('signature'), {})
        if not mapping and w.get('header'):
            from app.services.patient_record_fact_table_rules import literal_mapping
            mapping = literal_mapping(w['header'], '') or {}
        mapped = {dim: [] for dim in ('frequency', 'route')}
        names = []
        for series in mapping.get('series', []):
            if series.get('dimension') != 'medication_order': continue
            for dim in mapped:
                col = series.get('columns', {}).get(dim, [])
                mapped[dim].extend([col] if type(col) is int else col)
            col = series.get('columns', {}).get('name', [])
            names.extend([col] if type(col) is int else col)
        for a in w.get('atoms', []):
            ref = dict(base, **{k: a[k] for k in ('unit_id', 'page_no', 'row_no', 'document_id') if k in a})
            if a.get('page_no') not in good_pages: continue
            atoms_by_location[(a.get('unit_id'), a.get('row_no'))] = a
            if a.get('header_no_fact'): continue
            cells = a.get('cells')
            if cells is None:
                inv.gap('narrative_not_exhaustively_scanned', ref); continue
            inv.coverage['requested_rows'] += 1
            if a.get('structure_defect') or a.get('irregular'):
                inv.gap('unreliable_table_structure', ref); continue
            # Persisted field mappings are independent of successful fact emission.
            cols = {dim: set(mapped[dim]) for dim in mapped}
            for fact in result.get('facts', []):
                if fact.get('dimension') == 'medication_order' and fact.get('atom_id') == a.get('atom_id'):
                    for dim in cols: cols[dim].update(fact.get('field_columns', {}).get(dim, []))
            any_mapping = False
            for dim, indices in cols.items():
                for col in sorted(indices):
                    if type(col) is not int or not 0 <= col < len(cells):
                        inv.gap('mapped_column_out_of_range', ref); continue
                    any_mapping = True
                    inv.add(cells[col], dim, dict(ref, cell_columns=[col]), **context)
            # Whole original usage cell survives even if an earlier parser discarded its remainder.
            for col in sorted(set(names)):
                if type(col) is int and 0 <= col < len(cells):
                    _name_suffix(inv, cells[col], dict(ref, cell_columns=[col]), context)
            if not any_mapping: inv.gap('row_without_frequency_route_mapping', ref)
            else: inv.coverage['scanned_mapped_rows'] += 1
    # Published facts plus checkpoint facts: no rerun of fact validation or models.
    facts = fetch_all(conn, "SELECT * FROM encounter_facts WHERE generation_id=%s AND dimension='medication_order'", (g['generation_id'],))
    for fact in facts:
        payload = decode(fact['payload_json'], {})
        sources = [dict(base, **decode(s['payload_json'], {})) for s in fetch_all(conn,
            'SELECT * FROM encounter_fact_sources WHERE generation_id=%s AND occurrence_id=%s',
            (g['generation_id'], fact['occurrence_id'])) if s['page_no'] in good_pages]
        # A mapped raw cell is authoritative; normalized fields must never replace it.
        sources = [s for s in sources if not atoms_by_location.get((s.get('unit_id'), s.get('row_no')), {}).get('cells')]
        _source_fields(inv, payload.get('fields', {}), sources, payload.get('field_columns', {}), context, 'stored_fact', {u['unit_id']: u.get('full_text', '') for u in frozen.get('units', [])})
    _scan_projection(inv, dict(frozen, generation_id=g['generation_id'],
        file_sha256=v['file_sha256'], encounter_id=v['encounter_id'], input_hash=g['input_hash'],
        facts=[dict(f, payload=decode(f['payload_json'], {}),
           sources=[dict(base, **decode(x['payload_json'], {})) for x in fetch_all(conn,
           'SELECT * FROM encounter_fact_sources WHERE generation_id=%s AND occurrence_id=%s',
           (g['generation_id'], f['occurrence_id']))]) for f in facts],
        page_count=expected_pages, facts_status=g['status'], page_statuses=pages), context, good_pages, atoms_by_location)
    if not works: inv.gap('work_items_missing', base)
    frozen_units = {u['unit_id'] for u in frozen.get('units', [])}
    covered_units = {uid for uid, _ in atoms_by_location}
    for uid in sorted(frozen_units - covered_units): inv.gap('unit_without_persisted_work', dict(base, unit_id=uid))
    inv.gap('free_text_not_exhaustively_scanned', base)


def _name_suffix(inv, raw, ref, context):
    # Existing bounded medication dose grammar locates the suffix, never drug-name letters.
    from app.services.patient_record_medication_projection import DOSE
    dose = DOSE.search(raw)
    if not dose: return
    tail = raw[dose.end():]
    if not tail.strip(): return
    start = dose.end() + len(tail) - len(tail.lstrip())
    end = len(raw.rstrip())
    term = raw[start:end]
    matches = [(d, match_term(term, d, context['snapshot'])) for d in ('route', 'frequency')]
    hit = [d for d, m in matches if m['status'] in {'matched', 'ambiguous', 'broader_only'}]
    dim = hit[0] if len(hit) == 1 else 'unclassified'
    inv.add(term, dim, dict(ref, char_start=start, char_end=end), origin='original_usage_suffix', **context)
    if dim == 'unclassified': inv.gap('unclassified_usage_remainder', ref)


def _scan_unmapped_units(conn, inv, base, good_pages):
    for u in fetch_all(conn, 'SELECT unit_id,page_no,unit_type FROM document_content_units WHERE parse_run_id=%s', (base['parse_run_id'],)):
        if u['page_no'] in good_pages:
            inv.gap('unit_without_generation_mapping', dict(base, unit_id=u['unit_id'], page_no=u['page_no']))


def collect(conn, requests, user_id):
    for setting, expected in [('transaction_read_only', 'on'), ('transaction_isolation', 'repeatable read')]:
        if conn.execute('SHOW ' + setting).fetchone()[setting] != expected:
            raise ValueError('inventory_read_only_repeatable_read_required')
    user = actor(conn, user_id)
    inv = Inventory()
    for request in requests:
        try:
            if 'version_id' in request: scan_patient(conn, inv, request, user)
            elif 'table_run_id' in request: scan_table(conn, inv, request, user)
            else: raise ValueError('inventory_input_invalid')
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            inv.gap('structured_material_corrupt_or_unavailable',
                    {'version_id': request.get('version_id'), 'run_id': request.get('table_run_id')})
    return inv


def _table_file(conn, file_id, user):
    from app.services.visibility_policy import visibility_where_for_files
    from app.core.private_file_sources import exclude_private_source_channels
    sql, params = visibility_where_for_files(user_id=user.user_id, is_admin=user.is_admin, table_alias='f')
    row = fetch_one(conn, f"""SELECT f.* FROM files f WHERE f.file_id=%s AND f.lifecycle_status='active'
        AND {exclude_private_source_channels('f.source_channel')}
        AND COALESCE(f.source_channel,'') <> 'sentinel' AND {sql}""", (file_id, *params))
    if not row: raise HTTPException(404, 'TERMINOLOGY_TABLE_FILE_NOT_FOUND')
    return row




def _frozen_table_rows(conn, run_id, *, lock=False):
    from app.services.user_table_review import PROFILE, ITERATION_ID
    return fetch_all(conn, """SELECT frozen_input_json FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND profile=%s AND iteration_node_id=%s ORDER BY item_index"""
        + (' FOR SHARE' if lock else ''), (run_id, PROFILE, ITERATION_ID))


def scan_table(conn, inv, request, user):
    from app.services.user_table_review import PROFILE
    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (request['table_run_id'],))
    if not run or not (user.is_admin or run['user_id'] == user.user_id):
        raise HTTPException(404, 'TERMINOLOGY_TABLE_RUN_NOT_FOUND')
    inv.coverage['requested_table_runs'] += 1
    marker = decode(run['inputs_json'], {}).get('_table_review')
    if not marker or marker.get('kind') != PROFILE:
        inv.gap('table_material_not_frozen', {'run_id': run['run_id']}); return
    file_id = marker['inputs']['file']
    f = _table_file(conn, file_id, user)
    ref = {'file_id': file_id, 'file_hash': f['file_sha256'], 'run_id': run['run_id']}
    try:
        if file_hash(f['stored_path']) != f['file_sha256']: raise ValueError()
    except (OSError, ValueError, TypeError): inv.gap('table_source_file_corrupt', ref); return
    snapshot = vocabulary.current_public(conn)
    context = dict(owner_id=f['owner_user_id'] or f['uploaded_by'], scope_id='unknown-source', snapshot=snapshot)
    rows = _frozen_table_rows(conn, run['run_id'])
    if len(rows) != marker['item_count']: inv.gap('table_frozen_items_missing', ref)
    frozen_hash = vocabulary.content_hash([decode(r['frozen_input_json'], {}) for r in rows])
    inv.bindings.append(dict(kind='table_material', run_id=run['run_id'], file_id=file_id,
                             file_hash=f['file_sha256'], frozen_hash=frozen_hash, marker_hash=vocabulary.content_hash(marker)))
    # Only explicit calculation mappings assign semantic dimensions. User labels
    # and model interpretations never turn an unmapped cell into a known term.
    mapping = decode(marker['inputs'].get('mapping'), {}).get('supply_days_mapping') or {}
    for row in rows:
        obj = decode(row['frozen_input_json'], {})
        inv.coverage['requested_table_rows'] += len(obj.get('rows', []))
        cells = list((obj.get('cell_refs') or {}).values())
        for dim in ('frequency', 'route'):
            selected = [c for c in cells if mapping.get(dim) and c.get('field') == mapping[dim]]
            if not selected:
                inv.gap('table_field_not_mapped', ref); continue
            for cell in selected:
                if cell.get('file_id') != file_id or cell.get('file_hash') != f['file_sha256']:
                    inv.gap('table_cell_binding_invalid', ref); continue
                inv.add(cell.get('raw_text', cell.get('value')), dim, dict(ref, **safe_ref(cell)), **context)
        inv.coverage['scanned_table_rows'] += len(obj.get('rows', []))
    inv.gap('table_unmapped_columns_not_scanned', ref)


def record(conn, inventory, user_id):
    """Incremental upserts; retries never reset review state. Caller owns commit.

    Revalidate bindings in this transaction before inserting. Queue failures roll
    back the entire batch; rerunning the same manifest is the recovery mechanism.
    """
    user = actor(conn, user_id)
    if user.role != 'admin' and (user.role == 'viewer' or not user.is_clinical_reviewer):
        raise HTTPException(403, 'TERMINOLOGY_HUMAN_PERMISSION_REQUIRED')
    with conn.transaction():
        for binding in inventory.bindings:
            if binding['kind'] == 'patient_record':
                v = _version(conn, binding['version_id'], user)
                if v['parse_run_id'] != binding['parse_run_id'] or v['file_sha256'] != binding['file_hash']:
                    raise ValueError('inventory_source_drift')
                if file_hash(v['stored_path']) != binding['file_hash']: raise ValueError('inventory_source_drift')
                g = fetch_one(conn, 'SELECT input_hash,structure_id,snapshot_json,state_json FROM encounter_fact_generations WHERE generation_id=%s AND version_id=%s FOR SHARE',
                              (binding['generation_id'], binding['version_id']))
                if not g or g['input_hash'] != binding['input_hash'] or g['structure_id'] != binding['structure_id']:
                    raise ValueError('inventory_generation_drift')
                works = fetch_all(conn, 'SELECT input_json,result_json,status FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index FOR SHARE', (binding['generation_id'],))
                if vocabulary.content_hash([g['snapshot_json'], g['state_json'], [dict(w) for w in works]]) != binding['work_hash']:
                    raise ValueError('inventory_work_drift')
                s = fetch_one(conn, 'SELECT * FROM patient_record_structures WHERE structure_id=%s FOR SHARE', (g['structure_id'],))
                if s['artifact_sha256'] != binding['structure_hash']: raise ValueError('inventory_structure_drift')
                _checked_json(s, 'inventory_structure_drift', ('version_id', 'parse_run_id', 'input_hash'))
                pages = fetch_all(conn, 'SELECT * FROM document_parse_pages WHERE parse_run_id=%s ORDER BY page_no FOR SHARE', (binding['parse_run_id'],))
                if [(p['page_no'], p['status'], p['artifact_sha256']) for p in pages] != binding['pages']:
                    raise ValueError('inventory_page_drift')
                for p in pages:
                    if p['status'] in {'success', 'low_confidence', 'suspected_blank'}:
                        _checked_json(p, 'inventory_page_drift')
                        if p.get('raw_response_path') and file_hash(p['raw_response_path']) != p['raw_response_sha256']:
                            raise ValueError('inventory_page_drift')
            elif binding['kind'] == 'table_material':
                run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (binding['run_id'],))
                if not run or not (user.is_admin or run['user_id'] == user.user_id):
                    raise HTTPException(404, 'TERMINOLOGY_TABLE_RUN_NOT_FOUND')
                marker = decode(run['inputs_json'], {}).get('_table_review')
                if vocabulary.content_hash(marker) != binding['marker_hash']: raise ValueError('inventory_table_drift')
                f = _table_file(conn, binding['file_id'], user)
                if file_hash(f['stored_path']) != binding['file_hash']: raise ValueError('inventory_source_drift')
                rows = _frozen_table_rows(conn, binding['run_id'], lock=True)
                if vocabulary.content_hash([decode(r['frozen_input_json'], {}) for r in rows]) != binding['frozen_hash']:
                    raise ValueError('inventory_table_drift')
            else:
                raise ValueError('inventory_binding_unsupported')
        inserted = 0
        for item in inventory.occurrences.values():
            if item['version_id']:
                v = _version(conn, item['version_id'], user)
                if v['uploaded_by'] != item['owner_id']: raise ValueError('inventory_owner_drift')
                identity = vocabulary.select_for_version(conn, item['version_id'])['identity']
                if any(o.get('identity') != identity for o in item['observations']): raise ValueError('inventory_identity_drift')
            else:
                _table_file(conn, item['source_ref']['file_id'], user)
            candidate = None
            if any(o['status'] in {'unknown', 'ambiguous', 'broader_only', 'unclassified'} for o in item['observations']):
                candidate = vocabulary.content_hash([item['scope_id'], item['dimension'], item['raw_hash']])
                conn.execute("""INSERT INTO terminology_candidates
                    (candidate_id,scope_id,dimension,raw_text,raw_hash,match_key,created_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(scope_id,dimension,raw_hash) DO NOTHING""",
                    (candidate, item['scope_id'], item['dimension'], item['raw_text'], item['raw_hash'], match_key(item['raw_text']), utc_now_iso()))
            existing = fetch_one(conn, 'SELECT * FROM terminology_occurrences WHERE occurrence_key=%s FOR UPDATE', (item['occurrence_key'],))
            if existing and any(existing[k] != item[k] for k in ('scope_id', 'dimension', 'owner_id', 'raw_hash')):
                raise ValueError('inventory_occurrence_scope_drift')
            added = fetch_one(conn, """INSERT INTO terminology_occurrences
                (occurrence_key,candidate_id,scope_id,dimension,raw_text,raw_hash,owner_id,source_kind,
                 version_id,parse_run_id,generation_id,source_ref_json,observations_json,created_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s)
                ON CONFLICT(occurrence_key) DO NOTHING RETURNING occurrence_key""",
                (item['occurrence_key'], candidate, *[item[k] for k in ('scope_id', 'dimension', 'raw_text', 'raw_hash', 'owner_id', 'source_kind', 'version_id', 'parse_run_id', 'generation_id')],
                 vocabulary.canonical(item['source_ref']), vocabulary.canonical(item['observations']), utc_now_iso()))
            if added: inserted += 1
            else:
                # Lock after conflicting insert too, so concurrent collectors do not lose history.
                existing = fetch_one(conn, 'SELECT * FROM terminology_occurrences WHERE occurrence_key=%s FOR UPDATE', (item['occurrence_key'],))
                if any(existing[k] != item[k] for k in ('scope_id', 'dimension', 'owner_id', 'raw_hash')):
                    raise ValueError('inventory_occurrence_scope_drift')
                history = existing['observations_json']
                for o in item['observations']:
                    if o not in history: history.append(o)
                conn.execute('UPDATE terminology_occurrences SET observations_json=%s::jsonb,candidate_id=COALESCE(candidate_id,%s) WHERE occurrence_key=%s',
                             (vocabulary.canonical(history), candidate, item['occurrence_key']))
        return inserted


def visible_occurrences(conn, user_id):
    """Filter source ACL before returning raw terms or computing aggregate counts."""
    user = actor(conn, user_id)
    rows = []
    for row in fetch_all(conn, 'SELECT * FROM terminology_occurrences ORDER BY created_at,occurrence_key'):
        try:
            if row['source_kind'] == 'patient_record': _version(conn, row['version_id'], user)
            else:
                run = fetch_one(conn, 'SELECT user_id FROM general_runs WHERE run_id=%s', (row['source_ref_json']['run_id'],))
                if not run or not (user.is_admin or run['user_id'] == user.user_id): continue
                _table_file(conn, row['source_ref_json']['file_id'], user)
        except HTTPException: continue
        row['source_ref'] = row.pop('source_ref_json')
        row['observations'] = row.pop('observations_json')
        rows.append(row)
    return rows


def visible_report(conn, user_id, *, counts_only=False):
    return summarize(visible_occurrences(conn, user_id), counts_only=counts_only)


def _scan_projection(inv, frozen, context, good_pages, atoms):
    # Existing pure projection of frozen transcription; never reschedule recognition.
    from app.services.patient_record_medication_projection import catalog_from_text
    from app.services.patient_record_medication_service import compute_medication_list
    resources = Path(__file__).resolve().parents[1] / 'retrieval/linearrag/resources'
    try:
        catalog = catalog_from_text((resources / 'drug_names.txt').read_text(),
                                    (resources / 'drug_aliases.txt').read_text())
        projection = compute_medication_list(frozen, catalog)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        inv.gap('medication_projection_unavailable', {'version_id': frozen['version_id']})
        return
    inv.coverage['scanned_medication_projections'] += 1
    scan_projection(inv, projection, context, good_pages, atoms)


def scan_projection(inv, projection, context, good_pages, atoms=None):
    for bucket in ('items', 'unresolved_items', 'excluded_items'):
        for item in projection.get(bucket, []):
            inv.coverage['projection_items'] += 1
            for dim in ('frequency', 'route'):
                raw = item.get(dim + '_raw')
                if not raw: continue  # Never use normalized fallbacks as source text.
                for source in item.get('field_sources', {}).get(dim, []):
                    if source.get('page_no') not in good_pages: continue
                    ref = safe_ref(source)
                    # A saved projection cannot turn a recognized substring of an
                    # unknown/conditional mapped field into a recognized occurrence.
                    whole_field = any(x['dimension'] == dim and all(x['source_ref'].get(k) == ref.get(k)
                        for k in ('version_id','parse_run_id','unit_id','row_no','cell_columns'))
                        and 'char_start' not in x['source_ref'] for x in inv.occurrences.values())
                    if whole_field: continue
                    text = source.get('excerpt', '')
                    atom = (atoms or {}).get((ref.get('unit_id'), ref.get('row_no')))
                    cols = ref.get('cell_columns', [])
                    if atom and len(cols) == 1 and 0 <= cols[0] < len(atom.get('cells', [])):
                        text = atom['cells'][cols[0]]
                        offset = 0
                    else:
                        offset = ref.get('char_start', 0)
                    if text.count(raw) != 1:
                        inv.gap('projection_term_without_unique_span', ref); continue
                    start = text.index(raw)
                    if cols and raw == text:
                        ref.pop('char_start', None); ref.pop('char_end', None)
                    else:
                        ref.update(char_start=offset + start, char_end=offset + start + len(raw))
                    inv.add(raw, dim, ref, origin='medication_projection', **context)
    for gap in projection.get('limitations', []): inv.gap('projection_limitation', gap)
    for gap in projection.get('coverage', {}).get('missing_spans', []):
        inv.gap('projection_unclassified_text_span', gap)
