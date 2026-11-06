from __future__ import annotations

import re
from copy import deepcopy
import uuid
from dataclasses import dataclass
from typing import Any

from app.core.database import bounded_run_connection, fetch_all, fetch_one, get_conn, loads_json, utc_now_iso
from app.services.launch_input_validator import LaunchInputValidationError, validate_launch_input_files
from app.services.default_agent_capability_service import resolve_default_agent_execution_route
from app.services.default_agent_constants import DEFAULT_AGENT_SKILL_ID
from app.services.launch_contract_service import (
    COMPLETION_ERROR_MISSING,
    resolve_version_completion_contract,
)
from app.services.tool_runtime.registry import BudgetClass, Realm, ToolBuilder, ToolDispatchResult, ToolSpec
from app.services.agent_material_prepare_policy import NO_MATCH, NO_MATCH_TEXT, discovery_only

LIST_SKILLS_TOOL_NAME = "list_skills"
RUN_SKILL_TOOL_NAME = "run_skill"
REQUEST_SKILL_SELECTION_TOOL_NAME = "request_skill_selection"
CAPABILITY_SELECTION_OUTPUT = "请选择一个能力继续。"
ORCHESTRATION_TOOL_NAMES = (
    LIST_SKILLS_TOOL_NAME,
    REQUEST_SKILL_SELECTION_TOOL_NAME,
    RUN_SKILL_TOOL_NAME,
)

_DEFAULT_LIST_LIMIT = 20
_MAX_LIST_LIMIT = 50
_MAX_INPUT_CHARS = 24_000
_MAX_CHILD_ERROR_CHARS = 500
_DISCOVERY_GENERIC_ACTION_TERMS = {
    "生成",
    "制作",
    "创建",
    "执行",
    "处理",
}
_ASCII_CJK_BOUNDARY = re.compile(
    r"(?<=[A-Za-z0-9])(?=[\u3400-\u9fff])|(?<=[\u3400-\u9fff])(?=[A-Za-z0-9])"
)

# Default Agent capability discovery has one effective ceiling. Anything wider
# stays "truncated/discovery incomplete" and costs one narrower retry instead of
# producing a silently cut CTA.
CAPABILITY_DISCOVERY_MAX_CANDIDATES = 20
# Capability discovery must partition the complete focused result before it
# decides whether a candidate is executable. The library currently has fewer
# rows than this ceiling; keeping the fetch size explicit also makes a future
# larger catalog fail closed as `capability_discovery_truncated` instead of
# silently classifying an incomplete page as unavailable.
_CAPABILITY_DISCOVERY_FETCH_PAGE_SIZE = 10_000

CAPABILITY_CHANGE_CODE = "capability_change_requires_user_selection"
CAPABILITY_ALREADY_EXECUTED_CODE = "capability_already_executed_successfully"
CAPABILITY_RETRY_NOT_ALLOWED_CODE = "capability_retry_not_allowed_config_failure"

HOST_PRE_DISPATCH_DECISION_SOURCE = "host_pre_dispatch_multiple_candidates"
HOST_PRE_DISPATCH_SELECTION_TERMINAL_REASON = "host_pre_dispatch_selection_required"
HOST_PRE_DISPATCH_SELECTION_WARNING = "capability_decision_host_pre_dispatch_selection"
CAPABILITY_SELECTION_TERMINAL_REASONS = frozenset({
    NO_MATCH,
    "selection_required",
    "entry_shell_required",
    HOST_PRE_DISPATCH_SELECTION_TERMINAL_REASON,
})

COMPLETION_CONTRACT_TERMINAL_REASON = "skill_completion_contract_unavailable"
_COMPLETION_CONTRACT_REASON_TEXT = {
    "completion_contract_missing": "尚未声明宿主可验证的完成契约",
    "completion_contract_legacy": "仍使用旧版启动契约，尚未迁移完成契约",
    "completion_contract_invalid": "完成契约不合法",
    "completion_validator_unavailable": "完成契约声明的校验器没有宿主实现",
}


def is_capability_selection_control(
    *,
    tool_name: str,
    receipt_status: str,
    effect_committed: bool,
    termination_eligible: bool,
    result: dict[str, Any],
    business_refs: list[Any] | tuple[Any, ...] | None,
    artifact_refs: list[Any] | tuple[Any, ...] | None,
    capability_executed: bool,
    child_run_exists: bool,
) -> bool:
    """Recognize a durable, side-effect-free capability selection control.

    A succeeded ``run_skill`` receipt is otherwise an actual child result and
    must keep passing the strict child-result contract.  This predicate is the
    sole narrow exception shared by finalization, completion, and Chat
    hydration; callers remain responsible for proving ``child_run_exists``
    from the current run and invocation identity.
    """

    if (
        receipt_status != "succeeded"
        or effect_committed is not True
        or termination_eligible is not False
        or capability_executed is not False
        or child_run_exists is not False
        or business_refs
        or artifact_refs
        or result.get("control") != "request_user_selection"
        or result.get("terminal") is not True
        or "child_run_id" in result
    ):
        return False

    expected = {
        LIST_SKILLS_TOOL_NAME: (NO_MATCH, NO_MATCH),
        REQUEST_SKILL_SELECTION_TOOL_NAME: (
            "skill_selection_required",
            "selection_required",
        ),
        RUN_SKILL_TOOL_NAME: (
            "host_capability_selection_required",
            HOST_PRE_DISPATCH_SELECTION_TERMINAL_REASON,
        ),
    }.get(tool_name)
    if expected is None or (
        str(result.get("code") or ""),
        str(result.get("terminal_reason") or ""),
    ) != expected:
        return False

    selection = result.get("selection")
    candidates = selection.get("candidates") if isinstance(selection, dict) else None
    if tool_name == LIST_SKILLS_TOOL_NAME:
        budget = result.get('budget')
        if not isinstance(budget, dict):
            return False
        used, maximum = budget.get('list_skills_calls'), budget.get('max_list_skills_calls')
        return bool(result.get('ok') is True and result.get('skills') == []
                    and result.get('truncated') is False and result.get('output') == NO_MATCH_TEXT
                    and discovery_only(selection) and selection.get('reason') == 'no_match'
                    and candidates == [] and type(used) is int and type(maximum) is int
                    and maximum > 0 and used >= maximum)
    if not isinstance(candidates, list) or not candidates:
        return False
    return all(
        isinstance(candidate, dict)
        and bool(str(candidate.get("skill_id") or "").strip())
        and bool(str(candidate.get("skill_version_id") or "").strip())
        and bool(str(candidate.get("action") or "").strip())
        and isinstance(candidate.get("validated_target"), dict)
        and bool(candidate["validated_target"])
        and _selection_content_source(candidate.get("content_source")) is not None
        for candidate in candidates
    )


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


def _normalize_discovery_query(value: Any) -> str:
    """Keep capability nouns when the model joins them to generic CJK verbs.

    The public capability search splits on whitespace. Model queries such as
    ``PPT生成`` therefore became one literal token and matched only a Skill
    whose description happened to contain that exact phrase, hiding the other
    PPT capabilities. Split ASCII/CJK boundaries and drop generic action terms
    when a more specific capability term is present.
    """

    raw = str(value or "").strip()
    if not raw:
        return ""
    separated = _ASCII_CJK_BOUNDARY.sub(" ", raw)
    tokens = [
        token
        for token in re.split(r"[\s,，;；|/]+", separated)
        if token
    ]
    focused = [
        token
        for token in tokens
        if token.lower() not in _DISCOVERY_GENERIC_ACTION_TERMS
    ]
    return " ".join(focused or tokens)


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


def _completion_contract_error_payload(
    skill_label: str,
    error_code: str,
    *,
    detail: str = "",
) -> dict[str, Any]:
    """Config-class refusal: the capability cannot be delegated at all.

    Not retryable, so the parent must not spend its second child slot on it —
    a missing or invalid completion contract is an authoring problem that a
    re-run cannot fix.
    """
    code = str(error_code or COMPLETION_ERROR_MISSING).strip() or COMPLETION_ERROR_MISSING
    explanation = _COMPLETION_CONTRACT_REASON_TEXT.get(code, "完成契约不可用")
    payload = _error_payload(
        f"能力 {skill_label} {explanation}，Default Agent 不能调用；请改用该能力自身的入口，"
        "或由作者补齐完成契约后重试",
        code=code,
    )
    payload["failure_class"] = "config"
    payload["retryable"] = False
    payload["completion_contract_status"] = code
    if detail:
        payload["detail"] = detail[:500]
    return payload


def _terminal_result(dispatch_ctx: Any, payload: dict[str, Any], *, reason: str) -> ToolDispatchResult:
    state = dispatch_ctx.capability_decision_state
    state.terminalize(reason)
    payload["terminal"] = True
    payload["terminal_reason"] = reason
    return ToolDispatchResult(payload)


def _capability_observation_result(
    dispatch_ctx: Any,
    payload: dict[str, Any],
    *,
    skill_id: str,
    outcome: str,
) -> ToolDispatchResult:
    """Return a finished child run to the parent loop as an observation.

    Success and non-cancelled failure are both facts the parent must see and act
    on, not the end of the turn. The decision state still records the execution
    so the guards can keep native side effects closed after a failure.
    """
    dispatch_ctx.capability_decision_state.record_capability_execution(
        skill_id=skill_id,
        outcome=outcome,
        retryable=bool(payload.get("retryable", True)),
        failure_code=str(payload.get("error_code") or ""),
    )
    payload.pop("terminal", None)
    payload.pop("terminal_reason", None)
    payload["capability_outcome"] = outcome
    return ToolDispatchResult(payload)


def _load_child_terminal_snapshot(conn: Any, child_run_id: str) -> dict[str, Any]:
    if not child_run_id:
        return {}
    row = fetch_one(
        conn,
        """SELECT status, error_text, trace_json
           FROM general_runs
           WHERE run_id = %s""",
        (child_run_id,),
    )
    return dict(row) if isinstance(row, dict) else {}


def _child_completion_failure_metadata(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """Read the child's own completion verdict off its persisted trace.

    The child failure path raises before returning a result dict, so the run row
    is the only place this metadata survives. No new column: the runtime writes
    the verdict into the trace payload it already persists.
    """
    persisted = snapshot if isinstance(snapshot, dict) else {}
    raw_trace = persisted.get("trace_json")
    trace = raw_trace if isinstance(raw_trace, dict) else loads_json(raw_trace, {})
    agent_trace = trace.get("agent_trace") if isinstance(trace, dict) else None
    completion = (
        agent_trace.get("completion_contract") if isinstance(agent_trace, dict) else None
    )
    if not isinstance(completion, dict):
        return {}
    error_code = str(completion.get("error_code") or "").strip()
    if not error_code:
        return {}
    return {
        "error_code": error_code,
        "failure_class": str(completion.get("failure_class") or "") or None,
        # Absent metadata must not silently forfeit the existing retry slot, so
        # only an explicit False turns retry off.
        "retryable": completion.get("retryable") is not False,
        "completion_contract_status": str(completion.get("status") or "") or None,
    }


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
    payload.update(_child_completion_failure_metadata(persisted))
    return payload


def _child_exception_result(
    dispatch_ctx: Any,
    *,
    child_run_id: str,
    skill_id: str,
    skill_name: str,
    error: BaseException,
) -> ToolDispatchResult:
    """Project a child run that raised after it was already started.

    The persisted child row is the authority on what happened, so cancellation
    still terminates the turn while an ordinary failure comes back as an
    observation the parent must report.
    """
    try:
        with get_conn() as failure_conn:
            child_snapshot = _load_child_terminal_snapshot(failure_conn, child_run_id)
    except Exception:  # noqa: BLE001
        child_snapshot = {}
    payload = _child_failure_payload(
        child_run_id=child_run_id,
        skill_id=skill_id,
        skill_name=skill_name,
        error=error,
        snapshot=child_snapshot,
    )
    if str(payload.get("status") or "") == "cancelled":
        return _terminal_result(dispatch_ctx, payload, reason="child_skill_failed")
    return _capability_observation_result(
        dispatch_ctx,
        payload,
        skill_id=skill_id,
        outcome="failed",
    )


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


def _prepare_mode(run_ctx: Any) -> bool:
    return (run_ctx.audit_source_context or {}).get('composer_skill_mode') == 'prepare'


def _prepare_rows(rows, run_ctx, dispatch_ctx):
    if not _prepare_mode(run_ctx):
        return rows
    from types import SimpleNamespace
    from app.services.skill_material_requirements_service import material_requirements
    from app.services.default_agent_capability_service import derive_default_agent_capability_action
    result = []
    for raw in rows:
        row = dict(raw)
        try:
            row['material_requirements'] = material_requirements(dispatch_ctx.host_conn,
                skill_id=row['skill_id'], version_id=row.get('resolved_version_id'),
                current_user=SimpleNamespace(user_id=run_ctx.user_id, role=run_ctx.effective_role))
        except ValueError:
            # Revocation or a changed/unpublished version cannot become a card.
            continue
        row['capability_action'] = derive_default_agent_capability_action(row, composer_skill_mode='prepare')
        result.append(row)
    return result


def _selection_rows(rows, run_ctx):
    if not _prepare_mode(run_ctx):
        return rows[:CAPABILITY_DISCOVERY_MAX_CANDIDATES]
    # Keep the discovery set intact; only the public fallback is bounded.
    return sorted(rows, key=lambda r: not (r.get('material_requirements') or {}).get('chat_prepare_supported'))[:3]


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
        for row in _prepare_rows(projection.get("items") or [], run_ctx, dispatch_ctx)
        if str(row.get("skill_id") or "").strip()
    }


def _candidate_from_projection(row: dict[str, Any]) -> dict[str, Any]:
    display = row.get("display") if isinstance(row.get("display"), dict) else {}
    availability = row.get("availability") if isinstance(row.get("availability"), dict) else {}
    capability_action = (
        row.get("capability_action")
        if isinstance(row.get("capability_action"), dict)
        else {}
    )
    action = str(capability_action.get("action") or "unavailable").strip()
    candidate = {
        "skill_id": str(row.get("skill_id") or "").strip(),
        "skill_name": str(display.get("name") or "").strip(),
        "description": str((row.get("material_requirements") or {}).get("description") or display.get("description") or "")[:240],
        **({'material_requirements': row['material_requirements']} if 'material_requirements' in row else {}),
        "category": display.get("category") or "",
        "tags": list(display.get("tags") or []),
        "can_launch": bool(availability.get("can_launch")),
        # Delegation, not launch, is what this tool is deciding. A legacy Skill
        # keeps its manual entry (can_launch) but is not a runnable Child until
        # it declares a host-verified completion contract.
        "runnable": action in {"inline", "dedicated"},
        "can_delegate": bool(availability.get("can_delegate")),
        "delegate_reason": availability.get("delegate_reason"),
        "completion_contract": row.get("completion_contract") or {},
        "can_auto_select": bool(availability.get("can_auto_select")),
        "availability_reason": availability.get("reason"),
        "auto_select_reason": availability.get("auto_select_reason"),
        "resolved_version_id": str(row.get("resolved_version_id") or "").strip(),
        "execution_route": row.get("execution_route") or "child_run",
        "preferred_entry_shell": row.get("preferred_entry_shell"),
        "launch_contract": row.get("launch_contract") or {},
        "output_object_types": row.get("output_object_types") or [],
        "action": action,
        "action_reason": capability_action.get("reason"),
        "validated_target": capability_action.get("target"),
        "launch_summary": capability_action.get("launch_summary"),
        "warning": capability_action.get("warning"),
    }
    if 'material_requirements' in row:
        # Prepare discovery is public recommendation metadata. Neither the model
        # nor a persisted tool result needs execution config or schema keys.
        for key in ('launch_contract', 'completion_contract', 'output_object_types'):
            candidate.pop(key, None)
    return candidate


def _stable_ids(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    result: list[str] = []
    for value in values:
        clean = str(value or "").strip()
        if clean and clean not in result:
            result.append(clean)
    return result


def _content_source_inventory(run_ctx: Any, conn: Any | None = None) -> dict[str, Any] | None:
    audit = run_ctx.audit_source_context if isinstance(run_ctx.audit_source_context, dict) else {}
    context = audit.get("content_work_context")
    if not isinstance(context, dict):
        return None
    answer = context.get("previous_answer")
    candidates = [item for item in (context.get("artifact_candidates") or []) if isinstance(item, dict)]
    inventory = {
        "previous_answer": (
            {
                "available": True,
                "message_id": str(answer.get("message_id") or ""),
                "source_text_sha256": str(answer.get("source_text_sha256") or ""),
            }
            if isinstance(answer, dict) and answer.get("source_text")
            else {"available": False}
        ),
        "artifacts": [
            {
                "artifact_id": str(item.get("artifact_id") or ""),
                "title": str(item.get("title") or ""),
                "artifact_version": int(item.get("artifact_version") or 1),
            }
            for item in candidates[:10]
        ],
        "artifacts_complete": context.get("artifact_candidates_complete") is True,
        "unique_artifact_leaf_id": context.get("unique_artifact_leaf_id"),
    }
    if conn is not None:
        from app.services.chat_content_work_context_service import list_current_evidence_results

        evidence_limit_hits = []
        inventory["current_evidence"] = list_current_evidence_results(
            conn,
            parent_run_id=str(run_ctx.run_id or ""),
            session_id=str(audit.get("chat_session_id") or ""),
            user_id=str(run_ctx.user_id or ""),
            limit_hits=evidence_limit_hits,
        )
        if evidence_limit_hits:
            inventory['limit_hits'] = evidence_limit_hits
    return inventory


def _selection_handoff_context(run_ctx: Any, dispatch_ctx: Any) -> dict[str, Any]:
    """Project only request/files/scope lineage needed by a fresh task.

    The message row restores upload/reference origin; no parent answer, tool
    result, completion output, or evidence payload is selected or returned.
    """

    audit = run_ctx.audit_source_context if isinstance(run_ctx.audit_source_context, dict) else {}
    upload_ids: list[str] = []
    referenced_ids: list[str] = []
    row = fetch_one(
        dispatch_ctx.host_conn,
        """SELECT turn.turn_id,message.attachment_ids_json,message.referenced_ids_json
             FROM chat_agent_turns turn
             JOIN chat_messages message ON message.message_id=turn.user_message_id
            WHERE turn.dispatch_context_json->>'runtime_run_id'=%s
              AND turn.chat_session_id=%s
            LIMIT 1""",
        (str(run_ctx.run_id or ""), str(audit.get("chat_session_id") or "")),
    )
    if row:
        upload_ids = _stable_ids(loads_json(row.get("attachment_ids_json"), []))
        referenced_ids = [
            value
            for value in _stable_ids(loads_json(row.get("referenced_ids_json"), []))
            if value not in set(upload_ids)
        ]
    runtime_ids = _runtime_file_ids_from_audit_context(run_ctx)
    accounted = set(upload_ids) | set(referenced_ids)
    upload_ids.extend(value for value in runtime_ids if value not in accounted)
    kb_scope = run_ctx.kb_scope if isinstance(run_ctx.kb_scope, dict) else {}
    content_context = audit.get("content_work_context")
    origin_turn_id = str(
        (content_context or {}).get("origin_turn_id")
        if isinstance(content_context, dict)
        else ""
    ).strip()
    if not origin_turn_id and row:
        origin_turn_id = str(row.get("turn_id") or "").strip()
    return {
        "parent_run_id": str(run_ctx.run_id or ""),
        "parent_session_id": str(audit.get("chat_session_id") or ""),
        "original_request": str(
            audit.get("execution_request") or audit.get("current_user_message") or ""
        ),
        "selection_source_turn_id": origin_turn_id,
        "file_ids": upload_ids,
        "referenced_file_ids": referenced_ids,
        "selected_document_ids": _stable_ids(kb_scope.get("doc_ids")),
        "selected_collection_ids": _stable_ids(kb_scope.get("collection_ids")),
    }


def _selection_content_source(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    kind = str(value.get("kind") or "").strip()
    allowed = (
        {"kind", "artifact_id"}
        if kind == "artifact"
        else {"kind", "result_refs"}
        if kind == "current_evidence"
        else {"kind"}
    )
    if kind not in {"request", "previous_answer", "current_evidence", "artifact"} or set(value) - allowed:
        return None
    artifact_id = str(value.get("artifact_id") or "").strip()
    if kind != "artifact" and artifact_id:
        return None
    raw_refs = value.get("result_refs")
    result_refs = (
        [str(item or "").strip() for item in raw_refs]
        if kind == "current_evidence" and isinstance(raw_refs, list)
        else []
    )
    if kind == "current_evidence" and raw_refs is not None and (
        not isinstance(raw_refs, list)
        or not 1 <= len(result_refs) <= 8
        or any(not item for item in result_refs)
        or len(set(result_refs)) != len(result_refs)
    ):
        return None
    return {
        "kind": kind,
        **({"artifact_id": artifact_id} if artifact_id else {}),
        **({"result_refs": result_refs} if result_refs else {}),
    }


def _effective_run_skill_content_source(
    args: dict[str, Any], run_ctx: Any
) -> dict[str, Any] | None:
    """Keep a Host-confirmed source authoritative for the selected Skill turn.

    The model chooses a semantic source on an initial turn. After the user has
    confirmed a visible Skill candidate, that choice is frozen by the Host in
    the continuation context. The model may omit its optional copy or send a
    stale alternative, but neither may downgrade verified evidence to request
    text or a previous answer.
    """

    audit = (
        run_ctx.audit_source_context
        if isinstance(run_ctx.audit_source_context, dict)
        else {}
    )
    confirmed = _selection_content_source(audit.get("selected_content_source"))
    if confirmed is not None:
        return confirmed
    if "content_source" in args:
        return _selection_content_source(args.get("content_source"))
    return {"kind": "request"}


def _selection_candidate(
    row: dict[str, Any],
    *,
    handoff_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    candidate = _candidate_from_projection(row)
    selected = {
        "skill_id": candidate["skill_id"],
        "skill_version_id": candidate["resolved_version_id"],
        "skill_name": candidate["skill_name"],
        "description": candidate["description"],
        'category': candidate['category'],
        **({'material_requirements': candidate['material_requirements']} if 'material_requirements' in candidate else {}),
        "action": candidate["action"],
        "validated_target": candidate["validated_target"],
        "launch_summary": candidate["launch_summary"],
        "warning": candidate["warning"],
        "execution_route": candidate["execution_route"],
        "preferred_entry_shell": candidate["preferred_entry_shell"],
    }
    if handoff_context and handoff_context.get("selection_source_turn_id"):
        selected["selection_source_turn_id"] = str(
            handoff_context["selection_source_turn_id"]
        )
    if handoff_context and isinstance(handoff_context.get("content_source"), dict):
        selected["content_source"] = dict(handoff_context["content_source"])
    if candidate["action"] == "dedicated" and handoff_context:
        selected["handoff_context"] = dict(handoff_context)
    return selected


def _candidate_is_actionable(candidate: dict[str, Any]) -> bool:
    """Whether this row can be handed to a Default Agent this turn.

    ``can_launch`` is the manual-entry permission. A Child hand-off additionally
    needs a valid delegation contract and a pinned runnable Version. Keep this
    predicate in one place so listing, counts, and the delivered snapshot agree.
    """

    if not candidate.get("can_launch"):
        return False
    if not str(candidate.get("resolved_version_id") or "").strip():
        return False
    if (candidate.get('material_requirements') or {}).get('chat_prepare_supported') is True:
        return True  # Formal launch permission; delegation is never used in prepare mode.
    target = candidate.get("validated_target")
    if not isinstance(target, dict):
        return False
    action = str(candidate.get("action") or "")
    if action == "inline":
        completion = (
            candidate.get("completion_contract")
            if isinstance(candidate.get("completion_contract"), dict)
            else {}
        )
        return (
            bool(candidate.get("can_delegate"))
            and str(completion.get("status") or "") == "valid_v3"
            and str(target.get("kind") or "") == "current_task"
            and str(target.get("transport") or "") == "messages"
        )
    if action == "dedicated":
        return str(target.get("kind") or "") in {
            "pinned_skill_chat",
            "case_workspace",
            "run_page",
        }
    return False


def _candidate_unavailable_reason(candidate: dict[str, Any]) -> str:
    """Return a bounded audit reason, never a raw model/catalog message."""

    if not candidate.get("can_launch"):
        return str(candidate.get("availability_reason") or "launch_unavailable")[:80]
    if not str(candidate.get("resolved_version_id") or "").strip():
        return "version_unavailable"
    return str(
        candidate.get("action_reason")
        or candidate.get("delegate_reason")
        or "delegation_unavailable"
    )[:80]


def _unavailable_reason_counts(candidates: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for candidate in candidates:
        reason = _candidate_unavailable_reason(candidate)
        counts[reason] = counts.get(reason, 0) + 1
    return counts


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
    if code == "capability_discovery_empty":
        return {
            "display_title": "未匹配到能力",
            "display_summary": str(payload.get("display_summary") or "请换更宽的关键词重试"),
            "suppress_suffix": True,
        }
    if code == "capability_discovery_unavailable":
        return {
            "display_title": "相关能力暂不可自动执行",
            "display_summary": str(
                payload.get("display_summary")
                or "匹配到相关能力，但当前没有可委派的自动执行版本；请换关键词重试"
            ),
            "suppress_suffix": True,
        }
    if code == "capability_discovery_existing_candidates":
        return {
            "display_title": "已找到可用能力",
            "display_summary": str(
                payload.get("display_summary") or "已有可自动执行能力，请从已有候选中选择"
            ),
            "suppress_suffix": True,
        }
    if code == "capability_execution_unavailable":
        return {
            "display_title": "当前不可自动执行",
            "display_summary": str(
                payload.get("display_summary")
                or "匹配到相关能力，但当前没有可由助手自动执行的版本，请使用对应专用入口"
            ),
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


def revalidate_delivered_candidates(
    run_ctx: Any,
    dispatch_ctx: Any,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Revalidate this turn's delivered discovery snapshot. Pure, no side effects.

    Returns the current capability projection keyed by ``skill_id`` and the
    delivered candidates that are still runnable at the exact delivered Version,
    in the original delivered order.

    The set ``S`` is: this turn's delivered snapshot intersected with a current
    inline/dedicated action, unchanged exact Version, unchanged action and
    unchanged host-owned target.

    This does one projection, revalidates, and preserves order. It never reads
    ``decision_path_committed``, never terminalizes, and never builds a payload;
    the host recovery path and the pre-dispatch gate each own their own guards,
    provenance, and terminal state.
    """

    state = dispatch_ctx.capability_decision_state
    current = _project_capabilities(run_ctx, dispatch_ctx)
    ordered: list[dict[str, Any]] = []
    if state.phase != "delivered":
        return current, ordered
    for skill_id, delivered in state.delivered_candidates.items():
        row = current.get(skill_id)
        if not isinstance(row, dict):
            continue
        candidate = _candidate_from_projection(row)
        if not _candidate_is_actionable(candidate):
            continue
        if str(row.get("resolved_version_id") or "") != str(delivered.get("resolved_version_id") or ""):
            continue
        if str(candidate.get("action") or "") != str(delivered.get("action") or ""):
            continue
        if candidate.get("validated_target") != delivered.get("validated_target"):
            continue
        ordered.append(row)
    return current, ordered


def build_host_recovery_selection(run_ctx: Any, dispatch_ctx: Any) -> dict[str, Any] | None:
    """Build an explicit host-owned CTA after the model declines to decide.

    This does not infer semantic fit, parse model prose, or dispatch a Skill.
    It only revalidates the exact delivered snapshot and asks the user to choose.
    """

    state = dispatch_ctx.capability_decision_state
    if (
        not state.enabled
        or state.native_path_user_selected
        or state.phase != "delivered"
        or state.decision_path_committed
        or state.terminal
    ):
        return None

    _current, ordered = revalidate_delivered_candidates(run_ctx, dispatch_ctx)
    if not ordered:
        return None

    handoff = _selection_handoff_context(run_ctx, dispatch_ctx)
    audit = run_ctx.audit_source_context if isinstance(run_ctx.audit_source_context, dict) else {}
    content_source = _selection_content_source(audit.get("selected_content_source"))
    inventory = _content_source_inventory(run_ctx, dispatch_ctx.host_conn)
    if content_source is None and inventory is not None and (
        bool((inventory.get("previous_answer") or {}).get("available"))
        or bool(inventory.get("artifacts"))
        or bool(inventory.get("current_evidence"))
    ):
        # Recovery runs only after the model made no source decision.  When the
        # host knows more than one semantic source could be intended, choosing
        # request/previous_answer/artifact here would silently risk the wrong
        # material. Fail closed and let the caller ask for a fresh decision.
        return None
    handoff["content_source"] = content_source or {"kind": "request"}
    candidates = [
        _selection_candidate(row, handoff_context=handoff)
        for row in _selection_rows(ordered, run_ctx)
    ]
    reason = "ambiguous" if len(candidates) > 1 else "confirmation_required"
    state.terminalize("host_recovery_selection_required")
    return {
        "ok": True,
        "code": "host_capability_selection_required",
        "output": CAPABILITY_SELECTION_OUTPUT,
        "terminal": True,
        "terminal_reason": "host_recovery_selection_required",
        "decision_source": "host_recovery_after_capability_non_decision",
        "model_action": False,
        "selection": {
            "reason": reason,
            "candidates": candidates,
            'more_available': len(ordered) > len(candidates),
        },
        "display_title": "请选择能力",
        "display_summary": f"提供 {len(candidates)} 个已重新校验的候选",
    }


def _host_pre_dispatch_selection(
    run_ctx: Any,
    dispatch_ctx: Any,
    ordered_rows: list[dict[str, Any]],
    *,
    content_source: dict[str, Any],
) -> ToolDispatchResult:
    """Terminal host CTA raised before any child run or Entry Shell handoff.

    Unlike the post-hoc recovery this runs while the model *is* acting, so it
    carries its own provenance and emits its own progress event instead of
    relying on the run_skill display projection.
    """

    handoff = _selection_handoff_context(run_ctx, dispatch_ctx)
    handoff["content_source"] = dict(content_source)
    candidates = [
        _selection_candidate(row, handoff_context=handoff)
        for row in _selection_rows(ordered_rows, run_ctx)
    ]
    reason = "ambiguous" if len(candidates) > 1 else "confirmation_required"
    if not candidates:
        return _terminal_result(dispatch_ctx,
            _error_payload('没有匹配的可用技能，请从技能菜单选择', code='skill_selection_unavailable'),
            reason='skill_selection_unavailable')
    selection = {"reason": reason, "candidates": candidates, 'more_available': len(ordered_rows) > len(candidates)}
    display_summary = f"提供 {len(candidates)} 个已重新校验的候选"
    if HOST_PRE_DISPATCH_SELECTION_WARNING not in dispatch_ctx.warnings:
        dispatch_ctx.warnings.append(HOST_PRE_DISPATCH_SELECTION_WARNING)
    dispatch_ctx.trace_steps.append(
        {
            "step": dispatch_ctx.counters.tool_calls_executed,
            "tool": "capability_selection_required",
            "status": "awaiting_user_selection",
            "decision_source": HOST_PRE_DISPATCH_DECISION_SOURCE,
            "model_action": True,
            "candidate_ids": [candidate["skill_id"] for candidate in candidates],
            "candidate_count": len(candidates),
            "timestamp": utc_now_iso(),
        }
    )
    dispatch_ctx.emit(
        "capability_selection_required",
        "done",
        "请选择能力",
        detail="本轮已交付多个仍可运行的能力，请由你确认",
        payload={
            "selection": selection,
            "decision_source": HOST_PRE_DISPATCH_DECISION_SOURCE,
            "model_action": True,
            "display_title": "请选择能力",
            "display_summary": display_summary,
        },
    )
    return _terminal_result(
        dispatch_ctx,
        {
            "ok": True,
            "code": "host_capability_selection_required",
            "output": CAPABILITY_SELECTION_OUTPUT,
            "decision_source": HOST_PRE_DISPATCH_DECISION_SOURCE,
            "model_action": True,
            "selection": selection,
            "display_title": "请选择能力",
            "display_summary": display_summary,
        },
        reason=HOST_PRE_DISPATCH_SELECTION_TERMINAL_REASON,
    )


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
                "If the user names a Skill exactly, pass that complete name verbatim instead of "
                "shortening it to a broader category keyword. "
                f"Discovery returns at most {CAPABILITY_DISCOVERY_MAX_CANDIDATES} candidates. "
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
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": CAPABILITY_DISCOVERY_MAX_CANDIDATES,
                        "default": _DEFAULT_LIST_LIMIT,
                    },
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
                "returned by list_skills; names and fuzzy matching are not accepted. "
                "For a task based on the previous answer use content_source.previous_answer; "
                "for one or more Host-verified QFO results use current_evidence with the exact "
                "result_refs returned in content_sources; for editing an already delivered file "
                "use content_source.artifact. Never copy "
                "source text or a filesystem path into arguments to imitate a bound source."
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
                    "content_source": {
                        "oneOf": [
                            {
                                "type": "object",
                                "properties": {"kind": {"const": "request"}},
                                "required": ["kind"],
                                "additionalProperties": False,
                            },
                            {
                                "type": "object",
                                "properties": {"kind": {"const": "previous_answer"}},
                                "required": ["kind"],
                                "additionalProperties": False,
                            },
                            {
                                "type": "object",
                                "properties": {
                                    "kind": {"const": "current_evidence"},
                                    "result_refs": {
                                        "type": "array",
                                        "minItems": 1,
                                        "maxItems": 8,
                                        "uniqueItems": True,
                                        "items": {"type": "string", "minLength": 1},
                                        "description": (
                                            "Host-issued result handles from content_sources.current_evidence. "
                                            "Select one or more exact results; omit for the latest result."
                                        ),
                                    },
                                },
                                "required": ["kind"],
                                "additionalProperties": False,
                            },
                            {
                                "type": "object",
                                "properties": {
                                    "kind": {"const": "artifact"},
                                    "artifact_id": {"type": "string", "minLength": 1},
                                },
                                "required": ["kind"],
                                "additionalProperties": False,
                            },
                        ],
                        "description": "Server-bound source. Omit only when the request is self-contained.",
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
                        "maxItems": CAPABILITY_DISCOVERY_MAX_CANDIDATES,
                        "uniqueItems": True,
                    },
                    "reason": {
                        "type": "string",
                        "enum": ["ambiguous", "confirmation_required"],
                    },
                    "content_source": {
                        "oneOf": [
                            {
                                "type": "object",
                                "properties": {"kind": {"const": "request"}},
                                "required": ["kind"],
                                "additionalProperties": False,
                            },
                            {
                                "type": "object",
                                "properties": {"kind": {"const": "previous_answer"}},
                                "required": ["kind"],
                                "additionalProperties": False,
                            },
                            {
                                "type": "object",
                                "properties": {
                                    "kind": {"const": "current_evidence"},
                                    "result_refs": {
                                        "type": "array",
                                        "minItems": 1,
                                        "maxItems": 8,
                                        "uniqueItems": True,
                                        "items": {"type": "string", "minLength": 1},
                                        "description": (
                                            "Host-issued result handles from completed QFO results. "
                                            "Carry the exact selected set through user confirmation."
                                        ),
                                    },
                                },
                                "required": ["kind", "result_refs"],
                                "additionalProperties": False,
                            },
                            {
                                "type": "object",
                                "properties": {
                                    "kind": {"const": "artifact"},
                                    "artifact_id": {"type": "string", "minLength": 1},
                                },
                                "required": ["kind"],
                                "additionalProperties": False,
                            },
                        ],
                        "description": (
                            "The exact server-bound content source to carry through the user's selection. "
                            "When QFO completed before a confirmation-required Skill, use current_evidence "
                            "with the Host-issued result_refs instead of copying excerpts into request text."
                        ),
                    },
                },
                "required": ["skill_ids", "reason", "content_source"],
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
            requested_target = dispatch_ctx.capability_decision_state.requested_target()
            if requested_target is not None and not _prepare_mode(run_ctx):
                # A client-confirmed target is already frozen by the Host. Do
                # not spend discovery budget or manufacture a second choice;
                # return the same opaque identity so the next model round can
                # issue run_skill while every normal version/ACL gate remains.
                return ToolDispatchResult({
                    "ok": False,
                    "code": "requested_skill_target_required",
                    "error": "The user already selected this capability. Call run_skill directly.",
                    "skill_id": requested_target["skill_id"],
                    "skill_version_id": requested_target["skill_version_id"],
                    "control": "continue",
                    "display_title": "已选择能力",
                    "display_summary": "请直接执行本轮已选择的能力",
                })
            keyword = str(args.get("keyword") or "").strip() or None
            limit = _limit(args.get("limit"))
            if dispatch_ctx.capability_decision_state.enabled:
                limit = min(limit, CAPABILITY_DISCOVERY_MAX_CANDIDATES)
            if LIST_SKILLS_TOOL_NAME in dispatch_ctx.pre_reserved_tools:
                allowed, blocked_payload = True, None
            else:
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

                discovery_enabled = dispatch_ctx.capability_decision_state.enabled
                projection = list_capability_library(
                    dispatch_ctx.host_conn,
                    subject={"user_id": run_ctx.user_id, "role": run_ctx.effective_role},
                    query=_normalize_discovery_query(keyword),
                    page=1,
                    page_size=(
                        _CAPABILITY_DISCOVERY_FETCH_PAGE_SIZE
                        if discovery_enabled
                        else limit
                    ),
                )
                rows = [row for row in (projection.get("items") or []) if isinstance(row, dict)]
                raw_total = int(projection.get("total") or 0)
                # Pagination completeness describes the fetched catalog page.
                # Prepare may discard unpublished/revoked rows; that is a
                # complete eligibility decision, not evidence of a missing page.
                raw_truncated = raw_total > len(rows)
                rows = _prepare_rows(rows, run_ctx, dispatch_ctx)
                if discovery_enabled:
                    # An exact public Skill name/code is an identity choice, not a
                    # semantic-ranking decision. Prefer that single row so an
                    # explicitly named capability does not become an artificial
                    # multi-candidate confirmation merely because search also
                    # returned related Skills. Later authorization, version and
                    # completion-contract checks remain unchanged.
                    exact_keyword = str(keyword or "").strip().casefold()
                    exact_rows = [
                        row
                        for row in rows
                        if exact_keyword
                        and exact_keyword
                        in {
                            str((row.get("display") or {}).get("name") or "")
                            .strip()
                            .casefold(),
                            str(row.get("skill_code") or "").strip().casefold(),
                        }
                    ]
                    if exact_rows:
                        rows = exact_rows
                        raw_total = len(exact_rows)
                        raw_truncated = False
                all_candidates: list[dict[str, Any]] = []
                for row in rows:
                    skill_id = str(row.get("skill_id") or "").strip()
                    if not skill_id or skill_id == DEFAULT_AGENT_SKILL_ID:
                        continue
                    all_candidates.append(_candidate_from_projection(row))

                if discovery_enabled:
                    actionable_candidates = [
                        candidate for candidate in all_candidates if _candidate_is_actionable(candidate)
                    ]
                    inline_candidates = [
                        candidate for candidate in actionable_candidates
                        if candidate.get("action") == "inline"
                    ]
                    dedicated_candidates = [
                        candidate for candidate in actionable_candidates
                        if candidate.get("action") == "dedicated"
                    ]
                    unavailable_candidates = [
                        candidate for candidate in all_candidates if not _candidate_is_actionable(candidate)
                    ]
                    skills = actionable_candidates[:limit]
                    actionable_total = len(actionable_candidates)
                    matched_total = len(all_candidates)
                    unavailable_total = len(unavailable_candidates)
                    inline_total = len(inline_candidates)
                    dedicated_total = len(dedicated_candidates)
                    truncated = raw_truncated or actionable_total > len(skills)
                else:
                    # Preserve the ordinary list_skills catalog semantics for
                    # runtimes that do not use the Default Agent decision gate.
                    skills = all_candidates
                    actionable_total = raw_total
                    matched_total = raw_total
                    unavailable_total = 0
                    inline_total = 0
                    dedicated_total = 0
                    unavailable_candidates = []
                    truncated = raw_truncated
                payload = {
                    "ok": True,
                    "skills": skills,
                    # `total` is deliberately the actionable count when the
                    # decision protocol is active; unavailable matches never
                    # become an apparent selectable candidate count.
                    "total": actionable_total,
                    "truncated": truncated,
                    "matched_total": matched_total,
                    "unavailable_total": unavailable_total,
                    "inline_total": inline_total,
                    "dedicated_total": dedicated_total,
                    "unavailable_reason_counts": _unavailable_reason_counts(unavailable_candidates),
                    "budget": dispatch_ctx.orchestration_state.snapshot(),
                    "display_title": "已列出可用技能",
                    "display_summary": (
                        f"{len(skills)}/{actionable_total} 个可用能力"
                        if discovery_enabled
                        else f"{len(skills)}/{actionable_total} 个可见技能"
                    ),
                }
                if _prepare_mode(run_ctx):
                    payload['selection_policy'] = (
                        'Prepare mode: never execute run_skill. For a material task, choose 1-3 matching '
                        'delivered skill IDs with request_skill_selection, even if can_auto_select=true. '
                        'Selecting only opens the material checklist; the user sends explicitly. '
                        'If nothing matches, report the gap and offer the skill menu.')
                content_sources = _content_source_inventory(run_ctx, dispatch_ctx.host_conn)
                if content_sources is not None:
                    payload["content_sources"] = content_sources
                    if content_sources.get('limit_hits'):
                        payload['limit_hits'] = content_sources['limit_hits']
                if discovery_enabled:
                    decision_state = dispatch_ctx.capability_decision_state
                    budget = dispatch_ctx.orchestration_state
                    retry_available = budget.list_skills_calls < max(
                        1, int(budget.max_list_skills_calls or 1)
                    )
                    existing_snapshot = (
                        decision_state.delivered_candidates
                        or decision_state.pending_candidates
                    )
                    existing_actionable = [
                        dict(candidate)
                        for candidate in existing_snapshot.values()
                        if _candidate_is_actionable(candidate)
                    ]
                    if existing_actionable and (truncated or not skills):
                        # A second semantic query must not erase a valid
                        # actionable snapshot merely because that query hit an
                        # unavailable or absent catalog row. Keep the exact
                        # delivered/pending candidates available for the model
                        # to select or execute.
                        skills = existing_actionable[:limit]
                        payload.update({
                            "ok": True,
                            "code": "capability_discovery_existing_candidates",
                            "skills": skills,
                            "total": len(existing_actionable),
                            "truncated": len(existing_actionable) > len(skills),
                            "display_title": "已找到可用技能",
                            "display_summary": "已有可用能力，请从已有候选中选择",
                        })
                    elif truncated:
                        decision_state.record_discovery_failure()
                        payload.update({
                            "ok": False,
                            "code": "capability_discovery_truncated",
                            "error": "Discovery is incomplete. Retry list_skills once with a narrower keyword.",
                            "display_summary": (
                                f"结果不完整（{len(skills)}/{actionable_total} 个可用能力，"
                                f"匹配 {matched_total} 个），请缩小关键词"
                            ),
                        })
                    elif discovery_only(run_ctx.audit_source_context) and not skills and not retry_available:
                        decision_state.record_pending([])
                        decision_state.terminalize(NO_MATCH)
                        payload.update(ok=True, code=NO_MATCH, terminal=True, terminal_reason=NO_MATCH,
                            output=NO_MATCH_TEXT, display_title='暂无可用技能', display_summary=NO_MATCH_TEXT,
                            selection=dict(reason='no_match', candidates=[], composer_skill_mode='prepare',
                                           composer_intent='material_task'))
                    elif unavailable_candidates and not skills and retry_available:
                        # A matched catalog row is not evidence that it has an
                        # inline or dedicated action. Spend one focused retry
                        # before terminalizing, without manufacturing a CTA.
                        decision_state.record_unavailable_discovery_failure()
                        payload.update({
                            "ok": False,
                            "code": "capability_discovery_unavailable",
                            "error": (
                                "Discovery matched capabilities, but none are currently executable by the "
                                "Default Agent. Retry list_skills once with a focused keyword."
                            ),
                            "display_summary": (
                                f"匹配到 {matched_total} 个相关能力，但当前没有可用动作；请换关键词重试"
                            ),
                        })
                    elif unavailable_candidates and not skills:
                        decision_state.terminalize(
                            "capability_execution_unavailable"
                        )
                        payload.update({
                            "ok": False,
                            "code": "capability_execution_unavailable",
                            "error": (
                                "Matched capabilities are not currently executable by the Default Agent. "
                                "Use the corresponding dedicated entry point or try again later."
                            ),
                            "display_title": "当前不可自动执行",
                            "display_summary": (
                                "匹配到相关能力，但当前没有安全可用的启动方式"
                            ),
                            "terminal": True,
                            "terminal_reason": "capability_execution_unavailable",
                        })
                    elif not skills and decision_state.unavailable_matches_seen:
                        # Once a focused query has established a catalog hit
                        # that is not delegatable, a later empty query is not
                        # proof of absence. Keep native execution closed and
                        # finish with the same deterministic unavailable state.
                        decision_state.terminalize("capability_execution_unavailable")
                        payload.update({
                            "ok": False,
                            "code": "capability_execution_unavailable",
                            "error": (
                                "A prior focused discovery matched capabilities that are not currently "
                                "executable by the Default Agent. Native fallback is not allowed."
                            ),
                            "display_title": "当前不可自动执行",
                            "display_summary": (
                                "已匹配到相关能力，但当前没有安全可用的启动方式"
                            ),
                            "terminal": True,
                            "terminal_reason": "capability_execution_unavailable",
                        })
                    elif not skills and retry_available:
                        # One keyword matching nothing is not evidence that the
                        # platform has no capability. Spend the remaining discovery
                        # call on a different keyword before native execution is
                        # unlocked; a second complete-empty result proves absence.
                        dispatch_ctx.capability_decision_state.record_discovery_failure()
                        payload.update({
                            "ok": False,
                            "code": "capability_discovery_empty",
                            "error": (
                                "Discovery is incomplete: this keyword matched no capability. "
                                "Retry list_skills once with a broader or differently worded keyword "
                                "before native execution."
                            ),
                            "display_summary": "未匹配到能力，请换更宽的关键词重试",
                        })
                    else:
                        dispatch_ctx.capability_decision_state.record_pending(skills)
                        if _prepare_mode(run_ctx) and not skills:
                            payload.update(code='capability_discovery_no_match',
                                display_title='暂无匹配技能',
                                display_summary='暂无匹配的可用技能，可从技能菜单重新选择。')
                return ToolDispatchResult(payload)
            except Exception as exc:  # noqa: BLE001
                if dispatch_ctx.capability_decision_state.enabled:
                    dispatch_ctx.capability_decision_state.record_discovery_failure()
                return ToolDispatchResult(_error_payload(f"查询技能失败: {type(exc).__name__}"))

        return execute

    def request_skill_selection_executor(run_ctx: Any, dispatch_ctx: Any):
        def execute(args: dict[str, Any]) -> ToolDispatchResult:
            requested_target = dispatch_ctx.capability_decision_state.requested_target()
            if requested_target is not None and not _prepare_mode(run_ctx):
                # The model may redundantly ask for a picker after the user has
                # already confirmed one candidate.  That is an invalid model
                # action, but not a terminal task outcome: the Host still has a
                # precise, frozen target and owes the model one chance to issue
                # run_skill.  Keep the target opaque and do not manufacture a
                # second selection or silently execute it here.
                return ToolDispatchResult({
                    "ok": False,
                    "code": "requested_skill_target_required",
                    "error": "The user already selected this capability. Call run_skill directly.",
                    "skill_id": requested_target["skill_id"],
                    "skill_version_id": requested_target["skill_version_id"],
                    "control": "continue",
                    "display_title": "已选择能力",
                    "display_summary": "请直接执行本轮已选择的能力",
                })
            raw_ids = args.get("skill_ids")
            skill_ids = [str(value or "").strip() for value in raw_ids] if isinstance(raw_ids, list) else []
            reason = str(args.get("reason") or "").strip()
            content_source = _selection_content_source(args.get("content_source"))
            if (
                reason not in {"ambiguous", "confirmation_required"}
                or content_source is None
                or not 1 <= len(skill_ids) <= CAPABILITY_DISCOVERY_MAX_CANDIDATES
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
            current, full_candidates = revalidate_delivered_candidates(run_ctx, dispatch_ctx)
            selected = [current.get(skill_id) for skill_id in skill_ids]
            revalidated_ids = {
                str(row.get("skill_id") or "") for row in full_candidates
            }
            if any(
                not isinstance(row, dict)
                or not bool((row.get("availability") or {}).get("can_launch"))
                or str(row.get("resolved_version_id") or "")
                != str(delivered[skill_ids[index]].get("resolved_version_id") or "")
                or skill_ids[index] not in revalidated_ids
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
            if not _prepare_mode(run_ctx) and reason == "confirmation_required" and any(
                _candidate_from_projection(row).get("action") == "inline"
                and bool((row.get("availability") or {}).get("can_auto_select"))
                for row in selected
                if isinstance(row, dict)
            ):
                return _terminal_result(
                    dispatch_ctx,
                    _error_payload("自动选择已启用的能力不应进入确认分支", code="skill_selection_invalid"),
                    reason="skill_selection_invalid",
                )
            handoff = _selection_handoff_context(run_ctx, dispatch_ctx)
            handoff["content_source"] = content_source
            visible_rows = _selection_rows(selected, run_ctx)
            selection = {
                "reason": reason,
                'more_available': len(selected) > len(visible_rows),
                "candidates": [
                    _selection_candidate(row, handoff_context=handoff)
                    for row in visible_rows
                    if isinstance(row, dict)
                ],
            }
            submitted_subset_size = len(selection["candidates"])
            full_candidate_size = len(full_candidates)
            dispatch_ctx.trace_steps.append(
                {
                    "step": dispatch_ctx.counters.tool_calls_executed,
                    "tool": "skill_selection_submitted",
                    "status": "awaiting_user_selection",
                    "decision_source": "model_request_skill_selection",
                    "model_action": True,
                    "reason": reason,
                    "submitted_subset_size": submitted_subset_size,
                    "full_candidate_size": full_candidate_size,
                    "candidate_ids": [
                        candidate["skill_id"] for candidate in selection["candidates"]
                    ],
                    "timestamp": utc_now_iso(),
                }
            )
            return _terminal_result(
                dispatch_ctx,
                {
                    "ok": True,
                    "code": "skill_selection_required",
                    "output": CAPABILITY_SELECTION_OUTPUT,
                    # Kept ahead of the candidate list so both sizes survive the
                    # bounded trace result preview.
                    "submitted_subset_size": submitted_subset_size,
                    "full_candidate_size": full_candidate_size,
                    "selection": selection,
                    "display_title": "请选择能力",
                    "display_summary": f"提供 {submitted_subset_size} 个候选",
                },
                reason="selection_required",
            )

        return execute

    def run_skill_executor(run_ctx: Any, dispatch_ctx: Any):
        def execute(args: dict[str, Any]) -> ToolDispatchResult:
            if _prepare_mode(run_ctx):
                # Before target/default/auto checks, child resolution, budget or side effects.
                _current, rows = revalidate_delivered_candidates(run_ctx, dispatch_ctx)
                return _host_pre_dispatch_selection(run_ctx, dispatch_ctx, rows,
                    content_source={'kind': 'request'})
            decision = dispatch_ctx.capability_decision_state
            if decision.enabled and decision.native_path_user_selected:
                return ToolDispatchResult(decision.capability_declined_payload())
            skill_id = str(args.get("skill_id") or "").strip()
            if not skill_id:
                return ToolDispatchResult(_error_payload("run_skill 需要 list_skills 返回的精确 skill_id", code="skill_target_required"))
            if skill_id == DEFAULT_AGENT_SKILL_ID:
                return ToolDispatchResult(_error_payload("不能调用 Default Agent 自身", code="default_agent_self_call_forbidden"))
            child_run_id = ""
            child_skill_id = ""
            child_skill_name = ""
            try:
                selection_content_source = _effective_run_skill_content_source(args, run_ctx)
                if selection_content_source is None:
                    return _terminal_result(
                        dispatch_ctx,
                        _error_payload(
                            "内容来源必须明确为当前请求、上一条回答、本轮核验证据或指定产物。",
                            code="content_source_missing",
                        ),
                        reason="content_source_missing",
                    )
                if selection_content_source["kind"] == "request":
                    # The resolver validates the frozen request's size/content;
                    # the model argument is used only to record a mismatch.
                    input_text = str(args.get("input_text") or "")
                else:
                    try:
                        input_text = _clean_text(args.get("input_text"), max_chars=_MAX_INPUT_CHARS, required=True)
                    except ValueError:
                        return ToolDispatchResult(_error_payload("input_text 不能为空", code="input_text_required"))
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
                if decision.enabled and decision.capability_executed:
                    # The second child slot exists for exactly one case: retrying
                    # the same capability after it failed. Both other shapes are
                    # refused here — before resolution and before a child run is
                    # reserved — and stay non-terminal, because the parent still
                    # owes the user a final answer.
                    if decision.first_child_skill_id and decision.first_child_skill_id != skill_id:
                        # Switching capability is a new decision that belongs to
                        # the user, not something this turn may take on its own.
                        return ToolDispatchResult(
                            _error_payload(
                                "本轮已执行过一个能力，更换能力需要由用户在下一轮选择",
                                code=CAPABILITY_CHANGE_CODE,
                            )
                        )
                    if decision.capability_outcome == "success":
                        # A successful child result is authoritative. Running it
                        # again would duplicate its side effects and its output.
                        return ToolDispatchResult(
                            _error_payload(
                                "该能力本轮已执行成功，其结果就是最终结果，不能重复执行；"
                                "请基于已有结果完成剩余步骤并作答",
                                code=CAPABILITY_ALREADY_EXECUTED_CODE,
                            )
                        )
                    if not decision.capability_retryable:
                        # Config-class failure: the second child slot exists for
                        # execution failures a re-run could fix. Spending it on an
                        # authoring problem would only reproduce the same failure
                        # and cost the user another child run.
                        payload = _error_payload(
                            "该能力本轮因配置问题失败，重试同一能力不会改变结果；"
                            "请如实说明配置问题，不要重复执行",
                            code=CAPABILITY_RETRY_NOT_ALLOWED_CODE,
                        )
                        payload["failure_class"] = "config"
                        payload["retryable"] = False
                        if decision.capability_failure_code:
                            payload["child_error_code"] = decision.capability_failure_code
                        return ToolDispatchResult(payload)
                target_source = str(target.get("source") or "") if isinstance(target, dict) else ""
                target_matches = bool(target and target.get("skill_id") == skill_id)
                # A `requested` target is this turn's hard binding. A `default`
                # target is only a session preference: it keeps its direct-exec
                # compatibility path until this turn delivers discovery, after
                # which it is gated like any other delivered candidate.
                hard_target = target_matches and (
                    target_source == "requested"
                    or (target_source == "default" and decision.phase != "delivered")
                )
                if decision.enabled:
                    current_map, delivered_runnable = revalidate_delivered_candidates(
                        run_ctx,
                        dispatch_ctx,
                    )
                    if not hard_target:
                        blocked = decision.discovery_guard_payload()
                        if blocked is not None:
                            return ToolDispatchResult(blocked)
                        runnable_ids = [
                            str(row.get("skill_id") or "").strip() for row in delivered_runnable
                        ]
                        if skill_id not in runnable_ids:
                            return _terminal_result(
                                dispatch_ctx,
                                _error_payload(
                                    "该能力不在本轮已交付且仍可运行的候选中，请重新发起请求",
                                    code="skill_candidate_not_delivered",
                                ),
                                reason="skill_candidate_not_delivered",
                            )
                        if len(delivered_runnable) > 1:
                            return _host_pre_dispatch_selection(
                                run_ctx,
                                dispatch_ctx,
                                delivered_runnable,
                                content_source=selection_content_source,
                            )
                        only_candidate = _candidate_from_projection(delivered_runnable[0])
                        if (
                            only_candidate.get("action") != "inline"
                            or not only_candidate.get("can_auto_select")
                        ):
                            return _host_pre_dispatch_selection(
                                run_ctx,
                                dispatch_ctx,
                                delivered_runnable,
                                content_source=selection_content_source,
                            )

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
                    if current_candidate.get("action") != "inline":
                        if current_candidate.get("action") == "dedicated" and isinstance(
                            current_projection, dict
                        ):
                            return _host_pre_dispatch_selection(
                                run_ctx,
                                dispatch_ctx,
                                [current_projection],
                                content_source=selection_content_source,
                            )
                        return _terminal_result(
                            dispatch_ctx,
                            _error_payload(
                                "能力已没有安全可用的启动方式，请重新发起请求",
                                code="skill_candidate_stale",
                            ),
                            reason="skill_candidate_stale",
                        )
                    if not current_candidate.get("can_delegate"):
                        return _terminal_result(
                            dispatch_ctx,
                            _completion_contract_error_payload(
                                current_candidate.get("skill_name") or skill_id,
                                str(current_candidate.get("delegate_reason") or "")
                                or COMPLETION_ERROR_MISSING,
                            ),
                            reason=COMPLETION_CONTRACT_TERMINAL_REASON,
                        )
                    # Non-hard-target dispatch already passed the pre-dispatch gate,
                    # which revalidated membership in S against this same projection.
                    if hard_target and current_candidate.get("resolved_version_id") != target.get(
                        "skill_version_id"
                    ):
                        return _terminal_result(
                            dispatch_ctx,
                            _error_payload("已指定能力版本发生变化，请重新选择", code="skill_candidate_stale"),
                            reason="skill_candidate_stale",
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

                # Authoritative, resolver-owned gate. It runs on every dispatch
                # shape — hard target, delivered candidate, decision state off —
                # and before any child run is reserved, so a config failure never
                # consumes the same-Skill retry slot.
                from app.services.skill_service import resolve_preferred_entry_shell

                completion = resolve_version_completion_contract(version, skill=row)
                if (
                    resolve_default_agent_execution_route(
                        resolve_preferred_entry_shell(row, version)
                    )
                    == "child_run"
                    and not completion.is_valid_v3
                ):
                    return _terminal_result(
                        dispatch_ctx,
                        _completion_contract_error_payload(
                            child_skill_name or child_skill_id,
                            str(completion.error_code or COMPLETION_ERROR_MISSING),
                            detail=completion.detail,
                        ),
                        reason=COMPLETION_CONTRACT_TERMINAL_REASON,
                    )

                include_current_files = bool(args.get("include_current_files", True))
                runtime_file_ids = _runtime_file_ids_from_audit_context(run_ctx) if include_current_files else []
                raw_contract_value = version.get("launch_contract_json")
                raw_contract = (
                    dict(raw_contract_value)
                    if isinstance(raw_contract_value, dict)
                    else loads_json(raw_contract_value, {})
                )
                audit_context = (
                    run_ctx.audit_source_context
                    if isinstance(run_ctx.audit_source_context, dict)
                    else {}
                )
                from app.services.chat_content_work_context_service import (
                    ContentWorkContextError,
                    resolve_content_source,
                )

                try:
                    resolved_source = resolve_content_source(
                        dispatch_ctx.host_conn,
                        context=(
                            audit_context.get("content_work_context")
                            if isinstance(audit_context.get("content_work_context"), dict)
                            else None
                        ),
                        content_source=selection_content_source,
                        input_text=input_text,
                        session_id=_chat_session_id_from_audit_context(run_ctx),
                        user_id=run_ctx.user_id,
                        role=run_ctx.effective_role,
                        launch_contract=raw_contract if isinstance(raw_contract, dict) else None,
                        parent_run_id=str(run_ctx.run_id or ""),
                        frozen_request=(
                            audit_context.get("execution_request")
                            if "execution_request" in audit_context
                            else audit_context.get("current_user_message")
                            if "current_user_message" in audit_context
                            and not audit_context.get("selection_source_turn_id")
                            else None
                        ),
                    )
                except ContentWorkContextError as exc:
                    return _terminal_result(
                        dispatch_ctx,
                        _error_payload(str(exc), code=exc.code),
                        reason=exc.code,
                    )
                input_text = str(resolved_source["input_text"])
                host_artifact_input = resolved_source.get("host_artifact_input")
                if resolved_source.get("runtime_file_ids_mode") == "empty":
                    runtime_file_ids = []
                if decision.enabled:
                    try:
                        validate_launch_input_files(
                            dispatch_ctx.host_conn,
                            file_ids=runtime_file_ids,
                            launch_contract_snapshot=raw_contract if isinstance(raw_contract, dict) else None,
                            require_explicit_contract_when_files=not hard_target,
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
                    ordinal = (
                        dispatch_ctx.orchestration_state.child_runs_started
                        if RUN_SKILL_TOOL_NAME in dispatch_ctx.pre_reserved_tools
                        else dispatch_ctx.orchestration_state.reserve_child_run()
                    )
                except ValueError as exc:
                    budget_payload = _error_payload(str(exc), code="child_run_budget_exceeded")
                    if decision.capability_executed:
                        # A child already produced an observation this turn.
                        # Ending here would discard it together with the honest
                        # answer the parent still owes the user.
                        return ToolDispatchResult(budget_payload)
                    return _terminal_result(
                        dispatch_ctx,
                        budget_payload,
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
                original_request = str(
                    audit_context.get("execution_request")
                    or audit_context.get("current_user_message")
                    or ""
                ).strip()
                if original_request:
                    options_override["original_user_request"] = original_request
                options_override["content_work_context"] = dict(
                    resolved_source["persisted_context"]
                )
                if isinstance(run_ctx.kb_scope, dict):
                    options_override["kb_scope"] = {
                        "doc_ids": _stable_ids(run_ctx.kb_scope.get("doc_ids")),
                        "collection_ids": _stable_ids(
                            run_ctx.kb_scope.get("collection_ids")
                        ),
                    }
                parent_agent_invocation_id = str(
                    (run_ctx.audit_source_context or {}).get("parent_agent_invocation_id") or ""
                ).strip()
                if parent_agent_invocation_id:
                    options_override["parent_agent_invocation_id"] = parent_agent_invocation_id
                if chat_session_id:
                    options_override["chat_session_id"] = chat_session_id

                from app.services.general_task_service import run_skill_sync

                host_budget = audit_context.get('host_skill_runtime_limits', {}).get(str(version.get('skill_version_id')))
                if host_budget is not None:
                    version = {**version, '_runtime_limits': deepcopy(host_budget)}
                child_status = "success"
                status_row: dict[str, Any] = {}
                with bounded_run_connection(get_conn) as child_conn:
                    result = run_skill_sync(
                        child_conn,
                        skill_id=row["skill_id"],
                        version=version,
                        input_text=input_text,
                        user_id=run_ctx.user_id,
                        is_admin=run_ctx.is_admin,
                        safe_mode=False,
                        runtime_file_ids=runtime_file_ids,
                        host_artifact_input=(
                            dict(host_artifact_input)
                            if isinstance(host_artifact_input, dict)
                            else None
                        ),
                        run_id_override=child_run_id,
                        lifecycle_enforcement="active_published",
                        run_purpose="agent_child_skill",
                        options_override=options_override,
                        parent_run_id=(
                            None
                            if _source_from_audit_context(run_ctx) == "pi_default_agent_v1"
                            else run_ctx.run_id
                        ),
                        model_override=run_ctx.model_override,
                    )
                    status_row = fetch_one(
                        child_conn,
                        """SELECT status, error_text, trace_json, skill_version_id
                           FROM general_runs WHERE run_id = %s""",
                        (child_run_id,),
                    ) or {}
                    if status_row and status_row.get("status"):
                        child_status = str(status_row.get("status") or "").strip() or child_status

                from app.services.chat_inline_artifact_service import (
                    bridge_run_artifacts_to_session,
                    build_skill_tool_result,
                    verify_artifact_delivery,
                )

                child_trace = result.get('trace') or {}
                if child_trace.get('agent_trace', child_trace).get('result_submission'):
                    from app.services.common_result_exit_service import adopt_child_result
                    if status_row.get('skill_version_id') != version.get('skill_version_id'):
                        raise ValueError('child_result_version_invalid')
                    result = adopt_child_result(result, run_id=child_run_id,
                        version_id=str(version.get('skill_version_id') or ''))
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
                    # Prefer the runtime's own verdict; fall back to the persisted
                    # trace when the result dict carried none.
                    failure_meta = {
                        key: value
                        for key, value in {
                            "error_code": str(result.get("error_code") or "") or None,
                            "failure_class": str(result.get("failure_class") or "") or None,
                            "retryable": (
                                result.get("retryable")
                                if isinstance(result.get("retryable"), bool)
                                else None
                            ),
                            "completion_contract_status": str(
                                result.get("completion_contract_status") or ""
                            )
                            or None,
                        }.items()
                        if value is not None
                    } or _child_completion_failure_metadata(status_row)
                    response.update(failure_meta)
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
                delivery = {"ok": completion.kind != "artifact", "artifact_metas": []}
                if chat_session_id and child_ok:
                    try:
                        with get_conn() as bridge_conn:
                            parent_invocation_id = str(
                                options_override.get("parent_agent_invocation_id") or ""
                            )
                            parent_message_query = """SELECT message.message_id
                                     FROM chat_agent_turns turn
                                     JOIN chat_messages message
                                       ON message.session_id=turn.chat_session_id
                                      AND message.runtime_ref_id=('turn:' || turn.turn_id || ':parent')
                                    WHERE turn.runtime_run_id=%s
                                      AND turn.chat_session_id=%s"""
                            parent_message_params: tuple[Any, ...] = (
                                run_ctx.run_id,
                                chat_session_id,
                            )
                            if parent_invocation_id:
                                parent_message_query += """
                                      AND EXISTS(
                                            SELECT 1 FROM domain_tool_invocations invocation
                                             WHERE invocation.run_id=turn.runtime_run_id
                                               AND invocation.invocation_id::text=%s
                                               AND invocation.tool_name='run_skill'
                                      )"""
                                parent_message_params = (
                                    *parent_message_params,
                                    parent_invocation_id,
                                )
                            parent_message = fetch_one(
                                bridge_conn,
                                parent_message_query + " LIMIT 1",
                                parent_message_params,
                            )
                            metas = bridge_run_artifacts_to_session(
                                bridge_conn,
                                session_id=chat_session_id,
                                user_id=run_ctx.user_id,
                                run_id=str(response.get("child_run_id") or ""),
                                skill_name=row["skill_name"],
                                tool_result_payload=response,
                                tool_call_message_id=str(
                                    (parent_message or {}).get("message_id") or ""
                                ) or None,
                            )
                            delivery = verify_artifact_delivery(
                                bridge_conn,
                                session_id=chat_session_id,
                                user_id=run_ctx.user_id,
                                role=run_ctx.effective_role,
                                run_id=str(response.get("child_run_id") or ""),
                                completion=completion,
                                tool_call_message_id=str(
                                    (parent_message or {}).get("message_id") or ""
                                ) or None,
                            )
                            bridge_conn.commit()
                        verified_metas = list(delivery.get("artifact_metas") or [])
                        if verified_metas:
                            response["artifact_metas"] = verified_metas
                    except Exception:
                        delivery = {"ok": False, "artifact_metas": []}
                        response.setdefault("warnings", []).append(
                            "child_artifact_bridge_failed"
                        )
                if child_ok and completion.kind == "artifact" and delivery.get("ok") is not True:
                    response.update({
                        "ok": False,
                        "status": "delivery_failed",
                        "child_execution_status": "success",
                        "code": "child_artifact_delivery_failed",
                        "error_code": "child_artifact_delivery_failed",
                        "error": "子技能已生成文件，但尚未交付到当前会话。可直接重试交付，不会重新生成。",
                        "failure_class": "delivery",
                        "retryable": False,
                        "delivery_retryable": True,
                        "display_title": "文件交付失败",
                        "display_summary": f"{row.get('skill_name')} · 可重试交付",
                    })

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
                        "code": response.get("code") or response.get("error_code"),
                        "child_execution_status": response.get("child_execution_status"),
                        "delivery_retryable": response.get("delivery_retryable") is True,
                        "budget": dispatch_ctx.orchestration_state.snapshot(),
                    },
                )
                if child_status == "cancelled":
                    # Cancellation is the user stopping the turn, not an
                    # observation to keep working from.
                    return _terminal_result(
                        dispatch_ctx,
                        response,
                        reason="child_skill_failed",
                    )
                return _capability_observation_result(
                    dispatch_ctx,
                    response,
                    skill_id=str(row.get("skill_id") or skill_id),
                    outcome="success" if response.get("ok") else "failed",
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
                    return _child_exception_result(
                        dispatch_ctx,
                        child_run_id=child_run_id,
                        skill_id=child_skill_id,
                        skill_name=child_skill_name,
                        error=exc,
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
                    return _child_exception_result(
                        dispatch_ctx,
                        child_run_id=child_run_id,
                        skill_id=child_skill_id,
                        skill_name=child_skill_name,
                        error=exc,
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
