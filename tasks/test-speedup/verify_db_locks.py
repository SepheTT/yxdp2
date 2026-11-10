"""Reproduce schema-local fixtures sharing a database-wide migration lock.

Run with the backend venv. Creates only two generated *_test databases; uses
the real startup wrapper, records SQLSTATEs, then drops only its own databases.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/dev"))
from suite_runner import drop_owned_database, isolated_env


def main():
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    token = uuid.uuid4().hex[:10]
    names = [f"yxdp2_suite_lock_{token}_{i}_test" for i in range(2)]
    envs = [isolated_env(name, Path('/tmp') / name) for name in names]
    result = {}
    try:
        parts = conninfo_to_dict(envs[0]["TEST_PG_DSN"])
        parts["dbname"] = "postgres"
        with psycopg.connect(make_conninfo(**parts), autocommit=True) as admin:
            for name in names:
                admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        # Bootstrap in DB 0; use two fresh schemas to reproduce the actual
        # init_pg_tables lock deferral, not a stand-in lock implementation.
        env = envs[0]
        probe = r'''
import json, os
import tests
import psycopg
from psycopg import sql
from sqlalchemy import create_engine, text
from unittest.mock import patch
from app.core import database_pg as db
with psycopg.connect(os.environ['TEST_PG_DSN'], autocommit=True) as owner:
    owner.execute('CREATE SCHEMA lock_owner')
    owner.execute('CREATE SCHEMA lock_waiter')
    owner.execute('SET search_path=lock_owner')
    owner.execute('SELECT pg_advisory_lock(%s)', (db.SCHEMA_MIGRATION_LOCK_ID,))
    engine=create_engine(os.environ['TEST_PG_DSN'].replace('postgresql://','postgresql+psycopg://'),
                         connect_args={'options':'-csearch_path=lock_waiter'})
    with patch.object(db,'get_engine',return_value=engine):
        db.init_pg_tables()
    with engine.connect() as waiter:
        present=waiter.execute(text("SELECT to_regclass('lock_waiter.users')")).scalar()
        try:
            waiter.execute(text('SELECT 1 FROM lock_waiter.users LIMIT 0'))
        except Exception as exc:
            code=getattr(exc.orig,'sqlstate',None)
            waiter.rollback()
        else:
            code=None
    engine.dispose()
    print('LOCK_PROBE='+json.dumps(dict(table_after_deferred_init=present, next_query_sqlstate=code)))
'''
        completed = subprocess.run([sys.executable, '-B', '-c', probe], cwd=ROOT, env=env,
                                   capture_output=True, text=True, timeout=90)
        if completed.returncode:
            raise RuntimeError('startup lock reproduction failed; inspect captured probe')
        line = next(line for line in completed.stdout.splitlines() if line.startswith('LOCK_PROBE='))
        result['same_database_different_schemas'] = json.loads(line.split('=',1)[1])
        result['startup_logged_deferral'] = 'SCHEMA_MIGRATION_DEFERRED' in completed.stdout + completed.stderr
        result['same_database_different_schemas']['missing_relation_reproduced'] = (
            result['same_database_different_schemas']['next_query_sqlstate'] == '42P01')
        with psycopg.connect(envs[0]['TEST_PG_DSN'], autocommit=True) as first, \
             psycopg.connect(envs[1]['TEST_PG_DSN'], autocommit=True) as second:
            first.execute('SELECT pg_advisory_lock(2026040501)')
            acquired = second.execute('SELECT pg_try_advisory_lock(2026040501)').fetchone()[0]
            result['different_databases_same_lock_id_acquired'] = acquired
            if acquired:
                second.execute('SELECT pg_advisory_unlock(2026040501)')
            first.execute('SELECT pg_advisory_unlock(2026040501)')
        result['successful'] = result['same_database_different_schemas']['missing_relation_reproduced'] and acquired
    finally:
        for env, name in zip(envs, names):
            drop_owned_database(env, name)
    print(json.dumps(result, indent=2))
    return int(not result['successful'])


if __name__ == '__main__':
    raise SystemExit(main())
