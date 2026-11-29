"""XLSX of the same live, ACL-checked projection used by the business UI."""
from openpyxl import Workbook

from app.services.batch_check_service import summary


STATUS_LABELS = {'success': '成功', 'partial': '部分完成', 'not_completed': '未完成检查',
                 'not_applicable': '无相关用药/不适用（检查已完成）', 'failed': '失败', 'not_run': '未运行'}
PREPARATION_LABELS = {'preparation_pending_objects': '计算待核对象', 'preparation_pending_pairs': '计算待核检查项'}


from app.services.batch_export_presentation import (EXCEL_CELL_LIMIT, TRUNCATED_NOTE, text_cell,
    finish_workbook, append_audit_scope, state_label, append_row)


def completion_label(item):
    # A clean completion keeps its more specific saved wording (e.g. 不适用).
    c = item.get('result_completion')
    return STATUS_LABELS[item['status']] if not c or (c['state'] == 'complete' and not c['manual_count']) else c['label']


def workbook_bytes(projection, *, technical=True):
    book = Workbook()
    records = book.active
    records.title = '逐份汇总'
    from app.services.table_review_export_service import append_check_items_sheets
    for item in projection['items']:
        if item.get('schema_version') == 'check_items/v1':
            report=dict(items=item['check_items'],completion=item['completion'],object_scope=item.get('object_scope'),overall_verdict=item.get('overall_verdict'))
            append_check_items_sheets(book, report, prefix=str(item['item_index']+1)+'-',
                                      record_label=str(item.get('record_label') or ''), technical=technical)
    book.move_sheet(records, offset=-book.index(records))
    classified = any('result_classification' in item for item in projection['items'])
    packet_counts = any('checked_object_count' in item for item in projection['items'])
    preparation_counts = any('preparation_pending_objects' in item for item in projection['items'])
    records.append(['序号', '就诊', '入院日期', '医院', '状态', '执行状态', '子报告链接',
        '问题提示数', '阻断问题数', '未检查数', '台账状态', '范围是否确定', '病历引用状态',
        '依据状态', '药师审核状态', '安全原因', '问题点', '触发条件', '推理链路', '建议动作', '不适用条目数', '未见可疑条目数', '需人工确认药物类别条目数', '摘要说明（不计问题）',
        *(['结果分类'] if classified else []), *(['已检查的对象', '范围待确认'] if packet_counts else []),
        *(PREPARATION_LABELS.values() if preparation_counts else [])])
    for item in projection['items']:
        def issue_text(key):
            return '\n\n'.join(f"{i['issue_id']} [{state_label(i['record_evidence_status'])} / {state_label(i['basis_status'])}]\n{i.get(key) or ''}"
                               for i in item['issues'])
        values = [item['item_index'] + 1, item['record_label'], (item.get('record_identity') or {}).get('admission_date'), (item.get('record_identity') or {}).get('hospital'),
            completion_label(item), state_label(item['execution_status']), item['report_url'],
            item['issue_count'], item['blocked_issue_count'],
            '不适用' if item['ledger_status'] == 'not_applicable' else item['not_checked_count'],
            state_label(item['ledger_status']), {True: '是', False: '范围未全确定', None: '未知'}[item['expected_complete']],
            state_label(item['record_evidence_status']), state_label(item['basis_status']), state_label(item['clinical_review_status']), item['safe_reason'],
            *[issue_text(key) for key in ('problem', 'trigger', 'reasoning', 'recommendation')],
            item.get('not_applicable_count'), item.get('checked_ok_count'), item.get('class_confirmation_count'),
            '\n\n'.join(item.get('summary_notes', []))]
        if classified:
            values.append(item.get('result_classification'))
        if packet_counts:
            values.extend([item.get('checked_object_count'), item.get('scope_unconfirmed_count')])
        if preparation_counts:
            values.extend(item.get(key) for key in PREPARATION_LABELS)
        append_row(records, values)
    totals = book.create_sheet('总体计数')
    totals.append(['统计项', '数量'])
    labels = {**STATUS_LABELS, **PREPARATION_LABELS, 'total': '提交份数', 'records_with_issues': '含问题提示的就诊数',
        'issue_count': '问题提示总数', 'blocked_issue_count': '阻断问题总数', 'not_checked_count': '已知未检查条目数',
        'not_applicable_count': '不适用条目数', 'checked_ok_count': '未见可疑条目数',
        'class_confirmation_count': '需人工确认药物类别条目数',
        'checked_object_count': '已检查的对象', 'scope_unconfirmed_count': '范围待确认',
        'ledger_not_applicable': '台账不适用份数', 'counts_unknown': '问题数未知份数', 'scope_undetermined': '范围未全确定份数'}
    for key, value in projection['counts'].items():
        totals.append([labels.get(key, key), value])
    totals.append(['批次状态', state_label(projection['status'])])
    totals.append(['尚未完成', '是' if projection['unfinished'] else '否'])
    totals.append(['状态口径', '无相关用药/不适用：用药范围已确定、材料全部交付、台账全部不适用且无问题；检查已完成，无需继续检查。需人工确认药物类别单列，不计未检查，确认前不声明范围检查完成。未完成检查：材料未交付或未形成检查结论。执行成功仅表示报告已保存；临床结论待药师审核。'])
    sources = [ (item, issue, ref) for item in projection['items'] for issue in item['issues']
        for ref in issue.get('original_sources', []) ]
    if sources:
        source_sheet = book.create_sheet('原文出处')
        source_sheet.append(['病历', '问题', '来源', '页码', '原页链接', '摘录', '引用状态'])
        for item, issue, ref in sources:
            excerpt = ref.get('excerpt') or ''
            for start in range(0, max(1,len(excerpt)), 30000):
                source_sheet.append([text_cell(v) for v in [item['record_label'], issue['issue_id'],
                    ref.get('document_name') or ref.get('source_kind'), ref.get('page_no'),
                    ref.get('original_page_url'), excerpt[start:start+30000], state_label(ref.get('record_evidence_status'))]])
                if ref.get('original_page_url'): source_sheet.cell(source_sheet.max_row,5).hyperlink = ref['original_page_url']
    manual = [(item, issue) for item in projection['items'] for issue in item['issues']
        if issue.get('evidence_floor_verdict') == '需人工']
    if manual:
        sheet = book.create_sheet('待人工问题')
        append_row(sheet, ['病历', '问题点', '推理链路', '待核原因', '建议动作', '已保留出处'])
        for item, issue in manual:
            append_row(sheet, [item['record_label'], issue.get('problem'), issue.get('reasoning'),
                '；'.join(issue.get('evidence_floor_reasons') or []) or '部分出处不足，需人工核对',
                issue.get('recommendation'), '\n'.join(ref.get('excerpt') or '' for ref in issue.get('original_sources') or [])])
    append_audit_scope(book, projection, technical=technical)
    from app.services.batch_export_presentation import append_check_completion
    append_check_completion(book, projection)
    return finish_workbook(book)


def export_batch(conn, run_id, *, user_id, role=None):
    from app.services.batch_check_service import authorized_parent, require_preparation_ready
    from app.services.patient_record_run_context import load_user
    from app.services.skill_result_view_service import batch_rows
    _, marker = authorized_parent(conn, run_id, user_id, lock=False)
    require_preparation_ready(marker)
    projection = summary(conn, run_id, user_id=user_id)
    role = role if role is not None else load_user(conn, user_id).role
    rows, _ = batch_rows(conn, run_id, user_id=user_id, role=role)
    if projection.get('decision_projection') is not None:
        from app.services.decision_result_presentation import decision_xlsx, batch_rules
        return decision_xlsx(rows, rules=batch_rules(conn, run_id, rows, required=True))
    from app.services.result_item_review_service import with_export_reviews
    return with_export_reviews(workbook_bytes(projection, technical=role == 'admin'), conn, run_id, user_id=user_id, role=role, rows=rows)
