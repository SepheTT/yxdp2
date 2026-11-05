"""EX-011: cancellation survives a long host row lock, without model calls."""
from tests.support import test_env  # noqa: F401
import os
import time
import unittest
import uuid
import psycopg
from psycopg.rows import dict_row
from app.api.v1.skill_test import _cancel_saved_version_preview_run
from app.services.deep_agent_tool_runtime_service import _general_run_cancel_requested


class PreviewCancelIntentPG(unittest.TestCase):
    def setUp(self):
        self.dsn = os.environ['TEST_PG_DSN']
        self.schema = 'cancel_intent_' + uuid.uuid4().hex
        self.run_id = uuid.uuid4().hex
        with psycopg.connect(self.dsn) as conn:
            conn.execute(f'CREATE SCHEMA {self.schema}')
            conn.execute(f'SET search_path={self.schema}')
            conn.execute('''CREATE TABLE general_runs(run_id text PRIMARY KEY, user_id text,
                status text, run_purpose text, created_at text, started_at text, parent_run_id text,
                cancel_requested_at timestamptz)''')
            conn.execute('''CREATE TABLE general_run_cancel_intents(run_id text, attempt_key text,
                requested_at timestamptz NOT NULL, reason text, PRIMARY KEY(run_id,attempt_key))''')
            conn.execute("INSERT INTO general_runs VALUES(%s,'owner','running','studio_eval','created','attempt-1',NULL,NULL)", (self.run_id,))
        self.addCleanup(self.cleanup_schema)

    def cleanup_schema(self):
        with psycopg.connect(self.dsn) as conn:
            conn.execute(f'DROP SCHEMA {self.schema} CASCADE')

    def connection(self):
        return psycopg.connect(self.dsn, row_factory=dict_row,
            options=f'-csearch_path={self.schema} -cstatement_timeout=3000')

    def test_stop_is_durable_and_observable_while_host_holds_row_lock(self):
        with self.connection() as host, self.connection() as cancel:
            host.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (self.run_id,))
            before = time.monotonic()
            response = _cancel_saved_version_preview_run(cancel, self.run_id, user_id='owner', is_admin=False)
            self.assertLess(time.monotonic() - before, 2)
            self.assertTrue(response['cancel_requested'])
            self.assertEqual(response['status'], 'running')
            with self.connection() as observer:
                self.assertTrue(observer.execute('SELECT requested_at FROM general_run_cancel_intents WHERE run_id=%s', (self.run_id,)).fetchone())
            self.assertTrue(_general_run_cancel_requested(host, self.run_id))
            host.rollback()
        with self.connection() as retry:
            retry.execute("UPDATE general_runs SET started_at='attempt-2' WHERE run_id=%s", (self.run_id,))
            self.assertTrue(_general_run_cancel_requested(retry, self.run_id), 'claiming a queued run must retain Stop')
            retry.execute("INSERT INTO general_runs VALUES('retry','owner','running','studio_eval','new-created','attempt-2',NULL,NULL)")
            self.assertFalse(_general_run_cancel_requested(retry, 'retry'), 'a new preview must not inherit Stop')

    def test_locked_parent_intent_is_seen_by_descendant(self):
        from app.services.general_run_cancel_service import request_intent
        with self.connection() as conn:
            conn.execute("INSERT INTO general_runs VALUES('child','owner','running','studio_eval','created','child-1',%s,NULL)", (self.run_id,))
            request_intent(conn, self.run_id, reason='user_stop')
            self.assertTrue(_general_run_cancel_requested(conn, 'child'))

    def test_unauthorized_stop_does_not_write_an_intent(self):
        from fastapi import HTTPException
        with self.connection() as conn:
            with self.assertRaises(HTTPException) as caught:
                _cancel_saved_version_preview_run(conn, self.run_id, user_id='other', is_admin=False)
            self.assertEqual(caught.exception.status_code, 404)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_run_cancel_intents').fetchone()['n'], 0)
