"""S2 host-owned terminology storage. No UI, model writes or active-pointer cache.

Mutations use savepoints inside the caller's transaction; the host owns commit.
Hospital names and alias decisions require existing human user capabilities.
Reads return immutable snapshots, never a mutable draft or a live overlay.
"""
from __future__ import annotations

import hashlib
import json
import uuid

from fastapi import HTTPException
from app.core.database import fetch_all, fetch_one, utc_now_iso
from app.services.terminology_vocabulary import (
    VocabularySnapshot, _freeze, _plain, load_seed, match_key, match_term,
)


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def content_hash(value) -> str:
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def public_seed_record() -> dict:
    seed = load_seed()
    payload = _plain(seed.payload)
    draft = {'seed_ref': seed.ref}
    dh = content_hash(draft)
    return {'draft': canonical(draft), 'payload': canonical(payload),
            'release_id': str(uuid.uuid5(uuid.NAMESPACE_URL, 'terminology:public:' + dh)),
            'draft_hash': dh, 'content_hash': content_hash(payload),
            'schema_version': payload['schema_version'],
            'matcher_version': payload['matcher_version'], 'now': utc_now_iso()}


def import_public_seed(conn) -> VocabularySnapshot:
    """Idempotent import; never replace an existing public draft or pointer."""
    v = public_seed_record()
    with conn.transaction():
        conn.execute("""INSERT INTO terminology_scopes
          (scope_id,kind,draft_json,revision,updated_by,updated_at)
          VALUES ('public','public',%s::jsonb,1,'approved-seed',%s)
          ON CONFLICT(scope_id) DO NOTHING""", (v['draft'], v['now']))
        conn.execute("""INSERT INTO terminology_releases
          (release_id,scope_id,schema_version,matcher_version,effective_payload_json,
           content_hash,draft_hash,published_by,published_at)
          VALUES (%s,'public',%s,%s,%s::jsonb,%s,%s,'approved-seed',%s)
          ON CONFLICT(scope_id,draft_hash) DO NOTHING""",
          tuple(v[k] for k in ('release_id', 'schema_version', 'matcher_version', 'payload',
                              'content_hash', 'draft_hash', 'now')))
        conn.execute("""UPDATE terminology_scopes SET active_release_id=%s
          WHERE scope_id='public' AND active_release_id IS NULL""", (v['release_id'],))
        return load_release(conn, v['release_id'])


def _actor(conn, user_id, *, admin=False):
    actor = fetch_one(conn, 'SELECT role,is_clinical_reviewer FROM users WHERE user_id=%s', (user_id,))
    if not actor or (actor['role'] != 'admin' and (
            admin or actor['role'] == 'viewer' or not actor['is_clinical_reviewer'])):
        raise HTTPException(403, 'TERMINOLOGY_HUMAN_PERMISSION_REQUIRED')


def get_scope(conn, scope_id, *, lock=False):
    row = fetch_one(conn, 'SELECT * FROM terminology_scopes WHERE scope_id=%s' +
                    (' FOR UPDATE' if lock else ''), (scope_id,))
    if not row:
        raise ValueError('terminology_scope_unavailable')
    return row


def load_release(conn, release_id, ref=None) -> VocabularySnapshot:
    row = fetch_one(conn, 'SELECT * FROM terminology_releases WHERE release_id=%s', (release_id,))
    if not row:
        raise ValueError('terminology_release_unavailable')
    payload = row['effective_payload_json']
    if (not isinstance(payload, dict) or content_hash(payload) != row['content_hash']
            or payload.get('scope_id') != row['scope_id']
            or payload.get('schema_version') != row['schema_version']
            or payload.get('matcher_version') != row['matcher_version']):
        raise ValueError('terminology_release_hash_mismatch')
    if row['schema_version'] != 'terminology/v1' or row['matcher_version'] != 'whole-cell/v1':
        raise ValueError('terminology_release_version_unsupported')
    snapshot = VocabularySnapshot(_freeze(payload), row['content_hash'], row['release_id'],
                                  row['base_public_release_id'])
    if ref is not None and snapshot.ref != ref:
        raise ValueError('terminology_ref_unavailable')
    return snapshot


def resolve_snapshot(conn, ref) -> VocabularySnapshot:
    if not isinstance(ref, dict):
        raise ValueError('terminology_ref_invalid')
    if ref.get('mode') == 'seed':
        return load_seed(ref)
    if ref.get('mode') != 'release' or not ref.get('release_id'):
        raise ValueError('terminology_ref_invalid')
    return load_release(conn, ref['release_id'], ref)


def current_public(conn):
    release = get_scope(conn, 'public')['active_release_id']
    if not release:
        raise ValueError('terminology_public_release_unavailable')
    return load_release(conn, release)


def create_hospital_scope(conn, *, hospital_name, approval_basis, user_id):
    _actor(conn, user_id, admin=True)
    if not isinstance(hospital_name, str) or not match_key(hospital_name) or not isinstance(approval_basis, str) or not approval_basis.strip():
        raise ValueError('terminology_hospital_approval_required')
    scope_id = str(uuid.uuid4())
    with conn.transaction():
        base = current_public(conn)
        draft = {'base_public_release_id': base.release_id, 'aliases': []}
        conn.execute("""INSERT INTO terminology_scopes
          (scope_id,kind,hospital_name_key,hospital_name_raw,approval_basis,draft_json,
           revision,updated_by,updated_at)
          VALUES (%s,'hospital',%s,%s,%s,%s::jsonb,1,%s,%s)""",
          (scope_id, match_key(hospital_name), hospital_name, approval_basis,
           canonical(draft), user_id, utc_now_iso()))
    return get_scope(conn, scope_id)


def _effective_payload(conn, scope_id, draft):
    if not isinstance(draft, dict) or set(draft) != {'base_public_release_id', 'aliases'}:
        raise ValueError('terminology_draft_invalid')
    base = load_release(conn, draft['base_public_release_id'])
    if base.payload['scope_id'] != 'public' or base.base_public_release_id is not None:
        raise ValueError('terminology_public_base_required')
    payload = _plain(base.payload)
    payload['scope_id'] = scope_id
    concepts = {c['concept_id']: c for c in payload['concepts']}
    seen = set()
    if not isinstance(draft['aliases'], list):
        raise ValueError('terminology_aliases_invalid')
    for a in draft['aliases']:
        required = {'text', 'dimension', 'concept_id', 'reason'}
        if (not isinstance(a, dict) or not required <= set(a)
                or not set(a) <= required | {'active', 'override_public'}
                or not isinstance(a['text'], str) or not match_key(a['text'])
                or not isinstance(a['reason'], str) or not a['reason'].strip()
                or type(a.get('active', True)) is not bool
                or type(a.get('override_public', False)) is not bool):
            raise ValueError('terminology_alias_invalid')
        dimension, key = a['dimension'], match_key(a['text'])
        concept = concepts.get(a['concept_id'])
        if dimension not in {'frequency', 'route'} or not concept or concept['dimension'] != dimension:
            raise ValueError('terminology_alias_target_invalid')
        if (dimension, key) in seen:
            raise ValueError('terminology_alias_conflict')
        seen.add((dimension, key))
        # Disabled overlay entries expose the retained public base, never delete it.
        if not a.get('active', True):
            continue
        public_match = match_term(a['text'], dimension, base)
        targets = [b for b in payload['aliases']
                   if b['dimension'] == dimension and match_key(b['text']) == key]
        status = 'broader_only' if concept.get('broader_only') else 'matched'
        changed = public_match['status'] != 'unknown' and (
            public_match['concept_id'] != a['concept_id'] or public_match['status'] != status)
        protected = any(any(s.startswith('national_') or s in {'hl7_timing_codes', 'publisher_medical_abbreviations'}
                            for s in b['source_refs']) for b in targets)
        public_concept = concepts.get(public_match['concept_id'], {})
        protected = protected or key == match_key(public_concept.get('concept_id', ''))
        protected = protected or public_concept.get('timing', {}).get('kind') in {
            'as_needed', 'once_now', 'event'}
        # Registered parameter grammar has calculation meaning too; hospital
        # overlays cannot rewrite qNh/N-per-day semantics or concept definitions.
        if changed and (protected or public_match.get('grammar_id')):
            raise ValueError('terminology_standard_meaning_protected')
        if changed and not a.get('override_public', False):
            raise ValueError('terminology_public_override_confirmation_required')
        payload['aliases'] = [b for b in payload['aliases']
                              if not (b['dimension'] == dimension and match_key(b['text']) == key)]
        source = 'hospital:' + scope_id + ':' + dimension + ':' + key
        payload['sources'][source] = {'scope_id': scope_id, 'reason': a['reason'],
                                      'override_public': a.get('override_public', False)}
        payload['aliases'].append({'text': a['text'], 'dimension': dimension,
                                  'concept_id': a['concept_id'], 'status': status,
                                  'source_refs': [source]})
    return payload


def save_draft(conn, scope_id, *, expected_revision, draft, user_id):
    _actor(conn, user_id)
    with conn.transaction():
        scope = get_scope(conn, scope_id, lock=True)
        if scope['kind'] != 'hospital':
            raise ValueError('terminology_public_seed_only')
        if scope['revision'] != expected_revision:
            raise HTTPException(409, 'TERMINOLOGY_DRAFT_REVISION_CONFLICT')
        _effective_payload(conn, scope_id, draft)
        conn.execute("""UPDATE terminology_scopes SET draft_json=%s::jsonb,
          revision=revision+1,updated_by=%s,updated_at=%s WHERE scope_id=%s AND revision=%s""",
          (canonical(draft), user_id, utc_now_iso(), scope_id, expected_revision))
        return get_scope(conn, scope_id)


def publish(conn, scope_id, *, expected_revision, user_id):
    _actor(conn, user_id, admin=True)
    with conn.transaction():
        scope = get_scope(conn, scope_id, lock=True)
        if scope['kind'] != 'hospital':
            raise ValueError('terminology_public_seed_only')
        if scope['revision'] != expected_revision:
            raise HTTPException(409, 'TERMINOLOGY_DRAFT_REVISION_CONFLICT')
        draft = scope['draft_json']
        payload = _effective_payload(conn, scope_id, draft)
        dh = content_hash(draft)
        prior = fetch_one(conn, 'SELECT release_id FROM terminology_releases WHERE scope_id=%s AND draft_hash=%s',
                          (scope_id, dh))
        release_id = prior['release_id'] if prior else str(uuid.uuid4())
        if not prior:
            conn.execute("""INSERT INTO terminology_releases
              (release_id,scope_id,base_public_release_id,schema_version,matcher_version,
               effective_payload_json,content_hash,draft_hash,published_by,published_at)
              VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s)""",
              (release_id, scope_id, draft['base_public_release_id'], payload['schema_version'],
               payload['matcher_version'], canonical(payload), content_hash(payload), dh, user_id, utc_now_iso()))
        if scope['active_release_id'] == release_id:
            return load_release(conn, release_id)
        conn.execute("""UPDATE terminology_scopes SET active_release_id=%s,updated_by=%s,updated_at=%s
          WHERE scope_id=%s AND revision=%s""", (release_id, user_id, utc_now_iso(), scope_id, expected_revision))
        return load_release(conn, release_id)


def select_for_version(conn, version_id=None) -> dict:
    """Select once at a NEW run boundary after the host's existing source ACL.

    Never consult encounters.hospital or the uploader's organization. Missing,
    contradictory, unsubstantiated or unregistered confirmations are public.
    Return the identity provenance for hosts that persist their run context.
    """
    scope_id, reason, raw, ids = 'public', 'source_unknown', None, []
    if version_id is not None:
        confirmations = fetch_all(conn, 'SELECT * FROM encounter_identity_confirmations WHERE version_id=%s', (version_id,))
        names, valid = set(), bool(confirmations)
        for row in confirmations:
            ids.append(row['confirmation_id'])
            try:
                values = json.loads(row['confirmed_values_json'])
            except (ValueError, TypeError):
                valid = False
                continue
            if not isinstance(values, list) or not all(isinstance(v, dict) for v in values):
                valid = False
                continue
            hospitals = [v for v in values if v.get('field') == 'hospital']
            if not row['confirmed_by'] or not row['confirmed_at'] or len(hospitals) != 1:
                valid = False
                continue
            h = hospitals[0]
            name = h.get('value')
            manual = h.get('manual')
            source = h.get('source_ref')
            if (not isinstance(name, str) or not match_key(name)
                    or (manual is True and not (row['modification_basis'] or '').strip())
                    or (manual is not True and (manual is not False or not isinstance(source, dict)
                                               or source.get('field') != 'hospital' or source.get('value') != name))):
                valid = False
                continue
            names.add(match_key(name))
            raw = name
        if valid and len(names) == 1:
            hospital = fetch_one(conn, "SELECT * FROM terminology_scopes WHERE kind='hospital' AND hospital_name_key=%s", (next(iter(names)),))
            if hospital and hospital['active_release_id']:
                scope_id, reason = hospital['scope_id'], 'confirmed_hospital'
            else:
                reason = 'hospital_unregistered_or_unpublished'
        else:
            reason = 'hospital_confirmation_missing_or_conflicting'
    scope = get_scope(conn, scope_id)
    if not scope['active_release_id']:
        raise ValueError('terminology_active_release_unavailable')
    snapshot = load_release(conn, scope['active_release_id'])
    return {'snapshot': snapshot, 'identity': {
        'version_id': version_id, 'identity_confirmation_ids': sorted(ids),
        'hospital_raw': raw, 'scope_id': scope_id, 'selection_reason': reason}}
