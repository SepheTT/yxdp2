"""Real PostgreSQL, independent fixture; no live KB writes or model calls."""
from tests.support import test_env  # noqa: F401
import concurrent.futures
import copy
import json
import os
import unittest
import uuid
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from backend.tests.integration import test_document_identity_pg as identity_fixture
from app.services.document_identity_extractor import snapshot
from app.services.document_identity_service import IdentityError, mutate, view
from app.services.document_source_version_service import mutate_version, filter_default_doc_ids
from app.services.document_version_scope_service import resolve_document_version_scope


class SourceVersionPgTests(unittest.TestCase):
    def setUp(self):
        identity_fixture.IdentityPgTests.setUp(self)
        self.conn.execute('ALTER TABLE kb_documents ADD COLUMN is_searchable boolean DEFAULT true, ADD COLUMN retrieval_tier text DEFAULT \'canonical\', ADD COLUMN index_status text DEFAULT \'success\', ADD COLUMN kb_tier text DEFAULT \'system\', ADD COLUMN department_id text, ADD COLUMN owner_user_id text, ADD COLUMN visibility_scope text DEFAULT \'system\'')
        self.conn.execute("UPDATE kb_documents SET doc_type='guideline',doc_title='示例指南'")
        for d in ('new', 'rival', 'copy'):
            self.conn.execute("INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,active_parse_run_id,active_retrieval_projection_id,active_projection_hash) VALUES (%s,'f','示例指南','guideline','p','r','h')", (d,))
        for d in ('d','new','rival','copy'):
            row=self.conn.execute('SELECT d.*,f.file_sha256 FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id WHERE doc_id=%s',(d,)).fetchone()
            card=dict(source_snapshot=snapshot(row),publisher='同一学会',applicable_departments=['内科'],diseases=['示例病'],product={},sections=[],proposed_changes={'doc_type':'guideline'})
            self.conn.execute("UPDATE kb_documents SET identity_card_json=%s::jsonb,identity_card_state='confirmed' WHERE doc_id=%s",(json.dumps(card),d))
        self.conn.commit()

    tearDown=identity_fixture.IdentityPgTests.tearDown

    def act(self, action, doc='new', target='d', **kw):
        row=view(self.conn,doc)
        revision=view(self.conn,target)['revision'] if target else None
        with self.conn.transaction():
            result=mutate_version(self.conn,doc,action=action,actor='admin',expected_revision=row['revision'],
                operation_id=uuid.uuid4().hex,reason='逐篇核对',target_doc_id=target,target_revision=revision,**kw)
        self.conn.commit()
        return result

    def test_stage_publish_undo_reindex_and_original_file_preserved(self):
        self.act('stage')
        self.assertEqual(filter_default_doc_ids(self.conn,['d','new'])[0],['d'])
        self.act('publish')
        self.assertEqual(view(self.conn,'d')['replaced_by_doc_id'],'new')
        self.assertEqual(view(self.conn,'new')['source_version_state'],'current')
        self.assertEqual(filter_default_doc_ids(self.conn,['d','new'])[0],['new'])
        self.conn.execute("UPDATE kb_documents SET is_searchable=true WHERE doc_id='d'");self.conn.commit()
        self.assertEqual(resolve_document_version_scope(self.conn,['d','new']).canonical_doc_ids,('new',))
        self.assertEqual(resolve_document_version_scope(self.conn,['d'],historical_doc_ids={'d'}).canonical_doc_ids,('d',))
        self.assertEqual(self.conn.execute("SELECT source_file_id FROM kb_documents WHERE doc_id='d'").fetchone()['source_file_id'],'f')
        self.act('undo')
        self.assertEqual(filter_default_doc_ids(self.conn,['d','new'])[0],['d'])
        self.assertIsNone(view(self.conn,'d')['replaced_by_doc_id'])
        self.assertEqual(view(self.conn,'new')['source_version_state'],'staged')

    def test_two_admins_publish_only_expected_current_wins(self):
        self.act('stage');self.act('stage',doc='rival')
        target_revision=view(self.conn,'d')['revision'];self.conn.commit()
        def worker(doc):
            with psycopg.connect(os.environ['TEST_PG_DSN'],row_factory=dict_row) as c:
                c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(self.schema)))
                try:
                    mutate_version(c,doc,action='publish',actor=doc,expected_revision=1,
                        operation_id=doc,reason='checked',target_doc_id='d',target_revision=target_revision)
                    return 'ok'
                except IdentityError as exc:
                    return str(exc)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(worker,['new','rival']))
        self.assertCountEqual(result,['ok','VERSION_TARGET_REVISION_CONFLICT'])
        self.assertEqual(self.conn.execute("SELECT count(*) AS n FROM kb_documents WHERE document_family_key='d' AND source_version_state='current'").fetchone()['n'],1)

    def test_source_drift_failed_publish_and_partial_transaction_roll_back(self):
        self.act('stage')
        with self.assertRaisesRegex(IdentityError,'CONFIRMED_CURRENT_SOURCE_REQUIRED'):
            with self.conn.transaction():
                self.conn.execute("UPDATE kb_documents SET active_projection_hash='changed' WHERE doc_id='new'")
                mutate_version(self.conn,'new',action='publish',actor='a',expected_revision=1,operation_id='fail',reason='checked',target_doc_id='d',target_revision=1)
        self.conn.rollback()
        self.assertEqual(view(self.conn,'d')['source_version_state'],'current')
        with self.assertRaisesRegex(RuntimeError,'abort'):
            with self.conn.transaction():
                mutate_version(self.conn,'new',action='publish',actor='a',expected_revision=1,operation_id='abort',reason='checked',target_doc_id='d',target_revision=1)
                raise RuntimeError('abort')
        self.conn.rollback()
        self.assertEqual(view(self.conn,'d')['source_version_state'],'current')
        self.assertEqual(view(self.conn,'new')['source_version_state'],'staged')

    def test_self_cycle_different_series_and_changed_chain_rejected(self):
        with self.assertRaisesRegex(IdentityError,'SELF_REPLACEMENT'):
            self.act('stage',target='new')
        self.act('stage')
        self.conn.execute("UPDATE kb_documents SET identity_card_json=jsonb_set(identity_card_json,'{publisher}', '\"另一学会\"') WHERE doc_id='new'");self.conn.commit()
        with self.assertRaisesRegex(IdentityError,'INCOMPATIBLE_DOCUMENT_SERIES'):
            self.act('publish')
        self.conn.rollback()
        self.conn.execute("UPDATE kb_documents SET identity_card_json=jsonb_set(identity_card_json,'{publisher}', '\"同一学会\"') WHERE doc_id='new'");self.conn.commit()
        self.act('publish');self.act('stage',doc='rival',target='new');self.act('publish',doc='rival',target='new')
        with self.assertRaisesRegex(IdentityError,'REPLACEMENT_CHAIN_CHANGED'):
            self.act('undo')
        self.conn.rollback()
        with self.assertRaisesRegex(IdentityError,'EXPECTED_CURRENT_REQUIRED'):
            self.act('stage',doc='d',target='rival')

    def test_duplicate_family_exclusion_and_unique_current_guard(self):
        self.act('family',doc='copy')
        self.assertEqual(view(self.conn,'copy')['document_family_key'],'d')
        self.assertTrue(view(self.conn,'copy')['default_retrieval_excluded'])
        self.assertEqual(filter_default_doc_ids(self.conn,['d','copy'])[0],['d'])
        self.assertEqual(filter_default_doc_ids(self.conn,['copy'],historical_doc_ids={'copy'})[0],['copy'])
        with self.assertRaises(psycopg.errors.UniqueViolation):
            with self.conn.transaction():
                self.conn.execute("UPDATE kb_documents SET default_retrieval_excluded=false WHERE doc_id='copy'")
        self.conn.rollback()
        self.act('exclude',doc='new',target=None)
        self.assertEqual(filter_default_doc_ids(self.conn,['new'])[0],[])
        self.act('exclude',doc='new',target=None,enabled=False)
        self.assertEqual(filter_default_doc_ids(self.conn,['new'])[0],['new'])

    def test_idempotent_operation_and_revision_check(self):
        args=dict(action='stage',actor='a',expected_revision=0,operation_id='same',reason='checked',target_doc_id='d',target_revision=0)
        with self.conn.transaction():
            mutate_version(self.conn,'new',**args);mutate_version(self.conn,'new',**args)
        self.conn.commit()
        self.assertEqual(view(self.conn,'new')['revision'],1)
        with self.assertRaisesRegex(IdentityError,'IDENTITY_OPERATION_CONFLICT'):
            with self.conn.transaction():
                mutate_version(self.conn,'new',**{**args,'actor':'b'})
        self.conn.rollback()
        with self.assertRaisesRegex(IdentityError,'IDENTITY_REVISION_CONFLICT'):
            with self.conn.transaction():
                mutate_version(self.conn,'new',**{**args,'operation_id':'stale'})

    def test_pg_authority_filters_pg_qdrant_before_recall_and_delivery(self):
        from unittest.mock import patch
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid
        self.conn.execute("ALTER TABLE kb_documents ADD COLUMN source_channel text DEFAULT 'kb_upload'");self.conn.commit()
        self.act('stage')
        seen=[]
        def lexical(query, **kw):
            seen.append(('pg',kw['doc_projection_triples']))
            return [dict(doc_id='d',chunk_id='c',text='示例指南',_lexical_score=1)]
        def semantic(**kw):
            seen.append(('qdrant',kw['doc_projection_triples']))
            return [dict(doc_id='d',chunk_id='c',text='示例指南',_semantic_score=1)]
        with patch('app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts',side_effect=lexical), patch('app.retrieval.pg_qdrant_stack.search_semantic_remote',side_effect=semantic), patch('app.retrieval.pg_qdrant_stack.enrich_kb_search_hits',side_effect=lambda c,h,**kw:h):
            hits=search_kb_hybrid(query='示例',doc_ids=['d','new'],doc_projection_triples=[('d','p','r'),('new','p','r')],conn=self.conn)
            self.assertEqual([h['doc_id'] for h in hits],['d'])
            self.assertTrue(all(scope == [('d','p','r')] for _,scope in seen))
            def publish_between_recall_and_return(c,h,**kw):
                self.act('publish')
                return h
            with patch('app.retrieval.pg_qdrant_stack.enrich_kb_search_hits',side_effect=publish_between_recall_and_return):
                self.assertEqual(search_kb_hybrid(query='示例',doc_ids=['d','new'],conn=self.conn),[])
            # Host-authorized historical scope keeps the exact original triple.
            seen.clear()
            hits=search_kb_hybrid(query='示例',doc_ids=['d'],doc_projection_triples=[('d','p','r')],conn=self.conn,historical_doc_ids={'d'})
            self.assertEqual([h['doc_id'] for h in hits],['d'])
            self.assertTrue(all(scope == [('d','p','r')] for _,scope in seen))

    def test_graph_scope_and_delivery_use_pg_source_authority(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta
        self.conn.execute("ALTER TABLE kb_documents ADD COLUMN source_channel text DEFAULT 'kb_upload'");self.conn.commit()
        self.act('stage')
        seen=[]
        def activate(conn, **kw):
            seen.append(kw['resolved_scope'].canonical_doc_ids)
            return [SimpleNamespace()], "ok"
        def passage(conn, **kw):
            seen.append(kw['resolved_scope'].canonical_doc_ids)
            return [dict(doc_id='d',chunk_id='c',text='示例指南')]
        with patch('app.retrieval.pg_qdrant_stack.search_kb_hybrid',return_value=[]), patch('app.retrieval.linearrag.medical_ner.extract_entities',return_value=[]), patch('app.retrieval.linearrag.query_router.should_use_linearrag',return_value=SimpleNamespace(use_linearrag=True,reason='test')), patch('app.retrieval.linearrag.entity_activation.activate_entities',side_effect=activate), patch('app.retrieval.linearrag.passage_retrieval.retrieve_passages',side_effect=passage), patch('app.retrieval.pg_qdrant_stack.enrich_kb_search_hits',side_effect=lambda c,h,**kw:h):
            hits,meta=search_kb_linearrag_with_meta(query='示例',doc_ids=['d','new'],conn=self.conn)
            self.assertTrue(seen,meta)
            self.assertTrue(all(scope == ('d',) for scope in seen))
            self.assertEqual([h['doc_id'] for h in hits],['d'])

    def test_batch_precheck_is_atomic_does_not_confirm_and_preserves_uncertainties(self):
        from unittest.mock import patch
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_db, get_current_user
        from app.api.v1.library import router
        from app.schemas.auth import CurrentUser
        for doc in ('d','new'):
            with self.conn.transaction():
                mutate(self.conn,doc,action='extract',actor='admin',expected_revision=0,operation_id='extract-'+doc)
        self.conn.commit()
        before={d:view(self.conn,d) for d in ('d','new')};self.conn.commit()
        app=FastAPI();app.include_router(router)
        app.dependency_overrides[get_current_user]=lambda:CurrentUser('admin','admin','Admin','debug')
        app.dependency_overrides[get_db]=lambda:self.conn
        client=TestClient(app)
        payload={'reviewer_kind':'claude_delegate','items':[dict(file_id=d,expected_revision=1,operation_id='pre-'+d,reason='逐篇代核',uncertainties=['年份待核实']) for d in ('d','new')]}
        with patch('app.api.v1.library.get_file_or_raise',side_effect=lambda c,**kw:{'doc_id':kw['file_id']}):
            payload['items'][1]['expected_revision']=0
            self.assertEqual(client.post('/library/identity/precheck-batch',json=payload).status_code,409)
            self.assertEqual(view(self.conn,'d')['revision'],1)
            self.assertFalse(any(e['action']=='precheck' for e in view(self.conn,'d')['events']))
            self.conn.commit()
            payload['items'][1]['expected_revision']=1
            result=client.post('/library/identity/precheck-batch',json=payload)
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json()['data']['confirmed'],0)
            self.conn.commit()
            for doc in ('d','new'):
                after=view(self.conn,doc)
                self.assertEqual(after['card'],before[doc]['card'])
                self.assertEqual(after['confirmed_by'],before[doc]['confirmed_by'])
                self.assertEqual(after['formal'],before[doc]['formal'])
                self.assertEqual(after['draft']['precheck']['reviewer_kind'],'claude_delegate')
                self.assertEqual(after['draft']['precheck']['uncertainties'],['年份待核实'])
            self.assertEqual(client.post('/library/identity/precheck-batch',json=payload).status_code,200)
            self.assertEqual(view(self.conn,'d')['revision'],2)

    def test_gateway_persisted_history_is_narrow_acl_checked_and_model_cannot_opt_in(self):
        from unittest.mock import patch
        from app.services.document_retrieval_gateway import (resolve_retrieval_scope, AuthorizationContext, RequestedScope, open_canonical_children, DocumentRetrievalGatewayError)
        self.conn.execute('''ALTER TABLE files ADD COLUMN lifecycle_status text DEFAULT 'active';
            ALTER TABLE kb_documents ADD COLUMN lifecycle_identity text, ADD COLUMN lifecycle_hash text;
            CREATE TABLE users(user_id text PRIMARY KEY,role text,is_active boolean,department text);
            INSERT INTO users VALUES ('admin','admin',true,NULL),('viewer','member',true,NULL);
            CREATE TABLE chat_sessions(session_id text PRIMARY KEY,user_id text,document_context_json text);''')
        self.conn.commit();self.act('stage');self.act('publish')
        ctx=AuthorizationContext(kind='user_chat',actor_user_id='admin')
        implicit=resolve_retrieval_scope(self.conn,ctx,RequestedScope(all_readable=True))
        self.assertNotIn('d',implicit.doc_ids)
        model_explicit=resolve_retrieval_scope(self.conn,ctx,RequestedScope(requested_doc_ids=('d',)))
        self.assertEqual(model_explicit.doc_ids,())
        binding=dict(context_type='document_source_qa',source_owner_type='library_document',source_kind='canonical',
            document_id='d',source_document_id='d',parse_run_id='p',retrieval_projection_id='r',source_file_id='f',library_file_id='f')
        self.conn.execute('INSERT INTO chat_sessions VALUES (%s,%s,%s)',('history','admin',json.dumps(binding)))
        historical=resolve_retrieval_scope(self.conn,AuthorizationContext(kind='user_chat',actor_user_id='admin',session_id='history'),RequestedScope(all_readable=True,requested_doc_ids=('new','d')))
        self.assertEqual(historical.doc_ids,('d',))
        self.assertEqual(historical._historical_doc_ids,{'d'})
        # Revoked resource visibility wins over persisted history permission.
        with patch('app.services.document_retrieval_gateway.resolve_readable_doc_ids',return_value=['new']):
            revoked=resolve_retrieval_scope(self.conn,AuthorizationContext(kind='user_chat',actor_user_id='admin',session_id='history'),RequestedScope(requested_doc_ids=('d',)))
            self.assertEqual(revoked.doc_ids,())
        with self.assertRaisesRegex(DocumentRetrievalGatewayError,'persisted_session_actor_mismatch'):
            resolve_retrieval_scope(self.conn,AuthorizationContext(kind='user_chat',actor_user_id='viewer',session_id='history'),RequestedScope(requested_doc_ids=('d',)))
        # A scope frozen before replacement is rejected by the reader; it never swaps to new.
        self.act('undo')
        old=resolve_retrieval_scope(self.conn,ctx,RequestedScope(requested_doc_ids=('d',)))
        self.act('publish')
        with self.assertRaisesRegex(DocumentRetrievalGatewayError,'original_source_changed'):
            open_canonical_children(self.conn,resolved_scope=old,exact_scope=old.canonical_scopes[0],chunk_ids=['c'])

    def test_drug_product_compatibility_and_sections_and_index_are_publish_gates(self):
        product=dict(generic_name='示例片',dosage_form='片',specifications=['5mg'],manufacturer='甲厂',marketing_authorization_holder=None,ingredient_qualifier=None)
        for doc in ('d','new'):
            card=view(self.conn,doc)['card'];card['product']=product
            card['sections']=[dict(section_name=n,state='ready',fragments=[{'chunk_id':'c'}]) for n in ('用法用量','儿童用药','禁忌')]
            self.conn.execute("UPDATE kb_documents SET doc_type='drug_label',identity_card_json=%s::jsonb WHERE doc_id=%s",(json.dumps(card),doc))
        self.conn.commit();self.act('stage')
        self.conn.execute("UPDATE kb_documents SET identity_card_json=jsonb_set(identity_card_json,'{product,manufacturer}', '\"乙厂\"') WHERE doc_id='new'");self.conn.commit()
        with self.assertRaisesRegex(IdentityError,'INCOMPATIBLE_PRODUCT_SERIES'):
            self.act('publish')
        self.conn.rollback()
        self.conn.execute("UPDATE kb_documents SET identity_card_json=jsonb_set(identity_card_json,'{product,manufacturer}', '\"甲厂\"'),is_searchable=false WHERE doc_id='new'");self.conn.commit()
        with self.assertRaisesRegex(IdentityError,'SOURCE_INDEX_NOT_READY'):
            self.act('publish')
        self.conn.rollback()
        self.conn.execute("UPDATE kb_documents SET is_searchable=true,identity_card_json=jsonb_set(identity_card_json,'{sections,0,state}', '\"unlocatable\"') WHERE doc_id='new'");self.conn.commit()
        with self.assertRaisesRegex(IdentityError,'LABEL_SECTIONS_NOT_READY'):
            self.act('publish')
        self.conn.rollback()
        self.conn.execute("UPDATE kb_documents SET identity_card_json=jsonb_set(identity_card_json,'{sections,0,state}', '\"ready\"') WHERE doc_id='new'");self.conn.commit()
        self.act('publish')
        self.assertEqual(view(self.conn,'d')['source_version_state'],'superseded')


    def test_replacement_cannot_cross_system_department_personal_scope(self):
        self.conn.execute("UPDATE kb_documents SET kb_tier='personal',owner_user_id='admin' WHERE doc_id='new'");self.conn.commit()
        with self.assertRaisesRegex(IdentityError,'INCOMPATIBLE_SOURCE_ACCESS_SCOPE'):
            self.act('stage')
        self.conn.rollback()
        self.conn.execute("UPDATE kb_documents SET kb_tier='system' WHERE doc_id='new'");self.conn.commit()
        self.act('stage')
        self.conn.execute("UPDATE kb_documents SET kb_tier='department',department_id='cardiology' WHERE doc_id='new'");self.conn.commit()
        with self.assertRaisesRegex(IdentityError,'INCOMPATIBLE_SOURCE_ACCESS_SCOPE'):
            self.act('publish')
        self.conn.rollback()
        self.assertEqual(view(self.conn,'d')['source_version_state'],'current')

    def test_seed_without_file_has_admin_draft_precheck_and_exclusion_without_fake_file(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_db, get_current_user
        from app.api.v1.library import router
        from app.schemas.auth import CurrentUser
        self.conn.execute("INSERT INTO kb_documents(doc_id,doc_title,doc_type) VALUES ('seed','Case 平台样板参考依据','guideline')");self.conn.commit()
        app=FastAPI();app.include_router(router)
        app.dependency_overrides[get_current_user]=lambda:CurrentUser('admin','admin','Admin','debug')
        app.dependency_overrides[get_db]=lambda:self.conn
        client=TestClient(app)
        self.assertEqual(client.get('/library/identity/documents/d').status_code,422)
        result=client.post('/library/identity/documents/seed',headers={'If-Match':'0'},json={'action':'extract','operation_id':'seed-extract','reason':'migration'})
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()['data']['draft']['proposed_changes']['doc_type'],'other')
        self.conn.commit()
        result=client.post('/library/identity/precheck-batch',json={'reviewer_kind':'claude_delegate','items':[{'doc_id':'seed','expected_revision':1,'operation_id':'seed-precheck','reason':'代核标题','uncertainties':['原文不可定位，生产排除待用户确认']}]})
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()['data']['confirmed'],0)
        after=view(self.conn,'seed')
        self.assertIsNone(after['card']);self.assertEqual(after['formal']['doc_type'],'guideline')
        self.assertEqual(after['draft']['precheck']['reviewer_kind'],'claude_delegate')
        self.conn.commit()
        result=client.post('/library/identity/documents/seed/version',headers={'If-Match':'2'},json={'action':'exclude','operation_id':'seed-exclude','reason':'测试模拟管理员授权排除'})
        self.assertEqual(result.status_code,200)
        self.assertEqual(filter_default_doc_ids(self.conn,['seed'])[0],[])
        self.assertEqual(self.conn.execute('SELECT count(*) AS n FROM files').fetchone()['n'],1)
        app.dependency_overrides[get_current_user]=lambda:CurrentUser('viewer','viewer','Viewer','debug')
        self.assertEqual(client.get('/library/identity/documents/seed').status_code,403)
