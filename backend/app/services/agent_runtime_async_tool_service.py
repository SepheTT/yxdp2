"""Durable acceptance/status/cancellation state for Phase-6 async tools."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from typing import Any

from app.core.database import fetch_all, fetch_one
from app.services.agent_runtime_job_ownership_service import owned_tool_invocation_sql
from app.services.agent_capability_grant_service import AgentGrantError, verify_tool_grant
from app.services.agent_default_tool_spec_service import (
    controlled_document_source_tool_spec,
    get_default_agent_tool_specs,
)
from app.services.agent_runtime_contracts import canonical_domain_hash, validate_contract
from app.services.agent_runtime_phase6_host_service import AgentHostPolicyError, reserve_host_tool
from app.services.agent_tool_gateway_service import get_tool_receipt
from app.services.general_run_lifecycle_service import (
    lock_agent_tool_child_cancel_binding,
    request_cancel_cascade,
)


_DEADLINE_CLOCK_SKEW_TOLERANCE = timedelta(seconds=1)
_ALL_DEFAULT_AGENT_TOOL_SPECS = {
    str(item["name"]): item
    for item in get_default_agent_tool_specs(include_web_search=True)
    if item.get("owner") == "python"
}
_controlled_spec = controlled_document_source_tool_spec()
_ALL_DEFAULT_AGENT_TOOL_SPECS[str(_controlled_spec["name"])] = _controlled_spec
_ALL_DEFAULT_AGENT_TOOL_SPECS.update({
    str(item["name"]): item
    for item in get_default_agent_tool_specs(composable_qfo=True, fixed_document=True)
    if item.get("owner") == "python"
})
ASYNC_TOOL_NAMES = frozenset(_ALL_DEFAULT_AGENT_TOOL_SPECS)
_HOST_TERMINAL_INPUT_BUDGET_KEY = "_host_terminal_input_budget"


def _frozen_tool_specs(conn, *, run_id: str, attempt_id: str) -> dict[str, dict[str, Any]]:
    host = fetch_one(
        conn,
        """SELECT attempt_id,frozen_target_json FROM agent_host_runs
            WHERE runtime_run_id=%s""",
        (run_id,),
    )
    if host is None or str(host.get("attempt_id") or "") != attempt_id:
        raise AgentAsyncToolError("agent_host_binding_invalid", status_code=409)
    frozen = dict(host.get("frozen_target_json") or {})
    specs = frozen.get("tool_specs")
    if not isinstance(specs, list):
        raise AgentAsyncToolError("agent_host_tool_specs_missing", status_code=409)
    return {
        str(item["name"]): dict(item)
        for item in specs
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item.get("owner") == "python"
    }


class AgentAsyncToolError(ValueError):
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
        return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError as exc:
        raise AgentAsyncToolError("agent_tool_deadline_invalid") from exc


def _same(existing: dict[str, Any], body: dict[str, Any]) -> bool:
    identity_matches = all(str(existing.get(key)) == str(body.get(key)) for key in (
        "run_id", "attempt_id", "tool_batch_id", "tool_batch_size", "tool_batch_index",
        "tool_name", "args_hash", "grant_id", "cancellation_id", "replay_policy",
    ))
    persisted_args = existing.get("args_json")
    persisted_host_context = (
        persisted_args.get(_HOST_TERMINAL_INPUT_BUDGET_KEY)
        if isinstance(persisted_args, dict)
        else None
    )
    return identity_matches and persisted_host_context == body.get("host_context")


def accept_async_tool(
    conn,
    *,
    body: dict[str, Any],
    grant_token: str,
    now: datetime | None = None,
    derivation_key: str | None = None,
    allow_async: bool = False,
) -> dict[str, Any]:
    if not allow_async:
        raise AgentAsyncToolError("agent_default_async_tools_disabled", status_code=403)
    validate_contract("tool-invocation.schema.json", body)
    # This namespace is written only from the authenticated Node envelope.
    # A model argument must never become a persisted Host dispatch binding.
    if _HOST_TERMINAL_INPUT_BUDGET_KEY in body["args"]:
        raise AgentAsyncToolError("agent_tool_reserved_host_argument")
    frozen_specs = _frozen_tool_specs(
        conn, run_id=str(body["run_id"]), attempt_id=str(body["attempt_id"]),
    )
    if body["tool_name"] not in frozen_specs:
        raise AgentAsyncToolError("agent_async_tool_not_registered", status_code=404)
    tool_spec = frozen_specs[str(body["tool_name"])]
    if str(body.get("replay_policy") or "") != str(tool_spec["replay_policy"]):
        raise AgentAsyncToolError("agent_tool_replay_policy_mismatch")
    if canonical_domain_hash("tool_args_hash", body) != str(body["args_hash"]):
        raise AgentAsyncToolError("agent_tool_args_hash_mismatch")
    current = _utc(now)
    deadline = _parse_iso(str(body["deadline_at"]))
    if deadline <= current:
        raise AgentAsyncToolError("agent_tool_deadline_expired", status_code=409)
    maximum_deadline = current + timedelta(milliseconds=int(tool_spec["timeout_ms"]))
    if deadline > maximum_deadline + _DEADLINE_CLOCK_SKEW_TOLERANCE:
        raise AgentAsyncToolError("agent_tool_deadline_exceeds_spec")
    # The absolute deadline originates in Node, while Python owns the frozen
    # ToolSpec ceiling. A small positive clock skew must not reject a valid
    # request, but it must never enlarge the server-owned execution budget.
    deadline = min(deadline, maximum_deadline)
    fetch_one(
        conn,
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,73024)) AS locked",
        (f"agent-runtime-v1:tool:{body['invocation_id']}",),
    )
    existing = fetch_one(conn, "SELECT * FROM domain_tool_invocations WHERE invocation_id=%s FOR UPDATE", (body["invocation_id"],))
    if existing is not None:
        if not _same(existing, body):
            raise AgentAsyncToolError("invocation_conflict", status_code=409)
        return _acceptance(existing)
    binding = fetch_one(
        conn,
        """SELECT session.resource_kind,session.resource_id,session.runtime_profile
             FROM agent_run_bindings run
             JOIN agent_session_bindings session ON session.session_id=run.session_id
            WHERE run.run_id=%s""",
        (body["run_id"],),
    )
    if binding is None:
        raise AgentAsyncToolError("agent_grant_invalid", status_code=403)
    try:
        grant = verify_tool_grant(
            conn, run_id=str(body["run_id"]), attempt_id=str(body["attempt_id"]),
            grant_id=str(body["grant_id"]), grant_token=grant_token,
            tool_name=str(body["tool_name"]), resource_kind="chat_session",
            resource_id=str(binding["resource_id"]), required_effect=str(tool_spec["max_effect"]),
            now=now, derivation_key=derivation_key,
        )
    except (AgentGrantError, TypeError) as exc:
        raise AgentAsyncToolError(getattr(exc, "code", "agent_grant_invalid"), status_code=403) from exc
    scope = dict(grant.get("resource_scope") or {})
    if (
        grant.get("runtime_profile") != "default_agent_v1"
        or grant.get("resource_kind") != "chat_session"
        or scope.get("resource_kind") != "chat_session"
        or str(body["tool_name"]) not in {str(item) for item in (grant.get("allowed_tools") or [])}
    ):
        raise AgentAsyncToolError("agent_async_tool_grant_forbidden", status_code=403)
    try:
        reserve_host_tool(
            conn, runtime_run_id=str(body["run_id"]), attempt_id=str(body["attempt_id"]),
            tool_name=str(body["tool_name"]), args=dict(body.get("args") or {}), now=now,
        )
    except AgentHostPolicyError as exc:
        raise AgentAsyncToolError(exc.code, status_code=exc.status_code) from exc
    stored_args = dict(body["args"])
    if body.get("host_context") is not None:
        stored_args[_HOST_TERMINAL_INPUT_BUDGET_KEY] = dict(body["host_context"])
    invocation = fetch_one(
        conn,
        """INSERT INTO domain_tool_invocations (
               invocation_id,run_id,attempt_id,tool_batch_id,tool_batch_size,tool_batch_index,
               tool_name,args_json,args_hash,grant_id,deadline_at,cancellation_id,replay_policy,created_at
             ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (
            body["invocation_id"], body["run_id"], body["attempt_id"], body["tool_batch_id"],
            body["tool_batch_size"], body["tool_batch_index"], body["tool_name"],
            json.dumps(stored_args, separators=(",", ":")), body["args_hash"], body["grant_id"],
            deadline, body["cancellation_id"], body["replay_policy"], _utc(now),
        ),
    )
    if invocation is None:
        raise AgentAsyncToolError("agent_tool_invocation_insert_failed", status_code=503)
    fetch_one(
        conn,
        """INSERT INTO domain_tool_jobs (invocation_id,state,updated_at)
             VALUES (%s,'accepted',%s) RETURNING invocation_id""",
        (body["invocation_id"], _utc(now)),
    )
    return _acceptance(invocation)


def _acceptance(invocation: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "schema_version": "agent-runtime.v1",
        "invocation_id": str(invocation["invocation_id"]),
        "status": "accepted",
        "status_url": f"/internal/agent-runtime/v1/tool-invocations/{invocation['invocation_id']}",
        "poll_after_ms": 1000,
        "deadline_at": _iso(invocation["deadline_at"]),
    }
    validate_contract("tool-acceptance.schema.json", payload)
    return payload


def get_async_tool_status(conn, *, invocation_id: str) -> tuple[int, dict[str, Any]]:
    row = fetch_one(
        conn,
        """SELECT job.*,invocation.run_id,invocation.attempt_id,
                  receipt.receipt_id,receipt.error_code AS receipt_error_code
             FROM domain_tool_jobs job
             JOIN domain_tool_invocations invocation ON invocation.invocation_id=job.invocation_id
             LEFT JOIN domain_tool_receipts receipt ON receipt.invocation_id=job.invocation_id
            WHERE job.invocation_id=%s""",
        (invocation_id,),
    )
    if row is None:
        raise AgentAsyncToolError("agent_tool_invocation_not_found", status_code=404)
    if row.get("receipt_id") is not None:
        receipt = get_tool_receipt(
            conn,
            invocation_id=invocation_id,
            run_id=str(row["run_id"]),
            attempt_id=str(row["attempt_id"]),
        )
        if receipt is None:
            raise AgentAsyncToolError("agent_tool_receipt_corrupt", status_code=409)
        return 200, receipt
    payload = {
        "schema_version": "agent-runtime.v1",
        "invocation_id": invocation_id,
        "status": str(row["state"]),
        "tool_receipt_ref": None,
        "error_code": row.get("error_code"),
        "updated_at": _iso(row["updated_at"]),
    }
    validate_contract("tool-invocation-status.schema.json", payload)
    return (202 if row["state"] in {"accepted", "running"} else 200), payload


def request_async_tool_cancel(conn, *, invocation_id: str, now: datetime | None = None) -> dict[str, Any]:
    invocation = fetch_one(
        conn,
        f"""SELECT invocation.run_id,invocation.tool_name
             FROM domain_tool_invocations invocation
            WHERE invocation.invocation_id=%s AND {owned_tool_invocation_sql()}""",
        (invocation_id,),
    )
    if invocation is None:
        raise AgentAsyncToolError("agent_tool_invocation_not_found", status_code=404)
    from app.services.agent_default_tool_executor_service import expire_safe_read_tool
    settled = expire_safe_read_tool(conn, invocation_id=invocation_id, now=now)
    if settled is not None:
        return {
            "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
            "cancel_requested": False, "status": "terminal", "child_run_ids": [],
        }
    lock_agent_tool_child_cancel_binding(conn, invocation_id)
    row = fetch_one(
        conn,
        """UPDATE domain_tool_jobs SET cancel_requested_at=COALESCE(cancel_requested_at,%s),updated_at=%s
             WHERE invocation_id=%s RETURNING invocation_id,state,cancel_requested_at""",
        (_utc(now), _utc(now), invocation_id),
    )
    if row is None:
        raise AgentAsyncToolError("agent_tool_invocation_not_found", status_code=404)
    child_run_ids: list[str] = []
    if str(invocation.get("tool_name") or "") == "run_skill":
        children = fetch_all(
            conn,
            """SELECT run_id FROM general_runs
                 WHERE status IN ('queued','running')
                   AND COALESCE(options_json,'{}')::jsonb ->> 'parent_agent_invocation_id' = %s
                   AND COALESCE(options_json,'{}')::jsonb ->> 'parent_agent_run_id' = %s
                 ORDER BY created_at,run_id""",
            (invocation_id, str(invocation.get("run_id") or "")),
        )
        for child in children:
            child_run_id = str(child.get("run_id") or "").strip()
            if not child_run_id:
                continue
            cascaded = request_cancel_cascade(
                conn,
                child_run_id,
                reason="parent_agent_tool_cancelled",
                force_close=False,
            )
            for run_id in cascaded.get("run_ids") or []:
                normalized = str(run_id or "").strip()
                if normalized and normalized not in child_run_ids:
                    child_run_ids.append(normalized)
    return {
        "schema_version": "agent-runtime.v1", "invocation_id": invocation_id,
        "cancel_requested": True, "status": str(row["state"]),
        "child_run_ids": child_run_ids,
    }


def reconcile_async_tool_jobs(conn, *, now: datetime | None = None, limit: int = 100) -> list[str]:
    rows = fetch_all(
        conn,
        f"""SELECT job.*,invocation.run_id,invocation.attempt_id,invocation.replay_policy,
                  receipt.receipt_id
             FROM domain_tool_jobs job
             JOIN domain_tool_invocations invocation ON invocation.invocation_id=job.invocation_id
             LEFT JOIN domain_tool_receipts receipt ON receipt.invocation_id=job.invocation_id
             WHERE {owned_tool_invocation_sql()} AND ((
                    job.state IN ('accepted','running')
                    AND (job.lease_expires_at IS NULL OR job.lease_expires_at <= %s)
                   ) OR (job.state='terminal' AND receipt.receipt_id IS NULL))
            ORDER BY job.updated_at,job.invocation_id FOR UPDATE OF job SKIP LOCKED LIMIT %s""",
        (_utc(now), limit),
    )
    requeue: list[str] = []
    for row in rows:
        invocation_id = str(row["invocation_id"])
        if row.get("receipt_id") is not None:
            fetch_one(
                conn,
                """UPDATE domain_tool_jobs SET state='terminal',terminal_at=COALESCE(terminal_at,%s),
                          lease_owner_id=NULL,lease_expires_at=NULL,updated_at=%s
                     WHERE invocation_id=%s RETURNING invocation_id""",
                (_utc(now), _utc(now), invocation_id),
            )
        elif row["state"] == "terminal" or (row["state"] == "running" and row["replay_policy"] == "never"):
            fetch_one(
                conn,
                """UPDATE domain_tool_jobs SET state='suspended_manual',terminal_at=COALESCE(terminal_at,%s),
                          error_code='agent_tool_unknown_effect',lease_owner_id=NULL,lease_expires_at=NULL,updated_at=%s
                     WHERE invocation_id=%s RETURNING invocation_id""",
                (_utc(now), _utc(now), invocation_id),
            )
            fetch_one(
                conn,
                """UPDATE agent_host_runs SET state='lifecycle_blocked',state_version=state_version+1,
                          updated_at=%s,last_heartbeat_at=%s
                     WHERE runtime_run_id=%s AND attempt_id=%s
                       AND state NOT IN ('terminal','lifecycle_blocked') RETURNING runtime_run_id""",
                (_utc(now), _utc(now), row["run_id"], row["attempt_id"]),
            )
        else:
            fetch_one(
                conn,
                """UPDATE domain_tool_jobs SET state='accepted',lease_owner_id=NULL,lease_expires_at=NULL,updated_at=%s
                     WHERE invocation_id=%s RETURNING invocation_id""",
                (_utc(now), invocation_id),
            )
            requeue.append(invocation_id)
    return requeue
