"""Freeze a workspace adapter's material selection at the run boundary."""

from app.services.skill_reference_scope_service import digest

KEY = '_workspace_material_binding'
LEGACY_KEY = '_table_object_binding'
HOST_KEYS = frozenset((KEY, LEGACY_KEY))


def public_payload(value):
    """Remove host-only material data from JSON requests and readbacks."""
    if isinstance(value, dict):
        return {key: public_payload(item) for key, item in value.items() if key not in HOST_KEYS}
    if isinstance(value, list):
        return [public_payload(item) for item in value]
    return value


def trial_binding(workspace, attempt, material, *, actor_id, attempt_key, private):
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
    validate = getattr(adapter, 'validate_preview_material_binding', None)
    if validate is None:
        raise ValueError(error)
    return validate(conn, workspace, attempt, binding, user_id=user_id, input_files=input_files,
                    supplementary_files=supplementary_files)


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
    claimed = provider(version)
    if claimed is None:
        return False
    adapter, declared = claimed
    if run_purpose != 'production_review' or parent_run_id:
        raise ValueError('workspace_material_binding_invalid')
    private = adapter.freeze_formal_material(conn, declared, user_id=user_id, input_files=input_files,
        supplementary_files=supplementary_files, inputs=inputs or {})
    options[KEY] = dict(schema_version='workspace_material_binding/v1', adapter=adapter.KEY, purpose=run_purpose,
        run_id=run_id, actor_id=user_id, skill_id=version['skill_id'], version_id=version['skill_version_id'],
        private=private)
    return True


def saved_row(conn, run_id):
    from app.core.database import fetch_one

    return fetch_one(conn, '''SELECT r.run_id,r.user_id,r.skill_id,r.skill_version_id,r.run_purpose,r.parent_run_id,
        r.options_json,r.inputs_json,r.skill_version_snapshot_json,
        NULLIF(v.authoring_meta_json,'')::jsonb->'form_source'->'workspace_material' AS current_material_declaration
        FROM general_runs r LEFT JOIN skill_versions v USING (skill_id,skill_version_id) WHERE r.run_id=%s''', (run_id,))


def requires_result_readback(run):
    from app.core.database import loads_json

    return (KEY in (loads_json(run.get('skill_version_snapshot_json'), {}) or {})
            or KEY in (loads_json(run.get('options_json'), {}) or {})
            or run.get('current_material_declaration') is not None)


def read_binding(conn, run, *, user_id, version=None):
    from app.core.database import loads_json

    frozen = (loads_json(run.get('skill_version_snapshot_json'), {}) or {}).get(KEY)
    binding = (loads_json(run.get('options_json'), {}) or {}).get(KEY)
    declared = declaration(version) if version is not None else run.get('current_material_declaration')
    if declared is not None and frozen != declared:
        raise ValueError('workspace_material_binding_invalid')
    if frozen is None:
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
            or binding.get('adapter') != adapter.KEY or run.get('parent_run_id')
            or binding.get('purpose') != run.get('run_purpose') or binding.get('purpose') not in ('studio_eval', 'production_review')
            or any(binding.get(key) != run.get(column) for key, column in (
                ('run_id', 'run_id'), ('actor_id', 'user_id'), ('skill_id', 'skill_id'), ('version_id', 'skill_version_id')))):
        raise ValueError('workspace_material_binding_invalid')
    material = adapter.verify_bound_material(conn, declared, binding, user_id=user_id)
    return adapter, declared, binding, material


def read_access(conn, run_id, *, user_id):
    from fastapi import HTTPException

    run = saved_row(conn, run_id) if conn is not None else None
    if run:
        try:
            read_binding(conn, run, user_id=user_id)
        except (ValueError, TypeError, KeyError, OSError, HTTPException):
            return 'access_denied'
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


def result_readback(conn, run, *, user_id):
    if not requires_result_readback(run):
        return None
    frozen = saved_row(conn, run['run_id'])
    if not frozen:
        raise ValueError('workspace_material_binding_invalid')
    live = read_binding(conn, frozen, user_id=user_id)
    if live is None:
        return None
    adapter, _, binding, material = live
    result = adapter.read_material_result(run, binding, material)
    return result, adapter.author_result_from_readback(result)


def denied_list_runs(conn, *, user_id, role, department, archived):
    from app.core.database import fetch_all
    from app.services.object_access_policy import build_object_read_where

    acl, params = build_object_read_where(user_id=user_id, role=role, department=department,
        table_alias='r', owner_column='user_id')
    rows = fetch_all(conn, f"""SELECT r.run_id FROM general_runs r WHERE {acl}
        AND r.run_purpose='production_review' AND r.parent_run_id IS NULL AND r.external_run_id IS NULL
        AND (r.archived_at IS NOT NULL)=%s
        AND (NULLIF(r.skill_version_snapshot_json,'')::jsonb ? %s OR EXISTS (
          SELECT 1 FROM skill_versions v WHERE v.skill_id=r.skill_id AND v.skill_version_id=r.skill_version_id
          AND NULLIF(v.authoring_meta_json,'')::jsonb->'form_source'->'workspace_material' IS NOT NULL))""",
        (*params, archived, KEY))
    return {row['run_id'] for row in rows if read_access(conn, row['run_id'], user_id=user_id)}
