"""Read only: metadata/count/scroll and ONE search. No models or writes."""
import json,time,collections
from app.core.config import get_settings
from app.core.database import get_conn,fetch_all
from app.retrieval.vector_qdrant import _qdrant_request
s=get_settings();base=s.qdrant_url.rstrip('/');url=base+'/collections/'+s.qdrant_collection
calls=[]
def read(method,path,payload=None):
 assert method=='GET' or (method=='POST' and path.endswith(('/points/count','/points/scroll','/points/search')))
 start=time.monotonic();code,data=_qdrant_request(method,path,payload,max_retries=1,deadline_monotonic=start+60)
 calls.append({'method':method,'path':path.replace(base,''),'payload':payload,'code':code,'wall_ms':(time.monotonic()-start)*1000,'server_seconds':data.get('time'),'usage':data.get('usage')})
 if code!=200:
  print(json.dumps({'partial':globals().get('out'), 'calls':calls,'error':data},default=str),flush=True)
  raise RuntimeError(code)
 return data
out={'root':read('GET',base+'/'),'collection':read('GET',url)}
with get_conn() as c:
 c.execute('SET TRANSACTION READ ONLY')
 sql='SELECT projection_id,status FROM document_retrieval_projections'
 rows=fetch_all(c,sql);out['sql']=sql
 status={r['projection_id']:r['status'] for r in rows}
 groups={}
 for r in rows:groups.setdefault(r['status'],[]).append(r['projection_id'])
 out['kb_points_by_pg_status']={}
 for state,ids in groups.items():
  data=read('POST',url+'/points/count',{'filter':{'must':[{'key':'source_scope','match':{'value':'kb'}},{'key':'projection_id','match':{'any':ids}}]},'exact':True})
  out['kb_points_by_pg_status'][state]=data['result']['count']
 out['kb_points_total']=read('POST',url+'/points/count',{'filter':{'must':[{'key':'source_scope','match':{'value':'kb'}}]},'exact':True})['result']['count']
 out['kb_points_by_pg_status']['unmapped']=out['kb_points_total']-sum(out['kb_points_by_pg_status'].values())
payload=SEARCH_PAYLOAD
out['filter_count']=read('POST',url+'/points/count',{'filter':payload['filter'],'exact':True})
result=read('POST',url+'/points/search',payload)
out['search']={'time':result.get('time'),'usage':result.get('usage'),'result':result.get('result')}
# Exact-count scans the same payload predicate without vector distance work.
out['calls']=calls
print(json.dumps(out,ensure_ascii=False,default=str))
