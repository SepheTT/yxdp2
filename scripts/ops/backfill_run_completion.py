#!/usr/bin/env python3
"""One-time resumable run-list projection. Does not load application settings.

Pass a libpq service/DSN through PG* process settings, never a command-line secret.
Rows are read one at a time and committed in bounded batches. Run once after all
writers have upgraded; repeat safely to fill any remaining NULL projections.
"""
from __future__ import annotations

import argparse
import json
import time

import psycopg
from psycopg.rows import dict_row

from app.services.general_run_persistence import SOURCE_COLUMNS, persist_completion

SCHEMA = (
    'ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS completion_state VARCHAR',
    'ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS limit_codes TEXT[]',
    'ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS completion_summary_json TEXT',
)
INDEXES = (
    'CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_general_runs_completion ON general_runs(completion_state,created_at)',
    'CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_general_runs_limit_codes ON general_runs USING gin(limit_codes)',
)


def install_schema(conn):
    # Avoid reacquiring an exclusive table lock on subsequent invocations.
    columns = {row['attname'] for row in conn.execute(
        "SELECT attname FROM pg_attribute WHERE attrelid=to_regclass('general_runs') AND NOT attisdropped").fetchall()}
    missing = [sql for sql, name in zip(SCHEMA,
        ('completion_state', 'limit_codes', 'completion_summary_json')) if name not in columns]
    if missing:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='2s'")
            for sql in missing:
                conn.execute(sql)
    for sql, name in zip(INDEXES, ('idx_general_runs_completion', 'idx_general_runs_limit_codes')):
        existing = conn.execute('SELECT indisvalid FROM pg_index WHERE indexrelid=to_regclass(%s)', (name,)).fetchone()
        if existing and not existing['indisvalid']:
            # A cancelled concurrent build leaves an invalid index. Only these
            # two script-owned names may be removed, then rebuilt on retry.
            conn.execute('DROP INDEX CONCURRENTLY ' + name)
        conn.execute(sql)


def backfill(conn, *, batch_size=25, max_batches=None):
    if batch_size < 1:
        raise ValueError('batch_size_must_be_positive')
    processed = batches = 0
    while max_batches is None or batches < max_batches:
        with conn.transaction():
            # Lock only identifiers first; transfer/decode one large row at a
            # time. SKIP LOCKED never waits on a live run, and repeat runs fill
            # any rows skipped by an earlier pass.
            ids = conn.execute('''SELECT run_id FROM general_runs
                WHERE completion_state IS NULL ORDER BY run_id LIMIT %s
                FOR UPDATE SKIP LOCKED''', (batch_size,)).fetchall()
            for item in ids:
                row = conn.execute('SELECT run_id,' + ','.join(SOURCE_COLUMNS) +
                    ' FROM general_runs WHERE run_id=%s', (item['run_id'],)).fetchone()
                persist_completion(conn, row)
                del row
        if not ids:
            break
        processed += len(ids)
        batches += 1
    return dict(processed=processed, batches=batches)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install-schema', action='store_true')
    parser.add_argument('--batch-size', type=int, default=25)
    parser.add_argument('--max-batches', type=int)
    args = parser.parse_args()
    start = time.monotonic()
    # libpq reads process PG* settings only. No config/.env/secrets file is read.
    with psycopg.connect('', autocommit=True, row_factory=dict_row,
            application_name='run-completion-backfill',
            options='-c statement_timeout=60s -c lock_timeout=2s') as conn:
        conn.execute("SET statement_timeout='60s'")
        backend_pid = conn.info.backend_pid
        if args.install_schema:
            install_schema(conn)
        result = backfill(conn, batch_size=args.batch_size, max_batches=args.max_batches)
        result['remaining'] = conn.execute('SELECT count(*) AS n FROM general_runs WHERE completion_state IS NULL').fetchone()['n']
        result['seconds'] = round(time.monotonic()-start, 3)
        print(json.dumps(result))
    with psycopg.connect('', autocommit=True, options='-c statement_timeout=60s') as monitor:
        monitor.execute("SET statement_timeout='60s'")
        remaining = monitor.execute("SELECT count(*) FROM pg_stat_activity WHERE pid=%s AND state<>'idle'", (backend_pid,)).fetchone()[0]
        if remaining:
            raise RuntimeError('backfill_connection_still_active')


if __name__ == '__main__':
    main()
