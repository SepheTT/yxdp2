"""Execution owner for accepted ``default_agent_v1`` domain-tool jobs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
from pathlib import Path
from typing import Any, Callable

from app.services import source_read_lifecycle_service as source_lifecycle
from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, get_conn
from app.services.agent_runtime_job_ownership_service import (
    owned_tool_invocation_ids,
    owned_tool_invocation_sql,
)
from app.services.agent_runtime_contracts import canonical_sha256, validate_contract
from app.services.agent_tool_result_projection_service import (
    normalize_public_tool_result_control,
)
from app.services.agent_runtime_phase6_host_service import (
    AgentHostPolicyError,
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
from app.services.agent_default_policy import (
    DEFAULT_AGENT_POLICY,
    AgentDefaultPolicyError,
    validate_synthetic_default_agent_version_metadata,
)
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.services.tool_runtime.orchestration_tools import CAPABILITY_SELECTION_TERMINAL_REASONS
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


class AgentDefaultToolExecutionError(ValueError):
    def __init__(self, code: str, *, status_code: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _safe_dispatch_error_code(exc: Exception) -> str:
    """Only typed, bounded platform codes may enter a durable failure receipt."""
    from app.services.agent_controlled_excerpt_tool_service import AgentControlledExcerptToolError

    code = getattr(exc, "code", None)
    if isinstance(exc, (AgentControlledExcerptToolError, AgentDefaultToolExecutionError)) and isinstance(code, str):
        if re.fullmatch(r"[a-z][a-z0-9_]{2,159}", code):
            return code
    return type(exc).__name__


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
                   session.runtime_profile,host.state_version AS host_state_version,
                   host.current_round AS host_current_round,host.capability_state_json,
                   host.orchestration_state_json,host.runtime_counters_json,
                   host.frozen_target_json,host.sandbox_workspace_ref,host.state AS host_state
              FROM domain_tool_jobs job
              JOIN domain_tool_invocations invocation ON invocation.invocation_id=job.invocation_id
              JOIN agent_run_bindings run ON run.run_id=invocation.run_id
              JOIN agent_session_bindings session ON session.session_id=run.session_id
              JOIN agent_host_runs host ON host.runtime_run_id=run.run_id
              WHERE job.invocation_id=%s AND {owned_tool_invocation_sql()}{suffix}""",
        (invocation_id,),
    )


def _frozen_tool_spec(row: dict[str, Any]) -> dict[str, Any] | None:
    frozen = row.get("frozen_target_json")
    if not isinstance(frozen, dict):
        return None
    for item in frozen.get("tool_specs") or []:
        if isinstance(item, dict) and str(item.get("name") or "") == str(row.get("tool_name") or ""):
            return item
    return None


def _late_read_is_discardable(row: dict[str, Any]) -> bool:
    spec = _frozen_tool_spec(row)
    return bool(
        spec
        and str(spec.get("replay_policy") or "") == "safe"
        and str(spec.get("max_effect") or "") == "read"
        and str(row.get("replay_policy") or "") == "safe"
    )


def _elapsed_ms(start: datetime, end: datetime) -> int:
    return max(0, int((end - start).total_seconds() * 1000))


def _discard_invalid_snapshot(
    conn,
    *,
    row: dict[str, Any],
    invocation_id: str,
    error_code: str,
    execution_timing: dict[str, Any],
    completed_at: datetime,
) -> dict[str, Any]:
    if not _late_read_is_discardable(row):
        _suspend_job_and_block_host(
            conn,
            row=row,
            invocation_id=invocation_id,
            error_code=(
                "agent_tool_late_unknown_effect"
                if error_code == "agent_tool_deadline_expired_after_dispatch"
                else error_code
            ),
            now=completed_at,
        )
        return {"invocation_id": invocation_id, "claimed": False, "result_discarded": True}
    discarded = {
        "ok": False,
        "error": error_code,
        "discarded_after_execution": True,
        "_host_execution": execution_timing,
    }
    local_failure = _controlled_failure(conn, row, error_code)
    if local_failure is not None:
        discarded = {**local_failure, **discarded}
    receipt = write_tool_receipt(
        conn,
        invocation=row,
        status="failed",
        effect_committed=False,
        termination_eligible=False,
        result=discarded,
        error_code=error_code,
        error_message_safe="tool result arrived after its valid host snapshot",
        now=completed_at,
    )
    fetch_one(
        conn,
        """UPDATE domain_tool_jobs SET state='terminal',terminal_at=%s,
                  lease_owner_id=NULL,lease_expires_at=NULL,error_code=%s,updated_at=%s
             WHERE invocation_id=%s RETURNING invocation_id""",
        (completed_at, error_code, completed_at, invocation_id),
    )
    return receipt


def _controlled_failure(conn, row: dict[str, Any], error_code: str) -> dict[str, Any] | None:
    if str(row.get("tool_name") or "") != "document_source_quote":
        return None
    from app.services.agent_controlled_excerpt_tool_service import controlled_execution_failure_result
    return controlled_execution_failure_result(conn, row, error_code)


def expire_safe_read_tool(conn, *, invocation_id: str, now: datetime | None = None) -> dict[str, Any] | None:
    """Settle an expired read at its authoritative deadline, not worker return.

    Called by the existing cancellation endpoint. No client-supplied clock,
    fabricated receipt, or permission to settle unknown write effects.
    The worker's existing receipt-first commit check discards any late result.
    """
    row = _load_job(conn, invocation_id, lock=False)
    if row is None or not _late_read_is_discardable(row):
        return None
    row = _load_job(conn, invocation_id, lock=True)
    if row is None or not _late_read_is_discardable(row):
        return None
    existing = get_tool_receipt(conn, invocation_id=invocation_id, run_id=str(row["run_id"]),
                                attempt_id=str(row["attempt_id"]), allow_default_agent=True)
    if existing is not None:
        return existing
    current = _utc(now)
    if not _late_read_is_discardable(row) or current < _utc(row["deadline_at"]):
        return None
    if (str(row["attempt_id"]) != str(row["binding_attempt_id"])
            or str(row["attempt_id"]) != str(row["host_attempt_id"])
            or row.get("state") not in {"accepted", "running"}):
        return None
    if source_lifecycle.protected(row) and row.get("started_at") is not None:
        _suspend_job_and_block_host(conn, row=row, invocation_id=invocation_id,
                                    error_code=source_lifecycle.UNKNOWN, now=current)
        return None
    return _discard_invalid_snapshot(
        conn, row=row, invocation_id=invocation_id, error_code="agent_tool_deadline_expired",
        execution_timing={"deadline_overrun_ms": _elapsed_ms(_utc(row["deadline_at"]), current)},
        completed_at=current,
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
        # A stale/misrouted queue delivery is transport noise. Leave the shared
        # job untouched for its owner; in particular, do not write a failure.
        return None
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
    if source_lifecycle.protected(row) and row.get("started_at") is not None:
        _suspend_job_and_block_host(conn, row=row, invocation_id=invocation_id,
                                    error_code=source_lifecycle.UNKNOWN, now=now)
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
    if claimed is not None and source_lifecycle.protected(row):
        return {**row, "started_at": row.get("started_at") or current,
                "lease_owner_id": worker_id, "state": "running"}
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


def _version_meta(
    value: dict[str, Any],
    tool_specs: list[dict[str, Any]],
) -> dict[str, Any]:
    try:
        return validate_synthetic_default_agent_version_metadata(value, tool_specs=tool_specs)
    except AgentDefaultPolicyError as exc:
        raise AgentDefaultToolExecutionError(str(exc), status_code=503) from exc


def _workspace(run_id: str) -> tuple[str, Path, Path]:
    workspace_id = canonical_sha256({"runtime_run_id": run_id})[:32]
    root = Path(get_settings().storage_root) / "agent-runtime-workspaces" / workspace_id
    input_dir = root / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    (root / "work").mkdir(parents=True, exist_ok=True)
    (root / "output").mkdir(parents=True, exist_ok=True)
    return f"workspace:{workspace_id}", root, input_dir


def _stage_runtime_inputs(conn, invocation: dict[str, Any], input_dir: Path) -> tuple[list[dict[str, str]], list[str]]:
    """Reuse Skill file authorization/resolution and staging in this run's workspace.

    A file that cannot be staged is reported, not fatal: other tools (and other
    files) in this turn must keep working.
    """
    from app.services.general_task_service import _resolve_runtime_files
    from app.services.general_agent_runtime_service import _stage_file_list
    import fcntl

    frozen = dict(invocation.get("frozen_target_json") or {})
    file_ids = list(dict.fromkeys(frozen.get("runtime_file_ids") or []))
    if not file_ids:
        return [], []
    try:
        files = _resolve_runtime_files(conn, file_ids, str(invocation["subject_user_id"]),
            is_admin=str(frozen.get("caller_role") or "").lower() == "admin")
    except ValueError as exc:
        return [], [f"上传文件未能放入 /input，不能做文件分析：{exc}"]
    manifest_path = input_dir.parent / "input-files.json"
    with manifest_path.with_suffix(".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {}
        for file in files:
            file_id = str(file["file_id"])
            staged_name = manifest.get(file_id)
            if staged_name and (input_dir / staged_name).is_file():
                continue
            try:
                _stage_file_list(input_dir, [file])
            except (ValueError, OSError) as exc:
                file["_stage_error"] = str(exc)
            if file.get("_stage_error") or not file.get("_staged_name"):
                continue
            manifest[file_id] = file["_staged_name"]
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False))
    staged = [{"file_id": file_id, "path": "/input/" + manifest[file_id]} for file_id in file_ids if file_id in manifest]
    warnings = [f"上传文件 {file_id} 未能放入 /input，不能对它做文件分析" for file_id in file_ids if file_id not in manifest]
    return staged, warnings


def _kb_search_invocation_ordinal(conn, invocation: dict[str, Any]) -> int | None:
    """Return this persisted search invocation's stable per-attempt position."""

    if str(invocation.get("tool_name") or "") != "search_skill_kb":
        return None
    rows = fetch_all(
        conn,
        """SELECT invocation_id
             FROM domain_tool_invocations
            WHERE run_id=%s AND attempt_id=%s AND tool_name='search_skill_kb'
            ORDER BY created_at,tool_batch_id,tool_batch_index,invocation_id""",
        (invocation["run_id"], invocation["attempt_id"]),
    )
    target = str(invocation["invocation_id"])
    for index, row in enumerate(rows):
        if str(row.get("invocation_id") or "") == target:
            return index + 1
    raise AgentDefaultToolExecutionError("agent_host_tool_invocation_ordinal_missing", status_code=409)


def _dispatch(invocation: dict[str, Any]) -> tuple[dict[str, Any], SandboxDispatchContext | None]:
    frozen = dict(invocation.get("frozen_target_json") or {})
    from app.services.agent_material_prepare_policy import DISCOVERY_TOOLS, discovery_only
    if discovery_only(frozen) and invocation['tool_name'] not in DISCOVERY_TOOLS:
        return {'ok': False, 'code': 'material_prepare_tool_forbidden',
                'error': '材料准备阶段只能查找和选择技能。'}, None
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
        version_value = frozen.get("default_agent_version_metadata")
        from app.services.agent_composable_parent_boundary_service import enforce
        enforce(conn, invocation)
        if not isinstance(version_value, dict):
            raise AgentDefaultToolExecutionError(
                "agent_default_policy_identity_invalid",
                status_code=503,
            )
        version = _version_meta(
            dict(version_value),
            list(frozen.get("tool_specs") or []),
        )
        if str(invocation["tool_name"]) == "document_read_visual_page":
            from app.services.document_visual_qa_service import execute_bound_visual_page_tool
            payload = execute_bound_visual_page_tool(conn, invocation)
            conn.rollback()
            return payload, None
        if str(invocation["tool_name"]) == "document_source_quote":
            # A user-confirmed Skill continuation already carries its Host-bound
            # content source.  Until that Skill has actually executed, another
            # QFO read would repeat the previous parent task and can replace the
            # selected source set.  Keep QFO available after the child returns so
            # the same parent run can continue with a new evidence subtask.
            if capability.requested_target() is not None and not capability.capability_executed:
                conn.rollback()
                return {
                    "ok": False,
                    "code": "requested_skill_target_required",
                    "error": "The user already selected this capability. Call run_skill directly before starting another evidence task.",
                    "control": "continue",
                    "skill_id": capability.requested_target()["skill_id"],
                    "display_title": "已选择能力",
                    "display_summary": "请先执行已选择的能力，再继续新的资料任务",
                }, None
            from app.services.agent_controlled_excerpt_tool_service import (
                execute_controlled_excerpt_tool,
            )

            payload = execute_controlled_excerpt_tool(conn, invocation)
            conn.rollback()
            return payload, None
        workspace_ref, workspace_root, input_dir = _workspace(str(invocation["run_id"]))
        input_files, input_warnings = ([], []) if discovery_only(frozen) else _stage_runtime_inputs(conn, invocation, input_dir)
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
        kb_search_ordinal = _kb_search_invocation_ordinal(conn, invocation)
        run_ctx = RunToolContext.from_run(
            run_id=str(invocation["run_id"]), user_id=str(invocation["subject_user_id"]),
            role=str(frozen.get("caller_role") or "member"),
            department_id=str(invocation.get("department_id") or "") or None,
            kb_scope=frozen.get("kb_scope") if isinstance(frozen.get("kb_scope"), dict) else None,
            audit_source_context={
                "_source": "pi_default_agent_v1",
                'composer_skill_mode': frozen.get('composer_skill_mode'),
                'composer_intent': frozen.get('composer_intent'),
                "parent_agent_invocation_id": str(invocation["invocation_id"]),
                "host_skill_runtime_limits": frozen.get("skill_runtime_limits", {}),
                "parent_tool_deadline_at": str(invocation["deadline_at"]) if invocation.get("deadline_at") else None,
                "chat_session_id": str(invocation["resource_id"]),
                "current_user_message": str(frozen.get("current_user_message") or ""),
                "execution_request": str(
                    frozen.get("execution_request")
                    or frozen.get("current_user_message")
                    or ""
                ),
                **(
                    {"content_work_context": dict(frozen["content_work_context"])}
                    if isinstance(frozen.get("content_work_context"), dict)
                    else {}
                ),
                **(
                    {"selected_content_source": dict(frozen["selected_content_source"])}
                    if isinstance(frozen.get("selected_content_source"), dict)
                    else {}
                ),
                "runtime_file_ids": list(frozen.get("runtime_file_ids") or []),
                "sandbox_input_files": input_files,
                **(
                    {"default_agent_kb_search_ordinal": kb_search_ordinal}
                    if kb_search_ordinal is not None
                    else {}
                ),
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
    if input_files:
        payload["sandbox_input_files"] = input_files
    if input_warnings:
        payload["sandbox_input_warnings"] = input_warnings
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
    result = normalize_public_tool_result_control(
        payload,
        capability_selection_terminal_reasons=CAPABILITY_SELECTION_TERMINAL_REASONS,
    )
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
    dispatcher: Callable[
        [dict[str, Any]], tuple[dict[str, Any], SandboxDispatchContext | None]
    ] | None = None,
    now: datetime | None = None,
    completion_clock: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    with get_conn() as conn:
        claimed = claim_agent_runtime_tool_job(
            conn, invocation_id=invocation_id, worker_id=worker_id, now=now,
        )
        conn.commit()
    if claimed is None:
        return {"invocation_id": invocation_id, "claimed": False}
    if source_lifecycle.protected(claimed):
        claimed["_host_source_read_tracker"] = source_lifecycle.Consumption(claimed, worker_id)
    dispatch_started_at = _utc(now)
    dispatched = _utc(claimed["deadline_at"]) > dispatch_started_at
    if not dispatched:
        payload, dispatch_ctx = ({"ok": False, "error": "agent_tool_deadline_expired"}, None)
        dispatch_raised = False
    else:
        try:
            payload, dispatch_ctx = (dispatcher or _dispatch)(claimed)
            dispatch_raised = False
        except Exception as exc:  # noqa: BLE001
            payload, dispatch_ctx = ({"ok": False, "error": _safe_dispatch_error_code(exc)}, None)
            dispatch_raised = True
    tracker = source_lifecycle.carrier(claimed)
    if tracker is not None and tracker.snapshot()["status"] == "partial_unknown":
        # A structured tool return may hide a caught reading exception. It
        # cannot authorize success or a renewed budget for unknown work.
        payload = {"ok": False, "error": "agent_source_read_consumption_partial_unknown"}
    normalized_result = _normalize_result(str(claimed["tool_name"]), payload)
    failed_statuses = {"error", "failed", "blocked", "cancelled"}
    normalized_status = str(normalized_result.get("status") or "").lower()
    cancelled = normalized_status == "cancelled"
    succeeded = (
        normalized_result.get("ok") is not False
        and not str(normalized_result.get("error") or "")
        and normalized_status not in failed_statuses
    )
    with get_conn() as conn:
        current = _load_job(conn, invocation_id, lock=True)
        if current is None:
            return {"invocation_id": invocation_id, "claimed": False, "result_discarded": True}
        existing = get_tool_receipt(
            conn, invocation_id=invocation_id, run_id=str(current["run_id"]),
            attempt_id=str(current["attempt_id"]),
            allow_default_agent=True,
        )
        if existing is not None:
            conn.commit()
            return existing
        completed_at = _utc(completion_clock()) if completion_clock is not None else _utc()
        execution_timing: dict[str, Any] = {
            "queue_wait_ms": _elapsed_ms(_utc(current["created_at"]), dispatch_started_at),
            "dispatch_elapsed_ms": _elapsed_ms(dispatch_started_at, completed_at),
            "deadline_overrun_ms": max(0, _elapsed_ms(_utc(current["deadline_at"]), completed_at)),
        }
        if isinstance(claimed.get("_host_query_diagnostics"), dict):
            execution_timing["query"] = dict(claimed["_host_query_diagnostics"])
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
        tracker = source_lifecycle.carrier(claimed)
        if tracker is not None:
            if not tracker.matches(current, worker_id):
                _suspend_job_and_block_host(conn, row=current, invocation_id=invocation_id,
                                            error_code="agent_source_read_execution_identity_changed", now=completed_at)
                conn.commit()
                return {"invocation_id": invocation_id, "claimed": False, "result_discarded": True}
            current["_host_source_read_tracker"] = tracker
            if current.get("state") == "suspended_manual" and current.get("error_code") == source_lifecycle.UNKNOWN:
                discarded = _discard_invalid_snapshot(conn, row=current, invocation_id=invocation_id,
                    error_code=source_lifecycle.UNKNOWN, execution_timing=execution_timing, completed_at=completed_at)
                conn.commit()
                return discarded
        if current.get("state") == "suspended_manual" or (
            current.get("state") == "running"
            and str(current.get("lease_owner_id") or "") != worker_id
        ):
            conn.commit()
            return {"invocation_id": invocation_id, "claimed": False, "result_discarded": True}
        snapshot_stale = (
            int(current.get("host_state_version") or 0) != int(claimed.get("host_state_version") or 0)
            or int(current.get("host_current_round") or 0)
            != int(claimed.get("host_current_round") or 0)
        )
        late_error_code = (
            "agent_tool_cancelled_after_dispatch"
            if tracker is not None and current.get("cancel_requested_at") is not None
            else "agent_tool_deadline_expired_after_dispatch"
            if dispatched and completed_at >= _utc(current["deadline_at"])
            else "agent_host_tool_snapshot_stale"
            if snapshot_stale
            else None
        )
        if late_error_code is not None:
            discarded = _discard_invalid_snapshot(
                conn, row=current, invocation_id=invocation_id, error_code=late_error_code,
                execution_timing=execution_timing, completed_at=completed_at,
            )
            conn.commit()
            return discarded
        if dispatch_raised and str(current.get("replay_policy") or "") == "never":
            _suspend_job_and_block_host(
                conn, row=current, invocation_id=invocation_id,
                error_code="agent_tool_dispatch_unknown_effect", now=now,
            )
            conn.commit()
            return {"invocation_id": invocation_id, "claimed": False, "result_discarded": True}
        result, receipt_evidence_refs = _attach_finalizer_facts(normalized_result, dispatch_ctx)
        from app.services.runtime_limit_visibility import safe_build_visibility as build_visibility
        visibility = build_visibility(status='running', error_target=result, trace=lambda: dict(
            steps=dispatch_ctx.trace_steps if dispatch_ctx is not None else [],
            limit_hits=result.get('limit_hits') or []), run_id=str(current['run_id']))
        if visibility.get('hits'):
            for entry in visibility['hits']:
                entry['owner']['tool_invocation_id'] = invocation_id
            result['limit_hits'] = visibility['hits']
            # Same owned tool-completion transaction as the durable receipt;
            # terminal projection/statistics read these facts without another
            # read of source bodies or a second budget calculation.
            execute(conn, """UPDATE chat_agent_turns SET dispatch_context_json=jsonb_set(
                dispatch_context_json,'{runtime_limit_hits}',
                COALESCE(dispatch_context_json->'runtime_limit_hits','[]'::jsonb) || %s::jsonb)
                WHERE runtime_run_id=%s AND state<>'terminal'""",
                (json.dumps(visibility['hits'], ensure_ascii=False), current['run_id']))
        if not succeeded and not cancelled:
            local_failure = _controlled_failure(conn, current, str(result.get("error") or "agent_tool_failed"))
            if local_failure is not None:
                if isinstance(result.get("_host_input_measurement_error"), dict):
                    local_failure["_host_input_measurement_error"] = result["_host_input_measurement_error"]
                result = local_failure
                receipt_evidence_refs = []
        if tracker is not None:
            result["_host_source_read_consumption"] = tracker.snapshot()
        result["_host_execution"] = execution_timing
        if dispatch_ctx is not None:
            try:
                persist_host_tool_states(
                    conn, runtime_run_id=str(current["run_id"]), attempt_id=str(current["attempt_id"]),
                    capability=dispatch_ctx.capability_decision_state,
                    orchestration=dispatch_ctx.orchestration_state, counters=dispatch_ctx.counters,
                    expected_state_version=int(claimed["host_state_version"]), now=completed_at,
                )
            except AgentHostPolicyError as exc:
                if exc.code != "agent_host_tool_snapshot_stale":
                    raise
                discarded = _discard_invalid_snapshot(
                    conn, row=current, invocation_id=invocation_id, error_code=exc.code,
                    execution_timing=execution_timing, completed_at=completed_at,
                )
                conn.commit()
                return discarded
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
        receipt_status = "succeeded" if succeeded else "cancelled" if cancelled else "failed"
        receipt_error_code = (
            None
            if succeeded
            else "agent_tool_cancelled"
            if cancelled
            else str(result.get("error") or "agent_tool_failed")[:160]
        )
        receipt = write_tool_receipt(
            conn, invocation=current, status=receipt_status,
            effect_committed=succeeded, termination_eligible=bool(succeeded and result.get("control") == "terminate"),
            result=result, error_code=receipt_error_code,
            error_message_safe=(
                None
                if succeeded
                else "tool execution was cancelled"
                if cancelled
                else "tool execution failed"
            ),
            business_refs=[str(result["child_run_id"])] if result.get("child_run_id") else [],
            evidence_refs=sorted(set([
                *[str(item) for item in result.get("evidence_refs") or []],
                *receipt_evidence_refs,
            ])),
            artifact_refs=_artifact_refs(result), now=completed_at,
        )
        fetch_one(
            conn,
            """UPDATE domain_tool_jobs SET state='terminal',terminal_at=%s,
                      lease_owner_id=NULL,lease_expires_at=NULL,error_code=%s,updated_at=%s
                 WHERE invocation_id=%s RETURNING invocation_id""",
            (completed_at, receipt.get("error_code"), completed_at, invocation_id),
        )
        conn.commit()
        return receipt


async def execute_agent_runtime_tool_job(ctx: dict[str, Any], invocation_id: str) -> dict[str, Any]:
    worker_id = str(ctx.get("job_id") or f"agent-tool:{invocation_id}")
    return execute_agent_runtime_tool_job_sync(invocation_id, worker_id=worker_id)


async def enqueue_agent_runtime_tool_job(invocation_id: str) -> bool:
    """Best-effort transport enqueue; Postgres remains the recovery truth."""
    return bool(await enqueue_agent_runtime_tool_jobs([invocation_id]))


async def enqueue_agent_runtime_tool_jobs(invocation_ids: list[str]) -> int:
    if not invocation_ids:
        return 0
    with get_conn() as conn:
        invocation_ids = owned_tool_invocation_ids(conn, invocation_ids)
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
