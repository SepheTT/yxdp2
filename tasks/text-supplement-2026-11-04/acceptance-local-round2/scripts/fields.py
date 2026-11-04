import json, re
from app.core.database import get_conn, fetch_all, fetch_one
from app.services.document_ir_repository_service import load_document_ir_view
FORB=['receipt_hash','repair_ref','segments','text_supplement','tsb_','draft','confirmed_by','系统管理员','confirmation','render_id','source_proof','supplement','"origin"']
def shape(v):
    if isinstance(v,dict): return {k:shape(v[k]) for k in sorted(v)}
    if isinstance(v,list): return [shape(v[0])] if v else []
    return type(v).__name__
docs={'M32':'657531d3-bd1b-4e33-b7c1-cacd6d4fd237','M25':'3101c42b-ea06-403f-9f40-e01b9e26dcb2','M24':'664741c7-ed09-414a-8507-606044d73926','M36':'4a338d22-12bc-478b-960d-7f5c0b2ef3b5'}
out={}
with get_conn() as conn:
  for name,doc in docs.items():
    p=fetch_one(conn,"select active_parse_run_id from kb_documents where doc_id=%s",(doc,))['active_parse_run_id']
    ir=load_document_ir_view(conn,p,shared=True)['document_ir']
    blocks={b['block_id']:b for b in ir['blocks']}
    rows=fetch_all(conn,"select r.* from retrieval_chunks r join document_retrieval_projections d on d.projection_id=r.projection_id where r.doc_id=%s and d.parse_run_id=%s and r.is_searchable",(doc,p))
    cats={}
    for r in rows:
        ref=r['source_ref_json']; b=blocks.get(ref.get('block_id'))
        if not b: kind='non-block:'+str(ref.get('unit_kind'))
        else:
            segs=b.get('text_supplement_segments') or []
            origins={s.get('origin') for s in segs}
            kind='ordinary' if not segs else ('whole_supplement' if origins=={'supplement'} or 'original' not in origins else 'mixed')
        row=dict(r); row.pop('chunk_tsv',None)
        txt=json.dumps(row,ensure_ascii=False,default=str)
        hits=[k for k in FORB if k in txt]
        cats.setdefault(kind,[]).append((r['chunk_id'],(r['evidence_text'] or '')[:24],shape(ref),hits,sorted(ref.keys()), b and [s.get('origin') for s in (b.get('text_supplement_segments') or [])]))
    out[name]=cats
    print('==',name,p,{k:len(v) for k,v in cats.items()})
    for kind,items in cats.items():
        if kind.startswith('non-block'): continue
        for it in (items if kind!='ordinary' else items[:1]):
            print('  ',kind,it[0][:14],repr(it[1]),'origins=',it[5],'hits=',it[3])
    # shape compare
    shapes={kind:{json.dumps(i[2],sort_keys=True) for i in items} for kind,items in cats.items() if not kind.startswith('non-block')}
    base=shapes.get('ordinary',set())
    for kind,s in shapes.items():
        print('   shape',kind,'distinct',len(s),'subset_of_ordinary', s<=base)
json.dump({n:{k:[[i[0],i[1],i[2],i[3],i[5]] for i in v] for k,v in c.items()} for n,c in out.items()}, open('/private/tmp/claude-501/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/aeffeee6-8a75-49e7-80cb-709792960e12/scratchpad/fields.json','w'),ensure_ascii=False,indent=1)
