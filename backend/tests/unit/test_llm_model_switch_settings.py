from __future__ import annotations

import hashlib
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class TestLlmModelSwitchSettings(unittest.TestCase):
    def test_released_default_agent_kb_v2_flag_defaults_on(self):
        from app.core import config as config_mod

        previous = os.environ.pop("FEATURE_DEFAULT_AGENT_KB_GROUNDING_V2", None)
        try:
            with patch.object(config_mod, "_load_env_file"):
                config_mod.reset_runtime_caches()
                self.assertTrue(
                    config_mod.get_settings().feature_default_agent_kb_grounding_v2
                )
        finally:
            if previous is not None:
                os.environ["FEATURE_DEFAULT_AGENT_KB_GROUNDING_V2"] = previous
            config_mod.reset_runtime_caches()

    def test_v2_task_has_independent_model_and_token_budget(self):
        from app.llm.client import _task_max_tokens
        from app.llm.model_router import default_task_model_map

        self.assertEqual(
            default_task_model_map()["document_rag_answerability_v2"],
            "qwen3.6-27b",
        )
        self.assertEqual(_task_max_tokens("document_rag_answerability_v2", 2000), 2400)

    def test_legacy_prompt_fixture_is_unchanged_and_v2_is_separate(self):
        prompt_dir = _BACKEND_DIR / "app" / "llm" / "prompts" / "tasks"
        legacy = (prompt_dir / "document_rag_answerability.md").read_bytes()
        v2 = (prompt_dir / "document_rag_answerability_v2.md").read_bytes()
        v2_system = (
            _BACKEND_DIR
            / "app"
            / "llm"
            / "prompts"
            / "system"
            / "document_rag_answerability_v2.md"
        ).read_bytes()

        self.assertEqual(
            hashlib.sha256(legacy).hexdigest(),
            "c119372ac0184678a86d7c0b7f229142b52d071fc899dd0dd810581a42b2fa37",
        )
        self.assertNotEqual(hashlib.sha256(legacy).digest(), hashlib.sha256(v2).digest())
        self.assertIn(b"default_agent_kb_decision_v2", v2)
        self.assertIn("证据状态与原文摘录选择器".encode(), v2_system)

    def test_force_default_model_for_tasks_overrides_legacy_hardcoded_task_default(self):
        from app.llm.model_router import resolve_task_model

        settings = SimpleNamespace(
            model_registry_enabled="false",
            llm_model_name="Qwen3.6-27B",
            llm_force_default_model_for_tasks=True,
            llm_task_model_overrides={},
        )

        self.assertEqual(
            resolve_task_model("extract_patient_facts", settings=settings),
            "Qwen3.6-27B",
        )
        self.assertEqual(
            resolve_task_model("unknown_task", fallback="legacy-model-x", settings=settings),
            "Qwen3.6-27B",
        )

    def test_legacy_task_default_still_applies_without_force_switch(self):
        from app.llm.model_router import resolve_task_model

        settings = SimpleNamespace(
            model_registry_enabled="false",
            llm_model_name="Qwen3.6-27B",
            llm_force_default_model_for_tasks=False,
            llm_task_model_overrides={},
        )

        self.assertEqual(
            resolve_task_model("extract_patient_facts", settings=settings),
            "deepseek-v4-flash",
        )

    def test_llm_registry_tls_allows_debug_loopback_http(self):
        from app.api.v1 import llm_registry

        request = SimpleNamespace(
            headers={},
            url=SimpleNamespace(scheme="http"),
            client=SimpleNamespace(host="127.0.0.1"),
        )
        settings = SimpleNamespace(llm_mock_mode=False, auth_debug_mode=True)

        with patch.object(llm_registry, "get_settings", return_value=settings):
            llm_registry._require_tls(request)

    def test_llm_registry_tls_rejects_debug_non_loopback_http(self):
        from fastapi import HTTPException

        from app.api.v1 import llm_registry

        request = SimpleNamespace(
            headers={},
            url=SimpleNamespace(scheme="http"),
            client=SimpleNamespace(host="203.0.113.10"),
        )
        settings = SimpleNamespace(llm_mock_mode=False, auth_debug_mode=True)

        with patch.object(llm_registry, "get_settings", return_value=settings):
            with self.assertRaises(HTTPException) as raised:
                llm_registry._require_tls(request)

        self.assertEqual(raised.exception.status_code, 426)

    def test_sync_registry_models_adds_deepseek_to_existing_provider(self):
        from app.services import llm_registry_service as service

        inserted: list[tuple] = []
        queries: list[str] = []

        def fake_fetch_one(_conn, query, params=()):
            if "MAX(sort_order)" in query:
                return {"next_sort_order": 10}
            if "WHERE model_name = %s" in query:
                return {"model_id": "m-m2"} if params[0] == "legacy-model-x" else None
            if "WHERE model_alias = %s" in query:
                return None
            return None

        def fake_execute(_conn, query, params=()):
            queries.append(query)
            inserted.append(params)

        settings = SimpleNamespace(
            chat_available_models="legacy-model-x",
            llm_model_name="legacy-model-x",
        )
        with patch.object(service, "get_settings", return_value=settings), patch.object(
            service,
            "_select_registry_sync_provider",
            return_value={"provider_id": "provider-1"},
        ), patch.object(service, "fetch_one", side_effect=fake_fetch_one), patch.object(
            service,
            "execute",
            side_effect=fake_execute,
        ), patch.object(
            service,
            "_bump_config_version",
            return_value=7,
        ), patch.object(
            service,
            "_after_config_write",
            return_value=7,
        ):
            result = service.sync_registry_models_from_settings(object())

        self.assertEqual(result["created_models"], ["deepseek-v4-flash"])
        self.assertEqual(len(inserted), 1)
        self.assertEqual(inserted[0][1], "provider-1")
        self.assertEqual(inserted[0][3], "deepseek-v4-flash")
        self.assertIn("'enabled', false, false", queries[0])

    def test_promote_default_model_can_sync_bootstrap_routes_with_single_version_bump(self):
        from app.services import llm_registry_service as service

        calls: list[str] = []
        with patch.object(service, "_promote_default_model_without_version", side_effect=lambda *_args, **_kwargs: calls.append("promote")), patch.object(
            service,
            "_sync_bootstrap_task_routes_without_version",
            side_effect=lambda *_args, **_kwargs: calls.append("routes") or 10,
        ), patch.object(
            service,
            "ensure_exactly_one_active_default",
            side_effect=lambda *_args, **_kwargs: calls.append("ensure"),
        ), patch.object(
            service,
            "_bump_config_version",
            side_effect=lambda *_args, **_kwargs: calls.append("bump") or 12,
        ), patch.object(
            service,
            "_after_config_write",
            side_effect=lambda *_args, **_kwargs: calls.append("snapshot") or 12,
        ):
            result = service.promote_default_model_and_sync_bootstrap_routes(object(), "model-2")

        self.assertEqual(result["model_id"], "model-2")
        self.assertEqual(result["bootstrap_task_routes_synced"], 10)
        self.assertEqual(result["global_config_version"], 12)
        self.assertEqual(calls, ["promote", "routes", "ensure", "bump", "snapshot"])

    def test_promote_default_model_endpoint_path_also_syncs_bootstrap_routes(self):
        from app.services import llm_registry_service as service

        with patch.object(
            service,
            "promote_default_model_and_sync_bootstrap_routes",
            return_value={"model_id": "model-2", "bootstrap_task_routes_synced": 10, "global_config_version": 12},
        ) as promoted:
            result = service.promote_default_model(object(), "model-2")

        promoted.assert_called_once()
        self.assertEqual(result["bootstrap_task_routes_synced"], 10)

    def test_upsert_task_route_marks_conflict_update_as_manual_route(self):
        from app.services import llm_registry_service as service

        queries: list[str] = []
        with patch.object(service, "fetch_one", return_value={"model_id": "model-manual"}), patch.object(
            service,
            "execute",
            side_effect=lambda _conn, query, _params=(): queries.append(query),
        ), patch.object(
            service,
            "_bump_config_version",
            return_value=13,
        ), patch.object(
            service,
            "_after_config_write",
            return_value=13,
        ):
            result = service.upsert_task_route(
                object(),
                task_name="extract_patient_facts",
                model_id="model-manual",
                description="manual override",
            )

        self.assertEqual(result["global_config_version"], 13)
        self.assertIn("is_bootstrap = false", queries[0])

    def test_set_default_llm_model_uses_registry_route_sync_when_model_exists(self):
        from app.services import system_settings_service as service

        with patch.object(service, "fetch_one", return_value={"model_id": "model-deepseek"}), patch(
            "app.services.llm_registry_service.promote_default_model_and_sync_bootstrap_routes",
            return_value={"global_config_version": 9, "bootstrap_task_routes_synced": 10},
        ):
            result = service.set_default_llm_model(object(), model_name="deepseek-v4-flash", updated_by="admin")

        self.assertEqual(result["current_model"], "deepseek-v4-flash")
        self.assertEqual(result["source"], "registry")
        self.assertEqual(result["bootstrap_task_routes_synced"], 10)
        self.assertEqual(result["global_config_version"], 9)

    def test_available_models_prefers_enabled_registry_models(self):
        from app.services import system_settings_service as service

        with patch.object(
            service,
            "fetch_all",
            return_value=[
                {"model_name": "legacy-model-x"},
                {"model_name": "deepseek-v4-flash"},
            ],
        ):
            result = service.get_available_llm_models(object())

        self.assertEqual(result, ["legacy-model-x", "deepseek-v4-flash"])

    def test_available_models_falls_back_to_env_and_keeps_default_candidate(self):
        from app.services import system_settings_service as service

        settings = SimpleNamespace(
            chat_available_models="kimi-k2.5",
            llm_model_name="legacy-model-x",
        )
        with patch.object(service, "fetch_all", return_value=[]), patch.object(service, "get_settings", return_value=settings):
            result = service.get_available_llm_models(object())

        self.assertEqual(result, ["kimi-k2.5", "legacy-model-x"])


if __name__ == "__main__":
    unittest.main()
