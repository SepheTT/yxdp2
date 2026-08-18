"""Fail-closed, profile-aware readiness for the internal Agent Runtime gateway."""

from __future__ import annotations

from typing import Any, Literal

from app.core.config import get_settings
from app.core.database import fetch_one, get_conn
from app.llm.registry_runtime import resolve_exact_chat_completion_target
from app.services.agent_capability_grant_service import active_derivation_key_fingerprint
from app.services.agent_prepare_envelope_service import active_prepare_envelope_key_fingerprint
from app.services.agent_runtime_contracts import (
    default_agent_system_prompt_sha256,
    synthetic_model_id_for_runtime_profile,
)
from app.services.default_agent_model_governance import route_is_qualified as default_agent_route_is_qualified


RuntimeProfile = Literal["effect_probe_v1", "authoring_revision_v1", "default_agent_v1"]

_FULL_GENERIC_TABLES = (
    "agent_session_bindings", "agent_run_bindings", "capability_grants",
    "domain_tool_invocations", "domain_tool_receipts", "domain_outbox", "completion_receipts",
)
_RECEIPT_GENERIC_TABLES = (
    "agent_session_bindings", "agent_run_bindings", "domain_tool_invocations",
    "domain_tool_receipts", "domain_outbox", "completion_receipts",
)
_AUTHORING_ACTIVE_INDEX = "uq_agent_authoring_active_session_per_draft"
_DEFAULT_AGENT_ACTIVE_INDEX = "uq_agent_default_chat_active_session"
_DEFAULT_AGENT_TABLES = (
    "chat_agent_turns", "agent_session_lifecycle_operations",
    "chat_session_bulk_lifecycle_requests", "agent_host_runs", "agent_host_rounds",
    "agent_host_evidence_tokens", "domain_tool_jobs", "assistant_finalization_receipts",
)


def _profile_enabled(profile: RuntimeProfile, settings: Any) -> bool:
    if profile == "effect_probe_v1":
        return bool(settings.agent_runtime_test_only_effect_probe_enabled)
    if profile == "authoring_revision_v1":
        return bool(settings.agent_runtime_experimental_authoring_enabled)
    return bool(settings.agent_runtime_enabled)


def _profile_blocker(profile: RuntimeProfile) -> str:
    if profile == "effect_probe_v1":
        return "agent_effect_probe_test_only_disabled"
    if profile == "authoring_revision_v1":
        return "agent_experimental_authoring_disabled"
    return "agent_default_runtime_disabled"


def _check_table(conn, blockers: list[str], *, table_name: str, prefix: str) -> None:
    table = fetch_one(conn, "SELECT to_regclass(%s) AS table_name", (table_name,))
    if not (table or {}).get("table_name"):
        blockers.append(f"{prefix}_table_missing:{table_name}")


def _check_audit_and_prepare(conn, blockers: list[str]) -> None:
    constraint = fetch_one(
        conn,
        """
        SELECT pg_get_constraintdef(c.oid) AS definition
        FROM pg_constraint c
        WHERE c.conname = 'ck_llm_call_audit_source_kind'
          AND c.conrelid = 'llm_call_audit'::regclass
        """,
    )
    if "agent_runtime_run" not in str((constraint or {}).get("definition") or ""):
        blockers.append("agent_runtime_audit_constraint_missing")
    _check_table(conn, blockers, table_name="agent_run_prepare_envelopes", prefix="agent_recovery")


def _check_profile_business(conn, blockers: list[str], *, profile: RuntimeProfile, prefix: str) -> None:
    if profile == "effect_probe_v1":
        _check_table(conn, blockers, table_name="agent_effect_probes", prefix=prefix)
        return
    if profile == "default_agent_v1":
        for table_name in _DEFAULT_AGENT_TABLES:
            _check_table(conn, blockers, table_name=table_name, prefix=prefix)
        index = fetch_one(
            conn,
            "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() AND indexname = %s",
            (_DEFAULT_AGENT_ACTIVE_INDEX,),
        )
        definition = str((index or {}).get("indexdef") or "")
        required = (
            "UNIQUE INDEX", "resource_kind", "resource_id", "runtime_profile",
            "chat_session", "default_agent_v1", "provisioning", "active",
        )
        if any(fragment not in definition for fragment in required):
            blockers.append("agent_default_active_session_index_missing")
        return
    for table_name in ("authoring_drafts", "authoring_draft_revisions"):
        _check_table(conn, blockers, table_name=table_name, prefix=prefix)
    index = fetch_one(
        conn,
        "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() AND indexname = %s",
        (_AUTHORING_ACTIVE_INDEX,),
    )
    definition = str((index or {}).get("indexdef") or "")
    required = (
        "UNIQUE INDEX", "resource_kind", "resource_id", "runtime_profile",
        "authoring_draft", "authoring_revision_v1", "provisioning", "active",
    )
    if any(fragment not in definition for fragment in required):
        blockers.append("agent_authoring_active_session_index_missing")


def _check_full_continuity(conn, blockers: list[str]) -> None:
    try:
        grant_fingerprint = active_derivation_key_fingerprint()
        envelope_fingerprint = active_prepare_envelope_key_fingerprint()
    except Exception:
        blockers.append("agent_grant_derivation_key_invalid")
        return
    mismatch = fetch_one(
        conn,
        """
        SELECT grant_id FROM capability_grants
        WHERE expires_at > now() AND revoked_at IS NULL AND superseded_at IS NULL
          AND derivation_key_fingerprint <> %s LIMIT 1
        """,
        (grant_fingerprint,),
    )
    if mismatch is not None:
        blockers.append("agent_grant_derivation_key_continuity_conflict")
    envelope_mismatch = fetch_one(
        conn,
        """
        SELECT r.run_id
        FROM agent_run_bindings r
        LEFT JOIN agent_run_prepare_envelopes e ON e.run_id = r.run_id
        WHERE r.state = 'provisioning'
          AND (e.run_id IS NULL OR e.request_id <> r.request_id
               OR e.prepare_request_hash <> r.prepare_request_hash
               OR e.derivation_key_fingerprint <> %s)
        LIMIT 1
        """,
        (envelope_fingerprint,),
    )
    if envelope_mismatch is not None:
        blockers.append("agent_prepare_envelope_continuity_conflict")


def agent_runtime_readiness(runtime_profile: RuntimeProfile) -> dict[str, Any]:
    """Full model/effect readiness for one resolved execution profile."""

    settings = get_settings()
    blockers: list[str] = []
    if not settings.agent_runtime_enabled:
        blockers.append("agent_runtime_disabled")
    if settings.llm_mock_mode or not settings.llm_enabled:
        blockers.append("agent_runtime_model_mock_mode_forbidden")
    if not _profile_enabled(runtime_profile, settings):
        blockers.append(_profile_blocker(runtime_profile))
    if not blockers:
        try:
            with get_conn() as conn:
                _check_audit_and_prepare(conn, blockers)
                for table_name in _FULL_GENERIC_TABLES:
                    _check_table(conn, blockers, table_name=table_name, prefix="agent_runtime")
                _check_profile_business(conn, blockers, profile=runtime_profile, prefix="agent_runtime")
                if not blockers:
                    _check_full_continuity(conn, blockers)
        except Exception:
            blockers.append("agent_runtime_database_not_ready")
    if not blockers:
        try:
            task_name = synthetic_model_id_for_runtime_profile(runtime_profile)
            target = resolve_exact_chat_completion_target(
                task_name=task_name,
                source_context={"source_kind": "agent_runtime_run", "source_id": "readiness"},
                settings=settings,
            )
            if not target.exact_route or target.resolved is None:
                blockers.append("agent_runtime_exact_route_not_ready")
            elif runtime_profile == "default_agent_v1":
                with get_conn() as conn:
                    if not default_agent_route_is_qualified(conn, target.resolved):
                        blockers.append("agent_default_model_unqualified")
        except Exception:
            blockers.append("agent_runtime_exact_route_not_ready")
    prompt_policy_fingerprint = None
    if runtime_profile == "default_agent_v1":
        try:
            prompt_policy_fingerprint = "sha256:" + default_agent_system_prompt_sha256()
        except Exception:
            blockers.append("agent_default_system_prompt_invalid")
    return {
        "schema_version": "agent-runtime.v1", "ready": not blockers, "blockers": blockers,
        "runtime_profile": runtime_profile,
        "prompt_policy_fingerprint": prompt_policy_fingerprint,
        "model_identity": {
            "provider": "yxdp-python-gateway", "model": synthetic_model_id_for_runtime_profile(runtime_profile),
            "api": "yxdp-python-gateway-v1",
        },
    }


def agent_runtime_receipt_recovery_readiness(runtime_profile: RuntimeProfile) -> dict[str, Any]:
    """Effect-free receipt reconciliation readiness for one profile."""

    settings = get_settings()
    blockers: list[str] = []
    if not settings.agent_runtime_enabled:
        blockers.append("agent_runtime_disabled")
    if not _profile_enabled(runtime_profile, settings):
        blockers.append(_profile_blocker(runtime_profile))
    if not blockers:
        try:
            with get_conn() as conn:
                for table_name in _RECEIPT_GENERIC_TABLES:
                    _check_table(conn, blockers, table_name=table_name, prefix="agent_receipt")
                _check_profile_business(conn, blockers, profile=runtime_profile, prefix="agent_receipt")
        except Exception:
            blockers.append("agent_runtime_database_not_ready")
    return {
        "schema_version": "agent-runtime.v1", "ready": not blockers, "blockers": blockers,
        "runtime_profile": runtime_profile, "mode": "receipt_only",
    }


def agent_runtime_recovery_readiness() -> dict[str, Any]:
    """Profile-free startup readiness for effect-free durable lookup only."""

    settings = get_settings()
    blockers: list[str] = []
    if not settings.agent_runtime_enabled:
        blockers.append("agent_runtime_disabled")
    if not blockers:
        try:
            with get_conn() as conn:
                _check_audit_and_prepare(conn, blockers)
        except Exception:
            blockers.append("agent_runtime_database_not_ready")
    return {
        "schema_version": "agent-runtime.v1", "ready": not blockers,
        "blockers": blockers, "mode": "recovery",
    }
