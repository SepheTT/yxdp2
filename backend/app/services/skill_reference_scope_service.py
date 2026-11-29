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
    if is_workspace_version(version) and version.get('runtime_mode') == 'workflow':
        return True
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
    # References follow the file; parsing and retrieval are rebuildable views.
    return digest({k: row.get(k) for k in ('source_file_id', 'file_sha256')})


def _legacy_identity(row):
    return digest({k: row.get(k) for k in ('source_file_id', 'file_sha256',
        'active_parse_run_id', 'active_retrieval_projection_id', 'active_projection_hash')})


def _matches_identity(conn, saved, row):
    """Resolve old digests without rewriting immutable basis/proof hashes.

    An old digest cannot be inverted. Reconstruct it from the current state or
    retained projection history, using ONLY the current file ID and bytes hash.
    Missing history fails closed; it must never bless a changed file.
    """
    if row.get('source_file_id') != saved['file_id']:
        return False
    if saved['identity'] in (_identity(row), _legacy_identity(row)):
        return True
    history = fetch_all(conn, '''SELECT p.parse_run_id, p.projection_id, p.projection_hash
        FROM document_retrieval_projections p
        JOIN document_parse_runs r ON r.parse_run_id=p.parse_run_id
        WHERE p.source_document_id=%s AND r.source_file_id=%s AND r.source_file_sha256=%s''',
        (saved['doc_id'], row.get('source_file_id'), row.get('file_sha256')))
    return any(saved['identity'] == _legacy_identity(dict(row,
        active_parse_run_id=p['parse_run_id'], active_retrieval_projection_id=p['projection_id'],
        active_projection_hash=p['projection_hash'])) for p in history)


def same_scope(conn, left, right):
    """Compare file semantics while leaving stored hashes as audit anchors."""
    for value in (left, right):
        if value.get('hash') != scope_hash(value.get('members', [])):
            raise ValueError('reference_basis_malformed')
    a, b = canonical(left['members']), canonical(right['members'])
    if [{k: m[k] for k in FIELDS if k != 'identity'} for m in a] != [
            {k: m[k] for k in FIELDS if k != 'identity'} for m in b]:
        return False
    for old, new in zip(a, b):
        if old['identity'] != new['identity']:
            row = _document(conn, old['doc_id'])
            if not (_matches_identity(conn, old, row) and _matches_identity(conn, new, row)):
                return False
    return True


def matches_current(conn, skill_id, saved):
    members = current(conn, skill_id)
    return same_scope(conn, saved, dict(members=members, hash=scope_hash(members)))


def _current_hash_matches(conn, skill_id, saved_hash):
    # Deployment receipts may hold only a hash. The exact published basis is
    # the witness for an old hash; never accept an arbitrary historical scope.
    members = current(conn, skill_id)
    live = dict(members=members, hash=scope_hash(members))
    if live['hash'] == saved_hash:
        return True
    row = fetch_one(conn, 'SELECT authoring_meta_json FROM skill_versions WHERE skill_id=%s AND is_published=1', (skill_id,))
    saved = published_basis(row or {})
    return bool(saved and saved['hash'] == saved_hash and same_scope(conn, saved, live))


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
    from app.services.general_authoring_service import _resolve_resources, ResourceBindingError
    from app.services.library_access_service import resolve_readable_doc_ids
    from app.core.storage import require_local_path
    from app.services.reference_readiness_service import gap
    unavailable = []
    for m in canonical(members):
        row = _document(conn, m['doc_id'])
        if not _matches_identity(conn, m, row):
            raise ValueError('reference_document_changed:' + m['doc_id'])
        if not m['file_id']:
            raise ValueError('reference_file_mapping_unavailable:' + m['doc_id'])
        if not m['enabled']:
            continue
        mappings = fetch_all(conn, 'SELECT doc_id FROM kb_documents WHERE source_file_id=%s', (m['file_id'],))
        if len(mappings) != 1 or str(mappings[0]['doc_id']) != m['doc_id']:
            raise ValueError('reference_file_mapping_ambiguous:' + m['file_id'])
        try:
            resources = _resolve_resources(conn, resources=[dict(file_id=m['file_id'], role='reference')], user_id=user_id, is_admin=is_admin)
        except ResourceBindingError:
            unavailable.append(gap(dict(doc_id=m['doc_id'], file_id=m['file_id'],
                doc_title='已绑定资料 ' + m['doc_id'][:8]), 'reference_access_denied'))
            continue
        if str(resources[0]['doc_id']) != m['doc_id']:
            raise ValueError('reference_file_mapping_ambiguous:' + m['file_id'])
        missing = resources[0].get('unavailable')
        if missing:
            unavailable.append(missing)
            if missing.get('reason_code') == 'reference_file_unavailable':
                continue
        if not missing and m['doc_id'] not in resolve_readable_doc_ids(conn, user_id=user_id, is_admin=is_admin,
                requested_doc_ids=[m['doc_id']]):
            unavailable.append(gap(dict(doc_id=m['doc_id'], file_id=m['file_id'],
                doc_title='已绑定资料 ' + m['doc_id'][:8]), 'reference_access_denied'))
            continue
        try:
            path = require_local_path(row)
            if not path.is_file():
                unavailable.append(gap(row, 'reference_file_unavailable'))
                continue
            hasher = hashlib.sha256()
            with path.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    hasher.update(chunk)
        except (OSError, ValueError):
            unavailable.append(gap(row, 'reference_file_unavailable'))
            continue
        if not row.get('file_sha256') or hasher.hexdigest() != row['file_sha256']:
            raise ValueError('reference_file_content_changed:' + m['file_id'])
    return unavailable


def readiness_identity(conn, members):
    """Track whether an already selected reference has a different read generation."""
    identity = {}
    for item in members:
        if item['enabled']:
            row = _document(conn, item['doc_id'])
            identity[item['file_id']] = digest([row.get(key) for key in (
                'active_parse_run_id', 'active_retrieval_projection_id', 'active_projection_hash',
                'is_searchable', 'index_status')])
    return identity


def build_candidate(conn, *, skill_id, file_ids, source, user_id, is_admin, base=None, inherited_members=None):
    from app.services.general_authoring_service import _resolve_resources
    base = deepcopy(base or baseline(conn, skill_id))
    old = {m['file_id']: m for m in (base['members'] if inherited_members is None else inherited_members)}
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
        if inherited_members is not None and prior:
            if str(r['doc_id']) != prior['doc_id']:
                raise ValueError('workspace_reference_changed')
            members.append(prior)
        else:
            members.append(member(conn, r['doc_id'], binding_scope=prior.get('binding_scope', 'specific_skill'),
                priority=prior.get('priority', 0)))
    members = canonical(members)
    gaps = validate_members(conn, members, user_id=user_id, is_admin=is_admin)
    if inherited_members is not None and gaps:
        raise ValueError('workspace_reference_changed')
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


def published_basis(version):
    value = meta(version).get('published_reference_basis')
    if value is not None and (not isinstance(value, dict) or value.get('schema_version') != SCHEMA
            or value.get('hash') != scope_hash(value.get('members', []))):
        raise ValueError('reference_basis_malformed')
    return value


def is_workspace_version(version):
    return bool((meta(version).get('form_source') or {}).get('workspace_root_id'))


def require_workspace_publication(version):
    if not is_workspace_version(version):
        return
    from app.services.skill_snapshot_service import get_version_publication_date

    # A copied draft can inherit metadata, and a failed publish can leave a
    # manifest on disk. Require both the committed row and the exact manifest.
    if (published_basis(version) is None or not version.get('snapshot_path') or not version.get('snapshot_digest')
            or not get_version_publication_date(version['skill_id'], version['skill_version_id'])):
        raise ValueError('workspace_rollback_requires_publication')


def _trial_basis(version):
    basis = candidate(version)
    return (published_basis(version) or basis) if basis is not None else None


def validate_source(conn, basis, *, lock=False):
    source = basis['source']
    if source.get('kind') == 'content_release':
        if source.get('pending_readiness'):
            raise ValueError('reference_target_trial_required')
        return
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s' + (' FOR UPDATE' if lock else ''),
        (source.get('form_draft_id'),))
    if source.get('runtime_bridge'):
        # Saved bridge versions refer to an immutable generation, never the
        # currently edited questionnaire (including unadopted writing).
        generation = _exact_bridge_generation(row, source)
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
            (source.get('skill_id'), source.get('version_id')))
        form_source = meta(version or {}).get('form_source')
        expected = {k:v for k,v in source.items() if k not in ('skill_id', 'version_id')}
        result = generation.get('apply_result') or {}
        if (not version or form_source != expected
                or result and (result.get('skill_id'), result.get('version_id')) != (source.get('skill_id'), source.get('version_id'))
                or _generation_file_ids(generation) != {m['file_id'] for m in basis['members'] if m['enabled']}):
            raise ValueError('reference_source_changed_regenerate_required')
        return
    if (not row or row['revision'] != source.get('source_revision')
            or digest(row['form_json']) != source.get('source_hash')
            or set(row['form_json'].get('basis_file_ids', [])) != {m['file_id'] for m in basis['members'] if m['enabled']}):
        raise ValueError('reference_source_changed_regenerate_required')


def _generation_file_ids(generation):
    return {r['file_id'] for r in generation['candidate'].get('resources', []) if r.get('role') == 'reference'}


def _exact_bridge_generation(form, source):
    from app.services.authoring_form_assembler import form_candidate_hash
    marker = source.get('runtime_bridge') or {}
    matches = [g for g in ((form or {}).get('generation_json') or {}).get('generations', [])
        if g.get('generation_key') == marker.get('generation_key') and marker.get('generation_key')]
    expected = {k:v for k,v in source.items() if k not in ('skill_id', 'version_id')}
    if (len(matches) != 1 or not matches[0].get('started') or matches[0].get('bridge_source') != expected
            or form_candidate_hash(matches[0]['candidate']) != source.get('candidate_hash')
            or matches[0].get('checkpoint_id') != marker.get('checkpoint_id')
            or matches[0].get('checkpoint_hash') != marker.get('checkpoint_hash')):
        raise ValueError('reference_source_changed_regenerate_required')
    return matches[0]


def attach_candidate(conn, *, skill_id, version_id, source, user_id, is_admin):
    row = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s AND skill_id=%s', (version_id, skill_id))
    form = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s', (source['form_draft_id'],))
    base = (form.get('generation_json') or {}).get('reference_baseline')
    existing = candidate(row)
    if existing is not None:
        return
    bridge = bool(source.get('runtime_bridge'))
    generation = _exact_bridge_generation(form, source) if bridge else next((g for g in (form.get('generation_json') or {}).get('generations', [])
        if g.get('source_revision') == source['source_revision']), {})
    basis_source = dict(source, skill_id=skill_id, version_id=version_id) if bridge else {k: source[k] for k in ('form_draft_id', 'source_revision', 'source_hash')}
    basis = deepcopy(generation.get('reference_basis')) or build_candidate(conn, skill_id=skill_id,
        file_ids=sorted(_generation_file_ids(generation)) if bridge else form['form_json'].get('basis_file_ids', []),
        source=basis_source,
        user_id=user_id, is_admin=is_admin, base=base)
    if bridge:
        basis['source'] = basis_source
        if _generation_file_ids(generation) != {m['file_id'] for m in basis['members'] if m['enabled']}:
            raise ValueError('reference_source_changed_regenerate_required')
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
        (skill_id, version.get('skill_version_id'))) if run_purpose == 'studio_eval' else None
    basis = _trial_basis(exact or version) if run_purpose == 'studio_eval' else None
    from app.services.skill_rule_basis_service import skill_rule_contract, BOUND_REFERENCES_KEY
    if skill_rule_contract(version):
        # Availability/search results are not absence of a binding. Candidate
        # trials use their own exact-version membership, even before publishing.
        has_bound = bool(basis['members']) if basis is not None else bool(fetch_one(conn,
            "SELECT 1 FROM skill_kb_bindings WHERE skill_id=%s AND COALESCE(binding_role,'reference')='reference' LIMIT 1", (skill_id,)))
        version[BOUND_REFERENCES_KEY] = has_bound or bool((requested_scope or {}).get('doc_ids') or (requested_scope or {}).get('collection_ids'))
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
        if published_basis(exact or version) is None:
            validate_source(conn, basis)
        version['_unavailable_references'] = validate_members(conn, basis['members'], user_id=user_id, is_admin=is_admin)
        docs = [m['doc_id'] for m in basis['members'] if m['enabled']]
        options[RUN_KEY] = dict(schema_version=SCHEMA, run_id=run_id, skill_id=skill_id,
            version_id=version['skill_version_id'], user_id=user_id, basis_hash=basis['hash'], source=basis['source'])
        return docs, docs
    # Launch/runtime policy owns lifecycle authorization, including saved-version
    # and pinned workflow calls. Freezing references must not add a publish gate.
    docs = _resolve_bound_doc_ids(conn, skill_id=skill_id, user_id=user_id, is_admin=is_admin, kb_scope=requested_scope)
    from app.services.reference_readiness_service import freeze_bound_gaps
    version['_unavailable_references'] = freeze_bound_gaps(conn, skill_id=skill_id, user_id=user_id, is_admin=is_admin)
    return docs, None


def _frozen_trial_basis(conn, run):
    options = loads_json(run.get('options_json'), {}) or {}
    descriptor = options.get(RUN_KEY)
    if descriptor is None and run.get('run_purpose') != 'studio_eval':
        return None
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s',
                        (run['skill_version_id'],))
    basis = _trial_basis(version or {})
    if descriptor is None:
        if run.get('run_purpose') == 'studio_eval' and basis is not None:
            raise ValueError('reference_trial_snapshot_required')
        return None
    expected = dict(schema_version=SCHEMA, run_id=str(run['run_id']), skill_id=run['skill_id'],
        version_id=run['skill_version_id'], user_id=run['user_id'], basis_hash=(basis or {}).get('hash'), source=(basis or {}).get('source'))
    docs = [m['doc_id'] for m in (basis or {}).get('members', []) if m['enabled']]
    if (not basis or descriptor != expected or run.get('run_purpose') != 'studio_eval'
            or (options.get('kb_scope') or {}).get('doc_ids') != docs):
        raise ValueError('reference_trial_identity_mismatch')
    return basis


def resume_trial(conn, *, run_id, skill_id, version, user_id, is_admin, run_purpose, parent_run_id, options):
    """A sync handoff may use only the exact reference receipt persisted by its launcher."""
    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    saved = loads_json((run or {}).get('options_json'), {}) or {}
    supplied = options.get(RUN_KEY)
    if RUN_KEY not in saved:
        reject_external(options)
        return None
    if (tuple(run.get(key) for key in ('skill_id', 'skill_version_id', 'user_id', 'run_purpose', 'parent_run_id'))
            != (skill_id, version.get('skill_version_id'), user_id, run_purpose, parent_run_id)
            or (RUN_KEY in options and supplied != saved[RUN_KEY])):
        raise ValueError('reference_trial_identity_mismatch')
    options.pop(RUN_KEY, None)
    reject_external(options)
    basis = _frozen_trial_basis(conn, run)
    if basis is None:
        raise ValueError('reference_trial_identity_mismatch')
    version['_unavailable_references'] = validate_members(conn, basis['members'], user_id=user_id, is_admin=is_admin)
    options[RUN_KEY] = saved[RUN_KEY]
    docs = [member['doc_id'] for member in basis['members'] if member['enabled']]
    from app.services.skill_rule_basis_service import skill_rule_contract, BOUND_REFERENCES_KEY
    if skill_rule_contract(version):
        version[BOUND_REFERENCES_KEY] = bool(docs)
    return docs, docs


def assert_workspace_trial_file_access(conn, run, *, user_id, is_admin):
    from app.services.library_file_service import get_file_or_raise

    basis = _frozen_trial_basis(conn, run)
    if basis is None:
        raise ValueError('reference_trial_snapshot_required')
    for member in basis['members']:
        if member['enabled']:
            get_file_or_raise(conn, file_id=member['file_id'], user_id=user_id, is_admin=is_admin)


def trial_doc_ids(conn, *, run_id, user_id, skill_id=None, version_id=None):
    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    if not run:
        return None
    basis = _frozen_trial_basis(conn, run)
    if basis is None:
        return None
    if (run['user_id'] != user_id or (skill_id and skill_id != run['skill_id'])
            or (version_id and version_id != run['skill_version_id'])):
        raise ValueError('reference_trial_identity_mismatch')
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    validate_members(conn, basis['members'], user_id=user_id, is_admin=actor.role == 'admin')
    return [m['doc_id'] for m in basis['members'] if m['enabled']]


def resolve_run_doc_ids(conn, *, run_id=None, skill_id, user_id, is_admin, kb_scope=None, version=None):
    docs = trial_doc_ids(conn, run_id=run_id, user_id=user_id, skill_id=skill_id) if run_id and (version is None or candidate(version) is not None) else None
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
    value = meta(version)
    published = value.get('published_reference_basis')
    live = baseline(conn, skill_id)
    if basis is None:
        # Record the scope for every runtime without opting into candidate
        # trials, source validation or version-scoped production retrieval.
        basis = dict(schema_version=SCHEMA, members=live['members'], hash=live['hash'],
            baseline=live, source=dict(kind='publish'))
    elif published:
        if live['version_id'] == version['skill_version_id'] and same_scope(conn, live, basis) and published == basis:
            return True
        raise ValueError('reference_candidate_already_published')
    else:
        validate_source(conn, basis, lock=True)
        if live['version_id'] != basis['baseline']['version_id'] or not same_scope(conn, live, basis['baseline']):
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


def _legacy_scope_unchanged(conn, *, skill_id, version):
    require_workspace_publication(version)
    from app.services.skill_snapshot_service import get_version_snapshot

    def published_at(row):
        if row.get('snapshot_path'):
            try:
                snapshot = get_version_snapshot(skill_id, row['skill_version_id']) or {}
                if snapshot.get('skill_id') == skill_id and snapshot.get('version_id') == row['skill_version_id']:
                    return snapshot.get('published_at')
            except (OSError, ValueError):
                pass
        return None

    target_id = version['skill_version_id']
    target_time = published_at(version)
    target_scope = candidate(version)
    snapshots = [(row, published_basis(row)) for row in fetch_all(conn,
        'SELECT skill_version_id,authoring_meta_json,snapshot_path FROM skill_versions WHERE skill_id=%s', (skill_id,))
        if row['skill_version_id'] != target_id and meta(row).get('published_reference_basis')]
    # Baseline links establish publication order even without filesystem dates.
    later = {target_id}
    while True:
        linked = {row['skill_version_id'] for row, basis in snapshots
            if (basis.get('baseline') or {}).get('version_id') in later}
        if linked <= later:
            break
        later.update(linked)
    uncertain_change = False
    for row, basis in snapshots:
        before = basis.get('baseline') or {}
        if before.get('version_id') == target_id:
            target_scope = before  # Observed before-state beats a draft candidate.
        stamp = published_at(row)
        changed = not same_scope(conn, before, basis)
        if row['skill_version_id'] in later or (target_time and stamp and stamp > target_time):
            if changed:
                return False
        elif changed and not (target_time and stamp):
            uncertain_change = True
    if target_scope is not None:
        return matches_current(conn, skill_id, target_scope)
    # Legacy publications only used skill-level bindings. With no recorded
    # switch there is nothing for a version rollback to restore.
    return not uncertain_change


def restore(conn, *, skill_id, version, user_id, is_admin):
    value = published_basis(version)
    if value is None:
        if not _legacy_scope_unchanged(conn, skill_id=skill_id, version=version):
            raise ValueError('该版本发布后资料已变更，且该版本没有资料记录，无法安全回滚资料')
    elif not matches_current(conn, skill_id, value):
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
                and _current_hash_matches(conn, skill_id, publication.get('after_reference_hash'))):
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
            missing = validate_members(conn, [m], user_id=user_id, is_admin=is_admin)
            if missing:
                status = '资料不可用：' + '；'.join(r['reason'] for r in missing)
        except ValueError:
            status = ('无文件映射，不能编辑' if not m['file_id'] else '资料不可用：请核对访问权限、启用状态、索引和原文件')
        items.append(dict(doc_id=m['doc_id'], file_id=m['file_id'], status=status))
    return dict(current=items, added_file_ids=sorted(selected - old), removed_file_ids=sorted(old - selected),
        pending=selected != old, baseline_version_id=base['version_id'],
        baseline_changed=live['version_id'] != base['version_id'] or not same_scope(conn, live, base))
