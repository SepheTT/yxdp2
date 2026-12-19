"""Exercise actual FastAPI auth dependencies against a small isolated test pool."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg import sql
from psycopg_pool import ConnectionPool

from app.api import deps
from app.api.v1 import chat, skill_runs
from app.core import database
from app.core.config import get_settings
from app.services import citation_location_service as locations
from app.services.source_qa_contract import freeze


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

    def test_two_source_qa_auto_requests_release_real_pool_before_audit(self):
        api = FastAPI()
        api.include_router(chat.router)

        @api.get('/pool-probe')
        def probe(conn=Depends(deps.get_db)):
            return conn.execute('SELECT 1 AS value').fetchone()

        source = {'doc_id': 'doc', 'text': 'synthetic citation', 'page_no': 1}
        contexts = []
        for index in range(2):
            frozen = freeze(question='synthetic question', actor=f'user-{index}', session_id=f'session-{index}',
                            context={'documents': [{'source_document_id': 'doc'}]}, history=[], scope={})
            contexts.append({'source_qa': frozen, 'source_qa_execution': {
                'sources': {'S1': source}, 'result': {'source_ids': ['S1']}}})

        def configure(conn):
            # Each physical connection has the same synthetic rows in local
            # temporary relations. Production and shared test rows are untouched.
            for name in ('users', 'chat_sessions', 'skills', 'skill_installs'):
                table = sql.Identifier(name)
                conn.execute(sql.SQL('CREATE TEMP TABLE {} (LIKE public.{} INCLUDING DEFAULTS)').format(table, table))
            conn.execute('CREATE TEMP TABLE chat_agent_turns (turn_id text, chat_session_id text, dispatch_context_json jsonb)')
            for index, context in enumerate(contexts):
                user, session, turn = f'user-{index}', f'session-{index}', f'turn-{index}'
                conn.execute("INSERT INTO users(user_id,username,password_hash,role,is_active,created_at,updated_at) "
                             "VALUES (%s,%s,'fixture','member',true,'now','now')", (user, user))
                conn.execute("INSERT INTO chat_sessions(session_id,user_id,runtime_kind,created_at,updated_at) "
                             "VALUES (%s,%s,'pi_v1','now','now')", (session, user))
                conn.execute('INSERT INTO chat_agent_turns VALUES (%s,%s,%s)', (turn, session, json.dumps(context)))
            conn.commit()

        owners_checked = threading.Barrier(2)
        actual_owner = chat._require_session_owner
        auditing, release = threading.Event(), threading.Event()
        citation = locations.Citation('doc', 'parse', 'projection', Path('/unused.pdf'),
                                     'source-qa-pool-fixture', 'title', source['text'],
                                     ({'page_no': 1, 'kind': 'full_page'},))

        def synchronize_after_owner(conn, session, user):
            result = actual_owner(conn, session, user)
            owners_checked.wait(5)
            return result

        def revalidate_units(conn, *, context, authorization_context, selected_candidates, cited_version):
            self.assertEqual('doc', context['source_document_id'])
            self.assertEqual([source], selected_candidates)
            self.assertTrue(cited_version)
            self.assertIn(authorization_context.actor_user_id, ('user-0', 'user-1'))
            conn.execute('SELECT 1').fetchone()

        def assert_prepared(conn, pointer, *_args, **_kwargs):
            self.assertEqual(source, pointer)
            conn.execute('SELECT 1').fetchone()
            return citation

        def run_audit(_citation, pages):
            auditing.set()
            if not release.wait(8):
                raise AssertionError('test did not release blocked audit')
            raise subprocess.TimeoutExpired('audit', 4)

        def request(index):
            return http.get(f'/chat/sessions/session-{index}/source-qa/turn-{index}/sources/S1/citation-location',
                            headers={'Authorization': f'Bearer user-{index}'})

        locations._audited_pages.clear()
        self.addCleanup(locations._audited_pages.clear)
        with (
            ConnectionPool(get_settings().pg_dsn, min_size=2, max_size=2, timeout=1,
                           kwargs={'row_factory': dict_row}, configure=configure) as pool,
            patch.object(database, '_pool', pool),
            patch.object(database, 'get_settings', return_value=replace(get_settings(), pg_timeout_seconds=1)),
            patch('app.services.auth_service.decode_jwt', side_effect=lambda token: {'sub': token}),
            patch.object(chat, '_require_session_owner', side_effect=synchronize_after_owner),
            patch('app.services.document_source_reading_service.revalidate_selected_query_units', side_effect=revalidate_units),
            patch.object(locations, 'prepare_for_view', side_effect=assert_prepared),
            patch.object(locations, '_run_audit', side_effect=run_audit),
            TestClient(api, raise_server_exceptions=False) as http,
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            pool.wait(timeout=5)
            baseline = pool.get_stats().get('requests_num', 0)
            futures = [executor.submit(request, index) for index in range(2)]
            try:
                self.assertTrue(auditing.wait(5))
                done, waiting = wait(futures, timeout=3, return_when=FIRST_COMPLETED)
                self.assertEqual(1, len(done))
                self.assertEqual(1, len(waiting))
                response = next(iter(done)).result()
                self.assertEqual(200, response.status_code)
                self.assertTrue(response.json()['suggest_review'])
                # 2 auth + 2 owner/turn/source leases, zero nested acquisitions.
                self.assertEqual(4, pool.get_stats()['requests_num'] - baseline)
                self.assertEqual(2, pool.get_stats()['pool_available'])
                ordinary = http.get('/pool-probe')
                self.assertEqual(200, ordinary.status_code)
                self.assertEqual({'value': 1}, ordinary.json())
            finally:
                release.set()
            for future in futures:
                response = future.result(timeout=5)
                self.assertEqual(200, response.status_code)
                self.assertTrue(response.json()['suggest_review'])
            self.assertEqual(2, pool.get_stats()['pool_available'])
