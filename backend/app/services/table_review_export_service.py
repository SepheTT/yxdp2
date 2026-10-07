"""Workbook consumes precisely the same live-authorized projection as the UI."""
from io import BytesIO
import json
import re
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from app.services.batch_check_export_service import text_cell
from app.services.table_review_projection import COUNT_LABELS
from app.services.table_review_service import summary
from app.services.evidence_floor_service import REASONS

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


USER_STATUS_LABELS = {'total': '总数', 'technical_failures': '失败', 'pending': '待处理',
                      'running': '审核中', 'failed': '失败', 'success': '完成',
                      '合理': '合理', '不合理': '不合理', '需人工': '需人工'}
USER_REASONS = {
    **REASONS,
    'verdict_unknown': '结论无法识别，需人工确认。',
    'input_gap': '审核对象的输入字段存在缺口，需人工补充或确认。',
    'conclusion_missing_or_ambiguous': '总体结论缺失或不明确，需人工确认。',
    'child_run_failed': '审核能力运行未成功，需人工确认。',
    'quote_not_delivered': '引用原文未在本次对象审核中真实返回。',
    'child_quote_not_delivered': '引用原文未在本次审核能力运行中真实返回。',
    'child_visible_citation_rejected': REASONS['citation_rejected'],
    'child_source_ref_unknown': '引用编号不属于本次审核能力返回的资料。',
    'child_receipt_invalid': '资料来源回执无法核实。',
    'child_grounding_invalid': '资料引用记录无法核实。',
    'child_citation_rejected': REASONS['citation_rejected'],
}
USER_TOOL_LABELS = {'search_skill_kb': '知识库检索', 'compute_supply_days': '供药天数计算',
                    'read_uploaded_file': '读取上传文件', 'read_document': '读取资料'}
FINDING_FIELDS = {'check_label', 'verdict', 'reason', 'basis', 'basis_status', 'gap_reasons',
                  'review_reasons', 'rejected_citations'}


def _readable_value(value):
    if value is None:
        return ''
    if isinstance(value, dict):
        return '\n'.join(f'{key}：{_readable_value(v)}' for key, v in value.items())
    if isinstance(value, (list, tuple)):
        return '\n'.join(_readable_value(v) for v in value)
    return str(value)


def _manual_reasons(finding):
    reasons = [USER_REASONS.get(code, f'需人工核实：{code}') for code in finding.get('gap_reasons', [])]
    reasons.extend(finding.get('review_reasons') or [])
    if not reasons and finding.get('verdict') == '需人工':
        reasons.append('审核结果要求人工确认。')
    return '\n'.join(dict.fromkeys(reasons))


def _source_location(source):
    title = source.get('document_name') or source.get('doc_title') or '资料名称未记录'
    page = source.get('page_no')
    return f'《{title}》' + (f'第{page}页' if page is not None else '（页码未记录）')


def _basis_text(basis):
    return '\n'.join(
        f"第{b['row']}行 {b['column_name']}：{_readable_value(b.get('value'))}"
        if b.get('kind') == 'record' else f"{_source_location(b)}：{b.get('quote') or ''}"
        for b in basis)


def _basis_check(basis):
    # These are persisted provenance checks, not an endorsement of the judgement.
    labels = ['已核对对象原文' if b.get('kind') == 'record' else '已核对资料原文' for b in basis]
    return '\n'.join(dict.fromkeys(labels)) if labels else '无可核对依据'


def _rejected_text(rejected):
    lines = []
    for citation in rejected:
        location = _source_location(citation) if citation.get('document_name') or citation.get('doc_title') else ''
        if citation.get('source_ref'):
            location += f" 引用编号：{citation['source_ref']}"
        reason = USER_REASONS.get(citation.get('reason'), REASONS['citation_rejected'])
        lines.append(f'{location}：{reason}' if location else reason)
    return '\n'.join(lines)


def _tool_returns(call):
    """Never assign all child receipts to each search or count partial previews."""
    if isinstance(call.get('returned_hits'), list):
        hits = call['returned_hits']
        return len(hits), '\n'.join(dict.fromkeys(_source_location(h) for h in hits))
    preview = call.get('result_preview')
    payload = call.get('result')
    if isinstance(preview, str):
        try:
            payload = json.loads(preview)
        except ValueError:
            # The runtime stores only 800 characters of preview. Recover only
            # complete title/page tokens; they do not prove the total count.
            locations = []
            for match in re.finditer(r'"(?:doc_title|document_name)"\s*:\s*("(?:\\.|[^"\\])*")\s*,\s*"page_no"\s*:\s*(\d+|null)(?=\s*[,}])', preview):
                locations.append(_source_location({'document_name': json.loads(match[1]),
                                                   'page_no': json.loads(match[2])}))
            note = '（仅显示已记录的资料，完整结果见运行详情）'
            return '未完整记录', '\n'.join([*dict.fromkeys(locations), note])
    if isinstance(payload, dict):
        hits = payload.get('results')
        if isinstance(hits, list):
            return payload.get('total', len(hits)), '\n'.join(dict.fromkeys(_source_location(h) for h in hits))
    return '未记录', '未记录（完整结果见运行详情）'


def user_workbook_bytes(projection):
    book = Workbook()
    records = book.active
    records.title = '逐对象'
    def append(sheet, values):
        sheet.append([text_cell(_readable_value(v) if isinstance(v, (dict, list, tuple)) else v) for v in values])
    append(records, ['序号', '分组键', '原行', '对象内容', '状态', '总体结论', '需人工原因',
                     '结论条数', '技术错误', '子运行', '审核能力版本'])
    details = book.create_sheet('结论明细')
    # Keep user-requested result fields; only platform contract keys are renamed.
    fields = sorted({k for i in projection['items'] for f in (i.get('result') or {}).get('findings', [])
                     for k in f if k not in FINDING_FIELDS})
    append(details, ['对象序号', '检查项', '结论', '理由', '依据', '依据核对', '需人工原因', '被拒引用', *fields])
    audit = book.create_sheet('工具与引用')
    append(audit, ['对象序号', '工具', '查询内容', '返回条数', '返回的资料标题与页码'])
    for item in projection['items']:
        index = item['item_index'] + 1
        child = item.get('child_run') or {}
        result = item.get('result') or {}
        findings = result.get('findings', [])
        content = '\n'.join(f"第{row['row']}行\n{_readable_value(row['fields'])}" for row in item.get('rows', []))
        manual = '\n'.join(dict.fromkeys(reason for f in findings for reason in _manual_reasons(f).splitlines()))
        if result.get('verdict') == '需人工' and not manual:
            manual = '审核结果要求人工确认。'
        append(records, [index, item.get('group_key'), '、'.join(map(str, item['row_indices'])), content,
                         USER_STATUS_LABELS.get(item['status'], item['status']), result.get('verdict'), manual,
                         len(findings), item.get('error_code'), child.get('run_id'), child.get('skill_version_id')])
        for finding in findings:
            basis = finding.get('basis') or []
            append(details, [index, finding.get('check_label'), finding.get('verdict'), finding.get('reason'),
                             _basis_text(basis), _basis_check(basis), _manual_reasons(finding),
                             _rejected_text(finding.get('rejected_citations') or []), *[finding.get(k) for k in fields]])
        for call in item.get('tool_calls', []):
            args = call.get('args') or {}
            query = call.get('query') or args.get('query') or _readable_value(args)
            count, sources = _tool_returns(call)
            tool = call.get('tool') or '工具名称未记录'
            append(audit, [index, USER_TOOL_LABELS.get(tool, tool), query, count, sources])
    totals = book.create_sheet('统计')
    append(totals, ['状态', '数量'])
    for key, count in projection['counts'].items():
        append(totals, [USER_STATUS_LABELS.get(key, key), count])
    return finish_workbook(book)
