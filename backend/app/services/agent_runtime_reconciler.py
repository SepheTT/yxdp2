"""Production owner for bounded Phase-3 Agent Runtime reconciliation."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any

from app.core.config import get_settings
from app.services.agent_runtime_node_client import AgentRuntimeNodeClient
from app.services.agent_session_binding_service import reconcile_once, runtime_reconcile_log_batch
from app.services.agent_runtime_async_tool_service import reconcile_async_tool_jobs
from app.services.agent_session_lifecycle_service import (
    purge_lifecycle_tombstones,
    reconcile_lifecycle_operations,
)
from app.core.database import fetch_all, get_conn
from app.services.agent_runtime_chat_adapter import reconcile_session

_last_phase6_purge_day: str | None = None

logger = logging.getLogger(__name__)


@runtime_reconcile_log_batch(logging.getLogger(reconcile_session.__module__))
def _reconcile_projection_failed_chat_turns(node: AgentRuntimeNodeClient) -> dict[str, int]:
    """Re-project Chat turns whose stream owner died during Runtime recovery.

    These turns already have a durable Runtime run id. Reusing the ordinary
    Chat reconciler in projection-only mode preserves its completion/finalizer
    checks and message exit without dispatching unbound sibling turns; this
    recovery owner does not construct or publish an answer itself.
    """

    with get_conn() as conn:
        sessions = fetch_all(
            conn,
            """SELECT DISTINCT chat_session_id
                 FROM chat_agent_turns
                WHERE state<>'terminal'
                  AND error_code='agent_chat_reconcile_failed'
                  AND runtime_session_id IS NOT NULL
                  AND runtime_run_id IS NOT NULL
                ORDER BY chat_session_id""",
        )
    counts = {"sessions": 0, "projected": 0, "running": 0, "failed": 0}
    for row in sessions:
        session_id = str(row.get("chat_session_id") or "")
        if not session_id:
            continue
        result = reconcile_session(
            chat_session_id=session_id, node=node, runtime_projection_only=True,
        )
        counts["sessions"] += 1
        for key in ("projected", "running", "failed"):
            counts[key] += int(result.get(key) or 0)
    return counts


@runtime_reconcile_log_batch(logger)
def reconcile_agent_runtime_sync() -> dict[str, int]:
    global _last_phase6_purge_day
    settings = get_settings()
    timeout_seconds = min(
        settings.agent_runtime_provisioning_timeout_ms,
        settings.agent_runtime_start_timeout_ms,
    ) / 1000
    node = AgentRuntimeNodeClient(timeout_seconds=timeout_seconds)
    try:
        counts = reconcile_once(node=node)
        lifecycle = reconcile_lifecycle_operations(node)
        chat_projection = _reconcile_projection_failed_chat_turns(node)
        with get_conn() as conn:
            requeue = reconcile_async_tool_jobs(conn)
            conn.commit()
        if requeue:
            from app.services.agent_default_tool_executor_service import enqueue_agent_runtime_tool_jobs

            counts["async_tool_enqueued"] = asyncio.run(enqueue_agent_runtime_tool_jobs(requeue))
        counts.update({f"lifecycle_{key}": value for key, value in lifecycle.items()})
        counts.update({f"chat_projection_{key}": value for key, value in chat_projection.items()})
        counts["async_tool_requeue"] = len(requeue)
        today = datetime.now(timezone.utc).date().isoformat()
        if _last_phase6_purge_day != today:
            counts.update(purge_lifecycle_tombstones())
            _last_phase6_purge_day = today
        return counts
    finally:
        node.close()


async def agent_runtime_reconcile_loop() -> None:
    """Run immediately at backend startup, then at the configured interval."""

    interval_seconds = get_settings().agent_runtime_reconcile_interval_ms / 1000
    while True:
        try:
            counts: dict[str, Any] = await asyncio.to_thread(reconcile_agent_runtime_sync)
            if any(int(value) > 0 for value in counts.values()):
                logger.info("agent_runtime_reconcile_complete", extra={"counts": counts})
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - one pass cannot kill the production owner
            logger.exception("agent_runtime_reconcile_failed")
        await asyncio.sleep(interval_seconds)


def start_agent_runtime_reconciler() -> asyncio.Task[None]:
    return asyncio.create_task(
        agent_runtime_reconcile_loop(),
        name="agent-runtime-reconciler",
    )
