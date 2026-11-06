"""Durable Python host-policy substrate for the hidden Default Agent runtime.

This module deliberately owns authorization state only.  It never stores a
pending model action or decides whether the Pi loop should continue.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any

from app.core.database import fetch_one
from app.services.agent_material_prepare_policy import DISCOVERY_TOOLS, discovery_only
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.tool_runtime.capability_decision_state import CapabilityDecisionState
from app.services.tool_runtime.sandbox_dispatch_context import OrchestrationState, ToolRuntimeCounters


CAPABILITY_STATE_KEYS = frozenset({
    "schema_version", "enabled", "phase", "current_round", "pending_round",
    "delivered_round", "pending_candidates", "delivered_candidates", "frozen_target",
    "terminal", "terminal_reason", "decision_path_committed", "capability_executed",
    "capability_outcome", "first_child_skill_id", "capability_retryable",
    "capability_failure_code", "unavailable_matches_seen",
    "native_path_user_selected",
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

COMPOSABLE_PARENT_RUNTIME_CONTRACT_VERSION = "default-agent-composable-parent/v1"
# One parent turn may legitimately contain one 16-round QFO task, one Skill
# lifecycle, and a final ordinary continuation. Three such bounded phases fit
# under 48 model attempts while the observed 253-round failure is stopped far
# before provider/message capacity becomes the de-facto circuit breaker.
COMPOSABLE_PARENT_MAX_MODEL_ATTEMPTS = 48
COMPOSABLE_PARENT_MAX_SINGLE_MODEL_INPUT_BYTES = 192_000


def composable_parent_runtime_contract(capacity=None) -> dict[str, Any]:
    value = {
        "schema_version": COMPOSABLE_PARENT_RUNTIME_CONTRACT_VERSION,
        "max_model_attempts": COMPOSABLE_PARENT_MAX_MODEL_ATTEMPTS,
        "max_single_model_input_bytes": COMPOSABLE_PARENT_MAX_SINGLE_MODEL_INPUT_BYTES,
        "cumulative_model_input_limit_enabled": False,
    }
    if capacity and capacity['capacity_source'] != 'unknown':
        value.update(schema_version='default-agent-composable-parent/v2', model_capacity=capacity,
            max_single_model_input_bytes=capacity['S']*8)
    return value


def _composable_parent_limits(frozen: dict[str, Any]) -> dict[str, Any]:
    value = frozen.get("composable_parent_runtime_contract")
    if value is None:
        # Active runs created before v1 keep their identity but receive the safe
        # finite parent bound. Historical receipts are never rewritten.
        return composable_parent_runtime_contract()
    expected = composable_parent_runtime_contract(value.get('model_capacity') if isinstance(value, dict) else None)
    if value != expected:
        raise AgentHostPolicyError(
            "agent_composable_parent_runtime_contract_invalid", status_code=409
        )
    return dict(expected)


class AgentHostPolicyError(ValueError):
    def __init__(self, code: str, *, status_code: int = 422, limit_hit=None) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.limit_hit = limit_hit


def _limit_error(raw, *, code, key, maximum, used, attempted, unit, run_id):
    from app.services.runtime_limit_visibility import safe_hit as hit
    entry = hit(code, limit_key=key, effective_value=maximum, used=used,
        attempted=attempted, unit=unit, measurement='actual', source='frozen',
        owner=dict(run_id=run_id), effect='incomplete', unfinished=[dict(kind='unsubmitted',
            known=False, unknown_reason='remaining_chat_scope_not_enumerated')])
    entry['raw_codes'].append(raw)
    return AgentHostPolicyError(raw, status_code=409, limit_hit=entry)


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
    # Legacy rows may omit only this flag; retain their original JSON for hash verification.
    _require_exact_state(
        {"native_path_user_selected": False, **capability_state},
        CAPABILITY_STATE_KEYS, "agent_host_capability_state_invalid",
    )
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
        "native_path_user_selected": target.get("capability_native_opt_out") is True,
    }


def initial_selected_skill_call(conn, host: dict[str, Any]) -> dict[str, Any] | None:
    """Project the frozen selection into the existing governed run_skill dispatch.

    No model receipt or round is invented. The persisted invocation is the replay
    boundary; Node resumes its ordinary durable tool procedure after acceptance.
    """
    if host["state"] != "active" or int(host["current_round"]) != 0:
        return None
    frozen = dict(host["frozen_target_json"])
    if frozen.get('composer_skill_mode') == 'prepare':
        return None
    capability = capability_state_from_json(dict(host["capability_state_json"]))
    args = capability.selected_execution_args(
        str(frozen.get("execution_request") or frozen.get("current_user_message") or ""),
        frozen.get("selected_content_source"),
    )
    if args is None:
        return None
    prior = fetch_one(conn,
        "SELECT invocation_id FROM domain_tool_invocations WHERE run_id=%s AND attempt_id=%s LIMIT 1",
        (host["runtime_run_id"], host["attempt_id"]))
    if prior is not None:
        return None
    spec = next(item for item in frozen["tool_specs"] if item["name"] == "run_skill")
    return {"id": "host-selected-skill:" + str(host["runtime_run_id"]),
            "name": "run_skill", "arguments": args, "timeout_ms": spec["timeout_ms"]}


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
    value = {"native_path_user_selected": False, **value}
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
        "native_path_user_selected": bool(value.native_path_user_selected),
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
    if str(host["attempt_id"]) != attempt_id or host["state"] != "active":
        raise AgentHostPolicyError("agent_host_tool_state_invalid", status_code=409)
    frozen = dict(host.get("frozen_target_json") or {})
    if discovery_only(frozen) and tool_name not in DISCOVERY_TOOLS:
        raise AgentHostPolicyError('material_prepare_tool_forbidden', status_code=403)
    # A preparation turn can discover/confirm, never reserve or dispatch a child,
    # including a stale default/requested/ordinal target at round zero.
    if frozen.get('composer_skill_mode') == 'prepare' and tool_name == 'run_skill':
        raise AgentHostPolicyError('skill_materials_required', status_code=409)
    if int(host["current_round"]) < 1:
        initial = initial_selected_skill_call(conn, host)
        if initial is None or tool_name != initial["name"] or args != initial["arguments"]:
            raise AgentHostPolicyError("agent_host_tool_state_invalid", status_code=409)
    capability = capability_state_from_json(dict(host["capability_state_json"]))
    orchestration = orchestration_state_from_json(dict(host["orchestration_state_json"]))
    counters = runtime_counters_from_json(dict(host["runtime_counters_json"]))
    if frozen.get("controlled_publication_contract") is not None:
        from app.services.agent_controlled_excerpt_contract_service import (
            CONTROLLED_TOOL_NAME,
            controlled_contract_limits,
        )

        if tool_name != CONTROLLED_TOOL_NAME:
            raise AgentHostPolicyError(
                "agent_controlled_publication_tool_forbidden", status_code=403
            )
        prior = fetch_one(
            conn,
            """SELECT COUNT(*) AS count FROM domain_tool_invocations
                WHERE run_id=%s AND attempt_id=%s AND tool_name=%s""",
            (runtime_run_id, attempt_id, CONTROLLED_TOOL_NAME),
        )
        limits = controlled_contract_limits(
            dict(frozen["controlled_publication_contract"]).get("contract_version")
        )
        if int((prior or {}).get("count") or 0) >= limits["max_tool_actions"]:
            raise AgentHostPolicyError(
                "agent_controlled_publication_tool_budget_exhausted", status_code=409
            )
    counters.tool_calls_executed += 1
    if tool_name == "list_skills" and not capability.native_path_user_selected:
        keyword = str(args.get("keyword") or "").strip().lower()
        allowed, _ = orchestration.reserve_list_skills(keyword)
        if not allowed:
            raise AgentHostPolicyError("agent_host_list_skills_budget_exhausted", status_code=409)
    elif tool_name == "run_skill" and not capability.native_path_user_selected:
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

    # The first call freezes the complete target in agent_host_runs.  Every
    # later call is an idempotent replay before another model round; it must
    # use that persisted snapshot rather than rebuilding it from live session
    # or knowledge-base rows.  Those rows may legitimately change while a
    # turn is running, but such changes must not silently change the contract
    # of an already-started run.
    existing = fetch_one(
        conn,
        "SELECT frozen_target_json FROM agent_host_runs WHERE runtime_run_id=%s FOR UPDATE",
        (runtime_run_id,),
    )
    if existing is not None:
        frozen_target = existing.get("frozen_target_json")
        if isinstance(frozen_target, str):
            try:
                frozen_target = json.loads(frozen_target)
            except json.JSONDecodeError as exc:
                raise AgentHostPolicyError(
                    "agent_host_frozen_target_invalid", status_code=409
                ) from exc
        if not isinstance(frozen_target, dict) or not frozen_target:
            raise AgentHostPolicyError("agent_host_frozen_target_invalid", status_code=409)
        return create_host_run(
            conn,
            runtime_run_id=runtime_run_id,
            attempt_id=attempt_id,
            capability_state=default_capability_state(frozen_target=frozen_target),
            orchestration_state=default_orchestration_state(),
            runtime_counters=default_runtime_counters(),
            frozen_target=frozen_target,
            now=now,
            allow_default_agent=allow_default_agent,
        )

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
                  route.route_binding_id,route.route_fingerprint,model.model_capacity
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
        LEFT JOIN llm_model_registry model ON model.model_id=route.model_id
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
    from app.services.agent_controlled_excerpt_contract_service import (
        build_composable_qfo_contract,
        composable_qfo_runtime_available,
        controlled_system_prompt_for_contract,
        load_controlled_publication_contract,
    )

    frozen_contract = context.get("controlled_publication_contract")
    persisted_contract = load_controlled_publication_contract(
        conn,
        chat_session_id=str(row["chat_session_id"]),
        actor_user_id=str(row["subject_user_id"]),
        lock=True,
    )
    if (frozen_contract is None) != (persisted_contract is None) or (
        frozen_contract is not None and frozen_contract != persisted_contract
    ):
        raise AgentHostPolicyError(
            "agent_controlled_publication_contract_drift", status_code=409
        )
    from app.services.document_composable_chat_service import validate_dispatch_binding
    try:
        pinned_document = validate_dispatch_binding(conn, session_id=str(row["chat_session_id"]), dispatch=context)
    except ValueError as exc:
        raise AgentHostPolicyError(str(exc), status_code=409) from exc
    composable_qfo = persisted_contract is None and not discovery_only(context) and composable_qfo_runtime_available()
    tool_specs = get_default_agent_tool_specs(
        controlled_contract=(
            dict(persisted_contract) if isinstance(persisted_contract, dict) else None
        ),
        composable_qfo=composable_qfo,
        fixed_document=pinned_document is not None,
        material_prepare=discovery_only(context),
    )
    from types import SimpleNamespace
    from app.services.runtime_limits import capacity_limits
    model_capacity = capacity_limits(SimpleNamespace(model_capacity=row.get('model_capacity')))
    frozen_target = {
        'model_capacity': model_capacity,
        'composer_skill_mode': context.get('composer_skill_mode'),
        'composer_intent': context.get('composer_intent'),
        "chat_session_id": str(row["chat_session_id"]),
        "subject_user_id": str(row["subject_user_id"]),
        "department_id": str(row["department_id"]),
        "caller_role": str(context.get("caller_role") or "member"),
        "current_user_message": str(row.get("current_user_message") or ""),
        "execution_request": str(
            context.get("execution_request") or row.get("current_user_message") or ""
        ),
        "content_work_context": (
            dict(context["content_work_context"])
            if isinstance(context.get("content_work_context"), dict)
            else None
        ),
        "selected_content_source": (
            dict(context["selected_content_source"])
            if isinstance(context.get("selected_content_source"), dict)
            else None
        ),
        "runtime_file_ids": list(context.get("runtime_file_ids") or []),
        "capability_native_opt_out": context.get("capability_native_opt_out") is True,
        "kb_scope": dict(context.get("kb_scope") or {}),
        "model_name": str(row.get("model_name") or ""),
        "model_route_binding_id": row.get("route_binding_id"),
        "model_route_fingerprint": row.get("route_fingerprint"),
        "tool_specs": tool_specs,
    }
    if persisted_contract is not None and not discovery_only(context):
        controlled_prompt = controlled_system_prompt_for_contract(persisted_contract)
        frozen_target["controlled_publication_contract"] = dict(persisted_contract)
        frozen_target["controlled_publication_contract_hash"] = canonical_sha256(
            persisted_contract
        )
        frozen_target["controlled_system_prompt_sha256"] = hashlib.sha256(
            controlled_prompt.encode("utf-8")
        ).hexdigest()
        if context.get("controlled_output_mode") is not None:
            frozen_target["controlled_output_mode"] = str(
                context["controlled_output_mode"]
            )
    elif composable_qfo:
        composable_contract = build_composable_qfo_contract(
            conn,
            chat_session_id=str(row["chat_session_id"]),
            actor_user_id=str(row["subject_user_id"]),
            is_admin=str(context.get("caller_role") or "").lower() == "admin",
            kb_scope=(
                dict(context["kb_scope"])
                if isinstance(context.get("kb_scope"), dict)
                else None
            ),
            pinned_document_context=pinned_document,
            user_request=frozen_target["execution_request"],
            include_supplemental_sources=True,
        )
        frozen_target["composable_qfo_enabled"] = True
        frozen_target["composable_parent_runtime_contract"] = (
            composable_parent_runtime_contract(model_capacity)
        )
        if composable_contract is not None:
            frozen_target["composable_qfo_contract"] = composable_contract
            from app.services.agent_composable_parent_boundary_service import CURRENT_VERSION as PARENT_BOUNDARY_VERSION
            frozen_target["composable_parent_boundary_version"] = PARENT_BOUNDARY_VERSION
            frozen_target["composable_qfo_contract_hash"] = canonical_sha256(
                composable_contract
            )
    from app.services.chat_source_continuation_policy import KEY, selection
    continuation_selection = selection(context)
    if continuation_selection is not None:
        frozen_target[KEY] = continuation_selection

    from app.services.source_read_lifecycle_service import KEY as READ_KEY, selected as read_selected
    if read_selected(context):
        frozen_target[READ_KEY] = context[READ_KEY]

    structured = context.get("structured_skill_target")
    if isinstance(structured, dict):
        frozen_target["structured_skill_target"] = dict(structured)
        child_version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s AND skill_id=%s',
            (structured.get('skill_version_id'), structured.get('skill_id')))
        if child_version:
            from app.services.runtime_limits import freeze_version
            from app.services.patient_record_publish_service import has_encounter_input
            child_budget = freeze_version(conn, dict(child_version), record=has_encounter_input(child_version))
            from app.core.database import loads_json
            definition=loads_json(child_version.get('compiled_dsl_json'),{}) or {}
            if definition.get('format')=='general_workflow_v2':
                from app.services.general_workflow_v2_service import prepare_workflow_v2_run
                from app.services.runtime_limits import freeze_workflow_limits, workflow_tool_budget
                definition,manifest,_=prepare_workflow_v2_run(conn,parent_skill_id=str(child_version['skill_id']),
                    workflow_definition=definition,user_id=str(row['subject_user_id']),
                    is_admin=str(context.get('caller_role') or '').lower()=='admin',
                    skill_version_id=str(child_version['skill_version_id']),
                    version_is_published=bool(child_version.get('is_published')))
                child_budget=workflow_tool_budget(child_budget,freeze_workflow_limits(conn,definition,manifest))
            frozen_target['skill_runtime_limits'] = {str(child_version['skill_version_id']):child_budget}
            for spec in tool_specs:
                if spec['name']=='run_skill':
                    spec['timeout_ms']=(child_budget['item_seconds']+120)*1000
    # The selected child's timeout is part of the frozen tool specification.
    # Compute policy identity only after every specification change is frozen.
    version_metadata = synthetic_default_agent_version_metadata(tool_specs=tool_specs)
    validate_synthetic_default_agent_version_metadata(version_metadata, tool_specs=tool_specs)
    frozen_target["default_agent_version_metadata"] = version_metadata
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
    payload_hash: str | None = None,
    input_bytes: int | None = None,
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
    frozen = dict(host.get("frozen_target_json") or {})
    controlled_contract = frozen.get("controlled_publication_contract")
    composable_contract = frozen.get("composable_qfo_contract")
    measured_contract = (
        controlled_contract
        if isinstance(controlled_contract, dict)
        else composable_contract
        if isinstance(composable_contract, dict)
        else None
    )
    cumulative_input_bytes: int | None = None
    if measured_contract is not None:
        from app.services.agent_controlled_excerpt_contract_service import (
            controlled_contract_limits,
        )

        limits = controlled_contract_limits(
            measured_contract.get("contract_version")
        )
        parent_limits = (
            _composable_parent_limits(frozen)
            if controlled_contract is None and isinstance(composable_contract, dict)
            else None
        )
        max_model_attempts = (
            int(parent_limits["max_model_attempts"])
            if parent_limits is not None
            else int(limits["max_model_rounds"])
        )
        if round_number > max_model_attempts:
            raise _limit_error(
                (
                    "agent_composable_parent_model_attempts_exhausted"
                    if parent_limits is not None
                    else "agent_controlled_publication_model_budget_exhausted"
                ),
                code='model_attempt_cap' if parent_limits is not None else 'max_rounds', key='parent.max_model_attempts' if parent_limits is not None else 'local.max_model_rounds',
                maximum=max_model_attempts, used=int(host['current_round']), attempted=round_number,
                unit='calls', run_id=runtime_run_id,
            )
        if (
            not isinstance(payload_hash, str)
            or len(payload_hash) != 64
            or not isinstance(input_bytes, int)
            or isinstance(input_bytes, bool)
            or input_bytes < 1
        ):
            raise AgentHostPolicyError(
                "agent_controlled_publication_model_input_invalid", status_code=422
            )
        totals = fetch_one(
            conn,
            """SELECT COALESCE(SUM((response_json->>'input_bytes')::BIGINT),0) AS total
                 FROM agent_host_rounds
                WHERE runtime_run_id=%s AND attempt_id=%s AND round<%s""",
            (runtime_run_id, attempt_id, round_number),
        )
        cumulative_input_bytes = int((totals or {}).get("total") or 0) + input_bytes
        max_single_input = (
            int(parent_limits["max_single_model_input_bytes"])
            if parent_limits is not None
            else int(
                limits.get(
                    "max_single_model_input_bytes",
                    limits["max_cumulative_model_input_bytes"],
                )
            )
        )
        if input_bytes > max_single_input:
            raise _limit_error(
                (
                    "agent_composable_parent_single_model_input_exhausted"
                    if parent_limits is not None
                    else "agent_controlled_publication_single_model_input_exhausted"
                ),
                code='input_cap', key='parent.max_single_model_input_bytes' if parent_limits is not None else 'local.max_single_model_input_bytes',
                maximum=max_single_input, used=None, attempted=input_bytes,
                unit='utf8_bytes', run_id=runtime_run_id,
            )
        if (
            controlled_contract is not None
            and limits.get("cumulative_model_input_limit_enabled", True) is not False
            and cumulative_input_bytes > limits["max_cumulative_model_input_bytes"]
        ):
            raise _limit_error(
                "agent_controlled_publication_model_input_budget_exhausted",
                code='cumulative_input_cap', key='local.max_cumulative_model_input_bytes',
                maximum=limits['max_cumulative_model_input_bytes'], used=cumulative_input_bytes-input_bytes,
                attempted=input_bytes, unit='utf8_bytes', run_id=runtime_run_id,
            )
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
    from app.services.agent_controlled_excerpt_tool_service import (
        AgentControlledExcerptToolError, assert_composable_local_model_round,
    )
    try:
        assert_composable_local_model_round(
            conn, run_id=runtime_run_id, attempt_id=attempt_id,
            frozen_target=frozen, next_round=round_number,
        )
    except AgentControlledExcerptToolError as exc:
        raise AgentHostPolicyError(exc.code, status_code=exc.status_code) from exc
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
        **(
            {}
            if cumulative_input_bytes is None
            else {
                "payload_hash": payload_hash,
                "input_bytes": input_bytes,
                "cumulative_input_bytes": cumulative_input_bytes,
            }
        ),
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
