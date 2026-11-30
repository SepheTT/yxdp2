"""Shared construction and author authority for existing fixed batch shells.

No executor and no business rules: both creation and default shortcuts use the
same two graph owners. Dependencies are always exact published versions.
"""
from app.core.database import fetch_one, loads_json


def table_execution_settings(version):
    from app.services.authoring_workspace_table import POLICY_KEY, policy_for

    if (policy := policy_for(version)) is None:
        return None
    schema = version.get('output_schema') or loads_json(version.get('output_schema_json'), {}) or {}
    return {POLICY_KEY: policy, **({'batch_report': schema['batch_report']} if 'batch_report' in schema else {})}


def table_section_settings(version):
    settings = table_execution_settings(version)
    if settings is None:
        return None
    schema = version.get('output_schema') or loads_json(version.get('output_schema_json'), {}) or {}
    return {**settings, 'display': (schema.get('result_contract') or {}).get('display')}


def table_grouping(version):
    from app.services.authoring_workspace_table import policy_for
    if policy := policy_for(version):
        return policy['grouping']
    meta = version.get('authoring_meta') or loads_json(version.get('authoring_meta_json'), {}) or {}
    declared = (meta.get('form_source') or {}).get('workspace_material') or {}
    if declared.get('kind') == 'table_batch' and (declared.get('requirements') or {}).get('grouping') in ('row', 'group'):
        return declared['requirements']['grouping']
    plan = ((meta.get('form_source') or {}).get('batch_form') or {}).get('batch_plan') or {}
    return plan.get('grouping') if plan.get('object_kind') == 'table' and plan.get('grouping') in ('row', 'group') else None


def validate_table_grouping(grouping, mapping):
    grouped = bool(mapping.get('group_key_field'))
    if (grouping == 'row' and grouped) or (grouping == 'group' and not grouped):
        raise ValueError('batch_flow_grouping_mismatch')


def definition_for(child, kind):
    if kind == 'encounter':
        from app.services.encounter_batch_workflow import fixed_batch_definition
        return fixed_batch_definition(child)
    from app.services.user_table_review import definition, FOLLOW_INSTRUCTIONS
    from app.services.patient_record_skill_input import schema_fields
    fields = schema_fields(child)
    if len(fields) != 1 or fields[0].get('type') != 'text':
        raise ValueError('batch_flow_single_text_required')
    return definition(FOLLOW_INSTRUCTIONS, reviewer=dict(skill_id=child['skill_id'],
        skill_version_id=child['skill_version_id'], input_key=fields[0]['key']))


def assert_record_author(conn, *, skill, definition, user_id):
    """D1: active member owning a personal, read-only, fixed record wrapper.

    Admins retain their existing authority. This does not approve new single
    record skills, grant distribution rights, or grant access to any record.
    """
    from app.services.batch_check_service import fixed_batch_child
    from app.services.encounter_skill_run_launch import eligible_child
    actor = fetch_one(conn, 'SELECT role,is_active,access_profile FROM users WHERE user_id=%s', (user_id,))
    if (not actor or actor.get('is_active') is not True
            or actor.get('access_profile') == 'chat_first' or actor.get('role') not in ('admin', 'member')
            or not skill or skill.get('status') == 'archived'):
        raise ValueError('batch_flow_author_required')
    if actor['role'] != 'admin' and (skill.get('owner_user_id') != user_id or skill.get('visibility_scope') != 'user'):
        raise ValueError('batch_flow_owner_required')
    frozen = fixed_batch_child(conn, definition)
    if not frozen:
        raise ValueError('BATCH_FIXED_WRAPPER_REQUIRED')
    child = eligible_child(conn, skill_id=frozen['skill_id'], version_id=frozen['skill_version_id'], user_id=user_id)
    # Published imported skills may carry content-release acceptance instead of
    # a local Studio approval; the existing publication owner knows both paths.
    from app.services.patient_record_publish_service import assert_encounter_publish_ready
    assert_encounter_publish_ready(conn, child)
    return frozen


def assert_record_version_author(conn, *, skill_id, version_id, user_id):
    skill = fetch_one(conn, 'SELECT * FROM skills WHERE skill_id=%s', (skill_id,))
    version = fetch_one(conn, 'SELECT compiled_dsl_json FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                        (skill_id, version_id))
    return assert_record_author(conn, skill=skill,
        definition=loads_json((version or {}).get('compiled_dsl_json'), {}), user_id=user_id)
