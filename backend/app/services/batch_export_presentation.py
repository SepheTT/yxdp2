"""Shared render-only rules for saved item results, scope, tools and long cells."""
from io import BytesIO
import json
import re
from openpyxl.styles import Alignment, Font


def append_check_completion(book, projection):
    """The same derived contract as the page, with actionable per-item gaps."""
    from app.services.runtime_limit_visibility import safe_derive as derive, safe_batch_counts as batch_counts
    from app.services.skill_result_view_service import completion_explanation
    sheet = book.create_sheet('检查完成情况')
    counts = projection.get('completion_counts')
    objects = projection.get('items') if not projection.get('schema_version') else None
    values = []
    if objects is not None:
        for item in objects:
            result = item.get('result') or {}
            report = result.get('check_items_report') or result.get('check_runner_report')
            values.append(item.get('result_completion') or derive(report, error_target=item,
                status=item.get('execution_status') or item.get('status'), reason=item.get('safe_reason')))
        counts = counts or batch_counts(values, error_target=projection)
    if counts:
        append_row(sheet, [counts['label']])
    append_row(sheet, ['对象', '检查完成情况', '原因与下一步'])
    if objects is not None:
        for item, c in zip(objects, values):
            append_row(sheet, [item.get('record_label') or item.get('group_key') or str(item.get('item_index', 0) + 1),
                c['label'] if c else state_label(item.get('status')), completion_explanation(c, include_label=False)])
    else:
        c = projection.get('result_completion') or derive(projection, error_target=projection)
        append_row(sheet, ['', c['label'] if c else state_label(projection.get('status')), completion_explanation(c, include_label=False)])
    return sheet

EXCEL_CELL_LIMIT = 32767
TRUNCATED_NOTE = '……（内容过长已截断，完整内容见运行详情）'
STATE_LABELS = {
    'table': '表格对象', 'reference': '参考资料', 'record': '病历对象', 'not_required': '本项不要求',
    'queued': '排队中', 'pending': '待处理', 'running': '运行中', 'success': '完成',
    'failed': '失败', 'cancelled': '已取消', 'partial': '部分完成', 'completed': '已完成',
    'complete': '完整', 'verified': '已核对', 'source_verified': '已核对资料原文',
    'unverified': '未核对', 'blocked': '已阻断', 'not_found': '未找到依据',
    'not_applicable': '不适用', 'not_completed': '未完成', 'not_checked': '未检查',
    'pending_pharmacist_review': '待药师审核', 'review_required': '需人工确认',
    'insufficient_info': '信息不足', 'unknown': '未知', 'missing': '缺失',
}
USER_TOOL_LABELS = {'search_skill_kb': '知识库检索', 'compute_supply_days': '供药天数计算',
    'read_uploaded_file': '读取上传文件', 'read_document': '读取资料',
    'patient_record_overview': '读取病历概览', 'patient_record_read': '读取病历原文',
    'patient_record_medications': '读取用药记录', 'patient_record_labs': '读取检验记录'}


def state_label(value):
    return STATE_LABELS.get(value, value if value else '未记录')


def readable_value(value):
    if value is None:
        return ''
    if isinstance(value, dict):
        return '\n'.join(f'{key}：{readable_value(v)}' for key, v in value.items())
    if isinstance(value, (list, tuple)):
        return '\n'.join(readable_value(v) for v in value)
    return str(value)


def text_cell(value):
    if not isinstance(value, str):
        return value
    if value.lstrip().startswith(('=', '+', '-', '@')) or value.startswith(('\t', '\r', '\n')):
        value = "'" + value
    if len(value) > EXCEL_CELL_LIMIT:
        value = value[:EXCEL_CELL_LIMIT - len(TRUNCATED_NOTE)] + TRUNCATED_NOTE
    return value


def source_location(source):
    title = source.get('document_name') or source.get('doc_title') or '资料名称未记录'
    page = source.get('page_no')
    return f'《{title}》' + (f'第{page}页' if page is not None else '（页码未记录）')


def tool_returns(call):
    if isinstance(call.get('returned_hits'), list):
        hits = call['returned_hits']
        return len(hits), '\n'.join(dict.fromkeys(source_location(h) for h in hits))
    preview, payload = call.get('result_preview'), call.get('result')
    if isinstance(preview, str):
        try:
            payload = json.loads(preview)
        except ValueError:
            locations = [source_location({'document_name': json.loads(m[1]), 'page_no': json.loads(m[2])})
                for m in re.finditer(r'"(?:doc_title|document_name)"\s*:\s*("(?:\\.|[^"\\])*")\s*,\s*"page_no"\s*:\s*(\d+|null)(?=\s*[,}])', preview)]
            return '未完整记录', '\n'.join([*dict.fromkeys(locations), '（仅显示已记录的资料，完整结果见运行详情）'])
    if isinstance(payload, dict) and isinstance(payload.get('results'), list):
        hits = payload['results']
        return payload.get('total', len(hits)), '\n'.join(dict.fromkeys(source_location(h) for h in hits))
    return '未记录', '未记录（完整结果见运行详情）'


def append_audit_scope(book, projection, *, technical=True):
    scope = book.create_sheet('未完成范围')
    scope.append(['对象序号', '执行状态', '未完成范围或原因', *(['技术错误'] if technical else []), '完整结果链接'])
    audit = book.create_sheet('工具与引用') if technical and '工具与引用' not in book.sheetnames else None
    link_column = 5 if technical else 4
    if audit is not None:
        audit.append(['对象序号', '工具', '查询内容', '返回条数', '返回的资料标题与页码'])
    for item in projection['items']:
        index = item['item_index'] + 1
        child = item.get('child_run') or {}
        link = item.get('report_url') or ('/skill-runs/' + child['run_id'] if child.get('run_id') else None)
        missing = list(item.get('unfinished_scope') or [])
        result = item.get('result') or {}
        missing += [reason for f in result.get('findings', []) for reason in f.get('review_reasons', [])]
        append_row(scope, [index, state_label(item.get('execution_status') or item.get('status')),
            readable_value(missing) or item.get('safe_reason') or ('未完成，请查看运行详情' if item.get('execution_status') in ('pending','running','failed') else '无已记录的未完成项'),
            *([item.get('error_code')] if technical else []), link])
        if link:
            scope.cell(scope.max_row, link_column).hyperlink = link
        if audit is not None:
            for call in item.get('tool_calls', []):
                args = call.get('args') or {}
                count, sources = tool_returns(call)
                tool = call.get('tool') or call.get('name') or '工具名称未记录'
                from app.services.tool_runtime.patient_record_tool_catalog import CATALOG
                label = CATALOG[tool].label if tool in CATALOG else USER_TOOL_LABELS.get(tool, tool)
                append_row(audit, [index, label, call.get('query') or args.get('query') or readable_value(args), count, sources])
    scope.append(['批次', state_label(projection.get('status')), '尚未完成' if projection.get('unfinished') else '已保存当前结果', *([None] if technical else []),
                  '/skill-runs/' + projection['run_id'] if projection.get('run_id') else None])


def append_row(sheet, values):
    # openpyxl cuts strings at 32767 during assignment, before save. Keep the
    # original transiently so finish_workbook can preserve and link every byte.
    values = [readable_value(v) if isinstance(v, (dict, list, tuple)) else v for v in values]
    sheet.append(values)
    for cell, value in zip(sheet[sheet.max_row], values):
        if isinstance(value, str) and len(value) > EXCEL_CELL_LIMIT:
            cell._value = value


def finish_workbook(book, *, last_sheet=None):
    # Renderers append untruncated strings. Preserve the complete original in
    # linked chunks before applying Excel's limit. Formula-like text stays text.
    full = None
    for sheet in list(book):
        for row in sheet:
            for cell in row:
                value = readable_value(cell.value) if isinstance(cell.value, (dict, list, tuple)) else cell.value
                if isinstance(value, str) and len(value) > EXCEL_CELL_LIMIT:
                    if full is None:
                        full = book.create_sheet('完整内容')
                        full.append(['来源工作表', '单元格', '分段序号', '完整内容'])
                    first_row = full.max_row + 1
                    for index, offset in enumerate(range(0, len(value), 30000), 1):
                        full.append([sheet.title, cell.coordinate, index, text_cell(value[offset:offset+30000])])
                    cell.hyperlink = f"#'完整内容'!D{first_row}"
                cell.value = text_cell(value)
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
    if last_sheet and last_sheet in book.sheetnames:
        book.move_sheet(last_sheet, offset=len(book.sheetnames)-1-book.sheetnames.index(last_sheet))
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def register_export(conn, run_id, data, *, user_id, role, filename='明细总表.xlsx', technical=False,
                    mime_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', snapshot_hash=None,
                    batch_package=False):
    """Use the existing artifact validate/persist and run download gates.

    Export is a snapshot of the authorized UI projection, never a new verifier.
    Only the artifact index changes; run result, status and receipts stay owned
    by the executor. Content-addressed paths preserve earlier snapshots.
    """
    import hashlib
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from app.core.database import fetch_one, execute, loads_json, dumps_json
    from app.services.general_agent_runtime_service import _persist_artifacts
    from app.services.artifact_file_validation import build_persist_receipt
    from app.services.run_artifact_service import ensure_run_read_access
    ensure_run_read_access(conn, run_id=run_id, user_id=user_id, role=role)
    suffix = Path(filename).suffix
    if suffix not in ('.xlsx', '.docx'):
        raise ValueError('batch_export_format_invalid')
    if technical and role != 'admin':
        raise ValueError('ARTIFACT_ACCESS_DENIED')
    address = hashlib.sha256(data)
    # Two child revisions can produce identical files before live reviews are overlaid.
    if snapshot_hash is not None:
        address.update(snapshot_hash.encode('ascii'))
    from app.services.workspace_material_binding import artifact_basis
    # The checked result these bytes came from; a later download must still read the same.
    basis = artifact_basis(conn, run_id, user_id=user_id)
    if basis is not None:
        address.update(basis.encode('ascii'))
    prefix = 'batch-blueprint-' if batch_package else 'batch-admin-' if technical else 'batch-'
    relative = 'exports/' + prefix + address.hexdigest()[:24] + suffix
    candidate = {'path': relative, 'name': filename, 'type': 'file',
                 'mime_type': mime_type}
    with TemporaryDirectory(prefix='batch-export-') as tmp:
        path = Path(tmp) / relative
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
        artifacts = _persist_artifacts(run_id, Path(tmp), [candidate])
    receipt = build_persist_receipt([candidate], artifacts)
    if not artifacts or receipt.get('persist_failures'):
        raise ValueError('batch_export_file_persist_failed')
    if basis is not None:
        artifacts = [dict(item, readback_basis=basis) for item in artifacts]
    row = fetch_one(conn, 'SELECT output_artifacts_json FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
    if not row:
        raise ValueError('ARTIFACT_RUN_NOT_FOUND')
    prior = loads_json(row.get('output_artifacts_json'), []) or []
    if not any(a.get('path') == relative for a in prior):
        execute(conn, 'UPDATE general_runs SET output_artifacts_json=%s WHERE run_id=%s',
                (dumps_json([*prior, *artifacts]), run_id))
    if not batch_package:
        conn.commit()
    # These bytes were just rendered from the caller's live, item-redacted
    # projection. A later download of the saved snapshot goes through the
    # strict artifact gate (every source still readable), since it may predate
    # a revocation.
    return Path(artifacts[0]['stored_path'])
