"""Chat list projection only; no database, model calls or business assets."""
import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1 import skills as api
from app.schemas.auth import CurrentUser


class ChatSkillListTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(api.router, prefix='/api/v1')
        self.app.dependency_overrides[get_db] = lambda: MagicMock()
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id='synthetic-user', role='member', display_name='合成用户', auth_method='test')

    def test_chat_excludes_structural_wrappers_and_keeps_ordinary_workflows(self):
        items = [dict(skill_id=sid, skill_name=name) for sid, name in [
            ('single', '单份技能'), ('wrapper', '任意名称'), ('table-wrapper', '表格入口'),
            ('workflow', '普通工作流-病历批量')]]
        versions = [dict(skill_id=sid, skill_version_id=sid + '-v1')
                    for sid in ['wrapper', 'table-wrapper', 'workflow']]
        with patch.object(api, 'list_skills', return_value=items), \
                patch.object(api, 'fetch_all', return_value=versions) as fetch, \
                patch('app.services.platform_batch_wrapper.platform_batch_wrapper_child',
                      side_effect=[('single', 'single-v1'), ('table', 'table-v1'), None]) as identify:
            response = TestClient(self.app).get(
                '/api/v1/skills?active_published=true&exclude_batch_wrappers=true')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['skill_id'] for item in response.json()['data']], ['single', 'workflow'])
        self.assertEqual(identify.call_count, 3)
        self.assertIn('SELECT DISTINCT ON (skill_id)', fetch.call_args.args[1])
        self.assertIn('is_published=1', fetch.call_args.args[1])
        self.assertIn('ORDER BY skill_id,created_at DESC,skill_version_id DESC', fetch.call_args.args[1])
        self.assertEqual(fetch.call_args.args[2], ([item['skill_id'] for item in items],))

    def test_other_lists_keep_wrappers_without_extra_version_queries(self):
        items = [dict(skill_id='wrapper', skill_name='批量入口')]
        with patch.object(api, 'list_skills', return_value=items), \
                patch.object(api, 'fetch_all') as fetch:
            response = TestClient(self.app).get('/api/v1/skills?active_published=true')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data'], items)
        fetch.assert_not_called()

    def test_empty_chat_list_skips_version_queries(self):
        with patch.object(api, 'list_skills', return_value=[]), \
                patch.object(api, 'fetch_all') as fetch:
            response = TestClient(self.app).get('/api/v1/skills?exclude_batch_wrappers=true')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data'], [])
        fetch.assert_not_called()
