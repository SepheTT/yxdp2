from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from app.core.database import fetch_all, fetch_one, get_conn, loads_json
from app.services.launch_input_validator import LaunchInputValidationError, validate_launch_input_files
from app.services.default_agent_constants import DEFAULT_AGENT_SKILL_ID
from app.services.tool_runtime.registry import BudgetClass, Realm, ToolBuilder, ToolDispatchResult, ToolSpec

LIST_SKILLS_TOOL_NAME = "list_skills"
RUN_SKILL_TOOL_NAME = "run_skill"
REQUEST_SKILL_SELECTION_TOOL_NAME = "request_skill_selection"
ORCHESTRATION_TOOL_NAMES = (
    LIST_SKILLS_TOOL_NAME,
    REQUEST_SKILL_SELECTION_TOOL_NAME,
    RUN_SKILL_TOOL_NAME,
)

_DEFAULT_LIST_LIMIT = 20
_MAX_LIST_LIMIT = 50
_MAX_INPUT_CHARS = 24_000
_MAX_CHILD_ERROR_CHARS = 500


@dataclass(frozen=True)
class _SkillResolution:
    row: dict[str, Any] | None = None
    code: str = "skill_not_found"
    message: str = "未找到可调用技能"
    candidates: list[dict[str, Any]] | None = None


def _clean_text(value: Any, *, max_chars: int, required: bool = False) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise ValueError("required text is empty")
    if len(text) > max_chars:
        raise ValueError(f"text exceeds {max_chars} characters")
    return text


def _limit(value: Any) -> int:
    try:
        raw = int(value or _DEFAULT_LIST_LIMIT)
    except (TypeError, ValueError):
        raw = _DEFAULT_LIST_LIMIT
    return max(1, min(_MAX_LIST_LIMIT, raw))


def _runtime_file_ids_from_audit_context(run_ctx: Any) -> list[str]:
    audit = run_ctx.audit_source_context if isinstance(run_ctx.audit_source_context, dict) else {}
    values = audit.get("runtime_file_ids")
    if not isinstance(values, list):
        return []
    out: list[str] = []
    for value in values:
        clean = str(value or "").strip()
        if clean and clean not in out:
            out.append(clean)
    return out


def _chat_session_id_from_audit_context(run_ctx: Any) -> str:
    audit = run_ctx.audit_source_context if isinstance(run_ctx.audit_source_context, dict) else {}
    return str(audit.get("chat_session_id") or "").strip()


def _source_from_audit_context(run_ctx: Any) -> str:
    audit = run_ctx.audit_source_context if isinstance(run_ctx.audit_source_context, dict) else {}
    return str(audit.get("_source") or "").strip()


def _error_payload(message: str, *, code: str = "orchestration_tool_error") -> dict[str, Any]:
    return {
        "ok": False,
        "error": message,
        "code": code,
        "display_title": "技能编排失败",
        "display_summary": message[:160],
    }


def _terminal_result(dispatch_ctx: Any, payload: dict[str, Any], *, reason: str) -> ToolDispatchResult:
    state = dispatch_ctx.capability_decision_state
    state.terminalize(reason)
    payload["terminal"] = True
    payload["terminal_reason"] = reason
    return ToolDispatchResult(payload)


def _load_child_terminal_snapshot(conn: Any, child_run_id: str) -> dict[str, Any]:
    if not child_run_id:
        return {}
    row = fetch_one(
        conn,
        """SELECT status, error_text
           FROM general_runs
           WHERE run_id = %s""",
        (child_run_id,),
    )
    return dict(row) if isinstance(row, dict) else {}


def _child_failure_payload(
    *,
    child_run_id: str,
    skill_id: str,
    skill_name: str,
    error: Any,
    snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    persisted = snapshot if isinstance(snapshot, dict) else {}
    child_status = str(persisted.get("status") or "failed").strip() or "failed"
    error_summary = str(persisted.get("error_text") or error or "子技能执行失败").strip()
    error_summary = error_summary[-_MAX_CHILD_ERROR_CHARS:]
    payload = _error_payload(
        f"技能执行失败: {error_summary}",
        code="child_run_failed",
    )
    payload.update(
        {
            "child_run_id": child_run_id,
            "skill_id": skill_id,
            "skill_name": skill_name,
            "status": child_status,
            "error_summary": error_summary,
            "display_summary": f"{skill_name or skill_id or '子技能'} · {child_status}",
        }
    )
    return payload


def _structured_target_from_audit_context(run_ctx: Any) -> dict[str, str] | None:
    audit = run_ctx.audit_source_context if isinstance(run_ctx.audit_source_context, dict) else {}
    raw_target = audit.get("structured_skill_target")
    if not isinstance(raw_target, dict):
        return None
    source = str(raw_target.get("source") or "").strip()
    skill_id = str(raw_target.get("skill_id") or "").strip()
    version_id = str(raw_target.get("skill_version_id") or "").strip()
    if source not in {"requested", "default"} or not skill_id or not version_id:
        return None
    target = {"source": source, "skill_id": skill_id, "skill_version_id": version_id}
    skill_name = str(raw_target.get("skill_name") or "").strip()
    description = str(raw_target.get("description") or "").strip()
    if skill_name:
        target["skill_name"] = skill_name[:200]
    if description:
        target["description"] = description[:800]
    return target


def _project_capabilities(run_ctx: Any, dispatch_ctx: Any) -> dict[str, dict[str, Any]]:
    from app.services.capability_library_service import list_capability_library

    projection = list_capability_library(
        dispatch_ctx.host_conn,
        subject={"user_id": run_ctx.user_id, "role": run_ctx.effective_role},
        page=1,
        page_size=10_000,
    )
    return {
        str(row.get("skill_id") or "").strip(): row
        for row in (projection.get("items") or [])
        if str(row.get("skill_id") or "").strip()
    }


def _candidate_from_projection(row: dict[str, Any]) -> dict[str, Any]:
    display = row.get("display") if isinstance(row.get("display"), dict) else {}
    availability = row.get("availability") if isinstance(row.get("availability"), dict) else {}
    return {
        "skill_id": str(row.get("skill_id") or "").strip(),
        "skill_name": str(display.get("name") or "").strip(),
        "description": str(display.get("description") or "")[:240],
        "category": display.get("category") or "",
        "tags": list(display.get("tags") or []),
        "can_launch": bool(availability.get("can_launch")),
        "runnable": bool(availability.get("can_launch")),
        "can_auto_select": bool(availability.get("can_auto_select")),
        "availability_reason": availability.get("reason"),
        "auto_select_reason": availability.get("auto_select_reason"),
        "resolved_version_id": str(row.get("resolved_version_id") or "").strip(),
        "execution_route": row.get("execution_route") or "child_run",
        "preferred_entry_shell": row.get("preferred_entry_shell"),
        "launch_contract": row.get("launch_contract") or {},
        "output_object_types": row.get("output_object_types") or [],
    }


def _selection_candidate(row: dict[str, Any]) -> dict[str, Any]:
    candidate = _candidate_from_projection(row)
    return {
        "skill_id": candidate["skill_id"],
        "skill_name": candidate["skill_name"],
        "description": candidate["description"],
        "execution_route": candidate["execution_route"],
        "preferred_entry_shell": candidate["preferred_entry_shell"],
    }


def display_list_skills(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload if isinstance(payload, dict) else {}
    keyword = str(args.get("keyword") or "").strip()
    suffix = f" · {keyword}" if keyword else ""
    code = str(payload.get("code") or "").strip()
    if code == "list_skills_repeat_limit":
        return {
            "display_title": "已找到候选能力",
            "display_summary": str(payload.get("display_summary") or "请从已有候选中选择"),
            "suppress_suffix": True,
        }
    total = payload.get("total")
    if total is not None and isinstance(total, (int, float)) and not isinstance(total, bool):
        return {
            "display_title": "已找到可用能力",
            "display_summary": f"找到 {int(total)} 个可用能力",
            "suppress_suffix": True,
        }
    display = {"display_title": "查找合适的能力", "display_summary": f"查找可用能力{suffix}"}
    if total is not None:
        display["suppress_suffix"] = True
    return display


def display_run_skill(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload if isinstance(payload, dict) else {}
    target = str(args.get("skill_id") or "").strip()
    status = str(payload.get("status") or "").strip()
    summary = target or "调用现有 Skill"
    if status:
        summary = f"{summary} · {status}"
    result: dict[str, Any] = {"display_title": "调用子技能", "display_summary": summary}
    if isinstance(payload.get("entry_shell"), dict):
        result["entry_shell"] = payload["entry_shell"]
    return result


def display_request_skill_selection(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload if isinstance(payload, dict) else {}
    result = {
        "display_title": "请选择能力",
        "display_summary": "需要你确认本轮使用的能力",
        "suppress_suffix": True,
    }
    if isinstance(payload.get("selection"), dict):
        result["selection"] = payload["selection"]
    return result


def build_host_recovery_selection(run_ctx: Any, dispatch_ctx: Any) -> dict[str, Any] | None:
    """Build an explicit host-owned CTA after the model declines to decide.

    This does not infer semantic fit, parse model prose, or dispatch a Skill.
    It only revalidates the exact delivered snapshot and asks the user to choose.
    """

    state = dispatch_ctx.capability_decision_state
    if (
        not state.enabled
        or state.phase != "delivered"
        or state.decision_path_committed
        or state.terminal
    ):
        return None

    current = _project_capabilities(run_ctx, dispatch_ctx)
    candidates: list[dict[str, Any]] = []
    for skill_id, delivered in state.delivered_candidates.items():
        row = current.get(skill_id)
        availability = row.get("availability") if isinstance(row, dict) else {}
        if (
            not isinstance(row, dict)
            or not isinstance(availability, dict)
            or not bool(availability.get("can_launch"))
            or str(row.get("resolved_version_id") or "")
            != str(delivered.get("resolved_version_id") or "")
        ):
            continue
        candidates.append(_selection_candidate(row))

    if not candidates:
        return None

    candidates = candidates[:20]
    reason = "ambiguous" if len(candidates) > 1 else "confirmation_required"
    state.terminalize("host_recovery_selection_required")
    return {
        "ok": True,
        "code": "host_capability_selection_required",
        "terminal": True,
        "terminal_reason": "host_recovery_selection_required",
        "decision_source": "host_recovery_after_capability_non_decision",
        "model_action": False,
        "selection": {
            "reason": reason,
            "candidates": candidates,
        },
        "display_title": "请选择能力",
        "display_summary": f"提供 {len(candidates)} 个已重新校验的候选",
    }


def _version_is_runnable(version: dict[str, Any] | None) -> bool:
    if not version:
        return False
    runtime_mode = version.get("runtime_mode") or "default"
    return runtime_mode != "deep_agent" or version.get("runtime_status") == "ready"


def _resolve_skill_by_id_result(conn: Any, *, skill_id: str, user_id: str, is_admin: bool) -> _SkillResolution:
    from app.services.skill_runtime_policy import resolve_runtime_policy

    decision = resolve_runtime_policy(
        conn,
        skill_id,
        user_id=user_id,
        is_admin=is_admin,
        purpose="orchestration_tool",
        require_general=True,
        fetch_one_fn=fetch_one,
        fetch_all_fn=fetch_all,
    )
    skill = decision.get("skill") if isinstance(decision.get("skill"), dict) else {}
    version = decision.get("version") if isinstance(decision.get("version"), dict) else {}
    if decision.get("can_run"):
        return _SkillResolution(
            row={
                "skill_id": skill_id,
                "skill_name": skill.get("skill_name") or skill_id,
                "version": dict(version),
            }
        )
    reason = str(decision.get("reason") or "skill_not_found")
    message_map = {
        "skill_not_found": f"未找到技能: {skill_id}",
        "archived": "技能已归档",
        "drift_repair_required": "技能需要先完成漂移修复",
        "not_published": "技能不是已发布状态",
        "no_published_version": "技能没有可运行的已发布版本",
        "runtime_not_ready": "技能运行时未就绪",
        "not_general_flexible": "技能不是 Default Agent 可调用的通用能力",
        "install_required": "当前用户不可见或无权调用该技能",
    }
    return _SkillResolution(code=reason, message=message_map.get(reason, "当前用户不可调用该技能"))


def _list_skills_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": LIST_SKILLS_TOOL_NAME,
            "description": (
                "List visible published yxdp2 Skills that the Default Agent may call. "
                "Always provide a focused semantic keyword derived from the requested deliverable. "
                "A truncated result is incomplete and requires the one allowed narrower retry."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "minLength": 1,
                        "description": "Focused semantic keyword for the requested deliverable.",
                    },
                    "limit": {"type": "integer", "default": _DEFAULT_LIST_LIMIT},
                },
                "required": ["keyword"],
                "additionalProperties": False,
            },
        },
    }


def _run_skill_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": RUN_SKILL_TOOL_NAME,
            "description": (
                "Run one existing yxdp2 Skill as a child run. Provide the exact skill_id "
                "returned by list_skills; names and fuzzy matching are not accepted."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_id": {"type": "string", "description": "Exact skill_id from list_skills."},
                    "input_text": {"type": "string", "description": "Instruction to pass to the child Skill."},
                    "include_current_files": {
                        "type": "boolean",
                        "default": True,
                        "description": "Inherit current uploaded files visible to the Default Agent.",
                    },
                },
                "required": ["skill_id", "input_text"],
                "additionalProperties": False,
            },
        },
    }


def _request_skill_selection_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": REQUEST_SKILL_SELECTION_TOOL_NAME,
            "description": "Required structured action when delivered discovery leaves multiple suitable candidates or a non-auto candidate needs confirmation. Never replace this call with a plain-text candidate list. Candidate ids must come from the delivered list_skills result.",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 5,
                        "uniqueItems": True,
                    },
                    "reason": {
                        "type": "string",
                        "enum": ["ambiguous", "confirmation_required"],
                    },
                },
                "required": ["skill_ids", "reason"],
                "additionalProperties": False,
            },
        },
    }


def build_orchestration_tool_specs() -> list[ToolSpec]:
    return [
        ToolSpec(LIST_SKILLS_TOOL_NAME, Realm.HOST_ORCHESTRATION, "read", False, False, required_context=("user_id",)),
        ToolSpec(
            REQUEST_SKILL_SELECTION_TOOL_NAME,
            Realm.HOST_ORCHESTRATION,
            "read",
            False,
            False,
            required_context=("user_id",),
            budget_class_override=BudgetClass.DISCOVERY,
        ),
        ToolSpec(RUN_SKILL_TOOL_NAME, Realm.HOST_ORCHESTRATION, "write", True, False, required_context=("user_id",)),
    ]


def build_orchestration_tool_catalog() -> dict[str, ToolBuilder]:
    def list_skills_executor(run_ctx: Any, dispatch_ctx: Any):
        def execute(args: dict[str, Any]) -> ToolDispatchResult:
            keyword = str(args.get("keyword") or "").strip() or None
            limit = _limit(args.get("limit"))
            allowed, blocked_payload = dispatch_ctx.orchestration_state.reserve_list_skills(keyword)
            if not allowed:
                return ToolDispatchResult(
                    blocked_payload
                    or _error_payload(
                        "已列出可用技能，请从已有候选中选择 skill_id",
                        code="list_skills_repeat_limit",
                    )
                )
            try:
                from app.services.capability_library_service import list_capability_library

                projection = list_capability_library(
                    dispatch_ctx.host_conn,
                    subject={"user_id": run_ctx.user_id, "role": run_ctx.effective_role},
                    query=keyword,
                    page=1,
                    page_size=limit,
                )
                skills: list[dict[str, Any]] = []
                for row in projection.get("items") or []:
                    skill_id = str(row.get("skill_id") or "").strip()
                    if not skill_id or skill_id == DEFAULT_AGENT_SKILL_ID:
                        continue
                    skills.append(_candidate_from_projection(row))
                total = int(projection.get("total") or 0)
                truncated = total > len(projection.get("items") or [])
                payload = {
                        "ok": True,
                        "skills": skills,
                        "total": total,
                        "truncated": truncated,
                        "budget": dispatch_ctx.orchestration_state.snapshot(),
                        "display_title": "已列出可用技能",
                        "display_summary": f"{len(skills)}/{total} 个可见技能",
                }
                if dispatch_ctx.capability_decision_state.enabled:
                    if truncated:
                        dispatch_ctx.capability_decision_state.record_discovery_failure()
                        payload.update({
                            "ok": False,
                            "code": "capability_discovery_truncated",
                            "error": "Discovery is incomplete. Retry list_skills once with a narrower keyword.",
                            "display_summary": f"结果不完整（{len(skills)}/{total}），请缩小关键词",
                        })
                    else:
                        dispatch_ctx.capability_decision_state.record_pending(skills)
                return ToolDispatchResult(payload)
            except Exception as exc:  # noqa: BLE001
                if dispatch_ctx.capability_decision_state.enabled:
                    dispatch_ctx.capability_decision_state.record_discovery_failure()
                return ToolDispatchResult(_error_payload(f"查询技能失败: {type(exc).__name__}"))

        return execute

    def request_skill_selection_executor(run_ctx: Any, dispatch_ctx: Any):
        def execute(args: dict[str, Any]) -> ToolDispatchResult:
            if dispatch_ctx.capability_decision_state.requested_target() is not None:
                return _terminal_result(
                    dispatch_ctx,
                    _error_payload(
                        "本轮已由用户明确选择能力，不能改为候选选择",
                        code="requested_skill_target_mismatch",
                    ),
                    reason="requested_skill_target_mismatch",
                )
            raw_ids = args.get("skill_ids")
            skill_ids = [str(value or "").strip() for value in raw_ids] if isinstance(raw_ids, list) else []
            reason = str(args.get("reason") or "").strip()
            if (
                reason not in {"ambiguous", "confirmation_required"}
                or not 1 <= len(skill_ids) <= 5
                or any(not value for value in skill_ids)
                or len(set(skill_ids)) != len(skill_ids)
            ):
                return _terminal_result(
                    dispatch_ctx,
                    _error_payload("能力选择请求格式无效", code="skill_selection_invalid"),
                    reason="skill_selection_invalid",
                )
            delivered = dispatch_ctx.capability_decision_state.delivered_candidates
            if dispatch_ctx.capability_decision_state.phase != "delivered" or any(
                skill_id not in delivered for skill_id in skill_ids
            ):
                return _terminal_result(
                    dispatch_ctx,
                    _error_payload("只能请求选择上一轮已交付的能力候选", code="skill_selection_not_delivered"),
                    reason="skill_selection_not_delivered",
                )
            current = _project_capabilities(run_ctx, dispatch_ctx)
            selected = [current.get(skill_id) for skill_id in skill_ids]
            if any(
                not isinstance(row, dict)
                or not bool((row.get("availability") or {}).get("can_launch"))
                or str(row.get("resolved_version_id") or "")
                != str(delivered[skill_ids[index]].get("resolved_version_id") or "")
                for index, row in enumerate(selected)
            ):
                return _terminal_result(
                    dispatch_ctx,
                    _error_payload("候选能力已变化，请重新发起请求", code="skill_selection_stale"),
                    reason="skill_selection_stale",
                )
            if reason == "ambiguous" and len(selected) < 2:
                return _terminal_result(
                    dispatch_ctx,
                    _error_payload("歧义选择至少需要两个候选", code="skill_selection_invalid"),
                    reason="skill_selection_invalid",
                )
            if reason == "confirmation_required" and any(
                bool((row.get("availability") or {}).get("can_auto_select")) for row in selected
            ):
                return _terminal_result(
                    dispatch_ctx,
                    _error_payload("自动选择已启用的能力不应进入确认分支", code="skill_selection_invalid"),
                    reason="skill_selection_invalid",
                )
            selection = {
                "reason": reason,
                "candidates": [_selection_candidate(row) for row in selected if isinstance(row, dict)],
            }
            return _terminal_result(
                dispatch_ctx,
                {
                    "ok": True,
                    "code": "skill_selection_required",
                    "selection": selection,
                    "display_title": "请选择能力",
                    "display_summary": f"提供 {len(selection['candidates'])} 个候选",
                },
                reason="selection_required",
            )

        return execute

    def run_skill_executor(run_ctx: Any, dispatch_ctx: Any):
        def execute(args: dict[str, Any]) -> ToolDispatchResult:
            skill_id = str(args.get("skill_id") or "").strip()
            if not skill_id:
                return ToolDispatchResult(_error_payload("run_skill 需要 list_skills 返回的精确 skill_id", code="skill_target_required"))
            if skill_id == DEFAULT_AGENT_SKILL_ID:
                return ToolDispatchResult(_error_payload("不能调用 Default Agent 自身", code="default_agent_self_call_forbidden"))
            try:
                input_text = _clean_text(args.get("input_text"), max_chars=_MAX_INPUT_CHARS, required=True)
            except ValueError:
                return ToolDispatchResult(_error_payload("input_text 不能为空", code="input_text_required"))

            child_run_id = ""
            child_skill_id = ""
            child_skill_name = ""
            try:
                decision = dispatch_ctx.capability_decision_state
                target = decision.frozen_target or _structured_target_from_audit_context(run_ctx)
                if (
                    decision.enabled
                    and isinstance(target, dict)
                    and target.get("source") == "requested"
                    and target.get("skill_id") != skill_id
                ):
                    return _terminal_result(
                        dispatch_ctx,
                        _error_payload(
                            "本轮只能执行用户明确选择的能力",
                            code="requested_skill_target_mismatch",
                        ),
                        reason="requested_skill_target_mismatch",
                    )
                explicit_target = bool(target and target.get("skill_id") == skill_id)
                delivered_candidate = decision.delivered_candidate(skill_id)
                if decision.enabled:
                    if not explicit_target:
                        blocked = decision.discovery_guard_payload()
                        if blocked is not None:
                            return ToolDispatchResult(blocked)
                        if not delivered_candidate or not bool(delivered_candidate.get("can_auto_select")):
                            return _terminal_result(
                                dispatch_ctx,
                                _error_payload(
                                    "该能力不允许隐式自动选择，请请求用户确认",
                                    code="skill_auto_select_not_allowed",
                                ),
                                reason="skill_auto_select_not_allowed",
                            )

                    current_map = _project_capabilities(run_ctx, dispatch_ctx)
                    current_projection = current_map.get(skill_id)
                    current_candidate = (
                        _candidate_from_projection(current_projection)
                        if isinstance(current_projection, dict)
                        else None
                    )
                    if not current_candidate or not current_candidate.get("can_launch"):
                        return _terminal_result(
                            dispatch_ctx,
                            _error_payload("能力已不可用，请重新发起请求", code="skill_candidate_stale"),
                            reason="skill_candidate_stale",
                        )
                    if explicit_target:
                        if current_candidate.get("resolved_version_id") != target.get("skill_version_id"):
                            return _terminal_result(
                                dispatch_ctx,
                                _error_payload("已指定能力版本发生变化，请重新选择", code="skill_candidate_stale"),
                                reason="skill_candidate_stale",
                            )
                    elif (
                        current_candidate.get("resolved_version_id") != delivered_candidate.get("resolved_version_id")
                        or not current_candidate.get("can_auto_select")
                    ):
                        return _terminal_result(
                            dispatch_ctx,
                            _error_payload("能力候选或授权状态已变化，请重新发起请求", code="skill_candidate_stale"),
                            reason="skill_candidate_stale",
                        )
                    if current_candidate.get("execution_route") == "entry_shell":
                        return _terminal_result(
                            dispatch_ctx,
                            {
                                "ok": True,
                                "code": "entry_shell_required",
                                "entry_shell": _selection_candidate(current_projection),
                                "display_title": "请在能力入口继续",
                                "display_summary": current_candidate.get("skill_name") or skill_id,
                            },
                            reason="entry_shell_required",
                        )

                resolution = _resolve_skill_by_id_result(
                    dispatch_ctx.host_conn,
                    skill_id=skill_id,
                    user_id=run_ctx.user_id,
                    is_admin=run_ctx.is_admin,
                )
                row = resolution.row
                if not row:
                    target = skill_id
                    payload = _error_payload(resolution.message or f"未找到可调用技能: {target}", code=resolution.code)
                    if resolution.candidates:
                        payload["candidates"] = resolution.candidates
                    payload["target"] = target
                    return _terminal_result(dispatch_ctx, payload, reason="skill_candidate_stale")
                if str(row.get("skill_id") or "") == DEFAULT_AGENT_SKILL_ID:
                    return ToolDispatchResult(_error_payload("不能调用 Default Agent 自身", code="default_agent_self_call_forbidden"))
                child_skill_id = str(row.get("skill_id") or "")
                child_skill_name = str(row.get("skill_name") or "")

                version = row.get("version") if isinstance(row.get("version"), dict) else None
                if not version:
                    return _terminal_result(
                        dispatch_ctx,
                        _error_payload(f"技能 {row['skill_name']} 没有可运行的已发布版本", code="skill_version_not_found"),
                        reason="skill_candidate_stale",
                    )
                if not _version_is_runnable(version):
                    return _terminal_result(
                        dispatch_ctx,
                        _error_payload(
                            f"技能 {row['skill_name']} 运行时未就绪（runtime_status={version.get('runtime_status')})",
                            code="runtime_not_ready",
                        ),
                        reason="skill_candidate_stale",
                    )

                include_current_files = bool(args.get("include_current_files", True))
                runtime_file_ids = _runtime_file_ids_from_audit_context(run_ctx) if include_current_files else []
                raw_contract_value = version.get("launch_contract_json")
                raw_contract = (
                    dict(raw_contract_value)
                    if isinstance(raw_contract_value, dict)
                    else loads_json(raw_contract_value, {})
                )
                if decision.enabled:
                    try:
                        validate_launch_input_files(
                            dispatch_ctx.host_conn,
                            file_ids=runtime_file_ids,
                            launch_contract_snapshot=raw_contract if isinstance(raw_contract, dict) else None,
                            require_explicit_contract_when_files=not explicit_target,
                            enabled=True,
                        )
                    except LaunchInputValidationError as exc:
                        payload = _error_payload(str(exc), code="skill_input_contract_mismatch")
                        payload["validation"] = exc.detail
                        return _terminal_result(
                            dispatch_ctx,
                            payload,
                            reason="skill_input_contract_mismatch",
                        )

                try:
                    ordinal = dispatch_ctx.orchestration_state.reserve_child_run()
                except ValueError as exc:
                    return _terminal_result(
                        dispatch_ctx,
                        _error_payload(str(exc), code="child_run_budget_exceeded"),
                        reason="child_run_budget_exceeded",
                    )

                child_run_id = str(uuid.uuid4())
                dispatch_ctx.emit(
                    "child_skill_started",
                    "running",
                    "开始调用子技能",
                    payload={
                        "display_title": "开始调用子技能",
                        "display_summary": row.get("skill_name") or row.get("skill_id"),
                        "skill_id": row.get("skill_id"),
                        "skill_name": row.get("skill_name"),
                        "child_run_id": child_run_id,
                        "budget": dispatch_ctx.orchestration_state.snapshot(),
                    },
                )
                chat_session_id = _chat_session_id_from_audit_context(run_ctx)
                options_override: dict[str, Any] = {
                    "_source": "default_agent_child_skill",
                    "_caller_role": run_ctx.effective_role,
                    "parent_agent_run_id": run_ctx.run_id,
                    "parent_agent_source": _source_from_audit_context(run_ctx),
                    "child_run_ordinal": ordinal,
                }
                if chat_session_id:
                    options_override["chat_session_id"] = chat_session_id

                from app.services.general_task_service import run_skill_sync

                child_status = "success"
                status_row: dict[str, Any] = {}
                with get_conn() as child_conn:
                    result = run_skill_sync(
                        child_conn,
                        skill_id=row["skill_id"],
                        version=version,
                        input_text=input_text,
                        user_id=run_ctx.user_id,
                        is_admin=run_ctx.is_admin,
                        safe_mode=False,
                        runtime_file_ids=runtime_file_ids,
                        run_id_override=child_run_id,
                        lifecycle_enforcement="active_published",
                        run_purpose="agent_child_skill",
                        options_override=options_override,
                        parent_run_id=run_ctx.run_id,
                        model_override=run_ctx.model_override,
                    )
                    status_row = fetch_one(
                        child_conn,
                        """SELECT status, error_text
                           FROM general_runs WHERE run_id = %s""",
                        (child_run_id,),
                    ) or {}
                    if status_row and status_row.get("status"):
                        child_status = str(status_row.get("status") or "").strip() or child_status

                from app.services.chat_inline_artifact_service import (
                    bridge_run_artifacts_to_session,
                    build_skill_tool_result,
                )

                child_ok = child_status == "success"
                if child_ok:
                    response = build_skill_tool_result(row["skill_name"], result)
                else:
                    error_summary = str(
                        status_row.get("error_text")
                        or result.get("error")
                        or "子技能未成功完成"
                    ).strip()[-_MAX_CHILD_ERROR_CHARS:]
                    response = {
                        "skill_name": row["skill_name"],
                        "output": "",
                        "output_format": "text",
                        "runtime_mode": result.get("runtime_mode", "default"),
                        "run_id": result.get("run_id") or child_run_id,
                        "error": error_summary,
                        "error_summary": error_summary,
                    }
                    if result.get("warnings"):
                        response["warnings"] = list(result.get("warnings") or [])
                child_title = "子技能调用完成" if child_ok else "子技能调用未完成"
                response.update(
                    {
                        "ok": child_ok,
                        "child_run_id": result.get("run_id") or child_run_id,
                        "skill_id": row.get("skill_id"),
                        "skill_name": row.get("skill_name"),
                        "status": child_status,
                        "display_title": child_title,
                        "display_summary": f"{row.get('skill_name')} · {child_status}",
                    }
                )
                if chat_session_id and child_ok:
                    try:
                        with get_conn() as bridge_conn:
                            metas = bridge_run_artifacts_to_session(
                                bridge_conn,
                                session_id=chat_session_id,
                                user_id=run_ctx.user_id,
                                run_id=str(response.get("child_run_id") or ""),
                                skill_name=row["skill_name"],
                                tool_result_payload=response,
                            )
                            bridge_conn.commit()
                        if metas:
                            response["artifact_metas"] = metas
                    except Exception:
                        response.setdefault("warnings", []).append("child_artifact_bridge_failed")

                dispatch_ctx.emit(
                    "child_skill_finished",
                    "done" if response.get("ok") else "error",
                    "子技能调用完成" if response.get("ok") else "子技能调用未完成",
                    payload={
                        "display_title": "子技能调用完成" if response.get("ok") else "子技能调用未完成",
                        "display_summary": response.get("display_summary"),
                        "skill_id": row.get("skill_id"),
                        "skill_name": row.get("skill_name"),
                        "child_run_id": response.get("child_run_id"),
                        "status": response.get("status"),
                        "budget": dispatch_ctx.orchestration_state.snapshot(),
                    },
                )
                return _terminal_result(
                    dispatch_ctx,
                    response,
                    reason="child_skill_success" if response.get("ok") else "child_skill_failed",
                )
            except ValueError as exc:
                if child_run_id:
                    dispatch_ctx.emit(
                        "child_skill_finished",
                        "error",
                        "子技能调用失败",
                        detail=str(exc)[:200],
                        payload={
                            "display_title": "子技能调用失败",
                            "display_summary": child_skill_name or child_skill_id,
                            "skill_id": child_skill_id,
                            "skill_name": child_skill_name,
                            "child_run_id": child_run_id,
                            "status": "error",
                            "budget": dispatch_ctx.orchestration_state.snapshot(),
                        },
                    )
                    try:
                        with get_conn() as failure_conn:
                            child_snapshot = _load_child_terminal_snapshot(
                                failure_conn,
                                child_run_id,
                            )
                    except Exception:
                        child_snapshot = {}
                    return _terminal_result(
                        dispatch_ctx,
                        _child_failure_payload(
                            child_run_id=child_run_id,
                            skill_id=child_skill_id,
                            skill_name=child_skill_name,
                            error=exc,
                            snapshot=child_snapshot,
                        ),
                        reason="child_skill_failed",
                    )
                return _terminal_result(
                    dispatch_ctx,
                    _error_payload(f"技能执行失败: {str(exc)}", code="child_run_failed"),
                    reason="child_skill_failed",
                )
            except Exception as exc:  # noqa: BLE001
                if child_run_id:
                    dispatch_ctx.emit(
                        "child_skill_finished",
                        "error",
                        "子技能调用失败",
                        detail=str(exc)[:200],
                        payload={
                            "display_title": "子技能调用失败",
                            "display_summary": child_skill_name or child_skill_id,
                            "skill_id": child_skill_id,
                            "skill_name": child_skill_name,
                            "child_run_id": child_run_id,
                            "status": "error",
                            "budget": dispatch_ctx.orchestration_state.snapshot(),
                        },
                    )
                    try:
                        with get_conn() as failure_conn:
                            child_snapshot = _load_child_terminal_snapshot(
                                failure_conn,
                                child_run_id,
                            )
                    except Exception:
                        child_snapshot = {}
                    return _terminal_result(
                        dispatch_ctx,
                        _child_failure_payload(
                            child_run_id=child_run_id,
                            skill_id=child_skill_id,
                            skill_name=child_skill_name,
                            error=exc,
                            snapshot=child_snapshot,
                        ),
                        reason="child_skill_failed",
                    )
                return _terminal_result(
                    dispatch_ctx,
                    _error_payload(f"技能执行失败: {str(exc)[:200]}", code="child_run_failed"),
                    reason="child_skill_failed",
                )

        return execute

    return {
        LIST_SKILLS_TOOL_NAME: ToolBuilder(
            schema=_list_skills_schema(),
            build_executor=list_skills_executor,
            display_projection=display_list_skills,
        ),
        REQUEST_SKILL_SELECTION_TOOL_NAME: ToolBuilder(
            schema=_request_skill_selection_schema(),
            build_executor=request_skill_selection_executor,
            display_projection=display_request_skill_selection,
        ),
        RUN_SKILL_TOOL_NAME: ToolBuilder(
            schema=_run_skill_schema(),
            build_executor=run_skill_executor,
            display_projection=display_run_skill,
        ),
    }
