from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from app.core.database import fetch_all, fetch_one, get_conn
from app.services.default_agent_chat_service import default_agent_substrate_exclusion_sql
from app.services.default_agent_constants import DEFAULT_AGENT_SKILL_ID
from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec

LIST_SKILLS_TOOL_NAME = "list_skills"
RUN_SKILL_TOOL_NAME = "run_skill"
ORCHESTRATION_TOOL_NAMES = (LIST_SKILLS_TOOL_NAME, RUN_SKILL_TOOL_NAME)

_DEFAULT_LIST_LIMIT = 20
_MAX_LIST_LIMIT = 50
_MAX_INPUT_CHARS = 24_000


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


def _escape_like(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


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


def display_run_skill(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, str]:
    payload = payload if isinstance(payload, dict) else {}
    target = str(args.get("skill_name") or args.get("skill_id") or "").strip()
    status = str(payload.get("status") or "").strip()
    summary = target or "调用现有 Skill"
    if status:
        summary = f"{summary} · {status}"
    return {"display_title": "调用子技能", "display_summary": summary}


def _is_dev_skill(row: dict[str, Any]) -> bool:
    name = str(row.get("skill_name") or "").lower()
    return name.startswith("test-") or name.startswith("restricted ")


def _visibility_sql_for_run(
    *,
    skill_alias: str,
    user_id: str,
    is_admin: bool,
) -> tuple[str, list[Any]]:
    from app.services.visibility_policy import visibility_where

    role = "admin" if is_admin else "viewer"
    vis_sql, vis_params = visibility_where(
        user_id=user_id,
        role=role,
        table_alias=skill_alias,
    )
    prefix = f"{skill_alias}." if skill_alias else ""
    install_sql = (
        "EXISTS ("
        "SELECT 1 FROM skill_installs si_visible "
        f"WHERE si_visible.installed_skill_id = {prefix}skill_id "
        "AND si_visible.user_id IN ('system', 'default', %s) "
        "AND si_visible.status = 'active'"
        ")"
    )
    return f"(({vis_sql}) OR {install_sql})", [*vis_params, user_id]


def _callable_skill_sql(skill_alias: str = "s") -> str:
    prefix = f"{skill_alias}." if skill_alias else ""
    return f"{prefix}execution_profile = 'general_flexible'"


def _version_is_runnable(version: dict[str, Any] | None) -> bool:
    if not version:
        return False
    runtime_mode = version.get("runtime_mode") or "default"
    return runtime_mode != "deep_agent" or version.get("runtime_status") == "ready"


def _resolve_skill_by_id(conn: Any, *, skill_id: str, user_id: str, is_admin: bool) -> dict[str, Any] | None:
    return _resolve_skill_by_id_result(
        conn,
        skill_id=skill_id,
        user_id=user_id,
        is_admin=is_admin,
    ).row


def _resolve_skill_by_id_result(conn: Any, *, skill_id: str, user_id: str, is_admin: bool) -> _SkillResolution:
    visibility_sql, visibility_params = _visibility_sql_for_run(
        skill_alias="s",
        user_id=user_id,
        is_admin=is_admin,
    )
    row = fetch_one(
        conn,
        f"""
        SELECT s.skill_id, s.skill_name
          FROM skills s
         WHERE s.skill_id = %s
           AND {_callable_skill_sql('s')}
           AND s.status = 'published'
           AND NULLIF(BTRIM(s.archived_at), '') IS NULL
           AND {default_agent_substrate_exclusion_sql(skill_alias='s', version_alias='sv_default_agent_orch_by_id')}
           AND {visibility_sql}
         LIMIT 1
        """,
        (skill_id, *visibility_params),
    )
    if row:
        return _SkillResolution(row=row)
    return _diagnose_skill_by_id(
        conn,
        skill_id=skill_id,
        user_id=user_id,
        is_admin=is_admin,
    )


def _diagnose_skill_by_id(conn: Any, *, skill_id: str, user_id: str, is_admin: bool) -> _SkillResolution:
    skill = fetch_one(
        conn,
        f"""
        SELECT s.skill_id, s.skill_name, s.status, s.archived_at, s.execution_profile
          FROM skills s
         WHERE s.skill_id = %s
           AND {default_agent_substrate_exclusion_sql(skill_alias='s', version_alias='sv_default_agent_orch_diag_by_id')}
         LIMIT 1
        """,
        (skill_id,),
    )
    if not skill:
        return _SkillResolution(
            code="skill_not_found",
            message=f"未找到技能: {skill_id}",
        )
    visibility_sql, visibility_params = _visibility_sql_for_run(
        skill_alias="s",
        user_id=user_id,
        is_admin=is_admin,
    )
    visible = fetch_one(
        conn,
        f"SELECT 1 FROM skills s WHERE s.skill_id = %s AND {visibility_sql} LIMIT 1",
        (skill_id, *visibility_params),
    )
    if not visible:
        return _SkillResolution(
            code="skill_not_visible",
            message="当前用户不可见或无权调用该技能",
        )
    if skill.get("status") != "published" or skill.get("archived_at"):
        return _SkillResolution(
            code="skill_not_published",
            message=f"技能 {skill.get('skill_name') or skill_id} 不是已发布状态",
        )

    version = _load_runnable_version(conn, skill_id=skill_id, user_id=user_id)
    if not version:
        return _SkillResolution(
            code="skill_version_not_found",
            message=f"技能 {skill.get('skill_name') or skill_id} 没有可运行的已发布版本",
        )
    if not _version_is_runnable(version):
        return _SkillResolution(
            code="runtime_not_ready",
            message=f"技能 {skill.get('skill_name') or skill_id} 运行时未就绪（runtime_status={version.get('runtime_status')})",
        )
    return _SkillResolution(
        code="skill_not_callable",
        message=f"技能 {skill.get('skill_name') or skill_id} 不是 Default Agent 可调用的通用能力",
    )


def _resolve_skill_by_name(conn: Any, *, skill_name: str, user_id: str, is_admin: bool) -> dict[str, Any] | None:
    return _resolve_skill_by_name_result(
        conn,
        skill_name=skill_name,
        user_id=user_id,
        is_admin=is_admin,
    ).row


def _resolve_skill_by_name_result(conn: Any, *, skill_name: str, user_id: str, is_admin: bool) -> _SkillResolution:
    escaped = _escape_like(skill_name)
    visibility_sql, visibility_params = _visibility_sql_for_run(
        skill_alias="s",
        user_id=user_id,
        is_admin=is_admin,
    )
    rows = fetch_all(
        conn,
        f"""
        SELECT s.skill_id, s.skill_name
          FROM skills s
         WHERE {_callable_skill_sql('s')}
           AND s.status = 'published'
           AND NULLIF(BTRIM(s.archived_at), '') IS NULL
           AND {default_agent_substrate_exclusion_sql(skill_alias='s', version_alias='sv_default_agent_orch_by_name')}
           AND {visibility_sql}
           AND s.skill_name ILIKE %s ESCAPE '\\'
         ORDER BY
           CASE WHEN s.skill_name ILIKE %s ESCAPE '\\' THEN 0
                WHEN s.skill_name ILIKE %s ESCAPE '\\' THEN 1
                ELSE 2 END,
           s.updated_at DESC
         LIMIT 5
        """,
        (*visibility_params, f"%{escaped}%", escaped, f"{escaped}%"),
    )
    exact_matches = [
        row for row in rows
        if str(row.get("skill_name") or "").casefold() == skill_name.casefold()
    ]
    if len(exact_matches) > 1:
        candidates = [
            {"skill_id": row.get("skill_id"), "skill_name": row.get("skill_name")}
            for row in exact_matches[:5]
        ]
        return _SkillResolution(
            code="skill_name_ambiguous",
            message=f"找到多个同名可调用技能，请改用 skill_id: {skill_name}",
            candidates=candidates,
        )
    if rows:
        return _SkillResolution(row=rows[0])
    return _diagnose_skill_by_name(
        conn,
        skill_name=skill_name,
        user_id=user_id,
        is_admin=is_admin,
    )


def _diagnose_skill_by_name(conn: Any, *, skill_name: str, user_id: str, is_admin: bool) -> _SkillResolution:
    escaped = _escape_like(skill_name)
    skill = fetch_one(
        conn,
        f"""
        SELECT s.skill_id, s.skill_name, s.status, s.archived_at, s.execution_profile
          FROM skills s
         WHERE s.skill_name ILIKE %s ESCAPE '\\'
           AND {default_agent_substrate_exclusion_sql(skill_alias='s', version_alias='sv_default_agent_orch_diag_by_name')}
         ORDER BY
           CASE WHEN s.skill_name ILIKE %s ESCAPE '\\' THEN 0
                WHEN s.skill_name ILIKE %s ESCAPE '\\' THEN 1
                ELSE 2 END,
           s.status = 'published' DESC,
           s.updated_at DESC
         LIMIT 1
        """,
        (f"%{escaped}%", escaped, f"{escaped}%"),
    )
    if not skill:
        return _SkillResolution(
            code="skill_not_found",
            message=f"未找到技能: {skill_name}",
        )
    return _diagnose_skill_by_id(
        conn,
        skill_id=str(skill.get("skill_id") or ""),
        user_id=user_id,
        is_admin=is_admin,
    )


def _load_runnable_version(conn: Any, *, skill_id: str, user_id: str) -> dict[str, Any] | None:
    install = fetch_one(
        conn,
        """SELECT installed_version_id, pin_version
             FROM skill_installs
            WHERE installed_skill_id = %s
              AND user_id IN ('system', 'default', %s)
              AND status = 'active'
            ORDER BY (user_id = %s) DESC
            LIMIT 1""",
        (skill_id, user_id, user_id),
    )
    pinned_version_id = install.get("installed_version_id") if install and install.get("pin_version") else None
    if pinned_version_id:
        return fetch_one(
            conn,
            "SELECT * FROM skill_versions WHERE skill_version_id = %s AND (bundle_status IS NULL OR bundle_status = 'ready')",
            (pinned_version_id,),
        )
    return fetch_one(
        conn,
        "SELECT * FROM skill_versions WHERE skill_id = %s AND is_published = 1 "
        "AND (bundle_status IS NULL OR bundle_status = 'ready') "
        "ORDER BY created_at DESC, skill_version_id DESC LIMIT 1",
        (skill_id,),
    )


def _load_effective_runnable_versions(conn: Any, *, skill_ids: list[str], user_id: str) -> dict[str, dict[str, Any]]:
    clean_ids: list[str] = []
    for value in skill_ids:
        skill_id = str(value or "").strip()
        if skill_id and skill_id not in clean_ids:
            clean_ids.append(skill_id)
    if not clean_ids:
        return {}

    install_rows = fetch_all(
        conn,
        """
        SELECT DISTINCT ON (installed_skill_id)
               installed_skill_id AS skill_id, installed_version_id, pin_version
          FROM skill_installs
         WHERE installed_skill_id = ANY(%s)
           AND user_id IN ('system', 'default', %s)
           AND status = 'active'
         ORDER BY installed_skill_id, (user_id = %s) DESC
        """,
        (clean_ids, user_id, user_id),
    )
    installs = {str(row.get("skill_id") or ""): row for row in install_rows}
    pinned_version_ids = [
        str(row.get("installed_version_id") or "").strip()
        for row in installs.values()
        if row.get("pin_version") and str(row.get("installed_version_id") or "").strip()
    ]
    pinned_versions: dict[str, dict[str, Any]] = {}
    if pinned_version_ids:
        rows = fetch_all(
            conn,
            "SELECT * FROM skill_versions WHERE skill_version_id = ANY(%s) "
            "AND (bundle_status IS NULL OR bundle_status = 'ready')",
            (pinned_version_ids,),
        )
        pinned_versions = {str(row.get("skill_version_id") or ""): row for row in rows}

    latest_skill_ids = [
        skill_id
        for skill_id in clean_ids
        if not (installs.get(skill_id) and installs[skill_id].get("pin_version"))
    ]
    latest_versions: dict[str, dict[str, Any]] = {}
    if latest_skill_ids:
        rows = fetch_all(
            conn,
            """
            SELECT DISTINCT ON (skill_id) *
              FROM skill_versions
             WHERE skill_id = ANY(%s)
               AND is_published = 1
               AND (bundle_status IS NULL OR bundle_status = 'ready')
             ORDER BY skill_id, created_at DESC, skill_version_id DESC
            """,
            (latest_skill_ids,),
        )
        latest_versions = {str(row.get("skill_id") or ""): row for row in rows}

    versions: dict[str, dict[str, Any]] = {}
    for skill_id in clean_ids:
        install = installs.get(skill_id)
        if install and install.get("pin_version"):
            pinned_version_id = str(install.get("installed_version_id") or "").strip()
            version = pinned_versions.get(pinned_version_id)
        else:
            version = latest_versions.get(skill_id)
        if version:
            versions[skill_id] = version
    return versions


def _list_skills_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": LIST_SKILLS_TOOL_NAME,
            "description": "List visible published yxdp2 Skills that the Default Agent may call.",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "Optional search keyword."},
                    "limit": {"type": "integer", "default": _DEFAULT_LIST_LIMIT},
                },
            },
        },
    }


def _run_skill_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": RUN_SKILL_TOOL_NAME,
            "description": (
                "Run one existing yxdp2 Skill as a child run. Provide an explicit skill_id "
                "or skill_name from list_skills; auto-match is not supported."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_id": {"type": "string", "description": "Exact skill_id from list_skills."},
                    "skill_name": {"type": "string", "description": "Skill name when skill_id is unavailable."},
                    "input_text": {"type": "string", "description": "Instruction to pass to the child Skill."},
                    "include_current_files": {
                        "type": "boolean",
                        "default": True,
                        "description": "Inherit current uploaded files visible to the Default Agent.",
                    },
                },
                "required": ["input_text"],
            },
        },
    }


def build_orchestration_tool_specs() -> list[ToolSpec]:
    return [
        ToolSpec(LIST_SKILLS_TOOL_NAME, Realm.HOST_ORCHESTRATION, "read", False, False, required_context=("user_id",)),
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
                from app.services.skill_service import list_skills

                rows = list_skills(
                    dispatch_ctx.host_conn,
                    active_published=True,
                    keyword=keyword,
                    user_id=run_ctx.user_id,
                    role="admin" if run_ctx.is_admin else "viewer",
                )
                skill_ids = [str(row.get("skill_id") or "").strip() for row in rows if row.get("skill_id")]
                runnable_ids: set[str] = set()
                descriptions: dict[str, str] = {}
                runtime_modes: dict[str, str] = {}
                if skill_ids:
                    callable_rows = fetch_all(
                        dispatch_ctx.host_conn,
                        f"""
                        SELECT s.skill_id
                          FROM skills s
                         WHERE s.skill_id = ANY(%s)
                           AND {_callable_skill_sql('s')}
                        """,
                        (skill_ids,),
                    )
                    callable_ids = [str(row.get("skill_id") or "") for row in callable_rows if row.get("skill_id")]
                    effective_versions = _load_effective_runnable_versions(
                        dispatch_ctx.host_conn,
                        skill_ids=callable_ids,
                        user_id=run_ctx.user_id,
                    )
                    for skill_id, version in effective_versions.items():
                        if not _version_is_runnable(version):
                            continue
                        runnable_ids.add(skill_id)
                        runtime_modes[skill_id] = str(version.get("runtime_mode") or "default")
                        if version.get("clinical_intent"):
                            descriptions[skill_id] = str(version.get("clinical_intent") or "")[:240]

                skills: list[dict[str, Any]] = []
                for row in rows:
                    skill_id = str(row.get("skill_id") or "").strip()
                    if not skill_id or skill_id == DEFAULT_AGENT_SKILL_ID or _is_dev_skill(row):
                        continue
                    item = {
                        "skill_id": skill_id,
                        "skill_name": row.get("skill_name") or "",
                        "skill_code": row.get("skill_code") or "",
                        "category": row.get("skill_category") or "",
                        "review_type": row.get("applicable_review_type") or "",
                        "runtime_mode": runtime_modes.get(skill_id) or row.get("runtime_mode") or "default",
                        "runnable": skill_id in runnable_ids,
                    }
                    desc = descriptions.get(skill_id) or row.get("clinical_intent") or ""
                    if desc:
                        item["description"] = str(desc)[:240]
                    skills.append(item)
                skills.sort(key=lambda item: (0 if item.get("runnable") else 1, str(item.get("skill_name") or "")))
                capped = skills[:limit]
                return ToolDispatchResult(
                    {
                        "ok": True,
                        "skills": capped,
                        "total": len(skills),
                        "truncated": len(skills) > limit,
                        "budget": dispatch_ctx.orchestration_state.snapshot(),
                        "display_title": "已列出可用技能",
                        "display_summary": f"{len(capped)}/{len(skills)} 个可见技能",
                    }
                )
            except Exception as exc:  # noqa: BLE001
                return ToolDispatchResult(_error_payload(f"查询技能失败: {type(exc).__name__}"))

        return execute

    def run_skill_executor(run_ctx: Any, dispatch_ctx: Any):
        def execute(args: dict[str, Any]) -> ToolDispatchResult:
            skill_id = str(args.get("skill_id") or "").strip()
            skill_name = str(args.get("skill_name") or "").strip()
            if not skill_id and not skill_name:
                return ToolDispatchResult(_error_payload("run_skill 需要显式 skill_id 或 skill_name；不支持自动匹配", code="skill_target_required"))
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
                resolution = _SkillResolution()
                if skill_id:
                    resolution = _resolve_skill_by_id_result(
                        dispatch_ctx.host_conn,
                        skill_id=skill_id,
                        user_id=run_ctx.user_id,
                        is_admin=run_ctx.is_admin,
                    )
                if resolution.row is None and skill_name:
                    resolution = _resolve_skill_by_name_result(
                        dispatch_ctx.host_conn,
                        skill_name=skill_name,
                        user_id=run_ctx.user_id,
                        is_admin=run_ctx.is_admin,
                    )
                row = resolution.row
                if not row:
                    target = skill_id or skill_name
                    payload = _error_payload(resolution.message or f"未找到可调用技能: {target}", code=resolution.code)
                    if resolution.candidates:
                        payload["candidates"] = resolution.candidates
                    payload["target"] = target
                    return ToolDispatchResult(payload)
                if str(row.get("skill_id") or "") == DEFAULT_AGENT_SKILL_ID:
                    return ToolDispatchResult(_error_payload("不能调用 Default Agent 自身", code="default_agent_self_call_forbidden"))
                child_skill_id = str(row.get("skill_id") or "")
                child_skill_name = str(row.get("skill_name") or "")

                version = _load_runnable_version(
                    dispatch_ctx.host_conn,
                    skill_id=row["skill_id"],
                    user_id=run_ctx.user_id,
                )
                if not version:
                    return ToolDispatchResult(_error_payload(f"技能 {row['skill_name']} 没有可运行的已发布版本", code="skill_version_not_found"))
                if not _version_is_runnable(version):
                    return ToolDispatchResult(
                        _error_payload(
                            f"技能 {row['skill_name']} 运行时未就绪（runtime_status={version.get('runtime_status')})",
                            code="runtime_not_ready",
                        )
                    )

                try:
                    ordinal = dispatch_ctx.orchestration_state.reserve_child_run()
                except ValueError as exc:
                    return ToolDispatchResult(_error_payload(str(exc), code="child_run_budget_exceeded"))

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
                include_current_files = bool(args.get("include_current_files", True))
                runtime_file_ids = _runtime_file_ids_from_audit_context(run_ctx) if include_current_files else []
                chat_session_id = _chat_session_id_from_audit_context(run_ctx)
                options_override: dict[str, Any] = {
                    "_source": "default_agent_child_skill",
                    "parent_agent_run_id": run_ctx.run_id,
                    "parent_agent_source": _source_from_audit_context(run_ctx),
                    "child_run_ordinal": ordinal,
                }
                if chat_session_id:
                    options_override["chat_session_id"] = chat_session_id

                from app.services.general_task_service import run_skill_sync

                child_status = "success"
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
                    )
                    status_row = fetch_one(
                        child_conn,
                        "SELECT status FROM general_runs WHERE run_id = %s",
                        (child_run_id,),
                    )
                    if status_row and status_row.get("status"):
                        child_status = str(status_row.get("status") or "").strip() or child_status

                from app.services.chat_inline_artifact_service import (
                    bridge_run_artifacts_to_session,
                    build_skill_tool_result,
                )

                response = build_skill_tool_result(row["skill_name"], result)
                child_ok = child_status == "success"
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
                if chat_session_id:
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
                return ToolDispatchResult(response)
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
                return ToolDispatchResult(_error_payload(f"技能执行失败: {str(exc)}", code="child_run_failed"))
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
                return ToolDispatchResult(_error_payload(f"技能执行失败: {str(exc)[:200]}", code="child_run_failed"))

        return execute

    return {
        LIST_SKILLS_TOOL_NAME: ToolBuilder(
            schema=_list_skills_schema(),
            build_executor=list_skills_executor,
            display_projection=display_list_skills,
        ),
        RUN_SKILL_TOOL_NAME: ToolBuilder(
            schema=_run_skill_schema(),
            build_executor=run_skill_executor,
            display_projection=display_run_skill,
        ),
    }
