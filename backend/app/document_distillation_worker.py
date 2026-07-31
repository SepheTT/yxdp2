from __future__ import annotations

import asyncio
from typing import Any

from app.core.config import get_settings
from app.services.document_distillation_pipeline import (
    DOCUMENT_DISTILLATION_QUEUE,
    execute_pipeline_sync,
    load_state,
    resolve_run_dir,
    run_lock,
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
    # load_state -> identity compare -> claim (write parsing/running) must be
    # one atomic run_lock critical section: reading the identity outside the
    # lock a producer uses to commit a new attempt lets a stale read race a
    # concurrent commit either way (a superseded attempt claims after being
    # replaced, or the current attempt misreads a not-yet-committed identity
    # and wrongly declares itself stale). run_lock does not extend to the
    # pipeline itself; worker_attempt keeps guarding writes for its duration.
    with worker_attempt(job_id, int(attempt_no)):
        with run_lock(run_dir):
            state = load_state(run_dir)
            observed_job_id = str(state.get("job_id") or "")
            observed_attempt_no = int(state.get("attempt_no") or 0)
            if observed_job_id != job_id or observed_attempt_no != int(attempt_no):
                return {
                    "run_id": run_id,
                    "status": "stale_job_ignored",
                    "expected_job_id": job_id,
                    "expected_attempt_no": int(attempt_no),
                    "observed_job_id": observed_job_id,
                    "observed_attempt_no": observed_attempt_no,
                }
            write_state(run_dir, stage="parsing", status="running", progress_percent=max(2, int(state.get("progress_percent") or 0)))
        result = await asyncio.to_thread(execute_pipeline_sync, run_id)
        return result


class DocumentDistillationWorkerSettings:
    functions = [run_document_distillation_job]
    queue_name = DOCUMENT_DISTILLATION_QUEUE
    max_jobs = 1
    job_timeout = get_settings().document_distillation_worker_timeout_seconds
    redis_settings = get_arq_redis_settings()
