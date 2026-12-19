from __future__ import annotations

from app.services.general_run_persistence import execute_run_write as execute

from app.services.document_figure_text_access import exclude_figure_text_sql

from app.services.source_qa_contract import enabled_for_user as source_qa_enabled_for_user

import asyncio
import hashlib
import json
import logging
import re
import time
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Literal, Any, AsyncGenerator, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse

from app.api.deps import get_current_user, get_current_user_short, get_db, get_user_id

from app.core.config import get_settings
from app.core.storage import FileResolverError, StorageKeyError, require_local_path, resolve_file_reference_path
from app.services.visibility_policy import visibility_where_for_files
from app.core.database import fetch_all, fetch_one, get_conn, utc_now_iso, loads_json
from app.llm.chat_stream import stream_chat_completion

# Module-level bounded thread pool for chat tool execution.
# Limits cross-request concurrency so timed-out threads don't exhaust the default pool.
_TOOL_EXECUTOR_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="chat-tool")

_PINNED_SESSION_BLOCK_STATUS = {
    "runtime_not_ready": 400,
    "no_bound_files": 400,
    "deep_agent_disabled": 400,
    "medical_strict": 422,
    "install_required": 422,
    "no_published_version": 422,
    "not_published": 422,
    "archived": 409,
    "drift_repair_required": 409,
    "skill_not_active_published": 409,
}


def _raise_pinned_session_run_block(target: dict) -> None:
    reason = str(target.get("block_reason") or "unknown")
    status_code = _PINNED_SESSION_BLOCK_STATUS.get(reason, 422)
    detail = "SKILL_NOT_PUBLISHED_NO_SESSION" if reason == "not_published" else reason
    raise HTTPException(status_code=status_code, detail=detail)


from app.llm.data_stream_format import (
    data_stream_headers,
    format_data_part,
    format_finish,
    format_keepalive,
    format_knowledge_grounding,
    format_run_progress,
    format_text_delta,
    format_tool_call,
    format_tool_result,
)
from app.schemas.chat import (
    AIEditRequest,
    ChatSessionResponse,
    CreateFreshDedicatedSkillTaskRequest,
    CreateSessionRequest,
    DocumentFeedbackStateRequest,
    FastAnswerRequest,
    SendMessageRequest,
    UpdateDefaultSkillRequest,
    UpdateSessionRequest,
)
from app.services.chat_service import (
    append_message,
    append_tool_result_if_absent,
    build_session_ui_messages,
    create_session,
    delete_session,
    delete_visible_sessions,
    get_session,
    list_sessions,
    update_session,
)
from app.services.document_grounded_chat_service import (
    build_document_grounded_answer,
    build_document_model_general_answer,
    build_multi_document_grounded_answer,
    load_document_answer_source,
    set_document_message_feedback,
)
from app.services.general_run_event_service import list_general_run_events
from app.services.general_run_knowledge_source_service import (
    ERR_SOURCE_ACCESS_DENIED,
    ResolvedKnowledgeSource,
    resolve_chat_message_knowledge_source,
)
from app.services.general_run_lifecycle_service import (
    append_sandbox_force_close_events,
    force_close_labeled_sandboxes,
    mark_run_terminal,
    request_cancel_cascade,
)
from app.services.tool_runtime.orchestration_tools import is_capability_selection_control
from app.schemas.auth import CurrentUser

logger = logging.getLogger(__name__)


def _should_auto_generate_default_agent_title(
    *,
    message_count: int,
    content: str,
    controlled_publication_contract: dict[str, Any] | None,
) -> bool:
    """Keep a controlled evidence turn on its authorized model route only."""

    return (
        controlled_publication_contract is None
        and int(message_count) == 0
        and bool(str(content).strip())
    )


def _record_sandbox_force_close_results_sync(docker_results: list[dict], reason: str) -> None:
    if not docker_results:
        return
    with get_conn() as conn:
        append_sandbox_force_close_events(conn, docker_results, reason=reason)
        conn.commit()


def _force_close_cancel_sandboxes_sync(run_ids: list[str], reason: str) -> list[dict]:
    docker_results = force_close_labeled_sandboxes(run_ids, reason=reason)
    _record_sandbox_force_close_results_sync(docker_results, reason)
    return docker_results


def _log_background_future(future: Any, *, action: str, run_id: str) -> None:
    try:
        future.result()
    except Exception:
        logger.debug("%s failed for run_id=%s", action, run_id, exc_info=True)


def _submit_force_close_cancel_sandboxes(run_ids: list[str], reason: str, *, run_id_for_log: str) -> None:
    clean_run_ids = [str(rid).strip() for rid in run_ids if str(rid or "").strip()]
    if not clean_run_ids:
        return
    future = _TOOL_EXECUTOR_POOL.submit(_force_close_cancel_sandboxes_sync, clean_run_ids, reason)
    future.add_done_callback(
        partial(
            _log_background_future,
            action="force_close_cancel_sandboxes",
            run_id=run_id_for_log,
        )
    )


def _display_name_for_file_row(file_row: dict) -> str:
    original_name = str(file_row.get("original_name") or "").strip()
    if original_name:
        return original_name

    storage_key = str(file_row.get("storage_key") or "").strip()
    if storage_key:
        return Path(storage_key).name

    stored_path = str(file_row.get("stored_path") or "").strip()
    if stored_path:
        return stored_path.replace("\\", "/").rsplit("/", 1)[-1]

    return "file"


def _parse_iso_datetime(value: str | None) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _compute_run_age_seconds(run_row: dict, *, now: Optional[datetime] = None) -> int:
    started_at = _parse_iso_datetime(run_row.get("started_at"))
    created_at = _parse_iso_datetime(run_row.get("created_at"))
    baseline = started_at or created_at
    if baseline is None:
        return 0
    if baseline.tzinfo is None:
        baseline = baseline.replace(tzinfo=timezone.utc)
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    return max(0, int((current_time - baseline.astimezone(timezone.utc)).total_seconds()))


def _compute_run_idle_seconds(conn, run_row: dict, *, now: Optional[datetime] = None) -> int:
    candidates: list[datetime] = []
    for key in ("ended_at", "started_at", "created_at"):
        value = _parse_iso_datetime(run_row.get(key))
        if value is None:
            continue
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        candidates.append(value.astimezone(timezone.utc))

    run_id = str(run_row.get("run_id") or "").strip()
    if run_id:
        event_row = fetch_one(
            conn,
            """
            SELECT created_at
            FROM general_run_events
            WHERE run_id = %s
            ORDER BY seq DESC
            LIMIT 1
            """,
            (run_id,),
        )
        event_at = _parse_iso_datetime((event_row or {}).get("created_at"))
        if event_at is not None:
            if event_at.tzinfo is None:
                event_at = event_at.replace(tzinfo=timezone.utc)
            candidates.append(event_at.astimezone(timezone.utc))

    if not candidates:
        return 0

    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    last_activity_at = max(candidates)
    return max(0, int((current_time - last_activity_at).total_seconds()))


def _pinned_skill_summary_text(tool_result_data: dict) -> str:
    """Assistant text persisted after a pinned run; never a raw structured report."""
    value = tool_result_data.get("output_object")
    if (
        isinstance(value, dict)
        and value.get("schema_version") == "check_runner/v1"
        and value.get("kind") == "object"
    ):
        from app.services.check_runner.report import chat_text

        return chat_text(value)
    return str(tool_result_data.get("output") or "技能执行完成。")[:2000]


def _build_recovered_pinned_skill_tool_result(
    skill_name: str,
    run_row: dict,
    *,
    bridge_conn=None,
    session_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> str:
    from app.services.chat_inline_artifact_service import (
        build_skill_tool_result,
        bridge_run_artifacts_to_session,
    )

    warnings: list[str] = []
    artifacts: list[dict] = []
    if run_row.get("warnings_json"):
        try:
            parsed_warnings = json.loads(run_row["warnings_json"])
            if isinstance(parsed_warnings, list):
                warnings = [str(item) for item in parsed_warnings if str(item).strip()]
        except (json.JSONDecodeError, TypeError):
            warnings = []
    if run_row.get("output_artifacts_json"):
        try:
            parsed_artifacts = json.loads(run_row["output_artifacts_json"])
            if isinstance(parsed_artifacts, list):
                artifacts = parsed_artifacts
        except (json.JSONDecodeError, TypeError):
            artifacts = []

    output = str(run_row.get("output") or "")
    if run_row.get("status") != "success":
        error_text = str(run_row.get("error_text") or "技能执行未正常结束").strip()
        output = output.strip() or f"⚠️ 技能执行失败: {error_text}"
        if error_text and error_text not in warnings:
            warnings.append(error_text)
    output_object = None
    if run_row.get("output_object_json"):
        try:
            output_object = json.loads(run_row["output_object_json"])
        except (json.JSONDecodeError, TypeError):
            output_object = None

    payload = build_skill_tool_result(
        skill_name,
        {
            "run_id": run_row.get("run_id"),
            "output": output,
            "output_object": output_object,
            "runtime_mode": run_row.get("runtime_mode") or "default",
            "artifacts": artifacts,
            "warnings": warnings,
        },
    )
    if bridge_conn is not None and session_id and user_id and run_row.get("run_id"):
        try:
            metas = bridge_run_artifacts_to_session(
                bridge_conn,
                session_id=session_id,
                user_id=user_id,
                run_id=str(run_row["run_id"]),
                skill_name=skill_name,
                tool_result_payload=payload,
            )
            if metas:
                payload["artifact_metas"] = metas
        except Exception:
            logger.exception(
                "recovery path: bridge_run_artifacts_to_session failed (session=%s run=%s)",
                session_id, run_row.get("run_id"),
            )
    return json.dumps(payload, ensure_ascii=False)


def _list_session_run_skill_tool_calls(conn, session_id: str) -> list[dict]:
    rows = fetch_all(
        conn,
        """
        SELECT tc.message_id, tc.tool_call_id, tc.tool_name, tc.created_at, tc.seq,
               EXISTS (
                   SELECT 1
                   FROM chat_messages tr
                   WHERE tr.tool_call_id = tc.tool_call_id
                     AND tr.message_type = 'tool_result'
               ) AS has_result
        FROM chat_messages tc
        WHERE tc.session_id = %s
          AND tc.message_type = 'tool_call'
          AND tc.tool_name IN ('run_skill', 'default_agent')
        ORDER BY tc.seq ASC
        """,
        (session_id,),
    )
    tool_calls: list[dict] = []
    for row in rows:
        tool_call_id = str(row.get("tool_call_id") or row.get("message_id") or "").strip()
        if not tool_call_id:
            continue
        tool_calls.append(
            {
                **dict(row),
                "tool_call_id": tool_call_id,
                "has_result": bool(row.get("has_result")),
            }
        )
    return tool_calls


def _list_session_general_runs(
    conn,
    *,
    session_id: str,
    user_id: str,
    oldest_created_at: str | None,
) -> list[dict]:
    if not oldest_created_at:
        return []

    # Chat tool executions are persisted in general_runs with run_purpose='chat_tool'.
    # production_skill_runs_view intentionally filters to production_review, so it
    # cannot be used for replaying active chat progress after refresh/polling.
    candidate_runs = fetch_all(
        conn,
        """
        SELECT gr.run_id, gr.status, gr.runtime_mode, gr.created_at, gr.started_at, gr.ended_at,
               gr.duration_ms, gr.error_text, gr.output, gr.output_artifacts_json, gr.warnings_json,
               gr.options_json, gr.last_heartbeat_at
        FROM general_runs gr
        WHERE gr.external_run_id IS NULL
          AND gr.user_id = %s
          AND gr.created_at >= %s
        ORDER BY gr.created_at ASC
        """,
        (user_id, oldest_created_at),
    )

    runs_for_session: list[dict] = []
    for row in candidate_runs:
        if _run_chat_session_id(row) != session_id:
            continue
        runs_for_session.append(dict(row))
    return runs_for_session


def _run_chat_session_id(row: dict) -> str:
    try:
        options = json.loads(row.get("options_json") or "{}")
    except (json.JSONDecodeError, TypeError):
        return ""
    if not isinstance(options, dict):
        return ""
    return str(options.get("chat_session_id") or "")


def _match_session_tool_calls_to_runs(tool_calls: list[dict], runs_for_session: list[dict]) -> list[tuple[dict, Optional[dict]]]:
    matches: list[tuple[dict, Optional[dict]]] = []
    used_run_ids: set[str] = set()

    for tool_call in tool_calls:
        pending_created_at = _parse_iso_datetime(tool_call.get("created_at"))
        run_match: Optional[dict] = None
        for run in runs_for_session:
            run_id = str(run.get("run_id") or "").strip()
            if not run_id or run_id in used_run_ids:
                continue
            created_at = _parse_iso_datetime(run.get("created_at"))
            if created_at is None:
                continue
            if pending_created_at is not None and created_at < pending_created_at:
                continue
            run_match = run
            used_run_ids.add(run_id)
            break
        matches.append((tool_call, run_match))

    return matches


def _build_session_run_progress_by_tool_call(conn, session: dict) -> dict[str, dict]:
    session_id = str(session.get("session_id") or "").strip()
    user_id = str(session.get("user_id") or "").strip()
    if not session_id or not user_id:
        return {}

    tool_calls = _list_session_run_skill_tool_calls(conn, session_id)
    if not tool_calls:
        return {}

    runs_for_session = _list_session_general_runs(
        conn,
        session_id=session_id,
        user_id=user_id,
        oldest_created_at=tool_calls[0].get("created_at"),
    )
    if not runs_for_session:
        return {}

    events_by_run_id: dict[str, list[dict]] = {}
    progress_by_tool_call: dict[str, dict] = {}
    latest_terminal: tuple[int, dict, dict] | None = None

    for tool_call, run in _match_session_tool_calls_to_runs(tool_calls, runs_for_session):
        if run is None:
            continue

        run_id = str(run.get("run_id") or "").strip()
        tool_call_id = str(tool_call.get("tool_call_id") or "").strip()
        if not run_id or not tool_call_id:
            continue

        if run_id not in events_by_run_id:
            events_by_run_id[run_id] = list_general_run_events(conn, run_id)

        heartbeat = run.get("last_heartbeat_at")
        entry = {
            "runId": run_id,
            "status": str(run.get("status") or "running"),
            "events": events_by_run_id[run_id],
            "last_heartbeat_at": heartbeat.isoformat() if heartbeat else None,
        }

        if not tool_call.get("has_result"):
            progress_by_tool_call[tool_call_id] = entry
            continue

        if entry["status"] in {"success", "failed", "cancelled"}:
            seq = int(tool_call.get("seq") or 0)
            latest_terminal = (seq, tool_call, entry)

    if latest_terminal is not None:
        _, tool_call, entry = latest_terminal
        tool_call_id = str(tool_call.get("tool_call_id") or "").strip()
        if tool_call_id and tool_call_id not in progress_by_tool_call:
            progress_by_tool_call[tool_call_id] = entry

    return progress_by_tool_call


def _attach_capability_selection_events(conn, progress_by_tool_call: dict[str, dict]) -> None:
    """Restore one safe selection CTA from the authoritative tool Receipt.

    Pi lifecycle events intentionally omit tool result bodies. The selection is
    a product action, so the authorized Chat projection restores only its
    bounded public payload after the run has qualified successfully.
    """

    for progress in progress_by_tool_call.values():
        if not isinstance(progress, dict) or progress.get("status") != "success":
            continue
        run_id = str(progress.get("runId") or "").strip()
        if not run_id:
            continue
        rows = fetch_all(
            conn,
            """SELECT invocation.tool_name,receipt.status,receipt.effect_committed,
                      receipt.termination_eligible,receipt.result_json,
                      receipt.business_refs,receipt.artifact_refs,
                      host.capability_state_json,turn.dispatch_context_json,
                      EXISTS(
                        SELECT 1 FROM general_runs child
                         WHERE COALESCE(child.options_json,'{}')::jsonb
                                   ->> 'parent_agent_run_id'=invocation.run_id
                           AND COALESCE(child.options_json,'{}')::jsonb
                                   ->> 'parent_agent_invocation_id'=invocation.invocation_id::text
                      ) AS child_run_exists
                 FROM domain_tool_invocations invocation
                 JOIN domain_tool_receipts receipt
                   ON receipt.invocation_id=invocation.invocation_id
                 JOIN agent_host_runs host
                   ON host.runtime_run_id=invocation.run_id
            LEFT JOIN chat_agent_turns turn ON turn.runtime_run_id=invocation.run_id
                WHERE invocation.run_id=%s
                  AND invocation.tool_name IN ('list_skills','request_skill_selection','run_skill')
                  AND receipt.status='succeeded'
                ORDER BY invocation.created_at,invocation.invocation_id""",
            (run_id,),
        )
        controls = []
        for row in rows:
            result = row.get("result_json") if isinstance(row.get("result_json"), dict) else {}
            capability_state = (
                row.get("capability_state_json")
                if isinstance(row.get("capability_state_json"), dict)
                else {}
            )
            if is_capability_selection_control(
                tool_name=str(row.get("tool_name") or ""),
                receipt_status=str(row.get("status") or ""),
                effect_committed=row.get("effect_committed") is True,
                termination_eligible=row.get("termination_eligible") is True,
                result=result,
                business_refs=row.get("business_refs"),
                artifact_refs=row.get("artifact_refs"),
                capability_executed=bool(capability_state.get("capability_executed")),
                child_run_exists=bool(row.get("child_run_exists")),
            ):
                controls.append((result, row.get("dispatch_context_json")))
        if len(controls) != 1:
            continue
        result, dispatch_context = controls[0]
        selection = dict(result["selection"])
        # Presentation comes from the accepted turn even when a shared older
        # Host emitted a legacy receipt. This never grants execution authority
        # or manufactures missing material requirements.
        if isinstance(dispatch_context, dict) and dispatch_context.get("composer_skill_mode") == "prepare":
            selection["composer_skill_mode"] = "prepare"
        events = progress.get("events") if isinstance(progress.get("events"), list) else []
        if any(
            isinstance(event, dict)
            and event.get("event_type") == "capability_selection_required"
            for event in events
        ):
            continue
        seq = max(
            (int(event.get("seq") or 0) for event in events if isinstance(event, dict)),
            default=0,
        ) + 1
        progress["events"] = [
            *events,
            {
                "seq": seq,
                "event_type": "capability_selection_required",
                "status": "done",
                "label": "请选择能力",
                "payload": {
                    "selection": selection,
                    "display_title": "请选择能力",
                    "display_summary": str(result.get("display_summary") or "请选择一个能力继续"),
                },
            },
        ]


def _attach_child_delivery_events(conn, progress_by_tool_call: dict[str, dict]) -> None:
    """Restore delivery failure/recovery state without rewriting old receipts."""

    for progress in progress_by_tool_call.values():
        if not isinstance(progress, dict):
            continue
        parent_run_id = str(progress.get("runId") or "").strip()
        if not parent_run_id:
            continue
        rows = fetch_all(
            conn,
            """SELECT receipt.result_json
                 FROM domain_tool_invocations invocation
                 JOIN domain_tool_receipts receipt
                   ON receipt.invocation_id=invocation.invocation_id
                WHERE invocation.run_id=%s AND invocation.tool_name='run_skill'
                  AND receipt.status='succeeded'
                ORDER BY invocation.created_at,invocation.invocation_id""",
            (parent_run_id,),
        )
        failed: dict[str, Any] | None = None
        for row in rows:
            result = row.get("result_json")
            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except json.JSONDecodeError:
                    result = {}
            if isinstance(result, dict) and str(
                result.get("code") or result.get("error_code") or ""
            ) == "child_artifact_delivery_failed":
                failed = result
        if failed is None:
            continue
        child_run_id = str(failed.get("child_run_id") or "").strip()
        recovered = fetch_one(
            conn,
            """SELECT event_id FROM general_run_events
                WHERE run_id=%s AND event_type='artifact_delivery_recovered'
                LIMIT 1""",
            (child_run_id,),
        )
        events = progress.get("events") if isinstance(progress.get("events"), list) else []
        projected_event_type = (
            "artifact_delivery_recovered"
            if recovered
            else "child_artifact_delivery_failed"
        )
        if any(
            isinstance(event, dict)
            and event.get("event_type") == projected_event_type
            for event in events
        ):
            continue
        seq = max(
            (int(event.get("seq") or 0) for event in events if isinstance(event, dict)),
            default=0,
        ) + 1
        progress["events"] = [
            *events,
            {
                "seq": seq,
                "event_type": projected_event_type,
                "status": "done" if recovered else "error",
                "label": "文件交付已恢复" if recovered else "文件交付失败",
                "detail": (
                    "文件已恢复到当前会话"
                    if recovered
                    else "文件已生成，可直接重试交付，不会重新生成"
                ),
                "payload": {
                    "child_run_id": child_run_id,
                    "delivery_retryable": not bool(recovered),
                },
            },
        ]


def _recover_pinned_skill_pending_tool_results(conn, session: dict) -> int:
    """Repair dangling pinned-skill tool calls on session fetch.

    This covers runs that already finished or timed out in the backend but never
    wrote tool_result back to chat_messages, which otherwise leaves the UI stuck
    in a perpetual "executing" state.
    """
    if session.get("session_type") != "pinned_skill":
        return 0

    session_id = str(session.get("session_id") or "").strip()
    skill_id = str(session.get("pinned_skill_id") or "").strip()
    user_id = str(session.get("user_id") or "").strip()
    if not session_id or not skill_id or not user_id:
        return 0

    pending_calls = fetch_all(
        conn,
        """
        SELECT message_id, tool_call_id, tool_name, created_at
        FROM chat_messages tc
        WHERE tc.session_id = %s
          AND tc.message_type = 'tool_call'
          AND tc.tool_name = 'run_skill'
          AND NOT EXISTS (
              SELECT 1
              FROM chat_messages tr
              WHERE tr.tool_call_id = tc.tool_call_id
                AND tr.message_type = 'tool_result'
          )
        ORDER BY tc.seq ASC
        """,
        (session_id,),
    )
    if not pending_calls:
        return 0

    oldest_created_at = pending_calls[0].get("created_at")
    candidate_runs = fetch_all(
        conn,
        """
        SELECT gr.run_id, gr.status, gr.runtime_mode, gr.created_at, gr.started_at, gr.ended_at,
               gr.duration_ms, gr.error_text, gr.output, gr.output_object_json, gr.output_artifacts_json,
               gr.warnings_json, gr.options_json,
               EXISTS (SELECT 1 FROM encounter_run_bindings erb WHERE erb.run_id=gr.run_id) AS patient_record_bound
        FROM general_runs gr
        WHERE gr.external_run_id IS NULL
          AND gr.user_id = %s
          AND gr.skill_id = %s
          AND gr.created_at >= %s
          AND gr.parent_run_id IS NULL
        ORDER BY gr.created_at ASC
        """,
        (user_id, skill_id, oldest_created_at),
    )

    skill_row = fetch_one(conn, "SELECT skill_name FROM skills WHERE skill_id = %s", (skill_id,))
    skill_name = str((skill_row or {}).get("skill_name") or "技能")
    settings = get_settings()
    stale_after_seconds = max(
        int(settings.llm_timeout_seconds) + 60,
        int(settings.sandbox_timeout_seconds) + 60,
        300,
    )

    runs_for_session: list[dict] = []
    for row in candidate_runs:
        try:
            options = json.loads(row.get("options_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        if options.get("chat_session_id") == session_id:
            runs_for_session.append(dict(row))

    if not runs_for_session:
        recovered_without_run = 0
        for pending in pending_calls:
            age_seconds = _compute_run_age_seconds({"created_at": pending.get("created_at")})
            if age_seconds <= stale_after_seconds:
                continue
            reason = (
                f"stale pinned skill tool call auto-recovered after {age_seconds}s without a run record"
            )
            tool_result_json = _build_recovered_pinned_skill_tool_result(
                skill_name,
                {
                    "status": "failed",
                    "runtime_mode": "deep_agent",
                    "error_text": reason,
                    "output": "",
                    "warnings_json": json.dumps([reason], ensure_ascii=False),
                },
            )
            inserted = append_tool_result_if_absent(
                conn,
                session_id,
                "assistant",
                tool_result_json,
                tool_call_id=pending["tool_call_id"],
                tool_name="run_skill",
                tool_result_json=tool_result_json,
            )
            if inserted:
                recovered_without_run += 1
        return recovered_without_run

    recovered = 0
    used_run_ids: set[str] = set()
    for pending in pending_calls:
        pending_created_at = _parse_iso_datetime(pending.get("created_at"))
        if pending_created_at is None:
            continue

        run_match: Optional[dict] = None
        for run in runs_for_session:
            if run.get("run_id") in used_run_ids:
                continue
            created_at = _parse_iso_datetime(run.get("created_at"))
            if created_at is None or created_at < pending_created_at:
                continue
            run_match = run
            break

        if run_match is None:
            continue

        if run_match.get("status") == "running":
            idle_seconds = _compute_run_idle_seconds(conn, run_match)
            from app.services.material_blocks.run_budget import LIMITS as material_limits
            run_stale_after = max(stale_after_seconds, material_limits['max_run_seconds']) if run_match.get('patient_record_bound') else stale_after_seconds
            if idle_seconds <= run_stale_after:
                continue
            now = utc_now_iso()
            reason = (
                f"stale pinned skill run auto-recovered after {idle_seconds}s inactivity timeout"
            )
            execute(
                conn,
                """
                UPDATE general_runs
                SET status = 'failed',
                    error_text = COALESCE(error_text, %s),
                    ended_at = %s,
                    error_stage = COALESCE(error_stage, 'chat_session_recovery')
                WHERE run_id = %s
                """,
                (reason[:500], now, run_match["run_id"]),
            )
            from app.services.general_run_event_service import append_general_run_event

            append_general_run_event(
                conn,
                run_match["run_id"],
                event_type="failed",
                status="error",
                label="会话恢复超时",
                detail=reason,
                payload={
                    "error_stage": "chat_session_recovery",
                    "stale_after_seconds": stale_after_seconds,
                    "idle_seconds": idle_seconds,
                },
            )
            conn.commit()
            run_match = {
                **run_match,
                "status": "failed",
                "error_text": reason,
                "ended_at": now,
            }

        if run_match.get("status") not in {"success", "failed"}:
            continue

        tool_result_json = _build_recovered_pinned_skill_tool_result(
            skill_name,
            run_match,
            bridge_conn=conn,
            session_id=session_id,
            user_id=user_id,
        )
        inserted = append_tool_result_if_absent(
            conn,
            session_id,
            "assistant",
            tool_result_json,
            tool_call_id=pending["tool_call_id"],
            tool_name="run_skill",
            tool_result_json=tool_result_json,
        )
        if inserted:
            recovered += 1
            used_run_ids.add(str(run_match.get("run_id") or ""))

    return recovered


router = APIRouter(prefix="/chat", tags=["chat"])

# ─── Attachment helpers ───────────────────────────────────────────

_CHAT_MAX_ATTACHMENTS = 5
_CHAT_MAX_CHARS_PER_FILE = 8000
_CHAT_MAX_ATTACHMENT_CHARS = 16000


def _get_kb_parsed_text(conn, file_id: str) -> str | None:
    """Read high-quality parsed text from KB chunks if available.

    Returns concatenated chunk text if the file has been successfully
    parsed and indexed by KB worker, otherwise None.
    """
    doc = fetch_one(conn,
        """SELECT doc_id FROM kb_documents
           WHERE source_file_id = %s AND is_searchable = TRUE""",
        (file_id,))
    if not doc:
        return None
    from app.services.document_version_scope_service import active_version_predicate

    chunks = fetch_all(conn,
        f"""SELECT kc.chunk_text FROM kb_chunks kc
             WHERE kc.doc_id = %s AND {active_version_predicate(alias='kc')}
               AND {exclude_figure_text_sql('kc.source_ref_json')}
             ORDER BY kc.chunk_order""",
        (doc["doc_id"],))
    if not chunks:
        return None
    return "\n\n".join(c["chunk_text"] for c in chunks)


def _get_file_parse_status(conn, file_id: str) -> dict:
    """Query parse/index status for a chat attachment file.

    Ready semantics differ by file type:
    - PDF: must wait for KB worker (is_searchable=TRUE) for complete content.
    - Non-PDF: inline_context is sufficient (秒 ready).
    """
    file_row = fetch_one(
        conn,
        "SELECT original_name, storage_backend, storage_key, stored_path, inline_context, source_channel FROM files WHERE file_id = %s",
        (file_id,),
    )
    if not file_row:
        return {"file_id": file_id, "parse_status": "no_doc", "is_ready": False, "progress": 0}

    file_name_hint = str(
        file_row.get("original_name")
        or file_row.get("storage_key")
        or file_row.get("stored_path")
        or ""
    ).lower()
    is_pdf = file_name_hint.endswith(".pdf")
    has_inline = bool((file_row.get("inline_context") or "").strip())
    is_chat_temp_pdf = is_pdf and file_row.get("source_channel") == "chat_upload"

    if is_chat_temp_pdf:
        # Chat uploads never get a kb_documents row (temporary attachment path):
        # readiness depends only on the PyMuPDF inline text layer, not on any
        # background parse that will never happen.
        return {
            "file_id": file_id,
            "parse_status": "ready" if has_inline else "fast_text_unavailable",
            "is_ready": has_inline,
            "progress": 100,
            "source_kind": "temporary_chat_pdf",
            "parse_quality": "text_layer_fast" if has_inline else None,
            "readiness_reason": None if has_inline else "fast_text_unavailable",
        }

    doc = fetch_one(conn,
        """SELECT doc_id, parse_status, index_status, is_searchable, parse_failed_pages
           FROM kb_documents WHERE source_file_id = %s
           ORDER BY created_at DESC LIMIT 1""",
        (file_id,))

    if not doc:
        # No KB doc → pure inline_context check (non-PDF or legacy data)
        return {"file_id": file_id, "parse_status": "ready" if has_inline else "no_doc",
                "is_ready": has_inline, "progress": 100 if has_inline else 0}

    ps = doc["parse_status"]
    ix = doc["index_status"]
    is_searchable = bool(doc.get("is_searchable"))

    if is_pdf:
        # PDF: must wait for KB completion for full OCR content
        is_ready = is_searchable
    else:
        # Non-PDF: inline_context is enough, don't wait for KB
        is_ready = has_inline or is_searchable

    if is_ready:
        progress = 100
    elif ps == "failed":
        progress = 100  # done, just failed
    elif ps == "success" and ix in ("pending", "queued", "running"):
        progress = 70
    elif ps == "running":
        progress = 40
    elif ps in ("pending", "queued"):
        progress = 10
    else:
        progress = 0

    result: dict = {
        "file_id": file_id,
        "parse_status": ps,
        "index_status": ix,
        "is_ready": is_ready,
        "progress": progress,
    }

    # Partial success hint
    if is_searchable and (doc.get("parse_failed_pages") or 0) > 0:
        result["warning"] = f"文档已解析，但有 {doc['parse_failed_pages']} 页无法识别"

    return result


@router.get("/files/{file_id}/parse-status")
def get_chat_file_parse_status(file_id: str, user_id: str = Depends(get_user_id)):
    """Query the parse/index status of a chat attachment file.

    Used by frontend to show progress and decide when to enable send button.
    Ownership check allows both the uploader and any authenticated user
    (file_id is opaque and unguessable).
    """
    with get_conn() as conn:
        row = fetch_one(conn,
            "SELECT file_id FROM files WHERE file_id = %s",
            (file_id,))
        if not row:
            raise HTTPException(status_code=404, detail="file not found")
        return _get_file_parse_status(conn, file_id)


def _read_file_content(
    file_ref: str | dict,
    file_id: str | None = None,
    *,
    safety_metadata: dict[str, Any] | None = None,
) -> str:
    """Read file content as text.

    Priority:
    1. KB parsed text (high quality, from async KB worker)
    2. For PDF: read stored inline_context only (never re-trigger sync OCR)
    3. For non-PDF: extract_inline_context (fast) → direct text read
    """
    # 1. Try KB parsed result first (best quality)
    if file_id:
        try:
            with get_conn() as conn:
                from app.services.document_table_page_safety_service import (
                    read_degraded_safe_text,
                )

                safe = read_degraded_safe_text(conn, file_id)
                if safe["state"] in {"degraded", "indeterminate"}:
                    if safety_metadata is not None:
                        safety_metadata["source_safety_state"] = safe["state"]
                        safety_metadata["warnings"] = safe["warnings"]
                    return str(safe.get("content") or "")
                kb_text = _get_kb_parsed_text(conn, file_id)
                if kb_text and kb_text.strip():
                    return kb_text
        except Exception:
            if safety_metadata is not None:
                safety_metadata["source_safety_state"] = "indeterminate"
                safety_metadata["warnings"] = [
                    {
                        "code": "document_source_safety_indeterminate",
                        "excluded_page_numbers": [],
                    }
                ]
            return ""

    try:
        p = resolve_file_reference_path(file_ref)
    except (FileNotFoundError, FileResolverError, StorageKeyError) as exc:
        logger.warning("Failed to resolve chat file reference for inline content read", exc_info=exc)
        return ""
    if not p.exists():
        return ""

    suffix = p.suffix.lower()

    # 2. PDF: only use stored inline_context, never re-trigger sync OCR
    if suffix == ".pdf":
        if file_id:
            try:
                with get_conn() as conn:
                    row = fetch_one(conn, "SELECT inline_context FROM files WHERE file_id = %s", (file_id,))
                    if row and (row.get("inline_context") or "").strip():
                        return row["inline_context"]
            except Exception:
                pass
        return ""

    # 3. Non-PDF: extract_inline_context (fast)
    from app.services.ingest_service import extract_inline_context
    try:
        result = extract_inline_context(p)
        if result and result.strip():
            return result
    except Exception:
        pass

    # 4. Fallback: direct text read
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def _fetch_upload_rows(conn, file_ids: List[str], user_id: str) -> dict:
    """Fetch uploaded files with ownership check. Returns {file_id: row}."""
    placeholders = ",".join(["%s"] * len(file_ids))
    rows = fetch_all(
        conn,
        f"""SELECT f.file_id, f.original_name, f.storage_backend, f.storage_key, f.stored_path, f.inline_context,
                   f.source_channel,
                   EXISTS(
                       SELECT 1 FROM kb_documents kd
                       WHERE kd.source_file_id = f.file_id AND kd.is_searchable = TRUE
                   ) AS is_searchable
            FROM files f
            WHERE f.file_id IN ({placeholders}) AND f.uploaded_by = %s""",
        tuple(file_ids) + (user_id,),
    )
    return {r["file_id"]: r for r in rows}


def _fetch_referenced_rows(conn, file_ids: List[str], user_id: str, *, is_admin: bool = False) -> dict:
    """Fetch library files with department-aware visibility check. Returns {file_id: row}."""
    from app.services.object_access_policy import build_object_read_where, _lookup_user_department
    role = "admin" if is_admin else "member"
    department = None if is_admin else _lookup_user_department(conn, user_id)
    vis_sql, vis_params = build_object_read_where(
        user_id=user_id, role=role, department=department,
        table_alias="f", owner_column="owner_user_id",
    )
    placeholders = ",".join(["%s"] * len(file_ids))
    rows = fetch_all(
        conn,
        f"""SELECT f.file_id, f.original_name, f.storage_backend, f.storage_key, f.stored_path, f.inline_context,
                   f.visibility_scope, f.owner_user_id, f.source_channel,
                   EXISTS(
                       SELECT 1 FROM kb_documents kd
                       WHERE kd.source_file_id = f.file_id AND kd.is_searchable = TRUE
                   ) AS is_searchable
            FROM files f
            WHERE f.file_id IN ({placeholders})
              AND f.lifecycle_status = 'active'
              AND {vis_sql}""",
        tuple(file_ids) + tuple(vis_params),
    )
    return {r["file_id"]: r for r in rows}


def _load_attachment_contents(
    conn, file_ids: List[str], user_id: str = "default"
) -> list:
    """Load uploaded file contents with ownership check (legacy path).

    Returns list of dicts: [{file_id, filename, content_truncated, origin}]
    """
    if not file_ids:
        return []
    file_ids = file_ids[:_CHAT_MAX_ATTACHMENTS]
    file_map = _fetch_upload_rows(conn, file_ids, user_id)
    return _materialize_snapshots(file_ids, file_map, origin="upload")


def _load_referenced_file_contents(
    conn, file_ids: List[str], user_id: str = "default",
    *, files_remaining: int = _CHAT_MAX_ATTACHMENTS,
    chars_used: int = 0,
    is_admin: bool = False,
) -> list:
    """Load library file contents with visibility check.

    Accepts budget params so the caller can enforce a single global limit
    across uploads + references.

    Returns list of dicts: [{file_id, filename, content_truncated, origin}]
    """
    if not file_ids:
        return []
    file_ids = file_ids[:files_remaining]
    file_map = _fetch_referenced_rows(conn, file_ids, user_id, is_admin=is_admin)
    return _materialize_snapshots(
        file_ids, file_map, origin="reference", chars_used=chars_used,
    )


def _materialize_snapshots(
    file_ids: List[str],
    file_map: dict,
    origin: str,
    chars_used: int = 0,
) -> list:
    """Build snapshot list from fetched rows with shared char budget.

    Each snapshot carries an `origin` tag ("upload" or "reference").
    """
    result = []
    total_chars = chars_used
    for fid in file_ids:
        row = file_map.get(fid)
        if not row:
            continue
        if total_chars >= _CHAT_MAX_ATTACHMENT_CHARS:
            from app.services.runtime_limit_visibility import safe_prefix_hit as prefix_hit
            result.append({
                "file_id": fid,
                "filename": row["original_name"],
                "content_truncated": f"[文件: {row['original_name']} — 内容过长已省略]",
                "origin": origin,
                "limit_hits": prefix_hit(key='chat.attachments.total_chars', original=None, delivered=0,
                    maximum=_CHAT_MAX_ATTACHMENT_CHARS, phase='persist', code='result_projection_cap',
                    scope=dict(file_id=fid, delivery='attachment_snapshot_only')),
            })
            continue
        file_name = str(
            row.get("original_name")
            or row.get("storage_key")
            or row.get("stored_path")
            or ""
        )
        _is_pdf = Path(file_name).suffix.lower() == ".pdf"
        is_chat_temp_pdf = _is_pdf and row.get("source_channel") == "chat_upload"
        snapshot_meta: dict = {}
        if is_chat_temp_pdf:
            # Chat uploads never create a kb_documents row, so is_searchable
            # would stay false forever — readiness depends only on the
            # PyMuPDF inline text layer captured at upload time.
            inline = (row.get("inline_context") or "").strip()
            snapshot_meta["source_kind"] = "temporary_chat_pdf"
            if inline:
                content = inline
                snapshot_meta["parse_quality"] = "text_layer_fast"
            else:
                content = "[临时附件快速读取不足，无法用于本轮问答；如需精确解析请上传至资料库]"
                snapshot_meta["readiness_reason"] = "fast_text_unavailable"
        elif _is_pdf and not row.get("is_searchable"):
            # PDF not yet ready: don't inject partial inline_context.  A
            # canonical row whose active safety state cannot be proven is
            # omitted with an explicit warning instead of looking like an
            # ordinary background parse.
            try:
                from app.services.document_table_page_safety_service import (
                    read_degraded_safe_text,
                )

                with get_conn() as safety_conn:
                    safe = read_degraded_safe_text(safety_conn, fid)
            except Exception:
                safe = {
                    "state": "indeterminate",
                    "content": "",
                    "warnings": [{
                        "code": "document_source_safety_indeterminate",
                        "excluded_page_numbers": [],
                    }],
                }
            if safe["state"] in {"degraded", "indeterminate"}:
                content = str(safe.get("content") or "")
                snapshot_meta["source_safety_state"] = safe["state"]
                snapshot_meta["warnings"] = safe["warnings"]
            else:
                content = "[PDF 正在后台解析中，暂不可用于问答]"
        elif not row.get("is_searchable") and row.get("inline_context"):
            content = row["inline_context"]
        else:
            content = _read_file_content(
                row,
                file_id=fid,
                safety_metadata=snapshot_meta,
            )
        from app.services.runtime_limit_visibility import safe_prefix_hit as prefix_hit
        original_chars = len(content)
        entries = prefix_hit(key='chat.attachments.file_chars', original=original_chars,
            delivered=min(original_chars, _CHAT_MAX_CHARS_PER_FILE), maximum=_CHAT_MAX_CHARS_PER_FILE,
            phase='persist', code='result_projection_cap', scope=dict(file_id=fid, delivery='attachment_snapshot_only'))
        if len(content) > _CHAT_MAX_CHARS_PER_FILE:
            content = content[:_CHAT_MAX_CHARS_PER_FILE] + "\n...[内容已截断]"
        remaining = _CHAT_MAX_ATTACHMENT_CHARS - total_chars
        entries.extend(prefix_hit(key='chat.attachments.total_chars', original=min(original_chars, _CHAT_MAX_CHARS_PER_FILE),
            delivered=min(original_chars, _CHAT_MAX_CHARS_PER_FILE, remaining), maximum=_CHAT_MAX_ATTACHMENT_CHARS,
            phase='persist', code='result_projection_cap', scope=dict(file_id=fid, delivery='attachment_snapshot_only')))
        if len(content) > remaining:
            content = content[:remaining] + "\n...[内容已截断]"
        total_chars += len(content)
        result.append({
            "file_id": fid,
            "filename": row["original_name"],
            "content_truncated": content,
            "origin": origin,
            **snapshot_meta,
            **(dict(limit_hits=entries) if entries else {}),
        })
    return result


# ─── Model validation ──────────────────────────────────────────────

def _validate_model_name(model_name: Optional[str]) -> None:
    if model_name is None:
        return
    from app.services.system_settings_service import validate_llm_model_name

    with get_conn() as conn:
        try:
            validate_llm_model_name(conn, model_name)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


def _require_session_owner(conn, session_id: str, user_id: str) -> dict:
    """Get session and verify ownership. Raises 404/403."""
    session = get_session(conn, session_id)
    if not session:
        raise HTTPException(404, "Session not found")
    if session.get("user_id", "default") != user_id:
        raise HTTPException(403, "无权访问此会话")
    return session


def _require_session_access(
    conn,
    session_id: str,
    *,
    user_id: str,
    is_admin: bool = False,
) -> dict:
    """Get session and verify access. Admins may read cross-user session artifacts."""
    session = get_session(conn, session_id)
    if not session:
        raise HTTPException(404, "Session not found")
    if not is_admin and session.get("user_id", "default") != user_id:
        raise HTTPException(403, "无权访问此会话")
    return session


# ─── Session CRUD ──────────────────────────────────────────────────

def _validate_default_skill(conn, skill_id: str, user_id: str) -> None:
    """Validate default_skill_id is resolvable + accessible. Raises 422 otherwise."""
    from app.llm.chat_tools import _resolve_skill_by_id
    from app.services.skill_predicates import is_skill_drift

    # Resolve permissions using the same predicate as execute_run_skill().
    # Admin role not enforced here — viewer/member both allowed to set defaults,
    # but the underlying skill must be visible to them.
    row = _resolve_skill_by_id(conn, skill_id, user_id=user_id, is_admin=False)
    if not row:
        skill = fetch_one(conn, "SELECT status, archived_at FROM skills WHERE skill_id = %s", (skill_id,))
        if skill and skill.get("status") == "archived":
            raise HTTPException(status_code=409, detail="skill_archived_must_restore_first")
        if skill and is_skill_drift(skill):
            raise HTTPException(status_code=409, detail="skill_drift_repair_required")
        if skill and skill.get("status") != "published":
            raise HTTPException(status_code=422, detail="not_published")
        raise HTTPException(
            status_code=422,
            detail="指定的技能不存在或无权使用",
        )


@router.post("/sessions", response_model=ChatSessionResponse)
def api_create_session(req: CreateSessionRequest, current_user: CurrentUser = Depends(get_current_user)):
    if req.session_type == "patient_record":
        from app.services.patient_record_access import require_reader
        require_reader(current_user)
        if req.model_name or req.default_skill_id:
            raise HTTPException(422, "PATIENT_RECORD_MIXED_INPUT_NOT_ALLOWED")
        with get_conn() as conn:
            return create_session(conn, user_id=current_user.user_id, title=req.title,
                                  session_type="patient_record", runtime_kind="legacy")
    if req.session_type == "knowledge_query":
        if req.default_skill_id:
            raise HTTPException(
                status_code=422,
                detail="knowledge_query_default_skill_not_allowed",
            )
        if req.model_name:
            raise HTTPException(
                status_code=422,
                detail="knowledge_query_model_selection_not_allowed",
            )
        with get_conn() as conn:
            return create_session(
                conn,
                user_id=current_user.user_id,
                title=req.title,
                runtime_kind="legacy",
                session_type="knowledge_query",
            )

    from app.services.agent_runtime_chat_adapter import (
        AgentChatAdapterError,
        ensure_runtime_session_binding,
        require_default_agent_runtime_ready,
        validate_pi_model,
    )
    from app.services.agent_runtime_node_client import AgentRuntimeNodeClient

    user_id = current_user.user_id
    try:
        runtime_kind = require_default_agent_runtime_ready()
    except AgentChatAdapterError as exc:
        raise HTTPException(exc.status_code, exc.code) from exc
    with get_conn() as conn:
        try:
            validate_pi_model(conn, req.model_name)
        except AgentChatAdapterError as exc:
            raise HTTPException(exc.status_code, exc.code) from exc
        if req.default_skill_id:
            _validate_default_skill(conn, req.default_skill_id, user_id)
        session = create_session(
            conn,
            user_id=user_id,
            title=req.title,
            model_name=req.model_name,
            default_skill_id=req.default_skill_id,
            runtime_kind=runtime_kind,
            session_type="chat",
        )
        if source_qa_enabled_for_user(get_settings(), current_user.user_id) and get_settings().source_qa_default_enabled and not req.default_skill_id:
            preferences = {"default": "source-qa/v2"}
            execute(conn, "UPDATE chat_sessions SET source_qa_preferences=%s::jsonb WHERE session_id=%s",
                (json.dumps(preferences), session["session_id"]))
            conn.commit()
            session["source_qa_preferences"] = preferences
        # Refetch so default_skill_name comes from the JOIN in get_session()
        if req.default_skill_id:
            session = get_session(conn, session["session_id"])
    node = AgentRuntimeNodeClient()
    try:
        ensure_runtime_session_binding(
            chat_session_id=str(session["session_id"]),
            subject_user_id=user_id,
            department_id=current_user.department,
            node=node,
        )
    except Exception as exc:
        with get_conn() as conn:
            execute(
                conn,
                """UPDATE chat_sessions
                      SET status='archived',runtime_lifecycle_state='lifecycle_failed',updated_at=%s
                    WHERE session_id=%s AND message_count=0""",
                (utc_now_iso(), session["session_id"]),
            )
            conn.commit()
        code = exc.code if isinstance(exc, AgentChatAdapterError) else "agent_default_session_provision_failed"
        status_code = exc.status_code if isinstance(exc, AgentChatAdapterError) else 503
        raise HTTPException(status_code, code) from exc
    finally:
        node.close()
    return session


@router.patch("/sessions/{session_id}/default-skill")
def api_update_session_default_skill(
    session_id: str,
    req: UpdateDefaultSkillRequest,
    user_id: str = Depends(get_user_id),
):
    """Update or clear a session's default_skill_id. Returns the default_skill_* subset."""
    from app.services.chat_service import set_session_default_skill

    with get_conn() as conn:
        session = _require_session_owner(conn, session_id, user_id)
        if session.get("session_type") == "patient_record":
            raise HTTPException(422, "PATIENT_RECORD_MIXED_INPUT_NOT_ALLOWED")
        if req.skill_id:
            _validate_default_skill(conn, req.skill_id, user_id)
        updated = set_session_default_skill(conn, session_id, req.skill_id)
    if not updated:
        raise HTTPException(status_code=404, detail="session not found")
    return {
        "session_id": updated.get("session_id"),
        "default_skill_id": updated.get("default_skill_id"),
        "default_skill_name": updated.get("default_skill_name"),
        "default_skill_status": updated.get("default_skill_status"),
    }


@router.get("/sessions/{session_id}/artifacts")
def api_list_session_artifacts(
    session_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    from app.services import session_artifact_service as sas

    with get_conn() as conn:
        _require_session_access(
            conn,
            session_id,
            user_id=current_user.user_id,
            is_admin=(current_user.role or "").lower() == "admin",
        )
        return sas.list_session_artifacts_payload(conn, session_id)


@router.post("/sessions/{session_id}/child-runs/{child_run_id}/retry-delivery")
def api_retry_child_artifact_delivery(
    session_id: str,
    child_run_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Re-index an already successful child run; never execute the Skill again."""

    from app.services.chat_inline_artifact_service import (
        bridge_run_artifacts_to_session,
        build_skill_tool_result,
        verify_artifact_delivery,
    )
    from app.services.general_run_event_service import append_general_run_event
    from app.services.launch_contract_service import resolve_version_completion_contract

    is_admin = (current_user.role or "").lower() == "admin"
    with get_conn() as conn:
        session = _require_session_access(
            conn,
            session_id,
            user_id=current_user.user_id,
            is_admin=is_admin,
        )
        session_user_id = str(session.get("user_id") or "")
        run = fetch_one(
            conn,
            """SELECT run.*,skill.skill_name,version.launch_contract_json,
                      version.output_schema_json,version.runner_scope,
                      version.runtime_adapter,version.execution_protocol,
                      version.output_object_types_json,
                      version.evidence_convergence_json,version.is_published
                 FROM general_runs run
                 JOIN skills skill ON skill.skill_id=run.skill_id
                 JOIN skill_versions version ON version.skill_version_id=run.skill_version_id
                WHERE run.run_id=%s
                FOR UPDATE OF run""",
            (child_run_id,),
        )
        if not run or str(run.get("status") or "") != "success":
            raise HTTPException(409, "child_run_not_successful")
        if str(run.get("user_id") or "") != session_user_id:
            raise HTTPException(403, "child_run_access_denied")
        options = run.get("options_json")
        if isinstance(options, str):
            try:
                options = json.loads(options)
            except json.JSONDecodeError:
                options = {}
        if not isinstance(options, dict):
            options = {}
        if (
            options.get("_source") != "default_agent_child_skill"
            or str(options.get("chat_session_id") or "") != session_id
            or not str(options.get("parent_agent_run_id") or "")
            or not str(options.get("parent_agent_invocation_id") or "")
        ):
            raise HTTPException(409, "child_run_delivery_scope_mismatch")

        version = dict(run)
        completion = resolve_version_completion_contract(version, skill=run)
        if not completion.is_valid_v3 or completion.kind != "artifact":
            raise HTTPException(409, "child_run_delivery_contract_invalid")
        artifacts = run.get("output_artifacts_json")
        warnings = run.get("warnings_json")
        for name, value in (("artifacts", artifacts), ("warnings", warnings)):
            if isinstance(value, str):
                try:
                    parsed = json.loads(value)
                except json.JSONDecodeError:
                    parsed = []
                if name == "artifacts":
                    artifacts = parsed
                else:
                    warnings = parsed
        payload = build_skill_tool_result(
            str(run.get("skill_name") or run.get("skill_id") or "能力"),
            {
                "run_id": child_run_id,
                "output": str(run.get("output") or ""),
                "artifacts": artifacts if isinstance(artifacts, list) else [],
                "warnings": warnings if isinstance(warnings, list) else [],
                "runtime_mode": str(run.get("runtime_mode") or "default"),
            },
        )
        parent_message = fetch_one(
            conn,
            """SELECT message.message_id
                 FROM chat_agent_turns turn
                 JOIN chat_messages message
                   ON message.session_id=turn.chat_session_id
                  AND message.runtime_ref_id=('turn:' || turn.turn_id || ':parent')
                WHERE turn.runtime_run_id=%s AND turn.chat_session_id=%s
                  AND EXISTS(
                        SELECT 1 FROM domain_tool_invocations invocation
                         WHERE invocation.run_id=turn.runtime_run_id
                           AND invocation.invocation_id::text=%s
                           AND invocation.tool_name='run_skill'
                  )
                LIMIT 1""",
            (
                str(options["parent_agent_run_id"]),
                session_id,
                str(options["parent_agent_invocation_id"]),
            ),
        )
        bridge_run_artifacts_to_session(
            conn,
            session_id=session_id,
            user_id=session_user_id,
            run_id=child_run_id,
            skill_name=str(run.get("skill_name") or run.get("skill_id") or "能力"),
            tool_result_payload=payload,
            tool_call_message_id=str((parent_message or {}).get("message_id") or "") or None,
        )
        delivery = verify_artifact_delivery(
            conn,
            session_id=session_id,
            user_id=session_user_id,
            role=str(current_user.role or "member"),
            run_id=child_run_id,
            completion=completion,
            tool_call_message_id=str((parent_message or {}).get("message_id") or "") or None,
        )
        if delivery.get("ok") is not True:
            raise HTTPException(409, "child_artifact_delivery_failed")
        existing_event = fetch_one(
            conn,
            """SELECT event_id FROM general_run_events
                WHERE run_id=%s AND event_type='artifact_delivery_recovered'
                LIMIT 1""",
            (child_run_id,),
        )
        if existing_event is None:
            append_general_run_event(
                conn,
                child_run_id,
                event_type="artifact_delivery_recovered",
                status="done",
                label="文件交付已恢复",
                payload={
                    "chat_session_id": session_id,
                    "parent_agent_run_id": str(options["parent_agent_run_id"]),
                    "artifact_ids": [
                        item["artifact_id"] for item in delivery["artifact_metas"]
                    ],
                },
            )
        conn.commit()
        return {
            "ok": True,
            "child_run_id": child_run_id,
            "artifact_metas": delivery["artifact_metas"],
            "already_delivered": existing_event is not None,
            "recovered": existing_event is None,
        }


def _session_has_attachment_file(conn, session_id: str, file_id: str) -> bool:
    """Return True if file_id appears in any chat_messages.attachment_ids_json of this session.

    The column is TEXT holding a JSON array of file_ids; we scan candidate rows and parse
    JSON in Python rather than using DB-specific JSON operators.
    """
    rows = fetch_all(
        conn,
        """
        SELECT attachment_ids_json
        FROM chat_messages
        WHERE session_id = %s
          AND attachment_ids_json IS NOT NULL
          AND attachment_ids_json != ''
        """,
        (session_id,),
    )
    for row in rows:
        raw = row.get("attachment_ids_json")
        if not raw:
            continue
        try:
            ids = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(ids, list) and file_id in (str(x) for x in ids):
            return True
    return False


def _json_id_list(raw: object) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []

    result: list[str] = []
    seen: set[str] = set()
    for item in parsed:
        value = str(item or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _recent_session_runtime_file_ids(
    conn,
    session_id: str,
    *,
    limit: int = _CHAT_MAX_ATTACHMENTS,
) -> tuple[list[str], list[str]]:
    """Return the latest user-upload/reference file group for follow-up turns.

    Chat uploads are a session context, not just a one-message payload. If the
    user asks a follow-up without re-attaching the file, keep the latest
    attachment group visible to the Default Agent runtime while preserving
    upload/reference origin for the existing permission checks. A later upload
    replaces the previous inherited group; it does not silently merge every
    historical session file into /input.
    """
    if limit <= 0:
        return [], []

    rows = fetch_all(
        conn,
        """
        SELECT attachment_ids_json, referenced_ids_json
        FROM chat_messages
        WHERE session_id = %s
          AND role = 'user'
          AND (
            (attachment_ids_json IS NOT NULL AND attachment_ids_json != '')
            OR (referenced_ids_json IS NOT NULL AND referenced_ids_json != '')
          )
        ORDER BY seq DESC
        LIMIT 20
        """,
        (session_id,),
    )

    for row in rows:
        row_upload_ids = _json_id_list(row.get("attachment_ids_json"))
        upload_seen = set(row_upload_ids)
        row_ref_ids = [
            fid for fid in _json_id_list(row.get("referenced_ids_json"))
            if fid not in upload_seen
        ]
        if not row_upload_ids and not row_ref_ids:
            continue

        upload_ids = row_upload_ids[:limit]
        remaining = max(0, limit - len(upload_ids))
        ref_ids = row_ref_ids[:remaining]
        return upload_ids, ref_ids

    return [], []


def _soft_validate_inherited_runtime_file_ids(
    conn,
    *,
    upload_ids: list[str],
    ref_ids: list[str],
    user_id: str,
    is_admin: bool,
    session_id: str,
) -> tuple[list[str], list[str]]:
    """Keep inherited files only when the current user can still resolve them.

    Explicit current-turn attachments stay strict in run_skill_sync. Inherited
    files are weaker context: if a prior upload was deleted or became
    unreachable, drop the inherited group and let the follow-up proceed without
    files instead of failing an unrelated turn.
    """
    runtime_file_ids = list(upload_ids) + list(ref_ids)
    if not runtime_file_ids:
        return upload_ids, ref_ids

    from app.services.general_task_service import _resolve_runtime_files_with_warnings

    try:
        _resolve_runtime_files_with_warnings(
            conn,
            runtime_file_ids,
            user_id,
            is_admin=is_admin,
        )
    except ValueError as exc:
        logger.info(
            "chat_runtime_files_inherited_dropped session=%s file_count=%s reason=%s",
            session_id,
            len(runtime_file_ids),
            str(exc)[:200],
        )
        return [], []

    return upload_ids, ref_ids


def _raise_session_upload_not_found() -> None:
    """Opaque 404 for session-scoped upload downloads.

    Intentionally hides whether the miss came from:
    - file_id not attached to this session
    - file row deleted
    - backing file missing on disk
    """
    raise HTTPException(status_code=404, detail="file not found")


@router.get("/sessions/{session_id}/uploads/{file_id}/download")
def api_download_session_upload(
    session_id: str,
    file_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Download a user-uploaded file scoped to a chat session.

    v1 uploads are listed via GET /sessions/{id}/artifacts with upload_action='download';
    this endpoint is the concrete download entry-point for those listings.
    """
    import mimetypes as _mimetypes
    import urllib.parse as _urlparse
    from pathlib import Path
    from fastapi.responses import FileResponse

    with get_conn() as conn:
        _require_session_access(
            conn,
            session_id,
            user_id=current_user.user_id,
            is_admin=(current_user.role or "").lower() == "admin",
        )
        if not _session_has_attachment_file(conn, session_id, file_id):
            _raise_session_upload_not_found()
        file_row = fetch_one(
            conn,
            "SELECT original_name, storage_backend, storage_key, stored_path FROM files WHERE file_id = %s",
            (file_id,),
        )
    if not file_row:
        _raise_session_upload_not_found()

    try:
        file_path = require_local_path(file_row)
    except (FileNotFoundError, StorageKeyError, ValueError) as exc:
        logging.getLogger(__name__).warning("Failed to resolve session upload file", exc_info=exc)
        _raise_session_upload_not_found()
    if not file_path.exists():
        _raise_session_upload_not_found()

    original_name = _display_name_for_file_row(file_row)
    content_type = _mimetypes.guess_type(original_name)[0] or "application/octet-stream"

    # RFC 5987 Content-Disposition
    try:
        original_name.encode("ascii")
        ascii_fallback = original_name
    except UnicodeEncodeError:
        suffix = Path(original_name).suffix or ""
        ascii_fallback = f"file{suffix}"
    encoded_name = _urlparse.quote(original_name)

    return FileResponse(
        path=str(file_path),
        media_type=content_type,
        headers={
            "Content-Disposition": (
                f'attachment; filename="{ascii_fallback}"; '
                f"filename*=UTF-8''{encoded_name}"
            ),
        },
    )


@router.post("/artifact-metrics", status_code=204)
def api_emit_artifact_metric(
    payload: dict,
    current_user: CurrentUser = Depends(get_current_user),
):
    from app.services.chat_artifact_metrics import emit_artifact_metric

    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="metric name is required")
    emit_artifact_metric(
        name,
        value=float(payload.get("value") or 1),
        metric_type=str(payload.get("metric_type") or "counter"),
        tags=payload.get("tags") if isinstance(payload.get("tags"), dict) else {},
        user_id=current_user.user_id,
        session_id=str(payload.get("session_id") or "").strip() or None,
    )
    return None


@router.get("/sessions")
def api_list_sessions(
    limit: int = Query(50, ge=1),
    offset: int = Query(0, ge=0),
    q: str | None = Query(None, max_length=200),
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_conn() as conn:
        if q is None:
            return list_sessions(conn, user_id=current_user.user_id, limit=limit, offset=offset)
        # The search shares the list's owner scope; role never broadens that scope.
        try:
            return list_sessions(conn, user_id=current_user.user_id, limit=limit,
                                 q=q, current_user=current_user)
        except Exception as exc:
            import psycopg
            if isinstance(exc, psycopg.errors.QueryCanceled):
                raise HTTPException(503, "搜索超时，请使用更具体的关键词") from exc
            raise


@router.delete("/sessions")
def api_delete_sessions(
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: CurrentUser = Depends(get_current_user),
):
    from app.services.agent_session_lifecycle_service import (
        AgentSessionLifecycleError,
        create_bulk_delete_request,
    )

    if not idempotency_key or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", idempotency_key):
        raise HTTPException(422, "idempotency_key_required")
    try:
        with get_conn() as conn:
            result = create_bulk_delete_request(
                conn,
                subject_user_id=current_user.user_id,
                department_id=current_user.department,
                request_id=idempotency_key,
            )
            conn.commit()
        return result
    except AgentSessionLifecycleError as exc:
        raise HTTPException(exc.status_code, exc.code) from exc


@router.get("/sessions/{session_id}")
def api_get_session(session_id: str, current_user: CurrentUser = Depends(get_current_user)):
    s = get_settings()
    artifacts_on = s.feature_chat_artifacts
    with get_conn() as conn:
        initial = _require_session_access(
            conn,
            session_id,
            user_id=current_user.user_id,
            is_admin=(current_user.role or "").lower() == "admin",
        )
    if initial.get("session_type") == "patient_record":
        from app.services.patient_record_chat import session_owner, binding
        with get_conn() as conn:
            session_owner(conn, session_id, current_user)
            if fetch_one(conn, "SELECT binding_id FROM chat_patient_record_bindings WHERE session_id=%s AND is_bound=true", (session_id,)):
                binding(conn, session_id, current_user)
        return {**initial, "messages": [], "runProgressByToolCall": {}, "source_qa_enabled": False}
    if initial.get("runtime_kind") == "pi_v1":
        try:
            from app.services.agent_runtime_chat_adapter import reconcile_session

            reconcile_session(chat_session_id=session_id)
        except Exception:
            logger.exception("pi chat projection reconciliation failed session=%s", session_id)
    with get_conn() as conn:
        session = _require_session_access(
            conn,
            session_id,
            user_id=current_user.user_id,
            is_admin=(current_user.role or "").lower() == "admin",
        )
        from app.services.chat_composer_policy_service import get_composer_policy
        composer_policy = get_composer_policy(conn, session, current_user=current_user)
        from app.services.chat_skill_run_service import chat_skill_launch_supported
        skill_launch_supported = chat_skill_launch_supported(conn)
        _recover_pinned_skill_pending_tool_results(conn, session)
        # v5: unified GET entry point — core rows + artifact lookup + adapter injection.
        ui_msgs = build_session_ui_messages(
            conn,
            session_id,
            limit=200,
            artifacts_enabled=artifacts_on,
            # Ordinary pi_v1 messages may contain committed composable QFO
            # publications even though the session itself is not document-bound.
            document_feedback_user_id=current_user.user_id,
            evidence_display_is_admin=(current_user.role or "").lower() == "admin",
        )
        if session.get("runtime_kind") == "pi_v1" and session.get("user_id") == current_user.user_id:
            from app.services.chat_model_reference_service import attach_reference_actions

            attach_reference_actions(conn, session_id, ui_msgs)
        if session.get("runtime_kind") == "pi_v1":
            from app.services.agent_runtime_chat_adapter import session_progress

            try:
                run_progress = session_progress(
                    conn,
                    chat_session_id=session_id,
                    is_admin=(current_user.role or "").lower() == "admin",
                )
            except Exception:
                logger.exception("pi chat progress rebuild failed session=%s", session_id)
                run_progress = {}
            _attach_capability_selection_events(conn, run_progress)
            _attach_child_delivery_events(conn, run_progress)
        else:
            run_progress = _build_session_run_progress_by_tool_call(conn, session)
    session_payload = dict(session)
    metrics_raw = session_payload.pop("metrics_json", None)
    # server_now lets the frontend compute heartbeat age without trusting
    # the client clock (timezone drift / skew would otherwise mis-fire the
    # 45s stuck-run alert). ISO 8601 UTC.
    from datetime import datetime, timezone
    from app.services.label_qa_source_service import availability as package_availability
    result = {
        **session_payload,
        "composer_policy": composer_policy,
        "chat_skill_launch_supported": skill_launch_supported,
        "messages": ui_msgs,
        "artifactsEnabled": artifacts_on,
        "source_qa_enabled": source_qa_enabled_for_user(s, current_user.user_id),
        "label_library_qa_available": package_availability()['available'],
        "runProgressByToolCall": run_progress,
        "server_now": datetime.now(timezone.utc).isoformat(),
    }
    if s.chat_orchestration_v2:
        metrics = None
        if metrics_raw:
            try:
                metrics = json.loads(metrics_raw)
            except (json.JSONDecodeError, TypeError):
                pass
        result["metrics"] = metrics
    return result


@router.patch("/sessions/{session_id}", response_model=ChatSessionResponse)
def api_update_session(session_id: str, req: UpdateSessionRequest, user_id: str = Depends(get_user_id)):
    with get_conn() as conn:
        session = _require_session_owner(conn, session_id, user_id)
        if session.get("runtime_kind") == "pi_v1" and req.model_name is not None:
            from app.services.agent_runtime_chat_adapter import (
                AgentChatAdapterError,
                pi_model_selection_locked,
                validate_pi_model,
            )

            if pi_model_selection_locked(conn, chat_session_id=session_id):
                raise HTTPException(409, "agent_default_model_selection_locked")
            try:
                validate_pi_model(conn, req.model_name)
            except AgentChatAdapterError as exc:
                raise HTTPException(exc.status_code, exc.code) from exc
        else:
            _validate_model_name(req.model_name)
        updated = update_session(
            conn, session_id,
            title=req.title, status=req.status, model_name=req.model_name,
        )
    return updated


@router.delete("/sessions/{session_id}")
def api_delete_session(
    session_id: str,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: CurrentUser = Depends(get_current_user),
):
    from app.services.agent_session_lifecycle_service import (
        AgentSessionLifecycleError,
        create_lifecycle_operation,
    )

    if not idempotency_key or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", idempotency_key):
        raise HTTPException(422, "idempotency_key_required")
    try:
        with get_conn() as conn:
            prior = fetch_one(
                conn,
                """SELECT * FROM agent_session_lifecycle_operations
                     WHERE resource_session_id=%s AND request_id=%s AND action='delete'
                       AND subject_user_id=%s""",
                (session_id, idempotency_key, current_user.user_id),
            )
            if prior is not None and prior.get("state") == "succeeded" and prior.get("expected_runtime_session_id") is None:
                response.status_code = 204
                return None
            session = _require_session_owner(conn, session_id, current_user.user_id)
            operation = create_lifecycle_operation(
                conn,
                chat_session_id=session_id,
                request_id=idempotency_key,
                action="delete",
                subject_user_id=current_user.user_id,
                department_id=current_user.department,
                allow_legacy=True,
            )
            if session.get("runtime_kind") == "legacy":
                delete_session(conn, session_id)
                response.status_code = 204
                return None
            conn.commit()
        response.status_code = 202
        return {
            "operation_id": operation["operation_id"],
            "action": "delete",
            "state": operation["state"],
            "status_url": f"/api/v1/chat/sessions/{session_id}/lifecycle-operations/{operation['operation_id']}",
        }
    except AgentSessionLifecycleError as exc:
        raise HTTPException(exc.status_code, exc.code) from exc


# ─── Pinned skill sessions ──────────────────────────────────────────

_DEDICATED_CLIENT_REQUEST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


def _stable_handoff_ids(values: list[str] | None) -> list[str]:
    result: list[str] = []
    for raw in values or []:
        value = str(raw or "").strip()
        if value and value not in result:
            result.append(value)
    return result


def _dedicated_request_hash(req: CreateFreshDedicatedSkillTaskRequest) -> str:
    payload = req.model_dump(mode="json", exclude={"archive_existing_active"})
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _resolved_capability_action(skill: dict[str, Any], version: dict[str, Any]) -> dict[str, Any]:
    from app.services.default_agent_capability_service import derive_default_agent_capability_action, resolve_default_agent_execution_route
    from app.services.launch_contract_service import infer_launch_contract, resolve_version_completion_contract
    from app.services.skill_service import resolve_preferred_entry_shell
    skill_id = str(skill["skill_id"])
    skill_version_id = str(version["skill_version_id"])
    launch_contract = infer_launch_contract(skill=skill, version=version)
    preferred_shell = resolve_preferred_entry_shell(
        skill,
        version,
        launch_contract=launch_contract,
    )
    route = resolve_default_agent_execution_route(preferred_shell)
    completion = resolve_version_completion_contract(version, skill=skill)
    capability = {
        "skill_id": skill_id,
        "resolved_version_id": skill_version_id,
        "execution_route": route,
        "preferred_entry_shell": preferred_shell,
        "entry_shell_policy": version.get("entry_shell_policy") or "auto",
        "launch_contract": launch_contract,
        "completion_contract": {"status": completion.status},
        "availability": {
            "can_launch": True,
            "can_delegate": route == "child_run" and completion.is_valid_v3,
        },
    }
    action = derive_default_agent_capability_action(capability)
    return action


def _resolve_fresh_dedicated_action(
    conn: Any,
    *,
    skill_id: str,
    skill_version_id: str,
    user_id: str,
    is_admin: bool,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    from app.services.default_agent_capability_service import (
        derive_default_agent_capability_action,
        resolve_default_agent_execution_route,
    )
    from app.services.launch_contract_service import (
        infer_launch_contract,
        resolve_version_completion_contract,
    )
    from app.services.skill_run_service import resolve_public_run_target
    from app.services.skill_service import resolve_preferred_entry_shell

    resolved = resolve_public_run_target(
        conn,
        skill_id,
        user_id=user_id,
        is_admin=is_admin,
        version_id=skill_version_id,
    )
    skill = resolved.get("skill")
    version = resolved.get("version")
    if not isinstance(skill, dict):
        raise HTTPException(404, "dedicated_skill_not_found")
    if not isinstance(version, dict) or not resolved.get("can_run"):
        raise HTTPException(409, "dedicated_skill_version_stale")
    if (
        str(version.get("skill_version_id") or "") != skill_version_id
        or not bool(version.get("is_published"))
    ):
        raise HTTPException(409, "dedicated_skill_version_stale")

    action = _resolved_capability_action(skill, version)
    if action.get("action") != "dedicated":
        raise HTTPException(409, "dedicated_action_no_longer_eligible")
    return skill, version, action


def _load_parent_handoff_snapshot(
    conn: Any,
    *,
    parent_run_id: str,
    parent_session_id: str,
    user_id: str,
) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """SELECT host.frozen_target_json,session.resource_id AS chat_session_id,
                  session.subject_user_id,message.attachment_ids_json,
                  message.referenced_ids_json
             FROM agent_host_runs host
             JOIN agent_run_bindings binding ON binding.run_id=host.runtime_run_id
             JOIN agent_session_bindings session ON session.session_id=binding.session_id
             JOIN chat_agent_turns turn
               ON turn.dispatch_context_json->>'runtime_run_id'=host.runtime_run_id
             JOIN chat_messages message ON message.message_id=turn.user_message_id
            WHERE host.runtime_run_id=%s
            LIMIT 1""",
        (parent_run_id,),
    )
    if (
        not row
        or str(row.get("subject_user_id") or "") != user_id
        or str(row.get("chat_session_id") or "") != parent_session_id
    ):
        raise HTTPException(404, "dedicated_parent_task_not_found")
    frozen = row.get("frozen_target_json")
    if isinstance(frozen, str):
        frozen = json.loads(frozen)
    if not isinstance(frozen, dict):
        raise HTTPException(409, "dedicated_parent_snapshot_invalid")
    file_ids = _stable_handoff_ids(_json_id_list(row.get("attachment_ids_json")))
    referenced_ids = [
        value
        for value in _stable_handoff_ids(_json_id_list(row.get("referenced_ids_json")))
        if value not in set(file_ids)
    ]
    accounted = set(file_ids) | set(referenced_ids)
    file_ids.extend(
        value
        for value in _stable_handoff_ids(frozen.get("runtime_file_ids"))
        if value not in accounted
    )
    kb_scope = frozen.get("kb_scope") if isinstance(frozen.get("kb_scope"), dict) else {}
    return {
        "original_request": str(frozen.get("current_user_message") or ""),
        "file_ids": file_ids,
        "referenced_file_ids": referenced_ids,
        "selected_document_ids": _stable_handoff_ids(kb_scope.get("doc_ids")),
        "selected_collection_ids": _stable_handoff_ids(kb_scope.get("collection_ids")),
    }


def _validate_fresh_dedicated_scope(
    conn: Any,
    *,
    req: CreateFreshDedicatedSkillTaskRequest,
    user_id: str,
    is_admin: bool,
) -> list[dict[str, Any]]:
    from app.services.general_task_service import _resolve_runtime_files
    from app.services.tool_runtime.search_skill_kb_tool import _resolve_bound_doc_ids

    file_ids = _stable_handoff_ids(req.file_ids)
    referenced_ids = [
        value
        for value in _stable_handoff_ids(req.referenced_file_ids)
        if value not in set(file_ids)
    ]
    try:
        resolved_files = _resolve_runtime_files(
            conn,
            file_ids + referenced_ids,
            user_id,
            is_admin=is_admin,
        )
    except ValueError as exc:
        raise HTTPException(409, "dedicated_file_scope_unavailable") from exc
    for doc_id in _stable_handoff_ids(req.selected_document_ids):
        allowed = _resolve_bound_doc_ids(
            conn,
            skill_id=req.skill_id,
            user_id=user_id,
            is_admin=is_admin,
            kb_scope={"doc_ids": [doc_id], "collection_ids": []},
        )
        if doc_id not in allowed:
            raise HTTPException(409, "dedicated_document_scope_unavailable")
    for collection_id in _stable_handoff_ids(req.selected_collection_ids):
        allowed = _resolve_bound_doc_ids(
            conn,
            skill_id=req.skill_id,
            user_id=user_id,
            is_admin=is_admin,
            kb_scope={"doc_ids": [], "collection_ids": [collection_id]},
        )
        if not allowed:
            raise HTTPException(409, "dedicated_collection_scope_unavailable")
    return resolved_files


@router.post("/pinned-sessions/fresh")
def api_create_fresh_dedicated_skill_task(
    req: CreateFreshDedicatedSkillTaskRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Create or replay one fresh pinned task from a Host selection."""

    if not _DEDICATED_CLIENT_REQUEST_RE.fullmatch(req.client_request_id):
        raise HTTPException(422, "dedicated_client_request_id_invalid")
    request_hash = _dedicated_request_hash(req)
    session_id = str(uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"capability-dedicated:{current_user.user_id}:{req.client_request_id}",
    ))
    audit_id = "capability-dedicated:" + hashlib.sha256(
        f"{current_user.user_id}\0{req.client_request_id}".encode("utf-8")
    ).hexdigest()
    warnings: list[str] = []
    replayed = False

    with get_conn() as conn:
        skill, _version, action = _resolve_fresh_dedicated_action(
            conn,
            skill_id=req.skill_id,
            skill_version_id=req.skill_version_id,
            user_id=current_user.user_id,
            is_admin=(current_user.role or "").lower() == "admin",
        )
        if action.get("validated_target", action.get("target")) != req.validated_target:
            raise HTTPException(409, "dedicated_target_stale")
        if str((action.get("target") or {}).get("kind") or "") != "pinned_skill_chat":
            raise HTTPException(409, "dedicated_target_not_pinned_chat")

        parent = _load_parent_handoff_snapshot(
            conn,
            parent_run_id=req.parent_run_id,
            parent_session_id=req.parent_session_id,
            user_id=current_user.user_id,
        )
        submitted = {
            "original_request": req.original_request,
            "file_ids": _stable_handoff_ids(req.file_ids),
            "referenced_file_ids": [
                value
                for value in _stable_handoff_ids(req.referenced_file_ids)
                if value not in set(_stable_handoff_ids(req.file_ids))
            ],
            "selected_document_ids": _stable_handoff_ids(req.selected_document_ids),
            "selected_collection_ids": _stable_handoff_ids(req.selected_collection_ids),
        }
        if submitted != parent:
            raise HTTPException(409, "dedicated_parent_handoff_mismatch")

        resolved_files = _validate_fresh_dedicated_scope(
            conn,
            req=req,
            user_id=current_user.user_id,
            is_admin=(current_user.role or "").lower() == "admin",
        )
        # Serialize this actor/idempotency key before observing the audit and
        # deterministic session rows. The second concurrent click then sees
        # the first committed pair and replays it instead of racing into a
        # uniqueness conflict.
        fetch_one(
            conn,
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0)) AS locked",
            (audit_id,),
        )
        prior_audit = fetch_one(
            conn,
            "SELECT params_hash FROM mcp_audit_log WHERE audit_id=%s",
            (audit_id,),
        )
        existing = fetch_one(
            conn,
            "SELECT * FROM chat_sessions WHERE session_id=%s FOR UPDATE",
            (session_id,),
        )
        if prior_audit or existing:
            if (
                not prior_audit
                or str(prior_audit.get("params_hash") or "") != request_hash
                or not existing
                or str(existing.get("user_id") or "") != current_user.user_id
                or str(existing.get("pinned_skill_id") or "") != req.skill_id
            ):
                raise HTTPException(409, "dedicated_client_request_conflict")
            replayed = True
        else:
            active_rows = fetch_all(
                conn,
                """SELECT session_id FROM chat_sessions
                    WHERE user_id=%s AND pinned_skill_id=%s
                      AND session_type='pinned_skill' AND status='active'
                    FOR UPDATE""",
                (current_user.user_id, req.skill_id),
            )
            if active_rows and not req.archive_existing_active:
                raise HTTPException(409, "dedicated_active_task_archive_confirmation_required")
            archived_ids = [str(row.get("session_id") or "") for row in active_rows]
            if archived_ids:
                execute(
                    conn,
                    """UPDATE chat_sessions SET status='archived',updated_at=%s
                        WHERE session_id=ANY(%s)""",
                    (utc_now_iso(), archived_ids),
                )
                warnings.append("existing_active_task_archived_history_preserved")
            now = utc_now_iso()
            execute(
                conn,
                """INSERT INTO chat_sessions(
                       session_id,title,user_id,model_name,status,session_type,
                       pinned_skill_id,message_count,runtime_kind,
                       runtime_lifecycle_state,created_at,updated_at
                   ) VALUES (%s,%s,%s,NULL,'active','pinned_skill',%s,0,
                             'legacy','open',%s,%s)""",
                (
                    session_id,
                    str(skill.get("skill_name") or "技能对话"),
                    current_user.user_id,
                    req.skill_id,
                    now,
                    now,
                ),
            )
            execute(
                conn,
                """INSERT INTO mcp_audit_log(
                       audit_id,im_platform,im_user_id,mcp_tool_name,source_skill,
                       params_hash,result_status,run_id,matched_skill_id,
                       skill_match_method,duration_ms,created_at
                   ) VALUES (%s,'web',%s,'create_dedicated_skill_task',%s,%s,
                             'ok',%s,%s,'capability_action_selection',0,%s)""",
                (
                    audit_id,
                    current_user.user_id,
                    req.skill_id,
                    request_hash,
                    req.parent_run_id,
                    req.skill_id,
                    now,
                ),
            )
            conn.commit()

        session = get_session(conn, session_id)
        if session is None:
            raise HTTPException(409, "dedicated_session_creation_failed")
        doc_rows = fetch_all(
            conn,
            """SELECT f.file_id,d.doc_id
                 FROM files f LEFT JOIN kb_documents d ON d.source_file_id=f.file_id
                WHERE f.file_id=ANY(%s)""",
            ([str(row.get("file_id") or "") for row in resolved_files],),
        ) if resolved_files else []
        doc_by_file = {
            str(row.get("file_id") or ""): str(row.get("doc_id") or "")
            for row in doc_rows
        }
        file_by_id = {
            str(row.get("file_id") or ""): row for row in resolved_files
        }

    def pending_file(file_id: str) -> dict[str, str]:
        row = file_by_id.get(file_id) or {}
        item = {
            "fileId": file_id,
            "displayName": str(row.get("original_name") or "已交接文件"),
        }
        document_id = doc_by_file.get(file_id)
        if document_id:
            item["documentId"] = document_id
        return item

    first_turn_id = f"capability-action:{req.client_request_id}"
    return {
        "session": session,
        "session_id": session_id,
        "replayed": replayed,
        "navigation_href": f"/chat/{session_id}",
        "warnings": warnings,
        "first_turn": {
            "contractVersion": 2,
            "submissionId": first_turn_id,
            "content": req.original_request,
            "answerMode": "deep_agent",
            "selectedDocumentIds": _stable_handoff_ids(req.selected_document_ids),
            "selectedCollectionIds": _stable_handoff_ids(req.selected_collection_ids),
            "requestedSkillId": req.skill_id,
            "requestedSkillVersionId": req.skill_version_id,
            "files": [pending_file(value) for value in _stable_handoff_ids(req.file_ids)],
            "referencedFiles": [
                pending_file(value)
                for value in _stable_handoff_ids(req.referenced_file_ids)
                if value not in set(_stable_handoff_ids(req.file_ids))
            ],
        },
    }

@router.post("/pinned-sessions/{session_id}/new", response_model=ChatSessionResponse)
def api_new_pinned_session(
    session_id: str,
    user_id: str = Depends(get_user_id),
):
    """Archive current pinned session and create a new one for the same skill."""
    from app.services.chat_service import archive_session, resolve_pinned_session

    with get_conn() as conn:
        old_session = _require_session_owner(conn, session_id, user_id)
        if old_session.get("session_type") != "pinned_skill":
            raise HTTPException(status_code=400, detail="not a pinned skill session")
        skill_id = old_session.get("pinned_skill_id")
        if not skill_id:
            raise HTTPException(status_code=400, detail="session has no pinned_skill_id")

        archive_session(conn, session_id)
        new_session = resolve_pinned_session(conn, user_id, skill_id)
    return new_session


# ─── Messages ──────────────────────────────────────────────────────

@router.delete("/sessions/{session_id}/messages")
def api_clear_messages(
    session_id: str,
    response: Response,
    after_seq: Optional[int] = None,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: CurrentUser = Depends(get_current_user),
):
    """Clear messages. If after_seq given, only delete seq > after_seq."""
    from app.core.database import fetch_one, utc_now_iso
    from app.services.agent_session_lifecycle_service import (
        AgentSessionLifecycleError,
        create_lifecycle_operation,
    )

    if not idempotency_key or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", idempotency_key):
        raise HTTPException(422, "idempotency_key_required")

    try:
        with get_conn() as conn:
            session = _require_session_owner(conn, session_id, current_user.user_id)
            if session.get("runtime_kind") == "pi_v1":
                if after_seq is not None:
                    raise HTTPException(409, "pi_partial_context_reset_unsupported")
                operation = create_lifecycle_operation(
                    conn,
                    chat_session_id=session_id,
                    request_id=idempotency_key,
                    action="reset",
                    subject_user_id=current_user.user_id,
                    department_id=current_user.department,
                )
                conn.commit()
                response.status_code = 202
                return {
                    "operation_id": operation["operation_id"],
                    "action": "reset",
                    "state": operation["state"],
                    "status_url": f"/api/v1/chat/sessions/{session_id}/lifecycle-operations/{operation['operation_id']}",
                }
            create_lifecycle_operation(
                conn,
                chat_session_id=session_id,
                request_id=idempotency_key,
                action="reset",
                subject_user_id=current_user.user_id,
                department_id=current_user.department,
                allow_legacy=True,
            )

            if after_seq is not None:
                execute(conn, "DELETE FROM chat_messages WHERE session_id = %s AND seq > %s", (session_id, after_seq))
            else:
                execute(conn, "DELETE FROM chat_messages WHERE session_id = %s", (session_id,))

            count_row = fetch_one(conn, "SELECT COUNT(*) AS cnt FROM chat_messages WHERE session_id = %s", (session_id,))
            last_row = fetch_one(conn, "SELECT MAX(created_at) AS last_at FROM chat_messages WHERE session_id = %s", (session_id,))
            now = utc_now_iso()
            execute(
                conn,
                "UPDATE chat_sessions SET message_count = %s, last_message_at = %s, updated_at = %s WHERE session_id = %s",
                ((count_row or {}).get("cnt", 0), (last_row or {}).get("last_at"), now, session_id),
            )
            conn.commit()
        response.status_code = 204
        return None
    except AgentSessionLifecycleError as exc:
        raise HTTPException(exc.status_code, exc.code) from exc


@router.get("/sessions/{session_id}/lifecycle-operations/{operation_id}")
def api_get_session_lifecycle_operation(
    session_id: str,
    operation_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_conn() as conn:
        row = fetch_one(
            conn,
            """SELECT operation_id,action,state,error_code,updated_at,completed_at
                 FROM agent_session_lifecycle_operations
                WHERE operation_id=%s AND resource_session_id=%s AND subject_user_id=%s""",
            (operation_id, session_id, current_user.user_id),
        )
    if row is None:
        raise HTTPException(404, "lifecycle_operation_not_found")
    return row


async def _handle_pinned_skill_turn(
    *,
    session_id: str,
    session: dict,
    user_message: str,
    pinned_inputs: dict[str, str] | None,
    user_id: str,
    is_admin: bool,
    user_role: str | None = None,
    runtime_file_ids: list[str] | None = None,
    requested_skill_id: str | None = None,
    requested_skill_version_id: str | None = None,
    kb_scope: dict[str, list[str]] | None = None,
    client_message_id: str | None = None,
    execution_request: str | None = None,
) -> AsyncGenerator[str, None]:
    """Dedicated executor for pinned_skill sessions.

    Bypasses LLM tool selection — directly executes the pinned skill.
    Writes synthetic tool_call + tool_result + assistant text messages.
    """
    user_role = str(user_role or ("admin" if is_admin else "member")).strip().lower()
    import time as _time
    from app.services.skill_run_service import (
        resolve_public_run_target,
        validate_inputs,
        build_pinned_skill_input_text,
    )
    from app.services.chat_inline_artifact_service import build_skill_tool_result
    from app.services.general_task_service import run_skill_sync

    skill_id = session["pinned_skill_id"]
    requested_id = str(requested_skill_id or "").strip()
    requested_version_id = str(requested_skill_version_id or "").strip()
    dedicated_first_turn = str(client_message_id or "").startswith("capability-action:")
    if requested_id and requested_id != skill_id:
        yield format_text_delta("⚠️ 所选能力与专用任务不一致，请返回原任务重新选择。")
        yield format_finish(finish_reason="error")
        return
    if dedicated_first_turn and (requested_id != skill_id or not requested_version_id):
        yield format_text_delta("⚠️ 专用任务的能力版本信息不完整，请返回原任务重新选择。")
        yield format_finish(finish_reason="error")
        return
    t0 = _time.time()
    run_id_override = ""
    last_progress_seq = 0
    tool_call_id = ""

    def _persist_error_text(message: str) -> None:
        try:
            with get_conn() as conn:
                append_message(conn, session_id, "assistant", message)
        except Exception:
            logger.exception("failed to persist pinned skill error text for session=%s", session_id)

    try:
        # 1. Resolve skill target (reuses public run gating)
        with get_conn() as conn:
            target = resolve_public_run_target(
                conn,
                skill_id,
                user_id=user_id,
                is_admin=is_admin,
                version_id=requested_version_id or None,
            )

        if target["skill"] is None or not target["can_run"]:
            reason = target.get("block_reason", "unknown")
            message = target.get("block_message", "技能无法运行")
            error_text = f"⚠️ {message} ({reason})"
            _persist_error_text(error_text)
            yield format_text_delta(error_text)
            yield format_finish(finish_reason="error")
            return

        skill = target["skill"]
        version = target["version"]
        if requested_version_id and (
            not isinstance(version, dict)
            or str(version.get("skill_version_id") or "") != requested_version_id
            or not bool(version.get("is_published"))
        ):
            error_text = "⚠️ 所选能力版本已变化，请返回原任务重新选择。"
            _persist_error_text(error_text)
            yield format_text_delta(error_text)
            yield format_finish(finish_reason="error")
            return
        if dedicated_first_turn:
            from app.services.default_agent_capability_service import (
                derive_default_agent_capability_action,
                resolve_default_agent_execution_route,
            )
            from app.services.launch_contract_service import (
                infer_launch_contract,
                resolve_version_completion_contract,
            )
            from app.services.skill_service import resolve_preferred_entry_shell

            launch_contract = infer_launch_contract(skill=skill, version=version)
            preferred_shell = resolve_preferred_entry_shell(
                skill,
                version,
                launch_contract=launch_contract,
            )
            route = resolve_default_agent_execution_route(preferred_shell)
            completion = resolve_version_completion_contract(version, skill=skill)
            action = derive_default_agent_capability_action({
                "skill_id": skill_id,
                "resolved_version_id": requested_version_id,
                "execution_route": route,
                "preferred_entry_shell": preferred_shell,
                "entry_shell_policy": version.get("entry_shell_policy") or "auto",
                "launch_contract": launch_contract,
                "completion_contract": {"status": completion.status},
                "availability": {
                    "can_launch": True,
                    "can_delegate": route == "child_run" and completion.is_valid_v3,
                },
            })
            if (
                action.get("action") != "dedicated"
                or str((action.get("target") or {}).get("kind") or "")
                != "pinned_skill_chat"
            ):
                error_text = "⚠️ 该能力已不再适合此专用入口，请返回原任务重新选择。"
                _persist_error_text(error_text)
                yield format_text_delta(error_text)
                yield format_finish(finish_reason="error")
                return
        runtime_mode = (version.get("runtime_mode") or "default") if version else "default"

        # 2. Validate pinned_inputs if skill has input_schema
        if pinned_inputs and version:
            missing = validate_inputs(version, pinned_inputs)
            if missing:
                error_text = f"⚠️ 缺少必填字段: {', '.join(missing)}"
                _persist_error_text(error_text)
                yield format_text_delta(error_text)
                yield format_finish(finish_reason="error")
                return

        # 3. Build input_text from conversation history + current message
        with get_conn() as conn:
            history = fetch_all(
                conn,
                """SELECT role, message_type, content FROM chat_messages
                   WHERE session_id = %s AND message_type = 'text'
                   ORDER BY seq""",
                (session_id,),
            )
            # Exclude the current user message (already appended)
            history = history[:-1] if history else []

        input_text = execution_request if execution_request is not None else build_pinned_skill_input_text(
            version or {}, pinned_inputs, history, user_message, runtime_mode=runtime_mode,
        )
        if execution_request is not None:
            from app.services.chat_content_work_context_service import build_content_work_context, resolve_content_source
            from app.services.launch_contract_service import infer_launch_contract
            from app.services.launch_input_validator import validate_launch_input_files
            with get_conn() as conn:
                content_context = build_content_work_context(conn, session_id=session_id, original_request=execution_request)
                resolved_source = resolve_content_source(conn, context=content_context,
                    content_source={"kind": "request"}, input_text=execution_request,
                    session_id=session_id, user_id=user_id, role=user_role,
                    launch_contract=infer_launch_contract(skill=skill, version=version), frozen_request=execution_request)
                input_text = resolved_source["input_text"]
                validate_launch_input_files(conn, file_ids=runtime_file_ids or [],
                    launch_contract_snapshot=infer_launch_contract(skill=skill, version=version),
                    require_explicit_contract_when_files=False, enabled=True)

        # 4. Update pinned_inputs_json if changed
        if pinned_inputs:
            current_snapshot = session.get("pinned_inputs_json") or ""
            new_snapshot = json.dumps(pinned_inputs, ensure_ascii=False)
            if new_snapshot != current_snapshot:
                with get_conn() as conn:
                    execute(
                        conn,
                        "UPDATE chat_sessions SET pinned_inputs_json = %s, updated_at = %s WHERE session_id = %s",
                        (new_snapshot, utc_now_iso(), session_id),
                    )
                    conn.commit()

        # 5. Write synthetic tool_call message
        with get_conn() as conn:
            seq_row = fetch_one(conn, "SELECT MAX(seq) AS max_seq FROM chat_messages WHERE session_id = %s", (session_id,))
        next_seq = ((seq_row or {}).get("max_seq") or 0) + 1
        tool_call_id = f"pinned-{session_id[:8]}-{next_seq}"

        tool_args = {
            "skill_name": skill["skill_name"],
            "input_text": user_message[:200],
            "has_structured_inputs": bool(pinned_inputs),
        }

        with get_conn() as conn:
            append_message(
                conn, session_id, "assistant", "",
                message_type="tool_call",
                tool_name="run_skill",
                tool_args_json=json.dumps(tool_args, ensure_ascii=False),
                tool_call_id=tool_call_id,
            )

        # Emit synthetic tool_call SSE
        yield format_tool_call(tool_call_id, "run_skill", tool_args)

        # 5b. Find previous run's artifacts for carry-over
        _prev_artifact_dir: str | None = None
        if runtime_mode == "deep_agent":
            try:
                with get_conn() as conn:
                    prev_runs = fetch_all(
                        conn,
                        """SELECT gr.run_id, gr.output_artifacts_json, gr.options_json
                           FROM general_runs gr
                           WHERE gr.external_run_id IS NULL
                             AND gr.skill_id = %s
                             AND gr.status = 'success'
                             AND gr.options_json LIKE %s
                           ORDER BY gr.created_at DESC LIMIT 10""",
                        (skill["skill_id"], f"%{session_id}%"),
                    )
                    prev_run = next((dict(row) for row in prev_runs if _run_chat_session_id(row) == session_id), None)
                if prev_run and prev_run.get("output_artifacts_json"):
                    import json as _json
                    arts = _json.loads(prev_run["output_artifacts_json"]) if isinstance(prev_run["output_artifacts_json"], str) else prev_run["output_artifacts_json"]
                    if arts:
                        from app.core.config import get_settings as _gs
                        candidate = _gs().storage_root / "artifacts" / prev_run["run_id"]
                        if candidate.is_dir() and any(candidate.iterdir()):
                            _prev_artifact_dir = str(candidate)
            except Exception:
                logger.debug("Failed to resolve previous run artifacts for carry-over", exc_info=True)

        # 6. Execute the skill (in thread, with keepalive)
        import concurrent.futures
        from app.llm.data_stream_format import format_keepalive

        _skill_result_holder: dict = {}
        _skill_error_holder: list = []
        run_id_override = str(uuid.uuid4())

        def _run_skill_in_thread():
            from app.services.general_run_lifecycle_service import run_heartbeat_sync
            try:
                with get_conn() as conn, run_heartbeat_sync(run_id_override):
                    _opts = {
                        "_source": "pinned_skill_chat",
                        "chat_session_id": session_id,
                        "pinned_skill_id": skill_id,
                        "_caller_role": user_role,
                        "original_user_request": user_message,
                    }
                    if execution_request is not None:
                        _opts["execution_request"] = execution_request
                        _opts["content_work_context"] = resolved_source["persisted_context"]
                    if isinstance(kb_scope, dict):
                        _opts["kb_scope"] = {
                            "doc_ids": _stable_handoff_ids(kb_scope.get("doc_ids")),
                            "collection_ids": _stable_handoff_ids(
                                kb_scope.get("collection_ids")
                            ),
                        }
                    if dedicated_first_turn:
                        request_token = str(client_message_id or "").split(":", 1)[-1]
                        audit_id = "capability-dedicated:" + hashlib.sha256(
                            f"{user_id}\0{request_token}".encode("utf-8")
                        ).hexdigest()
                        lineage = fetch_one(
                            conn,
                            "SELECT run_id FROM mcp_audit_log WHERE audit_id=%s",
                            (audit_id,),
                        )
                        if lineage and lineage.get("run_id"):
                            _opts["parent_agent_run_id"] = str(lineage["run_id"])
                            _opts["parent_agent_source"] = "default_agent_capability_selection"
                        _opts["capability_client_request_id"] = request_token
                    if _prev_artifact_dir:
                        _opts["_prev_artifact_dir"] = _prev_artifact_dir
                    _skill_result_holder["result"] = run_skill_sync(
                        conn,
                        skill_id=skill["skill_id"],
                        version=version,
                        input_text=input_text,
                        user_id=user_id,
                        is_admin=is_admin,
                        runtime_file_ids=runtime_file_ids or None,
                        options_override=_opts,
                        run_id_override=run_id_override,
                        lifecycle_enforcement="active_published",
                        run_purpose="pinned_skill_chat",
                    )
            except ValueError as e:
                if str(e).upper() == "SERVICE_UNAVAILABLE":
                    _skill_error_holder.append(ValueError("技能运行入口正在维护中，请稍后重试。"))
                else:
                    _skill_error_holder.append(e)
            except Exception as e:
                _skill_error_holder.append(e)

        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = executor.submit(_run_skill_in_thread)

        # Send keepalive + progress every 5 seconds while skill executes
        _keepalive_count = 0
        while not future.done():
            await asyncio.sleep(1)
            if not future.done():
                _keepalive_count += 1
                try:
                    with get_conn() as progress_conn:
                        progress_events = list_general_run_events(
                            progress_conn,
                            run_id_override,
                            after_seq=last_progress_seq,
                        )
                    if progress_events:
                        last_progress_seq = progress_events[-1]["seq"]
                        yield format_run_progress(tool_call_id, run_id_override, progress_events)
                except Exception:
                    logger.exception("failed to stream pinned skill progress for run_id=%s", run_id_override)
                yield format_keepalive()

        try:
            with get_conn() as progress_conn:
                progress_events = list_general_run_events(
                    progress_conn,
                    run_id_override,
                    after_seq=last_progress_seq,
                )
            if progress_events:
                last_progress_seq = progress_events[-1]["seq"]
                yield format_run_progress(tool_call_id, run_id_override, progress_events)
        except Exception:
            logger.exception("failed to flush pinned skill progress for run_id=%s", run_id_override)

        executor.shutdown(wait=False)

        if _skill_error_holder:
            raise _skill_error_holder[0]
        result = _skill_result_holder["result"]

        tool_result_data = build_skill_tool_result(skill["skill_name"], result)
        from app.services.grounded_extraction.chat_projection import (
            project_grounded_fact_sets_to_chat_answer,
        )
        grounded_chat_answer = project_grounded_fact_sets_to_chat_answer(
            tool_result_data.get("grounded_fact_sets") or []
        )

        # Phase 1: JOB path session_artifacts bridge — always on (no feature flag).
        try:
            from app.services.chat_inline_artifact_service import (
                bridge_run_artifacts_to_session,
            )
            with get_conn() as _bridge_conn:
                _metas = bridge_run_artifacts_to_session(
                    _bridge_conn,
                    session_id=session_id,
                    user_id=user_id,
                    run_id=str(result.get("run_id") or run_id_override or ""),
                    skill_name=skill["skill_name"],
                    tool_result_payload=tool_result_data,
                )
                _bridge_conn.commit()
            if _metas:
                tool_result_data["artifact_metas"] = _metas
        except Exception:
            logger.exception(
                "pinned-skill: bridge_run_artifacts_to_session failed (session=%s)", session_id
            )

        tool_result_json = json.dumps(tool_result_data, ensure_ascii=False)

        # 7. Write tool_result message (idempotent — recovery may have already written it)
        with get_conn() as conn:
            append_tool_result_if_absent(
                conn, session_id, "assistant", tool_result_json,
                tool_name="run_skill",
                tool_result_json=tool_result_json,
                tool_call_id=tool_call_id,
            )

        # Emit tool_result SSE
        yield format_tool_result(tool_call_id, tool_result_json)

        # 8. Write assistant text summary
        duration_ms = int((_time.time() - t0) * 1000)
        summary = _pinned_skill_summary_text(tool_result_data)
        with get_conn() as conn:
            assistant = append_message(
                conn, session_id, "assistant", summary,
                duration_ms=duration_ms,
                artifact_json=(
                    json.dumps({"document_grounded_answer": grounded_chat_answer}, ensure_ascii=False)
                    if grounded_chat_answer is not None
                    else None
                ),
            )

        yield format_text_delta(summary)
        if grounded_chat_answer is not None:
            yield format_data_part(
                [{"type": "document-grounded-answer", **grounded_chat_answer, "message_id": assistant["message_id"]}]
            )
        yield format_finish(finish_reason="stop")

    except Exception as exc:
        logger.exception("pinned skill turn error for session=%s", session_id)
        error_text = f"⚠️ 技能执行失败: {str(exc)[:200]}"
        if tool_call_id:
            # Close the tool call this turn opened; otherwise it stays "running" until stale recovery.
            try:
                tool_result_json = _build_recovered_pinned_skill_tool_result(
                    skill["skill_name"],
                    {"status": "failed", "runtime_mode": runtime_mode, "error_text": str(exc)[:200], "output": ""},
                )
                with get_conn() as conn:
                    append_tool_result_if_absent(
                        conn, session_id, "assistant", tool_result_json,
                        tool_name="run_skill",
                        tool_result_json=tool_result_json,
                        tool_call_id=tool_call_id,
                    )
                yield format_tool_result(tool_call_id, tool_result_json)
            except Exception:
                logger.exception("failed to close pinned skill tool call for session=%s", session_id)
        _persist_error_text(error_text)
        # Flush any terminal run_progress events the service layer wrote to
        # general_run_events (status handled by _run_task:3342). Without this
        # flush, the active SSE connection misses the terminal event and the
        # client relies on the next polling cycle to notice the failure.
        # chat.py does NOT write general_runs.status here — that belongs to
        # the service layer (see §4.2 of the plan).
        try:
            with get_conn() as progress_conn:
                progress_events = list_general_run_events(
                    progress_conn, run_id_override, after_seq=last_progress_seq,
                )
            if progress_events:
                yield format_run_progress(tool_call_id, run_id_override, progress_events)
        except Exception:
            logger.debug("pinned skill error-path progress flush failed for run_id=%s", run_id_override)
        yield format_text_delta(error_text)
        yield format_finish(finish_reason="error")

    # Mark session idle after pinned skill turn completes
    try:
        with get_conn() as conn:
            update_session(conn, session_id, status="idle")
    except Exception:
        logger.debug("Failed to set pinned session %s to idle", session_id)


async def _replay_accepted_dedicated_first_turn(
    *,
    session_id: str,
    user_seq: int,
) -> AsyncGenerator[str, None]:
    """A duplicate first-turn request acknowledges the original without rerun."""

    with get_conn() as conn:
        row = fetch_one(
            conn,
            """SELECT content FROM chat_messages
                WHERE session_id=%s AND role='assistant' AND message_type='text'
                  AND seq>%s AND NULLIF(BTRIM(COALESCE(content,'')),'') IS NOT NULL
                ORDER BY seq DESC LIMIT 1""",
            (session_id, user_seq),
        )
    text = str((row or {}).get("content") or "").strip()
    if not text:
        text = "该专用任务已接收请求，正在执行；不会重复启动。"
    yield format_text_delta(text)
    yield format_finish(finish_reason="stop")


def _freeze_default_agent_target(
    conn: Any,
    *,
    skill_id: str,
    user_id: str,
    user_role: str,
    source: str,
    version_id: str | None = None,
) -> dict[str, Any]:
    """Freeze an exact structured target before the Default Agent's first LLM call.

    ``version_id`` is the published version the ``在对话中使用`` handoff opened
    with. It is resolved through the same runtime policy as everything else, so
    a version that does not belong to this Skill, is not published or is not
    reachable by this caller fails the turn instead of quietly falling back to
    the currently published one.
    """

    if user_role == "viewer":
        raise ValueError("structured_skill_target_not_runnable")
    from app.services.skill_runtime_policy import resolve_runtime_policy

    pinned_version_id = str(version_id or "").strip() or None
    decision = resolve_runtime_policy(
        conn,
        skill_id,
        user_id=user_id,
        is_admin=user_role == "admin",
        purpose="default_agent_structured_target",
        require_general=False,
        explicit_version_id=pinned_version_id,
        require_published_version=True,
        fetch_one_fn=fetch_one,
        fetch_all_fn=fetch_all,
    )
    if not decision.get("can_run") or not decision.get("version_id"):
        raise ValueError(str(decision.get("reason") or "structured_skill_target_not_runnable"))
    if pinned_version_id and str(decision.get("version_id") or "") != pinned_version_id:
        raise ValueError("structured_skill_target_not_runnable")
    target = {
        "source": source,
        "skill_id": skill_id,
        "skill_version_id": str(decision.get("version_id") or ""),
    }
    skill = decision.get("skill") if isinstance(decision.get("skill"), dict) else {}
    version = decision.get("version") if isinstance(decision.get("version"), dict) else {}
    skill_name = str(skill.get("skill_name") or "").strip()
    description = str(version.get("clinical_intent") or skill.get("description") or "").strip()
    if skill_name:
        target["skill_name"] = skill_name[:200]
    if description:
        target["description"] = description[:800]
    if skill.get("skill_id") and version.get("skill_version_id"):
        target["capability_action"] = _resolved_capability_action(skill, version)
        from app.services.launch_contract_service import infer_launch_contract
        target["launch_contract"] = infer_launch_contract(skill=skill, version=version)
    return target


def _document_context(session: dict[str, Any]) -> dict[str, Any] | None:
    raw = session.get("document_context_json")
    if not raw:
        return None
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("context_type") not in {
        "distilled_document_validation",
        "document_source_qa",
        "controlled_document_scope_qa",
    }:
        return None
    return value


def _document_set_context(session: dict[str, Any]) -> dict[str, Any] | None:
    raw = session.get("document_context_json")
    if not raw:
        return None
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("context_type") != "distilled_document_set_qa":
        return None
    return value


def _document_run_dir(context: dict[str, Any]) -> Path | None:
    # Canonical source-only sessions have no legacy workbench run directory;
    # their citations are resolved from the pinned KB doc/parse pair.
    if (
        context.get("context_type") == "document_source_qa"
        and str(context.get("source_document_id") or "").strip()
    ):
        return None
    run_id = str(
        context.get("source_run_id")
        if context.get("context_type") == "document_source_qa"
        else context.get("run_id")
        or ""
    )
    if not re.fullmatch(r"[A-Za-z0-9._-]+", run_id) or run_id in {".", ".."}:
        raise ValueError("document_context_run_invalid")
    root = Path(__file__).resolve().parents[4]
    workbench_root = (root / "storage" / "document-distillation-workbench").resolve()
    run_dir = (workbench_root / run_id).resolve()
    try:
        run_dir.relative_to(workbench_root)
    except ValueError as exc:
        raise ValueError("document_context_run_invalid") from exc
    return run_dir


def _document_context_error_text(
    detail: Any,
    context: dict[str, Any] | None = None,
) -> str:
    code = str(detail or "")
    library_owned = str((context or {}).get("source_owner_type") or "") == "library_document"
    if code == "document_retrieval_authorization_required":
        return "你对这份文档的权限或文档状态已经变化，请重新从资料库打开。"
    if library_owned and code in {
        "document_source_context_invalid",
        "document_source_context_mismatch",
        "document_source_index_unavailable",
    }:
        return "这份文档已有新版本或索引状态已经变化，请重新从资料库打开。"
    if code == "document_version_superseded":
        return "这份文档已有新版本，请从文档页重新开始问答。"
    if code in {"document_context_content_hash_mismatch", "document_knowledge_updated_new_session_required"}:
        return "这份文档的已审核内容已更新，请从文档页重新开始问答。"
    if code == "document_source_index_unavailable":
        return "这份文档的原文索引当前不可用，请返回文档页重新建立索引。"
    return "文档上下文已变化，请从文档页重新开始问答。"


def _is_document_context_error(detail: Any) -> bool:
    return str(detail or "") in {
        "document_version_superseded",
        "document_context_content_hash_mismatch",
        "document_context_version_mismatch",
        "document_context_kb_doc_mismatch",
        "document_context_projection_unavailable",
        "document_source_context_invalid",
        "document_source_context_mismatch",
        "document_source_index_unavailable",
        "document_retrieval_authorization_required",
        "document_set_context_invalid",
    }


def _prepare_document_context_for_stream(
    conn: Any,
    *,
    session_id: str,
    context: dict[str, Any],
    is_document_set: bool,
) -> dict[str, Any]:
    from app.services.document_distillation_lifecycle_service import (
        upgrade_legacy_document_set_context,
        upgrade_legacy_pinned_context,
        validate_document_set_context,
        validate_pinned_context,
        validate_pinned_source_context,
    )

    if not is_document_set and context.get("context_type") == "document_source_qa":
        validate_pinned_source_context(conn, context)
        return context
    prepared = (
        upgrade_legacy_document_set_context(conn, context)
        if is_document_set
        else upgrade_legacy_pinned_context(conn, context)
    )
    if is_document_set:
        validate_document_set_context(conn, prepared)
    else:
        validate_pinned_context(conn, prepared)
    if prepared != context:
        execute(
            conn,
            "UPDATE chat_sessions SET document_context_json=%s, updated_at=%s WHERE session_id=%s",
            (json.dumps(prepared, ensure_ascii=False), utc_now_iso(), session_id),
        )
        conn.commit()
    return prepared


async def _handle_document_grounded_turn(
    *,
    session_id: str,
    session: dict[str, Any],
    user_message: str,
    user_id: str,
    document_answer_mode: str = "document_only",
    source_user_message_id: str = "",
) -> AsyncGenerator[str, None]:
    context = _document_context(session)
    from app.services.document_distillation_lifecycle_service import (
        validate_pinned_context,
        validate_pinned_source_context,
    )
    if not context:
        yield format_text_delta("文档上下文无效，已阻止本次回答。")
        yield format_finish(finish_reason="error")
        return
    try:
        candidate_run_dir = _document_run_dir(context)
        run_dir = candidate_run_dir if candidate_run_dir and candidate_run_dir.is_dir() else None
    except ValueError:
        yield format_text_delta("文档上下文无效，已阻止本次回答。")
        yield format_finish(finish_reason="error")
        return
    try:
        with get_conn() as conn:
            if context.get("context_type") == "document_source_qa":
                validate_pinned_source_context(conn, context)
            else:
                validate_pinned_context(conn, context)
            current = _require_session_owner(conn, session_id, user_id)
            if _document_context(current) != context:
                yield format_text_delta("文档上下文已变化，已阻止本次回答。")
                yield format_finish(finish_reason="error")
                return
            from app.services.document_source_quote_publication_service import (
                controlled_excerpt_binding_present,
                revalidate_controlled_excerpt_sources_for_commit,
                validate_controlled_excerpt_result_for_commit,
            )

            controlled_excerpt = controlled_excerpt_binding_present(context)
            if document_answer_mode == "model_general" and not controlled_excerpt:
                result = build_document_model_general_answer(
                    user_message,
                    actor_user_id=user_id,
                    source_user_message_id=source_user_message_id,
                )
            else:
                result = build_document_grounded_answer(
                    conn,
                    context,
                    user_message,
                    run_dir,
                    actor_user_id=user_id,
                    session_id=session_id,
                )
            if controlled_excerpt:
                result = validate_controlled_excerpt_result_for_commit(
                    result,
                    context=context,
                )
                # The model/tool phase may outlive a source activation, ACL
                # change, or session refresh. Re-check the full pinned context,
                # ownership, exact source rows, and publication object at the
                # one existing append/SSE boundary.
                validate_pinned_source_context(conn, context)
                latest = _require_session_owner(conn, session_id, user_id)
                if _document_context(latest) != context:
                    raise ValueError("document_source_context_changed")
                from app.services.document_retrieval_gateway import AuthorizationContext

                result = revalidate_controlled_excerpt_sources_for_commit(
                    conn,
                    result,
                    context=context,
                    authorization_context=AuthorizationContext(
                        kind="user_chat",
                        actor_user_id=user_id,
                        session_id=session_id,
                    ),
                )
            assistant = append_message(
                conn,
                session_id,
                "assistant",
                result["answer_markdown"],
                artifact_json=json.dumps({"document_grounded_answer": result}, ensure_ascii=False),
            )
    except ValueError as exc:
        if _is_document_context_error(exc):
            logger.info("document_grounded_context_rejected session=%s code=%s", session_id, exc)
            error_text = _document_context_error_text(exc, context)
        else:
            logger.exception("document_grounded_turn_failed session=%s", session_id)
            error_text = "生成回答时出错，请重试。"
        yield format_text_delta(error_text)
        yield format_finish(finish_reason="error")
        return
    except Exception:
        logger.exception("document_grounded_turn_failed session=%s", session_id)
        yield format_text_delta("生成回答时出错，请重试。")
        yield format_finish(finish_reason="error")
        return
    yield format_text_delta(result["answer_markdown"])
    yield format_data_part([{"type": "document-grounded-answer", **result, "message_id": assistant["message_id"]}])
    yield format_finish(finish_reason="stop")


async def _handle_multi_document_grounded_turn(
    *,
    session_id: str,
    session: dict[str, Any],
    user_message: str,
    user_id: str,
    document_answer_mode: str = "document_only",
    source_user_message_id: str = "",
) -> AsyncGenerator[str, None]:
    context = _document_set_context(session)
    from app.services.document_distillation_lifecycle_service import validate_document_set_context
    if not context:
        yield format_text_delta("所选文档上下文无效，已阻止本次回答。")
        yield format_finish(finish_reason="error")
        return
    try:
        with get_conn() as conn:
            validate_document_set_context(conn, context)
            current = _require_session_owner(conn, session_id, user_id)
            if _document_set_context(current) != context:
                yield format_text_delta("所选文档上下文已变化，已阻止本次回答。")
                yield format_finish(finish_reason="error")
                return
            if document_answer_mode == "model_general":
                result = build_document_model_general_answer(
                    user_message,
                    actor_user_id=user_id,
                    source_user_message_id=source_user_message_id,
                )
            else:
                result = build_multi_document_grounded_answer(
                    conn,
                    context,
                    user_message,
                    actor_user_id=user_id,
                    session_id=session_id,
                )
            assistant = append_message(
                conn,
                session_id,
                "assistant",
                result["answer_markdown"],
                artifact_json=json.dumps({"document_grounded_answer": result}, ensure_ascii=False),
            )
    except ValueError as exc:
        if _is_document_context_error(exc):
            logger.info("multi_document_grounded_context_rejected session=%s code=%s", session_id, exc)
            error_text = _document_context_error_text(exc, context)
        else:
            logger.exception("multi_document_grounded_turn_failed session=%s", session_id)
            error_text = "生成回答时出错，请重试。"
        yield format_text_delta(error_text)
        yield format_finish(finish_reason="error")
        return
    except Exception:
        logger.exception("multi_document_grounded_turn_failed session=%s", session_id)
        yield format_text_delta("生成回答时出错，请重试。")
        yield format_finish(finish_reason="error")
        return
    yield format_text_delta(result["answer_markdown"])
    yield format_data_part([{"type": "document-grounded-answer", **result, "message_id": assistant["message_id"]}])
    yield format_finish(finish_reason="stop")


def _document_interaction_error(exc: ValueError) -> HTTPException:
    code = str(exc)
    if code in {"document_chat_message_not_found", "document_source_not_found"}:
        return HTTPException(status_code=404, detail=code)
    if code in {
        "document_context_required",
        "document_grounded_answer_required",
        "document_source_hash_mismatch",
        "document_source_identity_mismatch",
        "source_unavailable",
    }:
        return HTTPException(status_code=409, detail=code)
    if code in {"document_source_access_denied", "ARTIFACT_ACCESS_DENIED"}:
        return HTTPException(status_code=403, detail="document_source_access_denied")
    if code == "ARTIFACT_RUN_NOT_FOUND":
        return HTTPException(status_code=404, detail="document_source_not_found")
    return HTTPException(status_code=400, detail=code)


def _controlled_contract_for_message(
    conn: Any,
    *,
    session_id: str,
    actor_user_id: str,
    message_row: dict[str, Any],
) -> dict[str, Any] | None:
    """Resolve either a dedicated-session or ordinary-turn frozen contract."""

    from app.services.agent_controlled_excerpt_contract_service import (
        load_composable_qfo_contract_for_run,
        load_controlled_publication_contract,
    )

    contract = load_controlled_publication_contract(
        conn,
        chat_session_id=session_id,
        actor_user_id=actor_user_id,
        lock=False,
    )
    if contract is not None:
        return contract
    runtime_match = re.fullmatch(
        r"run:(agent_run_[A-Za-z0-9_-]+):final",
        str(message_row.get("runtime_ref_id") or ""),
    )
    if not runtime_match:
        return None
    return load_composable_qfo_contract_for_run(
        conn,
        run_id=runtime_match.group(1),
        chat_session_id=session_id,
        actor_user_id=actor_user_id,
    )


@router.put("/sessions/{session_id}/messages/{message_id}/document-feedback")
def api_set_document_feedback(
    session_id: str,
    message_id: str,
    req: DocumentFeedbackStateRequest,
    current_user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    if message_id == "latest":
        raise HTTPException(status_code=400, detail="explicit_document_message_id_required")
    with get_conn() as conn:
        session = _require_session_access(
            conn,
            session_id,
            user_id=current_user.user_id,
            is_admin=(current_user.role or "").lower() == "admin",
        )
        context = _document_context(session)
        if not context:
            message_row = fetch_one(
                conn,
                """SELECT runtime_ref_id FROM chat_messages
                    WHERE session_id=%s AND message_id=%s AND role='assistant'""",
                (session_id, message_id),
            )
            controlled_contract = (
                _controlled_contract_for_message(
                    conn,
                    session_id=session_id,
                    actor_user_id=str(session.get("user_id") or ""),
                    message_row=message_row,
                )
                if message_row is not None
                else None
            )
            if isinstance(controlled_contract, dict):
                candidate_context = controlled_contract.get("document_context")
                if isinstance(candidate_context, dict):
                    context = candidate_context
        if not context:
            raise HTTPException(status_code=409, detail="document_context_required")
        try:
            result = set_document_message_feedback(
                conn,
                context=context,
                session_id=session_id,
                message_id=message_id,
                reaction=req.reaction,
                case_type=req.case_type,
                note=req.note,
                reported_by=current_user.user_id,
            )
        except ValueError as exc:
            raise _document_interaction_error(exc) from exc
        conn.commit()
    return result


def _validated_controlled_publications(conn, session_id, message_id, current_user):
    from app.services.document_retrieval_gateway import AuthorizationContext
    from app.services.document_source_quote_publication_service import (
        STATUS_PUBLISHED,
        revalidate_controlled_excerpt_sources_for_commit,
        validate_controlled_excerpt_result_for_commit,
    )

    row = fetch_one(
        conn,
        """SELECT content,artifact_json,runtime_ref_id FROM chat_messages
            WHERE session_id=%s AND message_id=%s AND role='assistant'""",
        (session_id, message_id),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="document_chat_message_not_found")
    contract = _controlled_contract_for_message(
        conn,
        session_id=session_id,
        actor_user_id=current_user.user_id,
        message_row=row,
    )
    if contract is None:
        raise HTTPException(status_code=409, detail="controlled_publication_required")
    try:
        artifact = json.loads(row.get("artifact_json") or "{}")
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=409, detail="controlled_publication_invalid") from exc
    raw_publications = artifact.get("composable_evidence_publications")
    if isinstance(raw_publications, list) and raw_publications:
        publications = raw_publications
    else:
        publication = artifact.get("controlled_excerpt_publication")
        publications = [publication] if isinstance(publication, dict) else []
    if not publications or any(not isinstance(item, dict) for item in publications):
        raise HTTPException(status_code=409, detail="controlled_publication_invalid")
    context = contract["document_context"]
    guarded_publications: list[dict[str, Any]] = []
    for publication in publications:
        synthetic = {
            "contract_version": "document-source-excerpt-answer/v1",
            "answer_status": "answered",
            "answerability": "not_evaluated",
            "answer_text": "",
            "answer_markdown": str(publication.get("body_markdown") or ""),
            "knowledge_citations": [],
            "raw_block_matches": [],
            "publication": publication,
            "retrieval_meta": {
                "status": "complete",
                "failure_kind": None,
                "candidate_count": len(publication.get("excerpts") or []),
                "selected_count": len(publication.get("excerpts") or []),
                "reading_trace": {
                    "contract_version": "document-source-reading-trace/v2",
                    "actions": [],
                    "total_text_bytes": 0,
                    "model_call_count": 0,
                    "model_call_limit": 8,
                    "input_token_estimate": 0,
                    "model_input_token_limit": 24000,
                    "model_call_budget_exhausted": False,
                    "model_input_budget_exhausted": False,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                },
            },
        }
        guarded = validate_controlled_excerpt_result_for_commit(synthetic, context=context)
        # Showing a committed answer: it keeps opening the version it cited,
        # even after a later activation (supplement, repair, re-projection).
        guarded = revalidate_controlled_excerpt_sources_for_commit(
            conn,
            guarded,
            context=context,
            authorization_context=AuthorizationContext(
                kind="user_chat",
                actor_user_id=current_user.user_id,
                session_id=session_id,
            ),
            cited_version=True,
        )
        if (
            guarded["publication"]["status"] != STATUS_PUBLISHED
            or guarded["publication"] != publication
        ):
            raise HTTPException(status_code=409, detail="controlled_publication_invalid")
        guarded_publications.append(dict(guarded["publication"]))

    response_parts = artifact.get("composable_response_parts")
    if isinstance(raw_publications, list):
        from app.services.agent_default_finalizer_service import (
            render_composable_response_text,
        )

        if not isinstance(response_parts, dict):
            raise HTTPException(status_code=409, detail="controlled_publication_invalid")
        ordinary = response_parts.get("ordinary")
        failed_count = response_parts.get("failed_local_qfo_count", 0)
        if (
            not isinstance(failed_count, int)
            or isinstance(failed_count, bool)
            or failed_count < 0
        ):
            raise HTTPException(status_code=409, detail="controlled_publication_invalid")
        expected_text = render_composable_response_text(
            ordinary_text=str((ordinary or {}).get("text") or "")
            if isinstance(ordinary, dict)
            else "",
            publications=guarded_publications,
            failed_local_qfo_count=failed_count,
        )
        expected_hashes = [
            str(publication.get("publication_hash") or "")
            for publication in guarded_publications
        ]
        if (
            str(row.get("content") or "") != expected_text
            or response_parts.get("publication_hashes") != expected_hashes
            or artifact.get("controlled_excerpt_publication") != guarded_publications[-1]
        ):
            raise HTTPException(status_code=409, detail="controlled_publication_invalid")
    elif str(row.get("content") or "") != guarded_publications[0].get("body_markdown"):
        raise HTTPException(status_code=409, detail="controlled_publication_invalid")

    return guarded_publications


@router.get("/sessions/{session_id}/messages/{message_id}/controlled-publication-export")
def api_export_controlled_publication(
    session_id: str,
    message_id: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> Response:
    """Mechanically export only the committed, freshly revalidated publication."""

    with get_conn() as conn:
        _require_session_access(
            conn,
            session_id,
            user_id=current_user.user_id,
            is_admin=(current_user.role or "").lower() == "admin",
        )
        guarded_publications = _validated_controlled_publications(conn, session_id, message_id, current_user)
        payload = "\n\n---\n\n".join(
            str(publication["body_markdown"])
            for publication in guarded_publications
        ).encode("utf-8")
        export_hash = (
            str(guarded_publications[0]["publication_hash"])
            if len(guarded_publications) == 1
            else "sha256:" + hashlib.sha256(payload).hexdigest()
        )
        return Response(
            content=payload,
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="controlled-publication-{message_id}.txt"'
                ),
                "X-Publication-Hash": export_hash,
                "X-Publication-Count": str(len(guarded_publications)),
            },
        )


def _validated_document_answer_source(conn, session_id, message_id, source_key, current_user):
    if not re.fullmatch(r"(?:approved|raw|runtime|structure|visual_page)_[0-9a-f]{32}", source_key):
        raise HTTPException(status_code=400, detail="document_source_key_invalid")
    session = _require_session_access(
        conn,
        session_id,
        user_id=current_user.user_id,
        is_admin=(current_user.role or "").lower() == "admin",
    )
    # Exactly one of the two shapes owns this session. A document-set
    # session validates its whole pinned set before any source lookup, so
    # a source key can never broaden the pinned scope.
    is_runtime_source = source_key.startswith("runtime_")
    context = _document_context(session)
    set_context = _document_set_context(session)
    if not is_runtime_source and not context and not set_context:
        raise HTTPException(status_code=409, detail="document_context_required")
    from app.services.document_distillation_lifecycle_service import (
        validate_document_set_context,
        validate_pinned_context,
        validate_pinned_source_context,
    )

    try:
        if is_runtime_source:
            document_contexts = []
            run_dir = None
            lookup_run_id = ""
        elif set_context:
            validate_document_set_context(conn, set_context)
            document_contexts = [
                document
                for document in set_context.get("documents") or []
                if isinstance(document, dict)
            ]
            run_dir = None
            lookup_run_id = ""
        else:
            if context.get("context_type") == "document_source_qa":
                validate_pinned_source_context(conn, context)
            else:
                validate_pinned_context(conn, context)
            document_contexts = [context]
            candidate_run_dir = _document_run_dir(context)
            run_dir = candidate_run_dir if candidate_run_dir and candidate_run_dir.is_dir() else None
            lookup_run_id = str(
                context.get("source_run_id") or context.get("run_id") or ""
            )
        result = load_document_answer_source(
            conn,
            session_id=session_id,
            message_id=message_id,
            source_key=source_key,
            run_dir=run_dir,
            source_run_id=lookup_run_id,
            document_contexts=document_contexts,
            user_id=current_user.user_id,
            role=str(current_user.role or ""),
        )
    except ValueError as exc:
        if str(exc) == "document_version_superseded":
            raise HTTPException(status_code=409, detail="document_version_superseded") from exc
        if str(exc) == "document_context_content_hash_mismatch":
            raise HTTPException(status_code=409, detail="document_knowledge_updated_new_session_required") from exc
        raise _document_interaction_error(exc) from exc
    return result


@router.get("/sessions/{session_id}/messages/{message_id}/document-sources/{source_key}")
def api_get_document_answer_source(
    session_id: str,
    message_id: str,
    source_key: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_conn() as conn:
        result = _validated_document_answer_source(conn, session_id, message_id, source_key, current_user)
        conn.rollback()
    return result


# ─── Knowledge source preview (ordinary chat answers) ──────────────
#
# Deliberately adjacent to, and separate from, the document-sources route above.
# That one serves a DocumentGroundedAnswer inside a pinned document session and
# authorizes against that session's document context; these two serve the
# `knowledge_grounding` receipt persisted on an ordinary chat message and consult
# no document context at all. Keeping the resolvers apart keeps each route's
# authorization inputs visible instead of merged.
#
# Ownership is exact: `_require_session_owner`, never `_require_session_access`.
# Handing out document bytes is not the same act as an admin reading a session's
# artifacts, so the admin widening those artifact routes allow is not extended
# here — only the session owner may open a source, whatever their role. The role
# still decides *which* KB documents are readable, inside the resolver.


def _resolve_chat_message_knowledge_source_or_404(
    conn,
    *,
    session_id: str,
    message_id: str,
    source_ref: str,
    current_user: CurrentUser,
) -> ResolvedKnowledgeSource:
    # Owner check first: the resolver is given the session id only after the
    # caller has been proven to own that session.
    _require_session_owner(conn, session_id, current_user.user_id)
    try:
        return resolve_chat_message_knowledge_source(
            conn,
            session_id,
            message_id,
            source_ref,
            current_user.user_id,
            (current_user.role or "").lower() == "admin",
        )
    except ValueError as exc:
        if str(exc) == ERR_SOURCE_ACCESS_DENIED:
            raise HTTPException(status_code=403, detail="access denied") from exc
        # Unknown message, source not cited by it, ambiguous ref, stale locator,
        # missing document or unavailable file are one indistinguishable 404, so
        # the response cannot be used to probe what exists.
        raise HTTPException(status_code=404, detail="knowledge source not found") from exc


@router.get("/sessions/{session_id}/messages/{message_id}/knowledge-sources/{source_ref}/meta")
def api_get_chat_knowledge_source_meta(
    session_id: str,
    message_id: str,
    source_ref: str,
    response: Response,
    current_user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_conn() as conn:
        resolved = _resolve_chat_message_knowledge_source_or_404(
            conn,
            session_id=session_id,
            message_id=message_id,
            source_ref=source_ref,
            current_user=current_user,
        )
        conn.rollback()
    response.headers["ETag"] = resolved.etag
    response.headers["Cache-Control"] = "private, no-cache"
    return resolved.to_meta()


@router.get("/sessions/{session_id}/messages/{message_id}/knowledge-sources/{source_ref}/download")
def api_download_chat_knowledge_source(
    session_id: str,
    message_id: str,
    source_ref: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_conn() as conn:
        resolved = _resolve_chat_message_knowledge_source_or_404(
            conn,
            session_id=session_id,
            message_id=message_id,
            source_ref=source_ref,
            current_user=current_user,
        )
        conn.rollback()
    from fastapi.responses import FileResponse

    # The only path served is the one the resolver returned after every check.
    return FileResponse(
        path=str(resolved.file_path),
        media_type=resolved.content_type,
        headers={
            "Cache-Control": "private, no-cache",
            "ETag": resolved.etag,
            "X-Source-File-Sha256": str(resolved.file_sha256 or "").removeprefix("sha256:"),
            "Content-Disposition": _chat_knowledge_source_disposition(resolved.original_name),
        },
    )


@router.get("/sessions/{session_id}/messages/{message_id}/knowledge-sources/{source_ref}/citation-location")
def api_chat_knowledge_citation_location(session_id: str, message_id: str, source_ref: str,
                                         current_user: CurrentUser = Depends(get_current_user_short), geometry_only: bool = False):
    from app.services.citation_location_service import prepare_for_view, citation_location
    with get_conn() as conn:
        resolved = _resolve_chat_message_knowledge_source_or_404(
            conn, session_id=session_id, message_id=message_id, source_ref=source_ref, current_user=current_user)
        citation = prepare_for_view(conn, resolved.citation_pointer or {}, current_user, resolved=resolved)
        conn.rollback()
    return citation_location(citation, geometry_only=geometry_only)


@router.get("/sessions/{session_id}/messages/{message_id}/controlled-publications/{publication_hash}/sources/{source_ref}/{action}")
def api_controlled_citation_original(session_id: str, message_id: str, publication_hash: str, source_ref: str, action: Literal["meta", "download", "citation-location"],
                                  current_user: CurrentUser = Depends(get_current_user_short), geometry_only: bool = False):
    from app.services.citation_location_service import prepare_for_view, original_meta, original_download, citation_location
    with get_conn() as conn:
        _require_session_owner(conn, session_id, current_user.user_id)
        publications = _validated_controlled_publications(conn, session_id, message_id, current_user)
        matches = [(p, e) for p in publications if p.get('publication_hash') == publication_hash
                   for e in p.get('excerpts', []) if e.get('source_ref') == source_ref]
        if len(matches) != 1:
            raise HTTPException(404, 'citation source unavailable')
        publication, excerpt = matches[0]
        doc = excerpt.get('document') or publication.get('document') or {}
        citation = prepare_for_view(conn, {**doc, **excerpt}, current_user)
        conn.rollback()
    if action == "citation-location":
        return citation_location(citation, geometry_only=geometry_only)
    return original_meta(citation) if action == "meta" else original_download(citation)


@router.get("/sessions/{session_id}/messages/{message_id}/document-sources/{source_key}/{action}")
def api_document_citation_original(session_id: str, message_id: str, source_key: str, action: Literal["meta", "download", "citation-location"],
                                  current_user: CurrentUser = Depends(get_current_user_short), geometry_only: bool = False):
    from app.services.citation_location_service import prepare_for_view, original_meta, original_download, citation_location
    with get_conn() as conn:
        _require_session_owner(conn, session_id, current_user.user_id)
        original = _validated_document_answer_source(conn, session_id, message_id, source_key, current_user)
        row = fetch_one(conn, "SELECT artifact_json FROM chat_messages WHERE session_id=%s AND message_id=%s", (session_id, message_id))
        answer = loads_json(row['artifact_json'], {}).get('document_grounded_answer') or {}
        matches = [m for m in answer.get('raw_block_matches', []) if m.get('source_key') == source_key]
        citation = None
        if len(matches) == 1:
            match = matches[0]
            if match.get('source_bucket') == 'ordinary_kb':
                citation = prepare_for_view(conn, {**match, 'document_id': match.get('doc_id'),
                                                   'parse_run_id': match.get('run_id'),
                                                   'page_no': original.get('page_no')}, current_user)
            elif original.get('source_kind') == 'document_structure':
                citation = prepare_for_view(conn, {**match, 'page_no': original.get('page_no')},
                                            current_user, structural_source=True)
        conn.rollback()
    if action == "citation-location":
        return citation_location(citation, geometry_only=geometry_only)
    return original_meta(citation) if action == "meta" else original_download(citation)


def _chat_knowledge_source_disposition(original_name: str) -> str:
    """ASCII-safe filename plus RFC 5987 `filename*` for non-ASCII names."""
    try:
        original_name.encode("ascii")
        ascii_fallback = original_name
    except UnicodeEncodeError:
        ascii_fallback = f"document{Path(original_name).suffix or ''}"
    encoded = urllib.parse.quote(original_name)
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


async def _handle_pi_default_agent_turn(
    *,
    turn_id: str,
    client_message_id: str,
    request: Request,
    is_admin: bool = False,
) -> AsyncGenerator[str, None]:
    """Drive/rejoin one durable Pi turn and expose only host-finalized text."""

    from app.services.agent_runtime_chat_adapter import (
        dispatch_turn,
        progress_events,
        project_terminal_turn,
    )
    from app.services.agent_runtime_node_client import AgentRuntimeNodeClient
    from app.services.agent_runtime_chat_activity_service import project_pi_chat_activity

    from app.services.source_qa_service import is_source_turn, stream_turn
    from app.services.source_qa_contract import object_value
    with get_conn() as conn:
        qa_turn = fetch_one(conn, "SELECT * FROM chat_agent_turns WHERE turn_id=%s", (turn_id,))
    if qa_turn and is_source_turn(qa_turn):
        async for part in stream_turn(turn_id, client_message_id, request):
            yield part
        return

    tool_call_id = f"default-agent:{client_message_id}"
    node = AgentRuntimeNodeClient()
    last_event_seq = 0
    last_activity_marker: tuple[int, str] | None = None
    run_id = ""

    def load_activity(status: str) -> dict[str, Any] | None:
        with get_conn() as conn:
            return project_pi_chat_activity(
                conn,
                run_id=run_id,
                run_status=status,
                is_admin=is_admin,
            )

    def load_terminal_selection_events(status: str) -> list[dict[str, Any]]:
        progress = {
            tool_call_id: {
                "runId": run_id,
                "status": status,
                "events": [],
            }
        }
        with get_conn() as conn:
            _attach_capability_selection_events(conn, progress)
        events = progress[tool_call_id].get("events")
        return list(events) if isinstance(events, list) else []

    async def safe_activity(status: str) -> dict[str, Any] | None:
        try:
            return await asyncio.to_thread(load_activity, status)
        except Exception:
            logger.exception("pi chat activity projection failed turn=%s run=%s", turn_id, run_id)
            return None

    def is_new_activity(activity: dict[str, Any] | None) -> bool:
        nonlocal last_activity_marker
        if activity is None:
            return False
        marker = (int(activity.get("snapshot_seq") or 0), str(activity.get("revision") or ""))
        if marker == last_activity_marker:
            return False
        last_activity_marker = marker
        return True

    try:
        yield format_tool_call(
            tool_call_id,
            "default_agent",
            {"mode": object_value((qa_turn or {}).get("dispatch_context_json")).get("answer_mode", "default_agent_chat"), "client_message_id": client_message_id},
        )
        dispatched = await asyncio.to_thread(dispatch_turn, turn_id=turn_id, node=node)
        lookup = dict(dispatched.get("node") or {})
        run_id = str((dispatched.get("binding") or {}).get("runtime_run_id") or lookup.get("run_id") or "")
        if not run_id:
            with get_conn() as conn:
                row = fetch_one(conn, "SELECT runtime_run_id FROM chat_agent_turns WHERE turn_id=%s", (turn_id,))
            run_id = str((row or {}).get("runtime_run_id") or "")
        if not run_id:
            raise RuntimeError("agent_chat_runtime_run_id_missing")
        initial_activity = await safe_activity("running")
        is_new_activity(initial_activity)
        yield format_run_progress(
            tool_call_id,
            run_id,
            [{"seq": 0, "event_type": "announce", "status": "running", "label": "已发起"}],
            activity=initial_activity,
        )
        while True:
            if await request.is_disconnected():
                logger.info("pi chat observer disconnected turn=%s run=%s", turn_id, run_id)
                return
            event_page = await asyncio.to_thread(node.events, run_id, after_seq=last_event_seq)
            raw_events = [item for item in event_page.get("events") or [] if isinstance(item, dict)]
            if raw_events:
                last_event_seq = max(last_event_seq, max(int(item.get("seq") or 0) for item in raw_events))
                mapped = progress_events({"events": raw_events})
            else:
                mapped = []
            lookup = await asyncio.to_thread(node.lookup_run, run_id)
            lookup_status = (
                "success" if lookup.get("terminal_outcome") == "succeeded"
                else "cancelled" if lookup.get("terminal_outcome") in {"cancelled", "aborted"}
                else "failed" if lookup.get("engine_state") == "terminal"
                else "running"
            )
            activity = await safe_activity(lookup_status)
            activity_changed = is_new_activity(activity)
            if mapped or activity_changed:
                yield format_run_progress(
                    tool_call_id,
                    run_id,
                    mapped,
                    activity=activity if activity_changed else None,
                )
            if lookup.get("engine_state") == "terminal":
                projected = await asyncio.to_thread(
                    project_terminal_turn,
                    turn_id=turn_id,
                    lookup=lookup,
                    node=node,
                )
                projected_status = str(projected.get("status") or "failed")
                selection_events = await asyncio.to_thread(
                    load_terminal_selection_events,
                    projected_status,
                )
                if selection_events:
                    yield format_run_progress(
                        tool_call_id,
                        run_id,
                        selection_events,
                    )
                terminal_activity = await safe_activity(projected_status)
                if is_new_activity(terminal_activity):
                    yield format_run_progress(
                        tool_call_id,
                        run_id,
                        [],
                        activity=terminal_activity,
                    )
                safe_result = projected.get("safe_result") or {
                    "run_id": run_id,
                    "status": projected.get("status") or "failed",
                }
                yield format_tool_result(
                    tool_call_id,
                    json.dumps(safe_result, ensure_ascii=False, separators=(",", ":")),
                )
                final_text = str(projected.get("final_text") or "")
                if final_text:
                    yield format_text_delta(final_text)
                grounding = projected.get("knowledge_grounding")
                grounding_message_id = str(projected.get("knowledge_grounding_message_id") or "")
                if grounding_message_id and isinstance(grounding, dict):
                    yield format_knowledge_grounding(
                        message_id=grounding_message_id,
                        knowledge_grounding=grounding,
                    )
                yield format_finish("stop" if projected.get("status") == "success" else "error")
                return
            yield format_keepalive()
            await asyncio.sleep(0.5)
    except Exception:
        logger.exception("pi chat turn failed turn=%s", turn_id)
        yield format_tool_result(
            tool_call_id,
            json.dumps(
                {
                    "run_id": run_id or None,
                    "status": "failed",
                    "error_code": "agent_chat_projection_failed",
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        )
        yield format_finish("error")
    finally:
        node.close()


def _classify_chat_message_ingress(session: dict[str, Any]) -> str:
    """Return the single business owner allowed to accept the next message."""

    runtime_kind = str(session.get("runtime_kind") or "")
    session_type = session.get("session_type")
    ordinary_type = session_type is None or session_type == "chat"
    pinned_id = bool(str(session.get("pinned_skill_id") or "").strip())
    single_document = _document_context(session) is not None
    document_set = _document_set_context(session) is not None
    raw_document = bool(session.get("document_context_json"))
    controlled_bound = bool(
        session.get("controlled_publication_contract_json")
        and session.get("controlled_publication_contract_hash")
        and session.get("controlled_publication_enrolled_at")
    )
    recognized_document = single_document ^ document_set
    from app.services.document_composable_chat_service import document_binding
    try:
        composable_document = document_binding(session.get("document_context_json")) is not None
    except ValueError:
        return "unsupported"

    if runtime_kind == "pi_v1":
        if ordinary_type and not pinned_id and (not raw_document or controlled_bound or composable_document):
            return "pi_ordinary"
        return "unsupported"
    if runtime_kind != "legacy":
        return "unsupported"
    if ordinary_type and not pinned_id and recognized_document:
        return "document_set" if document_set else "document"
    if (
        session_type == "pinned_skill"
        and pinned_id
        and not raw_document
    ):
        return "pinned"
    if (
        session_type == "scheduled_notify"
        and not pinned_id
        and not raw_document
    ):
        return "notify"
    if ordinary_type and not pinned_id and not raw_document:
        return "legacy_ordinary"
    return "unsupported"


def _controlled_output_mode_for_dispatch(
    contract: dict[str, Any], requested: str | None
) -> str | None:
    """Resolve a Host-bound delivery mode from the enrolled contract policy."""

    from app.services.agent_controlled_excerpt_contract_service import (
        controlled_contract_policy,
    )

    version = str(contract.get("contract_version") or "")
    if controlled_contract_policy(version).get("delivery_mode_bound"):
        return requested or "excerpt"
    if requested is not None:
        raise ValueError("agent_controlled_delivery_mode_unsupported")
    return None


def _dedicated_request_identity_matches(prior: Any, current: dict[str, Any]) -> bool:
    if not isinstance(prior, dict):
        return False
    # Pre-composer requests omitted these optional controls. Their absent and
    # null forms both mean the legacy entry contract; non-null values stay exact.
    normalized = dict(prior)
    for field in ("composer_skill_mode", "composer_intent"):
        normalized.setdefault(field, None)
    return normalized == current


def _accept_specialized_user_message(
    conn,
    *,
    session_id: str,
    content: str,
    client_message_id: str | None,
    message_meta: dict[str, Any],
) -> dict[str, Any]:
    """Accept or replay one document/pinned message without duplicating it."""

    try:
        return append_message(
            conn,
            session_id,
            "user",
            content,
            client_message_id=client_message_id,
            **message_meta,
        )
    except ValueError as exc:
        if str(exc) == "client_message_id_conflict":
            raise HTTPException(409, "client_message_id_conflict") from exc
        raise


@router.post("/sessions/{session_id}/messages/{source_message_id}/model-reference")
def api_model_reference(session_id: str, source_message_id: str,
                        current_user: CurrentUser = Depends(get_current_user)):
    from app.services.chat_model_reference_service import create_model_reference, ModelReferenceError

    try:
        return create_model_reference(session_id=session_id, source_message_id=source_message_id,
                                      user_id=current_user.user_id, is_admin=current_user.is_admin)
    except ModelReferenceError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, "model_reference_source_unavailable") from exc


def _validate_document_answer_mode(ingress_owner: str, mode: str) -> None:
    if mode == "model_general" and ingress_owner not in {"document", "document_set"}:
        raise HTTPException(
            status_code=422,
            detail="document_model_general_requires_document_session",
        )


def _validated_source_qa_unit(conn, session_id, turn_id, source_id, current_user):
    from app.services.source_qa_service import load_turn, revalidate_for_view
    from app.services.source_qa_contract import object_value
    _require_session_owner(conn, session_id, current_user.user_id)
    turn, frozen = load_turn(turn_id, conn=conn)
    if turn["chat_session_id"] != session_id or frozen["actor_user_id"] != current_user.user_id:
        raise HTTPException(404, "source_qa_source_missing")
    state = object_value(turn["dispatch_context_json"]).get("source_qa_execution", {})
    if source_id not in state.get("result", {}).get("source_ids", []):
        raise HTTPException(404, "source_qa_source_missing")
    source = state["sources"][source_id]
    try:
        revalidate_for_view(conn, frozen, source)
    except ValueError as exc:
        if str(exc) == "reading_permission_denied":
            raise HTTPException(403, "source_qa_source_permission_changed") from exc
        if str(exc) == "reading_source_unavailable":
            raise HTTPException(404, "source_qa_source_unavailable") from exc
        if str(exc) == 'label_source_package_changed':
            raise HTTPException(409, 'label_source_package_changed') from exc
        raise HTTPException(409, "source_qa_source_changed") from exc
    return source


@router.get("/sessions/{session_id}/source-qa/{turn_id}/sources/{source_id}")
def api_source_qa_source(session_id: str, turn_id: str, source_id: str,
                         current_user: CurrentUser = Depends(get_current_user)):
    with get_conn() as conn:
        source = _validated_source_qa_unit(conn, session_id, turn_id, source_id, current_user)
        from app.services.label_qa_source_service import public_metadata
        return {"text": source["text"], "title": source.get("doc_title"), "page": source.get("page_no"), "locator": source.get("paragraph_id"),
                **(public_metadata(source) if source.get('source_type') == 'label_package' else {})}


@router.get("/sessions/{session_id}/source-qa/{turn_id}/sources/{source_id}/{action}")
def api_source_qa_citation_original(session_id: str, turn_id: str, source_id: str, action: Literal["meta", "download", "citation-location"],
                                  current_user: CurrentUser = Depends(get_current_user_short), geometry_only: bool = False):
    from app.services.citation_location_service import prepare_for_view, original_meta, original_download, citation_location
    with get_conn() as conn:
        source = _validated_source_qa_unit(conn, session_id, turn_id, source_id, current_user)
        citation = prepare_for_view(conn, source, current_user)
        conn.rollback()
    if action == "citation-location":
        return citation_location(citation, geometry_only=geometry_only)
    return original_meta(citation) if action == "meta" else original_download(citation)


@router.get("/sessions/{session_id}/messages/{message_id}/evidence-sources/{source_ref}")
def api_get_supplemental_evidence_source(
    session_id: str,
    message_id: str,
    source_ref: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    from app.services.supplemental_answer_source_service import load_published_source
    with get_conn() as conn:
        _require_session_owner(conn, session_id, current_user.user_id)
        try:
            return load_published_source(conn, session_id=session_id, message_id=message_id,
                source_ref=source_ref, actor=current_user.user_id)
        except ValueError as exc:
            code = str(exc)
            status = 403 if code == 'reading_permission_denied' else 404 if code == 'independent_source_not_found' else 409
            raise HTTPException(status, code) from exc


@router.post("/sessions/{session_id}/fast-answer")
async def api_fast_answer(
    session_id: str,
    req: FastAnswerRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Run the explicit one-retrieval, one-model KB path.

    The endpoint is intentionally separate from ``/messages``: selecting Fast
    Answer cannot silently enter Default Agent, and a failure here never falls
    through to that controller.
    """
    from app.services.kb_fast_answer_service import (
        FastAnswerError,
        find_persisted_fast_answer,
        replay_fast_answer,
        stream_fast_answer,
        validate_fast_answer_input,
    )

    if req.session_id != session_id:
        raise HTTPException(status_code=409, detail="kb_fast_session_identity_mismatch")
    try:
        question, recent_context = validate_fast_answer_input(
            req.question,
            req.recent_context,
        )
    except FastAnswerError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    with get_conn() as conn:
        session = _require_session_owner(conn, session_id, current_user.user_id)
        session_type = session.get("session_type")
        if session_type == "chat":
            raise HTTPException(
                status_code=409,
                detail="chat_session_fast_answer_not_allowed",
            )
        if session_type == "knowledge_query":
            pass
        elif session_type is None and _classify_chat_message_ingress(session) == "pi_ordinary":
            # Read-only compatibility for pre-contract mixed sessions. New
            # sessions always persist one explicit owner.
            pass
        else:
            raise HTTPException(status_code=409, detail="kb_fast_answer_requires_ordinary_chat")
        if req.answer_mode == "fast_answer" and not get_settings().kb_fast_answer_enabled:
            raise HTTPException(status_code=404, detail="kb_fast_answer_disabled")
        try:
            user_message = append_message(
                conn,
                session_id,
                "user",
                question,
                client_message_id=req.client_message_id,
            )
        except ValueError as exc:
            if str(exc) == "client_message_id_conflict":
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            raise
        if user_message.get("_deduplicated"):
            replay = find_persisted_fast_answer(
                conn,
                session_id=session_id,
                source_user_message_id=str(user_message.get("message_id") or ""),
            )
            if replay is None:
                raise HTTPException(status_code=409, detail="kb_fast_answer_in_progress")
            return StreamingResponse(replay_fast_answer(replay), headers=data_stream_headers())
        if session.get("status") != "active":
            update_session(conn, session_id, status="active")

    if (
        req.answer_mode == "fast_answer"
        and session.get("message_count", 0) == 0
        and str(session.get("title") or "").strip() in {"", "新对话"}
    ):
        from app.services.chat_service import update_fast_chat_title_if_default

        asyncio.get_running_loop().run_in_executor(
            None,
            update_fast_chat_title_if_default,
            session_id,
            question,
        )
    return StreamingResponse(
        stream_fast_answer(
            session_id=session_id,
            source_user_message_id=str(user_message.get("message_id") or ""),
            question=question,
            recent_context=recent_context,
            selected_document_ids=req.selected_document_ids,
            selected_collection_ids=req.selected_collection_ids,
            actor_user_id=current_user.user_id,
            actor_is_admin=current_user.role == "admin",
            answer_mode=req.answer_mode,
            model_name=str(session.get("model_name") or "") or None,
            bypass_validated_replay=req.bypass_validated_replay,
        ),
        headers=data_stream_headers(),
    )


@router.post("/sessions/{session_id}/messages")
async def api_send_message(
    session_id: str,
    req: SendMessageRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    user_id = current_user.user_id

    if req.capability_selection_decision is not None and (
        not str(req.selection_source_turn_id or "").strip()
        or req.requested_skill_id is not None
        or req.requested_skill_version_id is not None
    ):
        raise HTTPException(422, "capability_selection_decision_invalid")

    # Resolve user role early (needed for file visibility + tool gate)
    _user_role = str(current_user.role or "member")
    try:
        from app.services.auth_service import get_user_by_id as _gubi
        with get_conn() as _role_conn:
            _u = _gubi(_role_conn, user_id)
            if _u:
                _user_role = _u.get("role", "member")
    except Exception:
        pass

    # Resolve the mutually exclusive business owner before loading attachment
    # context or writing a user row.  Ordinary legacy sessions are local
    if req.composer_skill_mode == 'prepare' and req.requested_skill_id:
        config_url = f'/api/v1/skills/{urllib.parse.quote(req.requested_skill_id, safe="")}/run-config-v2'
        if req.requested_skill_version_id:
            config_url += '?' + urllib.parse.urlencode({'version_id': req.requested_skill_version_id})
        raise HTTPException(422, dict(code='skill_materials_required',
            message='请先选择技能、补齐材料，再发送。', run_config_url=config_url))
    # pre-cutover history only; they never fall through to another controller.
    with get_conn() as conn:
        session = _require_session_owner(conn, session_id, user_id)
        from app.services.chat_composer_policy_service import require_composer_send_allowed
        require_composer_send_allowed(conn, session, current_user=current_user)
    if session.get("session_type") == "knowledge_query":
        raise HTTPException(
            status_code=409,
            detail="knowledge_query_agent_handoff_required",
        )
    if session.get("session_type") == "patient_record":
        if req.patient_record_operation is None:
            from app.services import patient_record_qa_store as qa
            run_id,created,accepted = await asyncio.to_thread(qa.accept,session_id,current_user,req)
            if created:
                qa.launch(session_id,current_user,run_id,accepted)
            async def qa_stream():
                async for state in qa.stream_states(session_id,current_user,run_id,
                        initial=accepted[1] if accepted else None):
                    if state.get("status") in qa.TERMINAL:
                        result = state["result"]
                        yield format_data_part([{"type":"patient_record_result","qa_run_id":run_id,
                            "message_id":state["message_id"],"content":"病历问答结果","result":result}])
                        yield format_finish("stop")
                        return
                    progress = state.get("progress",{})
                    if not state.get("message_id"):
                        # Reconnect may still be awaiting its first authorized
                        # read. Keep transport alive without inventing a message ID.
                        yield "\n"
                        continue
                    yield format_data_part([{"type":"patient_record_progress","qa_run_id":run_id,
                        "message_id":state.get("message_id"),**progress}])
            return StreamingResponse(qa_stream(),headers=data_stream_headers())
        from app.services.patient_record_chat import direct_message
        def run_patient_record_operation():
            with get_conn() as conn:
                answer = direct_message(conn, session_id, current_user, req)
                conn.commit()
                return answer
        answer = await asyncio.to_thread(run_patient_record_operation)
        async def patient_record_stream():
            yield format_data_part([{"type":"patient_record_result", **answer,
                                    "qa_run_id":answer["result"]["qa_run_id"]}])
            yield format_text_delta(answer["content"])
            yield format_finish("stop")
        return StreamingResponse(patient_record_stream(), headers=data_stream_headers())
    if req.patient_record_operation is not None:
        raise HTTPException(409, "PATIENT_RECORD_NOT_BOUND")
    ingress_owner = _classify_chat_message_ingress(session)
    _validate_document_answer_mode(ingress_owner, req.document_answer_mode)
    if ingress_owner == "legacy_ordinary":
        raise HTTPException(status_code=409, detail="legacy_default_agent_removed")
    if ingress_owner == "notify":
        raise HTTPException(status_code=409, detail="notification_session_user_send_forbidden")
    if ingress_owner == "unsupported":
        raise HTTPException(status_code=409, detail="chat_session_runtime_unsupported")
    if ingress_owner == "pi_ordinary":
        from app.services.agent_runtime_chat_adapter import (
            AgentChatAdapterError,
            replay_accepted_turn,
            require_default_agent_runtime_ready,
        )

        if not req.client_message_id:
            raise HTTPException(422, "client_message_id_required")
        try:
            require_default_agent_runtime_ready()
        except AgentChatAdapterError as exc:
            raise HTTPException(exc.status_code, exc.code) from exc
        request_identity = {
            "file_ids": list(req.file_ids or []),
            "referenced_file_ids": [
                file_id
                for file_id in (req.referenced_file_ids or [])
                if file_id not in set(req.file_ids or [])
            ],
            "selected_document_ids": list(req.selected_document_ids),
            "selected_collection_ids": list(req.selected_collection_ids),
            'composer_skill_mode': req.composer_skill_mode,
            'composer_intent': req.composer_intent,
            "requested_skill_id": str(req.requested_skill_id or "").strip(),
            "requested_skill_version_id": str(
                req.requested_skill_version_id or ""
            ).strip(),
        }
        if req.composer_record is not None:
            if req.composer_skill_mode != 'prepare' or req.composer_intent != 'material_task':
                raise HTTPException(422, 'composer_record_requires_material_preparation')
            from app.services.patient_record_access import encounter, version
            from app.services.patient_record_versions import resolve
            with get_conn() as conn:
                encounter(conn, req.composer_record.encounter_id, current_user)
                record_version = version(conn, req.composer_record.version_id, current_user)
                if resolve(conn, record_version.get('encounter_id')) != resolve(conn, req.composer_record.encounter_id):
                    raise HTTPException(422, 'composer_record_version_mismatch')
            request_identity['composer_record'] = req.composer_record.model_dump()
        if req.source_qa_mode is not None:
            request_identity["source_qa_mode"] = req.source_qa_mode
        if req.selection_source_turn_id:
            request_identity["selection_source_turn_id"] = str(
                req.selection_source_turn_id
            ).strip()
        if req.capability_selection_decision is not None:
            request_identity["capability_selection_decision"] = req.capability_selection_decision
        if req.retry_source_message_id:
            request_identity["retry_source_message_id"] = req.retry_source_message_id
        try:
            with get_conn() as conn:
                replay = replay_accepted_turn(
                    conn,
                    chat_session_id=session_id,
                    client_message_id=req.client_message_id,
                    content=req.content,
                    request_identity=request_identity,
                )
                conn.commit()
        except AgentChatAdapterError as exc:
            raise HTTPException(exc.status_code, exc.code) from exc
        if replay is not None:
            return StreamingResponse(
                _handle_pi_default_agent_turn(
                    turn_id=str(replay["turn_id"]),
                    client_message_id=req.client_message_id,
                    request=request,
                    is_admin=(current_user.role or "").lower() == "admin",
                ),
                headers=data_stream_headers(),
            )

        with get_conn() as conn:
            direct_replay = fetch_one(conn, "SELECT * FROM chat_messages WHERE session_id=%s AND client_message_id=%s",
                (session_id, req.client_message_id))
        if direct_replay is not None and direct_replay.get("role") == "user":
            direct_meta = loads_json(direct_replay.get("tool_args_json"), {}) or {}
            if direct_meta.get("selected_skill_target"):
                if str(direct_replay.get("content") or "") != req.content or not _dedicated_request_identity_matches(direct_meta.get("request_identity"), request_identity):
                    raise HTTPException(409, "client_message_id_conflict")
                return StreamingResponse(_replay_accepted_dedicated_first_turn(session_id=session_id,
                    user_seq=int(direct_replay["seq"])), headers=data_stream_headers())

    from app.services.document_composable_chat_service import (
        document_binding, validate_request_scope, validate_document_scope,
    )
    pinned_document_context = document_binding(session.get("document_context_json"))
    if pinned_document_context is not None:
        try:
            validate_request_scope(pinned_document_context, req)
            with get_conn() as conn:
                validate_document_scope(conn, pinned_document_context, user_id=user_id, is_admin=_user_role == "admin")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    # Dedup: if a file_id appears in both fields, treat as new upload (file_ids wins)
    upload_ids = req.file_ids or []
    ref_ids = [fid for fid in (req.referenced_file_ids or []) if fid not in set(upload_ids)]
    runtime_upload_ids = list(upload_ids)
    runtime_ref_ids = list(ref_ids)
    inherited_runtime_files = False
    if not runtime_upload_ids and not runtime_ref_ids and not req.selection_source_turn_id and not req.retry_source_message_id and pinned_document_context is None:
        with get_conn() as conn:
            runtime_upload_ids, runtime_ref_ids = _recent_session_runtime_file_ids(conn, session_id)
            if runtime_upload_ids or runtime_ref_ids:
                inherited_runtime_files = True
                runtime_upload_ids, runtime_ref_ids = _soft_validate_inherited_runtime_file_ids(
                    conn,
                    upload_ids=runtime_upload_ids,
                    ref_ids=runtime_ref_ids,
                    user_id=user_id,
                    is_admin=(_user_role == "admin"),
                    session_id=session_id,
                )
        if runtime_upload_ids or runtime_ref_ids:
            logger.info(
                "chat_runtime_files_inherited session=%s upload_count=%s reference_count=%s",
                session_id,
                len(runtime_upload_ids),
                len(runtime_ref_ids),
            )
        elif inherited_runtime_files:
            logger.info("chat_runtime_files_inherited_empty_after_validation session=%s", session_id)

    # Load both sources under a single global budget (5 files / 16k chars)
    upload_snapshots: list = []
    ref_snapshots: list = []
    if upload_ids:
        with get_conn() as conn:
            upload_snapshots = _load_attachment_contents(conn, upload_ids, user_id=user_id)
    if ref_ids:
        files_remaining = _CHAT_MAX_ATTACHMENTS - len(upload_snapshots)
        chars_used = sum(len(s.get("content_truncated", "")) for s in upload_snapshots)
        if files_remaining > 0:
            with get_conn() as conn:
                ref_snapshots = _load_referenced_file_contents(
                    conn, ref_ids, user_id=user_id,
                    files_remaining=files_remaining, chars_used=chars_used,
                    is_admin=(_user_role == "admin"),
                )

    # Split referenced files: searchable → retrieval path, non-searchable → fast path
    # Searchable referenced files are passed to tool context for KB search prioritization.
    # Only non-searchable references (+ all uploads) get injected as full-text attachments.
    referenced_doc_ids: list[str] = []
    if ref_snapshots:
        with get_conn() as conn:
            ref_file_ids = [s["file_id"] for s in ref_snapshots]
            placeholders = ",".join(["%s"] * len(ref_file_ids))
            doc_rows = fetch_all(
                conn,
                f"""SELECT f.file_id, d.doc_id, d.is_searchable
                    FROM files f
                    LEFT JOIN kb_documents d ON d.source_file_id = f.file_id
                    WHERE f.file_id IN ({placeholders})""",
                tuple(ref_file_ids),
            )
            searchable_map = {r["file_id"]: r for r in doc_rows if r.get("is_searchable")}
            referenced_doc_ids = [r["doc_id"] for r in searchable_map.values() if r.get("doc_id")]

    # All snapshots for storage (preserves origin tags)
    all_snapshots = upload_snapshots + ref_snapshots

    meta_kwargs = {}
    if ingress_owner == 'pi_ordinary' and req.composer_record is not None:
        meta_kwargs['tool_args_json'] = json.dumps({'composer_record': req.composer_record.model_dump()}, ensure_ascii=False)
    if upload_snapshots:
        meta_kwargs["attachment_ids_json"] = json.dumps(
            [s["file_id"] for s in upload_snapshots], ensure_ascii=False
        )
    if ref_snapshots:
        meta_kwargs["referenced_ids_json"] = json.dumps(
            [s["file_id"] for s in ref_snapshots], ensure_ascii=False
        )
    if all_snapshots:
        meta_kwargs["attachment_snapshot_json"] = json.dumps(
            all_snapshots, ensure_ascii=False
        )

    selected_direct = None
    if ingress_owner == "pi_ordinary" and req.composer_skill_mode != "prepare" and not req.selection_source_turn_id and not req.retry_source_message_id:
        selected_id = str(req.requested_skill_id or session.get("default_skill_id") or "").strip()
        if selected_id:
            with get_conn() as conn:
                try:
                    selected_direct = _freeze_default_agent_target(conn, skill_id=selected_id, user_id=user_id,
                        user_role=_user_role, source="requested" if req.requested_skill_id else "default",
                        version_id=req.requested_skill_version_id)
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
                from app.services.launch_input_validator import validate_launch_input_files, LaunchInputValidationError
                if isinstance(selected_direct.get("launch_contract"), dict):
                    try:
                        validate_launch_input_files(conn, file_ids=list(runtime_upload_ids) + list(runtime_ref_ids),
                            launch_contract_snapshot=selected_direct["launch_contract"], enabled=True)
                    except LaunchInputValidationError as exc:
                        raise HTTPException(exc.status_code, exc.detail) from exc
                action = selected_direct.get("capability_action") or {}
                if action.get("action") == "dedicated" and (action.get("target") or {}).get("kind") == "pinned_skill_chat":
                    from app.services.agent_controlled_excerpt_contract_service import load_controlled_publication_contract
                    if pinned_document_context is not None or load_controlled_publication_contract(conn, chat_session_id=session_id, actor_user_id=user_id, lock=True) is not None:
                        raise HTTPException(409, "当前会话限定为文档问答或原文展示，无法执行所选能力。")
                    ingress_owner = "pinned"
                    session = {**session, "pinned_skill_id": selected_id}
                    meta_kwargs["tool_args_json"] = json.dumps({"selected_skill_target": selected_direct,
                        "request_identity": request_identity}, ensure_ascii=False)
                elif action.get("action") == "dedicated":
                    raise HTTPException(409, "所选能力需要在其病例任务入口执行，请提供该入口要求的输入；当前对话不会改为资料问答。")
                elif action.get("action") == "unavailable":
                    raise HTTPException(409, "所选能力当前没有可用的执行入口，请检查发布版本与完成契约；当前对话不会改为资料问答。")
                else:
                    selected_direct = None

    if ingress_owner == "pi_ordinary":
        from app.services.agent_runtime_chat_adapter import (
            AgentChatAdapterError,
            accept_turn,
            ensure_runtime_session_binding,
            replay_accepted_turn,
        )
        from app.services.agent_runtime_node_client import AgentRuntimeNodeClient

        if not req.client_message_id:
            raise HTTPException(422, "client_message_id_required")
        node = AgentRuntimeNodeClient()
        try:
            binding = await asyncio.to_thread(
                ensure_runtime_session_binding,
                chat_session_id=session_id,
                subject_user_id=user_id,
                department_id=current_user.department,
                node=node,
            )
        except AgentChatAdapterError as exc:
            node.close()
            raise HTTPException(exc.status_code, exc.code) from exc
        except Exception as exc:
            node.close()
            raise HTTPException(503, "agent_default_session_provision_failed") from exc
        runtime_session_id = str(binding["session_id"])

        def accept_message():
            # Own the connection and the entire acceptance transaction in one
            # worker. Both Source QA freezing and enhanced-mode accept_turn
            # may perform synchronous database work.
            with get_conn() as conn:
                replay = replay_accepted_turn(
                    conn,
                    chat_session_id=session_id,
                    client_message_id=req.client_message_id,
                    content=req.content,
                    request_identity=request_identity,
                    lock_session=True,
                )
                if replay is not None:
                    turn = replay
                    conn.commit()
                else:
                    structured_target = None
                    requested_target_id = str(req.requested_skill_id or "").strip()
                    default_target_id = str(session.get("default_skill_id") or "").strip()
                    if requested_target_id:
                        structured_target = _freeze_default_agent_target(
                            conn,
                            skill_id=requested_target_id,
                            user_id=user_id,
                            user_role=_user_role,
                            source="requested",
                            version_id=str(req.requested_skill_version_id or "").strip() or None,
                        )
                    elif default_target_id and req.composer_skill_mode != "prepare" and req.capability_selection_decision != "native" and not req.retry_source_message_id:
                        structured_target = _freeze_default_agent_target(
                            conn,
                            skill_id=default_target_id,
                            user_id=user_id,
                            user_role=_user_role,
                            source="default",
                        )
                    selected_doc_ids = list(dict.fromkeys([
                        *req.selected_document_ids,
                        *referenced_doc_ids,
                    ]))
                    kb_scope = {
                        **({"doc_ids": selected_doc_ids} if selected_doc_ids else {}),
                        **(
                            {"collection_ids": list(req.selected_collection_ids)}
                            if req.selected_collection_ids
                            else {}
                        ),
                    }
                    if ref_ids:
                        # Files the user explicitly referenced this turn bound the search;
                        # one with no library document (a chat attachment) must not fall back to all.
                        kb_scope['file_ids'] = list(ref_ids)
                    dispatch_context = {
                        "caller_role": _user_role,
                        "runtime_file_ids": list(runtime_upload_ids) + list(runtime_ref_ids),
                        "kb_scope": kb_scope,
                        **({"structured_skill_target": structured_target} if structured_target else {}),
                    }
                    if pinned_document_context is not None:
                        if structured_target:
                            raise HTTPException(409, "当前会话限定为文档问答，无法执行所选能力；请在普通聊天中使用该能力。")
                        dispatch_context.pop("structured_skill_target", None)
                        dispatch_context["kb_scope"] = {**kb_scope, "doc_ids": [pinned_document_context["source_document_id"]]}
                        dispatch_context["document_composable_context"] = pinned_document_context
                    from app.services.agent_controlled_excerpt_contract_service import (
                        load_controlled_publication_contract,
                    )

                    controlled_contract = load_controlled_publication_contract(
                        conn,
                        chat_session_id=session_id,
                        actor_user_id=user_id,
                        lock=True,
                    )
                    if controlled_contract is not None:
                        if structured_target:
                            raise HTTPException(409, "当前会话限定为原文展示，无法执行所选能力；请在普通聊天中使用该能力。")
                        dispatch_context.pop("structured_skill_target", None)
                        dispatch_context["controlled_publication_contract"] = controlled_contract
                        try:
                            controlled_output_mode = _controlled_output_mode_for_dispatch(
                                controlled_contract, req.controlled_output_mode
                            )
                        except ValueError:
                            raise AgentChatAdapterError(
                                "agent_controlled_delivery_mode_unsupported",
                                status_code=409,
                            )
                        if controlled_output_mode is not None:
                            dispatch_context["controlled_output_mode"] = controlled_output_mode
                    elif req.controlled_output_mode is not None:
                        raise AgentChatAdapterError(
                            "agent_controlled_delivery_mode_not_bound",
                            status_code=409,
                        )
                    from app.services.chat_content_work_context_service import (
                        build_content_work_context,
                    )

                    dispatch_context["content_work_context"] = build_content_work_context(
                        conn,
                        session_id=session_id,
                        original_request=req.content,
                    )
                    dispatch_context['composer_skill_mode'] = req.composer_skill_mode
                    dispatch_context['composer_intent'] = req.composer_intent
                    dispatch_context["execution_request"] = req.content
                    from app.services.source_qa_contract import resolve_mode
                    from app.services.source_qa_service import accept_context
                    has_qa_task = bool(req.composer_intent == "material_task" or session.get("default_skill_id") or structured_target or runtime_upload_ids or req.selection_source_turn_id or req.retry_source_message_id
                        or controlled_contract or pinned_document_context)
                    # Composer tasks own verification, including attachments inherited
                    # by the Host that the frontend cannot see. Keep the Q&A preference.
                    requested_qa_mode = None if req.composer_skill_mode == "prepare" and has_qa_task else req.source_qa_mode
                    qa_mode = resolve_mode(session, requested_qa_mode,
                        enabled=source_qa_enabled_for_user(get_settings(), user_id),
                        has_skill=bool(structured_target),
                        has_task=has_qa_task)
                    dispatch_context["answer_mode"] = qa_mode
                    if qa_mode == "source_qa":
                        dispatch_context["source_qa"] = accept_context(conn, session=session,
                            actor=user_id, is_admin=_user_role == "admin", question=req.content,
                            scope=kb_scope)
                    turn = accept_turn(
                        conn,
                        chat_session_id=session_id,
                        runtime_session_id=runtime_session_id,
                        client_message_id=req.client_message_id,
                        content=req.content,
                        dispatch_context=dispatch_context,
                        request_identity=request_identity,
                        message_meta=meta_kwargs,
                        selection_source_turn_id=str(req.selection_source_turn_id or "").strip() or None,
                        selection_skill_id=str(req.requested_skill_id or "").strip() or None,
                        selection_skill_version_id=str(
                            req.requested_skill_version_id or ""
                        ).strip() or None,
                        capability_selection_decision=req.capability_selection_decision,
                        retry_source_message_id=req.retry_source_message_id,
                    )
                    if requested_qa_mode is not None and not turn.get("deduplicated"):
                        execute(conn, "UPDATE chat_sessions SET source_qa_preferences=%s::jsonb WHERE session_id=%s",
                            (json.dumps({"default": "source-qa/v2" if qa_mode == "source_qa" else "enhanced"}), session_id))
                    conn.commit()
            return turn

        try:
            turn = await asyncio.to_thread(accept_message)
        except AgentChatAdapterError as exc:
            node.close()
            raise HTTPException(exc.status_code, exc.code) from exc
        except ValueError as exc:
            node.close()
            raise HTTPException(422, str(exc)) from exc
        finally:
            node.close()
        # The first accepted pi_v1 turn owns its deterministic title in the
        # acceptance transaction. Never schedule an asynchronous model title.
        return StreamingResponse(
            _handle_pi_default_agent_turn(
                turn_id=str(turn["turn_id"]),
                client_message_id=str(turn.get("client_message_id") or req.client_message_id),
                request=request,
                is_admin=(current_user.role or "").lower() == "admin",
            ),
            headers=data_stream_headers(),
        )

    prepared_document_context: dict[str, Any] | None = None
    if ingress_owner in {"document", "document_set"}:
        document_context = (
            _document_set_context(session)
            if ingress_owner == "document_set"
            else _document_context(session)
        )
        if document_context is None:
            raise HTTPException(status_code=409, detail="chat_session_runtime_unsupported")
        try:
            with get_conn() as conn:
                prepared_document_context = _prepare_document_context_for_stream(
                    conn,
                    session_id=session_id,
                    context=document_context,
                    is_document_set=ingress_owner == "document_set",
                )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    with get_conn() as conn:
        accepted_user_message = _accept_specialized_user_message(
            conn,
            session_id=session_id,
            content=req.content,
            client_message_id=req.client_message_id,
            message_meta=meta_kwargs,
        )
        if session.get("status") != "active":
            update_session(conn, session_id, status="active")

    if selected_direct is not None and accepted_user_message.get("_deduplicated"):
        prior_meta = loads_json(accepted_user_message.get("tool_args_json"), {}) or {}
        if not _dedicated_request_identity_matches(prior_meta.get("request_identity"), request_identity):
            raise HTTPException(409, "client_message_id_conflict")

    if (
        ingress_owner == "pinned"
        and bool(accepted_user_message.get("_deduplicated"))
        and (selected_direct is not None or str(req.client_message_id or "").startswith("capability-action:"))
    ):
        return StreamingResponse(
            _replay_accepted_dedicated_first_turn(
                session_id=session_id,
                user_seq=int(accepted_user_message.get("seq") or 0),
            ),
            headers=data_stream_headers(),
        )

    if selected_direct is None and session.get("message_count", 0) == 0 and req.content.strip():
        from app.services.chat_service import auto_generate_title

        asyncio.get_running_loop().run_in_executor(
            None, auto_generate_title, session_id, req.content
        )

    if ingress_owner == "document":
        specialized_session = dict(session)
        specialized_session["document_context_json"] = json.dumps(
            prepared_document_context, ensure_ascii=False
        )
        return StreamingResponse(
            _handle_document_grounded_turn(
                session_id=session_id,
                session=specialized_session,
                user_message=req.content,
                user_id=user_id,
                document_answer_mode=req.document_answer_mode,
                source_user_message_id=str(accepted_user_message.get("message_id") or ""),
            ),
            headers=data_stream_headers(),
        )
    if ingress_owner == "document_set":
        specialized_session = dict(session)
        specialized_session["document_context_json"] = json.dumps(
            prepared_document_context, ensure_ascii=False
        )
        return StreamingResponse(
            _handle_multi_document_grounded_turn(
                session_id=session_id,
                session=specialized_session,
                user_message=req.content,
                user_id=user_id,
                document_answer_mode=req.document_answer_mode,
                source_user_message_id=str(accepted_user_message.get("message_id") or ""),
            ),
            headers=data_stream_headers(),
        )
    if ingress_owner == "pinned":
        selected_doc_ids = list(dict.fromkeys([
            *req.selected_document_ids,
            *referenced_doc_ids,
        ]))
        return StreamingResponse(
            _handle_pinned_skill_turn(
                session_id=session_id,
                session=session,
                user_message=req.content,
                pinned_inputs=req.pinned_inputs,
                user_id=user_id,
                is_admin=(_user_role == "admin"),
                user_role=_user_role,
                runtime_file_ids=list(runtime_upload_ids) + list(runtime_ref_ids),
                requested_skill_id=selected_direct["skill_id"] if selected_direct else req.requested_skill_id,
                requested_skill_version_id=selected_direct["skill_version_id"] if selected_direct else req.requested_skill_version_id,
                execution_request=req.content if selected_direct else None,
                kb_scope={
                    "doc_ids": selected_doc_ids,
                    "collection_ids": list(req.selected_collection_ids),
                },
                client_message_id=req.client_message_id,
            ),
            headers=data_stream_headers(),
        )
    raise HTTPException(status_code=409, detail="chat_session_runtime_unsupported")


# ─── Models ────────────────────────────────────────────────────────

@router.get("/models")
def api_list_models(
    session_id: str | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
):
    from app.services.agent_runtime_chat_adapter import AgentChatAdapterError, model_catalog
    from app.services.label_qa_source_service import availability as package_availability
    from app.services.chat_skill_run_service import chat_skill_launch_supported

    try:
        with get_conn() as conn:
            settings = get_settings()
            source_qa_enabled = source_qa_enabled_for_user(settings, current_user.user_id)
            return {**model_catalog(conn, user_id=current_user.user_id, session_id=session_id),
                "chat_skill_launch_supported": chat_skill_launch_supported(conn),
                "source_qa_enabled": source_qa_enabled,
                "source_qa_default_enabled": source_qa_enabled and settings.source_qa_default_enabled,
                "label_library_qa_available": package_availability()['available'] if source_qa_enabled else False}
    except AgentChatAdapterError as exc:
        raise HTTPException(exc.status_code, exc.code) from exc


@router.get("/artifacts/{run_id}/{filename:path}")
def download_artifact(
    run_id: str,
    filename: str,
    download: int = Query(0, ge=0, le=1),
    current_user: CurrentUser = Depends(get_current_user),
):
    """Download an artifact file produced by a skill run."""
    import mimetypes
    from fastapi.responses import FileResponse, Response
    from app.services.run_artifact_service import (
        load_previewable_artifact_text,
        resolve_accessible_artifact_path,
    )
    from app.services.skill_result_view_service import ResultViewError
    preview_text = None
    updated_export = None
    try:
        with get_conn() as conn:
            file_path = resolve_accessible_artifact_path(
                conn,
                run_id=run_id,
                artifact_path=filename,
                user_id=current_user.user_id,
                role=current_user.role,
            )
            if not download and file_path.suffix.lower() in {".html", ".htm"}:
                preview_text = load_previewable_artifact_text(
                    conn,
                    run_id=run_id,
                    artifact_path=filename,
                    file_path=file_path,
                )
            if filename.startswith('exports/batch-') and file_path.suffix in ('.docx', '.xlsx'):
                report = fetch_one(conn, 'SELECT docx_path,xlsx_path FROM batch_reports WHERE parent_run_id=%s', (run_id,))
                if report and filename in (report['docx_path'], report['xlsx_path']):
                    from app.services.batch_report_service import download_scope_reviews
                    updated_export = download_scope_reviews(conn, run_id, filename, file_path,
                                                            user_id=current_user.user_id, role=current_user.role)
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    except ValueError as exc:
        msg = str(exc)
        if msg == "INVALID_ARTIFACT_PATH":
            raise HTTPException(status_code=400, detail="invalid filename")
        if msg == "ARTIFACT_RUN_NOT_FOUND":
            raise HTTPException(status_code=404, detail="artifact run not found")
        if msg == "ARTIFACT_ACCESS_DENIED":
            # Deliberately mask authorization failures as 404 to avoid leaking
            # whether a run/artifact exists to unauthorized callers.
            raise HTTPException(status_code=404, detail="artifact not found")
        raise HTTPException(status_code=404, detail="artifact not found")

    content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"

    if updated_export is not None:
        return Response(content=updated_export, media_type=content_type, headers={
            'Cache-Control': 'private, no-store',
            **({'Content-Disposition': f'attachment; filename="{file_path.name}"'} if download else {}),
        })
    if preview_text is not None:
        return Response(content=preview_text, media_type=content_type)
    if download:
        return FileResponse(
            path=str(file_path),
            filename=file_path.name,
            media_type=content_type,
            content_disposition_type="attachment",
        )
    return FileResponse(
        path=str(file_path),
        media_type=content_type,
    )


# ─── Session Runs (execution history) ─────────────────────────────


def _fetch_runs_for_session(conn, session_id: str) -> list[dict]:
    """Fetch general_runs whose options_json contains this session_id."""
    candidate_runs = fetch_all(
        conn,
        """SELECT gr.run_id, gr.skill_id, gr.status, gr.duration_ms,
                  gr.output_artifacts_json, gr.error_text, gr.created_at,
                  gr.skill_snapshot_json, gr.runtime_mode, gr.workflow_trace_json,
                  gr.options_json
           FROM general_runs gr
           WHERE gr.external_run_id IS NULL
             AND gr.options_json LIKE %s
             AND gr.parent_run_id IS NULL
           ORDER BY gr.created_at DESC""",
        (f"%{session_id}%",),
    )
    linked = fetch_all(conn, """SELECT gr.* FROM general_runs gr
        JOIN chat_skill_run_links l ON l.run_id=gr.run_id WHERE l.session_id=%s
        ORDER BY gr.created_at DESC""", (session_id,))
    by_id = {r['run_id']: dict(r) for r in candidate_runs if _run_chat_session_id(r) == session_id}
    by_id.update({r['run_id']: dict(r) for r in linked})
    return sorted(by_id.values(), key=lambda r: str(r.get('created_at') or ''), reverse=True)


def _get_skill_name_from_run(run: dict, skills_cache: dict[str, str]) -> str:
    """Extract skill name: prefer snapshot, fallback to skills table cache."""
    snapshot = run.get("skill_snapshot_json")
    if snapshot:
        try:
            snap = json.loads(snapshot) if isinstance(snapshot, str) else snapshot
            name = snap.get("skill_name") or snap.get("name")
            if name:
                return str(name)
        except Exception:
            pass
    skill_id = str(run.get("skill_id") or "")
    return skills_cache.get(skill_id, skill_id or "未知技能")


def _parse_run_artifacts(run: dict) -> list[dict]:
    """Parse output_artifacts_json and check disk for downloadable."""
    raw = run.get("output_artifacts_json")
    if not raw:
        return []
    try:
        arts = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return []
    if not isinstance(arts, list):
        return []
    settings = get_settings()
    run_id = str(run.get("run_id") or "")
    result = []
    for art in arts:
        if not isinstance(art, dict):
            continue
        filename = art.get("filename") or art.get("name") or ""
        if not filename:
            continue
        artifact_path = settings.storage_root / "artifacts" / run_id / filename
        result.append({
            "filename": filename,
            "size_bytes": art.get("size_bytes"),
            "downloadable": artifact_path.is_file(),
        })
    return result


def _parse_workflow_trace_summary(run: dict) -> list[dict]:
    raw = run.get("workflow_trace_json")
    if not raw:
        return []
    try:
        trace = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return []
    if not isinstance(trace, list):
        return []
    items: list[dict] = []
    for step in trace:
        if not isinstance(step, dict):
            continue
        skill_name = step.get("skill_name")
        if not skill_name:
            continue
        items.append({
            "node_id": step.get("node_id"),
            "skill_name": skill_name,
            "status": step.get("status", "unknown"),
            "duration_ms": step.get("duration_ms"),
        })
    return items


@router.post("/runs/{run_id}/cancel")
def api_cancel_chat_run(
    run_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
):
    """User-initiated Stop: mark a chat skill run as cancelled.

    Scope: this endpoint only cancels runs that were started from chat
    (i.e. options_json.chat_session_id is set). Non-chat runs — sandbox
    tests, review pipelines, scheduled jobs — use their own cancel paths
    (typically POST /skill-runs/{run_id}/cancel, which explicitly rejects
    general runs).

    Records cooperative cancel intent for this run and active child runs, then
    best-effort removes any labeled Docker sandboxes owned by those runs. The
    terminal state flips to 'cancelled' so rehydrated sessions and polling see
    a terminal entry; tool_results that arrive after Stop are tagged as
    "post-cancel remnants" in the UI.
    """
    pi_turn = fetch_one(
        conn,
        """SELECT turn.runtime_run_id FROM chat_agent_turns turn
             JOIN chat_sessions session ON session.session_id=turn.chat_session_id
            WHERE (turn.runtime_run_id=%s OR (turn.dispatch_context_json ? 'source_qa' AND turn.dispatch_context_json->>'runtime_run_id'=%s)) AND session.user_id=%s""",
        (run_id, run_id, user_id),
    )
    if pi_turn is not None:
        from app.services.agent_runtime_chat_adapter import AgentChatAdapterError, cancel_turn
        from app.services.agent_runtime_node_client import AgentRuntimeNodeClient

        node = AgentRuntimeNodeClient()
        try:
            return cancel_turn(runtime_run_id=run_id, subject_user_id=user_id, node=node)
        except AgentChatAdapterError as exc:
            raise HTTPException(exc.status_code, exc.code) from exc
        finally:
            node.close()

    run = fetch_one(
        conn,
        "SELECT run_id, user_id, status, options_json FROM general_runs WHERE run_id = %s",
        (run_id,),
    )
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    if run.get("user_id") != user_id:
        raise HTTPException(status_code=403, detail="无权取消该执行")

    # Scope guard: only chat-initiated runs. Otherwise this endpoint would
    # expose cancellation of arbitrary user-owned general_runs (sandbox,
    # scheduled tasks, etc.) which have their own policy.
    try:
        options = json.loads(run.get("options_json") or "{}")
    except (json.JSONDecodeError, TypeError):
        options = {}
    if not options.get("chat_session_id"):
        raise HTTPException(
            status_code=400,
            detail="该执行不是由 chat 发起的，请使用对应的取消接口",
        )

    # Record cooperative cancel intent for this run and active child runs, then
    # best-effort kill any labeled Docker sandboxes owned by those runs.
    cancel_result = request_cancel_cascade(conn, run_id, reason="user_cancel", force_close=False)
    conn.commit()
    _submit_force_close_cancel_sandboxes(
        cancel_result.get("run_ids") or [run_id],
        "user_cancel",
        run_id_for_log=run_id,
    )

    # Idempotent: no-op if already terminal.
    changed = mark_run_terminal(run_id, "cancelled", error_text="user_stop")
    return {"ok": True, "run_id": run_id, "changed": changed}


@router.get("/sessions/{session_id}/runs")
def api_get_session_runs(
    session_id: str,
    scope: str = Query(default="session"),
    limit: int = Query(default=50, ge=1, le=200),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    """List skill execution runs for a session, with best-effort tool_call_id mapping."""
    session = _require_session_access(
        conn,
        session_id,
        user_id=current_user.user_id,
        is_admin=current_user.is_admin,
    )
    session_owner_id = str(session.get("user_id") or current_user.user_id)

    # Determine scope
    effective_scope = "session"
    sessions_truncated = False
    if scope == "skill" and session.get("session_type") == "pinned_skill" and session.get("pinned_skill_id"):
        effective_scope = "skill"

    # Collect session_ids
    if effective_scope == "skill":
        skill_id = session["pinned_skill_id"]
        all_sids = [
            r["session_id"] for r in fetch_all(
                conn,
                """SELECT session_id FROM chat_sessions
                   WHERE pinned_skill_id = %s AND user_id = %s
                     AND session_type = 'pinned_skill'
                   ORDER BY updated_at DESC LIMIT %s""",
                (skill_id, session_owner_id, 21),
            )
        ]
        sessions_truncated = len(all_sids) > 20
        session_ids = all_sids[:20]
    else:
        session_ids = [session_id]

    # Build skills name cache for fallback
    skill_ids_in_runs: set[str] = set()
    all_runs: list[dict] = []
    for sid in session_ids:
        runs = _fetch_runs_for_session(conn, sid)
        for r in runs:
            r["_session_id"] = sid  # tag which session this run belongs to
            sid_val = r.get("skill_id")
            if sid_val:
                skill_ids_in_runs.add(str(sid_val))
        all_runs.extend(runs)

    skills_cache: dict[str, str] = {}
    if skill_ids_in_runs:
        placeholders = ",".join(["%s"] * len(skill_ids_in_runs))
        for row in fetch_all(conn, f"SELECT skill_id, skill_name FROM skills WHERE skill_id IN ({placeholders})", tuple(skill_ids_in_runs)):
            skills_cache[row["skill_id"]] = row["skill_name"]

    # Best-effort build run_id → tool_call_id mapping
    run_to_tcid: dict[str, str] = {}
    for sid in session_ids:
        try:
            sid_runs = [r for r in all_runs if r.get("_session_id") == sid]
            if not sid_runs:
                continue
            tool_calls = _list_session_run_skill_tool_calls(conn, sid)
            matches = _match_session_tool_calls_to_runs(tool_calls, sid_runs)
            for tc, matched_run in matches:
                if matched_run and tc.get("tool_call_id"):
                    run_to_tcid[matched_run["run_id"]] = tc["tool_call_id"]
        except Exception:
            pass  # mapping failure doesn't block run list

    # Assemble results — run-first, all runs included
    results = []
    for run in all_runs:
        if fetch_one(conn, 'SELECT 1 FROM chat_skill_run_links WHERE run_id=%s', (run['run_id'],)):
            from app.services.chat_skill_run_service import authorized_detail
            from app.services.skill_run_router_service import SkillRunRouteError
            try:
                authorized_detail(conn, run['run_id'], current_user=current_user)
            except (HTTPException, ValueError, SkillRunRouteError):
                continue
        results.append({
            "run_id": run["run_id"],
            "skill_name": _get_skill_name_from_run(run, skills_cache),
            "status": run.get("status", "unknown"),
            "duration_ms": run.get("duration_ms"),
            "runtime_mode": run.get("runtime_mode", "default"),
            "workflow_trace_summary": _parse_workflow_trace_summary(run),
            "error_text": run.get("error_text"),
            "created_at": run.get("created_at"),
            "session_id": run.get("_session_id"),
            "tool_call_id": run_to_tcid.get(run["run_id"]),
            "artifacts": _parse_run_artifacts(run),
        })

    results.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    limit_truncated = len(results) > limit
    truncated = sessions_truncated or limit_truncated

    return {"runs": results[:limit], "truncated": truncated}


# ─── AI Edit ──────────────────────────────────────────────────────

# Simple per-user rate limit: max 10 requests per minute
_ai_edit_timestamps: dict[str, list[float]] = {}
_AI_EDIT_RATE_LIMIT = 10
_AI_EDIT_RATE_WINDOW = 60.0  # seconds


def _check_ai_edit_rate_limit(user_id: str) -> bool:
    """Return True if request is allowed, False if rate-limited."""
    now = time.time()
    timestamps = _ai_edit_timestamps.setdefault(user_id, [])
    # Prune old entries
    _ai_edit_timestamps[user_id] = [t for t in timestamps if now - t < _AI_EDIT_RATE_WINDOW]
    if len(_ai_edit_timestamps[user_id]) >= _AI_EDIT_RATE_LIMIT:
        return False
    _ai_edit_timestamps[user_id].append(now)
    return True


@router.post("/ai-edit")
async def api_ai_edit(req: AIEditRequest, user_id: str = Depends(get_user_id)):
    """AI-assisted text editing: receives selected text + instruction, streams replacement text."""
    if not req.selected_text.strip():
        raise HTTPException(status_code=400, detail="selected_text 不能为空")
    if not req.instruction.strip():
        raise HTTPException(status_code=400, detail="instruction 不能为空")

    if not _check_ai_edit_rate_limit(user_id):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试")

    # Build prompt
    context_parts = []
    if req.context_before:
        context_parts.append(f"选中文本之前的内容：\n{req.context_before}\n")
    context_parts.append(f"选中的文本：\n{req.selected_text}\n")
    if req.context_after:
        context_parts.append(f"选中文本之后的内容：\n{req.context_after}\n")

    messages = [
        {
            "role": "system",
            "content": (
                "你是一个文本编辑助手。用户选中了一段文本，并给出了编辑指令。"
                "请直接输出修改后的文本，不要包含任何解释、前缀或后缀。"
                "保持原文的格式风格（如 Markdown 标记）。"
            ),
        },
        {
            "role": "user",
            "content": "\n".join(context_parts) + f"\n编辑指令：{req.instruction}",
        },
    ]

    _AI_EDIT_TIMEOUT = 30  # seconds

    async def generate():
        try:
            async with asyncio.timeout(_AI_EDIT_TIMEOUT):
                async for event in stream_chat_completion(
                    messages,
                    max_tokens=4000,
                    task_name="chat_ai_edit",
                    source_context={
                        "source_kind": "unknown",
                        "source_id": f"ai_edit:{user_id}",
                        "user_id": user_id,
                    },
                ):
                    if event.type == "text":
                        yield event.data
        except asyncio.TimeoutError:
            logger.warning("ai-edit timeout for user=%s", user_id)
            yield "\n[错误: 请求超时]"
        except Exception as exc:
            logger.exception("ai-edit stream error for user=%s", user_id)
            yield f"\n[错误: {type(exc).__name__}]"

    # Audit log (best-effort)
    try:
        with get_conn() as conn:
            execute(
                conn,
                """INSERT INTO mcp_audit_log (log_id, tool_name, user_id, input_json, created_at)
                   VALUES (%s, 'ai_edit', %s, %s, %s)""",
                (str(uuid.uuid4()), user_id, json.dumps({
                    "instruction": req.instruction,
                    "selected_text_len": len(req.selected_text),
                    "session_id": req.session_id,
                }, ensure_ascii=False), utc_now_iso()),
            )
            conn.commit()
    except Exception:
        pass  # don't block the request

    return StreamingResponse(
        generate(),
        media_type="text/plain; charset=utf-8",
    )


# Independent of pi and generic attachment/KB ingress.
from app.services.patient_record_qa_contract import BindInput as PatientRecordBindInput


@router.put("/sessions/{session_id}/patient-record")
def api_bind_patient_record(session_id: str, req: PatientRecordBindInput,
                            current_user: CurrentUser = Depends(get_current_user)):
    from app.services.patient_record_chat import bind
    with get_conn() as conn:
        result = bind(conn, session_id, current_user, req)
        conn.commit()
        return result


@router.get("/sessions/{session_id}/patient-record")
def api_patient_record_binding(session_id: str, response: Response, current_user: CurrentUser = Depends(get_current_user)):
    from app.services.patient_record_chat import binding_view
    response.headers["Cache-Control"] = "private, no-store"
    with get_conn() as conn:
        return binding_view(conn, session_id, current_user)


@router.delete("/sessions/{session_id}/patient-record")
def api_unbind_patient_record(session_id: str, revision: int,
                              current_user: CurrentUser = Depends(get_current_user)):
    from app.services.patient_record_chat import unbind
    with get_conn() as conn:
        result = unbind(conn, session_id, current_user, revision)
        conn.commit()
        return result


@router.get("/sessions/{session_id}/patient-record/messages")
def api_patient_record_history(session_id: str, response: Response, current_user: CurrentUser = Depends(get_current_user)):
    from app.services.patient_record_chat import history
    response.headers["Cache-Control"] = "private, no-store"
    with get_conn() as conn:
        return {"items": history(conn, session_id, current_user)}


@router.get("/sessions/{session_id}/patient-record/sources/{source_ref}")
def api_patient_record_source(session_id: str, source_ref: str, response: Response,
                               current_user: CurrentUser = Depends(get_current_user)):
    from app.services.patient_record_chat import historical_source
    response.headers["Cache-Control"] = "private, no-store"
    with get_conn() as conn:
        return historical_source(conn, session_id, current_user, source_ref)


@router.get("/sessions/{session_id}/patient-record/runs/{run_id}")
def api_patient_record_qa_run(session_id: str, run_id: str, response: Response,
                              current_user: CurrentUser = Depends(get_current_user)):
    from app.services.patient_record_qa_store import load
    response.headers["Cache-Control"] = "no-store"
    state = load(session_id,current_user,run_id)
    return {k:state.get(k) for k in ("status","message_id","progress","result")}


@router.post("/sessions/{session_id}/patient-record/runs/{run_id}/cancel")
def api_patient_record_qa_cancel(session_id: str, run_id: str,
                                 current_user: CurrentUser = Depends(get_current_user)):
    from app.services.patient_record_qa_store import cancel
    return cancel(session_id,current_user,run_id)


@router.get('/sessions/{session_id}/skill-runs/{run_id}/card')
def read_chat_skill_run_card(session_id: str, run_id: str,
    current_user: CurrentUser = Depends(get_current_user)):
    from fastapi.responses import JSONResponse
    from app.schemas.common import ok
    from app.services.chat_skill_run_service import project_chat_run_card
    from app.services.skill_run_router_service import SkillRunRouteError
    from app.services.skill_result_view_service import ResultViewError
    try:
        with get_conn() as conn:
            card = project_chat_run_card(conn, session_id, run_id, current_user=current_user)
        return JSONResponse(ok(card), headers={'Cache-Control': 'private, no-store'})
    except (HTTPException, SkillRunRouteError, ResultViewError) as exc:
        status = exc.status if isinstance(exc, ResultViewError) else exc.status_code
        message = {403: '当前无权查看此运行', 404: '此运行不存在或已删除'}.get(status, '暂时读取失败，请重试')
        raise HTTPException(status, message, headers={'Cache-Control': 'private, no-store'}) from exc
