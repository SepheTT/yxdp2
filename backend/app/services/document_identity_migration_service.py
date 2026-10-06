"""Read-only inventory and duplicate hints; no automatic merge/confirmation."""
import re
import unicodedata
from app.core.database import fetch_all
from app.services.document_identity_extractor import generate_candidate


def normalized_title(title):
    title = unicodedata.normalize('NFKC', title).casefold()
    title = re.sub(r'\.(pdf|docx?|md)$', '', title)
    title = re.sub(r'^\s*\d+[_、.\-\s]+', '', title)
    return re.sub(r'[\W_]+', '', title)


def duplicate_groups(rows):
    groups = []
    for key in ('file_sha256', 'normalized_title'):
        buckets = {}
        for row in rows:
            value = row.get('file_sha256') if key == 'file_sha256' else normalized_title(row['doc_title'])
            if value:
                buckets.setdefault(value, []).append(row['doc_id'])
        groups.extend(dict(basis=key, value=value, doc_ids=ids, status='pending_review')
            for value, ids in sorted(buckets.items()) if len(ids) > 1)
    return groups


def preview(conn, *, expected_count=None):
    rows = fetch_all(conn, '''SELECT d.doc_id,d.doc_title,d.doc_type,d.source_file_id AS file_id,
        d.identity_card_revision AS revision,f.file_sha256 FROM kb_documents d
        LEFT JOIN files f ON f.file_id=d.source_file_id ORDER BY d.doc_id''')
    if expected_count is not None and len(rows) != expected_count:
        raise ValueError(f'INVENTORY_COUNT_CHANGED:{len(rows)}')
    documents = [dict(**r,candidate=generate_candidate(conn,r['doc_id'])) for r in rows]
    return dict(read_only=True, confirmed=0, total=len(rows), documents=documents,
        suspected_duplicates=duplicate_groups(rows))
