import json
from app.core.database import get_conn, fetch_all, fetch_one
ids={'M32整段补录':'kbc_a1de83d94f','M24部分补录(改错字)':'kbc_351997f0e6','M36段内插入新段':'kbc_d1b1e32feb','M32普通OCR':'kbc_0c60b5412a','M24普通OCR':'kbc_f0a33c42c2'}
with get_conn() as conn:
    res={}
    for n,pre in ids.items():
        r=fetch_one(conn,"select * from retrieval_chunks where chunk_id like %s and is_searchable",(pre+'%',))
        ref=r['source_ref_json']
        res[n]=ref
        print('##',n, r['chunk_id'][:20], repr((r['evidence_text'] or '')[:30]))
        print('  keys',sorted(ref.keys()))
        print('  types',{k:type(v).__name__ for k,v in sorted(ref.items())})
        sb=ref.get('source_boundary_receipt') or {}
        print('  receipt keys',sorted(sb.keys()))
        print('  receipt vals',{k:(v if k not in ('source_file_sha256','parser_text_hash') else v[:14]+'…') for k,v in sb.items()})
    # quality issue stats across all searchable chunks
    rows=fetch_all(conn,"select source_ref_json->'source_boundary_receipt'->'quality_issues' q, count(*) from retrieval_chunks where is_searchable and source_ref_json->>'unit_kind'='block' group by 1 order by 2 desc")
    print('quality_issues distribution:',[(json.dumps(r['q'],ensure_ascii=False),r['count']) for r in rows])
