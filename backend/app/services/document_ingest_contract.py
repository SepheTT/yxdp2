"""Frozen contract constants for canonical document ingest (Document IR convergence).

Single source of truth for the identifiers, stage names, status values, lease
parameters and hash formulas that the ingest request table, the parse-run fact
table, the projection builder and every version-aware reader must agree on.

Nothing here touches the database or the filesystem: it is deliberately
importable from tests, scripts and workers without a live deployment.
"""
from __future__ import annotations

import hashlib
import os
import secrets
from typing import Any

from app.services.document_distillation_scope import canonical_hash, canonical_json

# ── Builder / contract versions ──────────────────────────────────────
# These participate in parse_input_identity_hash. Bumping one of them makes
# every previously parsed document a different identity, so an `ensure` request
# re-parses instead of reusing a stale projection.
PARSER_CONTRACT_VERSION = "kb_parser/v1"
DOCUMENT_IR_SCHEMA_VERSION = "document_ir/v3"
RETRIEVAL_PROJECTION_SCHEMA_VERSION = "document_retrieval_projection/v2"

# ── Operation kinds (D2) ─────────────────────────────────────────────
OPERATION_ENSURE = "ensure"
OPERATION_REPARSE = "reparse"
OPERATION_PROJECTION_REPAIR = "projection_repair"
OPERATION_MIGRATION = "migration"
OPERATION_KINDS = frozenset(
    {OPERATION_ENSURE, OPERATION_REPARSE, OPERATION_PROJECTION_REPAIR, OPERATION_MIGRATION}
)

# ── Request status (D2) ──────────────────────────────────────────────
REQUEST_QUEUED = "queued"
REQUEST_RUNNING = "running"
REQUEST_SUCCESS = "success"
REQUEST_PARTIAL = "partial"
REQUEST_FAILED = "failed"
REQUEST_STATUSES = frozenset(
    {REQUEST_QUEUED, REQUEST_RUNNING, REQUEST_SUCCESS, REQUEST_PARTIAL, REQUEST_FAILED}
)
TERMINAL_REQUEST_STATUSES = frozenset({REQUEST_SUCCESS, REQUEST_PARTIAL, REQUEST_FAILED})

# ── Parse-run status (D2) ────────────────────────────────────────────
PARSE_RUN_STATUSES = frozenset({"queued", "running", "success", "partial", "failed"})
GRAPH_STATUSES = frozenset({"not_applicable", "pending", "verified", "failed"})

# ── Stage ledger (D2, frozen order) ──────────────────────────────────
STAGE_REQUEST_CREATED = "request_created"
STAGE_PARSER_COMPLETED = "parser_completed"
STAGE_IR_PERSISTED = "ir_persisted"
STAGE_LOCAL_PROJECTED = "local_projected"
STAGE_PG_STAGED = "pg_staged"
STAGE_QDRANT_STAGED = "qdrant_staged"
STAGE_GRAPH_STAGED = "graph_staged"
STAGE_VERIFIED = "verified"
STAGE_ACTIVATED = "activated"
STAGE_ORDER: tuple[str, ...] = (
    STAGE_REQUEST_CREATED,
    STAGE_PARSER_COMPLETED,
    STAGE_IR_PERSISTED,
    STAGE_LOCAL_PROJECTED,
    STAGE_PG_STAGED,
    STAGE_QDRANT_STAGED,
    STAGE_GRAPH_STAGED,
    STAGE_VERIFIED,
    STAGE_ACTIVATED,
)

# ── Failure codes ────────────────────────────────────────────────────
FAILURE_QUEUE_UNAVAILABLE = "queue_unavailable"
FAILURE_PARSE_FAILED = "parse_failed"
FAILURE_IR_FAILED = "ir_failed"
FAILURE_INDEX_FAILED = "index_failed"
FAILURE_EMPTY_PROJECTION = "empty_projection"
FAILURE_RECEIPT_MISMATCH = "receipt_mismatch"
FAILURE_LEASE_LOST = "lease_lost"
FAILURE_SOURCE_CHANGED = "source_changed"
FAILURE_POLICY_UNRESOLVED = "parse_policy_unresolved"
FAILURE_INGEST_IN_PROGRESS = "ingest_in_progress"

# ── Document availability (D8) ───────────────────────────────────────
AVAILABILITY_PROCESSING = "processing"
AVAILABILITY_READY = "ready"
AVAILABILITY_READY_WITH_WARNINGS = "ready_with_warnings"
AVAILABILITY_DEFERRED = "deferred"
AVAILABILITY_FAILED = "failed"
AVAILABILITY_STATES = frozenset(
    {
        AVAILABILITY_PROCESSING,
        AVAILABILITY_READY,
        AVAILABILITY_READY_WITH_WARNINGS,
        AVAILABILITY_DEFERRED,
        AVAILABILITY_FAILED,
    }
)

# `index_status` keeps its historical vocabulary. Only the paused contract adds
# a value, because every existing readiness consumer keys on 'success'.
INDEX_STATUS_DEFERRED = "ingest_deferred"

# Warning codes surfaced through kb_documents.ingest_warning_codes_json.
WARNING_OCR_NOT_AUTHORIZED = "ocr_not_authorized"
WARNING_TABLE_STRUCTURE_UNVERIFIED = "table_structure_unverified"
WARNING_GRAPH_FAILED = "graph_failed"
WARNING_LATEST_REQUEST_FAILED = "latest_request_failed"
WARNING_COVERAGE_DEGRADED = "coverage_degraded"
WARNING_FIGURE_STRUCTURE_UNVERIFIED = "figure_structure_unverified"

# ── Lease / fencing (D2) ─────────────────────────────────────────────
# KBWorkerSettings.job_timeout is 1800s; the lease must outlive one job so a
# still-running worker is never fenced by its own slowness.
WORKER_JOB_TIMEOUT_SECONDS = 1800
LEASE_TTL_SECONDS = WORKER_JOB_TIMEOUT_SECONDS + 300
LEASE_RENEW_INTERVAL_SECONDS = 60

# ── Feature flag (§8.1) ──────────────────────────────────────────────
MODE_PAUSED = "paused"
MODE_SHADOW = "shadow"
MODE_ACTIVE = "active"
INGEST_MODES = frozenset({MODE_PAUSED, MODE_SHADOW, MODE_ACTIVE})


def unified_ingest_mode() -> str:
    """Resolve DOCUMENT_IR_UNIFIED_INGEST_MODE, defaulting to shadow.

    The flag only gates *new request creation and activation*. Version-safe
    reads are permanent once the schema exists and are never gated here.
    """
    raw = str(os.getenv("DOCUMENT_IR_UNIFIED_INGEST_MODE", "") or "").strip().lower()
    if raw in INGEST_MODES:
        return raw
    try:
        from app.core.config import get_settings

        configured = str(getattr(get_settings(), "document_ir_unified_ingest_mode", "") or "").strip().lower()
    except Exception:  # pragma: no cover - config unavailable in some tooling contexts
        configured = ""
    return configured if configured in INGEST_MODES else MODE_SHADOW


# ── Identity / token formulas ────────────────────────────────────────


def new_request_id() -> str:
    return "dir_" + secrets.token_hex(16)


def new_parse_run_id() -> str:
    """A parse run is a *version*, never a content hash.

    D2 requires an explicit reparse to produce a new version even when the file
    and policy are byte-identical, so the ID must be random.
    """
    return "prun_" + secrets.token_hex(16)


def new_lease_owner_token() -> str:
    return "lease_" + secrets.token_hex(16)


def parse_input_identity_hash(
    *,
    source_file_sha256: str,
    effective_parse_strategy: str,
    parse_policy_snapshot: dict[str, Any] | None,
    parser_backend_version: str = PARSER_CONTRACT_VERSION,
    ir_schema_version: str = DOCUMENT_IR_SCHEMA_VERSION,
    projection_schema_version: str = RETRIEVAL_PROJECTION_SCHEMA_VERSION,
) -> str:
    """D2 identity: file bytes + resolved policy + every builder version."""
    return canonical_hash(
        {
            "source_file_sha256": str(source_file_sha256 or ""),
            "effective_parse_strategy": str(effective_parse_strategy or ""),
            "parse_policy_hash": canonical_hash(parse_policy_snapshot or {}),
            "parser_backend_version": str(parser_backend_version),
            "ir_schema_version": str(ir_schema_version),
            "projection_schema_version": str(projection_schema_version),
        }
    )


def projection_write_token(request_id: str, lease_epoch: int) -> str:
    """Every staged row/point/artifact generation carries this token (D2/D9)."""
    digest = hashlib.sha256(f"{request_id}|{int(lease_epoch)}".encode("utf-8")).hexdigest()[:32]
    return f"pwt_{digest}"


def stage_receipt(
    *,
    stage: str,
    request_id: str,
    lease_owner_token: str,
    lease_epoch: int,
    inputs: dict[str, Any] | None = None,
    outputs: dict[str, Any] | None = None,
    completed_at: str,
) -> dict[str, Any]:
    if stage not in STAGE_ORDER:
        raise ValueError(f"unknown_stage:{stage}")
    receipt = {
        "stage": stage,
        "request_id": str(request_id),
        "lease_owner_token": str(lease_owner_token),
        "lease_epoch": int(lease_epoch),
        "projection_write_token": projection_write_token(request_id, lease_epoch),
        "inputs": inputs or {},
        "outputs": outputs or {},
        "completed_at": str(completed_at),
    }
    receipt["receipt_hash"] = canonical_hash(
        {key: receipt[key] for key in ("stage", "request_id", "lease_epoch", "inputs", "outputs")}
    )
    return receipt


def receipt_matches(receipt: dict[str, Any] | None, *, inputs: dict[str, Any], outputs: dict[str, Any]) -> bool:
    """Re-verify a persisted receipt before skipping its stage on resume (D2)."""
    if not isinstance(receipt, dict):
        return False
    expected = canonical_hash(
        {
            "stage": receipt.get("stage"),
            "request_id": receipt.get("request_id"),
            "lease_epoch": int(receipt.get("lease_epoch") or 0),
            "inputs": inputs,
            "outputs": outputs,
        }
    )
    return str(receipt.get("receipt_hash") or "") == expected


__all__ = [name for name in dir() if not name.startswith("_")] + ["canonical_json"]
