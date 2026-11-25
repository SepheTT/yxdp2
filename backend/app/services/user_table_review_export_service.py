"""Human-facing generic table export. Legacy PPI rendering stays separate."""
import json
import re
from openpyxl import Workbook
from openpyxl.utils import column_index_from_string
from app.services.batch_export_presentation import append_row, finish_workbook, STATE_LABELS, readable_value

EXECUTION_LABELS = {'success': '已完成', 'completed': '已完成', 'running': '审核中',
                    'pending': '排队中', 'queued': '排队中', 'failed': '技术失败',
                    'technical_failures': '技术失败', 'cancelled': '已停止', 'stopped': '已停止'}
COMPLETION_LABELS = {'done': '已完成', 'manual_required': '需人工', 'not_checked': '未检查',
                     'complete': '已完成', 'partial': '部分完成', 'not_completed': '未完成'}


def object_label(item):
    return item.get('group_key') or f"第{item['row_indices'][0]}行"


def source_columns(items):
    """Mapped columns of the uploaded table, in their original left-to-right order."""
    order = {}
    for obj in items:
        for ref in (obj.get('cell_refs') or {}).values():
            letters = re.match(r'[A-Z]+', str(ref.get('coordinate') or ''))
            if ref.get('field') and letters:
                order.setdefault(ref['field'], column_index_from_string(letters[0]))
        for row in obj.get('rows') or []:
            for field in row.get('fields') or {}:
                order.setdefault(field, 10 ** 6)
    return sorted(order, key=order.get)


def source_values(obj, columns):
    """One cell per column for the whole object; differing row values are all kept, in row order."""
    values = []
    for column in columns:
        seen = [str(v) for v in dict.fromkeys((r.get('fields') or {}).get(column) for r in obj.get('rows') or [])
                if v not in (None, '')]
        values.append('；'.join(seen))
    return values


def label(value):
    return {**STATE_LABELS, **COMPLETION_LABELS, 'not_required': '本项不要求',
            'issue': '问题提示', 'no_concern': '未见可疑', 'out_of_scope': '范围外'}.get(value, value or '')


def render_workbook(projection, *, technical=True):
    if projection.get('check_runner_summary') is not None or any(
            (i.get('result') or {}).get('check_runner_report') for i in projection['items']):
        return render_check_runner_workbook(projection)
    from app.services.table_review_export_service import _manual_reasons, _basis_check, _basis_text
    from app.services.check_items_contract import LABELS
    from app.services.runtime_limits import pending_reason, stop_label
    from app.services.skill_result_view_service import without_rejected_packet_answers
    projection = without_rejected_packet_answers(projection)
    book = Workbook()
    results = book.active
    results.title = '点评结果'
    # The uploaded table's own columns follow, so results can be grouped by them (科室, 医生…).
    columns = source_columns(projection['items'])
    result_head = ['序号', '对象', '原行', '检查项', '结论状态', '结论', '原因', '建议动作', '依据核对', '缺口', '药师审核']
    overview_head = ['对象', '原行', '总体结论', '问题提示项', '需人工项', '执行状态', '未完成原因']
    classified = any('result_classification' in item for item in projection['items'])
    taken = set(result_head) | set(overview_head)
    source_head = [('原表' + c) if c in taken else c for c in columns]
    append_row(results, result_head + source_head)
    overview = book.create_sheet('逐对象汇总')
    if classified:
        source_head = ['原表结果分类' if c == '结果分类' else c for c in source_head]
    append_row(overview, overview_head + source_head + (['结果分类'] if classified else []))
    sources = book.create_sheet('原文依据')
    append_row(sources, ['对象', '原行', '条目', '检查项', '依据角色', '文档', '物理页', '原文', '原页'])
    checks = book.create_sheet('检查状态')
    append_row(checks, ['对象', '完成状态', '停止原因', '药师审核'])
    completion = book.create_sheet('完成度')
    append_row(completion, ['对象', '检查项', '完成状态', '需人工/未检查原因'])
    audit_sheet = book.create_sheet('技术明细') if technical else None
    if audit_sheet is not None:
        append_row(audit_sheet, ['对象', '类别', '运行编号', '明细'])

    def audit(name, kind, value, run_id=None):
        if audit_sheet is None:
            return
        # Chunk rather than truncate audit JSON; technical details stay on one tab.
        content = json.dumps(value, ensure_ascii=False, default=str)
        for offset in range(0, max(1, len(content)), 30000):
            append_row(audit_sheet, [name, kind, run_id or projection.get('run_id'), content[offset:offset+30000]])

    number = 0
    identities = {}
    detailed_ids = set()
    for obj in projection['items']:
        name = object_label(obj)
        identities[obj.get('item_key', obj['item_index'])] = name
        identities[str(obj['item_index'])] = name
        rows = '、'.join(map(str, obj['row_indices']))
        source_cells = source_values(obj, columns)
        result = obj.get('result') or {}
        report = result.get('check_items_report') or {}
        items = report.get('items') if report else result.get('findings') or []
        state = obj.get('execution_status') or ('success' if result else obj.get('status'))
        execution = EXECUTION_LABELS.get(state, '执行状态待核对')
        if state in ('pending', 'queued', 'running') and projection.get('status') in ('cancelled', 'stopped'):
            execution = '已停止'
        missing = readable_value(obj.get('unfinished_scope')) or obj.get('safe_reason') or {
            '排队中': '尚未开始审核', '审核中': '审核进行中，尚未交付完整结果',
            '技术失败': '执行失败，请重跑失败对象', '已停止': '审核已停止，尚未交付完整结果',
        }.get(execution, '')
        if not missing and report:
            unresolved = [f"{i.get('check_label') or i.get('check_id')}：{i.get('reason') or '尚未形成检查结论'}"
                          for i in items if i.get('conclusion_code') in ('not_checked', 'manual_required')]
            stop = (report.get('completion') or {}).get('stop_reason')
            if stop and unresolved:
                unresolved.insert(0, stop_label(stop))
            missing = '\n'.join(unresolved)
        issue_count = sum(i.get('conclusion_code') == 'issue' or i.get('verdict') == '不合理' for i in items)
        manual_count = sum(i.get('conclusion_code') in ('manual_required', 'not_checked') or i.get('verdict') == '需人工' for i in items)
        append_row(overview, [name, rows, result.get('verdict') or report.get('overall_verdict'), issue_count, manual_count, execution, missing]
                   + source_cells + ([obj.get('result_classification')] if classified else []))
        audit(name, '对象执行与原表', {k: obj.get(k) for k in ('item_index', 'item_key', 'rows', 'execution_status', 'status', 'attempt', 'error_code', 'safe_reason')})
        if result:
            audit(name, '结果元信息（附注不参与总体结论）', {k:v for k,v in result.items() if k not in ('findings','check_items_report')})
        if report:
            audit(name, '逐项报告元信息', {k:v for k,v in report.items() if k not in ('items','completion','object_scope')})
        if obj.get('child_run'):
            audit(name, '子运行与版本', obj['child_run'], obj['child_run'].get('run_id'))
        for call in obj.get('tool_calls', []):
            audit(name, '工具调用与引用', call)
        for delivery in obj.get('deliveries', []):
            audit(name, '依据交付', delivery)
        if report:
            c = report.get('completion') or {}
            append_row(checks, [name, label(c.get('status')), stop_label(c.get('stop_reason')) if c.get('stop_reason') else '', '待药师审核'])
            audit(name, '检查组合计数', c)
            if report.get('object_scope'):
                audit(name, '对象范围', report['object_scope'])
        for item in items:
            number += 1
            basis = item.get('basis') or []
            check = item.get('check_label') or item.get('check_id') or '审核结论'
            gaps = '\n'.join(item.get('review_reasons') or item.get('gap_reasons') or []) if report else _manual_reasons(item)
            status = LABELS.get(item.get('conclusion_code'), item.get('verdict') or '需人工')
            basis_check = item.get('evidence_floor_verdict') or _basis_check(basis)
            append_row(results, [number, name, rows, check, status, item.get('conclusion') or item.get('verdict'),
                item.get('reason'), item.get('recommendation') or item.get('建议动作'), label(basis_check), gaps, '待药师审核'] + source_cells)
            if report:
                detailed_ids.add(item.get('object_id'))
                completed = item.get('completion_state') or ('not_checked' if item.get('conclusion_code') == 'not_checked' else 'manual_required' if item.get('conclusion_code') == 'manual_required' else 'done')
                append_row(completion, [name, check, label(completed), pending_reason(item) if completed != 'done' else ''])
            # Preserve proposed judgement, original evidence status and custom columns.
            audit(name, '检查项完整记录', item)
            for source in basis:
                role = source.get('role')
                role_label = '对象原文' if role == 'object_original' or source.get('kind') in ('record', 'table_object') else '规范资料原文'
                quote = source.get('quote') or _basis_text([source])
                for offset in range(0, max(1, len(quote)), 30000):
                    append_row(sources, [name, rows, item.get('object_name'), check, role_label,
                        source.get('document_name') or source.get('column_name'), source.get('page_no'), quote[offset:offset+30000], source.get('original_page_url')])
    for item in (projection.get('completion') or {}).get('items', []):
        if item.get('object_id') in detailed_ids:
            continue
        name = identities.get(item.get('object_id'))
        append_row(completion, [name or f"第{item.get('object_index', 0)+1}个对象", item.get('label'), label(item.get('status')), item.get('reason')])
    audit('批量运行', '批量统计与完成度', {k: projection.get(k) for k in ('status', 'counts', 'completion', 'unfinished')})
    for sheet in (sources, checks, completion):
        if sheet.max_row == 1:
            book.remove(sheet)
    from app.services.batch_export_presentation import append_check_completion
    append_check_completion(book, projection)
    return finish_workbook(book, last_sheet='技术明细')


def render_check_runner_workbook(projection):
    from app.services.check_runner.report import basis_gap_details, source_matches, visible_cells, clear_count
    from app.services.check_runner.tools import REGISTRY
    book = Workbook()
    results = book.active; results.title = '检查结果'
    checklist = book.create_sheet('核查清单')
    declarations = {c['check_id']: c['label'] for c in projection.get('check_runner_checks', [])}
    # The display policy decides what is listed; counted-only cells go to one "其余" column.
    has_counted = any(clear_count((i.get('result') or {}).get('check_runner_report') or {}) for i in projection['items'])
    for item in projection['items']:
        value = (item.get('result') or {}).get('check_runner_report') or {}
        declarations.update({c['check_id']: c['label'] for c in value.get('checks', [])})
    if has_counted:
        displayed_checks = set()
        for item in projection['items']:
            value = (item.get('result') or {}).get('check_runner_report') or {}
            displayed_checks.update(c['check_id'] for c in (
                visible_cells(value) if clear_count(value) else value.get('checks', [])))
        declarations = {key: label for key, label in declarations.items() if key in displayed_checks}
    classified = any('result_classification' in item for item in projection['items'])
    append_row(results, ['对象', '原行', '总体结论', *declarations.values(), '执行状态', '未完成原因',
                         *(['其余检查'] if has_counted else []), *(['结果分类'] if classified else [])])
    append_row(checklist, ['对象', '检查项', '条目', '结论', '说明', '缺口', '原表行', '依据标题', '依据原文', '资料缺口'])
    pair_sheets = {}
    for item in projection['items']:
        value = (item.get('result') or {}).get('check_runner_report') or {}
        name = object_label(item)
        cells = visible_cells(value)
        state = item.get('execution_status') or item.get('status')
        missing = item.get('safe_reason') or ('尚未取得报告' if not value else
            '部分检查未完成' if state == 'failed' or value.get('completion', {}).get('technical_incomplete') else '')
        append_row(results, [name, '、'.join(map(str, item['row_indices'])), (item.get('result') or {}).get('verdict'),
            *['\n'.join(f"{c['target_label']}：{c['code_label']}" for c in cells if c['check_id'] == key) for key in declarations],
            EXECUTION_LABELS.get(state, '执行状态待核对'), missing,
            *([f'其余 {clear_count(value)} 项未见问题' if clear_count(value) else ''] if has_counted else []),
            *([item.get('result_classification')] if classified else [])])
        checks = {c['check_id']: c['label'] for c in value.get('checks', [])}
        units = {u['unit_id']: u for u in value.get('units', [])}
        basis = {b['basis_id']: b for b in value.get('basis', [])}
        gaps = basis_gap_details(value)
        for cell in cells:
            unit_ids = list(dict.fromkeys([cell['target_id'], *cell['unit_ids']]))
            if cell['target_id'] not in units:
                unit_ids = list(units)
            originals = [u for key in unit_ids if (u := units.get(key)) is not None]
            location = '\n'.join(f"{u['source']['sheet']} · 第{u['source']['row']}行：{u['text']}"
                if source_matches(value, u, item.get('cell_refs')) else '原表行未对上，待人工核对' for u in originals)
            selected = [basis[key] for key in cell['basis_ids'] if key in basis]
            reasons = '\n'.join(f"{g['module_label']}：{g['reason_label']}" +
                (f"（{g['reason_code']}）" if g['reason_label'] == '其他原因' else '')
                for g in gaps if g['unit_id'] in unit_ids)
            explanation = cell['explanation']
            if cell.get('code') == 'manual_required' and cell['code_label'] and isinstance(explanation, str):
                explanation = re.sub(r'^\s*【(?:待人工核对|需人工)】\s*', '', explanation, count=1)
            append_row(checklist, [name, checks[cell['check_id']], cell['target_label'], cell['code_label'],
                explanation, cell.get('gap_label'), location,
                '\n'.join(b['title'] for b in selected), '\n\n'.join(b['text'] for b in selected), reasons])
        modules = value.get('pair_modules', []) or (['drug_interaction_db'] if value.get('pairs') else [])
        for module in modules:
            if module not in pair_sheets:
                sheet = book.create_sheet(REGISTRY[module].label)
                append_row(sheet, ['对象', '检查项', '条目一', '条目二', '状态', '分级', '机制原文', '来源与许可'])
                pair_sheets[module] = sheet
            for pair in value.get('pairs', []):
                append_row(pair_sheets[module], [name, checks.get(pair['check_id']),
                    units.get(pair['unit_a'], {}).get('text', pair['unit_a']),
                    units.get(pair['unit_b'], {}).get('text', pair['unit_b']), pair['status_label'],
                    pair['level_label'], pair.get('mechanism'), pair.get('source')])
    from app.services.batch_export_presentation import append_check_completion
    append_check_completion(book, projection)
    return finish_workbook(book)
