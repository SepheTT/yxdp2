"""Read-only fixed-version replay of document selection and literal unit ordering."""
import ast, json, subprocess
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
from app.services import document_retrieval_gateway as gateway
from app.services.document_version_scope_service import CanonicalDocumentScope
OUT=Path(__file__).resolve().parent
live=json.loads((OUT/'Q05-live.json').read_text())
with psycopg.connect(get_settings().pg_dsn,row_factory=dict_row,options='-c default_transaction_read_only=on') as conn:
    documents=next(t['result_json']['publication_result']['publication']['documents']
        for t in live['tools'] if (t['result_json'].get('publication_result') or {}).get('publication',{}).get('documents'))
    scopes=tuple(CanonicalDocumentScope(d['document_id'],d['parse_run_id'],d['projection_id']) for d in documents)
    resolved=gateway.ResolvedRetrievalScope(authorization_scope_hash='fixed-replay',authorization_kind='agent_run',actor_user_id=None,
        canonical_scopes=scopes,approved_derived_scopes=(),seed_scopes=(),document_source_scopes=(),denied_requested_ids=(),denied_source_run_ids=(),_seal=gateway._RESOLVED_SCOPE_SEAL)
    source=subprocess.check_output(['git','show','HEAD:backend/app/services/document_retrieval_gateway.py'],text=True)
    definition=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='discover_canonical_documents_literal')
    namespace=dict(gateway.__dict__)
    exec(compile(ast.Module(body=[definition],type_ignores=[]),'<HEAD selector>','exec'),namespace)
    args=dict(resolved_scope=resolved,exact_scopes=scopes,literal_keyword='疗程',limit=8)
    old=namespace['discover_canonical_documents_literal'](conn,**args)
    query_state=live['tools'][0]['result_json']['_host_state'];preferred=query_state['discovered_document_ids']
    new=gateway.discover_canonical_documents_literal(conn,**args,ranking_query=live['question'],preferred_doc_ids=preferred)
    target='8c4b806d-c7d6-475c-980a-fa3ef428ed4d';target_scope=next(s for s in scopes if s.doc_id==target)
    rank_sql,params=gateway._literal_relevance_rank(live['question'])
    units=conn.execute('SELECT c.kb_chunk_id,c.chunk_order,c.page_no,c.evidence_text,c.evidence_text_hash,'+rank_sql+''' AS relevance FROM kb_chunks c WHERE c.doc_id=%s AND c.parse_run_id=%s AND c.projection_id=%s AND POSITION(%s IN c.evidence_text)>0 ORDER BY relevance DESC,c.page_no,c.child_order_in_parent,c.kb_chunk_id''',(*params,target,target_scope.active_parse_run_id,target_scope.active_projection_id,'疗程')).fetchall()
    original=conn.execute('SELECT kb_chunk_id,doc_id,parse_run_id,projection_id,chunk_order,page_no,evidence_text,evidence_text_hash FROM kb_chunks WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s AND chunk_order=ANY(%s)',(target,target_scope.active_parse_run_id,target_scope.active_projection_id,[49,50,52,53,54,55])).fetchall()
    read_units=[]
    for t in live['tools']:
        read_units.extend((t['result_json'].get('_host_state') or {}).get('read_units') or [])
    hashes={u.get('evidence_text_hash') for u in read_units}
    for r in original:r['actually_read']=r['evidence_text_hash'] in hashes
    result={'read_only':conn.execute('SHOW default_transaction_read_only').fetchone()['default_transaction_read_only'],
        'eligible':len(scopes),'old':old,'new':new,'query_preferred':preferred,'target':target,'literal_unit_rank':units,'target_original_units':original}
    (OUT/'fixed-version-replay.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str))
    print('fixed replay documents',len(scopes),'old target scanned',target in [r['doc_id'] for r in old],'new target scanned',target in [r['doc_id'] for r in new])
    print('literal units (order,page,score)',[(u['chunk_order'],u['page_no'],u['relevance']) for u in units])
    print('target original actually read',[(u['chunk_order'],u['actually_read']) for u in original])
