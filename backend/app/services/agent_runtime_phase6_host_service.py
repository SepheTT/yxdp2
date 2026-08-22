"""Durable Python host-policy substrate for the hidden Default Agent runtime.

This module deliberately owns authorization state only.  It never stores a
pending model action or decides whether the Pi loop should continue.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from app.core.database import fetch_one
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.tool_runtime.capability_decision_state import CapabilityDecisionState
from app.services.tool_runtime.sandbox_dispatch_context import OrchestrationState, ToolRuntimeCounters


CAPABILITY_STATE_KEYS = frozenset({
    "schema_version", "enabled", "phase", "current_round", "pending_round",
    "delivered_round", "pending_candidates", "delivered_candidates", "frozen_target",
    "terminal", "terminal_reason", "decision_path_committed", "capability_executed",
    "capability_outcome", "first_child_skill_id", "capability_retryable",
    "capability_failure_code", "unavailable_matches_seen",
})
ORCHESTRATION_STATE_KEYS = frozenset({
    "schema_version", "max_child_runs", "hard_cap", "child_runs_started",
    "max_list_skills_calls", "list_skills_calls", "list_skills_keywords_seen",
})
RUNTIME_COUNTER_KEYS = frozenset({
    "schema_version", "tool_calls_executed", "protocol_errors", "constrained_stall_rounds",
    "extraction_done", "html_output_write_count", "auto_bootstrap_written",
    "prewrite_rounds_since_extraction", "shadow_llm_rounds", "shadow_frame_total_tool_calls",
    "shadow_work_tool_calls", "shadow_task_ops", "shadow_discovery_ops",
    "shadow_child_skill_calls", "shadow_unknown_tool_calls", "shadow_model_tool_steps_traced",
    "shadow_tool_results_succeeded", "shadow_tool_results_failed", "shadow_novel_work_results",
    "shadow_repeated_work_results", "last_tc_sig", "tc_repeat_count",
    "shadow_work_result_digests",
})


class AgentHostPolicyError(ValueError):
    def __init__(self, code: str, *, status_code: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _require_exact_state(value: dict[str, Any], keys: frozenset[str], code: str) -> None:
    if set(value) != keys or value.get("schema_version") != "agent-runtime.v1":
        raise AgentHostPolicyError(code)


def _validated_states(
    capability_state: dict[str, Any],
    orchestration_state: dict[str, Any],
    runtime_counters: dict[str, Any],
) -> tuple[int, str, str, str]:
    _require_exact_state(capability_state, CAPABILITY_STATE_KEYS, "agent_host_capability_state_invalid")
    _require_exact_state(orchestration_state, ORCHESTRATION_STATE_KEYS, "agent_host_orchestration_state_invalid")
    _require_exact_state(runtime_counters, RUNTIME_COUNTER_KEYS, "agent_host_runtime_counters_invalid")
    try:
        current_round = int(capability_state["current_round"])
    except (TypeError, ValueError) as exc:
        raise AgentHostPolicyError("agent_host_current_round_invalid") from exc
    if current_round < 0:
        raise AgentHostPolicyError("agent_host_current_round_invalid")
    keywords = orchestration_state["list_skills_keywords_seen"]
    digests = runtime_counters["shadow_work_result_digests"]
    if (
        not isinstance(keywords, list) or keywords != sorted(set(keywords))
        or not isinstance(digests, list) or digests != sorted(set(digests))
    ):
        raise AgentHostPolicyError("agent_host_canonical_set_invalid")
    return (
        current_round,
        canonical_sha256(capability_state),
        canonical_sha256(orchestration_state),
        canonical_sha256(runtime_counters),
    )


def _verify_row_hashes(row: dict[str, Any]) -> None:
    current_round, capability_hash, orchestration_hash, counters_hash = _validated_states(
        dict(row["capability_state_json"]),
        dict(row["orchestration_state_json"]),
        dict(row["runtime_counters_json"]),
    )
    if (
        current_round != int(row["current_round"])
        or capability_hash != str(row["capability_state_hash"])
        or orchestration_hash != str(row["orchestration_state_hash"])
        or counters_hash != str(row["runtime_counters_hash"])
        or canonical_sha256(dict(row["frozen_target_json"])) != str(row["frozen_target_hash"])
    ):
        raise AgentHostPolicyError("agent_host_state_corrupt", status_code=409)


def default_capability_state(*, frozen_target: dict[str, Any] | None = None) -> dict[str, Any]:
    target = frozen_target if isinstance(frozen_target, dict) else {}
    structured = target.get("structured_skill_target")
    return {
        "schema_version": "agent-runtime.v1", "enabled": True, "phase": "none",
        "current_round": 0, "pending_round": None, "delivered_round": None,
        "pending_candidates": {}, "delivered_candidates": {},
        "frozen_target": dict(structured) if isinstance(structured, dict) else None,
        "terminal": False, "terminal_reason": None, "decision_path_committed": False,
        "capability_executed": False, "capability_outcome": "", "first_child_skill_id": "",
        "capability_retryable": True, "capability_failure_code": "",
        "unavailable_matches_seen": False,
    }


def default_orchestration_state(*, max_child_runs: int = 2) -> dict[str, Any]:
    return {
        "schema_version": "agent-runtime.v1", "max_child_runs": max(0, min(int(max_child_runs), 3)),
        "hard_cap": 3, "child_runs_started": 0, "max_list_skills_calls": 2,
        "list_skills_calls": 0, "list_skills_keywords_seen": [],
    }


def default_runtime_counters() -> dict[str, Any]:
    return {
        "schema_version": "agent-runtime.v1", "tool_calls_executed": 0,
        "protocol_errors": 0, "constrained_stall_rounds": 0, "extraction_done": False,
        "html_output_write_count": 0, "auto_bootstrap_written": False,
        "prewrite_rounds_since_extraction": 0, "shadow_llm_rounds": 0,
        "shadow_frame_total_tool_calls": 0, "shadow_work_tool_calls": 0,
        "shadow_task_ops": 0, "shadow_discovery_ops": 0, "shadow_child_skill_calls": 0,
        "shadow_unknown_tool_calls": 0, "shadow_model_tool_steps_traced": 0,
        "shadow_tool_results_succeeded": 0, "shadow_tool_results_failed": 0,
        "shadow_novel_work_results": 0, "shadow_repeated_work_results": 0,
        "last_tc_sig": None, "tc_repeat_count": 0, "shadow_work_result_digests": [],
    }


def capability_state_from_json(value: dict[str, Any]) -> CapabilityDecisionState:
    _require_exact_state(value, CAPABILITY_STATE_KEYS, "agent_host_capability_state_invalid")
    return CapabilityDecisionState(**{key: value[key] for key in CAPABILITY_STATE_KEYS if key != "schema_version"})


def capability_state_to_json(value: CapabilityDecisionState) -> dict[str, Any]:
    return {
        "schema_version": "agent-runtime.v1", "enabled": bool(value.enabled), "phase": value.phase,
        "current_round": int(value.current_round), "pending_round": value.pending_round,
        "delivered_round": value.delivered_round,
        "pending_candidates": dict(value.pending_candidates),
        "delivered_candidates": dict(value.delivered_candidates),
        "frozen_target": dict(value.frozen_target) if isinstance(value.frozen_target, dict) else None,
        "terminal": bool(value.terminal), "terminal_reason": value.terminal_reason,
        "decision_path_committed": bool(value.decision_path_committed),
        "capability_executed": bool(value.capability_executed),
        "capability_outcome": value.capability_outcome,
        "first_child_skill_id": value.first_child_skill_id,
        "capability_retryable": bool(value.capability_retryable),
        "capability_failure_code": value.capability_failure_code,
        "unavailable_matches_seen": bool(value.unavailable_matches_seen),
    }


def orchestration_state_from_json(value: dict[str, Any]) -> OrchestrationState:
    _require_exact_state(value, ORCHESTRATION_STATE_KEYS, "agent_host_orchestration_state_invalid")
    return OrchestrationState(
        max_child_runs=int(value["max_child_runs"]), hard_cap=int(value["hard_cap"]),
        child_runs_started=int(value["child_runs_started"]),
        max_list_skills_calls=int(value["max_list_skills_calls"]),
        list_skills_calls=int(value["list_skills_calls"]),
        list_skills_keywords_seen=set(value["list_skills_keywords_seen"]),
    )


def orchestration_state_to_json(value: OrchestrationState) -> dict[str, Any]:
    return {
        "schema_version": "agent-runtime.v1", "max_child_runs": int(value.max_child_runs),
        "hard_cap": int(value.hard_cap), "child_runs_started": int(value.child_runs_started),
        "max_list_skills_calls": int(value.max_list_skills_calls),
        "list_skills_calls": int(value.list_skills_calls),
        "list_skills_keywords_seen": sorted(value.list_skills_keywords_seen),
    }


def runtime_counters_from_json(value: dict[str, Any]) -> ToolRuntimeCounters:
    _require_exact_state(value, RUNTIME_COUNTER_KEYS, "agent_host_runtime_counters_invalid")
    counter = ToolRuntimeCounters()
    for key in RUNTIME_COUNTER_KEYS - {"schema_version", "last_tc_sig", "tc_repeat_count", "shadow_work_result_digests"}:
        setattr(counter, key, value[key])
    counter._last_tc_sig = value["last_tc_sig"]
    counter._tc_repeat_count = int(value["tc_repeat_count"])
    counter._shadow_work_result_digests = set(value["shadow_work_result_digests"])
    return counter


def runtime_counters_to_json(value: ToolRuntimeCounters) -> dict[str, Any]:
    result = default_runtime_counters()
    for key in RUNTIME_COUNTER_KEYS - {"schema_version", "last_tc_sig", "tc_repeat_count", "shadow_work_result_digests"}:
        result[key] = getattr(value, key)
    result["last_tc_sig"] = value._last_tc_sig
    result["tc_repeat_count"] = int(value._tc_repeat_count)
    result["shadow_work_result_digests"] = sorted(value._shadow_work_result_digests)
    return result


def _write_host_states(
    conn,
    *,
    host: dict[str, Any],
    capability: CapabilityDecisionState,
    orchestration: OrchestrationState,
    counters: ToolRuntimeCounters,
    now: datetime | None = None,
) -> dict[str, Any]:
    capability_json = capability_state_to_json(capability)
    orchestration_json = orchestration_state_to_json(orchestration)
    counters_json = runtime_counters_to_json(counters)
    current_round, capability_hash, orchestration_hash, counters_hash = _validated_states(
        capability_json, orchestration_json, counters_json,
    )
    row = fetch_one(
        conn,
        """UPDATE agent_host_runs
              SET current_round=%s,state_version=state_version+1,
                  capability_state_json=%s::jsonb,capability_state_hash=%s,
                  orchestration_state_json=%s::jsonb,orchestration_state_hash=%s,
                  runtime_counters_json=%s::jsonb,runtime_counters_hash=%s,
                  last_heartbeat_at=%s,updated_at=%s
            WHERE runtime_run_id=%s AND state_version=%s AND state='active'
            RETURNING *""",
        (
            current_round, json.dumps(capability_json, separators=(",", ":")), capability_hash,
            json.dumps(orchestration_json, separators=(",", ":")), orchestration_hash,
            json.dumps(counters_json, separators=(",", ":")), counters_hash,
            _utc(now), _utc(now), host["runtime_run_id"], host["state_version"],
        ),
    )
    if row is None:
        raise AgentHostPolicyError("agent_host_state_version_conflict", status_code=409)
    return row


def reserve_host_tool(
    conn,
    *,
    runtime_run_id: str,
    attempt_id: str,
    tool_name: str,
    args: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Reserve policy counters before a long async tool begins."""

    host = fetch_one(conn, "SELECT * FROM agent_host_runs WHERE runtime_run_id=%s FOR UPDATE", (runtime_run_id,))
    if host is None:
        raise AgentHostPolicyError("agent_host_run_not_found", status_code=404)
    _verify_row_hashes(host)
    if str(host["attempt_id"]) != attempt_id or host["state"] != "active" or int(host["current_round"]) < 1:
        raise AgentHostPolicyError("agent_host_tool_state_invalid", status_code=409)
    capability = capability_state_from_json(dict(host["capability_state_json"]))
    orchestration = orchestration_state_from_json(dict(host["orchestration_state_json"]))
    counters = runtime_counters_from_json(dict(host["runtime_counters_json"]))
    counters.tool_calls_executed += 1
    if tool_name == "list_skills":
        keyword = str(args.get("keyword") or "").strip().lower()
        allowed, _ = orchestration.reserve_list_skills(keyword)
        if not allowed:
            raise AgentHostPolicyError("agent_host_list_skills_budget_exhausted", status_code=409)
    elif tool_name == "run_skill":
        try:
            orchestration.reserve_child_run()
        except ValueError as exc:
            raise AgentHostPolicyError("agent_host_child_run_budget_exhausted", status_code=409) from exc
    return _write_host_states(
        conn, host=host, capability=capability, orchestration=orchestration, counters=counters, now=now,
    )


def persist_host_tool_states(
    conn,
    *,
    runtime_run_id: str,
    attempt_id: str,
    capability: CapabilityDecisionState,
    orchestration: OrchestrationState,
    counters: ToolRuntimeCounters,
    expected_state_version: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    host = fetch_one(conn, "SELECT * FROM agent_host_runs WHERE runtime_run_id=%s FOR UPDATE", (runtime_run_id,))
    if host is None:
        raise AgentHostPolicyError("agent_host_run_not_found", status_code=404)
    _verify_row_hashes(host)
    if str(host["attempt_id"]) != attempt_id or host["state"] != "active":
        raise AgentHostPolicyError("agent_host_tool_state_invalid", status_code=409)
    if (
        int(host["state_version"]) != int(expected_state_version)
        or int(host["current_round"]) != int(capability.current_round)
    ):
        raise AgentHostPolicyError("agent_host_tool_snapshot_stale", status_code=409)
    # The acceptance transaction already reserved these monotonic counters.
    reserved_orchestration = orchestration_state_from_json(dict(host["orchestration_state_json"]))
    orchestration.list_skills_calls = max(orchestration.list_skills_calls, reserved_orchestration.list_skills_calls)
    orchestration.child_runs_started = max(orchestration.child_runs_started, reserved_orchestration.child_runs_started)
    orchestration.list_skills_keywords_seen.update(reserved_orchestration.list_skills_keywords_seen)
    reserved_counters = runtime_counters_from_json(dict(host["runtime_counters_json"]))
    counters.tool_calls_executed = max(counters.tool_calls_executed, reserved_counters.tool_calls_executed)
    return _write_host_states(
        conn, host=host, capability=capability, orchestration=orchestration, counters=counters, now=now,
    )


def create_host_run(
    conn,
    *,
    runtime_run_id: str,
    attempt_id: str,
    capability_state: dict[str, Any],
    orchestration_state: dict[str, Any],
    runtime_counters: dict[str, Any],
    frozen_target: dict[str, Any],
    now: datetime | None = None,
    allow_default_agent: bool = False,
) -> dict[str, Any]:
    if not allow_default_agent:
        raise AgentHostPolicyError("agent_default_host_disabled", status_code=403)
    current_round, capability_hash, orchestration_hash, counters_hash = _validated_states(
        capability_state, orchestration_state, runtime_counters,
    )
    if not isinstance(frozen_target, dict) or not frozen_target:
        raise AgentHostPolicyError("agent_host_frozen_target_invalid")
    binding = fetch_one(
        conn,
        """SELECT run.run_id,run.session_id,run.attempt_id,run.state,
                  session.runtime_profile,session.resource_kind,session.state AS session_state
             FROM agent_run_bindings run
             JOIN agent_session_bindings session ON session.session_id=run.session_id
            WHERE run.run_id=%s FOR UPDATE""",
        (runtime_run_id,),
    )
    if binding is None or (
        binding.get("state") != "active" or binding.get("session_state") != "active"
        or binding.get("runtime_profile") != "default_agent_v1"
        or binding.get("resource_kind") != "chat_session"
        or str(binding.get("attempt_id") or "") != attempt_id
    ):
        raise AgentHostPolicyError("agent_host_binding_invalid", status_code=409)
    target_hash = canonical_sha256(frozen_target)
    row = fetch_one(
        conn,
        """INSERT INTO agent_host_runs (
               runtime_run_id,runtime_session_id,attempt_id,state,state_version,current_round,
               capability_state_json,capability_state_hash,orchestration_state_json,
               orchestration_state_hash,runtime_counters_json,runtime_counters_hash,
               frozen_target_json,frozen_target_hash,last_heartbeat_at,created_at,updated_at
             ) VALUES (%s,%s,%s,'active',0,%s,%s::jsonb,%s,%s::jsonb,%s,%s::jsonb,%s,%s::jsonb,%s,%s,%s,%s)
             ON CONFLICT (runtime_run_id) DO NOTHING RETURNING *""",
        (
            runtime_run_id, binding["session_id"], attempt_id, current_round,
            json.dumps(capability_state, separators=(",", ":")), capability_hash,
            json.dumps(orchestration_state, separators=(",", ":")), orchestration_hash,
            json.dumps(runtime_counters, separators=(",", ":")), counters_hash,
            json.dumps(frozen_target, separators=(",", ":")), target_hash,
            _utc(now), _utc(now), _utc(now),
        ),
    )
    if row is None:
        row = fetch_one(conn, "SELECT * FROM agent_host_runs WHERE runtime_run_id=%s FOR UPDATE", (runtime_run_id,))
        if row is None:
            raise AgentHostPolicyError("agent_host_run_insert_failed", status_code=503)
        _verify_row_hashes(row)
        # Host creation is replayed before every model round.  The state hashes
        # legitimately advance after the first round/tool reservation, so only
        # immutable run identity and the frozen target define an idempotent replay.
        if (
            str(row["attempt_id"]) != attempt_id
            or str(row["runtime_session_id"]) != str(binding["session_id"])
            or str(row["frozen_target_hash"]) != target_hash
        ):
            raise AgentHostPolicyError("agent_host_run_conflict", status_code=409)
    return row


def create_default_host_run_from_binding(
    conn,
    *,
    runtime_run_id: str,
    attempt_id: str,
    now: datetime | None = None,
    allow_default_agent: bool = False,
) -> dict[str, Any]:
    """Derive the initial Host Policy snapshot from Python-owned product rows."""

    from app.services.agent_default_policy import (
        synthetic_default_agent_version_metadata,
        validate_synthetic_default_agent_version_metadata,
    )
    from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs

    row = fetch_one(
        conn,
        """SELECT run.run_id,run.attempt_id,session.resource_id AS chat_session_id,
                  session.subject_user_id,session.department_id,chat.model_name,
                  chat.default_skill_id,turn.dispatch_context_json,
                  message.content AS current_user_message,
                  route.route_binding_id,route.route_fingerprint
             FROM agent_run_bindings run
             JOIN agent_session_bindings session ON session.session_id=run.session_id
             JOIN chat_sessions chat ON chat.session_id=session.resource_id
             JOIN chat_agent_turns turn
               ON turn.chat_session_id=chat.session_id
              AND turn.dispatch_context_json->>'runtime_run_id'=run.run_id
             JOIN chat_messages message ON message.message_id=turn.user_message_id
        LEFT JOIN agent_model_route_bindings route
               ON route.session_id=session.session_id AND route.task_name='default_agent_turn_v1'
              AND route.state='active'
            WHERE run.run_id=%s""",
        (runtime_run_id,),
    )
    if row is None or str(row.get("attempt_id") or "") != attempt_id:
        raise AgentHostPolicyError("agent_host_binding_invalid", status_code=409)
    context = row.get("dispatch_context_json")
    if isinstance(context, str):
        context = json.loads(context)
    if not isinstance(context, dict):
        raise AgentHostPolicyError("agent_host_dispatch_context_invalid", status_code=409)
    from app.services.default_agent_turn_tool_policy import (
        allowed_default_agent_tool_names,
    )

    all_tool_specs = get_default_agent_tool_specs()
    allowed_names = set(allowed_default_agent_tool_names(
        question=str(row.get("current_user_message") or ""),
        dispatch_context=context,
        all_tool_names=[str(item["name"]) for item in all_tool_specs],
    ))
    tool_specs = [item for item in all_tool_specs if str(item.get("name") or "") in allowed_names]
    if not tool_specs:
        raise AgentHostPolicyError("agent_host_turn_tool_policy_empty", status_code=503)
    version_metadata = synthetic_default_agent_version_metadata(tool_specs=tool_specs)
    validate_synthetic_default_agent_version_metadata(
        version_metadata,
        tool_specs=tool_specs,
    )
    frozen_target = {
        "chat_session_id": str(row["chat_session_id"]),
        "subject_user_id": str(row["subject_user_id"]),
        "department_id": str(row["department_id"]),
        "caller_role": str(context.get("caller_role") or "member"),
        "current_user_message": str(row.get("current_user_message") or ""),
        "runtime_file_ids": list(context.get("runtime_file_ids") or []),
        "kb_scope": dict(context.get("kb_scope") or {}),
        "model_name": str(row.get("model_name") or ""),
        "model_route_binding_id": row.get("route_binding_id"),
        "model_route_fingerprint": row.get("route_fingerprint"),
        "tool_specs": tool_specs,
        "default_agent_version_metadata": version_metadata,
    }
    structured = context.get("structured_skill_target")
    if isinstance(structured, dict):
        frozen_target["structured_skill_target"] = dict(structured)
    return create_host_run(
        conn, runtime_run_id=runtime_run_id, attempt_id=attempt_id,
        capability_state=default_capability_state(frozen_target=frozen_target),
        orchestration_state=default_orchestration_state(),
        runtime_counters=default_runtime_counters(), frozen_target=frozen_target,
        now=now, allow_default_agent=allow_default_agent,
    )


def start_host_round(
    conn,
    *,
    runtime_run_id: str,
    attempt_id: str,
    round_number: int,
    request_hash: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    if round_number < 1 or len(request_hash) != 64:
        raise AgentHostPolicyError("agent_host_round_request_invalid")
    host = fetch_one(conn, "SELECT * FROM agent_host_runs WHERE runtime_run_id=%s FOR UPDATE", (runtime_run_id,))
    if host is None:
        raise AgentHostPolicyError("agent_host_run_not_found", status_code=404)
    _verify_row_hashes(host)
    if str(host["attempt_id"]) != attempt_id or host["state"] != "active":
        raise AgentHostPolicyError("agent_host_round_state_invalid", status_code=409)
    existing = fetch_one(
        conn,
        "SELECT * FROM agent_host_rounds WHERE runtime_run_id=%s AND attempt_id=%s AND round=%s",
        (runtime_run_id, attempt_id, round_number),
    )
    if existing is not None:
        if str(existing["request_hash"]) != request_hash:
            raise AgentHostPolicyError("agent_host_round_conflict", status_code=409)
        return dict(existing["response_json"])
    if round_number != int(host["current_round"]) + 1:
        raise AgentHostPolicyError("agent_host_round_out_of_order", status_code=409)
    capability = capability_state_from_json(dict(host["capability_state_json"]))
    capability.set_current_round(round_number)
    capability.deliver_pending_for_round(round_number)
    orchestration = orchestration_state_from_json(dict(host["orchestration_state_json"]))
    counters = runtime_counters_from_json(dict(host["runtime_counters_json"]))
    updated_host = _write_host_states(
        conn,
        host=host,
        capability=capability,
        orchestration=orchestration,
        counters=counters,
        now=now,
    )
    state_version = int(updated_host["state_version"])
    response = {
        "schema_version": "agent-runtime.v1",
        "run_id": runtime_run_id,
        "attempt_id": attempt_id,
        "round": round_number,
        "state_version": state_version,
        "authorized": True,
    }
    fetch_one(
        conn,
        """INSERT INTO agent_host_rounds
               (runtime_run_id,attempt_id,round,request_hash,response_json,state_version,created_at)
             VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING runtime_run_id""",
        (
            runtime_run_id, attempt_id, round_number, request_hash,
            json.dumps(response, separators=(",", ":")), state_version, _utc(now),
        ),
    )
    return response


def block_host_run(conn, *, runtime_run_id: str, error_code: str, now: datetime | None = None) -> None:
    fetch_one(
        conn,
        """UPDATE agent_host_runs SET state='lifecycle_blocked',state_version=state_version+1,
                  updated_at=%s,last_heartbeat_at=%s
             WHERE runtime_run_id=%s AND state <> 'terminal' RETURNING runtime_run_id""",
        (_utc(now), _utc(now), runtime_run_id),
    )
