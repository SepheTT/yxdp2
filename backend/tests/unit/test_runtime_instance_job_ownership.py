"""Real PostgreSQL ownership gates, with two schemas and shared domain tables."""
from tests.support import test_env  # noqa: F401

import asyncio
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import os
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import uuid

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.services import agent_runtime_async_tool_service as async_tools
from app.services import agent_default_tool_executor_service as executor
from app.services import agent_runtime_job_ownership_service as ownership


class RuntimeInstanceJobOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        prefix = 'rti_' + uuid.uuid4().hex[:12]
        self.shared, self.a, self.b = (prefix + suffix for suffix in ('_shared', '_a', '_b'))
        for schema in (self.shared, self.a, self.b):
            self.conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        self.conn.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(self.shared)))
        self.conn.execute('''CREATE TABLE agent_run_bindings
            (run_id text PRIMARY KEY, session_id text, attempt_id text);
            CREATE TABLE agent_session_bindings
            (session_id text PRIMARY KEY, subject_user_id text, department_id text,
             resource_id text, resource_kind text, runtime_profile text);
            CREATE TABLE agent_host_runs
            (runtime_run_id text PRIMARY KEY, attempt_id text, state text,
             state_version bigint DEFAULT 1, current_round bigint DEFAULT 1,
             capability_state_json jsonb, orchestration_state_json jsonb,
             runtime_counters_json jsonb, frozen_target_json jsonb DEFAULT '{}',
             sandbox_workspace_ref text, updated_at timestamptz, last_heartbeat_at timestamptz);
            CREATE TABLE domain_tool_invocations
            (invocation_id uuid PRIMARY KEY, run_id text, attempt_id text,
             replay_policy text, tool_name text, args_json jsonb DEFAULT '{}',
             deadline_at timestamptz, created_at timestamptz);
            CREATE TABLE domain_tool_jobs
            (invocation_id uuid PRIMARY KEY, state text, updated_at timestamptz,
             started_at timestamptz, terminal_at timestamptz, lease_owner_id text,
             lease_expires_at timestamptz, cancel_requested_at timestamptz, error_code text);
            CREATE TABLE domain_tool_receipts
            (invocation_id uuid PRIMARY KEY, receipt_id text)''')
        for schema in (self.a, self.b):
            self.conn.execute(sql.SQL('''CREATE TABLE {}.agent_operation_index
                (run_id text PRIMARY KEY, session_id text)''').format(sql.Identifier(schema)))
        self.now = datetime.now(timezone.utc)
        self.ia, self.ib = self.seed(self.a), self.seed(self.b)
        self.conn.commit()
        self.addCleanup(self.cleanup_schemas)

    def cleanup_schemas(self):
        self.conn.rollback()
        for schema in (self.shared, self.a, self.b):
            self.conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        self.conn.commit()

    def seed(self, schema, state='accepted', replay='safe', receipt=False):
        invocation_id = str(uuid.uuid4())
        run_id, session_id = 'run-' + invocation_id, 'session-' + invocation_id
        self.conn.execute('INSERT INTO agent_run_bindings VALUES (%s,%s,%s)', (run_id, session_id, 'attempt'))
        self.conn.execute('INSERT INTO agent_session_bindings VALUES (%s,%s,%s,%s,%s,%s)',
                          (session_id, 'synthetic-user', 'synthetic-dept', 'synthetic-chat', 'chat_session', 'default_agent_v1'))
        self.conn.execute("INSERT INTO agent_host_runs (runtime_run_id,attempt_id,state) VALUES (%s,'attempt','active')", (run_id,))
        self.conn.execute('INSERT INTO domain_tool_invocations VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
                          (invocation_id, run_id, 'attempt', replay, 'list_skills', '{}', self.now + timedelta(seconds=30), self.now))
        self.conn.execute('INSERT INTO domain_tool_jobs (invocation_id,state,updated_at,lease_expires_at,terminal_at) VALUES (%s,%s,%s,%s,%s)',
                          (invocation_id, state, self.now, self.now - timedelta(seconds=1), self.now if state == 'terminal' else None))
        if schema is not None:
            self.conn.execute(sql.SQL('INSERT INTO {}.agent_operation_index VALUES (%s,%s)').format(sql.Identifier(schema)), (run_id, session_id))
        if receipt:
            self.conn.execute('INSERT INTO domain_tool_receipts VALUES (%s,%s)', (invocation_id, 'synthetic-receipt'))
        return invocation_id

    def instance(self, schema):
        return patch.object(ownership, 'get_settings', return_value=SimpleNamespace(agent_runtime_pg_schema=schema))

    def job(self, invocation_id):
        return self.conn.execute('SELECT * FROM domain_tool_jobs WHERE invocation_id=%s', (invocation_id,)).fetchone()

    def test_two_instances_recover_only_own_jobs_before_limit(self):
        # A foreign backlog sorts first; it must not consume the local limit.
        self.conn.execute('UPDATE domain_tool_jobs SET updated_at=%s WHERE invocation_id=%s',
                          (self.now - timedelta(minutes=1), self.ib))
        before_b = self.job(self.ib)
        with self.instance(self.a):
            self.assertEqual([self.ia], async_tools.reconcile_async_tool_jobs(self.conn, now=self.now, limit=1))
        self.assertEqual(before_b, self.job(self.ib))
        with self.instance(self.b):
            self.assertEqual([self.ib], async_tools.reconcile_async_tool_jobs(self.conn, now=self.now, limit=1))

    def test_foreign_recovery_states_and_hosts_are_untouched(self):
        foreign = [self.seed(self.b, state, replay, receipt) for state, replay, receipt in (
            ('running', 'safe', False), ('running', 'never', False),
            ('terminal', 'safe', False), ('accepted', 'safe', True))]
        before = [self.job(i) for i in foreign]
        hosts = self.conn.execute('SELECT * FROM agent_host_runs ORDER BY runtime_run_id').fetchall()
        with self.instance(self.a):
            self.assertEqual([self.ia], async_tools.reconcile_async_tool_jobs(self.conn, now=self.now))
        self.assertEqual(before, [self.job(i) for i in foreign])
        self.assertEqual(hosts, self.conn.execute('SELECT * FROM agent_host_runs ORDER BY runtime_run_id').fetchall())

    def test_workers_claim_only_own_jobs(self):
        before_b = self.job(self.ib)
        with self.instance(self.a):
            self.assertIsNone(executor.claim_agent_runtime_tool_job(self.conn, invocation_id=self.ib, worker_id='A', now=self.now))
            self.assertIsNotNone(executor.claim_agent_runtime_tool_job(self.conn, invocation_id=self.ia, worker_id='A', now=self.now))
        self.assertEqual(before_b, self.job(self.ib))
        with self.instance(self.b):
            self.assertIsNone(executor.claim_agent_runtime_tool_job(self.conn, invocation_id=self.ia, worker_id='B', now=self.now))
            self.assertIsNotNone(executor.claim_agent_runtime_tool_job(self.conn, invocation_id=self.ib, worker_id='B', now=self.now))
        self.assertEqual('A', self.job(self.ia)['lease_owner_id'])
        self.assertEqual('B', self.job(self.ib)['lease_owner_id'])

    def test_misrouted_queue_delivery_never_dispatches_or_writes_receipt(self):
        before = self.job(self.ib)
        with self.instance(self.a), patch.object(executor, 'get_conn', side_effect=lambda: nullcontext(self.conn)), \
             patch.object(executor, '_dispatch') as dispatch, patch.object(executor, 'write_tool_receipt') as receipt:
            result = executor.execute_agent_runtime_tool_job_sync(self.ib, worker_id='A')
        self.assertFalse(result['claimed'])
        dispatch.assert_not_called()
        receipt.assert_not_called()
        self.assertEqual(before, self.job(self.ib))

    def test_foreign_job_is_not_locked(self):
        with self.instance(self.a):
            self.assertIsNone(executor.claim_agent_runtime_tool_job(self.conn, invocation_id=self.ib, worker_id='A'))
            async_tools.reconcile_async_tool_jobs(self.conn, now=self.now)
        with psycopg.connect(os.environ['TEST_PG_DSN']) as other:
            other.execute(sql.SQL('SELECT * FROM {}.domain_tool_jobs WHERE invocation_id=%s FOR UPDATE NOWAIT').format(sql.Identifier(self.shared)), (self.ib,))

    def test_enqueue_filters_foreign_ids_and_keeps_input_order(self):
        with self.instance(self.a):
            self.assertEqual([self.ia], ownership.owned_tool_invocation_ids(self.conn, [self.ib, self.ia]))
        redis = SimpleNamespace(enqueue_job=AsyncMock(return_value=object()), close=AsyncMock())
        with self.instance(self.a), patch.object(executor, 'get_conn', side_effect=lambda: nullcontext(self.conn)), \
             patch('arq.create_pool', AsyncMock(return_value=redis)):
            self.assertEqual(1, asyncio.run(executor.enqueue_agent_runtime_tool_jobs([self.ib, self.ia])))
        redis.enqueue_job.assert_awaited_once_with('run_agent_runtime_tool_job', self.ia, _job_id='agent-tool:' + self.ia)
        redis.close.assert_awaited_once()

    def test_foreign_single_enqueue_does_not_open_redis(self):
        with self.instance(self.a), patch.object(executor, 'get_conn', side_effect=lambda: nullcontext(self.conn)), \
             patch('arq.create_pool', AsyncMock()) as pool:
            self.assertFalse(asyncio.run(executor.enqueue_agent_runtime_tool_job(self.ib)))
        pool.assert_not_called()

    def test_single_instance_legacy_rows_need_no_owner_field_or_causal_entry(self):
        # These rows have no new owner metadata and no agent_entries table.
        with self.instance(self.a):
            self.assertEqual([self.ia], async_tools.reconcile_async_tool_jobs(self.conn, now=self.now))
            self.assertIsNotNone(executor.claim_agent_runtime_tool_job(self.conn, invocation_id=self.ia, worker_id='sole', now=self.now))

    def test_own_never_replay_still_blocks(self):
        own = self.seed(self.a, 'running', 'never')
        with self.instance(self.a):
            async_tools.reconcile_async_tool_jobs(self.conn, now=self.now)
        self.assertEqual('suspended_manual', self.job(own)['state'])
        self.assertEqual('agent_tool_unknown_effect', self.job(own)['error_code'])

    def test_missing_runtime_or_wrong_session_never_falls_back_to_default(self):
        orphan = self.seed(None)
        self.conn.execute(sql.SQL('UPDATE {}.agent_operation_index SET session_id=%s WHERE run_id=(SELECT run_id FROM domain_tool_invocations WHERE invocation_id=%s)').format(sql.Identifier(self.a)), ('wrong-session', self.ia))
        before = [self.job(i) for i in (orphan, self.ia, self.ib)]
        with self.instance(self.a):
            self.assertEqual([], async_tools.reconcile_async_tool_jobs(self.conn, now=self.now))
            self.assertIsNone(executor.claim_agent_runtime_tool_job(self.conn, invocation_id=orphan, worker_id='A'))
        self.assertEqual(before, [self.job(i) for i in (orphan, self.ia, self.ib)])

    def test_foreign_cancel_and_expiry_leave_job_untouched(self):
        before = self.job(self.ib)
        with self.instance(self.a):
            self.assertIsNone(executor.expire_safe_read_tool(self.conn, invocation_id=self.ib))
            with self.assertRaises(async_tools.AgentAsyncToolError) as caught:
                async_tools.request_async_tool_cancel(self.conn, invocation_id=self.ib)
        self.assertEqual(404, caught.exception.status_code)
        self.assertEqual(before, self.job(self.ib))

    def test_default_schema_and_invalid_identifier(self):
        with self.instance('agent_runtime'):
            self.assertIn('"agent_runtime".agent_operation_index', ownership.owned_tool_invocation_sql())
        with self.instance('invalid.schema'):
            with self.assertRaisesRegex(ValueError, 'agent_runtime_pg_schema_invalid'):
                ownership.owned_tool_invocation_sql()
