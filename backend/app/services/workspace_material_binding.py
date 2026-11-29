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
