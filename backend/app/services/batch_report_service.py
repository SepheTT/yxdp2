"""Independent, replaceable batch report. A report failure never changes the run."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
import shlex
from tempfile import TemporaryDirectory
import time

import psycopg

from app.core.database import fetch_one, execute, loads_json, get_conn, utc_now_iso
from app.services.skill_result_view_service import ResultViewError, _frozen_child_versions, batch_rows, author_rows_xlsx
from app.services.run_artifact_service import ensure_run_read_access

log = logging.getLogger(__name__)
DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
STALE_REPORT = '批量结果有更新，请重新生成汇总报告'
PROMPTS = Path(__file__).resolve().parents[1] / 'llm' / 'prompts' / 'tasks'
TOOLS = [dict(type='function', function=dict(name='run_python', description='在无网络沙箱运行 Python，读取 /input，写文件到 /output。',
    parameters=dict(type='object', properties=dict(code=dict(type='string')), required=['code'], additionalProperties=False)))]


def report_requirement(schema):
    return _custom_requirement(schema) or (PROMPTS / 'batch_report_default.md').read_text()


def cells_hash(data):
    from io import BytesIO
    from openpyxl import load_workbook
    book = load_workbook(BytesIO(data), read_only=True)
    try:
        cells = [[list(r) for r in sheet.values] for sheet in book]
        return hashlib.sha256(json.dumps(cells, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    finally:
        book.close()


def report_identity(report, schema, *, kind=None):
    if kind == 'blueprint':
        return dict(started_at=str(report.get('started_at')), snapshot_hash=report.get('snapshot_hash'),
                    report_blueprint=True)
    return dict(started_at=str(report.get('started_at')), snapshot_hash=report.get('snapshot_hash'),
                requirement=_custom_requirement(schema) if kind == 'check_items' else report_requirement(schema))


def _blueprint_snapshot(conn, row, schema, profile, *, user_id, role, lock_children=False):
    from app.schemas.report_blueprint import from_version
    from app.services.report_blueprint_batch import read_snapshot, snapshot_digest

    blueprint = from_version({'output_schema': schema})
    snapshot = read_snapshot(conn, row, schema, profile, blueprint, user_id=user_id, role=role,
                             lock_children=lock_children)
    return blueprint, snapshot, snapshot_digest(blueprint, snapshot)


def _matching_blueprint(conn, row, schema, profile, report, *, user_id, role, lock_children=False):
    if (not report or report.get('status') != 'done' or not _report_terminal(row, 'blueprint')
            or _request_precedes_end(report, row, 'blueprint') or not report.get('docx_path') or not report.get('xlsx_path')
            or not all(report[key].startswith('exports/batch-blueprint-') for key in ('docx_path', 'xlsx_path'))):
        return False
    try:
        _, snapshot, digest = _blueprint_snapshot(conn, row, schema, profile, user_id=user_id, role=role,
                                                  lock_children=lock_children)
    except ResultViewError as exc:
        if exc.status == 403:
            raise
        return False
    return len(snapshot.members) == report['row_count'] and digest == report['snapshot_hash']


def blueprint_download_access(conn, run_id, path, *, user_id, role):
    row, schema, profile = _parent(conn, run_id, user_id=user_id, role=role)
    if _report_kind(schema, profile) != 'blueprint':
        return False
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
    report = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s FOR SHARE', (run_id,))
    return bool(report and path in (report['docx_path'], report['xlsx_path'])
                and _matching_blueprint(conn, row, schema, profile, report, user_id=user_id, role=role,
                                        lock_children=True))


def _matching_check_items_snapshot(conn, row, contract, profile, *, user_id, row_count, snapshot_hash, lock_children=False):
    from app.services.check_items_batch_report import read_summary

    try:
        summary = read_summary(conn, row, contract, profile, user_id=user_id, lock_children=lock_children)
    except ResultViewError:
        return None
    return summary if len(summary.objects) == row_count and summary.snapshot_hash == snapshot_hash else None


def _matching_check_items_report(conn, row, schema, profile, report, *, user_id, lock_children=False):
    if not report or report['status'] != 'done' or not _terminal(row) or _request_precedes_end(report, row, 'check_items'):
        return None
    return _matching_check_items_snapshot(conn, row, schema['result_contract'], profile, user_id=user_id,
        row_count=report['row_count'], snapshot_hash=report['snapshot_hash'], lock_children=lock_children)


def download_scope_reviews(conn, run_id, filename, path, *, user_id, role):
    """Overlay reviews only on a snapshot bound to the child revisions being read."""
    _, schema, profile = _parent(conn, run_id, user_id=user_id, role=role)
    if _report_kind(schema, profile) != 'check_items':
        return None
    # Use the same lock order as report finalization. Hold the child revisions
    # steady until the review projection has also been read.
    parent = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
    report = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s FOR SHARE', (run_id,))
    if not parent or not report or filename not in (report['docx_path'], report['xlsx_path']):
        return None
    if report.get('failure_code') == 'custom_sections_failed':
        report = dict(report, status='done')
    summary = _matching_check_items_report(conn, parent, schema, profile, report, user_id=user_id, lock_children=True)
    if summary is None:
        return None
    verified_children = {version[0] for version in summary.child_versions if len(version) == 5 and version[4]}
    if not verified_children:
        return None

    from app.services.result_item_review_service import batch_scope_export
    return batch_scope_export(conn, run_id, path, user_id=user_id, role=role, verified_children=verified_children)


def report_matches(conn, run_id, *, user_id, role, require_confirmation=True, lock=False):
    """Match current ledger, edited details, report settings and author review."""
    row, schema, profile = _parent(conn, run_id, user_id=user_id, role=role)
    kind = _report_kind(schema, profile)
    if not kind:
        return False
    if lock:
        row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
    report = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s' + (' FOR SHARE' if lock else ''), (run_id,))
    if kind == 'blueprint':
        if not _matching_blueprint(conn, row, schema, profile, report, user_id=user_id, role=role, lock_children=lock):
            return False
    elif kind == 'check_items':
        if not _matching_check_items_report(conn, row, schema, profile, report, user_id=user_id, lock_children=lock):
            return False
    else:
        if not report or report.get('status') != 'done' or not _terminal(row) or _request_precedes_end(report, row, kind):
            return False
        if lock:
            from app.core.database import fetch_all
            # Result edits take each child run's UPDATE lock; continuation changes
            # the parent. Keep those snapshots stable until publication commits.
            fetch_all(conn, 'SELECT run_id FROM general_runs WHERE parent_run_id=%s ORDER BY run_id FOR SHARE', (run_id,))
        rows, shape = batch_rows(conn, run_id, user_id=user_id, role=role, reader=False)
        count = fetch_one(conn, 'SELECT count(*) AS n FROM workflow_v2_iteration_items WHERE parent_run_id=%s', (run_id,))
        if not rows or len(rows) != report.get('row_count') or len(rows) != (count or {}).get('n'):
            return False
        data = author_rows_xlsx(schema.get('author_shape') or shape, rows, reader=False)
        if cells_hash(data) != report.get('snapshot_hash'):
            return False
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {}) or {}
    return not require_confirmation or snapshot.get('batch_report_confirmation') == report_identity(report, schema, kind=kind)


def confirm_report(conn, run_id, *, user_id, role):
    row, schema, profile = _parent(conn, run_id, user_id=user_id, role=role, generate=True)
    if row['user_id'] != user_id:
        raise ResultViewError('access_denied', 403)
    kind = _report_kind(schema, profile)
    # The deterministic path takes its final parent lock up front. Upgrading a
    # shared lock while a worker holds another share lock can deadlock the pair.
    if kind not in ('check_items', 'blueprint') and not report_matches(
        conn, run_id, user_id=user_id, role=role, require_confirmation=False, lock=True,
    ):
        raise ResultViewError('batch_report_review_stale', 409)
    # Serialize confirmation against regeneration and continuation.
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
    report = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s FOR UPDATE', (run_id,))
    if kind == 'blueprint':
        current = _matching_blueprint(conn, row, schema, profile, report, user_id=user_id, role=role, lock_children=True)
    elif kind == 'check_items':
        current = _matching_check_items_report(conn, row, schema, profile, report, user_id=user_id, lock_children=True)
    else:
        current = report_matches(conn, run_id, user_id=user_id, role=role, require_confirmation=False)
    if not current:
        raise ResultViewError('batch_report_review_stale', 409)
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {}) or {}
    snapshot['batch_report_confirmation'] = report_identity(report, schema, kind=kind)
    execute(conn, 'UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
            (json.dumps(snapshot, ensure_ascii=False), run_id))
    conn.commit()
    return get_report(conn, run_id, user_id=user_id, role=role)


def append_host_accounting(document, rows, *, report_limit_hits=None):
    """Preserve counts and limitations even if the report model omits them."""
    from collections import Counter
    from io import BytesIO
    from docx import Document
    from app.services.check_result_completion import writing_table_gap_notice
    from app.services.skill_result_view_service import row_bucket, attention_explanation
    doc = Document(BytesIO(document))
    counts = Counter(row_bucket(r) for r in rows)
    writing = bool(rows) and all(row.get('result_kind') == 'writing' for row in rows)
    if writing:
        partial = sum(((r.get('result_completion') or {}).get('record_writing') or {}).get('partial_delivery') is True
            for r in rows)
        unfinished = counts['not_finished'] - partial
        doc.add_heading('写作完成情况', level=1)
        doc.add_paragraph(f"共 {len(rows)} 份，{counts['clear']} 份完成，{partial} 份部分完成"
            + (f"，{unfinished} 份未完成" if unfinished else '')
            + (f"，{counts['running']} 份运行中" if counts['running'] else '') + '。')
    else:
        doc.add_heading('处理记录与检查限制', level=1)
        doc.add_paragraph(f"对象共 {len(rows)} 个；发现问题 {counts['problem']} 个；需人工 {counts['manual']} 个；"
                          + (f"运行中 {counts['running']} 个；" if counts['running'] else '') +
                          f"未完成 {counts['not_finished']} 个；未发现问题 {counts['clear']} 个。以逐对象明细和原文为准。")
    for row in rows:
        explanation = attention_explanation(row.get('view') or {})
        reasons = '；'.join(row.get('reasons') or [])
        reading = ((row.get('result_completion') or {}).get('record_writing') or {}).get('reading') or {}
        notice = writing_table_gap_notice(reading) if writing else None
        if writing or explanation or reasons:
            details = [row.get('display')] if writing else []
            details.append(notice or explanation or reasons)
            doc.add_paragraph(f"{row['label']}：" + '。'.join(filter(None, details)))
    if report_limit_hits:
        from app.services.runtime_limit_visibility import safe_build_visibility
        visibility = safe_build_visibility(trace=dict(limit_hits=report_limit_hits))
        if visibility.get('message'):
            doc.add_paragraph('汇总整理限制：' + visibility['message'])
    out = BytesIO(); doc.save(out)
    return out.getvalue()


def _parent(conn, run_id, *, user_id, role, generate=False):
    try:
        ensure_run_read_access(conn, run_id=run_id, user_id=user_id, role=role)
    except ValueError as exc:
        raise ResultViewError('result_not_found' if str(exc) == 'ARTIFACT_RUN_NOT_FOUND' else 'access_denied',
                              404 if str(exc) == 'ARTIFACT_RUN_NOT_FOUND' else 403) from exc
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    if generate and (role == 'viewer' or (role != 'admin' and row['user_id'] != user_id)):
        raise ResultViewError('access_denied', 403)
    marker = loads_json(row.get('inputs_json'), {}) or {}
    profile = 'user_table_review/v1' if marker.get('_table_review') else 'encounter_batch_v1' if marker.get('_batch_check') else None
    if not profile:
        raise ResultViewError('batch_report_not_batch', 409)
    return row, _report_schema(conn, row, profile), profile


def _report_schema(conn, row, profile):
    child_id = _frozen_child_versions(conn, row['run_id']).get(profile)
    version = fetch_one(conn, 'SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s', (child_id,)) if child_id else None
    schema = loads_json((version or {}).get('output_schema_json'), {}) or {}
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {}) or {}
    parent_schema = loads_json(snapshot.get('output_schema'), {}) or {}
    if parent_schema.get('report_blueprint') is not None:
        schema = {**schema, 'report_blueprint': parent_schema['report_blueprint'],
                  '_blueprint_template_version': row['skill_version_id']}
    if snapshot.get('batch_report') is not None:
        schema = {**schema, 'batch_report': snapshot['batch_report'],
                  '_child_has_custom_batch_report': bool(_custom_requirement(schema))}
    return schema


def _custom_requirement(schema):
    return str((schema.get('batch_report') or {}).get('requirement') or '').strip()


def _workspace_record_trial(row):
    from app.services.workspace_material_binding import KEY

    return row.get('run_purpose') == 'studio_eval' and KEY in (loads_json(row.get('options_json'), {}) or {})


def _report_kind(schema, profile):
    # PR3 cutover: widen this guard to the supported batch profiles when the
    # remaining consumers and legacy skills have been migrated.
    if profile in ('encounter_batch_v1', 'user_table_review/v1') and schema.get('report_blueprint') is not None:
        return 'blueprint'
    if schema.get('decision_rules'):
        return 'decision'
    contract = schema.get('result_contract') or {}
    if (profile == 'user_table_review/v1' and schema.get('table_input_policy')
            and contract.get('schema_version') == 'check_items/v1' and contract.get('kind') == 'table_review_report'):
        return 'check_items'
    if schema.get('author_shape'):
        return 'author'
    expected = {'encounter_batch_v1': 'patient_record_report', 'user_table_review/v1': 'table_review_report'}
    if (profile in expected and isinstance(contract, dict) and contract.get('schema_version') == 'check_items/v1'
            and contract.get('kind') == expected[profile]
            and not (_custom_requirement(schema) or schema.get('_child_has_custom_batch_report'))):
        return 'check_items'
    return None


def supports_formal_report(conn, row, profile):
    return _report_kind(_report_schema(conn, row, profile), profile) is not None


def require_blueprint_export_access(conn, run_id, *, user_id, role, parent=None):
    """Apply live batch/material access to compatibility exports of a blueprint batch."""
    if conn is None:
        return
    from app.services.report_blueprint_batch import check_access

    row = parent if parent is not None else fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    marker = loads_json((row or {}).get('inputs_json'), {}) or {}
    profile = ('user_table_review/v1' if marker.get('_table_review') else
               'encounter_batch_v1' if marker.get('_batch_check') else None)
    if profile and _report_kind(_report_schema(conn, row, profile), profile) == 'blueprint':
        check_access(conn, row, profile, user_id=user_id, role=role)


def _terminal(row):
    marker = (loads_json(row.get('inputs_json'), {}) or {}).get('_batch_check')
    if marker:
        from app.services.batch_check_service import preparation_ready
        if not preparation_ready(marker):
            return False
    # Some partially successful wrappers persist status=failed, with their useful results intact.
    output = loads_json(row.get('output_object_json'), {}) or {}
    return row['status'] in ('success', 'failed', 'cancelled') and (
        row['status'] in ('success', 'cancelled') or output.get('batch_status') in ('completed_with_failures', 'partially_completed'))


def _terminal_stamp(row):
    # Cancelling a queued batch can close it before it ever sets ended_at.
    return row.get('ended_at') or row.get('started_at') or row.get('created_at')


def _report_terminal(row, kind):
    if kind == 'blueprint':
        from app.services.batch_check_service import preparation_ready

        marker = (loads_json(row.get('inputs_json'), {}) or {}).get('_batch_check')
        return (not marker or preparation_ready(marker)) and row['status'] in (
            'success', 'failed', 'partial_failed', 'blocked', 'cancelled')
    return _terminal(row)


def _request_precedes_end(report, row, kind):
    from app.services.patient_record_publish_service import _timestamp

    end = _timestamp(_terminal_stamp(row) if kind in ('check_items', 'blueprint') else row.get('ended_at'))
    request = _timestamp(report.get('started_at'))
    return bool(end and (not request or request < end))


def _view(row, report, schema, *, user_id, role, kind=None):
    terminal = _report_terminal(row, kind)
    status = report['status'] if report else 'pending' if terminal else 'waiting'
    has_document = status == 'done' or (kind == 'check_items' and (report or {}).get('failure_code') == 'custom_sections_failed')
    return dict(parent_run_id=row['run_id'], status=status,
        **({'report_kind': kind} if kind else {}),
        reason=(report or {}).get('reason'), failure_code=(report or {}).get('failure_code'),
        row_count=(report or {}).get('row_count'), snapshot_hash=(report or {}).get('snapshot_hash'),
        docx_path=(report or {}).get('docx_path') if has_document else None,
        xlsx_path=(report or {}).get('xlsx_path') if has_document else None,
        model_name=(report or {}).get('model_name'), duration_ms=(report or {}).get('duration_ms'),
        confirmed=bool(status == 'done' and (loads_json(row.get('skill_version_snapshot_json'), {}) or {}).get('batch_report_confirmation') == report_identity(report, schema, kind=kind)),
        can_confirm=status == 'done' and role in ('member', 'admin') and row['user_id'] == user_id,
        can_generate=terminal and role != 'viewer' and (row['user_id'] == user_id or role == 'admin' and kind != 'blueprint'))


def get_report(conn, run_id, *, user_id, role, include_details=False):
    row, schema, profile = _parent(conn, run_id, user_id=user_id, role=role)
    kind = _report_kind(schema, profile)
    if kind == 'blueprint':
        from app.services.report_blueprint_batch import check_access

        check_access(conn, row, profile, user_id=user_id, role=role)
    workspace_trial = profile == 'encounter_batch_v1' and _workspace_record_trial(row)
    if workspace_trial:
        report = fetch_one(conn, "SELECT * FROM batch_reports WHERE parent_run_id=%s AND status='done'", (run_id,))
        if not report:
            return dict(_view(row, None, schema, user_id=user_id, role=role), status='not_supported', can_generate=False,
                        reason='试跑汇总可在工作区结果中查看。')
    if not kind:
        return dict(_view(row, None, schema, user_id=user_id, role=role), status='not_supported', can_generate=False,
                    reason=None)
    if not workspace_trial:
        # GET is the only recovery owner; no retry cron, no second paid attempt without a click.
        execute(conn, """UPDATE batch_reports SET status='failed',failure_code='interrupted',reason='生成中断',ended_at=%s
            WHERE parent_run_id=%s AND status IN ('pending','running') AND started_at::timestamptz < NOW() - INTERVAL '30 minutes'""",
            (utc_now_iso(), run_id))
        conn.commit()
        report = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s', (run_id,))
    if kind == 'blueprint' and report and report['status'] == 'done':
        if not _matching_blueprint(conn, row, schema, profile, report, user_id=user_id, role=role):
            report = dict(status='failed', reason=STALE_REPORT, failure_code='batch_report_stale')
    if kind == 'check_items' and report:
        if report['status'] == 'done' or report.get('failure_code') == 'custom_sections_failed':
            if not _matching_check_items_report(conn, row, schema, profile, dict(report, status='done'), user_id=user_id):
                report = dict(status='failed', reason=STALE_REPORT, failure_code='batch_report_stale')
        elif not _terminal(row) or report['status'] == 'not_supported' or _request_precedes_end(report, row, kind):
            report = None
    # A deployment missed the terminal hook. Do not enqueue from GET; let the user regenerate.
    if not report and _report_terminal(row, kind):
        report = dict(status='failed', reason='尚未生成汇总报告', failure_code='not_requested')
    view = _view(row, report, schema, user_id=user_id, role=role, kind=kind)
    if workspace_trial:
        view['can_generate'] = False
    if kind not in ('check_items', 'blueprint') and view.get('confirmed'):
        view['confirmed'] = report_matches(conn, run_id, user_id=user_id, role=role)
    payload = {}
    if report and report.get('started_at'):
        event = fetch_one(conn, """SELECT payload_json FROM general_run_events WHERE run_id=%s
            AND event_type='batch_report_limits' AND payload_json::jsonb->>'report_started_at'=%s
            AND (payload_json::jsonb->>'snapshot_hash') IS NOT DISTINCT FROM %s ORDER BY seq DESC LIMIT 1""",
            (run_id, str(report['started_at']), report.get('snapshot_hash')))
        if event:
            payload = loads_json(event['payload_json'], {})
            if kind == 'check_items':
                view['word_truncated'] = payload.get('word_truncated') is True
            elif kind == 'blueprint':
                view['word_truncated'] = payload.get('word_truncated') is True
                view['delivery_scope'] = payload.get('delivery_scope')
            else:
                view['runtime_limits'] = payload.get('runtime_limits')
                if kind != 'author':
                    view['delivery_scope'] = payload.get('delivery_scope')
    if kind == 'author':
        from app.services.skill_result_view_service import result_reader_view

        if view['status'] == 'done':
            rows, _ = batch_rows(conn, run_id, user_id=user_id, role=role)
            rows = [row for row in rows if row.get('label') != '病历不可查看']
            facts, details = _author_delivery(rows, payload.get('runtime_limits'))
            saved_facts = payload.get('delivery_facts') or {}
            if saved_facts.get('summary') in ('complete', 'incomplete', 'unknown'):
                facts['summary'] = saved_facts['summary']
            view['delivery_facts'] = facts
            if include_details:
                view['delivery_details'] = details
        if role != 'admin':
            view.pop('model_name', None)
        view = result_reader_view(view, role=role)
    return view


async def enqueue_report(run_id, request_started_at=None):
    from arq import create_pool
    from app.services.sandbox_arq_utils import get_arq_redis_settings
    pool = await create_pool(get_arq_redis_settings())
    try:
        job_id = 'batch-report:' + run_id
        if request_started_at is None:
            await pool.enqueue_job('run_batch_report_job', run_id, _job_id=job_id)
        else:
            await pool.enqueue_job('run_batch_report_job', run_id, request_started_at,
                                   _job_id=f'{job_id}:{request_started_at}')
    finally:
        await pool.aclose()


def request_report(conn, run_id, *, user_id, role, trigger='manual'):
    row, schema, profile = _parent(conn, run_id, user_id=user_id, role=role, generate=True)
    if profile == 'encounter_batch_v1' and _workspace_record_trial(row):
        return get_report(conn, run_id, user_id=user_id, role=role)
    kind = _report_kind(schema, profile)
    if kind == 'blueprint':
        from app.services.report_blueprint_batch import check_access

        if row['user_id'] != user_id:
            raise ResultViewError('access_denied', 403)
        check_access(conn, row, profile, user_id=user_id, role=role)
    if not kind:
        return dict(_view(row, None, schema, user_id=user_id, role=role), status='not_supported', can_generate=False,
                    reason=None)
    deterministic = kind in ('check_items', 'blueprint')
    if deterministic:
        row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
    if not _report_terminal(row, kind):
        raise ResultViewError('batch_report_batch_running', 409)
    now = utc_now_iso()
    # One SQL arbitration point, no history table or generation IDs. The auto guard also
    # makes a repeated terminal notification a no-op; a continued batch has a later end time.
    end = _terminal_stamp(row)
    claimed = fetch_one(conn, """INSERT INTO batch_reports(parent_run_id,status,trigger,started_at,requested_by)
        VALUES (%s,'pending',%s,%s,%s) ON CONFLICT(parent_run_id) DO UPDATE
        SET status='pending',trigger=EXCLUDED.trigger,started_at=EXCLUDED.started_at,requested_by=EXCLUDED.requested_by,
            ended_at=NULL,failure_code=NULL,reason=NULL,row_count=NULL,snapshot_hash=NULL,
            docx_path=NULL,xlsx_path=NULL,model_name=NULL,duration_ms=NULL
        WHERE (batch_reports.status NOT IN ('pending','running')
          AND (EXCLUDED.trigger='manual' OR batch_reports.started_at::timestamptz < %s::timestamptz))
          OR (%s AND batch_reports.started_at::timestamptz < %s::timestamptz)
        RETURNING parent_run_id""", (run_id, trigger, now, user_id, end, deterministic, end))
    conn.commit()
    if claimed:
        try:
            from app.services.kb_service import _run_async_blocking
            args = (run_id, now) if deterministic else (run_id,)
            _run_async_blocking(lambda: enqueue_report(*args), timeout_seconds=10)
        except Exception:
            log.exception('batch report enqueue failed: %s', run_id)
            sql = """UPDATE batch_reports SET status='failed',failure_code='enqueue_failed',reason='报告任务投递失败，请重新生成',ended_at=%s
                WHERE parent_run_id=%s AND status='pending'"""
            params = (utc_now_iso(), run_id)
            if deterministic:
                sql += ' AND started_at=%s'
                params += (now,)
            execute(conn, sql, params)
            conn.commit()
    return get_report(conn, run_id, user_id=user_id, role=role)


def ensure_batch_report(run_id):
    """Called only after a committed terminal transition; isolate every report failure."""
    try:
        with get_conn() as conn:
            row = fetch_one(conn, 'SELECT user_id,inputs_json,options_json,run_purpose FROM general_runs WHERE run_id=%s', (run_id,))
            marker = loads_json((row or {}).get('inputs_json'), {}) or {}
            if not (marker.get('_table_review') or marker.get('_batch_check')):
                return
            if marker.get('_batch_check'):
                from app.services.batch_check_service import preparation_ready
                # The workspace renders its summary directly from the item rows.
                if _workspace_record_trial(row) or not preparation_ready(marker['_batch_check']):
                    return
            from app.services.patient_record_run_context import load_user
            actor = load_user(conn, row['user_id'])
            request_report(conn, run_id, user_id=actor.user_id, role=actor.role, trigger='auto')
    except Exception:
        log.exception('batch report trigger skipped/failed: %s', run_id)


def _report_model_context(run_id):
    return dict(source_kind='general_run', source_id=run_id, run_id=run_id, general_run_id=run_id, purpose='batch_report')


def generate_document(run_id, data, requirement, *, limit_hits=None):
    """Only run_python is exposed. All process/container operations belong to the shared adapter."""
    from app.core.config import get_settings
    from app.services.sandbox_backend_adapter import create_sandbox_session
    from app.services.general_task_service import _call_llm_with_tools
    settings = get_settings()
    settings.storage_root.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 900
    limit_hits = [] if limit_hits is None else limit_hits
    messages = [dict(role='system', content=(PROMPTS / 'batch_report_system.md').read_text()), dict(role='user',
        content=f'{requirement}\n\n本次报告生成时间（UTC）：{utc_now_iso()}。'
                '报告日期如需显示，必须使用这个真实时间并标明时区，不得使用示例日期或猜测日期。')]
    model_name, reminded, ran, repeats, temperature = None, False, {}, 0, None
    with TemporaryDirectory(prefix='batch-report-', dir=settings.storage_root) as tmp:
        root = Path(tmp); input_dir = root / 'input'; input_dir.mkdir(); output_dir = root / 'output'
        (input_dir / '明细总表.xlsx').write_bytes(data)
        # Not labeled with the batch run: the janitor removes sandboxes of finished runs after 60 s,
        # and the batch has always finished before its report starts.
        with create_sandbox_session(image='skill-runtime:latest', input_dir=str(input_dir), network_disabled=True,
                                    timeout=180, sandbox_session_id=f'batch-report:{run_id}') as session:
            # A created sandbox can still have an incorrect input mount. The model
            # cannot repair that host-side prerequisite by changing its Python code.
            rc, _, _ = session.execute_command('python3 -c ' + shlex.quote(
                "open('/input/明细总表.xlsx', 'rb').close()"), timeout=10)
            if rc != 0:
                raise ValueError('report_input_unavailable')
            for _ in range(30):
                if time.monotonic() >= deadline:
                    _report_hit(limit_hits, run_id, 'time_cap', 'seconds', 900, 'seconds')
                    raise TimeoutError('report_deadline')
                response = _call_llm_with_tools(messages, TOOLS, task_name='generate_report', max_tokens=8192, temperature=temperature,
                    deadline=deadline, source_context=_report_model_context(run_id))
                model_name = response.get('model_name') or model_name
                if response.get('finish_reason') == 'length':
                    _report_hit(limit_hits, run_id, 'output_cap', 'max_tokens', 8192, 'tokens')
                    raise ValueError('report_output_truncated')
                calls = response.get('tool_calls') or []
                codes = [_code(c) for c in calls]
                seen = [ran[c] for c in codes if c in ran]
                if seen:
                    # At low temperature qwen can resubmit identical code until rounds run out, ignoring notes in
                    # tool results. Drop the repeat, remind as the user, and sample more freely from then on.
                    repeats += 1
                    if repeats >= 3:
                        _report_hit(limit_hits, run_id, 'retry_cap', 'repeated_code', 3, 'attempts')
                        raise TimeoutError('report_repeating: 模型反复提交相同代码')
                    messages.append(dict(role='user', content=f'你准备运行的代码和之前第 {seen[0]} 段完全相同，结果已经在上面，'
                                         '重复运行不会有新信息。请换一步：数据已看清就直接生成 /output/report.docx；'
                                         '还缺什么，就写不同的代码去查。'))
                    temperature = 0.7
                    continue
                for code in codes:
                    if code is not None:
                        ran[code] = len(ran) + 1
                messages.append(dict(role='assistant', content=response.get('content') or '', **({'tool_calls': calls} if calls else {})))
                if not calls:
                    artifacts = session.collect_output_artifacts(str(output_dir))
                    if not any(a.get('path') == 'report.docx' for a in artifacts):
                        # The model sometimes ends after saving under another name; one reminder, then fail.
                        if reminded:
                            raise ValueError('report_docx_missing: ' + str(response.get('content') or '')[:500])
                        reminded = True
                        names = '、'.join(str(a.get('path')) for a in artifacts) or '没有文件'
                        messages.append(dict(role='user', content=f'没有找到 /output/report.docx（/output 里现有：{names}）。'
                                             '请把报告保存为 /output/report.docx，重新打开自查后再结束。'))
                        continue
                    path = output_dir / 'report.docx'
                    if path.is_symlink() or not path.is_file():
                        raise ValueError('report_docx_invalid')
                    from docx import Document
                    Document(path)  # Fail closed on a malformed document, before artifact registration.
                    return path.read_bytes(), model_name
                for call in calls:
                    if time.monotonic() >= deadline:
                        _report_hit(limit_hits, run_id, 'time_cap', 'seconds', 900, 'seconds')
                        raise TimeoutError('report_deadline')
                    try:
                        function = call.get('function') or {}
                        args = json.loads(function.get('arguments') or '{}')
                        if function.get('name') != 'run_python' or not isinstance(args.get('code'), str) or len(args['code']) > 100000:
                            raise ValueError('report_tool_invalid')
                        # Long label dictionaries exceed one argv string (128 KB); run from a file.
                        script = f"/work/step_{len(messages)}.py"
                        written, error = session.write_text_file(script, args['code'])
                        if not written:
                            raise ValueError(error or 'report_code_write_failed')
                        command = 'python3 ' + shlex.quote(script)
                        rc, stdout, stderr = session.execute_command(command, timeout=max(1, min(180, int(deadline - time.monotonic()))))
                        from app.services.sandbox_backend_adapter import command_output_payload
                        delivery = command_output_payload(session, stdout, stderr, step=len(messages))
                        for entry in delivery.pop('limit_hits'):
                            entry.update(phase='organize', owner=dict(run_id=run_id, tool_step=len(messages)))
                            limit_hits.append(entry)
                        output = json.dumps(dict(exit_code=rc, **delivery), ensure_ascii=False)
                    except (ValueError, TypeError) as exc:
                        output = json.dumps(dict(error=str(exc)[:200]))
                    messages.append(dict(role='tool', tool_call_id=call['id'], content=output))
    # Reaching this point means the model used all allowed calls without finishing.
    _report_hit(limit_hits, run_id, 'max_rounds', 'rounds', 30, 'calls')
    raise TimeoutError('report_round_limit')


def _report_hit(entries, run_id, code, key, maximum, unit):
    from app.services.runtime_limit_visibility import safe_hit as hit
    entries.append(hit(code, limit_key='batch_report.'+key, phase='organize',
        effective_value=None if code == 'output_cap' else maximum,
        unit=unit, source='unknown' if code == 'output_cap' else 'platform_default',
        constraints=[dict(key=key,value=maximum,source='platform_default')],
        owner=dict(run_id=run_id), effect='incomplete',
        unfinished=[dict(kind='unorganized', known=False, unknown_reason='batch_report_not_completed')]))


def _report_limit_event(conn, run_id, claimed, digest, entries, *, visibility=None, delivery_scope=None,
                        word_truncated=None, delivery_facts=None):
    if not entries and delivery_scope is None:
        return
    from app.services.runtime_limit_visibility import safe_build_visibility as build_visibility
    from app.services.general_run_event_service import append_general_run_event
    visibility = visibility if visibility is not None else build_visibility(trace=dict(limit_hits=entries), run_id=run_id)
    payload = dict(report_started_at=str(claimed['started_at']), snapshot_hash=digest,
                   runtime_limits=visibility, delivery_scope=delivery_scope)
    if word_truncated is not None:
        payload['word_truncated'] = word_truncated
    if delivery_facts is not None:
        payload['delivery_facts'] = delivery_facts
    append_general_run_event(conn, run_id, event_type='batch_report_limits', status='done',
                             label='汇总报告整理范围', payload=payload)


def _delivery_scope(rows, visibility):
    from app.services.runtime_limit_visibility import safe_explanation
    check = []
    verification = []
    for row in rows:
        view = row.get('view') or {}
        completion = row.get('result_completion') or view.get('result_completion')
        check.append(str(row['label']) + '：' + (safe_explanation(completion) if completion else '检查覆盖范围未记录'))
        unverified = sum(bool(f.get('unverified')) for f in [*(view.get('fields') or []), *(view.get('sections') or [])])
        source_count = len(view.get('refs') or {})
        evidence = (f'保留出处 {source_count} 条；整理字段未核对 {unverified} 项，临床判断仍需审核'
                    if source_count else '本次结果未附可核对出处' if view else '引用核验状态未记录')
        verification.append(str(row['label']) + '：' + evidence)
    return dict(check='；'.join(check) or '无对象结果',
        summary=visibility.get('message') or ('汇总完整性暂时无法确认，请人工核对' if visibility.get('runtime_limits_error') else '汇总文件已生成；未记录额外交付限制'),
        verification='；'.join(v for v in verification) or '引用核验状态未记录')


def _author_delivery(rows, visibility):
    from app.services.skill_result_view_service import ATTENTION_WORDS, completion_explanation

    checks, details, needs_review = [], [], False
    citation_warnings = {ATTENTION_WORDS[code] for code in (
        'patient_record_note_fact_unverified', 'patient_record_basis_unverified', 'tool_runtime_evidence_contract_failed')}
    for row in rows:
        view = row.get('view') or {}
        completion = row.get('result_completion') or view.get('result_completion') or {}
        state = completion.get('state')
        check = 'incomplete' if state == 'incomplete' else (
            'complete' if state == 'complete' and completion.get('coverage_known') else 'unknown')
        checks.append(check)
        unverified = [f.get('label') or f.get('title') for f in (*view.get('fields', []), *view.get('sections', []))
                      if f.get('unverified')]
        warnings = [warning for warning in view.get('warning_messages', []) if warning in citation_warnings]
        reason = ('；'.join([*(f'“{label}”的引用需核对。' for label in unverified if label), *warnings])
                  or ('有引用需核对。' if unverified else '没有记录引用核对情况。'))
        details.append(dict(label=row['label'], item_index=row.get('item_index'), child_run_id=row.get('child_run_id'),
            check=completion_explanation(completion) or '没有记录检查覆盖情况。', verification=reason))
        needs_review = needs_review or bool(unverified or warnings)
    facts = dict(check='incomplete' if 'incomplete' in checks else 'complete' if checks and all(
        state == 'complete' for state in checks) else 'unknown',
        summary='unknown' if not visibility or visibility.get('runtime_limits_error') else (
            'incomplete' if visibility.get('organization_completion') == 'incomplete' else 'complete'),
        verification='needs_review' if needs_review else 'unknown')
    return facts, details


def _append_delivery_scope(document, data, scope):
    from io import BytesIO
    from docx import Document
    from openpyxl import load_workbook
    labels = dict(check='检查完成情况', summary='汇总完整性', verification='引用核验限制')
    doc = Document(BytesIO(document))
    doc.add_heading('交付完整性', level=1)
    for key, label in labels.items():
        doc.add_paragraph(label + '：' + scope[key])
    out = BytesIO(); doc.save(out)
    book = load_workbook(BytesIO(data))
    sheet = book.create_sheet('交付完整性')
    from app.services.batch_export_presentation import append_row, finish_workbook
    for key, label in labels.items():
        append_row(sheet, [label, scope[key]])
    return out.getvalue(), finish_workbook(book)


def _finish_check_items_report(run_id, claimed, terminal_stamp, owner, contract, profile, summary, started,
                               *, requirement=''):
    from app.core.config import get_settings
    from app.services.batch_export_presentation import register_export
    from app.services.check_items_batch_report import document, workbook

    sections, model_name, reason = (), None, None
    if requirement:
        try:
            sections, model_name = _check_items_sections(run_id, requirement, summary)
        except Exception as exc:
            log.warning('custom report sections failed: %s (%s)', run_id, type(exc).__name__)
            reason = '定制栏目生成失败。可下载标准汇总，重新生成后才能核对定制报告。'
    report_doc = document(summary, sections=sections, notice=reason) if sections or reason else document(summary)
    data = workbook(summary)
    digest = summary.snapshot_hash
    with get_conn() as conn:
        # The existing registration call commits each content-addressed file.
        docx = register_export(conn, run_id, report_doc, user_id=owner.user_id, role=owner.role,
                               filename='汇总报告.docx', mime_type=DOCX_MIME, snapshot_hash=digest)
        xlsx = register_export(conn, run_id, data, user_id=owner.user_id, role=owner.role, snapshot_hash=digest)
    artifact_root = get_settings().storage_root / 'artifacts' / run_id
    with get_conn() as conn:
        parent = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
        live = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s FOR UPDATE', (run_id,))
        if (not parent or not _terminal(parent) or _terminal_stamp(parent) != terminal_stamp
                or not live or live['status'] != 'running' or live['started_at'] != claimed['started_at']):
            return
        if not _matching_check_items_snapshot(conn, parent, contract, profile, user_id=owner.user_id,
                row_count=len(summary.objects), snapshot_hash=digest, lock_children=True):
            execute(conn, """UPDATE batch_reports SET status='failed',failure_code='batch_report_stale',
                reason=%s,ended_at=%s WHERE parent_run_id=%s""", (STALE_REPORT, utc_now_iso(), run_id))
            conn.commit()
            return
        execute(conn, """UPDATE batch_reports SET status=%s,failure_code=%s,reason=%s,docx_path=%s,xlsx_path=%s,model_name=%s,
            row_count=%s,snapshot_hash=%s,duration_ms=%s,ended_at=%s WHERE parent_run_id=%s""",
            ('failed' if reason else 'done', 'custom_sections_failed' if reason else None, reason,
             docx.relative_to(artifact_root).as_posix(), xlsx.relative_to(artifact_root).as_posix(), model_name,
             len(summary.objects), digest, int((time.monotonic()-started)*1000), utc_now_iso(), run_id))
        _report_limit_event(conn, run_id, claimed, digest, [], visibility={},
                            delivery_scope=summary.delivery_scope(), word_truncated=summary.word_truncated)
        conn.commit()


def _check_items_sections(run_id, requirement, summary):
    """Only author headings and host-indexed ledger rows enter the custom Word."""
    from app.services.general_task_service import _call_llm_with_tools

    names = dict(enumerate((row[0] for row in summary.aspects), 1))
    response = _call_llm_with_tools([
        dict(role='system', content='请只返回 JSON 对象，sections 数组每项为 title（作者要求中的逐字栏目名）和 aspects（要放在该栏的检查项整数编号）。不写结论、解释、数字或表格，统计由系统生成。'),
        dict(role='user', content=json.dumps(dict(requirement=requirement, aspects=names), ensure_ascii=False))],
        [], task_name='generate_report', max_tokens=2048, deadline=time.monotonic() + 180,
        source_context=_report_model_context(run_id))
    try:
        data = json.loads(response.get('content') or '') if response.get('finish_reason') != 'length' else {}
        sections = data['sections']
        if not isinstance(sections, list) or not 1 <= len(sections) <= 20:
            raise ValueError('sections')
        safe = []
        for section in sections:
            title, ids = section['title'], section['aspects']
            if (set(section) != {'title', 'aspects'} or not isinstance(title, str)
                    or not title.strip() or title not in requirement or len(title) > 80 or '\n' in title
                    or not isinstance(ids, list) or len(ids) > len(names)
                    or any(type(index) is not int or index not in names for index in ids)):
                raise ValueError('section')
            safe.append((title, tuple(dict.fromkeys(ids))))
        return safe, response.get('model_name')
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError('batch_report_custom_sections_invalid') from exc


def _finish_blueprint_report(parent, claimed, terminal_stamp, owner, schema, profile, blueprint, snapshot, digest, started):
    from app.core.config import get_settings
    from app.services import report_blueprint_analysis as analysis, report_blueprint_batch as batch
    from app.services.batch_export_presentation import register_export

    run_id = parent['run_id']
    full = batch.render(blueprint, snapshot)
    prose, model = analysis.generate(run_id, blueprint, snapshot, full) if claimed['trigger'] == 'manual' else (None, None)
    view = batch.render(blueprint, snapshot, analysis=prose, limit=batch.ledger.WORD_LIMIT)
    with get_conn() as conn:
        document = batch.word(conn, parent, profile, blueprint, view,
                              template_version=schema.get('_blueprint_template_version'))
    data = batch.workbook(snapshot, full)
    root = get_settings().storage_root / 'artifacts' / run_id
    with get_conn() as conn:
        current = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
        live = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s FOR UPDATE', (run_id,))
        if (not current or not _report_terminal(current, 'blueprint') or _terminal_stamp(current) != terminal_stamp
                or not live or live['status'] != 'running' or live['started_at'] != claimed['started_at']):
            return
        live_schema = _report_schema(conn, current, profile)
        _, _, live_digest = _blueprint_snapshot(conn, current, live_schema, profile, user_id=owner.user_id,
                                               role=owner.role, lock_children=True)
        if digest != live_digest:
            execute(conn, """UPDATE batch_reports SET status='failed',failure_code='batch_report_stale',
                reason=%s,ended_at=%s WHERE parent_run_id=%s""", (STALE_REPORT, utc_now_iso(), run_id))
            conn.commit()
            return
        options = dict(user_id=owner.user_id, role=owner.role, snapshot_hash=digest, batch_package=True)
        docx = register_export(conn, run_id, document, filename='汇总报告.docx', mime_type=DOCX_MIME, **options)
        xlsx = register_export(conn, run_id, data, **options)
        note = analysis.MISSING_ANALYSIS if (prose or {}).get('note') == analysis.MISSING_ANALYSIS else None
        execute(conn, """UPDATE batch_reports SET status='done',reason=%s,docx_path=%s,xlsx_path=%s,model_name=%s,
            row_count=%s,snapshot_hash=%s,duration_ms=%s,ended_at=%s WHERE parent_run_id=%s""",
            (note, docx.relative_to(root).as_posix(), xlsx.relative_to(root).as_posix(), model, len(snapshot.members), digest,
             int((time.monotonic() - started) * 1000), utc_now_iso(), run_id))
        _report_limit_event(conn, run_id, claimed, digest, [], visibility={},
                            delivery_scope=batch.delivery_scope(snapshot, analysis_failed=bool(note)),
                            word_truncated=any(block.get('truncated') for block in view['blocks']))
        conn.commit()


def run_report(run_id, request_started_at=None):
    started = time.monotonic()
    with get_conn() as conn:
        query = "UPDATE batch_reports SET status='running' WHERE parent_run_id=%s AND status='pending'"
        args = (run_id,)
        if request_started_at is not None:
            query += " AND started_at=%s"
            args += (request_started_at,)
        claimed = fetch_one(conn, query + " RETURNING *", args)
        conn.commit()
        if not claimed:
            return
    limit_hits, digest, kind = [], None, None
    try:
        # Reading the batch is plain database work; one dropped connection (seen locally as
        # "No buffer space available") should not fail the report, so read once more on a new one.
        for attempt in range(2):
            try:
                with get_conn() as conn:
                    parent = fetch_one(conn, 'SELECT user_id FROM general_runs WHERE run_id=%s', (run_id,))
                    from app.services.patient_record_run_context import load_user
                    owner = load_user(conn, parent['user_id'])
                    parent, schema, profile = _parent(conn, run_id, user_id=owner.user_id, role=owner.role)
                    if profile == 'encounter_batch_v1' and _workspace_record_trial(parent):
                        execute(conn, """UPDATE batch_reports SET status='not_supported',ended_at=%s
                            WHERE parent_run_id=%s AND status='running' AND started_at=%s""",
                            (utc_now_iso(), run_id, claimed['started_at']))
                        conn.commit()
                        return
                    kind = _report_kind(schema, profile)
                    if not kind:
                        raise ResultViewError('report_shape_missing', 409)
                    if kind == 'blueprint':
                        parent = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
                        terminal_stamp = _terminal_stamp(parent)
                        if not _report_terminal(parent, kind) or _request_precedes_end(claimed, parent, kind):
                            return
                        blueprint, snapshot, digest = _blueprint_snapshot(
                            conn, parent, schema, profile, user_id=owner.user_id, role=owner.role)
                        break
                    if kind == 'check_items':
                        from app.services import check_items_batch_report as items

                        parent = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
                        terminal_stamp = _terminal_stamp(parent)
                        if not _terminal(parent) or _request_precedes_end(claimed, parent, kind):
                            return
                        check_summary = items.read_summary(conn, parent, schema['result_contract'], profile, user_id=owner.user_id)
                        break
                    rows, shape = batch_rows(conn, run_id, user_id=owner.user_id, role=owner.role, reader=False)
                    # Cancellation can finish the wrapper before an in-flight child settles.
                    # Do not pay to summarize a transient snapshot; a later click can retry.
                    if any(r.get('state') == 'running' or r.get('execution_status') in ('queued', 'running', 'cancel_requested') for r in rows):
                        raise ValueError('batch_report_children_running')
                    # Shape comes from the frozen version even if every object failed before arranging a result.
                    shape = schema.get('author_shape') or shape
                    if not shape and not schema.get('decision_rules'):
                        raise ValueError('report_shape_missing')
                    data = author_rows_xlsx(shape, rows, reader=False)
                    projection = None
                    if kind == 'decision':
                        from app.services.batch_check_service import summary
                        projection = summary(conn, run_id, user_id=owner.user_id).get('decision_projection')
                        from app.services.decision_result_presentation import decision_xlsx, batch_rules
                        data = decision_xlsx(rows, rules=batch_rules(conn, run_id, rows, required=True))
                    # Hash logical cells, not ZIP timestamps; includes edits and redactions.
                    digest = cells_hash(data)
                    owned = fetch_one(conn, """UPDATE batch_reports SET row_count=%s,snapshot_hash=%s
                        WHERE parent_run_id=%s AND status='running' AND started_at=%s RETURNING parent_run_id""",
                        (len(rows), digest, run_id, claimed['started_at']))
                    conn.commit()
                    if not owned:
                        return
                break
            except psycopg.OperationalError:
                if attempt:
                    raise
                log.warning('batch report read retried after a database connection error: %s', run_id)
                time.sleep(5)
        if kind == 'blueprint':
            _finish_blueprint_report(parent, claimed, terminal_stamp, owner, schema, profile,
                                     blueprint, snapshot, digest, started)
            return
        if kind == 'check_items':
            _finish_check_items_report(run_id, claimed, terminal_stamp, owner, schema['result_contract'], profile,
                                       check_summary, started,
                                       **({'requirement': required} if (required := _custom_requirement(schema)) else {}))
            return
        if rows and all(row.get('result_kind') == 'writing' for row in rows):
            requirement = ('这是写作批次。逐份按明细中的状态统计完成、部分完成、未完成。'
                '写作完成情况栏的材料缺口随对象保留，汇总成功不会改变对象状态。'
                '\n' + (_custom_requirement(schema) or '简要汇总每份写作的交付情况。'))
        else:
            requirement = report_requirement(schema)
        document, model_name = (generate_decision_document(run_id, projection, requirement, limit_hits=limit_hits) if projection is not None
            else generate_document(run_id, data, requirement, limit_hits=limit_hits))
        document = append_host_accounting(document, rows)
        from app.services.runtime_limit_visibility import safe_build_visibility
        visibility = safe_build_visibility(trace=dict(limit_hits=limit_hits), run_id=run_id)
        delivery_scope = _delivery_scope(rows, visibility)
        delivery_facts = _author_delivery(rows, visibility)[0] if kind == 'author' else None
        document, data = _append_delivery_scope(document, data, delivery_scope)
        with get_conn() as conn:
            from app.services.batch_export_presentation import register_export
            from app.core.config import get_settings
            docx = register_export(conn, run_id, document, user_id=owner.user_id, role=owner.role, filename='汇总报告.docx', mime_type=DOCX_MIME)
            xlsx = register_export(conn, run_id, data, user_id=owner.user_id, role=owner.role)
            artifact_root = get_settings().storage_root / 'artifacts' / run_id
            won = fetch_one(conn, """UPDATE batch_reports SET status='done',docx_path=%s,xlsx_path=%s,model_name=%s,duration_ms=%s,ended_at=%s
                WHERE parent_run_id=%s AND status='running' AND started_at=%s RETURNING parent_run_id""", (docx.relative_to(artifact_root).as_posix(), xlsx.relative_to(artifact_root).as_posix(),
                model_name, int((time.monotonic()-started)*1000), utc_now_iso(), run_id, claimed['started_at']))
            if won:
                _report_limit_event(conn, run_id, claimed, digest, limit_hits, visibility=visibility,
                                    delivery_scope=delivery_scope, delivery_facts=delivery_facts)
            conn.commit()
    except Exception as exc:
        if kind in ('check_items', 'blueprint'):
            log.warning('check-items batch report failed: %s (%s)', run_id, type(exc).__name__)
        else:
            log.exception('batch report generation failed: %s', run_id)
        with get_conn() as conn:
            code = str(exc).split(':', 1)[0]
            code = code if code in ('report_deadline', 'report_round_limit', 'report_output_truncated',
                'batch_report_children_running', 'report_input_unavailable', 'batch_report_ledger_invalid') else 'generation_failed'
            if getattr(exc, 'finish_reason', None) == 'length':
                code = 'report_output_truncated'
                _report_hit(limit_hits, run_id, 'output_cap', 'max_tokens', 4096 if locals().get('projection') is not None else 8192, 'tokens')
            reason = ('还有检查正在结束，请稍后重新生成汇总报告。' if code == 'batch_report_children_running'
                      else '报告生成环境无法读取明细总表，请联系管理员检查后重新生成。' if code == 'report_input_unavailable'
                      else '批量明细未能核对，请刷新批次结果后重试。' if code == 'batch_report_ledger_invalid'
                      else '汇总报告生成失败，请重新生成')
            won = fetch_one(conn, """UPDATE batch_reports SET status='failed',failure_code=%s,reason=%s,
                duration_ms=%s,ended_at=%s WHERE parent_run_id=%s AND status='running' AND started_at=%s RETURNING parent_run_id""",
                (code, reason, int((time.monotonic()-started)*1000), utc_now_iso(), run_id, claimed['started_at']))
            if won:
                _report_limit_event(conn, run_id, claimed, digest, limit_hits)
            conn.commit()


def _code(call):
    try:
        return json.loads((call.get('function') or {}).get('arguments') or '{}').get('code')
    except (ValueError, AttributeError):
        return None


async def run_batch_report_job(ctx, run_id, request_started_at=None):
    await asyncio.to_thread(run_report, run_id, request_started_at)


def assemble_decision_document(projection, explanation):
    """The model never supplies table cells, headings or counts."""
    from io import BytesIO
    from docx import Document
    doc = Document()
    doc.add_heading('病历批量汇总报告', 0)
    p = projection
    doc.add_paragraph(f"共 {p['total']} 份：已完成 {p['completed']} 份，其中 {p['manual']} 份待人工判断；未完成 {p['unfinished']} 份")
    table = doc.add_table(rows=1, cols=2); table.style = 'Table Grid'
    for cell, text in zip(table.rows[0].cells, ['结论', '份数']): cell.text = text
    for label, count in [(v['label'], v['count']) for v in p['conclusions'].values()] + [('待人工判断', p['manual']), ('未完成', p['unfinished'])]:
        cells = table.add_row().cells; cells[0].text = label; cells[1].text = str(count)
    table = doc.add_table(rows=1, cols=4); table.style = 'Table Grid'
    for cell, text in zip(table.rows[0].cells, ['质控问题', '涉及病历', '出现次数', '尚未核清病历']): cell.text = text
    for value in p['checks'].values():
        cells = table.add_row().cells
        for cell, text in zip(cells, [value['label'], value['records'], value['occurrences'], value['unknown_records']]): cell.text = str(text)
    doc.add_paragraph('一份病历可能有多种问题，“涉及病历”相加会超过总数。出现次数仅计已确认的次数。')
    doc.add_heading('补充说明（不参与统计）', 1)
    for line in str(explanation or '').splitlines():
        if line.strip(): doc.add_paragraph(line)
    stream = BytesIO(); doc.save(stream)
    return stream.getvalue()


def generate_decision_document(run_id, projection, requirement, *, limit_hits=None):
    from app.services.general_task_service import _call_llm_with_tools
    response = _call_llm_with_tools([
        dict(role='system', content='你只写病历批量汇总的解释文字。正式统计表由宿主直接插入。不要输出表格、重新计算或修改数字；区分待人工判断与未完成。'),
        dict(role='user', content=requirement + '\n已核对统计：' + json.dumps(projection, ensure_ascii=False))],
        [], task_name='generate_report', max_tokens=4096, deadline=time.monotonic() + 180,
        source_context=_report_model_context(run_id))
    if response.get('finish_reason') == 'length':
        _report_hit([] if limit_hits is None else limit_hits, run_id, 'output_cap', 'max_tokens', 4096, 'tokens')
        raise ValueError('report_output_truncated')
    return assemble_decision_document(projection, response.get('content') or ''), response.get('model_name')
