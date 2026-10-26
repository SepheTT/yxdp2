"""Synthetic PostgreSQL acceptance for the reused library writes and preflight."""
from tests.support import test_env  # noqa: F401
import unittest
import uuid
import json
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1.library import router
from app.core.database import fetch_one, get_conn
from app.schemas.auth import CurrentUser


class LibraryBatchMoveDeletePgTests(unittest.TestCase):
    def setUp(self):
        self.context = get_conn()
        self.conn = self.context.__enter__()
        self.owner = 'synthetic-' + uuid.uuid4().hex
        self.file_ids, self.folder_ids = [], []
        self.skill_ids, self.doc_ids, self.import_ids = [], [], []
        self.user_ids, self.department_ids = [], []
        self.user = CurrentUser(self.owner, 'member', 'Synthetic', 'test')
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.conn
        app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = TestClient(app)
        enabled = patch('app.api.v1.library._system_kb_enabled', return_value=True)
        enabled.start()
        self.addCleanup(enabled.stop)

    def tearDown(self):
        self.conn.rollback()
        self.conn.execute('DELETE FROM content_managed_assets WHERE last_import_id=ANY(%s)', (self.import_ids,))
        self.conn.execute('DELETE FROM skill_asset_imports WHERE import_id=ANY(%s)', (self.import_ids,))
        self.conn.execute('DELETE FROM skill_kb_bindings WHERE skill_id=ANY(%s)', (self.skill_ids,))
        self.conn.execute('DELETE FROM general_runs WHERE skill_id=ANY(%s)', (self.skill_ids,))
        self.conn.execute('DELETE FROM skill_versions WHERE skill_id=ANY(%s)', (self.skill_ids,))
        self.conn.execute('DELETE FROM skill_data_tables WHERE skill_id=ANY(%s)', (self.skill_ids,))
        self.conn.execute('DELETE FROM skills WHERE skill_id=ANY(%s)', (self.skill_ids,))
        self.conn.execute('DELETE FROM kb_documents WHERE doc_id=ANY(%s)', (self.doc_ids,))
        self.conn.execute('DELETE FROM documents WHERE document_id=ANY(%s)', (self.doc_ids,))
        self.conn.execute('DELETE FROM files WHERE file_id=ANY(%s)', (self.file_ids,))
        self.conn.execute('DELETE FROM library_folders WHERE folder_id=ANY(%s)', (self.folder_ids,))
        self.conn.execute('DELETE FROM users WHERE user_id=ANY(%s)', (self.user_ids,))
        self.conn.execute('DELETE FROM departments WHERE department_id=ANY(%s)', (self.department_ids,))
        self.conn.commit()
        self.client.close()
        self.context.__exit__(None, None, None)

    def file(self, scope='user', owner=None, source='library_upload', lifecycle='active'):
        fid = uuid.uuid4().hex
        self.file_ids.append(fid)
        self.conn.execute('''INSERT INTO files(file_id,original_name,storage_key,stored_path,file_sha256,
            file_size_bytes,source_channel,created_at,owner_user_id,visibility_scope,
            storage_status,lifecycle_status) VALUES(%s,'合成资料.pdf',%s,'/tmp/synthetic',%s,
            20,%s,'test',%s,%s,'available',%s)''', (fid, f'synthetic/{fid}.pdf', fid, source, owner or self.owner, scope, lifecycle))
        self.conn.commit()
        return fid

    def folder(self, scope='user', owner=None):
        fid = uuid.uuid4().hex
        self.folder_ids.append(fid)
        self.conn.execute('''INSERT INTO library_folders(folder_id,folder_name,visibility_scope,
            owner_user_id,created_at,updated_at) VALUES(%s,'合成目录',%s,%s,'test','test')''',
            (fid, scope, owner or self.owner))
        self.conn.commit()
        return fid

    def state(self, fid):
        return fetch_one(self.conn, 'SELECT folder_id,lifecycle_status FROM files WHERE file_id=%s', (fid,))

    def grant_department_read(self, fid, member_id):
        # Existing file sharing is department-scoped, not a per-user share row.
        # Persist real membership and the shared file's department; never mock ACL.
        department = uuid.uuid4().hex
        self.department_ids.append(department)
        self.user_ids.append(member_id)
        self.conn.execute("""INSERT INTO departments(department_id,name,created_at,updated_at)
            VALUES(%s,'合成部门','test','test')""", (department,))
        self.conn.execute("""INSERT INTO users(user_id,username,password_hash,role,department,created_at,updated_at)
            VALUES(%s,%s,'synthetic-unused','member',%s,'test','test')""", (member_id, member_id, department))
        self.conn.execute("UPDATE files SET visibility_scope='shared',department_id=%s WHERE file_id=%s",
                          (department, fid))
        self.conn.commit()

    def test_admin_owner_other_member_and_viewer_matrix(self):
        for role, actor, expected in [('admin', 'other', 200), ('member', self.owner, 200),
                                      ('member', 'other', 404), ('viewer', self.owner, 403)]:
            with self.subTest(role=role, actor=actor):
                # A shared marker without department authorization grants no read access.
                fid = self.file(scope='shared')
                self.user = CurrentUser(actor, role, 'Synthetic', 'test')
                checked = self.client.get(f'/library/files/{fid}/delete-check')
                self.assertEqual(checked.status_code, expected)
                self.assertEqual(self.state(fid)['lifecycle_status'], 'active')
                moved = self.client.patch(f'/library/files/{fid}', json={'folder_id': None})
                self.assertEqual(moved.status_code, expected)
                deleted = self.client.delete(f'/library/files/{fid}')
                self.assertEqual(deleted.status_code, expected)
                self.assertEqual(self.state(fid)['lifecycle_status'], 'deleted' if expected == 200 else 'active')

    def test_department_shared_file_is_readable_but_non_owner_cannot_write(self):
        fid = self.file(scope='shared')
        member = 'synthetic-' + uuid.uuid4().hex
        self.user = CurrentUser(member, 'member', 'Synthetic', 'test')
        self.assertEqual(self.client.get(f'/library/files/{fid}').status_code, 404)
        self.grant_department_read(fid, member)
        visible = self.client.get(f'/library/files/{fid}')
        self.assertEqual(visible.status_code, 200)
        self.assertEqual(visible.json()['data']['file_id'], fid)
        before = self.state(fid)
        responses = [self.client.get(f'/library/files/{fid}/delete-check'),
                     self.client.patch(f'/library/files/{fid}', json={'folder_id': None}),
                     self.client.delete(f'/library/files/{fid}')]
        for response in responses:
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()['detail'], 'PERMISSION_DENIED')
        self.assertEqual(self.state(fid), before)

    def test_move_folder_scope_permission_and_root(self):
        fid = self.file()
        own, foreign, system = self.folder(), self.folder(owner='other'), self.folder(scope='system')
        for target, status in [(own, 200), (foreign, 403), (system, 400), ('missing-folder', 404), (None, 200)]:
            before = self.state(fid)['folder_id']
            response = self.client.patch(f'/library/files/{fid}', json={'folder_id': target})
            self.assertEqual(response.status_code, status)
            self.assertEqual(self.state(fid)['folder_id'], target if status == 200 else before)

    def test_admin_can_move_to_foreign_writable_folder(self):
        fid, target = self.file(), self.folder(owner='other')
        self.user = CurrentUser('synthetic-admin', 'admin', 'Synthetic', 'test')
        self.assertEqual(self.client.patch(f'/library/files/{fid}', json={'folder_id': target}).status_code, 200)
        self.assertEqual(self.state(fid)['folder_id'], target)

    def test_preflight_and_delete_recheck_current_state(self):
        for authorized, status in [(False, 404), (True, 403)]:
            with self.subTest(department_shared=authorized):
                fid = self.file()
                self.assertTrue(self.client.get(f'/library/files/{fid}/delete-check').json()['data']['can_delete'])
                self.conn.execute('UPDATE files SET owner_user_id=%s,visibility_scope=%s WHERE file_id=%s', ('other', 'shared', fid))
                self.conn.commit()
                if authorized:
                    self.grant_department_read(fid, self.owner)
                    self.assertEqual(self.client.get(f'/library/files/{fid}').status_code, 200)
                self.assertEqual(self.client.get(f'/library/files/{fid}/delete-check').status_code, status)
                self.assertEqual(self.client.delete(f'/library/files/{fid}').status_code, status)
                self.assertEqual(self.state(fid)['lifecycle_status'], 'active')

    def test_deleted_missing_and_private_files_are_not_delete_candidates(self):
        deleted = self.file(lifecycle='deleted')
        private = self.file(source='patient_record_upload')
        for fid, status in [(deleted, 400), ('missing-file', 404), (private, 404)]:
            self.assertEqual(self.client.get(f'/library/files/{fid}/delete-check').status_code, status)
            self.assertEqual(self.client.delete(f'/library/files/{fid}').status_code, status)

    def test_system_feature_gate_is_shared_by_check_and_writes(self):
        fid = self.file(scope='system', owner='system', source='system_kb_upload')
        self.user = CurrentUser('synthetic-admin', 'admin', 'Synthetic', 'test')
        with patch('app.api.v1.library._system_kb_enabled', return_value=False):
            self.assertEqual(self.client.get(f'/library/files/{fid}/delete-check').status_code, 503)
            self.assertEqual(self.client.delete(f'/library/files/{fid}').status_code, 503)
            self.assertEqual(self.client.patch(f'/library/files/{fid}', json={'folder_id': None}).status_code, 503)
        self.assertEqual(self.state(fid)['lifecycle_status'], 'active')

    def test_independent_file_requests_continue_after_failure(self):
        for authorized, status in [(False, 404), (True, 403)]:
            with self.subTest(department_shared=authorized):
                denied, valid = self.file(scope='shared', owner='other'), self.file()
                if authorized:
                    self.grant_department_read(denied, self.owner)
                    self.assertEqual(self.client.get(f'/library/files/{denied}').status_code, 200)
                statuses = [self.client.delete(f'/library/files/{fid}').status_code for fid in [denied, valid]]
                self.assertEqual(statuses, [status, 200])
                self.assertEqual(self.state(denied)['lifecycle_status'], 'active')
                self.assertEqual(self.state(valid)['lifecycle_status'], 'deleted')

    def skill(self, owner=None, scope='user', status='draft'):
        sid = uuid.uuid4().hex
        self.skill_ids.append(sid)
        self.conn.execute("""INSERT INTO skills(skill_id,skill_code,skill_name,skill_category,
            applicable_review_type,status,owner_user_id,visibility_scope,created_at,updated_at)
            VALUES(%s,%s,'合成能力','general','general',%s,%s,%s,'test','test')""",
            (sid, sid, status, owner or self.owner, scope))
        self.conn.commit()
        return sid

    def document(self, fid):
        did = uuid.uuid4().hex
        self.doc_ids.append(did)
        self.conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','test')", (did,))
        self.conn.execute("""INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,
            upload_status,parse_status,index_status,created_at) VALUES(%s,'合成资料','other',%s,
            'success','success','success','test')""", (did, fid))
        self.conn.commit()
        return did

    def test_delete_updates_document_flag_and_clears_only_kb_indexes(self):
        from app.retrieval.pg_fts import get_retrieval_chunks_table, upsert_retrieval_chunks
        fid = self.file(); did = self.document(fid)
        other_file = self.file(); other_doc = self.document(other_file)
        self.conn.execute('UPDATE kb_documents SET is_searchable=TRUE WHERE doc_id=ANY(%s)', ([did, other_doc],))
        chunks = [dict(chunk_id='delete-test-' + d, source_scope='kb', doc_id=d,
            text='synthetic', is_searchable=True, lifecycle_status='active') for d in (did, other_doc)]
        upsert_retrieval_chunks(chunks, conn=self.conn)
        table = get_retrieval_chunks_table()
        self.addCleanup(self._remove_test_chunks, table, [did, other_doc])
        self.conn.commit()
        with patch('app.services.library_file_service._delete_remote_doc_indexes') as remote:
            self.assertEqual(self.client.delete(f'/library/files/{fid}').status_code, 200)
            remote.assert_called_once_with(did)
        rows = self.conn.execute('SELECT doc_id,is_searchable,index_status FROM kb_documents WHERE doc_id=ANY(%s)',
            ([did,other_doc],)).fetchall()
        self.assertEqual({r['doc_id']:r['is_searchable'] for r in rows}, {did:False,other_doc:True})
        self.assertTrue(all(r['index_status']=='success' for r in rows))
        remaining = self.conn.execute(f'SELECT doc_id FROM {table} WHERE doc_id=ANY(%s)', ([did,other_doc],)).fetchall()
        self.assertEqual([r['doc_id'] for r in remaining], [other_doc])
        self.assertEqual(self.state(fid)['lifecycle_status'], 'deleted')
        self.assertEqual(self.state(other_file)['lifecycle_status'], 'active')

    def _remove_test_chunks(self, table, docs):
        from app.core.database import get_conn
        with get_conn() as conn:
            conn.execute(f'DELETE FROM {table} WHERE doc_id=ANY(%s)', (docs,))
            conn.commit()

    def test_delete_follows_confirmed_reader_document_then_file_lock_order(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        import time
        from app.services.library_file_service import soft_delete_file
        fid = self.file(); did = self.document(fid)
        self.conn.execute('UPDATE kb_documents SET is_searchable=TRUE WHERE doc_id=%s', (did,))
        self.conn.commit()
        self.conn.execute('SELECT doc_id FROM kb_documents WHERE doc_id=%s FOR SHARE', (did,))
        ready = threading.Event(); worker_pid = []
        def delete():
            with get_conn() as conn:
                worker_pid.append(conn.execute('SELECT pg_backend_pid() AS pid').fetchone()['pid'])
                ready.set()
                return soft_delete_file(conn, file_id=fid, user_id=self.owner)
        with patch('app.services.library_file_service._delete_remote_doc_indexes'), ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(delete)
            try:
                self.assertTrue(ready.wait(2))
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    waiting = self.conn.execute('SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s',
                        (worker_pid[0],)).fetchone()
                    if waiting and waiting['wait_event_type'] == 'Lock':
                        break
                    # Refresh the statistics snapshot without ending the reader transaction.
                    self.conn.execute('SELECT pg_stat_clear_snapshot()')
                    time.sleep(.01)
                else:
                    self.fail('delete never waited for the confirmed reader document lock')
                self.conn.execute("SET LOCAL lock_timeout='1s'")
                self.conn.execute('SELECT file_id FROM files WHERE file_id=%s FOR SHARE', (fid,))
            finally:
                self.conn.rollback()
            self.assertEqual(future.result(timeout=5)['lifecycle_status'], 'deleted')
        self.assertFalse(self.conn.execute('SELECT is_searchable FROM kb_documents WHERE doc_id=%s', (did,)).fetchone()['is_searchable'])

    def test_deleted_document_repair_scan_execute_and_repeat(self):
        from contextlib import nullcontext, redirect_stdout
        from io import StringIO
        from scripts.ops import repair_deleted_file_documents as repair
        from app.retrieval.pg_fts import get_retrieval_chunks_table, upsert_retrieval_chunks
        deleted = self.file(lifecycle='deleted'); did = self.document(deleted)
        failed = self.document(self.file(lifecycle='deleted'))
        active = self.file(); aid = self.document(active)
        archived = self.file(lifecycle='archived'); arid = self.document(archived)
        self.conn.execute('UPDATE kb_documents SET is_searchable=TRUE WHERE doc_id=ANY(%s)', ([did,aid,arid],))
        self.conn.execute("UPDATE kb_documents SET index_status='failed' WHERE doc_id=%s", (failed,))
        table = get_retrieval_chunks_table()
        upsert_retrieval_chunks([dict(chunk_id='repair-test-'+did, source_scope='kb', doc_id=did,
            text='synthetic', is_searchable=True, lifecycle_status='active')], conn=self.conn)
        self.addCleanup(self._remove_test_chunks, table, [did])
        self.conn.commit()
        original = self.conn.execute('SELECT * FROM kb_documents WHERE doc_id=ANY(%s) ORDER BY doc_id',
            ([did,failed,aid,arid],)).fetchall()
        self.conn.commit()
        def run(mode):
            output = StringIO()
            with patch.object(repair, 'get_conn', return_value=nullcontext(self.conn)), redirect_stdout(output):
                repair.main([mode])
            result = json.loads(output.getvalue())
            self.conn.rollback()
            return result
        scanned = run('--scan')
        [record] = [r for r in scanned['records'] if r['doc_id']==did]
        self.assertFalse(any(record['channel_visibility'].values()))
        self.assertEqual(record['active_retrieval_chunk_count'], 1)
        self.assertEqual(self.conn.execute('SELECT * FROM kb_documents WHERE doc_id=ANY(%s) ORDER BY doc_id',
            ([did,failed,aid,arid],)).fetchall(), original)
        self.conn.commit()
        first = run('--execute')
        self.assertIn(did, first['changed_doc_ids'])
        self.assertEqual(first['after_count'], 0)
        second = run('--execute')
        self.assertEqual((second['before_count'],second['changed_count'],second['after_count']), (0,0,0))
        now = self.conn.execute('SELECT * FROM kb_documents WHERE doc_id=ANY(%s) ORDER BY doc_id',
            ([did,failed,aid,arid],)).fetchall()
        expected = [dict(row, is_searchable=False) if row['doc_id']==did else row for row in original]
        self.assertEqual(now, expected)
        self.assertEqual(self.conn.execute(f'SELECT COUNT(*) AS n FROM {table} WHERE doc_id=%s', (did,)).fetchone()['n'], 1)
        self.assertEqual(self.state(active)['lifecycle_status'], 'active')
        self.assertEqual(self.state(archived)['lifecycle_status'], 'archived')

    def version(self, sid, published=False, **fields):
        vid = uuid.uuid4().hex
        allowed = {'method_source_doc_id','source_doc_ids_json','skill_md_file_id','authoring_meta_json','compiled_dsl_json','runtime_mode'}
        assert set(fields) <= allowed
        columns = ['skill_version_id','skill_id','version_label','is_published','created_at', *fields]
        self.conn.execute('INSERT INTO skill_versions(' + ','.join(columns) + ') VALUES(' + ','.join(['%s']*len(columns)) + ')',
            (vid, sid, 'test', int(published), 'test', *fields.values()))
        self.conn.commit()
        return vid

    def binding(self, sid, did, enabled=True):
        bid = uuid.uuid4().hex
        self.conn.execute("""INSERT INTO skill_kb_bindings(binding_id,skill_id,doc_id,binding_scope,enabled,created_at)
            VALUES(%s,%s,%s,'specific_skill',%s,'test')""", (bid,sid,did,enabled))
        self.conn.commit()
        return bid

    def assert_referenced(self, fid, kind, visible=True):
        checked = self.client.get(f'/library/files/{fid}/delete-check')
        self.assertEqual(checked.status_code, 200)
        self.assertFalse(checked.json()['data']['can_delete'])
        response = self.client.delete(f'/library/files/{fid}')
        self.assertEqual(response.status_code, 409)
        detail = response.json()['detail']
        self.assertEqual(detail['code'], 'FILE_REFERENCED')
        self.assertTrue(any(b['reference_type']==kind for b in detail['delete_blockers']))
        self.assertEqual(self.state(fid)['lifecycle_status'], 'active')
        self.assertEqual(checked.json()['data']['delete_blockers'], detail['delete_blockers'])
        refs = self.client.get(f'/library/files/{fid}/references').json()['data']
        self.assertEqual(refs['delete_blockers'], detail['delete_blockers'])
        if visible:
            self.assertIn('合成能力', response.text)
        else:
            self.assertNotIn('合成能力', response.text)
            for sid in self.skill_ids:
                self.assertNotIn(sid, response.text)
        return detail

    def test_published_version_basis_blocks_without_live_binding(self):
        fid = self.file(); did = self.document(fid); sid = self.skill(status='published')
        self.version(sid, published=True, method_source_doc_id=did, source_doc_ids_json=json.dumps([did]))
        self.assert_referenced(fid, 'basis_material')
        # Moving keeps references and remains allowed.
        self.assertEqual(self.client.patch(f'/library/files/{fid}',json={'folder_id':None}).status_code,200)

    def test_draft_enabled_kb_binding_blocks_and_disabled_binding_does_not(self):
        fid = self.file(); did = self.document(fid); sid = self.skill()
        bid = self.binding(sid,did)
        self.assert_referenced(fid, 'knowledge_source')
        self.conn.execute('UPDATE skill_kb_bindings SET enabled=FALSE WHERE binding_id=%s',(bid,)); self.conn.commit()
        self.assertTrue(self.client.get(f'/library/files/{fid}/delete-check').json()['data']['can_delete'])
        self.assertEqual(self.client.delete(f'/library/files/{fid}').status_code,200)

    def test_content_publish_managed_asset_blocks(self):
        fid = self.file(); iid = uuid.uuid4().hex; self.import_ids.append(iid)
        self.conn.execute("""INSERT INTO skill_asset_imports(import_id,package_hash,status,created_at,updated_at)
            VALUES(%s,'synthetic','succeeded','test','test')""",(iid,))
        self.conn.execute("""INSERT INTO content_managed_assets(target_environment_key,asset_type,asset_key,
            current_content_hash,target_refs_json,managed_release_id,managed_desired_state_hash,last_import_id,created_at,updated_at)
            VALUES('test','uploaded_knowledge',%s,'test',%s,'test','test',%s,'test','test')""",(fid,json.dumps({'file_id':fid}),iid))
        self.conn.commit()
        self.assert_referenced(fid,'content_managed_asset',visible=False)

    def test_private_reference_name_and_identity_are_redacted(self):
        fid = self.file(); did = self.document(fid); sid = self.skill(owner='other')
        self.binding(sid,did)
        detail = self.assert_referenced(fid,'knowledge_source',visible=False)
        self.assertIn('无权查看', detail['message'])
        self.assertEqual(detail['skill_count'],1)
        self.assertNotIn('skill_name',detail['delete_blockers'][0])

    def test_shared_reference_name_is_visible(self):
        fid = self.file(); did = self.document(fid); sid = self.skill(owner='other',scope='shared')
        self.binding(sid,did)
        self.assert_referenced(fid,'knowledge_source')

    def test_version_attachment_and_uploaded_bundle_asset_block(self):
        for bundle in [False,True]:
            with self.subTest(bundle=bundle):
                fid=self.file(); sid=self.skill()
                fields = {'authoring_meta_json':json.dumps({'bundle_assets':{'result_files':[{'source_file_id':fid}]}})} if bundle else {'skill_md_file_id':fid}
                self.version(sid,published=True,**fields)
                self.assert_referenced(fid,'version_attachment')

    def test_frozen_workflow_scope_blocks_after_live_unbind(self):
        fid=self.file(); did=self.document(fid); sid=self.skill()
        self.version(sid,published=True,runtime_mode='workflow',compiled_dsl_json=json.dumps({'format':'general_workflow_v2','schema_version':'general_workflow_v2/v1','frozen_dependencies':{'knowledge_scopes':{'node':{'resolved_doc_ids':[did]}}}}))
        self.assert_referenced(fid,'version_knowledge_scope')

    def test_actual_delete_rechecks_new_reference_and_other_file_continues(self):
        blocked=self.file(); valid=self.file(); did=self.document(blocked); sid=self.skill()
        self.assertTrue(self.client.get(f'/library/files/{blocked}/delete-check').json()['data']['can_delete'])
        self.binding(sid,did)
        statuses=[self.client.delete(f'/library/files/{fid}').status_code for fid in [blocked,valid]]
        self.assertEqual(statuses,[409,200])
        self.assertEqual(self.state(blocked)['lifecycle_status'],'active')
        self.assertEqual(self.state(valid)['lifecycle_status'],'deleted')

    def test_data_source_binding_blocks(self):
        fid=self.file(); sid=self.skill()
        self.conn.execute("""INSERT INTO skill_data_tables(table_id,skill_id,source_file_id,pg_table_name,
            original_name,column_names,created_at,updated_at) VALUES(%s,%s,%s,%s,'synthetic.csv','[]','test','test')""",
            (uuid.uuid4().hex,sid,fid,'synthetic_'+uuid.uuid4().hex))
        self.conn.commit()
        self.assert_referenced(fid,'data_source')

    def test_running_binding_snapshot_blocks_but_completed_history_does_not(self):
        fid=self.file(); sid=self.skill(); rid=uuid.uuid4().hex
        self.conn.execute("""INSERT INTO general_runs(run_id,skill_id,user_id,input_text,status,bound_files_snapshot_json,created_at)
            VALUES(%s,%s,%s,'synthetic','running',%s,'test')""",(rid,sid,self.owner,json.dumps([{'file_id':fid}])))
        self.conn.commit()
        self.assert_referenced(fid,'running_binding_snapshot')
        self.conn.execute("UPDATE general_runs SET status='success' WHERE run_id=%s",(rid,)); self.conn.commit()
        self.assertTrue(self.client.get(f'/library/files/{fid}/delete-check').json()['data']['can_delete'])
        self.assertEqual(self.client.delete(f'/library/files/{fid}').status_code,200)
