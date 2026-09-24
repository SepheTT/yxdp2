"""Explicit isolated PostgreSQL test; never uses the application's default DSN."""
import json
import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import psycopg
from psycopg.rows import dict_row
from app.services import reranker_settings_service as service

@unittest.skipUnless(os.getenv('RERANKER_TEST_PG_DSN'), 'requires dedicated test database')
class StorageTests(unittest.TestCase):
    def test_committed_switch_is_visible_to_another_process_and_stale_save_rejected(self):
        dsn = os.environ['RERANKER_TEST_PG_DSN']
        env = SimpleNamespace(reranker_enabled=True, reranker_backend='local', reranker_model_name='/test/local', reranker_use_fp16=False, reranker_api_base='', reranker_api_key='', reranker_request_timeout_seconds=15)
        with psycopg.connect(dsn, row_factory=dict_row) as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS system_settings (setting_key text PRIMARY KEY, setting_value_json text NOT NULL, updated_at text NOT NULL, updated_by text)')
            with patch.object(service, 'get_settings', return_value=env):
                before = service.get_reranker_settings(conn)
                service.update_reranker_settings(conn, backend='remote', api_base='https://example.org/v1', model_name='bge-reranker-v2-m3', timeout_seconds=12, api_key='synthetic-test-key', version=before['version'], updated_by='test-admin')
        code = '''
import os, json, psycopg
from psycopg.rows import dict_row
from app.services.reranker_settings_service import resolve_reranker_settings
with psycopg.connect(os.environ['RERANKER_TEST_PG_DSN'], row_factory=dict_row) as conn:
 c=resolve_reranker_settings(conn)
 assert c.reranker_api_key == 'synthetic-test-key'
 print(json.dumps({'backend':c.reranker_backend,'version':c.config_version}))
'''
        observed = json.loads(subprocess.check_output([sys.executable, '-c', code], env=os.environ))
        self.assertEqual(observed, {'backend':'remote','version':before['version']+1})
        with psycopg.connect(dsn, row_factory=dict_row) as conn, patch.object(service, 'get_settings', return_value=env):
            with self.assertRaises(ValueError):
                service.update_reranker_settings(conn, backend='local', api_base='https://example.org/v1', model_name='bge-reranker-v2-m3', timeout_seconds=12, api_key=None, version=before['version'], updated_by='test-admin')
            service.update_reranker_settings(conn, backend='local', api_base='https://example.org/v1', model_name='bge-reranker-v2-m3', timeout_seconds=12, api_key=None, version=observed['version'], updated_by='test-admin')
        with psycopg.connect(dsn, row_factory=dict_row) as conn, patch.object(service, 'get_settings', return_value=env):
            cfg = service.resolve_reranker_settings(conn)
            self.assertEqual(cfg.reranker_backend, 'local')
            self.assertEqual(cfg.reranker_api_key, '')
            self.assertNotIn('synthetic-test-key', json.dumps(service.get_reranker_settings(conn)))
