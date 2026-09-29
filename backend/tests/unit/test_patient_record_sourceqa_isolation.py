"""Written before implementation. No database, embedding or model connections."""
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope


class Isolation(unittest.TestCase):
    def auth(self, **kw):
        return AuthorizationContext(kind='patient_record', actor_user_id='u', session_id='s',
                                    patient_record_context={**self.context, **kw})

    def setUp(self):
        self.context = dict(user_id='u', session_id='s', qa_run_id='qa', binding_id='b',
            encounter_id='e', version_id='v', revision=1, version_revision=1,
            document_id='d', parse_run_id='p', page_manifest='m', file_sha256='sha')

    def test_scope_requires_persisted_same_session_encounter_version(self):
        from app.services import patient_record_sourceqa_index as index
        with patch.object(index, 'load_user', return_value=SimpleNamespace(user_id='u')), \
             patch('app.services.patient_record_chat.start_context', return_value=(self.context, {'status':'active'}, {})):
            index.authorize(None, self.auth(), RequestedScope(requested_doc_ids=('d',)))
            for field, value in [('encounter_id','other'), ('version_id','other'), ('user_id','other'),
                                 ('parse_run_id','other'), ('revision',2), ('page_manifest','changed')]:
                with self.subTest(field=field), self.assertRaises(ValueError):
                    index.authorize(None, self.auth(**{field:value}), RequestedScope(requested_doc_ids=('d',)))
            for scope in [RequestedScope(all_readable=True), RequestedScope(requested_doc_ids=('other',)),
                          RequestedScope(requested_doc_ids=('d',),folder_ids=('f',)),
                          RequestedScope(document_source_run_ids=('p',))]:
                with self.subTest(scope=scope), self.assertRaises(ValueError):
                    index.authorize(None,self.auth(),scope)

    def test_other_user_and_void_are_rejected_by_live_patient_acl(self):
        from app.services import patient_record_sourceqa_index as index
        from fastapi import HTTPException
        for reason in ['PATIENT_RECORD_CHAT_NOT_FOUND','PATIENT_RECORD_VERSION_VOIDED']:
            with patch.object(index,'load_user',return_value=SimpleNamespace(user_id='u')), \
                 patch('app.services.patient_record_chat.start_context',side_effect=HTTPException(404,reason)), \
                 self.assertRaises(HTTPException):
                index.authorize(None,self.auth(),RequestedScope(requested_doc_ids=('d',)))

    def test_kb_sourceqa_and_global_never_use_patient_gateway(self):
        from app.services.document_dual_layer_rag_service import retrieve_dual_layer_candidates
        from app.services import patient_record_sourceqa_index as index
        with patch.object(index,'search',side_effect=AssertionError('patient scope leaked')):
            # KB/source-QA follow their existing gateway even when passed a guessed patient doc id.
            with patch('app.services.document_dual_layer_rag_service.search_documents',side_effect=ValueError('KB ACL denied')) as kb:
                with self.assertRaisesRegex(ValueError,'KB ACL denied'):
                    retrieve_dual_layer_candidates(None,query='secret',scope={'ordinary_kb_doc_ids':['d']},
                        authorization_context=AuthorizationContext(kind='user_chat',actor_user_id='u'))
                self.assertEqual(kb.call_args.kwargs['requested_scope'].requested_doc_ids,('d',))
            for kind in ['user_chat','admin_diagnostic']:
                with self.assertRaises(ValueError):
                    index.authorize(None,AuthorizationContext(kind=kind,actor_user_id='u'),RequestedScope(all_readable=True))

    def test_pg_filters_kb_global_and_exact_patient_scope(self):
        from app.retrieval import pg_fts as pg
        conn=MagicMock(); cur=conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value=[]
        with patch.object(pg,'pg_available',return_value=True),patch.object(pg,'_table_name',return_value='retrieval_chunks'):
            pg.search_retrieval_chunks_fts('secret',source_scope='kb',doc_projection_triples=[('d','p','projection')],conn=conn)
            sql,args=cur.execute.call_args.args
            self.assertIn('source_scope = %s',sql);self.assertIn('kb',args)
            cur.reset_mock()
            self.assertEqual(pg.search_retrieval_chunks_fts('secret',source_scope='patient_record',conn=conn),[])
            cur.execute.assert_not_called()
            pg.search_retrieval_chunks_fts('secret',source_scope='patient_record',
                doc_projection_triples=[('d','p','projection')],require_searchable=True,conn=conn)
            sql,args=cur.execute.call_args.args
            for clause in ['source_scope = %s','doc_id = %s','run_id = %s','projection_id = %s']:
                self.assertIn(clause,sql)
            for value in ['patient_record','d','p','projection']:self.assertIn(value,args)

    def test_qdrant_never_unscoped_and_kb_filter_unchanged(self):
        from app.retrieval import vector_qdrant as vector
        settings=SimpleNamespace(vector_backend='qdrant',qdrant_url='http://test.invalid',qdrant_collection='isolated',embedding_dim=1)
        with patch.object(vector,'get_settings',return_value=settings), \
             patch.object(vector,'_qdrant_request',return_value=(200,{'result':[]})) as request:
            import time
            options=dict(query='secret',query_vector=[1.],query_vector_is_authoritative=True,deadline_monotonic=time.monotonic()+30)
            self.assertEqual(vector.search_semantic_remote(source_scope='patient_record',**options),[])
            request.assert_not_called()
            for scope in ['kb','patient_record']:
                vector.search_semantic_remote(source_scope=scope,doc_projection_triples=[('d','p','projection')],**options)
                filters=request.call_args.args[2]['filter']['must']
                self.assertIn({'key':'source_scope','match':{'value':scope}},filters)
                if scope=='patient_record':
                    for key,value in [('doc_id','d'),('run_id','p'),('projection_id','projection')]:
                        self.assertIn({'key':key,'match':{'value':value}},filters)


if __name__=='__main__':unittest.main()


class LiveRules(unittest.TestCase):
    """Exercise real patient access/binding functions, replacing only SQL I/O."""
    def test_owner_profile_void_merge_and_version_rules(self):
        import json
        from app.services import patient_record_sourceqa_index as index
        from app.services import patient_record_chat as chat, patient_record_access as access
        from app.services import patient_record_versions as versions
        from fastapi import HTTPException
        c=dict(user_id='u',session_id='s',qa_run_id='q',binding_id='b',encounter_id='e',version_id='v',
            revision=1,version_revision=1,document_id='d',parse_run_id='p',page_manifest='m',file_sha256='sha')
        actor=dict(user_id='u',role='member',display_name='fixture',access_profile='standard',is_active=True)
        version=dict(version_id='v',encounter_id='e',document_id='d',parse_run_id='p',file_id='f',file_sha256='sha',uploaded_by='u',revision=1,status='active')
        bound=dict(binding_id='b',encounter_id='e',version_id='v',revision=1,is_bound=True)
        merges={}
        def sql(_conn,query,args):
            if 'FROM users' in query:return actor
            if 'FROM chat_sessions' in query:return {'session_id':'s','user_id':'u','session_type':'patient_record'}
            if 'FROM chat_patient_record_bindings' in query:return bound
            if 'FROM encounter_versions' in query:return version
            if 'FROM encounters' in query:return {'encounter_id':args[0],'uploaded_by':'u'}
            if 'FROM patient_record_qa_runs' in query:return {'context_json':json.dumps(c)}
            if 'FROM encounter_merges' in query:return {'target_encounter_id':merges[args[0]]} if args[0] in merges else None
            raise AssertionError(query)
        auth=AuthorizationContext(kind='patient_record',actor_user_id='u',session_id='s',patient_record_context=c)
        scope=RequestedScope(requested_doc_ids=('d',))
        with ExitStack() as stack:
            for module in [index,chat,access,versions]:stack.enter_context(patch.object(module,'fetch_one',side_effect=sql))
            stack.enter_context(patch.object(chat.processing,'bound_run',return_value={'parse_run_id':'p'}))
            stack.enter_context(patch.object(chat,'page_manifest',return_value='m'))
            self.assertEqual(index.authorize(None,auth,scope)[0],c)
            merges['e']='merged'
            self.assertEqual(index.authorize(None,auth,scope)[0]['version_id'],'v')
            for obj,key,value in [(actor,'access_profile','chat_first'),(actor,'is_active',False),
                                  (version,'uploaded_by','other'),(version,'status','voided'),
                                  (version,'version_id','v2'),(bound,'revision',2)]:
                old=obj[key];obj[key]=value
                with self.subTest(key=key,value=value),self.assertRaises((ValueError,HTTPException)):
                    index.authorize(None,auth,scope)
                obj[key]=old
            # Another user's active identity still cannot use this owner's session.
            actor['user_id']='other'
            other={**c,'user_id':'other'}
            with self.assertRaises(HTTPException):
                index.authorize(None,AuthorizationContext(kind='patient_record',actor_user_id='other',session_id='s',patient_record_context=other),scope)
