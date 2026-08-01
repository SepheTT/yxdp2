from __future__ import annotations

import asyncio
from typing import Any

from app.core.config import get_settings
from app.services.document_distillation_pipeline import (
    current_queue_identity,
    execute_pipeline_sync,
    load_state,
    resolve_run_dir,
    run_lock,
    worker_attempt,
    write_state,
)
from app.services.document_distillation_process_identity import (
    write_worker_process_identity_receipt,
)
from app.services.document_distillation_queue_identity import (
    LEGACY_PAYLOAD_VERSION,
    NAMESPACED_PAYLOAD_VERSION,
    QueueIdentity,
    classify_persisted_identity,
    identity_matches,
    identity_mismatch_diagnostic,
)
from app.services.sandbox_arq_utils import get_arq_redis_settings

#: Fixed result status for "this worker refused the job on identity grounds".
#: Callers must read it as "the pipeline did not run", never as a success.
QUEUE_IDENTITY_MISMATCH_STATUS = "queue_identity_mismatch"


def _payload_identity_verdict(
    identity: QueueIdentity, runtime_id: str | None, payload_version: int
) -> str:
    """Is this payload addressed to *this* worker?

    A legacy three-argument payload is only legitimate on the legacy queue, and a
    v2 payload only on the matching namespace. Anything else is refused rather
    than executed: a payload that reached the wrong worker is exactly the
    cross-worktree hand-off this namespace exists to make impossible.
    """
    if payload_version == LEGACY_PAYLOAD_VERSION:
        if runtime_id is not None:
            return "legacy_payload_carries_runtime_id"
        return "" if not identity.namespaced else "legacy_payload_on_namespaced_worker"
    if payload_version == NAMESPACED_PAYLOAD_VERSION:
        if not identity.namespaced:
            return "namespaced_payload_on_legacy_worker"
        if runtime_id != identity.runtime_id:
            return "payload_runtime_id_mismatch"
        return ""
    return "payload_version_unsupported"


async def run_document_distillation_job(
    ctx: dict[str, Any],
    run_id: str,
    attempt_no: int,
    job_id: str,
    *,
    runtime_id: str | None = None,
    payload_version: int = LEGACY_PAYLOAD_VERSION,
) -> dict[str, Any]:
    """Claim and execute one attempt, or refuse without touching the run.

    ``runtime_id``/``payload_version`` are keyword-only with legacy defaults so a
    historical three-positional-argument job still deserializes into this
    signature; a v1 payload is then handled exactly as before, but only on a
    legacy worker.
    """
    del ctx
    identity = current_queue_identity()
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
            persisted = classify_persisted_identity(state)
            payload_reason = _payload_identity_verdict(identity, runtime_id, payload_version)
            if payload_reason or not identity_matches(persisted, identity):
                # Fail closed: no pipeline, no state write, no attempt change.
                # The diagnostic carries identity only — never document text,
                # source paths, tokens or environment.
                return {
                    "run_id": run_id,
                    "status": QUEUE_IDENTITY_MISMATCH_STATUS,
                    "reason": payload_reason or persisted.reason or "state_identity_mismatch",
                    "queue_identity": identity_mismatch_diagnostic(
                        persisted,
                        identity,
                        payload_runtime_id=runtime_id,
                        payload_version=payload_version,
                    ),
                }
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


async def _record_worker_identity(ctx: dict[str, Any]) -> None:
    """Write this worker process's live identity receipt.

    Runs on worker startup rather than at import time so merely importing
    ``DocumentDistillationWorkerSettings`` (tests, tooling) never overwrites the
    receipt a real running worker owns. The values come from the class attributes
    that were actually resolved at import time, not from what a start script
    intended.
    """
    del ctx
    try:
        write_worker_process_identity_receipt(
            queue_name=DocumentDistillationWorkerSettings.queue_name,
            identity=_WORKER_QUEUE_IDENTITY,
        )
    except Exception:  # noqa: BLE001 - a receipt must never stop the worker
        pass


# Resolved once, at import time, so the class attributes below and the receipt
# describe the same identity the ARQ worker actually listens on.
_WORKER_QUEUE_IDENTITY = current_queue_identity()


class DocumentDistillationWorkerSettings:
    functions = [run_document_distillation_job]
    queue_name = _WORKER_QUEUE_IDENTITY.queue_name
    max_jobs = 1
    job_timeout = get_settings().document_distillation_worker_timeout_seconds
    redis_settings = get_arq_redis_settings()
    on_startup = _record_worker_identity
