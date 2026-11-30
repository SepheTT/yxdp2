"""Read the saved fixed-workflow ledger through its current material grants."""
import json
import re

from fastapi import HTTPException

from app.core.database import fetch_one, loads_json
from app.services import document_section_organize as sections, workspace_material_binding as bindings
from app.services import workspace_workflow_material as materials, workflow_v2_iteration_store as ledger
from app.services import workspace_workflow_chain as chains
from app.services.common_result_exit_service import verify_submission
from app.services.skill_reference_scope_service import digest


def unit_id(kind, key):
    if kind == materials.TABLE:
        return f'{key}:{materials.TABLE_NODE}:report'
    return f'{key}:organize:deliverable' if kind == materials.SECTIONS else f'{key}:check_record:report'


def _source_child(conn, parent, row, item, *, user_id):
    if row['status'] != 'success':
        return None
    if item.get('resource') is None:
        if loads_json(row['frozen_input_json'], {}) != item:
            return None
        child_id = (loads_json(row.get('result_json'), {}).get('child_run') or {}).get('run_id')
    else:
        if any(row[k] != v for k, v in item['resource'].items()):
            return None
        child_id = row['child_run_id']
    child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (child_id,)) if child_id else None
    if not child or child['parent_run_id'] != parent or child['status'] != 'success':
        return None
    try:
        claim = bindings.read_child_claim(conn, child, user_id=user_id)
        report = loads_json(child.get('output_object_json'), {})
        trace = loads_json(child.get('trace_json'), {})
        if not claim or claim['object_key'] != item['item_key'] or not verify_submission(
                dict(output=child.get('output'), output_object=report, trace=trace), run_id=child_id,
                version_id=child['skill_version_id'], original_input=loads_json(child['inputs_json'], {}), check_input=True):
            return None
        if item.get('resource') is None:
            if (sections.bound_item(conn, child_id) != item or sections.section_outcome(report)[0] != 'success'
                    or (report.get('section') or {}).get('item_key') != item['item_key']):
                return None
        else:
            from app.services.batch_check_service import project_item

            result = project_item(row, child, report)
            if (result['status'] not in ('success', 'not_applicable')
                    or (result.get('result_completion') or {}).get('state') != 'complete'):
                return None
    except (HTTPException, ValueError, TypeError, KeyError, OSError):
        return None
    return child


def _receipt(child):
    return dict(parent_run_id=child['parent_run_id'], child_run_id=child['run_id'],
                result_hash=digest([child.get('output'), loads_json(child.get('output_object_json'), {})]))


def reuse_for(binding, key):
    private = (binding or {}).get('private') or {}
    if private.get('execution_scope') == 'partial':
        return ((private.get('revision_plan') or {}).get('reuse') or {}).get(key)
    return None


def read_reused_child(conn, binding, item, reuse, *, user_id):
    if (not isinstance(reuse, dict) or reuse != reuse_for(binding, item['item_key'])
            or not reuse.get('parent_run_id') or reuse['parent_run_id'] == binding['run_id']):
        return None
    origin = bindings.saved_row(conn, reuse['parent_run_id'])
    if (not origin or origin['user_id'] != user_id or origin['skill_id'] != binding['skill_id']
            or origin['run_purpose'] != 'studio_eval'):
        return None
    try:
        _, _, source_binding, selection = bindings.read_binding(conn, origin, user_id=user_id)
        if (source_binding['root_id'] != binding['root_id']
                or source_binding['workflow_hashes'] != binding['workflow_hashes']
                or item not in selection['objects']):
            return None
        index = selection['objects'].index(item)
        profile, node = (('encounter_batch_v1', 'check_records') if item.get('resource') is not None else
                         (sections.PROFILE, sections.ITERATION_ID))
        row = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s
            AND profile=%s AND iteration_node_id=%s AND item_index=%s''', (origin['run_id'], profile, node, index))
        child = _source_child(conn, origin['run_id'], row, item, user_id=user_id) if row else None
        if child and _receipt(child) == reuse:
            return child
    except (HTTPException, ValueError, TypeError, KeyError, OSError):
        return None


def reusable_objects(conn, run_id, selection, *, user_id):
    run = bindings.saved_row(conn, run_id)
    if not run or run['user_id'] != user_id or run['run_purpose'] != 'studio_eval':
        return {}
    try:
        _, _, binding, current = bindings.read_binding(conn, run, user_id=user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError):
        return {}
    if current != selection:
        return {}
    reusable = {}
    frozen_limits = {}
    from app.services.runtime_limits import freeze_version

    for row in ledger.items(conn, run_id):
        if not 0 <= row['item_index'] < len(selection['objects']):
            continue
        item = selection['objects'][row['item_index']]
        reuse = loads_json(row.get('result_json'), {}).get('reuse')
        child = (read_reused_child(conn, binding, item, reuse, user_id=user_id) if reuse else
                 _source_child(conn, run_id, row, item, user_id=user_id))
        if not child:
            continue
        version_id = child['skill_version_id']
        if version_id not in frozen_limits:
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,))
            frozen_limits[version_id] = freeze_version(conn, version, record=selection['kind'] == materials.RECORDS)
        original = loads_json(child['skill_version_snapshot_json'], {}).get('_runtime_limits') or {}
        current_limits = frozen_limits[version_id]
        if original and all(original.get(key) == current_limits.get(key) for key in (
                'model_name', 'model_id', 'config_version', 'S', 'O', 'packet_capacity')):
            reusable[item['item_key']] = _receipt(child)
    return reusable


def _read_section(conn, row, *, parent_run_id, binding, item, user_id):
    saved = loads_json(row.get('result_json'), {}) or {}
    if not isinstance(saved, dict):
        return {}
    reuse = saved.get('reuse')
    if reuse != reuse_for(binding, item['item_key']):
        return {}
    if reuse:
        if row['status'] != 'success' or row['child_run_id']:
            return {}
        child = read_reused_child(conn, binding, item, reuse, user_id=user_id)
        if not child:
            return {}
        trace = loads_json(child.get('trace_json'), {})
        agent = trace.get('agent_trace', trace)
        return dict(result=dict(table=loads_json(child.get('output_object_json'), {}), child_run_id=child['run_id'],
                                evidence_floor=agent.get('evidence_floor') or {}), reused=True)
    child_id = (saved.get('child_run') or {}).get('run_id')
    child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (child_id,)) if child_id else None
    if not child or child['parent_run_id'] != parent_run_id or child['status'] != 'success':
        return {}
    try:
        claim = bindings.read_child_claim(conn, child, user_id=user_id)
        if not claim or claim['object_key'] != item['item_key'] or sections.bound_item(conn, child_id) is None:
            return {}
        trace = loads_json(child.get('trace_json'), {}) or {}
        output = loads_json(child.get('output_object_json'), {})
        if not verify_submission(dict(output=child.get('output'), output_object=output, trace=trace),
                run_id=child_id, version_id=child['skill_version_id'],
                original_input=loads_json(child['inputs_json'], {}), check_input=True):
            return {}
        if (output.get('section') or {}).get('item_key') != item['item_key']:
            return {}
    except (HTTPException, ValueError, TypeError, KeyError, OSError):
        return {}
    agent = trace.get('agent_trace', trace)
    return dict(result=dict(table=output, child_run_id=child_id, evidence_floor=agent.get('evidence_floor') or {}))


def _sections_report(conn, run, binding, material, *, user_id):
    marker = loads_json(run.get('inputs_json'), {}).get('_document_sections')
    if not marker:
        return None
    objects, gaps = sections._frozen_coverage(conn, run['run_id'], marker)
    if objects != material['objects'] or gaps != material['page_gaps']:
        raise ValueError('workspace_material_changed')
    values = []
    rows = ledger.profile_items(conn, run['run_id'], profile=sections.PROFILE, node='organize_sections')
    by_index = {row['item_index']: row for row in rows}
    for index, item in enumerate(objects):
        row = by_index.get(index)
        if row is None:
            values.append(dict(item_index=index, status='pending', attempt=0))
            continue
        if row['item_key'] != item['item_key']:
            values.append(dict(item_index=index, status='failed', attempt=row['attempt'],
                               safe_reason='本段结果无法核对', unavailable=True))
            continue
        captured = _read_section(conn, row, parent_run_id=run['run_id'], binding=binding, item=item, user_id=user_id)
        unavailable = row['status'] == 'success' and not captured
        status = 'failed' if unavailable else row['status']
        values.append(dict(**captured, item_index=row['item_index'], status=status, attempt=row['attempt'],
            safe_reason='本段结果无法核对' if status == 'failed' else None, unavailable=unavailable))
    report = sections.merge_results(objects, values, frozen_columns=marker['columns'], page_gaps=gaps)
    for item, value in zip(report['sections'], values):
        if value.get('unavailable'):
            item['result_unavailable'] = True
    if 'original_object_count' in material:
        report['selection_coverage'] = dict(selected=len(objects), available=material['original_object_count'])
    return report


def section_artifact_readable(conn, run_id, *, user_id):
    """Saved bytes can contain every original result, including reused sections."""
    run = bindings.saved_row(conn, run_id)
    if not run:
        return False
    if not bindings.requires_result_readback(run):
        return True  # The legacy section ACL has already been checked.
    try:
        _, _, binding, material = bindings.read_binding(conn, run, user_id=user_id)
        objects = material['objects']
        rows = ledger.profile_items(conn, run_id, profile=sections.PROFILE, node=sections.ITERATION_ID)
        for row in rows:
            index = row['item_index']
            if not 0 <= index < len(objects):
                return False
            item = objects[index]
            if row['item_key'] != item['item_key']:
                return False
            saved = loads_json(row.get('result_json'), {})
            if not isinstance(saved, dict):
                return False
            if (row['status'] == 'success' or reuse_for(binding, item['item_key']) or saved.get('reuse')) and not _read_section(
                    conn, row, parent_run_id=run_id, binding=binding, item=item, user_id=user_id):
                return False
        # A removed row must not grant access to a snapshot made before removal.
        return len(rows) == len(objects)
    except (HTTPException, ValueError, TypeError, KeyError, OSError):
        return False


CHAIN_PROFILE = chains.PROFILE_V1
CHAIN_PROFILES = (chains.PROFILE_V1, chains.PROFILE_V2)
BASIS_SEPARATOR = '｜'
CHAIN_READER = materials.CHAIN_READER
_SOURCE_PRIVATE = ('delivery_window', 'sent_window', 'receipt_seal', 'receipt_seal_version')
# Plain reasons for a step that could not be read back now (E3: say why, and what to do).
_UNREADABLE = {
    'workspace_material_changed': '主资料在试跑后发生了变化，或你已无权读取它。请重新选择主资料后再试跑。',
    'workspace_material_unavailable': '主资料当前无法读取（可能已被移走或收回权限）。请重新选择主资料后再试跑。',
    'workspace_material_binding_invalid': '这一步与本次试跑的资料对不上，结果不能使用。请重新试跑。',
    'workspace_workflow_step_unavailable': '这一步使用的技能已停用或你无权使用。请换用技能后重新试跑。',
    'workspace_workflow_step_drift': '这一步使用的技能内容已变化。请换用当前版本后重新试跑。',
    'workspace_workflow_step_reference_changed': '这一步使用的技能参考资料已变更。请换用它的新版本后重新试跑。',
    'workspace_workflow_parent_changed': '这次试跑已不是当前草稿的试跑，结果不能使用。请重新试跑。',
    'ordinary_file_host_submission_required': '这一步的结果没有通过平台封签核对，不能使用。请重新试跑这一步。',
    'ordinary_file_saved_source_unavailable': '这一步引用的原文已无法在主资料中找到。请重新试跑这一步。',
    'child_result_submission_invalid': '这一步的结果没有通过平台封签核对，不能使用。请重新试跑这一步。',
    'workspace_chain_reference_unreadable': '这一步引用的参考资料已无权读取。请恢复权限或换用技能后重新试跑。',
    'workspace_chain_object_quote_missing': '这一步引用的对象原文不在上一步交出的内容里。请标记这一步后重新试跑。',
    'workspace_chain_source_unsupported': '这一步引用了无法核对来源的内容。请换用技能或标记这一步后重新试跑。',
}


def _reason(exc_or_code):
    code = str(exc_or_code).split(':', 1)[0].strip()
    return _UNREADABLE.get(code, '这一步的结果暂时无法核对。请标记这一步后重新试跑。')


def _plain_error(text):
    text = str(text or '')
    return text.split(':', 1)[1].strip() if ':' in text else ''


def chain_unit_id(step):
    return f'{step}:deliverable'


def _chain_receipt(child, step_hash):
    return dict(_receipt(child), step_hash=step_hash)


def _run_graph(conn, version_id):
    version = fetch_one(conn, 'SELECT compiled_dsl_json FROM skill_versions WHERE skill_version_id=%s', (version_id,))
    return loads_json((version or {}).get('compiled_dsl_json'), {})


def _run_chain(conn, version_id):
    version = fetch_one(conn, 'SELECT compiled_dsl_json,authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
                        (version_id,))
    declared = bindings.declaration(version or {}) or {}
    requirements = declared.get('requirements') if declared.get('kind') == materials.CHAIN else None
    return loads_json((version or {}).get('compiled_dsl_json'), {}), requirements


def read_reused_step(conn, binding, material, node_id, reuse, *, user_id):
    """A reused step child belongs to an earlier trial of the same workspace and material."""
    if (not isinstance(reuse, dict) or reuse != reuse_for(binding, node_id)
            or not reuse.get('parent_run_id') or reuse['parent_run_id'] == binding['run_id']):
        return None
    origin = bindings.saved_row(conn, reuse['parent_run_id'])
    if (not origin or origin['user_id'] != user_id or origin['skill_id'] != binding['skill_id']
            or origin['run_purpose'] != 'studio_eval'):
        return None
    try:
        _, _, source_binding, selection = bindings.read_binding(conn, origin, user_id=user_id)
        child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (reuse.get('child_run_id'),))
        if (source_binding['root_id'] != binding['root_id'] or selection != material or not child
                or child['parent_run_id'] != origin['run_id'] or child['status'] != 'success'):
            return None
        claim = bindings.read_child_claim(conn, child, user_id=user_id)
        if not claim or claim['node_id'] != node_id or _chain_receipt(child, reuse.get('step_hash')) != reuse:
            return None
        return child
    except (HTTPException, ValueError, TypeError, KeyError, OSError):
        return None


def _step_child(conn, run_id, binding, material, node_id, *, user_id):
    """The step's run for this parent: its verified reuse, or its own claimed child.

    Children are found by their host-written claim, not the parent's trace, so a
    step still running its successors can already be read.
    Returns (child_or_None, problem_code_or_None).
    """
    reuse = reuse_for(binding, node_id)
    if reuse:
        child = read_reused_step(conn, binding, material, node_id, reuse, user_id=user_id)
        return (child, None) if child else (None, 'workspace_workflow_step_unavailable')
    child = fetch_one(conn, f'''SELECT * FROM general_runs WHERE parent_run_id=%s
        AND NULLIF(options_json,'')::jsonb->'{bindings.STEP_KEY}'->>'node_id'=%s
        ORDER BY created_at DESC LIMIT 1''', (run_id, node_id))
    if not child:
        return None, None
    try:
        claim = bindings.read_child_claim(conn, child, user_id=user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError) as exc:
        return None, str(exc) or 'workspace_material_binding_invalid'
    if not claim or claim['node_id'] != node_id:
        return None, 'workspace_material_binding_invalid'
    return child, None


def _chain_step_report(conn, child, *, user_id):
    """A reader step is read by its own single-file reader with current grants."""
    try:
        readback = bindings.result_readback(conn, child, user_id=user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError):
        return None
    return readback[0] if readback else None


def _first_step_view(first):
    """A reader step as its own reader delivers it now: rows, sources and the verified handoff.

    Only units the reader verified (cells with checked citations) are handed on;
    units it left for manual checking (for example unreadable parts) are shown
    as needing review and never passed to the next step as checked content.
    """
    report = first['output_object'] or {}
    labels = {field['key']: field['label'] for field in (report.get('shape') or {}).get('fields') or []}
    sources = {source['source_ref']: {key: value for key, value in source.items() if key not in _SOURCE_PRIVATE}
               for source in (first.get('knowledge_grounding') or {}).get('sources') or []}
    rows, verified, handoff = [], [], []
    for unit in report.get('units') or []:
        refs = [cite['source_ref'] for cite in unit.get('citations') or [] if cite['source_ref'] in sources]
        cells = [[labels.get(key, key), value] for key, value in (unit.get('cells') or {}).items()]
        done = unit.get('state') == 'verified' and bool(cells) and bool(refs)
        rows.append(dict(cells=cells if done else [], source_refs=refs if done else [],
                         state='verified' if done else 'manual_required'))
        if done:
            quotes = [cite.get('quote') or '' for cite in unit.get('citations') or [] if cite['source_ref'] in sources]
            verified.append(([value for _, value in cells] + quotes, refs))
            handoff.append(dict(cells={label: value for label, value in cells}, quotes=quotes))
    return report, sources, rows, verified, handoff


def _normalized(text):
    """Collapse each whitespace run to one space; characters on either side stay apart."""
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def _quoted_in(needle, piece):
    """One contiguous run of one delivered piece; a single character only as the whole piece."""
    piece = _normalized(piece)
    return bool(needle) and (needle == piece if len(needle) < 2 else needle in piece)


def match_second_step(paragraphs, verified, *, before='第一步'):
    """Keep a paragraph only when every quoted basis is in a verified unit of the previous step."""
    result = []
    for item in paragraphs if isinstance(paragraphs, list) else []:
        item = item if isinstance(item, dict) else {}
        text, basis = item.get('text'), item.get('basis')
        quotes = [quote for quote in basis.split(BASIS_SEPARATOR) if quote.strip()] if isinstance(basis, str) else []
        refs, matched = [], isinstance(text, str) and bool(text.strip()) and bool(quotes)
        for quote in quotes if matched else []:
            needle = _normalized(quote)
            found = next((unit_refs for pieces, unit_refs in verified
                          if any(_quoted_in(needle, piece) for piece in (
                              [pieces] if isinstance(pieces, str) else pieces))), None)
            if found is None:
                matched = False
                break
            refs.extend(ref for ref in found if ref not in refs)
        result.append(dict(text=text if matched else None, source_refs=refs if matched else [],
            basis=quotes if matched else [], state='verified' if matched else 'manual_required',
            reason=None if matched else f'这段的依据没能在{before}已核对的内容里逐字找到，待人工核对。'))
    return result


def _writer_paragraphs(value):
    from app.services.authoring_workspace_workflow import _second_step
    return _second_step(value)


def _check_items_view(conn, child, upstream_text, *, user_id):
    """A published check_items/v1 step: sealed items whose sources still verify now.

    Object quotes must be in what the previous step handed on; the skill's own
    rules belong to its frozen version; reference documents must be readable
    by this reader now; package reference text stays citable while installed.
    Anything else stops the step instead of being passed on.
    """
    from app.services.common_result_exit_service import adopt_child_result
    from app.services.general_workflow_v2_service import DbDependencyResolver, DependencyUnavailable
    from app.services.tool_runtime.reference_data_tools import REFERENCE_DATA_TOOLS

    result = dict(output=child.get('output'), output_object=loads_json(child.get('output_object_json'), None),
                  trace=loads_json(child.get('trace_json'), {}) or {}, status=child['status'])
    adopted = adopt_child_result(result, run_id=child['run_id'], version_id=child['skill_version_id'])
    report = adopted['output_object'] or {}
    resolver = DbDependencyResolver(conn, user_id=user_id, is_admin=False)
    upstream = _normalized(upstream_text)
    items, verified, handoff, sources = [], [], [], {}
    for item in report.get('items') or []:
        checked = item.get('evidence_floor_verdict') == '已核对依据'
        quotes, refs = [], []
        for basis in item.get('basis') or [] if checked else []:
            role, quote = basis.get('role'), basis.get('quote') or ''
            if role == 'object_original':
                if not _normalized(quote) or _normalized(quote) not in upstream:
                    raise ValueError('workspace_chain_object_quote_missing')
            elif role == 'local_rule_original':
                if basis.get('skill_version_id') not in (None, child['skill_version_id']):
                    raise ValueError('workspace_chain_source_unsupported')
            elif role == 'reference_original':
                document = str(basis.get('document_id') or '')
                if basis.get('channel') in REFERENCE_DATA_TOOLS or basis.get('channel') == 'read_skill_rules' \
                        or document.startswith('skill_rule:'):
                    pass
                elif document:
                    try:
                        resolver._readable_document(document)
                    except DependencyUnavailable as exc:
                        raise ValueError('workspace_chain_reference_unreadable') from exc
                else:
                    raise ValueError('workspace_chain_source_unsupported')
            else:
                continue
            ref = basis.get('source_ref') or f'basis-{len(sources) + 1}'
            sources[ref] = {key: basis.get(key) for key in ('document_id', 'document_name', 'page_no', 'role')
                            if basis.get(key) is not None} | {'excerpt': quote, 'source_ref': ref}
            quotes.append(quote)
            refs.append(ref)
        label = item.get('check_label') or item.get('label') or ''
        entry = dict(label=label, conclusion=item.get('conclusion') or '', reason=item.get('reason') or '',
                     state='verified' if checked else 'manual_required', source_refs=refs)
        items.append(entry)
        if checked:
            verified.append(([entry['conclusion'], entry['reason'], *quotes], refs))
            handoff.append(dict(label=label, conclusion=entry['conclusion'], reason=entry['reason'], quotes=quotes))
    complete = bool(items) and all(item['state'] == 'verified' for item in items)
    return dict(items=items, sources=sources, verified=verified, handoff=dict(items=handoff),
                state='complete' if complete else 'incomplete')


def _chain_views(conn, run, binding, material, requirements, *, user_id, until=None, given=None):
    """Each step as its readback delivers it now, in order; a step stands on its predecessor's checked handoff."""
    from app.services.tool_runtime.ordinary_file_submission import report_gaps

    declared = chains.steps(requirements)
    parent = fetch_one(conn, 'SELECT status,error_text,output,output_object_json,trace_json,skill_version_id FROM general_runs WHERE run_id=%s',
                       (run['run_id'],)) or {}
    running = parent.get('status') in ('queued', 'running', 'cancel_requested')
    views, previous = [], None
    for index, step in enumerate(declared):
        node_id = step['node']
        view = dict(key=node_id, title=chains.title(index), requirement=step['text'], role=step['role'],
                    source=step['source'], reused=bool(reuse_for(binding, node_id)), gaps=[], sources={},
                    verified=[], handoff=None)
        views.append(view)
        if previous is not None and previous['handoff'] is None:
            view['state'] = 'running' if running and previous['state'] == 'running' else 'not_delivered'
            if view['state'] == 'not_delivered':
                view['gaps'].append(f'{previous["title"]}没有可核对的结果，{view["title"]}不能据此交付。')
            previous = view
            continue
        if given is not None and node_id == given[0]:
            child, problem = given[1], None
        else:
            child, problem = _step_child(conn, run['run_id'], binding, material, node_id, user_id=user_id)
        if child is None:
            if problem:
                view['state'] = 'unavailable'
                view['gaps'].append(f'{view["title"]}结果无法核对：' + _reason(problem))
            elif running:
                view['state'] = 'running'
            else:
                view['state'] = 'not_delivered'
                failure = _plain_error(parent.get('error_text'))
                view['gaps'].append(f'{view["title"]}没有运行完成' + (f'：{failure}' if failure else '。') + '可标记这一步后重新试跑。')
            previous = view
            continue
        if child['status'] != 'success':
            view['state'] = 'running' if child['status'] in ('queued', 'running') else 'unavailable'
            if view['state'] == 'unavailable':
                failure = _plain_error(child.get('error_text'))
                view['gaps'].append(f'{view["title"]}运行没有成功' + (f'：{failure}' if failure else '。') + '可标记这一步后重新试跑。')
            previous = view
            continue
        try:
            if step['role'] == chains.READER:
                try:
                    readback = bindings.result_readback(conn, child, user_id=user_id)
                except (HTTPException, ValueError, TypeError, KeyError, OSError) as exc:
                    raise ValueError(str(exc) or 'workspace_material_unavailable') from exc
                first = readback[0] if readback else None
                if not first or not first.get('output_object'):
                    raise ValueError('ordinary_file_host_submission_required')
                report, sources, rows, verified, handoff = _first_step_view(first)
                view.update(rows=rows, sources=sources, verified=verified,
                            handoff=dict(units=handoff) if verified else None)
                view['gaps'].extend(report_gaps(report) if report.get('coverage') else [])
                view['state'] = 'complete' if (report.get('completion') or {}).get('status') == 'complete' else 'incomplete'
                if not verified:
                    view['gaps'].append(f'{view["title"]}没有整理出能对上原文的内容，后面的步骤不能据此交付。可修改这一步的要求后重新试跑。')
            elif step['role'] == chains.WRITER:
                if chains.is_v2(requirements):
                    raw = loads_json(child.get('output_object_json'), None) or child.get('output')
                else:
                    from app.services.common_result_exit_service import verify_submission
                    saved = loads_json(parent.get('output_object_json'), {}) or {}
                    sealed = verify_submission(dict(output=parent.get('output'), output_object=saved,
                        trace=loads_json(parent.get('trace_json'), {})), run_id=run['run_id'],
                        version_id=parent.get('skill_version_id'))
                    raw = saved.get('second_step') if parent.get('status') == 'success' and sealed and \
                        saved.get('kind') == CHAIN_PROFILE else None
                    raw = raw if isinstance(raw, dict) else None
                written = _writer_paragraphs(raw) if raw is not None else dict(paragraphs=[])
                paragraphs = match_second_step(written['paragraphs'], previous['verified'], before=previous['title'])
                if written.get('format_error'):
                    view['gaps'].append(f'{view["title"]}的结果格式无法读取，本次没有交付{view["title"]}。可标记这一步后重新试跑。')
                verified = [([item['text'], *item['basis']], item['source_refs'])
                            for item in paragraphs if item['state'] == 'verified']
                view.update(paragraphs=paragraphs, verified=verified,
                            handoff=dict(paragraphs=[dict(text=item['text'], basis=BASIS_SEPARATOR.join(item['basis']))
                                                     for item in paragraphs if item['state'] == 'verified']) if verified else None)
                view['state'] = ('not_delivered' if not paragraphs else
                                 'complete' if all(item['state'] == 'verified' for item in paragraphs) else 'incomplete')
            else:
                upstream = json.dumps(previous['handoff'], ensure_ascii=False) if previous else ''
                checked = _check_items_view(conn, child, upstream, user_id=user_id)
                view.update(items=checked['items'], sources=checked['sources'], verified=checked['verified'],
                            handoff=checked['handoff'] if checked['verified'] else None, state=checked['state'])
        except ValueError as exc:
            view.update(state='unavailable', handoff=None, verified=[])
            view['gaps'].append(f'{view["title"]}结果无法核对：' + _reason(exc))
        view['child_run_id'] = child['run_id']
        previous = view
        if until is not None and node_id == until:
            break
    return views


def chain_step_handoff(conn, binding, material, requirements, node_id, child, *, user_id):
    """What the next step receives: the given step's checked readback, built on every earlier step's."""
    run = dict(run_id=binding['run_id'])
    views = _chain_views(conn, run, binding, material, requirements, user_id=user_id, until=node_id,
                         given=(node_id, child))
    view = views[-1]
    if view['key'] != node_id or view['handoff'] is None:
        raise ValueError('workspace_chain_step_unverified')
    return dict(text=json.dumps(view['handoff'], ensure_ascii=False), object=view['handoff'])


def chain_handoff(conn, child, *, user_id):
    """Version 1 compatibility: the first step's checked handoff for the second step."""
    first = _chain_step_report(conn, child, user_id=user_id) if child else None
    if first is None or not first.get('output_object'):
        raise ValueError('workspace_chain_first_step_unverified')
    value = dict(units=_first_step_view(first)[4])
    return dict(text=json.dumps(value, ensure_ascii=False), object=value)


def reusable_chain_steps(conn, run_id, selection, *, user_id):
    """Every step of an earlier trial whose own result, and every predecessor's, still verifies."""
    from app.services.runtime_limits import freeze_version

    run = bindings.saved_row(conn, run_id)
    if not run or run['user_id'] != user_id or run['run_purpose'] != 'studio_eval':
        return {}
    try:
        _, _, binding, current = bindings.read_binding(conn, run, user_id=user_id)
        graph, requirements = _run_chain(conn, run['skill_version_id'])
        if current != selection or not requirements or not chains.matches(graph, requirements):
            return {}
        available = {}
        for view in _chain_views(conn, run, binding, current, requirements, user_id=user_id):
            if view['handoff'] is None or not view.get('child_run_id'):
                break
            child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (view['child_run_id'],))
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (child['skill_version_id'],))
            original = loads_json(child['skill_version_snapshot_json'], {}).get('_runtime_limits') or {}
            current_limits = freeze_version(conn, version)
            if not original or any(original.get(key) != current_limits.get(key) for key in (
                    'model_name', 'model_id', 'config_version', 'S', 'O', 'packet_capacity')):
                break
            available[view['key']] = _chain_receipt(child, chains.step_hash(graph, requirements, view['key']))
        return available
    except (HTTPException, ValueError, TypeError, KeyError, OSError, StopIteration):
        return {}


def _prefixed(requirements, node_id, ref):
    return f'{node_id}:{ref}' if chains.is_v2(requirements) else ref


def _chain_report(conn, run, binding, material, *, user_id):
    graph, requirements = _run_chain(conn, run['skill_version_id'])
    views = _chain_views(conn, run, binding, material, requirements, user_id=user_id)
    sources, steps = {}, []
    for view in views:
        for ref, source in view['sources'].items():
            sources[_prefixed(requirements, view['key'], ref)] = source
        step = {key: view[key] for key in ('key', 'title', 'requirement', 'state', 'gaps', 'reused', 'role')}
        if 'rows' in view:
            step['rows'] = [dict(row, source_refs=[_prefixed(requirements, view['key'], ref) for ref in row['source_refs']])
                            for row in view['rows']]
        if 'paragraphs' in view:
            # A writer cites the previous step's units; their references stay with that step.
            prior = views[views.index(view) - 1]['key']
            step['paragraphs'] = [dict(item, source_refs=[_prefixed(requirements, prior, ref) for ref in item['source_refs']])
                                  for item in view['paragraphs']]
        if 'items' in view:
            step['items'] = [dict(item, source_refs=[_prefixed(requirements, view['key'], ref) for ref in item['source_refs']])
                             for item in view['items']]
        steps.append(step)
    complete = all(step['state'] == 'complete' for step in steps)
    return dict(kind=chains.profile(requirements), sources=sources,
                completion=dict(status='complete' if complete else 'incomplete'), steps=steps)


def chain_source_origin(conn, run, binding, material, source_ref, *, user_id):
    """The step run that owns a source shown in the chain result (fresh or verified reuse)."""
    graph, requirements = _run_chain(conn, run['skill_version_id'])
    if not requirements:
        return None
    if chains.is_v2(requirements):
        node_id, _, ref = str(source_ref).partition(':')
        if not ref:
            return None
    else:
        node_id = chains.node(0)
    child, _ = _step_child(conn, run['run_id'], binding, material, node_id, user_id=user_id)
    return child['run_id'] if child else None


def _chain_entries(step):
    if 'rows' in step:
        return [('；'.join(f'{label}：{value}' for label, value in row['cells']) + '。', row['source_refs'])
                if row['state'] == 'verified' else ('待人工核对。', []) for row in step.get('rows') or []]
    if 'items' in step:
        return [('；'.join(part for part in (item['label'], item['conclusion'], item['reason']) if part) + '。',
                 item['source_refs']) if item['state'] == 'verified' else ('待人工核对：' + (item['label'] or '检查条目'), [])
                for item in step.get('items') or []]
    return [(item['text'], item['source_refs']) if item['state'] == 'verified'
            else ('待人工核对：' + item['reason'], []) for item in step.get('paragraphs') or []]


_EMPTY_STEP = dict(not_delivered='本次未交付。', unavailable='本步结果无法核对，未交付。', running='这一步还在进行中。',
                   incomplete='本步没有已核对的内容。', complete='本步没有可交付的内容。')


def chain_author_result(report):
    """Present every step with the existing author result sections."""
    from app.services.author_result_service import SCHEMA

    if not isinstance(report, dict) or report.get('kind') not in CHAIN_PROFILES:
        return None
    titles = ([(step['key'], step.get('title') or chains.title(index)) for index, step in enumerate(report['steps'])]
              if report.get('steps') else [(chains.node(index), chains.title(index)) for index in range(2)])
    shape = dict(kind='sections', sections=[dict(key=key, title=title, cited=True) for key, title in titles])
    refs = {ref: dict(source, quote=source.get('excerpt')) for ref, source in (report.get('sources') or {}).items()}
    reader_parts, section_refs = {}, {}
    for step in report['steps']:
        parts = reader_parts.setdefault(step['key'], [])
        for text, ids in _chain_entries(step):
            parts.extend([dict(text=text, source_ids=ids), dict(text='\n\n', source_ids=[])])
            section_refs.setdefault(step['key'], []).extend(ids)
        if not parts:
            # A step that delivered nothing still says so, in the result and in every export.
            parts.append(dict(text=_EMPTY_STEP.get(step['state'], '本步没有可交付的内容。'), source_ids=[]))
    texts = {key: ''.join(part['text'] for part in parts).strip() for key, parts in reader_parts.items()}
    reasons = [gap for step in report['steps'] for gap in step.get('gaps') or []]
    complete = (report.get('completion') or {}).get('status') == 'complete'
    return dict(schema=SCHEMA, shape=shape, state='done' if complete else 'not_checked',
                organized=True, refs=refs, values={}, sections=texts, reader_parts=reader_parts,
                sources=section_refs, reasons=reasons, table_rows=None)


def read_result(conn, run, binding, material, *, user_id):
    row = fetch_one(conn, 'SELECT inputs_json,status FROM general_runs WHERE run_id=%s', (run['run_id'],))
    run = {**run, **row}
    if material['kind'] == materials.CHAIN:
        report = _chain_report(conn, run, binding, material, user_id=user_id)
    elif material['kind'] == materials.SECTIONS:
        report = _sections_report(conn, run, binding, material, user_id=user_id)
    elif material['kind'] == materials.TABLE:
        report = _table_report(conn, run, user_id=user_id) if loads_json(row['inputs_json'], {}).get(
            '_table_review') else None
    elif loads_json(row['inputs_json'], {}).get('_batch_check'):
        from app.services.batch_check_service import summary
        report = summary(conn, run['run_id'], user_id=user_id)
    else:
        report = None
    return dict(output=json.dumps(report, ensure_ascii=False, default=str) if report else None,
                output_object=report, knowledge_grounding=None)


def mask_unavailable_record_metadata(payload, report):
    if not report or report.get('kind') != 'encounter_batch_summary_v1':
        return
    items = report['items']
    if not any(item['encounter_id'] is None for item in items):
        return
    allowed = [{key: item[key] for key in ('encounter_id', 'version_id')}
               for item in items if item['encounter_id'] is not None]
    if 'material_encounters' in payload:
        payload['material_encounters'] = allowed
    if 'object_display_name' in payload:
        payload['object_display_name'] = '部分病历不可查看'
    if isinstance(payload.get('inputs'), dict):
        inputs = {key: value for key, value in payload['inputs'].items() if key not in ('_batch_check', 'input_text')}
        if isinstance(inputs.get('general_input'), dict):
            inputs['general_input'] = {**inputs['general_input'], 'encounters': allowed}
        if isinstance(inputs.get('options'), dict):
            inputs['options'] = {key: value for key, value in inputs['options'].items() if key != '_workflow_inputs'}
        payload['inputs'] = inputs
    # Aggregate diagnostics and persisted exports may still cover the hidden object.
    for key in ('trace', 'workflow_trace', 'events', 'artifacts', 'output_file'):
        payload.pop(key, None)


def from_preview(preview):
    report = preview.get('output_object') or {}
    if report.get('kind') == sections.PROFILE:
        return dict(kind=materials.SECTIONS, report=report,
            complete=(report.get('completion') or {}).get('status') == 'complete')
    if report.get('kind') in CHAIN_PROFILES:
        return dict(kind=materials.CHAIN, report=report, complete=report['completion']['status'] == 'complete')
    if report.get('kind') == TABLE_PROFILE:
        items = report.get('items') or []
        complete = (bool(items) and not report.get('unfinished')
                    and all(item.get('execution_status') == 'success' for item in items))
        return dict(kind=materials.TABLE, report=report, complete=complete)
    if report.get('kind') == 'encounter_batch_summary_v1':
        items = report['items']
        complete = bool(items) and all(item['status'] in ('success', 'not_applicable')
            and (item.get('result_completion') or {}).get('state') == 'complete' for item in items)
        return dict(kind=materials.RECORDS, report=report, complete=complete)
    return None


def has_unavailable_objects(preview):
    packet = preview.get('workspace_result') or {}
    report = packet.get('report') or {}
    if packet.get('kind') == materials.SECTIONS:
        return any(item.get('result_unavailable') for item in report.get('sections', []))
    if packet.get('kind') == materials.RECORDS:
        return any(not item.get('encounter_id') for item in report.get('items', []))
    if packet.get('kind') == materials.TABLE:
        return any(item.get('result_unavailable') for item in report.get('items', []))
    return False


def _append_sources(lines, source_ids, sources):
    for source in sources:
        name = source.get('document_name') or source.get('document_id') or source.get('source_kind')
        page = source.get('page_no')
        quote = source.get('excerpt') or source.get('quote')
        location = ' · '.join(str(part) for part in (name, f'第 {page} 页' if page else None, quote) if part)
        if location:
            lines.append(f'出处：{location}')
        source_ids.append(digest({key: source[key] for key in (
            'document_id', 'file_id', 'source_kind', 'chunk_id', 'page_no',
            'start', 'end', 'quote', 'excerpt', 'record_evidence_status',
            'version_id', 'unit_id', 'row_no', 'representation',
            'locator', 'locators', 'original_locations', 'original_page_url') if key in source}))


def _section_units(report):
    rows = {}
    for row in report.get('rows', []):
        for key in dict.fromkeys(origin['item_key'] for origin in row.get('origins', [])):
            rows.setdefault(key, []).append(row)
    for item in report.get('sections', []):
        if item.get('result_unavailable'):
            continue
        lines = [f"第 {item['section_index']} 段 · 整理 · {item['row_count']} 行"]
        lines.extend(text for text in (item.get('notice'), item.get('no_entries_reason')) if text)
        source_ids = []
        for row in rows.get(item['item_key'], []):
            lines.append(' · '.join(f"{column}：{row['cells'].get(column, '')}" for column in report['columns']))
            lines.extend(row.get('review_reasons') or [])
            _append_sources(lines, source_ids, row.get('basis') or [])
        yield unit_id(materials.SECTIONS, item['item_key']), '\n'.join(lines), source_ids


def _record_units(report):
    for item in report.get('items', []):
        if not item.get('encounter_id'):
            continue
        count = item.get('issue_count')
        lines = [f"第 {item['item_index'] + 1} 份 · 检查 · "
                 + (item.get('safe_reason') or ('问题数未知' if count is None else f'{count} 个问题'))]
        source_ids = []
        conclusion = item.get('effective_conclusion') or (item.get('decision') or {}).get('conclusion') or {}
        lines.extend(text for text in [conclusion.get('label'), *item.get('summary_notes', [])] if text)
        for issue in item.get('issues', []):
            lines.extend(issue[key] for key in ('problem', 'trigger', 'reasoning', 'recommendation') if issue.get(key))
            _append_sources(lines, source_ids, issue.get('original_sources') or [])
        for check in item.get('check_items', []):
            if check.get('conclusion_code') in ('manual_required', 'not_checked'):
                lines.extend(check[key] for key in ('check_label', 'conclusion', 'reason') if check.get(key))
                _append_sources(lines, source_ids, check.get('basis') or [])
        item_key = digest({key: item[key] for key in ('encounter_id', 'version_id')})
        yield unit_id(materials.RECORDS, item_key), '\n'.join(lines), source_ids


TABLE_PROFILE = 'user_table_review/v1'
TABLE_UNAVAILABLE = '这一组的检查结果当前无法核对（所用技能已停用或无权使用），未展示。'


def _table_child_verified(conn, run_id, item, *, user_id):
    """The group's reviewer child is this parent's bound, successful step run, as checked now."""
    child_id = (item.get('child_run') or {}).get('run_id')
    child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (child_id,)) if child_id else None
    if not child or child['parent_run_id'] != run_id or child['status'] != 'success':
        return False
    try:
        claim = bindings.read_child_claim(conn, child, user_id=user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError):
        return False
    return bool(claim) and claim['node_id'] == materials.TABLE_NODE and claim['object_key'] == item['item_key']


def unverified_item_keys(conn, run_id, *, user_id):
    """Succeeded groups whose reviewer child no longer verifies, read straight from the ledger."""
    keys = set()
    for row in ledger.items(conn, run_id):
        if row['status'] != 'success':
            continue
        saved = loads_json(row.get('result_json'), {}) or {}
        if not _table_child_verified(conn, run_id, dict(item_key=row['item_key'], child_run=saved.get('child_run')),
                                     user_id=user_id):
            keys.add(row['item_key'])
    return keys


def table_steps_unverified(conn, run_id, *, user_id):
    """Whether any succeeded group's reviewer child no longer verifies (the read gate's judgement)."""
    return bool(unverified_item_keys(conn, run_id, user_id=user_id))


def chain_steps_unverified(conn, run_id, binding, material, *, user_id):
    """Whether any step child this chain ran (or reused) no longer verifies now."""
    from app.core.database import fetch_all

    for node_id, reuse in ((binding.get('private') or {}).get('revision_plan') or {}).get('reuse', {}).items():
        if read_reused_step(conn, binding, material, node_id, reuse, user_id=user_id) is None:
            return True

    rows = fetch_all(conn, f'''SELECT * FROM general_runs WHERE parent_run_id=%s AND status='success'
        AND NULLIF(options_json,'')::jsonb ? '{bindings.STEP_KEY}' ''', (run_id,))
    for child in rows:
        try:
            if not bindings.read_child_claim(conn, child, user_id=user_id):
                return True
        except (HTTPException, ValueError, TypeError, KeyError, OSError):
            return True
    return False


def _table_report(conn, run, *, user_id):
    """The workspace's own projection: unverified groups withheld one by one."""
    from app.services.user_table_review import summary

    return summary(conn, run['run_id'], user_id=user_id, projection=True)


_TABLE_VERDICTS = {'合理': '未见问题', '不合理': '有问题', '需人工': '需人工核对'}


def _table_units(report):
    """One unit per group: problems and manual items with their basis; normal items only counted."""
    for item in report.get('items') or []:
        result = item.get('result') or {}
        verdict = result.get('verdict')
        rows = '、'.join(str(row) for row in item.get('row_indices') or [])
        lines = [f"第 {item['item_index'] + 1} 组（第 {rows} 行） · "
                 + (item.get('safe_reason') or _TABLE_VERDICTS.get(verdict, verdict or '未完成'))]
        source_ids = []
        normal = 0
        for finding in result.get('findings') or []:
            if finding.get('verdict') == '合理':
                normal += 1
                continue
            lines.extend(str(finding[key]) for key in ('verdict', 'reason') if finding.get(key))
            _append_sources(lines, source_ids, finding.get('basis') or [])
        if normal:
            lines.append(f'未见问题 {normal} 项')
        yield unit_id(materials.TABLE, item['item_key']), '\n'.join(lines), source_ids


def _chain_units(report):
    sources = report.get('sources') or {}
    labels = dict(complete='已完成', incomplete='部分完成', unavailable='无法核对', not_delivered='本次未交付', running='进行中')
    for index, step in enumerate(report.get('steps') or [], 1):
        lines = [f"第 {index} 步 · {labels.get(step['state'], step['state'])}" + (' · 沿用上次结果' if step.get('reused') else '')]
        source_ids = []
        for text, refs in _chain_entries(step):
            lines.append(text)
            _append_sources(lines, source_ids, [sources[ref] for ref in refs if ref in sources])
        lines.extend(step.get('gaps') or [])
        yield chain_unit_id(step['key']), '\n'.join(lines), source_ids


def preview_units(preview):
    packet = preview.get('workspace_result') or {}
    report = packet.get('report') or {}
    if packet.get('kind') == materials.CHAIN:
        return list(_chain_units(report))
    if packet.get('kind') == materials.SECTIONS:
        return list(_section_units(report))
    if packet.get('kind') == materials.RECORDS:
        return list(_record_units(report))
    if packet.get('kind') == materials.TABLE:
        return list(_table_units(report))
    return []


CHAIN_STEP_PROFILE = 'step_chain_step/v1'


def read_step_result(conn, parent, binding, material, claim, run, *, user_id):
    """A step child without its own readback is read like its place in the parent: only checked content."""
    if material.get('kind') != materials.CHAIN:
        return None
    graph, requirements = _run_chain(conn, parent['skill_version_id'])
    declared = {step['node']: step for step in chains.steps(requirements)} if requirements else {}
    step = declared.get(claim.get('node_id'))
    if not step or step['role'] == chains.READER:
        return None
    views = _chain_views(conn, parent, binding, material, requirements, user_id=user_id, until=step['node'],
                         given=(step['node'], fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run['run_id'],))))
    view = views[-1]
    body = {key: view[key] for key in ('paragraphs', 'items') if key in view}
    report = dict(kind=CHAIN_STEP_PROFILE, step=step['node'], gaps=view['gaps'], **body,
                  completion=dict(status='complete' if view['state'] == 'complete' else 'incomplete'))
    return dict(output=json.dumps(report, ensure_ascii=False), output_object=report, knowledge_grounding=None)


# Run-progress facts a reader may see on a chain's trace nodes; anything else
# (outputs, previews, evidence-floor audits) can carry a step's raw text.
_NODE_FACTS = ('node_id', 'type', 'label', 'status', 'attempts', 'duration_ms', 'iteration_index', 'matched_case',
               'child_run_id', 'child_run_purpose', 'result_completion', 'error_code', 'effect', 'test_mode',
               'reused', 'started_at', 'finished_at', 'ended_at')
_READER_DIAGNOSTICS = ('trace', 'workflow_trace', 'events', 'artifacts', 'output_file')
# Audits written from a step's unchecked text; never part of the checked readback.
_RAW_AUDITS = frozenset(('evidence_floor', 'original_output'))


def _without(value, keys):
    if isinstance(value, dict):
        return {key: _without(item, keys) for key, item in value.items() if key not in keys}
    if isinstance(value, list):
        return [_without(item, keys) for item in value]
    return value


def redact_reader_payload(payload, report):
    """A chain's readers get its readback projection only.

    Every saved diagnostic written from a step's own text (traces, node
    outputs, evidence-floor audits with their findings and original output)
    stays in the database and out of every reader response.
    """
    mask_unavailable_record_metadata(payload, report)
    kind = report.get('kind') if isinstance(report, dict) else None
    if kind not in (*CHAIN_PROFILES, CHAIN_STEP_PROFILE, TABLE_PROFILE):
        return
    trace = payload.get('workflow_trace')
    for key in _READER_DIAGNOSTICS:
        if kind in (*CHAIN_PROFILES, TABLE_PROFILE) and key in ('workflow_trace', 'events'):
            continue
        payload.pop(key, None)
    if kind in (*CHAIN_PROFILES, TABLE_PROFILE) and isinstance(trace, dict):
        payload['workflow_trace'] = {**{key: value for key, value in trace.items() if key != 'nodes'},
            'nodes': [{key: node[key] for key in _NODE_FACTS if key in node}
                      for node in trace.get('nodes') or [] if isinstance(node, dict)]}
    if isinstance(payload.get('analysis_result'), dict):
        for key in ('trace', 'workflow_trace', 'patient_record_report'):
            payload['analysis_result'].pop(key, None)
    cleaned = _without(payload, _RAW_AUDITS)
    payload.clear()
    payload.update(cleaned)
