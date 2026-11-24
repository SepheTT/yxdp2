from tests.support import test_env  # noqa: F401
import unittest
from contextlib import contextmanager
from unittest.mock import patch, MagicMock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_db, get_current_user
from app.api.v1.library import router
from app.schemas.auth import CurrentUser
from app.services.document_identity_service import IdentityError


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.user=CurrentUser('admin','admin','Admin','debug')
        self.db=MagicMock()
        app=FastAPI();app.include_router(router)
        app.dependency_overrides[get_current_user]=lambda:self.user
        app.dependency_overrides[get_db]=lambda:self.db
        self.client=TestClient(app)

    def test_only_admin_can_write_and_requires_if_match(self):
        body={'action':'confirm','operation_id':'op','reason':'checked'}
        self.user=CurrentUser('viewer','viewer','Viewer','debug')
        self.assertEqual(self.client.post('/library/files/f/identity',json=body,headers={'If-Match':'1'}).status_code,403)
        self.user=CurrentUser('admin','admin','Admin','debug')
        self.assertEqual(self.client.post('/library/files/f/identity',json=body).status_code,428)
        self.assertEqual(self.client.post('/library/files/f/identity',json=body,headers={'If-Match':'bad'}).status_code,422)

    def test_file_acl_and_authenticated_actor_are_used(self):
        with patch('app.api.v1.library.get_file_or_raise',return_value={'doc_id':'d'}) as get_file, patch('app.api.v1.library.identity_service.mutate',return_value={'revision':2}) as mutate:
            r=self.client.post('/library/files/f/identity',json={'action':'precheck','operation_id':'op','reason':'checked','reviewer_kind':'claude_delegate','uncertainties':['unknown']},headers={'If-Match':'1'})
            self.assertEqual(r.status_code,200)
            self.assertEqual(mutate.call_args.kwargs['actor'],'admin')
            self.assertEqual(mutate.call_args.kwargs['expected_revision'],1)
            self.assertEqual(get_file.call_args.kwargs['user_id'],'admin')
            self.assertEqual(mutate.call_args.kwargs['reviewer_kind'],'claude_delegate')
        with patch('app.api.v1.library.get_file_or_raise',side_effect=ValueError('FILE_NOT_FOUND')):
            self.assertEqual(self.client.get('/library/files/hidden/identity').status_code,404)
        with patch('app.api.v1.library.get_file_or_raise',return_value={'doc_id':'d'}),patch('app.api.v1.library.identity_service.mutate',side_effect=IdentityError('IDENTITY_SOURCE_CHANGED')):
            self.assertEqual(self.client.post('/library/files/f/identity',json={'action':'confirm','operation_id':'op','reason':'checked'},headers={'If-Match':'1'}).status_code,409)

    def test_identity_read_distinguishes_stale_confirmed_fields_from_stale_draft_fields(self):
        product = {'approval_number': 'synthetic-confirmed-value'}
        row = dict(doc_id='doc', doc_title='current title', source_filename='current.pdf',
                   doc_type='drug_label', source_version_state='current', identity_card_revision=4,
                   identity_card_state='needs_review', _identity_file_matches=True,
                   _identity_automatic_review=True,
                   identity_card_json={'product': product, 'provenance': {
                       'product.approval_number': {'source': 'filename', 'value': 'old.pdf'}}},
                   identity_card_draft_json={'product': {'manufacturer': 'synthetic-draft-value'},
                                             'provenance': {'product.manufacturer': {
                                                 'source': 'title', 'value': 'old title'}}})
        with patch('app.api.v1.library.get_file_or_raise', return_value={'doc_id': 'doc'}) as acl, \
                patch('app.services.document_identity_service.load_document', return_value=row), \
                patch('app.services.document_identity_service.fetch_all', return_value=[]), \
                patch('app.services.document_identity_service.fetch_one', return_value=None):
            for role in ('member', 'admin'):
                with self.subTest(role=role):
                    self.user = CurrentUser(role, role, 'Test User', 'debug')
                    result = self.client.get('/library/files/f/identity')
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(acl.call_args.kwargs['is_admin'], role == 'admin')
                    view = result.json()['data']
                    self.assertEqual(view['state'], 'confirmed')
                    self.assertEqual(view['card']['product'], product)
                    self.assertEqual(view['stale_filename_fields'], ['product.manufacturer'])
                    self.assertEqual(view['confirmed_stale_filename_fields'], ['product.approval_number'])

    def test_identity_and_label_filters_preserve_visibility_and_pagination(self):
        from app.services.library_file_service import list_library_files
        with patch('app.services.library_file_service._visibility_where',return_value=('f.owner_user_id=%s',['member'])), patch('app.services.library_file_service.fetch_one',return_value={'total':0}) as one, patch('app.services.library_file_service.fetch_all',return_value=[]) as all_rows:
            list_library_files(self.db,user_id='member',identity_state='awaiting_review',doc_type='drug_label',page=2,page_size=10)
            count_sql=one.call_args.args[1];data_sql=all_rows.call_args.args[1]
            for query in (count_sql,data_sql):
                self.assertIn('f.owner_user_id=%s',query)
                self.assertIn("kd.doc_id IS NOT NULL AND NOT",query)
                self.assertIn("ir.source_file_id=kd.source_file_id",query)
                self.assertIn("ie.reason='canonical activation'",query)
                self.assertNotIn('=kd.active_retrieval_projection_id',query)
                self.assertIn("identity_card_draft_json->'proposed_changes'->>'doc_type'='drug_label'",query)
            self.assertEqual(all_rows.call_args.args[2][-2:],(10,10))
        with self.assertRaisesRegex(ValueError,'INVALID_IDENTITY_STATE_FILTER'):
            list_library_files(self.db,user_id='admin',is_admin=True,identity_state='unsafe')

    def test_version_endpoint_acl_cas_and_authenticated_actor(self):
        body={'action':'stage','operation_id':'stage','reason':'checked','target_file_id':'old','target_revision':3}
        self.user=CurrentUser('viewer','viewer','Viewer','debug')
        self.assertEqual(self.client.post('/library/files/f/identity-version',json=body,headers={'If-Match':'1'}).status_code,403)
        self.user=CurrentUser('admin','admin','Admin','debug')
        self.assertEqual(self.client.post('/library/files/f/identity-version',json=body).status_code,428)
        with patch('app.api.v1.library.get_file_or_raise',side_effect=[{'doc_id':'new'},{'doc_id':'old'}]) as acl, patch('app.api.v1.library.source_version_service.mutate_version',return_value={'revision':2}) as mutation:
            self.assertEqual(self.client.post('/library/files/f/identity-version',json=body,headers={'If-Match':'1'}).status_code,200)
            self.assertEqual(acl.call_count,2)
            self.assertEqual(mutation.call_args.kwargs['actor'],'admin')
            self.assertEqual(mutation.call_args.kwargs['target_doc_id'],'old')
            self.assertEqual(mutation.call_args.kwargs['expected_revision'],1)
        with patch('app.api.v1.library.get_file_or_raise',side_effect=ValueError('FILE_NOT_FOUND')):
            self.assertEqual(self.client.post('/library/files/f/identity-version',json=body,headers={'If-Match':'1'}).status_code,404)

    def test_batch_precheck_cannot_confirm_and_has_admin_gate(self):
        body={'reviewer_kind':'claude_delegate','items':[{'file_id':'f','expected_revision':1,'operation_id':'p','reason':'checked','uncertainties':['unknown']}]}
        self.user=CurrentUser('viewer','viewer','Viewer','debug')
        self.assertEqual(self.client.post('/library/identity/precheck-batch',json=body).status_code,403)
        self.user=CurrentUser('admin','admin','Admin','debug')
        with patch('app.api.v1.library.get_file_or_raise',return_value={'doc_id':'d'}), patch('app.api.v1.library.identity_service.mutate',return_value={'state':'pending'}) as mutation:
            result=self.client.post('/library/identity/precheck-batch',json=body)
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json()['data']['confirmed'],0)
            self.assertEqual(mutation.call_args.kwargs['action'],'precheck')
            self.assertEqual(mutation.call_args.kwargs['reviewer_kind'],'claude_delegate')
            self.assertEqual(mutation.call_args.kwargs['uncertainties'],['unknown'])
        self.assertEqual(self.client.post('/library/identity/precheck-batch',json={**body,'reviewer_kind':'human'}).status_code,422)
        self.assertEqual(self.client.post('/library/identity/precheck-batch',json={**body,'items':body['items']*2}).status_code,422)

    def test_unbacked_seed_routes_are_admin_only_and_reject_backed_alias(self):
        self.user=CurrentUser('viewer','viewer','Viewer','debug')
        self.assertEqual(self.client.get('/library/identity/documents/seed').status_code,403)
        self.user=CurrentUser('admin','admin','Admin','debug')
        with patch('app.core.database.fetch_one',return_value={'doc_id':'d','source_file_id':'f'}):
            self.assertEqual(self.client.get('/library/identity/documents/d').status_code,422)
        self.assertEqual(self.client.post('/library/identity/documents/seed/version',headers={'If-Match':'0'},json={'action':'stage','operation_id':'x','reason':'checked'}).status_code,422)
        invalid={'reviewer_kind':'claude_delegate','items':[{'file_id':'f','doc_id':'seed','expected_revision':0,'operation_id':'x','reason':'checked'}]}
        self.assertEqual(self.client.post('/library/identity/precheck-batch',json=invalid).status_code,422)

    def test_superseded_link_requires_replacement_file_acl(self):
        with patch('app.api.v1.library.identity_service.view',return_value={'replaced_by_doc_id':'new'}), patch('app.core.database.fetch_one',return_value={'source_file_id':'new-file'}), patch('app.api.v1.library.get_file_or_raise',side_effect=[{'doc_id':'old'},{'file_id':'new-file'}]):
            result=self.client.get('/library/files/old-file/identity')
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json()['data']['replacement_file_id'],'new-file')
        with patch('app.api.v1.library.identity_service.view',return_value={'replaced_by_doc_id':'new'}), patch('app.core.database.fetch_one',return_value={'source_file_id':'new-file'}), patch('app.api.v1.library.get_file_or_raise',side_effect=[{'doc_id':'old'},ValueError('FILE_NOT_FOUND')]):
            result=self.client.get('/library/files/old-file/identity')
            self.assertEqual(result.status_code,200)
            self.assertNotIn('replacement_file_id',result.json()['data'])
