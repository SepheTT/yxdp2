"""Execution owner for accepted ``default_agent_v1`` domain-tool jobs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any, Callable

from app.core.config import get_settings
from app.core.database import fetch_one, get_conn, loads_json
from app.services.agent_runtime_contracts import canonical_sha256, validate_contract
from app.services.agent_runtime_phase6_host_service import (
    capability_state_from_json,
    orchestration_state_from_json,
    persist_host_tool_states,
    runtime_counters_from_json,
)
from app.services.agent_tool_gateway_service import get_tool_receipt, write_tool_receipt
from app.services.deep_agent_tool_runtime_service import (
    LazySandboxSessionManager,
    build_tool_runtime_tool_set,
)
from app.services.default_agent_chat_service import DEFAULT_AGENT_POLICY
from app.services.default_agent_constants import DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


class AgentDefaultToolExecutionError(ValueError):
    def __init__(self, code: str, *, status_code: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _load_job(conn, invocation_id: str, *, lock: bool) -> dict[str, Any] | None:
    suffix = " FOR UPDATE OF job" if lock else ""
    return fetch_one(
        conn,
        f"""SELECT job.*,invocation.*,run.session_id,
                   run.attempt_id AS binding_attempt_id,host.attempt_id AS host_attempt_id,
                   session.subject_user_id,session.department_id,session.resource_id,
                   session.runtime_profile,host.capability_state_json,
                   host.orchestration_state_json,host.runtime_counters_json,
                   host.frozen_target_json,host.sandbox_workspace_ref,host.state AS host_state
              FROM domain_tool_jobs job
              JOIN domain_tool_invocations invocation ON invocation.invocation_id=job.invocation_id
              JOIN agent_run_bindings run ON run.run_id=invocation.run_id
              JOIN agent_session_bindings session ON session.session_id=run.session_id
              JOIN agent_host_runs host ON host.runtime_run_id=run.run_id
             WHERE job.invocation_id=%s{suffix}""",
        (invocation_id,),
    )


def claim_agent_runtime_tool_job(
    conn,
    *,
    invocation_id: str,
    worker_id: str,
    now: datetime | None = None,
    lease_seconds: int = 60,
) -> dict[str, Any] | None:
    row = _load_job(conn, invocation_id, lock=True)
    if row is None:
        raise AgentDefaultToolExecutionError("agent_tool_invocation_not_found", status_code=404)
    receipt = get_tool_receipt(
        conn, invocation_id=invocation_id, run_id=str(row["run_id"]), attempt_id=str(row["attempt_id"]),
        allow_default_agent=True,
    )
    if receipt is not None:
        fetch_one(
            conn,
            """UPDATE domain_tool_jobs SET state='terminal',terminal_at=COALESCE(terminal_at,%s),
                      lease_owner_id=NULL,lease_expires_at=NULL,updated_at=%s
                 WHERE invocation_id=%s RETURNING invocation_id""",
            (_utc(now), _utc(now), invocation_id),
        )
        return None
    if row["state"] in {"terminal", "suspended_manual"}:
        if row["state"] == "terminal":
            fetch_one(
                conn,
                """UPDATE domain_tool_jobs SET state='suspended_manual',
                          terminal_at=COALESCE(terminal_at,%s),error_code='agent_tool_terminal_without_receipt',
                          updated_at=%s WHERE invocation_id=%s RETURNING invocation_id""",
                (_utc(now), _utc(now), invocation_id),
            )
        return None
    if (
        str(row.get("attempt_id") or "") != str(row.get("binding_attempt_id") or "")
        or str(row.get("attempt_id") or "") != str(row.get("host_attempt_id") or "")
    ):
        _suspend_job_and_block_host(
            conn, row=row, invocation_id=invocation_id,
            error_code="agent_tool_stale_attempt", now=now,
        )
        return None
    if row["state"] == "running" and row.get("lease_expires_at") and _utc(row["lease_expires_at"]) > _utc(now):
        return None
    if str(row.get("tool_name") or "") == "run_skill" and row.get("started_at") is not None:
        child = fetch_one(
            conn,
            """SELECT run_id,status FROM general_runs
                 WHERE COALESCE(options_json,'{}')::jsonb ->> 'parent_agent_invocation_id' = %s
                 ORDER BY created_at LIMIT 2""",
            (invocation_id,),
        )
        if child is not None:
            _suspend_job_and_block_host(
                conn, row=row, invocation_id=invocation_id,
                error_code="agent_run_skill_child_without_receipt", now=now,
            )
            return None
    if row.get("cancel_requested_at") is not None:
        if row.get("started_at") is not None:
            _suspend_job_and_block_host(
                conn, row=row, invocation_id=invocation_id,
                error_code="agent_tool_cancelled_after_start_unknown_effect", now=now,
            )
            return None
        write_tool_receipt(
            conn, invocation=row, status="cancelled", effect_committed=False,
            termination_eligible=False, error_code="agent_tool_cancelled_before_start",
            error_message_safe="tool was cancelled before execution", now=now,
        )
        fetch_one(
            conn,
            """UPDATE domain_tool_jobs SET state='terminal',terminal_at=%s,
                      lease_owner_id=NULL,lease_expires_at=NULL,updated_at=%s
                 WHERE invocation_id=%s RETURNING invocation_id""",
            (_utc(now), _utc(now), invocation_id),
        )
        return None
    if row.get("started_at") is not None and str(row.get("replay_policy") or "") == "never":
        _suspend_job_and_block_host(
            conn, row=row, invocation_id=invocation_id,
            error_code="agent_tool_unknown_effect", now=now,
        )
        return None
    current = _utc(now)
    remaining_seconds = max(0, int((_utc(row["deadline_at"]) - current).total_seconds()) + 1)
    effective_lease_seconds = max(lease_seconds, remaining_seconds + 30)
    claimed = fetch_one(
        conn,
        """UPDATE domain_tool_jobs SET state='running',lease_owner_id=%s,
                  lease_expires_at=%s,started_at=COALESCE(started_at,%s),updated_at=%s
             WHERE invocation_id=%s RETURNING invocation_id""",
        (worker_id, current + timedelta(seconds=effective_lease_seconds), current, current, invocation_id),
    )
    return row if claimed is not None else None


def _suspend_job_and_block_host(
    conn,
    *,
    row: dict[str, Any],
    invocation_id: str,
    error_code: str,
    now: datetime | None,
) -> None:
    fetch_one(
        conn,
        """UPDATE domain_tool_jobs SET state='suspended_manual',
                  terminal_at=COALESCE(terminal_at,%s),error_code=%s,
                  lease_owner_id=NULL,lease_expires_at=NULL,updated_at=%s
             WHERE invocation_id=%s RETURNING invocation_id""",
        (_utc(now), error_code, _utc(now), invocation_id),
    )
    fetch_one(
        conn,
        """UPDATE agent_host_runs SET state='lifecycle_blocked',
                  state_version=state_version+1,updated_at=%s,last_heartbeat_at=%s
             WHERE runtime_run_id=%s AND state NOT IN ('terminal','lifecycle_blocked')
             RETURNING runtime_run_id""",
        (_utc(now), _utc(now), row["run_id"]),
    )


def _version_meta(conn) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """SELECT skill.skill_name,version.*
             FROM skills skill JOIN skill_versions version ON version.skill_id=skill.skill_id
            WHERE version.skill_id=%s AND version.skill_version_id=%s
              AND version.is_published=1 AND version.runtime_adapter='default_chat_agent'""",
        (DEFAULT_AGENT_SKILL_ID, DEFAULT_AGENT_VERSION_ID),
    )
    if row is None:
        raise AgentDefaultToolExecutionError("agent_default_skill_substrate_missing", status_code=503)
    value = dict(row)
    for key in ("agent_policy_json", "tool_runtime_tools_json", "skill_config_json"):
        value[key] = loads_json(value.get(key), {})
    return value


def _workspace(run_id: str) -> tuple[str, Path, Path]:
    workspace_id = canonical_sha256({"runtime_run_id": run_id})[:32]
    root = Path(get_settings().storage_root) / "agent-runtime-workspaces" / workspace_id
    input_dir = root / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    (root / "work").mkdir(parents=True, exist_ok=True)
    (root / "output").mkdir(parents=True, exist_ok=True)
    return f"workspace:{workspace_id}", root, input_dir


def _dispatch(invocation: dict[str, Any]) -> tuple[dict[str, Any], SandboxDispatchContext]:
    frozen = dict(invocation.get("frozen_target_json") or {})
    frozen_specs = {
        str(item.get("name")): item
        for item in frozen.get("tool_specs") or []
        if isinstance(item, dict) and item.get("owner") == "python" and item.get("name")
    }
    if str(invocation["tool_name"]) not in frozen_specs:
        raise AgentDefaultToolExecutionError("agent_host_tool_spec_not_frozen", status_code=409)
    network_tools_enabled = "web_search" in frozen_specs
    capability = capability_state_from_json(dict(invocation["capability_state_json"]))
    orchestration = orchestration_state_from_json(dict(invocation["orchestration_state_json"]))
    counters = runtime_counters_from_json(dict(invocation["runtime_counters_json"]))
    with get_conn() as conn:
        version = _version_meta(conn)
        workspace_ref, workspace_root, input_dir = _workspace(str(invocation["run_id"]))
        manager = LazySandboxSessionManager(
            image=str(DEFAULT_AGENT_POLICY.get("sandbox_image") or "skill-runtime:latest"),
            input_dir=input_dir,
            skill_dir=str(version.get("bundle_root_path") or "") or None,
            timeout=max(1, int(get_settings().sandbox_timeout_seconds)),
            network_disabled=True,
            emit=lambda *args, **kwargs: None,
            run_id=str(invocation["run_id"]),
            workspace_dir=str(workspace_root),
        )
        run_ctx = RunToolContext.from_run(
            run_id=str(invocation["run_id"]), user_id=str(invocation["subject_user_id"]),
            role=str(frozen.get("caller_role") or "member"),
            department_id=str(invocation.get("department_id") or "") or None,
            kb_scope=frozen.get("kb_scope") if isinstance(frozen.get("kb_scope"), dict) else None,
            audit_source_context={
                "_source": "pi_default_agent_v1",
                "parent_agent_invocation_id": str(invocation["invocation_id"]),
                "chat_session_id": str(invocation["resource_id"]),
                "current_user_message": str(frozen.get("current_user_message") or ""),
                "runtime_file_ids": list(frozen.get("runtime_file_ids") or []),
                **({"structured_skill_target": frozen["structured_skill_target"]}
                   if isinstance(frozen.get("structured_skill_target"), dict) else {}),
            },
            model_override=str(frozen.get("model_name") or "") or None,
        )
        dispatch_ctx = SandboxDispatchContext(
            session=None, warnings=[], trace_steps=[], emit=lambda *args, **kwargs: None,
            strategy={}, version_meta=version, agent_policy=dict(DEFAULT_AGENT_POLICY),
            host_conn=conn, network_tools_enabled=network_tools_enabled,
            counters=counters, orchestration_state=orchestration,
            capability_decision_state=capability, sandbox_manager=manager,
            pre_reserved_tools={str(invocation["tool_name"])},
        )
        setattr(dispatch_ctx, "run_id", str(invocation["run_id"]))
        tool_set = build_tool_runtime_tool_set(
            run_ctx=run_ctx, dispatch_ctx=dispatch_ctx, task_tools_enabled=False,
            orchestration_tools_enabled=True,
            network_tools_enabled=network_tools_enabled,
        )
        if isinstance(dispatch_ctx.evidence_ledger, EvidenceTokenLedger):
            prior = fetch_one(
                conn,
                "SELECT COALESCE(MAX(sequence),0) AS max_sequence FROM agent_host_evidence_tokens WHERE runtime_run_id=%s",
                (invocation["run_id"],),
            )
            dispatch_ctx.evidence_ledger.restore_sequence(int((prior or {}).get("max_sequence") or 0))
        with manager:
            result = tool_set.dispatch(str(invocation["tool_name"]), dict(invocation.get("args_json") or {}))
        conn.rollback()
    payload = dict(result.payload)
    payload.setdefault("sandbox_workspace_ref", workspace_ref)
    return payload, dispatch_ctx


def _artifact_refs(payload: dict[str, Any]) -> list[str]:
    refs: list[str] = []
    for key in ("artifact_id", "preview_id"):
        value = str(payload.get(key) or "").strip()
        if value:
            refs.append(value)
    for key in ("artifacts", "artifact_metas"):
        for item in payload.get(key) or []:
            if isinstance(item, dict):
                value = str(item.get("artifact_id") or item.get("path") or "").strip()
                if value:
                    refs.append(value)
    return sorted(set(refs))


def _normalize_result(tool_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    result = dict(payload)
    terminal_reason = str(result.get("terminal_reason") or "")
    if result.get("terminal") is True:
        result["control"] = "request_user_selection" if terminal_reason in {
            "selection_required", "entry_shell_required",
        } else "terminate"
    else:
        result["control"] = "continue"
    if tool_name == "run_skill" and str(result.get("status") or "") == "success":
        facts = result.get("grounded_fact_sets")
        facts = list(facts) if isinstance(facts, list) else []
        result["grounded_fact_sets"] = facts
        result["grounded_fact_sets_complete"] = True
        result["grounded_fact_sets_hash"] = canonical_sha256(facts)
        validate_contract("run-skill-result.schema.json", result)
    return result


def _attach_finalizer_facts(
    result: dict[str, Any], dispatch_ctx: SandboxDispatchContext | None,
) -> tuple[dict[str, Any], list[str]]:
    if dispatch_ctx is None:
        return result, []
    ledger = dispatch_ctx.evidence_ledger
    evidence_refs = [
        str(token["token_id"])
        for _, token in (ledger.canonical_items() if isinstance(ledger, EvidenceTokenLedger) else [])
    ]
    registry = dispatch_ctx.knowledge_receipt_registry
    source_receipts = [receipt.to_public() for receipt in registry.receipts] if registry is not None else []
    result["_host_finalizer"] = {
        "kb_search_audit": list(dispatch_ctx.kb_search_audit),
        "knowledge_scope": str(getattr(registry, "scope", "") or ""),
        "source_receipts": source_receipts,
    }
    return result, evidence_refs


def execute_agent_runtime_tool_job_sync(
    invocation_id: str,
    *,
    worker_id: str,
    dispatcher: Callable[[dict[str, Any]], tuple[dict[str, Any], SandboxDispatchContext]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    with get_conn() as conn:
        claimed = claim_agent_runtime_tool_job(
            conn, invocation_id=invocation_id, worker_id=worker_id, now=now,
        )
        conn.commit()
    if claimed is None:
        return {"invocation_id": invocation_id, "claimed": False}
    if _utc(claimed["deadline_at"]) <= _utc(now):
        payload, dispatch_ctx = ({"ok": False, "error": "agent_tool_deadline_expired"}, None)
        dispatch_raised = False
    else:
        try:
            payload, dispatch_ctx = (dispatcher or _dispatch)(claimed)
            dispatch_raised = False
        except Exception as exc:  # noqa: BLE001
            payload, dispatch_ctx = ({"ok": False, "error": type(exc).__name__}, None)
            dispatch_raised = True
    result, receipt_evidence_refs = _attach_finalizer_facts(
        _normalize_result(str(claimed["tool_name"]), payload), dispatch_ctx,
    )
    failed_statuses = {"error", "failed", "blocked", "cancelled"}
    succeeded = (
        result.get("ok") is not False
        and not str(result.get("error") or "")
        and str(result.get("status") or "").lower() not in failed_statuses
    )
    with get_conn() as conn:
        current = _load_job(conn, invocation_id, lock=True)
        if current is None:
            raise AgentDefaultToolExecutionError("agent_tool_invocation_not_found", status_code=404)
        existing = get_tool_receipt(
            conn, invocation_id=invocation_id, run_id=str(current["run_id"]),
            attempt_id=str(current["attempt_id"]),
            allow_default_agent=True,
        )
        if existing is not None:
            conn.commit()
            return existing
        if (
            str(current.get("attempt_id") or "") != str(current.get("binding_attempt_id") or "")
            or str(current.get("attempt_id") or "") != str(current.get("host_attempt_id") or "")
        ):
            _suspend_job_and_block_host(
                conn, row=current, invocation_id=invocation_id,
                error_code="agent_tool_stale_attempt", now=now,
            )
            conn.commit()
            return {"invocation_id": invocation_id, "claimed": False, "result_discarded": True}
        if current.get("state") == "suspended_manual" or (
            current.get("state") == "running"
            and str(current.get("lease_owner_id") or "") != worker_id
        ):
            conn.commit()
            return {"invocation_id": invocation_id, "claimed": False, "result_discarded": True}
        if dispatch_raised and str(current.get("replay_policy") or "") == "never":
            _suspend_job_and_block_host(
                conn, row=current, invocation_id=invocation_id,
                error_code="agent_tool_dispatch_unknown_effect", now=now,
            )
            conn.commit()
            return {"invocation_id": invocation_id, "claimed": False, "result_discarded": True}
        if dispatch_ctx is not None:
            persist_host_tool_states(
                conn, runtime_run_id=str(current["run_id"]), attempt_id=str(current["attempt_id"]),
                capability=dispatch_ctx.capability_decision_state,
                orchestration=dispatch_ctx.orchestration_state, counters=dispatch_ctx.counters, now=now,
            )
            ledger = dispatch_ctx.evidence_ledger
            if isinstance(ledger, EvidenceTokenLedger):
                for sequence, token in ledger.canonical_items():
                    fetch_one(
                        conn,
                        """INSERT INTO agent_host_evidence_tokens
                               (token_id,runtime_run_id,source_invocation_id,sequence,
                                canonical_payload_json,canonical_payload_hash,created_at)
                             VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s)
                             ON CONFLICT (token_id) DO NOTHING RETURNING token_id""",
                        (
                            token["token_id"], current["run_id"], invocation_id, sequence,
                            json.dumps(token, ensure_ascii=False, separators=(",", ":")),
                            canonical_sha256(token), _utc(now),
                        ),
                    )
        receipt = write_tool_receipt(
            conn, invocation=current, status="succeeded" if succeeded else "failed",
            effect_committed=succeeded, termination_eligible=bool(succeeded and result.get("control") == "terminate"),
            result=result, error_code=None if succeeded else str(result.get("error") or "agent_tool_failed")[:160],
            error_message_safe=None if succeeded else "tool execution failed",
            business_refs=[str(result["child_run_id"])] if result.get("child_run_id") else [],
            evidence_refs=sorted(set([
                *[str(item) for item in result.get("evidence_refs") or []],
                *receipt_evidence_refs,
            ])),
            artifact_refs=_artifact_refs(result), now=now,
        )
        fetch_one(
            conn,
            """UPDATE domain_tool_jobs SET state='terminal',terminal_at=%s,
                      lease_owner_id=NULL,lease_expires_at=NULL,error_code=%s,updated_at=%s
                 WHERE invocation_id=%s RETURNING invocation_id""",
            (_utc(now), receipt.get("error_code"), _utc(now), invocation_id),
        )
        conn.commit()
        return receipt


async def execute_agent_runtime_tool_job(ctx: dict[str, Any], invocation_id: str) -> dict[str, Any]:
    worker_id = str(ctx.get("job_id") or f"agent-tool:{invocation_id}")
    return execute_agent_runtime_tool_job_sync(invocation_id, worker_id=worker_id)


async def enqueue_agent_runtime_tool_job(invocation_id: str) -> bool:
    """Best-effort transport enqueue; Postgres remains the recovery truth."""

    from arq import create_pool
    from app.services.sandbox_arq_utils import get_arq_redis_settings

    redis = await create_pool(get_arq_redis_settings())
    try:
        job = await redis.enqueue_job(
            "run_agent_runtime_tool_job", invocation_id, _job_id=f"agent-tool:{invocation_id}"
        )
        return job is not None
    finally:
        await redis.close()


async def enqueue_agent_runtime_tool_jobs(invocation_ids: list[str]) -> int:
    if not invocation_ids:
        return 0
    from arq import create_pool
    from app.services.sandbox_arq_utils import get_arq_redis_settings

    redis = await create_pool(get_arq_redis_settings())
    try:
        accepted = 0
        for invocation_id in invocation_ids:
            job = await redis.enqueue_job(
                "run_agent_runtime_tool_job", invocation_id, _job_id=f"agent-tool:{invocation_id}"
            )
            accepted += int(job is not None)
        return accepted
    finally:
        await redis.close()
