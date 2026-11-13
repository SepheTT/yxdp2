"""Host-owned, finding-local evidence floor shared by general execution routes.

Proves delivery/input provenance, not the semantic correctness of a judgement.
The existing table matchers are the sole quote/record matching implementation.
"""
from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any

from app.services.table_finding_evidence import (
    child_basis, record_basis, object_original_quotes, without_object_quotes, ORIGINAL_QUOTE_LINE,
)

DEFAULT_CONCLUSION_TERMS = ('不合理', '有问题', '不符合', '禁用', '不推荐', '不适用', '范围外', '超出审核范围')
REASONS = {
    'basis_missing': '这条判断没有可核对的资料原文或审核对象原文。',
    'source_text_required': '这个检查项必须有资料原文；审核对象原文不能替代。',
    'citation_rejected': '引用的资料、页码或原文未在本次运行真实返回，需人工核实。',
    'item_manual': '逐项结果包含需人工核实或已降级判断。',
    'summary_inconsistent': '平台按逐项结果改写总体结论，避免总体合理掩盖逐项问题。',
    'summary_unsupported': '下面没有一条已核对依据的判断。',
    'answer_source_missing': '答案没有给出可核对的资料原文。',
}


def evidence_config(version: dict | None) -> dict:
    version = version or {}
    raw = version.get('skill_config') or version.get('skill_config_json') or version
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {}
    return raw if isinstance(raw, dict) else {}


def merge_evidence_versions(parent, child):
    """A wrapper cannot weaken its selected reviewer's item requirements."""
    configs = [evidence_config(parent), evidence_config(child)]
    requirements = {}
    terms = []
    for config in configs:
        validate_evidence_config(config)
        terms.extend(config.get('conclusion_terms', []))
        terms.extend((config.get('conclusion_format') or {}).get('values', []))
        for entry in config.get('evidence_requirements', []):
            key = entry['item'].strip()
            if key not in requirements or entry['require'] == 'source_text':
                requirements[key] = {'item': key, 'require': entry['require']}
    return {'skill_config': {'evidence_requirements': list(requirements.values()),
                            'conclusion_terms': list(dict.fromkeys(terms))}}


def validate_evidence_config(config: dict) -> None:
    requirements = config.get('evidence_requirements', [])
    if not isinstance(requirements, list) or len(requirements) > 100:
        raise ValueError('evidence_requirements 必须是最多100个检查项的列表')
    seen = set()
    for entry in requirements:
        if (not isinstance(entry, dict) or set(entry) != {'item', 'require'}
                or not isinstance(entry['item'], str) or not entry['item'].strip()
                or len(entry['item']) > 120 or entry['require'] not in ('source_text', 'record')
                or entry['item'].strip() in seen):
            raise ValueError('依据要求必须填写唯一检查项及 source_text / record')
        seen.add(entry['item'].strip())
    terms = config.get('conclusion_terms', [])
    if (not isinstance(terms, list) or len(terms) > 100
            or any(not isinstance(t, str) or not t.strip() or len(t) > 120 for t in terms)):
        raise ValueError('conclusion_terms 必须是结论词列表')
    fmt = config.get('conclusion_format')
    if fmt is not None and (not isinstance(fmt, dict) or not isinstance(fmt.get('label'), str)
            or not fmt['label'].strip() or not isinstance(fmt.get('values'), list)
            or not fmt['values'] or any(not isinstance(t, str) or not t.strip() for t in fmt['values'])):
        raise ValueError('conclusion_format 必须声明 label 和 values')


def text_answer_contract(version):
    version = version or {}
    raw = version.get('output_schema') or version.get('output_schema_json') or {}
    if isinstance(raw, str):
        raw = json.loads(raw)
    from app.services.result_display import is_check_contract
    contract = raw.get('result_contract') or {}
    return contract.get('kind') == 'text' and not is_check_contract(contract)


def evidence_prompt(version=None):
    config = evidence_config(version)
    if text_answer_contract(version):
        return ('\n按用户的问题和输出要求交付回答，不套检查台账，不把答案改成检查项。'
                '每段有来源的回答须紧跟本次真实读取的出处：source_ref，或文件名、页码和逐字原文；'
                '结论与其出处放在一起。只依据真实交付的来源回答，提问中的药名或问题本身不能证明资料结论。'
                '来源不足的部分明确说明，已核对的其余回答和出处照常保留。')
    return ('\n判断类结论必须逐项写检查项、结论、理由和依据。依据可用本次工具真实返回的资料原文'
            '（文件名、页码、原文、source_ref），或本次审核对象原文（字段/行号/原值）。'
            '不要编造引用，不要把提示词和示例当审核对象。无依据写需人工。'
            '只对用户要求的检查项下结论，不自行增加审核项目。需求之外的观察写为附注/提示，'
            '结构化输出沿用 notes:[{text}] 说明栏；附注不参与总体结论派生，不使对象变需人工。'
            '范围内的资料缺口、未检查或需人工不能藏入附注。'
            '对象原文可写第N行 列名：“单元格值”，多行同列可写第N–M行 列名：A、B、C；'
            '列表每项必须来自本对象该列，不改数字，不跨对象。\n'
            '检查项依据要求：' + json.dumps(config.get('evidence_requirements', []), ensure_ascii=False))


def original_records(value: Any) -> dict:
    """Only host-supplied original inputs; never call with generated/model text."""
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            parsed = None
        if isinstance(parsed, (dict, list)):
            return original_records(parsed)
        rows, passages = [], []
        nested_input = False
        table_row = None
        for index, line in enumerate(value.splitlines(), 1):
            if not line.strip():
                continue
            marker = re.fullmatch(r'\s*原表第\s*(\d+)\s*行\s*[:：]\s*', line)
            if marker:
                table_row = {'row': int(marker[1]), 'fields': {}}
                rows.append(table_row)
                continue
            label, sep, content = line.partition('：')
            if not sep:
                label, sep, content = line.partition(':')
            if sep and content.strip().startswith(('{', '[')):
                nested = original_records(content.strip())
                for row in nested['rows']:
                    row['_object_scope'] = (index, row.get('_object_scope'))
                rows.extend(nested['rows'])
                passages.extend(nested.get('passages', []))
                nested_input = True
            else:
                if table_row is not None and sep:
                    table_row['fields'][label.strip()] = content.strip()
                elif table_row is not None and table_row['fields']:
                    key = next(reversed(table_row['fields']))
                    table_row['fields'][key] += '\n' + line
                else:
                    rows.append({'row': index, 'fields': {label.strip() if sep else '原文': content.strip() if sep else line}})
        # Plain text is this run's original passage, including line breaks and
        # field labels. Embedded structured objects retain separate scopes.
        return {'rows': rows, 'passages': passages if nested_input else [value]}
    if isinstance(value, dict) and isinstance(value.get('rows'), list):
        rows = [deepcopy(r) for r in value['rows'] if isinstance(r, dict)
                and isinstance(r.get('fields'), dict) and isinstance(r.get('row'), int)]
        passages = value.get('passages')
        if not isinstance(passages, list):
            passages = ['\n'.join('，'.join(f'{k}：{v}' for k, v in r['fields'].items()) for r in rows)]
        return {'rows': rows, 'passages': [p for p in passages if isinstance(p, str)]}
    rows, passages = [], []
    def walk(obj, path=''):
        if isinstance(obj, dict) and isinstance(obj.get('rows'), list):
            original = original_records(obj)
            for row in original['rows']:
                row['_object_scope'] = (len(passages), row.get('_object_scope'))
            rows.extend(original['rows'])
            passages.extend(original['passages'])
            return
        if isinstance(obj, dict):
            fields = {str(k): str(v) for k, v in obj.items() if isinstance(v, (str, int, float)) and not isinstance(v, bool)}
            if fields:
                rows.append({'row': len(rows) + 1, 'fields': fields})
            for k, v in obj.items():
                if isinstance(v, (dict, list)):
                    walk(v, path + '.' + str(k))
                elif isinstance(v, str) and v.strip().startswith(('{', '[')):
                    try:
                        nested = json.loads(v)
                    except ValueError:
                        continue
                    walk(nested, path + '.' + str(k))
        elif isinstance(obj, list):
            for v in obj:
                walk(v, path)
    walk(value)
    return {'rows': rows, 'passages': passages}


def append_original_input(records, content):
    """Capture a successful current-upload read without joining distinct inputs."""
    original = original_records(content)
    scope = len(records.get('passages', []))
    for row in original['rows']:
        row['_object_scope'] = ('upload', scope, row.get('_object_scope'))
    records['rows'].extend(original['rows'])
    records.setdefault('passages', []).extend(original['passages'])


def delivered_sources(registry, refs=None) -> list[dict]:
    if registry is None:
        return []
    return [r.to_public() for r in registry.receipts
            if (refs is None or r.source_ref in refs) and r.excerpt
            and r.origin_run_id == registry.run_id and r.registry_id == registry.registry_id]


SUMMARY_LINE = re.compile(r'^\s*(?:#{1,6}\s*)?(?:总体结论|综合结论|总结论|总体评价)\s*[:：]')


def _check_label(text):
    return re.sub(r'\s+', '', re.split(r'[:：]|[（(]', re.sub(
        r'^\s*(?:#{1,6}\s*)?(?:\d+[.、)）]\s*)?', '', text))[0]).strip()


def _requested_labels(version):
    # Reuse explicit user lists / existing item requirements. Never invent
    # domain check names or infer a checklist from free-form clinical prose.
    labels = [e['item'] for e in evidence_config(version).get('evidence_requirements', [])]
    for line in str((version or {}).get('logic_notes') or '').splitlines():
        if re.match(r'^\s*\d+[.、)）]\s*', line):
            labels.append(_check_label(line))
    return [_check_label(label) for label in labels if _check_label(label)]


def scope_note(text, *, version=None, label=''):
    """Explicit scope explanations are notes, never hidden required checks."""
    label = _check_label(label or next(iter(text.splitlines()), ''))
    if any(label and (label in required or required in label) for required in _requested_labels(version)):
        return False
    visible = '\n'.join(line for line in text.splitlines() if not re.match(
        r'^\s*(?:[-*]\s*)?(?:依据|来源|原文|引用|审核对象原文|(?:原表)?第\s*\d+\s*行)', line))
    visible = re.sub(r'(?:并未|并不|没有|未|不)超出', '', visible)
    return bool(re.search(r'(?:超出|不在|不属于|不属)[^。；;\n]{0,24}(?:用户|需求)[^。；;\n]{0,24}(?:审核|检查)?范围(?:内)?', visible)
                or re.match(r'^\s*(?:#{1,6}\s*)?(?:附注|提示|备注)(?:\s*[:：（(]|\s*$)', text))


def _scope_notes(text, version):
    # Keep a whole numbered check together, including its evidence/limitations.
    boundaries = [m.start() for m in re.finditer(
        r'(?m)^\s*(?:#{1,6}\s*)?(?:\d+[.、)）]\s*|(?:附注|提示|备注)(?=\s*[:：（(]|\s*$))', text)]
    starts = sorted(set([0, *boundaries]))
    ranges = []
    for i, start in enumerate(starts):
        end = starts[i+1] if i+1 < len(starts) else len(text)
        section = text[start:end].strip()
        if section and not SUMMARY_LINE.match(section) and scope_note(section, version=version):
            ranges.append((start, end, section))
    return ranges


def _terms(config):
    fmt = config.get('conclusion_format') or {}
    return tuple(dict.fromkeys((*DEFAULT_CONCLUSION_TERMS, *config.get('conclusion_terms', []), *fmt.get('values', []))))


def _table_row(line):
    return line.lstrip().startswith('|') and line.count('|') >= 2


def _table_structure_lines(lines):
    structure = set()
    for i, line in enumerate(lines):
        if re.fullmatch(r'\s*\|(?:\s*:?-+:?\s*\|)+\s*', line):
            structure.add(i)
            if i and _table_row(lines[i - 1]):
                structure.add(i - 1)
    return structure


def _without_table_structure(text):
    lines = text.splitlines(keepends=True)
    structure = _table_structure_lines(lines)
    return ''.join(line for i, line in enumerate(lines) if i not in structure)


def _without_tallies(text, terms):
    for term in terms:
        text = re.sub(re.escape(term) + r'\s*(?:数量|数|合计|共计|共|计)?\s*[:：=]?\s*\d+\s*'
                      r'(?:张|项|例|份|条|个|处|人次|次)?(?!\s*[\d.a-zA-Zμ%/])', '', text)
    return text


def business_verdict(text):
    clean = re.sub(r'\*\*|__|`', '', _without_table_structure(str(text or '')))
    clean = re.sub(r'《[^》]*》', '', clean)
    clean = re.sub(r'(?:未发现|未见|不存在|并非|不是|不据此判|不判)\s*不合理', '', clean)
    clean = re.sub(r'(?:无|不)需人工(?:核实|核对|复核)?', '', clean)
    clean = _without_tallies(clean, (*DEFAULT_CONCLUSION_TERMS, '需人工'))
    if '需人工' in clean:
        return '需人工'
    if re.search(r'(?:^|[:：]|结论为|判定为|判为|故判)\s*不合理', clean):
        return '不合理'
    return None


def _judgement(text, config):
    clean = re.sub(r'\*\*|__|`', '', _without_table_structure(text))
    clean = re.sub(r'《[^》]*》', '', clean)
    if SUMMARY_LINE.match(clean) or re.search(r'结论\s*[:：]\s*合理', clean):
        return True
    for term in _terms(config):
        # Explicitly negated judgements do not become negative findings merely
        # because they contain a default keyword. No domain inference here.
        candidate = re.sub(r'(?:未发现|未见|不存在|并非|不是)\s*' + re.escape(term), '', clean)
        # A tally such as "不合理数量：0" or "不合理 3 张" counts judgements made
        # elsewhere; it is not a judgement itself. "不合理：40mg" still is.
        candidate = _without_tallies(candidate, (term,))
        if term in candidate:
            return True
    return False


def _source_leadin(line):
    """Accept only a whole bibliographic introduction, never a claim."""
    match = re.fullmatch(
        r'(?:根据|依据|参考|见|摘自|来自|按照)\s*'
        r'(?:《[^《》\n]+》|[^《》\s，,；;。！？!?（）()“”"‘’\'：:]+?\.(?i:pdf|docx?|xlsx?|pptx?|txt|md|csv))\s*'
        r'(?:说明书|指南|文件|报告|通知|手册|规程|标准|目录)?\s*'
        r'(?P<metadata>（[^（）\n]+）|\([^()\n]+\))?\s*'
        r'(?P<locator>(?:第\s*[0-9零〇一二三四五六七八九十百千万两]+\s*[页节章]\s*)*'
        r'(?:(?:“[^“”\n]+”|「[^「」\n]+」|"[^"\n]+"|\'[^\'\n]+\'|[\u3400-\u9fffA-Za-z、/· -]+)'
        r'(?:项|部分|一节))?\s*(?:内容|原文)?)\s*[:：]', line)
    if not match:
        return False
    # Titles/filenames are opaque identifiers. Specifications (including doses)
    # belong only in the metadata brackets; numeric facts elsewhere fail closed.
    locator = re.sub(r'第\s*[0-9零〇一二三四五六七八九十百千万两]+\s*[页节章]', '', match['locator'])
    section = re.sub(r'一节\s*(?:内容|原文)?$', '', locator)
    if re.search(r'\d|[零〇一二三四五六七八九十百千万两]', section):
        return False
    remaining = (match['metadata'] or '') + locator
    return not re.search(
        r'[。；;！？!?]|可以|慎用|禁用|建议|必须|不得|不能|不宜|需要|[应须宜能需是为可会有无不]|每|最|'
        r'合理|正确|有效|安全|正常|异常|可行|减量|增量|'
        r'\b(?:is|are|must|should|can|has|have)\b', remaining, re.I)


def _structural_answer_line(line, config):
    """Only whole titles, colon labels and source introductions are structure."""
    match = re.fullmatch(r'\s*(?:#{1,6}\s+(.+?)\s*#*|\*\*([^*\n]+[:：])\*\*|__([^_\n]+[:：])__)\s*', line)
    title = next(value for value in match.groups() if value is not None).strip() if match else line.strip()
    if _source_leadin(title):
        return True
    if not match:
        return False
    title = re.sub(r'^(?:[一二三四五六七八九十百]+[、.．]|\d+(?:\.\d+)*(?:[、.．)）]|\s+))\s*', '', title)
    if re.fullmatch('(?:' + TODO_HEADING.pattern + r')(?:事项|清单|列表)?[:：]?', title):
        return True
    # Fail closed for locators, numeric facts, sentence punctuation and
    # predicates/modality. These are language forms, not domain verdict rules.
    if (not re.fullmatch(r'[\w\s/、（）()·-]+[:：]?', title)
            or re.search(r'\d|根据|请|务必|必须|建议(?=[^：:\s])|应该|应当|不得|不能|可以|需要|慎|勿|[应须宜能需是有无不]|每[日天次]|最[多少]|至[多少]|\b(?:is|are|must|should|can|has|have)\b', title, re.I)
            or _judgement(title, config)):
        return False
    return True


def _sections(text, config, *, answer_mode=False, literal_headings=False):
    # A numbered heading always starts a new check, including a neutral one:
    # its citations may never support the previous negative check.
    lines = text.splitlines(keepends=True)
    structure = _table_structure_lines(lines)
    has_summary = any(SUMMARY_LINE.match(re.sub(r'\*\*|__|`', '', line)) for line in lines)
    def judgement(value):
        return _judgement(value, config) or (has_summary and business_verdict(value) == '需人工')
    starts = [0] if answer_mode and text.strip() and not _table_row(lines[0]) else []
    table_boundaries = []
    offset = 0
    for index, line in enumerate(lines):
        if _table_row(line):
            table_boundaries.extend((offset, offset + len(line)))
            if index not in structure and (judgement(line) or answer_mode and _has_answer_content(line)):
                starts.append(offset)
            offset += len(line)
            continue
        clean = re.sub(r'\*\*|__|`', '', line)
        is_heading = bool(re.match(r'^\s*(?:#{1,6}\s*)?(?:\d+[.、)）]|[-*]\s)\s*', clean))
        # Bullet fields belong to the same item; its reason and citation must
        # stay together. A numbered check still starts a separate evidence unit.
        if re.match(r'^\s*[-*]\s*(?:理由(?:/依据)?|依据(?:原文)?|引用原文|原文|审核对象原文|检查项|说明)\s*[:：]', clean):
            is_heading = False
        # Quote/source lines are not conclusions, even when quoting a term.
        is_basis = bool(re.match(r'^\s*(?:[-*]\s*)?(?:(?:依据(?:原文)?|引用原文|原文|审核对象原文|理由(?:/依据)?|检查项|说明|补充说明|辅助资料)(?:[（(][^）)]*[）)])?\s*[:：]|(?:原表)?第\s*\d+\s*(?:[–—\-~～至]\s*\d+\s*)?行)', clean))
        if is_basis:
            is_heading = False
        if answer_mode and not is_basis and (re.match(r'^\s*#{1,6}\s+', clean)
                or index and not lines[index-1].strip() and clean.strip()
                    and not re.match(r'^\s*#{1,6}\s+', next(
                        (v for v in reversed(lines[:index]) if v.strip()), ''))):
            starts.append(offset)
        if is_heading or (judgement(clean) and not is_basis):
            # Distinct judgement sentences on one line remain distinct checks.
            pieces = list(re.finditer(r'[^。；;\n]+[。；;]?', line))
            for p in pieces:
                if judgement(p.group()) and not is_basis:
                    starts.append(offset + p.start())
            if is_heading and not any(offset <= s < offset + len(line) for s in starts):
                starts.append(offset)
        offset += len(line)
    starts = sorted(set(starts))
    check_start = None
    for index, start in enumerate(starts):
        end = starts[index+1] if index+1 < len(starts) else len(text)
        # Each data row is an independent check. Neither table headings nor
        # adjacent neutral rows may supply its verdict or evidence.
        end = min((p for p in table_boundaries if start < p < end), default=end)
        end = start + len(text[start:end].rstrip())
        section = text[start:end].strip()
        if not section:
            continue
        if _table_row(section.splitlines()[0]):
            check_start = None
        numbered = bool(re.match(r'^\s*(?:#{1,6}\s*)?\d+[.、)）]\s*', section))
        if numbered:
            check_start = start
        # Extraction entries also carry independently claimed original text.
        # Verify each quoted bullet even when its heading has no verdict term.
        content = section if literal_headings else re.sub(r'(?m)^\s*(?:#{1,6}\s+[^\n]*|[-*_]{3,}\s*)$', '', section)
        if (answer_mode and _has_answer_content(content)) or judgement(section.splitlines()[0]) or (re.match(r'^\s*(?:#{1,6}\s*)?(?:\d+[.、)）]|[-*]\s)', section)
                                                  and ORIGINAL_QUOTE_LINE.search(section)):
            if check_start is not None:
                start = check_start
                section = text[start:end].strip()
                check_start = None
            yield start, end, section


def qualify_basis(section, *, config, record, source_basis, rejected=()):
    """The shared decision rule; readers supply only identity-checked bases."""
    source_only = any(e.get('require') == 'source_text' and (e['item'].strip() in section
                      or any(e['item'].strip() == b.get('column_name') for b in record))
                      for e in config.get('evidence_requirements', []))
    gaps = []
    visible = '\n'.join(line for line in section.splitlines()
                        if not re.match(r'^\s*(?:[-*]\s*)?(?:依据|引用|原文)', line))
    if business_verdict(visible) == '需人工':
        gaps.append('item_manual')
    if rejected:
        gaps.append('citation_rejected')
    if source_only and not source_basis:
        gaps.append('source_text_required')
    elif not source_basis and not record:
        gaps.append('basis_missing')
    return ('source_text' if source_only else 'record'), gaps


def _check(section, *, config, records, sources, run_id, rejected_claims=(), read_windows=()):
    original_quotes = object_original_quotes(section, records)
    remaining = without_object_quotes(section, original_quotes)
    source_basis, rejected = child_basis(remaining, sources, run_id, read_windows=read_windows)
    record = [b for _, _, bases in original_quotes for b in bases]
    record.extend(record_basis(records, remaining, rejected=rejected))
    rejected.extend(rejected_claims)
    requirement, gaps = qualify_basis(section, config=config, record=record, source_basis=source_basis, rejected=rejected)
    display = re.sub(r'\[\[source:[^\]]+\]\]', '', section)
    conclusion = next((line for line in display.splitlines() if _judgement(line, config)), display.splitlines()[0])
    return dict(conclusion=conclusion, reason=display,
                verdict='需人工' if gaps else '已核对依据', require=requirement,
                basis=[*source_basis, *record], gap_reasons=gaps,
                review_reasons=[REASONS[g] for g in gaps], rejected_citations=rejected)


def _has_answer_content(text):
    # A bound QA answer is not exempt just because it avoids verdict keywords.
    # Only greetings and whole no-answer/status clauses are exempt. Removing
    # these clauses cannot hide an affirmative answer elsewhere in the output.
    clean = re.sub(r'\[\[source:[^\]]+\]\]|\*\*|__|`', '', text).strip()
    clauses = re.split(r'[。！!？?\n]+', clean)
    no_answer = re.compile(
        r'(?:你好|您好|谢谢|感谢|不客气|再见|好的|收到)[，,\s]*|'
        r'(?:很高兴为你服务|有什么可以帮助您|请提供需要查询的问题|请补充资料)|'
        r'(?:完整)?文字结果|(?:文件|报告|结果)?(?:已生成|已完成)|处理完毕|done|ok|'
        r'(?:资料未提及|未检索到相关资料|没有检索到相关资料|未找到相关资料)'
        r'(?:[，,；;\s]*(?:需人工核实|需人工核对|无法给出结论|无法判断|请补充资料))*')
    return any(c.strip() and not no_answer.fullmatch(c.strip()) for c in clauses)


def _answer_floor(text, *, sources, run_id, rejected_claims=(), allow_source_markers=False, read_windows=()):
    # Legacy routes retain their visible-verbatim floor. Ordinary text may also
    # bind a marker to a complete receipt window actually sent in this run.
    visible = re.sub(r'\[\[source:[^\]]+\]\]', '', text)
    basis, rejected = child_basis(visible, sources, run_id, read_windows=read_windows)
    compact = re.sub(r'\s+', '', visible)
    # A literal quote can start/end inside its first/last unit. child_basis
    # stores those full unit excerpts for cross-unit matches, so requiring the
    # whole excerpt to appear in the answer would reject a genuine subrange.
    cross_refs = set()
    if read_windows:
        from app.services.table_finding_evidence import delivered_quote_basis
        for quote in re.findall(r'[“「"]([^”」"\n]+)[”」"]', visible):
            for source in sources:
                matched = delivered_quote_basis(quote, source, read_windows)
                if len(matched) > 1:  # Only the exact cross-unit path, never single-unit fuzzy matching.
                    cross_refs.update(s['source_ref'] for s, _ in matched)
    basis = [b for b in basis if re.sub(r'\s+', '', b['quote']) in compact or b['source_ref'] in cross_refs]
    if allow_source_markers:
        sent = [s for s in sources if s.get('actually_sent') is True and s.get('origin_run_id') == run_id]
        marker_basis, marker_rejected = child_basis(text, sent, run_id, read_windows=read_windows)
        refs = set(re.findall(r'\[\[source:([^\]]+)\]\]', text))
        basis.extend(b for b in marker_basis if b['source_ref'] in refs and b not in basis)
        rejected.extend(r for r in marker_rejected if r not in rejected)
    rejected.extend(rejected_claims)
    gaps = ['citation_rejected'] if rejected else []
    if not basis:
        gaps.append('answer_source_missing')
    return dict(conclusion=visible.splitlines()[0], reason=visible,
                verdict='需人工' if gaps else '已核对依据', require='source_text',
                basis=basis, gap_reasons=gaps, review_reasons=[REASONS[g] for g in gaps],
                rejected_citations=rejected, derived_from='text_answer')


def _ordinary_explicit_claim_rejections(text, sources):
    # A valid marker proves a delivered origin, never a false visible locator.
    from app.services.table_finding_evidence import _same_document
    from app.services.tool_runtime.kb_citation_audit import _canonical_title
    rejected = []
    citations = list(re.finditer(r'《([^》]{1,160})》(?:\s*[,，]?\s*第\s*(\d+)\s*页)?', text))
    for citation in citations:
        if not any(_same_document(citation[1], s['document_name'], _canonical_title) for s in sources):
            rejected.append(dict(document_name=citation[1], reason='child_visible_citation_rejected'))
    marker_refs = set(re.findall(r'\[\[source:([^\]]+)\]\]', text))
    marked = [s for s in sources if s['source_ref'] in marker_refs]
    for page in re.finditer(r'第\s*(\d+)\s*页', text):
        if not any(c.start() <= page.start() < c.end() for c in citations) and marked:
            if not any(s['page_no'] == int(page[1]) for s in marked):
                rejected.append(dict(page_no=int(page[1]), reason='child_visible_citation_rejected'))
    return rejected


MANUAL_MARK = '【需人工】'


def _mark_manual(section):
    # Text consumers (chat, exports, batch reports) read output directly, so the
    # downgraded item keeps a short marker in place; its reasons go to manual_review.
    if _table_row(section.splitlines()[0]):
        return re.sub(r'^(\s*\|\s*)', r'\1' + MANUAL_MARK, section)
    return MANUAL_MARK + section


# Ordinary text only: totals and grades are computed from the item lines above
# them, and the model's own to-verify list is already manual. They need no
# citation of their own. Conclusions and advice add new claims, so they still do.
DERIVED_LABEL = re.compile(r'^[\s>|*#\-]*(?:综合得分|总分|合计|小计|评价等级|综合等级)')
DERIVED_HEADING = re.compile(r'汇总|合计|总分|评价等级|综合等级')
TODO_HEADING = re.compile(r'需人工核实|待核实|需人工核对|待人工')
DERIVED_MARK = '【推算】'
DERIVED_NOTE = '（本节为推算，未逐句核对出处）'


def _headings_at(text, start):
    """Markdown heading lines in scope at `start`, outermost first."""
    stack = []
    for m in re.finditer(r'(?m)^(#{1,6})\s+(.*)$', text):
        if m.start() > start:
            break
        stack = [h for h in stack if h[0] < len(m[1])] + [(len(m[1]), m[0])]
    return [line for _, line in stack]


def _derived_kind(section, headings):
    if any(TODO_HEADING.search(h) for h in headings):
        return 'todo'
    heading = next((h for h in headings if DERIVED_HEADING.search(h)), None)
    if heading is not None:
        return heading
    body = _body_line(section)
    return 'label' if DERIVED_LABEL.match(re.sub(r'\*\*|__|`', '', body)) else None


def _body_line(section):
    return next((l for l in section.splitlines() if l.strip() and not re.match(r'^\s*#{1,6}\s', l)), '')


def _mark_derived(section):
    body = _body_line(section)
    return section.replace(body, _mark_manual(body).replace(MANUAL_MARK, DERIVED_MARK, 1), 1)


def manual_review(findings):
    """A separate delivery section; never splice platform reasons into model prose."""
    return dict(title='需人工核实', items=[dict(label=f.get('conclusion') or '本次结果',
        reasons=list(f.get('review_reasons') or [])) for f in findings if f.get('gap_reasons')])


def audit_evidence_floor(text: str, *, version=None, records=None, sources=(), run_id='', rejected_claims=(),
                         source_required=None, allow_source_markers=False, read_windows=()) -> dict:
    config = evidence_config(version)
    # Invalid historical configs cannot silently weaken the floor.
    validate_evidence_config(config)
    raw_schema = (version or {}).get('output_schema') or (version or {}).get('output_schema_json') or {}
    raw_schema = json.loads(raw_schema) if isinstance(raw_schema,str) else raw_schema
    answer_shape = raw_schema.get('author_shape') or {}
    # A confirmed answer delivery has no overall check judgement. Historical
    # unshaped material extractors retain their original-input quote contract.
    answer_contract = (text_answer_contract(version) and source_required is True
                       and bool(answer_shape) and not answer_shape.get('conclusion'))
    if allow_source_markers:
        sources = [s for s in sources if s.get('actually_sent') is True and s.get('origin_run_id') == run_id]
    raw = str(text or '')
    note_ranges = _scope_notes(raw, version)
    summary_notes = [{'text': section} for _, _, section in note_ranges]
    scoped = raw
    for start, end, _ in reversed(note_ranges):
        scoped = scoped[:start] + ''.join('\n' if c == '\n' else ' ' for c in scoped[start:end]) + scoped[end:]
    findings = []
    patches = [(start, end, '附注（不参与总体结论）：\n' + section + '\n') for start, end, section in note_ranges]
    summaries = []
    derived, noted = [], set()
    # Mask only for evidence segmentation; retain all display text, offsets and
    # the original heading hierarchy used by derived/todo sections below.
    # literal_headings preserves factual titles but must not revive separators.
    floor_text = ''.join(''.join('\n' if c == '\n' else ' ' for c in line)
        if allow_source_markers and (_structural_answer_line(line, config)
            or re.fullmatch(r'\s*[-*_－＊＿]{3,}\s*', line)) else line
        for line in scoped.splitlines(keepends=True))
    for start, end, section in _sections(floor_text, config, literal_headings=allow_source_markers,
            answer_mode=answer_contract or allow_source_markers and bool(source_required or any(
                e['require'] == 'source_text' for e in config.get('evidence_requirements', [])))):
        if not answer_contract and SUMMARY_LINE.match(re.sub(r'\*\*|__|`', '', section.splitlines()[0])):
            # An overall line summarises the item judgements below it; it is
            # supported by them, not by a citation of its own.
            summaries.append((start, end, section))
            continue
        local_rejected = [*rejected_claims, *_ordinary_explicit_claim_rejections(section, sources)] if allow_source_markers else rejected_claims
        if answer_contract:
            finding = _answer_floor(section, sources=list(sources), run_id=run_id,
                rejected_claims=local_rejected, allow_source_markers=allow_source_markers, read_windows=read_windows)
        elif (allow_source_markers and not _judgement(section.splitlines()[0], config)
                and not object_original_quotes(section, records or {})):
            finding = _answer_floor(section, sources=list(sources), run_id=run_id,
                rejected_claims=local_rejected, allow_source_markers=True, read_windows=read_windows)
        else:
            finding = _check(section, config=config, records=records or {'rows': []}, sources=list(sources), run_id=run_id,
                rejected_claims=local_rejected, read_windows=read_windows)
        if allow_source_markers:
            source_by_ref = {s['source_ref']: s for s in sources}
            for basis in finding['basis']:
                source = source_by_ref.get(basis.get('source_ref'))
                if source is not None:
                    basis.update(chunk_id=source.get('chunk_id'), delivery_window=source.get('delivery_window'))
            kind = _derived_kind(section, _headings_at(scoped, start))
            # A false citation still downgrades a computed line; only a missing
            # one is excused. Inside the to-verify list nothing is a claim.
            gaps = set(finding['gap_reasons'])
            if gaps and (kind == 'todo' or kind and gaps <= {'answer_source_missing', 'basis_missing'}):
                derived.append(dict(text=section, kind='todo' if kind == 'todo' else 'derived'))
                if kind == 'label':
                    patches.append((start, end, _mark_derived(section)))
                elif kind != 'todo':
                    noted.add(kind)
                continue
        findings.append(finding)
        if finding['gap_reasons']:
            patches.append((start, end, _mark_manual(section)))
    # A material extraction may have no numbering or judgement keywords. Its
    # explicit original-text claims still need the same two-origin check. An
    # existing source-only QA requirement retains its stricter answer floor.
    if (not findings and not summaries and ORIGINAL_QUOTE_LINE.search(scoped)
            and not any(e['require'] == 'source_text' for e in config.get('evidence_requirements', []))):
        finding = _check(scoped, config=config, records=records or {'rows': []}, sources=list(sources),
                         run_id=run_id, rejected_claims=rejected_claims, read_windows=read_windows)
        findings.append(finding)
        if finding['gap_reasons']:
            patches.append((0, 0, MANUAL_MARK))
    supported = any(not f['gap_reasons'] for f in findings)
    manual = any(f['verdict'] == '需人工' for f in findings)
    negative = any(business_verdict(f['conclusion']) == '不合理' and not f['gap_reasons'] for f in findings)
    for start, end, section in summaries:
        line = section.splitlines()[0]
        derived = '需人工' if manual or not supported else '不合理' if negative else '合理' if summary_notes else None
        gaps = ['summary_unsupported'] if not supported else ['item_manual'] if manual else []
        clean_line = re.sub(r'\*\*|__|`', '', line)
        rewritten = line
        if derived and not gaps and (summary_notes or re.search(r'[:：]\s*合理(?:[（(].*)?\s*$', clean_line)):
            rewritten = re.sub(r'([:：])\s*.*$', r'\1' + derived + '（' + REASONS['summary_inconsistent'] + '）', clean_line)
            patches.append((start, start + len(line), rewritten))
        elif gaps:
            patches.append((start, start + len(line), _mark_manual(line)))
        findings.insert(0, dict(conclusion=rewritten, reason=rewritten, verdict='需人工' if gaps else '已核对依据',
            require='derived', basis=[], gap_reasons=gaps, review_reasons=[REASONS[g] for g in gaps],
            rejected_citations=[], derived_from='item_judgements', business_verdict=derived))
    # Keep finding-local record/source semantics (including table sub-runs).
    # This closes the empty-findings hole for evidence-bound text answers only.
    if source_required is None:
        source_required = any(e['require'] == 'source_text' for e in config.get('evidence_requirements', []))
    if not findings and source_required and (_has_answer_content(floor_text) or summary_notes):
        finding = _answer_floor(floor_text if _has_answer_content(floor_text) else raw,
            sources=list(sources), run_id=run_id, rejected_claims=rejected_claims,
            allow_source_markers=allow_source_markers, read_windows=read_windows)
        findings.append(finding)
        if finding['gap_reasons']:
            patches = [(0, 0, MANUAL_MARK)]
    patches.sort()
    output = raw
    for start, end, replacement in reversed(patches):
        output = output[:start] + replacement + output[end:]
    for heading in noted:
        # One note per derived section, on its heading line; never inside a table.
        output = re.sub(r'(?m)^((?:' + re.escape(MANUAL_MARK) + r')?' + re.escape(heading) + r')$',
                        lambda m: m[1] + DERIVED_NOTE, output, count=1)
    result = {'schema_version': 'evidence_floor/v1', 'output': output, 'findings': findings,
              'needs_manual': any(f['gap_reasons'] for f in findings),
              'manual_review': manual_review(findings)}
    if summary_notes:
        result['summary_notes'] = summary_notes
    if derived:
        result['derived_sections'] = derived
    return result


def apply_evidence_floor(result: dict, *, version=None, original_input=None, registry=None, refs=None,
                         sources=None, run_id='', rejected_claims=(), source_required=None, allow_source_markers=False,
                         read_windows=()) -> dict:
    text_before = result.get('output') or ''
    records = original_records(original_input)
    served = delivered_sources(registry, refs) if sources is None else sources
    try:
        structured = json.loads(text_before) if isinstance(text_before, str) else text_before
    except (ValueError, TypeError):
        structured = None
    # Ordinary source-bound text cannot opt out of its answer floor merely by
    # returning JSON-looking prose. Structured/table/report owners keep theirs.
    if isinstance(structured, (dict, list)) and not (allow_source_markers and source_required is True):
        safe, audit = audit_structured_floor(structured, version=version, records=records,
            sources=served, run_id=run_id or getattr(registry, 'run_id', ''), rejected_claims=rejected_claims)
        audit['output'] = json.dumps(safe, ensure_ascii=False) if audit['findings'] else text_before
    else:
        audit = audit_evidence_floor(text_before, version=version, records=records, sources=served,
            run_id=run_id or getattr(registry, 'run_id', ''), rejected_claims=rejected_claims,
            source_required=source_required, allow_source_markers=allow_source_markers, read_windows=read_windows)
    if audit['findings'] or audit.get('summary_notes') or audit.get('derived_sections'):
        result['output'] = audit.pop('output')
        audit['original_output'] = str(text_before)
        result.setdefault('trace', {})['evidence_floor'] = audit
        if registry is not None:
            result['trace'].setdefault('knowledge_grounding_audit', {})['served_sources'] = (
                [{k: v for k, v in source.items() if k != 'actually_sent'} for source in served]
                if allow_source_markers else delivered_sources(registry, refs))
        result['evidence_floor_active'] = True
        # Preserve existing structured/business result contracts.
        if not result.get('output_object'):
            result['output_object'] = audit
        if audit['needs_manual']:
            result.setdefault('warnings', []).append('部分判断缺少已核对依据，已标为需人工。')
    return result


def audit_structured_floor(value, *, version=None, records=None, sources=(), run_id='', rejected_claims=()):
    """Check each object independently; a sibling's citation cannot support it."""
    config = evidence_config(version)
    validate_evidence_config(config)
    audits = []
    summary_notes = []
    def walk(obj):
        if isinstance(obj, list):
            return [walk(v) for v in obj]
        if not isinstance(obj, dict):
            if isinstance(obj, str):
                a = audit_evidence_floor(obj, version=version, records=records, sources=sources, run_id=run_id,
                    rejected_claims=rejected_claims, source_required=False)
                audits.extend(a['findings'])
                return a['output']
            return obj
        if isinstance(obj.get('findings'), list):
            obj = deepcopy(obj)
            active = []
            for finding in obj['findings']:
                label = str(finding.get('check_label') or finding.get('item') or finding.get('title') or '') if isinstance(finding, dict) else ''
                description = '\n'.join(str(finding.get(k) or '') for k in ('reason', 'conclusion')) if isinstance(finding, dict) else str(finding)
                if scope_note(description, version=version, label=label):
                    obj.setdefault('notes', []).append({'text': description})
                else:
                    active.append(finding)
            obj['findings'] = active
        for note in obj.get('notes', []) if isinstance(obj.get('notes'), list) else []:
            if isinstance(note, dict) and isinstance(note.get('text'), str) and note['text'].strip():
                summary_notes.append(deepcopy(note))
        summary_keys = [k for k, v in obj.items() if isinstance(v, str) and
                        (k in ('总体结论', '综合结论', 'overall_verdict', 'summary') or
                         k in ('verdict', 'conclusion') and isinstance(obj.get('findings'), list))]
        if summary_keys and isinstance(obj.get('findings'), list):
            before = len(audits)
            safe = {k: deepcopy(v) if k in (*summary_keys, 'notes', 'summary_notes') else walk(v) for k, v in obj.items()}
            local = audits[before:]
            manual = any(f['verdict'] == '需人工' for f in local)
            negative = any(business_verdict(f['reason']) == '不合理' and not f['gap_reasons'] for f in local)
            derived = '需人工' if manual or not local else '不合理' if negative else '合理' if obj.get('notes') else None
            for key in summary_keys:
                if derived and (obj.get('notes') or re.fullmatch(r'(?:总体结论\s*[:：]\s*)?合理(?:[（(].*)?', obj[key])):
                    safe[key] = derived
                    audits.append(dict(conclusion=key+'：'+derived, reason=REASONS['summary_inconsistent'],
                        verdict='需人工' if derived == '需人工' else '已核对依据', require='derived', basis=[],
                        gap_reasons=['item_manual'] if derived == '需人工' else [],
                        review_reasons=[REASONS['summary_inconsistent']], rejected_citations=[], derived_from='item_judgements'))
            return safe
        direct = {k: v for k, v in obj.items() if isinstance(v, str)}
        judgement_keys = [k for k, v in direct.items() if (_judgement(v, config) or
                          k in ('verdict', 'conclusion', '结论') and v.strip() in ('合理', '不合理', '需人工'))
                          and k not in ('quote', 'excerpt', 'source_ref', 'document_name')]
        if not judgement_keys:
            return {k: deepcopy(v) if k in ('notes', 'summary_notes') else walk(v) for k, v in obj.items()}
        parts = [str(obj.get('item') or obj.get('check_label') or obj.get('title') or '')]
        parts.extend(f'{k}：{v}' for k, v in direct.items() if k not in ('quote', 'excerpt'))
        for b in obj.get('basis', obj.get('evidence', [])) if isinstance(obj.get('basis', obj.get('evidence', [])), list) else []:
            if isinstance(b, dict) and b.get('source_ref'):
                parts.append('[[source:' + str(b['source_ref']) + ']]')
                if b.get('quote'):
                    parts.append('依据原文：' + str(b['quote']))
        f = _check('\n'.join(parts).strip(), config=config, records=records or {'rows': []}, sources=list(sources), run_id=run_id, rejected_claims=rejected_claims)
        audits.append(f)
        safe = deepcopy(obj)
        if f['gap_reasons']:
            for k in judgement_keys:
                safe[k] = '【需人工】' + direct[k] + ' 原因：' + ' '.join(f['review_reasons'])
        # Nested findings are independently checked even if the parent declares a verdict.
        for k, v in obj.items():
            if isinstance(v, (list, dict)) and k not in ('basis', 'evidence', 'notes', 'summary_notes'):
                safe[k] = walk(v)
        return safe
    safe = walk(value)
    audit = {'schema_version': 'evidence_floor/v1', 'findings': audits,
             'needs_manual': any(f['gap_reasons'] for f in audits)}
    if summary_notes:
        audit['summary_notes'] = summary_notes
    return safe, audit


def persisted_deliveries(child):
    """Replay sealed child deliveries, never a re-read full KB chunk."""
    from app.services.knowledge_source_projection_service import verify_persisted_source_receipt_seal
    trace = child.get('trace') or {}
    trace = trace.get('agent_trace', trace)
    audit = trace.get('knowledge_grounding_audit') or {}
    grounding = child.get('knowledge_grounding') or {}
    result = []
    for s in [*audit.get('served_sources', []), *grounding.get('sources', [])]:
        if (isinstance(s, dict) and s.get('origin_run_id') == child.get('run_id')
                and s.get('excerpt') and verify_persisted_source_receipt_seal(s)
                and not any(x['source_ref'] == s['source_ref'] for x in result)):
            result.append(s)
    return result


ITEM_REASONS = {
    'reference_tool_not_called': '本项要求的参考资料工具未调用，未能核对',
    'reference_tool_unverified': '参考资料未能核对',
    'reference_tool_basis_missing': '本项缺少所需参考资料工具回执的引用',
    'rule_inconsistent': '独立复核发现结论与技能规则或所引原文矛盾，需按规则重判或改判需人工。',
    'object_original_not_for_object': '所引病历原文未定位到本药品对象，需人工核实。',
    'object_original_basis_missing':'缺少本项病历对象原文依据',
    'reference_original_basis_missing':'缺少本项规范资料原文依据',
    'normative_original_basis_missing':'缺少本项指南或本院规则原文依据',
    'citation_rejected':'部分引用未通过本次交付原文核对',
    'literal_claim_unverified':'本项部分数值、日期、时间或药名字面未核实',
    'conclusion_reason_inconsistent':'结论与理由不一致：理由缺少对应结论标签或标签不匹配',
    'reason_missing':'模型未说明该项原因', 'recommendation_missing':'该项缺少核查或继续检查建议',
    'manual_required':'该项分析仍需人工核查', 'not_checked':'尚未形成该项检查结论',
    'result_conflict':'同一项收到冲突结果，保留首项并待人工核查',
    'invalid_item_submission':'该项提交格式不合格', 'budget_exhausted':'预算停止前未提交该项',
    'cancelled':'用户取消前未提交该项', 'object_original_not_delivered':'该对象原文未实际交付',
    'result_not_submitted':'模型未提交该项结果',
}


REFERENCE_TOOL_GAPS = frozenset({'reference_tool_not_called', 'reference_tool_unverified', 'reference_tool_basis_missing'})


def reference_tool_gaps(item, check, basis):
    if item.get('proposed_conclusion_code', item['conclusion_code']) != 'no_concern':
        return []
    gaps = []
    for tool in check.get('no_concern_requires_tools', []):
        state = item.get('host_reference_checks', {}).get(tool)
        # Before finalization the run-local observations have not been attached yet.
        if state is None:
            continue
        # Enhancement only: an unusable library blocks; an uncalled tool (e.g. one drug,
        # no pair) or uncovered drug keeps the original judgement; a found interaction must be cited.
        if state['unverified']:
            gaps.append('reference_tool_unverified')
        if state.get('hit') and not any(b.get('channel') == tool for b in basis):
            gaps.append('reference_tool_basis_missing')
    return list(dict.fromkeys(gaps))


REFERENCE_REASON_LABELS = {
    'ddi_package_not_installed': '相互作用库未安装',
    'ddi_package_unavailable': '相互作用库不可用', 'ddi_package_hash_mismatch': '相互作用库哈希不符',
    'label_package_unavailable': '说明书库未安装或不可用', 'label_package_hash_mismatch': '说明书库哈希不符',
    'no_drug_label': '未找到说明书', 'section_heading_missing': '未找到说明书章节',
}


def reference_review_reason(gap, item):
    if gap != 'reference_tool_unverified':
        return ITEM_REASONS[gap]
    from app.services.ddi_library import STATUS_NOTES
    details = []
    for state in item.get('host_reference_checks', {}).values():
        for entry in state['unverified']:
            if 'a' in entry:
                text = f"{entry['a']}+{entry['b']}：" + STATUS_NOTES.get(entry['status'], entry.get('note') or '未能核对')
            else:
                text = (entry.get('name') or '参考资料') + '：' + '、'.join(
                    REFERENCE_REASON_LABELS.get(r, '资料未能核对（'+r+'）') for r in entry.get('reason_codes', []))
            if text not in details:
                details.append(text)
    return ITEM_REASONS[gap] + '：' + '；'.join(details[:10]) + (f'；等 {len(details)-10} 对' if len(details) > 10 else '')


def qualify_item(draft, check, basis, rejected=(), literal_gaps=(), extra_gaps=(), *, object_collection=None):
    """The sole explicit-item floor. No judgement words or report-wide matching."""
    from copy import deepcopy
    from app.services.check_items_contract import ROLES, LABELS
    item = deepcopy(draft)
    if item.get('host_reference_checks') and item.get('proposed_conclusion_code') == 'no_concern':
        item['conclusion_code'] = item['proposed_conclusion_code']
        item['conclusion'] = item['proposed_conclusion']
    code = item['conclusion_code']
    required = (check['no_concern_basis_roles'] if code == 'no_concern' and 'no_concern_basis_roles' in check else
                check['scope_basis_roles'] if code in ('not_applicable','out_of_scope') else
                check['assessed_basis_roles'] if code in ('issue','no_concern') else [])
    local_policy = bool(check.get('_local_rule_ids'))
    alternatives = []
    if local_policy and (code == 'issue' or code == 'no_concern' and check.get('no_concern_allows_local_rule') is True):
        required = [r for r in required if r != 'reference_original']
        if code == 'issue' or 'reference_original' in (check.get('no_concern_basis_roles') or check['assessed_basis_roles']):
            alternatives = ['reference_original','local_rule_original']
    roles = (*ROLES, 'local_rule_original') if local_policy else ROLES
    statuses = {}
    gaps = list(extra_gaps)
    gaps.extend(reference_tool_gaps(item, check, basis))
    if not item['reason'].startswith('【'+LABELS[code]+'】'):
        gaps.append('conclusion_reason_inconsistent')
    for role in roles:
        good = any(b['role'] == role for b in basis)
        bad = any(r.get('role') == role for r in rejected)
        statuses[role] = ('partial' if bad else 'verified') if good else ('unverified' if bad else 'not_found')
        if role not in required and role not in alternatives and not good and not bad:
            statuses[role] = 'not_required'
        if role in required and not good:
            gaps.append(role + '_basis_missing')
    if alternatives and not any(b['role'] in alternatives for b in basis):
        gaps.append('normative_original_basis_missing')
    if rejected:
        gaps.append('citation_rejected')
    if literal_gaps:
        gaps.append('literal_claim_unverified')
    if not item['reason'].strip():
        gaps.append('reason_missing')
    if code in ('issue','manual_required','not_checked') and not item['recommendation'].strip():
        gaps.append('recommendation_missing')
    if not item['reason'].strip():
        item['reason']='模型未说明该项原因，需人工补充'
    if code in ('issue','manual_required','not_checked') and not item['recommendation'].strip():
        item['recommendation']='请药师核查该项并补充建议'
    if code in ('manual_required','not_checked'):
        gaps.append('manual_required' if code == 'manual_required' else 'not_checked')
    gaps = list(dict.fromkeys(gaps))
    if gaps and (code not in ('manual_required','not_checked') or
                 code == 'not_checked' and 'conclusion_reason_inconsistent' in gaps):
        item.update(proposed_conclusion_code=code, proposed_conclusion=item['conclusion'],
            conclusion_code='manual_required', conclusion='需人工核查：'+item['conclusion'])
    reasons = ITEM_REASONS
    if object_collection == 'table_objects':
        reasons = {**reasons, 'object_original_basis_missing': '缺少本项表格原文依据'}
    if check.get('_skill_rule_basis'):
        reasons = {**reasons, 'normative_original_basis_missing': '缺少本项技能规则或规范资料原文依据'}
    review_reasons = [reference_review_reason(g, item) if g in REFERENCE_TOOL_GAPS
        else reasons.get(g, REASONS.get(g, g)) for g in gaps]
    item.update(basis=deepcopy(basis), basis_status=statuses, gap_reasons=gaps,
        rejected_citations=deepcopy(list(rejected)), unverified_mentions=deepcopy(list(literal_gaps)),
        evidence_floor_verdict='需人工' if gaps else '已核对依据', origin='model',
        clinical_review_status='pending_pharmacist_review',review_reasons=list(review_reasons))
    finding = dict(object_id=item['object_id'], check_id=item['check_id'], conclusion=item['conclusion'],
        reason=item['reason'], verdict=item['evidence_floor_verdict'],
        require='source_text' if 'reference_original' in required or alternatives else 'record', require_roles=list(required),
        basis=deepcopy(basis), gap_reasons=gaps, review_reasons=list(review_reasons),
        rejected_citations=deepcopy(list(rejected)))
    if local_policy:
        finding['basis_policy'] = dict(all_of=list(required), any_of=alternatives)
    return item, finding
