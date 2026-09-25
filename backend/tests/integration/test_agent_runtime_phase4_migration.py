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
class AgentRuntimePhase4MigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = f"agent_phase4_migration_{uuid.uuid4().hex[:10]}"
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

    def test_phase4_tables_constraints_and_partial_unique_index_are_idempotent(self) -> None:
        from app.core.database_pg import init_pg_tables

        init_pg_tables()
        init_pg_tables()
        with psycopg.connect(_schema_dsn(self.schema), row_factory=dict_row) as conn:
            tables = conn.execute(
                """
                SELECT relname
                FROM pg_class
                WHERE relnamespace = current_schema()::regnamespace
                  AND relname = ANY(%s)
                  AND relkind = 'r'
                ORDER BY relname
                """,
                (
                    [
                        "agent_effect_probes",
                        "completion_receipts",
                        "domain_outbox",
                        "domain_tool_invocations",
                        "domain_tool_receipts",
                    ],
                ),
            ).fetchall()
            self.assertEqual(
                [row["relname"] for row in tables],
                [
                    "agent_effect_probes",
                    "completion_receipts",
                    "domain_outbox",
                    "domain_tool_invocations",
                    "domain_tool_receipts",
                ],
            )
            qualified_index = conn.execute(
                """
                SELECT pg_get_indexdef(indexrelid) AS definition
                FROM pg_index
                WHERE indexrelid = 'uq_completion_receipt_qualified'::regclass
                """
            ).fetchone()["definition"]
            self.assertIn("UNIQUE INDEX", qualified_index)
            self.assertIn("WHERE (qualified = true)", qualified_index)
            constraints = conn.execute(
                """
                SELECT conname, pg_get_constraintdef(oid) AS definition
                FROM pg_constraint
                WHERE connamespace = current_schema()::regnamespace
                  AND conname = ANY(%s)
                """,
                (
                    [
                        "ck_domain_tool_receipt_termination",
                        "ck_agent_effect_probe_count",
                        "uq_completion_receipt_verification",
                    ],
                ),
            ).fetchall()
            definitions = {row["conname"]: row["definition"] for row in constraints}
            self.assertIn("termination_eligible", definitions["ck_domain_tool_receipt_termination"])
            self.assertIn("effect_count", definitions["ck_agent_effect_probe_count"])
            self.assertIn(
                "UNIQUE (run_id, completion_kind, verification_id)",
                definitions["uq_completion_receipt_verification"],
            )
            column_types = conn.execute(
                """
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND (table_name, column_name) IN (
                    ('domain_tool_invocations', 'invocation_id'),
                    ('agent_effect_probes', 'probe_id')
                  )
                ORDER BY table_name, column_name
                """
            ).fetchall()
            self.assertEqual(
                [dict(row) for row in column_types],
                [
                    {"table_name": "agent_effect_probes", "column_name": "probe_id", "data_type": "uuid"},
                    {"table_name": "domain_tool_invocations", "column_name": "invocation_id", "data_type": "uuid"},
                ],
            )


if __name__ == "__main__":
    unittest.main()
