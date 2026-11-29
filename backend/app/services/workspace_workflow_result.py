"""Read the saved fixed-workflow ledger through its current material grants."""
import json

from fastapi import HTTPException

from app.core.database import fetch_one, loads_json
from app.services import document_section_organize as sections, workspace_material_binding as bindings
from app.services import workspace_workflow_material as materials, workflow_v2_iteration_store as ledger
from app.services.common_result_exit_service import verify_submission
from app.services.skill_reference_scope_service import digest


def unit_id(kind, key):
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
    if reuse := saved.get('reuse'):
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
                               safe_reason='本段结果无法核对'))
            continue
        captured = _read_section(conn, row, parent_run_id=run['run_id'], binding=binding, item=item, user_id=user_id)
        status = 'failed' if row['status'] == 'success' and not captured else row['status']
        values.append(dict(**captured, item_index=row['item_index'], status=status, attempt=row['attempt'],
            safe_reason='本段结果无法核对' if status == 'failed' else None))
    report = sections.merge_results(objects, values, frozen_columns=marker['columns'], page_gaps=gaps)
    if 'original_object_count' in material:
        report['selection_coverage'] = dict(selected=len(objects), available=material['original_object_count'])
    return report


def read_result(conn, run, binding, material, *, user_id):
    row = fetch_one(conn, 'SELECT inputs_json,status FROM general_runs WHERE run_id=%s', (run['run_id'],))
    run = {**run, **row}
    if material['kind'] == materials.SECTIONS:
        report = _sections_report(conn, run, binding, material, user_id=user_id)
    elif loads_json(row['inputs_json'], {}).get('_batch_check'):
        from app.services.batch_check_service import summary
        report = summary(conn, run['run_id'], user_id=user_id)
    else:
        report = None
    return dict(output=json.dumps(report, ensure_ascii=False, default=str) if report else None,
                output_object=report, knowledge_grounding=None)


def from_preview(preview):
    report = preview.get('output_object') or {}
    if report.get('kind') == sections.PROFILE:
        return dict(kind=materials.SECTIONS, report=report,
            complete=(report.get('completion') or {}).get('status') == 'complete')
    if report.get('kind') == 'encounter_batch_summary_v1':
        items = report['items']
        complete = bool(items) and all(item['status'] in ('success', 'not_applicable')
            and (item.get('result_completion') or {}).get('state') == 'complete' for item in items)
        return dict(kind=materials.RECORDS, report=report, complete=complete)
    return None


def preview_units(preview):
    packet = preview.get('workspace_result') or {}
    report = packet.get('report') or {}
    if packet.get('kind') == materials.SECTIONS:
        return [(unit_id(materials.SECTIONS, item['item_key']),
                 f"第 {item['section_index']} 段 · 整理 · {item['row_count']} 行"
                 + (f" · {item['notice']}" if item.get('notice') else ''), [])
                for item in report.get('sections', [])]
    if packet.get('kind') == materials.RECORDS:
        return [(unit_id(materials.RECORDS, digest({'encounter_id': item['encounter_id'], 'version_id': item['version_id']})),
                 f"第 {item['item_index'] + 1} 份 · 检查 · "
                 + (item.get('safe_reason') or f"{item.get('issue_count') or 0} 个问题"), [])
                for item in report.get('items', []) if item.get('encounter_id')]
    return []
