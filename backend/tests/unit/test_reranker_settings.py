import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch, Mock
from app.services import reranker_settings_service as service
from app.retrieval import reranker as runtime

class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.env = SimpleNamespace(reranker_enabled=True, reranker_backend='local', reranker_model_name='/models/bge', reranker_use_fp16=False, reranker_api_base='', reranker_api_key='', reranker_request_timeout_seconds=15)
        self.p = patch.object(service, 'get_settings', return_value=self.env); self.p.start(); self.addCleanup(self.p.stop)

    def test_save_encrypts_and_never_returns_secret(self):
        manager = Mock(); manager.encrypt.return_value = 'cipher'
        with patch.object(service, 'fetch_one', return_value=None), patch.object(service, 'execute') as write, patch.object(service, 'get_key_manager', return_value=manager):
            result = service.update_reranker_settings(object(), backend='remote', api_base='https://example.org/v1', model_name='bge-reranker-v2-m3', timeout_seconds=12, api_key='secret', version=0, updated_by='admin')
        manager.encrypt.assert_called_once_with('secret')
        self.assertNotIn('secret', json.dumps(result)); self.assertNotIn('cipher', json.dumps(result))
        self.assertTrue(result['key_configured']); self.assertEqual(result['version'], 1)
        self.assertEqual(json.loads(write.call_args.args[2][1])['api_key_cipher'], 'cipher')

    def test_conflict_and_changed_destination_require_new_key(self):
        row = dict(schema_version=1, backend='remote', api_base='https://old.example/v1', model_name='bge-reranker-v2-m3', timeout_seconds=15, version=2, api_key_cipher='cipher')
        with patch.object(service, 'fetch_one', return_value={'setting_value_json': json.dumps(row)}), patch.object(service, 'execute'):
            for version in (1, 2):
                with self.assertRaises(ValueError):
                    service.update_reranker_settings(object(), backend='remote', api_base='https://new.example/v1', model_name='bge-reranker-v2-m3', timeout_seconds=12, api_key=None, version=version, updated_by='admin')

    def test_read_failure_does_not_restore_environment_destination(self):
        self.env.reranker_backend = 'remote'; self.env.reranker_api_key = 'secret'
        with patch.object(service, 'fetch_one', side_effect=RuntimeError('db failure')):
            cfg = service.resolve_reranker_settings(object())
        self.assertFalse(cfg.reranker_enabled); self.assertEqual(cfg.reranker_api_key, '')

    def test_remote_does_not_replace_local_cached_model(self):
        local = Mock()
        remote = service.RerankerConfig(True, 'remote', 'bge-reranker-v2-m3', False, 'https://example.org/v1', 15, 'secret')
        with patch.object(runtime, '_reranker', local):
            self.assertIs(runtime._get_reranker(self.env), local)
            self.assertIsInstance(runtime._get_reranker(remote), service.RemoteReranker)
            self.assertIs(runtime._get_reranker(self.env), local)

    def test_scoring_uses_supplied_snapshot(self):
        scorer = Mock(); scorer.compute_score.return_value = [.9]
        with patch.object(runtime, 'get_settings', side_effect=AssertionError('must not reread')), patch.object(runtime, '_get_reranker', return_value=scorer) as get:
            result = runtime.rerank('q', [{'text':'d'}], runtime_settings=self.env)
        get.assert_called_once_with(self.env); self.assertEqual(result[0]['_rerank_score'], .9)

if __name__ == '__main__': unittest.main()

class ApiTests(unittest.TestCase):
    def test_admin_endpoints_and_save_payload(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.v1 import settings as api
        app = FastAPI(); app.include_router(api.router)
        routes = [r for r in app.routes if getattr(r, 'path', '').startswith('/settings/reranker')]
        self.assertEqual(len(routes), 3)
        for route in routes:
            auth = next(d.call for d in route.dependant.dependencies if d.name == 'current_user')
            app.dependency_overrides[auth] = lambda: SimpleNamespace(user_id='admin')
        app.dependency_overrides[api.get_db] = lambda: object()
        with patch.object(service, 'update_reranker_settings', return_value={'backend':'local'}) as save:
            response = TestClient(app).put('/settings/reranker', json={'backend':'local','version':0})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(save.call_args.kwargs['updated_by'], 'admin')
        self.assertEqual(TestClient(app).put('/settings/reranker', json={'backend':'local','version':0,'extra':'bad'}).status_code, 422)
