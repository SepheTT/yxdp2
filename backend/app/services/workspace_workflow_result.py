"""Read the saved fixed-workflow ledger through its current material grants."""
import json
import re

from fastapi import HTTPException

from app.core.database import fetch_one, loads_json
from app.services import document_section_organize as sections, workspace_material_binding as bindings
from app.services import workspace_workflow_material as materials, workflow_v2_iteration_store as ledger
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


CHAIN_PROFILE = 'step_chain/v1'
BASIS_SEPARATOR = '｜'
CHAIN_READER = materials.CHAIN_READER
_CHAIN_TITLES = dict(step_1='第一步', step_2='第二步')
_SOURCE_PRIVATE = ('delivery_window', 'sent_window', 'receipt_seal', 'receipt_seal_version')


def chain_unit_id(step):
    return f'{step}:deliverable'


def _chain_receipt(child, step_hash):
    return dict(_receipt(child), step_hash=step_hash)


def _run_graph(conn, version_id):
    version = fetch_one(conn, 'SELECT compiled_dsl_json FROM skill_versions WHERE skill_version_id=%s', (version_id,))
    return loads_json((version or {}).get('compiled_dsl_json'), {})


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


def _chain_child(conn, run_id, binding, material, *, user_id):
    reuse = reuse_for(binding, CHAIN_READER)
    if reuse:
        return read_reused_step(conn, binding, material, CHAIN_READER, reuse, user_id=user_id)
    saved = fetch_one(conn, 'SELECT workflow_trace_json FROM general_runs WHERE run_id=%s', (run_id,))
    nodes = (loads_json((saved or {}).get('workflow_trace_json'), {}) or {}).get('nodes') or []
    child_id = next((node.get('child_run_id') for node in nodes
                     if node.get('node_id') == CHAIN_READER and node.get('iteration_index') is None), None)
    child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (child_id,)) if child_id else None
    if not child or child['parent_run_id'] != run_id or child['status'] != 'success':
        return None
    try:
        claim = bindings.read_child_claim(conn, child, user_id=user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError):
        return None
    return child if claim and claim['node_id'] == CHAIN_READER else None


def reusable_chain_steps(conn, run_id, selection, *, user_id):
    from app.services.authoring_workspace_workflow import chain_definition, chain_step_hash
    from app.services.runtime_limits import freeze_version

    run = bindings.saved_row(conn, run_id)
    if not run or run['user_id'] != user_id or run['run_purpose'] != 'studio_eval':
        return {}
    try:
        _, _, binding, current = bindings.read_binding(conn, run, user_id=user_id)
        graph = _run_graph(conn, run['skill_version_id'])
        if current != selection or not chain_definition(graph):
            return {}
        child = _chain_child(conn, run_id, binding, current, user_id=user_id)
        if not child or not (_chain_step_report(conn, child, user_id=user_id) or {}).get('output_object'):
            return {}
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (child['skill_version_id'],))
        original = loads_json(child['skill_version_snapshot_json'], {}).get('_runtime_limits') or {}
        current_limits = freeze_version(conn, version)
        if not original or any(original.get(key) != current_limits.get(key) for key in (
                'model_name', 'model_id', 'config_version', 'S', 'O', 'packet_capacity')):
            return {}
        return {CHAIN_READER: _chain_receipt(child, chain_step_hash(graph))}
    except (HTTPException, ValueError, TypeError, KeyError, OSError, StopIteration):
        return {}


def _chain_step_report(conn, child, *, user_id):
    """The first step is read by its own single-file reader with current grants."""
    try:
        readback = bindings.result_readback(conn, child, user_id=user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError):
        return None
    return readback[0] if readback else None


def _first_step_view(first):
    """The first step as its own reader delivers it now: rows, sources and the verified handoff.

    The same verified entries build the text handed to the second step and the
    check of every second-step paragraph, so the two can never disagree.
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
            # The unit's verified original quotes are part of what the first step delivered.
            quotes = [cite.get('quote') or '' for cite in unit.get('citations') or [] if cite['source_ref'] in sources]
            verified.append(([value for _, value in cells] + quotes, refs))
            handoff.append(dict(cells={label: value for label, value in cells}, quotes=quotes))
    return report, sources, rows, verified, handoff


def chain_handoff(conn, child, *, user_id):
    """What the second step receives: only the first step's entries verified by the current readback."""
    first = _chain_step_report(conn, child, user_id=user_id) if child else None
    if first is None or not first.get('output_object'):
        raise ValueError('workspace_chain_first_step_unverified')
    value = dict(units=_first_step_view(first)[4])
    return dict(text=json.dumps(value, ensure_ascii=False), object=value)


def _first_step_verified(conn, run_id, binding, material, *, user_id):
    child = _chain_child(conn, run_id, binding, material, user_id=user_id)
    first = _chain_step_report(conn, child, user_id=user_id) if child else None
    return _first_step_view(first)[3] if first and first.get('output_object') else []


def _normalized(text):
    """Collapse each whitespace run to one space; characters on either side stay apart."""
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def _quoted_in(needle, piece):
    """One contiguous run of one delivered piece; a single character only as the whole piece."""
    piece = _normalized(piece)
    return bool(needle) and (needle == piece if len(needle) < 2 else needle in piece)


def match_second_step(paragraphs, verified):
    """Keep a paragraph only when every quoted basis is in a verified first-step unit."""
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
            state='verified' if matched else 'manual_required',
            reason=None if matched else '这段的依据没能在第一步已核对的内容里逐字找到，待人工核对。'))
    return result


def _chain_report(conn, run, binding, material, *, user_id):
    row = fetch_one(conn, '''SELECT r.output,r.output_object_json,r.trace_json,r.status,r.skill_version_id,
        v.authoring_meta_json FROM general_runs r JOIN skill_versions v USING (skill_id,skill_version_id)
        WHERE r.run_id=%s''', (run['run_id'],))
    steps = bindings.declaration(row)['requirements']['steps']
    sources, verified, first_rows, gaps = {}, [], [], []
    child = _chain_child(conn, run['run_id'], binding, material, user_id=user_id)
    first = _chain_step_report(conn, child, user_id=user_id) if child else None
    if first is None or not first.get('output_object'):
        first_state = 'unavailable'
        gaps.append('第一步结果无法核对，第二步不能据此交付。')
    else:
        report, sources, first_rows, verified, _ = _first_step_view(first)
        from app.services.tool_runtime.ordinary_file_submission import report_gaps
        gaps.extend(report_gaps(report) if report.get('coverage') else [])
        first_state = 'complete' if (report.get('completion') or {}).get('status') == 'complete' else 'incomplete'
    from app.services.common_result_exit_service import verify_submission

    saved = loads_json(row['output_object_json'], {}) or {}
    second = saved.get('second_step') if saved.get('kind') == CHAIN_PROFILE else None
    sealed = verify_submission(dict(output=row['output'], output_object=saved, trace=loads_json(row['trace_json'], {})),
                               run_id=run['run_id'], version_id=row['skill_version_id'])
    paragraphs = (match_second_step(second.get('paragraphs'), verified)
                  if row['status'] == 'success' and sealed and isinstance(second, dict) else [])
    if isinstance(second, dict) and second.get('format_error'):
        gaps.append('第二步的结果格式无法读取，本次没有交付第二步。')
    second_state = ('not_delivered' if not paragraphs else
                    'complete' if all(item['state'] == 'verified' for item in paragraphs) else 'incomplete')
    complete = first_state == 'complete' and second_state == 'complete'
    return dict(kind=CHAIN_PROFILE, sources=sources, completion=dict(status='complete' if complete else 'incomplete'),
        steps=[dict(key=CHAIN_READER, title=_CHAIN_TITLES[CHAIN_READER], requirement=steps[0]['text'],
                    state=first_state, rows=first_rows, gaps=gaps, reused=bool(reuse_for(binding, CHAIN_READER))),
               dict(key='step_2', title=_CHAIN_TITLES['step_2'], requirement=steps[1]['text'],
                    state=second_state, paragraphs=paragraphs)])


def _chain_entries(step):
    if step['key'] == CHAIN_READER:
        return [('；'.join(f'{label}：{value}' for label, value in row['cells']) + '。', row['source_refs'])
                if row['state'] == 'verified' else ('待人工核对。', []) for row in step.get('rows') or []]
    return [(item['text'], item['source_refs']) if item['state'] == 'verified'
            else ('待人工核对：' + item['reason'], []) for item in step.get('paragraphs') or []]


_EMPTY_STEP = dict(not_delivered='本次未交付。', unavailable='本步结果无法核对，未交付。',
                   incomplete='本步没有已核对的内容。', complete='本步没有可交付的内容。')


def chain_author_result(report):
    """Present the two steps with the existing author result sections."""
    from app.services.author_result_service import SCHEMA

    if not isinstance(report, dict) or report.get('kind') != CHAIN_PROFILE:
        return None
    shape = dict(kind='sections', sections=[dict(key=key, title=title, cited=True) for key, title in _CHAIN_TITLES.items()])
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
    if report.get('kind') == CHAIN_PROFILE:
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


def withhold_unverified_table_items(conn, run_id, projection, *, user_id):
    """Every reader of a workspace-bound table batch gets this projection: a group whose
    reviewer child no longer verifies (revoked, archived, changed) is withheld, not shown."""
    withheld = 0
    for item in projection.get('items') or []:
        if item.get('execution_status') != 'success' or _table_child_verified(conn, run_id, item, user_id=user_id):
            continue
        withheld += 1
        counts = projection.setdefault('counts', {})
        if item.get('status') in counts:
            counts[item['status']] -= 1
        counts['unavailable'] = counts.get('unavailable', 0) + 1
        for key in ('result', 'tool_calls', 'deliveries', 'child_run', 'cell_refs', 'rows', 'coverage_flags'):
            item.pop(key, None)
        item.update(status='unavailable', execution_status='unavailable', result_unavailable=True,
                    safe_reason=TABLE_UNAVAILABLE, retry_available=False)
    return withheld


def table_steps_unverified(conn, run_id, *, user_id):
    """Whether any succeeded group's reviewer child no longer verifies, read straight from the ledger."""
    for row in ledger.items(conn, run_id):
        if row['status'] != 'success':
            continue
        saved = loads_json(row.get('result_json'), {}) or {}
        if not _table_child_verified(conn, run_id, dict(item_key=row['item_key'], child_run=saved.get('child_run')),
                                     user_id=user_id):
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
    labels = dict(complete='已完成', incomplete='部分完成', unavailable='无法核对', not_delivered='本次未交付')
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
    """A second-step child is read like its place in the parent: only verified paragraphs."""
    if material.get('kind') != materials.CHAIN or claim.get('node_id') != materials.CHAIN_WRITER:
        return None
    from app.services.authoring_workspace_workflow import _second_step

    row = fetch_one(conn, 'SELECT output,output_object_json,status FROM general_runs WHERE run_id=%s', (run['run_id'],))
    raw = loads_json(row.get('output_object_json'), None) or row.get('output')
    verified = _first_step_verified(conn, parent['run_id'], binding, material, user_id=user_id)
    paragraphs = match_second_step(_second_step(raw)['paragraphs'], verified) if row['status'] == 'success' else []
    report = dict(kind=CHAIN_STEP_PROFILE, step=materials.CHAIN_WRITER, paragraphs=paragraphs,
                  completion=dict(status='complete' if paragraphs and all(
                      item['state'] == 'verified' for item in paragraphs) else 'incomplete'))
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
    if kind not in (CHAIN_PROFILE, CHAIN_STEP_PROFILE, TABLE_PROFILE):
        return
    trace = payload.get('workflow_trace')
    for key in _READER_DIAGNOSTICS:
        if kind in (CHAIN_PROFILE, TABLE_PROFILE) and key in ('workflow_trace', 'events'):
            continue
        payload.pop(key, None)
    if kind in (CHAIN_PROFILE, TABLE_PROFILE) and isinstance(trace, dict):
        payload['workflow_trace'] = {**{key: value for key, value in trace.items() if key != 'nodes'},
            'nodes': [{key: node[key] for key in _NODE_FACTS if key in node}
                      for node in trace.get('nodes') or [] if isinstance(node, dict)]}
    if isinstance(payload.get('analysis_result'), dict):
        for key in ('trace', 'workflow_trace', 'patient_record_report'):
            payload['analysis_result'].pop(key, None)
    cleaned = _without(payload, _RAW_AUDITS)
    payload.clear()
    payload.update(cleaned)
