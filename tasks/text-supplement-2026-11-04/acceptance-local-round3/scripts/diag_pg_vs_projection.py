"""Read-only: compare PG retrieval_chunks rows vs server-owned projection chunks for a doc."""
import sys, json
from app.core.database import get_conn, fetch_one, fetch_all
from app.services.document_ir_repository_service import load_document_ir_view
from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
doc = sys.argv[1]
with get_conn() as conn:
    kb = fetch_one(conn, "select active_parse_run_id from kb_documents where doc_id=%s", (doc,))
    parse = kb["active_parse_run_id"]
    rec = fetch_one(conn, "select * from document_retrieval_projections where source_document_id=%s and parse_run_id=%s", (doc, parse))
    ir = load_document_ir_view(conn, parse, shared=True)["document_ir"]
    proj = load_retrieval_projection(rec, document_ir=ir)
    chunks = {c["chunk_id"]: c for c in proj["chunks"]}
    rows = fetch_all(conn, "select * from retrieval_chunks where doc_id=%s and projection_id=%s", (doc, rec["projection_id"]))
    print("projection", rec["projection_id"], "chunks", len(chunks), "pg rows", len(rows))
    bad = 0
    for r in rows:
        c = chunks.get(r["chunk_id"])
        if c is None:
            print("MISSING in projection", r["chunk_id"]); bad += 1; continue
        ref = r["source_ref_json"]; ref = json.loads(ref) if isinstance(ref, str) else ref
        diffs = []
        if ref != c["source_ref"]:
            ks = sorted(set(ref) | set(c["source_ref"]))
            diffs.append("source_ref:" + ",".join(k for k in ks if ref.get(k) != c["source_ref"].get(k)))
        for k in ("source_unit_id", "page_no", "paragraph_id", "evidence_text_hash", "evidence_text"):
            if r.get(k) != c.get(k):
                diffs.append(k + (":%r|%r" % (str(r.get(k))[-40:], str(c.get(k))[-40:]) if k in ("evidence_text", "page_no", "paragraph_id") else ""))
        if diffs:
            bad += 1; print(r["chunk_id"], r.get("retrieval_tier"), diffs[:4])
    print("bad", bad)
