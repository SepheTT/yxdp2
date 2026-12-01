"""Render single results from the authorized check report and frozen source rows."""
from __future__ import annotations

import json
import re

from app.schemas.report_blueprint import Count, FixedText, Ledger, Prose, SourceTable, blueprint_hash
from app.services.result_display import DEFAULT_SHOWN, STATUS_LABELS, is_status_word, item_status, reader_text, report_status_labels

LABELS = STATUS_LABELS
COLUMNS = dict(object='对象', check='检查项', status='结果', conclusion='结论', reason='原因', recommendation='建议', basis='出处')
SOURCE_GAP = '原始资料的行列无法核对，请打开原材料人工核对。'
PROSE_GAP = '本节未生成。'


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
    warning = ('段落判定与出处不一致，以检查结果为准' if mismatched_source else
               '段落判定与检查结果不一致，以检查结果为准' if conflict else
               '段落判定未经核对，以检查结果为准' if unverified else None)
    return checks, warning


def _selected(part, items):
    return [item for item in items if not part.check_ids or item.get('check_id') in part.check_ids]


def _text(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return reader_text(str(value)) if value is not None else ''


_FORMAT_TOKEN = re.compile(r'(?<![A-Za-z0-9_])(?:CSV|TSV|XLSX?)(?![A-Za-z0-9_])', re.IGNORECASE)
_RAW_FIELD = re.compile(r'^\s*(?:[-*•]\s*)?[^:：\n。！？；]{1,48}[:：]\s*\S.*$')
_SYSTEM_COPY = re.compile(r'台账判定见下[。．]?|台账判定[：:]|自由建议会标为待核对[。．]?|分析未生成[，,]可重新生成[。．]?')
_CODE_LABEL = re.compile(r'(?:编码|代码|标识|编号|型号|代号)\s*[:：]?\s*$')
_EVIDENCE_LABEL = re.compile(r'(?:证据|出处|依据)(?:编号|标识|代码)?\s*[:：]?\s*$')


def reader_refs(value, labels):
    from app.services.check_items_batch_report import EVIDENCE_MENTION

    def replace(match):
        prefix = match.string[:match.start()]
        if _CODE_LABEL.search(prefix) and not _EVIDENCE_LABEL.search(prefix):
            return match[0]
        return labels.get(match[0], '（出处待核对）')

    value = EVIDENCE_MENTION.sub(replace, value)
    return re.sub(r'(?:依据|根据|参见|另见|(?<![未可])见)(?:证据|出处)?\s*(?=（出处待核对）)', '', value)


def _source_label(source, *, include_quote=True):
    location = source.get('location') or {}
    locator = source.get('locator') or {}
    row = source.get('row') or source.get('row_no') or location.get('row')
    page = source.get('page_no') or locator.get('page_no')
    column = source.get('column_name') or location.get('column_name')
    lookup = source.get('reference_lookup') or {}
    name = (source.get('label') or lookup.get('title') or source.get('document_name')
            or source.get('source_name') or source.get('rule_name') or location.get('sheet'))
    if not name:
        name = {'local_rule_original': '判断标准', 'object_original': '原表' if row else '本条原文'}.get(source.get('role'))
    name = _FORMAT_TOKEN.sub('原表', str(name or ''))
    quote = ''
    if include_quote:
        lines = str(source.get('quote') or '').splitlines()
        quote = ' '.join(line.strip() for line in lines if not _RAW_FIELD.fullmatch(line))
        quote = _SYSTEM_COPY.sub('', reader_refs(quote, {})).strip()
    parts = [name, lookup.get('section'), f'第 {page} 页' if page else '',
             f'第 {row} 行' if type(row) is int and row > 0 else '', column, quote]
    return ' · '.join(str(value) for value in parts if value)


def source_labels(item, *, include_quote=True):
    return list(dict.fromkeys(filter(None, (_source_label(source, include_quote=include_quote)
                                           for source in item.get('basis') or []))))


def presentation_text(value, item=None, *, verdict=None):
    value = _SYSTEM_COPY.sub('', reader_text(value))
    refs = {}
    for source in (item or {}).get('basis') or []:
        if isinstance(source, dict) and source.get('wire_ref') and (label := _source_label(source, include_quote=False)):
            refs.setdefault(source['wire_ref'], [])
            if label not in refs[source['wire_ref']]:
                refs[source['wire_ref']].append(label)
    value = reader_refs(value, {key: '、'.join(labels) for key, labels in refs.items()})
    value = _FORMAT_TOKEN.sub('原表', value)
    # Packet excerpts can contain formatted key/value lists. Show the source
    # and position for these rather than repeating the internal representation.
    value = '\n'.join(line for line in value.splitlines()
                       if not (line.lstrip().startswith(('- ', '* ', '• ')) and _RAW_FIELD.fullmatch(line)))
    if verdict:
        tag = re.match(r'^【([^】]+)】\s*', value)
        if tag and (tag[1] == verdict or is_status_word(tag[1]) or tag[1] == '问题'):
            value = value[tag.end():]
    return value.strip()


def recommendation_text(item, labels=None, *, render=None):
    value = render(item.get('recommendation')) if render else presentation_text(item.get('recommendation'), item)
    word = value.strip(' \t\r\n。.!！；;：:【】')
    return '' if is_status_word(word, labels) or word == item.get('conclusion') else value


def coverage_objects(report):
    coverage = report.get('coverage_snapshot') or {}
    objects = [*((coverage.get('packet_v2') or {}).get('objects') or []), *(coverage.get('objects') or [])]
    targets = {}
    for obj in objects:
        if isinstance(obj, dict) and (key := obj.get('object_id')):
            targets[key] = {**targets.get(key, {}), **obj}
    return targets


def material_name(item, target=None, *, table_rows=(), fallback='资料'):
    target = target or {}
    identity = item.get('object_id')
    for value in (target.get('name'), item.get('object_label'), item.get('object_name')):
        name = str(value or '').strip()
        if (name and (name != identity or name == fallback) and name != '资料'
                and not re.fullmatch(r'对象\s*[0-9]+|(?:sha256:|rs_)?[a-fA-F0-9-]{20,}', name)):
            return name
    rows = list(dict.fromkeys(row for row in [
        *(source.get('row_no') for source in target.get('sources') or []),
        *table_rows,
        *(source.get('row') or source.get('row_no') or (source.get('location') or {}).get('row')
          for source in item.get('basis') or [] if isinstance(source, dict) and source.get('role') == 'object_original'),
    ] if type(row) is int and row > 0))
    return '第 ' + '、'.join(map(str, rows)) + ' 行' if rows else fallback


def batch_material_name(frozen, fallback):
    group = frozen.get('group_key')
    if group:
        return str(group)
    return material_name({}, table_rows=frozen.get('row_indices', ()), fallback=fallback)


def _ledger(part, report, items, names):
    display = report.get('display') or {}
    visible = part.statuses or display.get('shown') or DEFAULT_SHOWN
    labels = report_status_labels(report, part.labels)
    judgments = {(item.get('object_id'), item.get('check_id')): status(item) for item in items}
    rows = []
    for item in _selected(part, items):
        code = status(item)
        if code not in visible:
            continue
        withheld = item.get('adoption_status') in ('rejected', 'not_adopted')
        values = dict(object=names[item.get('object_id')],
                      check=item.get('check_label') or '检查项', status=labels[code],
                      conclusion=labels[code],
                      reason='本项没有可发布的结果。' if withheld else
                      presentation_text(item.get('reason'), item, verdict=labels[code]),
                      recommendation='' if withheld else recommendation_text(item, labels),
                      basis='' if withheld else '\n'.join(source_labels(item)))
        row = [_text(values.get(column)) for column in part.columns]
        row.extend(labels[judgments.get((item.get('object_id'), column.key), 'not_checked')]
                   for column in part.judgment_columns)
        rows.append(row)
    return dict(columns=[COLUMNS[column] for column in part.columns] + [col.title for col in part.judgment_columns], rows=rows,
                note=None if rows else '这个范围内没有需要逐条展示的项目。')


def _count(part, report, items):
    selected = _selected(part, items)
    labels = report_status_labels(report, part.labels)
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


def render(blueprint, report, *, sources=None, prose=None, names=None):
    items = report.get('items') or []
    if names is None:
        objects = coverage_objects(report)
        names = {item.get('object_id'): material_name(item, objects.get(item.get('object_id'))) for item in items}
    blocks = []
    for part in blueprint.single.parts:
        block = dict(id=part.id, title=part.title, kind=part.kind)
        if isinstance(part, FixedText):
            block['text'] = part.text
        elif isinstance(part, Ledger):
            block.update(_ledger(part, report, items, names))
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
             'text 不重复 judgments 中的逐项结论。只交 JSON 对象，键为段落编号，'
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
