"""Read-only: count canonical chunks whose evidence_text has leading/trailing whitespace (these break after a Qdrant hit .strip())."""
from app.core.database import get_conn, fetch_all
with get_conn() as conn:
    for r in fetch_all(conn, """select left(doc_id,8) d, count(*) n, sum(case when evidence_text<>btrim(evidence_text, E' \\n\\t\\r') then 1 else 0 end) ws
        from kb_chunks k where projection_id=(select projection_id from document_retrieval_projections p where p.source_document_id=k.doc_id and p.status='active') group by 1"""):
        print(r)
