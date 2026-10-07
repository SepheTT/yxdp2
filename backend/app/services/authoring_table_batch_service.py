"""Complete a confirmed table creation through the existing publish/apply owners.

An unpublished Skill cannot be frozen as a Workflow dependency. Persist the
batch intent on its reviewer draft, then assemble the ordinary V2 draft when
that exact reviewer version passes the unchanged publish gates.
"""
from app.core.database import fetch_one, execute, loads_json, dumps_json


def materialize_table_batch_after_publish(conn, *, skill_id, version_id):
    from app.services.general_authoring_service import apply_general_workflow_v2_draft, _find_existing_apply, _editor_contract
    from app.services.user_table_review import definition
    row = fetch_one(conn, '''SELECT sv.authoring_meta_json, sv.input_schema_json, s.owner_user_id,
        sv.is_published FROM skill_versions sv JOIN skills s ON s.skill_id=sv.skill_id
        WHERE sv.skill_id=%s AND sv.skill_version_id=%s''', (skill_id, version_id))
    meta = loads_json((row or {}).get('authoring_meta_json'), {})
    intent = meta.get('table_batch_intent') if isinstance(meta, dict) else None
    if not intent or meta.get('schema_version') != 'general_authoring_apply_v1':
        return None
    if not row.get('is_published'):
        raise ValueError('table_reviewer_not_published')
    owner = row.get('owner_user_id')
    if not owner:
        raise ValueError('table_reviewer_owner_missing')
    actor = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (owner,)) or {}
    is_admin = actor.get('role') == 'admin'
    fields = loads_json(row.get('input_schema_json'), {}).get('fields', [])
    if len(fields) != 1 or fields[0].get('type') != 'text':
        raise ValueError('table_reviewer_input_changed')
    draft_id = intent['draft_id']
    result = _find_existing_apply(conn, draft_id=draft_id, user_id=owner)
    if result is None:
        draft = dict(draft_id=draft_id, request_id=meta.get('request_id') or draft_id,
            object_type='workflow', workflow_format='general_workflow_v2', display_name='表格批量审核',
            description='上传表格、确认列对应和分组键，逐对象调用已核对发布的单对象审核。',
            workflow_spec=dict(format='general_workflow_v2', workflow_definition=definition('按单对象审核者的已发布版本检查以下对象。',
                reviewer=dict(skill_id=skill_id, skill_version_id=version_id, input_key=fields[0]['key']))),
            resources=[], environment_requirements=[], authoring_model={})
        result = apply_general_workflow_v2_draft(conn, draft=draft, user_id=owner, is_admin=is_admin)
    meta['table_batch_entry'] = dict(skill_id=result['skill_id'], skill_version_id=result['version_id'],
        **_editor_contract('workflow', result['skill_id'], result['version_id'], 'general_workflow_v2', is_admin=is_admin))
    execute(conn, 'UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
        (dumps_json(meta), version_id))
    return meta['table_batch_entry']
