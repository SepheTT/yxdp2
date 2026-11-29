"""Human handling of delivered findings. Original reports are never updated here."""
from __future__ import annotations

import uuid
from app.core.database import loads_json, fetch_all, fetch_one, execute, utc_now_iso
from app.services.author_result_edits import result_hash
from app.services.skill_result_view_service import ResultViewError

STATUS_LABELS = dict(pending='待处理', confirmed='已确认问题', dismissed='不是问题', resolved='已处理')


def table_report(saved):
    result = (saved or {}).get('result') or {}
    return result.get('check_items_report') or result.get('check_runner_report') or result


def enumerate_items(report, *, prefix=''):
    """Only delivered issues/manual findings; coverage failures remain execution failures."""
    if not isinstance(report, dict):
        return []
    from app.services.result_display import item_status, object_label
    schema = report.get('schema_version')
    if schema == 'check_items/v1':
        field = 'items'
    elif schema == 'check_runner/v1':
        field = 'cells'
    elif report.get('encounter_ref') and 'issues' in report:
        field = 'issues'
    elif 'findings' in report:
        field = 'findings'
    else:
        return []
    packet = bool(report.get('evidence_policy') == 'layered_evidence/v1'
                  or (report.get('coverage_snapshot') or {}).get('packet_v2'))
    # Bind to saved content including citations and report context. A changed report cannot inherit
    # handling decisions from an old browser, even when its item occupies the same array position.
    digest = result_hash(report)
    result = []
    def add(part, index, item):
        if part == 'issues':
            from app.services.patient_record_report_presentation import issue_fields
            item = {**item, **issue_fields(report, item)}
        key = prefix + f'{part}/{index}'
        check_label = next((c.get('label') for c in report.get('checks') or [] if c.get('check_id') == item.get('check_id')), None)
        title = item.get('check_label') or check_label or item.get('problem') or item.get('name') or '检查项'
        name = item.get('object_name') or item.get('target_label')
        if name:
            title = object_label(name, index + 1) + ' · ' + title
        conclusion = item.get('conclusion') or item.get('code_label') or item.get('verdict') or item.get('problem') or ''
        conclusion = {'manual_required':'需人工核对', 'class_confirmation_required':'需人工核对',
            'partial_checked':'需人工核对', 'issue':'有问题'}.get(conclusion, conclusion)
        result.append(dict(item_key=key, item_hash=result_hash([digest, key]), report_hash=digest, title=title,
                           conclusion=conclusion, reason=item.get('reason') or item.get('explanation') or item.get('reasoning') or ''))
    for index, item in enumerate(report.get(field) or []):
        if field == 'issues':
            if item.get('record_evidence_status') != 'blocked':
                add(field, index, item)
            continue
        if packet:
            status = (item.get('normalized_label') if item.get('adoption_status') == 'adopted'
                      and item.get('execution_status') in ('completed', 'host_completed')
                      and item.get('origin') != 'host_scope' else 'not_checked')
        else:
            status = item_status(item)
            status = {'不合理':'issue', '需人工':'manual_required'}.get(status, status)
        if status in ('issue', 'manual_required'):
            add(field, index, item)
    if field == 'issues':
        # issue:I* ledger rows point at the already listed issue, not another finding.
        for index, item in enumerate(report.get('ledger') or []):
            if item_status(item) == 'manual_required':
                add('ledger', index, item)
    return result


def records(conn, run_ids):
    if not run_ids:
        return []
    return fetch_all(conn, '''SELECT * FROM result_item_reviews WHERE run_id=ANY(%s)
        ORDER BY revision''', (list(run_ids),))


def project(items, history, *, editable):
    projected = []
    for item in items:
        changes = [r for r in history if r['item_key'] == item['item_key']]
        current = [r for r in changes if r['item_hash'] == item['item_hash']]
        latest = current[-1] if current else {}
        projected.append(dict(item, status=latest.get('status', 'pending'), note=latest.get('note') or '',
            user_label=latest.get('user_label'), updated_at=latest.get('created_at'),
            revision=max((r['revision'] for r in changes), default=0),
            history=[dict(status=r['status'], note=r.get('note') or '', user_label=r['user_label'],
                updated_at=r['created_at'], current_result=r['item_hash'] == item['item_hash']) for r in reversed(changes)]))
    return dict(items=projected, editable=editable, total=len(projected), report_hash=items[0]['report_hash'] if items else None,
                pending_count=sum(i['status'] == 'pending' for i in projected))


def _read_run(conn, run_id, *, user_id, role, lock=False):
    from app.services.object_access_policy import check_object_read_access
    from app.services.skill_run_router_service import is_workspace_trial, studio_run_read_error
    row = fetch_one(conn, 'SELECT run_id,user_id,status,output_object_json,skill_id,skill_version_id,run_purpose,'
                    'options_json,inputs_json,input_files_json,skill_version_snapshot_json FROM general_runs WHERE run_id=%s'
                    + (' FOR UPDATE' if lock else ''), (run_id,))
    if not row:
        raise ResultViewError('result_not_found', 404)
    if row.get('run_purpose') == 'studio_eval':
        from app.services.authoring_workspace_identity import preview_attempt
        error = studio_run_read_error(conn, row, user_id=user_id, role=role)
        if not error and is_workspace_trial(row) and preview_attempt(conn, row) is False:
            error = 'not_found'
    else:
        error = check_object_read_access(conn, table_name='general_runs', id_column='run_id', id_value=run_id,
                                         user_id=user_id, role=role, owner_column='user_id')
    if error:
        raise ResultViewError('result_not_found' if error == 'not_found' else 'access_denied',
                              404 if error == 'not_found' else 403)
    return row


def _items(conn, run, item_index=None, *, lock=False):
    if item_index is None:
        return enumerate_items(loads_json(run.get('output_object_json'), {}))
    item = fetch_one(conn, '''SELECT result_json FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND item_index=%s AND profile='user_table_review/v1' '''
        + ('FOR UPDATE' if lock else ''), (run['run_id'], item_index))
    if not item:
        raise ResultViewError('result_not_found', 404)
    return enumerate_items(table_report(loads_json(item.get('result_json'), {})), prefix=f'table/{item_index}/')


def can_write(run, user_id, role):
    return role in ('member', 'admin') and (role == 'admin' or run['user_id'] == user_id)


def batch_scope(parent_run_id, item, child):
    """Old text-derived table findings live on the iteration, even when a child exists."""
    saved = table_report(loads_json(item.get('result_json'), {}))
    child_report = loads_json((child or {}).get('output_object_json'), {}) or {}
    table_item = item.get('profile') == 'user_table_review/v1' and (
        not child or saved.get('schema_version') not in ('check_items/v1', 'check_runner/v1')
        or child_report.get('schema_version') != saved.get('schema_version'))
    if table_item:
        return parent_run_id, item['item_index'], enumerate_items(saved, prefix=f"table/{item['item_index']}/")
    return (child or {}).get('run_id', parent_run_id), None, enumerate_items(child_report)


def read(conn, run_id, *, user_id, role, item_index=None):
    run = _read_run(conn, run_id, user_id=user_id, role=role)
    return project(_items(conn, run, item_index), records(conn, [run_id]), editable=can_write(run, user_id, role))


def save(conn, run_id, *, user_id, role, item_key, item_hash, status, note, expected_revision, item_index=None):
    run = _read_run(conn, run_id, user_id=user_id, role=role, lock=True)
    if not can_write(run, user_id, role):
        raise ResultViewError('access_denied', 403)
    if status not in STATUS_LABELS or not isinstance(note, str) or len(note) > 500 or '\x00' in note:
        raise ResultViewError('item_review_invalid', 422)
    items = _items(conn, run, item_index, lock=True)
    item = next((i for i in items if i['item_key'] == item_key), None)
    if not item or item['item_hash'] != item_hash:
        raise ResultViewError('item_review_conflict', 409)
    history = records(conn, [run_id])
    current = next(i for i in project(items, history, editable=True)['items'] if i['item_key'] == item_key)
    if current['revision'] != expected_revision:
        raise ResultViewError('item_review_conflict', 409)
    note = note.strip()
    if current['status'] != status or current['note'] != note:
        actor = fetch_one(conn, 'SELECT display_name FROM users WHERE user_id=%s', (user_id,)) or {}
        execute(conn, '''INSERT INTO result_item_reviews
            (review_id,run_id,item_key,item_hash,status,note,user_id,user_label,revision,created_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            (str(uuid.uuid4()), run_id, item_key, item_hash, status, note, user_id,
             actor.get('display_name') or '复核人', current['revision'] + 1, utc_now_iso()))
    return read(conn, run_id, user_id=user_id, role=role, item_index=item_index)


def batch_counts(conn, parent_run_id, rows, items, children):
    """Called after the existing batch material ACL and child identity checks, before paging."""
    saved = records(conn, [parent_run_id, *children])
    by_index = {i['item_index']: i for i in items}
    for row in rows:
        item = by_index[row['item_index']]
        child = children.get(item.get('child_id'))
        if row.get('result_unverified') or row.get('reasons') == ['病历不可查看']:
            row['review_pending_count'] = None
            continue
        source_id, item_index, entries = batch_scope(parent_run_id, item, child)
        row['review_scope'] = 'table_item' if item_index is not None else 'run'
        value = project(entries, [r for r in saved if r['run_id'] == source_id], editable=False)
        row['review_pending_count'], row['review_total'] = value['pending_count'], value['total']


def append_sheet(book, groups):
    """Keep original result columns intact; one row per finding carries the handling columns."""
    from app.services.batch_export_presentation import append_row
    sheet = book.create_sheet('复核处理')
    append_row(sheet, ['记录', '检查项', '原结论', '处理状态', '处理说明', '操作人', '操作时间'])
    for label, value in groups:
        for item in value['items']:
            append_row(sheet, [label, item['title'], item['conclusion'], STATUS_LABELS[item['status']],
                item['note'], item['user_label'], item['updated_at']])


def export_groups(conn, run_id, *, user_id, role, rows=None):
    if rows is None:
        return [('', read(conn, run_id, user_id=user_id, role=role))]
    groups = []
    for row in rows:
        if row.get('result_unverified') or row.get('reasons') == ['病历不可查看']:
            continue
        child_id = row.get('child_run_id') if row.get('review_scope') != 'table_item' else None
        value = read(conn, child_id or run_id, user_id=user_id, role=role,
                     item_index=None if child_id else row['item_index'])
        groups.append((row['label'], value))
    return groups


def with_export_reviews(data, conn, run_id, *, user_id, role, rows=None):
    from io import BytesIO
    from openpyxl import load_workbook
    from app.services.batch_export_presentation import finish_workbook
    groups = export_groups(conn, run_id, user_id=user_id, role=role, rows=rows)
    if not any(value['total'] for _, value in groups):
        return data
    book = load_workbook(BytesIO(data))
    append_sheet(book, groups)
    return finish_workbook(book)


def result_workbook(conn, run_id, *, user_id, role, rows):
    """Use the native report exporter for unshaped reports, preserving its source sheets."""
    _read_run(conn, run_id, user_id=user_id, role=role)
    run = fetch_one(conn, 'SELECT inputs_json,output_object_json FROM general_runs WHERE run_id=%s', (run_id,))
    inputs = loads_json(run.get('inputs_json'), {}) or {}
    from app.services.skill_result_view_service import BUCKET_LABELS, WRITING_BUCKET_LABELS

    selected = {row['item_index']: row for row in rows}
    technical = role == 'admin'

    def selected_items(items):
        for item in items:
            if (row := selected.get(item['item_index'])) is None:
                continue
            if row.get('result_unverified'):
                # The native summary still has the saved child projection. Keep
                # only the batch object's identity for this reader export.
                unverified = dict(item_index=row['item_index'], status='not_completed',
                    execution_status=row.get('execution_status'), result_classification='未核验',
                    safe_reason=(row.get('reasons') or ['这份检查结果未能核对。'])[0])
                if '_batch_check' in inputs:
                    unknown = dict.fromkeys(('issue_count', 'blocked_issue_count', 'not_checked_count',
                        'ledger_status', 'expected_complete', 'record_evidence_status', 'basis_status',
                        'clinical_review_status', 'report_url'))
                    unverified.update(unknown, record_label=row['label'], issues=[])
                else:
                    unverified.update(row_indices=item['row_indices'])
                yield unverified
                continue
            labels = WRITING_BUCKET_LABELS if row.get('result_kind') == 'writing' else BUCKET_LABELS
            label = labels.get(row.get('bucket'))
            completion = row.get('result_completion') or {}
            if 'reader_attention' in completion:
                # Preserve the native workbook's status and columns while sharing the reader's explanation.
                item = {**item, 'result_completion': {**(item.get('result_completion') or completion),
                                                       'reader_attention': completion['reader_attention']}}
            yield {**item, **({'result_classification': label} if label else {})}

    if '_batch_check' in inputs:
        from app.services.batch_check_service import summary
        from app.services.batch_check_export_service import workbook_bytes
        value = summary(conn, run_id, user_id=user_id)
        value = {**value, 'items': list(selected_items(value['items']))}
        return workbook_bytes(value, technical=technical)
    if '_table_review' in inputs:
        from app.services.table_review_service import summary
        from app.services.table_review_export_service import workbook_bytes
        value = summary(conn, run_id, user_id=user_id)
        value = {**value, 'items': list(selected_items(value['items']))}
        return workbook_bytes(value, technical=technical)
    report = loads_json(run.get('output_object_json'), {}) or {}
    if report.get('schema_version') in ('check_items/v1', 'check_runner/v1'):
        from app.services.table_review_export_service import workbook_bytes
        return workbook_bytes(report, technical=technical)
    if report.get('encounter_ref') and 'issues' in report:
        from openpyxl import Workbook
        from app.services.batch_export_presentation import append_row, finish_workbook
        from app.services.patient_record_report_presentation import issue_fields, visible_facts
        book = Workbook(); sheet = book.active; sheet.title = '原检查结果'
        append_row(sheet, ['问题点', '触发条件', '原因', '建议'])
        for issue in report.get('issues') or []:
            if issue.get('record_evidence_status') != 'blocked':
                fields = issue_fields(report, issue)
                append_row(sheet, [fields[k] for k in ('problem', 'trigger', 'reasoning', 'recommendation')])
        source = book.create_sheet('原文出处')
        append_row(source, ['内容', '原文'])
        for fact in visible_facts(report):
            if fact.get('record_evidence_status') != 'verified':
                continue
            for ref in fact.get('record_refs') or []:
                append_row(source, [fact.get('assertion'), ref.get('excerpt')])
        return finish_workbook(book)
    raise ResultViewError('result_not_exportable', 409)
