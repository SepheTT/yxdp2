"""One projection of a run's result for every page and export.

A run whose version had a confirmed author shape is shown in that shape, with
human edits on top. Older runs keep their stored result untouched; adapters only
read them. Pages never re-derive results themselves.
"""
from __future__ import annotations
import re
import json

from fastapi import HTTPException

from app.core.database import fetch_one, loads_json
from app.schemas.author_shape import AuthorShape, NOT_CHECKED, PENDING
from app.services.author_result_edits import author_result_editable, effective, run_edits
from app.services.check_result_completion import (NO_RESULT_TEXT, NO_VERIFIABLE_RESULT, QUESTION_SCOPE_NOTE, material_gap_notes,
    saved_trace as completion_trace, table_material_coverage)
from app.services.result_display import report_status_labels, status_labels
from app.services.runtime_limit_visibility import safe_for_saved_run as for_saved_run

VIEW_SCHEMA = 'result_view/v1'
STATE_LABEL = dict(done='', manual_required=PENDING, not_checked=NOT_CHECKED)


def completion_view(view, report, *, status=None, trace=None, completion=None, reader=True):
    from app.services.runtime_limit_visibility import safe_projection
    return safe_projection(_completion_view, view, report, status=status, trace=trace,
        completion=completion, reader=reader, fallback=view, error_code='completion_projection_failed')


def _completion_view(view, report, *, status=None, trace=None, completion=None, reader=True):
    """Attach scope beside the author's fields and human edit marks, never save it."""
    from app.services.check_result_completion import is_check_result
    from app.services.runtime_limit_visibility import safe_derive as derive
    if isinstance(report, dict) and isinstance(report.get('decision'), dict):
        # PR3's completed/manual contract owns decision results, not the legacy checker.
        return with_attention({**view, 'decision': report['decision'],
            **({'result_completion': completion} if completion else {})})
    if reader and isinstance(report, dict) and report.get('schema_version') == 'evidence_floor/v1':
        view = _floor_review_notes(view, report)
    if not is_check_result(report) and completion is None:
        return with_attention(view)
    c = completion or derive(report, status=status, trace=trace, error_target=view)
    if c is None:
        return view
    if c['state'] == 'complete' and isinstance(report.get('record_writing'), dict):
        from app.services.material_blocks.record_writing import CHECKPOINT_VERSION, writing_checkpoint_present
        author_completion = view.get('result_completion') or {}
        author_reading = (author_completion.get('record_writing') or {}).get('reading') or {}
        if (writing_checkpoint_present(report['record_writing']) and author_completion.get('state') == 'incomplete'
                and author_reading.get('range_encoding') != CHECKPOINT_VERSION):
            c = author_completion
    view = {**view, 'result_completion': c}
    if reader and isinstance(report, dict) and report.get('schema_version') == 'check_items/v1':
        view = _reader_check_reasons(view, report, c)
    if reader and view.get('notes'):
        view['notes'] = _reader_notes(view['notes'], report, c)
    if isinstance(report.get('record_writing'), dict):
        if c['state'] == 'processing' and view.get('notes'):
            from app.services.check_result_completion import WRITING_UNREAD_PREFIX
            # A mid-run checkpoint saved its partial reading share; only a stopped run may say it read too little.
            view['notes'] = [note for note in view['notes'] if not str(note).startswith(WRITING_UNREAD_PREFIX)]
        view.update(record_writing=c.get('record_writing') or report['record_writing'],
            state='done' if c['state'] == 'complete' else 'not_checked',
            state_label='' if c['state'] == 'complete' else c['label'])
    # The author's conclusion stays; only an unfinished check may not wear it.
    if view.get('conclusion') and c['state'] == 'incomplete':
        view['conclusion'] = {**view['conclusion'], 'display': c['label']}
    if reader:
        view = _reader_summary_notes(view, report)
    return with_attention(view)


def _floor_review_notes(view, report):
    from collections import Counter
    from app.services.evidence_floor_service import manual_review

    findings = [f for f in report.get('findings') or [] if f.get('gap_reasons')]
    expected = manual_review(findings)['items']
    if not expected or (report.get('manual_review') or {}).get('items', expected) != expected:
        return view
    note_counts = Counter(view.get('notes') or [])
    generated = [(item['label'] or '本次结果') + '：' + ' '.join(item['reasons']) for item in expected]
    # Only remove the exact notes associated with this run and account for duplicates.
    if Counter(generated) - note_counts:
        return view
    remaining = Counter(generated)
    notes = []
    for note in view.get('notes') or []:
        if remaining[note]:
            remaining[note] -= 1
        else:
            notes.append(note)
    review = [dict(number=index, text='' if f.get('rejected_citations') or 'citation_rejected' in f['gap_reasons']
                   else item['label'], reasons=item['reasons'])
              for index, (item, f) in enumerate(zip(expected, findings), 1)]
    return {**view, 'notes': notes, 'evidence_review': review}

def _reader_check_reasons(view, report, completion):
    from app.services.runtime_limits import pending_reason

    notes = view.get('notes') or []
    items = report.get('items') or []
    labels = report_status_labels(report)
    counts = {label: sum(i.get('conclusion_code') == code for i in items)
              for code, label in labels.items() if code in ('no_concern', 'not_applicable', 'out_of_scope')}
    normal = '仅计数，不逐条展开：' + '、'.join(f'{k}{v}项' for k, v in counts.items() if v)
    # Retain recorded counts in the report, without the organizer's instruction.
    if normal in notes:
        view = {**view, 'notes': [note for note in notes if note != normal]}
    entries = {}
    for item in items:
        if item.get('conclusion_code') == 'manual_required':
            label = (item.get('object_name') or '') + ' · ' + (item.get('check_label') or '检查项')
            entries.setdefault(label, []).append(item)
    grouped = {}
    for entry in completion.get('manual') or []:
        matches = entries.get(entry['label']) or []
        if len(matches) != 1 or pending_reason(matches[0]) != entry['reason']:
            continue
        item = matches[0]
        reasons = [reason for reason in item.get('review_reasons') or [] if reason in entry['reason']]
        if not reasons or '；'.join(dict.fromkeys(reasons)) != entry['reason']:
            continue
        for reason in reasons:
            grouped.setdefault(reason, []).append(entry['label'])
    return {**view, 'check_review_groups': grouped} if grouped else view


def _reader_notes(notes, report, completion):
    reviews = completion.get('manual') or []
    if not (notes and reviews and isinstance(report, dict) and report.get('encounter_ref')):
        return notes
    from app.services.author_result_service import FLOOR_MANUAL, record_manual_issue_note
    from app.services.check_result_completion import record_issue_review_item

    issues = [issue for issue in report.get('issues') or [] if issue.get('evidence_floor_verdict') == FLOOR_MANUAL]
    if not issues or any(issue.get('record_evidence_status') == 'blocked' for issue in issues):
        return notes
    note = record_manual_issue_note(issues)
    if note not in notes:
        return notes
    # Every affected issue must already have its own reason in the reader view.
    entries = [record_issue_review_item(issue) for issue in issues]
    if any(entries.count(entry) != 1 or entry not in reviews for entry in entries):
        return notes
    return [text for text in notes if text != note]


_SUMMARY_SOURCE_LABELS = {'病历', '病历原文', '原表', '原文', '依据', '依据资料', '参考资料'}


def _summary_compare_text(text, refs):
    def source_label(match):
        label = match[1].strip()
        if label in _SUMMARY_SOURCE_LABELS:
            return ''
        ids = re.split(r'\s*[、,，;；]\s*', re.sub(r'^(?:出处|依据|来源|见)\s*[:：]?\s*', '', label))
        return '' if all(id_ in refs for id_ in ids) else match[0]

    text = re.sub(r'[（(]([^（）()]+)[）)]', source_label, text)
    # Keep punctuation between digits: a decimal, ratio or numbered list can change the meaning.
    return re.sub(r'[\s“”‘’"（）()]|(?<!\d)[,，.。:：;；、!?！？…]|[,，.。:：;；、!?！？…](?!\d)', '', text)


def _reader_summary_notes(view, report):
    notes = view.get('notes')
    if not (notes and isinstance(report, dict) and isinstance(report.get('facts'), list) and report.get('issues') == []):
        return view
    from app.services.author_result_service import record_summary_notes

    summaries = record_summary_notes(report)
    # The organizer appends these after host notes. Match that suffix so a host note with the same text stays put.
    if not summaries or notes[-len(summaries):] != summaries:
        return view

    conclusion = view.get('conclusion') or {}
    fields = view.get('fields') or []
    sections = view.get('sections') or []
    labels = {conclusion.get('label'), *(field['label'] for field in fields), *(section['title'] for section in sections)}
    values = [conclusion.get('display')]
    for field in fields:
        value = field.get('value')
        values.extend(value if isinstance(value, list) else [value])
    values.extend(section['text'] for section in sections)
    refs = view.get('refs') or {}
    visible = ''.join(_summary_compare_text(value, refs) for value in values if value)

    supplements = []
    for note in dict.fromkeys(summaries):
        head = re.split(r'[:：]', note, maxsplit=1)
        body = head[1] if len(head) == 2 and head[0].strip() in labels else note
        normalized = _summary_compare_text(body, refs)
        if not normalized or normalized not in visible:
            supplements.append(note)
    return {**view, 'notes': notes[:-len(summaries)],
            'supplementary_notes': list(dict.fromkeys([*(view.get('supplementary_notes') or []), *supplements]))}


# Presentation only. Saved coverage, author fields and evidence checks are untouched.
_CITATION_CHECK_NOTICE = '部分引用未通过本次交付原文核对'
_ALL_FINDINGS_REASON = '查出的问题都需人工确认，结论待人工判断'
_SINGLE_JUDGMENT_REASON = '按记录或规则需人工判断'
_MANUAL_REASONS = {_ALL_FINDINGS_REASON: '请逐条核对列出的问题。', _SINGLE_JUDGMENT_REASON: '请结合原文核对这项判断。'}
_EVIDENCE_RULE_CHANGE = '平台底线规则变化：缺少本次已核对依据的判断改为需人工。'
ATTENTION_WORDS = {
    'user_stop': '你已停止这份检查，尚未完成',
    '结果已生成，覆盖范围待核对': '无法确认是否查全。',
    '这个技能没有可逐项对照的检查清单，平台无法确认是否全部查完，请人工核对覆盖范围': '这个技能没有逐项检查清单，无法确认是否查全。',
    '有方面没查成，已查出的问题照常列出': '部分内容没查完，已查出的问题仍保留。',
    '没查全的地方：有病历事实没对上原文': '部分病历内容没能对上原文，已查出的问题仍保留。',
    '没查全的地方：病历缺少所需记载': '病历里缺少判断所需的记载，已查出的问题仍保留。',
    'patient_record_unreferenced_mentions': '部分病历内容没能对上原文，已查出的问题仍保留。',
    _EVIDENCE_RULE_CHANGE: '有些判断缺少核对过的依据，已列为待人工判断。',
    'consistency_review_incomplete': '这份结果还有引用需要对照原文核对。',
    _CITATION_CHECK_NOTICE: '部分引用没能对照原文核实',
    '有内容的出处没有对上本次已核对的依据': '部分内容未能找到对应的已核实原文，请人工核对。',
    'tool_runtime_file_operations_unavailable': '本次无法读取或保存文件，请核对所需材料和结果是否齐全。',
    'tool_runtime_network_tools_disabled': '本次没有开放联网查询；需要网上资料时，请先补充资料再运行。',
    'tool_runtime_search_skill_kb_document_context_unmapped': '部分依据资料无法打开原文，请核对资料是否可读。',
    'tool_runtime_tool_call_batch_truncated': '本次有部分处理步骤没有执行，请核对未完成范围后重新运行。',
    'tool_runtime_evidence_contract_failed': '本次结果的出处未通过核对，请人工核对原文。',
    'tool_runtime_required_coverage_failed': '本次没有查完全部必需内容，请核对未完成范围。',
    'child_skill_failure_observed': '流程中的一项能力运行失败，请查看分步结果。',
    'terminal_result_failed': '本次未能形成符合要求的完整结果，请核对结果或重新运行。',
    'completion_contract_failed': '本次结果未满足完成要求，请核对未完成范围。',
    'tool_runtime_search_skill_kb_no_readable_docs': '这个技能还没有可查的依据资料，查资料这一步没有结果；请在技能里选好依据资料。',
    'patient_record_note_omitted': '有一条说明不符合格式，已省略；请以列出的结论和原文为准。',
    'patient_record_note_fact_unverified': '有说明引用的病历内容未核实到原文，请以原文为准。',
    'patient_record_basis_unverified': '部分问题引用的依据资料未能全部核实到原文，请人工核对依据。',
}
# The reviewed snapshot retains its original wording. Reader copy describes what this run could do.
_READER_SEARCH_WARNINGS = {
    'tool_runtime_search_skill_kb_no_readable_docs': '本次没有可读取的参考资料，未进行参考资料检索。',
    'tool_runtime_search_skill_kb_document_context_unmapped': '本次无法从当前文档中检索原文。',
    'tool_runtime_network_tools_disabled': '本次未开放联网查询。',
}
# Report-level degradations: the pending/gap lines already say what happened; these only speak when nothing else does.
REPORT_LEVEL_WORDS = {
    'patient_record_report_invalid': '报告未通过核对，已转人工复核。',
    'patient_record_report_degraded_needs_manual': '报告未通过核对，已转人工复核。',
    'patient_record_items_omitted_needs_manual': '部分条目未通过核对，已移除并转人工复核。',
    'issue_kept_without_sourceless_fact': '部分问题去掉了未对上原文的病历内容，只保留已核实的部分，请人工核对。',
}

_TIME_STOP_TEXT = '检查时间已用完，部分内容没查完，请人工核对。'
_STOP_COPY = {
    **dict.fromkeys(('time_cap', 'node_time_cap', 'system_time_budget', 'object_timeout',
                     'record_object_parent_budget_exhausted'), _TIME_STOP_TEXT),
    'input_cap': '资料太多，部分内容没查完，请人工核对。',
    'cumulative_input_cap': '本次能处理的资料量已用完，部分内容没查完，请人工核对。',
    **dict.fromkeys(('max_steps', 'max_rounds', 'model_attempt_cap'),
                    '本次可处理的次数已用完，部分内容没查完，请人工核对。'),
    'prefetch_time_cap': '资料准备时间已用完，部分资料还没读到，请人工核对。',
    'tool_call_repeated': '重复读取同一份资料，已停止继续处理。',
    'budget_exhausted': '试跑用量已用完，这一份没查完。下一步：缩小要查的范围，或换一份内容少些的资料再试。',
}
_OPEN_GAP_TEXT = '部分内容没查完，请人工核对。'
_OLD_GAP = '存在未交付原文、未完成检查或预算收尾，需人工复核'
_OLD_SCOPE_RULE = '完成判断另以明确缺口、执行中断及实际提交为准。'
_NO_VERIFIABLE_RESULT = NO_VERIFIABLE_RESULT
_CHECK_REASON_COPY = {
    _NO_VERIFIABLE_RESULT: '没有能对照原文的可用结果',
    '未读取病历原文，' + _NO_VERIFIABLE_RESULT: '没读到病历原文，没有可用的检查结果',
}


def _reader_stop(reason):
    from app.services.runtime_limits import STOP_LABELS
    reason = (reason or '').rstrip('。')
    return _STOP_COPY.get(reason) or next(
        (text for code, text in _STOP_COPY.items() if STOP_LABELS.get(code) == reason), None)


def _reader_material_words(text):
    return text.replace('实际交付', '已提供').replace('已交付', '已提供').replace('未交付', '未提供')


def _reference_warning(text):
    if '不要再调用' not in text:
        return text
    from app.services.tool_runtime.reference_data_tools import DRUG_LABEL_TOOL, DRUG_INTERACTION_TOOL, reference_reader_notice
    for tool, library in ((DRUG_LABEL_TOOL, '药品说明书库'), (DRUG_INTERACTION_TOOL, '药物相互作用库')):
        if f'本次运行{library}不可用，不要再调用' in text:
            return reference_reader_notice(tool)
    return text


def attention_text(text, *, reader=True):
    import re
    text = str(text or '').strip()
    if reader and text.rstrip('。') in _MANUAL_REASONS:
        return _MANUAL_REASONS[text.rstrip('。')]
    if reader and text in (_EVIDENCE_RULE_CHANGE, ATTENTION_WORDS[_EVIDENCE_RULE_CHANGE]):
        return '部分判断缺少已核实的依据，请对照原文核对。'
    if reader and (plain := _CHECK_REASON_COPY.get(text.rstrip('。'))):
        return plain
    text = text.replace('（模型说明，不可引用）', '')
    code = text.split(':', 1)[0]
    if reader and code in _READER_SEARCH_WARNINGS:
        return _READER_SEARCH_WARNINGS[code]
    if text in ATTENTION_WORDS or code in ATTENTION_WORDS:
        return ATTENTION_WORDS.get(text) or ATTENTION_WORDS[code]
    if text.startswith('tool_runtime_protocol_error:'):
        return '本次回答格式异常，结果可能不完整，请核对结果或重新运行。'
    if reader:
        text = _reference_warning(text)
    text = text.replace(_CITATION_CHECK_NOTICE, ATTENTION_WORDS[_CITATION_CHECK_NOTICE])
    text = text.replace('病历事实部分未完整核对，需人工核实。', '部分病历内容还没核实清楚')
    text = re.sub(r'独立复核发现结论与技能规则或所引原文矛盾，需按规则重判或改判(?:需人工|人工)。?',
                  '再次核对时发现判断与检查要求或所引原文不一致，需要重新判断。', text)
    text = re.sub(r'^经平台核对需人工确认的问题（(\d+) 条）：', r'以下 \1 条问题待核对：', text)
    text = text.removeprefix('没查全的地方：')
    text = _plain_internal_ids(text)
    if reader:
        # Internal markers and gap codes are host ids, not words; the saved text keeps them.
        text = re.sub(r'\s*[（(]?\{(?:fact|basis):[^}]*\}[）)]?', '', text)
        # skill_input's material-gap template: "{材料}未随首条交付，准备时有缺口（codes），已计入未完成…"
        text = re.sub(r'，准备时有缺口[（(][^）)]*[）)]', '', text).replace('未随首条交付', '没能一并提供').replace(
            '，已计入未完成，需按需补读或人工复核', '，请对照原文核对')
        text = text.replace('收尾未形成可用报告', '这次没能生成可用的报告').replace(
            '本次检查已达到使用限额', '本次能处理的资料量已用完')
    return text


def _plain_internal_ids(text):
    """Stop codes and removed-item numbers are host ids, not words; saved text is unchanged."""
    from app.services.runtime_limits import STOP_LABELS, stop_label
    from app.services.runtime_limit_visibility import ALIASES, LIMITS
    def stop(match):
        code = match.group(1)
        if code not in STOP_LABELS and ALIASES.get(code, code) not in LIMITS:
            return match.group(0)
        label = stop_label(code)
        return '' if label in text else f'（{label}）'
    text = re.sub(r'[（(]([a-z][a-z0-9_]{2,})[）)]', stop, text)
    # These messages name facts/issues the report removed, so a number would point at nothing on the page.
    text = re.sub(r'原问题：I\d+\s*', '原问题：', text)
    def facts(match):
        n = len(re.findall(r'f\d+', match.group(0)))
        return '一条病历事实' if n == 1 else f'{n} 条病历事实'
    text = re.sub(r'事实 ?f\d+(?: ?[、,，] ?f\d+)* ?', facts, text)
    return re.sub(r'问题 ?I\d+ ?', '一个问题', text)


def _material_shortfall(text):
    match = re.search(r'尚有\s*(\d+)\s*条(?:原文)?未交付', text)
    return ('material_shortfall', int(match[1])) if match else None


def completed_tool_stop(completion, reason):
    from app.services.runtime_limits import stop_label
    return bool(completion.get('state') == 'complete' and completion.get('coverage_known')
                and completion.get('pending') == [] and
                reason.startswith(stop_label('tool_call_repeated')))


def attention_messages(view, *, reader=True):
    """Group plain-language reasons; keep source categories and every original for review."""
    messages = {}
    c = view.get('result_completion') or {}
    # Nothing usable was produced: one plain reason replaces stop and limit wording.
    no_result = any(item.get('reason') == NO_RESULT_TEXT for item in c.get('pending') or [])
    stops = c.get('stop_reasons') or []
    stops_by_text = {reason.rstrip('。'): reason for reason in stops}
    limits = {} if no_result else c.get('runtime_limits') or {}
    writing = c.get('record_writing')
    active_limits = [hit for hit in limits.get('hits') or []
                     if hit.get('effect') not in ('continued', 'complete_before_stop', 'quote_preview')]
    explicit_limits = [hit for hit in active_limits if reader and not writing and hit.get('code') in _STOP_COPY
                       and hit.get('effect') == 'incomplete' and hit.get('phase') != 'organize']
    identified_stops = [_STOP_COPY[hit['code']] for hit in explicit_limits]
    if reader and not writing:
        identified_stops.extend(text for reason in stops if (text := _reader_stop(reason)))
    def add(text, source, group=None, originals=None, cause=None):
        original = str(text or '').strip()
        text = attention_text(original, reader=reader)
        if not text:
            return
        key = cause or ' '.join(text.split()).rstrip('。；;')
        item = messages.setdefault(key, dict(text=text, sources=[], group=group or 'manual', originals=[]))
        for value in originals or [original]:
            if value not in item['originals']:
                item['originals'].append(value)
        if source not in item['sources']:
            item['sources'].append(source)
        return item
    label, scope = c.get('label'), c.get('scope_note')
    original_scope = scope
    limit_message = limits.get('message') or ''
    if reader and limit_message.removeprefix('停止原因：').startswith(
            '工具和参数连续重复，已停止继续读取'):
        if not completed_tool_stop(c, limit_message.removeprefix('停止原因：')):
            add(_OPEN_GAP_TEXT, 'runtime_limits', 'coverage', [limit_message])
        limit_message = ''
    if reader and limit_message.startswith('一致性复核只查看了部分引用'):
        add(ATTENTION_WORDS['consistency_review_incomplete'], 'evidence', originals=[limit_message])
        limit_message = ''
    shortfalls = {}
    if reader and not writing:
        for item in c.get('pending') or []:
            if item['label'] == '材料交付范围' and (cause := _material_shortfall(item['reason'])):
                detail = _reader_material_words(item['reason'])
                step = item.get('next_step')
                shortfalls[cause] = '资料提供情况：' + detail + ('；下一步：' + step if step else '')
        if not active_limits and (cause := _material_shortfall(limit_message)):
            shortfalls[cause] = _reader_material_words(limit_message)
            add(shortfalls[cause], 'runtime_limits', 'coverage', [limit_message], cause=cause)
    writing_time_limit = reader and writing and any(
        _STOP_COPY.get(hit.get('code')) == _TIME_STOP_TEXT for hit in active_limits)
    if writing_time_limit:
        reason = next((reason for reason in stops if _reader_stop(reason) == _TIME_STOP_TEXT),
                      '本次写作时间已用完')
        text = '停止原因：' + reason
        add(text, 'runtime_limits', 'coverage', [limit_message or text])
    if reader and scope and _OLD_SCOPE_RULE in scope:
        scope = QUESTION_SCOPE_NOTE
    if reader and scope == QUESTION_SCOPE_NOTE and not active_limits and (
            limit_message.endswith(scope) or limit_message.startswith('本次按问题读取，覆盖范围待核对；')):
        if limit_message.endswith(scope):
            scope = limit_message
        add(scope, 'runtime_limits', 'coverage', [limit_message])
    if scope == '此技能无逐项清单，覆盖范围由技能自述':
        scope = None
    if writing and c.get('state') == 'incomplete':
        reading, sections = writing['reading'], writing['sections']
        if not reading['completed']:
            add('病历原文尚未读完。', 'pending', 'coverage')
        if missing := sections['expected'] - sections['completed']:
            add(f'有 {missing} 节正文尚未写完。', 'pending', 'coverage')
        if writing['segments'].get('unreviewed'):
            add('有些句子的出处尚未核对完。', 'pending', 'coverage')
    elif not writing and not no_result and (scope or c.get('state') not in ('complete', 'processing')):
        add(scope or label, 'coverage', 'coverage', [v for v in (label, original_scope) if v])
    for hit in explicit_limits:
        notice = _STOP_COPY[hit['code']]
        remaining = next((item['remaining'] for item in hit.get('unfinished') or []
                          if item.get('known') and type(item.get('remaining')) is int and item['remaining'] > 0), None)
        add(notice + (f'还有 {remaining} 项待处理。' if remaining else ''), 'runtime_limits', 'coverage',
            [limits.get('message') or notice], cause=notice)
    from app.services.check_result_completion import WRITING_BUDGET_STOP
    # A writing run's unread notice already says why it stopped, in one plain sentence.
    writing_budget_stop = bool(reader and writing and WRITING_BUDGET_STOP in stops)
    writing_unread = writing_budget_stop and not (writing.get('reading') or {}).get('completed')
    if limit_message and len(active_limits) > len(explicit_limits) and not writing_time_limit and not writing_budget_stop:
        limit = limits['message']
        if reader:
            if limit.rstrip('。') in stops_by_text:
                limit = '停止原因：' + stops_by_text[limit.rstrip('。')]
            else:
                limit = _reader_material_words(limit)
        add(limit, 'runtime_limits', 'coverage', [limits['message']])
    from app.services.runtime_limits import stop_label
    for reason in stops:
        if reader and completed_tool_stop(c, reason):
            continue
        if reader and reason.startswith(stop_label('tool_call_repeated')):
            add(_OPEN_GAP_TEXT, 'stop_reasons', 'coverage', [reason])
            continue
        if writing and reason == stop_label(None):
            continue  # The run banner carries the error, and the coverage summary shows what is missing.
        if writing_unread and reason == WRITING_BUDGET_STOP:
            continue  # The unread notice already says this.
        notice = _reader_stop(reason) if reader and not writing else None
        add(notice or '停止原因：' + reason, 'stop_reasons' if reader else 'coverage',
            'coverage', ['停止原因：' + reason], cause=notice)
    check_groups = view.get('check_review_groups') or {}
    for category in (('manual',) if writing else ('pending', 'manual')):
        for item in c.get(category) or []:
            item_label, reason = item['label'], item['reason']
            text = f'{item_label}：{reason}'
            if reader and category == 'manual' and check_groups:
                matched = [cause for cause, labels in check_groups.items() if item_label in labels and cause in reason]
                if matched and '；'.join(matched) == reason:
                    continue
            if reader and category == 'manual' and writing and any(
                    section['title'] == item_label and any(part.get('reason') for part in section.get('reader_parts', ()))
                    for section in view.get('sections') or []):
                continue
            originals = [f"{text}；下一步：{item.get('next_step')}"]
            if reason == NO_RESULT_TEXT:
                add(NO_RESULT_TEXT, category, 'coverage', originals)
                continue
            if reader and category == 'pending' and item_label in ('本次检查', '检查范围'):
                # These are whole-run reasons, while distinct pending objects keep their own labels.
                if stop := stops_by_text.get(reason.rstrip('。')):
                    notice = _reader_stop(stop)
                    add(notice or '停止原因：' + stop, category, 'coverage', originals, cause=notice)
                    continue
                if reason.startswith(_OLD_GAP):
                    cause = next(iter(identified_stops), None)
                    add(cause or _OPEN_GAP_TEXT, 'coverage_gap', 'coverage', originals, cause=cause)
                    continue
                # Once the run is known to have stopped early, the missing report and the
                # unread record are its consequences: one cause, one next step.
                if identified_stops and ('停止原因：' in reason
                                         or reason.rstrip('。').endswith(_NO_VERIFIABLE_RESULT)):
                    add(identified_stops[0], 'coverage_gap', 'coverage', originals, cause=identified_stops[0])
                    continue
            cause = None
            if reader and category == 'pending':
                if item_label in ('所需材料', '材料交付范围'):
                    cause = _material_shortfall(reason)
                text = _reader_material_words(f'{item_label}：{attention_text(reason)}')
            step = item.get('next_step')
            if step and step not in text and (step != '人工核对' or (category == 'pending' and shortfalls)):
                text += '；下一步：' + step
            add(shortfalls.get(cause, text), category, 'coverage' if category == 'pending' else 'manual',
                originals, cause=cause)
    notes = view.get('notes') or []
    generic = '有方面没查成，已查出的问题照常列出'
    gaps = [n for n in notes if n.startswith('没查全的地方：')]
    for note in notes:
        if note == generic and gaps:
            continue
        coverage = note.startswith('没查全的地方：') or note == generic
        text = attention_text(note, reader=reader)
        if gaps and note == gaps[0] and generic in notes and '已查出的问题仍保留' not in text:
            text += '；已查出的问题仍保留。'
        add(text, 'notes', 'coverage' if coverage else 'manual', [note] + ([generic] if gaps and note == gaps[0] and generic in notes else []))
    if not writing and view.get('state') != 'done':
        reasons = view.get('reasons') or []
        all_manual = reader and any(str(reason).strip().rstrip('。') == _ALL_FINDINGS_REASON for reason in reasons)
        for reason in reasons:
            if all_manual and str(reason).strip().rstrip('。') == _SINGLE_JUDGMENT_REASON:
                continue
            if reader and view.get('evidence_review') and reason in {
                    '原文里有判断没有可核对的出处，平台已标“需人工”',
                    '有内容的出处没有对上本次已核对的依据'}:
                continue
            add(reason, 'reasons')
    for i, warning in enumerate(view.get('warning_messages') or []):
        if reader and view.get('evidence_review') and warning in {
                '部分判断缺少已核对依据，已标为需人工。',
                attention_text(_EVIDENCE_RULE_CHANGE)}:
            continue
        raw = (view.get('warning_originals') or [])[i:i+1]
        if reader and warning.removeprefix('停止原因：').startswith(stop_label('tool_call_repeated')):
            if not completed_tool_stop(c, warning.removeprefix('停止原因：')):
                add(_OPEN_GAP_TEXT, 'stop_reasons', 'coverage', raw)
            continue
        stop = _reader_stop(warning.removeprefix('停止原因：')) if reader and not writing else None
        add(stop or warning, 'warnings',
            'coverage' if warning == ATTENTION_WORDS['patient_record_unreferenced_mentions'] or stop else 'manual',
            raw, cause=stop)
    for cause, labels in check_groups.items():
        text = '以下项目缺少可核对的依据，请逐项确认。' if cause == '缺少本项规范资料原文依据' else attention_text(cause)
        message = add(text, 'check_review')
        if message:
            message['targets'] = list(dict.fromkeys([*message.get('targets', []), *labels]))
    if reader and writing and any(part.get('reason')
            for section in view.get('sections') or [] for part in section.get('reader_parts', ())):
        add('有些句子的出处需要核对。', 'evidence')
    if view.get('evidence_review'):
        add('部分内容缺少可核对的资料原文。' if any(
            '答案没有给出可核对的资料原文。' in item['reasons'] for item in view['evidence_review'])
            else '部分内容的出处需要核对。', 'evidence_review')
    if view.get('kind') == 'sections':
        for section in view.get('sections') or []:
            if section.get('unverified'):
                add(section['title'] + '：未能找到对应的已核实原文，请人工核对。', 'unverified')
    for item in messages.values():
        # Removed facts/issues lose their numbers above, so identical lines merge; say how many merged.
        for pattern, one, unit in ((r'事实 ?f\d+', '一条病历事实', '条病历事实'), (r'问题 ?I\d+', '一个问题', '个问题')):
            n = sum(re.search(pattern, o) is not None for o in item['originals'])
            if n > 1:
                item['text'] = item['text'].replace(one, f'{n} {unit}')
    return list(messages.values())


def with_attention(view, *, reader=True):
    return {**view, 'attention': attention_messages(view, reader=reader)}


def completion_reader_view(completion):
    if 'reader_attention' in completion or completion.get('record_writing'):
        return completion
    from app.services.runtime_limit_visibility import safe_projection
    messages = safe_projection(attention_messages, {'result_completion': completion}, fallback=None)
    if messages is None:
        return completion
    return {**completion, 'reader_attention': messages,
            **({'parts': [reader_explanations(part) for part in completion['parts']]} if completion.get('parts') else {})}


def completion_explanation(completion, *, include_label=True):
    if not completion:
        return ''
    messages = completion.get('reader_attention')
    if messages is None:
        messages = completion_reader_view(completion).get('reader_attention')
    if messages is None:
        from app.services.runtime_limit_visibility import safe_explanation
        return safe_explanation(completion)
    label = completion['label']
    return '；'.join([*([label] if include_label else []), *[msg['text'] for msg in messages if msg['text'] != label]])


def reader_explanations(value):
    """Attach display fields beside saved results, leaving the original objects intact."""
    if isinstance(value, list):
        return [reader_explanations(item) for item in value]
    if not isinstance(value, dict):
        return value
    value = dict(value)
    c = value.get('result_completion')
    if isinstance(c, dict) and 'state' in c:
        value['result_completion'] = completion_reader_view(c)
    for key in ('result_view', 'view', 'items'):
        if value.get(key) is not None:
            value[key] = reader_explanations(value[key])
    analysis = value.get('analysis_result')
    if isinstance(analysis, dict):
        summaries = {key: reader_explanations(analysis[key]) for key in ('batch_check_summary', 'table_review_summary')
                     if isinstance(analysis.get(key), dict)}
        if summaries:
            value['analysis_result'] = {**analysis, **summaries}
    raw = [w for warnings in (value.get('warnings'), analysis.get('warnings') if isinstance(analysis, dict) else None)
           if isinstance(warnings, list) for w in warnings]
    report = (analysis.get('output_object') or {}) if isinstance(analysis, dict) else {}
    explained = ''
    if isinstance(report, dict) and report.get('schema_version') == 'check_items/v1' and report.get('table_review_contract'):
        explained = ' '.join(item['text'] for item in (value.get('result_completion') or {}).get('reader_attention', [])
                             if 'stop_reasons' in item['sources'])
    messages = [(_reader_run_warning(warning) or _reference_warning(warning))
                if isinstance(warning, str) else warning for warning in raw]
    if explained:
        messages = [warning for warning in messages if not _explained_stop_warning(warning, explained)]
    if messages != raw:
        value['reader_warnings'] = []
        for message in messages:
            if message not in value['reader_warnings']:
                value['reader_warnings'].append(message)
    return value


# Run events the user needs no word for: a recovered model-protocol slip, and a spent input
# budget that the completion stop reason already states. Admins still see them.
SILENT_WARNINGS = {'tool_call_protocol_recovered', 'tool_loop_cumulative_input_cap_reached',
                   # The host repaired these before checking; there is nothing for the reader to do.
                   'encounter_ref_filled_by_host', 'gaps_filled_by_host', 'wrapped_output_unwrapped',
                   'report_think_wrapper_removed', 'report_json_wrapper_removed', 'report_json_syntax_repaired',
                   'source_ref_unwrapped',
                   # Dropped unknown report fields: audit only; content-bearing ones already add a gap.
                   'report_unknown_fields_dropped'}
FILE_NOTICE = 'tool_runtime_file_operations_unavailable'
NO_KNOWLEDGE_DOCS = 'tool_runtime_search_skill_kb_no_readable_docs'
WRITING_NO_KNOWLEDGE = '本技能未配置参考资料，涉及标准、指南的判断未经资料核对，请人工确认。'
_ATTACHMENT_SKIP_NOTICE = '有一份附件未能读取，请检查后重新上传。'
_DOCUMENT_REPORT_FAILURE_NOTICE = '文档报告没能整理完成，请查看保留的内容或重新运行。'
_READER_RUN_WARNING_WORDS = {
    'bound_file_skipped': _ATTACHMENT_SKIP_NOTICE,
    'runtime_file_skipped': _ATTACHMENT_SKIP_NOTICE,
    'item_split_failed': '条目识别没完成，已按原行继续检查。',
    'item_split_empty': '没有识别出可核对的条目，已按原行继续检查。',
    'invalid_output_artifact_skipped': '有一份生成文件未能交付，请检查结果或重新运行。',
    'patient_record_items_repaired_or_omitted': '部分病历报告条目已修正或省略，请结合原文核对。',
    'patient_record_model_text_unverified': '病历分析有内容未能对照原文核实，请核对原文。',
    'tool_runtime_sqlite_tools_disabled': '本次无法查询本地数据；需要其中的内容时，请补充原始资料。',
    'tool_runtime_validation_tools_disabled': '本次未能使用校验工具，请对照原文核对结果。',
    'tool_runtime_task_tools_disabled': '本次无法使用任务工具，请核对所需结果是否齐全。',
    'tool_runtime_orchestration_tools_disabled': '本次无法调用其他能力，请核对所需检查是否齐全。',
    'tool_runtime_web_search_no_host_conn': '本次无法联网查询；需要网上资料时，请补充资料后重试。',
    'tool_runtime_web_search_config_error': '本次无法联网查询；需要网上资料时，请补充资料后重试。',
    'tool_runtime_document_report_assemble_failed': _DOCUMENT_REPORT_FAILURE_NOTICE,
    'document_report_autofill_failed': _DOCUMENT_REPORT_FAILURE_NOTICE,
    'capability_discovery_guard_exhausted': '本次没能查到要用的能力，请选定能力后重试。',
    'ocr_not_authorized': '扫描表格未能核对，请对照原件。',
    'table_structure_unverified': '表格的行列未经核对，请对照原件。',
    'graph_failed': '部分资料未能关联，本次仍可按原文查找。',
    'latest_request_failed': '资料的最新一次处理未完成，本次使用上一可用版本。',
    'coverage_degraded': '资料正文未能完整读取，请对照原件。',
    'table_pages_excluded': '部分页面的表格没有读取，涉及表格的内容请对照原件。',
    'program_recognized_unreviewed': '资料据原件整理，使用时请对照原文。',
    'figure_structure_unverified': '图片里的内容未逐项核对，请对照原件。',
    'invalid_table_units_excluded': '部分表格未能核对，使用时请对照原件。',
}


def _reader_run_warning(warning):
    return _READER_RUN_WARNING_WORDS.get(warning.split(':', 1)[0])


def silent_warning(warning, warnings):
    return (warning in SILENT_WARNINGS or re.fullmatch(r'facts\[\d+\]\.dimension_unknown_as_other', warning) is not None
            or (warning.startswith('tool_runtime_protocol_error:') and 'tool_call_protocol_recovered' in warnings))


def run_uses_files(run):
    """Whether files could matter to this run: input files, a declared file result, or files it produced.

    None means the row does not carry the columns, so callers keep showing the notice."""
    if not isinstance(run, dict) or 'input_files_json' not in run:
        return None
    if loads_json(run.get('input_files_json'), []) or loads_json(run.get('output_artifacts_json'), []) or run.get('output_file_id'):
        return True
    snapshot = run.get('skill_version_snapshot') or loads_json(run.get('skill_version_snapshot_json'), {}) or {}
    schema = snapshot.get('output_schema') or loads_json(snapshot.get('output_schema_json'), {}) or {}
    schema = loads_json(schema, {}) if isinstance(schema, str) else schema
    return ((schema or {}).get('result_contract') or {}).get('kind') == 'file'


def _stop_reached(warning):
    """tool_loop_<stop>_reached names a stop that already has words people read in the stop reasons."""
    from app.services.runtime_limits import STOP_LABELS
    code = re.fullmatch(r'tool_loop_([a-z0-9_]+)_reached', warning)
    return STOP_LABELS.get(code.group(1)) if code else None


def _explained_stop_warning(warning, explained):
    stop = _stop_reached(warning) if isinstance(warning, str) else None
    reader = _reader_stop(stop) if stop else None
    return bool(stop) and (stop in explained or bool(reader) and reader in explained)


def run_without_knowledge_scope(run):
    options = loads_json((run or {}).get('options_json'), {}) or {}
    snapshot = loads_json((run or {}).get('skill_version_snapshot_json'), {}) or {}
    scope = options.get('kb_scope') if isinstance(options, dict) else None
    return (isinstance(scope, dict) and scope.get('doc_ids') == [] and scope.get('collection_ids') == []
        and isinstance(snapshot, dict) and '_unavailable_references' in snapshot and not snapshot['_unavailable_references'])


def _writing_without_knowledge(view, empty_knowledge_scope):
    """A writing skill with no reference scope; None when not writing or scope is bound."""
    if view.get('writing_metrics') is None or not empty_knowledge_scope:
        return None
    return any(not part.get('source_ids') and part.get('reason')
               for section in view.get('sections') or [] for part in section.get('reader_parts') or [])


def with_run_warnings(view, warnings, *, admin=False, uses_files=None, empty_knowledge_scope=False, reader=True):
    warnings = list(dict.fromkeys(str(w) for w in warnings or [] if w))
    existing = attention_messages(view, reader=reader)
    explained = any({'pending', 'notes', 'coverage_gap'} & set(m['sources']) for m in existing)
    said = ' '.join(m['text'] for m in existing)
    unsourced_writing = _writing_without_knowledge(view, empty_knowledge_scope)
    shown = [w for w in warnings if not silent_warning(w, warnings)
             and not (w in REPORT_LEVEL_WORDS and explained) and not (w == FILE_NOTICE and uses_files is False)
             and not (w == NO_KNOWLEDGE_DOCS and unsourced_writing is False)
             and not _explained_stop_warning(w, said)]
    translated = [WRITING_NO_KNOWLEDGE if w == NO_KNOWLEDGE_DOCS and unsourced_writing
                  else (reader and _reader_run_warning(w)) or REPORT_LEVEL_WORDS.get(w)
                  or (f'停止原因：{label}' if (label := _stop_reached(w)) else attention_text(w, reader=reader))
                  for w in shown]
    plain = [w if re.search(r'[\u3400-\u9fff]', w)
             else '本次有一条提醒未能说明具体原因，请联系管理员查看详情；使用结果前请核对原文。' for w in translated]
    value = with_attention({**view, 'warning_messages': plain, 'warning_originals': shown}, reader=reader)
    if admin:
        from app.services.material_blocks.record_writing import SEMANTIC_REVIEW_NOTICE
        writing = (view.get('record_writing') or {}) if view.get('writing_metrics') is not None else {}
        detail = writing.get('reading_detail') or ((view.get('result_completion') or {}).get('record_writing') or {}).get('reading_detail')
        technical = warnings + ([SEMANTIC_REVIEW_NOTICE] if writing.get('semantic_review') is False else []) + (
            [detail] if detail and view.get('writing_metrics') is not None else [])
        return {**value, 'attention_technical': technical}
    value.pop('warning_originals', None)
    for item in value['attention']:
        item.pop('originals', None)
    return value


class ResultViewError(ValueError):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


def _source_closure(refs, roots):
    pending, seen = list(roots), set()
    while pending:
        key = pending.pop()
        if key in refs and key not in seen:
            seen.add(key)
            pending.extend(refs[key].get('refs') or [])
    return seen


def _clip_identity_sources(refs, blocks, supplementary):
    from app.services.author_result_service import prose_source_ids
    from app.services.patient_record_report_presentation import identity_only

    identity = {key for key, source in refs.items() if source.get('source_kind') in ('record_fact', 'record')
                and identity_only({'assertion': source.get('quote')})}
    if not identity:
        return refs
    candidates = _source_closure(refs, identity)
    literals = {refs[key]['quote'].strip() for key in identity}
    # A non-identity fact still owns its evidence, including when its original
    # excerpt is also an exact match for an identity field.
    used = {key for key, source in refs.items() if key not in identity and source.get('source_kind') == 'record_fact'}
    for section in supplementary:
        if section.get('text'):
            used.update(section.get('sources') or [])
            used.update(prose_source_ids(section['text'], refs))
    for block, content_key in blocks:
        value = block[content_key]
        linked = candidates.intersection(block['sources'])
        label = block.get('label') or block.get('title')

        def hidden(text):
            return isinstance(text, str) and (text.strip() in literals or identity_only({'assertion': text})
                or bool(linked and identity_only({'assertion': f'{label}：{text}'})))

        if isinstance(value, list):
            block[content_key] = [part for part in value if not hidden(part)]
        elif hidden(value):
            block[content_key] = ''
            block.pop('reader_parts', None)
        if isinstance(block['edit'], dict) and hidden(block['edit'].get('original')):
            block['edit'] = {**block['edit'], 'original': ''}
        visible = block[content_key]
        if visible:
            used.update(block['sources'])
            for part in visible if isinstance(visible, list) else [visible]:
                used.update(prose_source_ids(part, refs))
        elif visible != value:
            block['sources'] = [key for key in block['sources'] if key not in candidates]
    removed = candidates - _source_closure(refs, used)
    for block, _ in blocks:
        block['sources'] = [key for key in block['sources'] if key not in removed]
    return {key: ({**source, 'refs': [alias for alias in source.get('refs') or [] if alias not in removed]}
                  if 'refs' in source else source)
            for key, source in refs.items() if key not in removed}


def author_view(author_result, edits=(), *, editable=False, run_id=None, version_id=None, read_writing_excerpt=None) -> dict:
    """The author-shaped result exactly as people see and export it."""
    view = effective(author_result, list(edits))
    from app.services.author_result_service import saved_record_writing_presentation
    view = saved_record_writing_presentation(view, run_id=run_id, version_id=version_id,
        read_writing_excerpt=read_writing_excerpt)
    shape = AuthorShape.model_validate(view['shape'])
    state = view.get('state') or 'manual_required'
    conclusion = None
    if shape.conclusion:
        value = view.get('conclusion')
        if not value and state == 'manual_required':
            # Historical safe downgrades stored null; project an explicit
            # undecided state without changing their saved result or evidence.
            value = PENDING
        # A platform state other than done always wins the display, counts and export; the arranged
        # conclusion stays visible beside it for the reviewer.
        display = value if state == 'done' and value else (STATE_LABEL.get(state) or PENDING)
        conclusion = dict(label=shape.conclusion.label, options=list(shape.conclusion.options), value=value,
                          display=display, edit=view['edits'].get('conclusion'))
    fields = [dict(key=f.key, label=f.label, type=f.type, options=list(f.options), multi=f.multi,
                   value=(view.get('values') or {}).get(f.key, [] if f.multi else ''),
                   sources=(view.get('sources') or {}).get(f.key, []), unverified=f.key in (view.get('unverified') or []),
                   edit=view['edits'].get('values.' + f.key)) for f in shape.fields]
    sections = [dict(key=s.key, title=s.title, cited=s.cited, text=(view.get('sections') or {}).get(s.key, ''),
                     sources=(view.get('sources') or {}).get(s.key, []), unverified=s.key in (view.get('unverified') or []),
                     edit=view['edits'].get('sections.' + s.key),
                     **({'reader_parts': view['reader_parts'][s.key]} if s.key in view.get('reader_parts', {}) else {}))
                for s in shape.sections]
    supplementary = [dict(s, text=(view.get('sections') or {}).get(s['key'], s['text']),
                          edit=view['edits'].get('sections.' + s['key'])) for s in view.get('supplementary_sections') or []]
    blocks = [(field, 'value') for field in fields] + [(section, 'text') for section in sections]
    refs = _clip_identity_sources(view.get('refs') or {}, blocks, supplementary)
    writing = isinstance(view.get('record_writing'), dict)
    completion_label = (view.get('result_completion') or {}).get('label')
    return with_attention(dict(schema=VIEW_SCHEMA, source='author', kind=shape.kind, show=shape.show, state=state,
                state_label=((completion_label or '未完成') if writing and state == 'not_checked' else STATE_LABEL.get(state, '')),
                **({k: view[k] for k in ('record_writing', 'result_completion', 'writing_metrics', 'name_list_coverage') if k in view} if writing else {}),
                reasons=list(view.get('reasons') or []),
                **({'supplementary_notes': list(view['supplementary_notes'])} if view.get('supplementary_notes') else {}),
                notes=list(view.get('notes') or []), conclusion=conclusion, supplementary_sections=supplementary,
                fields=fields, sections=sections, refs=refs, revision=view['revision'],
                **({'table_rows': view['table_rows']} if view.get('table_rows') is not None else {}),
                stale_edits=view['stale_edits'], editable=editable, organized=view.get('organized') is not False))


def result_view_source(run, author_result=None, conn=None):
    """Persisted result identity, shared by detail and result-view reads; absence is not legacy.

    An unshaped result is history only once its skill has a published shaped version: a skill still
    published without a shape keeps showing its own results until it is migrated."""
    author = author_result if author_result is not None else loads_json(run.get('author_result_json'), {})
    if isinstance(author, dict) and author.get('shape'):
        return 'author'
    if run.get('status') != 'success':
        return None
    inputs = run.get('inputs') or loads_json(run.get('inputs_json'), {}) or {}
    if '_batch_check' in inputs or '_table_review' in inputs:
        return None
    report = run.get('output_object') or loads_json(run.get('output_object_json'), {}) or {}
    if isinstance(report, dict) and isinstance(report.get('decision'), dict):
        return None
    snapshot = run.get('skill_version_snapshot') or loads_json(run.get('skill_version_snapshot_json'), {}) or {}
    # A declared rule package is still a rule result when its calculation failed to produce a decision.
    for key in ('output_schema', 'skill_config'):
        value = loads_json(snapshot.get(key) or snapshot.get(key + '_json'), {}) or {}
        if value.get('decision_rules') is not None:
            return None
    # A workflow's own result is its steps and output, never an author shape.
    if snapshot.get('workflow_definition') or snapshot.get('workflow_cards_display_snapshot') or run.get('workflow_trace_json') or run.get('workflow_trace'):
        return None
    if conn is None or not run.get('skill_id'):
        return None
    migrated = fetch_one(conn, '''SELECT 1 FROM skill_versions WHERE skill_id=%s AND is_published=1
        AND output_schema_json::jsonb ? 'author_shape' LIMIT 1''', (run['skill_id'],))
    return 'legacy' if migrated else None


_DIAGNOSTIC_FIELDS = {
    'trace', 'trace_version', 'agent_trace', 'attention_technical', 'warning_originals',
    'tool_calls', 'deliveries', 'runtime_limits_error', 'raw_codes', 'frozen_ref',
    'consistency_review', 'process_retention', 'raw', 'originals', 'child_run',
    'delivered_record_quote', 'quote_delivery', 'object_delivery',
    'runtime_config', 'api_base_fingerprint',
}


def _audience_result_view(value, *, technical, reader):
    """Project public prose after the saved result and evidence have been verified."""
    if isinstance(value, list):
        return [_audience_result_view(item, technical=technical, reader=reader) for item in value]
    if not isinstance(value, dict):
        return value
    if reader and value.get('object_id') and value.get('check_id') and value.get('adoption_status'):
        from app.services.reference_lookup import reader_item

        value = reader_item(value)
        value = {key: item for key, item in value.items() if key != 'prior_answers'}
        if value['adoption_status'] == 'rejected' and value.get('rejected_citations'):
            # The draft can repeat a hard-blocked claim outside the citation object.
            # Retain adopted evidence and the code, but omit the failed prose channels.
            value = {key: item for key, item in value.items() if key not in ('raw_answer', 'unverified_mentions')}
            value.update(reason='本项引用未通过核对，原回答未采用。', recommendation='',
                         rejected_citations=[{'code': rejection['code']} for rejection in value['rejected_citations']],
                         evidence_warnings=[{k: warning[k] for k in ('code', 'ref') if k in warning}
                                            for warning in value.get('evidence_warnings') or []])
    cleaned = {k: _audience_result_view(v, technical=technical, reader=reader) for k, v in value.items()
               if (technical or k not in _DIAGNOSTIC_FIELDS) and (not reader or k != 'reference_lookups')}
    if reader and isinstance(value.get('reference_lookups'), list):
        from app.services.reference_lookup import public_coverage
        cleaned['reference_lookups'] = public_coverage(value['reference_lookups'])
    if technical:
        return cleaned
    saved_coverage = value.get('coverage_snapshot')
    if isinstance(saved_coverage, dict) and saved_coverage.get('fixed_calculation'):
        coverage = cleaned['coverage_snapshot']
        cleaned['coverage_snapshot'] = {key: coverage[key] for key in ('object_ids', 'check_ids', 'checks') if key in coverage}
        cleaned['coverage_snapshot']['objects'] = [
            {key: obj[key] for key in ('object_id', 'name') if key in obj} for obj in coverage.get('objects', [])]
        packet = coverage.get('packet_v2') or {}
        cleaned['coverage_snapshot']['packet_v2'] = {key: packet[key] for key in ('answer_contract',) if key in packet}
        preparation = value.get('preparation_coverage') or {}
        pending = (preparation.get('fixed_calculation') or {}).get('gaps', [])
        cleaned['preparation_coverage'] = dict(fixed_calculation=dict(
            pending_objects=len({gap['object_id'] for gap in pending}), pending_pairs=len(pending)))
        cleaned.pop('blocked_pairs', None)
    if isinstance(value.get('raw_answer'), dict):
        cleaned['raw_answer'] = {key: value['raw_answer'][key] for key in
                                 ('label', 'reason', 'recommendation') if key in value['raw_answer']}
    if isinstance(value.get('runtime_limits'), dict):
        limits = value['runtime_limits']
        cleaned['runtime_limits'] = {k: limits[k] for k in
            ('visibility_version', 'message', 'info_messages', 'organization_completion') if k in limits}
    for key in ('warnings', 'reader_warnings'):
        if isinstance(value.get(key), list):
            cleaned[key] = with_run_warnings({}, value[key])['warning_messages']
    return cleaned


def result_reader_view(value, *, role, reader=True):
    from app.services.workspace_material_binding import public_payload

    value = public_payload(value)
    if reader:
        value = reader_explanations(value)
    technical = role == 'admin'
    return value if technical and not reader else _audience_result_view(value, technical=technical, reader=reader)


def member_result_view(value):
    return _audience_result_view(value, technical=False, reader=True)


def packet_presentation(report):
    """Build display values beside an authorized result, in the report's item order."""
    if (not isinstance(report, dict) or report.get('schema_version') != 'check_items/v1'
            or not isinstance(report.get('items'), list)):
        return {}
    from app.services.report_blueprint_service import coverage_objects, material_name, recommendation_text

    labels = report_status_labels(report)
    objects = coverage_objects(report)
    names, recommendations = {}, []
    for item in report['items']:
        if not isinstance(item, dict):
            recommendations.append('')
            continue
        object_id = item.get('object_id')
        if object_id and object_id not in names:
            name = material_name(item, objects.get(object_id), fallback=None)
            if name:
                names[object_id] = name
        recommendations.append('' if item.get('adoption_status') in ('rejected', 'not_adopted')
                               else recommendation_text(item, labels))
    return {'packet_presentation': dict(labels=labels, object_names=names, recommendations=recommendations)}


def general_task_reader_view(conn, task, *, user_id, role, technical_access=False):
    from app.services.patient_record_report_presentation import report_view
    from app.services.reference_lookup import reader_item, reference_viewer
    from app.services.run_answer_projection import project_run_answer

    result = dict(task)
    with reference_viewer(conn, user_id=user_id, is_admin=role == 'admin'):
        if not technical_access:
            for field in ('inputs', 'events', 'skill_version_snapshot'):
                result.pop(field, None)
            output_file = result.get('output_file')
            if isinstance(output_file, dict):
                result['output_file'] = {key: value for key, value in output_file.items()
                                         if key not in ('storage_key', 'storage_backend')}
            report = result.get('output_object')
            if isinstance(report, dict):
                if report.get('encounter_ref'):
                    result['output_object'] = report_view(report)
                    result['output'] = None
                elif report.get('schema_version') == 'check_items/v1' and any(
                        isinstance(item, dict) and reader_item(item) is not item for item in report.get('items') or []):
                    # The saved text is another copy of the unprojected items.
                    result['output'] = None
        project_run_answer(result, result, trace=result.get('trace'), technical_access=technical_access)
        return result_reader_view(result, role=role if technical_access else 'member')


def workspace_packet_view(preview):
    """Authorized preview with just the fields used by the reader and its sources."""
    report = preview.get('output_object')
    if not isinstance(report, dict) or report.get('schema_version') != 'check_items/v1':
        return None
    view = member_result_view(report)
    public = {k: view[k] for k in ('schema_version', 'encounter_ref', 'evidence_policy', 'display',
        'overall_verdict', 'table_review_contract', 'table_ref', 'clinical_review_status',
        'calculation_segments') if k in view}
    completion = view.get('completion') or {}
    public['completion'] = {k: completion[k] for k in ('status', 'expected_pairs', 'addressed_pairs',
        'resolved_pairs', 'uncompleted_pairs', 'model_pairs', 'host_pairs', 'model_submitted_pairs',
        'host_missing_pairs', 'assessed_pairs', 'scope_checked_pairs', 'stop_reason', 'counts') if k in completion}
    items = ('object_id', 'object_name', 'check_id', 'check_label', 'conclusion', 'conclusion_code',
        'verdict', 'completion_state', 'adoption_status', 'origin', 'reason', 'recommendation', 'basis',
        'hard_failures', 'evidence_warnings', 'rejected_citations', 'review_reasons',
        'basis_status', 'clinical_review_status', 'execution_status', 'gap_reasons', 'evidence_floor_verdict',
        'normalized_label', 'basis_mode', 'policy_applied', 'policy_notice')
    public['items'] = [{**{k: item[k] for k in items if k in item}, 'basis': item.get('basis') or []}
        for item in view.get('items', [])]
    for item, projected in zip(view.get('items', []), public['items']):
        if item.get('preparation_warnings'):
            projected['preparation_warnings'] = [
                {**{k: warning[k] for k in ('code', 'notice', 'discarded_count') if k in warning},
                 **({'discarded': [{k: detail[k] for k in ('segment_id', 'proposal_index') if k in detail}
                                  for detail in warning['discarded']]} if warning.get('discarded') else {})}
                for warning in item['preparation_warnings']]
    coverage = view.get('coverage_snapshot') or {}
    public['coverage_snapshot'] = {k: coverage[k] for k in ('object_ids', 'check_ids', 'checks') if k in coverage}
    if packet := coverage.get('packet_v2'):
        public['coverage_snapshot']['packet_v2'] = {k: packet[k] for k in ('answer_contract',) if k in packet}
    preparation = view.get('preparation_coverage') or {}
    visible_preparation = {}
    if preparation.get('reference_lookups'):
        visible_preparation['reference_lookups'] = preparation['reference_lookups']
    if fixed := preparation.get('fixed_calculation'):
        visible_preparation['fixed_calculation'] = fixed
    if (preparation.get('narrative') or {}).get('counts', {}).get('rejected') is not None:
        visible_preparation['narrative'] = {'counts': {'rejected': preparation['narrative']['counts']['rejected']}}
    if (background := preparation.get('background_delivery')) is not None:
        visible_preparation['background_delivery'] = {
            **{k: background[k] for k in ('referenced_count', 'unread_count', 'not_used_count',
                                         'all_retained_fallback') if k in background},
            'candidates': [{k: row[k] for k in ('row_id', 'referenced', 'name', 'source', 'time', 'reason') if k in row}
                           for row in background.get('candidates', [])],
        }
    selection = preparation.get('target_selection') or {}
    from app.services.packet_target_selection import LEGACY_SCHEMA, SCHEMA
    unconfirmed = set()
    if selection.get('schema_version') in (LEGACY_SCHEMA, SCHEMA):
        decisions = [{k: item[k] for k in ('object_id', 'state', 'reason')} for item in selection['decisions']]
        visible_preparation['target_selection'] = {**{k: selection[k] for k in ('schema_version', 'counts')},
                                                  'decisions': decisions}
        if selection['schema_version'] == SCHEMA:
            unconfirmed = {item['object_id'] for item in decisions if item['state'] == 'unknown'}
    if visible_preparation:
        public['preparation_coverage'] = visible_preparation
    public['coverage_snapshot']['objects'] = [
        {**{k: item[k] for k in ('object_id', 'name') if k in item},
         **({'members': [{k: row[k] for k in ('row_id', 'raw_fields', 'sources') if k in row}
             for row in item.get('members', [])]} if item['object_id'] in unconfirmed else {})}
        for item in coverage.get('objects', []) if isinstance(item, dict)
    ]
    return public


def without_rejected_packet_answers(value):
    """Apply the hard-citation prose gate without changing the export's columns or permissions."""
    return _audience_result_view(value, technical=True, reader=True)


def with_record_source_labels(conn, view, *, user_id, role):
    """Name frozen HIS excerpts using the same authorization as the original reader."""
    candidates = {}
    for ref, source in view.get('refs', {}).items():
        loc = source.get('locator') or {}
        if not isinstance(loc, dict) or loc.get('kind') != 'snapshot_detail' or source.get('document_name'):
            continue
        version, parse, detail, document = (loc.get(k) for k in
            ('version_id', 'parse_run_id', 'detail_id', 'record_document_id'))
        if not all(isinstance(key, str) and key for key in (version, parse, detail, document)):
            continue
        if source.get('version_id', version) != version or source.get('parse_run_id', parse) != parse:
            continue
        candidates[ref] = (version, parse, detail, document)
    if not candidates:
        return view
    from fastapi import HTTPException
    from app.services.patient_record_access import parse_binding
    from app.services.patient_record_run_context import load_user
    from app.services.patient_record_snapshots import snapshot_directory
    try:
        user = load_user(conn, user_id)
    except HTTPException:
        return view
    from dataclasses import replace
    # Use the request's role, bounded by the user's current patient-record role.
    roles = {'viewer': 0, 'member': 1, 'admin': 2}
    if role not in roles or user.role not in roles or roles[role] > roles[user.role]:
        return view
    user = replace(user, role=role)
    refs = dict(view['refs'])
    directories = {}
    for ref, (version, parse, detail, document) in candidates.items():
        binding = (version, parse)
        if binding not in directories:
            directories[binding] = {}
            try:
                selected, _ = parse_binding(conn, version, user, parse)
                if selected.get('source_kind') == 'mda_medcase':
                    directory = snapshot_directory(conn, selected, include_display=True)
                    directories[binding] = {doc['document_id']: doc for doc in directory['items']}
            except (HTTPException, OSError, KeyError, ValueError, TypeError):
                pass
        doc = directories[binding].get(document)
        if not doc or detail not in doc.get('detail_ids', []):
            continue
        day = (doc.get('detail_labels') or {}).get(detail, {}).get('date') or doc.get('date_raw')
        if doc.get('document_type'):
            refs[ref] = {**refs[ref], 'document_name': doc['document_type'],
                         **({'source_date': day} if isinstance(day, str) else {})}
    return {**view, 'refs': refs}


def writing_source_labels(refs):
    """Display names and dates independently of the saved evidence receipts."""
    locations = {ref: {**(source['location'] if isinstance(source.get('location'), dict) else {}),
                       **(source['locator'] if isinstance(source.get('locator'), dict) else {})}
                 for ref, source in refs.items()}
    dates = {}
    for ref, source in refs.items():
        loc = locations[ref]
        if date := re.match(r'^\d{4}-\d{2}-\d{2}(?=$|[T\s])', str(source.get('source_date') or loc.get('source_date') or '')):
            dates[ref] = date[0]
    cross_year = len({date[:4] for date in dates.values()}) > 1
    labels = {}
    positions = {}
    for ref, source in refs.items():
        kind = source.get('source_kind')
        if kind not in ('record', 'mda_medcase'):
            continue
        positions[kind] = positions.get(kind, 0) + 1
        if name := source.get('document_name'):
            name = re.sub(r'^(?:#{1,6}|[-*+])[ \t]+', '', name.strip())
        else:
            name = '病历原文'
            if locations[ref].get('kind') == 'snapshot_detail':
                name += f' {positions[kind]}'
        date = dates.get(ref, '')
        labels[ref] = ' · '.join(filter(None, (name, date if cross_year else date[5:])))
    return labels


def run_view(conn, run_id, *, user_id, role) -> dict:
    """Read access is the run's own; edit rights are the runner's or an admin's."""
    from fastapi import HTTPException
    from app.services.object_access_policy import check_object_read_access
    from app.services.skill_run_router_service import is_workspace_trial, studio_run_read_error
    run = fetch_one(conn, '''SELECT run_id, skill_id, skill_version_id, user_id, status, created_at, ended_at,
        author_result_json,output,output_object_json,inputs_json,trace_json,agent_trace_json,options_json,skill_version_snapshot_json,warnings_json,
        input_files_json,output_artifacts_json,output_file_id,cancel_requested_at,run_purpose FROM general_runs WHERE run_id=%s''', (run_id,))
    if not run:
        raise ResultViewError('result_not_found', 404)
    if is_workspace_trial(run):
        error = studio_run_read_error(conn, run, user_id=user_id, role=role)
    else:
        error = check_object_read_access(conn, table_name='general_runs', id_column='run_id', id_value=run_id,
                                         user_id=user_id, role=role, owner_column='user_id')
    if error == 'not_found':
        raise ResultViewError('result_not_found', 404)
    if error:
        raise ResultViewError('access_denied', 403)
    header = dict(run_id=run['run_id'], skill_id=run['skill_id'], skill_version_id=run['skill_version_id'],
                  user_id=run['user_id'], status=run['status'], created_at=run['created_at'], ended_at=run['ended_at'])
    author_result = loads_json(run.get('author_result_json'), None)
    from app.services.workspace_material_binding import result_readback

    try:
        readback = result_readback(conn, run, user_id=user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError) as exc:
        raise ResultViewError('access_denied', 403) from exc
    if readback is not None:
        public_result, author_result = readback
        run['output_object'] = public_result['output_object']
    if isinstance(author_result, dict) and author_result.get('shape'):
        from app.services.patient_record_access import saved_writing_excerpt_reader
        report = run.get('output_object') if readback is not None else loads_json(run.get('output_object_json'), {})
        read_excerpt = saved_writing_excerpt_reader(conn, user_id, report)
        editable = author_result_editable(run, user_id=user_id, role=role, managed=readback is not None)
        edits = run_edits(conn, run_id) if readback is None else ()
        view = completion_view(author_view(author_result, edits, editable=editable,
            run_id=run_id, version_id=run['skill_version_id'], read_writing_excerpt=read_excerpt),
            report, completion=for_saved_run(run, read_writing_excerpt=read_excerpt))
        view = with_record_source_labels(conn, view, user_id=user_id, role=role)
        from app.services.decision_result_presentation import review_fingerprint
        from app.services.result_item_review_service import review_report_hash
        item_report_hash = None if view.get('decision') or view.get('writing_metrics') else review_report_hash(report)
        payload = dict(with_run_warnings(view, loads_json(run.get('warnings_json'), []), admin=role == 'admin',
            uses_files=run_uses_files(run), empty_knowledge_scope=run_without_knowledge_scope(run)), header=header,
            item_review_report_hash=item_report_hash,
            **({'review_hash': review_fingerprint(run, view['revision'])} if view.get('decision') else {}))
        payload = result_reader_view(payload, role=role)
        if payload.get('writing_metrics') is not None:
            if names := writing_source_labels(payload.get('refs') or {}):
                payload['reader_source_labels'] = names
        return payload
    output_object = loads_json(run.get('output_object_json'), {})
    decision = output_object.get('decision') if isinstance(output_object, dict) else None
    from app.services.decision_result_presentation import review_fingerprint
    revision = max((int(e['revision']) for e in run_edits(conn, run_id)), default=0) if decision else 0
    return result_reader_view(dict(schema=VIEW_SCHEMA, source=result_view_source(run, conn=conn),
        header=header, state=None, editable=False,
        **({'decision': decision, 'review_hash': review_fingerprint(run, revision)} if decision else {})), role=role)


BATCH_PROFILES = ('user_table_review/v1', 'encounter_batch_v1')
RUNNING = ('pending', 'queued', 'running', 'retrying', 'cancelling', 'cancel_requested', 'enqueueing')
TERMINAL = ('success', 'failed', 'error', 'cancelled', 'stopped', 'blocked', 'partial_failed')


def _object_label(item) -> str:
    from app.services.report_blueprint_service import batch_material_name, material_name

    frozen = loads_json(item.get('frozen_input_json'), {}) or {}
    obj = frozen.get('object') if isinstance(frozen.get('object'), dict) else frozen
    fallback = material_name(dict(object_name=item.get('item_key')), fallback=f"第 {int(item['item_index']) + 1} 份")
    return batch_material_name(obj, fallback)


LEGACY_DISPLAY = {'合理': '合理', '不合理': '不合理', '需人工': PENDING}


def _legacy_summary(item, child) -> tuple[str | None, str]:
    """Verdict and a one-line problem summary of an old-format object; the full report stays as it was."""
    if item['profile'] == 'user_table_review/v1':
        verdict = item.get('legacy_verdict')
        problems = loads_json(item.get('legacy_problems'), None) or []
        text = '；'.join(f"{p.get('l') or '检查项'}：{p.get('r') or ''}".strip('：') for p in problems)
        return LEGACY_DISPLAY.get(verdict, verdict), text
    issues = loads_json((child or {}).get('legacy_issues'), None) or []
    if (child or {}).get('status') != 'success':
        return None, ''
    # Fact/basis markers are citation handles for the full report, not reader text.
    text = '；'.join(re.sub(r'[（(]?\{(?:fact|basis):[^}]*\}[）)]?', '', str(i)).strip() for i in issues if i)
    if issues or (child or {}).get('legacy_issue_items'):
        return '发现问题', text
    # Nothing found only counts when the record was checked through; otherwise say so.
    if (child or {}).get('legacy_complete') is not True:
        return NOT_CHECKED, '这份病历没有全部查完'
    return '未见问题', text


def _row(item, child, edits, *, label, readable=True, parent_status=None, technical=False, reader=True) -> dict:
    known_stop_reason = None
    if readable and item.get('profile') == 'encounter_batch_v1':
        from app.services.batch_check_service import timeout_child_state, child_stop_reason, batch_child_trace
        item = {**item, **timeout_child_state(item, child)}
        if ((child or {}).get('cancel_requested_at')
                and batch_child_trace(item, child).get('_cancel_source') in ('user', 'time_budget')):
            known_stop_reason = child_stop_reason(item, child)
            item['safe_reason'] = known_stop_reason
    # A closed batch cannot continue its queued objects. Interpret stale active
    # receipts as unfinished in this read-only projection; keep saved state intact.
    execution_status = (child or {}).get('status') or item.get('status')
    closed_active = parent_status in TERMINAL and execution_status in RUNNING
    if closed_active:
        item = {**item, 'status': 'stopped', 'safe_reason': known_stop_reason or '本批次已结束，这一份尚未完成'}
        child = {**child, 'status': 'stopped'} if child else None
    row = _row_without_limits(item, child, edits, label=label, readable=readable, parent_status=parent_status,
                              technical=technical, reader=reader)
    if readable and child:
        from app.services.runtime_limit_visibility import safe_build_visibility as build_visibility
        version = loads_json(child.get('skill_version_snapshot_json'), {}) or {}
        visibility = build_visibility(report=lambda: loads_json(child.get('output_object_json'), {}),
            status=child.get('status'), trace=lambda: completion_trace(child), frozen=lambda: version.get('_runtime_limits'),
            error_target=row,
            completion=row.get('result_completion'), run_id=child.get('run_id'),
            version=version if reader else None, author=loads_json(child.get('author_result_json'), {}))
        if visibility.get('hits'):
            row['result_completion'] = {**visibility['result_completion'], 'runtime_limits': visibility}
            if row.get('view'):
                row['view'] = {**row['view'], 'result_completion': row['result_completion']}
            if row['result_completion']['state'] == 'incomplete':
                row['display'] = '未完成'
        elif reader and (row.get('result_completion') or {}).get('scope_note') and visibility.get('message'):
            row['_reader_runtime_limits'] = visibility
    if closed_active:
        row['execution_status'] = execution_status
    elif readable and execution_status in RUNNING:
        row.update(state='running', display='运行中')
    return row


def _row_without_limits(item, child, edits, *, label, readable=True, parent_status=None, technical=False, reader=True) -> dict:
    from app.services.runtime_limit_visibility import safe_projection
    row = _raw_row(item, child, edits, label=label, readable=readable, technical=technical)
    report = loads_json((child or {}).get('output_object_json'), {}) if readable else {}
    if readable and isinstance(report, dict) and isinstance(report.get('decision'), dict):
        from app.services.common_result_exit_service import verify_submission
        from app.services.decision_result_presentation import effective_conclusion, review_state, review_fingerprint
        valid = (item.get('status') == 'success' and (child or {}).get('status') == 'success'
            and report.get('encounter_ref') == {k: item.get(k) for k in ('encounter_id', 'version_id')} and verify_submission(
            dict(output=child.get('output'), output_object=report, trace=loads_json(child.get('trace_json'), {})),
            run_id=child['run_id'], version_id=child.get('skill_version_id')))
        if valid and report['decision'].get('completed'):
            d = report['decision']
            c = effective_conclusion(d, row.get('view'))
            row.update(decision=d, effective_conclusion=c, display=c['label'], execution_status='success',
                state='manual_required' if c['id'] == 'manual' else 'done', reasons=c.get('reasons') or [])
            if row.get('view'):
                row['view']['decision'] = d
            revision = max((int(e['revision']) for e in edits), default=0)
            row.update(review_state(child, revision), review_hash=review_fingerprint(child, revision))
            return row
        row.update(state='not_checked', display='未完成', view=None, reasons=['没有有效的已完成计算结果'])
        return row
    # The decision seal/access gates above retain their original authority.
    return safe_projection(_decorate_row_completion, dict(row), item, child, report,
        readable=readable, parent_status=parent_status, reader=reader, fallback=row, error_code='completion_projection_failed')


def _decorate_row_completion(row, item, child, report, *, readable=True, parent_status=None, reader=True):
    from app.services.check_result_completion import is_check_result, question_report
    from app.services.runtime_limit_visibility import safe_derive as derive
    # Old table batches store their check contract on the iteration item.
    saved = loads_json(item.get('result_json'), {}) or {}
    nested = saved.get('result') or {}
    if readable:
        report = nested.get('check_items_report') or nested.get('check_runner_report') or report or {}
    if is_check_result(report) or item['profile'] in BATCH_PROFILES:
        version = loads_json((child or {}).get('skill_version_snapshot_json'), {})
        trace = completion_trace(child or {})
        if item['profile'] == 'encounter_batch_v1':
            from app.services.batch_check_service import batch_child_trace
            trace = batch_child_trace(item, child)
        c = derive(report, status=(child or {}).get('status') or item.get('status'), version=version, error_target=row,
            trace=trace, run_id=(child or {}).get('run_id'), version_id=(child or {}).get('skill_version_id'),
            reason='病历不可查看' if not readable else None if report else attention_text(item.get('safe_reason'), reader=False))
        if readable and item['profile'] == 'user_table_review/v1':
            from app.services.runtime_limit_visibility import safe_table_item_completion as table_item_completion
            frozen = loads_json(item.get('frozen_input_json'), {}) or {}
            c = table_item_completion(dict(item, execution_status=row['execution_status'], result=nested, gaps=frozen.get('gaps') or []), error_target=row,
                parent_status=parent_status, fallback_report=report, trace=completion_trace(child or {}))
        if c is None:
            return row
        row['result_completion'] = c
        # Author-shaped and legacy table conclusions retain their own vocabulary.
        row['is_check_result'] = is_check_result(report) and not question_report(report, version) and not row.get('view')
        if c['state'] == 'incomplete':
            row['display'] = c['label']
            if not row.get('view'):
                # Say why it is unfinished; findings already saved stay after the reason.
                why = '；'.join(c['stop_reasons'] or [p['reason'] for p in c['pending']][:1]) or '运行未完成'
                found = row.get('summary') if row.get('summary') not in (None, '', '这份病历没有全部查完') else ''
                row['summary'] = f'没查完（{why}）' + (f'；已发现：{found}' if found else '')
        elif not row.get('view') and c['state'] == 'complete':
            from app.services.check_result_completion import question_report
            if question_report(report, version):
                row['display'] = '已完成'
        if row.get('view'):
            row['view'] = completion_view(row['view'], report, completion=c, reader=reader)
    return row


def _raw_row(item, child, edits, *, label, readable=True, technical=False) -> dict:
    row = dict(item_index=item['item_index'], label=label, child_run_id=item.get('child_id'),
               execution_status=(child or {}).get('status') or item.get('status'))
    row.update({key: (child or {}).get(key) if readable else None for key in ('started_at', 'ended_at', 'duration_ms')})
    author_result = loads_json((child or {}).get('author_result_json'), None) if readable else None
    if isinstance(author_result, dict) and author_result.get('shape'):
        view = with_run_warnings(author_view(author_result, edits, run_id=child.get('run_id') or item.get('child_id'),
            version_id=child.get('skill_version_id')), loads_json(child.get('warnings_json'), []), admin=technical,
                                 uses_files=run_uses_files(child), empty_knowledge_scope=run_without_knowledge_scope(child),
                                 reader=False)
        conclusion = view['conclusion']['display'] if view['conclusion'] else (view['state_label'] or '完成')
        if view['state'] != 'done':
            conclusion = view['state_label'] or PENDING
        return dict(row, state=view['state'], display=conclusion, view=view)
    if not readable:
        return dict(row, state='not_checked', display=NOT_CHECKED, reasons=['病历不可查看'], view=None)
    status = (child or {}).get('status') or item.get('status')
    if status in RUNNING:
        return dict(row, state='running', display='运行中', view=None)
    if status == 'success':
        display, summary = _legacy_summary(item, child)
        return dict(row, state='legacy', display=display or '完成', summary=summary, view=None)
    reason = item.get('safe_reason') or (child or {}).get('error_text') or '这一份没有完成'
    return dict(row, state='not_checked', display=NOT_CHECKED, reasons=[attention_text(reason, reader=False)], view=None)


# Where a batch wrapper freezes the one skill version its objects run on.
FROZEN_CHILD = {'user_table_review/v1': 'judge', 'encounter_batch_v1': 'check_record'}


def _frozen_child_versions(conn, parent_run_id) -> dict:
    from app.core.database import fetch_one
    run = fetch_one(conn, 'SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s', (parent_run_id,))
    snapshot = loads_json((run or {}).get('skill_version_snapshot_json'), {}) or {}
    if 'batch_child_versions' in snapshot:
        return {profile: snapshot['batch_child_versions'].get(node) for profile, node in FROZEN_CHILD.items()}
    row = fetch_one(conn, '''SELECT sv.compiled_dsl_json FROM general_runs gr
        JOIN skill_versions sv ON sv.skill_version_id = gr.skill_version_id WHERE gr.run_id=%s''', (parent_run_id,))
    skills = ((loads_json((row or {}).get('compiled_dsl_json'), {}) or {}).get('frozen_dependencies') or {}).get('skills') or {}
    return {profile: (skills.get(node) or {}).get('skill_version_id') for profile, node in FROZEN_CHILD.items()}


def _child_matches(item, child, bound_version, parent_run_id, child_version) -> bool:
    """A row shows a child only when that child ran this batch's frozen skill version on this very object,
    as the host bound it: the record version for records, the object binding for table rows."""
    if child['parent_run_id'] != parent_run_id or not child_version or child.get('skill_version_id') != child_version:
        return False
    if item['profile'] == 'encounter_batch_v1':
        return bound_version == item['version_id']
    return (bool(item.get('item_key')) and child.get('bound_item_key') == item['item_key']
            and child.get('bound_parent_run_id') == parent_run_id)


def batch_rows(conn, parent_run_id, *, user_id, role, reader=True, status_only=False,
               writing_sources=False) -> tuple[list[dict], dict | None]:
    """Every object of a table or record batch, in order, each in its own author shape when it has one."""
    from app.services.object_access_policy import check_object_read_access
    error = check_object_read_access(conn, table_name='general_runs', id_column='run_id', id_value=parent_run_id,
                                     user_id=user_id, role=role, owner_column='user_id')
    if error == 'not_found':
        raise ResultViewError('result_not_found', 404)
    if error:
        raise ResultViewError('access_denied', 403)
    from app.core.database import fetch_all
    from app.services.check_items_batch_report import _child_id
    # The saved contract is also needed for the same coverage projection as the
    # batch page and export. It never travels as a raw report on the row list.
    items = fetch_all(conn, """SELECT item_index, item_key, profile, status, error_code, safe_reason,
        encounter_id, version_id, frozen_input_json, result_json, child_run_id,
        r.doc->'result'->>'verdict' AS legacy_verdict,
        (SELECT json_agg(json_build_object('l', f->>'check_label', 'r', left(f->>'reason', 80)))::text
           FROM json_array_elements(CASE WHEN json_typeof(r.doc->'result'->'findings') = 'array'
                                         THEN r.doc->'result'->'findings' ELSE '[]'::json END) f
          WHERE COALESCE(f->>'verdict', '') <> '合理') AS legacy_problems
        FROM workflow_v2_iteration_items
        LEFT JOIN LATERAL (SELECT CASE WHEN profile = 'user_table_review/v1' THEN result_json::json END AS doc) r ON TRUE
        WHERE parent_run_id=%s AND profile = ANY(%s) ORDER BY item_index""",
        (parent_run_id, list(BATCH_PROFILES)))
    conflicted = set()
    from app.services.batch_check_service import batch_result_binding, record_result_access
    from app.services.patient_record_run_context import load_user
    has_records = any(item['profile'] == 'encounter_batch_v1' for item in items)
    record_binding = batch_result_binding(conn, parent_run_id, user_id) if has_records else None
    actor = load_user(conn, user_id) if has_records else None
    record_readable = {}
    reuse_parents = {}
    for item in items:
        try:
            saved = loads_json(item['result_json'], {})
            item['child_id'] = _child_id(item, saved)
            if item['profile'] == 'encounter_batch_v1':
                index = item['item_index']
                access_item = dict(item, child_run_id=item['child_id']) if record_binding is None else item
                readable, reused = record_result_access(conn, access_item, record_binding, actor, user_id)
                record_readable[index] = readable
                if not readable:
                    item['child_id'] = None
                elif reused:
                    item['child_id'] = reused['run_id']
                    reuse_parents[index] = reused['parent_run_id']
                elif record_binding is not None:
                    item['child_id'] = item['child_run_id']
        except ResultViewError:
            if not reader:
                raise
            conflicted.add(item['item_index'])
            item['child_id'] = None
            if item['profile'] == 'encounter_batch_v1' and record_binding is None:
                record_readable[item['item_index']] = record_result_access(
                    conn, dict(item, child_run_id=None), None, actor, user_id)[0]
    ids = [i['child_id'] for i in items if i['child_id']]
    children = {r['run_id']: r for r in fetch_all(conn, """SELECT run_id, parent_run_id, status,
        skill_version_id, skill_version_snapshot_json, output_object_json, output, trace_json, inputs_json, started_at,
        options_json::json->'_table_object_binding'->>'item_key' AS bound_item_key,
        options_json::json->'_table_object_binding'->>'parent_run_id' AS bound_parent_run_id,
        author_result_json, warnings_json, input_files_json, output_artifacts_json, output_file_id,
        options_json, error_text, ended_at, duration_ms, cancel_requested_at,
        CASE WHEN author_result_json IS NULL AND output_object_json IS NOT NULL THEN
          (SELECT json_agg(left(i->>'problem', 80))::text FROM json_array_elements(
             CASE WHEN json_typeof(output_object_json::json->'issues') = 'array' THEN output_object_json::json->'issues' ELSE '[]'::json END) i)
        END AS legacy_issues,
        CASE WHEN author_result_json IS NULL AND output_object_json IS NOT NULL THEN
          COALESCE(output_object_json::json->>'analysis_completion' = 'completed',
                   output_object_json::json->'completion'->>'status' = 'complete', FALSE)
        END AS legacy_complete,
        CASE WHEN author_result_json IS NULL AND output_object_json IS NOT NULL THEN
          COALESCE((output_object_json::json->'completion'->'counts'->>'issue')::int, 0) > 0
        END AS legacy_issue_items
        FROM general_runs WHERE run_id = ANY(%s)""", (ids,))} if ids else {}
    bound = {r['run_id']: r for r in fetch_all(conn,
        'SELECT run_id, encounter_id, version_id FROM encounter_run_bindings WHERE run_id = ANY(%s)', (ids,))} if ids else {}
    edits = {}
    for edit in (fetch_all(conn, 'SELECT * FROM result_edits WHERE run_id = ANY(%s) ORDER BY revision', (ids,))
                 if ids else []):
        edits.setdefault(edit['run_id'], []).append(edit)
    rows, shape = [], None
    parent_row = fetch_one(conn, 'SELECT status,inputs_json FROM general_runs WHERE run_id=%s', (parent_run_id,)) or {}
    parent_status = parent_row.get('status')
    parent_inputs = loads_json(parent_row.get('inputs_json'), {}) or {}
    decision_batch = bool((parent_inputs.get('_batch_check') or {}).get('decision_rules'))
    # check_object_read_access above dispatches a marked table parent to read_access.
    table_marker = parent_inputs.get('_table_review') or {}
    table_readable = table_marker.get('kind') == 'user_table_review/v1'
    table_inputs = table_marker.get('inputs') if reader and table_readable else None
    table_mapping = loads_json(table_inputs.get('mapping'), {}) if isinstance(table_inputs, dict) else None
    table_tool_inputs = table_mapping.get('tool_inputs') if isinstance(table_mapping, dict) else None
    frozen = _frozen_child_versions(conn, parent_run_id) if children or has_records else {}
    record_version = frozen.get('encounter_batch_v1') if has_records and not decision_batch else None
    from app.services.material_blocks.record_writing import enabled
    version_ids = (sorted({version for version in frozen.values() if version}) if reader
                   else [record_version] if record_version else [])
    versions = {r['skill_version_id']: r for r in fetch_all(conn,
        'SELECT skill_version_id, skill_config_json, output_schema_json FROM skill_versions WHERE skill_version_id = ANY(%s)',
        (version_ids,))} if version_ids else {}
    writing_batch = bool(record_version and enabled(versions.get(record_version) or {}))
    display_reports = {}
    readable_items = set()
    for item in items:
        child = children.get(item['child_id'])
        if child:
            binding = bound.get(child['run_id'], {})
            original_parent = reuse_parents.get(item['item_index'], parent_run_id)
            if (not _child_matches(item, child, binding.get('version_id'), original_parent, frozen.get(item['profile']))
                    or item['profile'] == 'encounter_batch_v1' and binding.get('encounter_id') != item['encounter_id']):
                raise ResultViewError('batch_child_identity_invalid', 409)
        if item['profile'] == 'encounter_batch_v1':
            from app.services.patient_record_report_presentation import record_identity
            readable = record_readable.get(item['item_index'], False)
            identity = record_identity(conn, item['version_id']) if readable and not status_only else {}
            label = identity.get('label', '病历不可查看')
        else:
            readable, label = True, _object_label(item)
        if status_only and readable:
            label = None
        if readable and item['item_index'] in conflicted:
            rows.append(dict(item_index=item['item_index'], label=label, child_run_id=None, view=None,
                execution_status=item['status'], state='not_checked', display=NOT_CHECKED,
                reasons=['这份检查结果未能核对。'], result_unverified=True, decision_batch=decision_batch))
            continue
        row = _row(item, child, edits.get(item['child_id'], []), label=label, readable=readable,
                   parent_status=parent_status, technical=role == 'admin', reader=reader)
        row['object_attributes'] = (
            {label: _cell(identity.get(key)) for key, label in [('record_number', '病案号'), ('admission_date', '入院日期'), ('hospital', '医院')]}
            if item['profile'] == 'encounter_batch_v1' and readable else
            table_object_attributes(loads_json(item.get('frozen_input_json'), {}) or {}) if item['profile'] == 'user_table_review/v1' else {})
        if row['view'] and shape is None:
            shape = loads_json(child['author_result_json'], {})['shape']
        if decision_batch:
            row['decision_batch'] = True
            if not row.get('decision') and row.get('state') != 'running':
                row.update(display='未完成', state='not_checked', reviewed=False)
        if reader and readable and child and (item['profile'] != 'user_table_review/v1' or table_readable):
            display_reports[item['item_index']] = _verified_display_report(
                item, child, versions.get(frozen.get(item['profile'])), table_tool_inputs=table_tool_inputs)
        if table_marker.get('batch_execution_settings') and item['profile'] == 'user_table_review/v1':
            obj = loads_json(item.get('frozen_input_json'), {}) or {}
            coverage = table_material_coverage(obj)
            if notes := material_gap_notes(coverage['gaps'], scope_unknown=coverage['scope_unknown']):
                from app.services.runtime_limit_visibility import safe_table_item_completion
                report = display_reports.get(item['item_index'])
                if coverage['scope_unknown']:
                    display_reports.pop(item['item_index'], None)
                row['result_completion'] = safe_table_item_completion(
                    {**obj, 'execution_status': row['execution_status']}, parent_status=parent_status,
                    fallback_report=report, trace=completion_trace(child or {}), error_target=row)
                row['material_gap_notes'] = notes
                row['group_unknown'] = coverage['scope_unknown']
        if readable:
            readable_items.add(item['item_index'])
        rows.append(row)
    # A readable saved result can identify an older batch whose version was removed.
    writing_batch = writing_batch or (has_records and not decision_batch and any(
        (row.get('view') or {}).get('writing_metrics') is not None for row in rows))
    status_items = []
    for row in rows:
        child = children.get(row.get('child_run_id'))
        report = display_reports.get(row['item_index'])
        if row.get('is_check_result') and report and report.get('schema_version') == 'check_items/v1':
            row['check_labels'] = report_status_labels(report)
        project_batch_row(row, writing_batch=writing_batch, reader=reader, writing_error=(child or {}).get('error_text'))
        if status_only:
            status_items.append(_batch_status_item(row, report, child, parent_status,
                readable=row['item_index'] in readable_items, writing=writing_batch))
            continue
        if reader:
            row['display_bucket'], representative = display_outcome(row, report, child=child)
            if representative:
                row['representative_issue'] = representative
        if reader and row.get('view'):
            row['view'] = with_run_warnings(row['view'], loads_json(child.get('warnings_json'), []), admin=role == 'admin',
                uses_files=run_uses_files(child), empty_knowledge_scope=run_without_knowledge_scope(child))
            if writing_sources and row.get('result_kind') == 'writing':
                row['view'] = with_record_source_labels(conn, row['view'], user_id=user_id, role=role)
    if status_only:
        expected_records = (parent_inputs.get('_batch_check') or {}).get('inputs', {}).get('encounters')
        expected = len(expected_records) if isinstance(expected_records, list) else table_marker.get('item_count')
        if any(item['item_index'] != index for index, item in enumerate(items)) or (
            has_records and isinstance(expected_records, list) and any(
                item[key] != record.get(key) for item, record in zip(items, expected_records)
                for key in ('encounter_id', 'version_id'))):
            expected = None
        return status_items, dict(status=parent_status, kind='other' if writing_batch else 'check', expected_count=expected)
    from app.services.result_item_review_service import batch_counts
    batch_counts(conn, parent_run_id, rows, items, children)
    return result_reader_view(rows, role=role, reader=reader), shape


def _batch_status_item(row, report, child, parent_status, *, readable, writing):
    from app.services.run_result_status_projection import project_run_result_facts
    from app.services.saved_run_status import project_verified_report

    if not readable or row.get('result_unverified'):
        return dict(facts=None, active_child=False)
    status = row.get('execution_status')
    active = bool(child and child.get('started_at') and parent_status in RUNNING and status in RUNNING)
    if status in RUNNING and not active:
        status = 'stopped' if parent_status in TERMINAL else None
    if row.get('material_gap_notes') and not writing:
        state = row.get('result_completion') or {}
        facts = project_run_result_facts(status, 'check', completion=state,
            has_published_issues=bool(state.get('issue_count')))
    elif report and not writing:
        facts = project_verified_report(status, 'check', report, trace=completion_trace(child),
            version=loads_json(child.get('skill_version_snapshot_json'), {}) or {})
    else:
        bucket, summary = display_outcome(row, None, child=child)
        completion = None
        if row.get('decision_batch') or row.get('decision') or writing:
            if bucket in ('not_finished', 'partial', 'failed'):
                completion = {'state': 'incomplete'}
            elif bucket in ('clear', 'manual', 'problem', 'completed'):
                completion = {'state': 'complete', 'can_claim_clear': bucket == 'clear',
                              'manual_count': int(bucket == 'manual' or row.get('state') == 'manual_required')}
        facts = project_run_result_facts(status, 'other' if writing else 'check', completion=completion,
            has_published_issues=bool(row.get('decision') and bucket == 'problem'))
        if summary:
            facts['summary'] = summary
    return dict(facts=facts, active_child=active)


def batch_status(conn, run_id, *, user_id, role):
    from app.services.run_result_status_projection import get_run_result_status_key, project_batch_result_facts
    from app.services.saved_run_status import _unfinished_summary

    rows, batch = batch_rows(conn, run_id, user_id=user_id, role=role, status_only=True)
    if not rows:
        return None
    facts = project_batch_result_facts(batch['status'], batch['kind'], rows,
        expected_count=batch['expected_count'], result_source='formal_detail')
    facts['status_key'] = get_run_result_status_key(batch['status'], facts)
    visible = [row['facts'] for row in rows if row['facts']]
    if labels := next((result.get('labels') for result in visible if result.get('labels')), None):
        facts['labels'] = labels
    if facts['has_issues']:
        summary = next((result.get('summary') for result in visible
                        if result['has_issues'] and result.get('summary')), None)
    elif facts['state'] == 'incomplete':
        summary = next((result['summary'] for result in visible
                        if result['state'] == 'incomplete' and result.get('summary')),
                       _unfinished_summary(batch['status']))
    else:
        summary = next((result['summary'] for result in visible if result.get('summary')), None)
    if summary:
        facts['summary'] = summary
    return facts


def bucket_labels(labels=None):
    words = status_labels(labels)
    return dict(problem=words['issue'], manual=words['manual_required'], running='运行中',
                not_finished=words['not_checked'], clear=words['no_concern'], completed='已完成')


BUCKET_LABELS = {key: value for key, value in bucket_labels().items() if key != 'completed'}
WRITING_BUCKET_LABELS = dict(clear='完成', partial='部分完成', failed='失败', not_finished='未完成', running='进行中')
DISPLAY_BUCKETS = ('running', 'problem', 'not_finished', 'manual', 'clear', 'completed')


def _verified_checker_display_report(item, child, original_input, version, frozen, adopted, tool_inputs):
    from app.services.check_items_batch_report import with_decoded_trace
    from app.services.check_runner.report import binding_for, validate_declaration
    from app.services.common_result_exit_service import adopt_child_result

    report = adopted.get('check_runner_report')
    contract = version.get('_check_runner_contract')
    if (not isinstance(report, dict) or report.get('schema_version') != 'check_runner/v1'
            or not contract or frozen.get('item_key') != item['item_key'] or child['status'] not in TERMINAL):
        return None
    if report != loads_json(child.get('output_object_json'), None):
        return None
    # Reconstruct the object the checker signed from the same frozen cells and mapping it used to run.
    identities = {(cell['file_id'], cell['file_hash'], cell['sheet']) for cell in frozen['cell_refs'].values()}
    if len(identities) != 1:
        return None
    file_id, file_hash, sheet = next(iter(identities))
    obj = dict(frozen, file_id=file_id, file_hash=file_hash, sheet=sheet, source_type='spreadsheet')
    if tool_inputs is not None:
        obj['tool_inputs'] = tool_inputs
    run_id, version_id = child['run_id'], child['skill_version_id']
    if report['binding'] != binding_for(run_id=run_id, version_id=version_id, obj=obj):
        return None
    adopt_child_result(dict(output=child.get('output') or '', output_object=report,
                            trace=with_decoded_trace(child)['trace_json']),
                       run_id=run_id, version_id=version_id, original_input=original_input, check_input=True)
    validate_declaration(report, contract)
    return report


def _verified_display_report(item, child, frozen_version, *, table_tool_inputs=None):
    from app.services.check_items_batch_report import _verified_report, with_decoded_trace

    try:
        original_input = loads_json(child.get('inputs_json'), None)
        if not isinstance(original_input, dict):
            return None
        version = loads_json(child.get('skill_version_snapshot_json'), {}) or {}
        frozen = loads_json(item.get('frozen_input_json'), {}) or {}
        adopted = (loads_json(item.get('result_json'), {}) or {}).get('result') or {}
        if item['profile'] == 'user_table_review/v1' and adopted.get('check_runner_report'):
            return _verified_checker_display_report(item, child, original_input, version, frozen, adopted, table_tool_inputs)
        plan = version.get('_material_plan_snapshot') or {}
        schema = loads_json(plan.get('output_schema', (frozen_version or {}).get('output_schema_json')), {}) or {}
        contract = schema.get('result_contract') or {}
        checks = contract.get('checks') or []
        expected = 'patient_record_report' if item['profile'] == 'encounter_batch_v1' else 'table_review_report'
        if contract.get('schema_version') != 'check_items/v1' or contract.get('kind') != expected or not checks:
            return None
        report, _ = _verified_report(item, with_decoded_trace(child), frozen, adopted, {check['check_id'] for check in checks})
        return report
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _reader_issue_name(object_name, aspect_name):
    from app.services.result_display import reader_text

    names = [reader_text(name) for name in (object_name, aspect_name)]
    if all(name and not re.fullmatch(r'(?:sha256:|rs_)?[a-fA-F0-9-]{32,}', name) for name in names):
        return ' · '.join(re.sub(r'\s+', ' ', name)[:48] for name in names)
    return None


def representative_report_item(report, status, object_label=None):
    """First reader-visible object and aspect from a verified report."""
    from app.services.check_runner.ledger import TECHNICAL_GAPS
    from app.services.check_items_batch_report import _item_status
    from app.services.report_blueprint_service import coverage_objects, material_name

    if report.get('schema_version') == 'check_runner/v1':
        matches = {(cell['target_id'], cell['check_id']) for cell in report['cells']
                   if cell['code'] == status and cell['gap'] not in TECHNICAL_GAPS}
        # A checker's unit text can contain the whole original table row.
        for target_id in [*(unit['unit_id'] for unit in report['units']), report['group']['group_id']]:
            for check in report['checks']:
                if (target_id, check['check_id']) in matches:
                    if name := _reader_issue_name(object_label or '原表条目', check['label']):
                        return name
        return None

    coverage = report['coverage_snapshot']
    objects = coverage_objects(report)
    aspects = {check['check_id']: check.get('label') for check in coverage['checks']}
    layered = report.get('evidence_policy') == 'layered_evidence/v1'
    matches = {(item['object_id'], item['check_id']): item for item in report['items'] if _item_status(item, layered) == status}
    for object_id in coverage['object_ids']:
        for check_id in coverage['check_ids']:
            if item := matches.get((object_id, check_id)):
                name = material_name(item, objects.get(object_id), fallback=object_label)
                if representative := _reader_issue_name(name, aspects.get(check_id) or item.get('check_label')):
                    return representative
    return None


def display_outcome(row, report, *, child=None):
    """Reader status and representative problem, separate from the workbook classification."""
    c, view, decision = row.get('result_completion') or {}, row.get('view') or {}, row.get('decision') or {}
    status = row.get('execution_status')
    if row.get('result_kind') == 'writing':
        return ('completed' if row['bucket'] == 'clear' else row['bucket']), None
    if row.get('result_unverified'):
        if status in TERMINAL:
            return ('completed' if status == 'success' else 'not_finished'), None
        return ('running' if status in RUNNING else None), None
    if row.get('state') == 'running':
        return 'running', None
    if row.get('material_gap_notes'):
        if c.get('issue_count'):
            return 'problem', representative_report_item(report, 'issue', row.get('label')) if report else None
        return 'not_finished', None
    if row.get('decision_batch') and not decision:
        return 'not_finished', None
    if report:
        from app.services.saved_run_status import project_verified_report

        facts = project_verified_report(status, 'check', report, trace=completion_trace(child or {}),
            version=loads_json((child or {}).get('skill_version_snapshot_json'), {}) or {}, object_label=row['label'])
        if facts['has_issues']:
            return 'problem', facts.get('summary')
        if facts['state'] == 'incomplete':
            return 'not_finished', None
        if facts['needs_manual'] or facts['state'] == 'coverage_unknown':
            return 'manual', facts.get('summary')
        return ('clear' if facts['can_claim_clear'] else 'completed'), None
    if decision:
        for check in decision['rules']['checks']:
            if (decision['checks'].get(check['id'], {}).get('hit_count') or 0) > 0:
                return 'problem', _reader_issue_name(row['label'], check['label'])
    if ((status in TERMINAL and status != 'success') or (c.get('state') == 'incomplete' and (
            c.get('stop_reasons') or view.get('organized') is False or row.get('state') == 'not_checked'))):
        return 'not_finished', None
    if status in RUNNING:
        return ('not_finished' if row.get('state') == 'not_checked' else 'running'), None
    if status != 'success':
        return None, None
    if decision:
        return ('manual' if row['bucket'] == 'manual' else 'clear'), None
    if (row.get('state') == 'manual_required' or any(f.get('unverified') for f in (
            *(view.get('fields') or []), *(view.get('sections') or [])))):
        return 'manual', None
    return 'completed', None


def row_bucket(row):
    """Mutually exclusive presentation buckets. Never changes a saved judgement or evidence."""
    c, view, decision = row.get('result_completion') or {}, row.get('view') or {}, row.get('decision') or {}
    if row.get('state') == 'running' or c.get('state') == 'processing':
        return 'running'
    if row.get('result_kind') == 'writing':
        if row.get('result_unverified') or row.get('reasons') == ['病历不可查看']:
            return 'not_finished'
        if row.get('execution_status') in ('failed', 'error'):
            return 'failed'
        if row.get('execution_status') != 'success':
            return 'not_finished'
        writing = c.get('record_writing') or {}
        if view.get('writing_metrics') is not None and not any(
            writing_section_text(section) for key in ('sections', 'supplementary_sections')
            for section in (view.get(key) or [])
        ):
            return 'not_finished'
        if writing.get('partial_delivery'):
            return 'partial'
        complete = c.get('state') == 'complete' and bool(writing)
        if not c and view.get('writing_metrics') is not None:
            complete = view.get('state') == 'done'
        return 'clear' if complete else 'not_finished'
    if row.get('material_gap_notes'):
        return 'problem' if c.get('issue_count', 0) else 'not_finished'
    if row.get('is_check_result'):
        if c.get('issue_count', 0):
            return 'problem'
        if c.get('manual_count', 0) or c.get('state') == 'coverage_unknown':
            return 'manual'
        return 'not_finished' if c.get('state') == 'incomplete' else 'clear'
    if (row.get('state') == 'not_checked' or c.get('state') == 'incomplete'
            or row.get('display') == NOT_CHECKED or view.get('organized') is False
            or (row.get('decision_batch') and not decision)):
        return 'not_finished'
    if c.get('issue_count', 0) or any((v.get('hit_count') or 0) > 0 for v in (decision.get('checks') or {}).values()):
        return 'problem'
    # Legacy table verdicts are stored judgements, not guesses from free text.
    if row.get('state') == 'legacy' and row.get('display') in ('不合理', '发现问题'):
        return 'problem'
    if (row.get('state') == 'manual_required' or row.get('display') == PENDING or c.get('manual_count', 0) or c.get('state') == 'coverage_unknown'
            or any(v.get('unknown_count') != 0 for v in (decision.get('checks') or {}).values())):
        return 'manual'
    if any(m['group'] == 'coverage' for m in attention_messages(view, reader=False)):
        return 'manual'
    return 'clear'


def _sentence(value):
    text = re.sub(r'\s+', ' ', _cell(value)).strip()
    # A list number and bracketed source ids (“1.”, “（R3）”) mean nothing in a one-line summary.
    text = re.sub(r'^\s*(?:\d+[.、．)]|[（(]\d+[)）])\s*', '', text)
    text = re.sub(r'\s*[（(]\s*(?:见|出处|依据)?\s*[:：]?\s*[PBRFS]\d{1,3}(?:\s*[、,，]\s*[PBRFS]\d{1,3})*\s*[)）]', '', text)
    # A source id trailing other words inside brackets: “（氨氯地平片 po qd，R4）”. Never a bare token like “维生素B1”.
    text = re.sub(r'\s*[，,、]\s*[PBRFS]\d{1,3}(?:\s*[、,，]\s*[PBRFS]\d{1,3})*\s*(?=[)）])', '', text)
    return re.split(r'[。；;]', text, maxsplit=1)[0].strip()


def first_completion_reason(completion):
    return (next(iter(completion.get('stop_reasons') or []), None)
            or next((item['reason'] for item in completion.get('pending') or [] if item.get('reason')), None))


def completion_reason_summary(reason, *, reader=True):
    from app.services.result_display import reader_text

    if not reader:
        return _sentence(reason)
    if notice := _reader_stop(reason):
        reason = notice.split('，', 1)[0]
    return _sentence(reader_text(attention_text(reason)))


def row_summary(row, *, reader=True):
    """A bounded first sentence from the saved conclusion and first populated problem field."""
    view, c = row.get('view') or {}, row.get('result_completion') or {}
    conclusion = _sentence(row.get('display'))
    if row['bucket'] == 'running':
        return ''
    if row.get('is_check_result'):
        from app.services.runtime_limits import UNFINISHED_REASONS

        reason = first_completion_reason(c)
        stop = completion_reason_summary(reason, reader=reader)
        generic_reason = UNFINISHED_REASONS['result_not_submitted']
        groups = c.get('unfinished_reasons') or []
        labels = status_labels(row.get('check_labels'))
        unfinished = '；'.join(f"{g['count']} 项{labels['not_checked']}：{stop if stop and g['reason'] == generic_reason else g['reason']}"
            for g in groups)
        if not unfinished and c.get('state') == 'incomplete':
            unfinished = labels['not_checked'] + '：' + (stop or '本次尚未完成检查')
        parts = []
        if row['bucket'] == 'problem':
            parts.append(f"{labels['issue']} {c['issue_count']} 项")
        if c.get('manual_count'):
            parts.append(f"{labels['manual_required']} {c['manual_count']} 项")
        if unfinished:
            parts.append(unfinished)
        return '；'.join(parts)
    if row['bucket'] == 'not_finished':
        reasons = row.get('reasons') or view.get('reasons')
        reason = reasons[0] if reasons else first_completion_reason(c) or '这一份尚未完成'
        status = '运行失败' if row.get('execution_status') == 'failed' else '未完成'
        return (status + '：' + completion_reason_summary(reason, reader=reader))[:60]
    problem = ''
    if row['bucket'] != 'clear':
        blocks = [*(view.get('fields') or []), *(view.get('sections') or [])]
        name = lambda b: b.get('label') or b.get('title') or ''
        # The main problem sentence first; a short category or drug column only when nothing else says it.
        ordered = ([b for b in blocks if any(w in name(b) for w in ('主要问题', '存在问题'))]
                   + [b for b in blocks if '问题' in name(b) and not any(w in name(b) for w in ('主要问题', '存在问题'))])
        for field in ordered:
            problem = _sentence(field.get('value', field.get('text')))
            if problem:
                break
        if not problem and row.get('decision'):
            problem = next((v['label'] for v in row['decision']['rules']['checks']
                            if (row['decision']['checks'].get(v['id'], {}).get('hit_count') or 0) > 0), '')
        if not problem and row.get('state') == 'legacy':
            problem = _sentence(row.get('summary'))
        if not problem and row['bucket'] == 'manual':
            # Nothing written as a problem: say why a person has to look.
            reasons = row.get('reasons') or view.get('reasons') or [m.get('reason') for m in c.get('manual') or []]
            first = next((r for r in reasons if r), '')
            key = str(first).strip().rstrip('。')
            if reader and key == _SINGLE_JUDGMENT_REASON and any(str(r).strip().rstrip('。') == _ALL_FINDINGS_REASON for r in reasons):
                key = _ALL_FINDINGS_REASON
            problem = _sentence(_MANUAL_REASONS.get(key, first) if reader else first)
    # The conclusion has its own column; the summary says only what it does not.
    return (problem if problem and problem != conclusion else '')[:60]


def writing_section_text(section):
    text = (section.get('text') or '').strip()
    return '' if re.fullmatch(r'本节未生成(?:（[^\n]*）)?[。.]?', text) else text


def _writing_summary(row, writing_error):
    from app.services.run_answer_projection import reader_failure_message

    bucket = row['bucket']
    if bucket == 'running':
        return ''
    if bucket == 'failed':
        reason = reader_failure_message(writing_error or next(iter(row.get('reasons') or []), ''))
        if reason and ('请' in reason or '可继续' in reason):
            return reason
        return (reason or '本份处理失败').rstrip('。') + '。请核对资料后重试。'
    if bucket in ('clear', 'partial'):
        return '已生成正文。' if bucket == 'clear' else '已保留生成的正文。'
    if row.get('reasons') == ['病历不可查看']:
        return '无法查看原始资料，请核对访问权限。'
    if row.get('result_unverified'):
        return '无法核对本份结果，请重新生成。'
    if writing_error:
        reason = reader_failure_message(writing_error)
        if reason and ('请' in reason or '可继续' in reason):
            return reason
    completion = row.get('result_completion') or {}
    stop = next(iter(completion.get('stop_reasons') or []), None)
    reason = _sentence(next(iter(row.get('reasons') or []), '')) or completion_reason_summary(stop)
    return '。'.join(filter(None, (reason, '请查看逐份结果后重试。')))


def project_batch_row(row, *, writing_batch=False, reader=True, writing_error=None):
    metrics = (row.get('view') or {}).get('writing_metrics')
    writing_batch = writing_batch or metrics is not None
    if writing_batch:
        row['result_kind'] = 'writing'
    row['bucket'] = row_bucket(row)
    # An explanation without a limit hit describes scope, and cannot change the classified result.
    runtime_limits = row.pop('_reader_runtime_limits', None)
    if reader and runtime_limits:
        row['result_completion'] = {**row['result_completion'], 'runtime_limits': runtime_limits}
        if row.get('view'):
            row['view'] = {**row['view'], 'result_completion': row['result_completion']}
    if writing_batch:
        completion = row.get('result_completion') or {}
        writing = completion.get('record_writing') or {}
        row['display'] = WRITING_BUCKET_LABELS[row['bucket']]
        row['summary'] = _writing_summary(row, writing_error)
        if row['bucket'] in ('clear', 'partial'):
            from app.services.check_result_completion import writing_table_gap_notice
            if notice := writing_table_gap_notice(writing.get('reading') or {}):
                row['summary'] = ' '.join((row['summary'], notice))
        return row
    if row.get('is_check_result') or row['bucket'] == 'running':
        row['display'] = bucket_labels(row.get('check_labels'))[row['bucket']]
    row['summary'] = row_summary(row, reader=reader)
    return row


def filter_batch_rows(rows, *, display=None, problem=None, only_pending=False, display_bucket=None):
    from app.services.decision_result_presentation import picked

    selected = picked(rows, display, problem)
    if only_pending:
        selected = [r for r in selected if (r.get('review_pending_count') or 0) > 0
                    or (r.get('scope_reviews') or {}).get('unreviewed', 0) > 0]
    if display_bucket:
        selected = [r for r in selected if display_bucket in _display_buckets(r)]
    return selected


def _display_buckets(row):
    primary = row.get('display_bucket')
    if primary != 'running' and row.get('material_gap_notes'):
        return {primary, 'manual', 'not_finished'}
    return {primary}


def batch_view(conn, parent_run_id, *, user_id, role, offset=0, limit=50, display=None, problem=None,
               only_pending=False, display_bucket=None) -> dict:
    rows, shape = batch_rows(conn, parent_run_id, user_id=user_id, role=role)
    writing = any(row.get('result_kind') == 'writing' for row in rows)
    counts = dict.fromkeys((*BUCKET_LABELS, 'partial', 'failed') if writing else BUCKET_LABELS, 0)
    for row in rows:
        counts[row['bucket']] += 1
    eligible = filter_batch_rows(rows, display=display, problem=problem, only_pending=only_pending)
    display_counts = dict.fromkeys((*DISPLAY_BUCKETS, 'partial', 'failed') if writing else DISPLAY_BUCKETS, 0)
    for row in eligible:
        for bucket in _display_buckets(row) - {None}:
            display_counts[bucket] += 1
    picked = filter_batch_rows(eligible, display_bucket=display_bucket) if display_bucket else eligible
    scope = {key: sum((r.get('scope_reviews') or {}).get(key, 0) for r in rows)
             for key in ('reviewed', 'unreviewed')}
    offset, limit = max(0, int(offset)), max(1, min(int(limit), 200))
    from app.services.runtime_limit_visibility import safe_batch_counts as batch_counts
    diagnostic = {}
    completion_counts = batch_counts([r['result_completion'] for r in rows], error_target=diagnostic) if all('result_completion' in r for r in rows) else None
    if completion_counts:
        # "manual" counts objects with any manual item; split off those whose conclusion itself awaits a person.
        completion_counts['manual_conclusion'] = sum(r.get('state') == 'manual_required' and r['result_completion']['state'] == 'complete'
                                                     and bool(r['result_completion']['manual_count']) for r in rows)
    from app.services.decision_runtime_service import batch_projection
    decision = any(r.get('decision') or r.get('decision_batch') for r in rows)
    from app.services.decision_result_presentation import batch_rules
    rules = batch_rules(conn, parent_run_id, rows) if decision else None
    page = [{**row, 'child_run_id': None} if row.get('reasons') == ['病历不可查看'] else row
            for row in picked[offset:offset + limit]]
    labels = next((row['check_labels'] for row in rows if row.get('check_labels')), None)
    display_labels = {**WRITING_BUCKET_LABELS, 'completed': WRITING_BUCKET_LABELS['clear']} if writing else bucket_labels(labels)
    return dict(**diagnostic, schema=VIEW_SCHEMA, source='batch', run_id=parent_run_id, total=len(rows), counts=counts,
                display_total=len(eligible), display_counts=display_counts, status_labels=display_labels,
                **({'scope_reviews': scope} if any(scope.values()) else {}),
                **({'result_kind': 'writing'} if writing else {}),
                **({'decision_projection': batch_projection(rows, rules=rules), 'decision_rules_unavailable': rules is None} if decision else {}),
                completion_counts=completion_counts,
                filtered=len(picked), offset=offset, rows=page, shape=shape,
                unfinished=bool(counts['running']))


def _cell(value) -> str:
    return '；'.join(_cell(v) for v in value) if isinstance(value, (list, tuple)) else '' if value is None else str(value)


def table_object_attributes(frozen):
    obj = frozen.get('object') if isinstance(frozen.get('object'), dict) else frozen
    columns = {}
    for row in obj.get('rows') or []:
        for key, value in (row.get('fields') or {}).items():
            values = columns.setdefault('原表·' + key, [])
            value = _cell(value)
            if value not in values:
                values.append(value)
    return {key: '；'.join(values) for key, values in columns.items()}


def _source_text(view, sources) -> str:
    parts = []
    for ref_id in sources:
        source = (view.get('refs') or {}).get(ref_id) or {}
        where = source.get('document_name') or ('病历原文' if source.get('source_kind') in ('record', 'record_fact') else '')
        if source.get('page_no'):
            where += f"第{source['page_no']}页"
        if source.get('row') not in (None, ''):
            where += f"第{source['row']}行"
        quote = str(source.get('quote') or '')[:200]
        parts.append(f'{ref_id}【{where}】{quote}' if where or quote else ref_id)
    return '\n'.join(parts)


def _field_source_text(view, values, parts):
    """One source/location per object, retaining the fields it supports."""
    grouped = {}
    refs = view.get('refs') or {}
    for key, label in parts:
        for ref_id in values[key]['sources']:
            source = refs.get(ref_id) or {}
            identity = tuple(json.dumps(source.get(k), ensure_ascii=False, sort_keys=True, default=str) for k in (
                'source_kind', 'document_id', 'file_id', 'parse_run_id', 'document_name',
                'version_id', 'page_no', 'row', 'column_name', 'unit_id', 'start', 'end', 'quote',
                'locator', 'location', 'locators', 'physical_spans', 'cell_ref', 'table_ref'))
            if not source:
                identity = (ref_id,)
            entry = grouped.setdefault(identity, dict(ref=ref_id, labels=[]))
            if label not in entry['labels']:
                entry['labels'].append(label)
    return '\n'.join('、'.join(e['labels']) + '：' + _source_text(view, [e['ref']]) for e in grouped.values())


def attention_explanation(view, *, include_coverage=True, reader=True):
    titles = {'coverage': '没查全的地方（需要人工核对）', 'manual': '需要人工核对的问题'}
    if not include_coverage:
        del titles['coverage']
    messages = view.get('attention') if reader else None
    if messages is None:
        messages = attention_messages(view, reader=reader)
    parts = [titles[group] + '：' + '；'.join(m['text'] for m in messages if m['group'] == group)
             for group in titles if any(m['group'] == group for m in messages)]
    if reader and view.get('supplementary_notes'):
        parts.append('补充说明：' + '；'.join(view['supplementary_notes']))
    return '\n'.join(parts)


def author_rows_xlsx(shape: dict, rows: list[dict], *, reader=True) -> bytes:
    """One row per object; the author's columns in order, edited values, sources last."""
    if any(r.get('decision') or r.get('decision_batch') for r in rows):
        from app.services.decision_result_presentation import decision_xlsx
        return decision_xlsx(rows)
    from openpyxl import Workbook
    from app.services.batch_export_presentation import finish_workbook
    book = Workbook()
    book.remove(book.active)
    _author_sheet(book, '明细', shape, rows, with_bucket=True, reader=reader)
    return finish_workbook(book)


def _author_sheet(book, title, shape, rows, *, with_bucket=False, reader=True):
    from app.services.batch_export_presentation import append_row
    from app.services.check_result_completion import writing_table_gap_notice
    shape = AuthorShape.model_validate(shape)
    sheet = book.create_sheet(title)
    parts = [(f.key, f.label) for f in shape.fields] or [(s.key, s.title) for s in shape.sections]
    header = ['对象'] + ([shape.conclusion.label] if shape.conclusion else ['状态']) + [label for _, label in parts]
    with_completion = any(r.get('result_completion') or (r.get('view') or {}).get('result_completion') for r in rows)
    writing = any(r.get('result_kind') == 'writing' for r in rows)
    attributes = list(dict.fromkeys(key for row in rows for key in row.get('object_attributes', {})))
    completion_header = '写作完成情况' if writing else '检查完成情况'
    append_row(sheet, header + ['需人工核实' if shape.kind == 'sections' else '说明', '出处', '人工修改'] + ([completion_header] if with_completion else []) + (['结果分类'] if with_bucket else []) + attributes)
    for row in rows:
        view = row.get('view')
        writing_row = row.get('result_kind') == 'writing'
        attribute_values = [_cell(row.get('object_attributes', {}).get(key)) for key in attributes]
        if writing_row and not any(writing_section_text(section) for key in ('sections', 'supplementary_sections')
                                   for section in (view or {}).get(key, [])):
            append_row(sheet, [row['label'], row['display'], *[''] * len(parts), row['summary'], '', '',
                *([''] if with_completion else []), *([row['display']] if with_bucket else []), *attribute_values])
            continue
        from app.services.runtime_limit_visibility import safe_explanation as explanation
        c = row.get('result_completion') or (view or {}).get('result_completion')
        completion_text = (completion_explanation(c) if reader else explanation(c)) if c else ''
        # Use the page's exclusive buckets; a review limit can coexist with a found problem.
        bucket_labels = WRITING_BUCKET_LABELS if writing_row else BUCKET_LABELS
        bucket_cells = []
        writing_completion = ((c or {}).get('record_writing') or {})
        if with_bucket:
            bucket = (row.get('bucket') if reader else None) or row_bucket(row)
            bucket_cells = [bucket_labels[bucket]]
        if not view:
            append_row(sheet, [row['label'], row['display']] + [''] * len(parts) + ['；'.join(row.get('reasons') or []), '', '']
                + ([completion_text] if with_completion else []) + bucket_cells + attribute_values)
            continue
        failed_writing = writing_row and row['bucket'] == 'failed'
        if failed_writing:
            completion_text = row['display']
        elif c:
            messages = view.get('attention') if reader else None
            if messages is None:
                messages = attention_messages(view, reader=reader)
            completion_label = row['display'] if writing else c['label']
            completion_text = '；'.join([completion_label, *[m['text'] for m in messages
                if m['group'] == 'coverage' and (not reader or m['text'] != c['label'])]])
            if writing:
                notice = writing_table_gap_notice(writing_completion.get('reading') or {})
                if notice and notice not in completion_text:
                    completion_text += ' ' + notice
        values = {f['key']: f for f in view['fields']} if view['fields'] else {s['key']: s for s in view['sections']}
        if view.get('table_rows'):
            for item in view['table_rows']:
                refs = [{**values[key], 'sources': item['sources']} for key, _ in parts]
                sources = _field_source_text(view, dict(zip(values, refs)), parts)
                coverage_note = item.get('coverage_note') or ''
                state = ('待人工核对' if item['state'] != 'done' else
                         '已查未见' if coverage_note else '已核对')
                append_row(sheet, [row['label'], state,
                    *[_cell(item['values'].get(key)) for key, _ in parts],
                    '；'.join(filter(None, [coverage_note, *item.get('citation_notes', [])])), sources, '']
                    + ([completion_text] if with_completion else []) + bucket_cells + attribute_values)
            continue
        cells = [_cell(writing_section_text(values[key]) if writing_row and 'text' in values[key]
                       else values[key].get('value', values[key].get('text'))) for key, _ in parts]
        sources = _field_source_text(view, values, parts)
        edited = [p for p, e in ((('conclusion', (view['conclusion'] or {}).get('edit')),) + tuple(
            (v.get('label') or v.get('title'), v.get('edit')) for v in values.values())) if e]
        note = row['summary'] if failed_writing else attention_explanation(view, include_coverage=not (reader and c), reader=reader)
        conclusion = view.get('conclusion') or {}
        if conclusion.get('edit') and conclusion.get('value') != conclusion.get('display'):
            note += '；人工修改结论：' + str(conclusion.get('value') or '') + '（覆盖情况另列）'
        display = c['label'] if view.get('table_rows') == [] and c else row['display']
        append_row(sheet, [row['label'], display] + cells + [note, sources, '、'.join(
            '结论' if p == 'conclusion' else p for p in edited)] + ([completion_text] if with_completion else []) + bucket_cells + attribute_values)
    return sheet



def author_runs_workbook(runs, edits, *, role='admin') -> bytes:
    """Export of many runs: a sheet per skill version (its shape may differ), rows in time order."""
    from openpyxl import Workbook
    from app.services.batch_export_presentation import finish_workbook
    book = Workbook()
    book.remove(book.active)
    groups = {}
    for run in runs:
        groups.setdefault((run['version_label'], run['skill_version_id']), []).append(run)
    for (label, _), members in groups.items():
        shape = loads_json(members[0]['author_result_json'], {})['shape']
        rows = []
        for run in members:
            when = str(run['created_at'])[:16].replace('T', ' ')
            row_label = f"{when} · 批量 · {run.get('object_label') or ''}".rstrip(' ·') if run['parent_run_id'] else when
            if 'hidden_reasons' in run:
                rows.append(dict(label=row_label, display='不可查看', reasons=run['hidden_reasons'], view=None))
                continue
            view = run.get('reader_view')
            if view is None:
                view = completion_view(author_view(loads_json(run['author_result_json'], {}), edits.get(run['run_id'], []),
                    run_id=run['run_id'], version_id=run.get('skill_version_id')),
                    loads_json(run.get('output_object_json'), {}), status=run.get('status'), trace=completion_trace(run),
                    completion=run.get('result_completion') or for_saved_run(run))
                view = with_run_warnings(view, loads_json(run.get('warnings_json'), []), admin=role == 'admin',
                    uses_files=run_uses_files(run), empty_knowledge_scope=run_without_knowledge_scope(run))
                view = result_reader_view(view, role=role)
            display = view['conclusion']['display'] if view['conclusion'] else (view['state_label'] or '完成')
            rows.append(dict(label=row_label, display=display, state=view['state'], view=view))
        _author_sheet(book, f'版本 {label}'[:31], shape, rows)
    return finish_workbook(book)
