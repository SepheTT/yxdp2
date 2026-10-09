"""Paired warm timings and ordered candidate comparison, no live writes."""
import argparse,importlib.util,json,os,statistics,time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import psycopg
from psycopg.rows import dict_row
from app.retrieval import pg_fts,pg_qdrant_stack as stack
from benchmark import QUERIES,Capture
parser=argparse.ArgumentParser();parser.add_argument('--baseline',default='/tmp/lexical_generic_before.py');parser.add_argument('--reuse-before');parser.add_argument('--baseline-stack',default='/tmp/lexical_generic_stack_before.py');parser.add_argument('--repeats',type=int,default=3);args=parser.parse_args()
prior=json.loads(Path(args.reuse_before).read_text()) if args.reuse_before else []
spec=importlib.util.spec_from_file_location('before',args.baseline);before=importlib.util.module_from_spec(spec);spec.loader.exec_module(before)
stack_spec=importlib.util.spec_from_file_location('before_stack',args.baseline_stack);before_stack=importlib.util.module_from_spec(stack_spec);stack_spec.loader.exec_module(before_stack)
dsn=os.environ['TEST_PG_DSN'];assert dsn.endswith('_test')
results=[]
with psycopg.connect(dsn,row_factory=dict_row) as c:
 triples=[tuple(r.values()) for r in c.execute('select distinct doc_id,run_id,projection_id from retrieval_chunks order by doc_id')]
 scope=SimpleNamespace(canonical_triples=tuple(triples),canonical_pairs=(),lifecycle_scopes=(),legacy_doc_ids=(),is_empty=lambda:False)
 for mode in ('literal_facets','original_bigrams'):
  for query in QUERIES:
   result={'mode':mode,'query':query}
   for name,module in [('before',before),('after',pg_fts)]:
    if name=='before' and prior:
     result[name]=next(r['before'] for r in prior if r['mode']==mode and r['query']==query);continue
    capture=Capture(c);times=[]
    for repeat in range(3 if query==QUERIES[0] else args.repeats):
     t=time.monotonic()
     hits=module.search_retrieval_chunks_fts(query,source_scope='kb',doc_projection_triples=triples,limit=180,require_searchable=True,prioritize_query_terms=mode=='literal_facets',query_facet_ranking=mode=='literal_facets',conn=capture)
     times.append(round((time.monotonic()-t)*1000,2))
    entry={'ms':times,'median_ms':statistics.median(times),'ids':[h['chunk_id'] for h in hits]}
    if query==QUERIES[0]:entry['plan']=c.execute('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+capture.sql,capture.params).fetchone()['QUERY PLAN']
    provider = before_stack if name=='before' else stack
    with patch.object(provider,'search_retrieval_chunks_fts',module.search_retrieval_chunks_fts):
     t=time.monotonic();group=provider._grouped_lexical_candidates(query,scope=scope,candidate_limit=180,require_searchable=True,prioritize_query_terms=mode=='literal_facets',query_facet_ranking=mode=='literal_facets',query_facet_doc_ids=[],conn=c,deadline_monotonic=None)
     entry['grouped_ms']=round((time.monotonic()-t)*1000,2);entry['grouped_ids']=[h['chunk_id'] for h in group]
    result[name]=entry
   for key in ('ids','grouped_ids'):
    result['lost_'+key]=sorted(set(result['before'][key][:12])-set(result['after'][key]))
    result['top12_same_'+key]=result['before'][key][:12]==result['after'][key][:12]
   results.append(result);print(mode,query,result['before']['median_ms'],result['after']['median_ms'],result['lost_ids'],result['lost_grouped_ids'],flush=True)
Path('tasks/platform-capability/lexical-generic-term-scoring/comparison.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
