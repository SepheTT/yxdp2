"""Independent, replaceable batch report. A report failure never changes the run."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time

import psycopg

from app.core.database import fetch_one, execute, loads_json, get_conn, utc_now_iso
from app.services.skill_result_view_service import ResultViewError, _frozen_child_versions
from app.services.run_artifact_service import ensure_run_read_access

log = logging.getLogger(__name__)
DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
STALE_REPORT = '批量结果有更新，请重新生成汇总报告'


def cells_hash(data):
    from io import BytesIO
    from openpyxl import load_workbook
    book = load_workbook(BytesIO(data), read_only=True)
    try:
        cells = [[list(r) for r in sheet.values] for sheet in book]
        return hashlib.sha256(json.dumps(cells, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    finally:
        book.close()


def report_identity(report):
    return dict(started_at=str(report.get('started_at')), snapshot_hash=report.get('snapshot_hash'),
                report_blueprint=True)


def _blueprint_snapshot(conn, row, schema, profile, *, user_id, role, lock_children=False):
    from app.schemas.report_blueprint import default_blueprint, from_version
    from app.services.report_blueprint_batch import read_snapshot, snapshot_digest

    blueprint = from_version({'output_schema': schema}) or default_blueprint()
    snapshot = read_snapshot(conn, row, schema, profile, blueprint, user_id=user_id, role=role,
                             lock_children=lock_children)
    return blueprint, snapshot, snapshot_digest(blueprint, snapshot)


def _matching_blueprint(conn, row, schema, profile, report, *, user_id, role, lock_children=False):
    if (not report or report.get('status') != 'done' or not _report_terminal(row)
            or _request_precedes_end(report, row) or not report.get('docx_path') or not report.get('xlsx_path')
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
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
    report = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s FOR SHARE', (run_id,))
    return bool(report and path in (report['docx_path'], report['xlsx_path'])
                and _matching_blueprint(conn, row, schema, profile, report, user_id=user_id, role=role,
                                        lock_children=True))


def download_scope_reviews(conn, run_id, filename, path, *, user_id, role):
    """Overlay current reviews for objects verified against the downloaded snapshot."""
    _, schema, profile = _parent(conn, run_id, user_id=user_id, role=role)
    parent = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
    report = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s FOR SHARE', (run_id,))
    if (not parent or not report or filename not in (report['docx_path'], report['xlsx_path'])
            or not _report_terminal(parent) or _request_precedes_end(report, parent)):
        return None
    contract = schema.get('result_contract') or {}
    ledger = contract.get('schema_version') == 'check_items/v1'
    blueprint_export = filename.startswith('exports/batch-blueprint-')
    include_item_reviews = blueprint_export and path.suffix == '.xlsx'
    if not ledger and not (include_item_reviews and profile == 'user_table_review/v1'):
        return None
    verified_table_items = set()
    if blueprint_export:
        _, snapshot, digest = _blueprint_snapshot(conn, parent, schema, profile, user_id=user_id, role=role,
                                                  lock_children=True)
        summary = snapshot.summary
        if not ledger:
            # Legacy table findings are stored on their verified iteration rows.
            verified_table_items = {member['id'] for member in snapshot.members}
    else:
        # Historical packages used the ledger digest without the outline.
        from app.services.check_items_batch_report import read_summary

        try:
            summary = read_summary(conn, parent, contract, profile, user_id=user_id, lock_children=True)
        except ResultViewError:
            return None
        digest = summary.snapshot_hash
    if report['snapshot_hash'] != digest or report['row_count'] != len(summary.objects):
        return None
    verified_children = {version[0] for version in summary.child_versions if len(version) == 5 and version[4]} if ledger else set()
    if not verified_children and not verified_table_items:
        return None

    from app.services.result_item_review_service import batch_scope_export, batch_snapshot_reviews
    if include_item_reviews:
        return batch_snapshot_reviews(conn, run_id, path, user_id=user_id, role=role,
                                      verified_children=verified_children, verified_table_items=verified_table_items)
    return batch_scope_export(conn, run_id, path, user_id=user_id, role=role, verified_children=verified_children)


def report_matches(conn, run_id, *, user_id, role, require_confirmation=True, lock=False):
    """Match current ledger, edited details, report settings and author review."""
    row, schema, profile = _parent(conn, run_id, user_id=user_id, role=role)
    if lock:
        row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
    report = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s' + (' FOR SHARE' if lock else ''), (run_id,))
    if not _matching_blueprint(conn, row, schema, profile, report, user_id=user_id, role=role, lock_children=lock):
        return False
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {}) or {}
    return not require_confirmation or snapshot.get('batch_report_confirmation') == report_identity(report)


def confirm_report(conn, run_id, *, user_id, role):
    row, schema, profile = _parent(conn, run_id, user_id=user_id, role=role, generate=True)
    # Serialize confirmation against regeneration and continuation.
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
    report = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s FOR UPDATE', (run_id,))
    if not _matching_blueprint(conn, row, schema, profile, report, user_id=user_id, role=role, lock_children=True):
        raise ResultViewError('batch_report_review_stale', 409)
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {}) or {}
    snapshot['batch_report_confirmation'] = report_identity(report)
    execute(conn, 'UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
            (json.dumps(snapshot, ensure_ascii=False), run_id))
    conn.commit()
    return get_report(conn, run_id, user_id=user_id, role=role)


def _parent(conn, run_id, *, user_id, role, generate=False):
    try:
        ensure_run_read_access(conn, run_id=run_id, user_id=user_id, role=role)
    except ValueError as exc:
        raise ResultViewError('result_not_found' if str(exc) == 'ARTIFACT_RUN_NOT_FOUND' else 'access_denied',
                              404 if str(exc) == 'ARTIFACT_RUN_NOT_FOUND' else 403) from exc
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    if generate and (role == 'viewer' or row['user_id'] != user_id):
        raise ResultViewError('access_denied', 403)
    profile = _batch_profile(row)
    if not supports_formal_report(profile):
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
    return schema


def _batch_profile(row):
    marker = loads_json((row or {}).get('inputs_json'), {}) or {}
    if marker.get('_table_review'):
        return 'user_table_review/v1'
    if marker.get('_batch_check'):
        return 'encounter_batch_v1'
    return None


def supports_formal_report(profile):
    return profile in ('encounter_batch_v1', 'user_table_review/v1')


def _workspace_record_trial(row):
    from app.services.workspace_material_binding import KEY

    return row.get('run_purpose') == 'studio_eval' and KEY in (loads_json(row.get('options_json'), {}) or {})


def require_blueprint_export_access(conn, run_id, *, user_id, role, parent=None, redact_unreadable_records=False):
    """Apply live batch/material access to compatibility exports of a blueprint batch."""
    if conn is None:
        return
    from app.services.report_blueprint_batch import check_access

    row = parent if parent is not None else fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    profile = _batch_profile(row)
    if supports_formal_report(profile):
        check_access(conn, row, profile, user_id=user_id, role=role,
                     redact_unreadable_records=redact_unreadable_records)


def _terminal_stamp(row):
    # Cancelling a queued batch can close it before it ever sets ended_at.
    return row.get('ended_at') or row.get('started_at') or row.get('created_at')


def _report_terminal(row):
    from app.services.batch_check_service import preparation_ready

    marker = (loads_json(row.get('inputs_json'), {}) or {}).get('_batch_check')
    return (not marker or preparation_ready(marker)) and row['status'] in (
        'success', 'failed', 'partial_failed', 'blocked', 'cancelled')


def _request_precedes_end(report, row):
    from app.services.patient_record_publish_service import _timestamp

    end = _timestamp(_terminal_stamp(row))
    request = _timestamp(report.get('started_at'))
    return bool(end and (not request or request < end))


def _view(row, report, *, user_id, role):
    terminal = _report_terminal(row)
    status = report['status'] if report else 'pending' if terminal else 'waiting'
    report = report or {}
    owner = role in ('member', 'admin') and row['user_id'] == user_id
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {}) or {}
    return dict(parent_run_id=row['run_id'], status=status, report_kind='blueprint',
        reason=report.get('reason'), failure_code=report.get('failure_code'),
        row_count=report.get('row_count'), snapshot_hash=report.get('snapshot_hash'),
        docx_path=report.get('docx_path') if status == 'done' else None,
        xlsx_path=report.get('xlsx_path') if status == 'done' else None,
        model_name=report.get('model_name'), duration_ms=report.get('duration_ms'),
        confirmed=status == 'done' and snapshot.get('batch_report_confirmation') == report_identity(report),
        can_confirm=status == 'done' and owner, can_generate=terminal and owner)


def get_report(conn, run_id, *, user_id, role):
    from app.services.batch_check_service import preparation_ready
    from app.services.report_blueprint_batch import check_access

    row, schema, profile = _parent(conn, run_id, user_id=user_id, role=role)
    if profile == 'encounter_batch_v1':
        if _workspace_record_trial(row):
            return dict(_view(row, None, user_id=user_id, role=role), status='not_supported', can_generate=False,
                        reason='试跑汇总可在工作区结果中查看。')
        marker = (loads_json(row.get('inputs_json'), {}) or {}).get('_batch_check') or {}
        if not preparation_ready(marker):
            return _view(row, None, user_id=user_id, role=role)
    check_access(conn, row, profile, user_id=user_id, role=role, describe_source_denial=True)
    # GET is the only recovery owner; no retry cron, no second paid attempt without a click.
    execute(conn, """UPDATE batch_reports SET status='failed',failure_code='interrupted',reason='生成中断',ended_at=%s
        WHERE parent_run_id=%s AND status IN ('pending','running') AND started_at::timestamptz < NOW() - INTERVAL '30 minutes'""",
        (utc_now_iso(), run_id))
    conn.commit()
    report = fetch_one(conn, 'SELECT * FROM batch_reports WHERE parent_run_id=%s', (run_id,))
    if report and report['status'] == 'done':
        if not _matching_blueprint(conn, row, schema, profile, report, user_id=user_id, role=role):
            report = dict(status='failed', reason='报告内容规则已更新，请重新生成', failure_code='batch_report_stale')
    elif report and (not _report_terminal(row) or report['status'] == 'not_supported' or _request_precedes_end(report, row)):
        report = None
    # A deployment missed the terminal hook. Do not enqueue from GET; let the user regenerate.
    if not report and _report_terminal(row):
        report = dict(status='failed', reason='尚未生成汇总报告', failure_code='not_requested')
    view = _view(row, report, user_id=user_id, role=role)
    if view['status'] == 'done' and report.get('started_at'):
        event = fetch_one(conn, """SELECT payload_json FROM general_run_events WHERE run_id=%s
            AND event_type='batch_report_limits' AND payload_json::jsonb->>'report_started_at'=%s
            AND (payload_json::jsonb->>'snapshot_hash') IS NOT DISTINCT FROM %s ORDER BY seq DESC LIMIT 1""",
            (run_id, str(report['started_at']), report.get('snapshot_hash')))
        if event:
            payload = loads_json(event['payload_json'], {})
            view['word_truncated'] = payload.get('word_truncated') is True
            view['delivery_scope'] = payload.get('delivery_scope')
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
    from app.services.report_blueprint_batch import check_access

    row, _, profile = _parent(conn, run_id, user_id=user_id, role=role, generate=True)
    if profile == 'encounter_batch_v1' and _workspace_record_trial(row):
        return get_report(conn, run_id, user_id=user_id, role=role)
    check_access(conn, row, profile, user_id=user_id, role=role)
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
    if not _report_terminal(row):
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
          OR batch_reports.started_at::timestamptz < %s::timestamptz
        RETURNING parent_run_id""", (run_id, trigger, now, user_id, end, end))
    conn.commit()
    if claimed:
        try:
            from app.services.kb_service import _run_async_blocking
            _run_async_blocking(lambda: enqueue_report(run_id, now), timeout_seconds=10)
        except Exception:
            log.exception('batch report enqueue failed: %s', run_id)
            sql = """UPDATE batch_reports SET status='failed',failure_code='enqueue_failed',reason='报告任务投递失败，请重新生成',ended_at=%s
                WHERE parent_run_id=%s AND status='pending' AND started_at=%s"""
            execute(conn, sql, (utc_now_iso(), run_id, now))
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


def _report_limit_event(conn, run_id, claimed, digest, *, delivery_scope, word_truncated):
    from app.services.general_run_event_service import append_general_run_event

    payload = dict(report_started_at=str(claimed['started_at']), snapshot_hash=digest,
                   runtime_limits={}, delivery_scope=delivery_scope, word_truncated=word_truncated)
    append_general_run_event(conn, run_id, event_type='batch_report_limits', status='done',
                             label='汇总报告整理范围', payload=payload)


def _finish_blueprint_report(parent, claimed, terminal_stamp, owner, schema, profile, blueprint, snapshot, digest, started):
    from app.core.config import get_settings
    from app.services import report_blueprint_analysis as analysis, report_blueprint_batch as batch
    from app.services.batch_export_presentation import register_export

    run_id = parent['run_id']
    full = batch.render(blueprint, snapshot, for_workbook=True)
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
        if (not current or not _report_terminal(current) or _terminal_stamp(current) != terminal_stamp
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
        note = '分析未生成' if (prose or {}).get('note') == analysis.MISSING_ANALYSIS else None
        execute(conn, """UPDATE batch_reports SET status='done',reason=%s,docx_path=%s,xlsx_path=%s,model_name=%s,
            row_count=%s,snapshot_hash=%s,duration_ms=%s,ended_at=%s WHERE parent_run_id=%s""",
            (note, docx.relative_to(root).as_posix(), xlsx.relative_to(root).as_posix(), model, len(snapshot.members), digest,
             int((time.monotonic() - started) * 1000), utc_now_iso(), run_id))
        _report_limit_event(conn, run_id, claimed, digest,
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
    try:
        # Re-read once after a temporary database disconnection.
        for attempt in range(2):
            try:
                with get_conn() as conn:
                    owner_row = fetch_one(conn, 'SELECT user_id FROM general_runs WHERE run_id=%s', (run_id,))
                    from app.services.patient_record_run_context import load_user
                    owner = load_user(conn, owner_row['user_id'])
                    parent, schema, profile = _parent(conn, run_id, user_id=owner.user_id, role=owner.role)
                    if profile == 'encounter_batch_v1' and _workspace_record_trial(parent):
                        execute(conn, """UPDATE batch_reports SET status='not_supported',ended_at=%s
                            WHERE parent_run_id=%s AND status='running' AND started_at=%s""",
                            (utc_now_iso(), run_id, claimed['started_at']))
                        conn.commit()
                        return
                    parent = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
                    terminal_stamp = _terminal_stamp(parent)
                    if not _report_terminal(parent) or _request_precedes_end(claimed, parent):
                        return
                    blueprint, snapshot, digest = _blueprint_snapshot(
                        conn, parent, schema, profile, user_id=owner.user_id, role=owner.role)
                break
            except psycopg.OperationalError:
                if attempt:
                    raise
                log.warning('batch report read retried after a database connection error: %s', run_id)
                time.sleep(5)
        _finish_blueprint_report(parent, claimed, terminal_stamp, owner, schema, profile,
                                 blueprint, snapshot, digest, started)
    except Exception as exc:
        log.warning('batch report failed: %s (%s)', run_id, type(exc).__name__)
        reasons = {
            'batch_report_children_running': '还有检查正在结束，请稍后重新生成汇总报告。',
            'batch_report_ledger_invalid': '批量明细未能核对，请刷新批次结果后重试。',
            'access_denied': '汇总所需资料无法查看，请核对权限后重试。',
        }
        code = str(exc).split(':', 1)[0]
        if code not in reasons:
            code = 'generation_failed'
        with get_conn() as conn:
            execute(conn, """UPDATE batch_reports SET status='failed',failure_code=%s,reason=%s,
                duration_ms=%s,ended_at=%s WHERE parent_run_id=%s AND status='running' AND started_at=%s""",
                (code, reasons.get(code, '汇总报告生成失败，请重新生成'),
                 int((time.monotonic()-started)*1000), utc_now_iso(), run_id, claimed['started_at']))
            conn.commit()


async def run_batch_report_job(ctx, run_id, request_started_at=None):
    await asyncio.to_thread(run_report, run_id, request_started_at)


def assemble_decision_document(projection):
    """Render the frozen decision projection without a model call."""
    from io import BytesIO
    from docx import Document
    from app.services.decision_result_presentation import decision_report_blocks

    doc = Document()
    doc.add_heading('病历批量汇总报告', 0)
    for block in decision_report_blocks(projection):
        doc.add_heading(block['title'], 1)
        if block.get('text'):
            doc.add_paragraph(block['text'])
            continue
        table = doc.add_table(rows=1, cols=len(block['columns']))
        table.style = 'Table Grid'
        for cell, value in zip(table.rows[0].cells, block['columns']):
            cell.text = value
        for row in block['rows']:
            for cell, value in zip(table.add_row().cells, row):
                cell.text = str(value)
        if block.get('note'):
            doc.add_paragraph(block['note'])
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()
