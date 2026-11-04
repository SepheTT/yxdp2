"""Original-document lineage. Caller owns administrator ACL and transaction.

One family has at most one non-duplicate current document. No ingest flag is
changed, so reindex and historical file reads cannot alter this authority.
"""
from __future__ import annotations
import uuid
from app.core.database import fetch_all, fetch_one
from app.services.document_identity_extractor import digest, load_document, snapshot
from app.services.document_identity_service import IdentityError, _event, view


def eligibility_reason(row):
    state = row.get('source_version_state') or 'current'
    if state != 'current':
        return 'source_' + state
    if row.get('default_retrieval_excluded'):
        return 'source_default_excluded'
    return None


def filter_default_doc_ids(conn, doc_ids, *, historical_doc_ids=()):
    ids = list(dict.fromkeys(doc_ids))
    if not ids:
        return [], {}
    # eligibility_reason reads only these two nullable fields. Preserve their
    # native NULL/boolean values without serializing unrelated document data.
    rows = fetch_all(conn, 'SELECT doc_id,source_version_state,default_retrieval_excluded FROM kb_documents WHERE doc_id=ANY(%s)', (ids,))
    by_id = {r['doc_id']: r for r in rows}
    keep, excluded = [], {}
    for doc in ids:
        reason = eligibility_reason(by_id[doc]) if doc in by_id else 'source_missing'
        # Staged is never a historical published version.
        if reason in {'source_superseded', 'source_default_excluded'} and doc in historical_doc_ids and doc in by_id:
            reason = None
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
        else:
            keep.append(doc)
    return keep, excluded


def source_access_scope(row):
    tier = row.get('kb_tier')
    if tier == 'system' or (not tier and row.get('visibility_scope') == 'system'):
        return ('system',)
    if tier == 'department' and row.get('department_id'):
        return ('department', row['department_id'])
    if (tier == 'personal' or (not tier and row.get('visibility_scope') == 'user')) and row.get('owner_user_id'):
        return ('personal', row['owner_user_id'])
    raise IdentityError('SOURCE_ACCESS_SCOPE_REQUIRED')


def _confirmed(row, conn=None):
    from app.services.document_file_identity_service import confirmation_state, projection_matches
    card = row.get('identity_card_json')
    if not row.get('is_searchable') or row.get('index_status') != 'success':
        raise IdentityError('SOURCE_INDEX_NOT_READY')
    if not card or confirmation_state(conn, row) != 'confirmed':
        raise IdentityError('CONFIRMED_CURRENT_SOURCE_REQUIRED')
    if not row.get('active_parse_run_id') or not row.get('active_retrieval_projection_id'):
        raise IdentityError('CANONICAL_SOURCE_REQUIRED')
    if row['doc_type'] == 'drug_label' and not projection_matches(card['source_snapshot'], row):
        from app.services.document_identity_extractor import live_sections
        return {**card, 'sections': live_sections(conn, row)}
    return card


def _compatible(a, b, conn=None):
    if source_access_scope(a) != source_access_scope(b):
        raise IdentityError('INCOMPATIBLE_SOURCE_ACCESS_SCOPE')
    x, y = _confirmed(a, conn), _confirmed(b, conn)
    if a['doc_type'] != b['doc_type']:
        raise IdentityError('INCOMPATIBLE_DOCUMENT_SERIES')
    fields = ('publisher', 'applicable_departments', 'diseases')
    if not x.get('publisher') or not y.get('publisher'):
        raise IdentityError('SERIES_PUBLISHER_REQUIRED')
    if any(x.get(k) != y.get(k) for k in fields):
        raise IdentityError('INCOMPATIBLE_DOCUMENT_SERIES')
    if a['doc_type'] == 'drug_label':
        fields = ('generic_name', 'ingredient_qualifier', 'dosage_form', 'specifications', 'manufacturer', 'marketing_authorization_holder')
        for card in (x, y):
            product = card['product']
            if any(not product.get(k) for k in ('generic_name', 'dosage_form', 'specifications')) or not (product.get('manufacturer') or product.get('marketing_authorization_holder')):
                raise IdentityError('EXACT_PRODUCT_FIELDS_REQUIRED')
            if not all(any(s['section_name'] == name and s['state'] == 'ready' for s in card['sections']) for name in ('用法用量', '儿童用药', '禁忌')):
                raise IdentityError('LABEL_SECTIONS_NOT_READY')
        if any(x['product'].get(k) != y['product'].get(k) for k in fields):
            raise IdentityError('INCOMPATIBLE_PRODUCT_SERIES')


def mutate_version(conn, doc_id, *, action, actor, expected_revision, operation_id, reason,
                   target_doc_id=None, target_revision=None, enabled=True):
    if not actor or not operation_id or not reason.strip():
        raise IdentityError('VERSION_ACTOR_OPERATION_REASON_REQUIRED', 422)
    if doc_id == target_doc_id:
        raise IdentityError('SELF_REPLACEMENT_FORBIDDEN', 422)
    request = digest(dict(doc_id=doc_id, action=action, actor=actor, expected_revision=expected_revision,
        operation_id=operation_id, reason=reason, target_doc_id=target_doc_id, target_revision=target_revision, enabled=enabled))
    # Serialize lineage mutations, then acquire document locks in stable order.
    # This small admin-only operation avoids family merge lock-order races.
    conn.execute('SELECT pg_advisory_xact_lock(2026100603)')
    old = fetch_one(conn, 'SELECT doc_id,actor,payload_json FROM kb_document_identity_events WHERE operation_id=%s', (operation_id,))
    if old:
        if old['doc_id'] != doc_id or old['actor'] != actor or old['payload_json'].get('request_hash') != request:
            raise IdentityError('IDENTITY_OPERATION_CONFLICT')
        return view(conn, doc_id)
    rows = {d: load_document(conn, d, lock=True) for d in sorted({doc_id, target_doc_id} - {None})}
    row = rows[doc_id]
    if row['identity_card_revision'] != expected_revision:
        raise IdentityError('IDENTITY_REVISION_CONFLICT')
    target = rows.get(target_doc_id)
    if action in {'stage', 'publish', 'undo', 'family'}:
        if not target or target_revision != target['identity_card_revision']:
            raise IdentityError('VERSION_TARGET_REVISION_CONFLICT')
    elif action != 'exclude':
        raise IdentityError('INVALID_VERSION_ACTION', 422)
    before = {d: {k: r.get(k) for k in ('document_family_key','source_version_state','replaced_by_doc_id','replacement_target_doc_id','default_retrieval_excluded')} for d, r in rows.items()}
    if action == 'stage':
        if source_access_scope(row) != source_access_scope(target):
            raise IdentityError('INCOMPATIBLE_SOURCE_ACCESS_SCOPE')
        if row['source_version_state'] != 'current' or row.get('replaced_by_doc_id') or row.get('replacement_target_doc_id') or target['source_version_state'] != 'current' or target.get('default_retrieval_excluded'):
            raise IdentityError('EXPECTED_CURRENT_REQUIRED')
        # Declaration may precede confirmation; publication enforces compatibility.
        family = target.get('document_family_key') or target_doc_id
        if row.get('document_family_key') and row['document_family_key'] != family:
            members = fetch_all(conn, 'SELECT doc_id FROM kb_documents WHERE document_family_key=%s AND doc_id<>%s', (row['document_family_key'], doc_id))
            if members:
                raise IdentityError('EXISTING_FAMILY_LINEAGE_CONFLICT')
        conn.execute("UPDATE kb_documents SET source_version_state='staged',document_family_key=%s,replacement_target_doc_id=%s WHERE doc_id=%s", (family,target_doc_id,doc_id))
        conn.execute('UPDATE kb_documents SET document_family_key=%s WHERE doc_id=%s', (family,target_doc_id))
    elif action == 'publish':
        if (row['source_version_state'] != 'staged' or row.get('replacement_target_doc_id') != target_doc_id
                or target['source_version_state'] != 'current' or target.get('replaced_by_doc_id')
                or row.get('document_family_key') != target.get('document_family_key')
                or row.get('default_retrieval_excluded') or target.get('default_retrieval_excluded')):
            raise IdentityError('EXPECTED_CURRENT_REQUIRED')
        _compatible(row, target, conn)
        conn.execute("UPDATE kb_documents SET source_version_state='superseded',replaced_by_doc_id=%s WHERE doc_id=%s", (doc_id,target_doc_id))
        conn.execute("UPDATE kb_documents SET source_version_state='current' WHERE doc_id=%s", (doc_id,))
    elif action == 'undo':
        if (row['source_version_state'] != 'current' or row.get('replacement_target_doc_id') != target_doc_id
                or target['source_version_state'] != 'superseded' or target.get('replaced_by_doc_id') != doc_id
                or row.get('document_family_key') != target.get('document_family_key')):
            raise IdentityError('REPLACEMENT_CHAIN_CHANGED')
        conn.execute("UPDATE kb_documents SET source_version_state='staged' WHERE doc_id=%s", (doc_id,))
        conn.execute("UPDATE kb_documents SET source_version_state='current',replaced_by_doc_id=NULL WHERE doc_id=%s", (target_doc_id,))
    elif action == 'family':
        if any(r['source_version_state'] != 'current' or r.get('replaced_by_doc_id') or r.get('replacement_target_doc_id') for r in (row,target)):
            raise IdentityError('EXISTING_FAMILY_LINEAGE_CONFLICT')
        # Only an independent copy can join: do not strand its existing lineage.
        family = row.get('document_family_key') or doc_id
        if fetch_one(conn, 'SELECT doc_id FROM kb_documents WHERE COALESCE(document_family_key,doc_id)=%s AND doc_id<>%s LIMIT 1', (family,doc_id)):
            raise IdentityError('EXISTING_FAMILY_LINEAGE_CONFLICT')
        conn.execute('UPDATE kb_documents SET document_family_key=%s,default_retrieval_excluded=true WHERE doc_id=%s', (target.get('document_family_key') or target_doc_id,doc_id))
        conn.execute('UPDATE kb_documents SET document_family_key=COALESCE(document_family_key,doc_id) WHERE doc_id=%s', (target_doc_id,))
    elif action == 'exclude':
        if row['source_version_state'] != 'current':
            raise IdentityError('EXPECTED_CURRENT_REQUIRED')
        if not enabled and row.get('document_family_key') and fetch_one(conn,
                "SELECT doc_id FROM kb_documents WHERE document_family_key=%s AND doc_id<>%s AND source_version_state='current' AND NOT default_retrieval_excluded LIMIT 1",
                (row['document_family_key'],doc_id)):
            raise IdentityError('FAMILY_CURRENT_ALREADY_EXISTS')
        conn.execute('UPDATE kb_documents SET default_retrieval_excluded=%s WHERE doc_id=%s', (enabled,doc_id))
    for d, original in rows.items():
        conn.execute('UPDATE kb_documents SET identity_card_revision=identity_card_revision+1 WHERE doc_id=%s', (d,))
        updated = load_document(conn, d)
        _event(conn, original, operation_id=operation_id if d == doc_id else str(uuid.uuid4()),
            action='version_'+action, actor=actor, reason=reason, request_hash=request,
            after={k: updated.get(k) for k in before[d]}, extra={'before':before[d], 'peer_doc_id':target_doc_id if d == doc_id else doc_id})
    return view(conn, doc_id)


def source_qualified_retrieval(function):
    """Qualify all providers before recall and recheck immediately before return.

    historical_doc_ids is a host-only argument; gateway obtains it exclusively
    from the authenticated persisted single-document context, never tool input.
    """
    from dataclasses import replace
    from functools import wraps
    @wraps(function)
    def qualified(*args, **kwargs):
        history = frozenset(kwargs.pop('historical_doc_ids', _HISTORY_CONTEXT.get()))
        if not kwargs.get('doc_ids') and not any(kwargs.get(k) for k in ('doc_run_pairs','doc_projection_triples','lifecycle_scopes')):
            return ([], {'fallback_reason':'no_doc_ids'}) if function.__name__ == 'search_kb_linearrag_with_meta' else []
        conn = kwargs.get('conn')
        if conn is None:
            from app.core.database import get_conn
            with get_conn() as owned:
                return qualified(*args, **{**kwargs, 'conn':owned, 'historical_doc_ids':history})
        ids = list(kwargs.get('doc_ids') or [])
        for key in ('doc_run_pairs','doc_projection_triples','lifecycle_scopes'):
            ids.extend(x[0] for x in kwargs.get(key) or [])
        allowed, excluded = filter_default_doc_ids(conn, ids, historical_doc_ids=history)
        keep = set(allowed)
        kwargs['doc_ids'] = [d for d in kwargs.get('doc_ids', []) if d in keep]
        for key in ('doc_run_pairs','doc_projection_triples','lifecycle_scopes'):
            if kwargs.get(key) is not None:
                kwargs[key] = [x for x in kwargs[key] if x[0] in keep]
        scope = kwargs.get('resolved_scope')
        if scope is not None and any(d not in keep for d in (*scope.canonical_doc_ids, *scope.legacy_doc_ids, *scope.resolved_doc_ids)):
            kwargs['resolved_scope'] = replace(scope,
                canonical_pairs=tuple(x for x in scope.canonical_pairs if x[0] in keep),
                legacy_doc_ids=tuple(x for x in scope.legacy_doc_ids if x in keep),
                canonical_scopes=tuple(x for x in scope.canonical_scopes if x.doc_id in keep),
                approved_derived_scopes=tuple(x for x in scope.approved_derived_scopes if x.doc_id in keep),
                seed_scopes=tuple(x for x in scope.seed_scopes if x.doc_id in keep))
        if not keep:
            return ([], {'fallback_reason':'no_source_eligible_docs','source_excluded_reason_counts':excluded}) if function.__name__ == 'search_kb_linearrag_with_meta' else []
        # Nested graph hybrid fallback inherits only this validated history set.
        token = _HISTORY_CONTEXT.set(history)
        try:
            result = function(*args, **kwargs)
        finally:
            _HISTORY_CONTEXT.reset(token)
        hits = result[0] if isinstance(result, tuple) else result
        eligible, changed = filter_default_doc_ids(conn, [h.get('doc_id') for h in hits if h.get('doc_id')], historical_doc_ids=history)
        hits = [h for h in hits if h.get('doc_id') in eligible]
        if isinstance(result, tuple):
            return hits, {**result[1], 'source_excluded_reason_counts':excluded, 'source_changed_reason_counts':changed}
        return hits
    return qualified


# Context-local nesting only; no process-global or model-selectable history flag.
from contextvars import ContextVar
_HISTORY_CONTEXT = ContextVar('original_source_history', default=frozenset())


def persisted_history_doc_ids(conn, context, actor_user_id):
    """Only a host-persisted, authenticated explicit Library document selection.

    RequestedScope/model parameters never authorize history. Existing resource
    ACL and run/agent contract checks remain the gateway's responsibility.
    """
    import json
    if context.kind not in {'user_chat', 'agent_run'} or not context.session_id:
        return frozenset()
    row = fetch_one(conn, 'SELECT user_id,document_context_json FROM chat_sessions WHERE session_id=%s', (context.session_id,))
    if not row or row.get('user_id') != actor_user_id:
        return frozenset()
    raw = row.get('document_context_json')
    try:
        binding = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return frozenset()
    if (not isinstance(binding, dict) or binding.get('context_type') != 'document_source_qa'
            or binding.get('source_owner_type') != 'library_document'
            or binding.get('source_kind') != 'canonical'
            or binding.get('document_id') != binding.get('source_document_id')
            or not binding.get('parse_run_id') or not binding.get('retrieval_projection_id')
            or binding.get('source_file_id') != binding.get('library_file_id')):
        return frozenset()
    doc_id = binding.get('source_document_id')
    return frozenset({doc_id}) if isinstance(doc_id, str) and doc_id else frozenset()
