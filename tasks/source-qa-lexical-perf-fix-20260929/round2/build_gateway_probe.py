from pathlib import Path
import json
root=Path(__file__).resolve().parents[3];task=root/'tasks/source-qa-lexical-perf-fix-20260929';out=task/'round2'
s=(task/'semantic_gateway_live.py').read_text()
s=s.replace('from app.services import document_retrieval_gateway as gw','from app.services import document_retrieval_gateway as gw\nfrom app.retrieval import pg_qdrant_stack as stack\nimport jieba,threading\noriginal_lexical=stack._grouped_lexical_candidates\noriginal_semantic=stack._grouped_semantic_candidates\nchannel_data={}\ndef lexical(*a,**k):\n hits=original_lexical(*a,**k);channel_data["lexical"]=hits;return hits\ndef semantic(*a,**k):\n hits=original_semantic(*a,**k);channel_data["semantic"]=hits;return hits\nstack._grouped_lexical_candidates=lexical\nstack._grouped_semantic_candidates=semantic')
s=s.replace("item={'number':number,'turn_id':turn_id}","channel_data={}\n item={'number':number,'turn_id':turn_id,'jieba_initialized_before':jieba.dt.initialized}")
s=s.replace('   if number==1:\n','   if True:\n')
a=s.index('   else:\n    trace={}');b=s.index("   item['qdrant_requests']",a);s=s[:a]+s[b:]
s=s.replace("    item['mode']='hybrid' if any(float(r.get('_semantic_score') or 0)>0 for r in bundle.candidates) else 'lexical_only'",'''    has_lex=bool(channel_data.get('lexical'));has_sem=bool(channel_data.get('semantic'))
    item['mode']='hybrid' if has_lex and has_sem else 'semantic_only' if has_sem else 'lexical_only' if has_lex else 'empty'
    item['total_ms']=(time.monotonic()-start)*1000
    item['channels']=channel_data
    item['jieba_initialized_after']=jieba.dt.initialized''')
s=s.replace("   item['qdrant_requests']=requests[-1:] if requests else []","   item['qdrant_requests']=[r for r in requests if r.get('question_number')==number]")
s=s.replace("item={'number':counts['qdrant'],'limit':payload['limit'],'filter':payload.get('filter')}","item={'number':counts['qdrant'],'question_number':number,'limit':payload['limit'],'filter':payload.get('filter')}")
(out/'gateway_live.py').write_text(s)
mods=['app.retrieval.pg_fts','app.retrieval.vector_qdrant','app.retrieval.pg_qdrant_stack','app.services.document_retrieval_gateway']
patches=[(m,(root/'backend'/Path(*m.split('.'))).with_suffix('.py').read_text())for m in mods]
ids=[json.loads(x)['turn_id']for x in (task/'21-equivalence-final.jsonl').read_text().splitlines()]
(out/'gateway_live_payload.py').write_text('PATCHED_MODULES='+repr(patches)+'\nTURN_IDS='+repr(ids)+'\n'+s)
