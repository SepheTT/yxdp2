"""Classification and audit on synthetic PostgreSQL files; no models or live files."""
from tests.support import test_env  # noqa: F401
import json
import unittest
import uuid
from unittest.mock import patch
from app.core.database import fetch_all, fetch_one, get_conn
from app.services.library_doc_type_service import change_file_doc_type
from app.services.document_identity_service import IdentityError
from app.services.library_file_service import list_library_files


class LibraryBatchDocTypeTests(unittest.TestCase):
    def setUp(self):
        self.context = get_conn()
        self.conn = self.context.__enter__()
        self.user = 'synthetic-' + uuid.uuid4().hex
        self.batch = str(uuid.uuid4())
        self.probe = patch('app.services.library_file_service.refresh_storage_status_for_rows', side_effect=lambda c, rows: rows)
        self.probe.start()
        self.addCleanup(self.probe.stop)

    def tearDown(self):
        self.conn.rollback()
        self.context.__exit__(None, None, None)

    def file(self, scope='user', owner=None, source='library_upload', lifecycle='active', doc_type='other'):
        fid, did = uuid.uuid4().hex, uuid.uuid4().hex
        owner = owner or self.user
        self.conn.execute('''INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,
            file_size_bytes,source_channel,created_at,owner_user_id,visibility_scope,storage_backend,
            storage_status,lifecycle_status,folder_id) VALUES(%s,'合成资料.pdf','/tmp/synthetic',%s,%s,
            20,%s,'test',%s,%s,'local','available',%s,'synthetic-folder')''', (fid,fid,fid,source,owner,scope,lifecycle))
        self.conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','test')", (did,))
        self.conn.execute('''INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,source_channel,
            upload_status,parse_status,index_status,is_searchable,created_at)
            VALUES(%s,'合成资料',%s,%s,%s,'success','success','success',true,'test')''', (did,doc_type,fid,source))
        return fid,did

    def change(self, fid, **kw):
        args = dict(doc_type='guideline',actor=self.user,is_admin=False,batch_id=self.batch,reason='纠正上传分类')
        args.update(kw)
        return change_file_doc_type(self.conn,file_id=fid,**args)

    def listing(self, **kw):
        return list_library_files(self.conn,user_id=self.user,folder_id='synthetic-folder',
                                 storage_status='usable',reference_documents_only=True,**kw)

    def test_owner_change_audit_idempotency_and_immediate_reference_selection(self):
        fid,did = self.file()
        self.assertEqual(self.listing()['total'],0)
        self.assertEqual(self.listing()['excluded_other_count'],1)
        self.assertEqual(self.change(fid)['old_doc_type'],'other')
        self.assertEqual(self.listing()['total'],1)
        self.assertEqual(self.listing()['excluded_other_count'],0)
        self.assertEqual(self.listing(doc_type='guideline')['items'][0]['file_id'],fid)
        self.change(fid)
        events = fetch_all(self.conn,'SELECT * FROM kb_document_identity_events WHERE doc_id=%s',(did,))
        self.assertEqual(len(events),1)
        event = events[0]
        self.assertEqual(event['actor'],self.user)
        self.assertTrue(event['created_at'])
        self.assertEqual(event['action'],'batch_doc_type')
        self.assertEqual(event['payload_json']['batch_id'],self.batch)
        self.assertEqual(event['payload_json']['change'],dict(file_id=fid,doc_id=did,old_doc_type='other',new_doc_type='guideline'))
        with self.assertRaisesRegex(IdentityError,'IDENTITY_OPERATION_CONFLICT'):
            self.change(fid,doc_type='paper')

    def test_shared_system_and_other_owner_denied_even_for_shared_owner(self):
        for kw in [dict(scope='shared'),dict(scope='system'),dict(owner='someone-else'),dict(owner='default'),dict(source='system_kb_upload')]:
            fid,did = self.file(**kw)
            with self.assertRaisesRegex(IdentityError,'PERMISSION_DENIED'):
                self.change(fid)
            self.assertEqual(fetch_one(self.conn,'SELECT doc_type FROM kb_documents WHERE doc_id=%s',(did,))['doc_type'],'other')
            self.assertEqual(fetch_one(self.conn,'SELECT count(*) AS n FROM kb_document_identity_events WHERE doc_id=%s',(did,))['n'],0)

    def test_admin_can_change_shared_system_and_personal_files(self):
        for scope in ('user','shared','system'):
            fid,did = self.file(scope=scope,owner='someone-else')
            self.change(fid,actor='synthetic-admin',is_admin=True,doc_type='drug_label')
            self.assertEqual(fetch_one(self.conn,'SELECT doc_type FROM kb_documents WHERE doc_id=%s',(did,))['doc_type'],'drug_label')

    def test_existing_card_requires_review_and_draft_does_not_restore_old_type(self):
        fid,did = self.file()
        draft = dict(proposed_changes=dict(doc_type='other'),provenance={},precheck={'actor':'old'})
        self.conn.execute('''UPDATE kb_documents SET identity_card_json='{}',identity_card_draft_json=%s::jsonb,
            identity_card_state='confirmed' WHERE doc_id=%s''',(json.dumps(draft),did))
        self.change(fid)
        row = fetch_one(self.conn,'SELECT * FROM kb_documents WHERE doc_id=%s',(did,))
        self.assertEqual(row['identity_card_state'],'needs_review')
        self.assertEqual(row['identity_card_revision'],1)
        self.assertIsNone(row['identity_card_draft_json'])
        self.assertEqual(row['identity_card_json'],{})

    def test_same_type_preserves_draft_and_precheck(self):
        fid,did = self.file()
        draft = dict(proposed_changes=dict(doc_type='other'),precheck={'actor':'old'})
        self.conn.execute('UPDATE kb_documents SET identity_card_draft_json=%s::jsonb WHERE doc_id=%s',
            (json.dumps(draft),did))
        self.change(fid,doc_type='other')
        row = fetch_one(self.conn,'SELECT * FROM kb_documents WHERE doc_id=%s',(did,))
        self.assertEqual(row['identity_card_draft_json'],draft)

    def test_type_change_invalidates_unconfirmed_draft(self):
        fid,did = self.file()
        self.conn.execute('UPDATE kb_documents SET identity_card_draft_json=%s::jsonb WHERE doc_id=%s',
            (json.dumps(dict(proposed_changes=dict(doc_type='other'),sections=[])),did))
        self.change(fid,doc_type='drug_label')
        row = fetch_one(self.conn,'SELECT * FROM kb_documents WHERE doc_id=%s',(did,))
        self.assertIsNone(row['identity_card_draft_json'])
        self.assertEqual(row['identity_card_state'],'pending')

    def test_chunks_and_retrieval_payload_do_not_duplicate_type_or_need_rebuilding(self):
        fid,did = self.file()
        self.conn.execute('''INSERT INTO kb_chunks(kb_chunk_id,doc_id,chunk_order,chunk_text,created_at)
            VALUES(%s,%s,1,'合成文本','test')''',(did+'-chunk',did))
        before = fetch_all(self.conn,'SELECT * FROM kb_chunks WHERE doc_id=%s',(did,))
        with patch('app.services.kb_service._replace_kb_chunk_rows') as reindex:
            self.change(fid)
        reindex.assert_not_called()
        self.assertEqual(before,fetch_all(self.conn,'SELECT * FROM kb_chunks WHERE doc_id=%s',(did,)))
        for table in ('kb_chunks','retrieval_chunks'):
            columns=fetch_all(self.conn,'SELECT column_name FROM information_schema.columns WHERE table_name=%s',(table,))
            self.assertNotIn('doc_type',[c['column_name'] for c in columns])
        from app.retrieval.vector_qdrant import _upsert_qdrant_points
        with patch('app.retrieval.vector_qdrant.embed_texts_with_diagnostics',return_value=([[0.0]*8],'remote_ok',{})), \
             patch('app.retrieval.vector_qdrant._get_embed_dim',return_value=8), \
             patch('app.retrieval.vector_qdrant._qdrant_request',return_value=(200,{'status':'ok'})) as wire:
            _upsert_qdrant_points('http://127.0.0.1:19999','synthetic',[dict(chunk_id='synthetic',doc_id=did,text='合成文本',source_scope='kb')])
        self.assertNotIn('doc_type',wire.call_args.args[2]['points'][0]['payload'])

    def test_audit_failure_rolls_back_type_with_transaction(self):
        fid,did = self.file()
        with self.assertRaises(RuntimeError):
            with self.conn.transaction():
                with patch('app.services.library_doc_type_service._event',side_effect=RuntimeError('synthetic failure')):
                    self.change(fid)
        self.assertEqual(fetch_one(self.conn,'SELECT doc_type FROM kb_documents WHERE doc_id=%s',(did,))['doc_type'],'other')

    def test_excluded_count_honors_acl_source_and_lifecycle(self):
        self.file()
        self.file(owner='someone-else')
        self.file(source='legacy')
        self.file(lifecycle='deleted')
        self.file(doc_type='paper')
        self.assertEqual(self.listing()['excluded_other_count'],1)
        self.assertEqual(self.listing()['total'],1)
        self.assertEqual(self.listing(q='no-match')['excluded_other_count'],0)

    def test_invalid_deleted_and_specialized_document_rejected(self):
        fid,did = self.file(lifecycle='deleted')
        with self.assertRaisesRegex(IdentityError,'FILE_NOT_AVAILABLE'): self.change(fid)
        fid,did = self.file(doc_type='distilled_asset')
        with self.assertRaisesRegex(IdentityError,'DOCUMENT_TYPE_NOT_EDITABLE'): self.change(fid)
        with self.assertRaisesRegex(IdentityError,'INVALID_DOC_TYPE_REQUEST'): self.change(fid,doc_type='guess')

    def test_api_partial_batch_permission_and_input_limits(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from app.api.deps import get_db,get_current_user
        from app.schemas.auth import CurrentUser
        own,did = self.file(); shared,_ = self.file(scope='shared')
        app=FastAPI();app.include_router(router)
        app.dependency_overrides[get_db]=lambda:self.conn
        app.dependency_overrides[get_current_user]=lambda:CurrentUser(self.user,'member','Synthetic','test')
        client=TestClient(app)
        body=dict(file_ids=[own,shared,own],doc_type='consensus',batch_id=self.batch,reason='纠正分类')
        # Route commits per request. Keep synthetic fixture cleanup explicitly scoped.
        try:
            result=client.post('/library/files/batch-doc-type',json=body).json()['data']
            self.assertEqual((result['success_count'],result['failed_count']),(1,1))
            self.assertEqual(result['results'][1]['reason'],'PERMISSION_DENIED')
            app.dependency_overrides[get_current_user]=lambda:CurrentUser(self.user,'viewer','Synthetic','test')
            self.assertEqual(client.post('/library/files/batch-doc-type',json=body).status_code,403)
            app.dependency_overrides[get_current_user]=lambda:CurrentUser(self.user,'admin','Synthetic','test')
            body['batch_id']=str(uuid.uuid4())
            result=client.post('/library/files/batch-doc-type',json=body).json()['data']
            self.assertEqual((result['success_count'],result['failed_count']),(2,0))
            body['file_ids']=[own]*101
            self.assertEqual(client.post('/library/files/batch-doc-type',json=body).status_code,422)
        finally:
            docs=[r['doc_id'] for r in fetch_all(self.conn,'SELECT doc_id FROM kb_documents WHERE source_file_id=ANY(%s)',([own,shared],))]
            self.conn.execute('DELETE FROM kb_document_identity_events WHERE doc_id=ANY(%s)',(docs,))
            self.conn.execute('DELETE FROM kb_documents WHERE doc_id=ANY(%s)',(docs,))
            self.conn.execute('DELETE FROM documents WHERE document_id=ANY(%s)',(docs,))
            self.conn.execute('DELETE FROM files WHERE file_id=ANY(%s)',([own,shared],))
            self.conn.commit()
