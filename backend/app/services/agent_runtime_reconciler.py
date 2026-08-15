"""Production owner for bounded Phase-3 Agent Runtime reconciliation."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.core.config import get_settings
from app.services.agent_runtime_node_client import AgentRuntimeNodeClient
from app.services.agent_session_binding_service import reconcile_once

logger = logging.getLogger(__name__)


def reconcile_agent_runtime_sync() -> dict[str, int]:
    settings = get_settings()
    timeout_seconds = min(
        settings.agent_runtime_provisioning_timeout_ms,
        settings.agent_runtime_start_timeout_ms,
    ) / 1000
    node = AgentRuntimeNodeClient(timeout_seconds=timeout_seconds)
    try:
        return reconcile_once(node=node)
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
