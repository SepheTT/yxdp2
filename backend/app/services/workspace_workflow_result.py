"""Read the saved fixed-workflow ledger through its current material grants."""
import json

from fastapi import HTTPException

from app.core.database import fetch_one, loads_json
from app.services import document_section_organize as sections, workspace_material_binding as bindings
from app.services import workspace_workflow_material as materials, workflow_v2_iteration_store as ledger
from app.services.common_result_exit_service import verify_submission


def _read_section(conn, row, *, parent_run_id, item, user_id):
    saved = loads_json(row.get('result_json'), {}) or {}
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
        captured = _read_section(conn, row, parent_run_id=run['run_id'], item=item, user_id=user_id)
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
        return [(f"{item['item_key']}:organize:deliverable",
                 f"第 {item['section_index']} 段 · 整理 · {item['row_count']} 行"
                 + (f" · {item['notice']}" if item.get('notice') else ''), [])
                for item in report.get('sections', [])]
    if packet.get('kind') == materials.RECORDS:
        from app.services.skill_reference_scope_service import digest
        return [(f"{digest({'encounter_id': item['encounter_id'], 'version_id': item['version_id']})}:check_record:report",
                 f"第 {item['item_index'] + 1} 份 · 检查 · "
                 + (item.get('safe_reason') or f"{item.get('issue_count') or 0} 个问题"), [])
                for item in report.get('items', []) if item.get('encounter_id')]
    return []
