"""Chat tool definitions and executor registry.

Each tool is defined in OpenAI function-calling format and has a
corresponding executor that takes args dict → returns result string.

Executor signature: executor(args, *, context=None) -> str
  context dict may contain {"user_id": "..."} when called from chat.py.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional

from app.services.default_agent_substrate_marker import (
    default_agent_substrate_exclusion_sql,
    is_default_agent_runtime_adapter,
)
from app.services.skill_runtime_policy import invalid_pinned_install_exclusion_sql, published_ready_pin_version_sql

logger = logging.getLogger(__name__)

# ─── Tool Role Gate (PR2-RBAC) ─────────────────────────────────────
# Minimum role required to use each chat tool.
# viewer can search KB and list skills, but cannot run skills.
TOOL_ROLE_GATE: Dict[str, str] = {
    "search_knowledge_base": "viewer",
    "list_review_skills": "viewer",
    "run_skill": "member",
    "create_scheduled_task": "member",
}

CHAT_ROLE_HIERARCHY: Dict[str, int] = {"viewer": 0, "member": 1, "admin": 2}


def check_chat_tool_access(tool_name: str, role: str) -> Optional[str]:
    """Check if role can use this chat tool. Returns error message or None."""
    min_role = TOOL_ROLE_GATE.get(tool_name, "member")  # default: member
    caller_level = CHAT_ROLE_HIERARCHY.get(role, -1)
    required_level = CHAT_ROLE_HIERARCHY.get(min_role, 999)
    if caller_level < required_level:
        return f"权限不足：当前角色({role})无法使用此工具，需要 {min_role} 角色"
    return None


# ─── Tool Definitions (OpenAI function-calling format) ──────────────

CHAT_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge_base",
            "description": (
                "搜索知识库中的临床指南、药品说明书等文档。"
                "当用户询问药物相关问题时使用此工具获取准确信息。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索查询词，如药品名称、疾病名称、临床问题等",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "返回结果数量，默认 5",
                        "default": 5,
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_review_skills",
            "description": (
                "列出系统中已安装的技能。"
                "技能涵盖各种领域（通讯录、翻译、写作、数据分析、药学审查等）。"
                "当用户的请求可能匹配某个已安装技能时，先调用此工具查看可用技能列表。"
                "返回结果中 runnable=true 的技能可以用 run_skill 工具执行。"
                "结果最多返回 100 条；若 _truncated=true 说明仍有更多，"
                "应当用更具体的关键词（比如用户提到的技能名）再次搜索。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": (
                            "可选关键词筛选；匹配 skill_name / skill_code / "
                            "clinical_intent / 市场 display_name,tags，大小写不敏感。"
                            "用户提到具体技能名时应直接填入该名称，不要绕路。"
                        ),
                        "default": "",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_skill",
            "description": (
                "执行一个通用技能(Skill)。仅支持 general_flexible 类型的技能。"
                "重要：调用前必须先用 list_review_skills 搜索确认技能名称，"
                "然后在 skill_name 参数中传入准确的技能名称。"
                "禁止跳过搜索直接调用，禁止不传 skill_name。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {
                        "type": "string",
                        "description": "技能名称（必须先通过 list_review_skills 确认）",
                    },
                    "input_text": {
                        "type": "string",
                        "description": "传给技能的输入内容",
                    },
                },
                "required": ["input_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_scheduled_task",
            "description": (
                "创建定时任务，让指定技能在指定时刻只执行一次，或按 cron 表达式或固定间隔自动执行。"
                "用户说'明天8点只运行一次'、'每天早上8点执行xxx'或'每隔1小时运行yyy'时使用此工具。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "task_name": {
                        "type": "string",
                        "description": "任务名称，如'每日用药审查'",
                    },
                    "skill_name": {
                        "type": "string",
                        "description": "要定时执行的技能名称（模糊匹配）",
                    },
                    "input_text": {
                        "type": "string",
                        "description": "每次执行时传给技能的输入内容",
                        "default": "",
                    },
                    "trigger_type": {
                        "type": "string",
                        "enum": ["cron", "interval", "run_at"],
                        "description": "调度类型：run_at（指定时刻只执行一次）、cron（定时表达式）或 interval（固定间隔）",
                        "default": "cron",
                    },
                    "cron_expression": {
                        "type": "string",
                        "description": "cron 表达式（trigger_type=cron 时必填），如 '0 8 * * *' 表示每天8:00",
                    },
                    "interval_seconds": {
                        "type": "integer",
                        "description": "执行间隔秒数（trigger_type=interval 时必填），最小300秒",
                    },
                    "run_at": {
                        "type": "string",
                        "description": "指定执行时间（trigger_type=run_at 必填），须为含时区的 ISO 8601 未来时间，如 2027-01-01T08:00:00+08:00；执行结束不循环，错过不补跑",
                    },
                },
                "required": ["task_name", "skill_name"],
            },
        },
    },
]


# ─── Helpers ──────────────────────────────────────────────────────

def _escape_like(s: str) -> str:
    """转义 LIKE/ILIKE 通配符 % 和 _。"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ─── Tool Executors ─────────────────────────────────────────────────

_KB_SEARCH_CHANNEL = "chat.search_knowledge_base"


def _host_receipt_registry(context: Optional[Dict[str, Any]]) -> Any:
    """Return the host receipt registry only when the caller created one.

    Callers that never put ``knowledge_receipt_registry`` into the context get
    the old behaviour untouched: no registry, no receipts, no access records.
    """
    registry = (context or {}).get("knowledge_receipt_registry")
    if registry is None:
        return None
    from app.services.knowledge_source_projection_service import HostReceiptRegistry

    return registry if isinstance(registry, HostReceiptRegistry) else None


def _record_kb_access(registry: Any, status: str, detail: str = "") -> None:
    """Log one host-only knowledge-access attempt. Never breaks the tool call."""
    if registry is None:
        return
    try:
        registry.record_access(channel=_KB_SEARCH_CHANNEL, status=status, detail=detail)
    except Exception:  # pragma: no cover - defensive: grounding never blocks search
        logger.warning("failed to record KB access status=%s", status, exc_info=True)


def _mint_kb_receipts(registry: Any, hits: List[Dict[str, Any]]) -> None:
    """Mint one host receipt per served hit that carries a stable identity + locator.

    Every value comes from the host hit. A hit without a stable doc_id, without a
    title, or without a chunk/page locator is skipped rather than given an
    invented identity.
    """
    if registry is None:
        return
    from app.services.knowledge_source_projection_service import (
        LOCATOR_KIND_CHUNK,
        LOCATOR_KIND_PAGE,
        RUNTIME_OWNER_CHAT,
        USAGE_CITATION,
    )

    for hit in hits:
        document_id = str(hit.get("doc_id") or "").strip()
        document_name = str(hit.get("doc_title") or "").strip()
        if not document_id or not document_name:
            continue
        chunk_id = str(hit.get("chunk_id") or hit.get("source_chunk_id") or "").strip()
        page_no = hit.get("page_no")
        if chunk_id:
            locator_kind = LOCATOR_KIND_CHUNK
        elif page_no is not None:
            locator_kind = LOCATOR_KIND_PAGE
        else:
            continue
        # This is the exact typed identity already validated and attached by the
        # retrieval gateway. Never reconstruct a canonical pair from other hit
        # fields: seed/approved-derived evidence intentionally has no pair.
        exact_evidence_scope = hit.get("exact_evidence_scope")
        if not isinstance(exact_evidence_scope, dict):
            continue
        try:
            registry.mint(
                document_id=document_id,
                document_name=document_name,
                usage=USAGE_CITATION,
                runtime_owner=RUNTIME_OWNER_CHAT,
                locator_kind=locator_kind,
                chunk_id=chunk_id or None,
                page_no=page_no,
                exact_evidence_scope=exact_evidence_scope,
                excerpt=hit.get("text") or hit.get("chunk_text") or "",
                evidence_text_hash=(
                    hit.get("evidence_text_hash")
                    or (hit.get("source_identity") or {}).get("evidence_text_hash")
                ),
                channel=_KB_SEARCH_CHANNEL,
            )
        except ValueError:
            # Locator the registry cannot vouch for (e.g. unusable page number).
            continue
        except Exception:  # pragma: no cover - defensive: grounding never blocks search
            logger.warning("failed to mint KB receipt for doc_id=%s", document_id, exc_info=True)


def execute_search_kb(args: Dict[str, Any], *, context: Optional[Dict[str, Any]] = None) -> str:
    """Execute KB hybrid search and return formatted results.

    If context contains referenced_doc_ids (from user's explicit file references),
    those docs are searched first. If results are insufficient, a broader search
    across all readable docs fills the remaining slots.
    """
    query = args.get("query", "")
    top_k = min(int(args.get("top_k", 5)), 10)

    if not query.strip():
        return json.dumps({"results": [], "message": "查询词为空"}, ensure_ascii=False)

    user_id = str((context or {}).get("user_id") or "").strip()
    if not user_id:
        return json.dumps(
            {"error": "搜索失败: authenticated_user_required"},
            ensure_ascii=False,
        )
    referenced_doc_ids: List[str] = (context or {}).get("referenced_doc_ids", [])
    registry = _host_receipt_registry(context)

    try:
        from app.core.database import get_conn
        from app.services.document_retrieval_gateway import (
            AuthorizationContext,
            RequestedScope,
            search as search_documents,
        )

        with get_conn() as conn:
            bundle = search_documents(
                conn,
                query=query,
                authorization_context=AuthorizationContext(
                    kind="user_chat",
                    actor_user_id=user_id,
                ),
                requested_scope=RequestedScope(
                    requested_doc_ids=tuple(str(value) for value in referenced_doc_ids),
                    all_readable=not bool(referenced_doc_ids),
                ),
                candidate_budget=min(max(1, int(top_k)), 36),
                context_token_budget=0,
            )
        hits = list(bundle.candidates)

    except Exception as exc:
        logger.exception("KB search failed for query=%s", query)
        _record_kb_access(registry, "error", detail=type(exc).__name__)
        return json.dumps(
            {"error": f"搜索失败: {type(exc).__name__}"},
            ensure_ascii=False,
        )

    _record_kb_access(registry, "success" if hits else "empty")
    _mint_kb_receipts(registry, hits)

    results = []
    for hit in hits:
        results.append({
            "doc_title": hit.get("doc_title", "未知文档"),
            "page_no": hit.get("page_no"),
            "content": (hit.get("text") or hit.get("chunk_text") or "")[:500],
            "score": round(hit.get("retrieval_score", 0), 4),
        })

    return json.dumps(
        {
            "query": query,
            "results": results,
            "total": len(results),
            "retrieval_trace": bundle.trace,
            "retrieval_receipt": bundle.receipt,
            "limitations": list(bundle.limitations),
        },
        ensure_ascii=False,
    )


def execute_list_skills(args: Dict[str, Any], *, context: Optional[Dict[str, Any]] = None) -> str:
    """List published review skills with runnable flag.

    Filters out deep_agent versions with runtime_status=failed.
    """
    keyword = args.get("keyword", "")
    user_id = (context or {}).get("user_id", "system")
    is_admin = bool((context or {}).get("is_admin", False))

    try:
        from app.core.database import fetch_all, get_conn
        from app.services.skill_service import list_skills

        with get_conn() as conn:
            caller_role = (context or {}).get("role", "viewer")
            rows = list_skills(
                conn, active_published=True, keyword=keyword or None,
                user_id=user_id, role=caller_role,
            )

        # Check which skills are actually runnable
        # deep_agent versions require runtime_status='ready'
        with get_conn() as conn:
            # Use DISTINCT ON with user-over-system ordering to match
            # install precedence used by execute_run_skill, while also allowing
            # system-visible skills to be runnable without an install record.
            runnable_rows = fetch_all(conn, f"""
                SELECT DISTINCT ON (s.skill_id)
                       s.skill_id, sv.runtime_mode, sv.runtime_status,
                       sv.clinical_intent
                FROM skills s
                LEFT JOIN skill_installs si
                    ON si.installed_skill_id = s.skill_id
                   AND (
                        si.user_id = %s
                        OR (s.visibility_scope = 'system' AND si.user_id IN ('system', 'default'))
                   )
                   AND si.status = 'active'
                JOIN skill_versions sv
                    ON sv.skill_version_id = COALESCE(
                        {published_ready_pin_version_sql()},
                        (SELECT skill_version_id FROM skill_versions
                         WHERE skill_id = s.skill_id AND is_published = 1
                         ORDER BY created_at DESC, skill_version_id DESC LIMIT 1)
                    )
                WHERE s.execution_profile = 'general_flexible'
                  AND s.status = 'published'
                  AND NULLIF(BTRIM(s.archived_at), '') IS NULL
                  AND {default_agent_substrate_exclusion_sql(skill_alias='s', version_alias='sv_default_agent_runnable')}
                  AND (
                        %s
                        OR COALESCE(s.owner_user_id, s.updated_by, '') = %s
                        OR s.visibility_scope = 'system'
                        OR si.user_id = %s
                  )
                  AND {invalid_pinned_install_exclusion_sql()}
                  AND sv.is_published = 1
                  AND (sv.bundle_status IS NULL OR sv.bundle_status = 'ready')
                ORDER BY s.skill_id,
                         CASE
                           WHEN si.user_id = %s THEN 3
                           WHEN si.user_id = 'system' THEN 2
                           WHEN si.user_id = 'default' THEN 1
                           ELSE 0
                         END DESC
            """, (user_id, is_admin, user_id, user_id, user_id, user_id))
        runnable_ids = set()
        skill_descriptions: Dict[str, str] = {}
        for r in runnable_rows:
            rm = r.get("runtime_mode") or "default"
            if rm == "deep_agent" and r.get("runtime_status") != "ready":
                continue
            runnable_ids.add(r["skill_id"])
            desc = r.get("clinical_intent") or ""
            if desc:
                skill_descriptions[r["skill_id"]] = desc[:120]

    except Exception as exc:
        logger.exception("list_skills failed")
        return json.dumps(
            {"error": f"查询技能失败: {type(exc).__name__}"},
            ensure_ascii=False,
        )

    # Filter out dev/test skills so they don't pollute the LLM's visible set.
    # These are internal fixtures, not real skills a user would want to invoke.
    def _is_dev_skill(row: Dict[str, Any]) -> bool:
        name = (row.get("skill_name") or "").lower()
        return name.startswith("test-") or name.startswith("restricted ")

    visible_rows = [
        r for r in rows
        if not _is_dev_skill(r)
        and not is_default_agent_runtime_adapter(r.get("runtime_adapter"))
    ]
    total_in_db = len(visible_rows)
    _CAP = 100
    capped_rows = visible_rows[:_CAP]

    skills = []
    for r in capped_rows:
        entry: Dict[str, Any] = {
            "skill_name": r.get("skill_name", ""),
            "skill_code": r.get("skill_code", ""),
            "category": r.get("skill_category", ""),
            "review_type": r.get("applicable_review_type", ""),
            "profile": r.get("execution_profile", ""),
            "runnable": r.get("skill_id") in runnable_ids,
        }
        desc = skill_descriptions.get(r.get("skill_id", ""), "")
        if desc:
            entry["description"] = desc
        skills.append(entry)

    # Sort: runnable skills first so LLM prioritises executable ones
    skills.sort(key=lambda s: (0 if s["runnable"] else 1))

    return json.dumps(
        {
            "skills": skills,
            "total": len(skills),
            "_total_in_db": total_in_db,
            "_truncated": total_in_db > _CAP,
        },
        ensure_ascii=False,
    )


def _detect_output_format(text: str) -> str:
    """Detect output format: html > markdown > text."""
    stripped = text.strip()
    if re.search(
        r"<(?:html|div|table|h[1-6]|p|ul|ol|section|article)\b",
        stripped,
        re.IGNORECASE,
    ):
        return "html"
    if re.search(r"(?:^#{1,6}\s|^\*\*|^\- |^\d+\.\s|```)", stripped, re.MULTILINE):
        return "markdown"
    return "text"


def _resolve_skill_by_id(
    conn, skill_id: str, user_id: str, is_admin: bool
) -> Optional[Dict[str, Any]]:
    """Resolve a published general_flexible skill by id with full access control.

    Uses the same predicates as the skill_name ILIKE path in execute_run_skill.
    Returns None when the skill is missing, not published, or the caller has no access.
    """
    from app.core.database import fetch_one
    return fetch_one(conn, f"""
        SELECT s.skill_id, s.skill_name FROM skills s
        LEFT JOIN skill_installs si
            ON si.installed_skill_id = s.skill_id
           AND (
                si.user_id = %s
                OR (s.visibility_scope = 'system' AND si.user_id IN ('system', 'default'))
           )
           AND si.status = 'active'
        WHERE s.skill_id = %s
          AND s.execution_profile = 'general_flexible'
          AND s.status = 'published'
          AND NULLIF(BTRIM(s.archived_at), '') IS NULL
          AND {default_agent_substrate_exclusion_sql(skill_alias='s', version_alias='sv_default_agent_by_id')}
          AND (
                %s
                OR COALESCE(s.owner_user_id, s.updated_by, '') = %s
                OR s.visibility_scope = 'system'
                OR si.user_id = %s
          )
        LIMIT 1
    """, (user_id, skill_id, is_admin, user_id, user_id))


def execute_run_skill(args: Dict[str, Any], *, context: Optional[Dict[str, Any]] = None) -> str:
    """Execute a general_flexible skill with mandatory audit record.

    Supports both default (prompt) and deep_agent runtime modes.
    Always creates a general_runs record for audit.
    """
    skill_name = args.get("skill_name", "")
    input_text = args.get("input_text", "")
    user_id = (context or {}).get("user_id", "system")
    is_admin = (context or {}).get("is_admin", False)
    safe_mode = (context or {}).get("safe_mode", False)
    run_id_override = (context or {}).get("_run_id_override")
    chat_session_id = (context or {}).get("chat_session_id")
    default_skill_id = (context or {}).get("default_skill_id")

    if not input_text.strip():
        return json.dumps({"error": "input_text 不能为空"}, ensure_ascii=False)

    from app.core.database import fetch_all, fetch_one, get_conn
    from app.services.skill_runtime_policy import resolve_runtime_policy

    with get_conn() as conn:
        # 1. Find matching skill — priority chain:
        #    1) explicit skill_name (ILIKE)
        #    2) session default_skill_id (from context)
        #    3) auto-match via resolve_general_skill(input_text)
        row = None
        if skill_name:
            escaped = _escape_like(skill_name)
            row = fetch_one(conn, f"""
                SELECT s.skill_id, s.skill_name FROM skills s
                WHERE s.execution_profile = 'general_flexible'
                  AND s.status = 'published'
                  AND NULLIF(BTRIM(s.archived_at), '') IS NULL
                  AND {default_agent_substrate_exclusion_sql(skill_alias='s', version_alias='sv_default_agent_by_name')}
                  AND (
                    %s
                    OR COALESCE(s.owner_user_id, s.updated_by, '') = %s
	                    OR s.visibility_scope = 'system'
	                    OR EXISTS (
	                        SELECT 1
	                        FROM skill_installs si
	                        WHERE si.installed_skill_id = s.skill_id
	                          AND si.user_id = %s
	                          AND si.status = 'active'
	                    )
                  )
                  AND s.skill_name ILIKE %s ESCAPE '\\'
                ORDER BY
                  CASE WHEN s.skill_name ILIKE %s ESCAPE '\\' THEN 0
                       WHEN s.skill_name ILIKE %s ESCAPE '\\' THEN 1
                       ELSE 2 END,
                  s.updated_at DESC
                LIMIT 1
            """, (is_admin, user_id, user_id, f"%{escaped}%", escaped, f"{escaped}%"))
        elif default_skill_id:
            # Deterministic branch: session default skill
            row = _resolve_skill_by_id(
                conn, default_skill_id, user_id=user_id, is_admin=bool(is_admin)
            )
            if not row:
                # default skill unavailable (downed/unowned) → fallback to auto-match
                from app.services.general_task_service import resolve_general_skill
                skill_id, _ = resolve_general_skill(
                    conn, input_text, user_id=user_id, is_admin=is_admin
                )
                row = fetch_one(
                    conn,
                    "SELECT skill_id, skill_name FROM skills WHERE skill_id = %s",
                    (skill_id,),
                ) if skill_id else None
        else:
            # Auto-match by input_text
            from app.services.general_task_service import resolve_general_skill
            skill_id, _ = resolve_general_skill(conn, input_text, user_id=user_id, is_admin=is_admin)
            row = fetch_one(
                conn,
                "SELECT skill_id, skill_name FROM skills WHERE skill_id = %s",
                (skill_id,),
            ) if skill_id else None

        if not row and skill_name:
            # Two-stage check: if not found as published, check if archived
            escaped2 = _escape_like(skill_name)
            archived_row = fetch_one(conn, """
                SELECT s.skill_id, s.skill_name FROM skills s
                WHERE s.execution_profile = 'general_flexible'
                  AND s.status = 'archived'
                  AND s.skill_name ILIKE %s ESCAPE '\\'
                LIMIT 1
            """, (f"%{escaped2}%",))
            if archived_row:
                return json.dumps(
                    {"error": "该技能已下线，请联系管理员", "block_reason": "archived"},
                    ensure_ascii=False,
                )

        if not row:
            return json.dumps(
                {"error": f"未找到匹配的技能（关键词: {skill_name or '自动'}）"},
                ensure_ascii=False,
            )

        # 2. Load effective version through shared runtime policy.
        policy = resolve_runtime_policy(
            conn,
            row["skill_id"],
            user_id=user_id,
            is_admin=is_admin,
            purpose="chat_tool",
            require_general=True,
            fetch_one_fn=fetch_one,
            fetch_all_fn=fetch_all,
        )
        version = policy.get("version")
        if not policy.get("can_run") or not version:
            reason = policy.get("reason")
            if reason == "no_published_version":
                message = f"技能 {row['skill_name']} 没有已发布版本"
            elif reason == "install_required":
                message = f"技能 {row['skill_name']} 未安装，无法运行"
            elif reason == "runtime_not_ready":
                message = f"技能 {row['skill_name']} 运行时未就绪"
            else:
                message = f"技能 {row['skill_name']} 不可运行"
            return json.dumps(
                {"error": message, "block_reason": reason},
                ensure_ascii=False,
            )

        # 3. Check deep_agent runtime_status
        runtime_mode = version.get("runtime_mode") or "default"
        if runtime_mode == "deep_agent" and version.get("runtime_status") != "ready":
            return json.dumps(
                {"error": f"技能 {row['skill_name']} 运行时未就绪（runtime_status={version.get('runtime_status')})"},
                ensure_ascii=False,
            )

        # 4. Execute with audit via run_skill_sync
        from app.services.general_task_service import run_skill_sync

        try:
            attachment_file_ids = (context or {}).get("attachment_file_ids")
            options_override = None
            if chat_session_id:
                options_override = {
                    "_source": "chat_tool",
                    "chat_session_id": chat_session_id,
                }
                # Carry over previous run's artifacts for incremental editing
                if version and (version.get("runtime_mode") or "default") == "deep_agent":
                    try:
                        prev_run = fetch_one(conn, """
                            SELECT run_id, output_artifacts_json
                            FROM general_runs
                            WHERE skill_id = %s AND status = 'success'
                              AND options_json::text LIKE %s
                            ORDER BY created_at DESC LIMIT 1
                        """, (row["skill_id"], f'%"chat_session_id": "{chat_session_id}"%'))
                        if prev_run and prev_run.get("output_artifacts_json"):
                            import json as _json
                            arts = _json.loads(prev_run["output_artifacts_json"]) if isinstance(prev_run["output_artifacts_json"], str) else prev_run["output_artifacts_json"]
                            if arts:
                                from app.core.config import get_settings as _gs
                                candidate = _gs().storage_root / "artifacts" / prev_run["run_id"]
                                if candidate.is_dir() and any(candidate.iterdir()):
                                    options_override["_prev_artifact_dir"] = str(candidate)
                    except Exception:
                        pass  # best-effort, don't block execution
            result = run_skill_sync(
                conn,
                skill_id=row["skill_id"],
                version=version,
                input_text=input_text,
                user_id=user_id,
                is_admin=is_admin,
                safe_mode=safe_mode,
                runtime_file_ids=attachment_file_ids,
                run_id_override=run_id_override,
                lifecycle_enforcement="active_published",
                run_purpose="chat_tool",
                options_override=options_override,
            )
        except ValueError as exc:
            error_code = str(exc)
            if error_code == "SERVICE_UNAVAILABLE":
                return json.dumps({
                    "error": "service_unavailable",
                    "message": "技能运行入口正在维护中，请稍后重试。",
                }, ensure_ascii=False)
            if error_code == "DEEP_AGENT_DISABLED":
                return json.dumps({
                    "error": "deep_agent_disabled",
                    "message": "该技能需要代码执行能力，当前处于安全模式，无法运行。请关闭安全模式后重试。",
                }, ensure_ascii=False)
            if error_code == "NO_BOUND_FILES":
                return json.dumps({
                    "error": "no_bound_files",
                    "message": "该技能未绑定任何文件，无法执行",
                }, ensure_ascii=False)
            return json.dumps(
                {"error": f"技能执行失败: {error_code}"},
                ensure_ascii=False,
            )
        except Exception as exc:
            return json.dumps(
                {"error": f"技能执行失败: {str(exc)[:200]}"},
                ensure_ascii=False,
            )

    from app.services.chat_inline_artifact_service import (
        build_skill_tool_result,
        bridge_run_artifacts_to_session,
    )

    response = build_skill_tool_result(row["skill_name"], result)

    # Phase 1: JOB path session_artifacts bridge — always on (no feature flag).
    # Only chat_session_id scopes make sense here; non-chat callers skip bridging.
    if chat_session_id:
        try:
            from app.core.database import get_conn as _get_conn
            with _get_conn() as bridge_conn:
                metas = bridge_run_artifacts_to_session(
                    bridge_conn,
                    session_id=chat_session_id,
                    user_id=user_id,
                    run_id=str(result.get("run_id") or ""),
                    skill_name=row["skill_name"],
                    tool_result_payload=response,
                )
                bridge_conn.commit()
            if metas:
                response["artifact_metas"] = metas
        except Exception:
            import logging as _logging
            _logging.getLogger(__name__).exception(
                "bridge_run_artifacts_to_session failed (session=%s run=%s)",
                chat_session_id, result.get("run_id"),
            )

    return json.dumps(response, ensure_ascii=False)


def execute_create_scheduled_task(args: Dict[str, Any], *, context: Optional[Dict[str, Any]] = None) -> str:
    """Create a one-shot or periodic scheduled task."""
    task_name = args.get("task_name", "").strip()
    skill_name = args.get("skill_name", "").strip()
    input_text = args.get("input_text", "").strip()
    trigger_type = args.get("trigger_type", "cron").strip()
    cron_expression = args.get("cron_expression", "").strip() or None
    interval_seconds = args.get("interval_seconds")
    user_id = (context or {}).get("user_id", "system")

    if not task_name:
        return json.dumps({"error": "task_name 不能为空"}, ensure_ascii=False)
    if not skill_name:
        return json.dumps({"error": "skill_name 不能为空，请指定要定时执行的技能名称"}, ensure_ascii=False)

    from app.core.database import fetch_one, get_conn

    try:
        with get_conn() as conn:
            # Find skill by name (fuzzy match, same logic as run_skill)
            escaped = _escape_like(skill_name)
            skill_row = fetch_one(conn, f"""
                SELECT s.skill_id, s.skill_name FROM skills s
                WHERE s.execution_profile = 'general_flexible'
                  AND s.status = 'published'
                  AND NULLIF(BTRIM(s.archived_at), '') IS NULL
                  AND {default_agent_substrate_exclusion_sql(skill_alias='s', version_alias='sv_default_agent_schedule')}
                  AND (
                    COALESCE(s.owner_user_id, s.updated_by, '') = %s
                    OR s.visibility_scope = 'system'
                    OR EXISTS (
                        SELECT 1
                        FROM skill_installs si
                        WHERE si.installed_skill_id = s.skill_id
                          AND si.user_id = %s
                          AND si.status = 'active'
                    )
                  )
                  AND s.skill_name ILIKE %s ESCAPE '\\\\'
                ORDER BY
                  CASE WHEN s.skill_name ILIKE %s ESCAPE '\\\\' THEN 0
                       WHEN s.skill_name ILIKE %s ESCAPE '\\\\' THEN 1
                       ELSE 2 END,
                  s.updated_at DESC
                LIMIT 1
            """, (user_id, user_id, f"%{escaped}%", escaped, f"{escaped}%"))

            if not skill_row:
                return json.dumps(
                    {"error": f"未找到匹配的技能: {skill_name}"},
                    ensure_ascii=False,
                )

            # Create scheduled task
            from app.services.scheduled_task_service import create_scheduled_task

            task = create_scheduled_task(
                conn,
                user_id,
                task_name=task_name,
                skill_id=skill_row["skill_id"],
                trigger_type=trigger_type,
                cron_expression=cron_expression,
                interval_seconds=int(interval_seconds) if interval_seconds else None,
                run_at=args.get('run_at'),
                input_text=input_text,
            )

        return json.dumps({
            "success": True,
            "task_id": task.get("task_id"),
            "task_name": task_name,
            "skill_name": skill_row["skill_name"],
            "trigger_type": trigger_type,
            "cron_expression": cron_expression,
            "interval_seconds": interval_seconds,
            "run_at": task.get('run_at'),
            "message": f"定时任务 [{task_name}] 已创建，将使用技能 [{skill_row['skill_name']}] 按计划执行",
        }, ensure_ascii=False)

    except ValueError as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    except Exception as exc:
        logger.exception("create_scheduled_task failed")
        return json.dumps(
            {"error": f"创建定时任务失败: {str(exc)[:200]}"},
            ensure_ascii=False,
        )


# ─── Registry ──────────────────────────────────────────────────────

TOOL_EXECUTORS: Dict[str, Callable[..., str]] = {
    "search_knowledge_base": execute_search_kb,
    "list_review_skills": execute_list_skills,
    "run_skill": execute_run_skill,
    "create_scheduled_task": execute_create_scheduled_task,
}
