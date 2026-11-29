"""Workflow mode on the shared PG form and formal session/Apply lifecycle."""
from copy import deepcopy
from uuid import uuid4
from psycopg.types.json import Jsonb
from app.core.database import fetch_one
from app.schemas.authoring_form import AuthoringFormInput, parse_form
from app.services import authoring_form_service as forms
from app.services import authoring_form_compile_service as compile
from app.services import general_authoring_session_service as sessions
from app.services import general_authoring_service as apply_owner
from app.services import workflow_cards_service as cards
from app.services.authoring_form_assembler import assemble_body, form_candidate_hash
from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore, DraftConflict
from app.services.skill_brief import digest

ASSEMBLER_VERSION = 'workflow_cards_compiler_v1'

class WorkflowReturnConflict(forms.AuthoringFormError):
    def __init__(self, code, *, current_form, context, available_version=None):
        super().__init__(code, 409)
        self.detail = dict(error=code, current_form=current_form, context=context, available_version=available_version)


def _return_conflict(conn, row, context, version_id, user_id, is_admin, code):
    available = None
    child = forms._owned(conn, context['child_form_draft_id'], user_id)
    for g in (child.get('generation_json') or {}).get('generations', []):
        if not g.get('started'):
            continue
        result = compile._result(conn, g, user_id=user_id, is_admin=is_admin)
        if result and result['version_id'] == version_id:
            contract = cards.read_workflow_v2_call_contract(conn, skill_id=result['skill_id'], version_id=version_id, user_id=user_id, is_admin=is_admin)
            if contract.get('callable'):
                available = result
    raise WorkflowReturnConflict(code, current_form=forms._project(row), context=context, available_version=available)



def _locked(conn, form_draft_id, user_id, expected_revision):
    row = fetch_one(conn, '''SELECT * FROM authoring_form_drafts
        WHERE form_draft_id=%s AND owner_user_id=%s FOR UPDATE''', (form_draft_id, user_id))
    if not row:
        raise forms.AuthoringFormError('form_not_found', 404)
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    if parse_form(row['form_json']).mode != 'workflow':
        raise forms.AuthoringFormError('form_workflow_required')
    return row


def _baseline(conn, g, user_id, is_admin):
    if not g.get('base'):
        return
    projected = sessions.project_baseline_snapshot(conn, **dict(skill_id=g['base']['skill_id'],
        version_id=g['base']['version_id'], user_id=user_id, is_admin=is_admin))
    if projected['base']['snapshot_hash'] != g['base']['snapshot_hash']:
        raise forms.AuthoringFormError('base_version_conflict', 409)


def _assemble(conn, form, revision, user_id, is_admin, base):
    forms.validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
    resources = apply_owner._resolve_resources(conn, resources=[dict(file_id=f, role='reference') for f in form.basis_file_ids],
                                               user_id=user_id, is_admin=is_admin)
    # Shared file checking retains full bytes and library-only binaries; assets
    # are design/sample material, never implicitly bound to a child capability.
    bundle, external, errors = compile.read_assets(conn, form, user_id=user_id, is_admin=is_admin)
    value = form.cards.model_dump()
    value['form_revision'] = revision
    if form.batch_plan:
        from app.services.nl_batch_flow_service import assemble
        try:
            if not form.name.strip():
                raise forms.AuthoringFormError('form_required_field')
            candidate = assemble(conn, form, user_id=user_id, is_admin=is_admin)
        except forms.AuthoringFormError as exc:
            errors.append(dict(code=exc.code, field_keys=['batch_plan'], message_template='请核对单份技能、对象与汇总要求', owner_ref='nl_batch_flow_service.assemble'))
            candidate = None
        graph = (candidate or {}).get('workflow_spec', {}).get('workflow_definition')
        projection = dict(projection=graph, step_node_map={}, warnings=[], execution_definition_hash=digest(graph))
        return value, projection, candidate, resources, bundle, external, errors
    parent = fetch_one(conn, 'SELECT * FROM skills WHERE skill_id=%s', (base['skill_id'],)) if base else None
    projection = cards.assemble_workflow_cards(conn, value, user_id=user_id, is_admin=is_admin, parent_skill=parent)
    errors += projection['issues']
    if not form.name.strip() or form.name == '未命名能力':
        errors.append(compile.issue('form_required_field', ['name']))
    if not form.purpose.strip():
        errors.append(compile.issue('form_required_field', ['purpose']))
    candidate = None if errors else dict(object_type='workflow', display_name=form.name, description=form.purpose,
        workflow_spec=dict(format='general_workflow_v2', workflow_definition=projection['projection']),
        resources=resources, environment_requirements=[], open_questions=[])
    if candidate:
        blocking = sessions.validate_workflow_v2_candidate(conn, candidate,
            session=dict(resources=resources, collections=[]), parent_skill=parent or {}, user_id=user_id, is_admin=is_admin)
        errors.extend(cards._issue(str(message).split(':', 1)[0]) for message in blocking)
        if errors:
            candidate = None
    return value, projection, candidate, resources, bundle, external, errors


def prepare_workflow_form(conn, *, form_draft_id, expected_revision, user_id, is_admin=False):
    row = _locked(conn, form_draft_id, user_id, expected_revision)
    form = parse_form(row['form_json'])
    g = compile._generation(row, expected_revision)
    if g and g.get('started') and not g.get('failed'):
        conn.commit()
        return compile.project_generation(g)
    if not g:
        base = None
        old = [v for v in (row.get('generation_json') or {}).get('generations', [])
               if v['source_revision'] < expected_revision and v.get('started')]
        if old:
            previous = max(old, key=lambda v: v['source_revision'])
            result = compile._result(conn, previous, user_id=user_id, is_admin=is_admin)
            if not result and not previous.get('failed'):
                raise forms.AuthoringFormError('form_previous_generation_pending', 409)
            if result:
                if previous['source_form']['basis_file_ids'] != form.basis_file_ids:
                    raise forms.AuthoringFormError('resource_change_requires_new_object', 409)
                projected = sessions.project_baseline_snapshot(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                    user_id=user_id, is_admin=is_admin)
                # An old form is history after Apply, not an owner of canvas edits.
                previous_graph = previous['candidate']['workflow_spec']['workflow_definition']
                live_graph = projected['snapshot']['workflow_spec']['workflow_definition']
                if cards._presentation_graph(previous_graph) != cards._presentation_graph(live_graph):
                    raise forms.AuthoringFormError('base_version_conflict', 409)
                base = projected['base']
        g = dict(source_revision=expected_revision, source_hash=digest(form.model_dump()), source_form=form.model_dump(),
            assembler_version=ASSEMBLER_VERSION, session_id='gas_' + uuid4().hex,
            request_id=str(uuid4()), apply_request_id=str(uuid4()), base=base)
        compile._persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=g)
    else:
        conn.commit()
    _baseline(conn, g, user_id, is_admin)
    value, projection, candidate, resources, bundle, external, errors = _assemble(conn, form, expected_revision, user_id, is_admin, g['base'])
    g.update(workflow_cards=dict(schema_version='workflow_cards/v1', cards=value,
        step_node_map=projection['step_node_map'], execution_definition_hash=projection.get('execution_definition_hash')),
        step_node_map=projection['step_node_map'], projection=projection.get('projection'), warnings=projection['warnings'],
        checks=[], checks_status='empty', checks_error=None, checks_review_hash=digest(value),
        catalog_revision=projection.get('execution_definition_hash'), candidate=candidate, issues=errors,
        notices=[w for resource in resources for w in resource.get('warnings', [])],
        external_assets=external, preview=dict(body=assemble_body(form), skill_md='', bundle_files=bundle))
    g['prepared_hash'] = digest({k: g[k] for k in ('source_hash', 'assembler_version', 'candidate',
        'workflow_cards', 'checks_review_hash', 'preview', 'external_assets', 'issues')})
    row = _locked(conn, form_draft_id, user_id, expected_revision)
    current = compile._generation(row, expected_revision)
    if current.get('started') and not current.get('failed'):
        conn.commit()
        return compile.project_generation(current)
    compile._persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=g, state='generated' if candidate else 'editing')
    return compile.project_generation(g)


def generate_workflow_form(conn, *, form_draft_id, expected_revision, prepared_hash, checks_review_hash,
                           user_id, is_admin=False, store=None):
    row = forms._owned(conn, form_draft_id, user_id)
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    g = compile._generation(row, expected_revision)
    if not g or not g.get('candidate') or g.get('issues'):
        raise forms.AuthoringFormError('form_prepare_required', 409)
    if g['prepared_hash'] != prepared_hash or g['checks_review_hash'] != checks_review_hash:
        raise forms.AuthoringFormError('form_review_required', 409)
    result = compile._result(conn, g, user_id=user_id, is_admin=is_admin)
    if result:
        g['apply_result'] = result
        compile._persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=g, state='applied')
        return result
    _baseline(conn, g, user_id, is_admin)
    form = parse_form(g['source_form'])
    value, projection, candidate, resources, bundle, external, errors = _assemble(conn, form, expected_revision, user_id, is_admin, g['base'])
    if errors or form_candidate_hash(candidate) != form_candidate_hash(g['candidate']) or external != g['external_assets'] or bundle != g['preview']['bundle_files']:
        raise forms.AuthoringFormError('form_source_changed', 409)
    source = dict(mode='workflow', form_draft_id=form_draft_id, source_revision=expected_revision, source_hash=g['source_hash'],
        assembler_version=ASSEMBLER_VERSION, candidate_hash=form_candidate_hash(candidate), confirmed=True,
        workflow_cards=g['workflow_cards'], source_text=assemble_body(form), external_assets=external,
        **({'batch_form': form.model_dump()} if form.batch_plan else {}))
    row = _locked(conn, form_draft_id, user_id, expected_revision)
    if compile._generation(row, expected_revision)['prepared_hash'] != prepared_hash:
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    g.update(started=True, failed=False)
    compile._persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=g)
    try:
        return compile._apply_generation(conn, form_draft_id=form_draft_id, g=g, source=source, candidate=candidate,
            resources=resources, user_id=user_id, is_admin=is_admin, store=store or GeneralAuthoringDraftStore())
    except DraftConflict:
        raise
    except Exception:
        conn.rollback()
        if not compile._existing(conn, g, user_id=user_id, is_admin=is_admin):
            g['failed'] = True
            compile._persist(conn, form_draft_id=form_draft_id, user_id=user_id, generation=g)
        raise


def create_return_context(conn, *, form_draft_id, expected_revision, request_id, step_id, user_id, is_admin=False):
    forms._owned(conn, form_draft_id, user_id)
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s AND owner_user_id=%s FOR UPDATE', (form_draft_id, user_id))
    data = deepcopy(row.get('generation_json') or {'generations': []})
    contexts = data.setdefault('workflow_return_contexts', {})
    existing = next((c for c in contexts.values() if c['request_id'] == str(request_id)), None)
    if existing:
        if existing['step_id'] != step_id:
            raise forms.AuthoringFormError('workflow_return_conflict', 409)
        return existing
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise forms.AuthoringFormError('form_revision_conflict', 409)
    if parse_form(row['form_json']).mode != 'workflow':
        raise forms.AuthoringFormError('form_workflow_required')
    if len(contexts) >= 100:
        raise forms.AuthoringFormError('workflow_return_limit')
    form = parse_form(row['form_json'])
    step = next((s for s in form.cards.steps if s.step_id == step_id), None)
    if not step:
        raise forms.AuthoringFormError('workflow_return_step_missing', 409)
    if form.batch_plan:
        pending = next((c for c in contexts.values() if c['state'] == 'pending'
                        and c['step_id'] == step_id and c['source_revision'] == expected_revision), None)
        if pending and forms._owned(conn, pending['child_form_draft_id'], user_id)['state'] != 'archived':
            return pending
    previous = next((form.cards.steps[i - 1].handoff_text for i, item in enumerate(form.cards.steps) if item.step_id == step_id and i > 0), form.input)
    if form.batch_plan:
        from app.schemas.authoring_form import AuthoringEntry
        original = form.authoring_entry.original_text if form.authoring_entry else form.batch_plan.original_text
        processing = form.batch_plan.object_kind
        notices = {}
        common = forms._creation_sections(row, notices=notices, single_from_batch=True)
        child_form = AuthoringFormInput(**common, name=form.name, processing=processing, assets=form.assets,
            basis_file_ids=form.basis_file_ids, authoring_entry=AuthoringEntry(original_text=original, route=processing))
        candidate = form.batch_plan.summary_requirement
        if candidate.strip():
            notices['batch_summary_candidate'] = candidate
    else:
        child_form = AuthoringFormInput(purpose=step.description, processing='material', input=previous, output=step.handoff_text)
        notices = None
    child = forms.create_form(conn, create_request_id=str(uuid4()), form=child_form, user_id=user_id,
                              is_admin=is_admin, _creation_notices=notices, _workflow_child=True)
    context = dict(context_id=str(uuid4()), request_id=str(request_id), step_id=step_id, source_revision=expected_revision,
        step_hash=digest(step.model_dump()), child_form_draft_id=child['form_draft_id'], state='pending')
    contexts[context['context_id']] = context
    conn.execute('UPDATE authoring_form_drafts SET generation_json=%s,updated_at=now() WHERE form_draft_id=%s', (Jsonb(data), form_draft_id))
    return context


def complete_return_context(conn, *, form_draft_id, context_id, expected_revision, action, version_id=None, user_id, is_admin=False):
    row = forms._owned(conn, form_draft_id, user_id)
    # Lock before reading the host context; duplicate completion never re-applies.
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s AND owner_user_id=%s FOR UPDATE', (form_draft_id, user_id))
    data = deepcopy(row.get('generation_json') or {})
    context = data.get('workflow_return_contexts', {}).get(str(context_id))
    if not context:
        raise forms.AuthoringFormError('workflow_return_not_found', 404)
    if context['state'] != 'pending':
        if (action == 'cancel' and context['state'] == 'cancelled') or (action == 'complete' and context.get('version_id') == version_id):
            response = dict(context=context, form=forms._project(row))
            if context.get('preparation') is not None: response['preparation'] = context['preparation']
            return response
        _return_conflict(conn, row, context, version_id, user_id, is_admin, 'workflow_return_conflict')
    if row['state'] == 'archived' or row['revision'] != expected_revision:
        _return_conflict(conn, row, context, version_id, user_id, is_admin, 'form_revision_conflict')
    form = parse_form(row['form_json'])
    if form.mode != 'workflow':
        raise forms.AuthoringFormError('form_workflow_required')
    step = next((s for s in form.cards.steps if s.step_id == context['step_id']), None)
    preparation = None
    if action == 'cancel':
        context['state'] = 'cancelled'
    else:
        if not step or digest(step.model_dump()) != context['step_hash']:
            _return_conflict(conn, row, context, version_id, user_id, is_admin, 'workflow_return_step_changed')
        if context['source_revision'] != row['revision']:
            _return_conflict(conn, row, context, version_id, user_id, is_admin, 'workflow_return_parent_changed')
        child = forms._owned(conn, context['child_form_draft_id'], user_id, for_update=True)
        generation = compile._generation(child, child['revision'])
        result = compile._result(conn, generation, user_id=user_id, is_admin=is_admin) if (
            child['state'] != 'archived' and generation and generation.get('started')) else None
        if not result or result['version_id'] != version_id:
            raise forms.AuthoringFormError('workflow_return_version_unrelated', 409)
        contract = cards.read_workflow_v2_call_contract(conn, skill_id=result['skill_id'], version_id=version_id, user_id=user_id, is_admin=is_admin)
        if not contract.get('callable'):
            raise forms.AuthoringFormError('workflow_skill_unavailable')
        if form.batch_plan:
            from app.services.general_workflow_v2_service import DependencyUnavailable
            from app.services.nl_batch_flow_service import eligible_single
            try:
                eligible_single(conn, skill_id=result['skill_id'], version_id=version_id,
                                kind=form.batch_plan.object_kind, user_id=user_id, is_admin=is_admin)
            except (ValueError, OSError, DependencyUnavailable) as exc:
                raise forms.AuthoringFormError('workflow_return_batch_single_ineligible', 422) from exc
        from app.schemas.workflow_cards import SkillRef
        step.skill_ref = SkillRef(skill_id=result['skill_id'], skill_version_id=version_id)
        if form.batch_plan:
            form.batch_plan.child_skill_id = result['skill_id']
            form.batch_plan.child_version_id = version_id
            form.batch_plan.confirmed = False
        form = parse_form(form.model_dump())
        context.update(state='completed', skill_id=result['skill_id'], version_id=version_id)
        value = form.cards.model_dump();value['form_revision'] = expected_revision + 1
        preparation = (dict(revision=expected_revision + 1, issues=[], warnings=[], step_node_map={}) if form.batch_plan
            else cards.assemble_workflow_cards(conn, value, user_id=user_id, is_admin=is_admin))
        context['preparation'] = {k: preparation[k] for k in ('revision', 'issues', 'warnings', 'step_node_map')}
        row = fetch_one(conn, '''UPDATE authoring_form_drafts SET form_json=%s,revision=revision+1,
            state='editing',updated_at=now() WHERE form_draft_id=%s AND owner_user_id=%s AND revision=%s RETURNING *''',
            (Jsonb(form.model_dump()), form_draft_id, user_id, expected_revision))
        if row is None:
            raise forms.AuthoringFormError('form_revision_conflict', 409)
    row = fetch_one(conn, 'UPDATE authoring_form_drafts SET generation_json=%s,updated_at=now() WHERE form_draft_id=%s RETURNING *', (Jsonb(data), form_draft_id))
    result = dict(context=context, form=forms._project(row))
    if preparation is not None:
        result['preparation'] = {k: preparation[k] for k in ('revision', 'issues', 'warnings', 'step_node_map')}
    return result


def validate_workflow_form_source(conn, session, candidate, *, user_id, is_admin):
    """The formal write boundary verifies sidecar against a fresh compilation."""
    source = session['form_source']
    if source.get('batch_form'):
        from app.services.nl_batch_flow_service import validate_source
        return validate_source(conn, session, candidate, user_id=user_id, is_admin=is_admin)
    if session.get('object_type') != 'workflow':
        return ['form_source_changed']
    sidecar = source.get('workflow_cards') or {}
    base = session.get('base') or {}
    parent = fetch_one(conn, 'SELECT * FROM skills WHERE skill_id=%s', (base['skill_id'],)) if base else None
    built = cards.assemble_workflow_cards(conn, sidecar.get('cards'), user_id=user_id, is_admin=is_admin, parent_skill=parent)
    definition = (candidate.get('workflow_spec') or {}).get('workflow_definition')
    if (not built.get('projection') or sidecar.get('schema_version') != 'workflow_cards/v1'
            or built['step_node_map'] != sidecar.get('step_node_map')
            or built['execution_definition_hash'] != sidecar.get('execution_definition_hash')
            or not isinstance(definition, dict)
            or cards._presentation_graph(built['projection']) != cards._presentation_graph(definition)):
        return ['form_source_changed']
    return []
