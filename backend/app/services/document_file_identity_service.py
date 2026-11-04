"""File-level confirmation, separate from rebuildable extraction/quote locators.

Legacy snapshots carry no file ID. Prove those against retained history for
the current file and bytes, never by hash alone and never by updating old JSON.
"""
from app.core.database import fetch_one


def file_matches_sql(saved, document='d', file='f'):
    return f"""COALESCE(({saved}->>'file_sha256') IS NOT NULL
        AND {file}.file_sha256 IS NOT NULL AND {document}.source_file_id IS NOT NULL
        AND {saved}->>'file_sha256'={file}.file_sha256
        AND (CASE WHEN {saved} ? 'source_file_id'
            THEN {saved}->>'source_file_id'={document}.source_file_id
            ELSE EXISTS (SELECT 1 FROM document_retrieval_projections ip
                JOIN document_parse_runs ir ON ir.parse_run_id=ip.parse_run_id
                WHERE ip.source_document_id={document}.doc_id
                  AND ir.source_file_id={document}.source_file_id
                  AND ir.source_file_sha256={file}.file_sha256
                  AND ip.parse_run_id={saved}->>'parse_run_id'
                  AND ip.projection_id={saved}->>'projection_id'
                  AND ip.projection_hash={saved}->>'projection_hash') END), false)"""


def automatic_review_sql(document='d'):
    # A later automatic extraction must not erase a human edit/precheck/type
    # change. Require the whole event tail since the last confirmation.
    return f"""EXISTS (SELECT 1 FROM kb_document_identity_events ie
        WHERE ie.doc_id={document}.doc_id AND ie.after_revision<={document}.identity_card_revision
          AND ie.action IN ('extract','extract_reuse') AND ie.actor='system'
          AND ie.reason='canonical activation'
          AND ie.payload_json->'metadata'={document}.identity_card_draft_json
          AND EXISTS (SELECT 1 FROM kb_document_identity_events ic
              WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')
          AND {document}.identity_card_revision=(SELECT max(it.after_revision)
              FROM kb_document_identity_events it WHERE it.doc_id=ie.doc_id)
          AND (SELECT count(*) FROM kb_document_identity_events it WHERE it.doc_id=ie.doc_id
              AND it.after_revision > (SELECT max(ic.after_revision) FROM kb_document_identity_events ic
                  WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')) =
            {document}.identity_card_revision - (SELECT max(ic.after_revision) FROM kb_document_identity_events ic
                WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')
          AND NOT EXISTS (SELECT 1 FROM kb_document_identity_events im
              WHERE im.doc_id=ie.doc_id AND im.after_revision >
                (SELECT max(ic.after_revision) FROM kb_document_identity_events ic
                 WHERE ic.doc_id=ie.doc_id AND ic.action='confirm')
              AND NOT (im.action='preference' OR (im.action IN ('extract','extract_reuse')
                  AND im.actor='system' AND im.reason='canonical activation'))))"""


def confirmation_revision_matches(conn, doc_id, saved, current):
    if saved == current:
        return True
    if type(saved) is not int or type(current) is not int or current < saved:
        return False
    events = fetch_one(conn, '''SELECT count(*) AS count,
        bool_and(action='preference' OR (action IN ('extract','extract_reuse')
            AND actor='system' AND reason='canonical activation')) AS safe
        FROM kb_document_identity_events WHERE doc_id=%s AND after_revision>%s AND after_revision<=%s''',
        (doc_id, saved, current)) or {}
    return events.get('count') == current-saved and events.get('safe') is True


def confirmed_sql(document='d', file='f'):
    saved = f"{document}.identity_card_json->'source_snapshot'"
    return f"""({document}.identity_card_json IS NOT NULL
        AND {file_matches_sql(saved, document, file)}
        AND ({document}.identity_card_state='confirmed' OR
            ({document}.identity_card_state='needs_review' AND {automatic_review_sql(document)})))"""


def file_matches(conn, saved, row):
    if not isinstance(saved, dict) or not saved.get('file_sha256') or not row.get('source_file_id'):
        return False
    if saved['file_sha256'] != row.get('file_sha256'):
        return False
    if 'source_file_id' in saved:
        return saved['source_file_id'] == row['source_file_id']
    return bool(fetch_one(conn, '''SELECT 1 FROM document_retrieval_projections p
        JOIN document_parse_runs r ON r.parse_run_id=p.parse_run_id
        WHERE p.source_document_id=%s AND r.source_file_id=%s AND r.source_file_sha256=%s
          AND p.parse_run_id=%s AND p.projection_id=%s AND p.projection_hash=%s''',
        (row['doc_id'], row['source_file_id'], row['file_sha256'], saved.get('parse_run_id'),
         saved.get('projection_id'), saved.get('projection_hash'))))


def confirmation_state(conn, row):
    card = row.get('identity_card_json')
    state = row.get('identity_card_state') or 'pending'
    if not card:
        return state
    matches = row.get('_identity_file_matches')
    if matches is None:
        matches = file_matches(conn, card.get('source_snapshot'), row)
    if not matches:
        return 'needs_review'
    if state == 'needs_review':
        automatic = row.get('_identity_automatic_review')
        if automatic is None:
            automatic = bool(fetch_one(conn, f'''SELECT 1 FROM kb_documents d
                WHERE d.doc_id=%s AND {automatic_review_sql()}''', (row['doc_id'],)))
        if automatic:
            return 'confirmed'
    return state


def projection_matches(saved, row):
    """Only extraction anchors/cache entries need these exact locators."""
    return isinstance(saved, dict) and all(saved.get(key) == row.get(column) for key, column in (
        ('file_sha256', 'file_sha256'), ('parse_run_id', 'active_parse_run_id'),
        ('projection_id', 'active_retrieval_projection_id'), ('projection_hash', 'active_projection_hash')))
