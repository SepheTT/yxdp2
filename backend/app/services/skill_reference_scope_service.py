"""Host-owned candidate reference membership. Production keeps skill-level bindings.

No caller-supplied option grants access. A trial descriptor is accepted only when
it matches its persisted run, exact version, actor and immutable candidate.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json
from app.services.skill_brief import digest

SCHEMA = 'skill_reference_basis/v1'
RUN_KEY = '_reference_trial'
FIELDS = ('doc_id', 'file_id', 'binding_role', 'binding_scope', 'enabled', 'priority', 'identity')


def supports_trial(version):
    return (version.get('runtime_mode') == 'deep_agent' and version.get('execution_protocol') == 'tool_runtime_v1'
            and not uses_child_reference_scope(version))


def uses_child_reference_scope(version):
    # This existing record track clones parent options into child runs. Its
    # child authority is a separate contract, outside the candidate trial track.
    config = loads_json(version.get('skill_config_json') or version.get('skill_config'), {}) or {}
    from app.services.check_items_contract import PER_OBJECT_MARKER
    if config.get('record_reading_contract') != PER_OBJECT_MARKER or config.get('object_scope'):
        return False
    from app.services.decision_rules_lifecycle import declaration
    from app.services.per_check_packet_contract import packet_enabled
    return declaration(version) is None and not packet_enabled(version)


def meta(version):
    return loads_json(version.get('authoring_meta_json') or version.get('authoring_meta'), {}) or {}


def canonical(members):
    try:
        result = [{k: m[k] for k in FIELDS} for m in members]
        if any(not isinstance(m['doc_id'], str) or not m['doc_id'] or m['binding_role'] != 'reference'
                or type(m['enabled']) is not bool or type(m['priority']) is not int
                or not isinstance(m['identity'], str) for m in result):
            raise ValueError('reference_basis_malformed')
    except (KeyError, TypeError) as exc:
        raise ValueError('reference_basis_malformed') from exc
    if len({m['doc_id'] for m in result}) != len(result):
        raise ValueError('reference_basis_duplicate_document')
    return sorted(result, key=lambda m: m['doc_id'])


def scope_hash(members):
    return digest(canonical(members))


def _document(conn, doc_id):
    row = fetch_one(conn, '''SELECT d.*, f.file_sha256, f.lifecycle_status,
        f.stored_path, f.storage_backend, f.storage_key FROM kb_documents d
        LEFT JOIN files f ON f.file_id=d.source_file_id WHERE d.doc_id=%s''', (doc_id,))
    if not row:
        raise ValueError('reference_document_missing:' + str(doc_id))
    return row


def _identity(row):
    return digest({k: row.get(k) for k in ('source_file_id', 'file_sha256',
        'active_parse_run_id', 'active_retrieval_projection_id', 'active_projection_hash')})


def member(conn, doc_id, **semantics):
    row = _document(conn, doc_id)
    return dict(doc_id=str(doc_id), file_id=row.get('source_file_id'), identity=_identity(row),
        binding_role='reference', binding_scope=semantics.get('binding_scope', 'specific_skill'),
        enabled=bool(semantics.get('enabled', True)), priority=int(semantics.get('priority', 0)))


def current(conn, skill_id):
    rows = fetch_all(conn, '''SELECT * FROM skill_kb_bindings WHERE skill_id=%s
        AND COALESCE(binding_role,'reference')='reference' ORDER BY doc_id''', (skill_id,))
    return canonical([member(conn, r['doc_id'], **{k: r[k] for k in ('binding_scope', 'enabled', 'priority')}) for r in rows])


def baseline(conn, skill_id):
    fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR SHARE', (skill_id,))
    published = fetch_one(conn, 'SELECT skill_version_id FROM skill_versions WHERE skill_id=%s AND is_published=1', (skill_id,))
    members = current(conn, skill_id)
    return dict(skill_id=skill_id, version_id=(published or {}).get('skill_version_id'),
        members=members, hash=scope_hash(members))


def validate_members(conn, members, *, user_id, is_admin):
    from app.services.general_authoring_service import _resolve_resources
    from app.services.library_access_service import resolve_readable_doc_ids
    from app.core.storage import require_local_path
    for m in canonical(members):
        row = _document(conn, m['doc_id'])
        if _identity(row) != m['identity'] or row.get('source_file_id') != m['file_id']:
            raise ValueError('reference_document_changed:' + m['doc_id'])
        if not m['file_id']:
            raise ValueError('reference_file_mapping_unavailable:' + m['doc_id'])
        if not m['enabled']:
            continue
        mappings = fetch_all(conn, 'SELECT doc_id FROM kb_documents WHERE source_file_id=%s', (m['file_id'],))
        if len(mappings) != 1 or str(mappings[0]['doc_id']) != m['doc_id']:
            raise ValueError('reference_file_mapping_ambiguous:' + m['file_id'])
        resources = _resolve_resources(conn, resources=[dict(file_id=m['file_id'], role='reference')], user_id=user_id, is_admin=is_admin)
        if str(resources[0]['doc_id']) != m['doc_id'] or m['doc_id'] not in resolve_readable_doc_ids(
                conn, user_id=user_id, is_admin=is_admin, requested_doc_ids=[m['doc_id']]):
            raise ValueError('reference_not_accessible:' + m['doc_id'])
        try:
            path = require_local_path(row)
            if not path.is_file():
                raise ValueError('reference_file_unavailable:' + m['file_id'])
            hasher = hashlib.sha256()
            with path.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    hasher.update(chunk)
        except OSError as exc:
            raise ValueError('reference_file_unavailable:' + m['file_id']) from exc
        if not row.get('file_sha256') or hasher.hexdigest() != row['file_sha256']:
            raise ValueError('reference_file_content_changed:' + m['file_id'])


def build_candidate(conn, *, skill_id, file_ids, source, user_id, is_admin, base=None):
    from app.services.general_authoring_service import _resolve_resources
    base = deepcopy(base or baseline(conn, skill_id))
    old = {m['file_id']: m for m in base['members']}
    if any(m['enabled'] and not m['file_id'] for m in base['members']):
        raise ValueError('reference_file_mapping_unavailable')
    resolved = _resolve_resources(conn, resources=[dict(file_id=f, role='reference') for f in dict.fromkeys(file_ids)],
        user_id=user_id, is_admin=is_admin)
    members = []
    for r in resolved:
        conflict = fetch_one(conn, '''SELECT binding_role FROM skill_kb_bindings WHERE skill_id=%s AND doc_id=%s
            AND COALESCE(binding_role,'reference')<>'reference' ''', (skill_id, r['doc_id']))
        if conflict:
            raise ValueError('basis_bound_with_other_role')
        prior = old.get(r['file_id']) or {}
        members.append(member(conn, r['doc_id'], binding_scope=prior.get('binding_scope', 'specific_skill'),
            priority=prior.get('priority', 0)))
    members = canonical(members)
    validate_members(conn, members, user_id=user_id, is_admin=is_admin)
    return dict(schema_version=SCHEMA, members=members, hash=scope_hash(members),
        baseline=base, source=deepcopy(source))


def candidate(version):
    value = meta(version).get('reference_basis')
    if value is None:
        return None
    if (not isinstance(value, dict) or value.get('schema_version') != SCHEMA
            or not isinstance(value.get('source'), dict) or not isinstance(value.get('baseline'), dict)
            or value.get('hash') != scope_hash(value.get('members', []))):
        raise ValueError('reference_basis_malformed')
    return value


def validate_source(conn, basis, *, lock=False):
    source = basis['source']
    if source.get('kind') == 'content_release':
        if source.get('pending_readiness'):
            raise ValueError('reference_target_trial_required')
        return
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s' + (' FOR UPDATE' if lock else ''),
        (source.get('form_draft_id'),))
    if (not row or row['revision'] != source.get('source_revision')
            or digest(row['form_json']) != source.get('source_hash')
            or set(row['form_json'].get('basis_file_ids', [])) != {m['file_id'] for m in basis['members'] if m['enabled']}):
        raise ValueError('reference_source_changed_regenerate_required')


def attach_candidate(conn, *, skill_id, version_id, source, user_id, is_admin):
    row = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s AND skill_id=%s', (version_id, skill_id))
    form = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s', (source['form_draft_id'],))
    base = (form.get('generation_json') or {}).get('reference_baseline')
    existing = candidate(row)
    if existing is not None:
        return
    generation = next((g for g in (form.get('generation_json') or {}).get('generations', [])
        if g.get('source_revision') == source['source_revision']), {})
    basis = generation.get('reference_basis') or build_candidate(conn, skill_id=skill_id, file_ids=form['form_json'].get('basis_file_ids', []),
        source={k: source[k] for k in ('form_draft_id', 'source_revision', 'source_hash')},
        user_id=user_id, is_admin=is_admin, base=base)
    if basis['baseline']['version_id'] is None:
        live = baseline(conn, skill_id)
        if live['version_id'] is None:
            basis = {**basis, 'baseline': live}
    validate_members(conn, basis['members'], user_id=user_id, is_admin=is_admin)
    # Other runtimes keep their existing protection; only the tool runtime can trial new membership.
    if not supports_trial(row):
        if {m['doc_id'] for m in basis['members']} != {m['doc_id'] for m in basis['baseline']['members'] if m['enabled']}:
            raise ValueError('reference_change_runtime_unsupported')
        return
    value = meta(row)
    value.pop('published_reference_basis', None)
    value['reference_basis'] = basis
    execute(conn, 'UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s', (dumps_json(value), version_id))


def reject_external(options):
    if isinstance(options, dict):
        if RUN_KEY in options or 'reference_basis' in options or 'published_reference_basis' in options:
            raise ValueError('reference_trial_options_host_owned')
        for value in options.values():
            reject_external(value)
    elif isinstance(options, list):
        for value in options:
            reject_external(value)


def freeze(conn, *, skill_id, version, user_id, is_admin, run_purpose, options, run_id, requested_scope=None, candidate_trial=True):
    """Take a short skill lock until the caller commits the run, before execution."""
    from app.services.tool_runtime.search_skill_kb_tool import _resolve_bound_doc_ids
    reject_external(options)
    skill = fetch_one(conn, 'SELECT * FROM skills WHERE skill_id=%s FOR SHARE', (skill_id,))
    exact = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
        (skill_id, version.get('skill_version_id')))
    basis = candidate(exact or version) if run_purpose == 'studio_eval' else None
    if basis is not None:
        if not candidate_trial:
            raise ValueError('reference_trial_entry_unsupported')
        if not skill or not (is_admin or (skill.get('owner_user_id') or skill.get('updated_by')) == user_id):
            raise ValueError('reference_trial_author_required')
        if not supports_trial(exact or version) and {m['doc_id'] for m in basis['members'] if m['enabled']} != {
                m['doc_id'] for m in current(conn, skill_id) if m['enabled']}:
            raise ValueError('reference_change_runtime_unsupported')
        if basis['source'].get('kind') == 'content_release' and basis['source'].get('pending_readiness'):
            # Indexing may complete after installation. Freeze the ready target
            # identity once, before any trial can mint a proof for this candidate.
            fetch_one(conn, 'SELECT skill_version_id FROM skill_versions WHERE skill_version_id=%s FOR UPDATE', (version['skill_version_id'],))
            basis = deepcopy(basis)
            basis['members'] = canonical([member(conn, m['doc_id'], **{k: m[k] for k in ('binding_scope', 'enabled', 'priority')})
                for m in basis['members']])
            validate_members(conn, basis['members'], user_id=user_id, is_admin=is_admin)
            basis['hash'] = scope_hash(basis['members'])
            basis['source'].pop('pending_readiness')
            value = meta(exact)
            value['reference_basis'] = basis
            execute(conn, 'UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
                (dumps_json(value), version['skill_version_id']))
            version['authoring_meta_json'] = dumps_json(value)
        validate_source(conn, basis)
        validate_members(conn, basis['members'], user_id=user_id, is_admin=is_admin)
        docs = [m['doc_id'] for m in basis['members'] if m['enabled']]
        options[RUN_KEY] = dict(schema_version=SCHEMA, run_id=run_id, skill_id=skill_id,
            version_id=version['skill_version_id'], user_id=user_id, basis_hash=basis['hash'], source=basis['source'])
        return docs, docs
    if run_purpose != 'studio_eval' and exact:
        if not exact.get('is_published') or not skill or skill.get('status') != 'published' or skill.get('archived_at'):
            raise ValueError('skill_not_active_published')
    return _resolve_bound_doc_ids(conn, skill_id=skill_id, user_id=user_id, is_admin=is_admin, kb_scope=requested_scope), None


def trial_doc_ids(conn, *, run_id, user_id, skill_id=None, version_id=None):
    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    if not run:
        return None
    options = loads_json(run.get('options_json'), {}) or {}
    descriptor = options.get(RUN_KEY)
    if descriptor is None:
        if run.get('run_purpose') == 'studio_eval':
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (run['skill_version_id'],))
            if candidate(version or {}) is not None:
                raise ValueError('reference_trial_snapshot_required')
        return None
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (run['skill_version_id'],))
    basis = candidate(version or {})
    expected = dict(schema_version=SCHEMA, run_id=str(run_id), skill_id=run['skill_id'],
        version_id=run['skill_version_id'], user_id=run['user_id'], basis_hash=(basis or {}).get('hash'), source=(basis or {}).get('source'))
    docs = [m['doc_id'] for m in (basis or {}).get('members', []) if m['enabled']]
    if (not basis or descriptor != expected or run.get('run_purpose') != 'studio_eval'
            or run['user_id'] != user_id or (skill_id and skill_id != run['skill_id'])
            or (version_id and version_id != run['skill_version_id'])
            or (options.get('kb_scope') or {}).get('doc_ids') != docs):
        raise ValueError('reference_trial_identity_mismatch')
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    validate_members(conn, basis['members'], user_id=user_id, is_admin=actor.role == 'admin')
    return docs


def resolve_run_doc_ids(conn, *, run_id, skill_id, user_id, is_admin, kb_scope=None, version=None):
    docs = trial_doc_ids(conn, run_id=run_id, user_id=user_id, skill_id=skill_id) if version is None or candidate(version) is not None else None
    if docs is not None:
        return docs
    from app.services.tool_runtime.search_skill_kb_tool import _resolve_bound_doc_ids
    return _resolve_bound_doc_ids(conn, skill_id=skill_id, user_id=user_id, is_admin=is_admin, kb_scope=kb_scope)


def replace_bindings(conn, *, skill_id, members, user_id, is_admin):
    from app.services.kb_service import bind_existing_doc, delete_binding
    fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (skill_id,))
    validate_members(conn, members, user_id=user_id, is_admin=is_admin)
    wanted = {m['doc_id']: m for m in canonical(members)}
    rows = fetch_all(conn, 'SELECT * FROM skill_kb_bindings WHERE skill_id=%s', (skill_id,))
    for row in rows:
        if (row.get('binding_role') or 'reference') != 'reference':
            if row['doc_id'] in wanted:
                raise ValueError('basis_bound_with_other_role')
            continue
        m = wanted.pop(row['doc_id'], None)
        if m is None:
            delete_binding(conn, skill_id, row['binding_id'])
        else:
            if row['enabled'] and not m['enabled']:
                from app.services.kb_service import _assert_binding_not_required_by_published_workflow
                _assert_binding_not_required_by_published_workflow(conn, skill_id=skill_id, doc_id=row['doc_id'], action='disable')
            execute(conn, '''UPDATE skill_kb_bindings SET binding_scope=%s,enabled=%s,priority=%s
                WHERE binding_id=%s''', (m['binding_scope'], m['enabled'], m['priority'], row['binding_id']))
    for m in wanted.values():
        bind_existing_doc(conn, skill_id, m['doc_id'], **{k: m[k] for k in ('binding_scope', 'binding_role', 'enabled', 'priority')})


def publish(conn, *, skill_id, version, user_id, is_admin):
    basis = candidate(version)
    if basis is None:
        return False
    value = meta(version)
    published = value.get('published_reference_basis')
    live = baseline(conn, skill_id)
    if published:
        if live['version_id'] == version['skill_version_id'] and live['hash'] == basis['hash'] and published == basis:
            return True
        raise ValueError('reference_candidate_already_published')
    validate_source(conn, basis, lock=True)
    if (live['version_id'], live['hash']) != (basis['baseline']['version_id'], basis['baseline']['hash']):
        raise ValueError('reference_published_baseline_changed')
    replace_bindings(conn, skill_id=skill_id, members=basis['members'], user_id=user_id, is_admin=is_admin)
    value['published_reference_basis'] = deepcopy(basis)
    execute(conn, 'UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
        (dumps_json(value), version['skill_version_id']))
    version['authoring_meta_json'] = dumps_json(value)
    return False


def verify_published_snapshot(skill_id, version_id, basis, manifest):
    """An immutable filesystem residue from a rolled-back publish must agree."""
    from app.services.skill_snapshot_service import _version_snapshot_dir
    path = _version_snapshot_dir(skill_id, version_id) / 'source' / 'authoring_meta.json'
    entry = next((f for f in manifest.get('source_files', []) if f.get('name') == 'authoring_meta.json'), None)
    try:
        data = path.read_bytes()
        saved = json.loads(data)
        if (not entry or path.is_symlink() or entry.get('size') != len(data)
                or entry.get('sha256') != hashlib.sha256(data).hexdigest()
                or saved.get('reference_basis') != basis or saved.get('published_reference_basis') != basis):
            raise ValueError('reference_publish_snapshot_mismatch')
    except (OSError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError('reference_publish_snapshot_mismatch') from exc


def restore(conn, *, skill_id, version, user_id, is_admin):
    value = meta(version).get('published_reference_basis')
    if not value or value != candidate(version):
        raise ValueError('无可验证资料快照：请基于该版创建草稿、确认资料并重新试跑发布')
    replace_bindings(conn, skill_id=skill_id, members=value['members'], user_id=user_id, is_admin=is_admin)


def restore_deployment(conn, *, skill_id, version, deployment_id, user_id, is_admin):
    """Only the deployment's observed before-state may replace a missing legacy snapshot."""
    deployment = fetch_one(conn, 'SELECT * FROM skill_asset_imports WHERE import_id=%s FOR UPDATE', (deployment_id,))
    rows = fetch_all(conn, 'SELECT * FROM content_deployment_items WHERE import_id=%s', (deployment_id,))
    live = baseline(conn, skill_id)
    for item in rows:
        refs = loads_json(item.get('target_refs_json'), {}) or {}
        anchor, publication = refs.get('restore_anchor') or {}, refs.get('publication') or {}
        if (deployment and anchor.get('deployment_id') == deployment_id and anchor.get('skill_id') == skill_id
                and anchor.get('version_id') == version['skill_version_id']
                and scope_hash(anchor.get('members', [])) == anchor.get('hash')
                and publication.get('deployment_id') == deployment_id and publication.get('generation') == deployment['job_generation']
                and publication.get('stage') == 'published' and publication.get('after') == live['version_id']
                and publication.get('after_reference_hash') == live['hash']):
            replace_bindings(conn, skill_id=skill_id, members=anchor['members'], user_id=user_id, is_admin=is_admin)
            return
    raise ValueError('reference_deployment_restore_anchor_invalid')


def project_draft(conn, row, *, user_id, is_admin):
    base = (row.get('generation_json') or {}).get('reference_baseline')
    if not base:
        return None
    selected = set(row['form_json'].get('basis_file_ids', []))
    old = {m['file_id'] for m in base['members'] if m['enabled'] and m['file_id']}
    live = baseline(conn, base['skill_id'])
    items = []
    for m in live['members']:
        if not m['enabled']:
            continue
        status = '可用'
        try:
            validate_members(conn, [m], user_id=user_id, is_admin=is_admin)
        except ValueError:
            status = ('无文件映射，不能编辑' if not m['file_id'] else '资料不可用：请核对访问权限、启用状态、索引和原文件')
        items.append(dict(doc_id=m['doc_id'], file_id=m['file_id'], status=status))
    return dict(current=items, added_file_ids=sorted(selected - old), removed_file_ids=sorted(old - selected),
        pending=selected != old, baseline_version_id=base['version_id'],
        baseline_changed=(live['version_id'],live['hash']) != (base['version_id'],base['hash']))
