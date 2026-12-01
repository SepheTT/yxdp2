"""Freeze a workspace adapter's material selection at the run boundary."""

from app.services.skill_reference_scope_service import digest

KEY = '_workspace_material_binding'
LEGACY_KEY = '_table_object_binding'
STEP_KEY = '_workspace_workflow_step'
TRIAL_BUDGET_KEY = '_workspace_trial_budget'
HOST_KEYS = frozenset((KEY, LEGACY_KEY, STEP_KEY, TRIAL_BUDGET_KEY))


def public_payload(value):
    """Remove host-only material data from JSON requests and readbacks."""
    if isinstance(value, dict):
        return {key: public_payload(item) for key, item in value.items() if key not in HOST_KEYS}
    if isinstance(value, list):
        return [public_payload(item) for item in value]
    return value


def trial_binding(workspace, attempt, material, *, actor_id, attempt_key, private):
    if 'execution_scope' in attempt:
        private = {**private, 'execution_scope': attempt['execution_scope'],
                   'revision_plan': attempt.get('revision_plan')}
    return {
        'schema_version': 'workspace_material_binding/v1',
        'adapter': workspace['adapter_key'],
        'purpose': 'studio_eval',
        'run_id': attempt['run_id'],
        'actor_id': actor_id,
        'skill_id': attempt['skill_id'],
        'version_id': attempt['version_id'],
        'root_id': workspace['root_id'],
        'source_id': attempt['source_draft_id'],
        'attempt_key': attempt_key,
        'selection_digest': digest(material),
        'private': private,
    }


def validate_trial_launch(conn, binding, *, skill_id, version, run_id, user_id,
                          run_purpose, reserved_run_id, input_files, supplementary_files):
    from app.services.authoring_workspace_adapters import ADAPTERS
    from app.services.authoring_workspace_identity import version_root

    error = 'workspace_material_binding_invalid'
    if (not isinstance(binding, dict) or binding.get('schema_version') != 'workspace_material_binding/v1'
            or not reserved_run_id or reserved_run_id != run_id or run_purpose != 'studio_eval'
            or binding.get('purpose') != run_purpose or binding.get('run_id') != run_id
            or binding.get('actor_id') != user_id or binding.get('skill_id') != skill_id
            or binding.get('version_id') != version.get('skill_version_id')):
        raise ValueError(error)
    root = version_root(conn, version)
    if not root or root['owner_user_id'] != user_id or root['state'] == 'archived':
        raise ValueError(error)
    workspace = root['workspace']
    attempt = workspace['attempts'].get(binding.get('attempt_key'))
    if (binding.get('adapter') != workspace['adapter_key']
            or binding.get('root_id') != workspace['root_id']
            or not attempt or attempt not in root['attempts'] or attempt.get('cancelled')
            or attempt['run_id'] != run_id or attempt['source_draft_id'] != binding.get('source_id')):
        raise ValueError(error)
    adapter = ADAPTERS.get(workspace['adapter_key'])
    private = binding.get('private')
    if 'execution_scope' in attempt and (not isinstance(private, dict)
            or private.get('execution_scope') != attempt['execution_scope']
            or private.get('revision_plan') != attempt.get('revision_plan')):
        raise ValueError(error)
    validate = getattr(adapter, 'validate_preview_material_binding', None)
    if validate is None:
        raise ValueError(error)
    from app.services import managed_workflow
    workflow_hashes = None
    if managed_workflow.definition(version) is not None:
        from app.services.general_workflow_v2_service import workflow_v2_hashes

        if (not isinstance(private, dict) or private.get('execution_scope') not in ('full', 'partial')
                or binding.get('selection_digest') != digest(attempt['material'])):
            raise ValueError(error)
        graph, steps = managed_workflow.validate_frozen(conn, version, user_id=user_id, lock=True)
        from app.services.general_task_service import _resolve_execution_protocol

        if any(step['runtime_mode'] == 'deep_agent' and _resolve_execution_protocol(step) != 'tool_runtime_v1'
               for step in steps.values()):
            raise ValueError('workspace_workflow_step_budget_unsupported')
        workflow_hashes = workflow_v2_hashes(graph)
    bound, projection = validate(conn, workspace, attempt, binding, user_id=user_id, input_files=input_files,
                                 supplementary_files=supplementary_files)
    if workflow_hashes is None:
        return bound, projection
    if not bound:
        raise ValueError(error)
    accepted = projection.get(KEY, binding)
    accepted = {**accepted, 'workflow_hashes': workflow_hashes, 'private': {**accepted['private'],
        'execution_scope': private['execution_scope'], 'revision_plan': private.get('revision_plan')}}
    from app.services.runtime_limits import new_workspace_trial_budget
    from app.services.workspace_workflow_material import RECORDS

    selection = accepted['private'].get('selection') or {}
    pool = new_workspace_trial_budget(encounter_batch=selection.get('kind') == RECORDS)
    return True, {**projection, KEY: accepted, TRIAL_BUDGET_KEY: pool}


def declaration(version):
    from app.services.skill_reference_scope_service import meta

    return (version or {}).get(KEY) or (meta(version or {}).get('form_source') or {}).get('workspace_material')


def provider(version, *, saved_declaration=None):
    declared = saved_declaration if saved_declaration is not None else declaration(version)
    if declared is None:
        return None
    adapter = _binding_adapter(declared)
    if adapter is None or not hasattr(adapter, 'freeze_formal_material'):
        raise ValueError('workspace_material_binding_invalid')
    adapter.validate_declaration(declared)
    return adapter, declared


def _binding_adapter(binding):
    from app.services.authoring_workspace_adapters import ADAPTERS

    key = binding.get('adapter') if isinstance(binding, dict) else None
    return ADAPTERS.get(key) if isinstance(key, str) else None


def validate_reactivation(conn, version, *, user_id):
    claimed = provider(version)
    if claimed:
        adapter, declared = claimed
        validate = getattr(adapter, 'validate_reactivation', None)
        if validate:
            validate(conn, declared, user_id=user_id)


def public_policy(conn, version, *, user_id):
    claimed = provider(version)
    return claimed[0].public_material_policy(conn, claimed[1], user_id=user_id) if claimed else None


def bind_formal_material(conn, version, options, *, run_id, user_id, run_purpose, input_files,
                         supplementary_files, parent_run_id=None, inputs=None):
    from app.services import managed_workflow

    managed_workflow.reject_independent_step(version)
    managed = managed_workflow.definition(version) is not None
    claimed = provider(version)
    if claimed is None:
        if managed:
            raise ValueError('workspace_material_binding_invalid')
        return False
    adapter, declared = claimed
    if run_purpose not in getattr(adapter, 'FORMAL_PURPOSES', ('production_review',)) or parent_run_id:
        raise ValueError('workspace_material_binding_invalid')
    if managed:
        from app.services.general_workflow_v2_service import workflow_v2_hashes
        from app.services import skill_reference_scope_service as references

        if not version.get('is_published'):
            raise ValueError('workspace_workflow_publication_required')
        references.require_workspace_publication(version)
        basis = references.published_basis(version)
        if (not references.matches_current(conn, version['skill_id'], basis)
                or references.validate_members(conn, basis['members'], user_id=user_id, is_admin=False)):
            raise ValueError('workspace_workflow_reference_unavailable')
        graph, _ = managed_workflow.validate_frozen(conn, version, user_id=user_id, lock=True)
    private = adapter.freeze_formal_material(conn, declared, user_id=user_id, input_files=input_files,
        supplementary_files=supplementary_files, inputs=inputs or {})
    options[KEY] = dict(schema_version='workspace_material_binding/v1', adapter=adapter.KEY, purpose=run_purpose,
        run_id=run_id, actor_id=user_id, skill_id=version['skill_id'], version_id=version['skill_version_id'],
        private=private)
    if managed:
        options[KEY]['workflow_hashes'] = workflow_v2_hashes(graph)
    return True


def bind_child_material(conn, version, options, *, run_id, user_id, run_purpose, parent_run_id,
                        node_id, object_key, inputs, input_files):
    from app.services.managed_workflow import parent_step

    parent, live, step = parent_step(conn, parent_run_id=parent_run_id, node_id=node_id,
        user_id=user_id, lock=True, starting=True)
    if (parent['run_purpose'] != run_purpose
            or (step['skill_id'], step['skill_version_id']) != (version['skill_id'], version['skill_version_id'])):
        raise ValueError('workspace_material_binding_invalid')
    adapter, declared, binding, material = live
    select = getattr(adapter, 'freeze_child_material', None)
    selection = select(conn, declared, binding, material, node_id=node_id, object_key=object_key,
                       inputs=inputs, input_files=input_files, user_id=user_id) if select else None
    if not isinstance(selection, dict) or set(input_files) - set(selection.get('input_files') or []):
        raise ValueError('workspace_material_binding_invalid')
    identity = dict(parent_run_id=parent_run_id, parent_binding_digest=digest(binding), run_id=run_id,
        actor_id=user_id, skill_id=step['skill_id'], version_id=step['skill_version_id'], purpose=run_purpose,
        node_id=node_id, object_key=object_key, selection=selection)
    options[STEP_KEY] = identity
    if provider(step) is None:
        return False
    child_adapter, child_declared = provider(step)
    private = child_adapter.freeze_formal_material(conn, child_declared, user_id=user_id,
        input_files=selection['input_files'], supplementary_files=selection['supplementary_files'], inputs=inputs)
    options[KEY] = dict(schema_version='workspace_material_binding/v1', adapter=child_adapter.KEY, purpose=run_purpose,
        run_id=run_id, actor_id=user_id, skill_id=step['skill_id'], version_id=step['skill_version_id'], private=private,
        parent_step_digest=digest(identity))
    return True


def reused_step(conn, binding, material, *, node_id, user_id):
    """Ask the bound adapter whether this partial trial reuses a verified step result."""
    hook = getattr(_binding_adapter(binding), 'reused_step_result', None)
    return hook(conn, binding, material, node_id=node_id, user_id=user_id) if hook else None


def step_input_files(binding, material, *, node_id, default):
    """Files a managed step child may receive; adapters without a rule keep the parent's files."""
    hook = getattr(_binding_adapter(binding), 'step_input_files', None)
    files = hook(material, node_id=node_id) if hook else None
    return list(default) if files is None else files


def read_child_claim(conn, run, *, user_id):
    from app.core.database import loads_json
    from app.services.managed_workflow import parent_step

    claim = (loads_json(run['options_json'], {}) or {}).get(STEP_KEY)
    if claim is None:
        return None
    if not isinstance(claim, dict) or not run['parent_run_id'] or any(
            claim.get(key) != run.get(column) for key, column in (
                ('run_id', 'run_id'), ('actor_id', 'user_id'), ('skill_id', 'skill_id'), ('version_id', 'skill_version_id'),
                ('parent_run_id', 'parent_run_id'), ('purpose', 'run_purpose'))):
        raise ValueError('workspace_material_binding_invalid')
    parent, live, step = parent_step(conn, parent_run_id=run['parent_run_id'], node_id=claim['node_id'], user_id=user_id)
    if ((step['skill_id'], step['skill_version_id']) != (run['skill_id'], run['skill_version_id'])
            or (parent['user_id'], parent['run_purpose']) != (run['user_id'], run['run_purpose'])
            or digest(live[2]) != claim['parent_binding_digest']):
        raise ValueError('workspace_material_binding_invalid')
    verify = getattr(live[0], 'verify_child_material', None)
    if verify is None or not verify(conn, live[1], live[2], live[3], claim, user_id=user_id):
        raise ValueError('workspace_material_binding_invalid')
    return claim


def saved_row(conn, run_id):
    from app.core.database import fetch_one

    return fetch_one(conn, '''SELECT r.run_id,r.user_id,r.skill_id,r.skill_version_id,r.run_purpose,r.parent_run_id,
        r.options_json,r.inputs_json,r.input_files_json,r.skill_version_snapshot_json,r.visibility_scope,r.department_id,
        NULLIF(v.authoring_meta_json,'')::jsonb->'form_source'->'workspace_material' AS current_material_declaration
        FROM general_runs r LEFT JOIN skill_versions v USING (skill_id,skill_version_id) WHERE r.run_id=%s''', (run_id,))


def requires_result_readback(run):
    from app.core.database import loads_json

    return (KEY in (loads_json(run.get('skill_version_snapshot_json'), {}) or {})
            or KEY in (loads_json(run.get('options_json'), {}) or {})
            or STEP_KEY in (loads_json(run.get('options_json'), {}) or {})
            or run.get('current_material_declaration') is not None)


def read_binding(conn, run, *, user_id, version=None):
    from app.core.database import loads_json

    frozen = (loads_json(run.get('skill_version_snapshot_json'), {}) or {}).get(KEY)
    binding = (loads_json(run.get('options_json'), {}) or {}).get(KEY)
    child = read_child_claim(conn, run, user_id=user_id) if run.get('parent_run_id') else None
    declared = declaration(version) if version is not None else run.get('current_material_declaration')
    if declared is not None and frozen != declared:
        raise ValueError('workspace_material_binding_invalid')
    if frozen is None:
        if child is not None and binding is None:
            return None
        if binding is None and not requires_result_readback(run):
            return None
        legacy = getattr(_binding_adapter(binding), 'uses_legacy_material_readback', None)
        if legacy and legacy(run):
            return None
        raise ValueError('workspace_material_binding_invalid')
    claimed = provider(version, saved_declaration=frozen)
    if claimed is None:
        raise ValueError('workspace_material_binding_invalid')
    adapter, declared = claimed
    if (not isinstance(binding, dict) or binding.get('schema_version') != 'workspace_material_binding/v1'
            or binding.get('adapter') != adapter.KEY
            or (run.get('parent_run_id') and (child is None or binding.get('parent_step_digest') != digest(child)))
            or binding.get('purpose') != run.get('run_purpose')
            or binding.get('purpose') not in ('studio_eval', *getattr(adapter, 'FORMAL_PURPOSES', ('production_review',)))
            or any(binding.get(key) != run.get(column) for key, column in (
                ('run_id', 'run_id'), ('actor_id', 'user_id'), ('skill_id', 'skill_id'), ('version_id', 'skill_version_id')))):
        raise ValueError('workspace_material_binding_invalid')
    material = adapter.verify_bound_material(conn, declared, binding, user_id=user_id)
    return adapter, declared, binding, material


# The message for a raw reader exit when a bound workflow's steps no longer verify.
WORKSPACE_STEP_UNAVAILABLE = '引用的技能已不可用，这次结果需要重新试跑后再查看或导出。'


def read_access(conn, run, *, user_id, projection=False):
    from app.services.workspace_workflow_material import read_once
    with read_once():
        return _read_access(conn, run, user_id=user_id, projection=projection)


def _read_access(conn, run, *, user_id, projection=False):
    """The single gate every reader of a workspace-bound run passes.

    Raw exits of a table batch or chain close when a bound step no longer
    verifies. The workspace's checked projection may still deliver verified
    groups or steps.
    """
    from app.core.database import loads_json
    from fastapi import HTTPException

    try:
        live = read_binding(conn, run, user_id=user_id)
        if not projection and run.get('parent_run_id') and requires_result_readback(run):
            parent = saved_row(conn, run['parent_run_id'])
            declared = (loads_json((parent or {}).get('skill_version_snapshot_json'), {}) or {}).get(KEY) or {}
            if declared.get('kind') == 'step_chain':
                # Writers have no material binding of their own. Their saved input belongs
                # to the parent chain and must pass the same raw reader check as the parent.
                return _read_access(conn, parent, user_id=user_id)
    except (ValueError, TypeError, KeyError, OSError, HTTPException):
        return 'access_denied'
    if not projection and live is not None and not run.get('parent_run_id'):
        # The same judgement for every multi-step kind: a step child that no longer verifies closes raw exits.
        from app.services.workspace_workflow_result import chain_steps_unverified, table_steps_unverified
        kind = live[1].get('kind')
        if ((kind == 'table_batch' and table_steps_unverified(conn, run['run_id'], user_id=user_id))
                or (kind == 'step_chain' and chain_steps_unverified(conn, run['run_id'], live[2], live[3], user_id=user_id))):
            return WORKSPACE_STEP_UNAVAILABLE
    return None

def execution_runtime(conn, version, run_id, *, user_id):
    if declaration(version) is None:
        return None
    run = saved_row(conn, run_id)
    if not run or run['user_id'] != user_id:
        raise ValueError('workspace_material_binding_invalid')
    if (run['skill_id'], run['skill_version_id']) != (version['skill_id'], version['skill_version_id']):
        raise ValueError('workspace_material_binding_invalid')
    adapter, declared, binding, material = read_binding(conn, run, user_id=user_id, version=version)
    return adapter.create_runtime(conn, version, run, declared, binding, material)


def source_material(conn, run_id, source, *, user_id):
    run = saved_row(conn, run_id)
    live = read_binding(conn, run, user_id=user_id) if run else None
    if live is None:
        return None
    adapter, _, _, material = live
    return adapter.verify_source(material, source, run_id=run_id)


def inherited_source_run(conn, run_id, source_ref, *, user_id):
    """The owning step run and local reference for a source in an adapter result."""
    from fastapi import HTTPException

    run = saved_row(conn, run_id)
    if not run or not requires_result_readback(run):
        return None
    try:
        live = read_binding(conn, run, user_id=user_id)
    except (ValueError, TypeError, KeyError, OSError, HTTPException):
        return None
    hook = getattr(live[0], 'source_origin_run', None) if live else None
    return hook(conn, run, live[2], live[3], source_ref, user_id=user_id) if hook else None


def _step_readback(conn, run, *, user_id):
    """A step child without its own material binding is read through its parent's adapter, if it says how."""
    from app.services.managed_workflow import parent_step

    claim = read_child_claim(conn, run, user_id=user_id) if run.get('parent_run_id') else None
    if claim is None:
        return None
    parent, live, _ = parent_step(conn, parent_run_id=run['parent_run_id'], node_id=claim['node_id'], user_id=user_id)
    hook = getattr(live[0], 'read_step_result', None)
    result = hook(conn, parent, live[2], live[3], claim, run, user_id=user_id) if hook else None
    return (result, None) if result is not None else None


def step_handoff(conn, binding, material, *, node_id, child_run_id, user_id):
    """The value a managed step passes on, when its adapter derives it from the step's checked readback."""
    hook = getattr(_binding_adapter(binding), 'step_handoff', None)
    return hook(conn, binding, material, node_id=node_id, child_run_id=child_run_id, user_id=user_id) if hook else None


def artifact_basis(conn, run_id, *, user_id):
    """Fingerprint of the checked result a saved export was rendered from, when the adapter declares one."""
    run = saved_row(conn, run_id)
    if not run or not requires_result_readback(run):
        return None
    live = read_binding(conn, run, user_id=user_id)
    hook = getattr(live[0], 'artifact_basis', None) if live else None
    return hook(conn, run, live[2], live[3], user_id=user_id) if hook else None


def result_readback(conn, run, *, user_id):
    from app.services.workspace_workflow_material import read_once
    with read_once():
        return _result_readback(conn, run, user_id=user_id)


def _result_readback(conn, run, *, user_id):
    if not requires_result_readback(run):
        return None
    frozen = saved_row(conn, run['run_id'])
    if not frozen:
        raise ValueError('workspace_material_binding_invalid')
    live = read_binding(conn, frozen, user_id=user_id)
    if live is None:
        return _step_readback(conn, frozen, user_id=user_id)
    adapter, _, binding, material = live
    reader = getattr(adapter, 'read_bound_result', None)
    result = (reader(conn, run, binding, material, user_id=user_id) if reader
              else adapter.read_material_result(run, binding, material))
    return result, adapter.author_result_from_readback(result)


def denied_list_runs(conn, *, user_id, role, department, archived, run_ids=None):
    from app.core.database import fetch_all
    from app.services.document_retrieval_projection_repository_service import reuse_verified_projection_artifacts
    from app.services.object_access_policy import build_object_read_where

    if run_ids is not None and not run_ids:
        return set()
    acl, params = build_object_read_where(user_id=user_id, role=role, department=department,
        table_alias='r', owner_column='user_id')
    page_where = 'AND r.run_id=ANY(%s)' if run_ids is not None else ''
    page_params = (run_ids,) if run_ids is not None else ()
    rows = fetch_all(conn, f"""SELECT r.run_id FROM general_runs r WHERE {acl}
        {page_where}
        AND r.run_purpose='production_review' AND r.parent_run_id IS NULL AND r.external_run_id IS NULL
        AND (r.archived_at IS NOT NULL)=%s
        AND (NULLIF(r.skill_version_snapshot_json,'')::jsonb ? %s OR EXISTS (
          SELECT 1 FROM skill_versions v WHERE v.skill_id=r.skill_id AND v.skill_version_id=r.skill_version_id
          AND NULLIF(v.authoring_meta_json,'')::jsonb->'form_source'->'workspace_material' IS NOT NULL))""",
        (*params, *page_params, archived, KEY))
    with reuse_verified_projection_artifacts():
        return {row['run_id'] for row in rows
                if (run := saved_row(conn, row['run_id'])) and read_access(conn, run, user_id=user_id)}
