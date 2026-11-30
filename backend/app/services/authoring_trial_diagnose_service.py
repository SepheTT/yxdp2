"""Why a trial result is wrong, as the author pointed it out: which kind of cause, on what evidence,
and where to change it. Advice only; the author takes the change, and a rerun shows whether it helped.

The assistant reads the author's description, this run's own result and a digest of what the run
read and checked. A run only records what it was handed, so a missing passage can be "not enough
evidence" rather than "the record does not say it", and one run cannot prove a fluke.
"""
from __future__ import annotations

import json
import logging
import re
import time

from app.core.database import fetch_one, loads_json
from app.schemas.authoring_assist import TRIAL_CAUSES, TrialDiagnosisOutput, WorkspaceDiagnosisOutput

logger = logging.getLogger(__name__)

CAUSES = TRIAL_CAUSES
ACTIONS = {'select_basis', 'edit_shape', 'rerun', 'check_material'}
FEEDBACK_KINDS = {'not_a_problem': '这条问题不成立', 'missed': '漏了问题', 'conclusion': '结论不对', 'shape': '内容对，样子不合适'}
DIGEST_LIMIT = 9000

INSTRUCTION = (
    '你在帮技能作者查一次试跑为什么不对。作者看了试跑结果，指出哪里不对（author_feedback）。'
    '对照作者的描述（author_text）、这次的结果（result）和这次运行读过、核对过的东西（run_digest），判断原因属于哪一类：'
    '规则没写清（描述里没写、写得含糊或写错，模型照着描述就会这样判）；依据资料缺（要用的指南、说明书或院内规定没绑定或没检索到）；'
    '病历或材料里没写或没读到（结果对得上它拿到的材料，问题出在材料本身或读取范围）；结果样子不合适（内容对，只是项、格式不合适）；'
    '偶发（描述和材料都没问题，模型这次判错了）；证据不足（run_digest 不够判断，例如没记录读了哪些原文）。'
    '只凭这一次运行不能断定“偶发”，除非描述和材料都清楚无误；run_digest 只记录交给模型的内容，看不到的不等于材料里没有，这时选证据不足并在 missing 写清缺什么。'
    'evidence 用一两句大白话说明依据：这次用到了描述里哪一段、读到了什么，哪里出了岔子；引用原文要逐字。'
    '规则没写清时给出 edit：改哪一栏（栏名）、op=replace 时 find 从那一栏逐字摘录要换掉的原文（在那一栏只出现一次），op=append 时在那一栏末尾加一句；'
    '规则要写成通用的一句话，不要只针对这一份材料。其他原因 edit 留空，并在 action 里给出下一步：'
    'select_basis（去选依据资料）、edit_shape（去改结果样子）、rerun（重跑看看）、check_material（核对病历或材料本身）。'
)


def _clip(value, limit) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + '…'


def run_digest(row: dict) -> dict:
    """What this run was handed and how its claims were checked, trimmed to a model-sized digest."""
    agent = loads_json(row.get('agent_trace_json'), {}) or {}
    trace = loads_json(row.get('trace_json'), {}) or {}
    if not agent and isinstance(trace.get('agent_trace'), dict):
        agent = trace['agent_trace']
    digest = {}
    steps = [s for s in agent.get('steps') or [] if isinstance(s, dict)]
    # What the run was handed matters most; those steps are kept whole before ordinary steps are trimmed.
    delivered = [s for s in steps if 'delivery' in str(s.get('step') or s.get('type') or '')]
    others = [s for s in steps if s not in delivered]
    if delivered:
        digest['delivered'] = [_clip(s, 1500) for s in delivered]
    if others:
        digest['steps'] = [_clip(s, 600) for s in others[:20]]
        if len(others) > 20:
            digest['steps_omitted'] = len(others) - 20
    calls = [c for c in agent.get('tool_calls') or [] if isinstance(c, dict)]
    if calls:
        digest['tool_calls'] = [_clip({k: c.get(k) for k in ('name', 'tool', 'arguments', 'result_preview')}, 500) for c in calls[:20]]
    floor = agent.get('evidence_floor')
    if isinstance(floor, dict):
        digest['evidence_floor'] = _clip({k: floor.get(k) for k in ('needs_manual', 'reasons', 'findings')}, 2500)
    grounding = trace.get('knowledge_grounding') or agent.get('knowledge_grounding') or {}
    sources = [s for s in (grounding.get('sources') or []) if isinstance(s, dict)] if isinstance(grounding, dict) else []
    if sources:
        digest['sources'] = [dict(document=s.get('document_name'), page=s.get('page_no'), excerpt=_clip(s.get('excerpt') or '', 300))
                             for s in sources[:10]]
    return digest


def trial_targets(draft: dict) -> set[tuple[str, str]]:
    """Every (skill, version) a trial of this draft runs on: each generated version, and for a document
    capability its batch entry, which is what its trials actually run."""
    targets = set()
    for g in (draft.get('generation_json') or {}).get('generations', []):
        applied = g.get('apply_result') or {}
        for target in (applied, applied.get('document_batch_entry') or {}):
            if target.get('skill_id') and target.get('version_id'):
                targets.add((str(target['skill_id']), str(target['version_id'])))
    return targets


def draft_trial_row(conn, draft: dict, run_id, *, user_id, is_admin):
    """A trial run the caller may read that came from one of this draft's own versions."""
    from app.services import authoring_form_service as forms
    row = _trial_row(conn, run_id, user_id=user_id, is_admin=is_admin)
    if (str(row['skill_id']), str(row['skill_version_id'])) not in trial_targets(draft):
        raise forms.AuthoringFormError('trial_run_not_from_draft', 409)
    return row


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str))


def fit_digest(digest: dict, limit: int = DIGEST_LIMIT) -> dict:
    """Trim to the model's budget from the least telling end: ordinary steps, tool calls and sources go
    first, each counted as omitted; what the run was handed goes last, and only entry by entry."""
    digest = dict(digest)
    for key in ('steps', 'tool_calls', 'sources'):
        items = list(digest.get(key) or [])
        while items and _size(digest) > limit:
            items.pop()
            digest[key] = items
            digest[f'{key}_omitted'] = digest.get(f'{key}_omitted', 0) + 1
    if _size(digest) > limit and 'evidence_floor' in digest:
        digest['evidence_floor'] = _clip(digest['evidence_floor'], 800)
    whole = list(digest.get('delivered') or [])
    share = 1500
    # Shrink every entry alike until the whole digest, as JSON, fits; each entry keeps its head.
    while whole and _size(digest) > limit and share > 120:
        share = int(share * 0.8)
        digest['delivered'] = [_clip(entry, share) for entry in whole]
    # Still too long with every entry at its shortest: the latest entries go, counted, so the budget holds.
    delivered = list(digest.get('delivered') or [])
    while delivered and _size(digest) > limit:
        delivered.pop()
        digest['delivered'] = delivered
        digest['delivered_omitted'] = digest.get('delivered_omitted', 0) + 1
    return digest


def _trial_row(conn, run_id, *, user_id, is_admin):
    """The same reader rule as the trial preview: the runner or an admin, and the record still readable."""
    from app.services import authoring_form_service as forms
    from app.services.patient_record_run_access import bound_run_read_access
    row = fetch_one(conn, '''SELECT run_id, skill_id, skill_version_id, user_id, status, run_purpose, output, output_object_json,
        author_result_json, agent_trace_json, trace_json, input_text, inputs_json, input_files_json FROM general_runs WHERE run_id=%s''', (run_id,))
    if not row or row.get('run_purpose') != 'studio_eval' or (not is_admin and str(row.get('user_id') or '') != user_id):
        raise forms.AuthoringFormError('trial_run_not_found', 404)
    _, error = bound_run_read_access(conn, run_id, user_id)
    if error:
        raise forms.AuthoringFormError('trial_run_not_found', 404)
    # The same read gate as every other reader of a saved run (workspace-bound runs included).
    from app.services.skill_run_router_service import studio_run_read_error
    if studio_run_read_error(conn, row, user_id=user_id, role='admin' if is_admin else 'member'):
        raise forms.AuthoringFormError('trial_run_not_found', 404)
    return row


def diagnose(conn, *, form_draft_id, user_id, is_admin, run_id, feedback_kind, feedback_text, llm_client=None) -> dict:
    from app.schemas.authoring_form import AuthoringFormInput, parse_form
    from app.services import authoring_form_service as forms
    from app.services.authoring_assist_service import _call, valid_edit
    from app.services.authoring_form_assembler import assemble_body
    draft = forms._owned(conn, form_draft_id, user_id)
    forms.reject_question_form(draft)
    form = parse_form(draft['form_json'])
    if not isinstance(form, AuthoringFormInput):
        raise forms.AuthoringFormError('form_assist_ability_only', 409)
    if feedback_kind not in FEEDBACK_KINDS or not str(feedback_text or '').strip():
        raise forms.AuthoringFormError('trial_feedback_invalid', 422)
    row = draft_trial_row(conn, draft, run_id, user_id=user_id, is_admin=is_admin)
    author_result = loads_json(row.get('author_result_json'), None)
    result = dict(arranged={k: author_result.get(k) for k in ('state', 'reasons', 'conclusion', 'values', 'sections')}
                  if isinstance(author_result, dict) else None,
                  output=_clip(row.get('output') or '', 4000),
                  output_object=_clip(loads_json(row.get('output_object_json'), None), 3000) if row.get('output_object_json') else None)
    digest = fit_digest(run_digest(row))
    context = dict(object_type='skill_trial_diagnosis', author_text=assemble_body(form), result=result, run_digest=digest,
                   author_feedback=dict(kind=FEEDBACK_KINDS[feedback_kind], text=str(feedback_text)[:2000]),
                   instruction=INSTRUCTION)
    started = time.monotonic()
    out, _error = _call(conn, TrialDiagnosisOutput, context, user_id=user_id, purpose='trial_diagnosis', llm_client=llm_client)
    elapsed = round(time.monotonic() - started, 1)
    if out is None:
        return dict(status='failed', reason='model_failed', elapsed_s=elapsed)
    cause = CAUSES.get(str(out.get('cause') or '').strip(), 'not_enough_evidence')
    edit = valid_edit(form, out.get('edit')) if cause == 'rule_gap' else None
    action = out.get('action') if out.get('action') in ACTIONS and cause != 'rule_gap' else ''
    return dict(status='done', elapsed_s=elapsed, run_id=str(run_id), cause=cause,
                cause_label=next(label for label, code in CAUSES.items() if code == cause),
                evidence=str(out.get('evidence') or '')[:1000], missing=str(out.get('missing') or '')[:500],
                edit=edit, action=action, revision=draft['revision'])


def _mark_scope(mark, targets, units):
    # A mark on no single unit is about the whole result (or something it left
    # out); the diagnosis needs the whole result to say where the rule belongs.
    if mark['unit_id'] is not None:
        target = targets.get(mark['unit_id'], {})
        return target.get('reader_parts', target.get('text'))
    return dict(scope='整份结果', units=[unit.get('text') or '' for unit in units])


_INTERNAL_ID = re.compile(r'(?:标记\s*)?(?<![A-Za-z0-9])[MS]\d{1,4}(?![A-Za-z0-9])')


def _reader_evidence(text):
    # The prompt-local ids (M1, S2) mean nothing to the author.
    return _INTERNAL_ID.sub(lambda m: '这条意见' if 'M' in m.group() else '对应原句', text)


def diagnose_workspace(conn, *, user_id, is_admin, run_id, original_text, marks, units, llm_client=None,
                       authorized_digest=None, audit_source_id=None, cuts=(), step_cuts=None):
    """One grounded suggestion per author mark, using the existing authoring route."""
    from app.services.authoring_assist_service import _call
    from app.services.authoring_form_service import AuthoringFormError
    from app.services.authoring_workspace_core import revision_sentences

    row = _trial_row(conn, run_id, user_id=user_id, is_admin=is_admin)
    targets = {unit['unit_id']: unit for unit in units}
    sentences = {f'S{i}': (key, text, step) for i, (key, (text, step)) in
                 enumerate(revision_sentences(original_text, cuts, step_cuts=step_cuts).items(), 1)}
    marked = {f'M{i}': mark for i, mark in enumerate(marks, 1)}
    context = dict(object_type='skill_trial_diagnosis', author_text=original_text,
        author_sentences=[dict(sentence_id=key, text=text, **({'step': step} if step is not None else {}))
                          for key, (_, text, step) in sentences.items()],
        result=_clip([dict(mark_id=key, unit=_mark_scope(mark, targets, units)) for key, mark in marked.items()], 12000),
        run_digest=fit_digest(run_digest(row) if authorized_digest is None else authorized_digest),
        author_feedback=[dict(mark_id=key, text=mark['text']) for key, mark in marked.items()],
        instruction=('对 author_feedback 每条标记给一条建议，逐字抄 M 开头的 mark_id。不同标记分别提交，不漏不重复。'
            '作者指出具体可写清的规则时，优先给 edit。从 author_sentences 选一句并逐字抄 S 开头的 sentence_id，'
            '用 replacement 给完整替换句，保留不相关的文字。用不同原句承接不同修改。'
            '实在找不到可改的原句时给理由，留给作者改。'
            '作者明确说材料没有记载才建议换材料，并标 author。缺参考资料建议 reference。'
            '一次运行没找到只说明这次未核实，不能说材料没有。证据不足时仅问一个具体问题。'))
    if step_cuts is not None:
        context['instruction'] += '原句的 step 表示已确认的步骤序号，按作者指定的步骤选句。'
    out, _ = _call(conn, WorkspaceDiagnosisOutput, context, user_id=user_id, purpose='trial_diagnosis',
                   llm_client=llm_client, format_attempts=1, max_attempts=1,
                   audit_context=dict(run_id=run_id, **({'source_id': audit_source_id} if audit_source_id else {})))
    if out is None:
        raise AuthoringFormError('workspace_diagnosis_unavailable', 503)
    if not out['suggestions']:
        return [dict(mark_id=mark['mark_id'], diagnosis_issue='response_unusable') for mark in marks]
    result = []
    for raw in out['suggestions']:
        if not isinstance(raw, dict) or not isinstance(raw.get('mark_id'), str) or raw['mark_id'] not in marked:
            continue
        item = dict(mark_id=marked[raw['mark_id']]['mark_id'])
        for key, limit in (('evidence', 500), ('question', 300)):
            if isinstance(raw.get(key), str) and raw[key].strip():
                item[key] = _reader_evidence(raw[key])[:limit]
        if raw.get('disposition') == 'edit' or raw.get('sentence_id') is not None or raw.get('replacement') is not None:
            sentence = raw.get('sentence_id')
            anchor = sentences.get(sentence) if isinstance(sentence, str) else None
            item.update(disposition='edit', sentence_id=anchor[0] if anchor else sentence,
                        replacement=raw.get('replacement'))
        elif raw.get('disposition') in ('material', 'reference', 'clarify'):
            item['disposition'] = raw['disposition']
        else:
            item['diagnosis_issue'] = 'suggestion_unusable'
        if item.get('disposition') == 'material' and raw.get('reason_source') != 'author':
            item.update(disposition='clarify', question='材料本身没写，还是这次结果没有写出来？')
        result.append(item)
    return result
