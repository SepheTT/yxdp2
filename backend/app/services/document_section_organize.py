"""Bound document objects composed by V2; no model or scheduler lives here."""

from app.services.general_run_persistence import execute_run_write as execute

from copy import deepcopy
import hashlib
import json
import re
import time

from app.core.database import fetch_all, fetch_one, loads_json, dumps_json, utc_now_iso
from app.services.document_material_quality import (excluded_document_pages, identity as material_identity,
    original_unit_coverage, unavailable_page_gaps)
from app.services.document_structure_contract import TABLE_MATRIX_SAFE

PROFILE = 'document_sections/v1'
ITERATION_ID = 'organize_sections'


class SectionIdentityError(ValueError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def section_version(version):
    meta = loads_json((version or {}).get('authoring_meta_json'), {})
    return bool(meta.get('document_batch_intent'))


MATERIAL_FIELD = 'material_file'


def definition(skill_id, version_id, *, material_field=False):
    """The fixed section graph.

    ``material_field`` declares the main file as a start input, so a formal run
    page offers it under the graph's own field. The runtime still reads the
    frozen selection; graphs saved without the field remain qualified.
    """
    def ref(n, k): return dict(scope='node', node_id=n, output_key=k, path=[])
    def node(i, t, c): return dict(id=i, type=t, node_version=1, config=c, error_policy=dict(mode='stop', max_attempts=1))
    fields = [dict(key='notes', label='补充说明（可选）', type='text', required=False)]
    if material_field:
        fields.append(dict(key=MATERIAL_FIELD, label='主资料', type='file', required=False))
    return dict(format='general_workflow_v2', schema_version=1, nodes=[
        node('start', 'start_input', dict(fields=fields)),
        node('prepare', 'document_prepare', dict()),
        node(ITERATION_ID, 'iteration', dict(items_ref=ref('prepare', 'items'), max_concurrency=3,
            body=dict(nodes=[node('organize', 'skill', dict(skill_id=skill_id, skill_version_id=version_id,
                input_mapping={'notes': dict(scope='iteration', output_key='item', path=['notes'])}))],
                edges=[], output_ref=ref('organize', 'object')))),
        node('collect', 'document_merge', dict(items_ref=ref(ITERATION_ID, 'items'))),
        node('output', 'output', dict(fields=[dict(key='table', label='整理结果与逐段完成清单',
            value_ref=ref('collect', 'object'), primary=True, nullable=False)]))],
        edges=[dict(id=a+'_'+b, source=a, target=b, source_port='default', target_port='control')
               for a,b in zip(['start','prepare',ITERATION_ID,'collect'], ['prepare',ITERATION_ID,'collect','output'])])


def qualified_definition(graph):
    from app.services.general_workflow_v2_service import compute_execution_definition_hash
    try:
        child = graph['nodes'][2]['config']['body']['nodes'][0]['config']
        actual = compute_execution_definition_hash(graph)
        return any(actual == compute_execution_definition_hash(definition(
            child['skill_id'], child['skill_version_id'], material_field=declared)) for declared in (False, True))
    except (KeyError, TypeError, IndexError):
        return False


def identity(conn, exact):
    try:
        return material_identity(conn, exact)
    except ValueError as exc:
        raise ValueError('document_section_identity_missing') from exc


def document_display_name(conn, doc_id):
    row = fetch_one(conn, '''SELECT d.doc_title,f.original_name FROM kb_documents d
        LEFT JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_id=%s''', (doc_id,)) or {}
    title = str(row.get('doc_title') or '').strip()
    return (title if title and title != doc_id else str(row.get('original_name') or '').strip()) or doc_id


def source_excerpt(text):
    text = re.sub(r'\s+', ' ', str(text or '')).strip()
    return text[:80] + ('…' if len(text) > 80 else '')


def attach_gap_excerpts(conn, parse_run_id, units):
    """Use the exact verified IR, including originals absent from retrieval."""
    if not units:
        return
    from app.services.document_ir_repository_service import load_document_ir_view
    ir = load_document_ir_view(conn, parse_run_id)['document_ir']
    blocks = {b['block_id']: b for b in ir.get('blocks', [])}
    for unit in units:
        if unit['unit_kind'] == 'block':
            text = blocks.get(unit['unit_id'], {}).get('text')
        else:
            cells = sorted((c for c in ir.get('table_cells', []) if c['table_id'] == unit['unit_id']),
                key=lambda c: (c.get('row_index', 0), c.get('column_index', 0)))
            text = ' '.join(str(c.get('text') or '') for c in cells)
        unit['excerpt'] = source_excerpt(text)


def section_capacity_error(count, scope):
    from app.services.runtime_limit_visibility import safe_hit as hit
    error=ValueError('document_section_object_limit')
    error.limit_hits=[hit('object_count_cap',phase='read',limit_key='document_sections.count',
        effective_value=50,used=0,attempted=count,unit='objects',measurement='actual',source='platform_default',
        effect='incomplete',unfinished=[dict(kind='not_started',known=True,scope_ref=scope,remaining=count)])]
    return error


def split_units(units, snapshot, *, target=3500, maximum=6000):
    """Disjoint primary windows, bounded neighboring context, stable identity.

    Paths come from the activated structural projection, never heading regexes.
    Page fallback does not split an intact paragraph/window. Tables without
    alignment remain separate objects with a visible structural gap.
    """
    pieces = []
    for index,u in enumerate(units):
        text = u['text']
        for start in range(0, max(1,len(text)), maximum):
            pieces.append(dict(chunk_id=u['kb_chunk_id'], unit_id=u.get('source_unit_id'),
                start=start, end=min(len(text),start+maximum), page_no=u['page_no'], order=index,
                section_path=loads_json(u.get('section_path_json'), []),
                gaps=list(u.get('gaps') or []),group_id=u.get('group_id'),
                excerpt=source_excerpt(text[start:min(len(text),start+maximum)])))
    groups, current, size = [], [], 0
    for piece_index,p in enumerate(pieces):
        prior = current[-1] if current else None
        same_group=bool(prior and p.get('group_id') and p['group_id']==prior.get('group_id'))
        different = prior and not same_group and p['section_path'] and prior['section_path'] != p['section_path']
        fallback = prior and not same_group and not p['section_path'] and p['page_no'] > current[0]['page_no']+1
        if current and (different or fallback or size+p['end']-p['start']>maximum or p['gaps'] or prior['gaps']):
            groups.append(current);current=[];size=0
        current.append(p);size+=p['end']-p['start']
        next_piece=pieces[piece_index+1] if piece_index+1<len(pieces) else None
        keep_group=next_piece and p.get('group_id') and next_piece.get('group_id')==p['group_id']
        if size>=target and not keep_group:
            groups.append(current);current=[];size=0
    if current: groups.append(current)
    # Merge adjacent tiny groups if the normal budget permits it. Preserve gaps.
    while len(groups)>50:
        merge = next((i for i in range(len(groups)-1) if not any(p['gaps'] for p in groups[i]+groups[i+1])
            and sum(p['end']-p['start'] for p in groups[i]+groups[i+1]) <= maximum), None)
        if merge is None:
            raise section_capacity_error(len(groups),dict(group_indices=list(range(len(groups)))))
        groups[merge:merge+2] = [groups[merge]+groups[merge+1]]
    objects=[]
    for i,g in enumerate(groups):
        supplements=[]
        # Split oversized windows need the same boundary group's adjacent text.
        for neighbor in (groups[i-1][-1] if i else None, groups[i+1][0] if i+1<len(groups) else None):
            if neighbor:
                supplements.append(deepcopy(neighbor))
        payload=dict(identity=deepcopy(snapshot), primary=deepcopy(g), supplemental=supplements,
            supplement_policy=dict(max_chunks=3,max_chars_per_chunk=2000))
        objects.append(dict(**payload, item_key=digest(payload), item_index=i,
            section_path=g[0]['section_path'], pages=sorted({p['page_no'] for p in g}),
            split_reason='section' if g[0]['section_path'] else 'page_range',
            gaps=sorted({gap for p in g for gap in p['gaps']})))
    return objects


def attach_original_coverage(segments, missing, excluded):
    """Locate missing units by physical page, rather than blaming segment one."""
    for segment in segments:
        segment['unmapped_units'] = []
        segment['excluded_units'] = []
    for key, units in (('unmapped_units', missing), ('excluded_units', excluded)):
        for unit in units:
            page = unit.get('page_no')
            owner = min(segments, key=lambda s: min(abs(p - page) for p in s['pages'])
                        if isinstance(page, int) and s['pages'] else 0)
            owner[key].append({**deepcopy(unit), 'location_status': 'nearest_page_segment'})
            if key == 'unmapped_units' and 'unmapped_original_units' not in owner['gaps']:
                owner['gaps'].append('unmapped_original_units')


def _unavailable_bound_pages(conn, *, run_id, user_id, skill_id, is_admin):
    run = fetch_one(conn, '''SELECT user_id, skill_id, parent_run_id, skill_version_snapshot_json
                         FROM general_runs WHERE run_id=%s''', (run_id,))
    if not run or run['skill_id'] != skill_id or run['parent_run_id'] or run['user_id'] != user_id:
        return []
    frozen = loads_json(run['skill_version_snapshot_json'], {}) or {}
    gaps = []
    for reference in frozen.get('_unavailable_references') or []:
        doc_id, file_id = reference.get('doc_id'), reference.get('file_id')
        if not doc_id or not file_id or reference.get('reason_code') != 'reference_index_not_ready':
            continue
        bound = fetch_one(conn, '''SELECT 1 FROM skill_kb_bindings WHERE skill_id=%s AND doc_id=%s
            AND enabled IS TRUE AND COALESCE(binding_role,'reference')='reference' ''', (skill_id, doc_id))
        if bound:
            gaps.extend(unavailable_page_gaps(conn, user_id=user_id, is_admin=is_admin, file_id=file_id, doc_id=doc_id))
    return gaps


def freeze_document(conn, *, run_id, user_id, skill_id, is_admin=False, page_gaps=None):
    from app.services.tool_runtime.search_skill_kb_tool import _resolve_bound_doc_ids
    from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, resolve_retrieval_scope
    docs=_resolve_bound_doc_ids(conn,skill_id=skill_id,user_id=user_id,is_admin=is_admin,kb_scope=None)
    if page_gaps is not None:
        page_gaps.extend(_unavailable_bound_pages(conn, run_id=run_id, user_id=user_id, skill_id=skill_id, is_admin=is_admin))
        if not docs and page_gaps:
            return []
    scope=resolve_retrieval_scope(conn,AuthorizationContext(kind='skill_run',actor_user_id=user_id,persisted_run_id=run_id),RequestedScope(requested_doc_ids=tuple(docs)))
    if not scope.canonical_scopes or len(scope.canonical_scopes)!=len(docs):
        raise ValueError('document_section_canonical_scope_required')
    return freeze_sections(conn, scope, page_gaps=page_gaps)


def select_document(conn, *, file_id, user_id):
    """Resolve the chosen primary file through the ordinary author's library scope."""
    from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope, resolve_retrieval_scope
    from app.services.ordinary_file_material import open_material
    material = open_material(conn, file_id=file_id, user_id=user_id)
    doc_id = (material.identity.get('exact') or {}).get('doc_id')
    if not doc_id:
        raise ValueError('document_section_canonical_scope_required')
    scope = resolve_retrieval_scope(conn, AuthorizationContext(kind='user_chat', actor_user_id=user_id),
                                    RequestedScope(requested_doc_ids=(doc_id,)))
    if len(scope.canonical_scopes) != 1 or scope.canonical_scopes[0].doc_id != doc_id:
        if material.units or not material.gaps:
            raise ValueError('document_section_canonical_scope_required')
        return dict(manifest=material.manifest(), objects=[], page_gaps=list(material.gaps))
    page_gaps = []
    objects = freeze_sections(conn, scope, page_gaps=page_gaps)
    return dict(manifest=material.manifest(), objects=objects, page_gaps=page_gaps)


def freeze_sections(conn, scope, *, page_gaps=None):
    from app.services.document_ocr_quality import source_replacement_notice
    from app.services.document_retrieval_gateway import open_canonical_children
    from app.services.tool_runtime.read_skill_kb_section_tool import ordered_children

    objects=[]
    for exact in scope.canonical_scopes:
        name = document_display_name(conn, exact.doc_id)
        excluded_pages = excluded_document_pages(conn, exact)
        ordered = [row for row in ordered_children(conn, exact) if row['page_no'] not in excluded_pages]
        hits=[]
        for start in range(0,len(ordered),8):
            hits.extend(open_canonical_children(conn,resolved_scope=scope,exact_scope=exact,chunk_ids=[u['kb_chunk_id'] for u in ordered[start:start+8]]))
        by_id={h['chunk_id']:h for h in hits}
        units=[]
        annotation_row=fetch_one(conn,'SELECT a.* FROM document_structure_annotations a JOIN document_retrieval_projections p ON p.structure_annotation_id=a.annotation_id WHERE p.projection_id=%s',(exact.active_projection_id,))
        annotation={}
        if annotation_row and annotation_row.get('artifact_path'):
            from app.services.document_structure_annotation_repository_service import load_structure_annotation
            annotation=load_structure_annotation(annotation_row)
        annotations={u['source_unit_id']:u for u in annotation.get('unit_annotations',[])}
        for u in ordered:
            h=by_id.get(u['kb_chunk_id'])
            if not h: raise ValueError('document_section_child_unavailable')
            ref=loads_json(u.get('source_ref_json'), {})
            note=annotations.get(u.get('source_unit_id')) or next((a for a in annotations.values() if a.get('unit_id') in (ref.get('block_id'),ref.get('table_id'))),{})
            # Missing/unresolved annotation is page fallback, never a guessed
            # heading. Verified artifact validation checks span conflicts.
            path=note.get('section_path_json',[]) if note.get('resolution_status')=='resolved' else []
            u={**u,'section_path_json':path,'group_id':note.get('list_group_node_id') or note.get('semantic_group_node_id')}
            gaps=[]
            if u['ir_order'] is None: gaps.append('unit_order_missing')
            if ref.get('table_id'):
                table=fetch_one(conn,'SELECT structure_status,matrix_status,source_block_ids_json FROM document_tables WHERE parse_run_id=%s AND table_id=%s',(exact.active_parse_run_id,ref['table_id']))
                if not table or table['matrix_status']!=TABLE_MATRIX_SAFE: gaps.append('table_matrix_untrusted')
                if u.get('page_order_index') is None: gaps.append('table_alignment_unknown')
            units.append(dict(**u,text=h['text'],gaps=gaps))
        # Every original block/table must either map to a projection window or
        # appear as a structural gap. Never silently claim projection=whole IR.
        raw=fetch_all(conn,'''SELECT block_id AS unit_id,'block' AS unit_kind,page_no,role_hint FROM document_blocks WHERE parse_run_id=%s
            UNION ALL SELECT table_id AS unit_id,'table' AS unit_kind,page_no,NULL AS role_hint FROM document_tables WHERE parse_run_id=%s''',(exact.active_parse_run_id,exact.active_parse_run_id))
        missing,excluded=original_unit_coverage([unit for unit in raw if unit['page_no'] not in excluded_pages],units)
        attach_gap_excerpts(conn,exact.active_parse_run_id,missing)
        snapshot=identity(conn,exact)
        snapshot['unmapped_units']=[u['unit_id'] for u in missing]
        segments=split_units(units,snapshot)
        if excluded_pages and page_gaps is not None:
            page_gaps.extend(dict(document_id=exact.doc_id, document_name=name, page_no=page,
                reason='ocr_page_unreliable', notice=source_replacement_notice(name, [page]), identity=snapshot)
                for page in sorted(excluded_pages))
        if not segments:
            if excluded_pages and page_gaps is not None:
                continue
            raise ValueError('document_section_no_readable_units')
        attach_original_coverage(segments,missing,excluded)
        for segment in segments:
            segment['document_name'] = name
        objects.extend(segments)
    if len(objects)>50:
        raise section_capacity_error(len(objects),dict(item_keys=[o['item_key'] for o in objects]))
    for i,o in enumerate(objects): o['item_index']=i
    return objects


def columns_from_text(text, *, require_complete=False):
    """One explicit column declaration; reject ambiguous or malformed lists."""
    # Revision checks must not treat a first line as the complete column list.
    clause = r'[^。；;]+' if require_complete else r'[^。；;\n]+'
    matches = re.findall(r'(?:栏目|列名|表头)\s*[：:]\s*(' + clause + ')', text)
    columns = None
    if len(matches) == 1:
        columns = [column.strip() for column in re.split(r'[、，,|｜]', matches[0].strip().strip('[]【】'))]
    return declared_columns({'authoring_meta_json': {'document_batch_intent': {'columns': columns}}})


def declared_columns(version):
    """Copy an explicit column list; legacy versions retain the confirmed brief."""
    import re
    meta = loads_json((version or {}).get('authoring_meta_json'), {})
    columns = meta.get('document_batch_intent', {}).get('columns')
    if columns is None:
        text = (meta.get('brief') or {}).get('raw_text', '')
        matches = re.findall(r'[：:]([^。；;\n]+)', text)
        lists = [[v.strip() for v in value.split('、')] for value in matches if '、' in value]
        columns = lists[0] if len(lists) == 1 else None
    if (not isinstance(columns, list) or not 1 <= len(columns) <= 100
            or any(not isinstance(c, str) or not c.strip() or len(c) > 120 for c in columns)
            or len(set(columns)) != len(columns)):
        raise ValueError('document_section_columns_required：请在需求中明确列出固定栏目（栏目：甲、乙）。')
    return deepcopy(columns)


def frozen_columns(conn, run_id):
    row = fetch_one(conn, 'SELECT p.inputs_json FROM general_runs c JOIN general_runs p ON p.run_id=c.parent_run_id WHERE c.run_id=%s', (run_id,))
    marker = loads_json((row or {}).get('inputs_json'), {}).get('_document_sections') or {}
    columns = marker.get('columns')
    if not columns:
        raise SectionIdentityError('document_section_columns_not_frozen')
    return deepcopy(columns)


def estimate_work(objects):
    chars = sum(p['end']-p['start'] for o in objects for p in o['primary'])
    units = sum(len(o['primary']) for o in objects)
    # Character-volume planning includes per-unit receipt metadata, not provider billing.
    return dict(section_count=len(objects), calls_min=2*len(objects), calls_max=4*len(objects),
        primary_chars=chars, estimated_input_tokens_min=2*(chars+180*units+1200*len(objects)),
        estimated_input_tokens_max=4*(chars+240*units+2400*len(objects)),
        monetary_cost=None, notice='预计每段2至4次调用；token为字符量粗估，未配置单价，金额未知。可随时取消。')


def section_outcome(table):
    completion = table.get('completion') or {}
    state = completion.get('status')
    if state in ('complete', 'no_entries_declared'):
        return 'success', None, None
    reason = completion.get('reason') or 'incomplete_submission'
    return ('pending' if state=='partial' or table.get('rows') else 'failed',
        'document_section_' + reason, '本段未完成（' + reason + '）；已保存行保留，可继续整理。')


def call_trace(response, *, round_index, attempts):
    """No original text, model reasoning, or full row replay in diagnostics."""
    usage=response.get('usage') or {}
    return dict(tool='section_model_call',round=round_index,http_attempts=attempts,
        finish_reason=response.get('finish_reason'),
        prompt_tokens=usage.get('prompt_tokens'),completion_tokens=usage.get('completion_tokens'),
        tools=[c.get('function',{}).get('name') for c in response.get('tool_calls') or []],results=[])


def submission_trace(name, receipt):
    trace=dict(tool=name,**{k:deepcopy(receipt[k]) for k in
        ('ok','error','saved_rows','next_start_row','complete','issues','expected_columns','notice') if k in receipt})
    if isinstance(trace.get('notice'),str): trace['notice']=trace['notice'][:400]
    if 'issues' in trace:
        trace['issue_count']=len(trace['issues'])
        trace['issues']=trace['issues'][:8]
        for issue in trace['issues']:
            if isinstance(issue.get('fix'),str): issue['fix']=issue['fix'][:400]
    return trace


def capture_diagnostics(ctx, conn, child_run_id):
    row=fetch_one(conn,'SELECT trace_json,agent_trace_json,status FROM general_runs WHERE run_id=%s',(child_run_id,)) or {}
    trace=loads_json(row.get('trace_json'),{})
    trace=trace.get('agent_trace',trace) or loads_json(row.get('agent_trace_json'),{})
    steps=[deepcopy(s) for s in trace.get('steps',[]) if s.get('tool') in
        ('section_model_call','tool_call_protocol_error','table_result_closeout','table_execution_interrupted')]
    audit=fetch_all(conn,'''SELECT logical_call_id,retry_index,prompt_tokens,completion_tokens,status_code,error_kind,
        generation_params_json FROM llm_call_audit WHERE source_id=%s OR run_id=%s ORDER BY created_at,audit_call_id''',
        (child_run_id,child_run_id))
    if audit:
        steps.append(dict(tool='section_transport_audit',attempts=[dict(
            **{k:r[k] for k in ('logical_call_id','retry_index','prompt_tokens','completion_tokens','status_code','error_kind')},
            finish_reason=loads_json(r.get('generation_params_json'),{}).get('finish_reason')) for r in audit]))
    cost=fetch_one(conn,'''SELECT COUNT(DISTINCT logical_call_id) AS logical_calls,COUNT(*) AS http_attempts,
        SUM(prompt_tokens) AS prompt_tokens,SUM(completion_tokens) AS completion_tokens,SUM(elapsed_ms) AS model_duration_ms
        FROM llm_call_audit WHERE source_id=%s OR run_id=%s''',(child_run_id,child_run_id))
    cost['duration_ms']=int((time.monotonic()-ctx.user_table_started_at)*1000)
    ctx.user_table_child.update(run_id=child_run_id,status=row.get('status'),cost=cost,trace=steps)


def finalize_parent(result, table):
    """Project preserved rows and coverage without overriding execution status."""
    from app.services.common_result_exit_service import inherit_floors
    inherit_floors(result, [table['evidence_floor']])
    result['trace']['evidence_floor']['needs_manual'] |= table['evidence_floor']['needs_manual']
    table['batch_status'] = ('all_succeeded' if table['completion']['status'] == 'complete'
                             else 'completed_with_failures')
    result['output_object'] = table
    result['output'] = json.dumps(table, ensure_ascii=False)
    return result


def prepare(ctx):
    from app.services import workflow_v2_iteration_store as store
    from app.services.workflow_item_dispatch import remaining_budget
    from app.services.general_workflow_v2_executors import NodeFailure, NodeResult, RuntimeValue
    with ctx.conn_factory() as conn:
        page_gaps = []
        material = getattr(ctx, 'workspace_material', None)
        if material is not None:
            objects, page_gaps = material['objects'], material['page_gaps']
        else:
            try:
                objects=freeze_document(conn,run_id=ctx.parent_run_id,user_id=ctx.user_id,
                                        skill_id=ctx.parent_skill_id,is_admin=ctx.is_admin,page_gaps=page_gaps)
            except ValueError as exc:
                if not getattr(exc,'limit_hits',None):
                    raise
                error=NodeFailure('document_section_object_limit','本次分段超过50段上限，所有段尚未启动；请缩小文档范围后重新运行。')
                error.limit_hits=exc.limit_hits
                raise error from exc
        child_ref=ctx.manifest['skills']['organize']
        child=fetch_one(conn,'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',(child_ref['skill_version_id'],))
        try:
            columns=declared_columns(child)
        except ValueError as exc:
            raise NodeFailure('document_section_columns_required','请在已确认需求中明确固定栏目：栏目：甲、乙；不得由模型自创栏目。') from exc
        estimate=estimate_work(objects)
        original=fetch_one(conn,'SELECT inputs_json FROM general_runs WHERE run_id=%s',(ctx.parent_run_id,))
        inputs=loads_json(original['inputs_json'],{})
        marker=dict(kind=PROFILE,inputs=ctx.workflow_inputs,material_hash=digest(objects),
                    skills=ctx.manifest['skills'],columns=columns,estimate=estimate,started_at=utc_now_iso(),budget_seconds=len(objects)*480+600)
        if page_gaps:
            marker.update(page_gaps=page_gaps, page_gap_hash=digest(page_gaps))
        prior=store.items(conn,ctx.parent_run_id)
        old=inputs.get('_document_sections') or {}
        if prior or old.get('page_gaps'):
            if (old.get('material_hash')!=marker['material_hash'] or old.get('skills')!=marker['skills']
                    or old.get('columns',columns)!=columns or old.get('page_gap_hash')!=marker.get('page_gap_hash')
                    or old.get('page_gaps', [])!=page_gaps):
                raise NodeFailure('document_section_identity_drift')
            marker={**old,'columns':columns,'estimate':estimate}
            for row in prior:
                child=loads_json(row.get('result_json'),{}).get('child_run') or {}
                live=fetch_one(conn,'SELECT status FROM general_runs WHERE run_id=%s',(child['run_id'],)) if child.get('run_id') else None
                if live and live['status'] in ('running','queued'):
                    raise NodeFailure('document_section_child_still_running')
        else:
            from app.services.workspace_workflow_result import read_reused_child, reuse_for

            binding = getattr(ctx, 'workspace_binding', None) or {}
            for i, item in enumerate(objects):
                reuse = reuse_for(binding, item['item_key'])
                if reuse and not read_reused_child(conn, binding, item, reuse, user_id=ctx.user_id):
                    raise NodeFailure('workspace_revision_scope_unavailable', '无法核对需要沿用的结果，请完整试跑')
                store.insert_table(conn, ctx.parent_run_id, i, item, profile=PROFILE, iteration_node_id=ITERATION_ID, reuse=reuse)
        execute(conn,'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',(dumps_json({**inputs,'_document_sections':marker}),ctx.parent_run_id))
        conn.commit()
    deadline = time.monotonic() + remaining_budget(marker['budget_seconds'], marker['started_at'])
    ctx.deadline = min(ctx.deadline, deadline) if material is not None else deadline
    return NodeResult(outputs={'items':RuntimeValue([dict(object=o,notes=str(ctx.workflow_inputs.get('notes') or '')+'\n当前段：'+dumps_json(dict(item_key=o['item_key'],pages=o['pages'],section_path=o['section_path']))) for o in objects])},trace={'item_count':len(objects),'work_estimate':estimate})



def repair_object(row):
    """Derive a bounded repair from the last persisted incomplete artifact."""
    frozen=loads_json(row['frozen_input_json'],{})
    previous=loads_json(row.get('result_json'),{})
    if previous.get('repair_object'):
        return previous['repair_object']
    table=previous.get('result',{}).get('table',{})
    if table.get('completion',{}).get('reason')!='boundary_pending': return frozen
    repair=deepcopy(frozen)
    repair['repair_of']=dict(item_key=frozen['item_key'],child_run_id=previous.get('result',{}).get('child_run_id'))
    repair['repair_ranges']=sorted(deepcopy(frozen['primary']+frozen['supplemental']),key=lambda p:(p['order'],p['start']))
    repair['repair_key']=digest(dict(item_key=frozen['item_key'],ranges=repair['repair_ranges']))
    return repair


def bound_item(conn, run_id):
    """Only a persisted parent ledger can grant a child its document windows."""
    row=fetch_one(conn,'SELECT parent_run_id,options_json FROM general_runs WHERE run_id=%s',(run_id,))
    options=loads_json((row or {}).get('options_json'),{})
    item=options.get('_document_section')
    if item is None: return None
    ledger=fetch_one(conn,'''SELECT frozen_input_json,result_json FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND profile=%s AND item_key=%s''',(row['parent_run_id'],PROFILE,item.get('item_key')))
    if (not ledger or repair_object(ledger)!=item
        or loads_json(ledger['result_json'],{}).get('child_run',{}).get('run_id')!=run_id):
        raise SectionIdentityError('document_section_input_not_frozen')
    return item


def check_identity(conn, item, exact):
    expected={k:v for k,v in item['identity'].items() if k!='unmapped_units'}
    active=fetch_one(conn,'SELECT active_parse_run_id,active_retrieval_projection_id FROM kb_documents WHERE doc_id=%s',(exact.doc_id,))
    try: current=identity(conn,exact)
    except ValueError as exc: raise SectionIdentityError('document_section_identity_drift') from exc
    if not active or (active['active_parse_run_id'],active['active_retrieval_projection_id'])!=(exact.active_parse_run_id,exact.active_projection_id) or current!=expected: raise SectionIdentityError('document_section_identity_drift')
    blocked = excluded_document_pages(conn, exact)
    if any(window['page_no'] in blocked for window in item['primary'] + item['supplemental']):
        raise SectionIdentityError('document_section_identity_drift')


def capture_child(ctx, conn, child_run_id, frozen):
    from app.services.common_result_exit_service import verify_submission, adopt_child_result
    from app.services.general_workflow_v2_executors import NodeFailure
    row=fetch_one(conn,'''SELECT parent_run_id,skill_id,skill_version_id,status,trace_json,inputs_json,
        output_object_json,output AS output_text FROM general_runs WHERE run_id=%s''',(child_run_id,))
    item=repair_object(ctx.user_table_item)
    from app.services.document_version_scope_service import CanonicalDocumentScope
    try: check_identity(conn,item,CanonicalDocumentScope(**item['identity']['exact']))
    except SectionIdentityError as exc: raise NodeFailure('document_section_identity_drift') from exc
    if not row or row['status']!='success' or (row['parent_run_id'],row['skill_id'],row['skill_version_id'])!=(ctx.parent_run_id,frozen['skill_id'],frozen['skill_version_id']):
        raise NodeFailure('workflow_skill_source_invalid')
    trace=loads_json(row['trace_json'],{})
    agent=trace.get('agent_trace',trace)
    result=dict(output=row['output_text'],output_object=loads_json(row['output_object_json'],None),trace=agent)
    inputs=loads_json(row['inputs_json'],{})
    if bound_item(conn,child_run_id)!=item or not verify_submission(result,run_id=child_run_id,version_id=frozen['skill_version_id'],original_input=inputs,check_input=True):
        raise NodeFailure('workflow_skill_source_invalid')
    adopted=adopt_child_result(result,run_id=child_run_id,version_id=frozen['skill_version_id'])
    table=adopted['output_object']
    if isinstance(table,dict) and table.get('columns')!=frozen_columns(conn,child_run_id):
        raise NodeFailure('document_section_columns_mismatch','子运行栏目与包装冻结栏目不符')
    if not isinstance(table,dict) or table.get('section',{}).get('item_key')!=item['item_key']:
        raise NodeFailure('workflow_skill_source_invalid')
    capture_diagnostics(ctx,conn,child_run_id)
    ctx.user_table_child.update(evidence_floor=deepcopy(adopted['trace']['evidence_floor']))
    return dict(item_key=item['item_key'],table=table,child_run_id=child_run_id,
                evidence_floor=deepcopy(adopted['trace']['evidence_floor']))


def _merge_text(value):
    return re.sub(r'\s+', '', str(value or '')).replace('（', '(').replace('）', ')').replace('：', ':')


def _entry_label(row):
    # A source-attested recommendation heading, not similarity of model prose.
    candidates = (row['cells'].get('具体内容'), _off_label_type(row), row['cells'].get('推荐用法'))
    for index, value in enumerate(candidates):
        text = _merge_text(value)
        label = text.split(':', 1)[0] if ':' in text else text if index == 1 else ''
        if label and any(label + ':' in _merge_text(b.get('quote')) for b in row['basis']):
            return label
    return None


def _off_label_type(row):
    value = _merge_text(row['cells'].get('超说明书类型'))
    wrapper = re.fullmatch(r'超适应证\((.+)\)', value)
    return wrapper.group(1) if wrapper else value


def _span_overlap(a, b):
    return (a.get('document_id'), a.get('chunk_id')) == (b.get('document_id'), b.get('chunk_id')) and a['start'] < b['end'] and b['start'] < a['end']


def _row_relation(a, b):
    """same / distinct / uncertain; never collapse by drug alone."""
    left, right = a['row'], b['row']
    spans, others = left.get('source_spans') or [], right.get('source_spans') or []
    if spans and others and not any(_span_overlap(x, y) for x in spans for y in others):
        return 'distinct'
    drug, other_drug = (_merge_text(r['cells'].get('药名')) for r in (left, right))
    kind, other_kind = (_off_label_type(r) for r in (left, right))
    if (drug and other_drug and drug != other_drug) or (kind and other_kind and kind != other_kind):
        return 'distinct'
    refs = [{(v.get('document_id'), v.get('source_ref')) for v in r['basis'] if v.get('source_ref')} for r in (left, right)]
    if not refs[0].intersection(refs[1]):
        return 'uncertain' if spans and others and any(_span_overlap(x, y) for x in spans for y in others) else 'distinct'
    if not spans or not others or a['item']['identity'] != b['item']['identity']:
        return 'uncertain'
    # Preserve exact deduplication for legacy arbitrary-column tables.
    if left['cells'] == right['cells'] and spans == others:
        return 'same'
    if not drug or not kind or drug != other_drug or kind != other_kind:
        return 'uncertain'
    labels = [_entry_label(r) for r in (left, right)]
    if all(labels) and labels[0] != labels[1]:
        return 'distinct'
    # Both quotations must cover the same entry beginning. Partial overlap of
    # different recommendations is not evidence of identity.
    if (spans[0]['document_id'], spans[0]['chunk_id'], spans[0]['start']) != (others[0]['document_id'], others[0]['chunk_id'], others[0]['start']):
        return 'uncertain'
    uses = [_merge_text(r['cells'].get('推荐用法')) for r in (left, right)]
    missing = {'', '原文未说明'}
    if all(u not in missing for u in uses) and uses[0] != uses[1]:
        return 'uncertain'
    quotes = [''.join(_merge_text(v.get('quote')) for v in r['basis']) for r in (left, right)]
    item_counts = [len(re.findall(r'\([0-9]+\)', q)) for q in quotes]
    if any(count > 1 for count in item_counts):
        return 'uncertain'
    if all(labels) and labels[0] == labels[1] and all(q.count(labels[0] + ':') == 1 for q in quotes):
        return 'same'
    return 'uncertain'


def _row_priority(record, objects):
    row = record['row']
    spans = row.get('source_spans') or []
    first = spans[0] if spans else None
    owners = [o['item_key'] for o in objects if first and
        o.get('identity') == record['item']['identity'] and any(
            p['chunk_id'] == first['chunk_id'] and p['start'] <= first['start'] < p['end']
            for p in o.get('primary', []))]
    owner = len(owners) == 1 and record['item']['item_key'] == owners[0]
    # Union length prevents repeated citations from inflating completeness.
    ranges = {}
    for span in spans:
        ranges.setdefault((span['document_id'], span['chunk_id']), []).append((span['start'], span['end']))
    coverage = 0
    for windows in ranges.values():
        cursor = -1
        for start, end in sorted(windows):
            coverage += max(0, end - max(start, cursor))
            cursor = max(cursor, end)
    quotes = {(b.get('source_ref'), b.get('quote', '')) for b in row['basis']}
    return (not owner, -coverage, -sum(len(q) for _, q in quotes), record['index'], record['row_index'])


def _merge_source_rows(records, objects):
    groups = []
    for record in records:
        # All-pairs qualification avoids A overlaps B overlaps C merging A/C.
        group = next((g for g in groups if all(_row_relation(record, r) == 'same' for r in g)), None)
        if group is None:
            groups.append([record])
        else:
            group.append(record)
    selected, duplicates = [], []
    for group in groups:
        chosen = min(group, key=lambda r: _row_priority(r, objects))
        row = chosen['row']
        row['origins'] = [r['origin'] for r in group]
        row['source_run_id'] = chosen['origin']['child_run_id']
        for discarded in group:
            if discarded is chosen:
                continue
            duplicates.append(dict(kind='重复来源', kept_origin=deepcopy(chosen['origin']),
                kept_row_index=chosen['row_index'], selection='entry_owner_then_basis_completeness',
                discarded_origin=deepcopy(discarded['origin']), discarded_row_index=discarded['row_index'],
                discarded_row=deepcopy(discarded['row']), discarded_finding=deepcopy(discarded['finding'])))
        selected.append(chosen)
    for i, a in enumerate(selected):
        for b in selected[i+1:]:
            if _row_relation(a, b) != 'uncertain':
                continue
            for record in (a, b):
                row, finding = record['row'], record['finding']
                reason = '来源范围重叠但条目身份无法确定，保留待核。'
                row['status'] = '需人工'
                if reason not in row['review_reasons']:
                    row['review_reasons'].append(reason)
                if finding is not None:
                    finding['verdict'] = '需人工'
                    finding.setdefault('gap_reasons', [])
                    if 'source_entry_ambiguous' not in finding['gap_reasons']:
                        finding['gap_reasons'].append('source_entry_ambiguous')
                    finding['review_reasons'] = deepcopy(row['review_reasons'])
    order = {(o.get('identity', {}).get('exact', {}).get('doc_id'), p['chunk_id']): p['order']
             for o in objects for p in o.get('primary', [])}
    def position(r):
        first = (r['row'].get('source_spans') or [{}])[0]
        section_index = next((i for i, o in enumerate(objects) if o['identity'] == r['item']['identity']
            and any(p['chunk_id'] == first.get('chunk_id') and p['start'] <= first.get('start', -1) < p['end']
                    for p in o.get('primary', []))), r['index'])
        return (section_index, order.get((first.get('document_id'), first.get('chunk_id')), 10**9),
                first.get('start', 10**9), r['index'], r['row_index'])
    selected.sort(key=position)
    return [r['row'] for r in selected], [r['finding'] for r in selected if r['finding'] is not None], duplicates


def merge_results(objects, values, *, frozen_columns=None, page_gaps=()):
    records, sections, extra_findings = [], [], []
    columns=deepcopy(frozen_columns)
    by_index={v['item_index']:v for v in values}
    for i,item in enumerate(objects):
        value=by_index.get(i,{})
        result=value.get('result') or {}
        table=result.get('table') or {}
        completion=table.get('completion') or {}
        state=completion.get('status') if table else value.get('status','pending')
        reason=completion.get('reason') or value.get('safe_reason') or value.get('error_code')
        if columns is None and table: columns=table['columns']
        if table and columns!=table['columns']: state='partial';reason='column_mismatch'
        section = table.get('section') or {}
        no_entries_reason = section.get('no_entries_reason')
        no_entries = bool(item.get('primary')) and (state == 'no_entries_declared' or reason == 'structure_gap') and not table.get('rows') and isinstance(no_entries_reason, str) and bool(no_entries_reason.strip()) and (
            section.get('checked_ranges') == item.get('primary') or
            section.get('checked_ranges') == [dict(range_index=j) for j in range(len(item.get('primary', [])))])
        gap_units = deepcopy(section.get('gap_units', structure_gap_units(item)))
        if not table:
            gap_units.extend(unread_gap_units(item, []))
        sections.append(dict(item_key=item['item_key'],section_index=i+1,pages=item['pages'],section_path=item['section_path'],
            document_id=item.get('identity',{}).get('exact',{}).get('doc_id'), document_name=item.get('document_name'),
            needs_manual=state not in ('complete','no_entries_declared') or bool(item['gaps']),
            notice=('本段未完成或有未覆盖原文，需人工核对：'+str(reason or ','.join(item['gaps'])))
                if state not in ('complete','no_entries_declared') or item['gaps'] else '',
            excluded_units=deepcopy(item.get('excluded_units',[])),
            status=state,reason=reason,row_count=len(table.get('rows',[])),child_run_id=result.get('child_run_id'),
            entry_status='no_entries_declared' if no_entries else None,no_entries_reason=no_entries_reason,
            attempt=value.get('attempt'),gaps=item['gaps'],gap_units=gap_units,
            cost=value.get('child_run',{}).get('cost'),repair_of=table.get('section',{}).get('repair_of'),
            supplemental_deliveries=table.get('section',{}).get('supplemental_deliveries',[]),
            **({'reused': True} if value.get('reused') else {})))
        child_findings = deepcopy(result.get('evidence_floor', {}).get('findings', []))
        extra_findings.extend(child_findings[len(table.get('rows', [])):])
        for row_index, r in enumerate(table.get('rows', [])):
            row=deepcopy(r)
            if table and columns!=table['columns']:
                row['status']='需人工';row['review_reasons'].append('本段栏目与汇总栏目不一致。')
            origin=dict(item_key=item['item_key'],child_run_id=result['child_run_id'],identity=item['identity'])
            finding = child_findings[row_index] if row_index < len(child_findings) else None
            records.append(dict(row=row, finding=finding, item=item, origin=origin, index=i, row_index=row_index))
    rows, findings, duplicates = _merge_source_rows(records, objects)
    names = {o.get('identity', {}).get('exact', {}).get('doc_id'): o.get('document_name') for o in objects}
    for row in rows:
        present_row_sources(row, names)
    findings.extend(extra_findings)
    complete=bool(sections) and not page_gaps and all(
        s['status'] in ('complete','no_entries_declared') and not s['gaps'] and not s['gap_units']
        and (s['status'] != 'no_entries_declared' or s['entry_status'] == 'no_entries_declared') for s in sections)
    needs_manual=not complete or any(r['status']=='需人工' for r in rows) or any(f.get('gap_reasons') for f in findings)
    pages=[b['page_no'] for r in rows for b in r['basis'] if isinstance(b.get('page_no'),int)]
    return dict(kind=PROFILE,columns=columns or ['整理内容'],rows=rows,sections=sections,duplicate_sources=duplicates,
        **({'page_gaps': [{key: gap[key] for key in ('document_id', 'document_name', 'page_no', 'reason', 'notice')}
                           for gap in page_gaps]} if page_gaps else {}),
        completion=dict(status='complete' if complete else 'partial',reason=None if complete else 'section_gaps',
            row_count=len(rows),last_basis_page_no=max(pages,default=None),
            notice='逐段交付完成；条目穷尽性仍须原文对照。' if complete else '原文有未完成或不可读范围，请核对。'),
        evidence_floor=dict(schema_version='evidence_floor/v1',findings=findings,needs_manual=needs_manual))


def present_row_sources(row, names):
    """Remove only an attested trailing location; leave judgement and quotes intact."""
    locations = set()
    for basis in row['basis']:
        name = names.get(basis.get('document_id')) or basis.get('document_name') or basis.get('document_id')
        if name:
            locations.add((name, str(basis.get('page_no'))))
            # The old title can still occur in model-authored cells.
            locations.add((basis.get('document_name'), str(basis.get('page_no'))))
            basis['document_name'] = name
    for column, value in row['cells'].items():
        if not isinstance(value, str):
            continue
        if column == '来源文档' and value in names and names[value]:
            row['cells'][column] = names[value]
            continue
        match = re.search(r'\s*[（(]《([^》]+)》\s*第\s*([0-9]+)\s*页[）)]\s*$', value)
        if match and (match[1], match[2]) in locations and value[:match.start()].strip():
            row['cells'][column] = value[:match.start()].rstrip()


def merge(ctx):
    from app.services import workflow_v2_iteration_store as store
    from app.services.general_workflow_v2_executors import NodeResult, RuntimeValue
    with ctx.conn_factory() as conn:
        ledger=store.items(conn,ctx.parent_run_id)
        parent=fetch_one(conn,'SELECT inputs_json FROM general_runs WHERE run_id=%s',(ctx.parent_run_id,))
        marker=loads_json(parent['inputs_json'],{}).get('_document_sections',{})
        values=[]
        for row in ledger:
            saved = loads_json(row['result_json'], {})
            status = row['status']
            if saved.get('reuse'):
                from app.services.workspace_workflow_result import _read_section

                saved = _read_section(conn, row, parent_run_id=ctx.parent_run_id, binding=ctx.workspace_binding,
                    item=loads_json(row['frozen_input_json'], {}), user_id=ctx.user_id)
                if not saved:
                    status = 'failed'
            values.append({**saved, 'item_index': row['item_index'], 'status': status, 'attempt': row['attempt'],
                           'safe_reason': row['safe_reason']})
    table=merge_results([loads_json(r['frozen_input_json'],{}) for r in ledger],values,
                        frozen_columns=marker.get('columns'),page_gaps=marker.get('page_gaps', ()))
    ctx.document_section_floor=table['evidence_floor']
    from tempfile import TemporaryDirectory
    from pathlib import Path
    from app.services.table_review_export_service import structured_workbook_bytes
    from app.services.general_agent_runtime_service import _persist_artifacts
    with TemporaryDirectory(prefix='document-section-export-') as tmp:
        path=Path(tmp)/'整理结果.xlsx'
        path.write_bytes(structured_workbook_bytes(table))
        artifacts=_persist_artifacts(ctx.parent_run_id,Path(tmp),[dict(name=path.name,path=path.name,
            size_bytes=path.stat().st_size,mime_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')])
    if not artifacts: raise ValueError('document_section_export_failed')
    return NodeResult(outputs={'object':RuntimeValue(table)},artifacts=artifacts,trace={'item_count':len(ledger)})


def structure_gap_units(item):
    """Describe known structural uncertainty without inventing source text."""
    gaps=[dict(unit_id=p.get('unit_id'),chunk_id=p['chunk_id'],page_no=p['page_no'],
        start=p['start'],end=p['end'],excerpt=p.get('excerpt', ''),reasons=deepcopy(p['gaps']))
        for p in item.get('primary',[]) if p.get('gaps')]
    if 'unmapped_original_units' in item['gaps']:
        units=item.get('unmapped_units')
        if units is None:  # Already frozen ledgers predate per-segment locations.
            units=[dict(unit_id=u) for u in item.get('identity',{}).get('unmapped_units',[])]
        gaps.extend(dict(unit_id=u['unit_id'],chunk_id=None,page_no=u.get('page_no'),start=None,end=None,excerpt=u.get('excerpt', ''),
            reasons=['unmapped_original_units']) for u in units)
    return gaps


def unread_gap_units(item, sources):
    gaps = []
    for primary in item.get('primary', []):
        cursor = primary['start']
        windows = sorted(s.get('delivery_window') or [0, len(s.get('excerpt', ''))]
            for s in sources if s.get('chunk_id') == primary['chunk_id'])
        for start, end in windows + [[primary['end'], primary['end']]]:
            start, end = min(start, primary['end']), min(end, primary['end'])
            if start > cursor:
                gaps.append(dict(unit_id=primary.get('unit_id'), chunk_id=primary['chunk_id'],
                    page_no=primary.get('page_no'), start=cursor, end=start,
                    excerpt=primary.get('excerpt', ''), reasons=['unread_source']))
            cursor = max(cursor, end)
    return gaps


def finish_section(table, floor, *, item, sources, reading_progress, reason=None, no_entries_reason=None, checked_ranges=None):
    """Delivery completeness and the model's no-entry declaration are separate."""
    primary_progress=[p for p in reading_progress if p.get('primary') and p.get('item_key')==item['item_key']]
    if not any(p['start'] < p['end'] for p in item['primary']):
        reason = reason or 'unread_source'
    if not primary_progress or not all(p['complete'] for p in primary_progress): reason=reason or 'unread_source'
    unread = unread_gap_units(item, sources)
    if unread: reason=reason or 'unread_source'
    if item['gaps']: reason=reason or 'structure_gap'
    if any(p.get('reason')=='boundary_pending' for p in reading_progress): reason=reason or 'boundary_pending'
    no_entries=not table['rows']
    checked = checked_ranges == item['primary'] or checked_ranges == [dict(range_index=i) for i in range(len(item['primary']))]
    if no_entries and (not isinstance(no_entries_reason,str) or not no_entries_reason.strip()
        or not checked): reason=reason or 'no_entries_declaration_missing'
    from app.services.table_finding_evidence import delivered_quote_offsets
    for row,finding in zip(table['rows'],floor['findings']):
        spans=[]
        unlocated=False
        for b in row['basis']:
            locations=[]
            for source in sources:
                if source['source_ref']!=b['source_ref'] or not source.get('chunk_id'): continue
                offsets=delivered_quote_offsets(b['quote'],source.get('excerpt',''))
                offset=(source.get('delivery_window') or [0])[0]
                located=[dict(document_id=b['document_id'],chunk_id=source['chunk_id'],
                    start=offset+start,end=offset+end) for start,end in offsets]
                if located and located not in locations: locations.append(located)
            # A receipt can represent several deliveries of the same chunk.
            # Distinct matches remain ambiguous; never take the last delivery.
            if len(locations)==1: spans.extend(locations[0])
            else: unlocated=True
        order={p['chunk_id']:p['order'] for p in item['primary']+item['supplemental']}
        spans.sort(key=lambda s:(order.get(s['chunk_id'],10**9),s['start']))
        row['source_spans']=spans
        belongs=bool(not unlocated and spans and any(s['chunk_id']==p['chunk_id'] and p['start']<=s['start']<p['end'] for p in item['primary'] for s in spans[:1]))
        if not belongs:
            row['status']=finding['verdict']='需人工'
            row['review_reasons'].append('条目起始原文不在主范围或定位缺失，边界待补。')
            finding['gap_reasons'].append('boundary_pending')
            reason=reason or 'boundary_pending'
        if any(p.get('gaps') and s['chunk_id']==p['chunk_id'] and s['start']<p['end'] and s['end']>p['start']
               for s in spans for p in item['primary']+item['supplemental']):
            row['status']=finding['verdict']='需人工'
            row['review_reasons'].append('本行依据涉及结构未确认单元，须对照原文核实。')
            finding['gap_reasons'].append('structure_gap')
    # Stable ordering is source ordering, never provider completion order.
    order={p['chunk_id']:p['order'] for p in item['primary']+item['supplemental']}
    pairs=sorted(zip(table['rows'],floor['findings']),key=lambda pair:(
        order.get((pair[0].get('source_spans') or [{}])[0].get('chunk_id'),10**9),
        (pair[0].get('source_spans') or [{}])[0].get('start',10**9)))
    table['rows']=[row for row,_ in pairs]
    floor['findings']=[finding for _,finding in pairs]
    table['section']=dict(item_key=item['item_key'],identity=item['identity'],primary=item['primary'],
        supplemental=item['supplemental'],no_entries_reason=no_entries_reason,checked_ranges=checked_ranges,
        gap_units=structure_gap_units(item)+unread,
        repair_of=item.get('repair_of'),repair_key=item.get('repair_key'),
        supplemental_deliveries=[dict(source_ref=s['source_ref'],chunk_id=s.get('chunk_id'),
            delivery_window=s.get('delivery_window')) for s in sources if not any(
                s.get('chunk_id')==p['chunk_id'] and p['start'] <= (s.get('delivery_window') or [0])[0] < p['end'] for p in item['primary'])])
    pages=[b['page_no'] for r in table['rows'] for b in r['basis'] if isinstance(b.get('page_no'),int)]
    table['completion']=dict(status=('partial' if table['rows'] or reason=='structure_gap' and checked and no_entries_reason else 'failed') if reason else 'no_entries_declared' if no_entries else 'complete',
        reason=reason,row_count=len(table['rows']),last_basis_page_no=max(pages,default=None),
        notice='结构缺口部分需人工核对；可读范围的已提交行已保留。' if reason=='structure_gap' else
            '未完成：'+str(reason) if reason else '无条目（模型声明）；须原文对照。' if no_entries else '')
    floor['needs_manual'] = bool(reason) or any(r['status']=='需人工' for r in table['rows'])
    floor['completion']=deepcopy(table['completion'])
    return table,floor


def linked_child(conn, *, parent_skill_id, skill_id, version_id, user_id, is_admin=False):
    row=fetch_one(conn,'''SELECT s.owner_user_id,s.visibility_scope,s.execution_profile,s.status,s.skill_id,
        v.* FROM skills s JOIN skill_versions v USING(skill_id)
        WHERE s.skill_id=%s AND v.skill_version_id=%s''',(skill_id,version_id))
    if not row or row['execution_profile']!='general_flexible' or row['runtime_mode']!='deep_agent' or row['execution_protocol']!='tool_runtime_v1': return None
    meta=loads_json(row.get('authoring_meta_json'),{})
    if meta.get('document_batch_intent',{}).get('parent_skill_id')!=parent_skill_id: return None
    if not is_admin and row.get('owner_user_id')!=user_id: return None
    if row.get('runtime_status')!='ready': return None
    return row


def _bindable_resources(conn, resources):
    """A revise inherits bindings as doc-only projections; binding needs the file."""
    out=[]
    for resource in deepcopy(resources or []):
        if not resource.get('file_id') and resource.get('doc_id'):
            row=fetch_one(conn,'SELECT source_file_id FROM kb_documents WHERE doc_id=%s',(resource['doc_id'],))
            resource['file_id']=(row or {}).get('source_file_id') or ''
        out.append(resource)
    return out


def require_legacy_creation_slot(conn, draft, *, user_id):
    from app.services.authoring_form_service import workflow_child_form

    source = draft.get('form_source') or {}
    form = fetch_one(conn, '''SELECT form_draft_id,owner_user_id FROM authoring_form_drafts
        WHERE form_draft_id::text=%s AND owner_user_id=%s''', (str(source.get('form_draft_id') or ''), user_id))
    if not workflow_child_form(conn, form):
        raise ValueError('legacy_authoring_read_only')


def materialize_wrapper(conn, *, child, draft, user_id, is_admin, base=None):
    """Derive the section entry for this exact child version.

    A revise of the child gives the entry the base already derived a new
    Version (same Skill) instead of another entry Skill in the library.
    """
    from app.services.general_authoring_service import _create_skill_record, _freeze_v2_definition, _v2_version_payload, _editor_contract
    from app.services.skill_service import create_skill_version
    row=fetch_one(conn,'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',(child['version_id'],))
    meta=loads_json((row or {}).get('authoring_meta_json'),{})
    intent=meta.get('document_batch_intent')
    if not intent: return child
    # The remaining caller is a child form opened by a saved multi-step return slot.
    require_legacy_creation_slot(conn, draft, user_id=user_id)
    def project(entry):
        if (draft.get('form_source') or {}).get('processing') == 'document':
            # The single-section skill reopens in the form; its derived
            # section entry carries its own workflow canvas contract.
            return {**child, **_editor_contract('skill',child['skill_id'],child['version_id'],is_admin=is_admin),
                    'document_batch_entry': entry}
        return entry
    entry=intent.get('entry')
    # A revise may carry the baseline's intent; its entry binds the old child.
    if entry and intent.get('child_version_id',child['version_id'])==child['version_id']: return project(entry)
    wrapper=dict(draft_id=draft['draft_id']+'_sections', request_id=draft['request_id'],object_type='workflow',
        display_name='绑定资料分段整理',description='按章节或页段独立调用同一整理版本，汇总依据与逐段完成清单，导出Excel。',
        workflow_spec=dict(format='general_workflow_v2',workflow_definition=definition(child['skill_id'],child['version_id'])),
        resources=_bindable_resources(conn,draft.get('resources')),environment_requirements=[],authoring_model={})
    parent_id=intent.get('parent_skill_id') or _base_entry_skill(conn,child=child,base=base)
    if not parent_id:
        parent_id=_create_skill_record(conn,draft=wrapper,user_id=user_id,skill_kind='workflow')
    parent=fetch_one(conn,'SELECT skill_id,visibility_scope,owner_user_id,updated_by FROM skills WHERE skill_id=%s',(parent_id,))
    if not parent: raise ValueError('document_section_entry_missing')
    # The persisted relation precedes compilation. A request-supplied flag does
    # not open arbitrary draft dependencies or publish either side.
    intent['parent_skill_id']=parent_id
    execute(conn,'UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',(dumps_json(meta),child['version_id']))
    frozen=_freeze_v2_definition(conn,parent_skill=dict(parent),definition=wrapper['workflow_spec']['workflow_definition'],user_id=user_id,is_admin=is_admin)
    label='authoring-revise' if entry or base else 'authoring-draft-v1'
    version_id=create_skill_version(conn,parent_id,_v2_version_payload(wrapper,label=label,frozen=frozen),caller_is_admin=is_admin,caller_user_id=user_id)
    execute(conn,"UPDATE skill_versions SET compiled_dsl_json=%s,validation_result='pass',validation_messages_json='[]',is_published=0 WHERE skill_version_id=%s",(dumps_json(frozen),version_id))
    # Reference bindings are inherited through the exact child by the existing
    # publish owner; draft trial needs the same authorized binding set now.
    from app.services.general_authoring_service import _bind_resources
    _bind_resources(conn,skill_id=parent_id,draft=wrapper,user_id=user_id,is_admin=is_admin)
    entry=dict(skill_id=parent_id,version_id=version_id,**_editor_contract('workflow',parent_id,version_id,'general_workflow_v2',is_admin=is_admin))
    intent.update(entry=entry,child_version_id=child['version_id'])
    execute(conn,'UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',(dumps_json(meta),child['version_id']))
    return project(entry)


def _base_entry_skill(conn, *, child, base):
    """The entry Skill the revised baseline version already derived, if any."""
    if not base or str(base.get('skill_id') or '')!=str(child['skill_id']) or not base.get('version_id'): return None
    row=fetch_one(conn,'SELECT authoring_meta_json FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',(child['skill_id'],base['version_id']))
    return (loads_json((row or {}).get('authoring_meta_json'),{}) or {}).get('document_batch_intent',{}).get('parent_skill_id')


def assert_published_child(conn, graph):
    if not qualified_definition(graph): return
    config=graph['nodes'][2]['config']['body']['nodes'][0]['config']
    row=fetch_one(conn,'SELECT is_published FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',(config['skill_id'],config['skill_version_id']))
    if not row or not row['is_published']: raise ValueError('document_section_child_publish_required')


def _frozen_sections(conn, run_id):
    from app.services import workflow_v2_iteration_store as store
    return [loads_json(row['frozen_input_json'], {}) for row in store.items(conn, run_id)]


def _frozen_coverage(conn, run_id, marker):
    if not isinstance(marker, dict):
        raise SectionIdentityError('document_section_identity_drift')
    frozen = _frozen_sections(conn, run_id)
    pages = marker.get('page_gaps', [])
    if ((not frozen and not pages) or digest(frozen) != marker.get('material_hash')
            or (pages or 'page_gap_hash' in marker) and digest(pages) != marker.get('page_gap_hash')):
        raise SectionIdentityError('document_section_identity_drift')
    return frozen, pages


def _saved_source_files(conn, frozen):
    ids = set()
    for item in frozen:
        identity = item.get('identity') if isinstance(item, dict) else None
        exact = identity.get('exact') if isinstance(identity, dict) else None
        if not isinstance(exact, dict) or not isinstance(exact.get('doc_id'), str) or not exact['doc_id']:
            raise ValueError('document_section_saved_source_missing')
        ids.add(exact['doc_id'])
    if not ids:
        raise ValueError('document_section_saved_source_missing')
    # Existence is checked without an ACL filter: permission denial must never look like deletion.
    return [fetch_one(conn, '''SELECT d.doc_id AS saved_doc_id, f.* FROM kb_documents d
        LEFT JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_id=%s''', (doc_id,)) for doc_id in ids]


def read_access(conn, run_id, user_id):
    if conn is None: return False, None
    from app.services.patient_record_run_context import load_user
    from app.services.object_access_policy import check_object_read_access
    from app.services.library_access_service import _build_kb_tier_visibility, _lookup_user_department
    from app.core.private_file_sources import PRIVATE_SOURCE_CHANNELS
    row = fetch_one(conn, '''SELECT user_id,inputs_json,options_json,parent_run_id,skill_id,skill_version_id
        FROM general_runs WHERE run_id=%s''', (run_id,))
    options = loads_json((row or {}).get('options_json'), {}) or {}
    if '_document_section' in options:
        child = row
        parent_id = child.get('parent_run_id')
        if parent_id is None or parent_id == run_id:
            return True, 'DOCUMENT_SECTION_ACCESS_DENIED'
        row = fetch_one(conn, 'SELECT user_id,inputs_json,parent_run_id FROM general_runs WHERE run_id=%s', (parent_id,))
        marker = loads_json((row or {}).get('inputs_json'), {}).get('_document_sections')
        pinned = ((marker or {}).get('skills') or {}).get('organize') if isinstance(marker, dict) else None
        try:
            if (not row or row.get('parent_run_id') or row['user_id'] != child['user_id']
                    or not pinned or pinned.get('skill_id') != child['skill_id']
                    or pinned.get('skill_version_id') != child['skill_version_id']
                    or not bound_item(conn, run_id)):
                return True, 'DOCUMENT_SECTION_ACCESS_DENIED'
        except (ValueError, KeyError, TypeError):
            return True, 'DOCUMENT_SECTION_ACCESS_DENIED'
        run_id = parent_id
    marker = loads_json((row or {}).get('inputs_json'), {}).get('_document_sections')
    if not marker: return False, None
    actor = load_user(conn, user_id)
    if row['user_id'] != user_id and actor.role != 'admin': return True, 'DOCUMENT_SECTION_ACCESS_DENIED'
    try:
        # Verify the frozen source IDs before using them to authorize saved output.
        frozen, pages = _frozen_coverage(conn, run_id, marker)
        current_unavailable = {}
        for page in pages:
            frozen_source = page['identity']
            if 'ocr_quality_hash' not in frozen_source:
                continue
            doc_id = frozen_source['exact']['doc_id']
            if doc_id not in current_unavailable:
                current_unavailable[doc_id] = unavailable_page_gaps(conn, user_id=user_id, is_admin=actor.role == 'admin',
                    file_id=frozen_source['file_id'], doc_id=doc_id)
            if page not in current_unavailable[doc_id]:
                return True, 'DOCUMENT_SECTION_SOURCE_CHANGED_OR_UNAVAILABLE'
        doc_acl, doc_params = _build_kb_tier_visibility(user_id=user_id, is_admin=actor.role == 'admin',
            department=None if actor.role == 'admin' else _lookup_user_department(conn, user_id), table_alias='d')
        for source in _saved_source_files(conn, [*frozen, *pages]):
            if not source:
                continue  # A deleted document does not delete the owner's saved output.
            if not fetch_one(conn, f'SELECT d.doc_id FROM kb_documents d WHERE d.doc_id=%s AND {doc_acl}',
                    (source['saved_doc_id'], *doc_params)):
                return True, 'DOCUMENT_SECTION_ACCESS_DENIED'
            if not source.get('file_id'):
                continue  # A missing backing file is distinct from a revoked document ACL.
            if (source.get('lifecycle_status') != 'active' or source.get('source_channel') in PRIVATE_SOURCE_CHANNELS
                    or check_object_read_access(conn, table_name='files', id_column='file_id', id_value=source['file_id'],
                        user_id=user_id, role=actor.role)):
                return True, 'DOCUMENT_SECTION_ACCESS_DENIED'
    except SectionIdentityError:
        return True, 'DOCUMENT_SECTION_SOURCE_CHANGED_OR_UNAVAILABLE'
    except (ValueError, TypeError, KeyError):
        return True, 'DOCUMENT_SECTION_ACCESS_DENIED'
    return True, None


def original_material_notice(conn, run_id):
    from app.core.storage import require_local_path
    try:
        row = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
        marker = loads_json((row or {}).get('inputs_json'), {}).get('_document_sections')
        frozen, pages = _frozen_coverage(conn, run_id, marker)
        for source in _saved_source_files(conn, [*frozen, *pages]):
            if not source or not source.get('file_id') or not require_local_path(source).is_file():
                return '原始文档已不可用，当前显示已保存的结果。'
    except (ValueError, OSError):
        return '原始文档已不可用，当前显示已保存的结果。'
    return None


def execution_access(conn, run_id, user_id):
    if conn is None: return False,None
    from app.services.patient_record_run_context import load_user
    row=fetch_one(conn,'SELECT user_id,skill_id,inputs_json FROM general_runs WHERE run_id=%s',(run_id,))
    marker=loads_json((row or {}).get('inputs_json'),{}).get('_document_sections')
    if not marker: return False,None
    actor=load_user(conn,user_id)
    if row['user_id']!=user_id and actor.role!='admin': return True,'DOCUMENT_SECTION_ACCESS_DENIED'
    try:
        page_gaps = []
        objects=freeze_document(conn,run_id=run_id,user_id=user_id,skill_id=row['skill_id'],
                                is_admin=actor.role=='admin',page_gaps=page_gaps)
        frozen, saved_page_gaps = _frozen_coverage(conn, run_id, marker)
        # Resuming requires both the stored bytes and today's canonical identity.
        # The live freeze enforces current bindings and ACL.
        def sources(items):
            return {digest({k:v for k,v in item['identity'].items() if k!='unmapped_units'}) for item in items}
        if saved_page_gaps != page_gaps or sources(frozen)!=sources(objects):
            raise SectionIdentityError('document_section_identity_drift')
    except ValueError:
        return True,'DOCUMENT_SECTION_SOURCE_CHANGED_OR_UNAVAILABLE'
    return True,None


def continue_sections(conn, run_id, *, user_id):
    """Requeue the same frozen V2 run; the existing item dispatcher owns retries."""
    from fastapi import HTTPException
    from app.services import workflow_v2_iteration_store as store, general_task_service as tasks
    tasks._ensure_skill_runs_create_accept()
    active,error=execution_access(conn,run_id,user_id)
    if not active or error: raise HTTPException(403,error or 'DOCUMENT_SECTIONS_REQUIRED')
    conn.commit()
    with store.executor_lock(conn,run_id) as acquired:
        row=fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(run_id,))
        if not acquired or row['status'] in ('running','queued'):
            return dict(run_id=run_id,status=row['status'],executor_active=True)
        items=store.items(conn,run_id)
        if not any(r['status']!='success' and r['attempt']<3 for r in items):
            raise HTTPException(409,'DOCUMENT_SECTION_NO_RETRYABLE_ITEMS')
        for item in items:
            child=loads_json(item['result_json'],{}).get('child_run') or {}
            live=fetch_one(conn,'SELECT status FROM general_runs WHERE run_id=%s',(child['run_id'],)) if child.get('run_id') else None
            if live and live['status'] in ('running','queued'): raise HTTPException(409,'DOCUMENT_SECTION_CHILD_STILL_RUNNING')
        inputs=loads_json(row['inputs_json'],{})
        marker=inputs['_document_sections']
        if marker.get('quota_paused_at'):
            from datetime import datetime,timezone,timedelta
            paused=max(0,(datetime.now(timezone.utc)-datetime.fromisoformat(marker.pop('quota_paused_at'))).total_seconds())
            marker['started_at']=(datetime.fromisoformat(marker['started_at'])+timedelta(seconds=paused)).isoformat()
            execute(conn,'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',(dumps_json(inputs),run_id))
        payload=dict(skill_id=row['skill_id'],input_text=row['input_text'],input_files=[],
            options={**loads_json(row['options_json'],{}),'_workflow_inputs':inputs['_document_sections']['inputs']})
        version=fetch_one(conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(row['skill_version_id'],))
        execute(conn,"UPDATE general_runs SET status='queued',cancel_requested_at=NULL,ended_at=NULL,error_text=NULL,error_stage=NULL WHERE run_id=%s",(run_id,))
        conn.commit()
    try: tasks._EXECUTOR.submit(tasks._run_task,run_id,payload,dict(version))
    except Exception:
        execute(conn,"UPDATE general_runs SET status='failed',error_text='executor submit failed' WHERE run_id=%s AND status='queued'",(run_id,));conn.commit();raise
    return dict(run_id=run_id,status='queued',executor_active=False)
