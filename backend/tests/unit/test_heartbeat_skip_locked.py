from tests.support import test_env  # noqa: F401
import os
import time
import unittest
import uuid

import psycopg
from psycopg.rows import dict_row

from app.services import general_run_lifecycle_service as lifecycle


class HeartbeatNeverWaitsOnRunRowTests(unittest.TestCase):
    """S3 trial runs 72a87801/b51bf3ca failed: the heartbeat waited on the run
    row the record result contract held and its lock timeout failed the run."""

    def setUp(self):
        self.schema = 'hb_' + uuid.uuid4().hex[:12]
        self.dsn = os.environ['TEST_PG_DSN']
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            conn.execute(f'CREATE SCHEMA {self.schema}')
            self.addCleanup(self.tearDown)
            conn.execute(f'CREATE TABLE {self.schema}.general_runs (run_id text primary key, status text, last_heartbeat_at timestamptz)')
            conn.execute(f"INSERT INTO {self.schema}.general_runs VALUES ('r', 'running', NULL)")

    def tearDown(self):
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS {self.schema} CASCADE')

    def _connect(self):
        conn = psycopg.connect(self.dsn, row_factory=dict_row)
        conn.execute(f'SET search_path TO {self.schema}')
        return conn

    def test_locked_row_is_skipped_without_waiting_then_beats_after_release(self):
        with self._connect() as holder, self._connect() as beater:
            holder.execute("SELECT 1 FROM general_runs WHERE run_id='r' FOR UPDATE")
            beater.execute("SET lock_timeout = '300ms'")
            started = time.monotonic()
            lifecycle._update_heartbeat_sync('r', beater)
            self.assertLess(time.monotonic() - started, 0.3)
            beater.commit()
            holder.commit()
            lifecycle._update_heartbeat_sync('r', beater)
            beater.commit()
            row = beater.execute("SELECT last_heartbeat_at FROM general_runs WHERE run_id='r'").fetchone()
            self.assertIsNotNone(row['last_heartbeat_at'])


if __name__ == '__main__':
    unittest.main()
