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
class AgentRuntimePhase6MigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = f"agent_phase6_migration_{uuid.uuid4().hex[:10]}"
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

    def test_expand_migration_is_idempotent_and_preserves_existing_chat_columns(self) -> None:
        from app.core.database_pg import init_pg_tables

        # Build a complete pre-Phase-6 fixture, then remove only Phase-6 objects.
        init_pg_tables()
        with psycopg.connect(_schema_dsn(self.schema), autocommit=True) as conn:
            for table in (
                "chat_session_bulk_lifecycle_requests",
                "agent_session_lifecycle_operations",
                "chat_agent_turns",
                "assistant_finalization_receipts",
                "agent_host_evidence_tokens",
                "domain_tool_jobs",
                "agent_host_rounds",
                "agent_host_runs",
            ):
                conn.execute(sql.SQL("DROP TABLE {} CASCADE").format(sql.Identifier(table)))
            conn.execute("DROP INDEX IF EXISTS uq_agent_default_chat_active_session")
            conn.execute("ALTER TABLE chat_sessions DROP CONSTRAINT IF EXISTS ck_chat_session_runtime_kind")
            conn.execute("ALTER TABLE chat_sessions DROP CONSTRAINT IF EXISTS ck_chat_session_runtime_lifecycle_state")
            conn.execute("ALTER TABLE chat_sessions DROP COLUMN IF EXISTS runtime_kind")
            conn.execute("ALTER TABLE chat_sessions DROP COLUMN IF EXISTS runtime_lifecycle_state")
            conn.execute("ALTER TABLE chat_sessions DROP COLUMN IF EXISTS runtime_assigned_at")
            for column in (
                "client_message_id", "runtime_session_id", "runtime_ref_id",
                "runtime_cursor_epoch", "runtime_event_seq",
            ):
                conn.execute(sql.SQL("ALTER TABLE chat_messages DROP COLUMN IF EXISTS {}").format(sql.Identifier(column)))
            conn.execute("ALTER TABLE agent_session_bindings DROP CONSTRAINT ck_agent_session_binding_resource_kind")
            conn.execute("ALTER TABLE agent_session_bindings ADD CONSTRAINT ck_agent_session_binding_resource_kind CHECK (resource_kind IN ('authoring_draft','effect_probe'))")
            conn.execute("ALTER TABLE agent_session_bindings DROP CONSTRAINT ck_agent_session_binding_profile")
            conn.execute("ALTER TABLE agent_session_bindings ADD CONSTRAINT ck_agent_session_binding_profile CHECK (runtime_profile IN ('authoring_revision_v1','effect_probe_v1'))")
            conn.execute("ALTER TABLE completion_receipts DROP CONSTRAINT ck_completion_receipt_kind")
            conn.execute("ALTER TABLE completion_receipts ADD CONSTRAINT ck_completion_receipt_kind CHECK (completion_kind IN ('effect_probe_v1','authoring_revision_v1'))")

        init_pg_tables()
        with psycopg.connect(_schema_dsn(self.schema), row_factory=dict_row) as conn:
            snapshot_one = self._phase6_snapshot(conn)
        init_pg_tables()
        with psycopg.connect(_schema_dsn(self.schema), row_factory=dict_row) as conn:
            snapshot_two = self._phase6_snapshot(conn)
            preserved = conn.execute(
                """SELECT column_name FROM information_schema.columns
                   WHERE table_schema=current_schema() AND table_name='chat_messages'
                     AND column_name = ANY(%s) ORDER BY column_name""",
                (["artifact_ids_json", "attachment_snapshot_json", "referenced_ids_json"],),
            ).fetchall()
        self.assertEqual(snapshot_one, snapshot_two)
        self.assertEqual(
            [row["column_name"] for row in preserved],
            ["artifact_ids_json", "attachment_snapshot_json", "referenced_ids_json"],
        )

    @staticmethod
    def _phase6_snapshot(conn: psycopg.Connection) -> dict:
        table_names = [
            "agent_host_runs", "agent_host_rounds", "domain_tool_jobs",
            "agent_host_evidence_tokens", "assistant_finalization_receipts",
            "chat_agent_turns", "agent_session_lifecycle_operations",
            "chat_session_bulk_lifecycle_requests",
        ]
        tables = conn.execute(
            """SELECT relname FROM pg_class
               WHERE relnamespace=current_schema()::regnamespace
                 AND relname=ANY(%s) AND relkind='r' ORDER BY relname""",
            (table_names,),
        ).fetchall()
        columns = conn.execute(
            """SELECT table_name,column_name,is_nullable,column_default
               FROM information_schema.columns
               WHERE table_schema=current_schema()
                 AND ((table_name='chat_sessions' AND column_name LIKE 'runtime_%')
                   OR (table_name='chat_messages' AND column_name IN
                     ('client_message_id','runtime_session_id','runtime_ref_id','runtime_cursor_epoch','runtime_event_seq')))
               ORDER BY table_name,column_name"""
        ).fetchall()
        constraints = conn.execute(
            """SELECT conname,pg_get_constraintdef(oid) AS definition
               FROM pg_constraint WHERE connamespace=current_schema()::regnamespace
                 AND conname=ANY(%s) ORDER BY conname""",
            ([
                "ck_agent_session_binding_resource_kind", "ck_agent_session_binding_profile",
                "ck_completion_receipt_kind", "ck_chat_session_runtime_kind",
                "ck_chat_session_runtime_lifecycle_state",
            ],),
        ).fetchall()
        indexes = conn.execute(
            """SELECT indexname,indexdef FROM pg_indexes
               WHERE schemaname=current_schema() AND indexname=ANY(%s) ORDER BY indexname""",
            ([
                "uq_agent_default_chat_active_session", "uq_chat_messages_client_message",
                "uq_chat_messages_runtime_ref", "uq_chat_messages_runtime_event",
            ],),
        ).fetchall()
        result = {
            "tables": [row["relname"] for row in tables],
            "columns": [dict(row) for row in columns],
            "constraints": [dict(row) for row in constraints],
            "indexes": [dict(row) for row in indexes],
        }
        assert result["tables"] == sorted(table_names)
        assert "chat_session" in next(row["definition"] for row in constraints if row["conname"] == "ck_agent_session_binding_resource_kind")
        assert "default_agent_v1" in next(row["definition"] for row in constraints if row["conname"] == "ck_agent_session_binding_profile")
        assert "default_agent_turn_v1" in next(row["definition"] for row in constraints if row["conname"] == "ck_completion_receipt_kind")
        return result


if __name__ == "__main__":
    unittest.main()
