"""Read only benchmark of a separately populated *_test retrieval corpus."""
import argparse, importlib.util, json, os, time
from pathlib import Path
from unittest.mock import patch
import psycopg
from psycopg.rows import dict_row
from app.retrieval import pg_fts
QUERIES=[
'地高辛 说明书 心动过缓 窦性停搏 房室传导阻滞 禁忌 美托洛尔 相互作用 心率',
'甲泼尼龙说明书禁忌和不良反应',
'左乙拉西坦说明书儿童用法用量',
'阿托伐他汀与肌痛不良反应',
'瑞舒伐他汀说明书肾功能不全剂量',
'塔奎妥单抗不良反应细胞因子释放综合征',
'阿替利珠单抗说明书禁忌',
'社区获得性肺炎指南表格经验性抗菌治疗',
'质子泵抑制剂长期使用不良反应',
'连续性肾替代治疗抗菌药物剂量调整表格',
'多黏菌素肾毒性监测',
'儿童肺炎支原体肺炎诊疗指南用药',
]
class Capture:
    def __init__(self,c): self.c=c; self.sql=None; self.params=None
    def cursor(self): return self
    def __enter__(self): return self
    def __exit__(self,*a): pass
    def execute(self,s,p): self.sql=s; self.params=p; self.cur=self.c.execute(s,p)
    def fetchall(self): return self.cur.fetchall()
def run(module,c,query,triples,facet=True):
    proxy=Capture(c)
    t=time.monotonic()
    hits=module.search_retrieval_chunks_fts(query,source_scope='kb',doc_projection_triples=triples,limit=180,require_searchable=True,prioritize_query_terms=True,query_facet_ranking=facet,conn=proxy)
    return hits,round((time.monotonic()-t)*1000,2),proxy
if __name__=='__main__':
    a=argparse.ArgumentParser(); a.add_argument('--module'); a.add_argument('--output',required=True); args=a.parse_args()
    if args.module:
        spec=importlib.util.spec_from_file_location('baseline_fts',args.module); module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    else: module=pg_fts
    dsn=os.environ['TEST_PG_DSN']; assert dsn.endswith('_test')
    result=[]
    with psycopg.connect(dsn,row_factory=dict_row) as c:
        triples=[tuple(r.values()) for r in c.execute('select distinct doc_id,run_id,projection_id from retrieval_chunks order by doc_id')]
        for q in QUERIES:
            hits,ms,p=run(module,c,q,triples)
            entry={'query':q,'ms':ms,'ids':[h['chunk_id'] for h in hits],'top12':[{k:h[k] for k in ('chunk_id','doc_title','_lexical_score')} for h in hits[:12]]}
            if q==QUERIES[0]:
                plan=c.execute('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+p.sql,p.params).fetchone()['QUERY PLAN']; entry['plan']=plan
            result.append(entry); print(q,ms,len(hits),flush=True)
    Path(args.output).write_text(json.dumps(result,ensure_ascii=False,indent=2))
