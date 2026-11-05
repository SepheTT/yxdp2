"""Read-only replay of gateway reads for one doc, with verify_served_body_sources instrumented to print the exact mismatch."""
import sys, json
from app.core.database import get_conn, fetch_one, fetch_all, loads_json
import app.services.text_supplement_service as tss
import app.services.document_retrieval_gateway as gw
from app.services.document_version_scope_service import CanonicalDocumentScope
doc = sys.argv[1]; words = sys.argv[2:] or ["禁忌"]
orig = tss.verify_served_body_sources
def wrapped(conn, candidates, *, touched_doc_ids):
    try:
        return orig(conn, candidates, touched_doc_ids=touched_doc_ids)
    except tss.SupplementError as e:
        print("  !! SupplementError", e.args)
        from app.services.document_ir_repository_service import load_document_ir_view
        from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
        for c in candidates:
            ref = loads_json(c.get("source_ref"), {}) if isinstance(c.get("source_ref"), str) else c.get("source_ref") or {}
            exact = c.get("exact_evidence_scope") or {}
            parse = exact.get("active_parse_run_id") or exact.get("parse_run_id") or c.get("parse_run_id")
            pid = exact.get("active_projection_id") or exact.get("projection_id") or c.get("projection_id")
            rec = fetch_one(conn, "select * from document_retrieval_projections where projection_id=%s", (pid,))
            ir = load_document_ir_view(conn, parse, shared=True)["document_ir"]
            ch = {x["chunk_id"]: x for x in load_retrieval_projection(rec, document_ir=ir)["chunks"]}.get(c.get("chunk_id") or c.get("kb_chunk_id"))
            d = []
            if not ch: d.append("no_chunk")
            else:
                if ref != ch["source_ref"]:
                    d.append("source_ref keys:" + ",".join(k for k in sorted(set(ref)|set(ch["source_ref"])) if ref.get(k) != ch["source_ref"].get(k)))
                for k in ("source_unit_id", "page_no", "paragraph_id", "evidence_text_hash"):
                    if c.get(k) != ch.get(k): d.append(f"{k}: cand={c.get(k)!r} proj={ch.get(k)!r}")
                t = str(c.get("evidence_text") or c.get("text") or "")
                if t != ch["evidence_text"]: d.append(f"evidence_text: cand_end={t[-30:]!r} proj_end={ch['evidence_text'][-30:]!r} lens {len(t)} {len(ch['evidence_text'])}")
                if c.get("parse_run_id", parse) != parse: d.append("parse_run_id")
                if c.get("projection_id", pid) != pid: d.append("projection_id")
            if d: print("   cand", c.get("chunk_id") or c.get("kb_chunk_id"), "keys=", sorted(c)[:40]); [print("     ", x) for x in d]
        raise
tss.verify_served_body_sources = wrapped
with get_conn() as conn:
    admin = fetch_one(conn, "select user_id from users where username='admin'")["user_id"]
    auth = gw.AuthorizationContext(kind="user_chat", actor_user_id=admin)
    resolved = gw.resolve_retrieval_scope(conn, auth, gw.RequestedScope(requested_doc_ids=(doc,)))
    scope = [s for s in resolved.canonical_scopes if s.doc_id == doc][0]
    print("scope", scope)
    for w in words:
        print("literal", w)
        try:
            rows = gw.find_canonical_children_literal(conn, resolved_scope=resolved, exact_scope=scope, literal_keyword=w, limit=16)
            print("  ok rows", len(rows))
        except Exception as e: print("  FAIL", type(e).__name__, e.args[:1])
    ids = [r["kb_chunk_id"] for r in fetch_all(conn, "select kb_chunk_id from kb_chunks where doc_id=%s and projection_id=%s order by chunk_order", (doc, scope.active_projection_id))]
    bad = 0
    for i in range(0, len(ids), 8):
        try: gw.open_canonical_children(conn, resolved_scope=resolved, exact_scope=scope, chunk_ids=ids[i:i+8])
        except Exception as e: bad += 1; print("  open FAIL", i, type(e).__name__, e.args[:1])
    print("open batches failed", bad)
    for w in words:
        print("search", w)
        try:
            b = gw.search(conn, query=w, authorization_context=auth, requested_scope=gw.RequestedScope(requested_doc_ids=(doc,)), semantic_enabled=True)
            print("  ok", type(b).__name__)
        except Exception as e: print("  FAIL", type(e).__name__, e.args[:1])
