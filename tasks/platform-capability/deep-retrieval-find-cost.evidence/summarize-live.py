"""Summarize observed document visits separately from reads and completion."""
import json
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings

OUT = Path(__file__).resolve().parent
live = json.loads((OUT / 'Q05-live.json').read_text())
target = '8c4b806d-c7d6-475c-980a-fa3ef428ed4d'
query = next((t for t in live['tools'] if (t['result_json'].get('_host_state') or {}).get('phase') == 'query'), None)
preferred = (query['result_json'].get('_host_state') or {}).get('discovered_document_ids', []) if query else []
finds = [t for t in live['tools'] if str(t['args_json'].get('action', '')).lower() == 'find']
find_summary = []
for t in finds:
    keyword = t['args_json'].get('literal_keyword')
    r = t['result_json']
    progress = ((r.get('_host_state') or {}).get('find_progress') or {}).get(keyword) or {}
    candidates = r.get('matches') or []
    find_summary.append(dict(keyword=keyword, status=t['status'], discovery=r.get('keyword_discovery'),
        cumulative_scanned_documents=progress.get('scanned_document_ids', []),
        candidate_documents=[m.get('document_id') for m in candidates],
        target_candidate_pages=[m.get('page_no') for m in candidates if m.get('document_id') == target]))
read_units = [u for t in live['tools'] for u in (t['result_json'].get('_host_state') or {}).get('read_units') or []]
hashes = {u.get('evidence_text_hash') for u in read_units}
publication = next((t['result_json']['publication_result']['publication']['documents']
    for t in live['tools'] if (t['result_json'].get('publication_result') or {}).get('publication', {}).get('documents')), [])
identity = next((d for d in publication if d['document_id'] == target), None)
previous = json.loads((OUT.parent / 'deep-retrieval-find-relevance.evidence' / 'Q05-live.json').read_text())
previous_publication = next(t['result_json']['publication_result']['publication']['documents']
    for t in previous['tools'] if (t['result_json'].get('publication_result') or {}).get('publication', {}).get('documents'))
def identities(documents):
    return {(d['document_id'], d['parse_run_id'], d['projection_id']) for d in documents}
body = []
if identity:
    with psycopg.connect(get_settings().pg_dsn, row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        rows = conn.execute('SELECT chunk_order,page_no,evidence_text_hash FROM kb_chunks WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s AND chunk_order=ANY(%s)',
            (target, identity['parse_run_id'], identity['projection_id'], [49, 50, 52, 53, 54, 55])).fetchall()
        body = [dict(chunk_order=r['chunk_order'], page_no=r['page_no'], actually_read=r['evidence_text_hash'] in hashes) for r in rows]
first = find_summary[0] if find_summary else None
summary = dict(session_id=live['session_id'], run_id=live['run_id'], state=live['state'], error_code=live['error_code'],
    turn_seconds=live['turn_seconds'], stream_seconds=live['stream_seconds'], model_calls=live['call_count'],
    input_tokens=live['input_tokens'], tool_calls=len(live['tools']), find_calls=len(finds),
    target_in_query=target in preferred,
    target_in_first_find_batch=target in first['cumulative_scanned_documents'] if first else None,
    first_find=first, finds=find_summary, answer_present=bool(live['answer']),
    completion_receipts=live['completion_receipts'], target_body_reads=body)
summary['frozen_scope_matches_previous'] = identities(publication) == identities(previous_publication) if publication else None
summary['target_identity'] = identity
(OUT / 'live-summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))
print('Q05 seconds', summary['turn_seconds'], 'model calls', summary['model_calls'], 'Find calls', summary['find_calls'])
print('target in Query', summary['target_in_query'], 'in first Find batch', summary['target_in_first_find_batch'])
print('target body read', [(r['chunk_order'], r['actually_read']) for r in body])
