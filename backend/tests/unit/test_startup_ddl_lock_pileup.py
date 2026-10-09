"""Real PostgreSQL regressions for startup DDL/auth lock chains."""
import threading
import os
import time
import unittest
import uuid

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from unittest.mock import patch

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus
from sqlalchemy import create_engine, event, text

from app.core import database_pg as db
from app.core.database import get_conn
from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser


class StartupDDLLockTests(unittest.TestCase):
    def test_target_schema_with_user_reader_does_not_issue_user_ddl(self):
        issued = []
        engine = db.get_engine()
        def capture(conn, cursor, statement, parameters, context, many):
            if 'ALTER TABLE users' in statement:
                issued.append(statement)
        event.listen(engine, 'before_cursor_execute', capture)
        try:
            with get_conn() as reader:
                reader.execute('SELECT * FROM users LIMIT 1')
                # Bound the old implementation too, so this regression cannot hang.
                with patch.object(db, 'get_engine', return_value=engine):
                    def ceiling(raw_conn, record, proxy):
                        with raw_conn.cursor() as cursor:
                            cursor.execute("SET statement_timeout='3s'")
                        raw_conn.commit()
                    event.listen(engine, 'checkout', ceiling)
                    try:
                        db.init_pg_tables()
                    finally:
                        event.remove(engine, 'checkout', ceiling)
                        with engine.connect() as setter:
                            setter.execute(text("SET statement_timeout=0")); setter.commit()
                reader.rollback()
            self.assertEqual(issued, [])
        finally:
            event.remove(engine, 'before_cursor_execute', capture)

    def test_auth_finishes_transaction_before_downstream_wait(self):
        with get_conn() as conn:
            conn.execute('SELECT * FROM users LIMIT 1')
            user = CurrentUser(user_id='offline', role='member', display_name='Offline', auth_method='jwt')
            with patch('app.api.deps._resolve_current_user', return_value=user):
                self.assertEqual(get_current_user(authorization=None, x_user_id=None, conn=conn), user)
            self.assertEqual(conn.info.transaction_status, TransactionStatus.IDLE)

    def test_required_user_ddl_times_out_logs_and_next_start_retries(self):
        engine = db.get_engine()
        with engine.begin() as c:
            c.execute(text("ALTER TABLE users ALTER COLUMN access_profile SET DEFAULT 'legacy'"))
        try:
            with get_conn() as reader:
                reader.execute('SELECT * FROM users LIMIT 1')
                started = time.monotonic()
                with self.assertLogs(db.logger, level='WARNING') as logs:
                    db.init_pg_tables()
                self.assertLess(time.monotonic() - started, 2)
                self.assertIn('SCHEMA_MIGRATION_DEFERRED', '\n'.join(logs.output))
                with get_conn() as service:
                    service.execute('SELECT * FROM users LIMIT 1')
                    service.execute('SELECT * FROM chat_agent_turns LIMIT 1')
                    service.execute('SELECT * FROM encounter_versions LIMIT 1')
                with engine.connect() as c:
                    self.assertEqual(c.execute(text("SELECT column_default FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='users' AND column_name='access_profile'")).scalar_one(), "'legacy'::character varying")
                reader.rollback()
            db.init_pg_tables()
            with engine.connect() as c:
                self.assertTrue(db._startup_ddl_satisfied(c, "ALTER TABLE users ALTER COLUMN access_profile SET DEFAULT 'standard'"))
        finally:
            with engine.begin() as c:
                c.execute(text("ALTER TABLE users ALTER COLUMN access_profile SET DEFAULT 'standard'"))

    def test_target_schema_does_not_lock_any_existing_business_table(self):
        with get_conn() as reader:
            tables = reader.execute("SELECT relname AS tablename FROM pg_class WHERE relnamespace=current_schema()::regnamespace AND relkind IN ('r','v')").fetchall()
            for row in tables:
                reader.execute(sql.SQL('SELECT 1 FROM {} LIMIT 0').format(sql.Identifier(row['tablename'])))
            with patch.object(db.logger, 'warning') as warning:
                db.init_pg_tables()
            warning.assert_not_called()
            reader.rollback()

    def test_auth_failure_releases_read_transaction(self):
        with get_conn() as conn:
            conn.execute('SELECT * FROM users LIMIT 1')
            with patch('app.api.deps._resolve_current_user', side_effect=ValueError('rejected')):
                with self.assertRaises(ValueError):
                    get_current_user(authorization=None, x_user_id=None, conn=conn)
            self.assertEqual(conn.info.transaction_status, TransactionStatus.IDLE)

    def test_multiple_services_serialize_across_commits(self):
        entered = threading.Event()
        release = threading.Event()
        second_entered = threading.Event()
        failures = []
        def first():
            try:
                with db._startup_schema_connection(db.get_engine()) as c:
                    c.execute(text('SELECT 1'))
                    entered.set()
                    release.wait(2)
            except BaseException as exc:
                failures.append(exc)
        def second():
            try:
                with db._startup_schema_connection(db.get_engine()) as c:
                    second_entered.set()
                    c.execute(text('SELECT 1'))
            except BaseException as exc:
                failures.append(exc)
        a = threading.Thread(target=first); b = threading.Thread(target=second)
        a.start()
        try:
            self.assertTrue(entered.wait(2)); b.start()
            self.assertFalse(second_entered.wait(.1))
        finally:
            release.set(); a.join(3)
            if b.ident is not None: b.join(3)
        self.assertFalse(a.is_alive()); self.assertFalse(b.is_alive())
        self.assertEqual(failures, []); self.assertTrue(second_entered.is_set())

    def test_busy_owner_defers_service_without_running_schema_changes(self):
        engine = db.get_engine()
        with db._startup_schema_connection(engine) as owner:
            owner.execute(text('SELECT 1'))
            with patch.object(db, '_startup_ddl_satisfied', side_effect=AssertionError('second owner executed DDL')):
                with self.assertLogs(db.logger, level='WARNING') as logs:
                    started = time.monotonic()
                    db.init_pg_tables()
            self.assertLess(time.monotonic() - started, 1)
            self.assertIn('pg_advisory_lock', '\n'.join(logs.output))
        # Same pooled connections/settings work after ownership is released.
        with db._startup_schema_connection(engine) as follower:
            follower.execute(text('SELECT 1'))

    def test_real_auth_route_releases_users_before_another_connection(self):
        key = 'startup-auth-' + uuid.uuid4().hex
        with get_conn() as c:
            c.execute("""INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at)
                VALUES (%s,%s,'offline','member',now()::text,now()::text)""", (key, key))
        try:
            app = FastAPI()
            @app.get('/downstream')
            def downstream(user: CurrentUser = Depends(get_current_user), conn=Depends(get_db)):
                self.assertEqual(conn.info.transaction_status, TransactionStatus.IDLE)
                with get_conn() as other:
                    # Models a route waiting on a second connection; NOWAIT
                    # proves the auth dependency no longer holds users locks.
                    other.execute('LOCK TABLE users IN ACCESS EXCLUSIVE MODE NOWAIT')
                return {'user_id': user.user_id}
            with patch('app.services.auth_service.decode_jwt', return_value={'sub': key}):
                response = TestClient(app).get('/downstream', headers={'Authorization': 'Bearer offline'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {'user_id': key})
            with get_conn() as c:
                self.assertIsNotNone(c.execute('SELECT 1 FROM users WHERE user_id=%s', (key,)).fetchone())
        finally:
            with get_conn() as c:
                c.execute('DELETE FROM users WHERE user_id=%s', (key,))

    def test_legacy_text_check_already_at_target_takes_no_exclusive_lock(self):
        from tests.support.pg_temp_schema import dsn_with_search_path
        schema = 'startup_legacy_' + uuid.uuid4().hex
        engine = db.get_engine()
        with engine.begin() as c:
            c.execute(text(f'CREATE SCHEMA {schema}'))
            c.execute(text(f"""CREATE TABLE {schema}.review_runs(status TEXT,
                CONSTRAINT ck_review_runs_status CHECK (status IN
                  ('enqueueing','queued','running','success','failed','cancelled','blocked','partial_failed')))"""))
        legacy_engine = create_engine(dsn_with_search_path(os.environ['PG_DSN'], schema).replace('postgresql://', 'postgresql+psycopg://', 1))
        try:
            with get_conn() as reader:
                reader.execute(f'SELECT * FROM {schema}.review_runs')
                with patch.object(db.logger, 'warning') as warning:
                    with db._startup_schema_connection(legacy_engine) as c:
                        c.execute(text("""DO $$ BEGIN
                          ALTER TABLE review_runs DROP CONSTRAINT ck_review_runs_status;
                          ALTER TABLE review_runs ADD CONSTRAINT ck_review_runs_status CHECK
                            (status IN ('enqueueing','queued','running','success','failed','cancelled','blocked','partial_failed'));
                        END $$"""))
                warning.assert_not_called()
                reader.rollback()
        finally:
            legacy_engine.dispose()
            with engine.begin() as c:
                c.execute(text(f'DROP SCHEMA {schema} CASCADE'))

    def test_repeat_startup_preserves_catalog_definitions(self):
        queries = [
            """SELECT c.relname,a.attname,format_type(a.atttypid,a.atttypmod),a.attnotnull,
                pg_get_expr(d.adbin,d.adrelid) FROM pg_attribute a
                JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
                LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
                WHERE n.nspname=current_schema() AND c.relkind IN ('r','v') AND a.attnum>0 AND NOT a.attisdropped
                ORDER BY c.relname,a.attnum""",
            """SELECT conrelid::regclass::text,conname,pg_get_constraintdef(oid) FROM pg_constraint
                WHERE connamespace=current_schema()::regnamespace ORDER BY 1,2""",
            "SELECT indexname,indexdef FROM pg_indexes WHERE schemaname=current_schema() ORDER BY indexname",
            """SELECT tgrelid::regclass::text,tgname,pg_get_triggerdef(oid) FROM pg_trigger
                WHERE NOT tgisinternal ORDER BY 1,2""",
        ]
        def snapshot():
            with db.get_engine().connect() as c:
                return [c.execute(text(q)).fetchall() for q in queries]
        before = snapshot()
        db.init_pg_tables()
        self.assertEqual(snapshot(), before)

    def test_completed_table_ddl_releases_lock_before_next_table(self):
        engine = db.get_engine()
        with engine.begin() as c:
            c.execute(text('CREATE TABLE startup_lock_probe (id integer)'))
        try:
            with db._startup_schema_connection(engine) as c:
                c.execute(text('ALTER TABLE startup_lock_probe ADD COLUMN IF NOT EXISTS value text'))
                with get_conn() as reader:
                    reader.execute("SET LOCAL lock_timeout='500ms'")
                    reader.execute('SELECT * FROM startup_lock_probe')
        finally:
            with engine.begin() as c:
                c.execute(text('DROP TABLE startup_lock_probe'))
