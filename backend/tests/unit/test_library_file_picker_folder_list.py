"""Picker counts and pages against synthetic PostgreSQL rows, never live assets."""
from tests.support import test_env  # noqa: F401
import unittest
import uuid
from unittest.mock import patch

from app.core.database import get_conn
from app.services.library_file_service import list_library_files
from app.services.library_folder_service import list_folders


class PickerFolderListTests(unittest.TestCase):
    def setUp(self):
        self.context = get_conn()
        self.conn = self.context.__enter__()
        self.user = 'picker-' + uuid.uuid4().hex
        self.folders = []
        # Pure listing assertions: no filesystem probe or source-QA enrichment.
        self.probe = patch('app.services.library_file_service.refresh_storage_status_for_rows', side_effect=lambda c, rows: rows)
        self.probe.start()
        self.addCleanup(self.probe.stop)

    def tearDown(self):
        self.conn.rollback()
        self.context.__exit__(None, None, None)

    def folder(self, name, owner=None, scope='user'):
        fid = uuid.uuid4().hex
        self.conn.execute('''INSERT INTO library_folders(folder_id,folder_name,visibility_scope,
            owner_user_id,created_at,updated_at) VALUES(%s,%s,%s,%s,'test','test')''',
            (fid, name, scope, owner or self.user))
        self.folders.append(fid)
        return fid

    def files(self, folder, n, *, doc_type='guideline', source='library_upload',
              lifecycle='active', failed=0, owner=None, scope='user', storage='available', prefix='合成'):
        ids = []
        for i in range(n):
            fid, did = uuid.uuid4().hex, uuid.uuid4().hex
            ids.append(fid)
            name = f'{prefix}-{i:03}.pdf'
            self.conn.execute('''INSERT INTO files(file_id,original_name,stored_path,storage_key,
                file_sha256,file_size_bytes,source_channel,created_at,owner_user_id,visibility_scope,
                storage_backend,storage_status,lifecycle_status,folder_id)
                VALUES(%s,%s,'/tmp/picker-synthetic',%s,%s,20,%s,'test',%s,%s,'local',%s,%s,%s)''',
                (fid,name,fid,fid,source,owner or self.user,scope,storage,lifecycle,folder))
            self.conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','test')", (did,))
            self.conn.execute('''INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,
                source_channel,upload_status,parse_status,index_status,is_searchable,availability_state,created_at)
                VALUES(%s,%s,%s,%s,%s,'success','success',%s,%s,%s,'test')''',
                (did,name,doc_type,fid,source,'failed' if i < failed else 'success',i >= failed,
                 'failed' if i < failed else 'ready_with_warnings'))
        return ids

    def listing(self, folder=None, **filters):
        return list_library_files(self.conn,user_id=self.user,folder_id=folder,
                                  storage_status='usable',**filters)

    def counts(self, **filters):
        return {f['folder_id']: f['file_count'] for f in list_folders(
            self.conn,user_id=self.user,file_filters={'storage_status':'usable',**filters})}

    def test_reproduces_33_vs_zero_and_247_vs_61_with_type_filter(self):
        guide, drugs = self.folder('测试用指南'), self.folder('药品说明书')
        self.files(guide,33,doc_type='other',failed=3)
        self.files(guide,26,lifecycle='deleted')
        self.files(drugs,61,doc_type='drug_label')
        self.files(drugs,186,doc_type='other')
        self.files(drugs,37,lifecycle='deleted')
        raw = {f['folder_id']: f['file_count'] for f in list_folders(self.conn,user_id=self.user)}
        self.assertEqual((raw[guide],raw[drugs]),(33,247))
        self.assertEqual(self.listing(guide,reference_documents_only=True)['total'],0)
        self.assertEqual(self.listing(drugs,reference_documents_only=True)['total'],61)
        counts = self.counts(reference_documents_only=True)
        self.assertEqual((counts[guide],counts[drugs]),(0,61))

    def test_all_eligible_247_rows_paginate_without_loss_or_duplicates(self):
        guide, drugs = self.folder('指南'), self.folder('说明书')
        self.files(guide,33,failed=3)
        expected = set(self.files(drugs,247,doc_type='drug_label'))
        self.files(drugs,37,lifecycle='deleted')
        self.files(guide,26,lifecycle='deleted')
        counts = self.counts(reference_documents_only=True)
        self.assertEqual((counts[guide],counts[drugs]),(33,247))
        # Failed ingest remains explicitly bindable under the existing picker rule.
        self.assertEqual(self.listing(guide,reference_documents_only=True)['total'],33)
        seen = []
        for page in range(1,14):
            result = self.listing(drugs,reference_documents_only=True,page=page,page_size=20)
            self.assertEqual(result['total'],247)
            self.assertEqual(len(result['items']),20 if page < 13 else 7)
            seen.extend(f['file_id'] for f in result['items'])
        self.assertEqual(len(seen),len(set(seen)))
        self.assertEqual(set(seen),expected)

    def test_search_category_storage_and_permissions_share_count_predicate(self):
        personal = self.folder('个人')
        system = self.folder('系统',owner='system',scope='system')
        hidden = self.folder('隐藏',owner=self.user+'-other')
        expected = self.files(personal,25,prefix='目标')
        self.files(personal,9,prefix='其他')
        self.files(personal,4,storage='missing',prefix='目标')
        self.files(personal,3,owner=self.user+'-other',prefix='目标')
        self.files(personal,2,lifecycle='deleted',prefix='目标')
        self.files(personal,2,source='external_facade',prefix='目标')
        self.files(system,24,source='system_kb_upload',owner='system',scope='system',prefix='目标')
        self.files(hidden,5,owner=self.user+'-other',prefix='目标')
        for category, scope, folder, total in ((None,None,personal,25),('my_files','user',personal,25),
                ('system_knowledge_base','system',system,24)):
            filters = dict(category=category,scope=scope,q='目标',reference_documents_only=True)
            counts = self.counts(**filters)
            self.assertNotIn(hidden,counts)
            self.assertEqual(counts[folder],total)
            result = self.listing(folder,**filters,page=2)
            self.assertEqual(result['total'],total)
            self.assertEqual(len(result['items']),total-20)
        self.assertEqual(self.listing(hidden)['total'],0)
        self.assertEqual(set(f['file_id'] for f in self.listing(personal,q='目标',page_size=100)['items']),set(expected))

    def test_label_search_finds_confirmed_and_candidate_card_names_under_file_acl(self):
        folder = self.folder('说明书')
        confirmed = self.files(folder, 1, doc_type='drug_label', prefix='归档编号')[0]
        candidate = self.files(folder, 1, doc_type='other', prefix='待核文档', owner=self.user+'-other')[0]
        self.conn.execute('UPDATE kb_documents SET identity_card_json=%s::jsonb WHERE source_file_id=%s',
            ('{"product":{"generic_name":"合成药%"}}', confirmed))
        self.conn.execute('UPDATE kb_documents SET identity_card_draft_json=%s::jsonb WHERE source_file_id=%s',
            ('{"product":{"generic_name":"合成药%"},"proposed_changes":{"doc_type":"drug_label"}}', candidate))
        self.files(folder, 1, doc_type='drug_label', prefix='合成药')
        self.assertEqual([row['file_id'] for row in self.listing(folder, q='合成药%', doc_type='drug_label')['items']], [confirmed])
        self.assertEqual({row['file_id'] for row in self.listing(folder, q='合成药%', doc_type='drug_label', is_admin=True)['items']},
                         {confirmed, candidate})

    def test_authoring_bindable_listing_offers_exactly_what_binding_accepts(self):
        from app.services.general_authoring_service import ResourceBindingError, _resolve_resources
        folder = self.folder('依据')
        own = self.files(folder, 2, prefix='自己')
        others = self.files(folder, 2, owner=self.user + '-other', prefix='他人')
        shared = self.files(folder, 1, owner=self.user + '-other', scope='shared', prefix='共享')

        def ids(**filters):
            return {f['file_id'] for f in list_library_files(self.conn, user_id=self.user, is_admin=True, folder_id=folder,
                storage_status='usable', reference_documents_only=True, page_size=100, **filters)['items']}
        # An admin can read another user's private file, but binding rejects it.
        self.assertTrue(set(others) <= ids())
        self.assertEqual(ids(authoring_bindable_only=True), set(own) | set(shared))
        counts = {f['folder_id']: f['file_count'] for f in list_folders(self.conn, user_id=self.user, is_admin=True,
            file_filters={'storage_status': 'usable', 'reference_documents_only': True, 'authoring_bindable_only': True})}
        self.assertEqual(counts[folder], 3)
        for file_id in set(own) | set(shared):
            self.assertEqual(_resolve_resources(self.conn, resources=[dict(file_id=file_id, role='reference')],
                                                user_id=self.user, is_admin=True)[0]['file_id'], file_id)
        for file_id in others:
            with self.assertRaises(ResourceBindingError):
                _resolve_resources(self.conn, resources=[dict(file_id=file_id, role='reference')], user_id=self.user, is_admin=True)
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.conn
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.user, 'admin', 'Synthetic', 'test')
        client = TestClient(app)
        params = dict(reference_documents_only='true', authoring_bindable_only='true')
        with patch('app.api.v1.library._system_kb_enabled', return_value=True):
            page = client.get('/library/files', params=dict(params, folder_id=folder, storage_status='usable')).json()['data']
            folders = client.get('/library/folders', params=dict(params, count_for_picker='true')).json()['data']['folders']
        self.assertEqual({f['file_id'] for f in page['items']}, set(own) | set(shared))
        self.assertEqual(next(f['file_count'] for f in folders if f['folder_id'] == folder), 3)

    def test_hidden_system_kb_count_matches_feature_flag(self):
        system = self.folder('系统',owner='system',scope='system')
        self.files(system,22,source='system_kb_upload',owner='system',scope='system')
        self.assertEqual(self.counts(hide_system_kb=True)[system],0)
        self.assertEqual(self.listing(system,hide_system_kb=True)['total'],0)

    def test_authenticated_api_folder_counts_and_page_share_filters(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser
        folder = self.folder('API指南')
        self.files(folder,33,failed=3)
        self.files(folder,26,lifecycle='deleted')
        self.files(folder,7,doc_type='other')
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.conn
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.user,'member','Synthetic','test')
        client = TestClient(app)
        with patch('app.api.v1.library._system_kb_enabled',return_value=True):
            counts = client.get('/library/folders',params=dict(count_for_picker='true',reference_documents_only='true',category='my_files',q='合成')).json()['data']['folders']
            result = client.get('/library/files',params=dict(folder_id=folder,reference_documents_only='true',category='my_files',q='合成',storage_status='usable',page=2)).json()['data']
        self.assertEqual(next(f['file_count'] for f in counts if f['folder_id']==folder),33)
        self.assertEqual(result['total'],33)
        self.assertEqual(len(result['items']),13)
        with patch('app.api.v1.library._system_kb_enabled',return_value=False):
            response = client.get('/library/folders',params=dict(count_for_picker='true',category='system_knowledge_base'))
        self.assertEqual(response.status_code,503)


class LibraryTreeTests(PickerFolderListTests):
    """The redesigned tree: totals, 未归类, system KB coverage, folder delete/move."""

    # The inherited picker tests already ran in the parent class.
    test_reproduces_33_vs_zero_and_247_vs_61_with_type_filter = None
    test_all_eligible_247_rows_paginate_without_loss_or_duplicates = None
    test_search_category_storage_and_permissions_share_count_predicate = None
    test_authoring_bindable_listing_offers_exactly_what_binding_accepts = None

    def setUp(self):
        super().setUp()
        # Folder services commit; everything here must roll back in tearDown.
        commit = patch.object(self.conn, 'commit')
        commit.start()
        self.addCleanup(commit.stop)

    def totals(self, **filters):
        from app.services.library_folder_service import folder_file_totals
        return folder_file_totals(self.conn, user_id=self.user, file_filters={'storage_status': 'usable', **filters})

    def test_totals_and_unfiled_use_the_list_filter(self):
        drugs = self.folder('说明书')
        self.files(drugs, 4)
        unfiled = set(self.files(None, 3, prefix='散落'))
        self.files(None, 2, lifecycle='archived', prefix='散落')
        self.files(None, 1, source='external_facade', prefix='散落')
        self.assertEqual(self.totals(category='my_files'), {'all': 7, 'unfiled': 3})
        listed = self.listing('__unfiled__', category='my_files', page_size=100)
        self.assertEqual({f['file_id'] for f in listed['items']}, unfiled)
        self.assertEqual(self.counts(category='my_files')[drugs], 4)

    def test_system_kb_lists_every_system_knowledge_document_but_no_internal_files(self):
        released = set(self.files(None, 2, source='content_release', owner=self.user, scope='system', prefix='发布'))
        early = set(self.files(None, 1, source='kb_upload', owner='system', scope='system', prefix='早期'))
        uploaded = set(self.files(None, 1, source='system_kb_upload', owner='system', scope='system', prefix='上传'))
        internal = uuid.uuid4().hex
        self.conn.execute('''INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,
            file_size_bytes,source_channel,created_at,owner_user_id,visibility_scope,storage_backend,
            storage_status,lifecycle_status) VALUES(%s,'SKILL.md','/tmp/x',%s,%s,20,'system_seed','test',
            'system','system','local','available','active')''', (internal, internal, internal))
        listed = {f['file_id'] for f in list_library_files(self.conn, user_id=self.user, is_admin=True,
                  category='system_knowledge_base', storage_status='usable', page_size=500)['items']}
        self.assertLessEqual(released | early | uploaded, listed)
        self.assertNotIn(internal, listed)

    def test_a_folder_holding_only_archived_files_can_be_deleted_and_lets_them_go(self):
        from app.services.library_folder_service import delete_folder
        busy, old = self.folder('在用'), self.folder('只剩归档')
        self.files(busy, 1)
        archived = self.files(old, 2, lifecycle='archived')
        with self.assertRaisesRegex(ValueError, 'FOLDER_NOT_EMPTY'):
            delete_folder(self.conn, folder_id=busy, user_id=self.user)
        self.assertTrue(delete_folder(self.conn, folder_id=old, user_id=self.user)['deleted'])
        rows = self.conn.execute('SELECT folder_id FROM files WHERE file_id = ANY(%s)', (archived,)).fetchall()
        self.assertEqual({r['folder_id'] for r in rows}, {None})

    def test_a_folder_moves_within_its_tree_but_never_into_itself(self):
        from app.services.library_folder_service import move_folder
        top, child = self.folder('上层'), self.folder('下层')
        grand = self.folder('再下层')
        move_folder(self.conn, folder_id=child, user_id=self.user, parent_folder_id=top)
        move_folder(self.conn, folder_id=grand, user_id=self.user, parent_folder_id=child)
        with self.assertRaisesRegex(ValueError, 'FOLDER_MOVE_INVALID'):
            move_folder(self.conn, folder_id=top, user_id=self.user, parent_folder_id=grand)
        system = self.folder('系统', owner='system', scope='system')
        with self.assertRaisesRegex(ValueError, 'FOLDER_MOVE_INVALID'):
            move_folder(self.conn, folder_id=grand, user_id=self.user, is_admin=True, parent_folder_id=system)
        self.assertIsNone(move_folder(self.conn, folder_id=grand, user_id=self.user, parent_folder_id='')['parent_folder_id'])

    def test_the_api_returns_tree_totals_and_moves_a_folder(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser
        parent, child = self.folder('父'), self.folder('子')
        self.files(child, 2)
        self.files(None, 1, prefix='散落')
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: self.conn
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.user, 'member', 'Synthetic', 'test')
        client = TestClient(app)
        with patch('app.api.v1.library._system_kb_enabled', return_value=True):
            data = client.get('/library/folders', params=dict(count_for_picker='true', category='my_files', scope='user')).json()['data']
            self.assertEqual(data['totals'], {'all': 3, 'unfiled': 1})
            moved = client.patch(f'/library/folders/{child}', json={'parent_folder_id': parent})
            self.assertEqual(moved.json()['data']['parent_folder_id'], parent)
            self.assertEqual(client.patch(f'/library/folders/{parent}', json={'parent_folder_id': child}).status_code, 400)
            self.assertNotIn('totals', client.get('/library/folders').json()['data'])

    def test_a_parent_folder_lists_what_its_subfolders_hold_when_asked(self):
        from app.services.library_folder_service import move_folder
        parent, child, grand = self.folder('父'), self.folder('子'), self.folder('孙')
        move_folder(self.conn, folder_id=child, user_id=self.user, parent_folder_id=parent)
        move_folder(self.conn, folder_id=grand, user_id=self.user, parent_folder_id=child)
        own, deep = set(self.files(parent, 1)), set(self.files(grand, 2))
        self.files(None, 1)
        listed = {f['file_id'] for f in self.listing(parent, include_subfolders=True, page_size=100)['items']}
        self.assertEqual(listed, own | deep)
        self.assertEqual({f['file_id'] for f in self.listing(parent, page_size=100)['items']}, own)

    def test_content_release_documents_can_be_picked_and_bound_as_references(self):
        from app.core.knowledge_reference_policy import is_reference_document
        from app.services.general_authoring_service import _resolve_resources
        released = self.files(None, 1, doc_type='consensus', source='content_release', owner=self.user, scope='system', prefix='发布共识')[0]
        picked = {f['file_id'] for f in list_library_files(self.conn, user_id=self.user, is_admin=True, category='system_knowledge_base',
                  storage_status='usable', reference_documents_only=True, authoring_bindable_only=True, page_size=500)['items']}
        self.assertIn(released, picked)
        bound = _resolve_resources(self.conn, resources=[dict(file_id=released, role='reference')], user_id=self.user, is_admin=True)
        self.assertEqual(bound[0]['file_id'], released)
        self.assertTrue(is_reference_document({'doc_type': 'consensus', 'source_channel': 'content_release'}))
