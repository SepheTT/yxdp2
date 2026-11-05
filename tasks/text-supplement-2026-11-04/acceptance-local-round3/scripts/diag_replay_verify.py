"""Read-only replay: feed kb_chunks rows (shaped like gateway fetch rows) into verify_served_body_sources."""
import sys, json, traceback
from app.core.database import get_conn, fetch_one, fetch_all
from app.services.text_supplement_service import verify_served_body_sources, SupplementError
doc = sys.argv[1]
with get_conn() as conn:
    parse = fetch_one(conn, "select active_parse_run_id from kb_documents where doc_id=%s", (doc,))["active_parse_run_id"]
    rows = fetch_all(conn, """SELECT c.kb_chunk_id,c.doc_id,c.parse_run_id,c.projection_id,c.source_unit_id,c.page_no,c.paragraph_id,
        COALESCE(c.evidence_text,c.chunk_text) AS evidence_text,c.evidence_text_hash,c.source_ref_json AS source_ref
        FROM kb_chunks c WHERE c.doc_id=%s AND c.parse_run_id=%s""", (doc, parse))
    print("rows", len(rows))
    try:
        verify_served_body_sources(conn, rows, touched_doc_ids={doc}); print("ALL OK")
    except SupplementError as e:
        print("SupplementError", e.args, getattr(e, "code", None)); traceback.print_exc(limit=3)
    # per-row
    for r in rows:
        try: verify_served_body_sources(conn, [r], touched_doc_ids={doc})
        except SupplementError as e: print("row fail", r["kb_chunk_id"], e.args[:1])
