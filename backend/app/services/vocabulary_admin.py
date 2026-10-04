"""S5 human review, using S2 transactions and S4 source ACLs."""
from urllib.parse import urlencode, quote
from fastapi import HTTPException
from app.core.database import fetch_all, fetch_one, utc_now_iso
from app.services import terminology_store as store, terminology_collection as collection
from app.services.terminology_vocabulary import _plain, match_key, match_term


def reviewer(conn, user_id, *, admin=False):
    user = collection.actor(conn, user_id)
    if not user.is_admin and (admin or user.role != 'member' or not user.is_clinical_reviewer):
        raise HTTPException(403, 'TERMINOLOGY_HUMAN_PERMISSION_REQUIRED')
    return user


def scopes(conn, user_id):
    reviewer(conn, user_id)
    return fetch_all(conn, "SELECT scope_id,kind,hospital_name_raw,approval_basis,revision,active_release_id FROM terminology_scopes ORDER BY kind,hospital_name_raw,scope_id")


def alias_id(alias):
    return store.content_hash([alias['dimension'], match_key(alias['text']), alias['concept_id']])


def detail(conn, scope_id, user_id):
    reviewer(conn, user_id)
    scope = store.get_scope(conn, scope_id)
    if scope['kind'] == 'public':
        current = store.current_public(conn)
        return dict(scope, concepts=list(current.payload['concepts']), diff=[], base_outdated=False,
                    active_ref=current.ref, draft_hash=store.content_hash(scope['draft_json']))
    prospective = store._effective_payload(conn, scope_id, scope['draft_json'])
    current = store.load_release(conn, scope['active_release_id']) if scope['active_release_id'] else None
    # First publication also shows changes from the public fallback used before it.
    baseline = current or store.current_public(conn)
    def keyed(payload):
        payload = _plain(payload)
        return {(a['dimension'], match_key(a['text'])): dict(a, reason='；'.join(
            payload['sources'].get(ref, {}).get('reason', '') for ref in a['source_refs']))
            for a in payload['aliases']}
    before, after = keyed(baseline.payload), keyed(prospective)
    diff = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old == new: continue
        diff.append(dict(dimension=key[0], text=(new or old)['text'],
                         change='added' if old is None else 'removed' if new is None else 'changed',
                         before=old, after=new))
    return dict(scope, concepts=prospective['concepts'], diff=diff, active_ref=current.ref if current else None,
                draft_hash=store.content_hash(scope['draft_json']),
                base_outdated=scope['draft_json']['base_public_release_id'] != store.current_public(conn).release_id)


def candidates(conn, user_id, *, scope_id=None, status='pending', offset=0, limit=50):
    reviewer(conn, user_id)
    visible = {}
    for occurrence in collection.visible_occurrences(conn, user_id):
        cid = occurrence['candidate_id']
        if not cid or (scope_id is not None and occurrence['scope_id'] != scope_id): continue
        ref = collection.safe_ref(occurrence['source_ref'])
        if occurrence['source_kind'] == 'patient_record':
            version = fetch_one(conn, 'SELECT encounter_id FROM encounter_versions WHERE version_id=%s', (occurrence['version_id'],))
            path = ('/patient-records/' + quote(version['encounter_id'], safe='') if version['encounter_id'] else
                    '/patient-records/uploads/' + quote(occurrence['version_id'], safe=''))
            href = path + '?' + urlencode({'version': occurrence['version_id'], 'page': ref.get('page_no', 1), 'unit': ref.get('unit_id', '')})
        else:
            href = '/skill-runs/' + quote(ref['run_id'], safe='')
        visible.setdefault(cid, []).append(dict(source_ref=ref, href=href))
    rows = []
    # No raw terms/counts from hidden occurrences enter this aggregation.
    for row in fetch_all(conn, 'SELECT * FROM terminology_candidates ORDER BY scope_id,dimension,raw_text,candidate_id'):
        if row['candidate_id'] not in visible or (status != 'all' and row['status'] != status): continue
        rows.append({k: row[k] for k in ('candidate_id','scope_id','dimension','raw_text','status','revision','decision','reason')} |
                    dict(count=len(visible[row['candidate_id']]), sources=visible[row['candidate_id']]))
    return dict(items=rows[offset:offset + limit], total=len(rows))


def batch(conn, request, user_id):
    reviewer(conn, user_id)
    items = request.items
    ids = [i.candidate_id for i in items]
    if len(set(ids)) != len(ids): raise ValueError('terminology_duplicate_selection')
    with conn.transaction():
        # Same lock order as publication: scope before candidates.
        scope = store.get_scope(conn, request.scope_id, lock=True) if request.action == 'confirm' else None
        if scope and scope['revision'] != request.scope_revision:
            raise HTTPException(409, 'TERMINOLOGY_DRAFT_REVISION_CONFLICT')
        visible = {o['candidate_id'] for o in collection.visible_occurrences(conn, user_id)}
        rows = []
        for item in sorted(items, key=lambda i: i.candidate_id):
            if item.candidate_id not in visible: raise HTTPException(404, 'TERMINOLOGY_CANDIDATE_NOT_FOUND')
            row = fetch_one(conn, 'SELECT * FROM terminology_candidates WHERE candidate_id=%s FOR UPDATE', (item.candidate_id,))
            if not row: raise HTTPException(404, 'TERMINOLOGY_CANDIDATE_NOT_FOUND')
            if row['revision'] != item.revision or row['status'] != 'pending':
                raise HTTPException(409, 'TERMINOLOGY_CANDIDATE_REVISION_CONFLICT')
            rows.append(row)
        draft = dict(scope['draft_json'], aliases=list(scope['draft_json'].get('aliases', []))) if scope else None
        decisions = []
        for row in rows:
            alias = None
            if request.action == 'confirm':
                if scope['kind'] != 'hospital' or row['scope_id'] != scope['scope_id']:
                    raise ValueError('terminology_candidate_hospital_required')
                if row['dimension'] == 'unclassified':
                    raise ValueError('terminology_candidate_location_classification_required')
                alias = dict(text=row['raw_text'], dimension=row['dimension'], concept_id=request.concept_id,
                             reason=request.reason, override_public=request.override_public)
                key = (alias['dimension'], match_key(alias['text']))
                existing = next((a for a in draft['aliases'] if (a['dimension'], match_key(a['text'])) == key), None)
                if existing and existing['concept_id'] != alias['concept_id']:
                    raise ValueError('terminology_alias_conflict')
                draft['aliases'] = [a for a in draft['aliases'] if (a['dimension'], match_key(a['text'])) != key] + [alias]
            decisions.append((row, alias))
        if scope:
            scope = store.save_draft(conn, scope['scope_id'], expected_revision=request.scope_revision,
                                     draft=draft, user_id=user_id)
        for row, alias in decisions:
            conn.execute("""UPDATE terminology_candidates SET status=%s,decision=%s,reason=%s,
                draft_alias_id=%s,release_id=NULL,revision=revision+1,reviewed_by=%s,reviewed_at=%s
                WHERE candidate_id=%s""", ('draft' if alias else 'rejected' if request.action == 'reject' else 'pending',
                request.action, request.reason, alias_id(alias) if alias else None, user_id, utc_now_iso(), row['candidate_id']))
        return dict(reviewed=len(rows), scope_revision=scope['revision'] if scope else None)


def save(conn, scope_id, revision, draft, user_id):
    reviewer(conn, user_id)
    with conn.transaction():
        scope = store.save_draft(conn, scope_id, expected_revision=revision, draft=draft, user_id=user_id)
        active = {alias_id(a) for a in draft['aliases'] if a.get('active', True)}
        for row in fetch_all(conn, "SELECT * FROM terminology_candidates WHERE scope_id=%s AND status='draft' FOR UPDATE", (scope_id,)):
            if row['draft_alias_id'] not in active:
                conn.execute("UPDATE terminology_candidates SET status='pending',draft_alias_id=NULL,revision=revision+1 WHERE candidate_id=%s", (row['candidate_id'],))
        return scope


def publish(conn, scope_id, revision, draft_hash, user_id):
    reviewer(conn, user_id, admin=True)
    with conn.transaction():
        scope = store.get_scope(conn, scope_id, lock=True)
        if store.content_hash(scope['draft_json']) != draft_hash:
            raise HTTPException(409, 'TERMINOLOGY_DRAFT_REVISION_CONFLICT')
        release = store.publish(conn, scope_id, expected_revision=revision, user_id=user_id)
        aliases = {(a['dimension'], match_key(a['text'])): a for a in scope['draft_json']['aliases'] if a.get('active', True)}
        # Reconcile only the current review view. Historical occurrences and releases
        # remain untouched; rejected terms never become approved through publication.
        for row in fetch_all(conn, "SELECT * FROM terminology_candidates WHERE scope_id=%s AND dimension IN ('frequency','route') AND status IN ('pending','draft','published') FOR UPDATE", (scope_id,)):
            alias = aliases.get((row['dimension'], row['match_key']))
            result = match_term(row['raw_text'], row['dimension'], release)
            if alias and result['status'] in {'matched', 'broader_only'} and result['concept_id'] == alias['concept_id']:
                aid = alias_id(alias)
                if row['status'] != 'published' or row['release_id'] != release.release_id or row['draft_alias_id'] != aid:
                    conn.execute("""UPDATE terminology_candidates SET status='published',release_id=%s,draft_alias_id=%s,
                        decision='confirm',reason=%s,reviewed_by=%s,reviewed_at=%s,revision=revision+1 WHERE candidate_id=%s""",
                        (release.release_id, aid, alias['reason'], user_id, utc_now_iso(), row['candidate_id']))
            elif row['status'] in {'draft', 'published'}:
                conn.execute("""UPDATE terminology_candidates SET status='pending',release_id=NULL,draft_alias_id=NULL,
                    decision=NULL,revision=revision+1 WHERE candidate_id=%s""", (row['candidate_id'],))
        return release.ref


def rename(conn, scope_id, request, user_id):
    reviewer(conn, user_id, admin=True)
    with conn.transaction():
        scope = store.get_scope(conn, scope_id, lock=True)
        if scope['kind'] != 'hospital': raise ValueError('terminology_public_seed_only')
        if scope['revision'] != request.revision: raise HTTPException(409, 'TERMINOLOGY_DRAFT_REVISION_CONFLICT')
        if not match_key(request.hospital_name): raise ValueError('terminology_hospital_approval_required')
        conn.execute("""UPDATE terminology_scopes SET hospital_name_raw=%s,hospital_name_key=%s,approval_basis=%s,
            revision=revision+1,updated_by=%s,updated_at=%s WHERE scope_id=%s""",
            (request.hospital_name, match_key(request.hospital_name), request.approval_basis, user_id, utc_now_iso(), scope_id))
        return store.get_scope(conn, scope_id)
