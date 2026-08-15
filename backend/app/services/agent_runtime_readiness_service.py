"""Fail-closed readiness proof for the internal Phase-3 Agent Runtime gateway."""

from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_one, get_conn
from app.llm.registry_runtime import resolve_exact_chat_completion_target
from app.services.agent_capability_grant_service import active_derivation_key_fingerprint
from app.services.agent_prepare_envelope_service import active_prepare_envelope_key_fingerprint
from app.services.llm_registry_service import GENERAL_CAPABILITY_AUTHORING_ROUTE


_PHASE4_RECEIPT_TABLES = (
    "domain_tool_invocations",
    "domain_tool_receipts",
    "domain_outbox",
    "agent_effect_probes",
    "completion_receipts",
)


def _readiness(*, check_continuity: bool, check_model_route: bool) -> dict[str, Any]:
    settings = get_settings()
    blockers: list[str] = []
    if not settings.agent_runtime_enabled:
        blockers.append("agent_runtime_disabled")
    if check_model_route and (settings.llm_mock_mode or not settings.llm_enabled):
        blockers.append("agent_runtime_model_mock_mode_forbidden")

    expected_key_fingerprint = ""
    expected_envelope_key_fingerprint = ""
    if not blockers and check_continuity:
        try:
            expected_key_fingerprint = active_derivation_key_fingerprint()
            expected_envelope_key_fingerprint = active_prepare_envelope_key_fingerprint()
        except Exception:
            blockers.append("agent_grant_derivation_key_invalid")

    if not blockers:
        try:
            with get_conn() as conn:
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
                envelope_table = fetch_one(
                    conn,
                    "SELECT to_regclass('agent_run_prepare_envelopes') AS table_name",
                )
                if not (envelope_table or {}).get("table_name"):
                    blockers.append("agent_prepare_envelope_table_missing")
                if bool(getattr(settings, "agent_runtime_test_only_effect_probe_enabled", False)):
                    for table_name in _PHASE4_RECEIPT_TABLES:
                        table = fetch_one(
                            conn,
                            "SELECT to_regclass(%s) AS table_name",
                            (table_name,),
                        )
                        if not (table or {}).get("table_name"):
                            blockers.append(f"agent_phase4_table_missing:{table_name}")
                if expected_key_fingerprint:
                    mismatch = fetch_one(
                        conn,
                        """
                        SELECT grant_id
                        FROM capability_grants
                        WHERE expires_at > now() AND revoked_at IS NULL AND superseded_at IS NULL
                          AND derivation_key_fingerprint <> %s
                        LIMIT 1
                        """,
                        (expected_key_fingerprint,),
                    )
                    if mismatch is not None:
                        blockers.append("agent_grant_derivation_key_continuity_conflict")
                if expected_envelope_key_fingerprint:
                    envelope_mismatch = fetch_one(
                        conn,
                        """
                        SELECT r.run_id
                        FROM agent_run_bindings r
                        LEFT JOIN agent_run_prepare_envelopes e ON e.run_id = r.run_id
                        WHERE r.state = 'provisioning'
                          AND (
                            e.run_id IS NULL
                            OR e.request_id <> r.request_id
                            OR e.prepare_request_hash <> r.prepare_request_hash
                            OR e.derivation_key_fingerprint <> %s
                          )
                        LIMIT 1
                        """,
                        (expected_envelope_key_fingerprint,),
                    )
                    if envelope_mismatch is not None:
                        blockers.append("agent_prepare_envelope_continuity_conflict")
        except Exception:
            blockers.append("agent_runtime_database_not_ready")

    if not blockers and check_model_route:
        try:
            target = resolve_exact_chat_completion_target(
                task_name=GENERAL_CAPABILITY_AUTHORING_ROUTE,
                source_context={"source_kind": "agent_runtime_run", "source_id": "readiness"},
                settings=settings,
            )
            if not target.exact_route or target.resolved is None:
                blockers.append("agent_runtime_exact_route_not_ready")
        except Exception:
            blockers.append("agent_runtime_exact_route_not_ready")

    return {
        "schema_version": "agent-runtime.v1",
        "ready": not blockers,
        "blockers": blockers,
        "model_identity": {
            "provider": "yxdp-python-gateway",
            "model": GENERAL_CAPABILITY_AUTHORING_ROUTE,
            "api": "yxdp-python-gateway-v1",
        },
    }


def agent_runtime_readiness() -> dict[str, Any]:
    """Full effect readiness, including persisted authorization continuity."""

    return _readiness(check_continuity=True, check_model_route=True)


def agent_runtime_recovery_readiness() -> dict[str, Any]:
    """Effect-free startup/recovery readiness for durable runtime lookup.

    Node must remain able to answer durable lookup while the Python reconciler
    resolves an individual Grant, prepare-envelope, or model-route fault. This
    path checks the required PostgreSQL structures but deliberately does not
    resolve a model route. New model/tool effects remain fail-closed at the full
    readiness and per-call Grant gates.
    """

    return _readiness(check_continuity=False, check_model_route=False)


def agent_runtime_receipt_recovery_readiness() -> dict[str, Any]:
    """Effect-free readiness for reconciling already committed Phase-4 truth.

    This path deliberately does not resolve a model route or require Grant and
    prepare-envelope key continuity: receipt lookup and Completion verification
    cannot create a model/tool effect and each endpoint still validates durable
    ownership and fails closed.
    """

    settings = get_settings()
    blockers: list[str] = []
    if not settings.agent_runtime_enabled:
        blockers.append("agent_runtime_disabled")
    if not bool(getattr(settings, "agent_runtime_test_only_effect_probe_enabled", False)):
        blockers.append("agent_effect_probe_test_only_disabled")
    if not blockers:
        try:
            with get_conn() as conn:
                for table_name in _PHASE4_RECEIPT_TABLES:
                    table = fetch_one(
                        conn,
                        "SELECT to_regclass(%s) AS table_name",
                        (table_name,),
                    )
                    if not (table or {}).get("table_name"):
                        blockers.append(f"agent_phase4_table_missing:{table_name}")
        except Exception:
            blockers.append("agent_runtime_database_not_ready")
    return {
        "schema_version": "agent-runtime.v1",
        "ready": not blockers,
        "blockers": blockers,
        "mode": "receipt_only",
    }
