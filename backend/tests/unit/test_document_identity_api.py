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

    def test_identity_and_label_filters_preserve_visibility_and_pagination(self):
        from app.services.library_file_service import list_library_files
        with patch('app.services.library_file_service._visibility_where',return_value=('f.owner_user_id=%s',['member'])), patch('app.services.library_file_service.fetch_one',return_value={'total':0}) as one, patch('app.services.library_file_service.fetch_all',return_value=[]) as all_rows:
            list_library_files(self.db,user_id='member',identity_state='awaiting_review',doc_type='drug_label',page=2,page_size=10)
            count_sql=one.call_args.args[1];data_sql=all_rows.call_args.args[1]
            for query in (count_sql,data_sql):
                self.assertIn('f.owner_user_id=%s',query)
                self.assertIn("kd.identity_card_state<>'confirmed'",query)
                self.assertIn('active_retrieval_projection_id',query)
                self.assertIn("identity_card_draft_json->'proposed_changes'->>'doc_type'='drug_label'",query)
            self.assertEqual(all_rows.call_args.args[2][-2:],(10,10))
        with self.assertRaisesRegex(ValueError,'INVALID_IDENTITY_STATE_FILTER'):
            list_library_files(self.db,user_id='admin',is_admin=True,identity_state='unsafe')
