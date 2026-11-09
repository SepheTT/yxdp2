"""Read-only local acceptance: exact pointer, lexical count and Qdrant count."""
import json
import logging
from pathlib import Path
from urllib.parse import urlsplit
logging.disable(logging.CRITICAL)
from app.core.config import _load_env_file,get_settings
canonical=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
_load_env_file(canonical/'.env');_load_env_file(canonical/'backend/.env')
s=get_settings()
assert all(urlsplit(url).hostname in {'127.0.0.1','localhost','::1'} for url in (s.pg_dsn,s.qdrant_url))
from app.core.database import get_conn,fetch_all,fetch_one
from app.services import patient_record_sourceqa_index as index
from app.services.patient_record_sourceqa_jobs import failure
from app.retrieval.vector_qdrant import _qdrant_request
root=Path('tasks/record-index-retry-20261110')
ids=[r['version_id'] for r in json.loads((root/'baseline.json').read_text())]
with get_conn() as c:
    c.execute('SET TRANSACTION READ ONLY')
    rows=fetch_all(c,'SELECT version_id,status,attempts,error_code,chunk_count,projection_id,collection_name FROM patient_record_sourceqa_indexes WHERE version_id=ANY(%s) ORDER BY version_id',(ids,))
    for row in rows:
        if row['status']!='complete':continue
        try:
            version=fetch_one(c,'SELECT * FROM encounter_versions WHERE version_id=%s',(row['version_id'],))
            context,_=index.index_context(c,version)
            index.require_index(c,context)
            row['current_pointer_valid']=True
            row['lexical_count']=fetch_one(c,"""SELECT count(*) AS n FROM retrieval_chunks
                WHERE source_scope='patient_record' AND doc_id=%s AND run_id=%s AND projection_id=%s
                AND lifecycle_status='active' AND is_searchable=true""",(context['document_id'],context['parse_run_id'],row['projection_id']))['n']
            must=[dict(key=k,match=dict(value=v)) for k,v in dict(source_scope='patient_record',doc_id=context['document_id'],run_id=context['parse_run_id'],projection_id=row['projection_id'],lifecycle_status='active',is_searchable=True).items()]
            code,data=_qdrant_request('POST',s.qdrant_url.rstrip('/')+'/collections/'+row['collection_name']+'/points/count',dict(filter=dict(must=must),exact=True))
            row['qdrant_http_status']=code
            row['vector_count']=(data.get('result') or {}).get('count')
            row['counts_match']=row['lexical_count']==row['vector_count']==row['chunk_count']
        except Exception as exc:
            row['validation_error']=failure(exc)[0]
    c.rollback()
result=dict(rows=rows,complete=sum(r['status']=='complete' for r in rows),failed=sum(r['status']=='failed' for r in rows),pending=sum(r['status']=='pending' for r in rows),running=sum(r['status']=='running' for r in rows))
(root/'local-final.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result))
