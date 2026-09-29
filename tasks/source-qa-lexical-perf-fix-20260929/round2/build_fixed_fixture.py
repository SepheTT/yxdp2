"""Offline: old PR HEAD computes expected fusion from the fixed 20 lexical lists
and this round's captured semantic lists. No retrieval or models are invoked.
"""
import backend.tests
from pathlib import Path
import json,subprocess,types,time,gzip
from unittest.mock import patch
root=Path(__file__).resolve().parents[3];p=root/'tasks/source-qa-lexical-perf-fix-20260929';r=p/'round2'
old=types.ModuleType('baseline_stack')
source=subprocess.check_output(['git','show','703e902c:backend/app/retrieval/pg_qdrant_stack.py'],text=True)
exec(compile(source,'<703e902c-serial>','exec'),old.__dict__)
fixed=[json.loads(x)for x in (p/'21-equivalence-final.jsonl').read_text().splitlines()]
live=[json.loads(x)for x in (r/'gateway-20.jsonl').read_text().splitlines()]
metadata={row['chunk_id']:row for row in json.loads((r/'fixed-lexical-metadata.json').read_text())['rows']}
rows=[]
for f,l in zip(fixed,live):
 assert f['turn_id']==l['turn_id']
 lexical=[]
 for row in f['new']['rows']:
  m=metadata[row['chunk_id']]
  assert [m['doc_id'],m['run_id'],m['projection_id']] in f['triples']
  lexical.append({k:m[k]for k in ('chunk_id','doc_id','doc_title','text')}|{'_lexical_score':row['lexical_score']})
 semantic=[{k:h[k]for k in ('chunk_id','doc_id','doc_title','text','_semantic_score')}for h in l['channels']['semantic']]
 with patch.object(old,'_grouped_lexical_candidates',return_value=lexical),patch.object(old,'_grouped_semantic_candidates',return_value=semantic):
  hits=old.search_kb_hybrid(query=f['question'],doc_ids=['d'],doc_projection_triples=[('d','r','p')],top_k=36,query_vector=[1],query_vector_is_authoritative=True,rank_only_fusion=True,deadline_monotonic=time.monotonic()+5,candidate_postprocessor=old.prioritize_candidates)
 rows.append({'number':f['number'],'question':f['question'],'turn_id':f['turn_id'],'lexical':lexical,'semantic':semantic,'expected_ids':[h['chunk_id']for h in hits]})
(root/'backend/tests/fixtures/source_qa_parallel_channels.json.gz').write_bytes(gzip.compress((json.dumps(rows,ensure_ascii=False,separators=(',',':'))+'\n').encode(),mtime=0))
print('fixed fixture',len(rows),'x 180 lexical / semantic; serial baseline 703e902c')
