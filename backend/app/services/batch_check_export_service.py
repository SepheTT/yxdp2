"""XLSX of the same live, ACL-checked projection used by the business UI."""
from io import BytesIO

from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from app.services.batch_check_service import summary


STATUS_LABELS = {'success': '成功', 'partial': '部分完成', 'not_completed': '未完成检查',
                 'not_applicable': '无相关用药/不适用（检查已完成）', 'failed': '失败', 'not_run': '未运行'}


EXCEL_CELL_LIMIT = 32767
TRUNCATED_NOTE = '……（内容过长已截断，完整内容见运行详情）'


def text_cell(value):
    if not isinstance(value, str):
        return value
    # Include leading whitespace/control characters; force text as well as escaping.
    if value.lstrip().startswith(('=', '+', '-', '@')) or value.startswith(('\t', '\r', '\n')):
        value = "'" + value
    if len(value) > EXCEL_CELL_LIMIT:
        # Soft limit: one oversized cell must not block the whole export.
        value = value[:EXCEL_CELL_LIMIT - len(TRUNCATED_NOTE)] + TRUNCATED_NOTE
    return value


def workbook_bytes(projection):
    book = Workbook()
    records = book.active
    records.title = '逐份汇总'
    records.append(['序号', '就诊', '入院日期', '医院', '状态', '执行状态', '子报告链接',
        '问题提示数', '阻断问题数', '未检查数', '台账状态', '范围是否确定', '病历引用状态',
        '依据状态', '药师审核状态', '安全原因', '问题点', '触发条件', '推理链路', '建议动作', '不适用条目数', '未见可疑条目数', '需人工确认药物类别条目数', '摘要说明（不计问题）'])
    for item in projection['items']:
        def issue_text(key):
            return '\n\n'.join(f"{i['issue_id']} [{i['record_evidence_status']} / {i['basis_status']}]\n{i.get(key) or ''}"
                               for i in item['issues'])
        values = [item['item_index'] + 1, item['record_label'], (item.get('record_identity') or {}).get('admission_date'), (item.get('record_identity') or {}).get('hospital'),
            STATUS_LABELS[item['status']], item['execution_status'], item['report_url'],
            item['issue_count'], item['blocked_issue_count'],
            '不适用' if item['ledger_status'] == 'not_applicable' else item['not_checked_count'],
            item['ledger_status'], {True: '是', False: '范围未全确定', None: '未知'}[item['expected_complete']],
            item['record_evidence_status'], item['basis_status'], item['clinical_review_status'], item['safe_reason'],
            *[issue_text(key) for key in ('problem', 'trigger', 'reasoning', 'recommendation')],
            item.get('not_applicable_count'), item.get('checked_ok_count'), item.get('class_confirmation_count'),
            '\n\n'.join(item.get('summary_notes', []))]
        records.append([text_cell(v) for v in values])
    totals = book.create_sheet('总体计数')
    totals.append(['统计项', '数量'])
    labels = {**STATUS_LABELS, 'total': '提交份数', 'records_with_issues': '含问题提示的就诊数',
        'issue_count': '问题提示总数', 'blocked_issue_count': '阻断问题总数', 'not_checked_count': '已知未检查条目数',
        'not_applicable_count': '不适用条目数', 'checked_ok_count': '未见可疑条目数',
        'class_confirmation_count': '需人工确认药物类别条目数',
        'ledger_not_applicable': '台账不适用份数', 'counts_unknown': '问题数未知份数', 'scope_undetermined': '范围未全确定份数'}
    for key, value in projection['counts'].items():
        totals.append([labels[key], value])
    totals.append(['批次状态', projection['status']])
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
                    ref.get('original_page_url'), excerpt[start:start+30000], ref.get('record_evidence_status')]])
                if ref.get('original_page_url'): source_sheet.cell(source_sheet.max_row,5).hyperlink = ref['original_page_url']
    for sheet in book:
        sheet.freeze_panes = 'A2'
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for row in sheet:
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = 's'
                cell.alignment = Alignment(wrap_text=True, vertical='top')
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = 24
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def export_batch(conn, run_id, *, user_id):
    return workbook_bytes(summary(conn, run_id, user_id=user_id))
