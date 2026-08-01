"""The single resolver for document-distillation queue/job ownership.

Two worktrees running the same code used to share one hard-coded queue name
(``arq:document_distillation``), so a stale worker from another checkout could
claim — and silently abandon — a job the canonical backend had just submitted.
Queue namespacing alone does not fix that: ARQ keys the job payload, the
in-progress marker, the result and the retry counter globally
(``arq:job:<job_id>`` etc., see ``arq.constants``), and ``Job.status()`` reads
``result -> in-progress -> the given queue ZSET``. Only a namespace that reaches
the *job id* isolates all of them, which is why one resolver owns queue name,
job id prefix and payload version together — producer, worker and liveness
probes must never assemble these strings themselves.

Deliberately I/O-free and free of ``app.*`` imports at module scope: config
validation imports it, so it cannot import config back.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

LEGACY_QUEUE_NAME = "arq:document_distillation"
QUEUE_NAME_PREFIX = "arq:document_distillation"
JOB_ID_PREFIX = "document-distillation"
QUEUE_IDENTITY_SCHEMA_VERSION = "document_distillation_queue/v1"
RUNTIME_ID_ENV_VAR = "DOCUMENT_DISTILLATION_RUNTIME_ID"

#: Historical three-positional-argument job payload.
LEGACY_PAYLOAD_VERSION = 1
#: Namespaced payload carrying the runtime id; only valid on a namespaced queue.
NAMESPACED_PAYLOAD_VERSION = 2

MODE_LEGACY = "legacy_unscoped"
MODE_NAMESPACED = "namespaced"
MODE_INVALID = "identity_invalid"

#: 80 bits of path-derived id in the local-dev case, lowercase so queue names,
#: job ids and Redis keys stay case-stable across shells and platforms.
RUNTIME_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")


class DocumentDistillationQueueIdentityError(ValueError):
    """An explicit runtime id that cannot be used. Never falls back silently."""

    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(message or code)
        self.code = code


def queue_name_for(runtime_id: str | None) -> str:
    return QUEUE_NAME_PREFIX if not runtime_id else f"{QUEUE_NAME_PREFIX}:{runtime_id}"


def job_id_prefix_for(runtime_id: str | None) -> str:
    return JOB_ID_PREFIX if not runtime_id else f"{JOB_ID_PREFIX}:{runtime_id}"


@dataclass(frozen=True)
class QueueIdentity:
    """Everything that decides which process may execute a run's job."""

    runtime_id: str | None
    queue_name: str
    job_id_prefix: str
    payload_version: int

    @property
    def namespaced(self) -> bool:
        return self.runtime_id is not None

    @property
    def mode(self) -> str:
        return MODE_NAMESPACED if self.namespaced else MODE_LEGACY

    def job_id(self, run_id: str, attempt_no: int) -> str:
        return f"{self.job_id_prefix}:{run_id}:{int(attempt_no)}"

    def state_block(self) -> dict[str, Any] | None:
        """The versioned ``queue_identity`` recorded on a run's persisted state.

        ``None`` in legacy mode on purpose: writing a placeholder would forge an
        identity for a run that genuinely has none, and the reader can no longer
        tell a real namespace from a fabricated one.
        """
        if not self.namespaced:
            return None
        return {
            "schema_version": QUEUE_IDENTITY_SCHEMA_VERSION,
            "runtime_id": self.runtime_id,
            "queue_name": self.queue_name,
        }

    def receipt(self) -> dict[str, Any]:
        """Non-sensitive provenance for logs, admin status and startup receipts."""
        return {
            "schema_version": QUEUE_IDENTITY_SCHEMA_VERSION,
            "mode": self.mode,
            "runtime_id": self.runtime_id,
            "queue_name": self.queue_name,
            "job_prefix": self.job_id_prefix,
            "payload_version": self.payload_version,
        }


LEGACY_IDENTITY = QueueIdentity(
    runtime_id=None,
    queue_name=LEGACY_QUEUE_NAME,
    job_id_prefix=JOB_ID_PREFIX,
    payload_version=LEGACY_PAYLOAD_VERSION,
)


def normalize_runtime_id(raw: str | None) -> str | None:
    """``None`` for unset/empty; the validated id otherwise. Never a fallback."""
    value = str(raw or "").strip()
    if not value:
        return None
    if not RUNTIME_ID_PATTERN.fullmatch(value):
        raise DocumentDistillationQueueIdentityError(
            "invalid_document_distillation_runtime_id",
            f"{RUNTIME_ID_ENV_VAR} must match {RUNTIME_ID_PATTERN.pattern}",
        )
    return value


def resolve_queue_identity(raw_runtime_id: str | None) -> QueueIdentity:
    """Resolve the queue identity from the raw environment value.

    Unset/empty keeps the pre-namespace deployment surface exactly: the original
    queue name, the original ``document-distillation:<run_id>:<attempt>`` job id
    and the historical three-argument payload.
    """
    runtime_id = normalize_runtime_id(raw_runtime_id)
    if runtime_id is None:
        return LEGACY_IDENTITY
    return QueueIdentity(
        runtime_id=runtime_id,
        queue_name=queue_name_for(runtime_id),
        job_id_prefix=job_id_prefix_for(runtime_id),
        payload_version=NAMESPACED_PAYLOAD_VERSION,
    )


def get_document_distillation_queue_identity() -> QueueIdentity:
    """The one accessor producer, worker and liveness probes must share."""
    from app.core.config import get_settings

    return resolve_queue_identity(get_settings().document_distillation_runtime_id)


@dataclass(frozen=True)
class ParsedJobId:
    runtime_id: str | None
    run_id: str
    attempt_no: int


def parse_job_id(job_id: str) -> ParsedJobId | None:
    """Structured job-id reader. Callers must never split this string themselves.

    Legacy ids have three segments, namespaced ids four; run ids cannot contain
    ``:`` (``resolve_run_dir`` enforces ``[A-Za-z0-9._-]+``), so the two shapes
    are unambiguous.
    """
    parts = str(job_id or "").split(":")
    if len(parts) == 3:
        prefix, run_id, attempt = parts
        runtime_id: str | None = None
    elif len(parts) == 4:
        prefix, runtime_id, run_id, attempt = parts
        if not RUNTIME_ID_PATTERN.fullmatch(runtime_id):
            return None
    else:
        return None
    if prefix != JOB_ID_PREFIX:
        return None
    if not _RUN_ID_PATTERN.fullmatch(run_id):
        return None
    if not attempt.isdigit():
        return None
    return ParsedJobId(runtime_id=runtime_id, run_id=run_id, attempt_no=int(attempt))


@dataclass(frozen=True)
class PersistedQueueIdentity:
    """What a run's persisted state proves about which namespace owns it."""

    kind: str
    runtime_id: str | None
    queue_name: str | None
    reason: str = ""

    @property
    def valid(self) -> bool:
        return self.kind in {MODE_NAMESPACED, MODE_LEGACY}


def classify_persisted_identity(state: dict[str, Any] | None) -> PersistedQueueIdentity:
    """Classify a persisted ``run_state`` as namespaced, legacy or invalid.

    A namespaced state must carry the *complete* nested identity and a job id in
    the matching namespace. A legacy state must have no identity block at all and
    either no job id or a legacy-format one. Every partial or conflicting mix
    fails closed as ``identity_invalid`` — a half-written namespace is exactly
    the case where guessing re-creates the cross-worktree bug.
    """
    state = state or {}
    job_id = str(state.get("job_id") or "")
    parsed = parse_job_id(job_id) if job_id else None
    block = state.get("queue_identity")

    if block in (None, {}, ""):
        if job_id and (parsed is None or parsed.runtime_id is not None):
            return PersistedQueueIdentity(
                MODE_INVALID, None, None, "job_id_not_legacy_format"
            )
        return PersistedQueueIdentity(MODE_LEGACY, None, LEGACY_QUEUE_NAME)

    if not isinstance(block, dict):
        return PersistedQueueIdentity(MODE_INVALID, None, None, "queue_identity_not_object")
    if str(block.get("schema_version") or "") != QUEUE_IDENTITY_SCHEMA_VERSION:
        return PersistedQueueIdentity(MODE_INVALID, None, None, "queue_identity_schema_unknown")
    runtime_id = str(block.get("runtime_id") or "")
    if not RUNTIME_ID_PATTERN.fullmatch(runtime_id):
        return PersistedQueueIdentity(MODE_INVALID, None, None, "queue_identity_runtime_invalid")
    queue_name = str(block.get("queue_name") or "")
    if queue_name != queue_name_for(runtime_id):
        return PersistedQueueIdentity(MODE_INVALID, None, None, "queue_identity_queue_mismatch")
    if job_id and (parsed is None or parsed.runtime_id != runtime_id):
        return PersistedQueueIdentity(MODE_INVALID, None, None, "job_id_namespace_mismatch")
    return PersistedQueueIdentity(MODE_NAMESPACED, runtime_id, queue_name)


def identity_matches(
    persisted: PersistedQueueIdentity, current: QueueIdentity
) -> bool:
    """Whether a process configured as ``current`` owns a ``persisted`` run."""
    if persisted.kind == MODE_NAMESPACED:
        return current.namespaced and persisted.runtime_id == current.runtime_id
    if persisted.kind == MODE_LEGACY:
        return not current.namespaced
    return False


def identity_mismatch_diagnostic(
    persisted: PersistedQueueIdentity,
    current: QueueIdentity,
    *,
    payload_runtime_id: str | None = None,
    payload_version: int | None = None,
) -> dict[str, Any]:
    """Redacted mismatch receipt: identity only, never document or path data."""
    return {
        "schema_version": QUEUE_IDENTITY_SCHEMA_VERSION,
        "expected_mode": current.mode,
        "expected_runtime_id": current.runtime_id,
        "expected_queue_name": current.queue_name,
        "observed_state_mode": persisted.kind,
        "observed_state_runtime_id": persisted.runtime_id,
        "observed_state_queue_name": persisted.queue_name,
        "observed_state_reason": persisted.reason,
        "observed_payload_runtime_id": payload_runtime_id,
        "observed_payload_version": payload_version,
    }
