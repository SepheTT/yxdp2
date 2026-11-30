"""Reserve, execute and publish actions declared by workspace adapters."""
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

from app.services import authoring_form_service as forms
from app.services import authoring_workspace_service as workspace
from app.services.authoring_workspace_adapters import ADAPTERS
from app.services.authoring_workspace_core import IdentificationQuestion
from app.services.skill_reference_scope_service import digest


def _record_chain_answer(ws, answer):
    asked = ws.get('identification') or {}
    answers = ws.get('chain_answers') or []
    if (not asked or asked.get('key') == 'workflow-unsupported'
            or not (asked.get('answer_separately') or answers)
            or not isinstance(answer, str) or not answer.strip() or len(answer) > 4000 or '\x00' in answer):
        raise forms.AuthoringFormError('workspace_action_unavailable', 409)
    entry = dict(question=asked['question'], answer=answer.strip())
    if not answers or answers[-1] != entry:
        ws['chain_answers'] = [*answers, entry]


def _identify(conn, row, ws, *, user_id, is_admin):
    from app.services.authoring_form_describe_service import draft_form_from_text

    form = forms.parse_form(row['form_json'])
    text = form.authoring_entry.original_text
    asked = ws.get('identification') or {}
    answers = ws.get('chain_answers') or []
    chain_question = bool(asked.get('answer_separately') or answers)
    suggestion = draft_form_from_text(conn, text=text, user_id=user_id, workspace=True,
                                     **({'clarification_answers': answers} if answers else {}))
    if answers:
        suggestion = {**suggestion, 'clarification_answers': answers}
    if asked.get('key') == 'chain-steps' and asked.get('source_quotes'):
        suggestion = {**suggestion, 'prior_unassigned_quotes': asked['source_quotes']}
    if suggestion.get('fallback') and chain_question:
        ws['identification'] = dict(key=asked.get('key', 'chain-steps'),
            question=asked.get('question') or '请补充每一步要做什么。', entry_hint='workflow',
            source_quotes=asked.get('source_quotes', []),
            **(dict(answer_separately=True) if asked.get('key') != 'workflow-unsupported' else {}))
        return None, None
    candidates, questions = [], []
    # An author's explicit route choice (e.g. 改做批量) limits identification to the adapters that declare it.
    route = form.authoring_entry.route
    chosen = {key: adapter for key, adapter in ADAPTERS.items() if route and route in getattr(adapter, 'ENTRY_ROUTES', ())}
    for key, adapter in (chosen or ADAPTERS).items():
        candidate = adapter.identify(form, suggestion)
        if isinstance(candidate, IdentificationQuestion):
            questions.append(candidate)
        elif candidate is not None:
            candidates.append((key, adapter, candidate))
    if len(candidates) == 1 and not questions:
        key, adapter, (form, fields) = candidates[0]
        adapter.check_entry(is_admin=is_admin)
        ws.pop('identification', None)
        if ws.get('materials'):
            ws['materials'] = {slot: value for slot, value in ws['materials'].items() if value['adapter_key'] == key}
        ws.update(fields, adapter_key=key)
        return form, None
    intent = suggestion.get('task_intent') or {}
    question = (IdentificationQuestion('conflicting-intent', '这次你想先完成哪一件事？') if len(candidates) > 1
                else questions[0] if questions else IdentificationQuestion(
                    'understand-work', _understand_question(suggestion, (ws.get('identification') or {}).get('question')),
                    tuple(intent.get('source_quotes') or ()),
                    'workflow' if suggestion.get('batch_plan') or suggestion.get('multi_step') else None))
    chain_question = chain_question or (suggestion.get('multi_step') and not suggestion.get('batch_plan')
                                        and (suggestion.get('material_organization') or {}).get('kind') != 'document_parts')
    ws['identification'] = dict(key=question.key, question=question.question,
                                source_quotes=list(question.source_quotes),
                                entry_hint='workflow' if chain_question else question.entry_hint,
                                **(dict(answer_separately=True) if chain_question and question.key != 'workflow-unsupported' else {}))
    return None, None


_GENERIC_QUESTION = '要处理哪份材料，希望得到什么结果？'
_RESULT_WORDS = dict(checking='逐项检查并列出问题', writing='整理成文字')
_HOW_WORDS = dict(
    material='这份材料是整份读完一次整理，还是按章节逐段整理后再合并',
    document='这份材料是整份读完一次整理，还是按章节逐段整理后再合并',
    table='每行直接按你写的规则检查，还是每行调用另一项已有能力再汇总',
    encounter='只看一份病历，还是一批病历每份处理后再汇总')


def _understand_question(suggestion, previous):
    """Name what was understood and the one thing still missing, instead of repeating one generic line."""
    intent = suggestion.get('task_intent') or {}
    asked = intent.get('clarification_question') or ''
    if asked and asked != _GENERIC_QUESTION:
        return asked
    result = _RESULT_WORDS.get(intent.get('kind'))
    how = _HOW_WORDS.get(suggestion.get('processing'))
    if result and how:
        return f'已看出结果要{result}，还缺一点：{how}？'
    if previous and previous.startswith((_GENERIC_QUESTION, '还缺')):
        return ('还缺：' + ('要处理的是哪类材料（一份文件、一张表格，还是病历）' if not how else how)
                + ('，以及希望得到的结果（逐项检查出问题，还是整理成文字）' if not result else '') + '？请用一两句话补充。')
    return _GENERIC_QUESTION


def _action_available(ws, adapter, action):
    if adapter is None:
        return ws['adapter_key'] is None and action == 'identify'
    return action in getattr(adapter, 'ACTIONS', ())


def _check_capacity(ws):
    if len(json.dumps(ws, ensure_ascii=False).encode()) > 16 * 1024 * 1024:
        raise forms.AuthoringFormError('workspace_capacity_exceeded', 422)


def execute_action(conn, *, root_id, action, request_id, expected_workspace_revision, base, payload,
                   user_id, is_admin):
    workspace.require_workspace_writes()
    if action == 'revision_impact':
        row, ws, adapter = workspace._owned(conn, root_id, user_id)
        workspace._expect(ws, expected_workspace_revision)
        if (not base or payload or (ws['current'] and ws['current'] != base)
                or not hasattr(adapter, 'plan_revision')):
            raise forms.AuthoringFormError('workspace_action_unavailable', 409)
        result = workspace.revision_impact(conn, ws, adapter, base, user_id=user_id, is_admin=is_admin)
        return dict(draft=forms.get_form(conn, form_draft_id=root_id, user_id=user_id, is_admin=is_admin,
                                        advance_workspace=False), result=result)
    if any(action in getattr(adapter, 'READ_ACTIONS', ()) for adapter in ADAPTERS.values()):
        row, ws, adapter = workspace._owned(conn, root_id, user_id)
        if action not in getattr(adapter, 'READ_ACTIONS', ()):
            raise forms.AuthoringFormError('workspace_action_unavailable', 409)
        workspace._expect(ws, expected_workspace_revision)
        if base and (ws['current'] or base) != base:
            raise forms.AuthoringFormError('workspace_attempt_invalid', 409)
        _, result = adapter.perform_action(conn, row, ws, action, payload, base=base,
            request_id=request_id, user_id=user_id, is_admin=is_admin)
        return dict(draft=forms.get_form(conn, form_draft_id=root_id, user_id=user_id, is_admin=is_admin,
                                        advance_workspace=False), result=result)
    row, ws, adapter = workspace._owned(conn, root_id, user_id, lock=True)
    request_hash = digest([action, expected_workspace_revision, base, payload])
    receipts = ws.setdefault('action_receipts', {})
    previous = receipts.get(request_id)
    if previous and request_hash != previous['request_hash']:
        raise forms.AuthoringFormError('workspace_request_conflict', 409)
    if previous and previous.get('complete'):
        result = None
        if ws['workspace_revision'] == previous['revision'] and adapter and hasattr(adapter, 'replay_action'):
            result = adapter.replay_action(conn, row, ws, action, payload, user_id=user_id, is_admin=is_admin)
        return dict(draft=forms.get_form(conn, form_draft_id=root_id, user_id=user_id, is_admin=is_admin), result=result)
    workspace._expect(ws, expected_workspace_revision)
    invalid_identify = adapter is None and (base is not None or (
        payload and (set(payload) != {'answer'} or not isinstance(payload['answer'], str))))
    if not _action_available(ws, adapter, action) or invalid_identify:
        raise forms.AuthoringFormError('workspace_action_unavailable', 409)
    if base and (ws['current'] or base) != base:
        raise forms.AuthoringFormError('workspace_attempt_invalid', 409)
    now = datetime.now(timezone.utc)
    if previous and datetime.fromisoformat(previous['expires_at']) > now:
        raise forms.AuthoringFormError('workspace_action_pending', 409)
    answer = payload.get('answer') if adapter is None else None
    if answer is not None:
        _record_chain_answer(ws, answer)
    token = str(uuid4())
    reservation = dict(request_hash=request_hash, token=token, expires_at=(now + timedelta(minutes=10)).isoformat())
    receipts[request_id] = reservation
    if answer is not None:
        _check_capacity(ws)
    # Keep the author's input even when route resolution fails before the model runs.
    workspace._write(conn, row, ws)
    conn.commit()
    try:
        if adapter:
            form, result = adapter.perform_action(conn, row, ws, action, payload, base=base,
                request_id=request_id, user_id=user_id, is_admin=is_admin)
        else:
            form, result = _identify(conn, row, ws, user_id=user_id, is_admin=is_admin)
        live, saved, _ = workspace._owned(conn, root_id, user_id, lock=True)
        workspace._expect(saved, expected_workspace_revision)
        if (saved['action_receipts'].get(request_id) != reservation or live['form_json'] != row['form_json']
                or saved.get('chain_answers') != ws.get('chain_answers')):
            raise forms.AuthoringFormError('workspace_action_changed', 409)
        validate = getattr(adapter, 'validate_action', None)
        if validate:
            validate(conn, ws, user_id=user_id, is_admin=is_admin)
        revision = expected_workspace_revision + 1
        ws['action_receipts'] = saved['action_receipts']
        ws['action_receipts'][request_id] = dict(request_hash=request_hash, complete=True, revision=revision)
        ws.update(workspace_revision=revision, active_attempt_key=None)
        _check_capacity(ws)
        if form is not None:
            forms.validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
        workspace._write(conn, live, ws, form=form)
        conn.commit()
    except Exception:
        conn.rollback()
        live, saved, _ = workspace._owned(conn, root_id, user_id, lock=True)
        if saved.get('action_receipts', {}).get(request_id) == reservation:
            saved['action_receipts'].pop(request_id)
            workspace._write(conn, live, saved)
        conn.commit()
        raise
    return dict(draft=forms.get_form(conn, form_draft_id=root_id, user_id=user_id, is_admin=is_admin), result=result)
