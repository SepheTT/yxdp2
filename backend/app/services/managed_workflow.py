"""Lifecycle checks for exact workflow Versions created by a workspace."""

import json

from app.core.database import fetch_all, fetch_one, loads_json, utc_now_iso
from app.services import skill_reference_scope_service as references


def definition(version):
    if not references.is_workspace_version(version) or version.get('runtime_mode') != 'workflow':
        return None
    from app.services.general_workflow_v2_service import is_workflow_v2_definition

    graph = loads_json(version.get('compiled_dsl_json'), {})
    if not is_workflow_v2_definition(graph):
        raise ValueError('workspace_workflow_invalid')
    declared = references.meta(version)['form_source'].get('workspace_material') or {}
    requirements = declared.get('requirements') or {}
    if declared.get('kind') == 'step_chain' and requirements.get('version') == 2:
        from app.services import workspace_workflow_chain as chains

        frozen = (graph.get('frozen_dependencies') or {}).get('skills') or {}
        if (not chains.matches(graph, requirements)
                or any(entry.get('workspace_step') is not True for entry in frozen.values())):
            raise ValueError('workspace_workflow_invalid')
    return graph


def private_step(version):
    source = references.meta(version).get('workflow_step_source')
    return source if isinstance(source, dict) else None


def reject_independent_step(version):
    if private_step(version) is not None:
        raise ValueError('workspace_workflow_step_requires_parent')


def reject_independent_edit(version):
    reject_independent_step(version)
    if definition(version) is not None:
        raise ValueError('workspace_workflow_edit_in_workspace')


def reject_export(version):
    if private_step(version) is not None or definition(version) is not None:
        raise ValueError('workspace_workflow_content_export_unsupported')


def exclude_private_steps_sql(skill_id_sql):
    return ("NOT EXISTS (SELECT 1 FROM skill_versions private_step WHERE private_step.skill_id=" + skill_id_sql
            + " AND NULLIF(private_step.authoring_meta_json,'')::jsonb ? 'workflow_step_source')")


def step_fingerprint(version):
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services.workspace_material_binding import declaration

    metadata = references.meta(version)
    return references.digest(dict(content=version_fingerprint(version), material=declaration(version),
        step_source=private_step(version), reference_basis=references.published_basis(version) or references.candidate(version),
        evidence_contract=metadata.get('evidence_contract'), author_shape=metadata.get('author_shape'),
        tools=loads_json(version.get('tool_runtime_tools_json'), None)))


def load_step(conn, entry, *, parent_skill_id, root_id, user_id, lock=False, write_snapshot=False):
    if not entry.get('skill_version_id') or not entry.get('content_hash'):
        raise ValueError('workspace_workflow_step_not_frozen')
    lock_clause = ' FOR SHARE OF s FOR NO KEY UPDATE OF v' if write_snapshot else ' FOR SHARE OF s, v' if lock else ''
    row = fetch_one(conn, '''SELECT v.*, s.status AS skill_status, s.archived_at AS skill_archived_at,
        s.owner_user_id, s.updated_by, s.visibility_scope, s.execution_profile FROM skill_versions v
        JOIN skills s USING(skill_id) WHERE v.skill_id=%s AND v.skill_version_id=%s'''
        + lock_clause, (entry['skill_id'], entry['skill_version_id']))
    if not row or row['skill_archived_at'] or row['execution_profile'] != 'general_flexible':
        raise ValueError('workspace_workflow_step_unavailable')
    if row['runtime_mode'] not in ('default', 'deep_agent') or (
            row['runtime_mode'] == 'deep_agent' and row['runtime_status'] != 'ready'):
        raise ValueError('workspace_workflow_step_unavailable')
    owner = row['owner_user_id'] or row['updated_by']
    source = private_step(row)
    if source is not None:
        if (entry.get('workspace_step') is not True
                or source.get('parent_skill_id') != parent_skill_id or source.get('root_id') != root_id
                or row['is_published'] or entry.get('published_at_freeze')):
            raise ValueError('workspace_workflow_step_requires_parent')
    elif (entry.get('workspace_step') or entry.get('published_at_freeze') is not True
          or row['skill_status'] != 'published'
          or (owner not in (user_id, 'default') and row['visibility_scope'] not in ('shared', 'system'))):
        raise ValueError('workspace_workflow_step_unavailable')
    if not source:
        from app.services.skill_runtime_policy import resolve_runtime_policy, enforce_runtime_policy

        policy = resolve_runtime_policy(conn, entry['skill_id'], user_id=user_id, is_admin=False,
            purpose='production_review', explicit_version_id=entry['skill_version_id'], require_published_version=False)
        enforce_runtime_policy(policy)
    if step_fingerprint(row) != entry['content_hash']:
        raise ValueError('workspace_workflow_step_drift')
    from app.services.general_workflow_v2_service import child_external_binding_snapshot

    if child_external_binding_snapshot(conn, row) != entry.get('external_bindings', []) or entry.get('external_write_capable'):
        raise ValueError('workspace_workflow_step_drift')
    basis = references.published_basis(row) or references.candidate(row)
    if references.scope_hash(references.current(conn, row['skill_id'])) != entry.get('reference_scope_hash'):
        raise ValueError('workspace_workflow_step_reference_changed')
    if basis and references.validate_members(conn, basis['members'], user_id=user_id, is_admin=False):
        raise ValueError('workspace_workflow_step_reference_unavailable')
    return row


def validate_frozen(conn, version, *, user_id, lock=False, write_snapshots=False):
    from app.services.general_workflow_v2_service import (
        _assert_frozen_manifest_still_runnable, validate_general_workflow_v2_definition,
    )

    graph = definition(version)
    manifest = (graph or {}).get('frozen_dependencies')
    if not isinstance(manifest, dict) or manifest.get('external_operations'):
        raise ValueError('workspace_workflow_dependencies_invalid')
    status, _, _ = validate_general_workflow_v2_definition(workflow_definition=graph)
    if status != 'pass':
        raise ValueError('workspace_workflow_invalid')
    source = references.meta(version)['form_source']
    steps = {}
    for entry in sorted((manifest.get('skills') or {}).values(), key=lambda value: (
            value['skill_id'], value['skill_version_id'])):
        row = load_step(conn, entry, parent_skill_id=version['skill_id'],
                        root_id=source['workspace_root_id'], user_id=user_id, lock=lock, write_snapshot=write_snapshots)
        steps[row['skill_version_id']] = row
    _assert_frozen_manifest_still_runnable(conn, definition=graph, manifest=manifest,
                                         user_id=user_id, is_admin=False, workspace_steps_verified=True)
    return graph, steps


def parent_step(conn, *, parent_run_id, node_id, user_id, lock=False, starting=False):
    from app.services import workspace_material_binding as materials
    from app.services.general_workflow_v2_service import workflow_v2_hashes

    parent = materials.saved_row(conn, parent_run_id)
    if not parent or parent['parent_run_id'] or (starting and parent['user_id'] != user_id):
        raise ValueError('workspace_workflow_parent_missing')
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                        (parent['skill_id'], parent['skill_version_id']))
    graph = definition(version or {})
    live = materials.read_binding(conn, parent, user_id=user_id, version=version) if graph is not None else None
    if not live or live[2].get('workflow_hashes') != workflow_v2_hashes(graph):
        raise ValueError('workspace_workflow_parent_changed')
    if starting and parent['run_purpose'] == 'studio_eval':
        from app.services.authoring_workspace_identity import version_root

        root = version_root(conn, version)
        trial = live[2]
        key = trial.get('attempt_key')
        attempt = (root or {}).get('workspace', {}).get('attempts', {}).get(key)
        if (not root or root['state'] == 'archived' or not attempt or attempt.get('cancelled')
                or attempt['run_id'] != parent_run_id or (key != root['workspace']['active_attempt_key']
                    and attempt['purpose'] not in ('repeat', 'secondary'))):
            raise ValueError('workspace_workflow_parent_changed')
    entry = (graph['frozen_dependencies'].get('skills') or {}).get(node_id)
    if not entry:
        raise ValueError('workspace_workflow_step_not_frozen')
    step = load_step(conn, entry, parent_skill_id=parent['skill_id'], root_id=(
        references.meta(version)['form_source']['workspace_root_id']), user_id=parent['user_id'], lock=lock)
    return parent, live, step


def seal_step_snapshot(conn, version):
    from app.services.skill_snapshot_service import (
        _version_snapshot_dir, create_strict_snapshot, verify_strict_snapshot,
    )

    skill_id, version_id = version['skill_id'], version['skill_version_id']
    if private_step(version) is not None:
        return create_strict_snapshot(conn, skill_id, version_id)
    snapshot_digest = version.get('snapshot_digest')
    if not snapshot_digest:
        raise ValueError('workspace_workflow_step_snapshot_missing')
    manifest = verify_strict_snapshot(skill_id, version_id, digest=snapshot_digest)
    root = _version_snapshot_dir(skill_id, version_id)
    archived = {**version, 'bundle_root_path': manifest['bundle_root_path']}
    for directory, fields in (
        ('source', ('clinical_intent', 'logic_notes', 'input_schema_json', 'output_schema_json',
                    'skill_config_json', 'authoring_meta_json')),
        ('compiled', ('launch_contract_json', 'compiled_dsl_json', 'runtime_bundle_json', 'authoring_bundle_json')),
    ):
        for field in fields:
            filename = f'{field[:-5]}.json' if field.endswith('_json') else f'{field}.txt'
            path = root / directory / filename
            archived[field] = (json.loads(path.read_bytes()) if field.endswith('_json') else
                               path.read_text(encoding='utf-8')) if path.exists() else None
    if (step_fingerprint(archived) != step_fingerprint(version)
            or archived['clinical_intent'] != (version.get('clinical_intent') or None)
            or any(archived[field] != loads_json(version.get(field), None) for field in (
                'compiled_dsl_json', 'runtime_bundle_json', 'authoring_bundle_json'))):
        raise ValueError('workspace_workflow_step_snapshot_changed')
    return manifest


def approval(conn, version, run_id, *, author_id, approver_id, graph, step_snapshots, review_digest):
    from app.services.general_workflow_v2_service import workflow_v2_hashes
    from app.services.skill_snapshot_service import strict_snapshot_metadata
    from app.services.workspace_material_binding import KEY, declaration

    row = fetch_one(conn, '''SELECT ended_at, options_json, skill_version_snapshot_json FROM general_runs
        WHERE run_id=%s''', (run_id,))
    proof = loads_json(row['skill_version_snapshot_json'], {})['workflow_v2_proof']
    binding = loads_json(row['options_json'], {})[KEY]
    hashes = workflow_v2_hashes(graph)
    value = dict(version_id=version['skill_version_id'], run_id=run_id, review_digest=review_digest, author_user_id=author_id,
        approver_user_id=approver_id, approved_at=utc_now_iso(), trial_ended_at=str(row['ended_at']),
        hashes={key: hashes[key] for key in ('execution_definition_hash', 'dependency_manifest_hash', 'input_schema_hash')},
        proof_digest=references.digest(proof), material_digest=references.digest(binding),
        declaration_digest=references.digest(declaration(version)), step_snapshots=step_snapshots,
        reference_digest=references.digest(references.candidate(version)))
    staged = strict_snapshot_metadata(version['skill_id'], version['skill_version_id'])
    if staged is not None:
        prior = staged.get('workspace_review_approval') or {}
        value['approved_at'] = prior.get('approved_at')
        if prior != value or not value['approved_at']:
            raise ValueError('workspace_snapshot_retry_mismatch')
    return value


def approved_reactivation(conn, version):
    from app.services.general_workflow_v2_service import workflow_v2_hashes
    from app.services.skill_snapshot_service import verify_strict_snapshot, _version_snapshot_dir
    from app.services.workspace_material_binding import declaration, validate_reactivation

    references.require_workspace_publication(version)
    value = references.meta(version).get('workspace_review_approval') or {}
    run_id = value.get('run_id')
    if (not run_id or run_id != version.get('last_dryrun_run_id')
            or value.get('version_id') != version['skill_version_id'] or not value.get('author_user_id')
            or value.get('declaration_digest') != references.digest(declaration(version))
            or value.get('reference_digest') != references.digest(references.candidate(version))
            or not all(value.get(key) for key in ('proof_digest', 'material_digest', 'approver_user_id', 'approved_at'))):
        raise ValueError('workspace_workflow_approval_missing')
    events = fetch_all(conn, '''SELECT payload_json FROM nl_authoring_events WHERE skill_version_id=%s
        AND event_type='workspace_review_approved' AND success IS TRUE''', (version['skill_version_id'],))
    if not any(loads_json(event['payload_json'], {}) == value for event in events):
        raise ValueError('workspace_workflow_approval_missing')
    graph, steps = validate_frozen(conn, version, user_id=value['author_user_id'], lock=True)
    hashes = workflow_v2_hashes(graph)
    if value.get('hashes') != {key: hashes[key] for key in (
            'execution_definition_hash', 'dependency_manifest_hash', 'input_schema_hash')}:
        raise ValueError('workspace_workflow_approval_changed')
    if value.get('step_snapshots') != {key: step.get('snapshot_digest') for key, step in steps.items()}:
        raise ValueError('workspace_workflow_step_snapshot_changed')
    skill_id, version_id = version['skill_id'], version['skill_version_id']
    verify_strict_snapshot(skill_id, version_id, digest=version['snapshot_digest'])
    root = _version_snapshot_dir(skill_id, version_id)
    frozen_meta = json.loads((root / 'source' / 'authoring_meta.json').read_bytes())
    if (frozen_meta.get('workspace_review_approval') != value
            or frozen_meta.get('published_reference_basis') != references.published_basis(version)
            or json.loads((root / 'compiled' / 'compiled_dsl.json').read_bytes()) != graph):
        raise ValueError('workspace_workflow_approval_changed')
    for step in steps.values():
        if not step.get('snapshot_digest'):
            raise ValueError('workspace_workflow_step_snapshot_missing')
        verify_strict_snapshot(step['skill_id'], step['skill_version_id'], digest=step['snapshot_digest'])
        validate_reactivation(conn, step, user_id=value['author_user_id'])
    validate_reactivation(conn, version, user_id=value['author_user_id'])
    return value
