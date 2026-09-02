from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, patch

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class TestLlmModelSwitchSettings(unittest.TestCase):
    def test_document_registry_routes_target_the_configured_qwen38_model_name(self):
        from app.services import llm_registry_service as service

        self.assertEqual(service.DOCUMENT_RAG_ANSWER_MODEL, "Qwen3.8-27B-FP8")
        self.assertEqual(
            service.DOCUMENT_VISUAL_STRUCTURE_MODEL,
            service.DOCUMENT_RAG_ANSWER_MODEL,
        )
        self.assertEqual(
            service.DOCUMENT_VISUAL_TABLE_MODEL,
            service.DOCUMENT_RAG_ANSWER_MODEL,
        )
        self.assertEqual(
            service.DOCUMENT_VISUAL_QA_MODEL,
            service.DOCUMENT_RAG_ANSWER_MODEL,
        )

    def test_document_answer_legacy_rail_keeps_mainline_model_default(self):
        from app.llm.client import _task_max_tokens
        from app.llm.model_router import default_task_model_map

        self.assertEqual(
            default_task_model_map()["document_rag_answerability"],
            "qwen3.6-27b",
        )
        self.assertEqual(_task_max_tokens("document_rag_answerability", 2000), 1800)
        self.assertEqual(_task_max_tokens("document_model_general_answer", 2000), 900)

    def test_document_answer_prompt_requires_claim_target_and_exact_support(self):
        prompt_dir = _BACKEND_DIR / "app" / "llm" / "prompts" / "tasks"
        prompt = (prompt_dir / "document_rag_answerability.md").read_text(encoding="utf-8")

        self.assertIn("question_targets", prompt)
        self.assertIn("exact_quote", prompt)
        self.assertIn("target_relation", prompt)
        self.assertIn("宿主", prompt)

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

    def test_inner_nginx_preserves_trusted_https_forwarding(self):
        from pathlib import Path

        config_path = Path(__file__).resolve().parents[3] / "infra" / "nginx" / "conf.d" / "default.conf"
        config = config_path.read_text(encoding="utf-8")

        self.assertIn("map $http_x_forwarded_proto $client_request_scheme", config)
        self.assertIn("https https;", config)
        self.assertEqual(
            config.count("proxy_set_header X-Forwarded-Proto $client_request_scheme;"),
            3,
        )
        api_location = config.split("location /api/ {", 1)[1].split("\n  }", 1)[0]
        self.assertIn("add_header X-Accel-Buffering no always;", api_location)
        self.assertNotIn("proxy_set_header X-Forwarded-Proto $scheme;", config)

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

    def test_scenario_assignments_save_three_usages_with_one_version_bump(self):
        from app.services import llm_registry_service as service

        calls: list[tuple] = []
        with patch.object(
            service,
            "_current_scenario_assignments",
            return_value={
                "daily_chat_model_id": "model-old-chat",
                "document_model_id": "model-old-doc",
                "authoring_model_id": "model-old-author",
            },
        ), patch.object(
            service,
            "_require_active_model",
            side_effect=lambda _conn, model_id, where: calls.append(("validate", model_id, where)),
        ), patch.object(
            service,
            "_promote_default_model_without_version",
            side_effect=lambda _conn, model_id: calls.append(("promote", model_id)),
        ), patch.object(
            service,
            "_require_authoring_model_qualified",
            side_effect=lambda _conn, model_id: calls.append(("validate_authoring", model_id)),
        ), patch.object(
            service,
            "_sync_bootstrap_task_routes_without_version",
            side_effect=lambda _conn, model_id: calls.append(("sync_bootstrap", model_id)) or 7,
        ), patch.object(
            service,
            "_upsert_task_route_without_version",
            side_effect=lambda _conn, **kwargs: calls.append(("route", kwargs)),
        ), patch.object(
            service,
            "ensure_exactly_one_active_default",
            side_effect=lambda _conn: calls.append(("ensure",)),
        ), patch.object(
            service,
            "_bump_config_version",
            side_effect=lambda _conn: calls.append(("bump",)) or 21,
        ), patch.object(
            service,
            "_after_config_write",
            side_effect=lambda _conn, version: calls.append(("snapshot", version)) or version,
        ):
            result = service.set_scenario_assignments(
                object(),
                daily_chat_model_id="model-chat",
                document_model_id="model-doc",
                authoring_model_id="model-author",
            )

        route_calls = [call for call in calls if call[0] == "route"]
        self.assertEqual(result["global_config_version"], 21)
        self.assertEqual(route_calls[0][1]["task_name"], service.DOCUMENT_DISTILLATION_ROUTE)
        self.assertEqual(route_calls[0][1]["model_id"], "model-doc")
        self.assertEqual(route_calls[1][1]["task_name"], service.GENERAL_CAPABILITY_AUTHORING_ROUTE)
        self.assertEqual(route_calls[1][1]["model_id"], "model-author")
        self.assertEqual([call[0] for call in calls].count("bump"), 1)
        self.assertEqual(calls[-2:], [("bump",), ("snapshot", 21)])

    def test_scenario_assignments_rejects_unqualified_authoring_model_before_writes(self):
        from app.services import llm_registry_service as service

        with patch.object(
            service,
            "_current_scenario_assignments",
            return_value={
                "daily_chat_model_id": "model-old-chat",
                "document_model_id": "model-old-doc",
                "authoring_model_id": "model-old-author",
            },
        ), patch.object(service, "_require_active_model"), patch.object(
            service,
            "_require_authoring_model_qualified",
            side_effect=ValueError("authoring_model_unqualified"),
        ), patch.object(service, "_promote_default_model_without_version") as promote, patch.object(
            service,
            "_bump_config_version",
        ) as bump:
            with self.assertRaisesRegex(ValueError, "authoring_model_unqualified"):
                service.set_scenario_assignments(
                    object(),
                    daily_chat_model_id="model-chat",
                    document_model_id="model-doc",
                    authoring_model_id="model-author",
                )

        promote.assert_not_called()
        bump.assert_not_called()

    def test_scenario_assignments_allows_daily_change_when_existing_authoring_is_unqualified(self):
        from app.services import llm_registry_service as service

        calls: list[tuple] = []
        with patch.object(
            service,
            "_current_scenario_assignments",
            return_value={
                "daily_chat_model_id": "model-old-chat",
                "document_model_id": "model-doc",
                "authoring_model_id": "model-author",
            },
        ), patch.object(
            service,
            "_require_active_model",
            side_effect=lambda _conn, model_id, **kwargs: calls.append(("validate", model_id)),
        ), patch.object(service, "_assert_registry_model_allowed"), patch.object(
            service,
            "_require_authoring_model_qualified",
        ) as qualify, patch.object(
            service,
            "_promote_default_model_without_version",
            side_effect=lambda _conn, model_id: calls.append(("promote", model_id)),
        ), patch.object(service, "_sync_bootstrap_task_routes_without_version", return_value=2), patch.object(
            service,
            "_upsert_task_route_without_version",
        ), patch.object(service, "ensure_exactly_one_active_default"), patch.object(
            service,
            "_bump_config_version",
            return_value=22,
        ), patch.object(service, "_after_config_write", return_value=22):
            result = service.set_scenario_assignments(
                object(),
                daily_chat_model_id="model-new-chat",
                document_model_id="model-doc",
                authoring_model_id="model-author",
            )

        self.assertEqual(result["changed_fields"], ["daily_chat_model_id"])
        self.assertEqual(calls, [("validate", "model-new-chat"), ("promote", "model-new-chat")])
        qualify.assert_not_called()

    def test_task_route_batch_validates_all_then_writes_once(self):
        from app.services import llm_registry_service as service

        calls: list[tuple] = []
        routes = [
            {"task_name": "task-a", "model_id": "model-a", "capability": "chat", "description": "A"},
            {"task_name": "task-b", "model_id": "model-b", "capability": "chat", "description": "B"},
        ]
        with patch.object(
            service,
            "_require_active_model",
            side_effect=lambda _conn, model_id, **kwargs: calls.append(("validate", model_id, kwargs["capability"])),
        ), patch.object(
            service,
            "_upsert_task_route_without_version",
            side_effect=lambda _conn, **kwargs: calls.append(("write", kwargs["task_name"], kwargs["model_id"])),
        ), patch.object(
            service,
            "_bump_config_version",
            side_effect=lambda _conn: calls.append(("bump",)) or 44,
        ), patch.object(
            service,
            "_after_config_write",
            side_effect=lambda _conn, version: calls.append(("snapshot", version)) or version,
        ):
            result = service.set_task_routes(object(), routes)

        self.assertEqual(result["updated_count"], 2)
        self.assertEqual(
            calls,
            [
                ("validate", "model-a", "chat"),
                ("validate", "model-b", "chat"),
                ("write", "task-a", "model-a"),
                ("write", "task-b", "model-b"),
                ("bump",),
                ("snapshot", 44),
            ],
        )

    def test_task_route_batch_rejects_unqualified_authoring_model_before_writes(self):
        from app.services import llm_registry_service as service

        routes = [
            {"task_name": "task-a", "model_id": "model-a", "capability": "chat"},
            {
                "task_name": service.GENERAL_CAPABILITY_AUTHORING_ROUTE,
                "model_id": "model-author",
                "capability": "chat",
            },
        ]
        with patch.object(service, "_require_active_model"), patch.object(
            service,
            "_require_authoring_model_qualified",
            side_effect=ValueError("authoring_model_unqualified"),
        ), patch.object(service, "_upsert_task_route_without_version") as write, patch.object(
            service,
            "_bump_config_version",
        ) as bump:
            with self.assertRaisesRegex(ValueError, "authoring_model_unqualified"):
                service.set_task_routes(object(), routes)

        write.assert_not_called()
        bump.assert_not_called()

    def test_non_chat_models_are_not_auto_imported(self):
        from app.services import llm_registry_service as service

        self.assertTrue(service._is_likely_non_chat_model("qwen3-embedding"))
        self.assertTrue(service._is_likely_non_chat_model("bge-m3"))
        self.assertTrue(service._is_likely_non_chat_model("gte-reranker-v2"))
        self.assertTrue(service._is_likely_non_chat_model("flux-1-dev"))
        self.assertTrue(service._is_likely_non_chat_model("qwen-image"))
        self.assertFalse(service._is_likely_non_chat_model("qwen3.6-35b-a3b"))

    def test_qualification_survives_unrelated_global_version_change(self):
        from app.services import general_authoring_session_service as service

        row = {
            "passed": True,
            "config_version": 23,
            "case_results": [
                {"suite": service.QUALIFICATION_SUITE, "case": case, "passed": True}
                for case in service.QUALIFICATION_CASES
            ],
        }
        resolved = SimpleNamespace(provider_id="provider-1", model_id="model-1", config_version=99)
        with patch.object(service, "fetch_one", return_value=row), patch.object(
            service,
            "qualification_model_configuration_matches",
            return_value=True,
        ) as matches:
            self.assertTrue(service.route_is_qualified(object(), resolved))

        matches.assert_called_once_with(
            ANY,
            provider_id="provider-1",
            model_id="model-1",
            qualification_config_version=23,
        )

    def test_qualification_fails_when_provider_or_model_changed_since_snapshot(self):
        from app.services import general_authoring_session_service as service

        row = {
            "passed": True,
            "config_version": 23,
            "case_results": [
                {"suite": service.QUALIFICATION_SUITE, "case": case, "passed": True}
                for case in service.QUALIFICATION_CASES
            ],
        }
        resolved = SimpleNamespace(provider_id="provider-1", model_id="model-1", config_version=24)
        with patch.object(service, "fetch_one", return_value=row), patch.object(
            service,
            "qualification_model_configuration_matches",
            return_value=False,
        ):
            self.assertFalse(service.route_is_qualified(object(), resolved))

    def test_qualification_identity_ignores_unrelated_version_but_detects_endpoint_change(self):
        from app.services import llm_registry_service as service

        snapshot = {
            "providers": [{
                "provider_id": "provider-1",
                "provider_type": "openai_compatible",
                "api_base": "https://models.example.com/v1",
                "api_key_cipher": "cipher-1",
                "api_key_kid": "kid-1",
                "status": "enabled",
            }],
            "models": [{
                "model_id": "model-1",
                "provider_id": "provider-1",
                "model_name": "qwen-strong",
                "capabilities": ["reasoning", "chat"],
                "status": "enabled",
            }],
        }
        current = {
            "provider_id": "provider-1",
            "provider_type": "openai_compatible",
            "api_base": "https://models.example.com/v1/",
            "api_key_cipher": "cipher-1",
            "api_key_kid": "kid-1",
            "provider_status": "enabled",
            "model_id": "model-1",
            "model_name": "qwen-strong",
            "capabilities": ["chat", "reasoning"],
            "model_status": "enabled",
        }
        with patch.object(
            service,
            "fetch_one",
            side_effect=[{"snapshot_json": snapshot}, current],
        ):
            self.assertTrue(
                service.qualification_model_configuration_matches(
                    object(),
                    provider_id="provider-1",
                    model_id="model-1",
                    qualification_config_version=23,
                )
            )

        changed = {**current, "api_base": "https://other.example.com/v1"}
        with patch.object(
            service,
            "fetch_one",
            side_effect=[{"snapshot_json": snapshot}, changed],
        ):
            self.assertFalse(
                service.qualification_model_configuration_matches(
                    object(),
                    provider_id="provider-1",
                    model_id="model-1",
                    qualification_config_version=23,
                )
            )

    def test_qualification_check_does_not_create_missing_snapshot_from_read_path(self):
        from app.services import llm_registry_service as service

        with patch.object(service, "fetch_one", return_value=None), patch.object(
            service,
            "_write_config_snapshot",
        ) as write_snapshot:
            self.assertFalse(
                service.qualification_model_configuration_matches(
                    object(),
                    provider_id="provider-1",
                    model_id="model-1",
                    qualification_config_version=23,
                )
            )

        write_snapshot.assert_not_called()

    def test_existing_document_answer_route_is_preserved_as_operator_configuration(self):
        from app.services import llm_registry_service as service

        existing = {
            "task_name": service.DOCUMENT_RAG_ANSWER_TASK,
            "capability": "chat",
            "model_id": "model-qwen",
            "model_name": "operator-selected-answerability-model",
            "capabilities": ["chat"],
            "model_status": "enabled",
            "provider_status": "enabled",
            "is_bootstrap": True,
        }
        with patch.object(service, "fetch_one", side_effect=[existing, None]), patch.object(
            service,
            "fetch_all",
        ) as fetch_targets, patch.object(
            service,
            "execute",
        ) as execute, patch.object(
            service,
            "upsert_task_route",
            return_value={"task_name": service.DOCUMENT_RAG_ANSWER_TASK, "global_config_version": 25},
        ) as upsert, patch.object(service, "get_config_version", return_value=24):
            result = service.ensure_document_rag_answer_task_route(object())

        self.assertFalse(result["changed"])
        fetch_targets.assert_not_called()
        upsert.assert_not_called()
        execute.assert_not_called()

    def test_missing_document_answer_route_bootstraps_only_fixed_legacy_model(self):
        from app.services import llm_registry_service as service

        fixed = {
            "model_id": "model-fixed",
            "model_name": service.DOCUMENT_RAG_ANSWER_MODEL,
            "capabilities": ["chat"],
        }
        with patch.object(service, "fetch_one", return_value=None), patch.object(
            service,
            "fetch_all",
            return_value=[fixed],
        ) as fetch_targets, patch.object(service, "execute"), patch.object(
            service,
            "upsert_task_route",
            return_value={
                "task_name": service.DOCUMENT_RAG_ANSWER_TASK,
                "global_config_version": 40,
            },
        ) as upsert:
            result = service.ensure_document_rag_answer_task_route(object())

        query, params = fetch_targets.call_args.args[1:]
        self.assertIn("m.model_name = %s", query)
        self.assertNotIn("m.is_default_chat = true", query)
        self.assertEqual(params, (service.DOCUMENT_RAG_ANSWER_MODEL,))
        self.assertEqual(result["model_id"], "model-fixed")
        self.assertEqual(result["model_name"], service.DOCUMENT_RAG_ANSWER_MODEL)
        self.assertEqual(upsert.call_args.kwargs["model_id"], "model-fixed")

    def test_missing_document_answer_route_ignores_different_default_chat(self):
        from app.services import llm_registry_service as service

        def exact_fixed_query(_conn, query, params):
            self.assertIn("m.model_name = %s", query)
            self.assertEqual(params, (service.DOCUMENT_RAG_ANSWER_MODEL,))
            return [
                {
                    "model_id": "model-fixed-nondefault",
                    "model_name": service.DOCUMENT_RAG_ANSWER_MODEL,
                    "capabilities": ["chat"],
                }
            ]

        with patch.object(service, "fetch_one", return_value=None), patch.object(
            service,
            "fetch_all",
            side_effect=exact_fixed_query,
        ), patch.object(service, "execute"), patch.object(
            service,
            "upsert_task_route",
            return_value={
                "task_name": service.DOCUMENT_RAG_ANSWER_TASK,
                "global_config_version": 41,
            },
        ) as upsert:
            result = service.ensure_document_rag_answer_task_route(object())

        self.assertEqual(result["model_id"], "model-fixed-nondefault")
        self.assertEqual(upsert.call_args.kwargs["model_id"], "model-fixed-nondefault")

    def test_missing_document_answer_route_does_not_fall_back_to_default_chat(self):
        from app.services import llm_registry_service as service

        with patch.object(service, "fetch_one", return_value=None), patch.object(
            service,
            "fetch_all",
            return_value=[],
        ), patch.object(service, "execute") as execute, patch.object(
            service,
            "upsert_task_route",
        ) as upsert, patch.object(
            service,
            "get_config_version",
            return_value=42,
        ):
            result = service.ensure_document_rag_answer_task_route(object())

        self.assertIsNone(result["model_id"])
        self.assertIsNone(result["model_name"])
        self.assertFalse(result["changed"])
        upsert.assert_not_called()
        execute.assert_not_called()

    def test_missing_document_answer_route_rejects_conflicting_fixed_models(self):
        from app.services import llm_registry_service as service

        rows = [
            {
                "model_id": "model-fixed-a",
                "model_name": service.DOCUMENT_RAG_ANSWER_MODEL,
                "capabilities": ["chat"],
            },
            {
                "model_id": "model-fixed-b",
                "model_name": service.DOCUMENT_RAG_ANSWER_MODEL,
                "capabilities": ["chat"],
            },
        ]
        with patch.object(service, "fetch_one", return_value=None), patch.object(
            service,
            "fetch_all",
            return_value=rows,
        ), patch.object(service, "execute") as execute, patch.object(
            service,
            "upsert_task_route",
        ) as upsert, patch.object(
            service,
            "get_config_version",
            return_value=43,
        ):
            result = service.ensure_document_rag_answer_task_route(object())

        self.assertIsNone(result["model_id"])
        self.assertFalse(result["changed"])
        upsert.assert_not_called()
        execute.assert_not_called()

    def test_existing_model_general_route_is_preserved_as_operator_configuration(self):
        from app.services import llm_registry_service as service

        existing = {
            "task_name": service.DOCUMENT_MODEL_GENERAL_TASK,
            "capability": "chat",
            "model_id": "model-custom",
            "model_name": "custom-chat-model",
            "capabilities": ["chat"],
            "model_status": "enabled",
            "provider_status": "enabled",
            "is_bootstrap": False,
        }
        with patch.object(service, "fetch_one", return_value=existing), patch.object(
            service, "fetch_all"
        ) as fetch_targets, patch.object(
            service, "upsert_task_route"
        ) as upsert, patch.object(
            service, "get_config_version", return_value=31
        ):
            result = service.ensure_document_model_general_task_route(object())

        self.assertFalse(result["changed"])
        self.assertEqual(result["model_id"], "model-custom")
        fetch_targets.assert_not_called()
        upsert.assert_not_called()

    def test_connect_provider_persists_discovered_models_with_one_version_bump(self):
        from app.core.forbidden_models import ForbiddenModelError
        from app.services import llm_registry_service as service

        writes: list[tuple[str, tuple]] = []

        def fake_assert_model_allowed(model_name, *, where):
            if model_name == "blocked-model":
                raise ForbiddenModelError("blocked")

        key_manager = SimpleNamespace(
            encrypt=lambda value: f"encrypted:{value}",
            current_kid="kid-1",
        )
        with patch.object(
            service,
            "_discover_openai_compatible_models",
            return_value=(["model-alpha", "blocked-model", "org/model-beta"], False),
        ), patch.object(
            service,
            "assert_model_allowed",
            side_effect=fake_assert_model_allowed,
        ), patch.object(
            service,
            "get_key_manager",
            return_value=key_manager,
        ), patch.object(
            service,
            "fetch_all",
            return_value=[{"model_alias": "model-alpha"}],
        ), patch.object(
            service,
            "fetch_one",
            return_value={"next_sort_order": 4},
        ), patch.object(
            service,
            "execute",
            side_effect=lambda _conn, query, params=(): writes.append((query, params)),
        ), patch.object(
            service,
            "_bump_config_version",
            return_value=31,
        ) as bump, patch.object(
            service,
            "_after_config_write",
            return_value=31,
        ) as snapshot, patch.object(
            service,
            "key_status_payload",
            return_value={"key_mode": "persistent_v2"},
        ):
            result = service.connect_provider_and_discover(
                object(),
                display_name="院内模型服务",
                api_base="https://models.example.com/v1/",
                api_key="secret",
            )

        self.assertEqual(result["discovered_model_count"], 2)
        self.assertEqual(result["forbidden_model_count"], 1)
        self.assertFalse(result["manual_model_required"])
        self.assertEqual(result["global_config_version"], 31)
        self.assertEqual(len(writes), 3)
        self.assertEqual(writes[0][1][3], "https://models.example.com/v1")
        self.assertEqual(writes[1][1][2], "model-alpha-2")
        self.assertEqual(writes[1][1][5], '["chat"]')
        self.assertEqual(writes[2][1][2], "org-model-beta")
        bump.assert_called_once()
        snapshot.assert_called_once()

    def test_connect_provider_rejects_incomplete_service_address_before_network_call(self):
        from app.services import llm_registry_service as service

        with patch.object(service, "_discover_openai_compatible_models") as discover:
            with self.assertRaisesRegex(ValueError, "provider_api_base_invalid"):
                service.connect_provider_and_discover(
                    object(),
                    display_name="院内模型服务",
                    api_base="models.example.com/v1",
                )

        discover.assert_not_called()

    def test_connect_provider_keeps_manual_path_when_model_discovery_is_unavailable(self):
        from app.services import llm_registry_service as service

        writes: list[tuple[str, tuple]] = []
        key_manager = SimpleNamespace(
            encrypt=lambda value: f"encrypted:{value}",
            current_kid="kid-1",
        )
        with patch.object(
            service,
            "_discover_openai_compatible_models",
            side_effect=ValueError("provider_discovery_timeout"),
        ), patch.object(service, "get_key_manager", return_value=key_manager), patch.object(
            service,
            "fetch_all",
            return_value=[],
        ), patch.object(service, "fetch_one", return_value={"next_sort_order": 0}), patch.object(
            service,
            "execute",
            side_effect=lambda _conn, query, params=(): writes.append((query, params)),
        ), patch.object(service, "_bump_config_version", return_value=32), patch.object(
            service,
            "_after_config_write",
            return_value=32,
        ), patch.object(service, "key_status_payload", return_value={"key_mode": "persistent_v2"}):
            result = service.connect_provider_and_discover(
                object(),
                display_name="院内模型服务",
                api_base="https://models.example.com/v1",
                api_key="secret",
            )

        self.assertEqual(len(writes), 1)
        self.assertTrue(result["manual_model_required"])
        self.assertEqual(result["discovery_warning"], "provider_discovery_timeout")
        self.assertEqual(result["global_config_version"], 32)

    def test_connect_provider_still_rejects_invalid_credentials_without_writes(self):
        from app.services import llm_registry_service as service

        with patch.object(
            service,
            "_discover_openai_compatible_models",
            side_effect=ValueError("provider_credentials_rejected"),
        ), patch.object(service, "execute") as write:
            with self.assertRaisesRegex(ValueError, "provider_credentials_rejected"):
                service.connect_provider_and_discover(
                    object(),
                    display_name="院内模型服务",
                    api_base="https://models.example.com/v1",
                    api_key="bad-secret",
                )

        write.assert_not_called()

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
