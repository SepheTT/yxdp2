"""Real PostgreSQL coverage for additive startup migrations."""
from __future__ import annotations

import os
import threading
import time
import unittest
import uuid
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
from psycopg import sql
from sqlalchemy import event

from tests.support.test_env import DEFAULT_TEST_PG_DSN


BASE_DSN = os.environ.get("PG_DSN", DEFAULT_TEST_PG_DSN)


def _schema_dsn(schema: str) -> str:
    parts = urlsplit(BASE_DSN)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.append(("options", f"-csearch_path={schema}"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _clear_caches() -> None:
    from app.core import database_pg
    from app.core.config import get_settings

    get_settings.cache_clear()
    if database_pg.get_engine.cache_info().currsize:
        database_pg.get_engine().dispose()
    database_pg.get_engine.cache_clear()


class StartupDdlLockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = f"startup_ddl_lock_{uuid.uuid4().hex[:10]}"
        with psycopg.connect(BASE_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.original_dsn = os.environ.get("PG_DSN")
        cls.original_schema = os.environ.get("PG_SCHEMA")
        os.environ["PG_DSN"] = _schema_dsn(cls.schema)
        os.environ["PG_SCHEMA"] = cls.schema
        _clear_caches()
        from app.core.database_pg import init_pg_tables

        init_pg_tables()  # New database: all metadata and migrations must succeed.

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.original_dsn is None:
            os.environ.pop("PG_DSN", None)
        else:
            os.environ["PG_DSN"] = cls.original_dsn
        if cls.original_schema is None:
            os.environ.pop("PG_SCHEMA", None)
        else:
            os.environ["PG_SCHEMA"] = cls.original_schema
        _clear_caches()
        with psycopg.connect(BASE_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))

    def test_a_latest_database_skips_patient_record_ddl(self) -> None:
        from app.core.database_pg import get_engine, init_pg_tables

        with psycopg.connect(_schema_dsn(self.schema)) as conn:
            rows = conn.execute("""
                SELECT relname FROM pg_class
                WHERE relnamespace = current_schema()::regnamespace AND relkind = 'r'
                  AND relname = ANY(%s)
            """, ([
                "encounters", "encounter_versions", "encounter_identity_tasks",
                "patient_record_parse_batches", "patient_record_structures",
                "encounter_fact_generations", "encounter_facts", "patient_record_sourceqa_indexes",
            ],)).fetchall()
            self.assertEqual(len(rows), 8)

        statements: list[str] = []

        def record(_conn, _cursor, statement, _parameters, _context, _many):
            statements.append(statement.strip())

        engine = get_engine()
        event.listen(engine, "before_cursor_execute", record)
        try:
            init_pg_tables()
        finally:
            event.remove(engine, "before_cursor_execute", record)
        patient_record_ddl = [s for s in statements if s.upper().startswith(("ALTER TABLE ENCOUNTER_VERSIONS", "ALTER TABLE PATIENT_RECORD_SOURCEQA_INDEXES", "CREATE TABLE PATIENT_RECORD_SOURCEQA_INDEXES"))]
        self.assertEqual(patient_record_ddl, [])
        additive_ddl = [s for s in statements if "ADD COLUMN IF NOT EXISTS" in s.upper()]
        self.assertEqual(additive_ddl, [])
        self.assertTrue(any("pg_attribute" in s for s in statements))

    def test_sourceqa_old_trial_columns_restored_and_no_repeat_ddl(self) -> None:
        from app.core.database_pg import init_pg_tables, get_engine

        columns = ("status", "attempts", "error_code", "updated_at", "lease_token", "lease_until")
        with psycopg.connect(_schema_dsn(self.schema)) as conn:
            for name in columns:
                conn.execute(sql.SQL("ALTER TABLE patient_record_sourceqa_indexes DROP COLUMN {}").format(sql.Identifier(name)))
        init_pg_tables()
        with psycopg.connect(_schema_dsn(self.schema)) as conn:
            rows = conn.execute("""
                SELECT attname FROM pg_attribute WHERE attrelid='patient_record_sourceqa_indexes'::regclass
                AND attname=ANY(%s) AND NOT attisdropped
            """, (list(columns),)).fetchall()
            self.assertEqual({row[0] for row in rows}, set(columns))
        statements = []
        def record(_conn, _cursor, statement, _parameters, _context, _many):
            if statement.strip().upper().startswith(("ALTER TABLE PATIENT_RECORD_SOURCEQA_INDEXES", "CREATE TABLE PATIENT_RECORD_SOURCEQA_INDEXES")):
                statements.append(statement)
        engine = get_engine()
        event.listen(engine, "before_cursor_execute", record)
        try:
            with psycopg.connect(_schema_dsn(self.schema)) as reader:
                reader.execute("SELECT * FROM patient_record_sourceqa_indexes")
                init_pg_tables()
        finally:
            event.remove(engine, "before_cursor_execute", record)
        self.assertEqual(statements, [])

    def test_b_missing_column_and_constraint_are_restored(self) -> None:
        from app.core.database_pg import init_pg_tables

        with psycopg.connect(_schema_dsn(self.schema), autocommit=True) as conn:
            conn.execute("ALTER TABLE encounter_versions DROP COLUMN current_fact_generation_id CASCADE")
        init_pg_tables()
        with psycopg.connect(_schema_dsn(self.schema)) as conn:
            self.assertIsNotNone(conn.execute("""
                SELECT 1 FROM pg_attribute
                WHERE attrelid='encounter_versions'::regclass
                  AND attname='current_fact_generation_id' AND NOT attisdropped
            """).fetchone())
            self.assertIsNotNone(conn.execute("""
                SELECT 1 FROM pg_constraint
                WHERE conrelid='encounter_versions'::regclass
                  AND conname='fk_version_fact_generation'
            """).fetchone())

    def test_c_reader_does_not_block_latest_initialization(self) -> None:
        from app.core.database_pg import init_pg_tables

        result: list[Exception] = []
        with psycopg.connect(_schema_dsn(self.schema)) as reader:
            reader.execute("SELECT count(*) FROM encounter_versions").fetchone()

            def initialize() -> None:
                try:
                    init_pg_tables()
                except Exception as exc:
                    result.append(exc)

            thread = threading.Thread(target=initialize, daemon=True)
            start = time.monotonic()
            thread.start()
            thread.join(timeout=10)
            elapsed = time.monotonic() - start
            self.assertFalse(thread.is_alive(), "initialization waited for the reader's table lock")
            self.assertEqual(result, [])
            self.assertLess(elapsed, 10)

    def test_d_missing_column_lock_timeout_is_explicit(self) -> None:
        from app.core.database_pg import _execute_additive_migration, get_engine

        with psycopg.connect(_schema_dsn(self.schema), autocommit=True) as conn:
            conn.execute("CREATE TABLE ddl_lock_probe (id integer)")
        try:
            with psycopg.connect(_schema_dsn(self.schema)) as reader:
                reader.execute("SELECT * FROM ddl_lock_probe").fetchall()
                with get_engine().connect() as conn:
                    with self.assertRaisesRegex(RuntimeError, r"column ddl_lock_probe.new_column.*3 attempts.*lock_timeout=250ms"):
                        _execute_additive_migration(
                            conn, "ALTER TABLE ddl_lock_probe ADD COLUMN IF NOT EXISTS new_column text"
                        )
            with psycopg.connect(_schema_dsn(self.schema)) as conn:
                self.assertIsNone(conn.execute("""
                    SELECT 1 FROM pg_attribute WHERE attrelid='ddl_lock_probe'::regclass
                      AND attname='new_column' AND NOT attisdropped
                """).fetchone())
        finally:
            with psycopg.connect(_schema_dsn(self.schema), autocommit=True) as conn:
                conn.execute("DROP TABLE ddl_lock_probe")

    def test_e_index_catalog_guard_and_missing_index(self) -> None:
        from app.core.database_pg import _execute_additive_migration, get_engine

        with psycopg.connect(_schema_dsn(self.schema), autocommit=True) as conn:
            conn.execute("CREATE TABLE ddl_index_probe (id integer)")
        try:
            ddl = "CREATE INDEX IF NOT EXISTS idx_ddl_index_probe ON ddl_index_probe(id)"
            executed: list[str] = []

            def record(_conn, _cursor, statement, _parameters, _context, _many):
                if statement.strip().upper().startswith("CREATE INDEX"):
                    executed.append(statement)

            engine = get_engine()
            event.listen(engine, "before_cursor_execute", record)
            try:
                with engine.connect() as conn:
                    self.assertTrue(_execute_additive_migration(conn, ddl))
                    conn.commit()
                    self.assertTrue(_execute_additive_migration(conn, ddl))
            finally:
                event.remove(engine, "before_cursor_execute", record)
            self.assertEqual(len(executed), 1)
        finally:
            with psycopg.connect(_schema_dsn(self.schema), autocommit=True) as conn:
                conn.execute("DROP TABLE ddl_index_probe")

    def test_f_full_initialization_reports_lock_timeout_for_missing_column(self) -> None:
        from app.core.database_pg import init_pg_tables

        with psycopg.connect(_schema_dsn(self.schema), autocommit=True) as conn:
            conn.execute("ALTER TABLE encounter_versions DROP COLUMN current_fact_generation_id CASCADE")
        try:
            with psycopg.connect(_schema_dsn(self.schema)) as reader:
                reader.execute("SELECT count(*) FROM encounter_versions").fetchone()
                # Startup conflicts defer instead of failing the service. The
                # explicit/raw helper contract remains tested separately above.
                started = time.monotonic()
                with self.assertLogs("app.core.database_pg", level="WARNING") as logs:
                    init_pg_tables()
                self.assertLess(time.monotonic() - started, 2)
                self.assertIn("SCHEMA_MIGRATION_DEFERRED", "\n".join(logs.output))
                self.assertIn("current_fact_generation_id", "\n".join(logs.output))
        finally:
            init_pg_tables()


if __name__ == "__main__":
    unittest.main()
