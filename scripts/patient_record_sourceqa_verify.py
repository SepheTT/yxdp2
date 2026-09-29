"""Claude-only live isolation probe. No model calls; temporary void is rolled back.

Requires two completed patient QA runs bound to different versions and another
real test user. Reports identifiers/counts only, never text or credentials.
"""
import argparse
import json
import time
from app.core.database import get_conn,fetch_one,execute
from app.core.config import get_settings
from app.services import patient_record_sourceqa_index as index
from app.services.document_retrieval_gateway import AuthorizationContext,RequestedScope,search
from app.retrieval import pg_fts,vector_qdrant


def auth(context):
    return AuthorizationContext(kind='patient_record',actor_user_id=context['user_id'],
        session_id=context['session_id'],patient_record_context=context)


def denied(fn):
    from fastapi import HTTPException
    try:fn()
    except (ValueError,HTTPException):return
    raise AssertionError('unauthorized patient scope was admitted')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id',required=True)
    parser.add_argument('--other-run-id',required=True)
    parser.add_argument('--other-user-id',required=True)
    args=parser.parse_args();checks=[]
    with get_conn() as conn:
        def context(run):
            row=fetch_one(conn,'SELECT context_json FROM patient_record_qa_runs WHERE qa_run_id=%s',(run,))
            if not row:raise ValueError('QA_RUN_REQUIRED')
            return json.loads(row['context_json'])
        c=context(args.run_id);other=context(args.other_run_id)
        assert c['version_id']!=other['version_id']
        index.load_user(conn,args.other_user_id)
        assert args.other_user_id!=c['user_id']
        requested=RequestedScope(requested_doc_ids=(c['document_id'],))
        _,version,run=index.authorize(conn,auth(c),requested)
        index.require_index(conn,c)
        # The seed vector is already stored: no embedding/model invocation.
        settings=get_settings();triples=[(c['document_id'],c['parse_run_id'],index.projection(c))]
        code,data=vector_qdrant._qdrant_request('POST',
            f"{settings.qdrant_url.rstrip('/')}/collections/{settings.qdrant_collection}/points/scroll",
            {'limit':1,'with_vector':True,'with_payload':True,'filter':{'must':[
                {'key':key,'match':{'value':value}} for key,value in
                [('source_scope','patient_record'),('doc_id',c['document_id']),('run_id',c['parse_run_id']),('projection_id',index.projection(c))]]}})
        assert code==200
        point=data['result']['points'][0];seed=point['payload'];vector=point['vector']
        original=index.page_units(conn,c,version,run,seed['page_no'])
        query=next(u['text'] for u in original if u['chunk_id']==seed['chunk_id'])[:80]
        patient=search(conn,query=query,authorization_context=auth(c),requested_scope=requested,
                       query_vector=vector,semantic_enabled=True,deadline_monotonic=time.monotonic()+30)
        assert patient.candidates and all(u['doc_id']==c['document_id'] for u in patient.candidates)
        checks.append('bound_version_positive')
        for scope in ['kb','case','document_source']:
            hits=pg_fts.search_retrieval_chunks_fts(query,source_scope=scope,conn=conn,
                **({'doc_projection_triples':triples} if scope=='kb' else {'run_id':c['parse_run_id']}))
            assert not hits
        checks.append('fts_other_scopes_empty')
        hits=vector_qdrant.search_semantic_remote(query=query,source_scope='kb',doc_projection_triples=triples,
            query_vector=vector,query_vector_is_authoritative=True,deadline_monotonic=time.monotonic()+30)
        assert not hits;checks.append('qdrant_kb_scope_empty')
        for request in [requested,RequestedScope(all_readable=True)]:
            kb=search(conn,query=query,authorization_context=AuthorizationContext(kind='user_chat',actor_user_id=c['user_id']),
                      requested_scope=request,query_vector=vector,semantic_enabled=True,deadline_monotonic=time.monotonic()+30)
            assert all(u.get('source_scope')!='patient_record' and u.get('doc_id')!=c['document_id'] for u in kb.candidates)
        checks.append('kb_explicit_and_global_empty_for_patient')
        denied(lambda:index.authorize(conn,auth(other),requested));checks.append('other_encounter_version_denied')
        forged={**c,'user_id':args.other_user_id}
        denied(lambda:index.authorize(conn,auth(forged),requested));checks.append('other_user_denied')
        # No commit. A fresh independent transaction/DB check must confirm restored state.
        execute(conn,"UPDATE encounter_versions SET status='voided' WHERE version_id=%s",(c['version_id'],))
        denied(lambda:search(conn,query=query,authorization_context=auth(c),requested_scope=requested,
                            semantic_enabled=False,deadline_monotonic=time.monotonic()+30))
        checks.append('void_denied');conn.rollback()
    with get_conn() as conn:
        assert fetch_one(conn,'SELECT status FROM encounter_versions WHERE version_id=%s',(c['version_id'],))['status']=='active'
    print(json.dumps({'passed':checks,'count':len(checks),'void_rolled_back':True},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
