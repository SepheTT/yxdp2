"""One exact table, one literal equality, one initial candidate. No semantic approval."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import time

from app.services.document_source_reading_service import (
    DocumentSourceReadingError, _resolve_bound_canonical_scope, _load_rows_by_chunk_ids,
    _open_ref_payload, _hash_payload, open_bound_units, MAX_OPEN_UNITS,
)

VERSION = "single-table-literal-result/v1"
KEY = "table_result_policy"


def validate_selection(value):
    if (not isinstance(value, dict) or set(value) != {"unit_ref", "column", "equals", "output_column"}
            or any(not isinstance(v, str) or not v or len(v) > 256 for v in value.values())):
        raise DocumentSourceReadingError("table_result_selection_invalid")
    return dict(value)


def table_plan(ir, projection, table_id, selection):
    """Called only on loader-validated same-generation IR/projection. Fail closed on complex matrices."""
    if selection is not None:
        validate_selection(selection)
    tables = [t for t in ir['tables'] if t['table_id'] == table_id]
    if len(tables) != 1:
        raise DocumentSourceReadingError('table_result_table_missing')
    t = tables[0]
    rows = [r for r in ir['table_rows'] if r['table_id'] == table_id]
    ids = t['row_ids']
    if (t.get('matrix_status') != 'matrix_safe' or len(ids) != t['row_count']
            or len(set(ids)) != len(ids) or Counter(r['row_id'] for r in rows) != Counter(ids)
            or sorted(r['row_index'] for r in rows) != list(range(1,t['row_count']+1))):
        raise DocumentSourceReadingError('table_result_members_incomplete')
    headers = [r for r in rows if r['is_header']]
    if len(headers) != 1 or t['header_rows_json'] != [headers[0]['row_index']]:
        raise DocumentSourceReadingError('table_result_complex_header')
    slots = t['slot_map']
    positions = [(s['row_index'],s['column_index']) for s in slots]
    expected = {(r,c) for r in range(1,t['row_count']+1) for c in range(1,t['column_count']+1)}
    if (set(positions) != expected or len(positions) != len(expected)
            or any(s['table_id'] != table_id or s['slot_kind'] != 'origin'
                   or s['rowspan'] != 1 or s['colspan'] != 1
                   or s['cell_value_state'] not in {'source_value','source_blank'} for s in slots)):
        raise DocumentSourceReadingError('table_result_matrix_unsupported')
    cells = {c['cell_id']:c for c in ir['table_cells'] if c['table_id'] == table_id}
    if len(cells) != len(slots) or any(s['cell_id'] not in cells or cells[s['cell_id']]['text'] != s['text'] for s in slots):
        raise DocumentSourceReadingError('table_result_cell_binding_invalid')
    header = {s['column_index']:s['text'] for s in slots if s['row_index']==headers[0]['row_index']}
    def column(label):
        matches=[i for i,text in header.items() if text==label]
        if len(matches)!=1:raise DocumentSourceReadingError('table_result_column_not_unique')
        return matches[0]
    selected_col, output_col = (column(selection['column']), column(selection['output_column'])) if selection is not None else (None, None)
    by_pos={(s['row_index'],s['column_index']):s for s in slots}
    chunks=[c for c in projection['chunks'] if c.get('source_ref',{}).get('table_id')==table_id
            and c['source_ref'].get('unit_kind')=='table_row']
    by_row={}
    for c in chunks:by_row.setdefault(c['source_ref'].get('row_id'),[]).append(c)
    if set(by_row)!=set(ids) or any(len(v)!=1 for v in by_row.values()):
        raise DocumentSourceReadingError('table_result_projection_members_incomplete')
    for c in chunks:
        ref=c['source_ref']
        if (ref.get('window_count')!=1 or ref.get('window_index')!=1
                or c['parse_run_id']!=ir['parse_run_id'] or c['projection_id']!=projection['projection_id']):
            raise DocumentSourceReadingError('table_result_projection_scope_invalid')
    matched=[]
    for row in sorted(rows,key=lambda r:r['row_index']):
        if row['is_header'] or selection is None:continue
        cell=by_pos[row['row_index'],selected_col]; label=by_pos[row['row_index'],output_col]
        # Blanks remain unknown/raw blank; they are never treated as a negative mark.
        if cell['cell_value_state']=='source_value' and cell['text']==selection['equals']:
            if label['cell_value_state']!='source_value' or not label['text']:
                raise DocumentSourceReadingError('table_result_output_value_missing')
            matched.append({'row_id':row['row_id'],'label':label['text'],'value':cell['text'],
                            'chunk_id':by_row[row['row_id']][0]['chunk_id']})
    return {'schema_version':VERSION,'table_id':table_id,'selection':dict(selection) if selection is not None else None,
            'headers':{str(k):v for k,v in header.items()},'captions':t['caption'],'footnotes':t['footnote'],
            'row_ids':list(ids),'chunks':[by_row[r][0] for r in ids], 'matches':matched,
            'parse_run_id':ir['parse_run_id'],'projection_id':projection['projection_id'],
            'document_ir_hash':ir['ir_hash'],'projection_hash':projection['projection_hash']}


def _table_groups(ir):
    from app.services.document_retrieval_projection_service import resolve_table_continuations
    tables = resolve_table_continuations(ir)["tables"]
    parents = {table["table_id"]: table.get("_continuation_source_table_id") for table in tables}
    roots = {}
    for table_id in parents:
        root, seen = table_id, set()
        while parents.get(root) and root not in seen:
            seen.add(root)
            root = parents[root]
        roots[table_id] = root
    groups = {}
    for table in sorted(tables, key=lambda value: value.get("order_index") or 0):
        table_id = table["table_id"]
        groups.setdefault(roots[table_id], []).append(table_id)
    return roots, groups


def bind_table(ir, selector):
    """Resolve the question selector from the complete same-version table inventory."""
    import re
    from unicodedata import normalize
    roots, groups = _table_groups(ir)
    if not selector:
        return None, roots, groups, None
    def key(value):
        return "".join(normalize("NFKC", value).split()).strip("《》:：。．.")
    captions = {t["table_id"]: [key(v) for v in t.get("caption", ())] for t in ir["tables"]}
    numbers = []
    for number in selector["numbers"]:
        numbers.append({roots[t] for t, values in captions.items() if any(
            re.match(rf"^(?:续)?表{re.escape(number)}(?![0-9])", v) for v in values)})
    titles = []
    for title in selector["titles"]:
        expected = key(title)
        titles.append({roots[t] for t, values in captions.items() if any(
            v == expected or re.sub(r"^(?:续)?表[0-9]+[.、:：-]?", "", v) == expected for v in values)})
    candidates = set().union(*numbers, *titles)
    if len(candidates) > 1:
        raise DocumentSourceReadingError("table_result_requested_table_ambiguous")
    if not candidates or not all(numbers) or not numbers and not all(titles):
        raise DocumentSourceReadingError("table_result_requested_table_missing")
    root = next(iter(candidates))
    actual_title = next((title for t in ir["tables"] if t["table_id"] == root for title in t.get("caption", ())), None)
    return root, roots, groups, actual_title if titles and not all(titles) else None


def read_table(conn, *, invocation, context, auth, seed, selection, budget, binding_id,
               check_execution=None, allow_partial=False, previously_read=(), reserve_read_actions=0,
               table_selector=None):
    from app.core.database import fetch_one
    from app.services.document_ir_repository_service import load_document_ir_view
    from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
    from app.services.document_retrieval_gateway import _DeadlineBudget, _deadline_connection
    deadline=invocation['deadline_at']
    if isinstance(deadline,str):deadline=datetime.fromisoformat(deadline.replace('Z','+00:00'))
    clock=_DeadlineBudget(time.monotonic()+max(0,(deadline-datetime.now(timezone.utc)).total_seconds()))
    guarded=_deadline_connection(conn,clock)
    def check():
        clock.check('table_result_cancel')
        if check_execution is not None:
            # New read-only Q&A owns a Chat-turn execution, not a fake domain job.
            check_execution()
            return
        row=fetch_one(guarded,"""SELECT job.cancel_requested_at,host.state
            FROM domain_tool_jobs job JOIN domain_tool_invocations inv USING(invocation_id)
            JOIN agent_host_runs host ON host.runtime_run_id=inv.run_id
            WHERE job.invocation_id=%s""", (invocation['invocation_id'],))
        if not row or row['cancel_requested_at'] is not None or row['state'] != 'active':
            raise DocumentSourceReadingError('table_result_cancelled')
    check()
    resolved,exact=_resolve_bound_canonical_scope(guarded,context=context,authorization_context=auth)
    if (seed.get('source_type')!='table_row' or seed.get('exact_evidence_scope') != {
            'doc_id':exact.doc_id,'active_parse_run_id':exact.active_parse_run_id,
            'active_projection_id':exact.active_projection_id,'retrieval_tier':exact.retrieval_tier}):
        raise DocumentSourceReadingError('table_result_seed_scope_invalid')
    ir=load_document_ir_view(guarded,exact.active_parse_run_id)['document_ir']
    if ir['ir_hash']!=context['document_ir_hash'] or ir['source_file_sha256']!=context['source_file_sha256']:
        raise DocumentSourceReadingError('table_result_ir_identity_invalid')
    record=fetch_one(guarded,'SELECT * FROM document_retrieval_projections WHERE projection_id=%s',(exact.active_projection_id,))
    if not record or record['source_document_id']!=exact.doc_id or record['parse_run_id']!=exact.active_parse_run_id:
        raise DocumentSourceReadingError('table_result_projection_identity_invalid')
    projection=load_retrieval_projection(record,document_ir=ir)
    table_id=(seed.get('structural_ref') or {}).get('table_id')
    if table_selector is not None:
        requested, roots, groups, _ = bind_table(ir, table_selector)
        if requested is not None and roots.get(table_id) != requested:
            raise DocumentSourceReadingError("table_result_seed_outside_requested_table")
    plan=table_plan(ir,projection,table_id,selection)
    if table_selector is not None:
        plan["table_group_ids"] = groups[roots[table_id]]
        plan["physical_pages"] = sorted({c["page_no"] for c in plan["chunks"] if type(c.get("page_no")) is int})
    if seed['chunk_id'] not in {c['chunk_id'] for c in plan['chunks']}:
        raise DocumentSourceReadingError('table_result_seed_not_member')
    units=[]
    # Reuse only exact already-delivered units, after the same live identity/ACL
    # revalidation. No text-based dedup and no free re-read of an unknown attempt.
    if previously_read:
        from app.services.document_source_reading_service import revalidate_selected_query_units
        members = {c['chunk_id'] for c in plan['chunks']}
        units = [u for u in previously_read if u.get('doc_id') == exact.doc_id
            and u.get('parse_run_id') == exact.active_parse_run_id
            and u.get('projection_id') == exact.active_projection_id and u.get('chunk_id') in members]
        if len({u['chunk_id'] for u in units}) != len(units):
            raise DocumentSourceReadingError('table_result_duplicate_delivery')
        if units:
            revalidate_selected_query_units(guarded, context=context, authorization_context=auth,
                selected_candidates=units)
    delivered = {u['chunk_id'] for u in units}
    pending = [c for c in plan['chunks'] if c['chunk_id'] not in delivered]
    if reserve_read_actions not in (0, 1) or (reserve_read_actions and not allow_partial):
        raise DocumentSourceReadingError('table_result_reserve_invalid')
    required_opens = (len(pending) + MAX_OPEN_UNITS - 1) // MAX_OPEN_UNITS
    defer_expansion = bool(reserve_read_actions and required_opens >
        max(0, budget.max_actions - budget.action_count - reserve_read_actions))
    if defer_expansion:
        plan['incomplete_reason'] = 'reading_actions_reserved_for_lookup'
    for offset in range(0,len(pending),MAX_OPEN_UNITS):
        if defer_expansion:
            break
        check()
        batch=pending[offset:offset+MAX_OPEN_UNITS]
        if allow_partial and (budget.action_count >= budget.max_actions or not budget.remaining_bytes):
            break
        descriptors=[]
        for c in batch:
            # Navigation is issued from the exact validated projection; Open below
            # independently reloads the live authorized row and checks this binding.
            row={**c,'kb_chunk_id':c['chunk_id']}
            payload=_open_ref_payload(exact_scope=exact,scope_hash=resolved.authorization_scope_hash,session_id=binding_id,row=row)
            descriptors.append({'open_ref':_hash_payload(payload),'_host_identity':payload})
        try:
            opened=open_bound_units(guarded,context=context,authorization_context=auth,descriptors=descriptors,
                selected_open_refs=[d['open_ref'] for d in descriptors],budget=budget,
                issued_authorization_session_id=binding_id,authorization_binding_id=binding_id,
                supported_source_types={'table_row'})
            units.extend(opened['complete_units'])
        except DocumentSourceReadingError as exc:
            # Preserve charged actions/bytes and only prior successfully returned
            # batches. Other failures (ACL/hash/version/cancel) still abort.
            if not allow_partial or str(exc) not in {
                    'reading_action_budget_exhausted', 'reading_text_budget_exhausted',
                    'open_complete_unit_budget_exhausted'}:
                raise
            plan['incomplete_reason'] = str(exc)
            break
    check()
    plan['complete'] = Counter(u['chunk_id'] for u in units)==Counter(c['chunk_id'] for c in plan['chunks'])
    if not plan['complete']:
        if not allow_partial:
            raise DocumentSourceReadingError('table_result_delivery_incomplete')
        plan.setdefault('incomplete_reason', 'reading_capacity_exhausted')
    by_chunk = {u['chunk_id']: u for u in units}
    units = [by_chunk[c['chunk_id']] for c in plan['chunks'] if c['chunk_id'] in by_chunk]
    plan['delivered_chunk_ids'] = [u['chunk_id'] for u in units]
    return plan,units


def initial_segments(plan, units):
    """Create text and refs together. Existing candidate validator remains authoritative."""
    if plan.get('complete') is not True:
        raise DocumentSourceReadingError('table_result_delivery_incomplete')
    by_chunk={u['chunk_id']:u for u in units}
    if len(by_chunk)!=len(units) or set(by_chunk)!= {c['chunk_id'] for c in plan['chunks']}:
        raise DocumentSourceReadingError('table_result_delivery_incomplete')
    selection=plan['selection'];matches=plan['matches'];segments=[]
    caption='；'.join(plan['captions'])
    for start in range(0,len(matches),4):
        batch=matches[start:start+4]
        segments.append({'text':f'《{caption}》中，“{selection["column"]}”列原值为“{selection["equals"]}”的条目：'+
                         '、'.join(m['label'] for m in batch)+'。',
                         'evidence_refs':[by_chunk[m['chunk_id']]['candidate_id'] for m in batch]})
    if not matches:
        # No evidence-free universal absence statement and no fabricated row reference.
        raise DocumentSourceReadingError('table_result_empty_requires_normal_answer')
    notes='；'.join(plan['footnotes'])
    if notes:
        # Every structured row must really carry these whole-table notes in its verified view.
        first=by_chunk[matches[0]['chunk_id']]
        if any(note not in first['text'] for note in plan['footnotes']):
            raise DocumentSourceReadingError('table_result_footnote_binding_missing')
        segments.append({'text':'原表备注：'+notes,'evidence_refs':[first['candidate_id']]})
    if len(segments)>6:
        raise DocumentSourceReadingError('table_result_candidate_capacity_exceeded')
    return segments


TABLE_GROUP_MAX_ROWS = 40


def read_table_group(conn, *, context, auth, seed, budget, binding_id, check_execution,
                     previously_read=(), max_rows=TABLE_GROUP_MAX_ROWS):
    """Open the other rows of a delivered row's table, continuation parts included.

    A row of a small table is rarely readable alone: weight or age bands and
    their neighbours decide which row applies. Opens are bounded by the turn's
    bytes, not its actions; a larger table stays row-addressed.
    """
    from app.services.document_ir_repository_service import load_document_ir_view
    from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
    from app.services.document_source_reading_service import ReadingBudget
    from app.core.database import fetch_all, fetch_one
    check_execution()
    resolved, exact = _resolve_bound_canonical_scope(conn, context=context, authorization_context=auth)
    if seed.get('source_type') != 'table_row' or seed.get('exact_evidence_scope') != {
            'doc_id': exact.doc_id, 'active_parse_run_id': exact.active_parse_run_id,
            'active_projection_id': exact.active_projection_id, 'retrieval_tier': exact.retrieval_tier}:
        raise DocumentSourceReadingError('table_result_seed_scope_invalid')
    ir = load_document_ir_view(conn, exact.active_parse_run_id)['document_ir']
    if ir['ir_hash'] != context['document_ir_hash'] or ir['source_file_sha256'] != context['source_file_sha256']:
        raise DocumentSourceReadingError('table_result_ir_identity_invalid')
    record = fetch_one(conn, 'SELECT * FROM document_retrieval_projections WHERE projection_id=%s',
                       (exact.active_projection_id,))
    if not record or record['source_document_id'] != exact.doc_id or record['parse_run_id'] != exact.active_parse_run_id:
        raise DocumentSourceReadingError('table_result_projection_identity_invalid')
    table_id = (seed.get('structural_ref') or {}).get('table_id')
    roots, groups = _table_groups(ir)
    tables = groups.get(roots.get(table_id), [])
    state = {'kind': 'table_group', 'document_id': exact.doc_id, 'table_ids': tables,
             'scope': '仅该同版表格（含续表），不代表全文'}
    # Count the group's row windows from the stored projection rows before the
    # whole-document projection is verified (minutes for a large catalogue).
    stored = fetch_all(conn, """SELECT kb_chunk_id FROM kb_chunks
        WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s
          AND source_ref_json::jsonb->>'unit_kind'='table_row'
          AND source_ref_json::jsonb->>'table_id'=ANY(%s)""",
        (exact.doc_id, exact.active_parse_run_id, exact.active_projection_id, list(tables))) if tables else []
    if len(stored) > max_rows:
        if seed['chunk_id'] not in {row['kb_chunk_id'] for row in stored}:
            raise DocumentSourceReadingError('table_result_seed_not_member')
        return [], {**state, 'expected_rows': len(stored), 'complete': False, 'delivered_rows': 0,
                    'reason': 'table_group_too_large'}
    projection = load_retrieval_projection(record, document_ir=ir)
    rank = {t: i for i, t in enumerate(tables)}
    members = sorted((c for c in projection['chunks']
                      if c.get('source_ref', {}).get('unit_kind') == 'table_row'
                      and c['source_ref'].get('table_id') in rank),
                     key=lambda c: (rank[c['source_ref']['table_id']], c['source_ref'].get('row_index') or 0,
                                    c['source_ref'].get('window_index') or 1))
    state = {**state, 'expected_rows': len(members)}
    if len(members) <= max_rows:
        state['ordered_chunk_ids'] = [c['chunk_id'] for c in members]
    if seed['chunk_id'] not in {c['chunk_id'] for c in members}:
        raise DocumentSourceReadingError('table_result_seed_not_member')
    if len(members) > max_rows:
        return [], {**state, 'complete': False, 'delivered_rows': 0, 'reason': 'table_group_too_large'}
    known = {u.get('chunk_id') for u in [seed, *previously_read]
             if (u.get('doc_id'), u.get('parse_run_id'), u.get('projection_id'))
             == (exact.doc_id, exact.active_parse_run_id, exact.active_projection_id)}
    pending = [c for c in members if c['chunk_id'] not in known]
    # Bytes come from the turn budget; Opens are counted on a side budget only.
    side = ReadingBudget(max_total_bytes=budget.remaining_bytes,
                         max_actions=(len(pending) + MAX_OPEN_UNITS - 1) // MAX_OPEN_UNITS)
    units, reason = [], None
    try:
        for offset in range(0, len(pending), MAX_OPEN_UNITS):
            check_execution()
            descriptors = []
            for c in pending[offset:offset + MAX_OPEN_UNITS]:
                payload = _open_ref_payload(exact_scope=exact, scope_hash=resolved.authorization_scope_hash,
                                            session_id=binding_id, row={**c, 'kb_chunk_id': c['chunk_id']})
                descriptors.append({'open_ref': _hash_payload(payload), '_host_identity': payload})
            try:
                opened = open_bound_units(conn, context=context, authorization_context=auth, descriptors=descriptors,
                    selected_open_refs=[d['open_ref'] for d in descriptors], budget=side,
                    issued_authorization_session_id=binding_id, authorization_binding_id=binding_id,
                    supported_source_types={'table_row'})
            except DocumentSourceReadingError as exc:
                if str(exc) not in {'reading_text_budget_exhausted', 'open_complete_unit_budget_exhausted'}:
                    raise
                reason = str(exc)
                break
            units.extend(opened['complete_units'])
    finally:
        # Bytes already read stay charged even when a later batch fails.
        budget.consumed_bytes += side.consumed_bytes
    complete = len(units) == len(pending)
    return units, {**state, 'complete': complete, 'delivered_rows': len(units) + len(members) - len(pending),
                   'reason': None if complete else (reason or 'reading_capacity_exhausted')}
