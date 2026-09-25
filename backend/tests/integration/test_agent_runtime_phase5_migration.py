from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import os
import unittest
import uuid
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
from psycopg import sql
from psycopg.rows import dict_row


PG_DSN = os.getenv("PG_DSN", DEFAULT_TEST_PG_DSN)


def _available() -> bool:
    try:
        with psycopg.connect(PG_DSN, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _schema_dsn(schema: str) -> str:
    parts = urlsplit(PG_DSN)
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


@unittest.skipUnless(_available(), "PostgreSQL is required")
class AgentRuntimePhase5MigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = f"agent_phase5_migration_{uuid.uuid4().hex[:10]}"
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.original_dsn = os.environ.get("PG_DSN")
        os.environ["PG_DSN"] = _schema_dsn(self.schema)
        _clear_caches()

    def tearDown(self) -> None:
        if self.original_dsn is None:
            os.environ.pop("PG_DSN", None)
        else:
            os.environ["PG_DSN"] = self.original_dsn
        _clear_caches()
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.schema)))

    def test_authoring_tables_constraints_and_active_session_index_are_idempotent(self) -> None:
        from app.core.database_pg import init_pg_tables

        init_pg_tables()
        init_pg_tables()
        with psycopg.connect(_schema_dsn(self.schema), row_factory=dict_row) as conn:
            tables = conn.execute(
                """
                SELECT relname FROM pg_class
                WHERE relnamespace = current_schema()::regnamespace
                  AND relname = ANY(%s) AND relkind = 'r'
                ORDER BY relname
                """,
                (["authoring_draft_revisions", "authoring_drafts"],),
            ).fetchall()
            self.assertEqual(
                [row["relname"] for row in tables],
                ["authoring_draft_revisions", "authoring_drafts"],
            )
            department = conn.execute(
                """
                SELECT is_nullable FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'authoring_drafts'
                  AND column_name = 'owner_department_id'
                """
            ).fetchone()
            self.assertEqual(department["is_nullable"], "NO")
            constraints = conn.execute(
                """
                SELECT conname, pg_get_constraintdef(oid) AS definition
                FROM pg_constraint
                WHERE connamespace = current_schema()::regnamespace
                  AND conname = ANY(%s)
                """,
                ([
                    "ck_authoring_draft_revision_validation",
                    "uq_authoring_draft_revision_source_invocation",
                ],),
            ).fetchall()
            definitions = {row["conname"]: row["definition"] for row in constraints}
            self.assertIn("validation_status", definitions["ck_authoring_draft_revision_validation"])
            self.assertIn(
                "UNIQUE (draft_id, source_invocation_id)",
                definitions["uq_authoring_draft_revision_source_invocation"],
            )
            index = conn.execute(
                """
                SELECT pg_get_indexdef(indexrelid) AS definition
                FROM pg_index
                WHERE indexrelid = 'uq_agent_authoring_active_session_per_draft'::regclass
                """
            ).fetchone()["definition"]
            for fragment in (
                "UNIQUE INDEX", "resource_kind", "resource_id", "runtime_profile",
                "authoring_draft", "authoring_revision_v1", "provisioning", "active",
            ):
                self.assertIn(fragment, index)


if __name__ == "__main__":
    unittest.main()
