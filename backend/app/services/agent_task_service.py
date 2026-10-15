"""In-process async entry for backend jobs to run one Default Agent turn.

Each task is an ordinary ``pi_v1`` Chat session owned by ``user_id``: it goes
through the same durable turn, Node dispatch and terminal projection as the
Chat UI, and stays visible and auditable in that user's history.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from app.core.database import execute, fetch_one, get_conn, utc_now_iso
from app.services.agent_runtime_chat_adapter import (
    AgentChatAdapterError,
    accept_turn,
    dispatch_turn,
    ensure_runtime_session_binding,
    read_terminal_receipt,
    reconcile_session,
    require_default_agent_runtime_ready,
    validate_client_message_id,
)
from app.services.agent_runtime_node_client import AgentRuntimeNodeClient
from app.services.chat_content_work_context_service import build_content_work_context
from app.services.chat_service import create_session

logger = logging.getLogger(__name__)

# Canonical non-terminal mapping: these lifecycle states never become terminal by
# polling, so a task must not keep reporting them as running.
_DEAD_TURN_STATES = frozenset({"projection_failed", "lifecycle_blocked"})


def submit_agent_task(
    *,
    user_id: str,
    content: str,
    department_id: str | None = None,
    user_role: str = "member",
    title: str = "",
    client_message_id: str | None = None,
) -> dict[str, str]:
    """Accept and dispatch one turn; returns ``{session_id, turn_id}`` immediately."""

    content = str(content or "").strip()
    if not content:
        raise ValueError("agent_task_content_required")
    runtime_kind = require_default_agent_runtime_ready()
    client_message_id = validate_client_message_id(
        client_message_id or f"agent-task:{uuid.uuid4().hex}"
    )

    with get_conn() as conn:
        session = create_session(
            conn,
            user_id=user_id,
            title=title,
            runtime_kind=runtime_kind,
            session_type="chat",
        )
    session_id = str(session["session_id"])

    node = AgentRuntimeNodeClient()
    try:
        try:
            binding = ensure_runtime_session_binding(
                chat_session_id=session_id,
                subject_user_id=user_id,
                department_id=department_id,
                node=node,
            )

            with get_conn() as conn:
                turn = accept_turn(
                    conn,
                    chat_session_id=session_id,
                    runtime_session_id=str(binding["session_id"]),
                    client_message_id=client_message_id,
                    content=content,
                    dispatch_context={
                        "caller_role": user_role,
                        "runtime_file_ids": [],
                        "kb_scope": {},
                        "content_work_context": build_content_work_context(
                            conn,
                            session_id=session_id,
                            original_request=content,
                        ),
                        "execution_request": content,
                        "answer_mode": "enhanced",
                    },
                )
                conn.commit()
        except Exception:
            # Nothing durable exists for this session yet: either the runtime
            # binding failed, or accept_turn's uncommitted insert left
            # message_count at 0.  Without this the caller would be left with a
            # permanently empty session in the user's history.
            _archive_failed_session(session_id)
            raise
        turn_id = str(turn["turn_id"])

        # The turn is durable once accepted; a failed dispatch stays retryable
        # through reconcile_session on the next result poll, and its failure code
        # is persisted so a caller sees more than "running".
        try:
            dispatch_turn(turn_id=turn_id, node=node)
        except Exception as exc:
            _record_dispatch_failure(turn_id, exc)
            logger.warning("agent_task_dispatch_deferred turn_id=%s", turn_id, exc_info=True)
    finally:
        node.close()

    return {"session_id": session_id, "turn_id": turn_id}


def get_agent_task_result(*, session_id: str, turn_id: str) -> dict[str, Any]:
    """Return ``status`` running/success/failed/cancelled plus ``final_text`` when done."""

    reconcile_session(chat_session_id=session_id)
    with get_conn() as conn:
        turn = fetch_one(
            conn,
            """SELECT state,runtime_run_id,error_code FROM chat_agent_turns
                WHERE turn_id=%s AND chat_session_id=%s""",
            (turn_id, session_id),
        )
        if turn is None:
            raise ValueError("agent_task_not_found")
        if turn.get("state") != "terminal":
            return {
                "status": "failed" if turn.get("state") in _DEAD_TURN_STATES else "running",
                "state": turn.get("state"),
                "final_text": None,
                "error_code": turn.get("error_code"),
            }
        run_id = str(turn.get("runtime_run_id") or "")
        receipt = read_terminal_receipt(
            conn,
            chat_session_id=session_id,
            runtime_run_id=run_id,
        )
    return {
        "status": receipt["status"],
        "state": "terminal",
        "final_text": receipt["final_text"] or None,
        "error_code": receipt["error_code"] or turn.get("error_code"),
    }


def _archive_failed_session(session_id: str) -> None:
    """Hide a session whose turn never became durable."""

    with get_conn() as conn:
        execute(
            conn,
            """UPDATE chat_sessions
                  SET status='archived',runtime_lifecycle_state='lifecycle_failed',updated_at=%s
                WHERE session_id=%s AND message_count=0""",
            (utc_now_iso(), session_id),
        )
        conn.commit()


def _record_dispatch_failure(turn_id: str, exc: BaseException) -> None:
    """Persist the last dispatch failure on a still-retryable turn."""

    code = exc.code if isinstance(exc, AgentChatAdapterError) else type(exc).__name__
    with get_conn() as conn:
        execute(
            conn,
            """UPDATE chat_agent_turns SET error_code=%s,updated_at=%s
                WHERE turn_id=%s AND state<>'terminal'""",
            (code, utc_now_iso(), turn_id),
        )
        conn.commit()
