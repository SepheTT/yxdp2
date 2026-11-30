"""Whether one exact published Version may be a step of a workspace workflow.

No rule of its own: admission runs the same owners that later freeze
(``resolve_skill``), run (``load_step``), seal (``seal_step_snapshot``) and
launch a trial (the tool-runtime protocol check) the step. A Version that
passes here is one those owners will accept; anything else is not offered.
"""
from app.core.database import fetch_all, fetch_one, loads_json
from app.services.authoring_form_service import AuthoringFormError

TEXT_TYPES = ('text', 'textarea', 'string')
FILE = 'single_file'
TEXT = 'single_text'


def _required_field(row):
    from app.services.patient_record_skill_input import schema_fields

    required = [field for field in schema_fields(row) if field.get('required')]
    return required[0] if len(required) == 1 else None


def _input_matches(conn, row, accepts, *, user_id):
    from app.services import workspace_material_binding as bindings

    field = _required_field(row)
    if field is None or not str(field.get('key') or '').strip():
        return None
    try:
        claimed = bindings.provider(row)
    except ValueError:
        return None
    if accepts == TEXT:
        # The host freezes nothing for a plain text step; a bound skill needs its own material.
        return field['key'] if claimed is None and field.get('type') in TEXT_TYPES else None
    if accepts == FILE and claimed is not None:
        policy = getattr(claimed[0], 'public_material_policy', None)
        declared = policy(conn, claimed[1], user_id=user_id) if policy else None
        if (isinstance(declared, dict) and declared.get('source') == 'library' and declared.get('required') is True
                and declared.get('field') == field['key']):
            return field['key']
    return None


def admit(conn, *, root_id, skill_id, version_id, user_id, accepts, extra=None):
    """The exact step this position may freeze, or ``AuthoringFormError``."""
    from app.services import general_workflow_v2_service as v2, managed_workflow
    from app.services.general_task_service import _resolve_execution_protocol

    unavailable = AuthoringFormError('workspace_workflow_step_unavailable', 409)
    if not isinstance(skill_id, str) or not isinstance(version_id, str) or not skill_id or not version_id:
        raise AuthoringFormError('workspace_shape_invalid', 422)
    try:
        resolver = v2.DbDependencyResolver(conn, user_id=user_id, is_admin=False, workspace_root_id=root_id)
        entry = resolver.resolve_skill(node_id='published_step', skill_id=skill_id, skill_version_id=version_id)
        if (entry.get('skill_id'), entry.get('skill_version_id')) != (skill_id, version_id) or entry.get('workspace_step'):
            raise unavailable
        row = managed_workflow.load_step(conn, entry, parent_skill_id=None, root_id=root_id, user_id=user_id)
        managed_workflow.seal_step_snapshot(conn, row)
    except AuthoringFormError:
        raise
    except Exception as exc:  # each owner raises its own refusal type
        raise unavailable from exc
    if row['runtime_mode'] == 'deep_agent' and _resolve_execution_protocol(row) != 'tool_runtime_v1':
        raise unavailable
    key = _input_matches(conn, row, accepts, user_id=user_id)
    if key is None:
        raise AuthoringFormError('workspace_workflow_step_input_mismatch', 422)
    if extra is not None and not extra(row):
        raise AuthoringFormError('workspace_workflow_step_result_unsupported', 422)
    skill = fetch_one(conn, 'SELECT skill_name,visibility_scope FROM skills WHERE skill_id=%s', (skill_id,)) or {}
    return dict(skill_id=skill_id, version_id=version_id, input_key=key, row=row,
                label=skill.get('skill_name') or '', version_label=row.get('version_label') or '',
                private_only=skill.get('visibility_scope') not in ('shared', 'system'))


def public(step):
    return {key: step[key] for key in ('skill_id', 'version_id', 'label', 'version_label', 'private_only')}


def candidates(conn, *, root_id, user_id, accepts, extra=None):
    """Current published Versions this author may place here, in catalogue order."""
    rows = fetch_all(conn, '''SELECT s.skill_id, sv.skill_version_id FROM skills s
        JOIN skill_versions sv ON sv.skill_id=s.skill_id
        WHERE s.status='published' AND sv.is_published=1 AND s.execution_profile='general_flexible'
          AND COALESCE(sv.runtime_mode,'default') <> 'workflow' AND s.archived_at IS NULL
        ORDER BY s.skill_name, s.skill_id''')
    found = []
    for row in rows:
        try:
            found.append(admit(conn, root_id=root_id, skill_id=str(row['skill_id']),
                               version_id=str(row['skill_version_id']), user_id=user_id, accepts=accepts, extra=extra))
        except AuthoringFormError:
            continue
    return found


def preselect(options, text):
    """The single option whose whole name the author wrote; no model involved."""
    named = [option for option in options if option['label'] and option['label'] in (text or '')]
    return named[0]['version_id'] if len(named) == 1 else None


def pin_status(conn, pins, *, root_id, user_id, accepts, extra=None):
    """For each pinned step: still admissible, superseded by a newer published Version, or unavailable."""
    states = []
    for pin in pins:
        current = fetch_one(conn, '''SELECT skill_version_id FROM skill_versions WHERE skill_id=%s AND is_published=1''',
                            (pin['skill_id'],))
        try:
            admit(conn, root_id=root_id, skill_id=pin['skill_id'], version_id=pin['version_id'],
                  user_id=user_id, accepts=accepts, extra=extra)
            state = 'current'
        except AuthoringFormError as exc:
            state = exc.code
        newer = current and str(current['skill_version_id']) != pin['version_id']
        states.append(dict(skill_id=pin['skill_id'], version_id=pin['version_id'],
                           state='superseded' if newer else state,
                           newer_version_id=str(current['skill_version_id']) if newer else None))
    return states


def table_batch_eligible(row):
    """The table batch shell can run and summarise this child (same owners as runtime and report)."""
    from app.services.batch_report_service import _report_kind
    from app.services.decision_rules_lifecycle import declaration

    if declaration(row) is not None:
        return False
    from app.services.fixed_batch_authoring import definition_for
    try:
        # The very builder of the first trial graph decides the input shape it accepts.
        definition_for(dict(row), 'table')
    except (ValueError, KeyError, TypeError):
        return False
    schema = loads_json(row.get('output_schema_json'), {}) or {}
    return _report_kind({**schema, 'batch_report': {'requirement': '汇总'}}, 'user_table_review/v1') is not None
