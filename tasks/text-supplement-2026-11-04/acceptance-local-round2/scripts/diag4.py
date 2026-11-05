import sys, json
from app.core.database import get_conn, fetch_all, fetch_one
from app.services import text_supplement_service as ts
from app.services.text_supplement_contract import SupplementError
doc=sys.argv[1]
with get_conn() as conn:
    d=fetch_one(conn,"select active_parse_run_id from kb_documents where doc_id=%s",(doc,))
    p=d['active_parse_run_id']
    rows=fetch_all(conn,"select * from retrieval_chunks where doc_id=%s and is_searchable and source_scope='kb' and projection_id in (select projection_id from document_retrieval_projections where parse_run_id=%s)",(doc,p))
    print('parse',p,'rows',len(rows))
    bad=0
    for r in rows:
        c=dict(r); c['source_ref']=r['source_ref_json']; c['parse_run_id']=p
        try:
            ts.verify_served_body_sources(conn,[c],touched_doc_ids={doc})
        except SupplementError as e:
            bad+=1
            if bad<=3: print('FAIL', r['chunk_id'][:16], e.args, (r['evidence_text'] or '')[:30])
    print('bad',bad)
