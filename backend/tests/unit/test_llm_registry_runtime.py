from __future__ import annotations

import json
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
from pydantic import BaseModel

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class TestExactRouteQualificationPolicy(unittest.TestCase):
    @staticmethod
    def _resolved(task_name: str) -> SimpleNamespace:
        return SimpleNamespace(
            provider_id="provider-1",
            provider_name="registry-provider",
            api_base="https://registry.example/v1",
            api_key="registry-key",
            api_base_fingerprint="fingerprint",
            model_id="model-1",
            model_alias="deepseek-v4-flash",
            model_name="deepseek-v4-flash",
            capability="chat",
            task_name=task_name,
            config_version=28,
        )

    @staticmethod
    def _settings() -> SimpleNamespace:
        return SimpleNamespace(model_registry_enabled="true")

    def test_default_agent_exact_route_uses_default_agent_qualification(self) -> None:
        from app.llm.registry_runtime import resolve_exact_chat_completion_target

        conn = SimpleNamespace(commit=lambda: None)

        @contextmanager
        def fake_conn():
            yield conn

        resolved = self._resolved("default_agent_turn_v1")
        with patch("app.llm.registry_runtime.get_conn", fake_conn), patch(
            "app.llm.registry_runtime.effective_model_registry_mode", return_value="true"
        ), patch(
            "app.llm.registry_runtime.resolve_provider_for_exact_task_route", return_value=resolved
        ), patch(
            "app.llm.registry_runtime.get_effective_qwen36_thinking_mode",
            return_value=("provider_default", "default"),
        ), patch(
            "app.services.default_agent_model_governance.route_is_qualified", return_value=True
        ) as default_qualified, patch(
            "app.services.authoring_model_governance.route_is_qualified", return_value=False
        ) as authoring_qualified:
            target = resolve_exact_chat_completion_target(
                task_name="default_agent_turn_v1",
                source_context={"source_kind": "agent_runtime_run", "source_id": "run-1"},
                settings=self._settings(),
            )

        default_qualified.assert_called_once_with(conn, resolved)
        authoring_qualified.assert_not_called()
        self.assertTrue(target.exact_route)
        self.assertEqual(target.model_name, "deepseek-v4-flash")

    def test_authoring_exact_route_keeps_authoring_qualification(self) -> None:
        from app.llm.registry_runtime import resolve_exact_chat_completion_target

        conn = SimpleNamespace(commit=lambda: None)

        @contextmanager
        def fake_conn():
            yield conn

        resolved = self._resolved("general_capability_authoring_v1")
        with patch("app.llm.registry_runtime.get_conn", fake_conn), patch(
            "app.llm.registry_runtime.effective_model_registry_mode", return_value="true"
        ), patch(
            "app.llm.registry_runtime.resolve_provider_for_exact_task_route", return_value=resolved
        ), patch(
            "app.llm.registry_runtime.get_effective_qwen36_thinking_mode",
            return_value=("provider_default", "default"),
        ), patch(
            "app.services.default_agent_model_governance.route_is_qualified", return_value=False
        ) as default_qualified, patch(
            "app.services.authoring_model_governance.route_is_qualified", return_value=True
        ) as authoring_qualified:
            target = resolve_exact_chat_completion_target(
                task_name="general_capability_authoring_v1",
                source_context={"source_kind": "agent_runtime_run", "source_id": "run-1"},
                settings=self._settings(),
            )

        authoring_qualified.assert_called_once_with(conn, resolved)
        default_qualified.assert_not_called()
        self.assertTrue(target.exact_route)

    def test_unknown_exact_route_has_no_qualification_fallback(self) -> None:
        from app.llm.registry_runtime import resolve_exact_chat_completion_target
        from app.services.llm_registry_service import ProviderNotConfigured

        conn = SimpleNamespace(commit=lambda: None)

        @contextmanager
        def fake_conn():
            yield conn

        with patch("app.llm.registry_runtime.get_conn", fake_conn), patch(
            "app.llm.registry_runtime.effective_model_registry_mode", return_value="true"
        ), patch(
            "app.llm.registry_runtime.resolve_provider_for_exact_task_route",
            return_value=self._resolved("unknown_exact_task"),
        ):
            with self.assertRaisesRegex(ProviderNotConfigured, "exact_route_qualification_policy_missing"):
                resolve_exact_chat_completion_target(
                    task_name="unknown_exact_task",
                    source_context={"source_kind": "agent_runtime_run", "source_id": "run-1"},
                    settings=self._settings(),
                )


class TestRegistryRuntimeAuditGuard(unittest.TestCase):
    def _chat_target(self):
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget
        from app.services.llm_registry_service import ResolvedProvider

        return ChatCompletionTarget(
            settings=get_settings(),
            task_name="run_reasoning_units",
            source_context={"source_kind": "review_run", "run_id": "run-1"},
            model_name="legacy-model-x",
            api_base="https://example.test/v1",
            api_key="sk-test",
            registry_mode="true",
            resolved=ResolvedProvider(
                provider_id="p1",
                provider_name="test",
                api_base="https://example.test/v1",
                api_key="sk-test",
                api_base_fingerprint="fp",
                model_id="m1",
                model_alias="legacy-model-x",
                model_name="legacy-model-x",
                capability="chat",
                task_name="run_reasoning_units",
                config_version=7,
            ),
        )

    def test_true_mode_clinical_resolution_failure_does_not_fallback_to_settings(self):
        from app.llm.registry_runtime import resolve_chat_completion_target
        from app.services.llm_registry_service import ProviderResolverNotInitialized

        @contextmanager
        def fake_conn():
            yield object()

        settings = SimpleNamespace(
            model_registry_enabled="true",
            llm_model_name="settings-model",
            llm_api_base="https://settings.example/v1",
            llm_api_key="settings-key",
        )

        with patch("app.llm.registry_runtime.get_conn", fake_conn), patch(
            "app.llm.registry_runtime.effective_model_registry_mode",
            return_value="true",
        ), patch(
            "app.llm.registry_runtime.resolve_provider_for_task",
            side_effect=ProviderResolverNotInitialized("clinical_run_config_version_required"),
        ):
            with self.assertRaises(ProviderResolverNotInitialized):
                resolve_chat_completion_target(
                    task_name="extract_patient_facts",
                    source_context={"source_kind": "review_run", "source_id": "run-1"},
                    settings=settings,
                )

    def test_true_mode_non_clinical_resolution_failure_can_fallback_to_settings(self):
        from app.llm.registry_runtime import resolve_chat_completion_target
        from app.services.llm_registry_service import ProviderResolverNotInitialized

        @contextmanager
        def fake_conn():
            yield object()

        settings = SimpleNamespace(
            model_registry_enabled="true",
            llm_model_name="settings-model",
            llm_api_base="https://settings.example/v1",
            llm_api_key="settings-key",
        )

        with patch("app.llm.registry_runtime.get_conn", fake_conn), patch(
            "app.llm.registry_runtime.effective_model_registry_mode",
            return_value="true",
        ), patch(
            "app.llm.registry_runtime.resolve_provider_for_task",
            side_effect=ProviderResolverNotInitialized("registry_missing"),
        ):
            target = resolve_chat_completion_target(
                task_name="chat",
                source_context={"source_kind": "chat_session", "source_id": "chat-1"},
                settings=settings,
            )

        self.assertIsNone(target.resolved)
        self.assertEqual(target.model_name, "settings-model")

    def test_true_mode_non_clinical_model_override_resolves_model_name(self):
        from app.llm.registry_runtime import resolve_chat_completion_target
        from app.services.llm_registry_service import ResolvedProvider

        conn = SimpleNamespace(commit=lambda: None)

        @contextmanager
        def fake_conn():
            yield conn

        settings = SimpleNamespace(
            model_registry_enabled="true",
            llm_model_name="settings-model",
            llm_api_base="https://settings.example/v1",
            llm_api_key="settings-key",
        )
        resolved = ResolvedProvider(
            provider_id="p1",
            provider_name="registry-provider",
            api_base="https://registry.example/v1",
            api_key="registry-key",
            api_base_fingerprint="fp",
            model_id="m-qwen",
            model_alias="qwen3.6-27b",
            model_name="qwen3.6-27b",
            capability="chat",
            task_name="chat",
            config_version=11,
        )

        with patch("app.llm.registry_runtime.get_conn", fake_conn), patch(
            "app.llm.registry_runtime.effective_model_registry_mode",
            return_value="true",
        ), patch(
            "app.llm.registry_runtime.get_effective_qwen36_thinking_mode",
            return_value=("provider_default", "default"),
        ), patch(
            "app.llm.registry_runtime.resolve_provider_for_model_name",
            return_value=resolved,
        ) as resolve_model, patch(
            "app.llm.registry_runtime.resolve_provider_for_task",
        ) as resolve_task:
            target = resolve_chat_completion_target(
                task_name="chat",
                model_override="qwen3.6-27b",
                source_context={"source_kind": "general_run", "source_id": "run-1"},
                settings=settings,
            )

        resolve_model.assert_called_once_with(
            conn,
            model_name="qwen3.6-27b",
            task_name="chat",
            capability="chat",
        )
        resolve_task.assert_not_called()
        self.assertEqual(target.model_name, "qwen3.6-27b")
        self.assertEqual(target.api_base, "https://registry.example/v1")
        self.assertEqual(target.api_key, "registry-key")
        self.assertEqual(target.resolved, resolved)

    def test_document_distillation_resolution_failure_never_falls_back_to_settings(self):
        from app.llm.registry_runtime import resolve_chat_completion_target
        from app.services.llm_registry_service import ProviderResolverNotInitialized

        @contextmanager
        def fake_conn():
            yield object()

        settings = SimpleNamespace(
            model_registry_enabled="true",
            llm_model_name="settings-model",
            llm_api_base="https://settings.example/v1",
            llm_api_key="settings-key",
        )
        with patch("app.llm.registry_runtime.get_conn", fake_conn), patch(
            "app.llm.registry_runtime.effective_model_registry_mode", return_value="true"
        ), patch(
            "app.llm.registry_runtime.resolve_provider_for_task",
            side_effect=ProviderResolverNotInitialized("route_missing"),
        ):
            with self.assertRaises(ProviderResolverNotInitialized):
                resolve_chat_completion_target(
                    task_name="document_distillation_extract",
                    source_context={"source_kind": "document_distillation", "source_id": "distill-1", "config_version": 7},
                    settings=settings,
                )

    def test_document_distillation_explicit_model_is_not_replaced_by_task_route(self):
        from app.llm.registry_runtime import resolve_chat_completion_target
        from app.services.llm_registry_service import ResolvedProvider

        conn = SimpleNamespace(commit=lambda: None)

        @contextmanager
        def fake_conn():
            yield conn

        settings = SimpleNamespace(
            model_registry_enabled="true",
            llm_model_name="settings-model",
            llm_api_base="https://settings.example/v1",
            llm_api_key="settings-key",
        )
        selected = ResolvedProvider(
            provider_id="provider-selected",
            provider_name="selected",
            api_base="https://selected.example/v1",
            api_key="selected-key",
            api_base_fingerprint="fp-selected",
            model_id="model-selected",
            model_alias="strong-distiller",
            model_name="strong-distiller-v1",
            capability="chat",
            task_name="document_distillation_extract",
            config_version=12,
        )
        with patch("app.llm.registry_runtime.get_conn", fake_conn), patch(
            "app.llm.registry_runtime.effective_model_registry_mode", return_value="true"
        ), patch(
            "app.llm.registry_runtime.get_effective_qwen36_thinking_mode", return_value=("provider_default", "default")
        ), patch(
            "app.llm.registry_runtime.resolve_provider_for_model_name", return_value=selected
        ) as resolve_model, patch("app.llm.registry_runtime.resolve_provider_for_task") as resolve_task:
            target = resolve_chat_completion_target(
                task_name="document_distillation_extract",
                model_override="model-selected",
                source_context={"source_kind": "document_distillation", "source_id": "distill-1", "config_version": 12},
                settings=settings,
            )
        resolve_model.assert_called_once()
        resolve_task.assert_not_called()
        self.assertEqual(target.resolved.model_id, "model-selected")

    def test_document_distillation_audit_failure_is_fatal(self):
        from app.services.llm_registry_service import AuditWriteFailed, record_llm_call_with_policy

        with patch("app.services.llm_registry_service.record_llm_call", side_effect=RuntimeError("audit unavailable")):
            with self.assertRaises(AuditWriteFailed):
                record_llm_call_with_policy(object(), source_kind="document_distillation")

    def test_receipt_returning_call_preserves_legacy_response_and_audit_identity(self):
        from app.llm.registry_runtime import post_chat_completion_to_target_with_receipt

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": '{"items": []}'}}], "usage": {"prompt_tokens": 3, "completion_tokens": 4}}

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def post(self, *args, **kwargs):
                return FakeResponse()

        target = self._chat_target()
        target = target.__class__(**{**target.__dict__, "source_context": {"source_kind": "document_distillation", "source_id": "distill-1", "run_id": "distill-1", "unit_id": "unit-1"}})
        with patch("app.llm.registry_runtime.httpx.Client", side_effect=FakeClient), patch(
            "app.llm.registry_runtime.record_chat_completion_attempt", return_value="audit-1"
        ):
            data, receipt = post_chat_completion_to_target_with_receipt(target, messages=[{"role": "user", "content": "extract"}])
        self.assertEqual(data["choices"][0]["message"]["content"], '{"items": []}')
        self.assertEqual(receipt.audit_call_id, "audit-1")
        self.assertEqual(receipt.assistant_content, '{"items": []}')
        self.assertEqual(receipt.usage["completion_tokens"], 4)

    def test_document_distillation_uses_six_month_retention_bucket(self):
        from app.services.llm_registry_service import purge_llm_call_audit_retention

        statements: list[str] = []

        def capture(_conn, sql, _params=None):
            statements.append(" ".join(sql.split()))
            return {"c": 0}

        with patch("app.services.llm_registry_service.fetch_one", side_effect=capture):
            purge_llm_call_audit_retention(object())
        six_month = next(sql for sql in statements if "6 months" in sql)
        self.assertIn("document_distillation", six_month)

    def test_structured_client_true_mode_clinical_resolution_failure_fails_closed(self):
        from app.llm.client import LLMClient
        from app.services.llm_registry_service import ProviderResolverNotInitialized

        class SentinelModel(BaseModel):
            ok: bool = False

        @contextmanager
        def fake_conn():
            yield object()

        settings = SimpleNamespace(
            llm_timeout_seconds=1,
            llm_model_name="settings-model",
            model_registry_enabled="true",
        )
        with patch("app.llm.client.get_settings", return_value=settings), patch(
            "app.llm.client.get_conn",
            fake_conn,
        ), patch(
            "app.llm.client.effective_model_registry_mode",
            return_value="true",
        ), patch(
            "app.llm.client.resolve_provider_for_task",
            side_effect=ProviderResolverNotInitialized("clinical_run_config_version_required"),
        ):
            client = LLMClient()
            with self.assertRaises(ProviderResolverNotInitialized):
                client.call_structured(
                    task_name="extract_patient_facts",
                    context={"run_id": "run-1"},
                    output_model=SentinelModel,
                )

    def test_audit_write_failed_after_success_does_not_retry_llm(self):
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget, post_chat_completion_to_target
        from app.services.llm_registry_service import AuditWriteFailed, ResolvedProvider

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 1}}

        class FakeClient:
            post_count = 0

            def __init__(self, *args, **kwargs):
                return None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def post(self, *args, **kwargs):
                self.post_count += 1
                return FakeResponse()

        fake_client = FakeClient()
        target = ChatCompletionTarget(
            settings=get_settings(),
            task_name="extract_patient_facts",
            source_context={"source_kind": "review_run", "run_id": "run-1"},
            model_name="legacy-model-x",
            api_base="https://example.test/v1",
            api_key="sk-test",
            registry_mode="true",
            resolved=ResolvedProvider(
                provider_id="p1",
                provider_name="test",
                api_base="https://example.test/v1",
                api_key="sk-test",
                api_base_fingerprint="fp",
                model_id="m1",
                model_alias="legacy-model-x",
                model_name="legacy-model-x",
                capability="chat",
                task_name="extract_patient_facts",
                config_version=7,
            ),
        )
        with patch("app.llm.registry_runtime.httpx.Client", return_value=fake_client), patch(
            "app.llm.registry_runtime.record_chat_completion_attempt",
            side_effect=AuditWriteFailed("audit down"),
        ):
            with self.assertRaises(AuditWriteFailed):
                post_chat_completion_to_target(
                    target,
                    messages=[{"role": "user", "content": "hello"}],
                    max_tokens=8,
                )

        self.assertEqual(fake_client.post_count, 1)

    def test_max_attempts_disables_retries_and_clamps_connect(self):
        """ECL P1-3: max_attempts=1 bounds the call to a single attempt (no retry
        budget overrun); connect is clamped to the (small) read timeout."""
        from app.llm.registry_runtime import post_chat_completion_to_target

        instances = []

        class FailingClient:
            def __init__(self, *args, **kwargs):
                self.timeout = kwargs.get("timeout")
                self.post_count = 0
                instances.append(self)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def post(self, *args, **kwargs):
                self.post_count += 1
                raise ValueError("boom")

        for max_attempts, expected_posts in ((1, 1), (3, 3)):
            instances.clear()
            with patch("app.llm.registry_runtime.httpx.Client", side_effect=FailingClient), \
                    patch("app.llm.registry_runtime.record_chat_completion_attempt", return_value=None), \
                    patch("app.llm.registry_runtime.time.sleep", return_value=None):
                with self.assertRaises(ValueError):
                    post_chat_completion_to_target(
                        self._chat_target(),
                        messages=[{"role": "user", "content": "x"}],
                        timeout=0.5,
                        max_attempts=max_attempts,
                    )
            self.assertEqual(len(instances), 1)
            self.assertEqual(instances[0].post_count, expected_posts)
            # connect clamped to the 0.5s read timeout (was a fixed 10s)
            self.assertLessEqual(instances[0].timeout.connect, 0.5)

    def test_provider_insufficient_balance_response_raises_typed_error(self):
        from app.llm.registry_runtime import LLMProviderResponseError, post_chat_completion_to_target

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "choices": None,
                    "base_resp": {"status_code": 1008, "status_msg": "insufficient balance"},
                }

        class FakeClient:
            post_count = 0

            def __init__(self, *args, **kwargs):
                return None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def post(self, *args, **kwargs):
                self.post_count += 1
                return FakeResponse()

        fake_client = FakeClient()
        captured_errors: list[Exception | None] = []

        def capture_audit(*args, **kwargs):
            captured_errors.append(kwargs.get("error"))

        with patch("app.llm.registry_runtime.httpx.Client", return_value=fake_client), patch(
            "app.llm.registry_runtime.record_chat_completion_attempt",
            side_effect=capture_audit,
        ):
            with self.assertRaises(LLMProviderResponseError) as raised:
                post_chat_completion_to_target(
                    self._chat_target(),
                    messages=[{"role": "user", "content": "hello"}],
                    max_tokens=8,
                )

        self.assertEqual(fake_client.post_count, 1)
        self.assertEqual(raised.exception.code, "llm_provider_insufficient_balance")
        self.assertEqual(raised.exception.provider_status_code, 1008)
        self.assertEqual(getattr(captured_errors[0], "code", None), "llm_provider_insufficient_balance")

    def test_provider_response_without_choices_raises_typed_error(self):
        from app.llm.registry_runtime import LLMProviderResponseError, post_chat_completion_to_target

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {"base_resp": {"status_code": 0, "status_msg": "ok"}}

        class FakeClient:
            def __init__(self, *args, **kwargs):
                return None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def post(self, *args, **kwargs):
                return FakeResponse()

        with patch("app.llm.registry_runtime.httpx.Client", return_value=FakeClient()), patch(
            "app.llm.registry_runtime.record_chat_completion_attempt",
            return_value=None,
        ):
            with self.assertRaises(LLMProviderResponseError) as raised:
                post_chat_completion_to_target(
                    self._chat_target(),
                    messages=[{"role": "user", "content": "hello"}],
                    max_tokens=8,
                )

        self.assertEqual(raised.exception.code, "llm_provider_missing_choices")

    def test_legacy_chart_qc_attempt_records_audit_without_registry(self):
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget, record_chat_completion_attempt

        captured: list[dict] = []

        @contextmanager
        def fake_conn():
            yield SimpleNamespace(commit=lambda: None)

        def capture_record(_conn, **kwargs):
            captured.append(kwargs)

        target = ChatCompletionTarget(
            settings=get_settings(),
            task_name="run_reasoning_units",
            source_context={
                "source_kind": "review_run",
                "run_id": "run-1",
                "review_type": "chart_qc_case_review",
                "unit_id": "unit-a",
                "batch_id": "1/1",
                "checkpoint_ids": ["A"],
                "segment_index": 7,
                "retry_attempt": 1,
                "retry_reason": "json_parse_failure",
                "retry_of_segment_index": 7,
                "retry_of_batch_id": "2/5",
            },
            model_name="legacy-model-x",
            api_base="https://example.test/v1",
            api_key="sk-test",
            registry_mode="false",
            resolved=None,
        )

        with patch("app.llm.registry_runtime.get_conn", fake_conn), patch(
            "app.llm.registry_runtime.record_llm_call_with_policy",
            side_effect=capture_record,
        ):
            record_chat_completion_attempt(
                target,
                logical_call_id="logical-1",
                retry_index=0,
                request_hash_value="hash",
                status_code=200,
                elapsed_ms=123,
                usage={"prompt_tokens": 10, "completion_tokens": 3},
                error=None,
                generation_params={"temperature": 0.0},
                llm_seed_support="not_requested",
            )

        self.assertEqual(len(captured), 1)
        audit = captured[0]
        self.assertEqual(audit["source_kind"], "review_run")
        self.assertEqual(audit["source_id"], "run-1")
        self.assertEqual(audit["task_name"], "run_reasoning_units")
        self.assertEqual(audit["model_name"], "legacy-model-x")
        self.assertEqual(audit["elapsed_ms"], 123)
        self.assertEqual(audit["prompt_tokens"], 10)
        self.assertEqual(audit["generation_params"]["audit_metadata"]["unit_id"], "unit-a")
        self.assertEqual(audit["generation_params"]["audit_metadata"]["batch_id"], "1/1")
        self.assertEqual(audit["generation_params"]["audit_metadata"]["segment_index"], 7)
        self.assertEqual(audit["generation_params"]["audit_metadata"]["retry_attempt"], 1)
        self.assertEqual(audit["generation_params"]["audit_metadata"]["retry_reason"], "json_parse_failure")
        self.assertEqual(audit["generation_params"]["audit_metadata"]["retry_of_segment_index"], 7)
        self.assertEqual(audit["generation_params"]["audit_metadata"]["retry_of_batch_id"], "2/5")

    def test_legacy_chart_qc_audit_omits_absent_retry_metadata(self):
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget, record_chat_completion_attempt

        captured: list[dict] = []

        @contextmanager
        def fake_conn():
            yield SimpleNamespace(commit=lambda: None)

        def capture_record(_conn, **kwargs):
            captured.append(kwargs)

        target = ChatCompletionTarget(
            settings=get_settings(),
            task_name="run_reasoning_units",
            source_context={
                "source_kind": "review_run",
                "run_id": "run-1",
                "review_type": "chart_qc_case_review",
                "unit_id": "unit-a",
                "batch_id": "1/1",
            },
            model_name="legacy-model-x",
            api_base="https://example.test/v1",
            api_key="sk-test",
            registry_mode="false",
            resolved=None,
        )

        with patch("app.llm.registry_runtime.get_conn", fake_conn), patch(
            "app.llm.registry_runtime.record_llm_call_with_policy",
            side_effect=capture_record,
        ):
            record_chat_completion_attempt(
                target,
                logical_call_id="logical-1",
                retry_index=0,
                request_hash_value="hash",
                status_code=200,
                elapsed_ms=123,
                usage={},
                error=None,
                generation_params={},
                llm_seed_support="not_requested",
            )

        metadata = captured[0]["generation_params"].get("audit_metadata", {})
        self.assertNotIn("retry_attempt", metadata)
        self.assertNotIn("retry_reason", metadata)
        self.assertNotIn("retry_of_segment_index", metadata)
        self.assertNotIn("retry_of_batch_id", metadata)

    def test_http_status_audit_includes_provider_response_preview(self):
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget, record_chat_completion_attempt
        from app.services.llm_registry_service import ResolvedProvider

        captured: list[dict] = []

        @contextmanager
        def fake_conn():
            yield SimpleNamespace(commit=lambda: None)

        def capture_record(_conn, **kwargs):
            captured.append(kwargs)

        request = httpx.Request("POST", "https://example.test/v1/chat/completions")
        response = httpx.Response(
            400,
            json={"error": {"message": "context length exceeded", "type": "bad_request"}},
            request=request,
        )
        error = httpx.HTTPStatusError("provider rejected request", request=request, response=response)
        target = ChatCompletionTarget(
            settings=get_settings(),
            task_name="general_task",
            source_context={"source_kind": "general_run", "source_id": "run-1"},
            model_name="qwen3.6-27b",
            api_base="https://example.test/v1",
            api_key="sk-test",
            registry_mode="true",
            resolved=ResolvedProvider(
                provider_id="p1",
                provider_name="test",
                api_base="https://example.test/v1",
                api_key="sk-test",
                api_base_fingerprint="fp",
                model_id="m1",
                model_alias="qwen3.6-27b",
                model_name="qwen3.6-27b",
                capability="chat",
                task_name="general_task",
                config_version=7,
            ),
        )

        with patch("app.llm.registry_runtime.get_conn", fake_conn), patch(
            "app.llm.registry_runtime.record_llm_call_with_policy",
            side_effect=capture_record,
        ):
            record_chat_completion_attempt(
                target,
                logical_call_id="logical-1",
                retry_index=0,
                request_hash_value="hash",
                status_code=400,
                elapsed_ms=123,
                usage={},
                error=error,
            )

        self.assertEqual(captured[0]["error_kind"], "HTTPStatusError")
        self.assertEqual(captured[0]["error_text"], "provider_http_error; http_status=400; provider_type=bad_request")
        self.assertLessEqual(len(captured[0]["error_text"]), 500)

    def test_legacy_non_chart_qc_attempt_does_not_record_audit(self):
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget, record_chat_completion_attempt

        @contextmanager
        def fake_conn():
            raise AssertionError("get_conn should not be called")
            yield object()

        target = ChatCompletionTarget(
            settings=get_settings(),
            task_name="run_reasoning_units",
            source_context={"source_kind": "review_run", "run_id": "run-1", "review_type": "medication_review"},
            model_name="legacy-model-x",
            api_base="https://example.test/v1",
            api_key="sk-test",
            registry_mode="false",
            resolved=None,
        )

        with patch("app.llm.registry_runtime.get_conn", fake_conn):
            record_chat_completion_attempt(
                target,
                logical_call_id="logical-1",
                retry_index=0,
                request_hash_value="hash",
                status_code=200,
                elapsed_ms=123,
                usage={},
                error=None,
            )

    def test_deterministic_chat_completion_sets_seed_top_p_and_audits_controls(self):
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget, post_chat_completion_to_target
        from app.services.llm_registry_service import ResolvedProvider

        captured_payloads: list[dict] = []
        captured_audits: list[dict] = []

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 1}}

        class FakeClient:
            def __init__(self, *args, **kwargs):
                return None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def post(self, *args, **kwargs):
                captured_payloads.append(kwargs["json"])
                return FakeResponse()

        target = ChatCompletionTarget(
            settings=get_settings(),
            task_name="run_reasoning_units",
            source_context={"source_kind": "review_run", "run_id": "run-1", "facts_contract_id": "chart_qc_inpatient_v2"},
            model_name="legacy-model-x",
            api_base="https://example.test/v1",
            api_key="sk-test",
            registry_mode="true",
            resolved=ResolvedProvider(
                provider_id="p1",
                provider_name="test",
                api_base="https://example.test/v1",
                api_key="sk-test",
                api_base_fingerprint="fp",
                model_id="m1",
                model_alias="legacy-model-x",
                model_name="legacy-model-x",
                capability="chat",
                task_name="run_reasoning_units",
                config_version=7,
            ),
        )

        def capture_audit(*args, **kwargs):
            captured_audits.append(kwargs)

        with patch("app.llm.registry_runtime.httpx.Client", return_value=FakeClient()), patch(
            "app.llm.registry_runtime.record_chat_completion_attempt",
            side_effect=capture_audit,
        ):
            post_chat_completion_to_target(
                target,
                messages=[{"role": "user", "content": "hello"}],
                max_tokens=8,
                deterministic=True,
            )

        self.assertEqual(captured_payloads[0]["temperature"], 0.0)
        self.assertEqual(captured_payloads[0]["top_p"], 1.0)
        self.assertEqual(captured_payloads[0]["seed"], 0)
        self.assertEqual(captured_audits[0]["llm_seed_support"], "unknown")
        generation_params = captured_audits[0]["generation_params"]
        self.assertEqual(generation_params["temperature"], 0.0)
        self.assertEqual(generation_params["top_p"], 1.0)
        self.assertEqual(generation_params["seed"], 0)
        self.assertTrue(generation_params["deterministic"])
        self.assertFalse(generation_params["qwen36_thinking_injected"])

    def test_qwen36_thinking_disabled_injects_before_request_hash(self):
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget, post_chat_completion_to_target, request_hash

        captured_payloads: list[dict] = []
        captured_audits: list[dict] = []

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 1}}

        class FakeClient:
            def __init__(self, *args, **kwargs):
                return None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def post(self, *args, **kwargs):
                captured_payloads.append(kwargs["json"])
                return FakeResponse()

        target = ChatCompletionTarget(
            settings=get_settings(),
            task_name="run_reasoning_units",
            source_context={"source_kind": "review_run", "run_id": "run-1", "review_type": "chart_qc_case_review"},
            model_name="Qwen3.6-27B",
            api_base="https://example.test/v1",
            api_key="sk-test",
            registry_mode="false",
            qwen36_thinking_mode="disabled",
            qwen36_thinking_source="system_settings",
            resolved=None,
        )

        def capture_audit(*args, **kwargs):
            captured_audits.append(kwargs)

        with patch("app.llm.registry_runtime.httpx.Client", return_value=FakeClient()), patch(
            "app.llm.registry_runtime.record_chat_completion_attempt",
            side_effect=capture_audit,
        ):
            post_chat_completion_to_target(
                target,
                messages=[{"role": "user", "content": "hello"}],
                max_tokens=8,
            )

        payload = captured_payloads[0]
        self.assertFalse(payload["chat_template_kwargs"]["enable_thinking"])
        self.assertIs(payload["enable_thinking"], False)
        self.assertEqual(captured_audits[0]["request_hash_value"], request_hash(payload))
        self.assertTrue(captured_audits[0]["generation_params"]["qwen36_thinking_injected"])
        self.assertEqual(
            captured_audits[0]["generation_params"]["qwen36_thinking_transport"],
            "top_level_enable_thinking+chat_template_kwargs",
        )

    def test_caller_owned_request_options_are_not_overwritten_by_model_logic(self):
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget, post_chat_completion_to_target

        captured_payloads: list[dict] = []
        captured_audits: list[dict] = []

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": "ok"}}], "usage": {}}

        class FakeClient:
            def __init__(self, *args, **kwargs):
                return None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def post(self, *args, **kwargs):
                captured_payloads.append(kwargs["json"])
                return FakeResponse()

        target = ChatCompletionTarget(
            settings=get_settings(),
            task_name="document_rag_answerability",
            source_context={"source_kind": "unknown", "source_id": "snapshot-hash"},
            model_name="Qwen3.6-27B",
            api_base="https://example.test/v1",
            api_key="sk-test",
            registry_mode="false",
            qwen36_thinking_mode="enabled",
            qwen36_thinking_source="system_settings",
            resolved=None,
        )

        with patch(
            "app.llm.registry_runtime.httpx.Client", return_value=FakeClient()
        ), patch(
            "app.llm.registry_runtime.record_chat_completion_attempt",
            side_effect=lambda *args, **kwargs: captured_audits.append(kwargs),
        ):
            post_chat_completion_to_target(
                target,
                messages=[{"role": "user", "content": "hello"}],
                max_tokens=8,
                extra_payload={
                    "enable_thinking": False,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
                apply_request_options=False,
            )

        self.assertFalse(captured_payloads[0]["enable_thinking"])
        self.assertFalse(
            captured_payloads[0]["chat_template_kwargs"]["enable_thinking"]
        )
        self.assertEqual(
            captured_audits[0]["generation_params"]["request_options_owner"],
            "caller",
        )

    def test_llm_5xx_and_audit_write_failed_preserves_original_error(self):
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget, post_chat_completion_to_target
        from app.services.llm_registry_service import AuditWriteFailed, ResolvedProvider

        class FakeResponse:
            status_code = 503

            def raise_for_status(self):
                request = httpx.Request("POST", "https://example.test/v1/chat/completions")
                response = httpx.Response(503, request=request)
                raise httpx.HTTPStatusError("provider unavailable", request=request, response=response)

        class FakeClient:
            post_count = 0

            def __init__(self, *args, **kwargs):
                return None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def post(self, *args, **kwargs):
                self.post_count += 1
                return FakeResponse()

        fake_client = FakeClient()
        target = ChatCompletionTarget(
            settings=get_settings(),
            task_name="extract_patient_facts",
            source_context={"source_kind": "review_run", "run_id": "run-1"},
            model_name="legacy-model-x",
            api_base="https://example.test/v1",
            api_key="sk-test",
            registry_mode="true",
            resolved=ResolvedProvider(
                provider_id="p1",
                provider_name="test",
                api_base="https://example.test/v1",
                api_key="sk-test",
                api_base_fingerprint="fp",
                model_id="m1",
                model_alias="legacy-model-x",
                model_name="legacy-model-x",
                capability="chat",
                task_name="extract_patient_facts",
                config_version=7,
            ),
        )

        def fail_audit(*args, **kwargs):
            raise AuditWriteFailed("audit down", original_error=kwargs.get("error"))

        with patch("app.llm.registry_runtime.httpx.Client", return_value=fake_client), patch(
            "app.llm.registry_runtime.record_chat_completion_attempt",
            side_effect=fail_audit,
        ):
            with self.assertRaises(AuditWriteFailed) as raised:
                post_chat_completion_to_target(
                    target,
                    messages=[{"role": "user", "content": "hello"}],
                    max_tokens=8,
                )

        self.assertEqual(fake_client.post_count, 1)
        self.assertIsInstance(raised.exception.original_error, httpx.HTTPStatusError)
        self.assertEqual(raised.exception.original_error.response.status_code, 503)


class TestChatCompletionResponseMetadata(unittest.TestCase):
    """Content-free provider evidence used for audit + empty-response classes."""

    def _describe(self, message, *, finish_reason="stop", **kwargs):
        from app.llm.registry_runtime import describe_chat_completion_response

        return describe_chat_completion_response(
            {"choices": [{"finish_reason": finish_reason, "message": message}]},
            **kwargs,
        )

    def test_normal_answer_metadata_is_lengths_and_flags_only(self):
        metadata = self._describe(
            {"role": "assistant", "content": "hello world", "reasoning_content": "secret chain"},
            requested_max_tokens=1024,
        )

        self.assertTrue(metadata["response_schema_valid"])
        self.assertEqual(metadata["finish_reason"], "stop")
        self.assertEqual(metadata["requested_max_tokens"], 1024)
        self.assertTrue(metadata["raw_content_present"])
        self.assertEqual(metadata["raw_content_length"], len("hello world"))
        self.assertTrue(metadata["reasoning_present"])
        self.assertEqual(metadata["reasoning_length"], len("secret chain"))
        self.assertEqual(metadata["reasoning_field"], "reasoning_content")
        self.assertFalse(metadata["tool_calls_present"])
        serialized = json.dumps(metadata, ensure_ascii=False)
        self.assertNotIn("hello world", serialized)
        self.assertNotIn("secret chain", serialized)

    def test_truncated_answer_keeps_length_finish_reason(self):
        metadata = self._describe(
            {"role": "assistant", "content": "", "reasoning_content": "x" * 59},
            finish_reason="length",
            requested_max_tokens=1024,
        )

        self.assertTrue(metadata["response_schema_valid"])
        self.assertEqual(metadata["finish_reason"], "length")
        self.assertFalse(metadata["raw_content_present"])
        self.assertEqual(metadata["reasoning_length"], 59)

    def test_visible_output_recovery_budget_is_model_agnostic(self):
        from app.llm.registry_runtime import visible_output_recovery_budget_from_response

        data = {
            "choices": [{
                "finish_reason": "length",
                "message": {
                    "role": "assistant",
                    "content": "",
                    "reasoning_content": "internal reasoning",
                },
            }]
        }

        self.assertEqual(
            visible_output_recovery_budget_from_response(
                data,
                requested_max_tokens=64,
            ),
            256,
        )

    def test_visible_output_recovery_doubles_large_budget_and_caps(self):
        from app.llm.registry_runtime import next_visible_output_recovery_budget

        kwargs = {
            "finish_reason": "length",
            "raw_content_present": False,
            "reasoning_present": True,
            "tool_calls_present": False,
        }
        self.assertEqual(
            next_visible_output_recovery_budget(requested_max_tokens=4000, **kwargs),
            8000,
        )
        self.assertEqual(
            next_visible_output_recovery_budget(requested_max_tokens=5000, **kwargs),
            8192,
        )
        self.assertIsNone(
            next_visible_output_recovery_budget(requested_max_tokens=8192, **kwargs)
        )

    def test_visible_output_recovery_never_retries_tool_calls(self):
        from app.llm.registry_runtime import next_visible_output_recovery_budget

        self.assertIsNone(
            next_visible_output_recovery_budget(
                requested_max_tokens=64,
                finish_reason="length",
                raw_content_present=False,
                reasoning_present=True,
                tool_calls_present=True,
            )
        )

    def test_unconfirmed_reasoning_key_is_never_reported_as_reasoning(self):
        metadata = self._describe({"role": "assistant", "content": "", "thinking": "hidden"})

        self.assertTrue(metadata["response_schema_valid"])
        self.assertFalse(metadata["reasoning_present"])
        self.assertIsNone(metadata["reasoning_field"])

    def test_list_content_parts_are_measured(self):
        metadata = self._describe(
            {"role": "assistant", "content": [{"type": "text", "text": "abc"}, {"type": "text", "text": "de"}]}
        )

        self.assertTrue(metadata["response_schema_valid"])
        self.assertEqual(metadata["raw_content_length"], 5)

    def test_tool_calls_presence_is_recorded(self):
        metadata = self._describe(
            {"role": "assistant", "content": None, "tool_calls": [{"id": "c1"}]}
        )

        self.assertTrue(metadata["response_schema_valid"])
        self.assertFalse(metadata["raw_content_present"])
        self.assertTrue(metadata["tool_calls_present"])

    def test_unparseable_shapes_are_marked_invalid(self):
        from app.llm.registry_runtime import describe_chat_completion_response

        self.assertFalse(describe_chat_completion_response({})["response_schema_valid"])
        self.assertFalse(
            describe_chat_completion_response({"choices": ["nope"]})["response_schema_valid"]
        )
        self.assertFalse(
            describe_chat_completion_response({"choices": [{"message": "nope"}]})["response_schema_valid"]
        )
        self.assertFalse(self._describe({"role": "assistant", "content": 42})["response_schema_valid"])

    def test_success_audit_carries_response_metadata_without_content(self):
        from app.core.config import get_settings
        from app.llm.registry_runtime import ChatCompletionTarget, post_chat_completion_to_target
        from app.services.llm_registry_service import ResolvedProvider

        captured_audits: list[dict] = []

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "reasoning_content": "internal chain of thought",
                            },
                        }
                    ],
                    "usage": {"completion_tokens": 1024},
                }

        class FakeClient:
            def __init__(self, *args, **kwargs):
                return None

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def post(self, *args, **kwargs):
                return FakeResponse()

        target = ChatCompletionTarget(
            settings=get_settings(),
            task_name="general_task",
            source_context={
                "source_kind": "general_run",
                "source_id": "run-empty",
                "general_run_id": "run-empty",
                "run_id": "run-empty",
            },
            model_name="deepseek-v4-flash",
            api_base="https://example.test/v1",
            api_key="sk-test",
            registry_mode="true",
            resolved=ResolvedProvider(
                provider_id="p1",
                provider_name="test",
                api_base="https://example.test/v1",
                api_key="sk-test",
                api_base_fingerprint="fp",
                model_id="m1",
                model_alias="deepseek-v4-flash",
                model_name="deepseek-v4-flash",
                capability="chat",
                task_name="general_task",
                config_version=3,
            ),
        )

        with patch("app.llm.registry_runtime.httpx.Client", return_value=FakeClient()), patch(
            "app.llm.registry_runtime.record_chat_completion_attempt",
            side_effect=lambda *args, **kwargs: captured_audits.append(kwargs),
        ):
            post_chat_completion_to_target(
                target,
                messages=[{"role": "user", "content": "hello"}],
                max_tokens=1024,
            )

        generation_params = captured_audits[0]["generation_params"]
        self.assertEqual(generation_params["finish_reason"], "length")
        self.assertEqual(generation_params["requested_max_tokens"], 1024)
        self.assertFalse(generation_params["raw_content_present"])
        self.assertEqual(generation_params["raw_content_length"], 0)
        self.assertTrue(generation_params["reasoning_present"])
        self.assertEqual(generation_params["reasoning_field"], "reasoning_content")
        # Pre-existing generation controls are preserved alongside the new fields.
        self.assertIn("temperature", generation_params)
        self.assertNotIn(
            "internal chain of thought",
            json.dumps(generation_params, ensure_ascii=False, default=str),
        )


class TestRegistryHealthGate(unittest.TestCase):
    def test_health_case_recovers_once_from_reasoning_truncation(self):
        from app.services.llm_health_service import _health_case, _reasoning_split_ok

        responses = [
            {
                "choices": [{
                    "finish_reason": "length",
                    "message": {"content": "", "reasoning_content": "private"},
                }]
            },
            {
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"content": "visible", "reasoning_content": "private"},
                }]
            },
        ]
        captured_budgets: list[int] = []

        def fake_post(_target, **kwargs):
            captured_budgets.append(kwargs["max_tokens"])
            return responses.pop(0)

        with patch(
            "app.services.llm_health_service.post_chat_completion_to_target",
            side_effect=fake_post,
        ):
            result = _health_case(
                object(),
                "reasoning_split",
                messages=[{"role": "user", "content": "visible"}],
                validator=_reasoning_split_ok,
                max_tokens=64,
                temperature=0.0,
            )

        self.assertTrue(result["passed"])
        self.assertEqual(result["attempt_count"], 2)
        self.assertEqual(result["recovery_max_tokens"], 256)
        self.assertEqual(captured_budgets, [64, 256])

    def test_daily_health_all_budget_skipped_does_not_pass(self):
        from app.services.llm_health_service import run_daily_capability_health

        with patch(
            "app.services.llm_health_service.fetch_all",
            return_value=[{"provider_id": "p1", "model_id": "m1"}],
        ):
            result = run_daily_capability_health(object(), daily_budget=0)

        self.assertFalse(result["passed"])
        self.assertEqual(result["budget_used"], 0)
        self.assertEqual(result["results"][0]["skipped"], "health_skipped_budget_cap")

    def test_daily_health_skipped_default_does_not_pass_even_if_other_model_passes(self):
        from app.services.llm_health_service import run_daily_capability_health

        rows = [
            {"provider_id": "p1", "model_id": "recent", "default_required": False, "sample_reason": "recent_changed"},
            {"provider_id": "p1", "model_id": "default", "default_required": True, "sample_reason": "default"},
        ]

        def fake_health(conn, **kwargs):
            return {
                "provider_id": kwargs["provider_id"],
                "model_id": kwargs["model_id"],
                "passed": True,
                "cases": [{"name": "hello"}, {"name": "json"}, {"name": "reasoning"}, {"name": "long"}],
            }

        with patch("app.services.llm_health_service.fetch_all", return_value=rows), patch(
            "app.services.llm_health_service.run_provider_capability_health",
            side_effect=fake_health,
        ):
            result = run_daily_capability_health(object(), daily_budget=4)

        self.assertFalse(result["passed"])
        self.assertTrue(result["results"][0]["passed"])
        self.assertEqual(result["results"][1]["skipped"], "health_skipped_budget_cap")
        self.assertTrue(result["results"][1]["default_required"])


class TestRunResolverContextCache(unittest.TestCase):
    def test_clinical_source_without_config_version_is_rejected(self):
        from app.services.llm_registry_service import ProviderResolver, ProviderResolverNotInitialized

        resolver = ProviderResolver()
        with self.assertRaises(ProviderResolverNotInitialized):
            resolver.resolve_for_source(
                object(),
                task_name="extract_patient_facts",
                source={"source_kind": "review_run", "source_id": "run-without-version"},
            )

    def test_run_context_cache_evicts_lru_without_clearing_all_contexts(self):
        from app.services.llm_registry_service import ProviderResolver, RunResolverContext

        resolver = ProviderResolver()
        for idx in range(513):
            resolver.register_run_context(
                f"review_run:run-{idx}",
                RunResolverContext(config_version=idx, providers={}, models={}, routes={}),
            )

        self.assertIsNone(resolver.get_run_context("review_run:run-0"))
        self.assertIsNotNone(resolver.get_run_context("review_run:run-1"))
        self.assertIsNotNone(resolver.get_run_context("review_run:run-512"))

    def test_pinned_context_refreshes_when_request_version_changes(self):
        from app.services.llm_registry_service import ProviderResolver

        resolver = ProviderResolver()
        stale_context = MagicMock(config_version=19)
        refreshed_context = MagicMock(config_version=20)
        resolved = object()
        refreshed_context.resolve_for_task.return_value = resolved
        resolver.register_run_context("document_distillation:targeted-1", stale_context)
        conn = object()

        with patch(
            "app.services.llm_registry_service.preload_run_context",
            return_value=refreshed_context,
        ) as preload:
            actual = resolver.resolve_for_source(
                conn,
                task_name="document_distillation_extract",
                source={
                    "source_kind": "document_distillation",
                    "source_id": "targeted-1",
                    "config_version": 20,
                },
            )

        self.assertIs(resolved, actual)
        preload.assert_called_once_with(conn, config_version=20)
        self.assertIs(refreshed_context, resolver.get_run_context("document_distillation:targeted-1"))
