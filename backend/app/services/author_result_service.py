"""Arrange a run's accepted result into the author's confirmed shape, once, at delivery.

Only rearranges: every judgement and every source comes from the run's own
already-checked result. Nothing here re-reads material, re-judges or relaxes the
runtime's own evidence checks. A shape the run cannot fill honestly is marked
待人工判断 / 没查成 with the reason, never dropped.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import re
from unicodedata import normalize

from app.core.database import utc_now_iso
from app.schemas.author_shape import AuthorShape, PENDING, shape_hash
from app.services.result_display import is_status_word, report_status_labels
from app.services.runtime_limits import pending_reason

SCHEMA = 'author_result/v1'
MARKER = re.compile(r'\[\[source:([^\]\s]+)\]\]')
# Short source ids belong in _sources; when the model also writes them into prose, drop only those
# citations: a bracket whose every token is an id this run issued, and which says 依据/出处/来源/见 or
# lists more than one id. Ordinary prose such as “维生素（B12）” stays.
_ID = r'[PBRFS]\d{1,3}'
INLINE_IDS = re.compile(r'[（(\[]\s*(依据|出处|来源|见)?\s*[:：]?\s*(' + _ID + r'(?:\s*[、,，;；]\s*' + _ID + r')*)\s*[）)\]]')
# A bracket holding only the word for a citation, such as “[依据出处]”, cites nothing.
BARE_CITATION = re.compile(r'[（(\[【]\s*(?:依据|出处|来源){1,2}\s*[）)\]】]')
BARE_IDS = re.compile(r'出处\s*[:：]\s*(' + _ID + r'(?:\s*[、,，;；]\s*' + _ID + r')*)(?![\w])(?=\s*(?:[。；;！!？?\n]|$))')
_PROSE_ID = r'[PBRFSE][0-9]{1,6}'
_EXACT_PROSE_ID = re.compile(rf'(?<![A-Za-z0-9]){_PROSE_ID}(?![A-Za-z0-9])')
_PROSE_ID_LIST = rf'{_PROSE_ID}(?:\s*[、,，;；/／]\s*{_PROSE_ID})*'
_FACT_PROSE_PREFIX = r'(?:依据[ \t]*)?(?:见(?:病历)?)?事实'
_MARKED_PROSE_IDS = re.compile(
    rf'【出处[：:]\s*{_PROSE_ID_LIST}\s*】|\[\s*{_PROSE_ID_LIST}\s*\]'
    rf'|[（(]\s*(?:{_FACT_PROSE_PREFIX}|依据|见(?:原文|出处)|病历原文)\s*[：:/／]?\s*{_PROSE_ID_LIST}\s*[）)]'
    rf'|(?:{_FACT_PROSE_PREFIX}|见(?:原文|出处)|病历原文|依据)[ \t]*[：:]?[ \t]*{_PROSE_ID_LIST}(?![A-Za-z0-9])'
    r'|[（(][RF][0-9]{1,6}(?:\s*[/／]\s*[RF][0-9]{1,6})+[）)]', re.IGNORECASE,
)
MAX_ATTEMPTS = 2
FLOOR_MANUAL = '需人工'
MANUAL_MARK = '（需人工核对）'
# What a record's gap means, in words a reader can act on; any other code is still a part not checked.
GAP_WORDS = dict(coverage_incomplete='有材料没读全', record_evidence_missing='病历缺少所需记载',
                 basis_not_found='有判断没找到依据资料', recognition_uncertain='有内容识别不确定',
                 field_not_found='病历里有要查的内容没找到')
RECORD_RULES = (
    f'7. 记录里“平台核对”为{FLOOR_MANUAL}的问题照常写，并在该条末尾注明{MANUAL_MARK}。',
    '8. 附注是补充说明，不是问题：写合理、符合的不写进结果；说明材料没读全、没查到的由平台另行提示，也不写进结果；'
    '附注里明确要人工核对的，按需人工核对的问题写。',
)


def version_shape(version) -> AuthorShape | None:
    raw = (version or {}).get('output_schema') or (version or {}).get('output_schema_json') or {}
    raw = json.loads(raw) if isinstance(raw, str) else raw
    shape = (raw or {}).get('author_shape') if isinstance(raw, dict) else None
    # Published shapes without show retain the historical default too.
    return AuthorShape.model_validate({'show': 'problems_only', **shape}) if shape else None


def author_output_text(version) -> str:
    """The author's own "输出要求" prose inside the version prompt, if the form wrote one."""
    prompt = str((version or {}).get('logic_notes') or (version or {}).get('system_prompt') or '')
    match = re.search(r'(?:^|\n)## 输出要求\n(.*?)(?=\n\n## |\Z)', prompt, re.S)
    return match.group(1).strip() if match else ''


def _clean(text) -> str:
    from app.services.result_display import reader_text
    return reader_text(MARKER.sub('', str(text or '')))


def _prose(text, issued=()) -> str:
    def drop(match):
        ids = re.findall(_ID, match.group(2))
        cited = all(i in issued for i in ids) and (match.group(1) or len(ids) > 1)
        return '' if cited else match.group(0)
    prose = INLINE_IDS.sub(drop, _clean(text))
    prose = BARE_IDS.sub(lambda m: '' if all(i in issued for i in re.findall(_ID, m.group(1))) else m.group(0), prose)
    return re.sub(r'[ \t]+([，。；、])', r'\1', BARE_CITATION.sub('', prose)).strip()


def _unchecked(text, raw, *, bad, must_cite, cited) -> bool:
    """Written text whose citation does not check out. A cited item left with nothing but a
    placeholder claimed a basis it never wrote, so it is not taken as checked either."""
    if not text:
        return must_cite and isinstance(raw, str) and bool(BARE_CITATION.search(raw))
    return bad or (must_cite and not cited)


class _Refs:
    """Short ids the model may cite, each bound to one already-accepted source."""

    def __init__(self):
        self.by_key, self.sources = {}, {}

    def add(self, prefix, key, source) -> str:
        if key not in self.by_key:
            ref_id = f'{prefix}{sum(1 for k in self.by_key.values() if k.startswith(prefix)) + 1}'
            self.by_key[key] = ref_id
            self.sources[ref_id] = source
        return self.by_key[key]


def _basis_source(basis) -> dict:
    keep = ('source_ref', 'source_kind', 'source_role', 'document_name', 'document_id', 'file_id', 'page_no', 'row',
            'column_name', 'unit_id', 'chunk_id', 'locator', 'location', 'version_id', 'parse_run_id',
            'start', 'end', 'locators', 'original_locations', 'physical_spans', 'coordinates', 'representation',
            'cell_ref', 'fields', 'rows', 'table_ref', 'item_index', 'parent_run_id',
            'rule_id', 'skill_version_id', 'source_locator', 'original_page_url',
            'checkpoint_locator_only', 'excerpt_sha256')
    source = {k: basis.get(k) for k in keep if basis.get(k) not in (None, '', [], {})}
    original = str(basis.get('quote') or basis.get('excerpt') or basis.get('value') or '')
    source['quote'] = original[:600]
    if len(original) > 600:
        source['quote_delivery'] = dict(original_chars=len(original),delivered_chars=600)
    return source


def _coverage(unchecked: int, found_problem: bool) -> dict:
    """Unchecked parts only block a result that found nothing; a found problem stands, noted.

    Parts the record already marks 需人工 are shown to the arrangement as they are and
    judged by the author's rules; they are not a coverage gap.
    """
    if not unchecked:
        return dict(blocking=[], notes=[], found_problem=found_problem)
    if found_problem:
        return dict(blocking=[], notes=['有方面没查成，已查出的问题照常列出'], found_problem=True)
    return dict(blocking=['有方面没查成，不能下没有问题的结论'], notes=[], found_problem=False)


def _check_items(obj, refs, *, problems_only=False):
    from app.services.report_blueprint_service import recommendation_text

    completion = (obj.get('completion') or {}).get('status')
    labels = report_status_labels(obj)
    objects, lines, basis_lines, checks = [], [], [], []
    codes = []
    for item in obj.get('items') or []:
        withheld = item.get('adoption_status') in ('rejected', 'not_adopted')
        code = 'not_checked' if withheld else item.get('conclusion_code')
        codes.append(code)
        if problems_only and code in ('no_concern', 'not_applicable', 'out_of_scope'):
            continue
        cited = []
        checks.append(dict(object_id=item.get('object_id'), check_id=item.get('check_id'), refs=cited))
        if withheld:
            # Leave the draft and its source claims in the item review record.
            # The organizer receives only the host's explanation of this gap.
            reason = pending_reason({**item, 'conclusion_code': code})
            lines.append(f"- {item.get('check_label') or '检查项'}｜{labels[code]}｜原因：{reason}")
            continue
        for basis in item.get('basis') or []:
            source = _basis_source(basis)
            if basis.get('source_role') == 'object' or basis.get('source_kind') == 'table_object':
                text = str(basis.get('value') or basis.get('excerpt') or '')
                if len(text) > 1500:
                    source['object_delivery'] = dict(original_chars=len(text),delivered_chars=1500)
                ref_id = refs.add('P', ('P', basis.get('source_ref'), text, json.dumps(source, sort_keys=True, ensure_ascii=False)), source)
                if ref_id not in [o[0] for o in objects]:
                    where = f"（原表第{basis['row']}行）" if basis.get('row') not in (None, '') else ''
                    objects.append((ref_id, f'{ref_id}{where}：{text[:1500]}'))
            else:
                where = (basis.get('document_name') or '') + (f" 第{basis['page_no']}页" if basis.get('page_no') else '')
                ref_id = refs.add('B', ('B', basis.get('source_ref'), source['quote']), source)
                if ref_id not in [b[0] for b in basis_lines]:
                    basis_lines.append((ref_id, f"{ref_id}【{where}】{source['quote']}"))
            cited.append(ref_id)
        verdict = labels.get(code, labels['not_checked'])
        conclusion = _clean(item.get('conclusion'))
        if not conclusion or is_status_word(conclusion, labels):
            conclusion = verdict
        lines.append(f"- {item.get('check_label') or '检查项'}｜{verdict}"
                     f"｜结论：{conclusion}｜原因：{_clean(item.get('reason'))}"
                     f"｜建议：{recommendation_text(item, labels)}｜依据：{'、'.join(dict.fromkeys(cited)) or '无'}")
    unchecked = codes.count('not_checked') + (1 if completion == 'not_completed' else 0)
    return dict(objects=[o[1] for o in objects], records=lines, basis=[b[1] for b in basis_lines], checks=checks,
                record_title='逐项检查记录（方面｜状态｜结论｜原因｜建议｜依据）', **_coverage(unchecked, 'issue' in codes))


def record_summary_notes(report):
    return [text for note in report.get('summary_notes') or [] if (text := _clean(note.get('text')))]


def record_manual_issue_note(issues):
    """The saved note mirrors the first part of each issue's problem text."""
    descriptions = [_clean(issue.get('problem')) for issue in issues]
    return (f'经平台核对需人工确认的问题（{len(descriptions)} 条）：'
            + '；'.join(f'{n}. {text[:80]}{"…" if len(text) > 80 else ""}' for n, text in enumerate(descriptions, 1)))


def _record_report(obj, refs, *, include_identity=False):
    facts, fact_refs = [], {}
    from app.services.patient_record_report_presentation import identity_only
    for fact in obj.get('facts') or []:
        if fact.get('record_evidence_status') == 'blocked' or (not include_identity and identity_only(fact)):
            continue
        cited = []
        for ref in fact.get('record_refs') or []:
            source = dict(_basis_source(ref), source_kind='record', quote=str(ref.get('excerpt') or '')[:600], locator=ref.get('locator'))
            if (source.get('quote_delivery') and ref.get('returned') is True
                    and ref.get('citation_eligible') is True):
                source['delivered_record_quote'] = True
            identity = {k: v for k, v in source.items() if k not in ('quote', 'delivered_record_quote')}
            cited.append(refs.add('R', ('R', json.dumps(identity, sort_keys=True, ensure_ascii=False), source['quote']), source))
        fact_id = fact.get('fact_id')
        ref_id = refs.add('F', ('F', fact_id), dict(_basis_source(fact), source_kind='record_fact', fact_id=fact_id, refs=cited,
                                                        quote=str(fact.get('assertion') or '')[:600]))
        fact_refs[fact_id] = ref_id
        verified = '' if fact.get('record_evidence_status') == 'verified' else '（病历原文未核对）'
        facts.append(f"{ref_id}【{fact.get('dimension') or ''}】{_clean(fact.get('assertion'))}{verified}｜病历原文：{'、'.join(cited) or '无'}")
    basis_lines, lines = [], []
    all_issues = obj.get('issues') or []
    issues = [issue for issue in all_issues if issue.get('record_evidence_status') != 'blocked']
    has_blocked_issue = len(all_issues) != len(issues)
    for issue in issues:
        cited = []
        for basis in issue.get('basis_refs') or []:
            source = _basis_source(basis)
            where = (basis.get('document_name') or '') + (f" 第{basis['page_no']}页" if basis.get('page_no') else '')
            ref_id = refs.add('B', ('B', basis.get('source_ref'), source['quote']), source)
            if ref_id not in [b[0] for b in basis_lines]:
                basis_lines.append((ref_id, f"{ref_id}【{where}】{source['quote']}"))
            cited.append(ref_id)
        used = [fact_refs[f] for f in issue.get('fact_ids') or [] if f in fact_refs]
        lines.append(f"- 问题：{_clean(issue.get('problem'))}｜触发：{_clean(issue.get('trigger'))}｜理由：{_clean(issue.get('reasoning'))}"
                     f"｜建议：{_clean(issue.get('recommendation'))}｜平台核对：{issue.get('evidence_floor_verdict') or '无'}"
                     f"｜事实：{'、'.join(used) or '无'}｜依据：{'、'.join(cited) or '无'}")
    for note in obj.get('summary_notes') or []:
        used = [fact_refs[f] for f in note.get('fact_ids') or [] if f in fact_refs]
        lines.append(f"- 附注（补充说明，不是问题）：{_clean(note.get('text'))}｜事实：{'、'.join(used) or '无'}")
    # The platform owns gap wording. An attachment conflict needs human
    # review even when the model had enough material to finish the check.
    gaps, conflict_notes = [], []
    for gap in obj.get('gaps') or []:
        if (gap.get('code') == 'coverage_incomplete' and 'supplement_conflict' in (gap.get('reasons') or [])
                and (detail := _clean(gap.get('detail')))):
            conflict_notes.append(detail)
        else:
            gaps.append(GAP_WORDS.get(gap.get('code'), '有方面没查成'))
    lines.extend(f'- 附注（需人工核对）：{detail}' for detail in conflict_notes)
    if not lines and not has_blocked_issue:
        lines.append('- 记录里没有发现问题或附注。')
    unchecked = int(obj.get('analysis_completion') not in (None, 'completed') or bool(gaps) or has_blocked_issue)
    manual = [issue for issue in issues if issue.get('evidence_floor_verdict') == FLOOR_MANUAL]
    mats = dict(objects=facts, records=lines, basis=[b[1] for b in basis_lines],
                record_title='病历检查记录（问题｜触发｜理由｜建议｜平台核对｜事实｜依据）',
                object_title='病历事实（F 开头，括号里是病历原文编号）', rules=RECORD_RULES,
                all_manual=bool(issues) and len(manual) == len(issues),
                conflict_without_issue=bool(conflict_notes) and not issues, **_coverage(unchecked, bool(issues)))
    if gaps:
        mats['notes'].append('没查全的地方：' + '、'.join(dict.fromkeys(gaps)))
    if has_blocked_issue:
        mats['notes'].append('部分问题未通过原文核对，请人工复核。')
    mats['notes'].extend(dict.fromkeys(conflict_notes))
    if mats['conflict_without_issue']:
        mats['blocking'].append('附件与病历记载不一致，需人工核对')
    if manual:
        # Which problems wait for a person is the platform's to say, item by item in the record's own words;
        # the arranged text may or may not carry the mark.
        mats['notes'].append(record_manual_issue_note(manual))
    if not issues:
        # A clean result says why: e.g. the drug was never used, so no check applied.
        mats['notes'].extend(record_summary_notes(obj))
        mats['summary_sources'] = {fact_refs[fact_id] for note in obj.get('summary_notes') or []
                                   for fact_id in note.get('fact_ids') or [] if fact_id in fact_refs}
    return mats


def _text(output, refs, delivered=()):
    # A marker names a source this run delivered; its document, page and excerpt travel with the id.
    found = {s.get('source_ref'): s for s in delivered if isinstance(s, dict) and s.get('source_ref')}

    def mark(match):
        source = found.get(match.group(1)) or {}
        if not source:
            return ''
        detail = _basis_source(source)
        if source.get('excerpt'):
            detail['quote'] = str(source['excerpt'])[:600]
        return '[' + refs.add('S', ('S', match.group(1)), {**detail, 'source_kind': 'receipt', 'source_ref': match.group(1)}) + ']'
    body = MARKER.sub(mark, str(output or '')).strip()
    return dict(objects=[], records=[body or '（本次没有输出文字）'], basis=[], blocking=[], notes=[], found_problem=False,
                record_title='本次结果原文（方括号里是已核对出处的编号）')


def materials(result, *, problems_only=False, include_identity=False) -> tuple[dict, _Refs] | tuple[None, None]:
    refs = _Refs()
    obj = result.get('output_object') if isinstance(result.get('output_object'), dict) else None
    if obj and obj.get('schema_version') == 'check_items/v1' and isinstance(obj.get('items'), list):
        mats = _check_items(obj, refs, problems_only=problems_only)
        if problems_only:
            labels = report_status_labels(obj)
            counts = {labels[code]: sum(i.get('conclusion_code') == code for i in obj.get('items') or [])
                      for code in ('no_concern', 'not_applicable', 'out_of_scope')}
            if any(counts.values()):
                mats['notes'].append('仅计数，不逐条展开：' + '、'.join(f'{k}{v}项' for k,v in counts.items() if v))
        return mats, refs
    if obj and isinstance(obj.get('facts'), list) and isinstance(obj.get('issues'), list):
        return _record_report(obj, refs, include_identity=include_identity), refs
    # A text result audited by the platform carries that audit as its object; the result itself is still the text.
    floor = obj is not None and obj.get('schema_version') == 'evidence_floor/v1'
    if (obj is None or floor) and isinstance(result.get('output'), str):
        from app.services.run_answer_projection import answer_material_for_organization
        output, obj = answer_material_for_organization(result)
        grounding = result.get('knowledge_grounding') if isinstance(result.get('knowledge_grounding'), dict) else {}
        mats = _text(output, refs, grounding.get('sources') or ())
        if floor:
            # Visible title/page/quote citations and marker citations have the
            # same delivery boundary. Carry accepted floor bases into the
            # arrangement, with their local conclusion, instead of losing them.
            for finding in obj.get('findings') or []:
                for basis in finding.get('basis') or []:
                    if basis.get('kind') != 'kb':
                        continue
                    source = _basis_source(basis)
                    ref_id = refs.add('B', ('B', basis.get('source_ref'), source['quote']), source)
                    where = (source.get('document_name') or '资料原文') + (f" 第{source['page_no']}页" if source.get('page_no') else '')
                    line = f"{ref_id}【{where}】{source['quote']}（对应：{finding.get('conclusion') or ''}）"
                    if line not in mats['basis']:
                        mats['basis'].append(line)
        if floor and obj.get('needs_manual'):
            # Text has no items to carry this verdict; the platform marked the whole answer, so the result follows it.
            mats['blocking'].append('原文里有判断没有可核对的出处，平台已标“需人工”')
            from app.services.evidence_floor_service import manual_review
            review = obj.get('manual_review') or manual_review(obj.get('findings') or [])
            for item in review['items']:
                mats['notes'].append((item['label'] or '本次结果') + '：' + ' '.join(item['reasons']))
        return mats, refs
    return None, None


def _options(options):
    return list(options) + [PENDING]


def platform_rules(shape: AuthorShape, *, has_ids: bool = True) -> str:
    # Asked to cite with nothing to cite, a model writes a placeholder; say plainly there is nothing.
    cite = '，必须注明出处编号' if has_ids else ''
    parts = []
    if shape.conclusion:
        parts.append(f"{shape.conclusion.label}（只选一个：{'/'.join(_options(shape.conclusion.options))}）")
    for f in shape.fields:
        if f.type == 'choice':
            parts.append(f"{f.label}（{'可多选' if f.multi else '只选一个'}：{'/'.join(_options(f.options))}）")
        else:
            parts.append(f"{f.label}（文字{cite if f.type == 'cited_text' else ''}）")
    for s in shape.sections:
        parts.append(f"{s.title}（成段文字{cite if s.cited else ''}）")
    rules = [
        '【平台交结果规则】调用 submit_result 工具交一次结果。',
        '1. 只填这些项：' + '；'.join(parts) + '。项名一字不差，不加项、不漏项。',
        '2. 有固定选项的项只能填选项里的值；可多选的填列表。',
        f'3. 平台给每个固定选项都加了“{PENDING}”：记录里需人工、依据不足、或检查规则要求标需人工时使用。',
        '4. 没有内容可写的文字项填空字符串，可多选项填空列表。',
        '5. 出处：每个写了内容的文字项，在 _sources 里列出所依据材料的编号；只能用材料里出现过的编号，不要编造；编号只写在 _sources 里，不要写进文字。'
        if has_ids else
        '5. 出处：本次材料里没有可核对的出处编号。_sources 留空，文字里也不要写任何出处标注或占位；平台会把需要出处的文字标为待人工核对。',
    ]
    if shape.show == 'problems_only':
        rules.append('6. 只写记录里判为问题提示、需人工或未检查的方面；未见可疑、不适用、范围外的方面不写进文字项。')
    else:
        rules.append('6. 记录里每个方面都要写到，包括未见可疑的方面。')
    # The shape is what the author confirmed last; older prose about the layout yields to it.
    rules.append('以上规则就是作者确认过的结果样子：作者写的输出要求与它不一致时（例如要不要写没问题的方面、有哪些项），按这里的规则。')
    return '\n'.join(rules)


def tool_schema(shape: AuthorShape) -> dict:
    props, required, text_parts = {}, [], []
    if shape.conclusion:
        props[shape.conclusion.label] = {'type': 'string', 'enum': _options(shape.conclusion.options)}
        required.append(shape.conclusion.label)
    for f in shape.fields:
        if f.type == 'choice' and f.multi:
            props[f.label] = {'type': 'array', 'items': {'type': 'string', 'enum': _options(f.options)}}
        elif f.type == 'choice':
            props[f.label] = {'type': 'string', 'enum': _options(f.options)}
        else:
            props[f.label] = {'type': 'string'}
            text_parts.append(f.label)
        required.append(f.label)
    for s in shape.sections:
        props[s.title] = {'type': 'string'}
        text_parts.append(s.title)
        required.append(s.title)
    props['_sources'] = {'type': 'object', 'description': '每个写了内容的文字项所依据材料的编号列表',
                         'properties': {n: {'type': 'array', 'items': {'type': 'string'}} for n in text_parts}}
    return {'type': 'function', 'function': {'name': 'submit_result', 'description': '按作者确认的结果样子交结果',
            'parameters': {'type': 'object', 'properties': props, 'required': required}}}


def messages_for(shape: AuthorShape, mats: dict, author_text: str, *, has_ids: bool = True) -> list[dict]:
    system = ('你在把本次已经完成的检查或处理记录，整理成作者确认的结果样子。只整理、不重新判断：'
              '记录里判为问题提示或需人工的方面一个不漏，记录里没有的问题一个不加，不补充记录以外的事实或依据。'
              + ('\n\n作者写的输出要求：\n' + author_text if author_text else '') + '\n\n' + platform_rules(shape, has_ids=has_ids)
              + ''.join('\n' + rule for rule in mats.get('rules') or ()))
    blocks = []
    if mats['objects']:
        blocks.append((mats.get('object_title') or '处理对象原文（P 开头）') + '：\n' + '\n'.join(mats['objects']))
    blocks.append(mats['record_title'] + '：\n' + '\n'.join(mats['records']))
    if mats['basis']:
        blocks.append('记录引用的依据（B 开头）：\n' + '\n'.join(mats['basis']))
    return [dict(role='system', content=system), dict(role='user', content='\n\n'.join(blocks) + '\n\n请按作者确认的结果样子交结果。')]


def _parse(raw):
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        match = re.search(r'\{.*\}', raw or '', re.S)
        try:
            return json.loads(match.group(0)) if match else None
        except Exception:
            return None


def check_submission(shape: AuthorShape, args) -> list[str]:
    """Format errors the model can fix by resubmitting; source problems are judged later."""
    if not isinstance(args, dict):
        return ['交的不是一个对象']
    expected = ([shape.conclusion.label] if shape.conclusion else []) + [f.label for f in shape.fields] + [s.title for s in shape.sections]
    errors = []
    extra = [k for k in args if k not in expected and k != '_sources']
    missing = [k for k in expected if k not in args]
    if extra:
        errors.append(f'多出项 {extra}')
    if missing:
        errors.append(f'缺项 {missing}')
    if shape.conclusion and shape.conclusion.label in args and args[shape.conclusion.label] not in _options(shape.conclusion.options):
        errors.append(f'{shape.conclusion.label} 不在选项里：{args[shape.conclusion.label]}')
    for f in shape.fields:
        if f.label not in args:
            continue
        value = args[f.label]
        if f.type == 'choice' and f.multi:
            if not isinstance(value, list) or any(v not in _options(f.options) for v in value):
                errors.append(f'{f.label} 只能从选项里多选：{value}')
        elif f.type == 'choice':
            if value not in _options(f.options) and not (f.allow_empty and value in ('', None)):
                errors.append(f'{f.label} 不在选项里：{value}')
        elif not isinstance(value, str):
            errors.append(f'{f.label} 应是文字')
    for s in shape.sections:
        if s.title in args and not isinstance(args[s.title], str):
            errors.append(f'{s.title} 应是文字')
    if '_sources' in args and not isinstance(args['_sources'], dict):
        errors.append('_sources 应是对象')
    return errors


def _record(shape: AuthorShape, args, refs: _Refs, mats) -> dict:
    """Map labels back to keys, keep only real source ids, and derive the platform state."""
    sources = args.get('_sources') if isinstance(args.get('_sources'), dict) else {}
    reasons, unverified = list(mats['blocking']), []
    conclusion = args.get(shape.conclusion.label) if shape.conclusion else None
    if conclusion == PENDING:
        reasons.append('按记录或规则需人工判断')
    if mats.get('conflict_without_issue'):
        conclusion = PENDING if shape.conclusion else None
    if mats.get('all_manual'):
        # Every problem found still waits for a person, so no conclusion rests on checked evidence.
        conclusion = PENDING if shape.conclusion else None
        reasons.append('查出的问题都需人工确认，结论待人工判断')
    values, cited = {}, {}

    bad_sources = []

    def keep_sources(key, label):
        listed = [r for r in dict.fromkeys(sources.get(label) or []) if isinstance(r, str)]
        resolved = [_issued_ref(r, refs.sources) for r in listed]
        if None in resolved:
            bad_sources.append(key)
        return list(dict.fromkeys(r for r in resolved if r is not None))

    for f in shape.fields:
        value = args.get(f.label)
        if f.type == 'choice':
            picked = value if isinstance(value, list) else ([] if value in ('', None) else [value])
            if PENDING in picked:
                reasons.append(f'“{f.label}”需人工判断')
            if not picked and not f.allow_empty:
                reasons.append(f'“{f.label}”没有填')
            picked = [v for v in picked if v != PENDING]
            values[f.key] = picked if f.multi else (picked[0] if picked else '')
            continue
        text = _prose(value, refs.sources)
        values[f.key] = text
        cited[f.key] = keep_sources(f.key, f.label)
        if _unchecked(text, value, bad=f.key in bad_sources, must_cite=f.type == 'cited_text', cited=cited[f.key]):
            unverified.append(f.key)
    sections = {}
    for s in shape.sections:
        text = _prose(args.get(s.title), refs.sources)
        sections[s.key] = text
        cited[s.key] = keep_sources(s.key, s.title)
        if _unchecked(text, args.get(s.title), bad=s.key in bad_sources, must_cite=s.cited, cited=cited[s.key]):
            unverified.append(s.key)
    if unverified:
        reasons.append('部分内容未能找到对应的已核实原文，请人工核对。')
    written = any(values.values()) or any(sections.values())
    if mats.get('found_problem') and (shape.fields or shape.sections) and not written:
        reasons.append('记录里查出了问题，结果里却没有写')
    used = {r for ids in cited.values() for r in ids} | mats.get('summary_sources', set())
    # Prose that names a real source by its id (“F1显示…”) keeps that source so the page can open it.
    for text in [*values.values(), *sections.values()]:
        used.update(prose_source_ids(text, refs.sources))
    for ref_id in list(used):
        used.update(refs.sources[ref_id].get('refs') or [])
    state = 'manual_required' if reasons else 'done'
    return dict(state=state, reasons=list(dict.fromkeys(reasons)), notes=list(mats['notes']), conclusion=conclusion,
                values=values, sections=sections, sources=cited, unverified=unverified,
                refs={k: v for k, v in refs.sources.items() if k in used})


def _issued_ref(ref, refs):
    if re.fullmatch(r'f[0-9]+', ref):
        matching_facts = [key for key, source in refs.items()
                          if source.get('source_kind') == 'record_fact' and source.get('fact_id') == ref]
        if matching_facts:
            return matching_facts[0] if len(matching_facts) == 1 else None
        if any((refs.get(key) or {}).get('fact_id') for key in (ref, ref.upper())):
            return None
    if ref in refs:
        return ref
    if re.fullmatch(_PROSE_ID, ref, re.IGNORECASE):
        other = ref.swapcase()
        if other in refs:
            return other
    return None


def prose_source_ids(text, refs):
    if not isinstance(text, str):
        return set()
    ids = {token for token in _EXACT_PROSE_ID.findall(text) if token in refs}
    for marked in _MARKED_PROSE_IDS.finditer(text):
        ids.update(resolved for token in re.findall(_PROSE_ID, marked[0], re.IGNORECASE)
                   if (resolved := _issued_ref(token, refs)) is not None)
    return ids


def verify_prose_sentence(sentence, sources):
    """In a report paragraph, an invented citation invalidates only its sentence."""
    from app.schemas.author_shape import _digest

    raw = sentence['text'][:3000]
    declared = sentence.get('refs')
    explicit = declared if isinstance(declared, list) else []
    inline = [token for mark in _MARKED_PROSE_IDS.finditer(raw)
              for token in re.findall(_PROSE_ID, mark[0], re.IGNORECASE)]
    inline.extend(_EXACT_PROSE_ID.findall(raw))
    resolved = [_issued_ref(ref, sources) if isinstance(ref, str) else None for ref in [*explicit, *inline]]
    if None in resolved:
        return dict(text='这句话的出处不成立，待核对。', note='出处不成立', refs=[])
    text = _prose(raw, sources)
    valid = list(dict.fromkeys(resolved))
    return dict(text=text, note='出处待核对' if _unchecked(text, raw, bad=False, must_cite=True, cited=valid)
                or any(not sources[ref].get('quote') for ref in valid) else None,
                refs=[_digest(sources[ref]) for ref in valid])


def _base(shape: AuthorShape) -> dict:
    return dict(schema=SCHEMA, shape=shape.model_dump(), shape_hash=shape_hash(shape), organized_at=utc_now_iso())


def not_organized(shape: AuthorShape, state: str, reason: str, *, raw=None) -> dict:
    return dict(_base(shape), state=state, reasons=[reason], notes=[],
                conclusion=PENDING if shape.conclusion and state == 'manual_required' else None, values={}, sections={}, sources={},
                unverified=[], refs={}, organized=False, **({'raw': str(raw)[:4000]} if raw is not None else {}))


def _decision_shape(version, result, shape):
    """Project host numbers and keep prose as prose; no second judgement call."""
    from app.services.common_result_exit_service import verify_submission
    d = (result.get('output_object') or {}).get('decision')
    if not isinstance(d, dict) or not verify_submission(result, run_id=d.get('run_id'), version_id=version.get('skill_version_id')):
        return not_organized(shape, 'manual_required', '没有可核对的系统计算结果')
    values, sections, unverified = {}, {}, []
    by_label = {n['label']: n['id'] for n in d['rules']['calculations']}
    for f in shape.fields:
        key = f.key if f.key in d['calculations'] else by_label.get(f.label)
        values[f.key] = str(d['calculations'][key]) if key and d['calculations'].get(key) is not None else ([] if f.multi else '')
    # Keep the model's prose and citations separate from the host conclusion/score.
    # Markdown headings are presentation boundaries, not new judgements.
    supplement = str(d.get('supplementary_output') or '')
    chunks = re.split(r'(?m)^#{1,6}\s+(.+)\s*$', supplement)
    prose = []
    if chunks[0].strip():
        prose.append(('补充评价说明', chunks[0].strip()))
    prose += [(chunks[i].strip(), chunks[i + 1].strip()) for i in range(1, len(chunks) - 1, 2)]
    section_defs, sources, refs = [], {}, {}
    catalog = dict(d.get('source_catalog') or {})
    for source in (result.get('knowledge_grounding') or {}).get('sources') or []:
        if source.get('source_ref') and source.get('source_ref') not in catalog:
            catalog[source['source_ref']] = [source]
    for i, (title, text) in enumerate(prose):
        key = next((s.key for s in shape.sections if s.title == title and s.key not in sections), f'supplement_{i + 1}')
        cited = []
        for ref in MARKER.findall(text):
            for j, source in enumerate(catalog.get(ref) or []):
                ident = f'D{i}_{len(cited)}_{j}'
                refs[ident] = dict(source, quote=source.get('quote') or source.get('excerpt') or '')
                cited.append(ident)
        sections[key] = text  # Keep all original citation syntax, including unresolvable references.
        sources[key] = cited
        section_defs.append(dict(key=key, title=title, text=text, sources=cited))
    sections = {section.key: sections.get(section.key, '') for section in shape.sections}
    base = _base(shape)
    reasons = list(d['conclusion'].get('reasons') or [])
    return dict(base, state='manual_required' if d['conclusion']['id'] == 'manual' else 'done',
        reasons=reasons, notes=[],
        conclusion=d['conclusion']['label'] if shape.conclusion else None, values=values, sections=sections,
        sources=sources, unverified=unverified, refs=refs, supplementary_sections=section_defs, decision_rules_hash=d['rules_hash'])


def _record_organize_limits(result, producer):
    from app.services.runtime_limit_visibility import safe_projection
    def record():
        entries = producer()
        if entries:
            result.setdefault('trace', {}).setdefault('limit_hits', []).extend(entries)
    safe_projection(record, error_target=result)


def _material_limit_hits(refs):
    from app.services.runtime_limit_visibility import safe_hit as hit
    entries = []
    for ref, source in refs.sources.items():
        delivery = source.get('object_delivery') or source.get('quote_delivery')
        if not delivery:
            continue
        count, delivered = delivery['original_chars'], delivery['delivered_chars']
        entry = hit('read_window_cap', phase='organize', limit_key='author_material.prefix_chars',
            effective_value=delivered, used=delivered, unit='chars', measurement='actual', source='platform_default',
            effect='incomplete', unfinished=[dict(kind='unorganized', known=True,
                scope_ref=dict(ref_id=ref), expected=count, delivered=delivered, remaining=count-delivered)])
        if source.get('delivered_record_quote') and not source.get('object_delivery'):
            entry['evidence_refs'] = ['delivered_record_quote']
        entries.append(entry)
    return entries


def _mark_organize_continued(result):
    for entry in (result.get('trace') or {}).get('limit_hits') or []:
        if entry.get('phase') == 'organize' and str(entry.get('limit_key', '')).startswith('author_result.'):
            entry.update(effect='continued', unfinished=[])
        if entry.get('evidence_refs') == ['delivered_record_quote']:
            entry.update(effect='quote_preview')
            entry['next_step']['text'] = '此处展示引文节选，可打开出处查看原文。'


def project_record_writing(version, report) -> dict | None:
    """Project only the host's checked writing report, without another model call.

    The runtime/persistence owner must call this only for its own writing branch;
    organize additionally requires the out-of-band record_writing_active flag.
    Model-authored report metadata is never an entry point to this function.
    """
    from app.services.material_blocks.record_writing import enabled
    shape = version_shape(version)
    if not enabled(version) or shape is None or shape.kind != 'sections' or not isinstance(report.get('record_writing'), dict):
        return None
    return _record_writing_projection(shape, report, version)


_NAMED_WRITING_NUMBER = re.compile(
    r'(?<![A-Za-z0-9_-])([A-Za-z][A-Za-z0-9_-]{1,23})(?:[ \t]*[:=][ \t]*|[ \t]+|[ \t]*\r?\n[ \t]*)'
    r'([+-]?[0-9]+(?:\.[0-9]+)?)(?![0-9/\-]|[.,][0-9]|[eE][+-]?[0-9])')
_WRITING_TEXT_RUN = re.compile(r'[\u3400-\u9fff]{2,}|\b[A-Za-z]{3,}\b')


def _writing_text_fragments(text):
    # Exact shared text is a reason to keep a link, never an audit match.
    fragments = set()
    for word in _WRITING_TEXT_RUN.findall(text):
        if word.isascii():
            fragments.add(word)
        else:
            fragments.update(word[i:i + 2] for i in range(len(word) - 1))
    return fragments


def _writing_display_order(text, literal, aliases, read_excerpt):
    """Order audited links using detected literals, without changing audit credit.

    An exact abbreviated field and number can retain a source even when the
    literal checker does not recognise the number's unit. Its excerpt must
    still match the original's audited hash. Shared prose may support details
    outside the checker, so retain it along with originals we cannot re-read.
    """
    if not literal or len(aliases) < 2:
        return aliases
    scores = Counter(ref for m in literal['mentions'] for ref in set(m['matched_refs']) if ref in aliases)
    text = normalize('NFKC', text)
    named = set(_NAMED_WRITING_NUMBER.findall(text))
    if not scores and not named:
        return aliases
    prose = _writing_text_fragments(text) - {label for label, _ in named}
    hashes = {u['citation']: u['text_hash'] for u in literal['evidence_units']}
    retained = set()
    for alias in aliases:
        if scores[alias]:
            continue
        excerpt = read_excerpt(alias)
        if not excerpt or hashes.get(alias) != 'sha256:' + hashlib.sha256(excerpt.encode()).hexdigest():
            retained.add(alias)
            continue
        excerpt = normalize('NFKC', excerpt)
        if prose.intersection(_writing_text_fragments(excerpt)):
            retained.add(alias)
        scores[alias] = len(named.intersection(_NAMED_WRITING_NUMBER.findall(excerpt)))
    if not any(scores.values()):
        return aliases
    return sorted((a for a in aliases if scores[a] or a in retained), key=lambda a: -scores[a])


def _writing_check_reason(claim):
    """Presentation words only; saved diagnostic/decision payloads stay exact."""
    reasons = []
    for diagnostic in claim.get('diagnostics') or []:
        code, message = diagnostic.get('code'), str(diagnostic.get('message') or '').strip().rstrip('。')
        if code == 'citation_missing':
            reason = '这句没有标出处'
        elif code == 'literal_unmatched':
            missing = list(dict.fromkeys(m.get('text') for m in
                (claim.get('literal_audit') or {}).get('unmatched', []) if m.get('text')))
            detail = '、'.join(missing) or message.partition('：')[2]
            reason = '所引原文中没有找到 ' + detail if detail else '请核对这句与所引原文是否一致'
        else:
            reason = {
                'unknown_citation': '这句的出处没标对',
                'citation_binding_invalid': '这句标的出处与保存的出处对不上',
                'claim_empty': '这里只有出处，还没有正文',
                'source_audit_incomplete': '这句的出处还没有核对完',
                'source_unverified': '这句的出处还没有核对完',
                'review_receipt_invalid': '这句还没有核对完',
                'review_rejected': '这句还没有核对完',
                'review_capacity': '这句和出处内容较多，本次未核对完',
            }.get(code)
            if reason is None:
                reason = re.sub(r'^本句', '这句', message)
        if reason:
            reasons.append(reason)
    return '；'.join(dict.fromkeys(reasons)) or '这句还没有核对完'


_WRITING_BLOCK_WORDS = {
    '出处编号不存在': '标注的出处在本病历中不存在',
    '仅导航材料不能作为事实出处': '标注的出处是病历摘要，不能作为依据',
    '来源超出本次允许范围': '标注的出处超出本次可用的范围',
    '出处未实际送达': '标注的出处不在本次读取的病历内容里',
    '出处未送达本次成文': '标注的出处不在本次读取的病历内容里',
    '来源不属于本次病历': '标注的出处不属于本份病历',
    '该来源不可作为事实出处': '标注的出处不能作为依据',
    '出处核对回执不完整': '这句的出处核对记录不完整',
}


def _writing_block_words(claim):
    """Reader words for a hard-blocked sentence; never repeats the blocked text or value."""
    message = next((d.get('message') for d in claim.get('diagnostics') or []
        if d.get('code') == 'source_invalid' and d.get('message')), '')
    detail = str(message).strip().removeprefix('本句').rstrip('。')
    return _WRITING_BLOCK_WORDS.get(detail, '这句的出处没能核对')


def writing_reader_reason(claim):
    """One plain reason for a sentence that needs a person (blocked or unverified)."""
    if claim.get('projection_status') == 'blocked' or claim.get('audit_result') == 'blocked':
        return _writing_block_words(claim) + '，已先隐去，请核对'
    return _writing_check_reason(claim)


_LIST_LEAD = re.compile(r'^([ \t]*(?:[-+*]|[0-9]+[.)])[ \t]+)?')
# Only a bold field label without digits is kept, e.g. **记录编号：**; nothing after it.
_SHORT_LABEL = re.compile(r'\*\*[^*\d\n]{1,20}?(?:[：:]\*\*|\*\*[：:])')


def _writing_hidden_line(text, words):
    """Keep list marker, a number-free short label and line ending; replace the rest."""
    from app.services.patient_record_sourceqa_enhanced import writing_table_row
    body, ending = text.rstrip(), text[len(text.rstrip()):]
    lead = body[:len(body) - len(body.lstrip())]
    if writing_table_row(body):
        cells = max(1, body.strip().strip('|').count('|') + 1)
        return lead + '| 此行已隐去，请核对 |' + ' |' * (cells - 1) + ending
    marker = _LIST_LEAD.match(body)[0]
    rest = body[len(marker):]
    label = _SHORT_LABEL.match(rest)
    kept = label[0].strip() if label else ''
    return marker + (kept + ' ' if kept else '') + '（此句已隐去：' + words + '，请核对）' + ending


_ALIAS_SPAN = r'S[1-9][0-9]*(?:[ \t]*[-~～至][ \t]*S?[1-9][0-9]*)?'
_ALIAS_LIST = _ALIAS_SPAN + r'(?:[ \t]*[,，、;；][ \t]*' + _ALIAS_SPAN + r')*'
# Parenthesized series, or a bare one only after an explicit citation phrase and colon.
_ALIAS_SERIES = re.compile(r'[（(][ \t]*(?P<lead>(?:出处|依据|来源|见出处|见原文)[ \t]*[：:][ \t]*)?(?P<list>'
    + _ALIAS_LIST + r')[ \t]*[）)]'
    r'|(?P<bare_lead>(?:出处|依据|来源|见出处|见原文)[ \t]*[：:][ \t]*)(?P<bare>' + _ALIAS_LIST + r')(?![A-Za-z0-9])')


def _writing_without_alias_series(text, known_max):
    """Drop this run's own alias lists from prose; short pairs without a citation word stay."""
    def extent(series):
        count, highest = 0, 0
        for left, right in re.findall(r'S([1-9][0-9]*)(?:[ \t]*[-~～至][ \t]*S?([1-9][0-9]*))?', series):
            low, high = int(left), int(right or left)
            count += high - low + 1 if high >= low else 1
            highest = max(highest, low, high)
        return count, highest

    def replace(match):
        count, highest = extent(match['list'] or match['bare'])
        if not count or highest > known_max:
            return match[0]
        if match['lead'] or match['bare_lead'] or count >= 3:
            return ''
        return match[0]
    return _ALIAS_SERIES.sub(replace, text)


def _writing_rendered_citations(text, marker):
    """Apply ``marker`` to each own alias; unrecognised markers leave the reader text."""
    from app.services.patient_record_sourceqa_enhanced import writing_citations
    parts, cursor = [], 0
    for item in writing_citations(text):
        if item['kind'] == 'text':
            continue
        parts.append(text[cursor:item['start']])
        cursor = item['end']
        for alias in item['refs']:
            token = '[' + alias + ']'
            parts.append(marker(re.match(r'\[(S[1-9][0-9]*)\]', token)))
    parts.append(text[cursor:])
    return ''.join(parts)


def _writing_table_annotated(rendered, group, mark):
    """(body, tail): a table row keeps its last cell boundary after the source group and mark."""
    from app.services.patient_record_sourceqa_enhanced import writing_table_row
    body = rendered.rstrip()
    if writing_table_row(body) and body.endswith('|'):
        return body[:-1].rstrip() + group + mark, ' |'
    return body + group + mark, ''


def _writing_body_length(text):
    return len(re.sub(r'\s+|\[(?:S[1-9][0-9]*|C[0-9]+)\]|【出处：[^】]+】', '', text))


def _record_writing_projection(shape, report, version, *, body_lengths=None, run_id=None, version_id=None,
                               read_writing_excerpt=None, reader_parts=None):
    """One display projection for execution and frozen saved author results."""
    from app.services.material_blocks.record_writing import (
        DRAFT_NOT_FOUND_MESSAGE, SEMANTIC_REVIEW_NOTICE, windowed_writing_present, writing_source_audit_present,
        writing_checkpoint_present, writing_without_response_attempts,
    )
    from app.services.check_result_completion import (
        _record_writing_completion, record_writing_parts, writing_has_audited_body, writing_reading_notice,
    )
    from app.services.patient_record_sourceqa_enhanced import writing_table_row, writing_table_separator
    writing, refs, aliases = report['record_writing'], _Refs(), {}
    from app.services.name_list import coverage_gaps, coverage_notes, has_item_body, item_mark, without_marks
    listed = writing.get('name_list') if isinstance(writing.get('name_list'), dict) else None
    # The [L] ids only let the host count evaluated hits; readers never see them.
    unmark = without_marks if listed else (lambda text: text)
    covered_marks = set()
    source_audit = writing_checkpoint_present(writing) or writing_source_audit_present(writing)
    windowed = windowed_writing_present(writing)
    excerpts = {}

    def source_ref(alias):
        if alias not in aliases:
            entry = writing['sources'][alias]
            raw, kind = entry['source'], entry['source_kind']
            source = dict(_basis_source(raw), source_kind=kind,
                quote=str(raw.get('quote') or raw.get('excerpt') or raw.get('value') or ''))
            source.pop('quote_delivery', None)
            aliases[alias] = refs.add('R' if kind == 'record' else 'B',
                (kind, json.dumps(source, sort_keys=True, ensure_ascii=False)), source)
        return aliases[alias]

    def source_excerpt(alias):
        if alias not in excerpts:
            source = writing['sources'][alias]['source']
            excerpts[alias] = (source.get('excerpt') or
                (read_writing_excerpt(source) if read_writing_excerpt else None))
        return excerpts[alias]

    writing_parts = record_writing_parts(report, version, run_id=run_id, version_id=version_id,
        read_writing_excerpt=read_writing_excerpt)
    reading, _, parts, _ = writing_parts
    known_max = max([int(alias[1:]) for alias in [*(writing.get('source_claims') or {}), *(writing.get('sources') or {})]
        if re.fullmatch(r'S[1-9][0-9]*', str(alias))] + [int(ref[1:]) for segment in writing.get('segments') or []
        if isinstance(segment, dict) for ref in segment.get('evidence_refs') or [] if re.fullmatch(r'S[1-9][0-9]*', str(ref))]
        + [0])
    show_body = not reading.get('source_table_gaps') or writing_has_audited_body(writing_parts)
    sections, sources = {}, {}
    for part in parts:
        fragments, cited, body_length = [], [], 0
        annotations = {}
        has_blocked_claim = False
        claims = {s['segment_id']: s for s in part['claims']}
        if part['mapping_valid'] and show_body:
            for segment in part['segments']:
                text = segment['text']
                if segment.get('kind') == 'structure':
                    # Frozen headings are already rendered by the author's shape;
                    # blank lines and table layout rows stay as written.
                    if not text.strip() or 'section_title' not in segment and (
                            writing_table_row(text) or writing_table_separator(text)):
                        fragments.append(text)
                    continue
                if segment['segment_id'] in part['heading_ids']:
                    fragments.append(unmark(text))
                    continue  # Subheadings retain original text but are never factual claims.
                claim = claims[segment['segment_id']]
                status = claim['projection_status']
                if status == 'blocked':
                    has_blocked_claim = True
                    fragments.append(_writing_hidden_line(text, _writing_block_words(claim)))
                    continue  # The original stays only in record_writing's audit, never Word/body.
                body_length += _writing_body_length(text)
                list_mark = listed and part['key'] == listed.get('section_key') and item_mark(text)
                sentence_aliases = []

                def marker(match):
                    alias = match[1]
                    if alias in claim.get('missing_check_ids', []):
                        # Unchecked proofs keep their literal marker, never a quote link.
                        return '' if claim['missing_proof_valid'] else match[0]
                    entry = writing.get('sources', {}).get(alias) or {}
                    if ((source_audit or windowed) and alias not in claim.get('valid_source_refs', [])
                            or alias not in claim.get('evidence_refs', [])
                            or alias in writing.get('missing_checks', {})
                            or entry.get('source_kind') not in ('record', 'reference', 'run_input')
                            or not isinstance(entry.get('source'), dict)
                            or not entry['source'].get('source_ref')):
                        return ''  # Unlinked markers stay only in the frozen audit.
                    sentence_aliases.append(alias)
                    return ''
                rendered = _writing_rendered_citations(text, marker)
                rendered = _writing_without_alias_series(rendered, known_max)
                # C-style citation ids are foreign to writing. Keep the
                # diagnostic in prose and the raw id in the frozen audit.
                rendered = unmark(re.sub(r'\[C[0-9]+\]', '', rendered))
                if list_mark and has_item_body(rendered):
                    # Counted from the same shown, unhidden item the reader sees, opening with its id,
                    # only once markers and citations are gone and words remain.
                    covered_marks.add(list_mark)
                sentence_aliases = list(dict.fromkeys(sentence_aliases))
                if source_audit and claim.get('audit_completed'):
                    sentence_aliases = _writing_display_order(text, claim.get('literal_audit'),
                        sentence_aliases, source_excerpt)
                sentence_refs = [source_ref(alias) for alias in sentence_aliases]
                cited.extend(sentence_refs)
                group = '【出处：' + '、'.join(dict.fromkeys(sentence_refs)) + '】' if sentence_refs else ''
                mark = ''
                reason = None
                if status in ('flagged', 'unreviewed'):
                    reason = _writing_check_reason(claim if source_audit or status == 'flagged' else {})
                    mark = '（待核：' + reason + '）'
                # A table row keeps its last cell boundary after the source and mark.
                body, cell_end = _writing_table_annotated(rendered, group, '')
                tail = cell_end + text[len(text.rstrip()):]
                if reader_parts is not None and (reason or sentence_refs):
                    annotations[len(fragments)] = (body, reason, list(dict.fromkeys(sentence_refs)), tail)
                # Preserve original whitespace, even when a citation was the
                # last thing on a Markdown line or at a sentence boundary.
                fragments.append(body + mark + tail)
        if part.get('not_found'):
            fragments.append(DRAFT_NOT_FOUND_MESSAGE)
        elif show_body and not part['completed']:
            failure = part['generation_failure']
            if body_length:
                fragments.append('\n\n本节未写完' + ('（' + failure + '）' if failure else ''))
            elif not has_blocked_claim:
                fragments = [failure + '。' if failure else '本节未生成']
                annotations.clear()
            elif failure:
                fragments.append('\n\n' + failure + '。')
        sections[part['key']] = ''.join(fragments).strip()
        sources[part['key']] = list(dict.fromkeys(cited))
        if reader_parts is not None:
            pieces = []
            for index, fragment in enumerate(fragments):
                if index in annotations:
                    body, reason, source_ids, tail = annotations[index]
                    pieces.append(dict(text=body, source_ids=source_ids, **({'reason': reason} if reason else {})))
                    if tail:
                        pieces.append(dict(text=tail))
                else:
                    pieces.append(dict(text=fragment))
            reader_parts[part['key']] = pieces
        if body_lengths is not None:
            body_lengths[part['key']] = body_length
    completion = _record_writing_completion(report, version=version, writing_parts=writing_parts)
    incomplete = completion['state'] != 'complete'
    reasons = ['本次写作未完成，已生成正文保留；未核实的句子已就地标注。'] if incomplete else []
    notes = [report['platform_rule_change']] if report.get('platform_rule_change') else []
    from app.services.material_blocks.date_slice import notes as date_slice_notes
    # Nothing when every listed category was complete; one plain sentence per gap otherwise.
    notes.extend(date_slice_notes(writing.get('date_slices')))
    reading = completion['record_writing']['reading']
    if (windowed or reading.get('source_table_gaps')) and not reading['completed']:
        notes.append(writing_reading_notice(reading))
    # A deterministic-audit run's own notice is technical; only an unconfirmed state reaches readers.
    if source_audit and writing.get('semantic_review') is not False:
        notes.append('本次语义复核状态未能确认；出处检查保存信息不完整。')
    projected_writing = writing_without_response_attempts(writing)
    coverage = {}
    if listed:
        listed_notes = coverage_notes(listed, covered_marks)
        coverage['supplementary_notes'] = listed_notes['notes']
        if gaps := coverage_gaps(listed, listed_notes):
            # Structured beside the notes, so the administrator's list reads the same result.
            coverage['name_list_coverage'] = gaps
    return dict(_base(shape), state='not_checked' if incomplete else 'done', reasons=reasons, notes=notes,
        conclusion=PENDING if shape.conclusion else None, values={}, sections=sections, sources=sources,
        unverified=[], refs=refs.sources, organized=True, record_writing=projected_writing,
        result_completion=completion, **coverage)


def saved_record_writing_presentation(view, *, run_id=None, version_id=None, read_writing_excerpt=None):
    """Refresh display after effective() has bound edits to the saved result.

    The frozen shape and writing receipts are the only inputs. No version
    policy is invented and no saved prose, receipt, hash or edit is rewritten.
    """
    from app.services.material_blocks.record_writing import (
        CHECKPOINT_VERSION, SEMANTIC_REVIEW_NOTICE, writing_checkpoint_present,
    )
    writing = view.get('record_writing')
    if not isinstance(writing, dict) or not view.get('shape'):
        return view
    shape = AuthorShape.model_validate(view['shape'])
    if shape.kind != 'sections':
        return view
    body_lengths, reader_parts = {}, {}
    projected = _record_writing_projection(shape, dict(record_writing=writing),
        dict(author_shape=view['shape']), body_lengths=body_lengths, run_id=run_id, version_id=version_id,
        read_writing_excerpt=read_writing_excerpt, reader_parts=reader_parts)
    edited = {s.key for s in shape.sections if 'sections.' + s.key in view.get('edits', {})}
    reading = projected['result_completion']['record_writing']['reading']
    invalid_checkpoint = writing_checkpoint_present(writing) and reading.get('range_encoding') != CHECKPOINT_VERSION
    refs = dict(view.get('refs') or {}) if edited and not invalid_checkpoint else {}
    remap = {}
    for ident, source in projected['refs'].items():
        same = next((key for key, value in refs.items() if value == source), None)
        target = same or ident
        if target in refs and refs[target] != source:
            index = 1
            while ident[0] + str(index) in refs:
                index += 1
            target = ident[0] + str(index)
        refs[target] = source
        remap[ident] = target
    sections, sources = dict(view.get('sections') or {}), dict(view.get('sources') or {})
    for key, text in projected['sections'].items():
        if key in edited:
            reader_parts.pop(key, None)
            if invalid_checkpoint:
                sources[key] = []
            body_lengths[key] = _writing_body_length(sections.get(key) or '')
            continue
        def remap_sources(body):
            return re.sub(r'【出处：([^】]+)】',
                lambda match: '【出处：' + '、'.join(remap.get(ref, ref) for ref in match[1].split('、')) + '】', body)
        sections[key] = remap_sources(text)
        for piece in reader_parts.get(key, ()):
            piece['text'] = remap_sources(piece['text'])
            if 'source_ids' in piece:
                piece['source_ids'] = [remap.get(ref, ref) for ref in piece['source_ids']]
        sources[key] = [remap.get(ref, ref) for ref in projected['sources'].get(key, [])]
    # Older saved projections stored their own reading/audit notices; the fresh projection replaces them.
    from app.services.material_blocks.date_slice import NOTE_PREFIX as DATE_SLICE_NOTE
    notes = [note for note in view.get('notes') or [] if note != SEMANTIC_REVIEW_NOTICE
             and not str(note).startswith(('原文阅读：', DATE_SLICE_NOTE))]
    notes = list(dict.fromkeys([*notes, *projected['notes']]))
    counts = projected['result_completion']['record_writing']['segments']
    metrics = dict(section_count=sum(n > 0 for n in body_lengths.values()),
        character_count=sum(body_lengths.values()),
        source_count=len({ref for key in body_lengths for ref in sources.get(key, []) if ref in refs}),
        pending_sentence_count=sum(counts[key] for key in ('flagged', 'unreviewed', 'blocked')))
    # The list gaps follow only this fresh projection, never an older saved copy.
    view = {key: value for key, value in view.items() if key != 'name_list_coverage'}
    return {**view, **{key: projected[key] for key in ('state', 'reasons', 'result_completion', 'supplementary_notes',
                                                    'name_list_coverage') if key in projected},
        'sections': sections, 'sources': sources, 'refs': refs, 'notes': notes, 'writing_metrics': metrics,
        'reader_parts': reader_parts}


def organize(version, result, *, call_model) -> dict | None:
    """The author result of one finished run, or None when the version has no shape.

    call_model(messages, tools) -> assistant message dict with tool_calls/content.
    """
    shape = version_shape(version)
    if shape is None:
        return None
    report = result.get('output_object') or {}
    if isinstance(report, dict) and isinstance(report.get('record_writing'), dict):
        if result.get('record_writing_active') is True:
            projected = project_record_writing(version, report)
            if projected is not None:
                from app.services.check_result_completion import derive
                completion = derive(report, status=result.get('status'), trace=result.get('trace'), version=version)
                projected['result_completion'] = completion
                if completion['state'] != 'complete':
                    projected.update(state='not_checked', reasons=[
                        '本次写作未完成，已生成正文保留；未核实的句子已就地标注。'])
                return projected
        return not_organized(shape, 'not_checked', '本次写作缺少可核对的宿主结果，请查看已保存记录')
    from app.services.check_result_completion import NO_RESULT_TEXT, record_no_usable_result
    if str(result.get('status') or 'success') != 'success':
        return not_organized(shape, 'not_checked', NO_RESULT_TEXT)
    if record_no_usable_result(report):
        # Every conclusion must trace to verified source text; nothing here can carry one.
        return not_organized(shape, 'not_checked', NO_RESULT_TEXT)
    from app.services.decision_rules_lifecycle import declaration
    if declaration(version) is not None:
        return _decision_shape(version, result, shape)
    mats, refs = materials(result, problems_only=shape.show == 'problems_only')
    if mats is None:
        return not_organized(shape, 'manual_required', '这种结果暂不能整理成作者的结果样子，请看原始记录')
    from app.services.runtime_limit_visibility import safe_hit as hit, safe_projection
    _record_organize_limits(result, lambda: _material_limit_hits(refs))
    messages, tools = messages_for(shape, mats, author_output_text(version), has_ids=bool(refs.sources)), [tool_schema(shape)]
    raw, errors = None, ['没有交结果']
    for _ in range(MAX_ATTEMPTS):
        try:
            response = call_model(messages, tools) or {}
        except Exception as exc:  # the run's own result stays intact; only the arrangement failed
            failed = f'{type(exc).__name__}: {str(exc)[:300]}'
            # A retry that fails too keeps the first failure: it is usually the cause of the second.
            raw = f'{raw}；{failed}' if errors == ['整理调用失败'] else failed
            errors = ['整理调用失败']
            continue
        if response.get('finish_reason') == 'length':
            raw, errors = None, ['整理输出达到上限，未完整提交']
            messages.append(dict(role='user', content='上次输出被截断，请缩短文字后完整调用submit_result。'))
            continue
        calls = [c for c in response.get('tool_calls') or [] if (c.get('function') or {}).get('name') == 'submit_result']
        raw = calls[0]['function'].get('arguments') if calls else response.get('content')
        args = _parse(raw) if calls else None
        errors = ['没有调用 submit_result'] if not calls else (['参数不是 JSON'] if args is None else check_submission(shape, args))
        if not errors:
            safe_projection(_mark_organize_continued, result, error_target=result)
            return dict(_base(shape), **_record(shape, args, refs, mats))
        if len(str(raw or '')) > 2000:
            _record_organize_limits(result, lambda: [hit('read_window_cap',
                phase='organize',limit_key='author_material.correction_history_chars',effective_value=2000,
                used=2000,unit='chars',measurement='actual',source='platform_default',effect='unknown',
                unfinished=[dict(kind='history_omitted',known=True,remaining=len(str(raw))-2000)])])
        messages = messages + [dict(role='assistant', content=str(raw or '')[:2000]),
                               dict(role='user', content='交结果不符合平台规则：' + '；'.join(errors) + '。请重新调用 submit_result 交一次。')]
    _record_organize_limits(result, lambda: [hit('retry_cap',
        phase='organize', limit_key='author_result.max_attempts', effective_value=MAX_ATTEMPTS,
        used=MAX_ATTEMPTS, unit='calls', measurement='actual', source='platform_default', effect='incomplete',
        unfinished=[dict(kind='unorganized', known=False, unknown_reason='organization_submission_not_accepted')])])
    return not_organized(shape, 'manual_required', '没能整理成作者的结果样子（' + '；'.join(errors) + '），请看原始记录', raw=raw)
