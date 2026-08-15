from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.api.internal.agent_runtime import (
    _service_auth,
    readiness,
    receipt_recovery_readiness,
    recovery_readiness,
)
from app.services.agent_runtime_readiness_service import (
    agent_runtime_receipt_recovery_readiness,
    agent_runtime_readiness,
    agent_runtime_recovery_readiness,
)


class AgentRuntimeReadinessTests(unittest.TestCase):
    def test_authoring_profile_requires_its_python_only_kill_switch(self) -> None:
        settings = SimpleNamespace(
            agent_runtime_enabled=True,
            agent_runtime_test_only_effect_probe_enabled=False,
            agent_runtime_experimental_authoring_enabled=False,
            llm_mock_mode=False,
            llm_enabled=True,
        )
        with patch("app.services.agent_runtime_readiness_service.get_settings", return_value=settings), patch(
            "app.services.agent_runtime_readiness_service.get_conn"
        ) as connection:
            full = agent_runtime_readiness("authoring_revision_v1")
            receipt = agent_runtime_receipt_recovery_readiness("authoring_revision_v1")
        self.assertEqual(full["blockers"], ["agent_experimental_authoring_disabled"])
        self.assertEqual(receipt["blockers"], ["agent_experimental_authoring_disabled"])
        connection.assert_not_called()

    def test_authoring_full_readiness_proves_tables_exact_index_and_route(self) -> None:
        settings = SimpleNamespace(
            agent_runtime_enabled=True,
            agent_runtime_test_only_effect_probe_enabled=False,
            agent_runtime_experimental_authoring_enabled=True,
            llm_mock_mode=False,
            llm_enabled=True,
        )

        def fake_fetch(_conn, query, params=()):
            if "pg_get_constraintdef" in query:
                return {"definition": "CHECK source_kind IN ('document_distillation','agent_runtime_run')"}
            if "to_regclass" in query:
                return {"table_name": params[0]}
            if "FROM pg_indexes" in query:
                return {
                    "indexdef": (
                        "CREATE UNIQUE INDEX uq_agent_authoring_active_session_per_draft "
                        "ON agent_session_bindings USING btree (resource_kind, resource_id, runtime_profile) "
                        "WHERE ((resource_kind = 'authoring_draft') AND "
                        "(runtime_profile = 'authoring_revision_v1') AND "
                        "(state = ANY (ARRAY['provisioning','active'])))"
                    )
                }
            return None

        target = SimpleNamespace(exact_route=True, resolved=SimpleNamespace(provider_id="provider-1"))
        with patch("app.services.agent_runtime_readiness_service.get_settings", return_value=settings), patch(
            "app.services.agent_runtime_readiness_service.active_derivation_key_fingerprint", return_value="key-fp"
        ), patch(
            "app.services.agent_runtime_readiness_service.active_prepare_envelope_key_fingerprint",
            return_value="envelope-key-fp",
        ), patch("app.services.agent_runtime_readiness_service.get_conn", return_value=nullcontext(object())), patch(
            "app.services.agent_runtime_readiness_service.fetch_one", side_effect=fake_fetch
        ), patch(
            "app.services.agent_runtime_readiness_service.resolve_exact_chat_completion_target", return_value=target
        ) as resolver:
            result = agent_runtime_readiness("authoring_revision_v1")
        self.assertTrue(result["ready"], result)
        self.assertEqual(result["runtime_profile"], "authoring_revision_v1")
        resolver.assert_called_once()

    def test_mock_or_disabled_model_is_a_stable_blocker_without_database_probe(self) -> None:
        settings = SimpleNamespace(
            agent_runtime_enabled=True,
            agent_runtime_test_only_effect_probe_enabled=True,
            agent_runtime_experimental_authoring_enabled=False,
            llm_mock_mode=True,
            llm_enabled=True,
        )
        with patch("app.services.agent_runtime_readiness_service.get_settings", return_value=settings), patch(
            "app.services.agent_runtime_readiness_service.get_conn"
        ) as connection:
            result = agent_runtime_readiness("effect_probe_v1")
        self.assertFalse(result["ready"])
        self.assertEqual(result["blockers"], ["agent_runtime_model_mock_mode_forbidden"])
        connection.assert_not_called()

    def test_readiness_proves_constraint_key_continuity_and_exact_route(self) -> None:
        settings = SimpleNamespace(
            agent_runtime_enabled=True,
            agent_runtime_test_only_effect_probe_enabled=True,
            agent_runtime_experimental_authoring_enabled=False,
            llm_mock_mode=False,
            llm_enabled=True,
        )
        def fake_fetch(_conn, query, params=()):
            if "pg_get_constraintdef" in query:
                return {"definition": "CHECK source_kind IN ('document_distillation','agent_runtime_run')"}
            if "to_regclass" in query:
                return {"table_name": params[0]}
            return None
        target = SimpleNamespace(exact_route=True, resolved=SimpleNamespace(provider_id="provider-1"))
        with patch("app.services.agent_runtime_readiness_service.get_settings", return_value=settings), patch(
            "app.services.agent_runtime_readiness_service.active_derivation_key_fingerprint", return_value="key-fp"
        ), patch(
            "app.services.agent_runtime_readiness_service.active_prepare_envelope_key_fingerprint",
            return_value="envelope-key-fp",
        ), patch("app.services.agent_runtime_readiness_service.get_conn", return_value=nullcontext(object())), patch(
            "app.services.agent_runtime_readiness_service.fetch_one", side_effect=fake_fetch
        ), patch(
            "app.services.agent_runtime_readiness_service.resolve_exact_chat_completion_target", return_value=target
        ) as resolver:
            result = agent_runtime_readiness("effect_probe_v1")
        self.assertTrue(result["ready"])
        self.assertEqual(result["blockers"], [])
        resolver.assert_called_once()

    def test_readiness_blocks_a_missing_or_wrong_prepare_envelope(self) -> None:
        settings = SimpleNamespace(
            agent_runtime_enabled=True,
            agent_runtime_test_only_effect_probe_enabled=True,
            agent_runtime_experimental_authoring_enabled=False,
            llm_mock_mode=False,
            llm_enabled=True,
        )
        def fake_fetch(_conn, query, params=()):
            if "pg_get_constraintdef" in query:
                return {"definition": "CHECK source_kind IN ('agent_runtime_run')"}
            if "to_regclass" in query:
                return {"table_name": params[0]}
            if "LEFT JOIN agent_run_prepare_envelopes" in query:
                return {"run_id": "run-without-valid-envelope"}
            return None
        with patch("app.services.agent_runtime_readiness_service.get_settings", return_value=settings), patch(
            "app.services.agent_runtime_readiness_service.active_derivation_key_fingerprint", return_value="key-fp"
        ), patch(
            "app.services.agent_runtime_readiness_service.active_prepare_envelope_key_fingerprint",
            return_value="envelope-key-fp",
        ), patch("app.services.agent_runtime_readiness_service.get_conn", return_value=nullcontext(object())), patch(
            "app.services.agent_runtime_readiness_service.fetch_one", side_effect=fake_fetch
        ):
            result = agent_runtime_readiness("effect_probe_v1")
        self.assertFalse(result["ready"])
        self.assertEqual(result["blockers"], ["agent_prepare_envelope_continuity_conflict"])

    def test_recovery_readiness_keeps_lookup_available_during_continuity_and_model_faults(self) -> None:
        settings = SimpleNamespace(agent_runtime_enabled=True, llm_mock_mode=True, llm_enabled=False)
        rows = iter([
            {"definition": "CHECK source_kind IN ('agent_runtime_run')"},
            {"table_name": "agent_run_prepare_envelopes"},
        ])
        with patch("app.services.agent_runtime_readiness_service.get_settings", return_value=settings), patch(
            "app.services.agent_runtime_readiness_service.active_derivation_key_fingerprint"
        ) as grant_fingerprint, patch(
            "app.services.agent_runtime_readiness_service.active_prepare_envelope_key_fingerprint"
        ) as envelope_fingerprint, patch(
            "app.services.agent_runtime_readiness_service.get_conn", return_value=nullcontext(object())
        ), patch(
            "app.services.agent_runtime_readiness_service.fetch_one", side_effect=lambda *_args, **_kwargs: next(rows)
        ), patch(
            "app.services.agent_runtime_readiness_service.resolve_exact_chat_completion_target"
        ) as resolver:
            result = agent_runtime_recovery_readiness()
        self.assertTrue(result["ready"])
        self.assertEqual(result["blockers"], [])
        grant_fingerprint.assert_not_called()
        envelope_fingerprint.assert_not_called()
        resolver.assert_not_called()

    def test_receipt_recovery_readiness_requires_only_phase4_tables(self) -> None:
        settings = SimpleNamespace(
            agent_runtime_enabled=True,
            agent_runtime_test_only_effect_probe_enabled=True,
            agent_runtime_experimental_authoring_enabled=False,
            llm_mock_mode=True,
            llm_enabled=False,
        )
        def fake_fetch(_conn, query, params=()):
            if "to_regclass" in query:
                return {"table_name": params[0]}
            return None
        with patch("app.services.agent_runtime_readiness_service.get_settings", return_value=settings), patch(
            "app.services.agent_runtime_readiness_service.get_conn", return_value=nullcontext(object())
        ), patch(
            "app.services.agent_runtime_readiness_service.fetch_one", side_effect=fake_fetch
        ), patch(
            "app.services.agent_runtime_readiness_service.resolve_exact_chat_completion_target"
        ) as resolver, patch(
            "app.services.agent_runtime_readiness_service.active_derivation_key_fingerprint"
        ) as grant_fingerprint:
            result = agent_runtime_receipt_recovery_readiness("effect_probe_v1")
        self.assertTrue(result["ready"])
        self.assertEqual(result["mode"], "receipt_only")
        resolver.assert_not_called()
        grant_fingerprint.assert_not_called()

    def test_internal_readiness_requires_service_auth_and_returns_503_when_blocked(self) -> None:
        settings = SimpleNamespace(agent_runtime_python_service_token="python-service-token-at-least-32-characters")
        with patch("app.api.internal.agent_runtime.get_settings", return_value=settings):
            with self.assertRaises(HTTPException) as unauthorized:
                _service_auth(None)
            self.assertEqual(unauthorized.exception.status_code, 401)
            with patch(
                "app.api.internal.agent_runtime.agent_runtime_readiness",
                return_value={"ready": False, "blockers": ["agent_runtime_exact_route_not_ready"]},
            ):
                with self.assertRaises(HTTPException) as unavailable:
                    readiness(
                        runtime_profile="effect_probe_v1",
                        authorization=f"Bearer {settings.agent_runtime_python_service_token}",
                    )
                self.assertEqual(unavailable.exception.status_code, 503)
            with patch(
                "app.api.internal.agent_runtime.agent_runtime_recovery_readiness",
                return_value={"ready": True, "blockers": []},
            ):
                result = recovery_readiness(
                    authorization=f"Bearer {settings.agent_runtime_python_service_token}"
                )
                self.assertTrue(result["ready"])
            with patch(
                "app.api.internal.agent_runtime.agent_runtime_receipt_recovery_readiness",
                return_value={"ready": True, "blockers": [], "mode": "receipt_only"},
            ):
                result = receipt_recovery_readiness(
                    runtime_profile="effect_probe_v1",
                    authorization=f"Bearer {settings.agent_runtime_python_service_token}"
                )
                self.assertTrue(result["ready"])


if __name__ == "__main__":
    unittest.main()
