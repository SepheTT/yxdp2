import sys, json
from app.core.database import get_conn, fetch_all, fetch_one
from app.services.document_ir_repository_service import load_document_ir_view
from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
doc=sys.argv[1]
with get_conn() as conn:
    p=fetch_one(conn,"select active_parse_run_id from kb_documents where doc_id=%s",(doc,))['active_parse_run_id']
    rec=fetch_one(conn,"select * from document_retrieval_projections where parse_run_id=%s",(p,))
    ir=load_document_ir_view(conn,p,shared=True)['document_ir']
    proj=load_retrieval_projection(rec,document_ir=ir)
    ch={c['chunk_id']:c for c in proj['chunks']}
    rows=fetch_all(conn,"select * from retrieval_chunks where doc_id=%s and is_searchable and projection_id=%s",(doc,rec['projection_id']))
    for r in rows:
        c=ch[r['chunk_id']]; ref=r['source_ref_json']
        diffs=[]
        if ref!=c['source_ref']:
            for k in set(ref)|set(c['source_ref']):
                if ref.get(k)!=c['source_ref'].get(k): diffs.append(('ref.'+k, json.dumps(ref.get(k),ensure_ascii=False)[:150], json.dumps(c['source_ref'].get(k),ensure_ascii=False)[:150]))
        for k in ("source_unit_id","page_no","paragraph_id","evidence_text_hash"):
            if r.get(k)!=c.get(k): diffs.append((k,r.get(k),c.get(k)))
        if (r['evidence_text'] or '')!=c['evidence_text']: diffs.append('evidence_text')
        if diffs: print(r['chunk_id'][:16], diffs[:3])
        if (r['evidence_text'] or '')!=c['evidence_text']:
            a=r['evidence_text']; b=c['evidence_text']
            i=next((i for i,(x,y) in enumerate(zip(a,b)) if x!=y), min(len(a),len(b)))
            print('  len',len(a),len(b),'at',i, repr(a[max(0,i-10):i+15]), repr(b[max(0,i-10):i+15]))
