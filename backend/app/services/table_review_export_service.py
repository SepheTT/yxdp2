"""Workbook consumes precisely the same live-authorized projection as the UI."""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from app.services.batch_check_export_service import text_cell
from app.services.table_review_projection import COUNT_LABELS
from app.services.table_review_service import summary

STATUS_LABELS = {'skipped': '无PPI跳过', 'technical_failures': '技术失败', 'pending': '待处理',
                 '合理': '合理', '不合理': '不合理', '需人工': '需人工'}


def workbook_bytes(projection):
    if projection.get('kind')=='user_table_review/v1':
        return user_workbook_bytes(projection)
    book = Workbook()
    records = book.active
    records.title = '逐处方'
    def append(sheet, values):
        sheet.append([text_cell(v) for v in values])
    append(records, ['序号', '处方号', '科室', '医生工号', '诊断', '状态', '药师审核', '药品行数',
        'PPI行数', '原因与缺口', '技术错误', '尝试次数', '逻辑判断次数', 'HTTP尝试', '输入token', '输出token', '耗时ms'])
    details = book.create_sheet('检查明细')
    append(details, ['序号', '处方号', '检查类型', '初评', '可判性', '理由', '建议动作', '缺口', '指南出处及原文', '指南依据状态'])
    drugs = book.create_sheet('药品明细')
    append(drugs, ['序号', '处方号', '原行', '药名', '规格', '数量', '剂量', '频次', '途径', 'PPI', '供药天数', '计算式或缺口'])
    for item in projection['items']:
        fields, checks, cost = item['fields'], item['checks'], item['cost']
        append(records, [item['item_index'] + 1, fields.get('prescription_id', ''), fields.get('department', ''),
            fields.get('doctor_id', ''), fields.get('diagnoses', ''), STATUS_LABELS[item['status']], '待药师审核',
            len(item['medications']), sum(m['drug_identity']['class'] == 'PPI' for m in item['medications']),
            '\n'.join(c['reason'] for c in checks) + '\n' + '\n'.join(g['reason'] for g in item['gaps']),
            item['error_code'], item['attempt'], *[cost.get(k) for k in
                ('logical_calls', 'http_attempts', 'prompt_tokens', 'completion_tokens', 'duration_ms')]])
        for check in checks:
            basis = '\n\n'.join(f"{b['document_name']} 第{b['page_no']}页 [{b['document_id']}] {b['source_ref']}\n{b['quote']}" for b in check['basis'])
            append(details, [item['item_index'] + 1, fields.get('prescription_id', ''), check.get('title', check['issue_type']),
                check['verdict'], check['assessability'], check['reason'], check['recommendation'],
                '\n'.join(check.get('gap_reasons', [])), basis, check.get('basis_status', '已引用指南' if check['basis'] else '未引用指南')])
        for med in item['medications']:
            f, supply = med['fields'], med['supply_days']
            append(drugs, [item['item_index'] + 1, fields.get('prescription_id', ''), med['row'],
                *[f.get(k, '') for k in ('raw_name', 'specification', 'quantity', 'dose', 'frequency', 'route')],
                '是' if med['drug_identity']['class'] == 'PPI' else '否', supply.get('days'),
                supply.get('formula') or supply.get('reason')])
    totals = book.create_sheet('统计')
    append(totals, ['分组', '统计项', *['数量' if k == 'total' else COUNT_LABELS[k] for k in
        ('total', 'ppi_prescriptions', 'skipped', '合理', '不合理', '需人工', 'technical_failures', 'pending')]])
    for key, value in projection['counts'].items():
        append(totals, ['总体', COUNT_LABELS[key], value])
    for name, key in [('科室', 'by_department'), ('医生工号', 'by_doctor')]:
        for group in projection[key]:
            append(totals, [name, group['label'], *[group[k] for k in
                ('total', 'ppi_prescriptions', 'skipped', '合理', '不合理', '需人工', 'technical_failures', 'pending')]])
    for group in projection['by_issue_type']:
        append(totals, ['问题类型（受影响处方数，含需人工）', group['label'], group['prescriptions']])
    return finish_workbook(book)


def finish_workbook(book):
    for sheet in book:
        sheet.freeze_panes = 'A2'
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]: cell.font = Font(bold=True)
        for row in sheet:
            for cell in row:
                if isinstance(cell.value, str): cell.data_type = 's'
                cell.alignment = Alignment(wrap_text=True, vertical='top')
        for column in sheet.columns: sheet.column_dimensions[column[0].column_letter].width = 24
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def export_table(conn, run_id, *, user_id):
    return workbook_bytes(summary(conn, run_id, user_id=user_id))


def user_workbook_bytes(projection):
    import json
    book=Workbook(); records=book.active; records.title='逐对象'
    def value(v): return json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v
    def append(sheet,values): sheet.append([text_cell(value(v)) for v in values])
    append(records,['序号','分组键','原行','状态','技术错误','子运行','审核能力版本'])
    details=book.create_sheet('结论明细')
    fields=sorted({k for i in projection['items'] for f in (i.get('result') or {}).get('findings',[]) for k in f})
    append(details,['对象序号',*fields])
    audit=book.create_sheet('工具与引用'); append(audit,['对象序号','工具调用','真实交付','子运行与来源回执'])
    for i in projection['items']:
        child=i.get('child_run') or {}
        append(records,[i['item_index']+1,i.get('group_key'),i['row_indices'],i['status'],i.get('error_code'),child.get('run_id'),child.get('skill_version_id')])
        for f in (i.get('result') or {}).get('findings',[]): append(details,[i['item_index']+1,*[f.get(k) for k in fields]])
        append(audit,[i['item_index']+1,i.get('tool_calls',[]),i.get('deliveries',[]),child])
    totals=book.create_sheet('统计'); append(totals,['状态','数量'])
    for key,count in projection['counts'].items(): append(totals,[key,count])
    return finish_workbook(book)
