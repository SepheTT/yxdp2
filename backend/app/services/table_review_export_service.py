"""Workbook consumes precisely the same live-authorized projection as the UI."""
from io import BytesIO
import json
import re
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from app.services.batch_export_presentation import (text_cell, finish_workbook, append_audit_scope, append_row,
    readable_value as _readable_value, source_location as _source_location, tool_returns as _tool_returns, USER_TOOL_LABELS)
from app.services.table_review_projection import COUNT_LABELS
from app.services.table_review_service import summary
from app.services.evidence_floor_service import REASONS

STATUS_LABELS = {'skipped': '无PPI跳过', 'technical_failures': '技术失败', 'pending': '待处理',
                 '合理': '合理', '不合理': '不合理', '需人工': '需人工'}


def workbook_bytes(projection):
    if projection.get('schema_version') == 'check_items/v1':
        return check_items_workbook_bytes(projection)
    if 'columns' in projection and 'rows' in projection:
        return structured_workbook_bytes(projection)
    if projection.get('kind')=='user_table_review/v1':
        return user_workbook_bytes(projection)
    book = Workbook()
    records = book.active
    records.title = '逐处方'
    def append(sheet, values):
        append_row(sheet, values)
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
    append_audit_scope(book, projection)
    append_completion_sheet(book,projection)
    return finish_workbook(book)


def export_table(conn, run_id, *, user_id):
    return workbook_bytes(summary(conn, run_id, user_id=user_id))


def structured_workbook_bytes(table):
    """Only host-qualified rows; preserve requested Chinese column order."""
    book = Workbook()
    sheet = book.active
    sheet.title = '整理结果'
    append_row(sheet, [*table['columns'], '依据', '依据核对', '需人工原因', *(['来源段','子运行'] if table.get('sections') else [])])
    for row in table['rows']:
        append_row(sheet, [*[row['cells'].get(c) for c in table['columns']],
            _basis_text(row['basis']), row['status'], '\n'.join(row['review_reasons']),
            *([', '.join(o['item_key'] for o in row.get('origins',[])), ', '.join(o['child_run_id'] for o in row.get('origins',[]))] if table.get('sections') else [])])
    if table.get('completion'):
        completion = table['completion']
        status = book.create_sheet('整理状态')
        append_row(status, ['整理状态', '已保存行数', '最后已核对依据页', '说明'])
        append_row(status, ['未完成，需人工' if completion['status'] != 'complete' else '已完成整理',
            completion['row_count'], completion['last_basis_page_no'], completion['notice']])
    if table.get('sections'):
        segments=book.create_sheet('逐段完成')
        append_row(segments,['来源段','章节','页段','状态','行数','原因与缺口','子运行','尝试','修复原子运行','补读交付'])
        for segment in table['sections']:
            append_row(segments,[segment['item_key'],' / '.join(segment['section_path']),str(segment['pages']),
                segment['status'],segment['row_count'],str(segment.get('reason') or '')+' '+','.join(segment['gaps'])
                + ('；需人工核对单元：'+json.dumps(segment['gap_units'],ensure_ascii=False) if segment.get('gap_units') else ''),
                segment.get('child_run_id'),segment.get('attempt'),(segment.get('repair_of') or {}).get('child_run_id'),
                json.dumps(segment.get('supplemental_deliveries',[]),ensure_ascii=False)])
    if table.get('reading_progress'):
        coverage = book.create_sheet('阅读范围')
        append_row(coverage, ['资料', '起始页', '最后交付页', '下一页', '阅读状态'])
        for progress in table['reading_progress']:
            append_row(coverage, [progress['document_name'], progress['start_page_no'],
                progress['last_delivered_page_no'], progress['next_page_no'], progress['notice']])
    return finish_workbook(book)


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
FINDING_FIELDS = {'check_label', 'verdict', 'reason', 'basis', 'basis_status', 'gap_reasons',
                  'review_reasons', 'rejected_citations',
                  # Platform evidence-floor bookkeeping, never user result columns.
                  'conclusion', 'derived_from', 'floor_verdict', 'require', 'child_run_id',
                  'reason_classification', 'source', 'requirement', 'business_verdict'}


def _manual_reasons(finding):
    reasons = [USER_REASONS.get(code, f'需人工核实：{code}') for code in finding.get('gap_reasons', [])]
    reasons.extend(finding.get('review_reasons') or [])
    if not reasons and finding.get('verdict') == '需人工':
        reasons.append('审核结果要求人工确认。')
    return '\n'.join(dict.fromkeys(reasons))


def _basis_text(basis):
    return '\n'.join(
        f"第{b['row']}行 {b['column_name']}：{_readable_value(b.get('value'))}"
        if b.get('kind') == 'record' else
        f"{b.get('document_name','')} 第{b.get('row','?')}行：{b.get('quote') or ''}"
        if b.get('kind') == 'table_object' else f"{_source_location(b)}：{b.get('quote') or ''}"
        for b in basis)


def _basis_check(basis):
    # These are persisted provenance checks, not an endorsement of the judgement.
    labels = ['已核对对象原文' if b.get('kind') in ('record','table_object') else '已核对资料原文' for b in basis]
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


def user_workbook_bytes(projection):
    book = Workbook()
    records = book.active
    records.title = '逐对象'
    def append(sheet, values):
        append_row(sheet, values)
    append(records, ['序号', '分组键', '原行', '对象内容', '状态', '总体结论', '需人工原因',
                     '结论条数', '技术错误', '子运行', '审核能力版本', '附注（不参与总体结论）'])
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
                         len(findings), item.get('error_code'), child.get('run_id'), child.get('skill_version_id'),
                         '\n'.join(n.get('text', '') for n in result.get('summary_notes', []))])
        for finding in ([] if result.get('check_items_report') else findings):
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
    for item in projection['items']:
        report = (item.get('result') or {}).get('check_items_report')
        if report:
            append_check_items_sheets(book, report, prefix=str(item['item_index']+1)+'-',record_label=str(item.get('group_key') or item['item_key']))
    append_audit_scope(book, projection)
    append_completion_sheet(book,projection)
    return finish_workbook(book)


def append_completion_sheet(book,projection):
    completion=projection.get('completion')
    if not completion:
        return
    sheet=book.create_sheet('总体完成度',0)
    append_row(sheet,[completion['notice']])
    append_row(sheet,['对象','检查项','完成状态','未完成原因'])
    labels={'done':'已完成','manual_required':'需人工','not_checked':'未检查'}
    for item in completion['items']:
        append_row(sheet,[item['object_id'],item['label'],labels[item['status']],item['reason']])


def append_check_items_sheets(book, report, *, prefix='', record_label=''):
    from app.services.check_items_contract import LABELS
    from app.services.runtime_limits import completion_summary, stop_label
    table = report.get('table_review_contract') == 'frozen_table_items_v1'
    local = bool(report.get('coverage_snapshot', {}).get('local_rule_snapshot'))
    sheet = book.create_sheet(prefix+'逐项明细')
    append_row(sheet,['表格对象' if table else '就诊','对象 / 条目' if table else '药品 / 条目','分区','检查项','结论状态','结论','待核原判断','原因','建议动作','对象依据','规范依据','依据核对','缺口','药师审核'])
    sources=book.create_sheet(prefix+'原文依据')
    append_row(sources,['表格对象' if table else '就诊','对象 / 条目' if table else '药品 / 条目','检查项','依据角色','文档','物理页','单元','起点','终点','原文','原页','识别质量'])
    if local:
        sheet.cell(1,15,'本院规则依据')
        sources.cell(1,13,'规则ID'); sources.cell(1,14,'技能版本')
    for item in report['items']:
        append_row(sheet,[record_label,item['object_name'],item.get('object_source_role'),item['check_label'],LABELS[item['conclusion_code']],
            item['conclusion'],item.get('proposed_conclusion'),item['reason'],item['recommendation'],
            item['basis_status']['object_original'],item['basis_status']['reference_original'],item['evidence_floor_verdict'],
            '\n'.join(item.get('review_reasons',item['gap_reasons'])),'待药师审核'] + ([item['basis_status'].get('local_rule_original','not_required')] if local else []))
        for source in item['basis']:
            for offset in range(0,max(1,len(source['quote'])),30000):
                append_row(sources,[record_label,item['object_name'],item['check_label'],
                    ('本院规则原文' if source['role']=='local_rule_original' else '对象原文' if source['role']=='object_original' else '指南·说明书原文') if local else
                    ('表格对象原文' if table else '病历对象原文') if source['role']=='object_original' else '规范资料原文',source.get('document_name'),None if source['role']=='local_rule_original' else source.get('page_no'),
                    source.get('unit_id'),source.get('start'),source.get('end'),source['quote'][offset:offset+30000],source.get('original_page_url'),
                    json.dumps({k:source.get(k) for k in ('quality','recognition','physical_spans','location') if source.get(k) is not None},ensure_ascii=False)] + ([source.get('rule_id'),source.get('skill_version_id')] if local else []))
    state=book.create_sheet(prefix+'检查状态')
    append_row(state,['就诊','完成状态','应答组合','已交代组合','已核对组合','模型提交组合','宿主补缺组合','停止原因','药师审核'])
    c=report['completion']
    if report.get('object_scope'):
        scope=book.create_sheet(prefix+'范围外对象清单',0)
        append_row(scope,['对象','对象原文','定位','用户范围条款','理由','覆盖检查项','药师审核'])
        for d in report['object_scope']['decisions']:
            if d['decision']=='out_of_scope':
                for b in d['items'][0]['basis']:
                    append_row(scope,[str(report['object_scope']['decisions'].index(d)+1)+' · '+d['items'][0]['object_name'],b['quote'],f"{b.get('page_no')} / {b.get('unit_id')} / {b.get('start')}–{b.get('end')}",
                        d['scope_quote'],d['reason'],'、'.join(d['check_ids']),'待药师审核'])
        usage=report['object_scope'].get('call_usage')
        if usage:
            append_row(scope,['范围调用',usage['http_attempts'],'累计已知输入',usage['prompt_tokens'],'未知用量次数',usage['unknown_usage_attempts']])
        append_row(state,['范围已核对',c.get('scope_checked_pairs',0),'检查已执行',c.get('assessed_pairs',0),report.get('overall_verdict')])
    overview=book.create_sheet(prefix+'完成度', 0)
    if report.get('object_scope'):
        append_row(overview,[report.get('overall_verdict') or '范围判断待药师核对'])
    append_row(overview,[completion_summary(report)])
    append_row(overview,['对象','检查项','完成状态','未完成原因'])
    for item in report['items']:
        completion_state = item.get('completion_state') or ('not_checked' if item['conclusion_code']=='not_checked' else 'manual_required' if item['conclusion_code']=='manual_required' else 'done')
        append_row(overview,[item['object_name'],item['check_label'],{'done':'已完成','manual_required':'需人工','not_checked':'未检查'}[completion_state],item['reason'] if completion_state!='done' else ''])
    append_row(state,[record_label,*[c[k] for k in ('status','expected_pairs','addressed_pairs','resolved_pairs','model_submitted_pairs','host_missing_pairs','stop_reason')],'待药师审核'])


def check_items_workbook_bytes(report):
    book=Workbook();book.remove(book.active)
    append_check_items_sheets(book,report)
    return finish_workbook(book)
