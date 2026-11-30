"""Author-confirmed fixed workflows on the existing V2 runtime."""
from copy import deepcopy
import json
import re
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from app.core.database import fetch_one, loads_json
from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import document_section_organize as sections, workspace_material_binding as bindings
from app.services import skill_reference_scope_service as references
from app.services import workspace_workflow_chain as chains
from app.services import workspace_workflow_material as materials
from app.services.authoring_form_service import AuthoringFormError
from app.services.authoring_workspace_core import IdentificationQuestion, result_units

KEY = 'fixed-workflow'
WORKSPACE_CONTRACT_VARIANTS = ('encounter_batch', 'document_parts', 'step_chain', 'table_batch')
CHAIN_PROFILE = chains.PROFILE_V1
CHAIN_STEPS = ('step_1', 'step_2')  # version 1 nodes; version 2 adds up to chains.MAX_CHAIN_STEPS
BASIS_SEPARATOR = '｜'
REVIEW_ON_PUBLISH = True
REIDENTIFY_AFTER_DESCRIPTION_EDIT = True
ACTIONS = ('confirm_workflow_requirements', 'confirm_workflow_material', 'change_workflow_step',
           'cancel_workflow_step_change', 'refresh_review_eligibility')
READ_ACTIONS = ('inspect_workflow_material', 'available_workflow_record_steps', 'available_workflow_table_steps',
                'inspect_workflow_table', 'preview_workflow_table')
# Summary sentence the understanding call offers when the author named none.
DEFAULT_TABLE_SUMMARY = '汇总每组结论、问题和出处，需人工和没查成的单列。'
CHAIN_PRIVATE_ONLY = '目前串联只支持在这里新写的步骤。已发布技能可在表格批量或病历批量里逐份调用。'
_PUBLISHED_CHAIN_STEP = re.compile(
    r'(?<!不)(?<!无需)(?<!不要)(?<!禁止)(?:串联|调用|复用|运行|使用|用|把|将)'
    r'\s*(?:已有的|现有的)?已发布[^。；！？\n]{0,24}技能'
)


def check_entry(*, is_admin):
    pass


def retry_marked_feedback(feedback):
    return bool(feedback.get('marks') and not feedback.get('changes') and not feedback.get('reference_delta'))


def retires_form(form, *, assist=None):
    # Old multi-step and batch drafts (mode='workflow', with or without a batch
    # plan) are read-only: this adapter owns batch, per-part and chained work now.
    if form.get('mode') == 'workflow':
        return True
    return (form.get('mode') == 'ability' and form.get('processing') == 'document'
            and not (form.get('authoring_questions') or form.get('decision') or form.get('operation'))
            and form.get('body') is None)


def editable_form(form):
    if (not isinstance(form, AuthoringFormInput) or not form.authoring_entry
            or form.authoring_questions or form.operation or form.decision or form.body is not None):
        raise AuthoringFormError('workspace_entry_unsupported')
    return AuthoringFormInput(name=form.name, basis_file_ids=form.basis_file_ids, assets=form.assets,
        authoring_entry=AuthoringEntry(original_text=form.authoring_entry.original_text))


def _step_quotes(chain, text, material_spans):
    """Exclude only quotes that belong wholly to a clarification of the material."""
    quotes = [(item or {}).get('quote') or '' for item in chain.get('steps') or []]
    return [quote for quote in quotes if not quote.strip() or text.count(quote) != 1
            or not any(left <= text.index(quote) and text.index(quote) + len(quote) <= right
                       for left, right in material_spans)]


def _chain_steps(text, quotes):
    """Accept only verbatim, ordered and non-overlapping step quotes.

    Each step then owns the author's words up to the next step, so a clause
    the proposal left out of a quote is never dropped from the requirements.
    """
    starts, end = [], 0
    for quote in quotes:
        if not quote.strip() or text.count(quote) != 1 or text.index(quote) < end:
            return None
        starts.append(text.index(quote))
        end = starts[-1] + len(quote)
    bounds = [0, *starts[1:], len(text)]
    return [text[left:right].strip() for left, right in zip(bounds, bounds[1:])]


_SENTENCE_END = '。！？!?；;\n'
# The second step must name what it takes from the first; a bare writing order does not.
_HANDOFF = re.compile(r'据此|依此|以此|由此|基于此|在此基础上|第一步|上一步|前一步|上述|以上|前面|上面|刚才|'
                      r'(?:根据|依据|基于|按照|参照|利用|使用|拿|把|将|用)(?:这些|这份|该|其|整理|提取|得到)')
# One main file is read by the first step; several materials are a different job.
_DOCS = r'(?:资料|材料|文件|文档|说明书|病历|报告|PDF|pdf)'
_SEVERAL = re.compile(r'(?:[两二三四五六七八九十几多数]|[2-9]|\d{2,})\s*(?:份|[个篇本]' + _DOCS + r')|逐份|每份|各份|这些' + _DOCS)
# A source-selection clause ends at the material noun phrase. A trailing
# instruction stays eligible for step confirmation or an omission question.
_MATERIAL_ANSWER = re.compile(
    r'(?:(?:请)?(?:这次)?(?:就)?(?:用|使用|选)|(?:主)?(?:材料|资料|文件|来源)(?:就)?(?:是|为))'
    r'\s*(?:(?:我(?:们)?|你(?:们)?|您)的?)?'
    r'(?:刚才|上面|前面|之前)?(?:已经|已)?(?:选中|选|上传)?的?'
    r'(?:这|那)?一?[份篇本个]?' + _DOCS
)


# A sentence that opens with one of these is a further action, not a detail of a step.
_NEXT_ACTION = re.compile(r'^(?:最后|然后|接着|之后|随后|再|并且|另外|同时|还要|还需|此外|完成后|第[一二三四五六七八九十\d]+步)')


def _sentences(text, start=0):
    for index in range(start, len(text)):
        if text[index] in _SENTENCE_END or index == len(text) - 1:
            yield start, index + 1
            start = index + 1


def _material_answer_spans(text, answer_start):
    if answer_start is None:
        return []
    return [(left, right) for left, right in _sentences(text, answer_start)
            if _MATERIAL_ANSWER.fullmatch(text[left:right].strip().rstrip(_SENTENCE_END))]


def _uncovered(text, quotes, material_spans):
    """Whole sentences of the author's words that no step quote arranges.

    Anything after the last step is a further action. Between or before the
    steps, an unquoted sentence stays with its step (the model may drop a
    detail) unless it opens like a next action. Material clarifications are
    already accounted for, even if the model did not quote them.
    """
    spans = []
    for quote in quotes:
        start = text.index(quote)
        spans.append((start, start + len(quote)))
    covered = [False] * len(text)
    for left, right in spans:
        covered[left:right] = [True] * (right - left)
    last_end = spans[-1][1]
    missing = []
    for left, right in _sentences(text):
        body = text[left:right].strip()
        content = [i for i in range(left, right) if not text[i].isspace() and text[i] not in _SENTENCE_END + '，,、：:']
        if (not body or not content or any(covered[i] for i in content)
                or body.rstrip(_SENTENCE_END).endswith(('：', ':'))
                or any(start <= content[0] and right <= stop for start, stop in material_spans)):
            continue
        if content[0] >= last_end or _NEXT_ACTION.match(body):
            missing.append(body)
    return missing


def _answer_quote(reference, answers):
    reference = reference or {}
    index, quote = reference.get('answer_index'), reference.get('quote')
    if (type(index) is int and 0 <= index < len(answers)
            and quote and quote.strip() and answers[index]['answer'].count(quote) == 1):
        return answers[index], quote
    return None


def _has_handoff(steps, index, proposed, answers):
    current = steps[index]
    previous_title = chains.title(index - 1)
    if (_HANDOFF.search(current)
            or re.search(r'(?:根据|依据|基于|按照|参照|利用|使用|拿|把|将|用)\s*'
                         + re.escape(previous_title), current)):
        return True
    shared = proposed.get('previous_result_quote')
    if shared and shared.strip() and shared in steps[index - 1] and shared in current:
        return True
    cited = _answer_quote(proposed.get('handoff_answer'), answers)
    return bool(cited and cited[0]['key'] == 'chain-steps' and cited[0].get('step_index') == index)


def _chain_question(text, steps, quotes, material_spans, proposed, answers):
    """The host's own checks; a model that leaves unsupported_reason empty does not skip them."""
    if missing := _uncovered(text, quotes, material_spans):
        return IdentificationQuestion('workflow-unsupported',
            '原话中“' + missing[0] + f'”没有安排进任何一步。现在可以按先后串联 2 至 {chains.MAX_CHAIN_STEPS} 步：'
            '第一步读一份主资料，之后每一步只依据上一步核对过的结果再做；发送、写回外部系统等动作做不到。'
            '请说明这句属于哪一步，或删去做不到的要求。')
    if _SEVERAL.search(text):
        return IdentificationQuestion('workflow-unsupported',
            '原话要处理多份资料，但串联的第一步一次只读一份主资料。请改成处理一份资料，或分别运行。')
    for index in range(1, len(steps)):
        if not _has_handoff(steps, index, proposed.get(quotes[index], {}), answers):
            return IdentificationQuestion('chain-steps',
                f'{chains.title(index)}要拿{chains.title(index - 1)}交出的什么结果来做？'
                '如果只是同一篇文章的写作顺序，请直接写成一段要求。', step_index=index)
    return None


def _clarified_deliverables(steps, chain, answers):
    missing = []
    for requirement in chain.get('additional_deliverables') or ():
        cited = _answer_quote(requirement, answers)
        if not cited:
            continue
        _, quote = cited
        index = requirement.get('step_index')
        if type(index) is int and 0 <= index < len(steps):
            if quote not in steps[index]:
                steps[index] += '\n' + quote
        elif quote not in missing:
            missing.append(quote)
    return missing


def _repeated_chain_question(question, answers):
    last = answers[-2:]
    return len(last) == 2 and all(
        (entry['key'], entry.get('step_index'), entry['question']) ==
        (question.key, question.step_index, question.question) for entry in last)


def _identify_chain(form, suggestion, chain):
    text = form.authoring_entry.original_text
    if _PUBLISHED_CHAIN_STEP.search(text):
        return IdentificationQuestion('workflow-unsupported', CHAIN_PRIVATE_ONLY)
    if chain.get('unsupported_reason'):
        return IdentificationQuestion('workflow-unsupported', chain['unsupported_reason'])
    answers = suggestion.get('clarification_answers') or ()
    material_spans = _material_answer_spans(text, suggestion.get('clarification_answer_start'))
    quotes = _step_quotes(chain, text, material_spans)
    steps = _chain_steps(text, quotes) if quotes else None
    proposed = {item['quote']: item for item in chain.get('steps') or [] if item}
    question = None
    if not steps or len(steps) < 2:
        question = IdentificationQuestion('chain-steps',
            '请按先后写清每一步：第一步读什么、交出什么，下一步拿这份结果做什么？')
    elif len(steps) > chains.MAX_CHAIN_STEPS:
        return IdentificationQuestion('workflow-unsupported',
            f'现在可以按先后串联 2 至 {chains.MAX_CHAIN_STEPS} 步：第一步读一份主资料，之后每一步依据上一步的结果再做。'
            f'请把要求合并成不超过 {chains.MAX_CHAIN_STEPS} 步。')
    else:
        question = _chain_question(text, steps, quotes, material_spans, proposed, answers)
    missing = _clarified_deliverables(steps or [], chain, answers)
    if missing and (not question or question.key == 'chain-steps'):
        question = IdentificationQuestion('chain-steps', f'补充要求“{missing[0]}”还没有安排。它应由哪一步交出？')
    if question and (question.key != 'chain-steps' or not _repeated_chain_question(question, answers)):
        return question
    seed_steps = steps or []
    draft = dict(kind=materials.CHAIN, steps=[dict(text=step) for step in
                                            [*seed_steps, *[''] * max(0, 2 - len(seed_steps))]])
    if question:
        draft.update(manual_steps=True, confirmation_note=question.question)
    return editable_form(form.model_copy(update={'name': suggestion.get('name') or form.name})), dict(adapter_draft=draft)


ENTRY_ROUTES = ('batch', 'table')


def _chose_record_batch(form, suggestion):
    return bool(form.authoring_entry and form.authoring_entry.route == 'batch'
                and suggestion.get('processing') == 'encounter' and not suggestion.get('multi_step'))


def identify(form, suggestion):
    organization = suggestion.get('material_organization') or {}
    plan = suggestion.get('batch_plan') or {}
    chain = suggestion.get('step_chain') or {}
    if suggestion.get('multi_step') and not plan and organization.get('kind') != materials.SECTIONS:
        if not chain and not _PUBLISHED_CHAIN_STEP.search(form.authoring_entry.original_text):
            return None
        return _identify_chain(form, suggestion, chain)
    # The "按文档逐段整理" processing choice is itself the per-part organization; a
    # one_file label beside it only says there is one document, not "read it whole".
    by_processing = (suggestion.get('processing') == 'document'
                     and organization.get('kind') in (None, 'one_file'))
    if (organization.get('kind') == materials.SECTIONS or by_processing) and not plan and not suggestion.get('multi_step'):
        text = form.authoring_entry.original_text
        if not by_processing and (not organization.get('quote') or text.count(organization['quote']) != 1):
            return None
        try:
            columns = sections.columns_from_text(text)
        except ValueError:
            columns = []
        draft = dict(kind=materials.SECTIONS, suggested_columns=columns)
    elif not plan and _chose_record_batch(form, suggestion):
        # 改做批量 on a record: a description of one record ("检查这一份病历") is the
        # per-record job, and only the missing summary is asked.
        return IdentificationQuestion('record-batch-requirements', '全部病历处理完后，希望看到什么汇总？')
    elif plan.get('object_kind') == 'table':
        if plan.get('unsupported_reason'):
            return IdentificationQuestion('workflow-unsupported', plan['unsupported_reason'])
        text = form.authoring_entry.original_text
        summary = plan.get('summary_requirement') or ''
        grouping = plan.get('grouping') if plan.get('grouping') in ('row', 'group') else ''
        draft = dict(kind=materials.TABLE, grouping=grouping,
                     summary=summary if summary.strip() and text.count(summary) == 1 else DEFAULT_TABLE_SUMMARY)
    elif plan.get('object_kind') == 'encounter':
        if plan.get('unsupported_reason'):
            return IdentificationQuestion('workflow-unsupported', plan['unsupported_reason'])
        text = form.authoring_entry.original_text
        focus, summary = plan.get('child_query'), plan.get('summary_requirement')
        located = [bool(quote) and text.count(quote) == 1 for quote in (focus, summary)]
        if located == [True, False]:
            return IdentificationQuestion('record-batch-requirements', '全部病历处理完后，希望看到什么汇总？')
        if not all(located):
            return IdentificationQuestion('record-batch-requirements', '每份病历要做什么？全部处理后希望看到什么汇总？')
        draft = dict(kind=materials.RECORDS, focus=focus, summary=summary)
    else:
        return None
    return editable_form(form.model_copy(update={'name': suggestion.get('name') or form.name})), dict(adapter_draft=draft)


def _open(conn, kind, payload, user_id, table_settings=None):
    try:
        if kind == materials.SECTIONS and set(payload) in ({'file_id'}, {'file_id', 'item_keys'}):
            kwargs = {'item_keys': payload['item_keys']} if 'item_keys' in payload else {}
            return materials.section_selection(conn, payload['file_id'], user_id=user_id, **kwargs)
        if kind == materials.RECORDS and set(payload) == {'encounters'}:
            return materials.record_selection(conn, payload['encounters'], user_id=user_id)
        if kind == materials.CHAIN and set(payload) == {'file_id'}:
            return materials.chain_selection(conn, payload['file_id'], user_id=user_id)
        if kind == materials.TABLE and set(payload) == {'file_id', 'mapping'} and table_settings:
            return materials.table_selection(conn, payload['file_id'], payload['mapping'], user_id=user_id,
                                             policy=table_settings['policy'], grouping=table_settings['grouping'])
    except AuthoringFormError:
        raise
    except ValueError as exc:
        if str(exc) == 'workspace_workflow_table_size':
            raise AuthoringFormError('workspace_workflow_table_size', 422) from exc
        raise AuthoringFormError('workspace_material_unavailable', 409) from exc
    except (HTTPException, OSError, TypeError, KeyError) as exc:
        raise AuthoringFormError('workspace_material_unavailable', 409) from exc
    raise AuthoringFormError('workspace_material_invalid', 422)


def _selection_view(selection):
    objects = selection['objects']
    if selection['kind'] == materials.SECTIONS:
        entries = [dict(item_key=obj['item_key'], pages=obj['pages'], section_path=obj['section_path'], gaps=obj['gaps'])
                   for obj in objects]
        gaps = [dict(page_no=gap['page_no'], notice=gap['notice']) for gap in selection.get('page_gaps', [])]
    elif selection['kind'] == materials.CHAIN:
        entries, gaps = [dict(position=1)], []
    elif selection['kind'] == materials.TABLE:
        entries = [dict(position=index, item_key=obj['item_key'], rows=obj['row_indices'])
                   for index, obj in enumerate(objects, 1)]
        gaps = []
    else:
        entries = [dict(position=index) for index, _ in enumerate(objects, 1)]
        gaps = []
    return dict(objects=entries, page_gaps=gaps, selection_digest=references.digest(selection),
                original_object_count=selection.get('original_object_count', len(objects)))


def _record_step(conn, skill_id, version_id, user_id):
    from app.services.encounter_skill_run_launch import eligible_child
    from app.services.encounter_batch_workflow import fixed_batch_definition
    try:
        step = eligible_child(conn, skill_id=skill_id, version_id=version_id, user_id=user_id)
        graph = fixed_batch_definition(step)
    except (ValueError, HTTPException) as exc:
        raise AuthoringFormError('workspace_workflow_step_unavailable', 409) from exc
    mapping = graph['nodes'][1]['config']['body']['nodes'][0]['config']['input_mapping']
    return step, graph, any(ref['scope'] == 'node' for ref in mapping.values())


def _columns(labels):
    if (not isinstance(labels, list) or not 1 <= len(labels) <= 20
            or any(not isinstance(label, str) or not label.strip() or len(label) > 40 for label in labels)
            or len({label.strip() for label in labels}) != len(labels)):
        raise AuthoringFormError('workspace_shape_invalid', 422)
    return [label.strip() for label in labels]


def _chain_requirements(drafted, chosen, *, manual=False):
    """Freeze the author's private reader and the private writers that follow it."""
    if (not isinstance(chosen, list) or not 2 <= len(chosen) <= chains.MAX_CHAIN_STEPS
            or (not manual and len(chosen) != len(drafted))):
        raise AuthoringFormError('workspace_shape_invalid', 422)
    steps = []
    for index, choice in enumerate(chosen):
        if isinstance(choice, dict) and choice.get('source') == 'published':
            raise AuthoringFormError('workspace_chain_published_step_unsupported', 422,
                                     detail={'message': CHAIN_PRIVATE_ONLY})
        expected = {'source', 'columns'} if index == 0 else {'source'}
        if manual:
            expected.add('text')
        if not isinstance(choice, dict) or set(choice) != expected or choice['source'] != 'private':
            raise AuthoringFormError('workspace_shape_invalid', 422)
        text = choice['text'] if manual else drafted[index]['text']
        if manual and (not isinstance(text, str) or not text.strip() or len(text) > 16000 or '\x00' in text):
            raise AuthoringFormError('workspace_shape_invalid', 422)
        if manual and _PUBLISHED_CHAIN_STEP.search(text):
            raise AuthoringFormError('workspace_chain_published_step_unsupported', 422,
                                     detail={'message': CHAIN_PRIVATE_ONLY})
        step = dict(text=text.strip(), source='private')
        if index == 0:
            step.update(role=chains.READER, columns=_columns(choice['columns']), input_key=chains.FILE_FIELD)
        else:
            step.update(role=chains.WRITER, input_key=chains.HANDOFF_FIELD)
        steps.append(step)
    return dict(version=2, steps=steps)


def _table_step(conn, ws, skill_id, version_id, user_id):
    """One exact published reviewer the table batch shell can run, freeze, seal and summarise."""
    from app.services import workflow_published_step as published
    from app.services.authoring_workspace_table import policy_for

    step = published.admit(conn, root_id=ws['root_id'], skill_id=skill_id, version_id=version_id, user_id=user_id,
                           accepts=published.TEXT, extra=published.table_batch_eligible)
    return dict(step, policy=policy_for(step['row']))


def _step_change(draft, previous):
    """A pending pin change applies only to the exact base result and feedback it was made against."""
    change = draft.get('step_changes')
    if not change or draft.get('step_base') != dict(version_id=previous['version_id'], run_id=previous['run_id']):
        return None
    return change


def _table_settings(conn, ws):
    """The column contract a table is chosen under now: the current Version's (or the first
    draft's before any trial), replaced by a pending reviewer change."""
    draft = ws.get('adapter_draft') or {}
    if draft.get('kind') != materials.TABLE:
        return None
    requirements = (_previous_requirements(conn, ws['current'])[1] if ws.get('current')
                    else draft.get('requirements') or {})
    if not requirements:
        return None
    change = draft.get('step_changes') if draft.get('step_base') == ws.get('current') else None
    settings = dict(policy=requirements.get('policy'), grouping=requirements['grouping'])
    if change:
        settings.update(policy=change['policy'], grouping=change['grouping'])
    return settings


def _previous_requirements(conn, previous):
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (previous['version_id'],))
    declared = bindings.declaration(version) or {}
    return declared.get('kind'), deepcopy(declared.get('requirements') or {})


def perform_action(conn, row, ws, action, payload, *, base, request_id, user_id, is_admin):
    draft = ws.get('adapter_draft') or {}
    kind = draft.get('kind')
    if action == 'available_workflow_table_steps':
        if kind != materials.TABLE or payload:
            raise AuthoringFormError('workspace_action_unavailable', 409)
        from app.services import workflow_published_step as published
        from app.services.authoring_workspace_table import policy_for
        from app.schemas.authoring_form import parse_form

        options = [dict(published.public(step), policy=policy_for(step['row']))
                   for step in published.candidates(conn, root_id=ws['root_id'], user_id=user_id,
                                                   accepts=published.TEXT, extra=published.table_batch_eligible)]
        text = parse_form(row['form_json']).authoring_entry.original_text
        return None, dict(options=options, preselected=published.preselect(options, text))
    if action == 'inspect_workflow_table':
        from pathlib import Path
        from app.services.table_review_entry_service import file_path, inspect_table

        if (kind != materials.TABLE or not set(payload) <= {'file_id', 'sheet'} or not isinstance(payload.get('file_id'), str)
                or not isinstance(payload.get('sheet', ''), (str, type(None)))):
            raise AuthoringFormError('workspace_action_unavailable', 409)
        try:
            return None, inspect_table(Path(file_path(conn, payload['file_id'], user_id, is_admin)), payload.get('sheet'))
        except (OSError, ValueError, HTTPException) as exc:
            raise AuthoringFormError('workspace_material_unreadable', 422) from exc
    if action == 'preview_workflow_table':
        settings = _table_settings(conn, ws)
        if kind != materials.TABLE or set(payload) != {'file_id', 'mapping'} or not settings:
            raise AuthoringFormError('workspace_action_unavailable', 409)
        try:
            _, material = materials.table_material(conn, payload['file_id'], payload['mapping'], user_id=user_id, **settings)
        except AuthoringFormError:
            raise
        except (HTTPException, ValueError, OSError, TypeError, KeyError) as exc:
            raise AuthoringFormError('workspace_material_unavailable', 409) from exc
        from app.services.table_review_service import digest as table_digest
        # The same preview the table entry shows: counts and each group's original rows.
        preview = dict(ready=True, material_hash=table_digest(material), counts=material['structure_preview'], samples=[
            dict(rows=obj['row_indices'], object_rows=obj['rows'], gaps=obj.get('gaps') or [],
                 fields={'分组键': obj.get('group_key') or ''}, group_unknown=bool(obj.get('group_unknown')))
            for obj in material['objects']])
        size = len(material['objects'])
        if not 1 <= size <= materials.TABLE_TRIAL_MAX:
            preview.update(ready=False, notice=f'试用表格请只含 1 至 {materials.TABLE_TRIAL_MAX} 组（这份表有 {size} 组），正式运行最多 300 组。')
        else:
            preview['selection_digest'] = _selection_view(_open(conn, kind, payload, user_id, table_settings=settings))['selection_digest']
        return None, preview
    if action in ('change_workflow_step', 'cancel_workflow_step_change', 'refresh_review_eligibility'):
        return _revision_action(conn, ws, draft, kind, action, payload, base=base, user_id=user_id)
    if action == 'available_workflow_record_steps':
        if kind != materials.RECORDS or payload:
            raise AuthoringFormError('workspace_action_unavailable', 409)
        from app.services.workflow_service import list_available_skills_for_workflow

        options = []
        for item in list_available_skills_for_workflow(conn, scope='user', user_id=user_id):
            if item['runtime_mode'] != 'deep_agent':
                continue
            try:
                step, _, accepts_focus = _record_step(conn, item['skill_id'], item['latest_published_version_id'], user_id)
            except AuthoringFormError:
                continue
            options.append(dict(skill_id=step['skill_id'], version_id=step['skill_version_id'],
                                label=item['skill_name'], accepts_focus=accepts_focus))
        return None, options
    if action == 'confirm_workflow_requirements':
        if ws.get('current'):
            raise AuthoringFormError('workspace_use_feedback', 409)
        if kind == materials.SECTIONS and set(payload) == {'columns'}:
            try:
                columns = sections.declared_columns({'authoring_meta_json': {'document_batch_intent': payload}})
            except ValueError as exc:
                raise AuthoringFormError('workspace_shape_invalid', 422) from exc
            draft['requirements'] = dict(columns=columns)
        elif (kind == materials.CHAIN and set(payload) == {'first_columns'} and len(draft['steps']) == 2
              and not draft.get('manual_steps')):
            # Two private steps keep the version 1 declaration, so the composition stays the same.
            first, second = draft['steps']
            draft['requirements'] = dict(steps=[dict(text=first['text'], columns=_columns(payload['first_columns'])),
                                                dict(text=second['text'])])
        elif kind == materials.CHAIN and set(payload) == {'steps'}:
            draft['requirements'] = _chain_requirements(draft['steps'], payload['steps'],
                                                        manual=bool(draft.get('manual_steps')))
            if draft.get('manual_steps'):
                draft['steps'] = [dict(text=step['text']) for step in draft['requirements']['steps']]
                draft.pop('confirmation_note', None)
        elif kind == materials.TABLE and set(payload) == {'skill_id', 'version_id', 'grouping', 'summary'}:
            grouping, summary = payload['grouping'], payload['summary']
            if (grouping not in ('row', 'group') or not isinstance(summary, str) or not summary.strip()
                    or len(summary) > 16000):
                raise AuthoringFormError('workspace_shape_invalid', 422)
            step = _table_step(conn, ws, payload['skill_id'], payload['version_id'], user_id)
            if step['policy'] and step['policy']['grouping'] != grouping:
                raise AuthoringFormError('workspace_workflow_grouping_mismatch', 422)
            draft['requirements'] = dict(skill_id=step['skill_id'], version_id=step['version_id'],
                input_key=step['input_key'], grouping=grouping, summary=summary.strip(), policy=step['policy'])
        elif kind == materials.RECORDS and set(payload) in (
                {'skill_id', 'version_id', 'summary_kind'}, {'skill_id', 'version_id', 'summary_kind', 'use_saved_scope'}):
            if payload['summary_kind'] != 'coverage':
                raise AuthoringFormError('workspace_workflow_summary_unsupported', 422)
            step, _, accepts_focus = _record_step(conn, payload['skill_id'], payload['version_id'], user_id)
            if not accepts_focus and payload.get('use_saved_scope') is not True:
                raise AuthoringFormError('workspace_workflow_step_needs_focus_input', 422)
            draft['requirements'] = dict(skill_id=step['skill_id'], version_id=step['skill_version_id'],
                                         focus=draft['focus'] if accepts_focus else '', summary=draft['summary'])
        else:
            raise AuthoringFormError('workspace_shape_invalid', 422)
        return None, None
    selection_args = {key: value for key, value in payload.items()
                      if key not in ('slot', 'selection_digest', 'confirm_attachment_roles')}
    selection = _open(conn, kind, selection_args, user_id, table_settings=_table_settings(conn, ws))
    view = _selection_view(selection)
    if action == 'inspect_workflow_material':
        return None, view
    slot = payload.get('slot')
    if (action != 'confirm_workflow_material' or slot not in ('primary', 'secondary')
            or view['selection_digest'] != payload.get('selection_digest')):
        raise AuthoringFormError('workspace_material_changed', 409)
    if kind in (materials.SECTIONS, materials.CHAIN, materials.TABLE) and slot == 'primary' and not ws.get('current'):
        from app.schemas.authoring_form import parse_form

        attachments = _attachments(parse_form(row['form_json']))
        if attachments:
            if payload.get('confirm_attachment_roles') is not True:
                raise AuthoringFormError('workspace_workflow_attachment_roles_required', 409)
            # One main PDF is delivered. The remaining originals stay in the draft.
            draft['attachment_roles'] = references.digest([attachments, view['selection_digest']])
    saved = ws.setdefault('adapter_materials', {})
    selection_id = next((key for key, value in saved.items() if selection == value), request_id)
    ref = dict(adapter_key=KEY, material_id=selection_id, material_revision=view['selection_digest'])
    saved[selection_id] = selection
    ws['materials'][slot] = ref
    return None, ref


def _revision_action(conn, ws, draft, kind, action, payload, *, base, user_id):
    from app.services import authoring_workspace_service as workspace

    current = ws.get('current')
    if not current or base != current:
        raise AuthoringFormError('workspace_action_unavailable', 409)
    attempt = workspace._attempt_for_run(ws, current['run_id'])
    if action == 'refresh_review_eligibility':
        # The summary confirmation happens outside the workspace; review owners recheck it on submit.
        if payload:
            raise AuthoringFormError('workspace_shape_invalid', 422)
        ws['review_eligible'] = bool(attempt.get('execution_scope') != 'partial' and assess_review(
            conn, attempt['skill_id'], attempt['version_id'], attempt['run_id']))
        return None, dict(review_eligible=ws['review_eligible'])
    if action == 'cancel_workflow_step_change':
        if kind not in (materials.TABLE, materials.RECORDS):
            raise AuthoringFormError('workspace_action_unavailable', 409)
        for key in ('step_changes', 'step_base', 'step_previous'):
            draft.pop(key, None)
        return None, None
    declared_kind, requirements = _previous_requirements(conn, attempt)
    if declared_kind not in (materials.TABLE, materials.RECORDS) or set(payload) != {'skill_id', 'version_id'}:
        raise AuthoringFormError('workspace_shape_invalid', 422)
    if declared_kind == materials.TABLE:
        step = _table_step(conn, ws, payload['skill_id'], payload['version_id'], user_id)
        # A reviewer with its own column contract brings its grouping; the table is then chosen again.
        grouping = step['policy']['grouping'] if step['policy'] else requirements['grouping']
        change = dict(skill_id=step['skill_id'], version_id=step['version_id'], input_key=step['input_key'],
                      policy=step['policy'], grouping=grouping)
        if (step['policy'], grouping) != (requirements.get('policy'), requirements['grouping']):
            ws['materials'].pop('primary', None)
    else:
        step, _, accepts_focus = _record_step(conn, payload['skill_id'], payload['version_id'], user_id)
        if requirements.get('focus') and not accepts_focus:
            raise AuthoringFormError('workspace_workflow_step_needs_focus_input', 422)
        change = dict(skill_id=step['skill_id'], version_id=step['skill_version_id'])
    if (change['skill_id'], change['version_id']) == (requirements['skill_id'], requirements['version_id']):
        raise AuthoringFormError('workspace_workflow_step_unchanged', 409)
    draft.update(step_changes=change, step_base=dict(current),
                 step_previous=dict(policy=requirements.get('policy'), grouping=requirements.get('grouping')))
    ws['adapter_draft'] = draft
    return None, None


def finish_attempt(ws, attempt):
    """A started revision consumed its pin change; the next one is chosen again."""
    draft = ws.get('adapter_draft') or {}
    for key in ('step_changes', 'step_base', 'step_previous'):
        draft.pop(key, None)


def revision_material(ws, previous):
    """The table a revision runs on: a changed column contract or a newly chosen table replaces the old one."""
    draft = ws.get('adapter_draft') or {}
    change = _step_change(draft, previous)
    if change and 'policy' in change:
        primary = ws['materials'].get('primary')
        before = draft.get('step_previous') or {}
        if ((change['policy'], change['grouping']) != (before.get('policy'), before.get('grouping'))
                or (primary and primary != previous['material'])):
            return primary
    return previous['material']


def _check_table_material(ws, material, requirements):
    """The revision's table was confirmed under the same column contract and grouping as its reviewer."""
    saved = (ws.get('adapter_materials') or {}).get((material or {}).get('material_id'))
    if (not saved or saved.get('kind') != materials.TABLE
            or (saved.get('policy'), saved.get('grouping')) != (requirements.get('policy'), requirements['grouping'])):
        raise AuthoringFormError('workspace_workflow_table_reselect', 409)


def project_workspace(conn, row, ws, *, user_id, is_admin):
    view = deepcopy(ws.get('adapter_draft') or {})
    view['materials'] = {}
    if view.get('kind') == materials.SECTIONS and 'requirements' in view:
        view['confirmed_columns'] = view['requirements']['columns']
    pinned = view.get('requirements') or {}
    if ws.get('current') and view.get('kind') in (materials.TABLE, materials.RECORDS):
        # After a revision the exact current Version, not the first draft, names the step.
        pinned = _previous_requirements(conn, ws['current'])[1]
        view['current_requirements'] = pinned
    if view.get('kind') in (materials.TABLE, materials.RECORDS) and pinned.get('skill_id'):
        newer = fetch_one(conn, '''SELECT s.skill_name, v.skill_version_id, v.version_label FROM skills s
            JOIN skill_versions v USING(skill_id) WHERE s.skill_id=%s AND v.is_published=1''', (pinned['skill_id'],))
        view['pinned_step'] = dict(label=(newer or {}).get('skill_name') or '',
            newer_version_label=(newer['version_label'] or '新版本') if newer and str(newer['skill_version_id']) != pinned['version_id'] else None)
    if view.get('kind') == materials.TABLE:
        view['table_trial_max'] = materials.TABLE_TRIAL_MAX
        view['table_settings'] = _table_settings(conn, ws)
        view.pop('step_previous', None)
    for slot, ref in ws['materials'].items():
        try:
            selection = _selection(conn, ws, ref, user_id)
        except AuthoringFormError:
            continue
        view['materials'][slot] = _selection_view(selection)
    return view


def _selection(conn, ws, ref, user_id):
    saved = (ws.get('adapter_materials') or {}).get(ref.get('material_id'))
    if ref.get('adapter_key') != KEY or not saved or references.digest(saved) != ref.get('material_revision'):
        raise AuthoringFormError('workspace_material_changed', 409)
    try:
        return materials.launch_selection(conn, saved, user_id=user_id)
    except (HTTPException, ValueError, OSError, TypeError, KeyError) as exc:
        raise AuthoringFormError('workspace_material_changed', 409) from exc


def resolve_workspace_material(conn, ws, material, *, user_id):
    _selection(conn, ws, material, user_id)
    return dict(adapter_key=KEY, material_id=material['material_id'], material_revision=material['material_revision'])


def _source(form, kind, requirements):
    return dict(generations=[], workspace_material=dict(adapter=KEY, kind=kind,
        requirements=requirements, author_hash=references.digest(form.authoring_entry.original_text)))


def _attachments(form):
    return [[asset.file_id, asset.role] for asset in form.assets] + [
        [file_id, 'reference'] for file_id in form.basis_file_ids]


def restore_draft_attachments(form, previous):
    return form.model_copy(update={'assets': previous.assets, 'basis_file_ids': previous.basis_file_ids})


def prepare_initial(conn, ws, form, material, *, user_id, is_admin):
    draft = ws.get('adapter_draft') or {}
    requirements = draft.get('requirements')
    if not material or not requirements:
        raise AuthoringFormError('workspace_material_confirmation_required', 409)
    selection = _selection(conn, ws, material, user_id)
    if draft['kind'] == materials.TABLE and (selection.get('kind') != materials.TABLE
            or (selection['policy'], selection['grouping']) != (requirements['policy'], requirements['grouping'])):
        raise AuthoringFormError('workspace_material_changed', 409)
    if attachments := _attachments(form):
        if draft['kind'] not in (materials.SECTIONS, materials.CHAIN, materials.TABLE):
            raise AuthoringFormError('workspace_workflow_references_unsupported', 422)
        if draft.get('attachment_roles') != references.digest([attachments, material['material_revision']]):
            raise AuthoringFormError('workspace_workflow_attachment_roles_required', 409)
        form = form.model_copy(update={'assets': [], 'basis_file_ids': []})
    source = _source(form, draft['kind'], requirements)
    return form, requirements, source


def prepare_revision(conn, ws, previous, form, text, file_ids, feedback, *, user_id, is_admin):
    if file_ids:
        raise AuthoringFormError('workspace_workflow_references_unsupported', 422)
    original = form.authoring_entry.original_text
    change = _step_change(ws.get('adapter_draft') or {}, previous)
    retry_marked = text == original and retry_marked_feedback(feedback) and not change
    if text == original and not retry_marked and not change:
        return None, None, None
    prior = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (previous['version_id'],))
    declared = bindings.declaration(prior)
    kind, requirements = declared['kind'], deepcopy(declared['requirements'])
    if change:
        if kind not in (materials.TABLE, materials.RECORDS) or text != original:
            # A pin change is its own revision; text edits wait for the next one.
            raise AuthoringFormError('workspace_workflow_revision_needs_confirmation', 409)
        requirements.update(change)
        if kind == materials.TABLE:
            _check_table_material(ws, revision_material(ws, previous), requirements)
    elif kind == materials.TABLE and not retry_marked:
        raise AuthoringFormError('workspace_workflow_revision_needs_confirmation', 409)
    amended = form.model_copy(update={'authoring_entry': AuthoringEntry(original_text=text)})
    if kind == materials.SECTIONS and not retry_marked:
        try:
            columns_match = all(
                sections.columns_from_text(candidate, require_complete=True) == requirements['columns']
                for candidate in (original, text)
            )
        except ValueError:
            columns_match = False
        if not columns_match:
            raise AuthoringFormError('workspace_workflow_columns_need_confirmation', 409)
    if kind == materials.RECORDS and not retry_marked and not change:
        from app.services.authoring_workspace_core import apply_edits, confirmed_edits
        if not requirements['focus']:
            raise AuthoringFormError('workspace_workflow_revision_needs_confirmation', 409)
        offset = original.index(requirements['focus'])
        start = len(original[:offset].encode('utf-16-le')) // 2
        end = start + len(requirements['focus'].encode('utf-16-le')) // 2
        edits = confirmed_edits(original, feedback['changes'])
        if any(left < start or right > end for left, right, _, _ in edits):
            raise AuthoringFormError('workspace_workflow_revision_needs_confirmation', 409)
        requirements['focus'] = apply_edits(requirements['focus'], [
            (left - start, right - start, after, mark) for left, right, after, mark in edits])
    if kind == materials.CHAIN and not retry_marked:
        requirements['steps'] = _amended_steps(original, text, requirements['steps'], feedback)
    source = _source(amended, kind, requirements)
    if retry_marked:
        units = {mark['unit_id'] for mark in feedback['marks']}
        if None in units:
            source['retry_all_objects'] = True
        else:
            source['retry_marked_units'] = sorted(units)
    return amended, requirements, source


def _utf16(value):
    return len(value.encode('utf-16-le')) // 2


def _amended_steps(original, text, steps, feedback):
    """Each adopted edit stays inside one confirmed step; the step keeps its handoff."""
    from app.services.authoring_workspace_core import apply_edits, confirmed_edits

    spans = []
    for step in steps:
        if original.count(step['text']) != 1:
            raise AuthoringFormError('workspace_workflow_revision_needs_confirmation', 409)
        start = _utf16(original[:original.index(step['text'])])
        spans.append((start, start + _utf16(step['text'])))
    grouped = [[] for _ in steps]
    for edit in confirmed_edits(original, feedback['changes']):
        left, right = edit[0], edit[1]
        owner = next((i for i, (start, end) in enumerate(spans) if start <= left and right <= end), None)
        if owner is None:
            raise AuthoringFormError('workspace_workflow_revision_needs_confirmation', 409)
        grouped[owner].append((left - spans[owner][0], right - spans[owner][0], *edit[2:]))
    amended = [dict(step, text=apply_edits(step['text'], edits)) if edits else dict(step)
               for step, edits in zip(steps, grouped)]
    if any(not step['text'].strip() or text.count(step['text']) != 1 for step in amended):
        raise AuthoringFormError('workspace_workflow_revision_needs_confirmation', 409)
    return amended


def source_context_hash(fields):
    return references.digest(fields['workspace_material'])


def _section_step(conn, *, parent_id, root_id, source_id, text, columns, user_id, is_admin):
    from app.services import general_authoring_service as authoring
    from app.services.skill_brief import document_section_candidate

    text = ('按作者确认的栏目和要求整理。未覆盖的页及缺失原文一律写待核对。\n'
            + '固定栏目：' + '、'.join(columns) + '。\n' + text)
    draft = document_section_candidate(text, resources=[])
    # The host supplies the selected main scope. Search could otherwise read
    # adjacent documents through a separate retrieval operation.
    draft['skill_spec']['tool_runtime_tools'] = ['read_skill_kb_section']
    draft.update(draft_id=source_id + '_organize', request_id=source_id,
                 form_source=dict(processing='document', declared_columns=columns))
    skill_id = authoring._create_skill_record(conn, draft=draft, user_id=user_id, skill_kind='package')
    result = authoring._revise_deep_agent_skill(conn, draft=draft, base={'skill_id': skill_id}, user_id=user_id,
        is_admin=is_admin, _workspace_source={'workflow_step_source': dict(parent_skill_id=parent_id, root_id=root_id)})
    return sections.definition(skill_id, result['version_id'], material_field=True)


def _chain_requirements_of(graph_or_version):
    declared = bindings.declaration(graph_or_version) or {}
    return declared.get('requirements') if declared.get('kind') == materials.CHAIN else None


def chain_definition(graph, requirements=None):
    """The exact composition this adapter builds; other graphs never use chain reuse."""
    if requirements is None:
        requirements = dict(steps=[{'text': ''}, {'text': ''}])
    return chains.matches(graph, requirements)


def chain_step_hash(graph, node_id=CHAIN_STEPS[0], requirements=None):
    if requirements is None:
        requirements = dict(steps=[{'text': ''}, {'text': ''}])
    return chains.step_hash(graph, requirements, node_id)


def step_input_files(material, *, node_id):
    return materials.chain_step_files(material, node_id) if material.get('kind') == materials.CHAIN else None


def _private_step(conn, draft, *, parent_id, root_id, base_skill_id, user_id, is_admin, form_source=None):
    from app.services import general_authoring_service as authoring

    skill_id = base_skill_id or authoring._create_skill_record(conn, draft=draft, user_id=user_id, skill_kind='package')
    source = {'workflow_step_source': dict(parent_skill_id=parent_id, root_id=root_id)}
    if form_source is not None:
        source['form_source'] = form_source
    result = authoring._revise_deep_agent_skill(conn, draft=draft, base={'skill_id': skill_id}, user_id=user_id,
                                                is_admin=is_admin, _workspace_source=source)
    return dict(skill_id=skill_id, version_id=result['version_id'])


def _reader_draft(source_id, name, step):
    """The first step is a private single-file reader with the author's confirmed columns."""
    from app.services import authoring_workspace_document as document
    from app.services.authoring_form_assembler import assemble_form_candidate

    shape = dict(kind='row', fields=[dict(key=f'field_{index}', label=label, type='cited_text')
                                     for index, label in enumerate(step['columns'], 1)])
    form = AuthoringFormInput(name=(name or '第一步')[:200], authoring_entry=AuthoringEntry(
        original_text=step['text'], route='material'))
    form, confirmed = document.prepare_form(form, shape)
    declared = document._source(form, confirmed, 'per_run', None)['workspace_material']
    try:
        candidate = assemble_form_candidate(form, checks=[], resources=[],
            bundle_files=[dict(path='references/method.md', content=step['text'])],
            author_text=step['text'], workspace_material=declared)
    except ValueError as exc:
        raise AuthoringFormError('workspace_workflow_invalid', 422) from exc
    draft = dict(candidate, draft_id=source_id + '_' + chains.node(0), request_id=source_id,
                 form_source=dict(workspace_material=declared))
    return draft, dict(workspace_material=declared)


_HANDED = {chains.READER: '已核对交付的内容（JSON，units 里每项的 cells 与 quotes 的文字）',
           chains.WRITER: '已核对的段落（JSON，paragraphs 里每段的 text 与 basis）'}


def _writer_draft(source_id, name, step, *, index=1, previous=chains.READER):
    """A private writer step reads only what the previous step hands on and cites it verbatim."""
    here, before = chains.title(index), chains.title(index - 1)
    prompt = (f'你在执行作者工作流的{here}。输入只有{before}{_HANDED[previous]}，'
              f'不要读取或编造其他资料，不补充{before}之外的事实或判断。\n'
              f'每段正文都在 basis 中逐字复制所依据的{before}文字，与{before}完全相同；依据有多条时用“' + BASIS_SEPARATOR
              + f'”隔开。{before}没有交付的内容不要写。\n'
              'known_gaps 列出上游无法核对的位置。有缺口时，只写可由已交付内容支持的结论。'
              '若段落涉及全文或整体未见，分别标为 whole_document 或 absence；其他段落标为 local。\n'
              '最终直接输出JSON：{"paragraphs":[{"text":"一段正文","basis":"逐字依据","conclusion_type":"local"}]}。\n'
              f'作者对{here}的要求：' + step['text'])
    candidate = dict(object_type='skill', display_name=((name or '') + '·' + here)[:60] or here,
        description=f'依据{before}交付整理作者要求的结果。',
        skill_spec=dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1',
            input_schema=dict(source='prompt_editor', fields=[dict(key=chains.HANDOFF_FIELD,
                label=f'{before}交付', type='text', required=True)]),
            output_schema=dict(source='prompt_editor', fields=[], result_contract=dict(kind='json',
                description=f'依据{before}交付的段落，每段带逐字依据', required_keys=['paragraphs'])),
            system_prompt=prompt, evidence_required=False, tool_runtime_tools=[],
            bundle_files=[dict(path='references/method.md', content=step['text'])]),
        resources=[], environment_requirements=[], open_questions=[])
    return dict(candidate, draft_id=source_id + '_' + chains.node(index), request_id=source_id), None


def _chain_graph(conn, *, parent_id, root_id, source_id, name, requirements, prior, user_id, is_admin):
    """Unchanged private steps keep their exact version."""
    declared = chains.steps(requirements)
    old_entries, old_steps = {}, {}
    if prior:
        previous = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (prior['version_id'],))
        old_requirements = _chain_requirements_of(previous)
        old = loads_json(previous['compiled_dsl_json'], {}) if old_requirements else {}
        if old and chains.matches(old, old_requirements):
            for step, entry in zip(chains.steps(old_requirements), chains.entries(old, old_requirements)):
                old_entries[step['node']], old_steps[step['node']] = entry, step
    entries = []
    for index, step in enumerate(declared):
        kept = old_entries.get(step['node'])
        if kept and old_steps[step['node']] == step:
            entries.append(kept)
            continue
        if step['role'] == chains.READER:
            draft, form_source = _reader_draft(source_id, name, step)
        else:
            draft, form_source = _writer_draft(source_id, name, step, index=index, previous=declared[index - 1]['role'])
        reuse_skill = kept['skill_id'] if kept else None
        entries.append(_private_step(conn, draft, parent_id=parent_id, root_id=root_id, base_skill_id=reuse_skill,
                                     user_id=user_id, is_admin=is_admin, form_source=form_source))
    return chains.definition(entries, requirements)


def _table_graph(conn, root_id, requirements, user_id):
    """The existing table batch shell around the one confirmed published reviewer."""
    from app.services.fixed_batch_authoring import definition_for

    step = _table_step(conn, dict(root_id=root_id), requirements['skill_id'], requirements['version_id'], user_id)
    if step['policy'] != requirements.get('policy'):
        raise AuthoringFormError('workspace_workflow_step_unavailable', 409)
    try:
        return definition_for(dict(step['row']), 'table')
    except ValueError as exc:
        raise AuthoringFormError('workspace_workflow_step_input_mismatch', 422) from exc


def _table_output_settings(conn, requirements):
    """Settings the batch runtime, summary report and publish proof read from the shell Version."""
    from app.services.fixed_batch_authoring import table_execution_settings

    child = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                      (requirements['skill_id'], requirements['version_id']))
    settings = dict(table_execution_settings(child) or {})
    settings['batch_report'] = {'requirement': requirements['summary']}
    return settings


def prepare_version(conn, source, *, user_id, is_admin):
    from app.services import general_authoring_service as authoring, general_workflow_v2_service as v2, skill_service

    raw = source['form_json']
    source_id = str(source['form_draft_id'])
    root_id = source['assist_json']['workspace_source']['root_id']
    generation = deepcopy(source['generation_json'])
    declared = generation['workspace_material']
    validate_declaration(declared)
    if generation['generations']:
        old = generation['generations'][0]['apply_result']
        return old
    prior = (generation.get('workspace_base') or {}).get('version')
    text = raw['authoring_entry']['original_text']
    parent_id = prior['skill_id'] if prior else authoring._create_skill_record(conn,
        draft=dict(draft_id=source_id, display_name=raw['name'] or '批量处理'),
        user_id=user_id, skill_kind='workflow')
    requirements = declared['requirements']
    if (generation.get('retry_marked_units') or generation.get('retry_all_objects')) and prior:
        previous = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (prior['version_id'],))
        if bindings.declaration(previous) != declared or previous['logic_notes'] != text:
            raise AuthoringFormError('workspace_source_changed', 409)
        from app.services import managed_workflow
        graph, _ = managed_workflow.validate_frozen(conn, previous, user_id=user_id, lock=True)
    elif declared['kind'] == materials.RECORDS:
        _, graph, _ = _record_step(conn, requirements['skill_id'], requirements['version_id'], user_id)
    elif declared['kind'] == materials.TABLE:
        graph = _table_graph(conn, root_id, requirements, user_id)
    elif declared['kind'] == materials.CHAIN:
        graph = _chain_graph(conn, parent_id=parent_id, root_id=root_id, source_id=source_id, name=raw['name'],
            requirements=requirements, prior=prior, user_id=user_id, is_admin=is_admin)
    else:
        graph = _section_step(conn, parent_id=parent_id, root_id=root_id, source_id=source_id,
            text=text, columns=requirements['columns'], user_id=user_id, is_admin=is_admin)
    resolver = v2.DbDependencyResolver(conn, user_id=user_id, is_admin=False, skill_id=parent_id, workspace_root_id=root_id)
    status, issues, frozen = v2.validate_general_workflow_v2_definition(conn, workflow_definition=graph,
        user_id=user_id, freeze_dependencies=True, dependency_resolver=resolver)
    if status != 'pass':
        raise AuthoringFormError('workspace_workflow_invalid', 422, detail={'issues': issues})
    identity = dict(form_draft_id=source_id, source_revision=source['revision'], source_hash=references.digest(raw))
    basis = references.build_candidate(conn, skill_id=parent_id, file_ids=[], source=identity,
        user_id=user_id, is_admin=False, base=generation.get('reference_baseline'))
    io_schema = v2.project_workflow_v2_io_schema(frozen)
    if declared['kind'] == materials.TABLE:
        io_schema['output_schema'].update(_table_output_settings(conn, requirements))
    version_id = skill_service.create_skill_version(conn, parent_id, dict(version_label='工作区试跑',
        clinical_intent=raw['name'], logic_notes=text, runtime_mode='workflow', runtime_adapter='workflow',
        workflow_definition=frozen, **io_schema), caller_is_admin=is_admin,
        caller_user_id=user_id, _workspace_source=dict(
            form_source=dict(**identity, workspace_root_id=root_id, workspace_material=declared),
            general_authoring_draft_id=source_id, general_authoring_session_id=source_id, reference_basis=basis))
    result = dict(skill_id=parent_id, version_id=version_id)
    generation['generations'].append(dict(**identity, source_form=raw, session_id=source_id,
        apply_result=result, base=prior))
    conn.execute("UPDATE authoring_form_drafts SET generation_json=%s,state='applied' WHERE form_draft_id=%s",
                 (Jsonb(generation), source_id))
    return result


def verify_version_source(version, source, row, generation, form):
    material = bindings.declaration(version)
    return (material == row['generation_json'].get('workspace_material')
            and material['author_hash'] == references.digest(form.authoring_entry.original_text)
            and version['logic_notes'] == form.authoring_entry.original_text)


def validate_declaration(declared):
    if (declared.get('adapter') != KEY or declared.get('kind') not in WORKSPACE_CONTRACT_VARIANTS
            or not isinstance(declared.get('requirements'), dict) or not declared.get('author_hash')):
        raise ValueError('workspace_material_binding_invalid')
    if declared['kind'] == materials.CHAIN and chains.is_v2(declared['requirements']):
        chains.steps(declared['requirements'])


def build_preview_request(version, material):
    declared = bindings.declaration(version)
    if declared['kind'] == materials.CHAIN:
        file_id = material['objects'][0]['file_id']
        return dict(inputs={'material': file_id}, input_files=[file_id])
    if declared['kind'] == materials.TABLE:
        return dict(inputs=_table_inputs(material), input_files=[material['file_id']])
    return dict(inputs={}, input_files=[]) if declared['kind'] == materials.SECTIONS else dict(
        inputs={'encounters': [obj['resource'] for obj in material['objects']],
                'focus': declared['requirements']['focus']}, input_files=[])


def resolve_preview_material(conn, ws, material, *, user_id):
    return _selection(conn, ws, material, user_id)


def preview_launch_kwargs(ws, attempt, material, *, user_id):
    key = next(key for key, value in ws['attempts'].items() if value['run_id'] == attempt['run_id'])
    context = dict(selection=material)
    return dict(workspace_material_binding=bindings.trial_binding(ws, attempt, attempt['material'],
        actor_id=user_id, attempt_key=key, private=context))


def _chain_files(selection):
    if selection['kind'] == materials.TABLE:
        return [selection['file_id']]
    return [selection['objects'][0]['file_id']] if selection['kind'] == materials.CHAIN else []


def _table_inputs(selection):
    return dict(file=selection['file_id'], mapping=json.dumps(selection['mapping'], ensure_ascii=False))


def validate_preview_material_binding(conn, ws, attempt, binding, *, user_id, input_files, supplementary_files):
    selection = _selection(conn, ws, attempt['material'], user_id)
    if list(input_files) != _chain_files(selection) or supplementary_files:
        raise ValueError('workspace_material_binding_invalid')
    if binding['private']['selection'] != selection:
        raise ValueError('workspace_material_changed')
    if attempt.get('execution_scope') == 'partial' and selection['kind'] == materials.CHAIN:
        from app.services.workspace_workflow_result import reusable_chain_steps

        plan = attempt['revision_plan']
        version = fetch_one(conn, 'SELECT compiled_dsl_json,authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
                            (attempt['version_id'],))
        graph = loads_json(version['compiled_dsl_json'], {})
        requirements = _chain_requirements_of(version)
        available = reusable_chain_steps(conn, plan['base_run_id'], selection, user_id=user_id)
        nodes = [step['node'] for step in chains.steps(requirements)] if requirements else []
        reused = list(plan['reuse'])
        # Only a leading run of steps may be reused, each with its exact earlier receipt and identity.
        if (not requirements or not chains.matches(graph, requirements) or attempt['base']['run_id'] != plan['base_run_id']
                or not reused or reused != nodes[:len(reused)] or len(reused) >= len(nodes)
                or any(available.get(node_id) != plan['reuse'][node_id]
                       or plan['reuse'][node_id]['step_hash'] != chains.step_hash(graph, requirements, node_id)
                       for node_id in reused)):
            raise ValueError('workspace_revision_scope_unavailable')
    elif attempt.get('execution_scope') == 'partial':
        from app.services.workspace_workflow_result import reusable_objects
        from app.services.general_workflow_v2_service import workflow_v2_hashes

        plan = attempt['revision_plan']
        previous = bindings.saved_row(conn, plan['base_run_id'])
        version = fetch_one(conn, 'SELECT compiled_dsl_json FROM skill_versions WHERE skill_version_id=%s',
                            (attempt['version_id'],))
        hashes = workflow_v2_hashes(loads_json(version['compiled_dsl_json'], {}))
        old_binding = loads_json(previous['options_json'], {}).get(bindings.KEY) if previous else None
        if (not old_binding or old_binding['workflow_hashes'] != hashes
                or old_binding['root_id'] != binding['root_id'] or old_binding['skill_id'] != binding['skill_id']
                or attempt['base']['run_id'] != plan['base_run_id']):
            raise ValueError('workspace_revision_scope_unavailable')
        available = reusable_objects(conn, plan['base_run_id'], selection, user_id=user_id)
        if not plan['reuse'] or any(available.get(key) != receipt for key, receipt in plan['reuse'].items()):
            raise ValueError('workspace_revision_scope_unavailable')
        if fetch_one(conn, '''SELECT 1 FROM general_runs WHERE parent_run_id=%s
                    AND status IN ('queued','running','cancel_requested') LIMIT 1''', (plan['base_run_id'],)):
            raise ValueError('workspace_revision_scope_unavailable')
    return True, {bindings.KEY: binding}


def public_material_policy(conn, declared, *, user_id):
    if declared['kind'] == materials.CHAIN:
        from app.services.ordinary_file_material import SUFFIXES
        return dict(source='library', required=True, available=True, field='material', extensions=list(SUFFIXES))
    if declared['kind'] == materials.SECTIONS:
        return dict(source='library', required=True, available=True, field=sections.MATERIAL_FIELD, extensions=['.pdf'])
    return None


def freeze_formal_material(conn, declared, *, user_id, input_files, supplementary_files, inputs):
    if supplementary_files:
        raise ValueError('workspace_material_input_invalid')
    if declared['kind'] == materials.RECORDS and not input_files:
        selection = materials.record_selection(conn, inputs.get('encounters'), user_id=user_id)
    elif (declared['kind'] == materials.SECTIONS and len(input_files) == 1
          and inputs.get(sections.MATERIAL_FIELD, input_files[0]) == input_files[0]):
        # Older frozen graphs have no start field; the file then arrives only as the run file.
        selection = materials.section_selection(conn, input_files[0], user_id=user_id)
    elif (declared['kind'] == materials.CHAIN and len(input_files) == 1
          and inputs.get('material') == input_files[0]):
        selection = materials.chain_selection(conn, input_files[0], user_id=user_id)
    elif (declared['kind'] == materials.TABLE and len(input_files) == 1 and inputs.get('file') == input_files[0]
          and isinstance(inputs.get('mapping'), str)):
        from app.schemas.skill_runs import BATCH_OBJECT_MAX

        requirements = declared['requirements']
        selection = materials.table_selection(conn, input_files[0], loads_json(inputs['mapping'], None),
            policy=requirements.get('policy'), grouping=requirements['grouping'], user_id=user_id,
            limit=BATCH_OBJECT_MAX)
    else:
        raise ValueError('workspace_material_input_invalid')
    return dict(selection=selection)


def verify_bound_material(conn, declared, binding, *, user_id):
    selection = binding['private']['selection']
    if selection['kind'] != declared['kind']:
        raise ValueError('workspace_material_binding_invalid')
    return materials.read_selection(conn, selection, user_id=user_id)


def workflow_inputs(declared, binding, material):
    if declared['kind'] == materials.SECTIONS:
        return {}
    if declared['kind'] == materials.CHAIN:
        return dict(material=material['objects'][0]['file_id'])
    if declared['kind'] == materials.TABLE:
        return _table_inputs(material)
    if any(item is None for item in material['objects']):
        raise ValueError('workspace_material_changed')
    return dict(encounters=[obj['resource'] for obj in material['objects']],
                focus=declared['requirements']['focus'])


freeze_child_material = materials.freeze_child_material
verify_child_material = materials.verify_child_material


def supports_partial_reuse(declared, definition, *, prepared_iteration):
    if declared['kind'] == materials.CHAIN:
        return chains.matches(definition, declared['requirements'])
    if declared['kind'] == materials.TABLE:
        return False
    if declared['kind'] == materials.SECTIONS:
        return sections.qualified_definition(definition)
    return bool(declared['kind'] == materials.RECORDS and prepared_iteration
                and prepared_iteration.get('kind') == 'encounter_batch_v1')


def plan_revision(conn, ws, previous, *, source_fields, user_id, is_admin):
    if source_fields is None:
        return dict(execution_scope='full', objects=[], steps=[], changed=False)
    material = revision_material(ws, previous)
    if material is None:
        raise AuthoringFormError('workspace_workflow_table_reselect', 409)
    selection = _selection(conn, ws, material, user_id)
    if selection['kind'] == materials.CHAIN:
        return _plan_chain(conn, previous, selection, source_fields, user_id=user_id)
    if selection['kind'] == materials.TABLE:
        # The table batch reruns every group: there is no per-group reuse yet.
        return dict(execution_scope='full', changed=True, unit='组', steps=['检查', '汇总'],
                    objects=[dict(key=obj['item_key'], position=index)
                             for index, obj in enumerate(selection['objects'], 1)])
    if selection['kind'] == materials.SECTIONS:
        steps = ['整理', '合并']
        unit = '段'
    else:
        steps = ['检查', '汇总']
        unit = '份'
    objects = [dict(key=obj['item_key'], position=index) for index, obj in enumerate(selection['objects'], 1)]
    if marked := source_fields.get('retry_marked_units'):
        from app.services.workspace_workflow_result import reusable_objects, unit_id

        selected = {item['key'] for item in objects if unit_id(selection['kind'], item['key']) in marked}
        if len(selected) != len(set(marked)):
            raise AuthoringFormError('workspace_result_changed', 409)
        available = reusable_objects(conn, previous['run_id'], selection, user_id=user_id)
        reuse = {key: value for key, value in available.items() if key not in selected}
        return dict(execution_scope='partial' if reuse else 'full', changed=True, unit=unit, steps=steps,
                    marked=True, base_run_id=previous['run_id'], reuse=reuse,
                    objects=[item for item in objects if item['key'] not in reuse])
    return dict(execution_scope='full', changed=True, unit=unit, steps=steps, objects=objects)


def _plan_chain(conn, previous, selection, source_fields, *, user_id):
    """Reuse every step before the first one that changed or was marked; later steps rerun."""
    from app.services.workspace_workflow_result import chain_unit_id, reusable_chain_steps

    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (previous['version_id'],))
    before = bindings.declaration(version)['requirements']
    after = source_fields['workspace_material']['requirements']
    nodes = [step['node'] for step in chains.steps(after)]
    if marked := source_fields.get('retry_marked_units'):
        known = {chain_unit_id(node_id): index for index, node_id in enumerate(nodes)}
        if not set(marked) <= known.keys():
            raise AuthoringFormError('workspace_result_changed', 409)
        first = min(known[unit] for unit in marked)
    elif source_fields.get('retry_all_objects'):
        first = 0
    else:
        first = chains.first_changed(before, after)
    reuse = {}
    if first and len(chains.steps(before)) == len(nodes):
        available = reusable_chain_steps(conn, previous['run_id'], selection, user_id=user_id)
        for node_id in nodes[:first]:
            if node_id not in available:
                break
            reuse[node_id] = available[node_id]
    return dict(execution_scope='partial' if reuse else 'full', changed=True, unit='步',
                steps=[chains.title(index) for index in range(len(nodes))],
                marked=bool(marked), base_run_id=previous['run_id'], reuse=reuse,
                objects=[dict(key=node_id, position=index) for index, node_id in enumerate(nodes, 1)
                         if node_id not in reuse])


def project_revision_plan(plan):
    if not plan['changed']:
        return dict(message='要求没有变化，这次无需重跑。')
    if plan.get('unit') == '步':
        names = dict(zip([chains.node(index) for index in range(len(plan['steps']))], plan['steps']))
        rerun = [names[item['key']] for item in plan['objects']]
        kept = [names[key] for key in plan['reuse']]
        if len(plan['steps']) == 2:
            message = ('只重新执行第二步，沿用第一步已核对的结果。' if kept else
                       '第一步的要求或结果需要重做，这次两步都重新执行。')
        else:
            message = (f'沿用{"、".join(kept)}已核对的结果，从{rerun[0]}起重新执行。' if kept else
                       f'{rerun[0]}的要求或结果需要重做，这次{len(rerun)}步都重新执行。')
        return dict(message=message, object_positions=[], steps=rerun)
    count = len(plan['objects'])
    step, aggregate = plan['steps']
    if plan.get('marked'):
        reused = len(plan['reuse'])
        return dict(message=f'按原要求重新{step} {count} {plan["unit"]}资料，沿用 {reused} {plan["unit"]}已核对的结果，再{aggregate}。',
                    object_positions=[item['position'] for item in plan['objects']], steps=plan['steps'])
    return dict(message=f'{step}要求在这 {count} {plan["unit"]}资料上共用。本次重新{step}全部 {count} {plan["unit"]}，再{aggregate}。',
                object_positions=[item['position'] for item in plan['objects']], steps=plan['steps'])


def project_preview(run_id, preview):
    from app.services.workspace_workflow_result import preview_units
    return result_units(run_id, preview_units(preview))


def feedback_scope(preview, units):
    from app.services.workspace_workflow_result import has_unavailable_objects

    visible = {unit['unit_id'] for unit in units}
    if not has_unavailable_objects(preview):
        visible.add(None)
    return visible


def diagnostic_summary(preview):
    # Diagnosis already receives each marked unit. The saved parent trace may
    # contain evidence from an object outside the requested marks.
    return {}


def compare_results(before, after):
    from app.services.authoring_workspace_document import compare_results
    return compare_results(before, after)


def assess_revision_base(conn, preview):
    return bool(project_preview(preview['run_id'], preview))


def assess_progress(preview):
    return bool(project_preview(preview['run_id'], preview))


def assess_run(preview):
    packet = preview.get('workspace_result') or {}
    return preview['status'] == 'success' and packet.get('complete') is True


def assess_review(conn, skill_id, version_id, run_id):
    from app.api.v1.skill_test import _project_saved_version_preview
    run = fetch_one(conn, 'SELECT user_id,skill_id,skill_version_id FROM general_runs WHERE run_id=%s', (run_id,))
    if not run or (run['skill_id'], run['skill_version_id']) != (skill_id, version_id):
        return False
    try:
        if not assess_run(_project_saved_version_preview(conn, run_id, user_id=run['user_id'], is_admin=False)):
            return False
    except HTTPException:
        return False
    version = fetch_one(conn, 'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s', (version_id,))
    if (bindings.declaration(version) or {}).get('kind') == materials.TABLE:
        # The publish proof requires the author's confirmed summary of this exact trial.
        from app.services.batch_report_service import report_matches
        actor = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (run['user_id'],)) or {}
        try:
            return report_matches(conn, run_id, user_id=run['user_id'], role=actor.get('role') or 'member')
        except (HTTPException, ValueError):
            return False
    return True


def reader_presenter(preview):
    from app.services.workspace_workflow_result import from_preview
    return from_preview(preview)


def artifact_basis(conn, run, binding, material, *, user_id):
    """A chain export depends on both steps as they read now (first-step grants, receipts, version)."""
    from app.services.workspace_workflow_result import read_result

    if material.get('kind') != materials.CHAIN:
        return None
    return references.digest(read_result(conn, run, binding, material, user_id=user_id)['output_object'])


def read_bound_result(conn, run, binding, material, *, user_id):
    from app.services.workspace_workflow_result import read_result
    return read_result(conn, run, binding, material, user_id=user_id)


def author_result_from_readback(result):
    from app.services.workspace_workflow_result import chain_author_result
    return chain_author_result(result.get('output_object'))


def _second_step(value):
    """Read the second step's JSON text; an unreadable answer keeps the first step deliverable."""
    from app.services.material_blocks import report_json

    if isinstance(value, str):
        try:
            value = report_json.parse(value, unwrap=False)
        except (ValueError, TypeError, RecursionError):
            try:
                value = report_json.repair(value, unwrap=False)
            except (ValueError, TypeError, RecursionError):
                value = None
    if not isinstance(value, dict) or not isinstance(value.get('paragraphs'), list):
        return dict(paragraphs=[], format_error=True)
    return dict(paragraphs=value['paragraphs'])


def _bound_chain(conn, binding):
    version = fetch_one(conn, 'SELECT compiled_dsl_json,authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
                        (binding['version_id'],))
    return loads_json((version or {}).get('compiled_dsl_json'), {}), _chain_requirements_of(version or {})


def reused_step_result(conn, binding, material, *, node_id, user_id):
    """Return the base run's verified step child when this partial run declared it reused."""
    from app.services.workspace_workflow_result import read_reused_step, reuse_for

    reuse = reuse_for(binding, node_id)
    if not reuse or material.get('kind') != materials.CHAIN:
        return None
    graph, requirements = _bound_chain(conn, binding)
    child = read_reused_step(conn, binding, material, node_id, reuse, user_id=user_id)
    if (child is None or not requirements or not chains.matches(graph, requirements)
            or reuse.get('step_hash') != chains.step_hash(graph, requirements, node_id)):
        raise ValueError('workspace_revision_scope_unavailable')
    return child


def step_handoff(conn, binding, material, *, node_id, child_run_id, user_id):
    """A step hands on only what the checked readback of it, and of every step before it, verifies now."""
    from app.services.workspace_workflow_result import chain_step_handoff

    if material.get('kind') != materials.CHAIN:
        return None
    graph, requirements = _bound_chain(conn, binding)
    nodes = [step['node'] for step in chains.steps(requirements)] if requirements else []
    if node_id not in nodes[:-1]:
        return None
    child = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (child_run_id,))
    if not child:
        raise ValueError('workspace_chain_step_unverified')
    return chain_step_handoff(conn, binding, material, requirements, node_id, child, user_id=user_id)


def read_step_result(conn, parent, binding, material, claim, run, *, user_id):
    from app.services.workspace_workflow_result import read_step_result as read
    return read(conn, parent, binding, material, claim, run, user_id=user_id)


def source_origin_run(conn, run, binding, material, source_ref, *, user_id):
    """A chain source belongs to the step run its prefix names (fresh or verified reuse)."""
    from app.services.workspace_workflow_result import chain_source_origin

    if material.get('kind') != materials.CHAIN:
        return None
    return chain_source_origin(conn, run, binding, material, source_ref, user_id=user_id)


def accept_runtime_result(result, *, version, run_id, original_input):
    from app.services.common_result_exit_service import seal_submission, terminal_status

    declared = bindings.declaration(version)
    if terminal_status(result) != 'success':
        return result
    output = result.get('output_object') or {}
    if declared['kind'] == materials.CHAIN:
        if chains.is_v2(declared['requirements']):
            # Every step, the last included, is read from its own run by its own readback.
            result['output_object'] = dict(kind=chains.PROFILE_V2)
        else:
            result['output_object'] = dict(kind=CHAIN_PROFILE, second_step=_second_step(output.get('second_step')))
        result['output'] = json.dumps(result['output_object'], ensure_ascii=False)
        # Persist the sealed object; every reader verifies it again with the first step.
        # Floors inherited from the steps audit their unchecked text and are not
        # carried into the parent: the checked readback is the result.
        result['evidence_floor_active'] = True
        result.setdefault('trace', {})['evidence_floor'] = dict(
            schema_version='evidence_floor/v1', findings=[], needs_manual=False)
        return seal_submission(result, version=version, run_id=run_id, original_input=original_input)
    if declared['kind'] == materials.SECTIONS:
        valid = output.get('kind') == sections.PROFILE
    elif declared['kind'] == materials.TABLE:
        valid = result.get('table_review_active') is True and isinstance(output.get('reports'), list)
    else:
        valid = result.get('batch_check_active') is True and isinstance(output.get('reports'), list)
    if not valid:
        raise ValueError('workspace_workflow_result_invalid')
    return seal_submission(result, version=version, run_id=run_id, original_input=original_input)


def project_author_result(version, result):
    # Every reader gets the ledger and reconciles current source grants. The
    # saved chain result only names its shape; its content is never stored here.
    from app.services.workspace_workflow_result import chain_author_result

    declared = bindings.declaration(version) or {}
    if declared.get('kind') != materials.CHAIN:
        return None
    return chain_author_result(dict(kind=chains.profile(declared['requirements']), steps=[]))
