from __future__ import annotations

import asyncio
from typing import Any

from app.core.config import get_settings
from app.services.document_distillation_pipeline import (
    DOCUMENT_DISTILLATION_QUEUE,
    execute_pipeline_sync,
    load_state,
    resolve_run_dir,
    worker_attempt,
    write_state,
)
from app.services.sandbox_arq_utils import get_arq_redis_settings


async def run_document_distillation_job(
    ctx: dict[str, Any],
    run_id: str,
    attempt_no: int,
    job_id: str,
) -> dict[str, Any]:
    del ctx
    run_dir = resolve_run_dir(run_id)
    state = load_state(run_dir)
    if str(state.get("job_id") or "") != job_id or int(state.get("attempt_no") or 0) != int(attempt_no):
        return {"run_id": run_id, "status": "stale_job_ignored"}
    with worker_attempt(job_id, int(attempt_no)):
        write_state(run_dir, stage="parsing", status="running", progress_percent=max(2, int(state.get("progress_percent") or 0)))
        result = await asyncio.to_thread(execute_pipeline_sync, run_id)
        write_state(run_dir, stage="awaiting_human_review", status="waiting", progress_percent=70)
        return result


class DocumentDistillationWorkerSettings:
    functions = [run_document_distillation_job]
    queue_name = DOCUMENT_DISTILLATION_QUEUE
    max_jobs = 1
    job_timeout = get_settings().document_distillation_worker_timeout_seconds
    redis_settings = get_arq_redis_settings()
