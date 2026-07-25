import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.core.forbidden_models import (
    ForbiddenModelError,
    assert_api_base_allowed,
    assert_model_allowed,
    is_forbidden_api_base,
    is_forbidden_model,
)


class ForbiddenModelPredicateTests(unittest.TestCase):
    def test_detects_every_marker_casing_and_separator(self):
        for value in (
            "MiniMax-M2.7",
            "MINIMAX-M2.7",
            "minimax_m2.7",
            "MiniMax M2.7",
            "vendor/MiniMax-M2.7-preview",
        ):
            with self.subTest(value=value):
                self.assertTrue(is_forbidden_model(value))

    def test_allows_current_models(self):
        for value in ("deepseek-v4-flash", "qwen3.6-27b", "kimi-k2.5", "", None):
            with self.subTest(value=value):
                self.assertFalse(is_forbidden_model(value))

    def test_scans_all_supplied_identity_fragments(self):
        self.assertTrue(is_forbidden_model("alias-ok", "MiniMax-M2.7", None))
        self.assertFalse(is_forbidden_model("alias-ok", "deepseek-v4-flash", None))

    def test_api_base_ban_covers_any_minimax_host(self):
        self.assertTrue(is_forbidden_api_base("https://api.minimaxi.com/v1"))
        self.assertTrue(is_forbidden_api_base("https://MiniMax.example.com/v1"))
        self.assertFalse(is_forbidden_api_base("https://aiapi.chocwell.com/v1"))

    def test_assert_helpers_raise_with_actionable_message(self):
        with self.assertRaises(ForbiddenModelError) as ctx:
            assert_model_allowed("MiniMax-M2.7", where="unit-test")
        self.assertIn("unit-test", str(ctx.exception))
        self.assertIn("deepseek-v4-flash", str(ctx.exception))

        with self.assertRaises(ForbiddenModelError):
            assert_api_base_allowed("https://api.minimaxi.com/v1", where="unit-test")

        assert_model_allowed("deepseek-v4-flash", where="unit-test")
        assert_api_base_allowed("https://aiapi.chocwell.com/v1", where="unit-test")


class ConfigGateTests(unittest.TestCase):
    """Config is the earliest trigger: a banned value there poisons bootstrap."""

    def _settings(self, **overrides):
        base = dict(
            llm_model_name="deepseek-v4-flash",
            chat_available_models="deepseek-v4-flash,qwen3.6-27b",
            llm_task_model_overrides={},
            llm_api_base="https://aiapi.chocwell.com/v1",
            embedding_model_name="qwen3-embedding",
            embedding_api_base="https://aiapi.chocwell.com/v1",
            vlm_ocr_model="glm-ocr",
            vlm_ocr_api_base="http://ocr-adapter:8090/api/paas/v4",
            web_search_api_base="",
        )
        base.update(overrides)
        return SimpleNamespace(**base)

    def test_clean_config_passes(self):
        from app.core.config import _validate_forbidden_models

        _validate_forbidden_models(self._settings())

    def test_rejects_banned_llm_model_name(self):
        from app.core.config import _validate_forbidden_models

        with self.assertRaises(ForbiddenModelError):
            _validate_forbidden_models(self._settings(llm_model_name="MiniMax-M2.7"))

    def test_rejects_banned_entry_in_chat_available_models(self):
        from app.core.config import _validate_forbidden_models

        with self.assertRaises(ForbiddenModelError):
            _validate_forbidden_models(
                self._settings(chat_available_models="deepseek-v4-flash,MiniMax-M2.7")
            )

    def test_rejects_banned_task_override(self):
        from app.core.config import _validate_forbidden_models

        with self.assertRaises(ForbiddenModelError):
            _validate_forbidden_models(
                self._settings(llm_task_model_overrides={"generate_report": "MiniMax-M2.7"})
            )

    def test_rejects_minimax_api_base(self):
        from app.core.config import _validate_forbidden_models

        with self.assertRaises(ForbiddenModelError):
            _validate_forbidden_models(self._settings(llm_api_base="https://api.minimaxi.com/v1"))


class ResolveTaskModelGateTests(unittest.TestCase):
    def _settings(self, **overrides):
        base = dict(
            model_registry_enabled="false",
            llm_model_name="deepseek-v4-flash",
            llm_task_model_overrides={},
            llm_force_default_model_for_tasks=False,
        )
        base.update(overrides)
        return SimpleNamespace(**base)

    def test_banned_override_is_refused_not_returned(self):
        from app.llm.model_router import resolve_task_model

        settings = self._settings(
            llm_task_model_overrides={"generate_report": "MiniMax-M2.7"}
        )
        with self.assertRaises(ForbiddenModelError):
            resolve_task_model("generate_report", settings=settings)

    def test_banned_fallback_is_refused(self):
        from app.llm.model_router import resolve_task_model

        with self.assertRaises(ForbiddenModelError):
            resolve_task_model("unknown_task", fallback="MiniMax-M2.7", settings=self._settings())

    def test_clean_resolution_still_works(self):
        from app.llm.model_router import resolve_task_model

        self.assertEqual(
            resolve_task_model("generate_report", settings=self._settings()),
            "deepseek-v4-flash",
        )

    def test_registry_path_does_not_degrade_ban_into_silent_fallback(self):
        """Registry/DB failures fall back; the ban must escape instead."""
        from app.llm import model_router

        settings = self._settings(model_registry_enabled="true")
        with patch(
            "app.services.llm_registry_service.resolve_model_name_for_task",
            side_effect=ForbiddenModelError("banned"),
        ), patch("app.core.database.get_conn"):
            with self.assertRaises(ForbiddenModelError):
                model_router.resolve_task_model("generate_report", settings=settings)


class RegistryWriteGateTests(unittest.TestCase):
    def test_create_model_refuses_banned_identity(self):
        from app.services import llm_registry_service as service

        with self.assertRaises(ForbiddenModelError):
            service.create_model(
                object(),
                provider_id="provider-1",
                model_alias="minimax-m2.7",
                model_name="MiniMax-M2.7",
                display_name=None,
                capabilities=["chat"],
            )

    def test_create_provider_refuses_minimax_endpoint(self):
        from app.services import llm_registry_service as service

        with self.assertRaises(ForbiddenModelError):
            service.create_provider(
                object(),
                provider_name="minimax",
                display_name="MiniMax",
                api_base="https://api.minimaxi.com/v1",
                api_key="sk-test",
            )

    def test_resolved_row_gate_blocks_preexisting_banned_row(self):
        from app.services import llm_registry_service as service

        row = {
            "provider_id": "provider-1",
            "provider_name": "bootstrap",
            "api_base": "https://aiapi.chocwell.com/v1",
            "api_key_cipher": "cipher",
            "model_id": "model-m2",
            "model_alias": "MiniMax-M2.7",
            "model_name": "MiniMax-M2.7",
        }
        with patch.object(
            service, "get_key_manager", return_value=SimpleNamespace(decrypt=lambda _v: "sk-test")
        ):
            with self.assertRaises(ForbiddenModelError):
                service._resolved_from_row(
                    row, task_name="generate_report", capability="chat", config_version=1
                )


class OutboundTargetGateTests(unittest.TestCase):
    """The gate must sit at the final request target, not only on resolvers.

    Regression for the bypass found in review: an explicit model_override
    reaches the transport without passing resolve_task_model() or
    _resolved_from_row() when registry is false/shadow, or when registry is
    true but resolution falls back to settings.
    """

    def _settings(self, mode):
        from app.core.config import get_settings

        base = get_settings()
        return SimpleNamespace(**{**base.__dict__, "model_registry_enabled": mode})

    def test_model_override_is_refused_in_every_registry_mode(self):
        from app.llm.registry_runtime import resolve_chat_completion_target

        for mode in ("false", "shadow", "true"):
            with self.subTest(registry_mode=mode):
                with self.assertRaises(ForbiddenModelError):
                    resolve_chat_completion_target(
                        task_name="generate_report",
                        model_override="MiniMax-M2.7",
                        settings=self._settings(mode),
                    )

    def test_clean_override_still_resolves(self):
        from app.llm.registry_runtime import resolve_chat_completion_target

        target = resolve_chat_completion_target(
            task_name="generate_report", settings=self._settings("false")
        )
        self.assertFalse(is_forbidden_model(target.model_name))

    def test_target_construction_rejects_banned_api_base(self):
        from app.llm.registry_runtime import ChatCompletionTarget

        with self.assertRaises(ForbiddenModelError):
            ChatCompletionTarget(
                settings=self._settings("false"),
                task_name="generate_report",
                source_context={},
                model_name="deepseek-v4-flash",
                api_base="https://api.minimaxi.com/v1",
                api_key="sk-test",
                registry_mode="false",
            )


class NonChatEndpointGateTests(unittest.TestCase):
    """Embedding and OCR ship real patient data and never pass the chat gates."""

    def _settings(self, **overrides):
        base = dict(
            llm_model_name="deepseek-v4-flash",
            chat_available_models="deepseek-v4-flash",
            llm_task_model_overrides={},
            llm_api_base="https://aiapi.chocwell.com/v1",
            embedding_model_name="qwen3-embedding",
            embedding_api_base="https://aiapi.chocwell.com/v1",
            vlm_ocr_model="glm-ocr",
            vlm_ocr_api_base="http://ocr-adapter:8090/api/paas/v4",
            web_search_api_base="",
        )
        base.update(overrides)
        return SimpleNamespace(**base)

    def test_clean_non_chat_config_passes(self):
        from app.core.config import _validate_forbidden_models

        _validate_forbidden_models(self._settings())

    def test_rejects_minimax_embedding_endpoint(self):
        from app.core.config import _validate_forbidden_models

        with self.assertRaises(ForbiddenModelError):
            _validate_forbidden_models(
                self._settings(embedding_api_base="https://api.minimaxi.com/v1")
            )

    def test_rejects_minimax_ocr_endpoint(self):
        from app.core.config import _validate_forbidden_models

        with self.assertRaises(ForbiddenModelError):
            _validate_forbidden_models(
                self._settings(vlm_ocr_api_base="https://api.minimaxi.com/v1")
            )

    def test_rejects_minimax_web_search_endpoint(self):
        """Not an inference endpoint, but the ban covers any MiniMax host."""
        from app.core.config import _validate_forbidden_models

        with self.assertRaises(ForbiddenModelError):
            _validate_forbidden_models(
                self._settings(web_search_api_base="https://api.minimaxi.com/v1")
            )

    def test_rejects_banned_embedding_and_ocr_model_names(self):
        from app.core.config import _validate_forbidden_models

        for field in ("embedding_model_name", "vlm_ocr_model"):
            with self.subTest(field=field):
                with self.assertRaises(ForbiddenModelError):
                    _validate_forbidden_models(self._settings(**{field: "MiniMax-M2.7"}))


class ResolveModelNameForTaskTests(unittest.TestCase):
    """The service-level resolver has its own broad except that must not eat the ban."""

    def test_ban_is_not_downgraded_to_the_default_model(self):
        from app.services import llm_registry_service as service

        with patch.object(
            service, "resolve_provider_for_task", side_effect=ForbiddenModelError("banned")
        ):
            with self.assertRaises(ForbiddenModelError):
                service.resolve_model_name_for_task(object(), "generate_report")

    def test_ordinary_resolution_failure_still_falls_back(self):
        from app.services import llm_registry_service as service

        with patch.object(
            service, "resolve_provider_for_task", side_effect=RuntimeError("db down")
        ):
            self.assertEqual(
                service.resolve_model_name_for_task(
                    object(), "generate_report", fallback="deepseek-v4-flash"
                ),
                "deepseek-v4-flash",
            )


class RegistryMutationGateTests(unittest.TestCase):
    """Mutations that make an *existing* legacy row usable must re-check it."""

    BANNED_ROW = {
        "model_alias": "MiniMax-M2.7",
        "model_name": "MiniMax-M2.7",
        "api_base": "https://aiapi.chocwell.com/v1",
    }

    def test_enabling_a_legacy_banned_row_is_refused(self):
        from app.services import llm_registry_service as service

        def fake_fetch_one(_conn, query, params=()):
            if "is_default_chat FROM llm_model_registry" in query:
                return {"model_id": "model-m2", "is_default_chat": False}
            return dict(self.BANNED_ROW)

        with patch.object(service, "fetch_one", side_effect=fake_fetch_one):
            with self.assertRaises(ForbiddenModelError):
                service.set_model_status(object(), "model-m2", status="enabled")

    def test_routing_a_task_to_a_legacy_banned_row_is_refused(self):
        from app.services import llm_registry_service as service

        def fake_fetch_one(_conn, query, params=()):
            if "status != 'archived'" in query:
                return {"model_id": "model-m2"}
            return dict(self.BANNED_ROW)

        with patch.object(service, "fetch_one", side_effect=fake_fetch_one):
            with self.assertRaises(ForbiddenModelError):
                service.upsert_task_route(
                    object(), task_name="generate_report", model_id="model-m2"
                )

    def test_update_model_validates_merged_row_not_just_submitted_fields(self):
        from app.services import llm_registry_service as service

        with patch.object(service, "fetch_one", return_value={
            "model_id": "model-m2",
            "model_alias": "MiniMax-M2.7",
            "model_name": "MiniMax-M2.7",
            "display_name": "MiniMax-M2.7",
        }):
            # Submits only sort_order; the banned identity lives in the stored row.
            with self.assertRaises(ForbiddenModelError):
                service.update_model(object(), "model-m2", sort_order=5)


class ApiErrorMappingTests(unittest.TestCase):
    """ForbiddenModelError subclasses RuntimeError; endpoints catching only
    ValueError would leak it as an unstructured HTTP 500."""

    def test_handler_maps_ban_to_structured_400(self):
        from fastapi.testclient import TestClient

        from app.main import app

        @app.get("/__forbidden_model_probe")
        def _probe():  # pragma: no cover - exercised via TestClient
            raise ForbiddenModelError("banned at probe")

        client = TestClient(app, raise_server_exceptions=False)
        response = client.get("/__forbidden_model_probe")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "model_forbidden")


class ProviderStatusGateTests(unittest.TestCase):
    def test_enabling_a_legacy_minimax_provider_is_refused(self):
        from app.services import llm_registry_service as service

        with patch.object(
            service,
            "fetch_one",
            return_value={"provider_id": "provider-m", "api_base": "https://api.minimaxi.com/v1"},
        ):
            with self.assertRaises(ForbiddenModelError):
                service.set_provider_status(object(), "provider-m", status="enabled")

    def test_sync_refuses_to_reuse_a_legacy_minimax_provider(self):
        from app.services import llm_registry_service as service

        with patch.object(
            service,
            "fetch_one",
            return_value={"provider_id": "provider-m", "api_base": "https://api.minimaxi.com/v1"},
        ):
            with self.assertRaises(ForbiddenModelError):
                service._select_registry_sync_provider(object())


class ReadSideFilterTests(unittest.TestCase):
    """A banned row restored from a backup can still be 'enabled' in the DB."""

    def test_available_models_drops_banned_rows(self):
        from app.services import system_settings_service as service

        with patch.object(
            service,
            "fetch_all",
            return_value=[
                {"model_name": "MiniMax-M2.7", "sort_order": 0},
                {"model_name": "deepseek-v4-flash", "sort_order": 1},
            ],
        ):
            self.assertEqual(
                service.get_available_llm_models(object()), ["deepseek-v4-flash"]
            )

    def test_effective_model_does_not_return_banned_default(self):
        from app.services import system_settings_service as service

        with patch.object(service, "fetch_one", return_value={"model_name": "MiniMax-M2.7"}), \
             patch.object(service, "_read_setting", return_value=None):
            self.assertFalse(is_forbidden_model(service.get_effective_llm_model(object())))

    def test_legacy_db_default_is_filtered_even_with_empty_allowlist(self):
        """An empty CHAT_AVAILABLE_MODELS means 'no env restriction', which used
        to let a historical banned DB setting through unchecked."""
        from app.services import system_settings_service as service

        with patch.object(service, "fetch_one", return_value=None), \
             patch.object(service, "_read_setting", return_value="MiniMax-M2.7"), \
             patch.object(service, "get_settings", return_value=SimpleNamespace(
                 chat_available_models="", llm_model_name="deepseek-v4-flash")):
            self.assertEqual(service.get_effective_llm_model(object()), "deepseek-v4-flash")


if __name__ == "__main__":
    unittest.main()
