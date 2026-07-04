"""MCP tool definitions — 11 tools with unified precheck + audit wrapper."""
from __future__ import annotations

import contextvars
import functools
import inspect
import json
import logging
from typing import Any, Optional

from mcp.server.fastmcp import Context, FastMCP

from app.mcp.acl import check_review_access  # legacy — kept for backward compat, will be deprecated
from app.mcp.audit import write_audit_log_safe
from app.mcp.identity import McpIdentity, resolve_identity
from app.mcp.tool_gate import check_tool_gate

logger = logging.getLogger(__name__)

# Contextvar set by auth middleware, read by tools
mcp_meta_var: contextvars.ContextVar[dict] = contextvars.ContextVar("mcp_meta")


# JSON-RPC error codes per canonical spec
_RPC_CODE_AUTH = -32001       # Authorization failure (IDENTITY_NOT_BOUND, FORBIDDEN, etc.)
_RPC_CODE_BUSINESS = -32002   # Business/execution error (NOT_FOUND, NO_MATCHING_SKILL, etc.)

_RPC_CODE_MAP = {
    "forbidden": _RPC_CODE_AUTH,
    "error": _RPC_CODE_BUSINESS,
}


class McpToolError(Exception):
    """Raised by precheck to signal a controlled rejection."""

    def __init__(self, result_status: str, error_code: str, message: str = ""):
        self.result_status = result_status
        self.error_code = error_code
        self.rpc_code = _RPC_CODE_MAP.get(result_status, _RPC_CODE_BUSINESS)
        super().__init__(message or error_code)


# Maps service-layer ValueError messages to stable MCP error codes.
# Key: prefix of the ValueError message; Value: fixed error_code enum.
# Order matters: first match wins. More specific prefixes before general ones.
_SERVICE_ERROR_MAP: list[tuple[str, str]] = [
    # general_task_service
    ("NO_MATCHING_SKILL", "NO_MATCHING_SKILL"),
    ("skill not found", "SKILL_NOT_FOUND"),
    ("skill_archived_must_restore_first", "SKILL_ARCHIVED"),
    ("skill_drift_repair_required", "SKILL_DRIFT_REPAIR_REQUIRED"),
    ("skill_not_active_published", "SKILL_NOT_ACTIVE_PUBLISHED"),
    ("skill is not a general_flexible", "SKILL_PROFILE_MISMATCH"),
    ("skill is not published", "SKILL_NOT_PUBLISHED"),
    ("skill not installed", "SKILL_NOT_INSTALLED"),
    ("no published skill_version", "SKILL_NO_VERSION"),
    ("skill has no published version", "SKILL_NO_VERSION"),
    # review_service — input validation
    ("skill_ids cannot be empty", "SKILL_IDS_EMPTY"),
    ("no access to skills", "SKILL_ACCESS_DENIED"),
    ("is not an analysis skill", "SKILL_NOT_ANALYSIS"),
    ("is a general task skill", "SKILL_IS_GENERAL_TASK"),
    ("cannot select multiple skills with the same analysis type", "DUPLICATE_ANALYSIS_TYPE"),
    ("review_types cannot be empty", "REVIEW_TYPES_EMPTY"),
    ("unsupported review_types", "REVIEW_TYPES_UNSUPPORTED"),
    ("file_id not found", "FILE_NOT_FOUND"),
    # review_service — skill validation
    ("selected_skill_ids not found", "SELECTED_SKILLS_NOT_FOUND"),
    ("selected skills have no published version", "SELECTED_SKILLS_NO_VERSION"),
    ("selected skills not compatible", "SELECTED_SKILLS_INCOMPATIBLE"),
    # review_service — execution profile
    ("通用技能应通过", "GENERAL_SKILL_WRONG_ENDPOINT"),
    ("execution_profile 必须一致", "EXECUTION_PROFILE_CONFLICT"),  # substring match
    # review_service — strict mode KB binding
    ("strict_mode 已开启，所选技能未绑定", "STRICT_MODE_KB_UNBOUND"),
    ("strict_mode 已开启，但存在 review_type 无可用", "STRICT_MODE_NO_KB_SKILL"),
    # review_service — debug override
    ("debug_override_reason is set but not authorized", "DEBUG_OVERRIDE_UNAUTHORIZED"),
    # review_service — run not found / report
    ("run not found", "RUN_NOT_FOUND"),
    ("doctor report is empty", "REPORT_EMPTY"),
]


def _map_service_error(exc: ValueError) -> McpToolError:
    """Convert a service-layer ValueError to McpToolError with stable error_code.

    The original message is preserved in McpToolError.message for debugging,
    but error_code is always a machine-parseable enum from _SERVICE_ERROR_MAP.
    Unmapped errors fall back to BUSINESS_ERROR.
    """
    msg = str(exc)
    for pattern, code in _SERVICE_ERROR_MAP:
        if pattern in msg:
            return McpToolError("error", code, msg)
    # Unmapped: log original for debugging but don't expose to client
    logger.warning("Unmapped service ValueError (falling back to BUSINESS_ERROR): %s", msg)
    return McpToolError("error", "BUSINESS_ERROR", "Business rule violation")


def _get_mcp_context() -> dict:
    """Get mcp_meta from contextvar (set by auth middleware)."""
    try:
        return mcp_meta_var.get()
    except LookupError:
        raise McpToolError("error", "MCP_META_MISSING", "No MCP meta in context")


def _get_conn():
    """Get a psycopg connection from the pool (same type as service layer).

    Services use psycopg.Connection + %s placeholders (database.py),
    NOT SQLAlchemy engine.connect(). Must match to avoid ObjectNotExecutableError.
    """
    from app.core.database import get_pool
    from psycopg.rows import dict_row
    conn = get_pool().getconn()
    conn.row_factory = dict_row
    return conn


def _mcp_tool_precheck(meta: dict, conn) -> McpIdentity:
    """Resolve identity + check tool gate. Raises McpToolError on failure."""
    im_platform = meta.get("im_platform", "unknown")
    im_user_id = meta.get("im_user_id", "unknown")
    tool_name = meta.get("tool_name", "unknown")
    source_skill = meta.get("source_skill")

    # 1. Resolve identity
    identity = resolve_identity(conn, im_platform=im_platform, im_user_id=im_user_id)
    if identity is None:
        raise McpToolError("forbidden", "IDENTITY_NOT_BOUND")

    # 2. Tool gate
    gate_error = check_tool_gate(
        tool_name=tool_name, role=identity.role, source_skill=source_skill
    )
    if gate_error:
        raise McpToolError("forbidden", gate_error)

    return identity


def mcp_tool_wrapper(tool_name: str):
    """Decorator factory: binds tool_name via closure, wraps with precheck + audit."""
    def decorator(tool_func):
        @functools.wraps(tool_func)
        async def wrapped(**kwargs) -> Any:
            audit_params = {
                "im_platform": "unknown",
                "im_user_id": "unknown",
                "mcp_tool_name": tool_name,
                "source_skill": None,
                "result_status": "error",
                "error_code": "WRAPPER_INIT_FAILED",
            }
            conn = None
            try:
                meta = _get_mcp_context()
                audit_params.update(
                    im_platform=meta.get("im_platform", "unknown"),
                    im_user_id=meta.get("im_user_id", "unknown"),
                    source_skill=meta.get("source_skill"),
                )
                conn = _get_conn()
                identity = _mcp_tool_precheck(meta, conn)
                result = tool_func(conn=conn, identity=identity, **kwargs)
                if inspect.isawaitable(result):
                    result = await result
                audit_params.update(result_status="ok", error_code=None)
                return result
            except McpToolError as e:
                audit_params.update(result_status=e.result_status, error_code=e.error_code)
                # Structured JSON marker for ASGI response rewriter in auth middleware.
                # FastMCP wraps this as CallToolResult(isError=True), then the middleware
                # rewrites it to a proper JSON-RPC error with error.code=-32001/-32002.
                raise ValueError(json.dumps({
                    "_mcp_error": True,
                    "rpc_code": e.rpc_code,
                    "error_code": e.error_code,
                    "result_status": e.result_status,
                    "message": str(e),
                }))
            except Exception as e:
                audit_params.update(result_status="error", error_code=type(e).__name__)
                logger.exception("Unexpected error in MCP tool %s", tool_name)
                # Sanitize: don't leak internal details (SQL, stack traces, etc.)
                raise ValueError(json.dumps({
                    "_mcp_error": True,
                    "rpc_code": _RPC_CODE_BUSINESS,
                    "error_code": "INTERNAL_ERROR",
                    "result_status": "error",
                    "message": "Internal server error",
                }))
            finally:
                write_audit_log_safe(**audit_params)
                if conn is not None:
                    try:
                        from app.core.database import get_pool
                        get_pool().putconn(conn)
                    except Exception:
                        pass
        # Hide internal injected params from MCP schema validation.
        # FastMCP should only validate user-facing tool arguments.
        sig = inspect.signature(tool_func)
        public_params = [
            p for p in sig.parameters.values()
            if p.name not in {"conn", "identity"}
        ]
        wrapped.__signature__ = sig.replace(parameters=public_params)
        return wrapped
    return decorator


import re as _re

# Patterns that may leak PII or internal details in error/warning messages
_REDACT_PATTERNS: list[tuple[_re.Pattern, str]] = [
    # Chinese ID card numbers (18 digits, last may be X) — before phone to avoid partial match
    (_re.compile(r"\d{17}[\dXx]"), "[证件号]"),
    # Chinese mobile phone numbers (13x-19x, 11 digits)
    (_re.compile(r"1[3-9]\d{9}"), "[手机号]"),
    # File system paths (Unix or Windows)
    (_re.compile(r"(?:/[\w.-]+){3,}|[A-Z]:\\(?:[\w.-]+\\){2,}[\w.-]*"), "[路径]"),
    # Chinese names (2-4 chars preceded by common context like 患者/姓名)
    (_re.compile(r"(?:患者|姓名|病人)[：:\s]*[\u4e00-\u9fff]{2,4}"), "[患者信息]"),
]


def _sanitize_messages(values: object, max_items: int = 3, max_len: int = 120) -> list[str]:
    """Best-effort sanitize for IM channel: cap count/length, redact PII, normalize."""
    if values is None:
        src: list = []
    elif isinstance(values, (list, tuple, set)):
        src = list(values)
    elif isinstance(values, str):
        src = [values]
    else:
        src = [values]
    out: list[str] = []
    for item in src[:max_items]:
        text = " ".join(str(item).split())
        for pattern, replacement in _REDACT_PATTERNS:
            text = pattern.sub(replacement, text)
        if len(text) > max_len:
            text = text[:max_len] + "..."
        out.append(text)
    return out


def _strict_mode_summary(detail: dict) -> dict:
    """Strip sensitive findings/evidence/summary for IM channel safety."""
    return {
        "status": detail["status"],
        "final_outcome": detail.get("final_outcome"),
        "overall_risk_level": detail.get("overall_risk_level"),
        "finding_count": len(detail.get("findings", [])),
        "errors": _sanitize_messages(detail.get("errors", [])),
        "warnings": _sanitize_messages(detail.get("warnings", [])),
        "strict_mode": True,
        "strict_mode_hint": "完整报告请在受控 Web 端查看（需登录/鉴权）",
    }


def _mcp_user_dept(conn, identity: McpIdentity) -> tuple[str | None, bool]:
    """Look up MCP user's department and is_department_head from DB."""
    from app.core.database import fetch_one
    row = fetch_one(
        conn,
        "SELECT department, is_department_head FROM users WHERE user_id = %s",
        (identity.platform_user_id,),
    )
    if not row:
        return None, False
    return row.get("department") or None, bool(row.get("is_department_head"))


def get_review_report_core(conn, identity: McpIdentity, run_id: str) -> dict:
    """Core logic of get_review_report — extracted for testability.

    Uses unified review access helper + complete report release gate.
    """
    from app.services.review_service import get_review_detail
    from app.services.review_access_policy import check_review_read_access
    from app.core.config import get_settings
    from app.core.database import fetch_one

    dept, is_head = _mcp_user_dept(conn, identity)

    acl_error = check_review_read_access(
        conn,
        run_id=run_id,
        user_id=identity.platform_user_id,
        role=identity.role,
        department=dept,
        is_department_head=is_head,
        im_subject=identity.im_subject,
    )
    if acl_error == "run_not_found":
        raise McpToolError("error", "NOT_FOUND", f"Review run {run_id} not found")
    if acl_error:
        raise McpToolError("forbidden", acl_error)

    # Complete report release gate (shared with Web export)
    run = fetch_one(conn, "SELECT status, approval_status FROM review_runs WHERE run_id = %s", (run_id,))
    if not run or run.get("status") != "success":
        raise McpToolError("error", "RUN_NOT_EXPORTABLE", "run is not in success status")
    if run.get("approval_status") == "pending":
        raise McpToolError("error", "PENDING_APPROVAL", "report is pending approval")

    detail = get_review_detail(
        conn, run_id,
        current_user_id=identity.platform_user_id,
        current_user_role=identity.role,
        current_user_department=dept,
        current_user_is_department_head=is_head,
        im_subject=identity.im_subject,
    )
    if detail is None:
        raise McpToolError("error", "NOT_FOUND", f"Review run {run_id} not found")

    settings = get_settings()
    if settings.im_report_strict_mode:
        return _strict_mode_summary(detail)
    return detail


def register_tools(mcp: FastMCP) -> None:
    """Register all MCP tools on the FastMCP instance."""

    @mcp.tool(name="create_review", description="Create a medical review from uploaded case files")
    @mcp_tool_wrapper("create_review")
    async def create_review(
        conn, identity: McpIdentity,
        case_name: str, file_ids: list[str],
        skill_ids: list[str] | None = None,
        patient_id_masked: str = "IM_ANONYMOUS",
        review_types: list[str] | None = None,
        runtime_options: dict | None = None,
    ) -> dict:
        from app.core.config import get_settings
        from app.schemas.reviews import CreateReviewRequest
        from app.services.review_service import create_review_queued

        if not get_settings().skill_runs_create_accept:
            raise McpToolError("error", "SERVICE_UNAVAILABLE", "技能运行入口正在维护中")
        if not skill_ids and not review_types:
            raise McpToolError("error", "MISSING_PARAMS", "Either skill_ids or review_types must be provided")
        payload = CreateReviewRequest(
            case_name=case_name,
            patient_id_masked=patient_id_masked,
            file_ids=file_ids,
            skill_ids=skill_ids or [],
            review_types=review_types,
            runtime_options=runtime_options or {},
        )
        try:
            run_id, status = await create_review_queued(
                conn, payload,
                user_id=identity.platform_user_id,
                role=identity.role,
            )
        except ValueError as e:
            raise _map_service_error(e)

        # Set owner_im_subject for object ACL (psycopg %s style)
        conn.execute(
            "UPDATE review_runs SET owner_im_subject = %s WHERE run_id = %s",
            (identity.im_subject, run_id),
        )
        conn.commit()

        return {"run_id": run_id, "status": status}

    @mcp.tool(name="get_review_status", description="Get the status of a review run")
    @mcp_tool_wrapper("get_review_status")
    def get_review_status(conn, identity: McpIdentity, run_id: str) -> dict:
        from app.core.database import fetch_one
        from app.services.review_access_policy import check_review_read_access

        dept, is_head = _mcp_user_dept(conn, identity)
        acl_error = check_review_read_access(
            conn,
            run_id=run_id,
            user_id=identity.platform_user_id,
            role=identity.role,
            department=dept,
            is_department_head=is_head,
            im_subject=identity.im_subject,
        )
        if acl_error == "run_not_found":
            raise McpToolError("error", "NOT_FOUND", f"Review run {run_id} not found")
        if acl_error:
            raise McpToolError("forbidden", acl_error)

        row = fetch_one(
            conn,
            "SELECT run_id, status, final_outcome, overall_risk_level, "
            "approval_status, created_at, started_at, ended_at, duration_ms "
            "FROM review_runs WHERE run_id = %s",
            (run_id,),
        )
        if row is None:
            raise McpToolError("error", "NOT_FOUND", f"Review run {run_id} not found")
        return row

    @mcp.tool(name="get_review_report", description="Get the full report of a completed review")
    @mcp_tool_wrapper("get_review_report")
    def get_review_report(conn, identity: McpIdentity, run_id: str) -> dict:
        return get_review_report_core(conn, identity, run_id)

    @mcp.tool(name="list_reviews", description="List review runs (filtered by owner)")
    @mcp_tool_wrapper("list_reviews")
    def list_reviews(
        conn, identity: McpIdentity,
        status: str | None = None,
        review_type: str | None = None,
        page: int = 1,
        page_size: int = 10,
    ) -> dict:
        from app.services.review_service import list_reviews as svc_list_reviews

        dept, is_head = _mcp_user_dept(conn, identity)
        return svc_list_reviews(
            conn,
            status=status,
            review_type=review_type,
            page=page,
            page_size=page_size,
            user_id=identity.platform_user_id,
            role=identity.role,
            department=dept,
            is_department_head=is_head,
            owner_im_subject=identity.im_subject if identity.role != "admin" else None,
        )

    @mcp.tool(name="search_kb", description="Search the knowledge base")
    @mcp_tool_wrapper("search_kb")
    def search_kb(
        conn, identity: McpIdentity,
        query: str,
        doc_ids: list[str] | None = None,
        top_k: int = 10,
    ) -> list[dict]:
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid
        from app.services.library_access_service import resolve_readable_doc_ids

        # PR5: gate through readable document resolver
        readable = set(resolve_readable_doc_ids(
            conn, user_id=identity.platform_user_id, is_admin=(identity.role == "admin"),
        ))
        if doc_ids:
            # Intersect caller-requested doc_ids with readable set
            safe_ids = [d for d in doc_ids if d in readable]
        else:
            safe_ids = list(readable)

        if not safe_ids:
            return []

        results = search_kb_hybrid(
            query=query,
            doc_ids=safe_ids,
            top_k=top_k,
        )
        # Return simplified results
        return [
            {
                "chunk_text": r.get("chunk_text", ""),
                "doc_title": r.get("doc_title", ""),
                "score": r.get("score", 0.0),
            }
            for r in results
        ]

    @mcp.tool(name="list_skills", description="List available skills (admin-gated)")
    @mcp_tool_wrapper("list_skills")
    def list_skills_tool(conn, identity: McpIdentity) -> list[dict]:
        from app.services.skill_service import list_skills

        return list_skills(conn, user_id=identity.platform_user_id, role=identity.role)

    @mcp.tool(
        name="list_analysis_skills",
        description="List available analysis skills for create_review. "
                    "Returns published medical_strict skills with their skill_id and applicable_review_type.",
    )
    @mcp_tool_wrapper("list_analysis_skills")
    def list_analysis_skills(
        conn, identity: McpIdentity,
        query: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        from app.core.database import fetch_all, fetch_one
        from app.services.visibility_policy import visibility_where

        vis_sql, vis_params = visibility_where(
            user_id=identity.platform_user_id, role=identity.role, table_alias="s"
        )
        where_parts = [
            f"({vis_sql})",
            "s.execution_profile = 'medical_strict'",
            "s.applicable_review_type != 'general_task'",
            "s.status = 'published'",
            "NULLIF(BTRIM(s.archived_at), '') IS NULL",
        ]
        params: list = list(vis_params)
        if query:
            where_parts.append("(s.skill_name ILIKE %s OR s.skill_code ILIKE %s)")
            like = f"%{query}%"
            params.extend([like, like])

        where_sql = " AND ".join(where_parts)
        count_row = fetch_one(conn, f"SELECT COUNT(1) AS total FROM skills s WHERE {where_sql}", tuple(params))
        total = int(count_row["total"]) if count_row else 0

        rows = fetch_all(
            conn,
            f"SELECT s.skill_id, s.skill_name, s.applicable_review_type, s.skill_category "
            f"FROM skills s WHERE {where_sql} "
            f"ORDER BY s.skill_name LIMIT %s OFFSET %s",
            tuple(params) + (limit, offset),
        )
        return {"items": rows, "total": total, "offset": offset, "limit": limit}

    @mcp.tool(
        name="run_general_task",
        description="Run a general task. Specify skill by skill_id or skill_name (fuzzy match). "
                    "If neither is given, auto-matches based on input_text.",
    )
    @mcp_tool_wrapper("run_general_task")
    def run_general_task(
        conn, identity: McpIdentity,
        input_text: str,
        skill_id: str | None = None,
        skill_name: str | None = None,
        input_files: list[str] | None = None,
        options: dict | None = None,
    ) -> dict:
        from app.core.config import get_settings
        from app.core.database import fetch_one
        from app.services.general_task_service import create_general_task

        if not get_settings().skill_runs_create_accept:
            raise McpToolError("error", "SERVICE_UNAVAILABLE", "技能运行入口正在维护中")

        # Also extract skill_name from options (nanobot may pass it there)
        if not skill_id and not skill_name and options:
            opts = options if isinstance(options, dict) else {}
            if isinstance(options, str):
                try:
                    import json as _json
                    opts = _json.loads(options)
                except (ValueError, TypeError):
                    opts = {}
            skill_name = opts.get("skill_name") or skill_name

        # Resolve skill_name → skill_id if skill_id not provided
        if not skill_id and skill_name:
            escaped = skill_name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            user_id = identity.platform_user_id or identity.im_user_id or "system"
            row = fetch_one(conn, """
                SELECT s.skill_id FROM skills s
                LEFT JOIN skill_installs si
                  ON si.installed_skill_id = s.skill_id
                 AND si.user_id = %s
                 AND si.status = 'active'
                WHERE s.execution_profile = 'general_flexible'
                  AND s.status = 'published'
                  AND NULLIF(BTRIM(s.archived_at), '') IS NULL
                  AND (s.visibility_scope = 'system' OR si.install_id IS NOT NULL)
                  AND s.skill_name ILIKE %s ESCAPE '\\'
                ORDER BY
                  CASE WHEN s.skill_name ILIKE %s ESCAPE '\\' THEN 0
                       WHEN s.skill_name ILIKE %s ESCAPE '\\' THEN 1
                       ELSE 2 END,
                  s.updated_at DESC
                LIMIT 1
            """, (user_id, f"%{escaped}%", escaped, f"{escaped}%"))
            if row:
                skill_id = row["skill_id"]
            else:
                raise McpToolError("error", "SKILL_NOT_FOUND", f"No skill matching name: {skill_name}")

        payload = {
            "input_text": input_text,
            "input_files": input_files or [],
            "options": options or {},
        }
        if skill_id:
            payload["skill_id"] = skill_id

        caller_user_id = identity.platform_user_id or identity.im_user_id
        caller_is_admin = (identity.role == "admin")

        try:
            # Submit asynchronously via create_general_task(), which validates
            # all gates (profile, published, installed, version, runtime_status)
            # and returns immediately with status="queued" + run_id.
            #
            # The MCP client (nanobot) uses get_general_task_status to poll for
            # completion. We do NOT block here because:
            # - HMAC proxy enforces a 30s request timeout
            # - Blocking sleep() stalls the FastMCP event loop
            # - Holding a pool connection for the full run starves other traffic
            return create_general_task(
                conn, payload,
                user_id=caller_user_id,
                is_admin=caller_is_admin,
            )
        except ValueError as e:
            raise _map_service_error(e)

    @mcp.tool(
        name="get_general_task_status",
        description="Get the status and result of a general task run. "
                    "Use this after run_general_task to check progress or retrieve output.",
    )
    @mcp_tool_wrapper("get_general_task_status")
    def get_general_task_status(conn, identity: McpIdentity, run_id: str) -> dict:
        from app.services.general_task_service import get_general_task
        from app.services.object_access_policy import check_object_read_access

        acl_error = check_object_read_access(
            conn, table_name="general_runs", id_column="run_id", id_value=run_id,
            user_id=identity.platform_user_id, role=identity.role, owner_column="user_id",
        )
        if acl_error == "not_found":
            raise McpToolError("error", "NOT_FOUND", f"General task {run_id} not found")
        if acl_error:
            raise McpToolError("forbidden", "FORBIDDEN", "You can only view your own tasks")

        task = get_general_task(conn, run_id)
        if task is None:
            raise McpToolError("error", "NOT_FOUND", f"General task {run_id} not found")

        return task

    @mcp.tool(
        name="list_available_skills",
        description="List available general skills for run_general_task. "
                    "Returns {items: [{skill_id, skill_name, display_name, description, tags}], total, offset, limit}. "
                    "Use query to filter by keyword, offset/limit to paginate.",
    )
    @mcp_tool_wrapper("list_available_skills")
    def list_available_skills(
        conn, identity: McpIdentity,
        query: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> dict:
        from app.services.general_task_service import list_general_skills

        caller_user_id = identity.platform_user_id or identity.im_user_id or "system"
        return list_general_skills(conn, query=query, limit=limit, offset=offset, user_id=caller_user_id)

    @mcp.tool(
        name="upload_file",
        description="Upload a file (base64-encoded content) to the system. "
                    "Returns file_id for use with run_general_task(input_files=[...]).",
    )
    @mcp_tool_wrapper("upload_file")
    def upload_file(
        conn, identity: McpIdentity,
        filename: str,
        content_base64: str,
    ) -> dict:
        """Decode base64 → save to uploads dir → insert files table → return file_id."""
        import base64
        import hashlib
        import uuid as _uuid

        from app.core.database import execute as db_execute, utc_now_iso
        from app.core.storage import (
            STORAGE_BACKEND_LOCAL,
            STORAGE_STATUS_AVAILABLE,
            build_file_storage_key,
            get_storage,
        )

        # Size guard: 10MB decoded (base64 is ~33% larger)
        MAX_ENCODED_LEN = 14 * 1024 * 1024  # ~10MB decoded
        if len(content_base64) > MAX_ENCODED_LEN:
            raise McpToolError("error", "FILE_TOO_LARGE", "File exceeds 10MB limit")

        try:
            raw_bytes = base64.b64decode(content_base64, validate=True)
        except Exception:
            raise McpToolError("error", "INVALID_BASE64", "content_base64 is not valid base64")

        if len(raw_bytes) > 10 * 1024 * 1024:
            raise McpToolError("error", "FILE_TOO_LARGE", "Decoded file exceeds 10MB limit")

        file_id = str(_uuid.uuid4())
        # Sanitize filename
        from pathlib import Path as _Path
        safe_name = _Path(filename).name or "upload"
        if safe_name in (".", ".."):
            safe_name = "upload"

        storage_key = build_file_storage_key("mcp", file_id, safe_name)
        storage = get_storage()
        storage.save(storage_key, raw_bytes)
        dest_path = storage.local_path(storage_key)

        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        uploader = identity.platform_user_id or identity.im_user_id or "system"
        now = utc_now_iso()

        try:
            db_execute(conn, """
                INSERT INTO files (file_id, original_name, stored_path, storage_backend, storage_key, storage_status,
                                   file_size_bytes, file_sha256, uploaded_by, visibility_scope,
                                   owner_user_id, source_channel, lifecycle_status, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'user', %s, 'mcp', 'active', %s)
            """, (
                file_id,
                safe_name,
                str(dest_path),
                STORAGE_BACKEND_LOCAL,
                storage_key,
                STORAGE_STATUS_AVAILABLE,
                len(raw_bytes),
                sha256,
                uploader,
                uploader,
                now,
            ))
            conn.commit()
        except Exception:
            try:
                dest_path.unlink(missing_ok=True)
            except Exception:
                logger.warning("Failed to clean up upload_file artifact: %s", dest_path, exc_info=True)
            raise

        return {"file_id": file_id, "original_name": safe_name, "size_bytes": len(raw_bytes)}
