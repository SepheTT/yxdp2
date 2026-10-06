"""Confirm delivered numeric pairs only; never enumerate missing prose facts."""
import re

from app.services.patient_record_fact_items import LAB_UNIT, NUMBER, PLAN, VITAL_LABELS
from app.services.patient_record_fact_narrative import LAB
from app.services.patient_record_fact_text_rules import DATE

CONTEXT = re.compile(LAB.pattern + r'|化验')
UNIT = r'(?:' + LAB_UNIT + r'|个/[μµu][lL])'


def binding(fields, atom):
    """Return one reversible local occurrence, or decline host ownership.

    Offsets refer to the unchanged atom text. The normal evidence gate expands
    joined atoms to physical units; this function does not assemble new atoms.
    """
    if (atom.get('row_no') is not None or atom.get('table_id') or
            atom.get('method') != 'text_layer' or atom.get('structure_defect') or
            atom.get('quality', {}).get('page_grade') in {'识别失败', '低可信度', '疑似空白'} or
            atom.get('header_no_fact') or re.search(r'病案首页|费用|医嘱|同意|计划|检验报告', atom.get('document_type', ''))):
        return None
    members = atom.get('joined_sources', [])
    if any(b.get('source', {}).get('method') != 'text_layer' or b.get('structure_defect') or
           b.get('quality', {}).get('page_grade') in {'识别失败', '低可信度', '疑似空白'} for b in members):
        return None
    name, value = fields.get('name', ''), fields.get('result', '')
    unit = fields.get('unit')
    if not isinstance(name, str) or not isinstance(value, str) or (unit is not None and not isinstance(unit, str)):
        return None
    if (not name or name in VITAL_LABELS or
            re.search(r'时间|日期|编号|范围|参考|目标|正常值|金额|次数', name) or
            not re.fullmatch(NUMBER, re.sub(r'\s+', '', value)) or
            unit is not None and not re.fullmatch(UNIT, re.sub(r'\s+', '', unit))):
        return None
    # Only whitespace is flexible. No aliases, rounding or value substitution.
    def literal(value):
        return r'\s*'.join(re.escape(c) for c in value if not c.isspace())
    pattern = (r'(?<![A-Za-z\u4e00-\u9fff0-9])(?P<name>' + literal(name) +
               r')\s*[:：]?\s*(?P<result>' + literal(value) + r')')
    if unit:
        pattern += r'\s*(?P<unit>' + literal(unit) + r')'
    pattern += r'\s*(?P<abnormal_flag>[↑↓])?(?=[，,；;。\s]|$)'
    matches = list(re.finditer(pattern, atom['text']))
    if len(matches) != 1:
        return None
    m = matches[0]; text = atom['text']
    left = max(text.rfind(mark, 0, m.start()) for mark in ('。', '；', ';')) + 1
    prefix = text[left:m.start()]
    if (not CONTEXT.search(prefix) and not atom.get('narrative_window')) or PLAN.search(prefix):
        return None
    # Reference/target scope and historical ownership are deliberately declined.
    if re.search(r'参考|正常值|目标|若|如果|假设|例如|示例|既往|曾|年前|月前|入院前|外院|当地医院|院外', prefix):
        return None
    right = re.search(r'[，,；;。]', text[m.end():])
    tail = text[m.end():m.end()+right.start()] if right else text[m.end():]
    if re.search(r'参考|正常值|目标|计划|拟|应达到|需达到', tail):
        return None
    spans = {key: {'start': m.start(key), 'end': m.end(key)} for key in m.groupdict() if m[key]}
    # A date is optional and may only be an explicit result-list introduction.
    # A new sentence/event/date ends sharing; never use document/signature time.
    dates = list(re.finditer(DATE, prefix))
    if len(dates) == 1:
        date = dates[0]
        after = prefix[date.end():]
        if (re.match(r'\s*(?:复查|查)?\s*(?:'+CONTEXT.pattern+r')', after) and
                not re.search(r'入院|出院|签名|医师|手术|治疗|计划', after)):
            for key in ('report_time', 'sampling_time'):
                if fields.get(key) == date.group():
                    spans[key] = {'start': left+date.start(), 'end': left+date.end()}
    return spans


def confirm_delivered(data, refs, dimensions):
    """Freeze eligible facts+needs_review pairs before model repair/filtering.

    Explicit failed/no_fact refs and cross-atom candidates retain old semantics.
    No candidate is created from an unanswered or omitted source item.
    """
    if dimensions is not None and 'lab_result' not in dimensions:
        return [], {}
    from app.services.patient_record_facts import digest, validate_fact
    candidates = []; bindings = {}; owners = {}
    for item in data['facts']:
        ref = item['ref']; atom = refs.get(ref)
        if (not atom or item['dimension'] != 'lab_result' or ref not in data['needs_review'] or
                ref in data['failed'] or ref in data['no_fact'] or item['additional_sources'] or
                item.get('combination_unclear')):
            continue
        spans = binding(item['fields'], atom)
        if not spans:
            continue
        # Raw source slices own the fields. Model-only optional fields are not
        # carried into this independent candidate.
        fields = {k: atom['text'][s['start']:s['end']] for k, s in spans.items()}
        occurrence = digest([atom['atom_id'], {k: spans[k] for k in ('name', 'result')}])
        lo = min(s['start'] for s in spans.values()); hi = max(s['end'] for s in spans.values())
        candidate = {**{k: atom[k] for k in ('atom_id', 'unit_id', 'page_no', 'row_no')},
                     'dimension': 'lab_result', 'fields': fields, 'field_spans': fields,
                     'excerpt': atom['text'][lo:hi], 'uncertain': True, 'combination_unclear': False}
        try:
            validate_fact(candidate, atom, {a['atom_id']: a for a in refs.values()}, host_binding=spans)
        except ValueError:
            continue
        if occurrence in owners:
            index = owners[occurrence]; old = candidates[index]
            old_key = digest([old['atom_id'], old['fields']])
            if len(spans) <= len(bindings[old_key]):
                continue
            del bindings[old_key]; candidates[index] = candidate
        else:
            owners[occurrence] = len(candidates); candidates.append(candidate)
        bindings[digest([atom['atom_id'], fields])] = spans
    return candidates, bindings


def retry_owned(fact, owners, atoms):
    """A reread cannot replace or duplicate a host-owned physical name slot."""
    if fact['dimension'] != 'lab_result':
        return False
    for old in owners:
        if old['atom_id'] != fact['atom_id'] or old['fields']['name'] != fact['fields']['name']:
            continue
        text = atoms[fact['atom_id']]['text']; name = fact['fields']['name']
        spans = old['prose_lab_binding']
        positions = [m.start() for m in re.finditer(re.escape(name), text)]
        if positions == [spans['name']['start']]:
            return True
        proposed = binding(fact['fields'], atoms[fact['atom_id']])
        if not proposed or proposed['name'] == spans['name']:
            return True
    return False
