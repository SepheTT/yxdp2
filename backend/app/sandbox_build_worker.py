"""ARQ worker for sandbox image builds.

Dedicated worker with docker.sock access. Runs at most 1 job at a time.

Usage:
    python -m arq app.sandbox_build_worker.SandboxBuildWorkerSettings
"""
from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import Any
from urllib.parse import urlparse

from arq.connections import RedisSettings

from app.core.config import get_settings

logger = logging.getLogger(__name__)


async def build_sandbox_image(ctx: dict[str, Any], build_id: str) -> dict[str, Any]:
    """ARQ job: build a sandbox Docker image.

    Delegates to build_sync() in a thread to avoid blocking the event loop.
    """
    logger.info("Starting sandbox build job: %s", build_id)

    from app.services.sandbox_build_service import build_sync
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, partial(build_sync, build_id))

    logger.info("Sandbox build job %s finished: %s", build_id, result.get("status"))
    return result


async def startup(ctx: dict[str, Any]) -> None:
    """Recover orphaned builds on worker startup."""
    from app.services.sandbox_build_service import recover_orphaned_builds
    count = await recover_orphaned_builds()
    if count:
        logger.warning("Recovered %d orphaned sandbox build jobs", count)


class SandboxBuildWorkerSettings:
    """ARQ worker configuration for sandbox builds."""

    functions = [build_sandbox_image]
    on_startup = startup
    queue_name = "arq:sandbox_build"

    _parsed_url = urlparse(get_settings().redis_url)
    redis_settings = RedisSettings(
        host=_parsed_url.hostname or "127.0.0.1",
        port=_parsed_url.port or 6379,
    )

    max_jobs = 1
    job_timeout = 1800       # 30 minutes max
    health_check_interval = 30
    retry_jobs = False
