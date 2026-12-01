"""Render single results from the authorized check report and frozen source rows."""
from __future__ import annotations

import json

from app.schemas.report_blueprint import Count, FixedText, Ledger, Prose, SourceTable, blueprint_hash
from app.services.result_display import DEFAULT_SHOWN, STATUS_LABELS, item_status, object_label, reader_text

LABELS = {**STATUS_LABELS, 'issue': '问题', 'manual_required': '待核对', 'not_checked': '没检查'}
COLUMNS = dict(object='对象', check='检查项', status='结果', conclusion='结论', reason='原因', recommendation='建议', basis='出处')
SOURCE_GAP = '原始资料的行列无法核对，请打开原材料人工核对。'
PROSE_GAP = '文字段落未生成，请核对原始检查结果。'


def status(item):
    if item.get('adoption_status') in ('rejected', 'not_adopted'):
        return 'not_checked'
    code = item_status(item)
    return code if code in LABELS else 'not_checked'


def ledger_judgments(records, claims, *, cited_keys=()):
    """Return saved verdicts for identifiable entries and flag unsupported claims."""
    cited = set(cited_keys)
    declared_keys = []
    mismatched_source = False
    conflict, unverified = False, claims is None and bool(cited_keys)
    for key, claimed in claims or []:
        if key not in records or claimed not in LABELS:
            unverified = True
            continue
        if cited and key not in cited:
            mismatched_source = True
            continue
        declared_keys.append(key)
        conflict |= claimed != records[key][0]
    verified_keys = cited_keys if mismatched_source else declared_keys or cited_keys
    checks = [records[key][1] for key in dict.fromkeys(verified_keys)]
    warning = ('段落判定与出处不一致，以台账为准' if mismatched_source else
               '段落判定与台账不一致，以台账为准' if conflict else
               '段落判定未经核对，以台账为准' if unverified else None)
    return checks, warning


def _selected(part, items):
    return [item for item in items if not part.check_ids or item.get('check_id') in part.check_ids]


def _text(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return reader_text(str(value)) if value is not None else ''


def _references(item):
    from app.services.author_result_service import _basis_source
    return [_basis_source(basis) for basis in item.get('basis') or []]


def _source_label(source):
    row = source.get('row')
    parts = [source.get('label') or source.get('document_name') or source.get('source_name'),
             f"第 {source['page_no']} 页" if source.get('page_no') else '',
             f'原表第 {row} 行' if type(row) is int and row > 0 else '',
             source.get('quote')]
    return ' · '.join(str(value) for value in parts if value)


def _ledger(part, report, items):
    display = report.get('display') or {}
    visible = part.statuses or display.get('shown') or DEFAULT_SHOWN
    labels = {**LABELS, **(display.get('labels') or {}), **part.labels}
    judgments = {(item.get('object_id'), item.get('check_id')): status(item) for item in items}
    rows = []
    for item in _selected(part, items):
        code = status(item)
        if code not in visible:
            continue
        withheld = item.get('adoption_status') in ('rejected', 'not_adopted')
        values = dict(object=object_label(item.get('object_label') or item.get('object_name')),
                      check=item.get('check_label') or '检查项', status=labels[code],
                      conclusion='' if withheld else item.get('conclusion'),
                      reason='本项没有可发布的结果。' if withheld else item.get('reason'),
                      recommendation='' if withheld else item.get('recommendation'))
        refs = [] if withheld else _references(item)
        row = [_text(values.get(column)) if column != 'basis' else
               '\n'.join(filter(None, map(_source_label, refs))) for column in part.columns]
        row.extend(labels[judgments.get((item.get('object_id'), column.key), 'not_checked')]
                   for column in part.judgment_columns)
        rows.append(row)
    return dict(columns=[COLUMNS[column] for column in part.columns] + [col.title for col in part.judgment_columns], rows=rows,
                note=None if rows else '这个范围内没有需要逐条展示的项目。')


def _count(part, report, items):
    selected = _selected(part, items)
    labels = {**LABELS, **((report.get('display') or {}).get('labels') or {}), **part.labels}
    return dict(columns=['结果', '项数'], rows=[
        [labels[code], sum(status(item) == code for item in selected)]
        for code in (part.statuses or list(LABELS))
    ])


def _source(part, frozen):
    table = frozen.get((part.source, part.row_type))
    if not table:
        return dict(note=SOURCE_GAP)
    fields, rows = table
    columns = [(column.key, column.title) for column in part.columns] or list(fields.items())
    if not columns:
        return dict(note=SOURCE_GAP)
    partial = not rows or any(key not in fields for key, _ in columns)
    values = [[row.get(key) for key, _ in columns] for row in rows]
    return dict(columns=[title for _, title in columns],
                rows=[[_text(value) if value is not None else '待核对' for value in row] for row in values],
                note=SOURCE_GAP if partial or any(None in row for row in values) else None)


def prose_basis(part):
    from app.schemas.author_shape import _digest
    return _digest(part.requirement)


def render(blueprint, report, *, sources=None, prose=None):
    items = report.get('items') or []
    blocks = []
    for part in blueprint.single.parts:
        block = dict(id=part.id, title=part.title, kind=part.kind)
        if isinstance(part, FixedText):
            block['text'] = part.text
        elif isinstance(part, Ledger):
            block.update(_ledger(part, report, items))
        elif isinstance(part, Count):
            block.update(_count(part, report, items))
        elif isinstance(part, SourceTable):
            block.update(_source(part, sources or {}))
        elif isinstance(part, Prose):
            saved = (prose or {}).get(part.id) or {}
            sentences = saved.get('sentences') if saved.get('basis') == prose_basis(part) else None
            block.update(sentences=sentences or [], note=None if sentences else PROSE_GAP)
        blocks.append(block)
    completion = report.get('completion') or {}
    return dict(schema_version=blueprint.schema_version, blueprint_hash=blueprint_hash(blueprint), blocks=blocks,
                note='本次检查尚未全部完成，请核对覆盖情况。' if completion.get('status') in
                ('not_completed', 'partial', 'partial_checked', 'not_checked') else None)


def _verify_prose_sentence(sentence, sources):
    from app.services.author_result_service import verify_prose_sentence

    verified = verify_prose_sentence(sentence, sources)
    judgments = sentence.get('judgments')
    if isinstance(judgments, list) and verified['note'] != '出处不成立':
        fields = ('object_id', 'check_id', 'status')
        verified['judgments'] = [
            {key: claim[key] for key in fields}
            if isinstance(claim, dict) and all(isinstance(claim.get(key), str) for key in fields) else {}
            for claim in judgments[:30]
        ]
    return verified


def generate_prose(blueprint, report, *, call_model):
    """Collect one submission and check every sentence against issued references."""
    from app.services.author_result_service import materials

    parts = [part for part in blueprint.single.parts if isinstance(part, Prose)]
    if not parts:
        return {}
    packed, refs = materials({'output_object': report})
    if not packed:
        return {}
    material = {key: packed.get(key, []) for key in ('objects', 'records', 'basis')}
    material['checks'] = [
        {**check, 'label': item.get('check_label'), 'status': status(item)}
        for check, item in zip(packed['checks'], report['items'])
    ]
    request = dict(parts=[dict(id=part.id, requirement=part.requirement) for part in parts], material=material)
    messages = [
        dict(role='system', content='仅用已给检查结果及出处撰写说明。text 只写叙述、原因或建议。'
             '逐项判定由系统从台账显示，不能写进 text。只交 JSON 对象，键为段落编号，'
             '值为句子列表，每句为 {text, refs, judgments}。refs 仅填材料中给出的出处编号。'
             'judgments 列出本句涉及的已有判定，每项填 checks 中的 {object_id, check_id, status}，'
             '与判定无关则填空列表。'),
        dict(role='user', content=json.dumps(request, ensure_ascii=False)),
    ]
    response = call_model(messages)
    try:
        content = str(response.get('content') or '').strip()
        if content.startswith('```'):
            content = content.split('\n', 1)[-1].removesuffix('```').strip()
        data = json.loads(content)
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {part.id: dict(basis=prose_basis(part), sentences=[
        _verify_prose_sentence(sentence, refs.sources) for sentence in data[part.id][:30]
        if isinstance(sentence, dict) and isinstance(sentence.get('text'), str) and sentence['text'].strip()
    ]) for part in parts if isinstance(data.get(part.id), list)}
