"""Safe product projection for one Pi-backed ordinary Chat turn.

The Agent Runtime owns generic lifecycle events.  This projection deliberately
does not translate those events into business work.  It reads the Python-owned
invocation/Receipt/finalization/Completion rows for one exact ``run_id`` and
returns the small, versioned snapshot the Chat UI is allowed to render.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any

from app.core.database import fetch_all, fetch_one
from app.services.chat_artifact_service import validate_knowledge_grounding


ACTIVITY_CONTRACT_VERSION = "pi_chat_activity/v1"
_MAX_ACTIONS = 24
_MAX_QUERY_CHARS = 80
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_SPACE_RE = re.compile(r"\s+")

_TOOL_PRESENTATION: dict[str, tuple[str, str]] = {
    "list_skills": ("skill_call", "查找可用能力"),
    "request_skill_selection": ("skill_call", "等待选择能力"),
    "run_skill": ("skill_call", "调用专业能力"),
    "read_file": ("file_work", "读取文件"),
    "list_files": ("file_work", "查看文件"),
    "write_file": ("file_work", "生成文件"),
    "execute_command": ("file_work", "处理文件"),
    "create_rich_artifact": ("artifact_work", "生成可视化结果"),
    "update_rich_document_draft": ("artifact_work", "编写文档"),
    "web_search": ("web_lookup", "检索公开资料"),
    "web_fetch": ("web_lookup", "读取公开资料"),
}

# Presentation only: these labels neither authorize actions nor infer whether
# evidence or publication checks passed. Never echo unknown actions or payloads.
_DOCUMENT_SOURCE_ACTION_TITLES: dict[str, str] = {
    "query": "搜索授权文档",
    "find": "定位原文",
    "open": "阅读证据",
    "read": "阅读证据",
    "select": "整理原文摘录",
    "explain": "整理资料解释",
    "revise": "修订资料解释",
    "review": "核验结论与引用",
    "completion_review": "检查任务完成情况",
    "stop": "结束本次资料查阅",
}


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _iso(value: Any) -> str | None:
    if not isinstance(value, datetime):
        return None
    return _utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _duration_ms(start: Any, end: Any) -> int | None:
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        return None
    return max(0, int((_utc(end) - _utc(start)).total_seconds() * 1000))


def _safe_query(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = _SPACE_RE.sub(" ", _CONTROL_RE.sub(" ", value)).strip()
    return cleaned[:_MAX_QUERY_CHARS]


def _valid_total(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


_REVISION_FAILURE_TEXT = "回答未通过来源支持核验，后续修订未形成有效的新候选，本轮未发布答案。"
# The capability-decision gate refused the call before the tool ran (see
# CapabilityDecisionState): a host control transfer, not a failure of the tool.
_CAPABILITY_DECISION_PENDING_CODE = "capability_discovery_required"
_CAPABILITY_DECISION_PENDING_TEXT = "需先确定使用哪个能力，确定前平台不执行这一步"


def _revision_failure(result: dict[str, Any]) -> bool:
    # Only Host-persisted terminal metadata qualifies. Never infer a cause from
    # model text, an intermediate protocol error, or selection_invalid alone.
    publication_result = result.get("publication_result")
    if not isinstance(publication_result, dict):
        return False
    publication = publication_result.get("publication")
    meta = publication_result.get("retrieval_meta")
    return (isinstance(publication, dict) and publication.get("status") == "selection_invalid"
            and isinstance(meta, dict)
            and meta.get("failure_kind") == "agent_controlled_revision_no_progress")


def _tool_action(row: dict[str, Any]) -> dict[str, Any]:
    tool_name = str(row.get("tool_name") or "")
    args = row.get("args_json") if isinstance(row.get("args_json"), dict) else {}
    result = row.get("result_json") if isinstance(row.get("result_json"), dict) else {}
    if tool_name == "search_skill_kb":
        query = _safe_query(args.get("query"))
        title = f"检索：{query}" if query else "检索知识库"
        retrieval_status = str(result.get("retrieval_status") or "")
        failed_search = result.get("ok") is False or retrieval_status == "failed"
        total = (
            _valid_total(result.get("total"))
            if row.get("receipt_id") and not failed_search
            else None
        )
        limitations = set(result.get("limitations") or [])
        if failed_search:
            summary = (
                "知识库检索超时"
                if not limitations or "retrieval_deadline_exceeded" in limitations
                else "知识库检索未完成"
            )
        elif retrieval_status == "degraded":
            summary = "知识库检索" + (f" · {total} 条结果" if total is not None else "")
            summary += (
                " · 语义检索超时，已使用词法结果"
                if not limitations or "semantic_timeout_degraded" in limitations
                else " · 语义检索不可用，已使用词法结果"
            )
        else:
            summary = "知识库检索" + (f" · {total} 条结果" if total is not None else "")
        kind = "knowledge_search"
    else:
        kind, title = _TOOL_PRESENTATION.get(tool_name, ("other_tool", "执行工具"))
        if tool_name == "document_source_quote":
            document_action = args.get("action")
            if isinstance(document_action, str):
                title = _DOCUMENT_SOURCE_ACTION_TITLES.get(document_action, title)
        summary = ""

    receipt_status = str(row.get("receipt_status") or "")
    job_state = str(row.get("job_state") or "")
    if tool_name == "document_source_quote" and _revision_failure(result):
        status = "failed"
        summary = _REVISION_FAILURE_TEXT
    elif tool_name == "document_source_quote" and (
        isinstance(result.get("execution_failure"), dict)
        or (result.get("publication_result") or {}).get("retrieval_meta", {}).get("failure_kind")
        == "agent_controlled_local_model_identity_invalid"
    ):
        status = "failed"
        summary = "资料核验执行失败"
    elif tool_name == "document_source_quote" and result.get("status") == "protocol_error_recoverable":
        status = "failed"
        summary = "本次操作无效，需根据反馈调整"
    elif tool_name == "document_source_quote" and result.get("status") == "candidate_rejected_revision_available":
        status = "failed"
        summary = "证据审核未通过，需修订答案"
    elif tool_name == "search_skill_kb" and (
        result.get("ok") is False or str(result.get("retrieval_status") or "") == "failed"
    ):
        status = "failed"
    elif tool_name == "search_skill_kb" and str(result.get("retrieval_status") or "") == "degraded":
        status = "degraded"
    elif (tool_name == "list_skills" and result.get("code") == "capability_discovery_empty"
          and result.get("control") == "continue"):
        # An empty keyword result is the discovery protocol's expected broader
        # retry, not an execution failure. Keep the failed receipt unchanged.
        status = "no_match"
        summary = "未找到匹配技能，换个关键词继续查找"
    elif receipt_status in {"failed", "rejected"} and result.get("code") == _CAPABILITY_DECISION_PENDING_CODE:
        # Shown, with its reason, as a step that did not run — not as a tool
        # failure (e.g. an attachment that could not be read).
        status = "skipped"
        summary = _CAPABILITY_DECISION_PENDING_TEXT
    elif receipt_status == "succeeded":
        status = "success"
    elif receipt_status == "cancelled":
        status = "cancelled"
    elif receipt_status in {"failed", "rejected"} or job_state == "suspended_manual":
        status = "failed"
    else:
        status = "running"

    started = row.get("started_at") or row.get("invocation_created_at")
    completed = row.get("receipt_created_at") or row.get("terminal_at")
    action: dict[str, Any] = {
        "action_id": f"tool:{row['invocation_id']}",
        "kind": kind,
        "title": title,
        "status": status,
        "started_at": _iso(started),
        "completed_at": _iso(completed),
    }
    if summary:
        action["summary"] = summary
    duration = _duration_ms(started, completed)
    if duration is not None:
        action["duration_ms"] = duration
    return action


def _semantic_revision(snapshot: dict[str, Any]) -> str:
    semantic_actions = [
        {
            key: action.get(key)
            for key in (
                "action_id", "kind", "title", "summary", "status",
                "started_at", "completed_at",
            )
            if action.get(key) is not None
        }
        for action in snapshot.get("actions") or []
    ]
    body = {
        "run_status": snapshot.get("run_status"),
        "actions": semantic_actions,
        "summary": snapshot.get("summary"),
    }
    encoded = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _run_status(host_state: str, requested: str | None, qualified: bool, completion_exists: bool) -> str:
    if qualified:
        return "success"
    if requested in {"failed", "cancelled"}:
        return requested
    if completion_exists or host_state in {"lifecycle_blocked", "terminal"}:
        return "failed"
    return "running"


def project_pi_chat_activity(
    conn,
    *,
    run_id: str,
    run_status: str | None = None,
    is_admin: bool = False,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Return one complete, fail-closed activity snapshot for ``run_id``."""

    host = fetch_one(
        conn,
        """SELECT runtime_run_id,attempt_id,state,state_version,created_at,updated_at,terminal_at
             FROM agent_host_runs WHERE runtime_run_id=%s""",
        (run_id,),
    )
    if host is None:
        return None
    rows = fetch_all(
        conn,
        """SELECT invocation.invocation_id,invocation.tool_name,invocation.args_json,
                  invocation.tool_batch_id,invocation.tool_batch_index,
                  invocation.created_at AS invocation_created_at,
                  job.state AS job_state,job.started_at,job.updated_at AS job_updated_at,
                  job.terminal_at,
                  receipt.receipt_id,receipt.status AS receipt_status,
                  receipt.result_json,receipt.created_at AS receipt_created_at
             FROM domain_tool_invocations invocation
        LEFT JOIN domain_tool_jobs job ON job.invocation_id=invocation.invocation_id
        LEFT JOIN domain_tool_receipts receipt ON receipt.invocation_id=invocation.invocation_id
            WHERE invocation.run_id=%s AND invocation.attempt_id=%s
            ORDER BY invocation.created_at,invocation.tool_batch_id,
                     invocation.tool_batch_index,invocation.invocation_id""",
        (run_id, host["attempt_id"]),
    )
    finalization = fetch_one(
        conn,
        """SELECT receipt_id,artifact_projection_json,created_at
             FROM assistant_finalization_receipts
            WHERE run_id=%s AND attempt_id=%s
            ORDER BY created_at DESC LIMIT 1""",
        (run_id, host["attempt_id"]),
    )
    completion = fetch_one(
        conn,
        """SELECT completion_receipt_id,qualified,created_at
             FROM completion_receipts
            WHERE run_id=%s AND completion_kind='default_agent_turn_v1'
            ORDER BY qualified DESC,created_at DESC LIMIT 1""",
        (run_id,),
    )
    qualified = bool(completion and completion.get("qualified") is True)
    grounding = validate_knowledge_grounding(
        (finalization or {}).get("artifact_projection_json", {}).get("knowledge_grounding")
        if isinstance((finalization or {}).get("artifact_projection_json"), dict)
        else None
    )
    adopted_documents = len({
        str(item.get("document_id") or "")
        for item in (grounding or {}).get("sources") or []
        if isinstance(item, dict) and str(item.get("document_id") or "")
    }) if grounding and grounding.get("status") == "used" else 0

    actions = [_tool_action(dict(row)) for row in rows]
    status = _run_status(str(host.get("state") or ""), run_status, qualified, completion is not None)
    projection = (finalization or {}).get("artifact_projection_json") or {}
    answer_failed = (projection.get("composable_response_parts") or {}).get("answer_outcome") == "execution_failed"
    if answer_failed and status not in {"running", "cancelled"}:
        # A qualified CompletionReceipt can certify honest failure delivery.
        # Preserve that verification fact without presenting it as an answer.
        status = "failed"
    if finalization is not None:
        final_status = status
        final_summary = (
            (_REVISION_FAILURE_TEXT if any(
                row.get("tool_name") == "document_source_quote"
                and _revision_failure(row.get("result_json") or {})
                and ((row.get("result_json") or {}).get("publication_result", {}).get("publication", {}).get("publication_hash")
                     in (projection.get("composable_response_parts") or {}).get("publication_hashes", []))
                for row in rows)
             else "原文核验未完成" if (projection.get("composable_response_parts") or {}).get("answer_error_code") in {
                "agent_controlled_reading_no_progress", "agent_controlled_reading_no_progress_after_delivery",
            }
             else "资料处理执行失败，未取得可发布答案") if answer_failed
            else f"采用 {adopted_documents} 份文献 · 来源与发布校验完成"
            if qualified and adopted_documents > 0
            else "执行与发布校验完成" if qualified
            else "运行已结束，完成检查未完成" if completion is None and status != "running"
            else "正在生成并验证" if completion is None
            else "验证未通过"
        )
        capability_status = (finalization.get("artifact_projection_json") or {}).get("capability_status")
        if qualified and not answer_failed and isinstance(capability_status, dict):
            if capability_status.get("kind") == "capability_failed":
                final_summary = "答复已校验；能力执行未完成"
            elif capability_status.get("kind") == "selection_required":
                final_summary = "等待选择能力"
            elif capability_status.get("kind") == "capability_succeeded":
                final_summary = "能力执行已完成；答复发布校验完成"
            elif capability_status.get("kind") == "capability_partial_success":
                final_summary = "部分能力执行已完成；其余执行未完成"
        final_action: dict[str, Any] = {
            "action_id": "finalization",
            "kind": "finalization",
            "title": "整理依据并生成答案",
            "summary": final_summary,
            "status": final_status,
            "started_at": _iso(finalization.get("created_at")),
            "completed_at": _iso(completion.get("created_at")) if completion else None,
        }
        duration = _duration_ms(
            finalization.get("created_at"), completion.get("created_at") if completion else None,
        )
        if duration is not None:
            final_action["duration_ms"] = duration
        actions.append(final_action)

    total_actions = len(actions)
    omitted_actions = max(0, total_actions - _MAX_ACTIONS)
    if omitted_actions:
        actions = [*actions[: _MAX_ACTIONS // 2], *actions[-(_MAX_ACTIONS // 2) :]]
    verification = (
        "passed" if qualified else "failed" if completion is not None
        else "not_completed" if status != "running" else "pending"
    )
    timestamps = [
        host.get("updated_at"), host.get("terminal_at"),
        *((row.get("job_updated_at"), row.get("receipt_created_at")) for row in rows),
        (finalization or {}).get("created_at"), (completion or {}).get("created_at"),
    ]
    flat_timestamps = [
        value
        for item in timestamps
        for value in (item if isinstance(item, tuple) else (item,))
        if isinstance(value, datetime)
    ]
    updated_at = max(flat_timestamps) if flat_timestamps else host.get("created_at")
    ended_at = host.get("terminal_at") if status != "running" else _utc(now)
    snapshot: dict[str, Any] = {
        "contract_version": ACTIVITY_CONTRACT_VERSION,
        "snapshot_seq": int(host.get("state_version") or 0),
        "run_status": status,
        "started_at": _iso(host.get("created_at")),
        "updated_at": _iso(updated_at),
        "duration_ms": _duration_ms(host.get("created_at"), ended_at),
        "actions": actions,
        "summary": {
            # A step refused before it ran is shown, but it is not an action taken.
            "tool_calls": len(rows) - sum(1 for action in actions if action.get("status") == "skipped"),
            "adopted_documents": adopted_documents,
            "verification": verification,
            **({"omitted_actions": omitted_actions} if omitted_actions else {}),
        },
    }
    if is_admin:
        model_calls = fetch_one(
            conn,
            """SELECT COUNT(*)::bigint AS count FROM llm_call_audit
                WHERE source_kind='agent_runtime_run' AND source_id=%s AND run_id=%s
                  AND task_name='default_agent_turn_v1'""",
            (run_id, run_id),
        )
        snapshot["admin"] = {
            "run_id": run_id,
            "finalization_receipt_id": (finalization or {}).get("receipt_id"),
            "completion_receipt_id": (completion or {}).get("completion_receipt_id"),
            "model_calls": int((model_calls or {}).get("count") or 0),
            "verification": verification,
        }
    snapshot["revision"] = _semantic_revision(snapshot)
    return snapshot
