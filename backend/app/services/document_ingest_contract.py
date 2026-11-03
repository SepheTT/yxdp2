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
import unicodedata
from dataclasses import dataclass
from typing import Any

from app.services.document_distillation_scope import canonical_hash, canonical_json

# ── Builder / contract versions ──────────────────────────────────────
# These participate in parse_input_identity_hash. Bumping one of them makes
# every previously parsed document a different identity, so an `ensure` request
# re-parses instead of reusing a stale projection.
PARSER_CONTRACT_VERSION = "kb_parser/v12"
# Full-page OCR now recognizes proven blank pages and isolates local table
# failures. Keep other strategies' identities stable; explicit old versions
# remain available when replaying an existing artifact's identity.
# v15 admits source-bound MinerU content independently of native PDF text;
# older versions retain their original page quarantine semantics on replay.
# v16 checks physical page content before and after IR conversion, with bounded
# page repair and durable failure receipts. It retains v15 source admission.
FULL_PAGE_PARSER_CONTRACT_VERSION = "kb_parser/v16"
DOCUMENT_IR_SCHEMA_VERSION = "document_ir/v3"
# Compatibility parse-input identity keeps the historical v2 projection
# constant. Canonical vNext uses the separate v3 constant below; do not point
# this alias at v3 or a projection-only change would silently alter parse facts.
RETRIEVAL_PROJECTION_SCHEMA_VERSION = "document_retrieval_projection/v2"
STRUCTURE_ANNOTATION_SCHEMA_VERSION = "document_structure_annotation/v2"
VNEXT_RETRIEVAL_PROJECTION_SCHEMA_VERSION = "document_retrieval_projection/v3"
STRUCTURE_RULESET_VERSION = "document_structure_rules/v16"
STRUCTURE_REPAIR_CONTRACT_VERSION = "document_structure_repair/v2"

# v3 chunk/analyzer policy is code-owned and immutable for this contract
# version.  Environment configuration must not silently change identity.
UNICODE_TOKENIZER_VERSION = "unicode_tokenizer/v1"
LEXICAL_ANALYZER_VERSION = "cjk_lexical_analyzer/v1"
CHILD_TOKEN_CAP = 384
OVERSIZED_SENTENCE_OVERLAP_TOKENS = 48
PARENT_TOKEN_CAP = 1800
UNNUMBERED_HEADING_POLICY = "semantic_group_or_flat_boundary/v5"

# ── Operation kinds (D2) ─────────────────────────────────────────────
OPERATION_ENSURE = "ensure"
OPERATION_REPARSE = "reparse"
OPERATION_PROJECTION_REPAIR = "projection_repair"
OPERATION_STRUCTURE_REPAIR = "structure_repair"
OPERATION_MIGRATION = "migration"
OPERATION_KINDS = frozenset(
    {
        OPERATION_ENSURE,
        OPERATION_REPARSE,
        OPERATION_PROJECTION_REPAIR,
        OPERATION_STRUCTURE_REPAIR,
        OPERATION_MIGRATION,
    }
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
STAGE_STRUCTURE_ANNOTATED = "structure_annotated"
STAGE_RETRIEVAL_PROJECTION_BUILT = "retrieval_projection_built"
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
    STAGE_STRUCTURE_ANNOTATED,
    STAGE_RETRIEVAL_PROJECTION_BUILT,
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
WARNING_TABLE_PAGES_EXCLUDED = "table_pages_excluded"
WARNING_TEXT_LAYER_UNMAPPABLE_OCR_UNVERIFIED = "text_layer_unmappable_ocr_unverified"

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


def structure_repair_parse_fact_identity_hash(
    *,
    base_parse_fact_identity_hash: str,
    repair_hash: str,
) -> str:
    return canonical_hash(
        {
            "base_parse_fact_identity_hash": str(base_parse_fact_identity_hash or ""),
            "repair_hash": str(repair_hash or ""),
            "repair_contract_version": STRUCTURE_REPAIR_CONTRACT_VERSION,
        }
    )


def new_structure_annotation_id() -> str:
    return "dsa_" + secrets.token_hex(16)


def new_retrieval_projection_id() -> str:
    return "drp_" + secrets.token_hex(16)


def new_lease_owner_token() -> str:
    return "lease_" + secrets.token_hex(16)


def parse_input_identity_hash(
    *,
    source_file_sha256: str,
    effective_parse_strategy: str,
    parse_policy_snapshot: dict[str, Any] | None,
    parser_backend_version: str | None = None,
    ir_schema_version: str = DOCUMENT_IR_SCHEMA_VERSION,
    projection_schema_version: str = RETRIEVAL_PROJECTION_SCHEMA_VERSION,
) -> str:
    """D2 identity: file bytes + resolved policy + every builder version."""
    if parser_backend_version is None:
        parser_backend_version = (
            FULL_PAGE_PARSER_CONTRACT_VERSION
            if effective_parse_strategy in {"mineru_table_first", "force_vlm_ocr"}
            else PARSER_CONTRACT_VERSION
        )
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


def parse_fact_identity_hash(
    *,
    source_file_sha256: str,
    effective_parse_strategy: str,
    parse_policy_snapshot: dict[str, Any] | None,
    parser_contract_version: str | None = None,
    ir_schema_version: str = DOCUMENT_IR_SCHEMA_VERSION,
) -> str:
    """Identity of immutable parse facts only (vNext D3).

    Projection, tokenizer, lexical and embedding versions deliberately do not
    participate.  Rebuilding a derived projection must not force a PDF parse.
    """
    if parser_contract_version is None:
        parser_contract_version = (
            FULL_PAGE_PARSER_CONTRACT_VERSION
            if effective_parse_strategy in {"mineru_table_first", "force_vlm_ocr"}
            else PARSER_CONTRACT_VERSION
        )
    return canonical_hash(
        {
            "source_file_sha256": str(source_file_sha256 or ""),
            "effective_parse_strategy": str(effective_parse_strategy or ""),
            "parse_policy_hash": canonical_hash(parse_policy_snapshot or {}),
            "parser_contract_version": str(parser_contract_version),
            "ir_schema_version": str(ir_schema_version),
        }
    )


def structure_annotation_identity_hash(
    *,
    document_ir_hash: str,
    ruleset_version: str = STRUCTURE_RULESET_VERSION,
    annotation_schema_version: str = STRUCTURE_ANNOTATION_SCHEMA_VERSION,
) -> str:
    """Identity for the rebuildable structure annotation layer."""
    if not str(document_ir_hash or "").strip():
        raise ValueError("document_ir_hash_required")
    return canonical_hash(
        {
            "document_ir_hash": str(document_ir_hash),
            "schema_version": str(annotation_schema_version),
            "ruleset_version": str(ruleset_version),
        }
    )


def embedding_identity(
    *, model: str | None, revision: str | None, dimension: int | None
) -> dict[str, Any]:
    """Return a complete embedding identity or fail closed.

    A model alias by itself is not reproducible.  v3 projections therefore
    refuse to build when model, immutable revision, or positive dimension is
    absent.
    """
    model_value = str(model or "").strip()
    revision_value = str(revision or "").strip()
    try:
        dimension_value = int(dimension) if dimension is not None else 0
    except (TypeError, ValueError):
        dimension_value = 0
    if not model_value or not revision_value or dimension_value <= 0:
        raise ValueError("embedding_identity_incomplete")
    return {
        "model": model_value,
        "revision": revision_value,
        "dimension": dimension_value,
    }


def retrieval_projection_identity_hash(
    *,
    document_ir_hash: str,
    annotation_hash: str,
    embedding_model: str | None,
    embedding_revision: str | None,
    embedding_dimension: int | None,
    projection_schema_version: str = VNEXT_RETRIEVAL_PROJECTION_SCHEMA_VERSION,
    tokenizer_version: str = UNICODE_TOKENIZER_VERSION,
    lexical_analyzer_version: str = LEXICAL_ANALYZER_VERSION,
    child_max_tokens: int = CHILD_TOKEN_CAP,
    token_overlap: int = OVERSIZED_SENTENCE_OVERLAP_TOKENS,
    parent_max_tokens: int = PARENT_TOKEN_CAP,
    sentence_boundary_policy: str = "unicode_sentence_then_oversized_token_window/v1",
) -> str:
    """Identity for one v3 retrieval projection (D3 and frozen Gate 0 policy)."""
    if not str(document_ir_hash or "").strip():
        raise ValueError("document_ir_hash_required")
    if not str(annotation_hash or "").strip():
        raise ValueError("annotation_hash_required")
    embedding = embedding_identity(
        model=embedding_model,
        revision=embedding_revision,
        dimension=embedding_dimension,
    )
    return canonical_hash(
        {
            "document_ir_hash": str(document_ir_hash),
            "annotation_hash": str(annotation_hash),
            "schema_version": str(projection_schema_version),
            "chunk_policy": {
                "tokenizer_version": str(tokenizer_version),
                "child_max_tokens": int(child_max_tokens),
                "token_overlap": int(token_overlap),
                "parent_max_tokens": int(parent_max_tokens),
                "sentence_boundary_policy": str(sentence_boundary_policy),
            },
            "lexical_analyzer_version": str(lexical_analyzer_version),
            "embedding_identity": embedding,
        }
    )


def incremental_request_identity_fields(
    *,
    source_file_sha256: str,
    effective_parse_strategy: str,
    parse_policy_snapshot: dict[str, Any] | None,
    document_ir_hash: str | None = None,
    annotation_hash: str | None = None,
    embedding_model: str | None = None,
    embedding_revision: str | None = None,
    embedding_dimension: int | None = None,
    ruleset_version: str = STRUCTURE_RULESET_VERSION,
) -> dict[str, str | None]:
    """Compute the request's three identities as their inputs become durable.

    Parse identity is always available at request resolution.  Annotation is
    available only after exact IR exists; projection is available only after a
    verified annotation hash exists.  Missing embedding identity fails closed
    precisely when projection identity is requested.
    """
    parse_identity = parse_fact_identity_hash(
        source_file_sha256=source_file_sha256,
        effective_parse_strategy=effective_parse_strategy,
        parse_policy_snapshot=parse_policy_snapshot,
    )
    annotation_identity = None
    projection_identity = None
    if document_ir_hash:
        annotation_identity = structure_annotation_identity_hash(
            document_ir_hash=document_ir_hash,
            ruleset_version=ruleset_version,
        )
    if annotation_hash:
        if not document_ir_hash:
            raise ValueError("document_ir_hash_required")
        projection_identity = retrieval_projection_identity_hash(
            document_ir_hash=document_ir_hash,
            annotation_hash=annotation_hash,
            embedding_model=embedding_model,
            embedding_revision=embedding_revision,
            embedding_dimension=embedding_dimension,
        )
    return {
        "requested_parse_fact_identity_hash": parse_identity,
        "requested_annotation_identity_hash": annotation_identity,
        "requested_projection_identity_hash": projection_identity,
    }


# Concise alias for callers that treat the result as the request identity.
incremental_request_identity = incremental_request_identity_fields


@dataclass(frozen=True)
class UnicodeToken:
    text: str
    char_start: int
    char_end: int


def _is_cjk_code_point(char: str) -> bool:
    value = ord(char)
    return (
        0x3400 <= value <= 0x4DBF
        or 0x4E00 <= value <= 0x9FFF
        or 0xF900 <= value <= 0xFAFF
        or 0x3040 <= value <= 0x30FF
        or 0xAC00 <= value <= 0xD7AF
        or 0x20000 <= value <= 0x2FA1F
    )


def unicode_tokenize(text: str | None) -> tuple[UnicodeToken, ...]:
    """Project-owned ``unicode_tokenizer/v1`` with exact source offsets.

    CJK code points are individual tokens, adjacent non-CJK letters/digits are
    one token, and every other non-whitespace code point is one token.  No
    normalization is performed here because it would invalidate source offsets.
    """
    source = str(text or "")
    result: list[UnicodeToken] = []
    index = 0
    while index < len(source):
        char = source[index]
        if char.isspace():
            index += 1
            continue
        if _is_cjk_code_point(char):
            result.append(UnicodeToken(char, index, index + 1))
            index += 1
            continue
        if char.isalnum():
            end = index + 1
            while end < len(source):
                candidate = source[end]
                if _is_cjk_code_point(candidate):
                    break
                if candidate.isalnum() or unicodedata.category(candidate).startswith("M"):
                    end += 1
                    continue
                break
            result.append(UnicodeToken(source[index:end], index, end))
            index = end
            continue
        result.append(UnicodeToken(char, index, index + 1))
        index += 1
    return tuple(result)


# Explicit versioned name for audit-friendly imports.
unicode_tokenizer_v1 = unicode_tokenize


def analyze_search_text(text: str | None) -> str:
    """Pure ``cjk_lexical_analyzer/v1`` output for PG simple dictionaries.

    It emits normalized alphanumeric terms plus CJK unigrams and contiguous
    bigrams.  Punctuation remains represented by the tokenizer contract but is
    intentionally not emitted into the lexical index.
    """
    tokens = unicode_tokenize(text)
    analyzed: list[str] = []
    previous_cjk: UnicodeToken | None = None
    for token in tokens:
        is_cjk = len(token.text) == 1 and _is_cjk_code_point(token.text)
        if is_cjk:
            normalized = unicodedata.normalize("NFKC", token.text).casefold()
            analyzed.append(normalized)
            if previous_cjk is not None and previous_cjk.char_end == token.char_start:
                analyzed.append(
                    unicodedata.normalize(
                        "NFKC", previous_cjk.text + token.text
                    ).casefold()
                )
            previous_cjk = token
            continue
        previous_cjk = None
        if any(char.isalnum() for char in token.text):
            normalized = unicodedata.normalize("NFKC", token.text).casefold()
            if normalized:
                analyzed.append(normalized)
    return " ".join(analyzed)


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


class ReceiptReplayError(ValueError):
    """A persisted stage ledger cannot prove the claimed durable write."""

    def __init__(self, code: str, stage: str | None = None):
        self.code = str(code)
        self.stage = str(stage) if stage is not None else None
        suffix = f":{self.stage}" if self.stage else ""
        super().__init__(f"{self.code}{suffix}")


def vnext_stage_identity_inputs(
    *,
    parse_fact_identity_hash: str,
    annotation_identity_hash: str | None = None,
    projection_identity_hash: str | None = None,
) -> dict[str, str]:
    """Build the exact identity fragment persisted in vNext receipts."""
    parse_identity = str(parse_fact_identity_hash or "").strip()
    if not parse_identity:
        raise ValueError("parse_fact_identity_required")
    result = {"parse_fact_identity_hash": parse_identity}
    if annotation_identity_hash is not None:
        annotation_identity = str(annotation_identity_hash or "").strip()
        if not annotation_identity:
            raise ValueError("annotation_identity_required")
        result["annotation_identity_hash"] = annotation_identity
    if projection_identity_hash is not None:
        projection_identity = str(projection_identity_hash or "").strip()
        if not projection_identity:
            raise ValueError("projection_identity_required")
        if "annotation_identity_hash" not in result:
            raise ValueError("annotation_identity_required")
        result["projection_identity_hash"] = projection_identity
    return result


def replay_stage_receipt(
    receipt: dict[str, Any] | None,
    *,
    stage: str,
    request_id: str,
    lease_epoch: int,
    inputs: dict[str, Any],
    outputs: dict[str, Any],
    lease_owner_token: str | None = None,
) -> dict[str, Any]:
    """Strictly replay one receipt against exact request/lease/artifact facts."""
    if not isinstance(receipt, dict):
        raise ReceiptReplayError("projection_receipt_missing", stage)
    if stage not in STAGE_ORDER:
        raise ReceiptReplayError("unknown_stage", stage)
    if str(receipt.get("stage") or "") != stage:
        raise ReceiptReplayError("projection_receipt_stage_mismatch", stage)
    if str(receipt.get("request_id") or "") != str(request_id):
        raise ReceiptReplayError("projection_receipt_request_mismatch", stage)
    stored_epoch = receipt.get("lease_epoch")
    normalized_stored_epoch = int(stored_epoch) if stored_epoch is not None else -1
    if normalized_stored_epoch != int(lease_epoch):
        raise ReceiptReplayError("projection_receipt_epoch_mismatch", stage)
    if lease_owner_token is not None and str(receipt.get("lease_owner_token") or "") != str(
        lease_owner_token
    ):
        raise ReceiptReplayError("projection_receipt_owner_mismatch", stage)
    expected_write_token = projection_write_token(request_id, lease_epoch)
    if str(receipt.get("projection_write_token") or "") != expected_write_token:
        raise ReceiptReplayError("projection_receipt_write_token_mismatch", stage)
    if not receipt_matches(receipt, inputs=inputs, outputs=outputs):
        raise ReceiptReplayError("projection_receipt_mismatch", stage)
    return dict(receipt)


def replay_stage_ledger(
    receipts: dict[str, Any] | None,
    *,
    request_id: str,
    lease_epoch: int | None,
    expected: dict[str, tuple[dict[str, Any], dict[str, Any]]],
    lease_owner_token: str | None = None,
) -> tuple[dict[str, Any], ...]:
    """Replay a linear subset of the stage ledger in frozen stage order."""
    stored = receipts if isinstance(receipts, dict) else {}
    unknown = set(stored).difference(STAGE_ORDER)
    if unknown:
        raise ReceiptReplayError("unknown_stage", sorted(unknown)[0])
    expected_unknown = set(expected).difference(STAGE_ORDER)
    if expected_unknown:
        raise ReceiptReplayError("unknown_stage", sorted(expected_unknown)[0])

    result: list[dict[str, Any]] = []
    for stage in STAGE_ORDER:
        if stage not in expected:
            continue
        inputs, outputs = expected[stage]
        receipt = stored.get(stage)
        receipt_epoch = (
            int(lease_epoch)
            if lease_epoch is not None
            else int((receipt or {}).get("lease_epoch") or 0)
        )
        result.append(
            replay_stage_receipt(
                receipt,
                stage=stage,
                request_id=request_id,
                lease_epoch=receipt_epoch,
                inputs=inputs,
                outputs=outputs,
                lease_owner_token=(lease_owner_token if lease_epoch is not None else None),
            )
        )
    return tuple(result)


__all__ = [name for name in dir() if not name.startswith("_")] + ["canonical_json"]
