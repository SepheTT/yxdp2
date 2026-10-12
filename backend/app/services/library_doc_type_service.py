"""Explicit library classification, independent of full identity-card confirmation.

Caller owns the transaction. Types are canonical in kb_documents: neither
kb_chunks/retrieval_chunks nor Qdrant point payloads duplicate this field.
"""
from __future__ import annotations

import copy
import uuid

from app.core.database import fetch_one, utc_now_iso
from app.services.document_identity_extractor import digest, load_document
from app.services.document_identity_service import IdentityError, _event

DOC_TYPES = ('guideline', 'paper', 'consensus', 'policy', 'other', 'drug_label')


def change_file_doc_type(conn, *, file_id, doc_type, actor, is_admin, batch_id, reason):
    if doc_type not in DOC_TYPES or not reason.strip():
        raise IdentityError('INVALID_DOC_TYPE_REQUEST', 422)
    # Match identity mutations' document -> backing-file lock order.
    document = fetch_one(conn, 'SELECT doc_id FROM kb_documents WHERE source_file_id=%s', (file_id,))
    if not document:
        raise IdentityError('DOCUMENT_NOT_FOUND', 404)
    row = load_document(conn, document['doc_id'], lock=True)
    file = fetch_one(conn, 'SELECT * FROM files WHERE file_id=%s FOR UPDATE', (file_id,))
    if not file or file['lifecycle_status'] == 'deleted':
        raise IdentityError('FILE_NOT_AVAILABLE', 404)
    if not is_admin and (
        file.get('visibility_scope') != 'user' or file.get('owner_user_id') != actor
        or file.get('owner_user_id') in {'default', 'legacy_default', 'system'}
        or file.get('source_channel') == 'system_kb_upload'
        or row.get('visibility_scope') in {'shared', 'system'}
        or row.get('kb_tier') in {'system', 'department'}
        or (row.get('owner_user_id') and row['owner_user_id'] != actor)
    ):
        raise IdentityError('PERMISSION_DENIED', 403)
    if row['doc_type'] not in DOC_TYPES:
        raise IdentityError('DOCUMENT_TYPE_NOT_EDITABLE', 422)
    operation_id = str(uuid.uuid5(uuid.UUID(str(batch_id)), file_id))
    request_hash = digest(dict(file_id=file_id, doc_type=doc_type, actor=actor, reason=reason))
    event = fetch_one(conn, 'SELECT actor,payload_json FROM kb_document_identity_events WHERE operation_id=%s', (operation_id,))
    if event:
        if event['actor'] != actor or event['payload_json'].get('request_hash') != request_hash:
            raise IdentityError('IDENTITY_OPERATION_CONFLICT')
        return event['payload_json']['change']
    before = row['doc_type']
    draft = copy.deepcopy(row.get('identity_card_draft_json'))
    if before != doc_type:
        if draft:
            draft['proposed_changes']['doc_type'] = doc_type
            draft.pop('precheck', None)
            draft.setdefault('provenance', {})['proposed_changes.doc_type'] = {
                'manual_basis': reason, 'actor': actor, 'at': utc_now_iso(),
            }
        import json
        conn.execute('''UPDATE kb_documents SET doc_type=%s,
            identity_card_draft_json=%s::jsonb,
            identity_card_state=CASE WHEN identity_card_json IS NOT NULL THEN 'needs_review' ELSE 'pending' END
            WHERE doc_id=%s''', (doc_type, json.dumps(draft, ensure_ascii=False) if draft else None, row['doc_id']))
    change = dict(file_id=file_id, doc_id=row['doc_id'], old_doc_type=before, new_doc_type=doc_type)
    conn.execute('UPDATE kb_documents SET identity_card_revision=identity_card_revision+1 WHERE doc_id=%s', (row['doc_id'],))
    _event(conn, row, operation_id=operation_id, action='batch_doc_type', actor=actor, reason=reason,
           request_hash=request_hash, after=draft or row.get('identity_card_json'),
           extra=dict(batch_id=str(batch_id), change=change))
    return change
