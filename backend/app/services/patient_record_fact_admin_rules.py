"""Literal administrative fields that an incomplete model inventory cannot erase."""
import re


# These are form metadata, not arbitrary narrative colon clauses or scale items.
TEXT_LABELS = {
    '样本号', '标本号', '标本类型', '病人类别', '接收时间', '报告时间', '采样时间',
    '申请医生', '科室', '标本说明', '检测系统', '实验室', '联系电话', '申请单号',
    '来源', '检查设备', '入室时间', '出室时间', '手术者', 'Ⅰ助', 'Ⅱ助',
    '手术级别', '切口愈合等级', '麻醉方法', '麻醉方式', 'ASA分级',
    '病人及家属的特殊要求', '其他特殊情况及处理', '喉罩类型', '大小',
}
LABEL = re.compile(r'(' + '|'.join(
    r'[ \t]*'.join(map(re.escape, name)) for name in sorted(TEXT_LABELS, key=len, reverse=True)
) + r')[ \t]*[:：][ \t]*')


def text_fields(atom):
    # Table columns are not inline label/value pairs. Keep their physical gate.
    if atom.get('row_no') is not None or atom.get('header_no_fact'):
        return []
    if not re.search(r'检验|检查|手术|麻醉|核查', atom.get('document_type', '')):
        return []
    text = atom['text']; matches = list(LABEL.finditer(text)); fields = []
    for i, match in enumerate(matches):
        end = matches[i+1].start() if i+1 < len(matches) else len(text)
        value = re.split(r'[\n，,；;。]|(?:^|\s+)[A-Za-z\u4e00-\u9fff][^\s:：]{0,20}[:：]',
                         text[match.end():end], maxsplit=1)[0].strip()
        if value and len(value) <= 80:
            fields.append({'name': match[1], 'value': value})
    return fields


def repair(result, refs, dimensions):
    """Copy explicit metadata/count cells, then use the normal evidence gates.

    An explicit unreadable, ambiguous, unanswered or contradictory model receipt
    is never promoted. Only an answered no_fact/extracted source is eligible.
    """
    if dimensions and 'basic_info' not in dimensions:
        return result
    from app.services.patient_record_facts import is_placeholder
    from app.services.patient_record_fact_aggregates import matrix_bindings, compact
    outcomes = {o['atom_id']: o for o in result['outcomes']}
    for atom in refs.values():
        outcome = outcomes.get(atom['atom_id'])
        if not outcome or outcome['status'] not in {'no_fact', 'extracted'}:
            continue
        if atom.get('header_no_fact'):
            continue
        candidates = []
        for fields in text_fields(atom):
            if is_placeholder(fields['value'], 'basic_info'):
                continue
            candidates.append({'fields': fields, 'field_spans': fields,
                               'excerpt': atom['text'], 'uncertain': False})
        # Narrowly recover the observed surgical count matrix. The shared
        # matrix validator binds name/value/phase to distinct physical columns;
        # blank columns, signatures, unaligned rows and scores are ineligible.
        headers = atom.get('header_columns', []); cells = atom.get('cells', [])
        if (re.search(r'手术|核查', atom.get('document_type', ''))
                and atom.get('rule_aligned') and not atom.get('irregular')
                and len(headers) == len(cells)):
            for start, header in enumerate(headers):
                if compact(header) not in {'品名', '器械名称'}:
                    continue
                name = cells[start].strip()
                if not name or is_placeholder(name, 'basic_info'):
                    continue
                for i, col, phase, value in matrix_bindings(atom, name):
                    candidates.append({'fields': {'name': compact(name)+'（'+phase+'）', 'value': value},
                        'field_spans': {'value': value},
                        'field_columns': {'name': [i], 'value': [col], 'phase': [col]},
                        'excerpt': atom.get('source_text', atom['text']), 'uncertain': True})
        existing = {compact(c['fields'].get('name', '')) for c in result['facts']
                    if c['atom_id'] == atom['atom_id'] and c['dimension'] == 'basic_info'}
        for candidate in candidates:
            if compact(candidate['fields']['name']) in existing:
                continue
            result['facts'].append({**{k: atom[k] for k in ('atom_id', 'unit_id', 'page_no', 'row_no')},
                                   'dimension': 'basic_info', **candidate})
            existing.add(compact(candidate['fields']['name']))
            outcome['status'] = 'extracted'
    return result
