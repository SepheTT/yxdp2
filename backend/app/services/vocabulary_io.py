"""Human-reviewed table exchange; writes reuse vocabulary_admin.save."""
import csv
import io
from xml.etree.ElementTree import ParseError
from collections import Counter
from zipfile import ZipFile, BadZipFile

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from app.services import vocabulary_admin as admin, terminology_store as store
from app.services.terminology_vocabulary import _plain, match_key

MAX_ROWS = 2000
MAX_BYTES = 2 * 1024 * 1024
HEADERS = ['类别', '原始写法', '对应含义', '含义标识', '依据', '状态', '允许覆盖公共写法']
INSTRUCTIONS = '最多2000行、2MB；类别填用药频次/给药途径，含义标识沿用导出值；状态填已启用/已停用，覆盖填是/否。依据必填。导入只保存医院草稿，发布后生效。公共标准含义不能修改。'
ERRORS = {
    'terminology_alias_target_invalid': '含义标识不存在，或与类别不一致。',
    'terminology_standard_meaning_protected': '已有标准含义，不能改成另一种用法。',
    'terminology_public_override_confirmation_required': '改变公共写法须在允许覆盖公共写法列填是，并核对院内依据。',
    'terminology_alias_invalid': '写法和依据不能为空，状态和覆盖选项须正确。',
}
MEANINGS = {
    'bid': '每日两次', 'qd': '每日一次', 'qid': '每日四次', 'q12h': '每12小时一次',
    'q24h': '每24小时一次', 'q1h': '每1小时一次', 'q2h': '每2小时一次',
    'q3h': '每3小时一次', 'q4h': '每4小时一次', 'q6h': '每6小时一次',
    'q8h': '每8小时一次', 'qod': '隔日一次', 'qw': '每周一次', 'biw': '每周两次',
    'hs': '睡前用药', 'st': '立即用药一次', 'qm': '早晨用药', 'qn': '夜间用药',
    'prn': '需要时用药', 'preoperative': '术前用药', 'intraoperative': '术中用药',
}


def concept_label(concept):
    return MEANINGS.get(concept['concept_id'], concept['label'])


def csv_safe(value):
    value = str(value)
    return "'" + value if value.startswith(('=', '+', '-', '@', '\t', '\r', "'")) else value


def csv_restore(value):
    return value[1:] if len(value) > 1 and value[0] == "'" and value[1:].startswith(('=', '+', '-', '@', '\t', '\r', "'")) else value


def export(conn, scope_id, user_id, fmt, *, template=False):
    admin.reviewer(conn, user_id)
    scope = store.get_scope(conn, scope_id)
    if scope['kind'] == 'hospital':
        aliases = scope['draft_json']['aliases']
        payload = store._effective_payload(conn, scope_id, scope['draft_json'])
    else:
        payload = _plain(store.current_public(conn).payload)
        aliases = [dict(a, reason='；'.join(payload['sources'].get(r, {}).get('reason', r) for r in a['source_refs'])) for a in payload['aliases']]
    concepts = {c['concept_id']: concept_label(c) for c in payload['concepts']}
    rows = [[('用药频次' if a['dimension'] == 'frequency' else '给药途径'), a['text'], concepts.get(a['concept_id'], '含义不清'), a['concept_id'] or '', a['reason'],
             '已停用' if a.get('active', True) is False else '已启用', '是' if a.get('override_public', False) else '否'] for a in aliases]
    if template:
        rows = []
    if fmt == 'csv':
        out = io.StringIO(newline='')
        writer = csv.writer(out)
        writer.writerow(HEADERS)
        writer.writerows([[csv_safe(v) for v in row] for row in rows])
        return out.getvalue().encode('utf-8-sig')
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = '词库'
    sheet.append(HEADERS)
    for row in rows:
        sheet.append(row)
        for cell in sheet[sheet.max_row]:
            cell.data_type = 's'  # Never export a writing as an Excel formula.
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    from openpyxl.comments import Comment
    for cell in sheet[1]:
        cell.comment = Comment(INSTRUCTIONS, '词库')
    for letter, width in zip('ABCDEFG', [16, 26, 26, 22, 48, 16, 24]):
        sheet.column_dimensions[letter].width = width
    workbook.create_sheet('填写说明').append([INSTRUCTIONS])
    choices = workbook.create_sheet('可选含义')
    choices.append(['类别', '对应含义', '含义标识'])
    for concept in payload['concepts']:
        choices.append(['用药频次' if concept['dimension'] == 'frequency' else '给药途径', concept_label(concept), concept['concept_id']])
    for letter in 'ABC':
        choices.column_dimensions[letter].width = 28
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def parse_file(filename, content):
    if len(content) > MAX_BYTES:
        raise ValueError('文件不能超过2MB。')
    try:
        if filename.lower().endswith('.csv'):
            table = []
            for row in csv.reader(io.StringIO(content.decode('utf-8-sig'), newline='')):
                table.append([csv_restore(v) for v in row])
                if len(table) > MAX_ROWS + 1:
                    raise ValueError('一次最多导入2000行，请拆分文件。')
        elif filename.lower().endswith('.xlsx'):
            with ZipFile(io.BytesIO(content)) as archive:
                if sum(f.file_size for f in archive.infolist()) > 20 * 1024 * 1024:
                    raise ValueError('Excel解压后过大，请拆分文件。')
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False)
            try:
                sheet = workbook['词库'] if '词库' in workbook.sheetnames else workbook.active
                # Ignore untrusted worksheet dimension metadata.
                if sheet.max_column and sheet.max_column > 8:
                    raise ValueError('Excel列数超出导出格式，请删除多余列。')
                sheet.reset_dimensions()
                table = []
                for cells in sheet.iter_rows(max_col=8):
                    row = [str(c.value) if c.value is not None else '' for c in cells]
                    if not row[-1]:
                        row.pop()
                    table.append(row)
                    if len(table) > MAX_ROWS + 1:
                        raise ValueError('一次最多导入2000行，请拆分文件。')
            finally:
                workbook.close()
        else:
            raise ValueError('请选择xlsx或UTF-8编码的CSV文件。')
    except (UnicodeError, csv.Error, BadZipFile, KeyError, OSError, ParseError) as exc:
        raise ValueError('文件无法读取，请使用导出的表头和UTF-8编码。') from exc
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('Excel内容损坏，请重新导出后填写。') from exc
    if not table or table[0] != HEADERS:
        raise ValueError('表头不一致，请先导出词库，按原表头填写。')
    rows = table[1:]
    if not rows:
        raise ValueError('文件没有数据行。')
    return rows


def key(alias):
    return alias['dimension'], match_key(alias['text'])


def preview(conn, scope_id, rows, user_id):
    admin.reviewer(conn, user_id)
    scope = store.get_scope(conn, scope_id)
    if scope['kind'] != 'hospital':
        raise ValueError('公共基础词库只读，请选择医院词库。')
    if not 0 < len(rows) <= MAX_ROWS or any(any(len(v) > 2000 for v in r) for r in rows):
        raise ValueError('一次最多2000行，每格最多2000字，表头须与导出文件一致。')
    if sum(len(v.encode('utf-8')) for row in rows for v in row) > MAX_BYTES:
        raise ValueError('导入内容不能超过2MB，请拆分文件。')
    aliases = scope['draft_json']['aliases']
    concepts = {c['concept_id']: concept_label(c) for c in store.load_release(conn, scope['draft_json']['base_public_release_id']).payload['concepts']}
    existing = {key(a): a for a in aliases}
    counts = Counter((r[0].strip(), match_key(r[1])) for r in rows if len(r) == 7)
    result = []
    for number, row in enumerate(rows, 2):
        item = dict(row=number, values=row, status='invalid', reason='', alias=None)
        try:
            if len(row) != 7:
                raise ValueError('列数不一致。')
            dim, text, label, cid, reason, active, override = [v.strip() for v in row]
            text, reason = row[1], row[4]  # Preserve exported writing/grounds verbatim; validation handles blanks.
            if cid in concepts and label != concepts[cid]:
                raise ValueError('对应含义与含义标识不一致，请沿用导出值。')
            if dim not in {'用药频次', '给药途径'} or active not in {'已启用', '已停用'} or override not in {'是', '否'}:
                raise ValueError('类别、状态或允许覆盖公共写法填写不正确。')
            if counts[(dim, match_key(text))] > 1:
                raise ValueError('文件中同一类别和写法重复，请合并后重新上传。')
            alias = dict(dimension='frequency' if dim == '用药频次' else 'route', text=text, concept_id=cid,
                         reason=reason, active=active == '已启用', override_public=override == '是')
            k = key(alias)
            draft = dict(scope['draft_json'], aliases=[a for a in aliases if key(a) != k] + [alias])
            store._effective_payload(conn, scope_id, draft)  # Exactly the save validation, without writes.
            old = existing.get(k)
            conflict = old and any(old.get(f, default) != alias[f] for f, default in [('concept_id', ''), ('active', True), ('override_public', False)])
            unchanged = old and dict(old, active=old.get('active', True), override_public=old.get('override_public', False)) == alias
            item.update(alias=alias, status='conflict' if conflict else 'update' if old else 'new',
                        reason='含义、状态或公共覆盖选项不同，默认保留现有。' if conflict else '内容一致，将跳过。' if unchanged else '将保存到医院草稿。', unchanged=bool(unchanged), existing=old)
        except ValueError as exc:
            item['reason'] = ERRORS.get(str(exc), str(exc))
        result.append(item)
    return dict(revision=scope['revision'], rows=rows, items=result)


def confirm(conn, scope_id, request, user_id):
    admin.reviewer(conn, user_id)
    with conn.transaction():
        scope = store.get_scope(conn, scope_id, lock=True)
        if scope['revision'] != request.revision:
            raise HTTPException(409, 'TERMINOLOGY_DRAFT_REVISION_CONFLICT')
        review = preview(conn, scope_id, request.rows, user_id)
        aliases = list(scope['draft_json']['aliases'])
        succeeded, skipped, failures = 0, 0, []
        adopted = set(request.adopt_rows)
        for item in review['items']:
            if item['status'] == 'invalid':
                failures.append(dict(row=item['row'], values=item['values'], reason=item['reason']))
            elif item.get('unchanged') or (item['status'] == 'conflict' and item['row'] not in adopted):
                skipped += 1
            else:
                aliases = [a for a in aliases if key(a) != key(item['alias'])] + [item['alias']]
                succeeded += 1
        if succeeded:
            # Same save path, including candidate reconciliation and revision CAS.
            scope = admin.save(conn, scope_id, request.revision, dict(scope['draft_json'], aliases=aliases), user_id)
        return dict(success=succeeded, skipped=skipped, failed=len(failures), failures=failures, revision=scope['revision'])
