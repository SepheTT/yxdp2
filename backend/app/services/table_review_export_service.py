"""Workbook consumes precisely the same live-authorized projection as the UI."""
from io import BytesIO
import json
import re
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from app.services.batch_export_presentation import (text_cell, finish_workbook, append_audit_scope, append_row,
    readable_value as _readable_value, source_location as _source_location, tool_returns as _tool_returns, USER_TOOL_LABELS, state_label)
from app.services.table_review_service import summary
from app.services.evidence_floor_service import REASONS

def workbook_bytes(projection, *, technical=True):
    if projection.get('schema_version') == 'check_runner/v1' and projection.get('kind') == 'object':
        from app.services.user_table_review_export_service import render_check_runner_workbook
        ref = projection['binding']['table_ref']
        return render_check_runner_workbook(dict(items=[dict(item_index=0, item_key=ref['item_key'],
            group_key=projection['group']['label'], row_indices=ref['row_indices'],
            execution_status='failed' if projection['completion']['technical_incomplete'] else 'success',
            result=dict(verdict=projection['verdict'], check_runner_report=projection))]))
    if projection.get('schema_version') == 'check_items/v1':
        return check_items_workbook_bytes(projection, technical=technical)
    if 'columns' in projection and 'rows' in projection:
        return structured_workbook_bytes(projection)
    if projection.get('kind')=='user_table_review/v1':
        return user_workbook_bytes(projection, technical=technical)
    raise ValueError('table_review_projection_invalid')


def export_table(conn, run_id, *, user_id, item_indices=None):
    from app.services.patient_record_run_context import load_user
    from app.services.table_review_service import authorize
    _, marker = authorize(conn, run_id, user_id)
    if marker.get('batch_execution_settings'):
        from app.services.check_items_batch_report import table_summary, workbook
        return workbook(table_summary(conn, run_id, user_id=user_id, item_indices=item_indices, blueprint_display=True))
    return workbook_bytes(summary(conn, run_id, user_id=user_id), technical=load_user(conn, user_id).role == 'admin')


def _section_state(segment):
    labels = {'complete': '有行完成', 'no_entries_declared': '无条目（模型声明）',
              'partial': '部分完成', 'failed': '失败', 'pending': '待处理', 'running': '处理中'}
    state = labels.get(segment['status'], segment['status'])
    if segment.get('entry_status') == 'no_entries_declared' and segment['status'] != 'no_entries_declared':
        state = '无条目（可读范围；模型声明）'
    return state + ('；需人工核对' if segment.get('needs_manual') else '')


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
        if 'sections' in table:
            # Sectioned document results are checks with a section denominator.
            from app.services.runtime_limit_visibility import safe_derive as derive
            from app.services.skill_result_view_service import completion_explanation
            derived = derive(table)
            append_row(status, [derived['label'] if derived else completion['status'],
                completion['row_count'], completion['last_basis_page_no'], completion_explanation(derived)])
        else:
            append_row(status, ['未完成，需人工' if completion['status'] != 'complete' else '已完成整理',
                completion['row_count'], completion['last_basis_page_no'], completion['notice']])
    if table.get('sections'):
        segments=book.create_sheet('逐段完成')
        append_row(segments,['来源段','章节','页段','状态','行数','原因与缺口','子运行','尝试','修复原子运行','补读交付','按投影策略排除的单元','来源文档'])
        for segment in table['sections']:
            gaps = '\n'.join(f"{u.get('unit_id') or u.get('chunk_id') or '未知单元'}（第{u.get('page_no') or '?'}页）："
                + (u.get('excerpt') or '原文片段不可用，须打开原文核对') for u in segment.get('gap_units', []))
            append_row(segments,[f"第{segment.get('section_index', '?')}段 · {segment.get('document_name') or segment.get('document_id') or ''} · {segment['item_key']}",' / '.join(segment['section_path']),str(segment['pages']),
                _section_state(segment),segment['row_count'],str(segment.get('notice') or segment.get('reason') or '')+' '+','.join(segment['gaps'])
                + ('；无条目说明：'+segment['no_entries_reason'] if segment.get('no_entries_reason') else '')
                + ('；需人工核对单元：\n'+gaps if gaps else ''),
                segment.get('child_run_id'),segment.get('attempt'),(segment.get('repair_of') or {}).get('child_run_id'),
                json.dumps(segment.get('supplemental_deliveries',[]),ensure_ascii=False),
                json.dumps(segment.get('excluded_units',[]),ensure_ascii=False),
                segment.get('document_name') or segment.get('document_id') or ''])
    if selection := table.get('selection_coverage'):
        coverage = book.create_sheet('试跑选段')
        append_row(coverage, ['本次选段', '材料全部段数'])
        append_row(coverage, [selection['selected'], selection['available']])
    if table.get('page_gaps'):
        uncovered = book.create_sheet('不可读原文')
        append_row(uncovered, ['资料', '物理页', '说明'])
        for gap in table['page_gaps']:
            append_row(uncovered, [gap['document_name'], gap['page_no'], gap['notice']])
    if table.get('reading_progress'):
        coverage = book.create_sheet('阅读范围')
        append_row(coverage, ['资料', '起始页', '最后交付页', '下一页', '阅读状态'])
        for progress in table['reading_progress']:
            append_row(coverage, [progress['document_name'], progress['start_page_no'],
                progress['last_delivered_page_no'], progress['next_page_no'], progress['notice']])
    return finish_workbook(book)


def document_section_word_bytes(table):
    from docx import Document

    doc = Document()
    doc.add_heading('整理结果', 0)
    if selection := table.get('selection_coverage'):
        doc.add_paragraph(f"本次试跑选了 {selection['selected']} 段，材料共 {selection['available']} 段。")
    for index, row in enumerate(table['rows'], 1):
        doc.add_heading(f'第 {index} 行', level=2)
        for column in table['columns']:
            value = row['cells'].get(column)
            doc.add_paragraph(f"{column}：{'' if value is None else value}")
        if row['basis']:
            doc.add_paragraph(_basis_text(row['basis']))
        doc.add_paragraph('依据核对：' + row['status'])
        for reason in row['review_reasons']:
            doc.add_paragraph(reason)
    doc.add_heading('逐段完成清单', level=1)
    for segment in table['sections']:
        location = ' / '.join(segment['section_path']) or '页段'
        pages = '、'.join(map(str, segment['pages']))
        name = segment.get('document_name') or segment.get('document_id')
        heading = ' · '.join(filter(None, (f"第 {segment['section_index']} 段", name, location, pages)))
        doc.add_heading(heading, level=2)
        doc.add_paragraph(f"{_section_state(segment)} · 已保存 {segment['row_count']} 行")
        for key in ('notice', 'no_entries_reason'):
            if segment.get(key):
                doc.add_paragraph(segment[key])
        for unit in segment.get('gap_units', []):
            doc.add_paragraph(f"第 {unit.get('page_no') or '?'} 页 · "
                + (unit.get('excerpt') or '原文片段不可用，须打开原文核对'))
    for gap in table.get('page_gaps', []):
        doc.add_paragraph(gap['notice'])
    if completion := table.get('completion'):
        doc.add_paragraph(completion['notice'])
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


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


def user_workbook_bytes(projection, *, technical=True):
    from app.services.user_table_review_export_service import render_workbook
    return render_workbook(projection, technical=technical)


def append_completion_sheet(book,projection):
    completion=projection.get('completion')
    if not completion:
        return
    sheet=book.create_sheet('总体完成度',0)
    append_row(sheet,[completion['notice']])
    append_row(sheet,['对象','检查项','完成状态','需人工/未检查原因'])
    labels={'done':'已完成','manual_required':'需人工','not_checked':'未检查'}
    for item in completion['items']:
        append_row(sheet,[item['object_id'],item['label'],labels[item['status']],item['reason']])


def append_check_items_sheets(book, report, *, prefix='', record_label='', technical=True):
    from app.services.result_display import object_label, reader_text
    from app.services.skill_result_view_service import without_rejected_packet_answers
    report = without_rejected_packet_answers(report)
    object_ids = list(dict.fromkeys(i['object_id'] for i in report['items']))
    for item in report['items']:
        item['object_name'] = object_label(item['object_name'], object_ids.index(item['object_id'])+1)
        for key in ('conclusion','proposed_conclusion','reason','recommendation'):
            if key in item:
                item[key] = reader_text(item[key])
    from app.services.check_items_contract import LABELS
    from app.services.runtime_limits import completion_summary, pending_reason, stop_label
    from app.services.runtime_limit_visibility import safe_derive as derive
    from app.services.skill_result_view_service import completion_explanation
    derived = report.get('result_completion') or derive({**report, 'schema_version':'check_items/v1'})
    table = report.get('table_review_contract') == 'frozen_table_items_v1'
    local = bool(report.get('coverage_snapshot', {}).get('local_rule_snapshot'))
    from app.services.skill_rule_basis_service import SKILL_RULE_BASES
    skill_policy = report.get('coverage_snapshot', {}).get('local_rule_snapshot', {}).get('skill_rule_basis') in SKILL_RULE_BASES
    sheet = book.create_sheet(prefix+'逐项明细')
    append_row(sheet,['表格对象' if table else '就诊','对象 / 条目' if table else '药品 / 条目','分区','检查项','结论状态','结论','待核原判断','原因','建议动作','对象依据','规范依据','依据核对','缺口','药师审核'])
    public_sources=book.create_sheet(prefix+'原文依据')
    append_row(public_sources,['对象','检查项','文档','物理页','原文','原页'])
    fixed_witnesses = any(basis.get('calculation_witnesses') for item in report['items']
                          for basis in item['basis'])
    if fixed_witnesses and not local:
        public_sources.cell(1,7,'来源位置')
    calculation = report.get('calculation_segments')
    calculation_sheet = None
    if calculation is not None:
        calculation_sheet = book.create_sheet(prefix+'计算结果')
        append_row(calculation_sheet, ['对象','检查项','项目','日期','计算值','单位','原文位置（系统内）'])
        _append_host_calculation(calculation_sheet, calculation, (report.get('coverage_snapshot') or {}).get('checks', []))
    sources=book.create_sheet(prefix+'技术详情') if technical else None
    if sources is not None:
        append_row(sources,['表格对象' if table else '就诊','对象 / 条目' if table else '药品 / 条目','检查项','依据角色','文档','物理页','单元','起点','终点','原文','原页','识别质量'])
    if local:
        sheet.cell(1,15,'技能规则依据' if skill_policy else '本院规则依据')
        if sources is not None:
            sources.cell(1,13,'规则ID'); sources.cell(1,14,'技能版本')
        for index, label in enumerate(('依据类型', '规则ID', '技能版本', '来源位置'), 7):
            public_sources.cell(1,index,label)
    for item in report['items']:
        append_row(sheet,[record_label,item['object_name'],state_label(item.get('object_source_role')),item['check_label'],LABELS[item['conclusion_code']],
            item['conclusion'],item.get('proposed_conclusion'),item['reason'],item['recommendation'],
            state_label(item['basis_status']['object_original']),state_label(item['basis_status']['reference_original']),state_label(item['evidence_floor_verdict']),
            '\n'.join(item.get('review_reasons',item['gap_reasons'])),'待药师审核'] + ([item['basis_status'].get('local_rule_original','not_required')] if local else []))
        originals = []
        for source in item['basis']:
            if source['role'] == 'calculation' and source.get('calculation_result') is not None:
                if calculation is None:
                    if calculation_sheet is None:
                        calculation_sheet = book.create_sheet(prefix+'计算结果')
                        append_row(calculation_sheet, ['对象','检查项','项目','日期','计算值','单位'])
                    _append_calculation_rows(calculation_sheet, item, source['calculation_result'])
                originals.extend(source.get('calculation_witnesses') or ())
            else:
                originals.append(source)
        for source in originals:
            rule_label = '技能规则原文' if source.get('rule_origin') == 'skill_check' else '本院规则原文'
            locator = source.get('source_locator') or {}
            source_position = (f"{locator['path']}:{locator['start']}–{locator['end']}" if locator else
                               f"{source['unit_id']}:{source['start']}–{source['end']}"
                               if fixed_witnesses and source.get('unit_id') and
                               source.get('start') is not None and source.get('end') is not None else None)
            for offset in range(0,max(1,len(source['quote'])),30000):
                append_row(public_sources,[item['object_name'],item['check_label'],source.get('document_name'),source.get('page_no'),source['quote'][offset:offset+30000],source.get('original_page_url')]
                    + ([rule_label if source['role']=='local_rule_original' else '对象原文' if source['role']=='object_original' else '规范资料原文',
                        source.get('rule_id'),source.get('skill_version_id'),source_position] if local else
                       [source_position] if fixed_witnesses else []))
                if sources is None:
                    continue
                append_row(sources,[record_label,item['object_name'],item['check_label'],
                    (rule_label if source['role']=='local_rule_original' else '对象原文' if source['role']=='object_original' else '指南·说明书原文') if local else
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
        if technical and usage:
            append_row(scope,['范围调用',usage['http_attempts'],'累计已知输入',usage['prompt_tokens'],'未知用量次数',usage['unknown_usage_attempts']])
        append_row(state,['范围已核对',c.get('scope_checked_pairs',0),'检查已执行',c.get('assessed_pairs',0),report.get('overall_verdict')])
    overview=book.create_sheet(prefix+'完成度', 0)
    append_row(overview, [completion_explanation(derived)])
    if report.get('object_scope'):
        append_row(overview,[report.get('overall_verdict') or '范围判断待药师核对'])
    append_row(overview,[completion_summary(report)])
    append_row(overview,['对象','检查项','完成状态','需人工/未检查原因'])
    for item in report['items']:
        completion_state = item.get('completion_state') or ('not_checked' if item['conclusion_code']=='not_checked' else 'manual_required' if item['conclusion_code']=='manual_required' else 'done')
        append_row(overview,[item['object_name'],item['check_label'],{'done':'已完成','manual_required':'需人工','not_checked':'未检查'}[completion_state],pending_reason(item) if completion_state!='done' else ''])
    append_row(state,[record_label,derived['label'] if derived else c.get('status'),*[c[k] for k in ('expected_pairs','addressed_pairs','resolved_pairs','model_submitted_pairs','host_missing_pairs','stop_reason')],'待药师审核'])


def _append_calculation_rows(sheet, item, result):
    label = [item['object_name'], item['check_label']]
    for day in result.get('dates') or []:
        occurrences = (result.get('occurrences_by_date') or {}).get(day)
        append_row(sheet, [*label, '日期记录', day, occurrences, '次' if occurrences is not None else None])
    for name, value in (result.get('items') or {}).items():
        append_row(sheet, [*label, name, None, value.get('value'), value.get('unit')])
        for day, amount in (value.get('by_day') or {}).items():
            append_row(sheet, [*label, name, day, amount, value.get('unit')])
    for name, comparison in (result.get('comparisons') or {}).items():
        append_row(sheet, [*label, name, None, comparison.get('difference'), None])


def _append_host_calculation(sheet, calculation, checks):
    check_labels = {check['check_id']: check['label'] for check in checks}
    labels = {'segments':'分段', 'comparison':'对照分段', 'days':'天数', 'dose':'剂量'}
    for obj in calculation['objects']:
        urls = obj.get('member_urls', [])
        for output in obj['outputs']:
            check_names = '、'.join(check_labels[cid] for cid in output['check_ids'] if cid in check_labels)
            label, result = [obj['name'], check_names], output['value']
            positions_by_day = {day: '\n'.join(urls[i] for i in indices)
                                for day, indices in result.get('daily_member_indices', {}).items()}
            dates = result.get('dates') or []
            if dates:
                append_row(sheet, [*label, labels.get(output['step_id'], '分段'), f'{dates[0]} 至 {dates[-1]}',
                                   len(dates), '天'])
            for day in dates:
                occurrences = result.get('occurrences_by_date', {}).get(day)
                append_row(sheet, [*label, '日期记录', day, occurrences, '次' if occurrences is not None else None,
                                   positions_by_day.get(day) or None])
            for name, value in result.get('items', {}).items():
                append_row(sheet, [*label, labels.get(name, '合计'), None, value.get('value'), value.get('unit')])
                for day, amount in value.get('by_day', {}).items():
                    append_row(sheet, [*label, '逐日' + labels.get(name, '计算'), day, amount, value.get('unit'),
                                       positions_by_day.get(day) or None])
            for value in result.get('comparisons', {}).values():
                append_row(sheet, [*label, '差值', None, value.get('difference')])
            if output['gaps']:
                append_row(sheet, [*label, '本项有资料待人工核对'])
    if not calculation['objects']:
        append_row(sheet, ['这份材料没有形成可检查的分段。'])


def check_items_workbook_bytes(report, *, technical=True):
    book=Workbook();book.remove(book.active)
    append_check_items_sheets(book, report, technical=technical)
    return finish_workbook(book)
