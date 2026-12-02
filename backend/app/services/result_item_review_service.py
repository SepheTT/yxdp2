"""Human handling of delivered findings. Original reports are never updated here."""
from __future__ import annotations

import uuid
from collections import Counter
from app.core.database import loads_json, fetch_all, fetch_one, execute, utc_now_iso
from app.services.author_result_edits import result_hash
from app.services.skill_result_view_service import ResultViewError

STATUS_LABELS = dict(pending='待处理', confirmed='已确认问题', dismissed='不是问题', resolved='已处理')
# These are the existing storage states. Their reader labels depend on the item kind.
SCOPE_STATUS_LABELS = dict(pending='未复核', confirmed='属于检查范围', dismissed='不属于检查范围', resolved='暂不确定')
SCOPE_NOT_CHECKED = '已人工确认属于检查范围，本次未对其执行检查'


def _scope_title(name, product):
    specification = product.get('specifications')
    if isinstance(specification, (list, tuple)):
        specification = '、'.join(value.strip() for value in specification if isinstance(value, str) and value.strip())
    route = product.get('route')
    route = {'oral': '口服', 'iv': '静脉给药', 'im': '肌内注射', 'sc': '皮下注射', 'inhalation': '吸入'}.get(route, route)
    parts = [('规格', specification), ('剂型', product.get('dosage_form')), ('给药途径', route),
             ('厂家', product.get('manufacturer')), ('持有人', product.get('marketing_authorization_holder')),
             ('批准文号', product.get('approval_number')), ('成分', product.get('ingredient_qualifier'))]
    return ' · '.join([name, *(f'{label} {value.strip()}' for label, value in parts
                              if isinstance(value, str) and value.strip())])


def _label_action(identity):
    if (identity.get('source_lookup') or {}).get('tool_name') != 'read_drug_label':
        return None
    gaps = set(identity.get('gap_codes') or [])
    missing_local_label = gaps & {'no_drug_label', 'no_exact_product_label'}
    # The receipt carries both reasons when the local miss falls through to ambiguous package candidates.
    if missing_local_label and 'needs_product_confirmation' in gaps:
        return 'search'
    if gaps & {'label_unconfirmed', 'needs_product_confirmation', 'label_catalog_identity_incomplete',
               'hospital_identity_missing', 'label_source_changed'}:
        return 'confirm'
    if missing_local_label and not any(
            source.get('material_kind') == 'reference' for source in identity.get('sources') or []):
        return 'upload'
    return 'search'


def _scope_items(report, prefix, digest):
    from app.services.packet_target_selection import SCHEMA

    receipt = (report.get('preparation_coverage') or {}).get('target_selection') or {}
    if receipt.get('schema_version') != SCHEMA:
        return []
    identities = {entry['identity_id']: entry for entry in
                  (receipt.get('classification_result') or {}).get('identities') or []}
    unconfirmed = {decision['object_id']: decision for decision in receipt.get('decisions') or []
                   if decision.get('state') == 'unknown'}
    groups = {}
    row_number = 0
    for obj in (report.get('coverage_snapshot') or {}).get('objects') or []:
        oid = obj['object_id']
        if (decision := unconfirmed.get(oid)) is None:
            continue
        identity_ids = decision.get('identity_ids') or []
        member_count = len(obj.get('members') or [obj])
        for index in range(member_count):
            row_number += 1
            identity_id = identity_ids[index] if len(identity_ids) == member_count else None
            if identity_id in identities:
                identity = identities[identity_id]
                # Search by the frozen product name without the original record prose or dosage.
                group_key = 'identity/' + identity_id
            else:
                identity = {}
                group_key = 'object/' + oid
            product = identity.get('identity') or {}
            search = product.get('generic_name')
            if group_key not in groups:
                groups[group_key] = dict(title=_scope_title(search or obj.get('name') or '未识别来源条目', product),
                    scope=dict(rows=[], action=_label_action(identity) if search else None, search=search),
                    reasons=[], first_row=row_number)
            entry = groups[group_key]
            entry['scope']['rows'].append(f'{oid}:{index}')
            if decision.get('reason') and decision['reason'] not in entry['reasons']:
                entry['reasons'].append(decision['reason'])
    result = []
    title_counts = Counter(entry['title'] for entry in groups.values())
    for group_key, entry in groups.items():
        first_row = entry.pop('first_row')
        if title_counts[entry['title']] > 1:
            entry['title'] += f' · 待核对原记录第 {first_row} 条'
        key = prefix + 'scope/' + group_key
        result.append(dict(item_key=key, item_hash=result_hash([digest, key]), report_hash=digest,
                           conclusion='范围未能确认', reason='；'.join(entry.pop('reasons')), **entry))
    return result


def table_report(saved):
    result = (saved or {}).get('result') or {}
    return result.get('check_items_report') or result.get('check_runner_report') or result


def _review_field(report):
    if not isinstance(report, dict):
        return None
    schema = report.get('schema_version')
    if schema == 'check_items/v1':
        return 'items'
    if schema == 'check_runner/v1':
        return 'cells'
    if report.get('encounter_ref') and 'issues' in report:
        return 'issues'
    if 'findings' in report:
        return 'findings'
    return None


def review_report_hash(report):
    return result_hash(report) if _review_field(report) else None


def enumerate_items(report, *, prefix=''):
    """Enumerate findings and frozen scope decisions without changing execution coverage."""
    from app.services.result_display import item_status, object_label, report_status_labels
    from app.services.report_blueprint_service import coverage_objects, material_name, presentation_text

    field = _review_field(report)
    if field is None:
        return []
    schema = report.get('schema_version')
    labels = report_status_labels(report)
    names = coverage_objects(report) if schema == 'check_items/v1' else {}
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
        if schema == 'check_items/v1':
            title = material_name(item, names.get(item.get('object_id'))) + ' · ' + title
        elif name:
            title = object_label(name, index + 1) + ' · ' + title
        conclusion = item.get('conclusion') or item.get('code_label') or item.get('verdict') or item.get('problem') or ''
        reason = item.get('reason') or item.get('explanation') or item.get('reasoning') or ''
        if schema == 'check_items/v1':
            code = item.get('normalized_label') if packet else item_status(item)
            conclusion = labels.get(code, conclusion)
            reason = presentation_text(reason, item, verdict=conclusion)
        else:
            code = {'class_confirmation_required': 'manual_required', 'partial_checked': 'manual_required'}.get(conclusion, conclusion)
            conclusion = labels.get(code, conclusion)
        result.append(dict(item_key=key, item_hash=result_hash([digest, key]), report_hash=digest, title=title,
                           conclusion=conclusion, reason=reason))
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
    if schema == 'check_items/v1':
        result.extend(_scope_items(report, prefix, digest))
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
        status = latest.get('status', 'pending')
        projected.append(dict(item, status=status, note=latest.get('note') or '',
            user_label=latest.get('user_label'), updated_at=latest.get('created_at'),
            **({'review_notice': SCOPE_NOT_CHECKED} if item.get('scope') and status == 'confirmed' else {}),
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


def _report(conn, run, item_index, *, lock=False):
    if item_index is None:
        return loads_json(run.get('output_object_json'), {})
    item = fetch_one(conn, '''SELECT result_json FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND item_index=%s AND profile='user_table_review/v1' '''
        + ('FOR UPDATE' if lock else ''), (run['run_id'], item_index))
    if not item:
        raise ResultViewError('result_not_found', 404)
    return table_report(loads_json(item.get('result_json'), {}))


def _items(report, item_index):
    return enumerate_items(report, prefix=f'table/{item_index}/' if item_index is not None else '')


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
    report = _report(conn, run, item_index)
    value = project(_items(report, item_index), records(conn, [run_id]), editable=can_write(run, user_id, role))
    if value['report_hash'] is None:
        value['report_hash'] = review_report_hash(report)
    return value


def save(conn, run_id, *, user_id, role, item_key, item_hash, status, note, expected_revision, item_index=None):
    run = _read_run(conn, run_id, user_id=user_id, role=role, lock=True)
    if not can_write(run, user_id, role):
        raise ResultViewError('access_denied', 403)
    if status not in STATUS_LABELS or not isinstance(note, str) or len(note) > 500 or '\x00' in note:
        raise ResultViewError('item_review_invalid', 422)
    items = _items(_report(conn, run, item_index, lock=True), item_index)
    item = next((i for i in items if i['item_key'] == item_key), None)
    if not item or item['item_hash'] != item_hash:
        raise ResultViewError('item_review_conflict', 409)
    if item.get('scope') and status == 'pending':
        raise ResultViewError('item_review_invalid', 422)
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
        scope = scope_counts(value)
        if scope['reviewed'] or scope['unreviewed']:
            row['scope_reviews'] = scope
        row['review_pending_count'] = value['pending_count'] - scope['unreviewed']
        row['review_total'] = value['total'] - scope['reviewed'] - scope['unreviewed']


def scope_counts(value):
    statuses = [item['status'] for item in value['items'] if item.get('scope')]
    pending = statuses.count('pending')
    return dict(reviewed=len(statuses) - pending, unreviewed=pending)


def append_sheet(book, groups):
    """Keep original result columns intact; one row per finding carries the handling columns."""
    from app.services.batch_export_presentation import append_row
    sheet = book.create_sheet('复核处理')
    has_scope = any(item.get('scope') for _, value in groups for item in value['items'])
    append_row(sheet, ['记录', '检查项', '原结论', '处理状态', '处理说明', '操作人', '操作时间']
               + (['检查说明'] if has_scope else []))
    for label, value in groups:
        for item in value['items']:
            labels = SCOPE_STATUS_LABELS if item.get('scope') else STATUS_LABELS
            append_row(sheet, [label, item['title'], item['conclusion'], labels[item['status']],
                item['note'], item['user_label'], item['updated_at']]
                + ([item.get('review_notice')] if has_scope else []))


def export_groups(conn, run_id, *, user_id, role, rows=None):
    if rows is None:
        return [('', read(conn, run_id, user_id=user_id, role=role))]
    groups = []
    for row in rows:
        if row.get('result_unverified') or row.get('reasons') == ['病历不可查看']:
            continue
        if row.get('review_scope') == 'table_item':
            value = read(conn, run_id, user_id=user_id, role=role, item_index=row['item_index'])
        elif child_id := row.get('child_run_id'):
            value = read(conn, child_id, user_id=user_id, role=role)
        else:
            # A record with no child still belongs in the workbook, but has
            # no report to overlay. Its index is not a table review target.
            continue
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


def batch_snapshot_reviews(conn, run_id, path, *, user_id, role, verified_children, verified_table_items):
    """Overlay live item and scope reviews on a verified batch spreadsheet."""
    from app.services.skill_result_view_service import batch_rows

    rows, _ = batch_rows(conn, run_id, user_id=user_id, role=role)
    reviewed_rows = [row for row in rows
                     if (row.get('review_total') or row.get('scope_reviews'))
                     and (row.get('child_run_id') in verified_children
                          or (row.get('review_scope') == 'table_item' and row.get('execution_status') == 'success'
                              and row['item_index'] in verified_table_items))]
    return with_export_reviews(path.read_bytes(), conn, run_id, user_id=user_id, role=role,
                               rows=reviewed_rows) if reviewed_rows else None


def batch_scope_export(conn, run_id, path, *, user_id, role, verified_children):
    """Overlay live scope reviews for children verified against this batch snapshot."""
    from io import BytesIO
    from app.services.skill_result_view_service import batch_rows

    rows, _ = batch_rows(conn, run_id, user_id=user_id, role=role)
    reviewed_rows = [row for row in rows if row.get('scope_reviews') and row.get('child_run_id') in verified_children
                     and row.get('review_scope') != 'table_item']
    if not reviewed_rows:
        return None
    groups = export_groups(conn, run_id, user_id=user_id, role=role, rows=reviewed_rows)
    groups = [(label, {**value, 'items': [item for item in value['items'] if item.get('scope')]})
              for label, value in groups]
    if path.suffix == '.xlsx':
        from openpyxl import load_workbook
        from app.services.batch_export_presentation import finish_workbook

        book = load_workbook(path)
        append_sheet(book, groups)
        return finish_workbook(book)
    from docx import Document

    doc = Document(path)
    doc.add_heading('范围未能确认 · 人工复核', level=1)
    for label, value in groups:
        counts = scope_counts(value)
        doc.add_heading(label, level=2)
        doc.add_paragraph(f"已复核 {counts['reviewed']} 个 · 未复核 {counts['unreviewed']} 个")
        for item in value['items']:
            doc.add_paragraph(' · '.join(filter(None, [item['title'], SCOPE_STATUS_LABELS[item['status']],
                item['review_notice'] if 'review_notice' in item else None,
                item['note'], item['user_label'], item['updated_at']])))
    out = BytesIO()
    doc.save(out)
    return out.getvalue()


def result_workbook(conn, run_id, *, user_id, role, rows):
    """Use the native report exporter for unshaped reports, preserving its source sheets."""
    authorized = _read_run(conn, run_id, user_id=user_id, role=role)
    run = fetch_one(conn, '''SELECT inputs_json,output_object_json,options_json,skill_version_snapshot_json
        FROM general_runs WHERE run_id=%s''', (run_id,))
    inputs = loads_json(run.get('inputs_json'), {}) or {}
    from app.services.skill_result_view_service import BUCKET_LABELS, WRITING_BUCKET_LABELS

    selected = {row['item_index']: row for row in rows}
    from app.services.workspace_material_binding import requires_result_readback
    # A workspace-bound result is exported from its checked readback only; raw audits stay out for everyone.
    technical = role == 'admin' and not requires_result_readback(run or {})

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
    from app.services.per_check_packet_contract import INTERNAL_KEY
    frozen = (loads_json(run.get('options_json'), {}) or {}).get(INTERNAL_KEY) or {}
    if report.get('calculation_segments') is not None or (frozen.get('fact_preparation') or {}).get('calculation_plan'):
        report = _calculation_report_for_export(conn, authorized, user_id=user_id, role=role)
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


def _calculation_report_for_export(conn, run, *, user_id, role):
    from fastapi import HTTPException
    from app.services.skill_run_router_service import SkillRunRouteError, get_skill_run_detail

    try:
        if run['run_purpose'] == 'studio_eval':
            from app.api.v1.skill_test import _project_saved_version_preview

            detail = _project_saved_version_preview(conn, run['run_id'], user_id=user_id, is_admin=role == 'admin')
            report = detail.get('workspace_result') or detail.get('output_object')
        else:
            detail = get_skill_run_detail(conn, run['run_id'], user_id=user_id, role=role,
                                          department=None, is_department_head=False)
            report = detail['analysis_result'].get('patient_record_report_view')
    except (HTTPException, SkillRunRouteError) as exc:
        raise ResultViewError(exc.detail, exc.status_code) from exc
    if (report or {}).get('calculation_segments') is not None:
        return report
    raise ResultViewError('result_not_exportable', 409)
