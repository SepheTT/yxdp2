"""Exercise actual FastAPI auth dependencies against a small isolated test pool."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.api import deps
from app.api.v1 import chat, skill_runs
from app.core import database
from app.core.config import get_settings
from app.services import citation_location_service as locations


class CitationLocationHttpPoolTests(unittest.TestCase):
    def test_audit_wait_does_not_lease_pool_connections(self):
        api = FastAPI()
        api.include_router(skill_runs.router)
        api.include_router(chat.router)
        api.dependency_overrides[skill_runs._require_general_engine] = lambda: None

        @api.get('/pool-probe')
        def probe(conn=Depends(deps.get_db)):
            return conn.execute('SELECT 1 AS value').fetchone()

        ready = [threading.Event(), threading.Event()]
        auditing, release = threading.Event(), threading.Event()
        citation = locations.Citation('doc', 'parse', 'projection', Path('/unused.pdf'),
                                     'pool-fixture', 'title', 'text',
                                     ({'page_no': 1, 'kind': 'full_page'},))
        def user(conn, *_args):
            conn.execute('SELECT 1').fetchone()
            return {'user_id': 'synthetic', 'username': 'synthetic',
                    'role': 'member', 'is_active': True}

        def resolve(conn, *, run_id, **_kwargs):
            conn.execute('SELECT 1').fetchone()
            return SimpleNamespace(citation_pointer={'run_id': run_id})

        def prepare(_conn, pointer, *_args, **_kwargs):
            ready[int(pointer['run_id'])].set()
            return citation

        def run(_citation, pages):
            if not auditing.is_set():
                auditing.set()
                if not release.wait(5):
                    raise AssertionError('test did not release blocked audit')
                raise subprocess.TimeoutExpired('audit', 4)
            return {page: {'status': 'error'} for page in pages}

        def url(index):
            return f'/skill-runs/{index}/knowledge-sources/ref/citation-location'

        locations._audited_pages.clear()
        self.addCleanup(locations._audited_pages.clear)
        with (
            ConnectionPool(get_settings().pg_dsn, min_size=2, max_size=2, timeout=.5,
                           kwargs={'row_factory': dict_row}) as pool,
            patch.object(database, '_pool', pool),
            patch('app.services.auth_service.decode_jwt', return_value={'sub': 'synthetic'}),
            patch('app.services.auth_service.get_user_by_id', side_effect=user),
            patch.object(skill_runs, '_resolve_knowledge_source', side_effect=resolve),
            patch.object(locations, 'prepare_for_view', side_effect=prepare),
            patch.object(locations, '_run_audit', side_effect=run),
            TestClient(api, headers={'Authorization': 'Bearer synthetic'}, raise_server_exceptions=False) as http,
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            pool.wait(timeout=3)
            first = executor.submit(http.get, url(0))
            try:
                self.assertTrue(auditing.wait(3))
                second = executor.submit(http.get, url(1))
                self.assertTrue(ready[1].wait(3))
                # Both HTTP requests have authorized their sources and neither
                # has returned. Ordinary requests must still get a connection.
                self.assertTrue(second.result(timeout=1).json()['suggest_review'])
                ordinary = http.get('/pool-probe')
                self.assertEqual(200, ordinary.status_code)
                self.assertEqual({'value': 1}, ordinary.json())
                self.assertEqual(2, pool.get_stats()['pool_available'])
            finally:
                release.set()
            self.assertTrue(first.result(timeout=5).json()['suggest_review'])
            self.assertTrue(second.result(timeout=1).json()['suggest_review'])
            self.assertEqual(2, pool.get_stats()['pool_available'])
            self.assertEqual(200, http.get(url(0)).status_code)
