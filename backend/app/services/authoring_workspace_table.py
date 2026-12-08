"""Author-confirmed table inspection over the existing check-items runtime."""
from copy import deepcopy
from pathlib import Path
import re
import sys
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError, model_validator

from app.core.database import fetch_one, loads_json
from app.schemas.report_blueprint import JudgmentBinding
from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import authoring_workspace_checking as ledger
from app.services.authoring_annotation_service import locate_quote
from app.services.authoring_form_service import AuthoringFormError
from app.services.check_items_contract import ItemIdentityError, normalize_required_reference_tools
from app.services.result_display import STATUS_LABELS
from app.services.skill_reference_scope_service import digest
from app.services import workspace_material_binding as bindings

KEY = 'table-checking'
POLICY_KEY = 'table_input_policy'
READ_ACTIONS = {'inspect_material', 'preview_material'}
ACTIONS = READ_ACTIONS | {'organize_checks', 'save_requirements', 'confirm_material', 'confirm_text',
                          'open_revision', 'cancel_revision'}
LABELS = {code: STATUS_LABELS[code] for code in ('issue', 'manual_required', 'no_concern', 'not_checked')}
REVIEW_ON_PUBLISH = True
# The check quote comes from identification, so an edited description is understood again.
REIDENTIFY_AFTER_DESCRIPTION_EDIT = True


class Request(BaseModel):
    model_config = {'extra': 'forbid'}


class InputPolicy(Request):
    schema_version: Literal['table-input/v1'] = 'table-input/v1'
    grouping: Literal['row', 'group']
    group_key_field: str | None = Field(default=None, min_length=1, max_length=128)
    group_continuation: Literal['previous', 'unconfirmed'] | None = None
    check_fields: dict[str, list[str]] = Field(min_length=1, max_length=100)
    input_gaps: Literal['local'] = 'local'
    calculation_mapping: Literal[False] = False
    formats: tuple[Literal['.xlsx'], Literal['.csv'], Literal['.tsv']] = ('.xlsx', '.csv', '.tsv')

    @model_validator(mode='after')
    def confirm_grouping(self):
        if (self.grouping == 'group') != bool(self.group_key_field and self.group_continuation):
            raise ValueError('分组时请同时确认编号列和空编号处理。')
        if self.grouping == 'row' and (self.group_key_field or self.group_continuation):
            raise ValueError('逐行检查和按编号合组只能选一种。')
        if any(not values or len(values) != len(set(values)) or any(
                not field.strip() or len(field) > 128 or field != field.strip() for field in values)
                for values in self.check_fields.values()):
            raise ValueError('请为每项确认要看的列。')
        return self


class Check(Request):
    check_id: str = Field(min_length=1, max_length=64, pattern=r'^[a-zA-Z][a-zA-Z0-9_.-]*$')
    label: str = Field(min_length=1, max_length=120)
    instruction: str = Field(min_length=1, max_length=262144)
    source_quote: str = Field(min_length=1, max_length=262144)
    supplemental_source_quotes: list[str] = Field(default_factory=list, max_length=100)
    no_concern_basis_roles: list[Literal['object_original', 'reference_original']] = Field(
        default_factory=lambda: ['object_original'], min_length=1, max_length=2)
    no_concern_requires_tools: list[str] | None = Field(default=None, max_length=10)


class Inspect(Request):
    file_id: UUID
    sheet: str | None = Field(default=None, max_length=200)


class Requirements(Request):
    checks: list[Check] = Field(min_length=1, max_length=100)
    policy: InputPolicy
    labels: dict[str, str] = Field(min_length=4, max_length=4)
    file_ids: list[UUID] = Field(default_factory=list, max_length=100)
    report_judgment: JudgmentBinding | None = None
    discard_output_samples: bool = Field(default=False, strict=True)
    confirmed: bool = Field(strict=True)
    original_grouping: Literal['row', 'group', 'unspecified'] | None = None
    replace_grouping_quote: str | None = Field(default=None, min_length=1, max_length=4000)
    table_selection: Inspect | None = None


class Mapping(Request):
    sheet: str = Field(min_length=1, max_length=200)
    header_rows: list[int] = Field(min_length=1, max_length=2)
    data_start_row: int = Field(ge=2, strict=True)
    column_mapping: dict[str, str] = Field(min_length=1, max_length=256)
    mapping_version: Literal['user-table-coordinates/v1'] = 'user-table-coordinates/v1'


class Material(Request):
    file_id: UUID
    mapping: Mapping


class Selection(Material):
    rows: list[int] = Field(min_length=1, max_length=5000)
    material_hash: str = Field(pattern=r'^[a-f0-9]{64}$')
    slot: Literal['primary', 'secondary'] = 'primary'


class EnteredText(Request):
    text: str = Field(min_length=1, max_length=60000)
    one_object: Literal[True]
    slot: Literal['primary', 'secondary'] = 'primary'


check_entry = ledger.check_entry
project_preview = ledger.project_preview
assess_revision_base = ledger.assess_revision_base
compare_results = ledger.compare_results
validate_trial_basis = ledger.validate_trial_basis


def retires_form(form, *, assist=None):
    # Questionnaire drafts have their own receipts and completion path.
    return (form.get('mode', 'ability') == 'ability' and form.get('processing') == 'table'
            and not form.get('authoring_questions'))


def editable_form(form):
    if (not isinstance(form, AuthoringFormInput) or not form.authoring_entry
            or not form.authoring_entry.original_text.strip() or form.body is not None
            or form.operation or form.decision or form.authoring_questions is not None
            or any(asset.role not in ('input_sample', 'output_sample') for asset in form.assets)):
        raise AuthoringFormError('workspace_entry_unsupported')
    return AuthoringFormInput(name=form.name, processing='table', basis_file_ids=form.basis_file_ids,
        assets=form.assets, authoring_entry=AuthoringEntry(original_text=form.authoring_entry.original_text,
                                                          route='table'))


ENTRY_ROUTES = ('table',)


def _check_excerpt(original, candidate):
    if not isinstance(candidate, str) or not candidate.strip():
        return ''
    if locate_quote(original, candidate).status == 'unique':
        return candidate
    # The form suggestion joins independent source spans with newlines.
    # Recover an exact span only when whitespace is all that separates them.
    lines = [line.strip() for line in candidate.splitlines() if line.strip()]
    if len(lines) < 2:
        return ''
    pattern = r'\s*'.join(re.escape(line) for line in lines)
    matches = re.finditer(r'(?=(' + pattern + r'))', original)
    first = next(matches, None)
    return first[1] if first is not None and next(matches, None) is None else ''


def identify(form, suggestion):
    if suggestion.get('processing') != 'table':
        return None
    intent = suggestion.get('task_intent') or {}
    if suggestion.get('batch_plan') or suggestion.get('multi_step'):
        return None
    if intent.get('kind') != 'checking':
        from app.services.authoring_workspace_core import IdentificationQuestion
        return IdentificationQuestion('table-work', intent.get('clarification_question') or
            '每组直接按你写的规则检查，还是要调用另一项已有能力？',
            tuple(intent.get('source_quotes') or ()))
    selected = editable_form(form.model_copy(update={'name': suggestion.get('name') or form.name}))
    original = selected.authoring_entry.original_text
    return selected, dict(adapter_draft=dict(check_text=_check_excerpt(original, suggestion['sections'].get('checks'))))


def _parse(model, payload):
    try:
        return model.model_validate(payload).model_dump(mode='json', exclude_none=True)
    except ValidationError as exc:
        raise AuthoringFormError('workspace_action_input_invalid', detail=dict(
            code='workspace_action_input_invalid', fields=['.'.join(map(str, e['loc'])) for e in exc.errors()])) from exc


def judgment_source_text(text, settings):
    ids = set(settings.get('judgment_check_ids', ()))
    quotes = dict.fromkeys(check['source_quote'] for check in settings.get('checks', ()) if check['check_id'] in ids)
    return '\n\n'.join([text, *(quote for quote in quotes if quote not in text)])


def _validate_check_quotes(text, checks, replacement, judgment_ids=()):
    augmented = judgment_source_text(text, dict(checks=checks, judgment_check_ids=judgment_ids))
    replaced = locate_quote(text, replacement) if replacement else None
    if replaced and replaced.status != 'unique':
        code = 'workspace_table_grouping_quote_invalid'
        raise AuthoringFormError(code, detail=dict(code=code, fields=['replace_grouping_quote']))
    for index, check in enumerate(checks):
        quotes = [('source_quote', check['source_quote']), *(
            (f'supplemental_source_quotes.{position}', quote)
            for position, quote in enumerate(check.get('supplemental_source_quotes', []))
        )]
        if check['check_id'] in judgment_ids:
            _, quote = quotes.pop(0)
            original = locate_quote(text, quote)
            if (not quote.strip() or check['instruction'] != '\n'.join([quote, *(value for _, value in quotes)])
                    or locate_quote(augmented, quote).status != 'unique'
                    or (replaced and original.status == 'unique' and original.start_utf16 < replaced.end_utf16
                        and replaced.start_utf16 < original.end_utf16)):
                raise AuthoringFormError('workspace_judgment_rule_invalid', 422)
        for field, quote in quotes:
            anchor = locate_quote(text, quote) if quote else None
            if not anchor or anchor.status != 'unique':
                code = 'workspace_check_quote_invalid'
                raise AuthoringFormError(code, detail=dict(code=code, fields=[f'checks.{index}.{field}']))
            if (replaced and anchor.start_utf16 < replaced.end_utf16
                    and replaced.start_utf16 < anchor.end_utf16):
                code = 'workspace_table_check_quote_replaced'
                raise AuthoringFormError(code, 422, detail=dict(code=code, message=(
                    f'「{check["label"]}」引用了要替换的行组规则。请在这一项的原句中只保留仍有效的原话，再确认。')))


def _settings(form, args, previous, *, judgment_ids=()):
    text = form.authoring_entry.original_text
    checks, policy, labels = args['checks'], args['policy'], args['labels']
    ids = {check['check_id'] for check in checks}
    if not args['confirmed'] or ids != policy['check_fields'].keys() or len(ids) != len(checks):
        raise AuthoringFormError('workspace_requirements_unconfirmed', 422)
    if labels.keys() != LABELS.keys():
        code = 'workspace_requirements_unconfirmed'
        raise AuthoringFormError(code, detail=dict(code=code, fields=['labels']))
    if invalid_labels := [f'labels.{code}' for code, label in labels.items() if not label.strip() or len(label) > 80]:
        code = 'workspace_requirements_unconfirmed'
        raise AuthoringFormError(code, detail=dict(code=code, fields=invalid_labels))
    original = args.get('original_grouping')
    replacement = args.get('replace_grouping_quote')
    conflicts = original in ('row', 'group') and original != policy['grouping']
    if not original or bool(replacement) != conflicts:
        raise AuthoringFormError('workspace_table_grouping_confirmation_required', 422)
    judgment_ids = ids.intersection(judgment_ids)
    binding = args.get('report_judgment')
    if binding and binding['editor_id'] in ids and all(
            check['check_id'] != binding['editor_id'] for check in previous):
        judgment_ids.add(binding['editor_id'])
    _validate_check_quotes(text, checks, replacement, judgment_ids)
    old = {check['source_quote']: check['check_id'] for check in previous}
    for check in checks:
        if check['source_quote'] in old and check['check_id'] != old[check['source_quote']]:
            raise AuthoringFormError('workspace_check_id_changed', 409)
        if tools := check.get('no_concern_requires_tools'):
            check['no_concern_requires_tools'] = normalize_required_reference_tools(tools)
        else:
            check.pop('no_concern_requires_tools', None)
        if not check.get('supplemental_source_quotes'):
            check.pop('supplemental_source_quotes', None)
    return dict(author_hash=digest(text), checks=checks, policy=policy, labels=labels,
                original_grouping=original,
                **({'judgment_check_ids': sorted(judgment_ids)} if judgment_ids else {}),
                **({'replace_grouping_quote': replacement} if replacement else {}))


def _form(form, settings):
    return form.model_copy(update=dict(purpose='核对表内记录', input='逐组核对原表',
        checks='\n'.join(check['source_quote'] for check in settings['checks']),
        output='列出有问题、需人工及未完成的检查，正常项计数', batch_report=None))


def policy_for(version):
    schema = loads_json(version.get('output_schema_json') or version.get('output_schema'), {}) or {}
    return schema.get(POLICY_KEY)


def confirmed_mapping(mapping, policy, *, physical_only=False):
    """Validate the physical mapping against an independently confirmed version policy."""
    physical = _parse(Mapping, {k: v for k, v in mapping.items() if k in Mapping.model_fields})
    physical['column_mapping'] = {key: value.upper() for key, value in physical['column_mapping'].items()}
    required = {field for fields in policy['check_fields'].values() for field in fields}
    group = policy.get('group_key_field')
    if group:
        required.add(group)
    if (required - physical['column_mapping'].keys() or mapping.get('supply_days_mapping')
            or (not physical_only and any(k in mapping and mapping[k] != policy.get(k)
                for k in ('group_key_field', 'group_continuation')))):
        raise AuthoringFormError('workspace_material_mapping_changed', 422)
    return {**physical, **{k: policy[k] for k in ('group_key_field', 'group_continuation') if k in policy}}


def _read(conn, file_id, mapping, user_id):
    from app.services.user_table_review import read_material

    try:
        return read_material(conn, dict(file=file_id, mapping=mapping), user_id, allow_partial=True)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        from app.services.table_review_entry_service import preparation_error_code
        raise AuthoringFormError(preparation_error_code(exc), 422) from exc


def _material(conn, args, settings, user_id):
    if not settings:
        raise AuthoringFormError('workspace_requirements_unconfirmed', 409)
    mapping = confirmed_mapping(args['mapping'], settings['policy'], physical_only=True)
    return mapping, _read(conn, args['file_id'], mapping, user_id)


def _material_result(material):
    return dict(ready=True, material_hash=digest(material), counts=material['structure_preview'], samples=[
        dict(rows=obj['row_indices'], object_rows=obj['rows'], gaps=obj['gaps'], fields={'分组键': obj['group_key'] or ''},
             group_unknown=obj['group_unknown']) for obj in material['objects']])


def _text_object(text):
    identity = digest(text)
    rows = [dict(row=index, original_text=line) for index, line in enumerate(text.splitlines(), 1) if line.strip()]
    if not rows:
        raise AuthoringFormError('workspace_material_object_invalid', 422)
    return dict(item_key=identity, file_id='input:' + identity, file_hash=identity, sheet='输入文字',
                source_type='entered_text', row_indices=[row['row'] for row in rows], rows=rows, gaps=[])


def _save_selection(ws, receipt, slot):
    revision = digest(receipt)
    selections = ws.setdefault('adapter_materials', {})
    selection_id = next((key for key, value in selections.items() if digest(value) == revision), None) or str(uuid4())
    selections[selection_id] = receipt
    ref = dict(adapter_key=KEY, material_id=selection_id, material_revision=revision)
    ws['materials'][slot] = ref
    return ref


def perform_action(conn, row, ws, action, payload, *, base, request_id, user_id, is_admin):
    from app.services import authoring_workspace_service as workspace
    from app.services import authoring_form_service as forms

    draft = ws.setdefault('adapter_draft', {})
    settings = draft.get('settings') or ws.get('shape')
    form = forms.parse_form(draft.get('form') or row['form_json'])
    if action == 'organize_checks':
        from app.services import general_authoring_session_service as sessions
        original = form.authoring_entry.original_text
        entered = payload.get('text')
        raw = _check_excerpt(original, entered or draft.get('check_text'))
        if entered and not raw:
            raise AuthoringFormError('workspace_check_quote_invalid', 422)
        raw = raw or original
        route = sessions.route_provenance(conn, sessions._resolve_route(conn))
        proposals = sessions.organize_checks(conn, dict(session_id='table_' + request_id,
            authoring_model_provenance=route), raw=raw, user_id=user_id,
            bound_reference_file_ids=form.basis_file_ids, sealed_ledger=True)
        draft['checks'] = [{k: check[k] for k in Check.model_fields if k in check and
                            k not in ('no_concern_requires_tools', 'no_concern_basis_roles')} for check in proposals]
        return None, {'checks': draft['checks']}
    if action == 'save_requirements':
        if ws.get('current') and not draft.get('base'):
            raise AuthoringFormError('workspace_use_feedback', 409)
        args = _parse(Requirements, payload)
        form = form.model_copy(update=dict(basis_file_ids=args['file_ids']))
        forms.validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
        prior = settings or draft.get('prior') or {}
        settings = _settings(form, args, prior.get('checks', []), judgment_ids=prior.get('judgment_check_ids', ()))
        if selection := args.get('table_selection'):
            from app.services.table_review_entry_service import file_path
            file_path(conn, selection['file_id'], user_id, is_admin)
            draft['table_selection'] = selection
        draft.update(settings=settings, form=_form(form, settings).model_dump())
        if binding := args.get('report_judgment'):
            from app.services.report_blueprint_workspace import bind_judgment
            check = next((item for item in settings['checks'] if item['check_id'] == binding['editor_id']), None)
            bind_judgment(ws, binding, binding['editor_id'], (check or {}).get('label'))
        if not draft.get('base'):
            return _form(form, settings), None
        return None, None
    if action == 'open_revision':
        if not base:
            raise AuthoringFormError('workspace_attempt_invalid', 409)
        previous = workspace._attempt_for_run(ws, base['run_id'])
        if previous['version_id'] != base['version_id']:
            raise AuthoringFormError('workspace_attempt_invalid', 409)
        prior, revised, _, files, _, feedback = workspace.revision_inputs(
            conn, ws, sys.modules[__name__], previous, user_id=user_id, is_admin=is_admin)
        if draft.get('base') != base or draft.get('feedback_digest') != digest(feedback):
            amended = prior.model_copy(update=dict(authoring_entry=AuthoringEntry(original_text=revised, route='table'),
                                                  basis_file_ids=files))
            ws['adapter_draft'] = dict(base=base, form=amended.model_dump(), feedback_digest=digest(feedback),
                checks=deepcopy(previous['shape']['checks']), prior=deepcopy(previous['shape']))
        return None, None
    if action == 'cancel_revision':
        ws.pop('adapter_draft', None)
        return None, None
    if action == 'inspect_material':
        from app.services.table_review_entry_service import file_path, inspect_table
        args = _parse(Inspect, payload)
        try:
            inspected = inspect_table(Path(file_path(conn, args['file_id'], user_id, is_admin)), args.get('sheet'), allow_empty_sheet=True)
        except (OSError, ValueError) as exc:
            raise AuthoringFormError('workspace_material_unreadable', 422) from exc
        return None, inspected
    if action == 'confirm_text':
        if not settings:
            raise AuthoringFormError('workspace_requirements_unconfirmed', 409)
        args = _parse(EnteredText, payload)
        obj = _text_object(args['text'])
        receipt = dict(entered_text=args['text'], rows=obj['row_indices'], object_hash=digest(obj),
                       policy_hash=digest(settings['policy']))
        return None, _save_selection(ws, receipt, args['slot'])
    args = _parse(Selection if action == 'confirm_material' else Material, payload)
    mapping, material = _material(conn, args, settings, user_id)
    if action == 'preview_material':
        return None, _material_result(material)
    if action != 'confirm_material':
        raise AuthoringFormError('workspace_action_unavailable', 409)
    if args['material_hash'] != digest(material):
        raise AuthoringFormError('workspace_material_changed', 409)
    selected = next((obj for obj in material['objects'] if obj['row_indices'] == args['rows']), None)
    if selected is None or selected['group_unknown'] or not selected['cell_refs']:
        raise AuthoringFormError('workspace_material_object_invalid', 422)
    receipt = dict(file_id=args['file_id'], file_hash=material['file_hash'], mapping=mapping, rows=args['rows'],
                   object_hash=digest(selected), policy_hash=digest(settings['policy']))
    return None, _save_selection(ws, receipt, args['slot'])


def replay_action(conn, row, ws, action, payload, *, user_id, is_admin):
    if action in ('confirm_material', 'confirm_text'):
        return ws['materials'].get(payload.get('slot', 'primary'))
    if action == 'organize_checks':
        return {'checks': (ws.get('adapter_draft') or {}).get('checks', [])}
    return None


def _selection(conn, ws, material, user_id):
    ref = {k: material.get(k) for k in ('adapter_key', 'material_id', 'material_revision')}
    receipt = (ws.get('adapter_materials') or {}).get(ref['material_id'])
    if ref['adapter_key'] != KEY or not receipt or digest(receipt) != ref['material_revision']:
        raise AuthoringFormError('workspace_material_changed', 409)
    if 'entered_text' in receipt:
        obj = _text_object(receipt['entered_text'])
        if digest(obj) != receipt['object_hash']:
            raise AuthoringFormError('workspace_material_changed', 409)
        return ref, receipt, {}, obj
    inputs = dict(file=receipt['file_id'], mapping=receipt['mapping'])
    prepared = _read(conn, receipt['file_id'], receipt['mapping'], user_id)
    obj = next((obj for obj in prepared['objects'] if obj['row_indices'] == receipt['rows']), None)
    if prepared['file_hash'] != receipt['file_hash'] or not obj or digest(obj) != receipt['object_hash']:
        raise AuthoringFormError('workspace_material_changed', 409)
    return ref, receipt, inputs, obj


def resolve_workspace_material(conn, ws, material, *, user_id):
    return _selection(conn, ws, material, user_id)[0]


def project_workspace(conn, row, ws, **actor):
    draft = ws.get('adapter_draft') or {}
    form = draft.get('form') or row['form_json']
    return dict(settings=draft.get('settings') or draft.get('prior') or ws.get('shape'),
                check_text=_check_excerpt(form['authoring_entry']['original_text'], draft.get('check_text')),
                checks=draft.get('checks'), base=draft.get('base'),
                revision_text=form['authoring_entry']['original_text'] if draft.get('base') else None,
                file_ids=form.get('basis_file_ids', []),
                table_selection=draft.get('table_selection'),
                output_sample_count=sum(a['role'] == 'output_sample' for a in form.get('assets', [])),
                input_sample_id=next((a['file_id'] for a in form.get('assets', []) if a['role'] == 'input_sample'), None),
                selected_rows={k: ws['adapter_materials'][ref['material_id']]['rows']
                               for k, ref in ws['materials'].items()},
                selected_files={k: ws['adapter_materials'][ref['material_id']].get('file_id')
                                for k, ref in ws['materials'].items()},
                selected_sheets={k: ws['adapter_materials'][ref['material_id']].get('mapping', {}).get('sheet')
                                 for k, ref in ws['materials'].items()},
                requirements_confirmed=bool(draft.get('settings') or not draft.get('base') and ws.get('shape')),
                ready=bool((draft.get('settings') or not draft.get('base') and ws.get('shape'))
                           and ws['materials'].get('primary')))


def prepare_form(form, shape):
    raise AuthoringFormError('workspace_requirements_unconfirmed', 409)


def _freeze(conn, ws, form, material, draft, *, user_id):
    settings = draft.get('settings')
    if (not settings or not material or any(asset.role not in ('input_sample', 'output_sample') for asset in form.assets)
            or settings['author_hash'] != digest(form.authoring_entry.original_text)):
        raise AuthoringFormError('workspace_requirements_unconfirmed', 409)
    if replacement := settings.get('replace_grouping_quote'):
        _validate_check_quotes(form.authoring_entry.original_text, settings['checks'], replacement,
                               settings.get('judgment_check_ids', ()))
    _, receipt, _, _ = _selection(conn, ws, material, user_id)
    if receipt['policy_hash'] != digest(settings['policy']):
        raise AuthoringFormError('workspace_material_mapping_changed', 409)
    return _form(form.model_copy(update={'assets': []}), settings), settings, dict(generations=[], confirmed_checklist=settings)


def prepare_initial(conn, ws, form, material, *, user_id, is_admin):
    return _freeze(conn, ws, form, material, ws.get('adapter_draft') or {}, user_id=user_id)


def prepare_revision(conn, ws, previous, form, text, file_ids, feedback, *, user_id, is_admin):
    if text == form.authoring_entry.original_text and set(file_ids) == set(form.basis_file_ids):
        return None, None, None
    draft = ws.get('adapter_draft') or {}
    if (draft.get('base') != dict(version_id=previous['version_id'], run_id=previous['run_id'])
            or draft.get('feedback_digest') != digest(feedback)):
        raise AuthoringFormError('workspace_revision_confirmation_required', 409)
    amended = AuthoringFormInput.model_validate(draft['form'])
    if amended.authoring_entry.original_text != text or set(amended.basis_file_ids) != set(file_ids):
        raise AuthoringFormError('workspace_revision_confirmation_required', 409)
    return _freeze(conn, ws, amended, revision_material(ws, previous), draft, user_id=user_id)


def revision_material(ws, previous):
    draft = ws.get('adapter_draft') or {}
    settings = draft.get('settings') or previous['shape']
    if settings['policy'] == previous['shape']['policy']:
        return previous['material']
    return ws['materials'].get('primary')


def source_context_hash(fields):
    return digest(fields['confirmed_checklist'])


def finish_attempt(ws, attempt):
    ws.pop('adapter_draft', None)


def prepare_version(conn, source, *, user_id, is_admin):
    from app.services import authoring_form_compile_service as compile_form

    actor = dict(form_draft_id=str(source['form_draft_id']), expected_revision=source['revision'],
                 user_id=user_id, is_admin=is_admin, _workspace=True)
    prepared = compile_form.prepare_form(conn, **actor)
    if prepared.get('issues') or not prepared.get('prepared_hash'):
        raise AuthoringFormError('workspace_prepare_failed', detail=prepared.get('issues') or 'workspace_prepare_failed')
    return compile_form.generate_form(conn, prepared_hash=prepared['prepared_hash'],
        checks_review_hash=prepared['checks_review_hash'], **actor)


def verify_version_source(version, source, row, generation, form):
    sealed = (row.get('generation_json') or {}).get('confirmed_checklist') or {}
    return (sealed.get('author_hash') == digest(form.authoring_entry.original_text)
        and source.get('confirmed_checklist_hash') == digest(sealed)
        and generation['checks'] == sealed.get('checks')
        and version.get('logic_notes') == effective_author_text(form.authoring_entry.original_text, sealed)
        and policy_for(version) == sealed.get('policy'))


def matches_preview_source(version, author_text):
    return policy_for(version) is not None and version.get('logic_notes') == author_text


def effective_author_text(author_text, settings):
    text = judgment_source_text(author_text, settings)
    if replacement := settings.get('replace_grouping_quote'):
        return text.replace(replacement, _grouping_text(settings['policy']), 1)
    if settings.get('original_grouping') == 'unspecified':
        return text + '\n\n' + _grouping_text(settings['policy'])
    return text


def effective_checks(checks, settings, author_text):
    replacement = settings.get('replace_grouping_quote')
    if not replacement:
        return checks
    _validate_check_quotes(author_text, checks, replacement, settings.get('judgment_check_ids', ()))
    grouping = _grouping_text(settings['policy'])
    return [dict(check, instruction=check['instruction'].replace(replacement, grouping)) for check in checks]


def self_edit_scopes(_version, shape, text, unit_id):
    from app.services.authoring_workspace_core import check_edit_scopes

    checks = [(check['check_id'], check['label'], [check['source_quote'], *check.get('supplemental_source_quotes', [])])
              for check in shape['checks']]
    return check_edit_scopes(text, checks, unit_id)


def self_edit_instructions(_conn, version, _targets):
    from app.services.authoring_workspace_core import check_instructions

    return check_instructions(version)


def _grouping_text(policy):
    if policy['grouping'] == 'row':
        return '每个物理行分别给出结论。'
    continuation = '空编号接到上一组。' if policy['group_continuation'] == 'previous' else '空编号的归属留待核对。'
    return f'按「{policy["group_key_field"]}」将同一编号的行合为一组给出结论。' + continuation


def build_preview_request(version, material):
    from app.services.patient_record_skill_input import schema_fields

    fields = [field for field in schema_fields(version) if field.get('type') == 'text']
    if len(fields) != 1:
        raise AuthoringFormError('workspace_material_invalid')
    return dict(inputs={fields[0]['key']: '按已确认的原表行组执行本次检查。'}, input_files=[])


def _legacy_trial_binding(ws, attempt, material):
    receipt = ws['adapter_materials'][material['material_id']]
    if receipt['policy_hash'] != digest(attempt['shape']['policy']):
        raise AuthoringFormError('workspace_material_mapping_changed', 409)
    key = next(key for key, reserved in ws['attempts'].items() if reserved['run_id'] == attempt['run_id'])
    return dict(kind='workspace_trial', root_id=ws['root_id'], attempt_key=key,
        source_id=attempt['source_draft_id'], run_id=attempt['run_id'], version_id=attempt['version_id'],
        selection_id=material['material_id'], object_hash=receipt['object_hash'])


def preview_launch_kwargs(ws, attempt, material, *, user_id):
    legacy = _legacy_trial_binding(ws, attempt, material)
    return dict(workspace_material_binding=bindings.trial_binding(
        ws, attempt, material, actor_id=user_id, attempt_key=legacy['attempt_key'], private=legacy))


def validate_preview_material_binding(conn, ws, attempt, binding, *, user_id, input_files, supplementary_files):
    if input_files or supplementary_files:
        raise ValueError('check_items_table_binding_invalid')
    try:
        material, _, _, _ = _selection(conn, ws, attempt['material'], user_id)
        if preview_launch_kwargs(ws, attempt, material, user_id=user_id)['workspace_material_binding'] != binding:
            raise ValueError('binding')
    except (KeyError, TypeError, ValueError, HTTPException, AuthoringFormError) as exc:
        raise ValueError('check_items_table_binding_invalid') from exc
    return True, {bindings.LEGACY_KEY: binding['private']}


def uses_legacy_material_readback(run):
    options = loads_json(run.get('options_json'), {}) or {}
    return run.get('run_purpose') == 'studio_eval' and isinstance(options.get(bindings.LEGACY_KEY), dict)


def frozen_run_source(conn, run_id, binding, *, user_id=None, is_admin=False):
    from app.services.authoring_workspace_identity import version_root

    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    try:
        options = loads_json((run or {}).get('options_json'), {}) or {}
        if (not isinstance(binding, dict) or not run or run['run_purpose'] != 'studio_eval' or run.get('parent_run_id')
                or binding != options.get(bindings.LEGACY_KEY)
                or user_id is not None and user_id != run['user_id'] and not is_admin):
            raise ValueError('run')
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                            (run['skill_id'], run['skill_version_id']))
        root = version_root(conn, version)
        if not root or root['owner_user_id'] != run['user_id']:
            raise ValueError('owner')
        ws = root['workspace']
        attempt = ws['attempts'][binding['attempt_key']]
        if attempt not in root['attempts'] or attempt['run_id'] != run_id or attempt.get('cancelled'):
            raise ValueError('attempt')
        material, receipt, inputs, obj = _selection(conn, ws, attempt['material'], run['user_id'])
        if user_id and user_id != run['user_id'] and 'file_id' in receipt:
            _read(conn, receipt['file_id'], receipt['mapping'], user_id)
        if _legacy_trial_binding(ws, attempt, material) != binding:
            raise ValueError('binding')
        if bindings.KEY in options and options[bindings.KEY] != preview_launch_kwargs(
                ws, attempt, material, user_id=run['user_id'])['workspace_material_binding']:
            raise ValueError('binding')
        return dict(inputs=inputs), obj
    except (KeyError, TypeError, ValueError, HTTPException, AuthoringFormError) as exc:
        raise ItemIdentityError('check_items_table_binding_invalid') from exc


def reader_presenter(preview):
    from app.services.skill_result_view_service import member_result_view

    report = preview.get('output_object')
    if isinstance(report, dict) and report.get('schema_version') == 'check_items/v1':
        view = member_result_view(report)
        return {key: view[key] for key in ('schema_version', 'table_review_contract', 'table_ref',
            'skill_rule_basis', 'display', 'coverage_snapshot', 'completion', 'items', 'overall_verdict',
            'evidence_policy', 'clinical_review_status') if key in view}
    return None


def validate_material_read(conn, run, *, user_id, is_admin):
    binding = (loads_json(run['options_json'], {}) or {}).get('_table_object_binding')
    frozen_run_source(conn, run['run_id'], binding, user_id=user_id, is_admin=is_admin)


def assess_run(preview):
    result = preview.get('workspace_result') or {}
    return ledger.assess_run(preview) and not (result.get('coverage_snapshot') or {}).get('material_gaps')


def _execution_audit(conn, run):
    snapshot = loads_json(run.get('skill_version_snapshot_json'), {}) or {}
    model = (snapshot.get('_runtime_limits') or {}).get('model_name')
    if not model:
        return None
    return fetch_one(conn, '''SELECT audit_call_id FROM llm_call_audit
        WHERE run_id=%s AND task_name='general_task' AND model_name=%s
          AND source_kind='general_run' AND source_id=%s
          AND status_code BETWEEN 200 AND 299 AND error_kind IS NULL AND request_hash IS NOT NULL
        ORDER BY created_at DESC LIMIT 1''', (run['run_id'], model, run['run_id']))


def assess_review(conn, skill_id, version_id, run_id):
    from app.services.check_items_contract import validate_saved, verify_saved_snapshot
    from app.services.common_result_exit_service import verify_submission

    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s AND skill_id=%s AND skill_version_id=%s',
                    (run_id, skill_id, version_id))
    if not run or run['status'] != 'success' or run.get('cancel_requested_at') or run.get('process_cleared_at'):
        return False
    binding = (loads_json(run['options_json'], {}) or {}).get('_table_object_binding')
    if not binding:
        return False
    try:
        _, frozen = frozen_run_source(conn, run_id, binding)
        if frozen['gaps']:
            return False
        report = loads_json(run['output_object_json'], {})
        from app.services.check_result_completion import saved_trace, for_saved_run
        trace = saved_trace(run)
        snapshot = report['coverage_snapshot']
        validate_saved(report, snapshot=snapshot)
        verify_saved_snapshot(report, snapshot)
        run_version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,))
        from app.services.authoring_workspace_identity import version_root
        from app.services.skill_reference_scope_service import _trial_basis
        root = version_root(conn, run_version)
        attempt = next(a for a in root['attempts'] if a['run_id'] == run_id)
        validate_trial_basis(conn, _trial_basis(run_version), attempt, user_id=run['user_id'], is_admin=False)
        actual_model = _execution_audit(conn, run)
        return bool(actual_model and snapshot['skill_version_id'] == version_id and snapshot['run_id'] == run_id
            and report['table_ref'] == {key: frozen[key] for key in
                                       ('file_id', 'file_hash', 'sheet', 'item_key', 'row_indices', 'source_type')}
            and assess_run(dict(status='success', workspace_result=report,
                                    result_completion=for_saved_run(dict(run))))
            and verify_submission(dict(output=run.get('output') or '', output_object=report, trace=trace),
                                  run_id=run_id, version_id=version_id))
    except (KeyError, StopIteration, TypeError, ValueError):
        return False
