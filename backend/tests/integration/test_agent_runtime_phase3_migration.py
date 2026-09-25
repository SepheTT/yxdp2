from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import os
import unittest
import uuid
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.services.llm_registry_service import purge_llm_call_audit_retention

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
    database_pg.get_engine.cache_clear()


@unittest.skipUnless(_available(), "PostgreSQL is required")
class AgentRuntimePhase3MigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = f"agent_phase3_migration_{uuid.uuid4().hex[:10]}"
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

    def test_old_audit_constraint_upgrades_idempotently_and_retains_six_month_policy(self) -> None:
        from app.core.database_pg import init_pg_tables

        init_pg_tables()
        with psycopg.connect(_schema_dsn(self.schema), autocommit=True) as conn:
            conn.execute("ALTER TABLE llm_call_audit DROP CONSTRAINT ck_llm_call_audit_source_kind")
            conn.execute(
                """
                ALTER TABLE llm_call_audit ADD CONSTRAINT ck_llm_call_audit_source_kind
                CHECK (source_kind IN (
                  'review_run','qc_run','chat_session','general_run','admin_test',
                  'sandbox','unknown','document_distillation'
                ))
                """
            )
        init_pg_tables()
        init_pg_tables()
        with psycopg.connect(_schema_dsn(self.schema), row_factory=dict_row) as conn:
            envelope_table = conn.execute(
                "SELECT to_regclass('agent_run_prepare_envelopes') AS table_name"
            ).fetchone()["table_name"]
            self.assertEqual(envelope_table, "agent_run_prepare_envelopes")
            envelope_fk = conn.execute(
                """
                SELECT pg_get_constraintdef(oid) AS definition
                FROM pg_constraint
                WHERE conrelid = 'agent_run_prepare_envelopes'::regclass
                  AND contype = 'f'
                """
            ).fetchone()["definition"]
            self.assertIn("REFERENCES agent_run_bindings(run_id) ON DELETE CASCADE", envelope_fk)
            definition = conn.execute(
                """
                SELECT pg_get_constraintdef(oid) AS definition
                FROM pg_constraint
                WHERE conname = 'ck_llm_call_audit_source_kind'
                  AND conrelid = 'llm_call_audit'::regclass
                """
            ).fetchone()["definition"]
            self.assertIn("agent_runtime_run", definition)
            conn.execute(
                """
                INSERT INTO llm_call_audit (
                  audit_call_id, logical_call_id, retry_index, source_kind, source_id, run_id,
                  task_name, capability, provider_id, provider_name, api_base_fingerprint,
                  model_id, model_alias, model_name, config_version, created_at
                ) VALUES (
                  'audit-phase3-old', 'logical-phase3-old', 0, 'agent_runtime_run', 'run-phase3-old',
                  'run-phase3-old', 'general_capability_authoring_v1', 'chat', 'provider-1',
                  'Provider 1', 'fingerprint', 'model-1', 'model-1', 'model-1', 1,
                  now() - interval '7 months'
                )
                """
            )
            conn.commit()
            deleted = purge_llm_call_audit_retention(conn)
            conn.commit()
            self.assertEqual(deleted["admin_sandbox_deleted"], 1)
            self.assertIsNone(
                conn.execute(
                    "SELECT audit_call_id FROM llm_call_audit WHERE audit_call_id = 'audit-phase3-old'"
                ).fetchone()
            )


if __name__ == "__main__":
    unittest.main()
