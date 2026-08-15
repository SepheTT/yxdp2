"""Opt-in PG integration coverage for LLM model registry switching.

Run with:
    LLM_MODEL_SWITCH_PG_INTEGRATION=1 python3 -m unittest \
        backend.tests.integration.test_llm_model_switch_registry_pg -v
"""
from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

PG_DSN = os.environ.get(
    "PG_DSN",
    "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review",
)
RUN_INTEGRATION = os.environ.get("LLM_MODEL_SWITCH_PG_INTEGRATION", "") == "1"


def _pg_available() -> bool:
    if not RUN_INTEGRATION:
        return False
    try:
        import psycopg

        with psycopg.connect(PG_DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _dsn_with_search_path(dsn: str, schema: str) -> str:
    parts = urlsplit(dsn)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query.append(("options", f"-csearch_path={schema}"))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


@unittest.skipUnless(_pg_available(), "Set LLM_MODEL_SWITCH_PG_INTEGRATION=1 + PG available")
class LlmModelSwitchRegistryPgTests(unittest.TestCase):
    def setUp(self) -> None:
        import psycopg
        from psycopg import sql
        from psycopg.rows import dict_row

        self.schema = f"test_llm_switch_{uuid.uuid4().hex[:12]}"
        self.schema_dsn = _dsn_with_search_path(PG_DSN, self.schema)
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.conn = psycopg.connect(self.schema_dsn, row_factory=dict_row)
        self._create_registry_tables()
        self._seed_registry_rows()

    def tearDown(self) -> None:
        import psycopg
        from psycopg import sql

        try:
            self.conn.close()
        finally:
            with psycopg.connect(PG_DSN, autocommit=True) as conn:
                conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.schema)))

    def _create_registry_tables(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE llm_provider (
                provider_id TEXT PRIMARY KEY,
                provider_name TEXT NOT NULL,
                display_name TEXT NOT NULL,
                provider_type TEXT NOT NULL,
                api_base TEXT NOT NULL,
                api_key_cipher TEXT NOT NULL,
                api_key_kid TEXT NOT NULL,
                status TEXT NOT NULL,
                is_bootstrap BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE llm_model_registry (
                model_id TEXT PRIMARY KEY,
                provider_id TEXT NOT NULL REFERENCES llm_provider(provider_id),
                model_alias TEXT NOT NULL UNIQUE,
                model_name TEXT NOT NULL,
                display_name TEXT NOT NULL,
                capabilities JSONB NOT NULL DEFAULT '["chat", "reasoning"]'::jsonb,
                status TEXT NOT NULL DEFAULT 'enabled',
                is_default_chat BOOLEAN NOT NULL DEFAULT FALSE,
                is_bootstrap BOOLEAN NOT NULL DEFAULT FALSE,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                UNIQUE (provider_id, model_name)
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE llm_task_routing (
                task_name TEXT PRIMARY KEY,
                capability TEXT NOT NULL DEFAULT 'chat',
                model_id TEXT NOT NULL REFERENCES llm_model_registry(model_id),
                description TEXT,
                is_bootstrap BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT ck_llm_task_routing_capability
                    CHECK (capability IN ('chat', 'reasoning', 'vision'))
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE llm_config_version (
                singleton BOOLEAN PRIMARY KEY DEFAULT TRUE,
                version BIGINT NOT NULL DEFAULT 1,
                audit_readonly BOOLEAN NOT NULL DEFAULT FALSE,
                registry_forced_disabled BOOLEAN NOT NULL DEFAULT FALSE,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE llm_config_snapshot (
                config_version BIGINT PRIMARY KEY,
                snapshot_json JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        self.conn.execute("INSERT INTO llm_config_version (singleton, version) VALUES (true, 1)")
        self.conn.commit()

    def _seed_registry_rows(self, *, include_archived_deepseek: bool = False) -> None:
        self.conn.execute(
            """
            INSERT INTO llm_provider (
                provider_id, provider_name, display_name, provider_type,
                api_base, api_key_cipher, api_key_kid, status, is_bootstrap
            )
            VALUES ('provider-1', 'bootstrap', 'Bootstrap Provider', 'openai_compatible',
                    'https://gateway.example/v1', 'cipher', 'kid', 'enabled', true)
            """
        )
        self.conn.execute(
            """
            INSERT INTO llm_model_registry (
                model_id, provider_id, model_alias, model_name, display_name,
                capabilities, status, is_default_chat, is_bootstrap, sort_order
            )
            VALUES
                ('model-m2', 'provider-1', 'MiniMax-M2.7', 'MiniMax-M2.7', 'MiniMax-M2.7',
                 '["chat", "reasoning"]'::jsonb, 'enabled', false, true, 0),
                ('model-deepseek', 'provider-1', 'deepseek-v4-flash', 'deepseek-v4-flash', 'deepseek-v4-flash',
                 '["chat", "reasoning"]'::jsonb, 'enabled', true, false, 10),
                ('model-qwen', 'provider-1', 'qwen3.6-27b', 'qwen3.6-27b', 'qwen3.6-27b',
                 '["chat", "reasoning"]'::jsonb, 'enabled', false, false, 20),
                ('model-custom', 'provider-1', 'custom-pinned', 'custom-pinned', 'custom-pinned',
                 '["chat", "reasoning"]'::jsonb, 'enabled', false, false, 30)
            """
        )
        if include_archived_deepseek:
            self.conn.execute(
                """
                UPDATE llm_model_registry
                SET status = 'archived'
                WHERE model_id = 'model-deepseek'
                """
            )
        self.conn.execute(
            """
            INSERT INTO llm_task_routing (task_name, capability, model_id, description, is_bootstrap)
            VALUES
                ('extract_patient_facts', 'chat', 'model-m2', 'seed route', true),
                ('generate_report', 'chat', 'model-m2', 'seed route', true),
                ('custom_review', 'chat', 'model-m2', 'manual route', false),
                ('extract_segment_facts', 'chat', 'model-m2', 'seed route', true),
                ('rerank_evidence', 'chat', 'model-m2', 'seed route', true),
                ('assess_medication_finding', 'chat', 'model-m2', 'seed route', true),
                ('skill_reasoning', 'chat', 'model-m2', 'seed route', true),
                ('compile_skill', 'chat', 'model-m2', 'seed route', true),
                ('run_reasoning_units', 'chat', 'model-m2', 'seed route', true),
                ('strategy_review', 'chat', 'model-m2', 'seed route', true)
            """
        )
        self.conn.commit()

    def _model_for_task(self, task_name: str) -> dict:
        row = self.conn.execute(
            "SELECT model_id, is_bootstrap FROM llm_task_routing WHERE task_name = %s",
            (task_name,),
        ).fetchone()
        self.assertIsNotNone(row)
        return dict(row)

    def test_manual_seed_route_edit_survives_global_switch_roundtrip(self) -> None:
        from app.services.llm_registry_service import (
            promote_default_model_and_sync_bootstrap_routes,
            upsert_task_route,
        )

        upsert_task_route(
            self.conn,
            task_name="extract_patient_facts",
            model_id="model-custom",
            description="manual pin",
        )
        manual_route = self._model_for_task("extract_patient_facts")
        self.assertEqual(manual_route["model_id"], "model-custom")
        self.assertFalse(manual_route["is_bootstrap"])

        promote_default_model_and_sync_bootstrap_routes(self.conn, "model-deepseek")
        self.assertEqual(self._model_for_task("extract_patient_facts")["model_id"], "model-custom")
        self.assertEqual(self._model_for_task("generate_report")["model_id"], "model-deepseek")
        self.assertEqual(self._model_for_task("custom_review")["model_id"], "model-m2")

        # model-m2 is the legacy MiniMax-M2.7 fixture row: promoting it is now
        # refused outright, and the previous default must survive the refusal.
        from app.core.forbidden_models import ForbiddenModelError

        with self.assertRaises(ForbiddenModelError):
            promote_default_model_and_sync_bootstrap_routes(self.conn, "model-m2")
        self.assertEqual(self._model_for_task("extract_patient_facts")["model_id"], "model-custom")
        self.assertEqual(self._model_for_task("generate_report")["model_id"], "model-deepseek")
        self.assertEqual(self._model_for_task("custom_review")["model_id"], "model-m2")

    def test_sync_is_idempotent_and_does_not_revive_archived_deepseek(self) -> None:
        from app.services import llm_registry_service, system_settings_service

        self.conn.execute("UPDATE llm_model_registry SET status = 'archived' WHERE model_id = 'model-deepseek'")
        self.conn.commit()
        settings = SimpleNamespace(
            chat_available_models="MiniMax-M2.7",
            llm_model_name="MiniMax-M2.7",
        )
        with patch.object(llm_registry_service, "get_settings", return_value=settings), patch.object(
            system_settings_service,
            "get_settings",
            return_value=settings,
        ):
            before_version = self.conn.execute("SELECT version FROM llm_config_version").fetchone()["version"]
            first = llm_registry_service.sync_registry_models_from_settings(self.conn)
            second = llm_registry_service.sync_registry_models_from_settings(self.conn)
            after_version = self.conn.execute("SELECT version FROM llm_config_version").fetchone()["version"]
            available = system_settings_service.get_available_llm_models(self.conn)

        self.assertEqual(first["created_models"], [])
        self.assertEqual(second["created_models"], [])
        self.assertEqual(after_version, before_version)
        # The legacy MiniMax-M2.7 row is still 'enabled' in this fixture, but the
        # read side must never offer a banned model as selectable.
        self.assertEqual(
            available,
            ["qwen3.6-27b", "custom-pinned"],
        )
        deepseek = self.conn.execute(
            "SELECT status FROM llm_model_registry WHERE model_id = 'model-deepseek'"
        ).fetchone()
        self.assertEqual(deepseek["status"], "archived")

    def test_v2_route_provisioning_is_single_route_and_idempotent(self) -> None:
        from app.services.llm_registry_service import ensure_default_agent_kb_v2_task_route

        before_routes = [
            dict(row)
            for row in self.conn.execute(
                """
                SELECT task_name, capability, model_id, description, is_bootstrap
                FROM llm_task_routing
                ORDER BY task_name
                """
            ).fetchall()
        ]
        before_default = dict(
            self.conn.execute(
                "SELECT model_id, model_name FROM llm_model_registry WHERE is_default_chat = true"
            ).fetchone()
        )
        before_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]

        first = ensure_default_agent_kb_v2_task_route(self.conn)
        first_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]
        first_route = dict(
            self.conn.execute(
                """
                SELECT task_name, capability, model_id, description, is_bootstrap
                FROM llm_task_routing
                WHERE task_name = 'document_rag_answerability_v2'
                """
            ).fetchone()
        )
        second = ensure_default_agent_kb_v2_task_route(self.conn)
        second_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]

        after_routes = [
            dict(row)
            for row in self.conn.execute(
                """
                SELECT task_name, capability, model_id, description, is_bootstrap
                FROM llm_task_routing
                WHERE task_name <> 'document_rag_answerability_v2'
                ORDER BY task_name
                """
            ).fetchall()
        ]
        after_default = dict(
            self.conn.execute(
                "SELECT model_id, model_name FROM llm_model_registry WHERE is_default_chat = true"
            ).fetchone()
        )
        route_count = self.conn.execute("SELECT count(*) AS c FROM llm_task_routing").fetchone()["c"]
        legacy_count = self.conn.execute(
            "SELECT count(*) AS c FROM llm_task_routing WHERE task_name = 'document_rag_answerability'"
        ).fetchone()["c"]

        self.assertEqual(len(before_routes), 10)
        self.assertEqual(route_count, 11)
        self.assertEqual(first_route, {
            "task_name": "document_rag_answerability_v2",
            "capability": "chat",
            "model_id": "model-qwen",
            "description": "Default Agent KB answerability v2",
            "is_bootstrap": False,
        })
        self.assertTrue(first["changed"])
        self.assertFalse(second["changed"])
        self.assertEqual(first_version, before_version + 1)
        self.assertEqual(second_version, first_version)
        self.assertEqual(before_routes, after_routes)
        self.assertEqual(before_default, after_default)
        self.assertEqual(before_default["model_name"], "deepseek-v4-flash")
        self.assertEqual(legacy_count, 0)

    def test_visual_route_upgrades_qwen_capability_and_is_idempotent(self) -> None:
        from app.services.llm_registry_service import ensure_document_visual_structure_task_route

        before_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]

        first = ensure_document_visual_structure_task_route(self.conn)
        first_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]
        second = ensure_document_visual_structure_task_route(self.conn)
        second_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]
        model = dict(
            self.conn.execute(
                "SELECT model_id, capabilities FROM llm_model_registry WHERE model_id = 'model-qwen'"
            ).fetchone()
        )
        route = dict(
            self.conn.execute(
                """
                SELECT task_name, capability, model_id, description, is_bootstrap
                FROM llm_task_routing
                WHERE task_name = 'document_visual_structure_extract_v1'
                """
            ).fetchone()
        )

        self.assertTrue(first["changed"])
        self.assertFalse(second["changed"])
        self.assertEqual(first_version, before_version + 1)
        self.assertEqual(second_version, first_version)
        self.assertEqual(model["model_id"], "model-qwen")
        self.assertEqual(model["capabilities"], ["chat", "reasoning", "vision"])
        self.assertEqual(route, {
            "task_name": "document_visual_structure_extract_v1",
            "capability": "vision",
            "model_id": "model-qwen",
            "description": "Document visual structure extraction",
            "is_bootstrap": False,
        })

    def test_visual_qa_route_is_exact_and_idempotent(self) -> None:
        from app.services.llm_registry_service import ensure_document_visual_qa_task_route

        first = ensure_document_visual_qa_task_route(self.conn)
        first_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]
        second = ensure_document_visual_qa_task_route(self.conn)
        second_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]
        route = dict(
            self.conn.execute(
                """SELECT task_name, capability, model_id, description, is_bootstrap
                     FROM llm_task_routing
                    WHERE task_name = 'document_visual_page_qa_v1'"""
            ).fetchone()
        )

        self.assertTrue(first["changed"])
        self.assertFalse(second["changed"])
        self.assertEqual(first_version, second_version)
        self.assertEqual(route, {
            "task_name": "document_visual_page_qa_v1",
            "capability": "vision",
            "model_id": "model-qwen",
            "description": "Document original-page visual Q&A",
            "is_bootstrap": False,
        })

    def test_visual_route_refuses_to_overwrite_an_existing_route(self) -> None:
        from app.services.llm_registry_service import ensure_document_visual_structure_task_route

        self.conn.execute(
            """
            INSERT INTO llm_task_routing (
                task_name, capability, model_id, description, is_bootstrap
            ) VALUES (
                'document_visual_structure_extract_v1', 'chat', 'model-custom',
                'operator route', false
            )
            """
        )
        self.conn.commit()
        before_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]

        with self.assertRaisesRegex(RuntimeError, "document_visual_structure_route_conflict"):
            ensure_document_visual_structure_task_route(self.conn)

        after_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]
        qwen_capabilities = self.conn.execute(
            "SELECT capabilities FROM llm_model_registry WHERE model_id = 'model-qwen'"
        ).fetchone()["capabilities"]
        self.assertEqual(after_version, before_version)
        self.assertEqual(qwen_capabilities, ["chat", "reasoning"])

    def test_v2_route_migrates_only_legacy_minimax_route_and_is_idempotent(self) -> None:
        from app.services.llm_registry_service import ensure_default_agent_kb_v2_task_route

        self.conn.execute(
            """
            INSERT INTO llm_task_routing (
                task_name, capability, model_id, description, is_bootstrap
            )
            VALUES (
                'document_rag_answerability_v2', 'chat', 'model-m2',
                'Default Agent KB answerability v2', false
            )
            """
        )
        self.conn.commit()
        before_routes = [
            dict(row)
            for row in self.conn.execute(
                """
                SELECT task_name, capability, model_id, description, is_bootstrap
                FROM llm_task_routing
                WHERE task_name <> 'document_rag_answerability_v2'
                ORDER BY task_name
                """
            ).fetchall()
        ]
        before_default = dict(
            self.conn.execute(
                "SELECT model_id, model_name FROM llm_model_registry WHERE is_default_chat = true"
            ).fetchone()
        )
        before_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]

        first = ensure_default_agent_kb_v2_task_route(self.conn)
        first_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]
        second = ensure_default_agent_kb_v2_task_route(self.conn)
        second_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]

        after_routes = [
            dict(row)
            for row in self.conn.execute(
                """
                SELECT task_name, capability, model_id, description, is_bootstrap
                FROM llm_task_routing
                WHERE task_name <> 'document_rag_answerability_v2'
                ORDER BY task_name
                """
            ).fetchall()
        ]
        after_default = dict(
            self.conn.execute(
                "SELECT model_id, model_name FROM llm_model_registry WHERE is_default_chat = true"
            ).fetchone()
        )

        self.assertEqual(
            self._model_for_task("document_rag_answerability_v2")["model_id"],
            "model-qwen",
        )
        self.assertTrue(first["changed"])
        self.assertFalse(second["changed"])
        self.assertEqual(first_version, before_version + 1)
        self.assertEqual(second_version, first_version)
        self.assertEqual(before_routes, after_routes)
        self.assertEqual(before_default, after_default)
        self.assertEqual(
            self.conn.execute("SELECT count(*) AS c FROM llm_task_routing").fetchone()["c"],
            11,
        )

    def test_v2_route_migrates_previous_deepseek_target(self) -> None:
        from app.services.llm_registry_service import ensure_default_agent_kb_v2_task_route

        self.conn.execute(
            """
            INSERT INTO llm_task_routing (
                task_name, capability, model_id, description, is_bootstrap
            )
            VALUES (
                'document_rag_answerability_v2', 'chat', 'model-deepseek',
                'Default Agent KB answerability v2', false
            )
            """
        )
        self.conn.commit()
        before_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]

        result = ensure_default_agent_kb_v2_task_route(self.conn)

        self.assertTrue(result["changed"])
        self.assertEqual(
            self._model_for_task("document_rag_answerability_v2")["model_id"],
            "model-qwen",
        )
        self.assertEqual(
            self.conn.execute(
                "SELECT version FROM llm_config_version WHERE singleton = true"
            ).fetchone()["version"],
            before_version + 1,
        )

    def test_v2_route_conflict_fails_closed_without_overwrite(self) -> None:
        from app.services.llm_registry_service import ensure_default_agent_kb_v2_task_route

        self.conn.execute(
            """
            INSERT INTO llm_task_routing (
                task_name, capability, model_id, description, is_bootstrap
            )
            VALUES (
                'document_rag_answerability_v2', 'chat', 'model-custom', 'manual route', false
            )
            """
        )
        self.conn.commit()

        with self.assertRaisesRegex(RuntimeError, "default_agent_kb_v2_route_conflict"):
            ensure_default_agent_kb_v2_task_route(self.conn)

        self.assertEqual(
            self._model_for_task("document_rag_answerability_v2")["model_id"],
            "model-custom",
        )

    def test_v2_route_missing_enabled_target_fails_closed(self) -> None:
        from app.services.llm_registry_service import ensure_default_agent_kb_v2_task_route

        self.conn.execute("UPDATE llm_model_registry SET status = 'disabled' WHERE model_id = 'model-qwen'")
        self.conn.commit()

        with self.assertRaisesRegex(RuntimeError, "default_agent_kb_v2_model_unavailable"):
            ensure_default_agent_kb_v2_task_route(self.conn)

        self.assertEqual(
            self.conn.execute(
                "SELECT count(*) AS c FROM llm_task_routing WHERE task_name = 'document_rag_answerability_v2'"
            ).fetchone()["c"],
            0,
        )

    def test_task_route_batch_is_all_validated_then_single_version_write(self) -> None:
        from app.services.llm_registry_service import set_task_routes

        before_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]
        result = set_task_routes(
            self.conn,
            [
                {"task_name": "extract_patient_facts", "model_id": "model-custom", "capability": "chat"},
                {"task_name": "generate_report", "model_id": "model-qwen", "capability": "chat"},
            ],
        )
        self.assertEqual(result["updated_count"], 2)
        self.assertEqual(self._model_for_task("extract_patient_facts")["model_id"], "model-custom")
        self.assertEqual(self._model_for_task("generate_report")["model_id"], "model-qwen")
        self.assertEqual(
            self.conn.execute("SELECT version FROM llm_config_version WHERE singleton = true").fetchone()["version"],
            before_version + 1,
        )

        self.conn.execute(
            "UPDATE llm_model_registry SET capabilities = '[\"reasoning\"]'::jsonb WHERE model_id = 'model-custom'"
        )
        self.conn.commit()
        before_routes = {
            row["task_name"]: row["model_id"]
            for row in self.conn.execute(
                "SELECT task_name, model_id FROM llm_task_routing WHERE task_name IN ('extract_segment_facts', 'generate_report')"
            ).fetchall()
        }
        with self.assertRaisesRegex(ValueError, "model_capability_not_supported"):
            set_task_routes(
                self.conn,
                [
                    {"task_name": "generate_report", "model_id": "model-deepseek", "capability": "chat"},
                    {"task_name": "extract_segment_facts", "model_id": "model-custom", "capability": "chat"},
                ],
            )
        after_routes = {
            row["task_name"]: row["model_id"]
            for row in self.conn.execute(
                "SELECT task_name, model_id FROM llm_task_routing WHERE task_name IN ('extract_segment_facts', 'generate_report')"
            ).fetchall()
        }
        self.assertEqual(after_routes, before_routes)

    def test_daily_scenario_change_does_not_require_unchanged_authoring_qualification(self) -> None:
        from app.services.llm_registry_service import set_scenario_assignments

        before_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]
        result = set_scenario_assignments(
            self.conn,
            daily_chat_model_id="model-qwen",
            document_model_id="model-deepseek",
            authoring_model_id="model-deepseek",
        )

        self.assertEqual(result["changed_fields"], ["daily_chat_model_id"])
        self.assertEqual(
            self.conn.execute("SELECT model_id FROM llm_model_registry WHERE is_default_chat = true").fetchone()["model_id"],
            "model-qwen",
        )
        self.assertEqual(self._model_for_task("document_distillation_extract")["model_id"], "model-deepseek")
        self.assertEqual(self._model_for_task("general_capability_authoring_v1")["model_id"], "model-deepseek")
        self.assertEqual(
            self.conn.execute("SELECT version FROM llm_config_version WHERE singleton = true").fetchone()["version"],
            before_version + 1,
        )

    def test_batch_rejects_unsafe_document_rag_v2_model_without_partial_write(self) -> None:
        from app.services.llm_registry_service import set_task_routes

        before_version = self.conn.execute(
            "SELECT version FROM llm_config_version WHERE singleton = true"
        ).fetchone()["version"]
        before_model = self._model_for_task("generate_report")["model_id"]
        with self.assertRaisesRegex(ValueError, "default_agent_kb_v2_model_required"):
            set_task_routes(
                self.conn,
                [
                    {"task_name": "generate_report", "model_id": "model-custom", "capability": "chat"},
                    {
                        "task_name": "document_rag_answerability_v2",
                        "model_id": "model-custom",
                        "capability": "chat",
                    },
                ],
            )

        self.assertEqual(self._model_for_task("generate_report")["model_id"], before_model)
        self.assertEqual(
            self.conn.execute("SELECT version FROM llm_config_version WHERE singleton = true").fetchone()["version"],
            before_version,
        )


if __name__ == "__main__":
    unittest.main()
