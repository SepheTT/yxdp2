"""Single-record checking adapter for the authoring workspace."""
from copy import deepcopy
import re
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError

from app.core.database import loads_json
from app.schemas.report_blueprint import JudgmentBinding
from app.schemas.authoring_form import (
    AuthoringEntry, AuthoringFormInput, PreviewBridgeRequest, SaveBridgeRequest,
    SuggestBridgeMaterialsRequest, SuggestBridgeReferencesRequest, SuggestBridgeTargetsRequest,
)
from app.schemas.authoring_light import CoreAnswer, CoreKey
from app.services import authoring_light as light, authoring_runtime_bridge as bridge
from app.services import skill_reference_scope_service as reference_scope
from app.services import authoring_workspace_calculation as calculation
from app.services.authoring_form_service import AuthoringFormError
from app.services.authoring_annotation_service import utf16_length, utf16_slice
from app.services.authoring_workspace_core import legacy_material_revision, result_units
from app.services.result_display import ResultDisplay, item_status, report_status_labels
from app.services.skill_reference_scope_service import digest

KEY = 'record-checking'
# Independent checks of original rows, or fixed-calculation segments built
# from confirmed original orders (C8 combined with a confirmed plan).
WORKSPACE_CONTRACT_VARIANTS = ('source_row', 'calculation_segment')
SOURCE_OWNER = bridge.VERSION
REIDENTIFY_AFTER_DESCRIPTION_EDIT = True
READ_ACTIONS = {'preview_calculation'}
PREPARATION_MESSAGE = '这份说明要求先算出逐日时间线，再合并记录检查。当前还不能完成这两步。已保存你的说明。'
GROUPS = (
    ('检查哪些记录', ('C2',)),
    ('逐条核对什么', ('C1', 'C3', 'C5', 'C6', 'C7', 'C8', 'C9')),
    ('判断用哪些资料', ('C4',)),
    ('结果怎么说', ('C10',)),
)
PREPARATION_PATTERNS = {
    'daily_timeline': re.compile(r'(?:据此把[^。！？\r\n]{1,80}|必须|需要|先)(?:换算|构建|算出|计算)[^。！？\r\n]{0,32}逐日[^。！？\r\n]{0,12}时间线'),
    'cross_record_grouping': re.compile(r'对每[条项][^。！？\r\n]{0,60}[（(]按[^。！？\r\n]{1,24}×[^。！？\r\n]{1,40}聚合[）)][^。！？\r\n]{0,60}(?:判定|判断|检查)'),
}


def required_preparations(text):
    found = {}
    for kind, pattern in PREPARATION_PATTERNS.items():
        for match in pattern.finditer(text):
            if not re.search(r'(?:不(?:要求|需要)?|无需|免于)\s*$', text[:match.start()]):
                found[kind] = match.group()
                break
    return [dict(kind=kind, quote=quote) for kind, quote in found.items()]


def preparation_notice(requirements):
    kinds = {item['kind'] for item in requirements}
    if {'daily_timeline', 'cross_record_grouping'} <= kinds:
        return PREPARATION_MESSAGE
    if kinds:
        return '这份说明要求先计算或合并记录。当前还不能按这个要求试跑。已保存你的说明。'
    return None


def _form_preparation_notice(form):
    original = form['authoring_entry']['original_text']
    return preparation_notice(required_preparations(original))


def retires_form(form, *, assist=None):
    entry = form.get('authoring_entry')
    return (form.get('mode', 'ability') == 'ability' and form.get('processing') == 'encounter'
            and (form.get('creation_intent') or {}).get('kind') == 'checking'
            and (entry is None or entry.get('route') == 'encounter')
            and not (form.get('authoring_questions') or form.get('decision') or form.get('operation'))
            and 'decision_package_wait' not in (assist or {})
            and form.get('body') is None)


def editable_form(form):
    if (not isinstance(form, AuthoringFormInput) or form.authoring_questions is not None
            or form.operation or form.decision or form.body is not None
            or any(asset.role != 'output_sample' for asset in form.assets)):
        raise AuthoringFormError('workspace_entry_unsupported')
    if not form.authoring_entry or not form.authoring_entry.original_text.strip():
        raise AuthoringFormError('form_describe_text_empty')
    return AuthoringFormInput(name=form.name, processing='encounter', basis_file_ids=form.basis_file_ids, assets=form.assets,
        authoring_entry=AuthoringEntry(original_text=form.authoring_entry.original_text, route='encounter'))


def identify(form, suggestion):
    if (suggestion.get('batch_plan') or {}).get('object_kind') == 'encounter':
        return None
    intent = suggestion.get('task_intent') or {}
    if suggestion['processing'] != 'encounter' or suggestion['multi_step'] or intent.get('kind') != 'checking':
        return None
    preparations = required_preparations(form.authoring_entry.original_text)
    selected = editable_form(form.model_copy(update=dict(name=suggestion['name'] or form.name)))
    proposal = suggestion.get('check_draft') or {}
    calculation_suggestions = suggestion.get('preparations') or []
    answers, quotes, confirmed = _initial_requirements(proposal)
    return selected, dict(adapter_draft=dict(answers=answers, quotes=quotes, confirmed=confirmed,
        platform_defaults=confirmed,
        independent=None if preparations or calculation_suggestions or 'C8' not in confirmed else True, display_accepted=True,
        preparations=preparations, calculation_suggestions=calculation_suggestions))


# Generic handling every single-record check shares (which records support a
# fact, one-off and out-of-scope records, time, merging, information gaps).
# Offer editable platform wording for questions the author left blank.
PLATFORM_DEFAULT_KEYS = ('C4', 'C5', 'C6', 'C7', 'C8', 'C9')
DEFAULT_UNIT = '每条原始记录分别判断'


def _initial_requirements(proposal):
    answers = {**deepcopy(light.DEFAULTS), **{a['key']: deepcopy(a) for a in proposal.get('answers') or []}}
    defaults = light.record_defaults(dict(core_answers=answers))
    sources = proposal.get('sources') or {}
    adopted = []
    for key in (*PLATFORM_DEFAULT_KEYS, 'C10'):
        if not sources.get(key) or answers[key] == light.DEFAULTS[key]:
            answers[key] = defaults[key]
            adopted.append(key)
    if not answers['C2']['unit'].strip():
        answers['C2']['unit'] = DEFAULT_UNIT
    quotes = {key: quote for key, quote in sources.items() if key not in adopted}
    return [answers[key] for key in light.ORDER], quotes, adopted


def _follow_default_gap_rule(answers):
    """The platform gap rule covers every current aspect until the author edits it."""
    rule = answers['C9']
    default = light.record_defaults(dict(core_answers=answers))['C9']
    if rule['common'] == default['common'] and not rule['diffs']:
        rule['aspect_ids'] = [aspect['id'] for aspect in answers['C1']['aspects']]


def check_entry(*, is_admin):
    # Scope catalog and the approved run configuration are verified by the Bridge.
    pass


class Request(BaseModel):
    model_config = {'extra': 'forbid'}


class Requirements(Request):
    answers: list[CoreAnswer] = Field(max_length=10)
    confirmed: list[CoreKey] = Field(default_factory=list, max_length=10)
    quotes: dict[CoreKey, str] = Field(default_factory=dict, max_length=10)
    file_ids: list[UUID] = Field(default_factory=list, max_length=100)
    independent: bool | None = None
    calculation_quotes: dict[str, str] | None = Field(default=None, max_length=6)
    display_accepted: bool | None = None
    report_judgment: JudgmentBinding | None = None
    discard_output_samples: bool = Field(default=False, strict=True)
    retain_aspect_ids: list[str] = Field(default_factory=list, max_length=100)


class SourceChoice(Request):
    source_id: str | None = Field(default=None, max_length=200)


class SampleChoice(Request):
    version_id: UUID


class Candidates(Request):
    source_id: str = Field(min_length=1, max_length=200)
    version_id: UUID
    search: str = Field(default='', max_length=1000)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=50, ge=1, le=100)


def _general_policy(answers):
    return light.general_policy_binding((aspect['id'] for aspect in answers['C1']['aspects']), light.TOPICS)


class BridgeDraft:
    """The Bridge owners operate on an isolated workspace snapshot."""
    def __init__(self, conn, row, draft, *, user_id, is_admin):
        self.caps = bridge.load_capabilities(conn, user_id=user_id, is_admin=is_admin)
        self.checkpoint = draft['checkpoint']
        if 'unspecified_topics' not in self.checkpoint['general_policy_binding']:
            self.checkpoint = {**self.checkpoint, 'general_policy_binding': _general_policy(bridge.core_answers(self.checkpoint))}
        self.row = dict(row, form_json=draft['form'], generation_json={
            'runtime_bridge': deepcopy(draft.get('bridge', {'revision': 0, 'receipts': {}}))})

    def load(self, conn, form_id, *, expected_revision=None, **actor):
        if expected_revision not in (None, self.row['revision']):
            bridge.fail('form_revision_conflict', '说明已修改，请重新查看。')
        return self.row, self.checkpoint, self.caps

    def save(self, data):
        self.row['generation_json'] = data


BRIDGE_ACTIONS = {
    'suggest_scope': (SuggestBridgeTargetsRequest, bridge.suggest_bridge_targets),
    'suggest_references': (SuggestBridgeReferencesRequest, bridge.suggest_bridge_references),
    'suggest_materials': (SuggestBridgeMaterialsRequest, bridge.suggest_bridge_materials),
    'preview_scope': (PreviewBridgeRequest, bridge.preview),
    'confirm_material': (SaveBridgeRequest, bridge.save_bridge),
    'choose_source': (SaveBridgeRequest, bridge.save_bridge),
}
ACTIONS = {'save_requirements', 'open_revision', 'cancel_revision', 'material_options', 'sample_names', 'select_sample',
           *BRIDGE_ACTIONS}


def _parse(model, payload):
    try:
        return model.model_validate(payload).model_dump(mode='json')
    except ValidationError as exc:
        for error in exc.errors():
            if isinstance(reason := (error.get('ctx') or {}).get('error'), AuthoringFormError):
                raise reason from exc
        raise AuthoringFormError('workspace_action_input_invalid', detail={
            'code': 'workspace_action_input_invalid', 'fields': ['.'.join(map(str, e['loc'])) for e in exc.errors()]}) from exc


def _prose_state(answers):
    return dict(core_answers=answers)


def _prose_errors(answers, files, confirmed):
    state = _prose_state(answers)
    confirmed = set(confirmed)
    return {key: (light.errors(state, key, files, {k: k in confirmed for k in light.ORDER})
        + ([] if key in confirmed else [dict(field='confirmed', message='待你确认这一项。')]))
        for key in light.ORDER}


def _bind_aspects(answers, previous_ids, retained):
    if not set(retained) <= set(previous_ids):
        raise AuthoringFormError('workspace_aspect_changed', 409)
    ids = {item['id']: item['id'] if item['id'] in retained else 'aspect-' + uuid4().hex
           for item in answers['C1']['aspects']}
    for item in answers['C1']['aspects']:
        item['id'] = ids[item['id']]
    for standard in answers['C3']['standards']:
        standard['aspect_id'] = ids.get(standard['aspect_id'], standard['aspect_id'])
    for item in (answers['C5'], answers['C9'], *answers['C9']['diffs']):
        if 'aspect_ids' in item:
            item['aspect_ids'] = [ids.get(value, value) for value in item['aspect_ids']]
    return ids


def _save_requirements(conn, row, draft, payload, *, user_id, is_admin, ws=None):
    args = _parse(Requirements, payload)
    draft.pop('capabilities_hash', None)
    answers = {answer['key']: answer for answer in args['answers']}
    if len(answers) != len(args['answers']):
        raise AuthoringFormError('workspace_action_input_invalid')
    answers = {**deepcopy(light.DEFAULTS), **answers}
    if not args['quotes'].get('C9'):
        _follow_default_gap_rule(answers)
    form = deepcopy(draft.get('form') or row['form_json'])
    original = form['authoring_entry']['original_text']
    if any(not quote.strip() or quote not in original for quote in args['quotes'].values()):
        raise AuthoringFormError('workspace_requirement_quote_changed', 409)
    if any(answer.get('advanced_question_ids') for answer in answers.values()):
        raise AuthoringFormError('workspace_action_input_invalid')
    form['basis_file_ids'] = list(dict.fromkeys(args['file_ids']))
    state = _prose_state(answers)
    chosen = light.used_files(light.effective_answer(state, 'C3'))
    files = light.method_sources(conn, dict(form_json=form), user_id=user_id, is_admin=is_admin, method_ids=chosen)
    errors = _prose_errors(answers, files, args['confirmed'])
    if set(chosen) != set(form['basis_file_ids']):
        errors['C3'].append(dict(field='file_ids', message='请说明每份所选资料的用途，或移除不用的资料。'))
    calculation_quotes = args['calculation_quotes']
    fixed = calculation_quotes is not None
    if fixed:
        if (not {'scope', 'time', 'group'} <= calculation_quotes.keys()
                or not calculation_quotes.keys() <= {'scope', 'time', 'group', 'dose', 'comparison', 'missing'}
                or any(not quote.strip() or len(quote) > 1000 or quote not in original
                       for quote in calculation_quotes.values())):
            errors['C8'].append(dict(field='calculation_quotes', message='请从原要求引用范围、日期和分段的原话。'))
        if args['independent'] is True or answers['C8']['mode'] != 'combined':
            errors['C8'].append(dict(field='mode', message='请确认先合成分段，再对每个分段分别判断。'))
    elif args['independent'] is not True:
        errors['C8'].append(dict(field='independent', message='请确认每条原始记录独立出检查结果。'))
    elif answers['C8']['mode'] == 'combined':
        errors['C8'].append(dict(field='mode', message=bridge.C8_INDEPENDENT_CONFLICT))
    if args['display_accepted'] is not True:
        errors['C10'].append(dict(field='display', message='请确认哪些结果只统计数量，哪些结果需要逐条列出。'))
    preparations = required_preparations(original)
    draft.update(form=form, answers=list(answers.values()), quotes=args['quotes'],
        confirmed=args['confirmed'], errors=errors, independent=args['independent'],
        display_accepted=args['display_accepted'], preparations=preparations, calculation_quotes=calculation_quotes)
    if preparations and not fixed or any(errors.values()):
        draft.pop('checkpoint', None)
        draft.pop('bridge', None)
        return

    from app.services.authoring_form_assembler import render_confirmed_draft
    from app.services.authoring_form_service import _question_metadata_hash, _question_now

    prior = draft.get('checkpoint')
    previous_ids = draft.get('base_aspect_ids', [])
    if prior:
        previous_ids = [*previous_ids, *[a['id'] for a in bridge.core_answers(prior)['C1']['aspects']]]
    defaults = light.record_defaults(state)
    system_defaults = {key for key in draft.get('platform_defaults', [])
                       if not args['quotes'].get(key) and answers[key] == defaults.get(key)}
    ids = _bind_aspects(answers, previous_ids, args['retain_aspect_ids'])
    core = [dict(key=key, core_answer=answers[key], effective_answer=light.effective_answer(state, key),
                 adopted_text=light.render(state, key, files), confirmed_by='system' if key in system_defaults else user_id,
                 confirmed_at=_question_now(),
                 source_quote=args['quotes'].get(key)) for key in light.ORDER]
    prose = {name: '' for name in ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes')}
    prose.update(purpose=form['name'], input=light.render(state, 'C2', files),
        checks='\n\n'.join(r['adopted_text'] for r in core if r['key'] not in ('C2', 'C10')),
        output=light.render(state, 'C10', files), notes=original)
    checkpoint = dict(checkpoint_id=str(uuid4()), body=prose, body_text=render_confirmed_draft(form['name'], prose),
        original_digest=digest(original), declarations=dict(independent=not fixed, quotes=args['quotes'],
            **(dict(object_unit='calculation_segment', calculation_quotes=calculation_quotes) if fixed else {})), metadata_hash=_question_metadata_hash(form),
        core_rules=core, reference_bindings=[files[file_id] for file_id in sorted(set(chosen))],
        platform_policy_binding=dict(version=light.POLICY_VERSION, statements=light.PLATFORM),
        general_policy_binding=_general_policy(answers),
        display=ResultDisplay().model_dump())
    if prior and bridge.effective_checkpoint_hash(prior) == bridge.effective_checkpoint_hash(checkpoint):
        checkpoint = prior
    else:
        current = draft.pop('bridge', None)
        draft.pop('rebind_notice', None)
        if source := draft.get('revision_source'):
            # The trial's choices are carried only until a re-check was asked; afterwards
            # only choices the author confirmed again in this draft are carried.
            if prior and (current or {}).get('workspace_confirmed') and (
                    current.get('checkpoint_hash') == bridge.effective_checkpoint_hash(prior)):
                _carry_bridge(conn, draft, dict(checkpoint=prior, bridge=current), checkpoint,
                              user_id=user_id, is_admin=is_admin)
            elif draft.get('rebind_failed'):
                if (current or {}).get('confirmation'):
                    current['confirmation']['checkpoint_id'] = checkpoint['checkpoint_id']
                    draft.update(bridge=current, rebind_notice=REBIND_NOTICE + '。')
            else:
                _carry_bridge(conn, draft, source, checkpoint, user_id=user_id, is_admin=is_admin)
    draft.update(checkpoint=checkpoint, answers=list(answers.values()))
    if ws and ws.get('report_blueprint'):
        from app.services.report_blueprint_workspace import remap_checks

        remap_checks(ws, {bridge.stable_id('check', old): bridge.stable_id('check', new)
                          for old, new in ids.items() if old in previous_ids and old != new})
    if binding := args['report_judgment']:
        from app.services.report_blueprint_workspace import bind_judgment
        aspect_id = ids.get(binding['editor_id'])
        title = next((item['label'] for item in answers['C1']['aspects'] if item['id'] == aspect_id), None)
        bind_judgment(ws, binding, bridge.stable_id('check', aspect_id) if aspect_id else None, title)


def _draft_for_action(ws, base):
    draft = ws.setdefault('adapter_draft', {})
    if draft.get('base') != base or (ws['current'] and base is None):
        raise AuthoringFormError('workspace_revision_confirmation_required', 409)
    return draft


def perform_action(conn, row, ws, action, payload, *, base, request_id, user_id, is_admin):
    actor = dict(user_id=user_id, is_admin=is_admin)
    if action in ('open_revision', 'cancel_revision'):
        _parse(Request, payload)
        if not base:
            raise AuthoringFormError('workspace_revision_confirmation_required', 409)
        if action == 'cancel_revision':
            _draft_for_action(ws, base)
            ws.pop('adapter_draft', None)
        else:
            _open_revision(conn, row, ws, base, **actor)
        return None, None
    draft = _draft_for_action(ws, base)
    if action == 'save_requirements':
        _save_requirements(conn, row, draft, payload, ws=ws, **actor)
        return (editable_form(AuthoringFormInput.model_validate(draft['form'])) if base is None else None), None
    if not draft.get('calculation_quotes'):
        if notice := _form_preparation_notice(draft.get('form') or row['form_json']):
            bridge.fail('workspace_preparation_unsupported', notice)
    if not draft.get('checkpoint'):
        bridge.fail('workspace_requirements_unconfirmed', '请先核对四组要求。')
    context = BridgeDraft(conn, row, draft, **actor)
    if calculation.requested(context.checkpoint):
        if action == 'preview_calculation':
            request = _parse(calculation.Preview, payload)
            return None, _preview_calculation(conn, row, ws, draft, context,
                calculation.Choices.model_validate(request['choices']),
                base=base, comparison_material=request['comparison_material'], **actor)[0]
        if action == 'confirm_material':
            return None, _confirm_calculation(conn, row, ws, draft, context,
                                             _parse(calculation.Confirmation, payload), base=base,
                                             request_id=request_id, **actor)
        bridge.fail('workspace_action_unavailable', '请在计算口径卡选择并核对材料。')
    if action == 'preview_calculation':
        bridge.fail('workspace_calculation_confirmation_required', '请先确认按分段分别判断。', 422)
    if (payload.get('confirmation') or {}).get('calculation_plan') or (
            payload.get('confirmation') or {}).get('object_unit') == 'calculation_segment':
        bridge.fail('workspace_calculation_confirmation_required', '请通过计算口径卡提交选择。', 422)
    draft['capabilities_hash'] = bridge.capabilities_hash(context.caps)
    target = dict(conn=conn, form_draft_id=ws['root_id'], context=context, **actor)
    if action == 'material_options':
        return None, bridge.get_bridge(**target, **_parse(SourceChoice, payload))
    if action == 'sample_names':
        return None, bridge.candidates(**target, **_parse(Candidates, payload))
    if action == 'select_sample':
        version_id = _parse(SampleChoice, payload)['version_id']
        try:
            bridge.sample_metadata(conn, version_id, user_id)
        except HTTPException as exc:
            if exc.status_code not in (403, 404):
                raise
            bridge.fail('workspace_sample_unavailable', '这份样例已无法查看，请重新选择。', exc.status_code)
        draft['sample_version_id'] = version_id
        state = bridge._state(context.row)
        if (state.get('confirmation') or {}).get('target', {}).get('sample_version_ids') != [version_id]:
            state.pop('workspace_confirmed', None)
        draft['bridge'] = state
        return None, None
    model, handler = BRIDGE_ACTIONS[action]
    state = bridge._state(context.row)
    clean = _parse(model, {**payload, 'expected_revision': row['revision'],
        **({} if action == 'preview_scope' else dict(request_id=request_id, expected_bridge_revision=state['revision']))})
    if action == 'confirm_material':
        c = bridge.validate_confirmation(context.checkpoint, clean['confirmation'], context.caps,
            complete=True, target_suggestion=state.get('target_suggestion'))
        if c['target']['mode'] != 'author_scope':
            bridge.fail('bridge_target_scope_required', '请先查看并确认检查范围。', 422)
        if context.checkpoint['reference_bindings'] and c.get('reference_scope') is None:
            bridge.fail('bridge_reference_scope_required', '请逐项确认使用哪份资料、哪个范围。', 422)
        seen = state.get('workspace_sample_reviews', {})
        if len(c['target']['sample_version_ids']) != 1 or any(
                seen.get(vid, {}).get('scope') != _sample_scope(c) for vid in c['target']['sample_version_ids']):
            bridge.fail('bridge_preview_sample_required', '请先查看这份样例会检查哪些记录。', 422)
        bridge._validate_references(conn, context.row, context.checkpoint, **actor)
    result = handler(**target, payload=clean)
    saved = bridge._state(context.row)
    if action == 'confirm_material':
        sample = saved['samples'][0]
        if seen[sample['version_id']]['identity'] != sample['identity']:
            bridge.fail('bridge_sample_changed', '样例已经变化，请重新查看。')
        material = resolve_material(conn, dict(adapter_key=KEY, material_id=sample['sample']['encounter_id'],
            material_revision=sample['version_id']), user_id=user_id)
        if base:
            from app.services.authoring_workspace_service import _attempt_for_run
            if material != _attempt_for_run(ws, base['run_id'])['material']:
                bridge.fail('workspace_material_changed', '修改这一版时，请先用上次同一份病历。')
        else:
            ws['materials']['primary'] = material
        draft.pop('sample_version_id', None)
        draft.pop('rebind_notice', None)
        saved['workspace_confirmed'] = True
    elif action == 'preview_scope':
        vid = clean.get('sample_version_id') or clean['confirmation']['target']['sample_version_ids'][0]
        saved.setdefault('workspace_sample_reviews', {})[vid] = dict(scope=_sample_scope(clean['confirmation']),
            identity=result['identity'])
        saved.pop('workspace_confirmed', None)
    elif saved != draft.get('bridge'):
        saved.pop('workspace_confirmed', None)
    draft['bridge'] = saved
    return None, result


def _sample_scope(confirmation):
    target = confirmation['target']
    return digest([confirmation['checkpoint_id'], target['source_id'], target.get('scope_proposal_hash'),
                   confirmation.get('reference_scope'), confirmation.get('material_selection')])


def validate_action(conn, ws, *, user_id, is_admin):
    draft = ws.get('adapter_draft') or {}
    caps_hash = draft.get('capabilities_hash')
    if caps_hash and caps_hash != bridge.capabilities_hash(bridge.load_capabilities(conn,
            user_id=user_id, is_admin=is_admin)):
        bridge.fail('bridge_source_changed', '资料类别或可用能力已变化，请重新查看。')


def replay_action(conn, row, ws, action, payload, *, user_id, is_admin):
    draft = ws.get('adapter_draft') or {}
    if not draft.get('checkpoint') or action == 'select_sample':
        return None
    actor = dict(user_id=user_id, is_admin=is_admin)
    context = BridgeDraft(conn, row, draft, **actor)
    target = dict(conn=conn, form_draft_id=ws['root_id'], context=context, **actor)
    if action == 'sample_names':
        return bridge.candidates(**target, **_parse(Candidates, payload))
    if action == 'preview_scope':
        # Bridge revalidates the exact sample and reuses the issued scope receipt.
        clean = _parse(PreviewBridgeRequest, {**payload, 'expected_revision': row['revision']})
        return bridge.preview(**target, payload=clean)
    return bridge.get_bridge(**target)


def project_workspace(conn, row, ws, *, user_id, is_admin):
    draft = ws.get('adapter_draft') or {}
    form = draft.get('form') or row['form_json']
    answers = {item['key']: item for item in draft.get('answers') or light.DEFAULTS.values()}
    errors = deepcopy(draft.get('errors') or {})
    conflict = draft.get('independent') is True and answers['C8']['mode'] == 'combined'
    if conflict:
        issue = dict(field='mode', message=bridge.C8_INDEPENDENT_CONFLICT)
        if issue not in errors.setdefault('C8', []):
            errors['C8'].append(issue)
    public = dict(base=draft.get('base'), groups=[
        dict(title=title, questions=[dict(title=light.TITLES[key], prompt=light.PROMPTS[key],
            answer=answers[key], original_quote=(draft.get('quotes') or {}).get(key), no_special_rule=light.NA.get(key),
            confirmed=key in draft.get('confirmed', []) and not (key == 'C8' and conflict), errors=errors.get(key, []))
            for key in keys]) for title, keys in GROUPS],
        file_ids=form.get('basis_file_ids', []),
        output_sample_count=sum(asset['role'] == 'output_sample' for asset in form.get('assets', [])),
        independent=draft.get('independent'), display_accepted=draft.get('display_accepted'),
        unsupported=None,
        calculation_quotes=draft.get('calculation_quotes'),
        calculation_suggestions=draft.get('calculation_suggestions', []),
        needs_calculation_confirmation=bool(_form_preparation_notice(form) or draft.get('preparations')))
    from app.services import reference_lookup
    public['reference_packages'] = reference_lookup.available(conn, dict(user_id=user_id, is_admin=is_admin))
    if public['file_ids']:
        files = light.method_sources(conn, dict(form_json={'basis_file_ids': public['file_ids']}),
                                     user_id=user_id, is_admin=is_admin, method_ids=[])
        public['references'] = [file for file in files.values() if file]
    if draft.get('base'):
        public['revision_text'] = draft['form']['authoring_entry']['original_text']
        public['revision_changes'] = [dict(change, title=light.TITLES[change['key']])
                                      for change in draft.get('revision_changes', [])]
    public['material_notice'] = draft.get('rebind_notice')
    if draft.get('checkpoint') and not public['unsupported'] and not conflict:
        try:
            context = BridgeDraft(conn, row, draft, user_id=user_id, is_admin=is_admin)
            if calculation.requested(context.checkpoint):
                public.update(_calculation_options(conn, ws, draft, context, user_id=user_id, is_admin=is_admin))
            else:
                public['material_options'] = bridge.get_bridge(conn, form_draft_id=ws['root_id'], context=context,
                    user_id=user_id, is_admin=is_admin)
                if version_id := draft.get('sample_version_id'):
                    try:
                        public['sample'] = bridge.sample_metadata(conn, version_id, user_id)
                    except HTTPException as exc:
                        if exc.status_code not in (403, 404):
                            raise
                        public['material_notice'] = '上次所选样例已无法查看，请重新选择。'
                public['ready'] = bool(bridge._state(context.row).get('workspace_confirmed')
                                      and public['material_options']['confirmation_current'])
        except AuthoringFormError as exc:
            public['material_notice'] = exc.detail.get('message') if isinstance(exc.detail, dict) else '请重新核对资料。'
    return public


def prepare_form(form, shape):
    bridge.fail('workspace_requirements_unconfirmed', '请先核对检查要求及选材。')


def _freeze(conn, ws, form, material, draft, *, user_id, is_admin):
    if not calculation.requested(draft.get('checkpoint') or {}):
        if notice := preparation_notice(required_preparations(form.authoring_entry.original_text)):
            bridge.fail('workspace_preparation_unsupported', notice)
    if not draft.get('checkpoint') or not draft.get('bridge', {}).get('workspace_confirmed'):
        bridge.fail('workspace_requirements_unconfirmed', '请核对四组要求和试跑材料。')
    actor = dict(user_id=user_id, is_admin=is_admin)
    context = BridgeDraft(conn, dict(form_draft_id=ws['root_id'], revision=0), draft, **actor)
    state = bridge._state(context.row)
    checkpoint, caps = context.checkpoint, context.caps
    if (checkpoint['original_digest'] != digest(form.authoring_entry.original_text)
            or state.get('checkpoint_hash') != bridge.effective_checkpoint_hash(checkpoint)
            or state.get('confirmation_hash') != digest(bridge.effective_confirmation(state['confirmation'], checkpoint))):
        bridge.fail('workspace_source_changed', '说明或选材已修改，请重新确认。')
    c = bridge.validate_confirmation(checkpoint, state['confirmation'], caps,
        complete=True, target_suggestion=state.get('target_suggestion'))
    resolved = bridge._resolve_confirmed_inputs(conn, checkpoint, caps, c, state, user_id=user_id, complete=True)
    bridge.validate_samples(conn, c, caps, prior=state['samples'], checkpoint=checkpoint,
        target_suggestion=state.get('target_suggestion'), state=state, resolved_inputs=resolved, **actor)
    bridge._validate_references(conn, context.row, checkpoint, **actor)
    if not material or material['material_revision'] not in c['target']['sample_version_ids']:
        bridge.fail('bridge_preview_sample_required', '请把已核对的病历设为这次试跑材料。')
    frozen_form = editable_form(AuthoringFormInput.model_validate(draft['form']))
    return frozen_form.model_copy(update={'assets': []}), dict(checkpoint_hash=state['checkpoint_hash'], confirmation_hash=state['confirmation_hash']), dict(
        generations=[], workspace_checkpoint=deepcopy(checkpoint), runtime_bridge=deepcopy(state))


def prepare_initial(conn, ws, form, material, **actor):
    return _freeze(conn, ws, form, material, ws.get('adapter_draft') or {}, **actor)


def source_context_hash(fields):
    return digest([fields['workspace_checkpoint'], fields['runtime_bridge']])


def _open_revision(conn, row, ws, base, *, user_id, is_admin):
    from app.services import authoring_form_service as forms, authoring_workspace_service as workspace
    import sys

    attempt = workspace._attempt_for_run(ws, base['run_id'])
    if (attempt['version_id'] != base['version_id'] or not ws['current'] and
            not workspace._editable_partial_source(conn, ws, sys.modules[__name__], attempt,
                user_id=user_id, is_admin=is_admin)):
        raise AuthoringFormError('workspace_attempt_invalid', 409)
    form, text, edits, file_ids, _, feedback = workspace.revision_inputs(
        conn, ws, sys.modules[__name__], attempt, user_id=user_id, is_admin=is_admin)
    source = forms._owned(conn, attempt['source_draft_id'], user_id)
    checkpoint = source['generation_json']['workspace_checkpoint']
    answers = bridge.core_answers(checkpoint)
    for standard in answers['C3']['standards']:
        standard['file_ids'] = [file_id for file_id in standard['file_ids'] if file_id in file_ids]
    raw = form.model_copy(update=dict(authoring_entry=AuthoringEntry(original_text=text, route='encounter'),
                                      basis_file_ids=file_ids)).model_dump()
    quotes = deepcopy((checkpoint.get('declarations') or {}).get('quotes', {}))
    trial_bridge = source['generation_json'].get('runtime_bridge') or {}
    changes = None
    operations = {c['mark_id']: (c.get('self_edit') or {}).get('operation') for c in feedback.get('changes', [])}
    if (len(edits) == 1 and operations.get(edits[0][3]) == 'replace'
            and set(file_ids) == set(form.basis_file_ids) and not calculation.requested(checkpoint)):
        change = _locate_edit(form.authoring_entry.original_text, text, edits[0], answers, quotes,
                              (trial_bridge.get('confirmation') or {}).get('columns') or [])
        changes = change and [change]
    draft = dict(base=base, feedback_digest=digest(feedback), form=raw, answers=list(answers.values()),
        quotes={k: quote for k, quote in quotes.items() if quote in text},
        confirmed=[key for key in light.ORDER if key not in {c['key'] for c in changes}] if changes else [],
        base_aspect_ids=[a['id'] for a in answers['C1']['aspects']],
        independent=not calculation.requested(checkpoint), display_accepted=True, preparations=required_preparations(text),
        calculation_quotes={role: quote for role, quote in checkpoint['declarations'].get('calculation_quotes', {}).items()
                            if quote in text} if calculation.requested(checkpoint) else None,
        calculation_choices=(source['generation_json'].get('runtime_bridge') or {}).get('calculation_choices'))
    if changes:
        # Only the requirement holding the edited sentence needs a new look; the
        # confirmed trial choices are re-validated against the revised version on save.
        draft.update(revision_changes=changes,
                     revision_source=dict(checkpoint=deepcopy(checkpoint), bridge=deepcopy(trial_bridge)))
    # Exact replay of an unchanged revision keeps its in-progress confirmations.
    existing = ws.get('adapter_draft') or {}
    if existing.get('base') != base or existing.get('feedback_digest') != draft['feedback_digest']:
        ws['adapter_draft'] = draft


_ID_FIELDS = {'key', 'id', 'aspect_id', 'mode', 'label_id', 'overview', 'adapter'}


def _text_fields(value):
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for name, item in items:
        if isinstance(item, str) and isinstance(name, str) and name not in _ID_FIELDS:
            yield value, name
        elif isinstance(item, (dict, list)):
            yield from _text_fields(item)


# Requirements read by the trial choices (scope suggestion C1/C2/C5/C6, background
# C4, result words C10). An edit to them always goes back to the full form.
MATERIAL_DEPENDENCIES = ('C1', 'C2', 'C4', 'C5', 'C6', 'C10')


def _locate_edit(original, text, edit, answers, quotes, columns):
    """Prove that one replaced sentence lies inside one requirement's own quote.

    Deterministic only. The requirement must not feed the trial choices, its
    quote must occur once and contain the edited span at the same position, the
    old text must occur once across all requirement fields, no course-note column
    may be bound to the edited judgement standard, and the revised quote must read
    back at that position.
    Returns None otherwise (the author re-checks the full form); mutates answers
    and quotes only on success.
    """
    start, end, after, _ = edit
    before = utf16_slice(original, start, end)
    fields = deepcopy(answers)
    found = [(key, box, name) for key in light.ORDER for box, name in _text_fields(fields[key]) if before in box[name]]
    if not before.strip() or len(found) != 1 or found[0][1][found[0][2]].count(before) != 1:
        return None
    key, box, name = found[0]
    quote = quotes.get(key) or ''
    if (key in MATERIAL_DEPENDENCIES or original.count(quote) != 1 or quote.count(before) != 1
            or key == 'C3' and any(box.get('aspect_id') in column.get('aspect_ids', []) for column in columns)):
        return None
    q0 = utf16_length(original[:original.index(quote)])
    if start - q0 != utf16_length(quote[:quote.index(before)]):
        return None
    for owner, other in quotes.items():
        index = original.find(other) if other and owner != key else -1
        while index >= 0:
            o0 = utf16_length(original[:index])
            if o0 < end and start < o0 + utf16_length(other):
                return None
            index = original.find(other, index + 1)
    revised = quote.replace(before, after)
    if utf16_slice(text, q0, q0 + utf16_length(revised)) != revised:
        return None
    box[name] = box[name].replace(before, after)
    answers.update(fields)
    quotes[key] = revised
    return dict(key=key, before=before, after=after)


def _material_inputs_changed(old, new, columns):
    before, after = bridge.core_answers(old), bridge.core_answers(new)
    if any(before[key] != after[key] for key in MATERIAL_DEPENDENCIES):
        return True
    # Columns are bound to aspects; any change to a bound judgement standard means re-check.
    standards = {s['aspect_id']: s for s in after['C3']['standards']}
    changed = {s['aspect_id'] for s in before['C3']['standards'] if standards.get(s['aspect_id']) != s}
    return any(changed & set(column.get('aspect_ids', [])) for column in columns)


REBIND_NOTICE = '原来的试跑设置已保留，这处改动后需要重新核对'


def _carry_bridge(conn, draft, source, checkpoint, *, user_id, is_admin):
    """Re-bind the trial choices confirmed for the previous version to the revised one.

    Every dependency is re-validated (scope quote and fields, background sources,
    result words, reference and material choices, sample content and access). If
    all still hold the choices stay confirmed; otherwise they stay visible but the
    author re-checks the sample and confirms again.
    """
    from app.services import authoring_target_scope as target_scope
    state = source['bridge']
    if not state.get('workspace_confirmed') or calculation.requested(checkpoint):
        return
    state = deepcopy(state)
    for key in ('workspace_confirmed', 'workspace_sample_reviews'):
        state.pop(key, None)
    state['revision'] += 1
    draft['bridge'] = state
    c = state['confirmation']
    c['checkpoint_id'] = checkpoint['checkpoint_id']
    try:
        if _material_inputs_changed(source['checkpoint'], checkpoint, c.get('columns') or []):
            bridge.fail('bridge_material_inputs_changed', '检查范围、参考记录、结果用词或病程栏目依据已修改，请重新核对试跑材料。')
        caps = bridge.load_capabilities(conn, user_id=user_id, is_admin=is_admin)
        if saved := state.get('target_suggestion'):
            output = {k: deepcopy(saved[k]) for k in target_scope.TargetScopeOutput.model_fields if k in saved}
            if 'nonmatching_policy' not in output and 'nonmatching_author_quote' not in output:
                output.update(nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None)
            try:
                resealed = target_scope.proposal(checkpoint, caps, output)
            except ValueError:
                bridge.fail('bridge_target_scope_changed', '检查范围的要求已变化，请重新理解范围。')
            state['target_suggestion'] = resealed
            for box in (c['target'], state.get('last_author_scope_samples') or {}):
                if box.get('scope_proposal_hash') == saved['proposal_hash']:
                    box['scope_proposal_hash'] = resealed['proposal_hash']
        valid = bridge.validate_confirmation(checkpoint, c, caps, complete=True,
                                             target_suggestion=state.get('target_suggestion'))
        resolved = bridge._resolve_confirmed_inputs(conn, checkpoint, caps, valid, state, user_id=user_id, complete=True)
        samples = bridge.validate_samples(conn, valid, caps, user_id=user_id, is_admin=is_admin, prior=state['samples'],
            checkpoint=checkpoint, target_suggestion=state.get('target_suggestion'), state=state, resolved_inputs=resolved)
    except (AuthoringFormError, HTTPException) as exc:
        message = exc.detail.get('message') if isinstance(exc.detail, dict) else None
        draft.update(rebind_failed=True, rebind_notice=REBIND_NOTICE + (f'：{message}' if message else '。'))
        return
    state.update(confirmation=valid, samples=samples, workspace_confirmed=True,
        confirmation_hash=digest(bridge.effective_confirmation(valid, checkpoint)),
        checkpoint_hash=bridge.effective_checkpoint_hash(checkpoint),
        workspace_sample_reviews={r['version_id']: dict(scope=_sample_scope(valid), identity=r['identity'])
                                  for r in samples})


def prepare_revision(conn, ws, previous, form, text, file_ids, feedback, **actor):
    base = dict(version_id=previous['version_id'], run_id=previous['run_id'])
    draft = _draft_for_action(ws, base)
    if (draft['feedback_digest'] != digest(feedback) or draft['form']['authoring_entry']['original_text'] != text
            or set(draft['form']['basis_file_ids']) != set(file_ids)):
        raise AuthoringFormError('workspace_revision_confirmation_required', 409)
    amended = form.model_copy(update=dict(authoring_entry=AuthoringEntry(original_text=text, route='encounter')))
    prepared, shape, fields = _freeze(conn, ws, amended, previous['material'], draft, **actor)
    if shape == previous['shape']:
        return None, None, None
    return prepared, shape, fields


def finish_attempt(ws, attempt):
    ws.pop('adapter_draft', None)


def prepare_version(conn, source, *, user_id, is_admin):
    actor = dict(form_draft_id=str(source['form_draft_id']), expected_revision=source['revision'],
                 user_id=user_id, is_admin=is_admin, workspace_source=True)
    prepared = bridge.prepare_bridge(conn, **actor)
    return bridge.generate_bridge(conn, prepared_hash=prepared['prepared_hash'],
        checks_review_hash=prepared['checks_review_hash'], **actor)


def verify_version_source(version, source, row, generation, form):
    try:
        exact = reference_scope._exact_bridge_generation(row, source)
        checkpoint = row['generation_json']['workspace_checkpoint']
        spec = exact['candidate']['skill_spec']
        marker = source['runtime_bridge']
        return (exact == generation and checkpoint['original_digest'] == digest(form.authoring_entry.original_text)
            and bridge.effective_checkpoint_hash(checkpoint) == marker['checkpoint_hash']
            and version['logic_notes'] == spec['system_prompt']
            and any(part['path'] == bridge.RULES_PATH and part['content'] == version['logic_notes']
                    for part in spec['bundle_files']))
    except (KeyError, TypeError, ValueError):
        return False


def matches_preview_source(version, author_text):
    return bool((reference_scope.meta(version).get('form_source') or {}).get('runtime_bridge'))


def validate_trial_basis(conn, basis, attempt, *, user_id, is_admin):
    try:
        reference_scope.validate_source(conn, basis)
        members = basis['members']
        if (reference_scope.validate_members(conn, members, user_id=user_id, is_admin=is_admin)
                or reference_scope.readiness_identity(conn, members) != attempt['reference_readiness']):
            raise ValueError('workspace_reference_changed')
    except ValueError:
        bridge.fail('workspace_reference_changed', '所选资料已经变化，请重新核对试跑材料。')


def resolve_material(conn, material, *, user_id):
    from app.services.patient_record_run_context import authorized_version, load_user

    if material.get('adapter_key') != KEY:
        raise AuthoringFormError('workspace_material_invalid')
    version, parse = authorized_version(conn, material['material_id'], legacy_material_revision(material), load_user(conn, user_id))
    parse_id = str(parse['parse_run_id'])
    if material.get('source_revision') not in (None, parse_id):
        raise AuthoringFormError('workspace_material_changed', 409)
    return dict(adapter_key=KEY, material_id=material['material_id'], material_revision=str(version['version_id']),
                source_revision=parse_id, source_kind=version.get('source_kind'))


def build_preview_request(version, material):
    from app.services.patient_record_skill_input import schema_fields

    schema = loads_json(version.get('output_schema_json'), {}) or {}
    selections = (schema.get('result_contract') or {}).get('source_rows', {}).get('selections', [])
    expected = 'pdf' if selections and selections[0].get('raw_projection') else 'mda_medcase'
    if material.get('source_kind') != expected:
        bridge.fail('workspace_material_source_changed', '这份病历的来源跟这项检查要求的不一样，请选同一来源的病历。')
    fields = [field for field in schema_fields(version) if field.get('type') == 'encounter']
    if len(fields) != 1:
        raise AuthoringFormError('workspace_material_invalid')
    return dict(inputs={fields[0]['key']: dict(encounter_id=material['material_id'],
        version_id=material['material_revision'])})


def _result(preview):
    if not preview:
        return {}
    report = preview.get('workspace_result')
    return report if isinstance(report, dict) and report.get('schema_version') == 'check_items/v1' else {}


def project_preview(run_id, preview):
    from app.services.report_blueprint_service import (
        coverage_objects, material_name, presentation_text, recommendation_text, status as report_status,
    )

    report = _result(preview)
    objects = coverage_objects(report)
    labels = report_status_labels(report)
    calculations = report.get('calculation_segments') or {}
    segments = {section['object_id']: section for section in calculations.get('objects', [])}
    parts = []
    for item in report.get('items', []):
        status = report_status(item)
        name = material_name(item, objects.get(item.get('object_id')))
        label = item.get('check_label') or item.get('title') or '检查项'
        conclusion = labels[status]
        withheld = item.get('adoption_status') in ('rejected', 'not_adopted')
        reason = ('本项没有可发布的结果。' if withheld else presentation_text(item.get('reason'), item, verdict=conclusion)
                  if status in ('issue', 'manual_required', 'not_checked') else '')
        advice = '' if withheld else recommendation_text(item, labels)
        basis = [source for citation in item.get('basis') or []
                 for source in (citation, *(citation.get('calculation_witnesses') or ()))
                 if source.get('excerpt') or source.get('quote')]
        source_ids = [digest({key: citation[key] for key in ('role', 'quote', 'excerpt', 'page', 'page_no',
            'version_id', 'parse_run_id', 'document_id', 'doc_id', 'file_id', 'locator', 'start', 'end')
            if key in citation})
            for citation in basis]
        part = dict(name=name, label=label, status=status, conclusion=conclusion, reason=reason, advice=advice)
        if segment := segments.get(item['object_id']):
            outputs = [part for part in segment['outputs'] if item['check_id'] in part['check_ids']]
            if outputs:
                dates = next((output['value'].get('dates') for output in outputs
                              if output['step_id'] == 'segments'), None)
                part['calculation'] = dict(material=calculations['material'], members=segment['members'],
                    dates=dates, outputs=outputs, check_id=item['check_id'])
        text = ' · '.join(str(value) for value in (name, label, conclusion, reason, advice) if value)
        parts.append((item['object_id'] + ':' + item['check_id'], text, source_ids, part))
    return result_units(run_id, parts)


def self_edit_scopes(version, _shape, text, unit_id):
    from app.services.authoring_workspace_core import check_edit_scopes, check_instructions

    checks = [(key, label, [instruction.removeprefix(label + '\n'), *instruction.splitlines()[1:]])
              for key, (label, instruction) in check_instructions(version).items()]
    return check_edit_scopes(text, checks, unit_id)


def self_edit_instructions(_conn, version, _targets):
    from app.services.authoring_workspace_core import check_instructions

    return check_instructions(version)


def compare_results(before, after):
    from app.services.authoring_workspace_calculation import compare_segments

    if any((item.get('reader_parts') or {}).get('calculation') for item in [*before, *after]):
        return compare_segments(before, after)
    old, new = ({item['unit_id']: item for item in rows} for rows in (before, after))
    rows = []
    for key in dict.fromkeys([*new, *old]):
        left, right = old.get(key), new.get(key)
        if (left and right and left['reader_parts'] == right['reader_parts'] and left['source_ids'] == right['source_ids']):
            continue
        rows.append(dict(before=[key] if left else [], after=[key] if right else [], changed=True))
    return [dict(key='items', rows=rows)]


def assess_progress(preview):
    # A trial with any item result becomes the current one: its incomplete
    # items are stated in place, and the publish gate (trial_proof) decides review.
    return preview['status'] == 'success' and bool(_result(preview).get('items'))


def assess_run(preview):
    completion = preview.get('result_completion') or {}
    report = _result(preview)
    keys = {(item['object_id'], item['check_id']) for item in report.get('items', [])}
    return (preview['status'] == 'success' and completion.get('state') == 'complete'
        and completion.get('coverage_known') is True and bool(keys)
        and len(keys) == len(report['items']) == report['completion'].get('expected_pairs'))


def assess_revision_base(conn, preview):
    return bool(preview and preview['status'] == 'success' and not preview.get('cancel_requested_at')
        and any(item_status(item) != 'not_checked' or item.get('basis') for item in _result(preview).get('items', [])))


def assess_review(conn, skill_id, version_id, run_id):
    from fastapi import HTTPException
    from app.services.patient_record_publish_service import trial_proof

    try:
        trial_proof(conn, skill_id, version_id, run_id, lock=False)
    except (HTTPException, ValueError):
        return False
    return True


def _calculation_options(conn, ws, draft, context, *, user_id, is_admin):
    state = bridge._state(context.row)
    confirmation = state.get('confirmation') or {}
    choices = state.get('calculation_choices') or draft.get('calculation_choices')
    background_gaps = calculation.undelivered_background(context.checkpoint)
    ready = bool(not background_gaps and state.get('workspace_confirmed') and confirmation.get('calculation_plan'))
    public = dict(calculation=dict(choices=choices, label_categories=confirmation.get('label_categories'),
        background_gaps=background_gaps, supported_facts=calculation.SUPPORTED_FACTS,
        sources=[dict(id=s['id'], label=s['label']) for s in bridge.source_map(context.caps).values()
                 if calculation.eligible(s)]), ready=ready)
    if ready:
        try:
            bridge.validate_samples(conn, confirmation, context.caps, user_id=user_id, is_admin=is_admin,
                                    prior=state['samples'], checkpoint=context.checkpoint)
        except AuthoringFormError as exc:
            public.update(ready=False, material_notice=exc.detail.get('message') if isinstance(exc.detail, dict)
                          else '请重新核对试用材料。')
    return public


def _preview_calculation(conn, row, ws, draft, context, choices, *, base, comparison_material=None,
                         user_id, is_admin, labels=None):
    actor = dict(user_id=user_id, is_admin=is_admin)
    checkpoint = context.checkpoint
    answers = bridge.core_answers(checkpoint)
    # Draft the calculation with provisional display labels. Neither selection
    # nor arithmetic uses these; confirm_material validates the actual labels.
    categories = labels if labels is not None else {
        label['id']: label['word'] if label['word'] in bridge.CATEGORY_LABELS else 'manual_required'
        for label in answers['C10']['labels']}
    confirmation = calculation.make_confirmation(checkpoint, context.caps, choices, categories)
    if checkpoint['reference_bindings']:
        bridge.fail('workspace_calculation_references_unsupported', '目前这个计算入口还不能选择外部依据的范围。', 422)
    result = calculation.material_preview(conn, checkpoint, context.caps, confirmation, **actor)
    material = result['binding']
    previous_result = None
    if base:
        from app.services import authoring_workspace_service as workspace
        previous = workspace._attempt_for_run(ws, base['run_id'])
        if previous['version_id'] != base['version_id'] or previous['material'] != material:
            bridge.fail('workspace_material_changed', '修订时请使用上次试跑的同一份病历。')
        previous_preview = workspace._preview(conn, previous, **actor)
        if previous_preview is None:
            bridge.fail('workspace_source_changed', '无法读回上一版的试跑，请重新打开结果。')
        previous_result = _result(previous_preview).get('calculation_segments')
    from app.services.packet_fixed_calculation import reader_calculation

    fixed = result['fixed']
    def projection(preview):
        fixed = preview['fixed']
        return reader_calculation(fixed['receipt'], [dict(obj, object_id=oid) for oid, obj in fixed['objects'].items()],
                                  preview['binding']['material_id'])

    public = dict(projection(result), input_rows=sum(row['data_type'] != 'CASE_INFO' for row in fixed['source_rows']))
    decisions = fixed['receipt']['core_receipt']['steps']['segments-rows']['decisions']
    public['scope_counts'] = {decision: sum(row['decision'] == decision for row in decisions)
                              for decision in ('include', 'exclude', 'pending')}
    if previous_result is not None:
        public['previous'] = previous_result
    comparison_identity = None
    if comparison_material is not None:
        material = resolve_material(conn, comparison_material, user_id=user_id)
        other = calculation.material_preview(conn, checkpoint, context.caps, confirmation, material=material, **actor)
        other_fixed = other['fixed']
        public['comparison_material'] = other['binding']
        comparison_identity = [other['binding'], other['identity'], other_fixed['receipt']['receipt_hash']]
        public['comparison'] = projection(other)
    public['hash'] = digest([ws['root_id'], ws['workspace_revision'], base, bridge.effective_checkpoint_hash(checkpoint),
        choices.model_dump(mode='json'), result['binding'], result['identity'], fixed['receipt']['receipt_hash'],
        comparison_identity])
    return public, confirmation, result['binding']


def _confirm_calculation(conn, row, ws, draft, context, payload, *, base, request_id, user_id, is_admin):
    args = calculation.Confirmation.model_validate(payload)
    actor = dict(user_id=user_id, is_admin=is_admin)
    result, confirmation, material = _preview_calculation(conn, row, ws, draft, context, args.choices,
        base=base, labels=args.label_categories, comparison_material=payload['comparison_material'], **actor)
    if result['hash'] != args.preview_hash:
        bridge.fail('workspace_calculation_preview_changed', '选择或原始记录已经变化，请重新试算。')
    bridge.validate_confirmation(context.checkpoint, confirmation, context.caps, complete=True)
    bridge._validate_references(conn, context.row, context.checkpoint, **actor)
    state = bridge._state(context.row)
    bridge.save_bridge(conn, form_draft_id=ws['root_id'], context=context, payload=dict(confirmation=confirmation,
        request_id=request_id, expected_revision=row['revision'], expected_bridge_revision=state['revision']), **actor)
    saved = bridge._state(context.row)
    saved.update(workspace_confirmed=True, calculation_choices=args.choices.model_dump(mode='json'))
    draft['bridge'] = saved
    draft['capabilities_hash'] = bridge.capabilities_hash(context.caps)
    if base is None:
        ws['materials']['primary'] = material
    return result
