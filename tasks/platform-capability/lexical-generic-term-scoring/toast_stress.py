"""Same 300-document corpus, with repeated vector positions for TOAST stress.

This is synthetic index-context stress, not a copy of middle-machine data.
The original real text/title/lexemes and exact version scopes are unchanged.
"""
import argparse,importlib.util,json,os,time
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from app.retrieval import pg_fts
from benchmark import QUERIES,Capture
DSN=os.environ['TEST_PG_DSN'];assert DSN.endswith('_test')
parser=argparse.ArgumentParser()
parser.add_argument('--reuse',action='store_true',help='Read the already populated test table')
parser.add_argument('--output',default='tasks/platform-capability/lexical-generic-term-scoring/toast-stress.json')
args=parser.parse_args()
spec=importlib.util.spec_from_file_location('before','/tmp/lexical_generic_before.py');before=importlib.util.module_from_spec(spec);spec.loader.exec_module(before)
with psycopg.connect(DSN,row_factory=dict_row) as c:
 if args.reuse:
  c.execute('SET TRANSACTION READ ONLY')
 else:
  c.execute('CREATE TABLE toast_lexical (LIKE retrieval_chunks INCLUDING ALL)')
  c.execute('INSERT INTO toast_lexical SELECT * FROM retrieval_chunks')
  c.execute('UPDATE toast_lexical SET chunk_tsv=chunk_tsv || chunk_tsv || chunk_tsv || chunk_tsv || chunk_tsv')
  c.execute('ANALYZE toast_lexical')
  c.commit()
 triples=[tuple(r.values()) for r in c.execute('select distinct doc_id,run_id,projection_id from toast_lexical order by doc_id')]
 results=[]
 for name,module in [('before',before),('after',pg_fts)]:
  module._table_name=lambda:'toast_lexical'
  capture=Capture(c);times=[]
  for i in range(3):
   t=time.monotonic();h=module.search_retrieval_chunks_fts(QUERIES[0],source_scope='kb',doc_projection_triples=triples,limit=180,require_searchable=True,conn=capture)
   times.append(round((time.monotonic()-t)*1000,2))
  plan=c.execute('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+capture.sql,capture.params).fetchone()['QUERY PLAN']
  results.append({'version':name,'ms':times,'ids':[x['chunk_id'] for x in h],'plan':plan})
  print(name,times,flush=True)
 Path(args.output).write_text(json.dumps(results,ensure_ascii=False,indent=2))
