"""Identity draft, pre-review and final confirmation. Caller owns transaction/ACL."""
from __future__ import annotations

import copy
import json
import uuid
from datetime import date
from app.core.database import fetch_all, fetch_one, utc_now_iso
from app.services.document_identity_extractor import (
    PRODUCT_FIELDS, comparison_product_value, digest, generate_candidate, load_document, snapshot,
)
from app.services.document_file_identity_service import confirmation_state, file_matches, projection_matches


class IdentityError(ValueError):
    def __init__(self, code, status=409):
        super().__init__(code)
        self.status = status


def stale_filename_fields(card, row):
    filename = row.get('source_filename') or row['doc_title']
    previous = (card or {}).get('filename_at_extraction')
    stale = []
    for field, basis in ((card or {}).get('provenance') or {}).items():
        if not isinstance(basis, dict) or basis.get('source') not in {'title', 'filename'}:
            continue
        current = row['doc_title'] if basis['source'] == 'title' else filename
        if (previous and previous != filename) or basis.get('value') != current:
            stale.append(field)
    return stale


def view(conn, doc_id):
    row = load_document(conn, doc_id)
    card = copy.deepcopy(row.get('identity_card_json'))
    if card:
        card['proposed_changes'] = {k: row.get(k) for k in ('doc_type','version_label','effective_date')}
    draft = row.get('identity_card_draft_json')
    state = confirmation_state(conn, row)
    events = fetch_all(conn, '''SELECT action,actor,created_at,reason,before_revision,after_revision,payload_json
        FROM kb_document_identity_events WHERE doc_id=%s ORDER BY after_revision DESC''', (doc_id,))
    setting = fetch_one(conn, "SELECT setting_value_json FROM system_settings WHERE setting_key='drug_label_preferences_v1'")
    prefs = json.loads(setting['setting_value_json']) if setting else {'revision': 0, 'products': {}}
    # A readable card never exposes another file's product identity through settings.
    prefs['products'] = {key: value for key, value in prefs['products'].items() if value.get('doc_id') == doc_id}
    confirmed_stale_fields = stale_filename_fields(card, row)
    return dict(doc_id=doc_id, doc_title=row['doc_title'], source_filename=row.get('source_filename') or row['doc_title'],
        revision=row['identity_card_revision'], state=state, card=card, draft=draft,
        stale_filename_fields=stale_filename_fields(draft, row) if draft else confirmed_stale_fields,
        confirmed_stale_filename_fields=confirmed_stale_fields,
        source_snapshot=snapshot(row), confirmed_by=row.get('identity_confirmed_by'), confirmed_at=row.get('identity_confirmed_at'),
        formal={k: row.get(k) for k in ('doc_type', 'version_label', 'effective_date')},
        access_scope={k:row.get(k) for k in ('kb_tier','visibility_scope','department_id','owner_user_id')},
        document_family_key=row.get('document_family_key') or doc_id, source_version_state=row['source_version_state'],
        replaced_by_doc_id=row.get('replaced_by_doc_id'), replacement_target_doc_id=row.get('replacement_target_doc_id'),
        default_retrieval_excluded=row.get('default_retrieval_excluded', False), events=events, preferences=prefs)


def _event(conn, row, *, operation_id, action, actor, reason, request_hash, after, extra=None):
    now = utc_now_iso()
    conn.execute('''INSERT INTO kb_document_identity_events
        (event_id,doc_id,operation_id,action,actor,created_at,reason,before_revision,after_revision,
         before_hash,after_hash,source_snapshot,payload_json)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb)''',
        (str(uuid.uuid4()), row['doc_id'], operation_id, action, actor, now, reason,
         row['identity_card_revision'], row['identity_card_revision']+1,
         digest(row.get('identity_card_draft_json') or row.get('identity_card_json')), digest(after),
         json.dumps(snapshot(row)), json.dumps(dict(request_hash=request_hash, metadata=after, **(extra or {})), ensure_ascii=False)))


def _validate_patch(patch):
    allowed = {'proposed_changes', 'publication_year', 'publisher', 'authority_level', 'applicable_departments', 'diseases', 'drugs', 'product'}
    if not isinstance(patch, dict) or set(patch) - allowed:
        raise IdentityError('INVALID_IDENTITY_PATCH', 422)
    for key, value in patch.items():
        if key == 'product':
            if not isinstance(value, dict) or set(value)-set(PRODUCT_FIELDS):
                raise IdentityError('INVALID_PRODUCT_FIELDS', 422)
            for field, item in value.items():
                if field == 'specifications':
                    if not isinstance(item, list) or any(not isinstance(x, str) for x in item):
                        raise IdentityError('INVALID_SPECIFICATIONS', 422)
                elif item is not None and not isinstance(item, str):
                    raise IdentityError('INVALID_PRODUCT_VALUE', 422)
        elif key == 'proposed_changes':
            if not isinstance(value, dict) or set(value)-{'doc_type','version_label','effective_date'}:
                raise IdentityError('INVALID_FORMAL_FIELDS', 422)
            if 'doc_type' in value and value['doc_type'] not in {'guideline','paper','consensus','policy','other','drug_label'}:
                raise IdentityError('INVALID_DOC_TYPE', 422)
            for field in ('version_label','effective_date'):
                if value.get(field) is not None and not isinstance(value[field], str):
                    raise IdentityError('INVALID_FORMAL_VALUE', 422)
            if value.get('effective_date'):
                try:
                    date.fromisoformat(value['effective_date'])
                except ValueError:
                    raise IdentityError('INVALID_EFFECTIVE_DATE', 422) from None
        elif key in {'applicable_departments','diseases','drugs'}:
            if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
                raise IdentityError('INVALID_CONTENT_TAGS', 422)
        elif key == 'publication_year':
            if value is not None and (type(value) is not int or not 1800 <= value <= 2200):
                raise IdentityError('INVALID_PUBLICATION_YEAR', 422)
        elif value is not None and not isinstance(value, str):
            raise IdentityError('INVALID_IDENTITY_VALUE', 422)


def protected_from_automatic_extraction(conn, row):
    draft = row.get('identity_card_draft_json') or {}
    if (row.get('identity_card_json') or row.get('identity_confirmed_by')
            or row.get('identity_confirmed_at') or draft.get('precheck')):
        return True
    if any(isinstance(basis, dict) and basis.get('manual_basis')
           for basis in (draft.get('provenance') or {}).values()):
        return True
    return bool(fetch_one(conn, """SELECT 1 FROM kb_document_identity_events
        WHERE doc_id=%s AND action IN ('precheck','batch_doc_type','edit','confirm') LIMIT 1""",
        (row['doc_id'],)))


def mutate(conn, doc_id, *, action, actor, expected_revision, operation_id, reason='', patch=None,
           reviewer_kind='human', uncertainties=None, preferences_revision=None, hospital_id=None, enabled=True):
    request_hash = digest(dict(doc_id=doc_id, action=action, actor=actor, expected_revision=expected_revision,
        reason=reason, patch=patch, reviewer_kind=reviewer_kind, uncertainties=uncertainties,
        preferences_revision=preferences_revision, hospital_id=hospital_id, enabled=enabled))
    row = load_document(conn, doc_id, lock=True)
    old = fetch_one(conn, 'SELECT doc_id,actor,payload_json FROM kb_document_identity_events WHERE operation_id=%s', (operation_id,))
    if old:
        if old['doc_id'] != doc_id or old['actor'] != actor or old['payload_json'].get('request_hash') != request_hash:
            raise IdentityError('IDENTITY_OPERATION_CONFLICT')
        return view(conn, doc_id)
    if row['identity_card_revision'] != expected_revision:
        raise IdentityError('IDENTITY_REVISION_CONFLICT')
    if not actor or not operation_id:
        raise IdentityError('IDENTITY_ACTOR_OPERATION_REQUIRED', 422)
    draft = copy.deepcopy(row.get('identity_card_draft_json'))
    extra = None
    if action == 'extract':
        if actor == 'system' and protected_from_automatic_extraction(conn, row):
            return view(conn, doc_id)
        draft = generate_candidate(conn, doc_id)
        key = draft['extraction_key']
        existing = fetch_one(conn, "SELECT payload_json FROM kb_document_identity_events WHERE doc_id=%s AND action='extract' AND payload_json->>'extraction_key'=%s", (doc_id,key))
        if existing:
            current = row.get('identity_card_draft_json') or row.get('identity_card_json')
            if current and current.get('extraction_key') == key:
                return view(conn, doc_id)
            # A rollback can revisit the same extraction inputs: reuse the original
            # candidate, preserving one extraction per tuple and auditing restoration.
            draft = copy.deepcopy(existing['payload_json']['metadata'])
            action = 'extract_reuse'
        extra = {'extraction_key': key}
    elif action in {'edit', 'precheck', 'confirm'}:
        if not draft and action == 'edit' and row.get('identity_card_json'):
            draft = copy.deepcopy(row['identity_card_json'])
            draft['proposed_changes'] = {k: row.get(k) for k in ('doc_type','version_label','effective_date')}
            draft.pop('precheck', None)
        if not draft:
            raise IdentityError('IDENTITY_DRAFT_REQUIRED')
        metadata_only = (not row.get('source_file_id') and action != 'confirm'
            and not (draft.get('source_snapshot') or {}).get('source_file_id')
            and projection_matches(draft.get('source_snapshot'), row))
        if not metadata_only and not file_matches(conn, draft.get('source_snapshot'), row):
            raise IdentityError('IDENTITY_SOURCE_CHANGED')
        if not reason.strip():
            raise IdentityError('IDENTITY_REASON_REQUIRED', 422)
        if patch:
            _validate_patch(patch)
            for field, value in patch.items():
                basis = {'manual_basis': reason, 'actor': actor, 'at': utc_now_iso()}
                if isinstance(value, dict):
                    for child, item in value.items():
                        if draft[field].get(child) != item:
                            draft['provenance'][field+'.'+child] = basis
                            if field == 'product':
                                draft.setdefault('product_comparison', {})[child] = comparison_product_value(item)
                                draft.get('product_original', {}).pop(child, None)
                                draft['issues'] = [x for x in draft['issues'] if x not in {'missing_'+child, 'ambiguous_'+child}]
                    draft[field].update(value)
                else:
                    draft[field] = value
                    draft['provenance'][field] = basis
            if draft['proposed_changes']['doc_type'] == 'drug_label':
                for child in ('generic_name','manufacturer','dosage_form','specifications'):
                    if not draft['product'].get(child) and 'missing_'+child not in draft['issues']:
                        draft['issues'].append('missing_'+child)
            draft.pop('precheck', None)  # Any edit invalidates the previous review of that draft.
        if action == 'precheck':
            if reviewer_kind not in {'human', 'claude_delegate'} or not isinstance(uncertainties or [], list) or any(not isinstance(x, str) for x in (uncertainties or [])):
                raise IdentityError('INVALID_PRECHECK', 422)
            draft['precheck'] = dict(actor=actor, reviewer_kind=reviewer_kind,
                label='Claude 代核' if reviewer_kind == 'claude_delegate' else '人工预核对',
                uncertainties=uncertainties or [], at=utc_now_iso(), reason=reason)
        if action == 'confirm':
            # Does not assert product completeness or section readiness.
            if stale_filename_fields(draft, row):
                raise IdentityError('IDENTITY_FILENAME_CHANGED')
            proposed = draft['proposed_changes']
            _validate_patch({'proposed_changes': proposed})
            confirmed = copy.deepcopy(draft)
            confirmed.pop('proposed_changes', None)
            conn.execute('''UPDATE kb_documents SET identity_card_json=%s::jsonb,
                identity_card_draft_json=NULL,identity_card_state='confirmed',identity_confirmed_by=%s,
                identity_confirmed_at=%s,doc_type=%s,version_label=%s,effective_date=%s WHERE doc_id=%s''',
                (json.dumps(confirmed, ensure_ascii=False), actor, utc_now_iso(), proposed['doc_type'],
                 proposed.get('version_label'), proposed.get('effective_date'), doc_id))
    elif action == 'preference':
        card = row.get('identity_card_json')
        if not card or row['doc_type'] != 'drug_label' or confirmation_state(conn, row) != 'confirmed':
            raise IdentityError('CONFIRMED_CURRENT_SOURCE_LABEL_REQUIRED')
        product = card['product']
        if any(not product.get(k) for k in ('generic_name','dosage_form','specifications','manufacturer')):
            raise IdentityError('EXACT_PRODUCT_FIELDS_REQUIRED')
        if not hospital_id or not reason.strip():
            raise IdentityError('HOSPITAL_AND_REASON_REQUIRED', 422)
        conn.execute("SELECT pg_advisory_xact_lock(2026100601)")
        setting = fetch_one(conn, "SELECT setting_value_json FROM system_settings WHERE setting_key='drug_label_preferences_v1' FOR UPDATE")
        prefs = json.loads(setting['setting_value_json']) if setting else {'revision': 0, 'products': {}}
        if prefs['revision'] != preferences_revision:
            raise IdentityError('PREFERENCES_REVISION_CONFLICT')
        product_key = digest([hospital_id, product['generic_name'], product['dosage_form'], product['specifications']])
        if enabled:
            prefs['products'][product_key] = dict(hospital_id=hospital_id, doc_id=doc_id,
                access_scope={k:row.get(k) for k in ('kb_tier','visibility_scope','department_id','owner_user_id')},
        document_family_key=row.get('document_family_key') or doc_id, product=product,
                card_revision=row['identity_card_revision']+1, card_hash=digest(card), source_snapshot=snapshot(row), actor=actor, reason=reason, at=utc_now_iso())
        elif prefs['products'].get(product_key, {}).get('doc_id') == doc_id:
            prefs['products'].pop(product_key)
        prefs['revision'] += 1
        conn.execute('''INSERT INTO system_settings(setting_key,setting_value_json,updated_at,updated_by)
            VALUES ('drug_label_preferences_v1',%s,%s,%s) ON CONFLICT(setting_key) DO UPDATE SET
            setting_value_json=EXCLUDED.setting_value_json,updated_at=EXCLUDED.updated_at,updated_by=EXCLUDED.updated_by''',
            (json.dumps(prefs,ensure_ascii=False), utc_now_iso(), actor))
        draft = card
        extra = {'preference_change': {'product_key': product_key, 'enabled': enabled, 'hospital_id': hospital_id, 'settings_revision': prefs['revision']}}
    else:
        raise IdentityError('INVALID_IDENTITY_ACTION', 422)
    if action in {'extract', 'extract_reuse', 'edit', 'precheck'}:
        conn.execute('''UPDATE kb_documents SET identity_card_draft_json=%s::jsonb,
            identity_card_state=CASE WHEN identity_card_json IS NULL THEN 'pending' ELSE 'needs_review' END WHERE doc_id=%s''',
            (json.dumps(draft, ensure_ascii=False), doc_id))
    conn.execute('UPDATE kb_documents SET identity_card_revision=identity_card_revision+1 WHERE doc_id=%s', (doc_id,))
    _event(conn, row, operation_id=operation_id, action=action, actor=actor, reason=reason,
        request_hash=request_hash, after=draft, extra=extra)
    return view(conn, doc_id)


def refresh_after_activation(conn, doc_id):
    """Optional metadata may fail without rolling back canonical source activation."""
    import logging
    try:
        with conn.transaction():
            row = load_document(conn, doc_id, lock=True)
            if protected_from_automatic_extraction(conn, row):
                return
            mutate(conn, doc_id, action='extract', actor='system', expected_revision=row['identity_card_revision'],
                   operation_id=str(uuid.uuid4()), reason='canonical activation')
    except Exception:
        logging.getLogger(__name__).exception('Identity candidate extraction failed for %s; retry from Library', doc_id)
