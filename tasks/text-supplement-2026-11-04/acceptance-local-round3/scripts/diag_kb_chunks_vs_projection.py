"""Read-only: compare kb_chunks rows (what fetch_evidence/literal search serve) vs server-owned projection chunks."""
import sys, json
from app.core.database import get_conn, fetch_one, fetch_all
from app.services.document_ir_repository_service import load_document_ir_view
from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
for doc in sys.argv[1:]:
  with get_conn() as conn:
    parse = fetch_one(conn, "select active_parse_run_id from kb_documents where doc_id=%s", (doc,))["active_parse_run_id"]
    rec = fetch_one(conn, "select * from document_retrieval_projections where source_document_id=%s and parse_run_id=%s", (doc, parse))
    ir = load_document_ir_view(conn, parse, shared=True)["document_ir"]
    chunks = {c["chunk_id"]: c for c in load_retrieval_projection(rec, document_ir=ir)["chunks"]}
    rows = fetch_all(conn, "select * from kb_chunks where doc_id=%s and projection_id=%s", (doc, rec["projection_id"]))
    bad = {}
    for r in rows:
        c = chunks.get(r["kb_chunk_id"])
        if c is None: bad.setdefault("missing", []).append(r["kb_chunk_id"]); continue
        ref = json.loads(r["source_ref_json"] or "{}")
        if ref != c["source_ref"]: bad.setdefault("source_ref", []).append(r["kb_chunk_id"])
        for k in ("source_unit_id", "page_no", "paragraph_id", "evidence_text_hash"):
            if r.get(k) != c.get(k): bad.setdefault(k, []).append(r["kb_chunk_id"])
        if str(r.get("evidence_text") or r.get("chunk_text") or "") != c["evidence_text"]:
            bad.setdefault("evidence_text", []).append((r["kb_chunk_id"], repr(str(r.get("evidence_text"))[-25:]), repr(c["evidence_text"][-25:])))
    print(doc[:8], "projection", rec["projection_id"], "proj_chunks", len(chunks), "kb_rows", len(rows))
    for k, v in bad.items(): print("  ", k, len(v), v[:3])
