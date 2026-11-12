"""Python-owned Agent Runtime tool effects, immutable receipts, and outbox."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import uuid
from typing import Any

from app.core.config import get_settings
from app.core.database import execute, fetch_one
from app.services.agent_capability_grant_service import AgentGrantError, verify_tool_grant
from app.services.agent_authoring_revision_service import (
    AUTHORING_GET_TOOL,
    AUTHORING_REVISE_TOOL,
    execute_authoring_action,
)
from app.services.agent_runtime_contracts import canonical_domain_hash, validate_contract

EFFECT_PROBE_TOOL = "effect_probe.increment"
EFFECT_PROBE_COMPLETION_KIND = "effect_probe_v1"


class AgentToolGatewayError(ValueError):
    def __init__(self, code: str, *, status_code: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return _utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _parse_iso(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AgentToolGatewayError("agent_tool_deadline_invalid") from exc
    return _utc(parsed)


def _test_only_enabled(allow_test_only: bool | None) -> bool:
    if allow_test_only is not None:
        return allow_test_only
    return bool(get_settings().agent_runtime_test_only_effect_probe_enabled)


def _require_test_only(allow_test_only: bool | None) -> None:
    if not _test_only_enabled(allow_test_only):
        raise AgentToolGatewayError("agent_effect_probe_test_only_forbidden", status_code=403)


def _authoring_enabled(allow_authoring: bool | None) -> bool:
    if allow_authoring is not None:
        return allow_authoring
    settings = get_settings()
    return bool(settings.agent_runtime_enabled and settings.agent_runtime_experimental_authoring_enabled)


def _require_authoring(allow_authoring: bool | None) -> None:
    if not _authoring_enabled(allow_authoring):
        raise AgentToolGatewayError("agent_experimental_authoring_forbidden", status_code=403)


def create_effect_probe(
    conn,
    *,
    probe_id: str,
    owner_user_id: str,
    owner_department_id: str | None,
    allow_test_only: bool | None = None,
) -> dict[str, Any]:
    """Create the real test resource before any Session/Grant is issued."""

    _require_test_only(allow_test_only)
    try:
        normalized_id = str(uuid.UUID(probe_id))
    except ValueError as exc:
        raise AgentToolGatewayError("agent_effect_probe_id_invalid") from exc
    if not owner_user_id:
        raise AgentToolGatewayError("agent_effect_probe_owner_invalid")
    row = fetch_one(
        conn,
        """
        INSERT INTO agent_effect_probes (
          probe_id, owner_user_id, owner_department_id, effect_count
        ) VALUES (%s, %s, %s, 0)
        ON CONFLICT (probe_id) DO NOTHING
        RETURNING *
        """,
        (normalized_id, owner_user_id, owner_department_id),
    )
    if row is None:
        row = fetch_one(conn, "SELECT * FROM agent_effect_probes WHERE probe_id = %s", (normalized_id,))
    if row is None or (
        str(row.get("owner_user_id") or "") != owner_user_id
        or (row.get("owner_department_id") or None) != (owner_department_id or None)
    ):
        raise AgentToolGatewayError("agent_effect_probe_conflict", status_code=409)
    return row


def _receipt_payload(row: dict[str, Any]) -> dict[str, Any]:
    from app.services.agent_tool_result_projection_service import project_document_source_failure_for_model

    payload = {
        "schema_version": "agent-runtime.v1",
        "receipt_id": str(row["receipt_id"]),
        "invocation_id": str(row["invocation_id"]),
        "tool_name": str(row["tool_name"]),
        "args_hash": str(row["args_hash"]),
        "status": str(row["status"]),
        "replay_policy": str(row["replay_policy"]),
        "effect_committed": bool(row["effect_committed"]),
        "termination_eligible": bool(row["termination_eligible"]),
        "result": project_document_source_failure_for_model(
            str(row["tool_name"]), dict(row.get("result_json") or {}),
        ),
        "error_code": row.get("error_code"),
        "error_message_safe": row.get("error_message_safe"),
        "business_refs": list(row.get("business_refs") or []),
        "evidence_refs": list(row.get("evidence_refs") or []),
        "artifact_refs": list(row.get("artifact_refs") or []),
        "created_at": _iso(row["created_at"]),
    }
    validate_contract("tool-receipt.schema.json", payload)
    return payload


def _write_receipt(
    conn,
    *,
    invocation: dict[str, Any],
    status: str,
    effect_committed: bool,
    termination_eligible: bool,
    result: dict[str, Any] | None = None,
    error_code: str | None = None,
    error_message_safe: str | None = None,
    business_refs: list[str] | None = None,
    evidence_refs: list[str] | None = None,
    artifact_refs: list[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        INSERT INTO domain_tool_receipts (
          receipt_id, invocation_id, tool_name, args_hash, status, replay_policy,
          effect_committed, termination_eligible, result_json, error_code,
          error_message_safe, business_refs, evidence_refs, artifact_refs, created_at
        ) VALUES (
          %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s,
          %s::jsonb, %s::jsonb, %s::jsonb, %s
        )
        ON CONFLICT (invocation_id) DO NOTHING
        RETURNING *
        """,
        (
            f"tool_receipt_{uuid.uuid4().hex}",
            invocation["invocation_id"],
            invocation["tool_name"],
            invocation["args_hash"],
            status,
            invocation["replay_policy"],
            effect_committed,
            termination_eligible,
            json.dumps(result or {}, ensure_ascii=False, separators=(",", ":")),
            error_code,
            (error_message_safe or "")[:2048] or None,
            json.dumps(sorted(set(business_refs or []))),
            json.dumps(sorted(set(evidence_refs or []))),
            json.dumps(sorted(set(artifact_refs or []))),
            _utc(now),
        ),
    )
    if row is None:
        row = fetch_one(
            conn,
            "SELECT * FROM domain_tool_receipts WHERE invocation_id = %s",
            (invocation["invocation_id"],),
        )
    if row is None:
        raise AgentToolGatewayError("agent_tool_receipt_insert_failed", status_code=503)
    return _receipt_payload(row)


def write_tool_receipt(conn, **kwargs: Any) -> dict[str, Any]:
    """Shared immutable Receipt writer for immediate and async executors."""

    return _write_receipt(conn, **kwargs)


def _same_invocation(existing: dict[str, Any], body: dict[str, Any]) -> bool:
    return all(
        str(existing.get(key)) == str(body.get(key))
        for key in (
            "run_id",
            "attempt_id",
            "tool_batch_id",
            "tool_batch_size",
            "tool_batch_index",
            "tool_name",
            "args_hash",
            "grant_id",
            "cancellation_id",
            "replay_policy",
        )
    )


def invoke_tool(
    conn,
    *,
    body: dict[str, Any],
    grant_token: str,
    now: datetime | None = None,
    allow_test_only: bool | None = None,
    allow_authoring: bool | None = None,
    derivation_key: str | None = None,
) -> dict[str, Any]:
    """Execute one deterministic tool transaction or replay its Receipt."""

    validate_contract("tool-invocation.schema.json", body)
    if canonical_domain_hash("tool_args_hash", body) != str(body["args_hash"]):
        raise AgentToolGatewayError("agent_tool_args_hash_mismatch")
    # The discriminant is adapted before the gate, but the gate is before any
    # database lock, invocation row, resource read, or business write.
    if str(body["tool_name"]) == EFFECT_PROBE_TOOL:
        _require_test_only(allow_test_only)
    elif str(body["tool_name"]) in {AUTHORING_GET_TOOL, AUTHORING_REVISE_TOOL}:
        _require_authoring(allow_authoring)
    else:
        raise AgentToolGatewayError("agent_tool_not_registered", status_code=404)

    fetch_one(
        conn,
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 73024)) AS locked",
        (f"agent-runtime-v1:tool:{body['invocation_id']}",),
    )
    existing = fetch_one(
        conn,
        "SELECT * FROM domain_tool_invocations WHERE invocation_id = %s FOR UPDATE",
        (body["invocation_id"],),
    )
    if existing is not None:
        if not _same_invocation(existing, body):
            raise AgentToolGatewayError("invocation_conflict", status_code=409)
        receipt = fetch_one(
            conn,
            "SELECT * FROM domain_tool_receipts WHERE invocation_id = %s",
            (body["invocation_id"],),
        )
        if receipt is None:
            raise AgentToolGatewayError("agent_tool_receipt_pending", status_code=503)
        return _receipt_payload(receipt)

    invocation = fetch_one(
        conn,
        """
        INSERT INTO domain_tool_invocations (
          invocation_id, run_id, attempt_id, tool_batch_id, tool_batch_size,
          tool_batch_index, tool_name, args_json, args_hash, grant_id,
          deadline_at, cancellation_id, replay_policy, created_at
        ) VALUES (
          %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s
        )
        RETURNING *
        """,
        (
            body["invocation_id"],
            body["run_id"],
            body["attempt_id"],
            body["tool_batch_id"],
            body["tool_batch_size"],
            body["tool_batch_index"],
            body["tool_name"],
            json.dumps(body["args"], ensure_ascii=False, separators=(",", ":")),
            body["args_hash"],
            body["grant_id"],
            _parse_iso(str(body["deadline_at"])),
            body["cancellation_id"],
            body["replay_policy"],
            _utc(now),
        ),
    )
    if invocation is None:
        raise AgentToolGatewayError("agent_tool_invocation_insert_failed", status_code=503)

    if str(body["tool_name"]) in {AUTHORING_GET_TOOL, AUTHORING_REVISE_TOOL}:
        if _parse_iso(str(body["deadline_at"])) <= _utc(now):
            return _write_receipt(
                conn,
                invocation=invocation,
                status="cancelled",
                effect_committed=False,
                termination_eligible=False,
                error_code="agent_tool_deadline_expired",
                error_message_safe="tool deadline expired before the transaction",
                now=now,
            )
        outcome = execute_authoring_action(
            conn,
            invocation=invocation,
            body=body,
            grant_token=grant_token,
            now=now,
            allow_authoring=allow_authoring,
            derivation_key=derivation_key,
        )
        receipt = _write_receipt(
            conn,
            invocation=invocation,
            status=str(outcome["status"]),
            effect_committed=bool(outcome["effect_committed"]),
            termination_eligible=bool(outcome["termination_eligible"]),
            result=dict(outcome.get("result") or {}),
            error_code=outcome.get("error_code"),
            error_message_safe=outcome.get("error_message_safe"),
            business_refs=list(outcome.get("business_refs") or []),
            evidence_refs=list(outcome.get("evidence_refs") or []),
            now=now,
        )
        outbox = outcome.get("outbox")
        if isinstance(outbox, dict):
            execute(
                conn,
                """
                INSERT INTO domain_outbox (
                  outbox_id, invocation_id, event_type, aggregate_kind, aggregate_id,
                  payload_json, state, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s::jsonb, 'pending', %s)
                """,
                (
                    f"outbox_{uuid.uuid4().hex}", body["invocation_id"], outbox["event_type"],
                    outbox["aggregate_kind"], outbox["aggregate_id"],
                    json.dumps(outbox["payload"], ensure_ascii=False, separators=(",", ":")),
                    _utc(now),
                ),
            )
        return receipt

    args = dict(body.get("args") or {})
    if set(args) != {"probe_id"}:
        return _write_receipt(
            conn,
            invocation=invocation,
            status="rejected",
            effect_committed=False,
            termination_eligible=False,
            error_code="agent_effect_probe_args_invalid",
            error_message_safe="effect_probe.increment requires exactly probe_id",
            now=now,
        )
    try:
        probe_id = str(uuid.UUID(str(args["probe_id"])))
    except ValueError:
        return _write_receipt(
            conn,
            invocation=invocation,
            status="rejected",
            effect_committed=False,
            termination_eligible=False,
            error_code="agent_effect_probe_id_invalid",
            error_message_safe="probe_id must be a UUID",
            now=now,
        )
    if int(body["tool_batch_size"]) != 1 or int(body["tool_batch_index"]) != 0:
        return _write_receipt(
            conn,
            invocation=invocation,
            status="rejected",
            effect_committed=False,
            termination_eligible=False,
            error_code="agent_effect_probe_write_tool_must_be_sole_call",
            error_message_safe="effect_probe.increment must be the only call in its tool batch",
            now=now,
        )
    try:
        grant = verify_tool_grant(
            conn,
            run_id=str(body["run_id"]),
            attempt_id=str(body["attempt_id"]),
            grant_id=str(body["grant_id"]),
            grant_token=grant_token,
            tool_name=EFFECT_PROBE_TOOL,
            resource_kind="effect_probe",
            resource_id=probe_id,
            required_effect="external_write",
            now=now,
            derivation_key=derivation_key,
        )
    except AgentGrantError as exc:
        return _write_receipt(
            conn,
            invocation=invocation,
            status="rejected",
            effect_committed=False,
            termination_eligible=False,
            error_code=exc.code,
            error_message_safe="tool authorization was rejected",
            now=now,
        )
    if str(grant.get("runtime_profile") or "") != EFFECT_PROBE_COMPLETION_KIND:
        return _write_receipt(
            conn,
            invocation=invocation,
            status="rejected",
            effect_committed=False,
            termination_eligible=False,
            error_code="agent_effect_probe_profile_mismatch",
            error_message_safe="tool authorization profile was rejected",
            now=now,
        )
    if _parse_iso(str(body["deadline_at"])) <= _utc(now):
        return _write_receipt(
            conn,
            invocation=invocation,
            status="cancelled",
            effect_committed=False,
            termination_eligible=False,
            error_code="agent_tool_deadline_expired",
            error_message_safe="tool deadline expired before the transaction",
            now=now,
        )

    probe = fetch_one(
        conn,
        "SELECT * FROM agent_effect_probes WHERE probe_id = %s FOR UPDATE",
        (probe_id,),
    )
    if probe is None:
        return _write_receipt(
            conn,
            invocation=invocation,
            status="rejected",
            effect_committed=False,
            termination_eligible=False,
            error_code="agent_effect_probe_not_found",
            error_message_safe="effect probe was not found",
            now=now,
        )
    if (
        str(probe.get("owner_user_id") or "") != str(grant.get("subject_user_id") or "")
        or (probe.get("owner_department_id") or None) != (grant.get("department_id") or None)
    ):
        return _write_receipt(
            conn,
            invocation=invocation,
            status="rejected",
            effect_committed=False,
            termination_eligible=False,
            error_code="agent_effect_probe_owner_mismatch",
            error_message_safe="effect probe ownership did not match the binding",
            now=now,
        )
    if int(probe.get("effect_count") or 0) != 0 or probe.get("source_invocation_id") is not None:
        return _write_receipt(
            conn,
            invocation=invocation,
            status="rejected",
            effect_committed=False,
            termination_eligible=False,
            error_code="agent_effect_probe_already_committed",
            error_message_safe="effect probe already has a committed effect",
            now=now,
        )
    updated = fetch_one(
        conn,
        """
        UPDATE agent_effect_probes
        SET effect_count = 1, source_invocation_id = %s, updated_at = %s
        WHERE probe_id = %s AND effect_count = 0 AND source_invocation_id IS NULL
        RETURNING *
        """,
        (body["invocation_id"], _utc(now), probe_id),
    )
    if updated is None:
        raise AgentToolGatewayError("agent_effect_probe_write_conflict", status_code=409)
    business_ref = f"effect_probe:{probe_id}"
    receipt = _write_receipt(
        conn,
        invocation=invocation,
        status="succeeded",
        effect_committed=True,
        termination_eligible=True,
        result={"probe_id": probe_id, "effect_count": 1},
        business_refs=[business_ref],
        now=now,
    )
    execute(
        conn,
        """
        INSERT INTO domain_outbox (
          outbox_id, invocation_id, event_type, aggregate_kind, aggregate_id,
          payload_json, state, created_at
        ) VALUES (%s, %s, 'agent.effect_probe.incremented', 'effect_probe', %s, %s::jsonb, 'pending', %s)
        """,
        (
            f"outbox_{uuid.uuid4().hex}",
            body["invocation_id"],
            probe_id,
            json.dumps(
                {"probe_id": probe_id, "effect_count": 1, "tool_receipt_ref": receipt["receipt_id"]},
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            _utc(now),
        ),
    )
    return receipt


def get_tool_receipt(
    conn,
    *,
    invocation_id: str,
    run_id: str,
    attempt_id: str,
    allow_test_only: bool | None = None,
    allow_authoring: bool | None = None,
    allow_default_agent: bool | None = None,
) -> dict[str, Any] | None:
    """Reconcile an existing fact using service auth, never a new effect."""

    row = fetch_one(
        conn,
        """
        SELECT receipt.*, session.resource_kind, session.runtime_profile
        FROM domain_tool_invocations invocation
        JOIN domain_tool_receipts receipt ON receipt.invocation_id = invocation.invocation_id
        JOIN agent_run_bindings run
          ON run.run_id = invocation.run_id AND run.attempt_id = invocation.attempt_id
        JOIN agent_session_bindings session ON session.session_id = run.session_id
        WHERE invocation.invocation_id = %s
          AND invocation.run_id = %s
          AND invocation.attempt_id = %s
        """,
        (invocation_id, run_id, attempt_id),
    )
    if row is None:
        return None
    pair = (str(row.get("resource_kind") or ""), str(row.get("runtime_profile") or ""))
    if pair == ("effect_probe", "effect_probe_v1"):
        _require_test_only(allow_test_only)
    elif pair == ("authoring_draft", "authoring_revision_v1"):
        _require_authoring(allow_authoring)
    elif pair == ("chat_session", "default_agent_v1"):
        enabled = get_settings().agent_runtime_enabled if allow_default_agent is None else allow_default_agent
        if not enabled:
            raise AgentToolGatewayError("agent_default_runtime_disabled", status_code=403)
    else:
        raise AgentToolGatewayError("agent_tool_receipt_profile_mismatch", status_code=403)
    return _receipt_payload(row)
