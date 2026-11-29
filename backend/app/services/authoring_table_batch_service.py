"""Complete a confirmed table creation through the existing publish/apply owners.

An unpublished Skill cannot be frozen as a Workflow dependency. Persist the
batch intent on its reviewer draft, then assemble the ordinary V2 draft when
that exact reviewer version passes the unchanged publish gates.
"""
from app.core.database import fetch_one, execute, loads_json, dumps_json


def _baseline_batch_entry(conn, *, skill_id, intent):
    """Follow exact revision ancestry, including drafts never published."""
    seen = set()
    while intent.get('base_version_id'):
        version_id = intent['base_version_id']
        if version_id in seen:
            raise ValueError('table_batch_baseline_invalid')
        seen.add(version_id)
        row = fetch_one(conn, '''SELECT authoring_meta_json FROM skill_versions
            WHERE skill_id=%s AND skill_version_id=%s''', (skill_id, version_id))
        if not row:
            raise ValueError('table_batch_baseline_missing')
        meta = loads_json(row['authoring_meta_json'], {}) or {}
        if meta.get('table_batch_entry'):
            return meta['table_batch_entry']
        intent = meta.get('table_batch_intent') or {}
    return None


def materialize_table_batch_after_publish(conn, *, skill_id, version_id, content_release=None, publish_warnings=None):
    from app.services.general_authoring_service import (
        apply_general_workflow_v2_draft, revise_general_workflow_v2_version,
        _find_existing_apply, _find_existing_revise_apply, _editor_contract,
    )
    from app.services.fixed_batch_authoring import definition_for
    row = fetch_one(conn, '''SELECT sv.authoring_meta_json, sv.input_schema_json, sv.output_schema_json, s.owner_user_id, s.skill_name,
        sv.is_published FROM skill_versions sv JOIN skills s ON s.skill_id=sv.skill_id
        WHERE sv.skill_id=%s AND sv.skill_version_id=%s''', (skill_id, version_id))
    meta = loads_json((row or {}).get('authoring_meta_json'), {})
    release = meta.get('content_release') if isinstance(meta, dict) else None
    if isinstance(release, dict) and release.get('schema_version') == 'content_release_general_install/v1':
        # Publication hooks must not synthesize a batch from the source draft.
        # Only the explicit deployment action carries a checked exact payload.
        if content_release is None:
            return meta.get('table_batch_entry')
        if not row.get('is_published'):
            raise ValueError('table_reviewer_not_published')
        return _materialize_content_release_batch(conn, meta=meta, **content_release)
    intent = meta.get('table_batch_intent') if isinstance(meta, dict) else None
    if not intent or meta.get('schema_version') != 'general_authoring_apply_v1':
        return None
    if not row.get('is_published'):
        raise ValueError('table_reviewer_not_published')
    entry = meta.get('table_batch_entry') or {}
    if entry.get('single_version_id') == version_id:
        needs_test_publish = _batch_needs_test_publish(conn, entry=entry,
            single_version_id=version_id, owner=row.get('owner_user_id'))
        if needs_test_publish and publish_warnings is not None:
            publish_warnings.append('批量入口新版本需测试后发布')
        return entry
    owner = row.get('owner_user_id')
    if not owner:
        raise ValueError('table_reviewer_owner_missing')
    actor = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (owner,)) or {}
    is_admin = actor.get('role') == 'admin'
    fields = loads_json(row.get('input_schema_json'), {}).get('fields', [])
    if len(fields) != 1 or fields[0].get('type') != 'text':
        raise ValueError('table_reviewer_input_changed')
    draft_id = intent['draft_id']
    base_entry = _baseline_batch_entry(conn, skill_id=skill_id, intent=intent)
    if base_entry:
        result = _find_existing_revise_apply(conn, draft_id=draft_id,
            skill_id=base_entry['skill_id'], user_id=owner, is_admin=is_admin)
    else:
        result = _find_existing_apply(conn, draft_id=draft_id, user_id=owner)
    if result is None:
        from app.services.fixed_batch_authoring import table_execution_settings
        execution = table_execution_settings(row) or {}
        draft = dict(draft_id=draft_id, general_authoring_session_id=draft_id,
            request_id=meta.get('request_id') or draft_id,
            object_type='workflow', workflow_format='general_workflow_v2', display_name=f"{row['skill_name']}·表格批量",
            description=f"上传表格、确认列对应和分组键，逐对象调用单对象技能「{row['skill_name']}」的已核对发布版本。",
            workflow_spec=dict(format='general_workflow_v2', workflow_definition=definition_for(
                    dict(skill_id=skill_id, skill_version_id=version_id, input_schema={'fields': fields}), 'table'), **execution),
            resources=[], environment_requirements=[], authoring_model={})
        if base_entry:
            result = revise_general_workflow_v2_version(conn, draft=draft,
                base=dict(skill_id=base_entry['skill_id'], version_id=base_entry['skill_version_id']),
                user_id=owner, is_admin=is_admin)
        else:
            result = apply_general_workflow_v2_draft(conn, draft=draft, user_id=owner, is_admin=is_admin)
    meta['table_batch_entry'] = dict(skill_id=result['skill_id'], skill_version_id=result['version_id'],
        single_version_id=version_id,
        **_editor_contract('workflow', result['skill_id'], result['version_id'], 'general_workflow_v2', is_admin=is_admin))
    needs_test_publish = _batch_needs_test_publish(conn,
        entry=meta['table_batch_entry'], single_version_id=version_id, owner=owner)
    execute(conn, 'UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
        (dumps_json(meta), version_id))
    if needs_test_publish and publish_warnings is not None:
        publish_warnings.append('批量入口新版本需测试后发布')
    return meta['table_batch_entry']


def _batch_needs_test_publish(conn, *, entry, single_version_id, owner):
    from app.services.general_workflow_v2_service import table_batch_follow_publish_source
    from app.services.skill_service import publish_version
    row = fetch_one(conn, '''SELECT compiled_dsl_json, is_published FROM skill_versions
        WHERE skill_id=%s AND skill_version_id=%s''', (entry['skill_id'], entry['skill_version_id']))
    if row and row.get('is_published'):
        return False
    if not owner or not row or not table_batch_follow_publish_source(conn,
            skill_id=entry['skill_id'], version_id=entry['skill_version_id'],
            workflow_definition=loads_json(row.get('compiled_dsl_json'), {}), single_version_id=single_version_id):
        return True
    actor = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (owner,)) or {}
    # Keep the single publication and generated draft if another formal gate refuses.
    execute(conn, 'SAVEPOINT table_batch_follow_publish')
    try:
        publish_version(conn, entry['skill_id'], entry['skill_version_id'],
            f'跟随单张版本 {single_version_id} 自动发布', user_id=owner, is_admin=actor.get('role') == 'admin',
            table_batch_follow_single_version_id=single_version_id)
    except ValueError:
        execute(conn, 'ROLLBACK TO SAVEPOINT table_batch_follow_publish')
        return True
    finally:
        execute(conn, 'RELEASE SAVEPOINT table_batch_follow_publish')
    return False


def _materialize_content_release_batch(conn, *, meta, deployment, single, single_refs, batch, asset):
    """Install the transported graph through formal version creation, never regenerate it."""
    from copy import deepcopy
    from pathlib import Path
    from app.services import content_deployment_service as owner
    from app.services.general_skill_release_codec import project_general_batch_content, general_skill_judge_content_hash
    from app.services.content_release_contract import sha256_uri, canonical_json_bytes, ContentReleaseError
    from app.services.skill_service import create_skill, create_skill_version
    from app.services.general_workflow_v2_service import compile_workflow_v2_for_version
    from app.services.general_authoring_service import _editor_contract
    deployment_id = deployment['import_id']
    generation = int(deployment['job_generation'])
    root = Path(deployment['archive_path']).parent / 'staging' / f'generation-{generation}'
    payload = owner._read_json_file(owner._safe_staging_path(root, asset['payload_prefix']) / 'workflow.json', 'general_batch_payload_invalid')
    if (sha256_uri(canonical_json_bytes(project_general_batch_content(payload))) != batch['content_hash']
            or payload['judge_dependency'] != dict(asset_key=single['asset_key'], content_hash=general_skill_judge_content_hash(single_refs['source_payload']))):
        raise ContentReleaseError('general_batch_judge_content_mismatch')
    definition = deepcopy(payload['editable_definition'])
    def rebind(graph):
        for node in graph.get('nodes') or []:
            if node['type'] == 'skill':
                node['config'].update(skill_id=single_refs['skill_id'], skill_version_id=single_refs['skill_version_id'])
            if node['type'] == 'iteration':
                rebind(node['config']['body'])
    rebind(definition)
    managed = fetch_one(conn, '''SELECT * FROM content_managed_assets WHERE target_environment_key=%s
        AND asset_type=%s AND asset_key=%s''', (deployment['target_environment_key'], batch['asset_type'], batch['asset_key']))
    before = loads_json((managed or {}).get('target_refs_json'), {}) or {}
    if before:
        if managed['current_content_hash'] == batch['content_hash'] and before.get('judge_refs') == dict(skill_id=single_refs['skill_id'], skill_version_id=single_refs['skill_version_id']):
            owner._check_general_batch_target(conn, batch, before, published=True)
            before['unchanged'] = True
            before.pop('publication', None)
            owner._save_general_refs(conn, deployment_id, batch, before, generation)
            conn.execute("UPDATE content_deployment_items SET status='validation_required' WHERE import_id=%s AND asset_key=%s", (deployment_id, batch['asset_key']))
            return meta.get('table_batch_entry')
        owner._check_general_batch_upgrade(conn, (loads_json(deployment['result_json'], {}) or {})['manifest'],
            asset, payload, managed, check_dependencies=False)
    skill = deepcopy(payload['skill'])
    actor = deployment['created_by']
    skill_id = before.get('skill_id') or create_skill(conn, dict(skill, owner_user_id=actor, updated_by=actor, visibility_scope='system'))
    if before.get('skill_id'):
        owner._update_general_display_metadata(conn, skill, skill_id, actor)
    parent = fetch_one(conn, 'SELECT * FROM skills WHERE skill_id=%s', (skill_id,))
    validation, issues, frozen = compile_workflow_v2_for_version(conn, parent_skill=parent,
        workflow_definition=definition, user_id=actor, is_admin=True, freeze_dependencies=True)
    if validation == 'error' or issues:
        raise ContentReleaseError('general_batch_target_freeze_failed', detail=str(issues))
    version = deepcopy(payload['version'])
    release = dict(schema_version='content_release_general_install/v1', deployment_id=deployment_id,
        asset_key=batch['asset_key'], source_identity=owner._general_source_identity((loads_json(deployment['result_json'], {}) or {})['manifest'], asset))
    version['authoring_meta']['content_release'] = release
    version.update(workflow_definition=frozen, version_label='content-'+batch['content_hash'][7:23])
    version_id = create_skill_version(conn, skill_id, version, caller_is_admin=True, caller_user_id=actor,
        content_release_metadata={'source_ref': f"content_release:{deployment_id}:{batch['asset_key']}"})
    saved = fetch_one(conn, 'SELECT compiled_dsl_json,validation_result FROM skill_versions WHERE skill_version_id=%s', (version_id,))
    if saved['validation_result'] == 'error':
        raise ContentReleaseError('general_batch_target_freeze_failed')
    editable = loads_json(saved['compiled_dsl_json'], {}) or {}
    editable.pop('frozen_dependencies', None)
    refs = dict(skill_id=skill_id, skill_version_id=version_id, owner_user_id=actor,
        install_stage='content_verified', source_payload=payload, release_metadata=release,
        content_projection_hash=batch['content_hash'], source_identity=release['source_identity'],
        judge_refs=dict(skill_id=single_refs['skill_id'], skill_version_id=single_refs['skill_version_id']),
        mapped_source_definition=definition, editable_target=editable,
        before_refs=before, owned_by_deployment=before.get('owned_by_deployment', True), reused=False)
    owner._check_general_batch_target(conn, batch, refs)
    owner._save_general_refs(conn, deployment_id, batch, refs, generation)
    conn.execute("UPDATE content_deployment_items SET status='validation_required',proof_refs_json='{}',error_code=NULL,error_detail=NULL WHERE import_id=%s AND asset_key=%s", (deployment_id, batch['asset_key']))
    link = dict(skill_id=skill_id, skill_version_id=version_id, single_version_id=single_refs['skill_version_id'],
        **_editor_contract('workflow', skill_id, version_id, 'general_workflow_v2', is_admin=True))
    meta['table_batch_entry'] = link
    execute(conn, 'UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s', (dumps_json(meta), single_refs['skill_version_id']))
    single_refs['batch_link'] = link
    owner._save_general_refs(conn, deployment_id, single, single_refs, generation)
    owner._check_general_target(conn, single, single_refs, published=True)
    return link
