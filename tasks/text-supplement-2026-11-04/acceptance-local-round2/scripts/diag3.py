import json,sys
from app.services.canonical_ingest_service import _v3_identity_tuple, _source_ref_hash
from app.retrieval.vector_qdrant import scroll_qdrant_chunk_identities_by_run
from app.retrieval.pg_fts import list_retrieval_chunk_identities_by_run
p=json.load(open(sys.argv[1]))
prun=p['parse_run_id']; pid=p['projection_id']; tok=sys.argv[2]
exp={_v3_identity_tuple(c):c for c in p['chunks']}
q=scroll_qdrant_chunk_identities_by_run(prun, projection_id=pid, projection_write_token=tok)
print('qdrant rows',len(q or []))
qs={_v3_identity_tuple(dict(r)):r for r in q}
only_e=[k for k in exp if k not in qs]; only_q=[k for k in qs if k not in exp]
print(len(only_e),len(only_q))
for k in only_e[:3]:
    m=[x for x in only_q if x[0]==k[0]]
    print('E',k); print('Q',m[:1])
    if m:
        c=exp[k]; r=qs[m[0]]
        a=c['source_ref']; b=r.get('source_ref') or r.get('source_ref_json')
        if isinstance(b,str): b=json.loads(b)
        print('keys diff', set(a)^set(b or {}))
        for kk in a:
            if a.get(kk)!=(b or {}).get(kk): print('  ',kk, json.dumps(a.get(kk),ensure_ascii=False)[:300],'||',json.dumps((b or {}).get(kk),ensure_ascii=False)[:300])
