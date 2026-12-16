from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator

from app.core.config import get_settings
from app.core.database import fetch_all, fetch_one, get_conn
from app.core.forbidden_models import is_forbidden_model
from app.core.storage import require_local_path
from app.llm.registry_runtime import (
    ChatCompletionReceipt,
    ChatCompletionTarget,
    post_chat_completion_to_target_with_receipt,
    resolve_chat_completion_target,
)
from app.services import document_distillation_ir_service as ir_engine
from app.services import document_distillation_scope as scope_engine
from app.services import document_parse_orchestrator_service as parse_orchestrator
from app.services import document_source_coverage_service as source_coverage_engine
from app.services import document_source_retrieval_service as source_retrieval_engine
from app.services import document_table_knowledge_schema as table_knowledge_schema
from app.services.document_ocr_quality import EXCLUDED_PAGES
from app.services import document_distillation_workbench as workbench
from app.services.document_distillation_queue_identity import (
    LEGACY_QUEUE_NAME,
    MODE_LEGACY,
    QueueIdentity,
    classify_persisted_identity,
    get_document_distillation_queue_identity,
    identity_matches,
)
from app.services.llm_registry_service import get_config_version


ROOT = Path(__file__).resolve().parents[3]
WORKBENCH_ROOT = ROOT / "storage" / "document-distillation-workbench"
ALLOWED_SUFFIXES = {".pdf", ".docx", ".md", ".txt"}
ALLOWED_CLEARANCE = {"cleared", "local_only", "blocked"}
ACTIVE_STAGES = {"queued", "parsing", "ingestion_gate", "unitizing", "distilling", "reviewer_suggestion", "validating"}
TERMINAL_STAGES = {"blocked", "failed", "completed"}
PIPELINE_SCHEMA_VERSION = "document_distillation_pipeline/v3c"
ARTIFACT_MODE = "multi_unit_v1"
SCOPE_ARTIFACT_MODE = scope_engine.SCOPE_ARTIFACT_MODE
SUPPORTED_ARTIFACT_MODES = {ARTIFACT_MODE, SCOPE_ARTIFACT_MODE}
PROMPT_VERSION = "document_distillation_extract/v3c.3"
SCOPE_PROMPT_VERSION = "document_distillation_extract/scope-driven-v1.4"
REVIEW_PROMPT_VERSION = "document_distillation_review/v3c"
DOCUMENT_DISTILLATION_EXTRACT_TASK = "document_distillation_extract"
#: Kept only as the *historical* queue name, for legacy liveness probes and
#: rollback checks. Business paths must ask the resolver, never this constant:
#: hard-coding it is what let two worktrees share one queue.
DOCUMENT_DISTILLATION_LEGACY_QUEUE = LEGACY_QUEUE_NAME
#: Stage recorded when ARQ could neither confirm nor deny that a job exists.
#: Distinct from ``orphaned_job`` on purpose: the exact job id must be re-checked
#: before anything increments the attempt, or a live job gets a rival.
ENQUEUE_UNKNOWN_STAGE = "enqueue_unknown"
#: Worker results that prove the pipeline did *not* run for this attempt.
NON_EXECUTION_RESULT_STATUSES = {"stale_job_ignored", "queue_identity_mismatch"}
SCOPE_ITEMS_PER_CALL = 3
MAX_TABLE_SCOPE_CALLS = 12
MAX_SCOPE_VALIDATION_REPAIR_CALLS = 3
_ACTIVE_JOB: contextvars.ContextVar[tuple[str, int] | None] = contextvars.ContextVar("document_distillation_active_job", default=None)


class DocumentDistillationError(RuntimeError):
    def __init__(self, code: str, message: str | None = None, *, retryable: bool = False) -> None:
        super().__init__(message or code)
        self.code = code
        self.retryable = retryable


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_uri(value: bytes | str) -> str:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def canonical_hash(value: Any) -> str:
    return sha256_uri(canonical_json(value))


def resolve_run_dir(run_id: str) -> Path:
    normalized = str(run_id or "").strip()
    if not normalized or not re.fullmatch(r"[A-Za-z0-9._-]+", normalized) or normalized in {".", ".."}:
        raise DocumentDistillationError("invalid_run_id")
    root = WORKBENCH_ROOT.resolve()
    candidate = (WORKBENCH_ROOT / normalized).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise DocumentDistillationError("run_path_forbidden") from exc
    return candidate


def _atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _atomic_write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temp.write_text(value, encoding="utf-8")
    os.replace(temp, path)


@contextlib.contextmanager
def run_lock(run_dir: Path, *, blocking: bool = True) -> Iterator[None]:
    run_dir.mkdir(parents=True, exist_ok=True)
    handle = (run_dir / "run.lock").open("a+")
    try:
        flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(handle.fileno(), flags)
        except BlockingIOError as exc:
            raise DocumentDistillationError("run_locked", retryable=True) from exc
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def load_manifest(run_dir: Path) -> dict[str, Any]:
    path = run_dir / "source_manifest.json"
    if not path.exists():
        raise DocumentDistillationError("source_manifest_missing")
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("artifact_mode") not in SUPPORTED_ARTIFACT_MODES:
        raise DocumentDistillationError("artifact_mode_unsupported")
    return value


def load_state(run_dir: Path) -> dict[str, Any]:
    path = run_dir / "run_state.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def write_state(run_dir: Path, **changes: Any) -> dict[str, Any]:
    current = load_state(run_dir)
    expected_job = _ACTIVE_JOB.get()
    if expected_job is not None and current:
        job_id, attempt_no = expected_job
        if str(current.get("job_id") or "") != job_id or int(current.get("attempt_no") or 0) != attempt_no:
            raise DocumentDistillationError("worker_attempt_stale")
    now = utc_now()
    state = {
        "schema_version": PIPELINE_SCHEMA_VERSION,
        "run_id": run_dir.name,
        "job_id": "",
        "attempt_no": 1,
        "stage": "prepared",
        "status": "prepared",
        "completed_units": 0,
        "total_units": 0,
        "progress_percent": 0,
        "stage_input_hash": "",
        "stage_output_hash": "",
        "error_code": "",
        "retryable": False,
        "created_at": now,
        **current,
        **changes,
        "updated_at": now,
    }
    _atomic_write_json(run_dir / "run_state.json", state)
    return state


def create_run_manifest(
    run_dir: Path,
    *,
    file_row: dict[str, Any],
    source_title: str,
    source_doc_type: str,
    source_authority: str,
    source_clearance: str,
    phi_attestation: bool,
    parse_strategy: str,
    ocr_transmission_authorized: bool,
    model_transmission_authorized: bool,
    model_id: str,
    reviewer_model_id: str = "",
    review_mode: str = "human_only",
    created_by: str,
    run_kind: str = "legacy_full",
) -> dict[str, Any]:
    clearance = str(source_clearance or "").strip()
    if clearance not in ALLOWED_CLEARANCE:
        raise DocumentDistillationError("source_clearance_invalid")
    if clearance == "blocked":
        raise DocumentDistillationError("source_clearance_blocked")
    if phi_attestation:
        raise DocumentDistillationError("phi_input_forbidden")
    original_name = str(file_row.get("original_name") or "")
    suffix = Path(original_name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise DocumentDistillationError("source_type_unsupported")
    if suffix != ".pdf" and parse_strategy not in {"fast", "native"}:
        parse_strategy = "fast"
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": PIPELINE_SCHEMA_VERSION,
        "artifact_mode": SCOPE_ARTIFACT_MODE,
        "run_id": run_dir.name,
        "run_kind": run_kind if run_kind in {"legacy_full", "source_ingest", "targeted_derivation"} else "legacy_full",
        "source_id": f"document:{file_row['file_id']}",
        "source_file_id": str(file_row["file_id"]),
        "source_file_sha256": str(file_row.get("file_sha256") or ""),
        "source_original_name": original_name,
        "source_title": source_title.strip() or original_name,
        "source_doc_type": source_doc_type.strip() or "other",
        "source_authority": source_authority.strip() or "unknown",
        "source_clearance": clearance,
        "phi_attestation": False,
        "parse_strategy": parse_strategy,
        "ocr_transmission_authorized": bool(ocr_transmission_authorized),
        "model_transmission_authorized": bool(model_transmission_authorized),
        "model_id": str(model_id or "").strip(),
        "reviewer_model_id": str(reviewer_model_id or "").strip(),
        "review_mode": review_mode if review_mode in {"human_only", "second_model_suggestion"} else "human_only",
        "prompt_version": SCOPE_PROMPT_VERSION,
        "review_prompt_version": REVIEW_PROMPT_VERSION,
        "commit_policy": "local_only" if clearance == "local_only" else "redacted_summary_only",
        "created_by": created_by,
        "created_at": utc_now(),
    }
    _atomic_write_json(run_dir / "source_manifest.json", manifest)
    write_state(run_dir, stage="prepared", status="prepared")
    return manifest


def bind_document_governance(
    run_dir: Path,
    *,
    document_id: str,
    logical_source_key: str,
    parent_version_id: str | None = None,
    remediation_case_id: str | None = None,
) -> dict[str, Any]:
    """Bind an existing run to its document without changing source semantics."""
    with run_lock(run_dir):
        manifest = load_manifest(run_dir)
        existing = manifest.get("document_governance")
        binding = {
            "document_id": str(document_id),
            "logical_source_key": str(logical_source_key),
            "parent_version_id": str(parent_version_id or ""),
            "remediation_case_id": str(remediation_case_id or ""),
        }
        if isinstance(existing, dict):
            for key in ("document_id", "logical_source_key"):
                current = str(existing.get(key) or "")
                if current and current != binding[key]:
                    raise DocumentDistillationError("document_governance_binding_conflict")
        manifest["document_governance"] = binding
        manifest["document_id"] = binding["document_id"]
        _atomic_write_json(run_dir / "source_manifest.json", manifest)
        return binding


def _source_file_row(manifest: dict[str, Any]) -> dict[str, Any]:
    with get_conn() as conn:
        row = fetch_one(
            conn,
            "SELECT file_id, original_name, stored_path, storage_backend, storage_key, storage_status, file_sha256, file_size_bytes FROM files WHERE file_id = %s",
            (manifest["source_file_id"],),
        )
        conn.rollback()
    if not row:
        raise DocumentDistillationError("source_file_not_found")
    if str(row.get("file_sha256") or "") != str(manifest.get("source_file_sha256") or ""):
        raise DocumentDistillationError("source_file_hash_mismatch")
    return row


def _parse_source(manifest: dict[str, Any]):
    row = _source_file_row(manifest)
    source_path = require_local_path(row)
    try:
        plan = parse_orchestrator.build_parse_plan(
            source_path=source_path,
            requested_strategy=str(manifest.get("parse_strategy") or "fast"),
            ocr_transmission_authorized=bool(manifest.get("ocr_transmission_authorized")),
        )
        return parse_orchestrator.execute_parse_plan(
            source_path=source_path,
            plan=plan,
            trace_context={"source_kind": "document_distillation", "run_id": manifest["run_id"]},
        )
    except parse_orchestrator.DocumentParseOrchestratorError as exc:
        raise DocumentDistillationError(str(exc)) from exc


def _normalized_page_text(value: str) -> str:
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _looks_table_like(text: str) -> bool:
    lines = [line for line in text.splitlines() if line.strip()]
    tab_rows = sum(1 for line in lines if line.count("\t") >= 2)
    pipe_rows = sum(1 for line in lines if line.count("|") >= 3)
    return tab_rows >= 2 or pipe_rows >= 2


def build_source_packet(manifest: dict[str, Any], parsed: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    if str(parsed.parse_status or "").startswith("failed") or not parsed.pages:
        raise DocumentDistillationError("parse_failed")
    metadata = parsed.metadata if isinstance(getattr(parsed, "metadata", None), dict) else {}
    page_semantics = str(metadata.get("page_semantics") or "physical_page")
    native_packet = metadata.get("native_document_packet") if isinstance(metadata.get("native_document_packet"), dict) else None
    blocks: list[dict[str, Any]] = []
    reconstructed: dict[int, str] = {}
    for page in parsed.pages:
        page_no = int(page.get("page_no") or 0)
        text = _normalized_page_text(page.get("text") or "")
        if page_no <= 0 or not text:
            continue
        # Paragraph-like boundaries are heuristic separators in flat parser text,
        # not parser-proven document structure. Keep delimiters so reconstruction
        # remains byte-for-byte deterministic after normalization.
        slices = [match.group(0) for match in re.finditer(r".+?(?:\n{2,}|$)", text, flags=re.DOTALL) if match.group(0)] or [text]
        expanded: list[str] = []
        for segment in slices:
            if len(segment) > 20000 and not _looks_table_like(segment):
                expanded.extend(segment[i : i + 18000] for i in range(0, len(segment), 18000))
            else:
                expanded.append(segment)
        slices = expanded
        reconstructed[page_no] = "".join(slices)
        for index, segment in enumerate(slices, start=1):
            block_kind = "table_like_text_candidate" if _looks_table_like(segment) else "text_segment"
            block_hash = sha256_uri(segment)
            block_id = "block_" + hashlib.sha256(f"{manifest['source_file_sha256']}|{page_no}|{index}|{block_hash}".encode()).hexdigest()[:24]
            blocks.append(
                {
                    "block_id": block_id,
                    "source_doc_id": manifest["source_id"],
                    "source_title": manifest["source_title"],
                    "page_no": page_no,
                    "page_semantics": page_semantics,
                    "paragraph_id": f"page_{page_no}_segment_{index}",
                    "locator": f"page:{page_no};segment:{index}",
                    "block_kind": block_kind,
                    "segmentation_method": "flat_page_text_paragraph_boundary" if len(slices) > 1 else "flat_page_text",
                    "structure_confidence": "heuristic" if block_kind == "table_like_text_candidate" else "flat_text",
                    "text": segment,
                    "block_hash": block_hash,
                }
            )
    if not blocks:
        raise DocumentDistillationError("source_packet_empty")
    pages = {
        int(page.get("page_no") or 0): _normalized_page_text(page.get("text") or "")
        for page in parsed.pages
        if int(page.get("page_no") or 0) > 0
    }
    # A text-layer PDF may legitimately contain blank separator pages.  They
    # are physical pages, but have no source text that can produce a packet
    # block.  Keep them in the receipt while measuring coverage only over
    # content-bearing pages; non-empty pages remain subject to the exact same
    # all-pages reconstruction gate.
    content_pages = {page_no: text for page_no, text in pages.items() if text}
    content_page_numbers = set(content_pages)
    anchored_pages = {block["page_no"] for block in blocks} & content_page_numbers
    anchor_coverage = len(anchored_pages) / max(1, len(content_pages))
    exact_pages = sum(
        1 for page_no, text in content_pages.items() if reconstructed.get(page_no, "") == text
    )
    reconstruction = exact_pages / max(1, len(content_pages))
    packet = {
        "schema_version": "document_distillation_source_packet/v3c",
        "source_id": manifest["source_id"],
        "source_title": manifest["source_title"],
        "page_semantics": page_semantics,
        "blocks": blocks,
    }
    source_text_identity = metadata.get("source_text_identity")
    if isinstance(source_text_identity, dict):
        # Persist the parser-owned byte/text coverage receipt beside the source
        # packet.  The packet and IR remain separately hashed artifacts; no
        # consumer infers completeness merely from the file extension.
        packet["source_text_identity"] = dict(source_text_identity)
    report = {
        "schema_version": "document_distillation_ingestion_quality/v3c",
        "parse_strategy": manifest["parse_strategy"],
        "parse_status": parsed.parse_status,
        "parse_sources": list(parsed.parse_sources or []),
        "total_pages": int(parsed.total_pages or len(pages)),
        "blank_page_count": len(pages) - len(content_pages),
        "ocr_pages": int(parsed.ocr_pages or 0),
        "failed_pages": int(parsed.parse_failed_pages or 0),
        "skipped_pages": int(parsed.skipped_pages or 0),
        "packet_block_count": len(blocks),
        "page_anchor_coverage": anchor_coverage,
        "packet_to_parse_reconstruction_rate": reconstruction,
        "table_like_text_candidate_count": sum(1 for block in blocks if block["block_kind"] == "table_like_text_candidate"),
        "table_detection_method": "tab_or_markdown_pipe_pattern",
        "table_structure_proven": bool(native_packet),
        "native_document_packet_schema": str((native_packet or {}).get("schema_version") or ""),
        "representative_hard_shape": "not_measured",
        "pdf_spot_checks": [],
        "raw_pdf_ingestion_proven": False,
    }
    if isinstance(source_text_identity, dict):
        report["source_text_identity"] = dict(source_text_identity)
    if anchor_coverage != 1.0 or reconstruction != 1.0:
        raise DocumentDistillationError("ingestion_quality_gate_failed")
    return packet, report


def build_native_table_evidence_packet(
    pdf_path: Path,
    *,
    run_id: str,
    source_file_sha256: str,
) -> dict[str, Any]:
    """Build a fail-closed native-text table sidecar without changing ParseResult."""
    import fitz

    tables: list[dict[str, Any]] = []
    with fitz.open(str(pdf_path)) as document:
        for page_index, page in enumerate(document):
            page_no = page_index + 1
            page_text = page.get_text("text") or ""
            try:
                found_tables = list(page.find_tables().tables)
            except Exception as exc:
                tables.append(
                    {
                        "table_id": "table_" + hashlib.sha256(
                            f"{source_file_sha256}|{page_no}|detector-error".encode()
                        ).hexdigest()[:24],
                        "page_no": page_no,
                        "bbox": None,
                        "headers": [],
                        "rows": [],
                        "structure_status": "blocked",
                        "blocked_reasons": [f"table_detector_error:{type(exc).__name__}"],
                        "spot_check_ids": [],
                    }
                )
                continue
            for table_index, table in enumerate(found_tables, start=1):
                table_id = "table_" + hashlib.sha256(
                    f"{source_file_sha256}|{page_no}|{table_index}|{tuple(table.bbox)}".encode()
                ).hexdigest()[:24]
                extracted = table.extract() or []
                column_count = max((len(row or []) for row in extracted), default=0)
                column_ids = [f"{table_id}_col_{index + 1}" for index in range(column_count)]
                flat_bboxes = list(table.cells or [])
                rows: list[dict[str, Any]] = []
                blocked_reasons: set[str] = set()
                for row_index, raw_row in enumerate(extracted, start=1):
                    raw_row = list(raw_row or [])
                    cells: list[dict[str, Any]] = []
                    for column_index in range(column_count):
                        cell_text = str(raw_row[column_index] or "").strip() if column_index < len(raw_row) else ""
                        bbox_index = (row_index - 1) * column_count + column_index
                        bbox = flat_bboxes[bbox_index] if bbox_index < len(flat_bboxes) else None
                        cell_id = f"{table_id}_r{row_index}_c{column_index + 1}"
                        cell: dict[str, Any] = {
                            "cell_id": cell_id,
                            "column_id": column_ids[column_index],
                            "text": cell_text,
                            "bbox": list(bbox) if bbox else None,
                            "verification_status": "empty" if not cell_text else "candidate",
                        }
                        if cell_text:
                            try:
                                span = scope_engine.verify_evidence_span(page_text, cell_text)
                                cell.update(span)
                            except ValueError as exc:
                                reason = str(exc)
                                cell["verification_status"] = "blocked"
                                cell["blocked_reason"] = reason
                                blocked_reasons.add(reason)
                        cells.append(cell)
                    row_text_hash = canonical_hash(
                        [cell.get("quote_hash") or sha256_uri(cell.get("text") or "") for cell in cells]
                    )
                    rows.append(
                        {
                            "row_id": f"{table_id}_row_{row_index}",
                            "cells": cells,
                            "row_text_hash": row_text_hash,
                            "verification_status": "blocked"
                            if any(cell.get("verification_status") == "blocked" for cell in cells)
                            else "candidate",
                        }
                    )
                if len(rows) < 3:
                    blocked_reasons.add("insufficient_table_rows")
                tables.append(
                    {
                        "table_id": table_id,
                        "page_no": page_no,
                        "bbox": list(table.bbox),
                        "headers": [
                            {"column_id": column_id, "text": (rows[0]["cells"][index].get("text") if rows else "")}
                            for index, column_id in enumerate(column_ids)
                        ],
                        "rows": rows,
                        "structure_status": "blocked" if blocked_reasons else "candidate",
                        "blocked_reasons": sorted(blocked_reasons),
                        "spot_check_ids": [],
                    }
                )
    return {
        "schema_version": "document_table_evidence/v1",
        "run_id": run_id,
        "source_file_sha256": source_file_sha256,
        "parser": {"name": "pymupdf_find_tables", "version": getattr(fitz, "VersionBind", "unknown")},
        "tables": tables,
        "table_count": len(tables),
        "candidate_table_count": sum(1 for table in tables if table["structure_status"] == "candidate"),
        "verified_table_count": 0,
        "blocked_table_count": sum(1 for table in tables if table["structure_status"] == "blocked"),
        "table_structure_proven": False,
    }


def apply_table_spot_checks(packet: dict[str, Any], checks: list[dict[str, Any]]) -> dict[str, Any]:
    updated = json.loads(json.dumps(packet))
    checks_by_row = {
        (str(check.get("table_id") or ""), str(check.get("row_id") or "")): check
        for check in checks
        if check.get("pdf_match") is True
    }
    for table in updated.get("tables") or []:
        checked_rows = 0
        spot_ids: list[str] = []
        if table.get("structure_status") == "blocked":
            continue
        for row in table.get("rows") or []:
            check = checks_by_row.get((str(table.get("table_id")), str(row.get("row_id"))))
            if not check:
                continue
            expected_cell_ids = {
                str(cell.get("cell_id"))
                for cell in row.get("cells") or []
                if cell.get("text") and cell.get("verification_status") != "blocked"
            }
            supplied = {str(value) for value in check.get("cell_ids") or []}
            if not expected_cell_ids or supplied != expected_cell_ids:
                continue
            check_id = "table_check_" + hashlib.sha256(
                canonical_json({"table_id": table.get("table_id"), "row_id": row.get("row_id"), "cell_ids": sorted(supplied)}).encode()
            ).hexdigest()[:24]
            row["verification_status"] = "verified"
            for cell in row.get("cells") or []:
                if str(cell.get("cell_id")) in supplied:
                    cell["verification_status"] = "verified"
            checked_rows += 1
            spot_ids.append(check_id)
        table["spot_check_ids"] = spot_ids
        if checked_rows >= 3:
            table["structure_status"] = "verified"
    updated["verified_table_count"] = sum(
        1 for table in updated.get("tables") or [] if table.get("structure_status") == "verified"
    )
    updated["blocked_table_count"] = sum(
        1 for table in updated.get("tables") or [] if table.get("structure_status") == "blocked"
    )
    updated["candidate_table_count"] = sum(
        1 for table in updated.get("tables") or [] if table.get("structure_status") == "candidate"
    )
    updated["table_structure_proven"] = updated["verified_table_count"] > 0
    return updated


def write_native_table_evidence_packet(run_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    row = _source_file_row(manifest)
    source_path = require_local_path(row)
    if source_path.suffix.lower() != ".pdf":
        raise DocumentDistillationError("table_source_not_pdf")
    packet = build_native_table_evidence_packet(
        source_path,
        run_id=str(manifest.get("run_id") or run_dir.name),
        source_file_sha256=str(manifest.get("source_file_sha256") or ""),
    )
    _atomic_write_json(run_dir / "table_evidence_packet.json", packet)
    return packet


def build_units(manifest: dict[str, Any], packet: dict[str, Any]) -> list[dict[str, Any]]:
    settings = get_settings()
    target_chars = int(getattr(settings, "document_distillation_unit_target_chars", 12000))
    hard_chars = int(getattr(settings, "document_distillation_unit_max_chars", 20000))
    max_units = int(getattr(settings, "document_distillation_max_units", 32))
    units: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    current_chars = 0

    def flush() -> None:
        nonlocal current, current_chars
        if not current:
            return
        unit_id = sha256_uri(
            f"{manifest['source_file_sha256']}|{'|'.join(block['block_hash'] for block in current)}|{manifest['prompt_version']}"
        )
        units.append(
            {
                "unit_id": unit_id,
                "block_ids": [block["block_id"] for block in current],
                "page_numbers": sorted({block["page_no"] for block in current}),
                "character_count": current_chars,
                "estimated_input_tokens": max(1, (current_chars + 3) // 4),
            }
        )
        current = []
        current_chars = 0

    by_id = {block["block_id"]: block for block in packet["blocks"]}
    for block in packet["blocks"]:
        size = len(block["text"])
        if size > hard_chars:
            raise DocumentDistillationError("unit_character_limit_exceeded")
        if current and current_chars + size > target_chars:
            flush()
        current.append(block)
        current_chars += size
    flush()
    if len(units) > max_units:
        raise DocumentDistillationError("budget_limit_exceeded")
    multiplier = 2 if manifest.get("review_mode") == "second_model_suggestion" else 1
    total_tokens = sum(unit["estimated_input_tokens"] for unit in units) * multiplier
    max_tokens = int(getattr(settings, "document_distillation_max_input_tokens", 180000))
    if total_tokens > max_tokens:
        raise DocumentDistillationError("budget_limit_exceeded")
    for unit in units:
        unit["blocks"] = [by_id[block_id] for block_id in unit["block_ids"]]
    return units


def _target_snapshot(target: ChatCompletionTarget) -> dict[str, Any]:
    resolved = target.resolved
    if target.registry_mode != "true" or resolved is None:
        raise DocumentDistillationError("model_registry_target_required")
    return {
        "provider_id": resolved.provider_id,
        "provider_name": resolved.provider_name,
        "api_base_fingerprint": resolved.api_base_fingerprint,
        "model_id": resolved.model_id,
        "model_alias": resolved.model_alias,
        "model_name": resolved.model_name,
        "config_version": resolved.config_version,
        "task_name": target.task_name,
    }


def require_exact_task_route(
    conn: Any,
    *,
    task_name: str,
    capability: str = "chat",
) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT r.task_name,r.capability,m.model_id,m.model_alias,m.model_name,
               m.capabilities,p.provider_id,p.provider_name
        FROM llm_task_routing r
        JOIN llm_model_registry m ON m.model_id=r.model_id
        JOIN llm_provider p ON p.provider_id=m.provider_id
        WHERE r.task_name=%s
          AND r.capability=%s
          AND m.status='enabled'
          AND p.status='enabled'
        """,
        (task_name, capability),
    )
    if not row:
        raise DocumentDistillationError("targeted_model_route_required")
    return row


def resolve_attempt_targets(
    manifest: dict[str, Any],
    *,
    require_authorization: bool = True,
) -> tuple[ChatCompletionTarget, ChatCompletionTarget | None, dict[str, Any]]:
    settings = get_settings()
    if settings.llm_mock_mode:
        raise DocumentDistillationError("mock_mode_not_allowed")
    if settings.model_registry_enabled != "true":
        raise DocumentDistillationError("model_registry_required")
    if require_authorization and not manifest.get("model_transmission_authorized"):
        raise DocumentDistillationError("model_transmission_not_authorized")
    exact_distiller_route: dict[str, Any] | None = None
    with get_conn() as conn:
        config_version = get_config_version(conn)
        if manifest.get("run_kind") == "targeted_derivation":
            exact_distiller_route = require_exact_task_route(
                conn,
                task_name=DOCUMENT_DISTILLATION_EXTRACT_TASK,
            )
        conn.rollback()
    base_context = {
        "source_kind": "document_distillation",
        "source_id": manifest["run_id"],
        "run_id": manifest["run_id"],
        "config_version": config_version,
    }
    distiller = resolve_chat_completion_target(
        task_name=DOCUMENT_DISTILLATION_EXTRACT_TASK,
        model_override=str(manifest.get("model_id") or "") or None,
        source_context={**base_context, "stage": "distilling"},
    )
    if exact_distiller_route and (
        distiller.resolved is None
        or str(distiller.resolved.model_id)
        != str(exact_distiller_route.get("model_id") or "")
        or str(distiller.resolved.provider_id)
        != str(exact_distiller_route.get("provider_id") or "")
    ):
        raise DocumentDistillationError("targeted_model_route_drift")
    reviewer: ChatCompletionTarget | None = None
    if manifest.get("review_mode") == "second_model_suggestion":
        reviewer = resolve_chat_completion_target(
            task_name="document_distillation_review",
            model_override=str(manifest.get("reviewer_model_id") or "") or None,
            source_context={**base_context, "stage": "reviewer_suggestion"},
        )
        if reviewer.resolved is None or distiller.resolved is None:
            raise DocumentDistillationError("model_registry_target_required")
        if reviewer.resolved.model_id == distiller.resolved.model_id:
            raise DocumentDistillationError("reviewer_model_not_independent")
        if reviewer.resolved.provider_id == distiller.resolved.provider_id and reviewer.resolved.model_name == distiller.resolved.model_name:
            raise DocumentDistillationError("reviewer_model_not_independent")
    snapshots = {
        "config_version": config_version,
        "distiller": _target_snapshot(distiller),
        "reviewer": _target_snapshot(reviewer) if reviewer else None,
    }
    if require_authorization and manifest.get("model_authorization_snapshot_hash") != canonical_hash(snapshots):
        raise DocumentDistillationError("model_transmission_authorization_stale")
    return distiller, reviewer, snapshots


def bind_model_authorization(run_dir: Path) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    _distiller, _reviewer, snapshots = resolve_attempt_targets(manifest, require_authorization=False)
    manifest["authorized_registry_snapshot"] = snapshots
    manifest["model_authorization_snapshot_hash"] = canonical_hash(snapshots) if manifest.get("model_transmission_authorized") else ""
    _atomic_write_json(run_dir / "source_manifest.json", manifest)
    return snapshots


def prepare_preflight(run_dir: Path, *, split_timeout: bool = False) -> dict[str, Any]:
    with run_lock(run_dir):
        manifest = load_manifest(run_dir)
        source_only = manifest.get("run_kind") == "source_ingest"
        scope_mode = manifest.get("artifact_mode") == SCOPE_ARTIFACT_MODE
        manifest["prompt_version"] = SCOPE_PROMPT_VERSION if scope_mode else PROMPT_VERSION
        if manifest["source_clearance"] == "blocked" or manifest.get("phi_attestation"):
            raise DocumentDistillationError("source_not_authorized")
        write_state(run_dir, stage="parsing", status="running", progress_percent=5)
        parsed = _parse_source(manifest)
        packet, ingestion = build_source_packet(manifest, parsed)
        parse_plan = dict(((getattr(parsed, "metadata", None) or {}).get("parse_plan") or {}))
        manifest["parse_run_id"] = parse_orchestrator.parse_run_id_for(manifest)
        units = [] if scope_mode else build_units(manifest, packet)
        if source_only:
            snapshots: dict[str, Any] = {"config_version": None, "distiller": None, "reviewer": None}
        else:
            distiller, reviewer, snapshots = resolve_attempt_targets(manifest)
            del distiller, reviewer
        packet_path = run_dir / "source_packet.json"
        prompt_path = ROOT / "backend" / "app" / "llm" / "prompts" / "tasks" / "document_distillation_extract.md"
        _atomic_write_json(packet_path, packet)
        _atomic_write_json(run_dir / "ingestion_quality_report.json", ingestion)
        structured_payload = ((getattr(parsed, "metadata", None) or {}).get("structured_content"))
        raw_structured_path: Path | None = None
        if isinstance(structured_payload, dict):
            raw_structured_path = run_dir / "raw_ocr_structured_payload.json"
            _atomic_write_json(raw_structured_path, structured_payload)
            parsed.metadata = dict(getattr(parsed, "metadata", None) or {})
            parsed.metadata["raw_ocr_structured_payload_hash"] = sha256_uri(raw_structured_path.read_bytes())
            parsed.metadata["raw_ocr_structured_payload_path"] = str(raw_structured_path.relative_to(ROOT))
        table_packet: dict[str, Any] | None = None
        ir_source_path = require_local_path(_source_file_row(manifest))
        source_suffix = ir_source_path.suffix.lower()
        if source_suffix == ".pdf":
            table_packet = write_native_table_evidence_packet(run_dir, manifest)
            ingestion["native_table_evidence"] = {
                "table_count": table_packet["table_count"],
                "candidate_table_count": table_packet["candidate_table_count"],
                "blocked_table_count": table_packet["blocked_table_count"],
                "verified_table_count": table_packet["verified_table_count"],
                "table_structure_proven": table_packet["table_structure_proven"],
            }
            _atomic_write_json(run_dir / "ingestion_quality_report.json", ingestion)
        document_ir = ir_engine.build_document_ir(
            manifest=manifest,
            source_packet=packet,
            parsed=parsed,
            native_table_packet=table_packet,
            source_path=ir_source_path,
        )
        document_ir["parse_run_id"] = manifest["parse_run_id"]
        source_coverage = source_coverage_engine.build_source_coverage_ledger(document_ir)
        document_ir_path = run_dir / "document_ir.json"
        source_coverage_path = run_dir / "source_coverage_ledger.json"
        _atomic_write_json(document_ir_path, document_ir)
        _atomic_write_json(source_coverage_path, source_coverage)
        ingestion["document_ir"] = {
            **document_ir["metrics"],
            "document_ir_hash": document_ir["ir_hash"],
            "parse_run_id": manifest["parse_run_id"],
            "coverage_state_hash": source_coverage["coverage_state_hash"],
        }
        _atomic_write_json(run_dir / "ingestion_quality_report.json", ingestion)
        if scope_mode:
            structural_packet, structure_map = scope_engine.build_structure_artifacts(
                ir_engine.build_scope_source_packet(document_ir)
            )
            _atomic_write_json(run_dir / "structural_packet.json", structural_packet)
            _atomic_write_json(run_dir / "structure_map.json", structure_map)
        else:
            _atomic_write_json(run_dir / "unit_manifest.json", {"schema_version": "document_distillation_units/v3c", "units": units})
        manifest.update(
            {
                "source_packet_path": str(packet_path.relative_to(ROOT)),
                "source_packet_hash": sha256_uri(packet_path.read_bytes()),
                "prompt_path": str(prompt_path.relative_to(ROOT)),
                "prompt_hash": sha256_uri(prompt_path.read_bytes()),
                "registry_snapshot": snapshots,
                "unit_count": len(units),
                "parse_run_id": manifest["parse_run_id"],
                "parse_plan": parse_plan,
                "document_ir_path": str(document_ir_path.relative_to(ROOT)),
                "document_ir_hash": document_ir["ir_hash"],
                "source_coverage_ledger_path": str(source_coverage_path.relative_to(ROOT)),
                "coverage_state_hash": source_coverage["coverage_state_hash"],
                "raw_ocr_structured_payload_path": str(raw_structured_path.relative_to(ROOT)) if raw_structured_path else "",
                "raw_ocr_structured_payload_hash": (
                    str((parsed.metadata or {}).get("raw_ocr_structured_payload_hash") or "")
                    if getattr(parsed, "metadata", None)
                    else ""
                ),
                **(
                    {
                        "structural_packet_path": str((run_dir / "structural_packet.json").relative_to(ROOT)),
                        "structure_map_path": str((run_dir / "structure_map.json").relative_to(ROOT)),
                        "structure_map_hash": structure_map["structure_map_hash"],
                    }
                    if scope_mode
                    else {}
                ),
            }
        )
        _atomic_write_json(run_dir / "source_manifest.json", manifest)
        artifact_paths = {
            "document_ir": str(document_ir_path.relative_to(ROOT)),
            "source_coverage_ledger": str(source_coverage_path.relative_to(ROOT)),
            "source_packet": str(packet_path.relative_to(ROOT)),
            **(
                {"raw_ocr_structured_payload": str(raw_structured_path.relative_to(ROOT))}
                if raw_structured_path
                else {}
            ),
        }
        try:
            with get_conn() as conn:
                parse_orchestrator.persist_parse_run(
                    conn,
                    manifest=manifest,
                    parse_plan=parse_plan,
                    parse_result=parsed,
                    document_ir=document_ir,
                    coverage_ledger=source_coverage,
                    artifact_paths=artifact_paths,
                )
                conn.commit()
        except parse_orchestrator.DocumentParseOrchestratorError as exc:
            raise DocumentDistillationError(str(exc)) from exc
        try:
            source_index_receipt = source_retrieval_engine.index_document_source_run(
                document_ir,
                run_id=run_dir.name,
                document_id=str((manifest.get("document_governance") or {}).get("document_id") or manifest.get("document_id") or ""),
                file_id=str(manifest.get("source_file_id") or ""),
                parse_run_id=str(manifest.get("parse_run_id") or ""),
                document_ir_hash=str(manifest.get("document_ir_hash") or ""),
                run_dir=run_dir,
                split_timeout=split_timeout,
            )
        except Exception as exc:  # source parsing remains valid when retrieval indexing is unavailable
            source_index_receipt = {
                "schema_version": source_retrieval_engine.SOURCE_PROJECTION_SCHEMA,
                "run_id": run_dir.name,
                "document_id": str(manifest.get("document_id") or ""),
                "chunk_count": 0,
                "content_hash": "",
                "retrieval_mode": "failed",
                "embedding_status": "index_failed",
                "semantic_ready": False,
                "error_kind": type(exc).__name__,
            }
            _atomic_write_json(run_dir / "document_source_index_receipt.json", source_index_receipt)
        preflight = {
            "run_id": run_dir.name,
            "file_sha256": manifest["source_file_sha256"],
            "page_count": ingestion["total_pages"],
            "parse_sources": ingestion["parse_sources"],
            "failed_page_count": ingestion["failed_pages"],
            "unit_count": len(units),
            "estimated_input_tokens": sum(unit["estimated_input_tokens"] for unit in units),
            "distiller_model_alias": (snapshots.get("distiller") or {}).get("model_alias", ""),
            "reviewer_model_alias": (snapshots.get("reviewer") or {}).get("model_alias", ""),
            "ingestion_gate_passed": True,
            "parse_run_id": manifest["parse_run_id"],
            "parse_plan": parse_plan,
            "document_ir": document_ir["metrics"],
            "coverage": source_coverage["metrics"],
            "coverage_state_hash": source_coverage["coverage_state_hash"],
            "document_source_retrieval": source_index_receipt,
            "table_structure_proven": bool(document_ir["metrics"]["table_count"])
            and document_ir["metrics"]["structured_table_count"] == document_ir["metrics"]["table_count"],
            **(
                {
                    "structure": structure_map["metrics"],
                    "scope_confirmation_required": not source_only,
                }
                if scope_mode
                else {}
            ),
        }
        _atomic_write_json(run_dir / "preflight.json", preflight)
        write_state(
            run_dir,
            stage=(
                "source_ready"
                if source_only and source_index_receipt.get("retrieval_mode") in {"hybrid", "lexical_only"}
                else "source_index_failed"
                if source_only
                else "scope_pending"
                if scope_mode
                else "preflight_passed"
            ),
            status=(
                "ready"
                if not source_only or source_index_receipt.get("retrieval_mode") in {"hybrid", "lexical_only"}
                else "failed"
            ),
            total_units=len(units),
            progress_percent=15,
            stage_output_hash=canonical_hash(preflight),
        )
        return preflight


def load_structure_artifacts(run_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    structural_path = run_dir / "structural_packet.json"
    map_path = run_dir / "structure_map.json"
    if not structural_path.exists() or not map_path.exists():
        raise DocumentDistillationError("structure_artifacts_missing")
    return (
        json.loads(structural_path.read_text(encoding="utf-8")),
        json.loads(map_path.read_text(encoding="utf-8")),
    )


def confirm_distillation_scope(run_dir: Path, payload: dict[str, Any], *, confirmed_by: str) -> dict[str, Any]:
    with run_lock(run_dir):
        manifest = load_manifest(run_dir)
        if manifest.get("artifact_mode") != SCOPE_ARTIFACT_MODE:
            raise DocumentDistillationError("scope_contract_not_supported")
        structural_packet, structure_map = load_structure_artifacts(run_dir)
        try:
            contract = scope_engine.build_scope_contract(
                structure_map,
                payload,
                confirmed_by=confirmed_by,
                confirmed_at=utc_now(),
            )
            units = scope_engine.build_structure_units(manifest, structural_packet, structure_map, contract)
        except ValueError as exc:
            raise DocumentDistillationError(str(exc)) from exc
        settings = get_settings()
        max_units = int(getattr(settings, "document_distillation_max_structure_units", 256))
        if not units or len(units) > max_units:
            raise DocumentDistillationError("budget_limit_exceeded")
        total_tokens = sum(int(unit["estimated_input_tokens"]) for unit in units)
        max_tokens = int(getattr(settings, "document_distillation_max_input_tokens", 180000))
        if total_tokens > max_tokens:
            raise DocumentDistillationError("budget_limit_exceeded")
        _atomic_write_json(run_dir / "scope_contract.json", contract)
        _atomic_write_json(
            run_dir / "unit_manifest.json",
            {"schema_version": "document_distillation_structure_units/v1", "scope_hash": contract["scope_hash"], "units": units},
        )
        manifest.update(
            {
                "scope_hash": contract["scope_hash"],
                "scope_contract_path": str((run_dir / "scope_contract.json").relative_to(ROOT)),
                "unit_count": len(units),
            }
        )
        _atomic_write_json(run_dir / "source_manifest.json", manifest)
        preflight = json.loads((run_dir / "preflight.json").read_text(encoding="utf-8"))
        preflight.update(
            {
                "unit_count": len(units),
                "estimated_input_tokens": total_tokens,
                "scope_confirmation_required": False,
                "scope": {
                    "mode": contract["mode"],
                    "selected_node_count": len(contract["selected_structure_node_ids"]),
                    "scope_hash": contract["scope_hash"],
                },
            }
        )
        _atomic_write_json(run_dir / "preflight.json", preflight)
        write_state(
            run_dir,
            stage="preflight_passed",
            status="ready",
            total_units=len(units),
            progress_percent=15,
            stage_output_hash=canonical_hash(contract),
        )
        return {"scope": contract, "unit_count": len(units), "estimated_input_tokens": total_tokens}


def save_scope_resolutions(run_dir: Path, payload: dict[str, Any], *, reviewer_id: str) -> dict[str, Any]:
    with run_lock(run_dir):
        manifest = load_manifest(run_dir)
        if manifest.get("artifact_mode") != SCOPE_ARTIFACT_MODE:
            raise DocumentDistillationError("scope_resolution_not_supported")
        structural_packet, structure_map = load_structure_artifacts(run_dir)
        scope = json.loads((run_dir / "scope_contract.json").read_text(encoding="utf-8"))
        try:
            resolution = scope_engine.validate_resolution_payload(
                structure_map,
                scope,
                payload,
                reviewer_id=reviewer_id,
                reviewed_at=utc_now(),
            )
        except ValueError as exc:
            raise DocumentDistillationError(str(exc)) from exc
        excluded_ids: set[str] = set()
        retry_ids: set[str] = set()
        nodes_by_id = {str(node["structure_node_id"]): node for node in structure_map["nodes"]}
        for decision in resolution["decisions"]:
            node = nodes_by_id[decision["structure_node_id"]]
            action = decision["action"]
            if action == "exclude_with_reason":
                excluded_ids.add(decision["structure_node_id"])
                node["eligible_for_distillation"] = False
                node["status"] = "excluded_with_reason"
                node["resolution_reason"] = decision["reason"]
            elif action == "confirm_role":
                node["role"] = decision["source_role"]
                node["eligible_for_distillation"] = decision["source_role"] in scope_engine.ELIGIBLE_ROLES
                node["status"] = "ready"
                retry_ids.add(decision["structure_node_id"])
            elif action in {"confirm_boundary", "retry"}:
                retry_ids.add(decision["structure_node_id"])
                node["status"] = "ready"
        structure_map["structure_map_hash"] = scope_engine.canonical_hash(
            {key: value for key, value in structure_map.items() if key != "structure_map_hash"}
        )
        _atomic_write_json(run_dir / "structure_map.json", structure_map)
        scope_payload = {
            "mode": "selected",
            "objective_text": scope.get("objective_text") or "",
            "selected_structure_node_ids": [
                value
                for value in scope.get("selected_structure_node_ids") or []
                if value not in excluded_ids and nodes_by_id.get(str(value), {}).get("eligible_for_distillation")
            ],
            "selected_knowledge_types": scope.get("selected_knowledge_types") or [],
            "desired_outlets": scope.get("desired_outlets") or [],
        }
        scope_rebuild_required = bool(excluded_ids) or any(
            decision["action"] in {"confirm_role", "confirm_boundary"}
            for decision in resolution["decisions"]
        )
        updated_scope = (
            scope_engine.build_scope_contract(
                structure_map,
                scope_payload,
                confirmed_by=reviewer_id,
                confirmed_at=utc_now(),
            )
            if scope_rebuild_required
            else scope
        )
        fragment_limits = {
            str(key): max(1, int(value))
            for key, value in (manifest.get("structure_node_fragment_limits") or {}).items()
        }
        for structure_node_id in retry_ids:
            fragment_limits[structure_node_id] = max(1, fragment_limits.get(structure_node_id, 6) // 2)
        manifest["structure_node_fragment_limits"] = fragment_limits
        units = scope_engine.build_structure_units(manifest, structural_packet, structure_map, updated_scope)
        _atomic_write_json(run_dir / "structure_resolution.json", resolution)
        _atomic_write_json(run_dir / "coverage_resolution.json", resolution)
        _atomic_write_json(run_dir / "scope_contract.json", updated_scope)
        _atomic_write_json(
            run_dir / "unit_manifest.json",
            {"schema_version": "document_distillation_structure_units/v1", "scope_hash": updated_scope["scope_hash"], "units": units},
        )
        for name in (
            "aggregate_artifact.json",
            "aggregate_receipt.json",
            "coverage_ledger.json",
            "knowledge_item_drafts.json",
            "evidence_capsule_drafts.json",
            "usage_routing_report.json",
            "reviewer_pack.json",
            "reviewer_suggestions.json",
        ):
            with contextlib.suppress(FileNotFoundError):
                (run_dir / name).unlink()
        decisions_path = workbench.reviewer_decisions_path(run_dir, manifest["source_id"])
        with contextlib.suppress(FileNotFoundError):
            decisions_path.unlink()
        current_attempt = int(load_state(run_dir).get("attempt_no") or 1)
        next_attempt = current_attempt + 1 if retry_ids else current_attempt
        structure_node_attempts = {
            str(key): int(value)
            for key, value in (manifest.get("structure_node_attempts") or {}).items()
        }
        for structure_node_id in retry_ids:
            structure_node_attempts[structure_node_id] = next_attempt
        manifest.update(
            {
                "structure_map_hash": structure_map["structure_map_hash"],
                "scope_hash": updated_scope["scope_hash"],
                "unit_count": len(units),
                "retry_structure_node_ids": sorted(retry_ids),
                "structure_node_attempts": structure_node_attempts,
            }
        )
        for key in ("distillation_output_hash", "distillation_session_id", "unit_call_set_hash"):
            manifest.pop(key, None)
        _atomic_write_json(run_dir / "source_manifest.json", manifest)
        write_state(
            run_dir,
            attempt_no=next_attempt,
            stage="preflight_passed",
            status="ready",
            completed_units=0,
            total_units=len(units),
            progress_percent=15,
            error_code="",
            retryable=False,
        )
        return {
            "decision_count": len(resolution["decisions"]),
            "excluded_node_count": len(excluded_ids),
            "retry_node_count": len(retry_ids),
            "unit_count": len(units),
            "scope_hash": updated_scope["scope_hash"],
        }


def _load_prompt(path: Path) -> str:
    if not path.exists():
        raise DocumentDistillationError("distillation_prompt_missing")
    return path.read_text(encoding="utf-8")


def _unit_user_content(manifest: dict[str, Any], unit: dict[str, Any]) -> str:
    model_blocks = [
        {
            "block_id": block["block_id"],
            "page_no": block["page_no"],
            "locator": block["locator"],
            "block_kind": block["block_kind"],
            "text": block["text"],
        }
        for block in unit["blocks"]
    ]
    packet = {
        "source_id": manifest["source_id"],
        "source_title": manifest["source_title"],
        "source_doc_type": manifest["source_doc_type"],
        "unit_id": unit["unit_id"],
        "blocks": model_blocks,
    }
    return canonical_json(packet)


def _extract_json_payload(text: str) -> dict[str, Any]:
    stripped = str(text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", stripped, flags=re.DOTALL | re.IGNORECASE)
    candidate = fenced.group(1) if fenced else stripped
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise DocumentDistillationError("model_output_json_invalid") from exc
    if not isinstance(value, dict) or not isinstance(value.get("items"), list):
        raise DocumentDistillationError("model_output_schema_invalid")
    return value


def _source_ref_for_candidate(manifest: dict[str, Any], raw_item: dict[str, Any], block: dict[str, Any], owner_id: str) -> dict[str, Any]:
    quote = str(block["text"] or "").strip()
    if not quote:
        raise DocumentDistillationError("candidate_source_block_empty")
    item_type = str(raw_item.get("item_type") or "other")
    return {
        "doc_id": manifest["source_id"],
        "doc_title": manifest["source_title"],
        "source_chunk_id": block["block_id"],
        "page_no": block["page_no"],
        "section": f"page:{block['page_no']}",
        "paragraph_id": block["paragraph_id"],
        "source_type": "document_distillation_v3c",
        "retrieval_score": 1.0,
        "owner_type": item_type,
        "owner_id": owner_id,
        "quote_text": quote,
        "quote_hash": workbench.quote_hash(quote),
    }


def _parse_unit_items(manifest: dict[str, Any], unit: dict[str, Any], raw_text: str) -> list[dict[str, Any]]:
    payload = _extract_json_payload(raw_text)
    block_by_id = {block["block_id"]: block for block in unit["blocks"]}
    items: list[dict[str, Any]] = []
    for index, raw in enumerate(payload["items"], start=1):
        if not isinstance(raw, dict):
            raise DocumentDistillationError("model_output_schema_invalid")
        block_id = str(raw.get("source_block_id") or "")
        block = block_by_id.get(block_id)
        if not block:
            raise DocumentDistillationError("candidate_source_block_unknown")
        item_type = str(raw.get("item_type") or "other").strip()
        source_record_id = str(raw.get("source_record_id") or f"{unit['unit_id']}:{index}")
        stable_key, item_id = workbench.build_item_ids(
            str(manifest.get("source_authority") or manifest["source_id"]),
            manifest["source_id"],
            source_record_id,
            item_type,
        )
        ref = _source_ref_for_candidate(manifest, raw, block, source_record_id)
        outlets = [str(value) for value in raw.get("proposed_outlets", ["source_rag_only"]) if str(value)]
        item = {
            "item_id": item_id,
            "stable_item_key": stable_key,
            "source_id": manifest["source_id"],
            "source_doc_type": manifest["source_doc_type"],
            "source_record_id": source_record_id,
            "unit_id": unit["unit_id"],
            "item_type": item_type,
            "claim_text": str(raw.get("claim_text") or "").strip(),
            "subject": raw.get("subject") if isinstance(raw.get("subject"), dict) else {},
            "normalized_payload": raw.get("normalized_payload") if isinstance(raw.get("normalized_payload"), dict) else {},
            "condition_expression": raw.get("condition_expression") if isinstance(raw.get("condition_expression"), dict) else {},
            "required_facts": raw.get("required_facts") if isinstance(raw.get("required_facts"), list) else [],
            "source_refs": [ref],
            "max_execution_class": workbench.max_execution_class_for(item_type, outlets),
            "usage_tags": outlets,
            "proposed_outlets": outlets,
            "confidence": raw.get("confidence", "medium"),
            "extraction_notes": str(raw.get("extraction_notes") or ""),
            "artifact_status": "draft",
            "review_status": "pending",
            "single_document_real_run": True,
            "cross_document_generality": False,
            "raw_pdf_ingestion_proven": False,
        }
        if not item["claim_text"]:
            raise DocumentDistillationError("candidate_claim_empty")
        items.append(item)
    return items


def _receipt_payload(receipt: ChatCompletionReceipt, *, raw_hash: str, packet_unit_hash: str, unit_id: str, stage: str) -> dict[str, Any]:
    return {
        "schema_version": "document_distillation_model_receipt/v3c",
        "unit_id": unit_id,
        "stage": stage,
        "logical_call_id": receipt.logical_call_id,
        "audit_call_id": receipt.audit_call_id,
        "request_hash": receipt.request_hash,
        "raw_output_hash": raw_hash,
        "packet_unit_hash": packet_unit_hash,
        "provider_id": receipt.provider_id,
        "provider_name": receipt.provider_name,
        "model_id": receipt.model_id,
        "model_alias": receipt.model_alias,
        "model_name": receipt.model_name,
        "config_version": receipt.config_version,
        "task_name": receipt.task_name,
        "retry_index": receipt.retry_index,
        "elapsed_ms": receipt.elapsed_ms,
        "usage": receipt.usage,
        "captured_at": utc_now(),
        "post_edited": False,
        "automatic_real_model_run": True,
    }


def _verify_audit(receipt: dict[str, Any], run_id: str, unit_id: str) -> None:
    with get_conn() as conn:
        rows = fetch_all(
            conn,
            """
            SELECT audit_call_id, logical_call_id, source_kind, source_id, run_id, task_name,
                   provider_id, model_id, request_hash, status_code, generation_params_json
            FROM llm_call_audit
            WHERE logical_call_id = %s
            ORDER BY retry_index ASC
            """,
            (receipt["logical_call_id"],),
        )
        conn.rollback()
    matched = []
    for row in rows:
        params = row.get("generation_params_json") or {}
        if isinstance(params, str):
            with contextlib.suppress(json.JSONDecodeError):
                params = json.loads(params)
        metadata = params.get("audit_metadata") if isinstance(params, dict) else {}
        if (
            row.get("audit_call_id") == receipt.get("audit_call_id")
            and row.get("source_kind") == "document_distillation"
            and str(row.get("source_id") or row.get("run_id") or "") == run_id
            and row.get("task_name") == receipt.get("task_name")
            and row.get("provider_id") == receipt.get("provider_id")
            and row.get("model_id") == receipt.get("model_id")
            and row.get("request_hash") == receipt.get("request_hash")
            and int(row.get("status_code") or 0) in range(200, 300)
            and isinstance(metadata, dict)
            and metadata.get("unit_id") == unit_id
        ):
            matched.append(row)
    if not matched:
        raise DocumentDistillationError("llm_audit_missing_or_mismatch")


def _capsule_for_item(item: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    ref = item["source_refs"][0]
    capsule_id = sha256_uri(f"{manifest['source_id']}|{item['item_id']}|{ref['quote_hash']}")
    return {
        "capsule_id": capsule_id,
        "source_id": manifest["source_id"],
        "source_doc_type": manifest["source_doc_type"],
        "source_title": manifest["source_title"],
        **ref,
        "review_status": "pending",
        "extraction_status": "ok",
    }


def _scope_unit_user_content(
    manifest: dict[str, Any],
    scope: dict[str, Any],
    unit: dict[str, Any],
    *,
    continuation_index: int,
    prior_source_record_ids: list[str],
    max_calls: int = 4,
    validation_feedback: str = "",
) -> str:
    targeted = manifest.get("run_kind") == "targeted_derivation"
    return canonical_json(
        {
            "source_id": manifest["source_id"],
            "source_title": manifest["source_title"],
            "source_doc_type": manifest["source_doc_type"],
            "scope": {
                "mode": scope["mode"],
                "objective_text": scope.get("objective_text") or "",
                "selected_knowledge_types": scope.get("selected_knowledge_types") or [],
                "desired_outlets": scope.get("desired_outlets") or [],
                "completeness_policy": scope["completeness_policy"],
            },
            "structure_node": {
                "structure_node_id": unit["structure_node_id"],
                "role": unit["role"],
                "label": unit["label"],
                "child_index": unit.get("structure_child_index", 1),
                "child_count": unit.get("structure_child_count", 1),
                "evidence_block_ids": unit["evidence_block_ids"],
            },
            "continuation_index": continuation_index,
            "prior_source_record_ids": prior_source_record_ids,
            "validation_feedback": validation_feedback,
            "output_contract": {
                "max_items_this_call": SCOPE_ITEMS_PER_CALL,
                "continue_with_node_complete_false_when_more_claims_remain": not targeted,
                "do_not_restate_or_split_prior_claims": True,
                "targeted_single_pass": targeted,
                "targeted_single_pass_instruction": (
                    "This is a bounded targeted extraction, not exhaustive chapter distillation. "
                    "Return only distinct content relevant to the stated objective from this unit. "
                    "Do not request a continuation; set node_complete=true."
                    if targeted
                    else ""
                ),
                "single_fragment_completion": len(unit.get("evidence_fragments") or []) <= 1,
                "single_fragment_instruction": (
                    "This child contains one evidence fragment. Extract all genuinely distinct claims from it in this call, "
                    "do not split one claim into variants, and set node_complete=true when done."
                    if len(unit.get("evidence_fragments") or []) <= 1
                    else ""
                ),
                "final_completion_audit": continuation_index >= max_calls,
                "final_completion_instruction": (
                    "This is the final allowed call. Return only genuinely distinct remaining claims. "
                    "Do not restate or split prior claims. If the prior records already cover every eligible evidence fragment, "
                    "return items=[] and node_complete=true."
                    if continuation_index >= max_calls
                    else ""
                ),
            },
            "blocks": [
                {
                    "block_id": block["block_id"],
                    "source_role": block["source_role"],
                    "page_no": block["page_no"],
                    "locator": block["locator"],
                    "source_ref": block.get("source_ref"),
                    "text": block["text"] if block["block_id"] in set(unit.get("context_block_ids") or []) else "",
                    "evidence_eligible": block["block_id"] in set(unit["evidence_block_ids"]),
                }
                for block in unit["blocks"]
            ],
            "evidence_fragments": unit.get("evidence_fragments") or [],
        }
    )


def _scope_unit_max_calls(unit: dict[str, Any], default_max_calls: int) -> int:
    default_max_calls = max(1, int(default_max_calls))
    table_cell_ids = {
        str(cell_id)
        for block in unit.get("blocks") or []
        if block.get("block_kind") == "table_row"
        for cell_id in ((block.get("source_ref") or {}).get("cell_ids") or [])
        if str(cell_id)
    }
    footnote_entry_count = max(
        (
            len([value for value in re.split(r"[;；]", str(block.get("text") or "")) if value.strip()])
            for block in unit.get("blocks") or []
            if block.get("block_kind") == "table_footnote"
        ),
        default=0,
    )
    evidence_entry_count = max(len(table_cell_ids), footnote_entry_count)
    if not evidence_entry_count:
        return default_max_calls
    extraction_calls = (evidence_entry_count + SCOPE_ITEMS_PER_CALL - 1) // SCOPE_ITEMS_PER_CALL
    # Table cells and legend entries can each encode more than one independent fact.
    return max(default_max_calls, min(MAX_TABLE_SCOPE_CALLS, extraction_calls + 2))


def _scope_prompt_for_unit(unit: dict[str, Any], default_prompt: str) -> str:
    blocks = unit.get("blocks") or []
    if any(block.get("block_kind") == "table_row" for block in blocks):
        specialized = _load_prompt(
            ROOT / "backend" / "app" / "llm" / "prompts" / "tasks" / "document_distillation_extract_table_row.md"
        )
        return default_prompt + "\n\n" + specialized
    if unit.get("role") == "table_candidate":
        specialized = _load_prompt(
            ROOT / "backend" / "app" / "llm" / "prompts" / "tasks" / "document_distillation_extract_table.md"
        )
        return default_prompt + "\n\n" + specialized
    paragraph_path = ROOT / "backend" / "app" / "llm" / "prompts" / "tasks" / "document_distillation_extract_paragraph.md"
    return default_prompt + "\n\n" + _load_prompt(paragraph_path) if paragraph_path.exists() else default_prompt


def _parse_scope_unit_items(manifest: dict[str, Any], unit: dict[str, Any], raw_text: str) -> tuple[list[dict[str, Any]], bool]:
    payload = _extract_json_payload(raw_text)
    blocks_by_id = {str(block["block_id"]): block for block in unit["blocks"]}
    evidence_ids = set(str(value) for value in unit["evidence_block_ids"])
    fragments_by_id = {str(value["evidence_span_id"]): value for value in unit.get("evidence_fragments") or []}
    items: list[dict[str, Any]] = []
    raw_items = [raw for raw in payload["items"] if raw is not None]
    for index, raw in enumerate(raw_items, start=1):
        if not isinstance(raw, dict):
            raise DocumentDistillationError("model_output_schema_invalid")
        spans = raw.get("evidence_spans")
        if not isinstance(spans, list) or not spans:
            raise DocumentDistillationError("candidate_evidence_spans_missing")
        item_type = str(raw.get("item_type") or "other").strip()
        source_record_id = str(raw.get("source_record_id") or f"{unit['structure_node_id']}:{index}")
        refs: list[dict[str, Any]] = []
        for span in spans:
            if not isinstance(span, dict):
                raise DocumentDistillationError("candidate_evidence_span_invalid")
            block_id = str(span.get("source_block_id") or "")
            if block_id not in evidence_ids:
                raise DocumentDistillationError("candidate_evidence_block_not_eligible")
            block = blocks_by_id.get(block_id)
            if not block or block.get("source_role") in scope_engine.DEFAULT_EXCLUDED_ROLES:
                raise DocumentDistillationError("candidate_source_block_unknown")
            fragment_id = str(span.get("evidence_span_id") or "")
            fragment = fragments_by_id.get(fragment_id) if fragment_id else None
            if fragment is not None:
                if fragment.get("source_block_id") != block_id:
                    raise DocumentDistillationError("candidate_evidence_fragment_mismatch")
                verified = {
                    key: fragment[key]
                    for key in ("quote_text", "quote_hash", "raw_start_offset", "raw_end_offset")
                }
                verified["normalized_match_hash"] = scope_engine.sha256_uri(scope_engine.match_normalize(str(fragment["quote_text"])))
                verified["evidence_span_id"] = fragment_id
            else:
                try:
                    verified = scope_engine.verify_evidence_span(
                        str(block.get("text") or ""),
                        str(span.get("quote_text") or ""),
                        max_quote_chars=int(getattr(get_settings(), "document_distillation_max_verified_quote_chars", 1600)),
                    )
                except ValueError as exc:
                    raise DocumentDistillationError(str(exc)) from exc
            structured_ref = block.get("source_ref") if isinstance(block.get("source_ref"), dict) else {}
            refs.append(
                {
                    "doc_id": manifest["source_id"],
                    "doc_title": manifest["source_title"],
                    "source_chunk_id": block_id,
                    "page_no": block["page_no"],
                    "section": str(unit["label"]),
                    "paragraph_id": block["paragraph_id"],
                    "source_type": structured_ref.get("source_type") or "document_distillation_scope_v1",
                    "source_role": block["source_role"],
                    "structure_node_id": unit["structure_node_id"],
                    "parse_run_id": structured_ref.get("parse_run_id") or manifest.get("parse_run_id"),
                    "document_block_id": block.get("parent_page_block_id"),
                    "table_id": structured_ref.get("table_id"),
                    "row_id": structured_ref.get("row_id"),
                    "row_index": structured_ref.get("row_index"),
                    "cell_ids": structured_ref.get("cell_ids") or [],
                    "cell_header_paths": structured_ref.get("cell_header_paths") or {},
                    "caption_id": structured_ref.get("caption_id"),
                    "footnote_id": structured_ref.get("footnote_id"),
                    "bbox": structured_ref.get("bbox"),
                    "retrieval_score": 1.0,
                    "owner_type": item_type,
                    "owner_id": source_record_id,
                    **verified,
                }
            )
        try:
            item_type, normalized_payload, table_knowledge_type = table_knowledge_schema.normalize_table_knowledge_item(
                item_type=item_type,
                normalized_payload=raw.get("normalized_payload") if isinstance(raw.get("normalized_payload"), dict) else {},
                source_refs=refs,
            )
        except ValueError as exc:
            raise DocumentDistillationError(str(exc)) from exc
        for ref in refs:
            ref["owner_type"] = item_type
        stable_key, item_id = workbench.build_item_ids(
            str(manifest.get("source_authority") or manifest["source_id"]),
            manifest["source_id"],
            source_record_id,
            item_type,
        )
        outlets = [str(value) for value in raw.get("proposed_outlets") or [] if str(value)]
        if not outlets:
            scope_path = ROOT / str(manifest["scope_contract_path"])
            outlets = [str(value) for value in json.loads(scope_path.read_text(encoding="utf-8")).get("desired_outlets") or ["source_rag_only"]]
        item = {
            "item_id": item_id,
            "stable_item_key": stable_key,
            "source_id": manifest["source_id"],
            "source_doc_type": manifest["source_doc_type"],
            "source_record_id": source_record_id,
            "unit_id": unit["unit_id"],
            "structure_node_id": unit["structure_node_id"],
            "source_role": unit["role"],
            "item_type": item_type,
            "claim_text": str(raw.get("claim_text") or "").strip(),
            "subject": raw.get("subject") if isinstance(raw.get("subject"), dict) else {},
            "normalized_payload": normalized_payload,
            "table_knowledge_type": table_knowledge_type,
            "condition_expression": raw.get("condition_expression") if isinstance(raw.get("condition_expression"), dict) else {},
            "required_facts": raw.get("required_facts") if isinstance(raw.get("required_facts"), list) else [],
            "source_refs": refs,
            "max_execution_class": workbench.max_execution_class_for(item_type, outlets),
            "usage_tags": outlets,
            "proposed_outlets": outlets,
            "confidence": raw.get("confidence", "medium"),
            "extraction_notes": str(raw.get("extraction_notes") or ""),
            "artifact_status": "draft",
            "review_status": "pending",
            "single_document_real_run": True,
            "cross_document_generality": False,
            "raw_pdf_ingestion_proven": False,
        }
        if not item["claim_text"]:
            raise DocumentDistillationError("candidate_claim_empty")
        items.append(item)
    return items, bool(payload.get("node_complete", False))


def _targeted_unit_input_hash(
    manifest: dict[str, Any],
    scope: dict[str, Any],
    unit: dict[str, Any],
) -> str:
    return canonical_hash(
        {
            "unit": unit,
            "scope_hash": scope.get("scope_hash"),
            "source_document_id": manifest.get("source_document_id"),
            "source_run_id": manifest.get("source_run_id"),
            "source_parse_run_id": manifest.get("source_parse_run_id"),
            "source_document_ir_hash": manifest.get("source_document_ir_hash"),
            "objective_hash": manifest.get("objective_hash"),
            "prompt_hash": manifest.get("prompt_hash"),
            "registry_snapshot": manifest.get("registry_snapshot"),
        }
    )


def _hydrate_targeted_unit(
    unit_stub: dict[str, Any],
    blocks_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    unit = {
        **unit_stub,
        "blocks": [
            blocks_by_id[value]
            for value in unit_stub.get("block_ids") or []
            if value in blocks_by_id
        ],
    }
    all_fragments = [
        fragment
        for block_id in unit.get("evidence_block_ids") or []
        if block_id in blocks_by_id
        for fragment in scope_engine.build_evidence_fragments(blocks_by_id[block_id])
    ]
    selected_fragment_ids = set(unit.get("evidence_fragment_ids") or [])
    unit["evidence_fragments"] = [
        fragment
        for fragment in all_fragments
        if not selected_fragment_ids
        or fragment["evidence_span_id"] in selected_fragment_ids
    ]
    return unit


def _targeted_state_path(run_dir: Path) -> Path:
    return run_dir / "targeted_unit_state.json"


def _load_targeted_unit_state(run_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    path = _targeted_state_path(run_dir)
    if path.is_file():
        payload = json.loads(path.read_text(encoding="utf-8"))
        if (
            payload.get("source_document_id") != manifest.get("source_document_id")
            or payload.get("source_run_id") != manifest.get("source_run_id")
            or payload.get("source_parse_run_id") != manifest.get("source_parse_run_id")
            or payload.get("source_document_ir_hash") != manifest.get("source_document_ir_hash")
            or payload.get("objective_hash") != manifest.get("objective_hash")
            or payload.get("prompt_hash") != manifest.get("prompt_hash")
            or payload.get("registry_snapshot_hash") != canonical_hash(manifest.get("registry_snapshot") or {})
        ):
            raise DocumentDistillationError("targeted_unit_state_stale")
        return payload
    return {
        "schema_version": "document_targeted_unit_state/v1",
        "run_id": run_dir.name,
        "source_document_id": manifest.get("source_document_id"),
        "source_run_id": manifest.get("source_run_id"),
        "source_parse_run_id": manifest.get("source_parse_run_id"),
        "source_document_ir_hash": manifest.get("source_document_ir_hash"),
        "objective_hash": manifest.get("objective_hash"),
        "prompt_hash": manifest.get("prompt_hash"),
        "registry_snapshot_hash": canonical_hash(manifest.get("registry_snapshot") or {}),
        "units": {},
        "updated_at": utc_now(),
    }


def _write_targeted_unit_state(run_dir: Path, payload: dict[str, Any]) -> None:
    payload["updated_at"] = utc_now()
    _atomic_write_json(_targeted_state_path(run_dir), payload)


def _targeted_unit_dir(run_dir: Path, unit_id: str) -> Path:
    return run_dir / "targeted_units" / unit_id.replace("sha256:", "")


def reauthorize_failed_targeted_units(
    run_dir: Path,
    *,
    reauthorized_by: str,
) -> dict[str, Any]:
    """Bind a failed targeted run to the current exact route without losing valid work.

    The caller has already checked document/source/version freshness.  Completed
    unit artifacts are retained, while only failed calls are archived and reset
    so the next attempt cannot replay responses produced by the former model.
    """
    with run_lock(run_dir):
        manifest = load_manifest(run_dir)
        if manifest.get("run_kind") != "targeted_derivation":
            raise DocumentDistillationError("targeted_run_required")
        if manifest.get("targeted_status") != "partially_failed":
            raise DocumentDistillationError("targeted_reauthorization_not_allowed")

        state = _load_targeted_unit_state(run_dir, manifest)
        state_units = state.get("units") or {}
        failed_unit_ids = [
            unit_id
            for unit_id, record in state_units.items()
            if record.get("status") == "failed"
        ]
        if not failed_unit_ids:
            raise DocumentDistillationError("targeted_reauthorization_not_required")

        previous_snapshot = dict(manifest.get("registry_snapshot") or {})
        snapshots = bind_model_authorization(run_dir)
        manifest = load_manifest(run_dir)
        manifest["registry_snapshot"] = snapshots
        reauthorization_id = f"model-reauthorization-{uuid.uuid4().hex}"
        history = list(manifest.get("model_reauthorization_history") or [])
        history.append(
            {
                "reauthorization_id": reauthorization_id,
                "reauthorized_at": utc_now(),
                "reauthorized_by": reauthorized_by,
                "from_registry_snapshot": previous_snapshot,
                "to_registry_snapshot": snapshots,
                "failed_unit_count": len(failed_unit_ids),
            }
        )
        manifest["model_reauthorization_history"] = history
        _atomic_write_json(run_dir / "source_manifest.json", manifest)

        structural_packet, _structure_map = load_structure_artifacts(run_dir)
        scope = json.loads((run_dir / "scope_contract.json").read_text(encoding="utf-8"))
        unit_manifest = json.loads((run_dir / "unit_manifest.json").read_text(encoding="utf-8"))
        blocks_by_id = {
            str(block["block_id"]): block
            for block in structural_packet.get("blocks") or []
        }

        for unit_stub in unit_manifest.get("units") or []:
            unit = _hydrate_targeted_unit(unit_stub, blocks_by_id)
            unit_id = str(unit["unit_id"])
            record = state_units.get(unit_id)
            if not record:
                raise DocumentDistillationError("targeted_unit_state_stale")
            record["input_hash"] = _targeted_unit_input_hash(manifest, scope, unit)
            if unit_id not in failed_unit_ids:
                continue

            unit_dir = _targeted_unit_dir(run_dir, unit_id)
            calls_dir = unit_dir / "calls"
            archived_calls = ""
            if calls_dir.exists():
                archive_dir = unit_dir / "prior_model_authorizations" / reauthorization_id
                archive_dir.mkdir(parents=True, exist_ok=True)
                destination = archive_dir / "calls"
                os.replace(calls_dir, destination)
                archived_calls = str(destination.relative_to(run_dir))
            previous_attempts = list(record.get("previous_attempts") or [])
            previous_attempts.append(
                {
                    "reauthorization_id": reauthorization_id,
                    "reason": "model_route_reauthorized",
                    "error_code": str(record.get("error_code") or ""),
                    "call_count": int(record.get("call_count") or 0),
                    "receipt_records": list(record.get("receipt_records") or []),
                    "archived_calls_path": archived_calls,
                }
            )
            record.update(
                {
                    "status": "pending",
                    "call_count": 0,
                    "normal_receipt_hash": "",
                    "repair_receipt_hash": "",
                    "normal_receipt_path": "",
                    "repair_receipt_path": "",
                    "candidate_item_ids": [],
                    "candidate_items_path": "",
                    "candidate_items_hash": "",
                    "receipt_records": [],
                    "error_code": "",
                    "previous_attempts": previous_attempts,
                }
            )

        state["registry_snapshot_hash"] = canonical_hash(manifest["registry_snapshot"])
        _write_targeted_unit_state(run_dir, state)
        write_state(
            run_dir,
            stage="coverage_blocked",
            status="blocked",
            error_code="",
            retryable=True,
        )
        return {
            "run_id": run_dir.name,
            "reauthorization_id": reauthorization_id,
            "failed_unit_count": len(failed_unit_ids),
            "preserved_completed_unit_count": sum(
                1
                for record in state_units.values()
                if record.get("status") in {"completed_with_items", "completed_no_relevant_content"}
            ),
            "resolved_model": snapshots.get("distiller"),
        }


def _targeted_candidate_dedupe_key(item: dict[str, Any]) -> str:
    statement = re.sub(r"\s+", " ", str(item.get("claim_text") or "")).strip().casefold()
    evidence_span_ids = sorted(
        {
            str(ref.get("evidence_span_id") or "")
            for ref in item.get("source_refs") or []
            if isinstance(ref, dict) and str(ref.get("evidence_span_id") or "")
        }
    )
    return canonical_hash(
        {
            "unit_id": (
                str(item.get("unit_id") or "")
                if item.get("extraction_engine") == "grounded"
                else ""
            ),
            "item_type": str(item.get("item_type") or ""),
            "normalized_statement": statement,
            "evidence_span_ids": evidence_span_ids,
        }
    )


def _targeted_coverage_ledger(
    structure_map: dict[str, Any],
    scope: dict[str, Any],
    items: list[dict[str, Any]],
    node_results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    ledger = scope_engine.build_coverage_ledger(structure_map, scope, items, node_results)
    for node in ledger.get("nodes") or []:
        if (
            node.get("in_scope")
            and node.get("terminal_status") == "blocked_needs_human"
            and (node_results.get(str(node.get("structure_node_id") or "")) or {}).get("completed_no_relevant_content")
        ):
            node["terminal_status"] = "no_eligible_knowledge"
            node["exclusion_reason"] = "model_returned_no_items"
    in_scope = [
        node
        for node in ledger.get("nodes") or []
        if node.get("in_scope") and node.get("role") not in scope_engine.DEFAULT_EXCLUDED_ROLES
    ]
    terminal_statuses = set(scope_engine.TERMINAL_STATUSES)
    metrics = dict(ledger.get("metrics") or {})
    for status in terminal_statuses:
        metrics[f"{status}_count"] = sum(1 for node in in_scope if node.get("terminal_status") == status)
    metrics["terminally_accounted_nodes"] = sum(
        1 for node in in_scope if node.get("terminal_status") in terminal_statuses
    )
    metrics["unaccounted_nodes"] = len(in_scope) - int(metrics["terminally_accounted_nodes"])
    blocking = sum(
        1
        for node in in_scope
        if node.get("terminal_status")
        in {"needs_structure_review", "coverage_blocked", "blocked_needs_human"}
    )
    ledger["metrics"] = metrics
    ledger["review_ready"] = blocking == 0 and all(item.get("source_refs") for item in items)
    ledger["coverage_hash"] = canonical_hash(
        {key: value for key, value in ledger.items() if key != "coverage_hash"}
    )
    return ledger


def _targeted_grounded_item(
    *,
    manifest: dict[str, Any],
    fact: Any,
    blocks_by_id: dict[str, dict[str, Any]],
    structure_node_id: str,
    unit_id: str,
) -> dict[str, Any]:
    source_record_id = f"{fact.fact_id}:{unit_id}"
    item_type = "evidence_summary"
    stable_key, item_id = workbench.build_item_ids(
        str(manifest.get("source_authority") or manifest["source_id"]),
        str(manifest["source_id"]),
        source_record_id,
        item_type,
    )
    primary_block_id = str(fact.source_refs[0].locator.unit_id)
    primary_block = blocks_by_id[primary_block_id]
    refs: list[dict[str, Any]] = []
    for grounded_ref in fact.source_refs:
        locator = grounded_ref.locator
        block = blocks_by_id.get(str(locator.unit_id))
        if not block:
            raise DocumentDistillationError("grounded_source_block_missing")
        original_ref = block.get("source_ref") if isinstance(block.get("source_ref"), dict) else {}
        evidence_span_id = "espan_" + hashlib.sha256(
            f"{block['block_id']}|{grounded_ref.raw_start_offset}|{grounded_ref.raw_end_offset}|{grounded_ref.quote_hash}".encode()
        ).hexdigest()[:24]
        refs.append(
            {
                "doc_id": manifest["source_id"],
                "doc_title": manifest["source_title"],
                "source_chunk_id": block["block_id"],
                "page_no": locator.page_no,
                "page_semantics": locator.page_semantics,
                "section": str(block.get("role_hint") or "文档内容"),
                "paragraph_id": str(block.get("paragraph_id") or block["block_id"]),
                "source_type": str(original_ref.get("source_type") or locator.locator_space),
                "source_role": str(block.get("source_role") or block.get("role_hint") or "other"),
                "structure_node_id": structure_node_id,
                # A targeted evidence ref must never mix the target run's own
                # parse id with the source document's IR hash. The source parse
                # namespace is the only valid fallback when a locator is sparse.
                "parse_run_id": locator.parse_run_id or manifest.get("source_parse_run_id"),
                "document_ir_hash": locator.document_ir_hash or manifest.get("source_document_ir_hash"),
                "document_block_id": block.get("parent_page_block_id") or block.get("block_id"),
                "structural_path": locator.structural_path,
                "table_id": original_ref.get("table_id"),
                "row_id": original_ref.get("row_id"),
                "row_index": original_ref.get("row_index"),
                "cell_ids": original_ref.get("cell_ids") or [],
                "cell_header_paths": original_ref.get("cell_header_paths") or {},
                "caption_id": original_ref.get("caption_id"),
                "footnote_id": original_ref.get("footnote_id"),
                "bbox": original_ref.get("bbox"),
                "retrieval_score": 1.0,
                "owner_type": item_type,
                "owner_id": source_record_id,
                "quote_text": grounded_ref.quote_text,
                "quote_hash": grounded_ref.quote_hash,
                "raw_start_offset": grounded_ref.raw_start_offset,
                "raw_end_offset": grounded_ref.raw_end_offset,
                "normalized_match_hash": grounded_ref.normalized_match_hash,
                "evidence_span_id": evidence_span_id,
                "alignment_status": fact.alignment_status,
                "extractor": "grounded",
            }
        )
    value = dict(fact.value)
    claim_text = str(value.pop("text", "") or "").strip()
    return {
        "item_id": item_id,
        "stable_item_key": stable_key,
        "source_id": manifest["source_id"],
        "source_doc_type": manifest["source_doc_type"],
        "source_record_id": source_record_id,
        "unit_id": unit_id,
        "structure_node_id": structure_node_id,
        "source_role": str(primary_block.get("source_role") or primary_block.get("role_hint") or "other"),
        "item_type": item_type,
        "claim_text": claim_text,
        "subject": {key: value[key] for key in ("name", "item") if key in value},
        "normalized_payload": {"fact_type": fact.fact_type, **value},
        "table_knowledge_type": None,
        "condition_expression": {},
        "required_facts": [],
        "source_refs": refs,
        "max_execution_class": "support_only",
        "usage_tags": ["source_rag_only"],
        "proposed_outlets": ["source_rag_only"],
        "confidence": "high",
        "extraction_notes": "原文精确校验通过，等待人工审核。",
        "extraction_engine": "grounded",
        "alignment_status": fact.alignment_status,
        "grounded_fact_id": fact.fact_id,
        "artifact_status": "draft",
        "review_status": "pending",
        "single_document_real_run": True,
        "cross_document_generality": False,
        "raw_pdf_ingestion_proven": False,
    }


def _run_targeted_grounded_distillation_sync(run_dir: Path) -> dict[str, Any]:
    from app.services.grounded_extraction import extract_grounded_fact_set
    from app.services.grounded_extraction.schemas import SourceLocator, SourceUnit

    manifest = load_manifest(run_dir)
    structural_packet, structure_map = load_structure_artifacts(run_dir)
    scope = json.loads((run_dir / "scope_contract.json").read_text(encoding="utf-8"))
    unit_manifest = json.loads((run_dir / "unit_manifest.json").read_text(encoding="utf-8"))
    blocks_by_id = {
        str(block["block_id"]): block
        for block in structural_packet.get("blocks") or []
        if isinstance(block, dict) and block.get("block_id")
    }
    block_targets: dict[str, list[tuple[str, str]]] = {}
    for unit_stub in unit_manifest.get("units") or []:
        node_id = str(unit_stub.get("structure_node_id") or "")
        unit_id = str(unit_stub.get("unit_id") or "")
        for block_id in unit_stub.get("evidence_block_ids") or []:
            block_key = str(block_id)
            target = (node_id, unit_id)
            if target not in block_targets.setdefault(block_key, []):
                block_targets[block_key].append(target)
    state = _load_targeted_unit_state(run_dir, manifest)
    state_units = state.setdefault("units", {})
    completed_unit_ids: set[str] = set()
    failed_unit_ids: set[str] = set()
    runnable_unit_ids: set[str] = set()
    preserved_items: list[dict[str, Any]] = []
    preserved_receipts: list[dict[str, Any]] = []
    for unit_stub in unit_manifest.get("units") or []:
        hydrated = _hydrate_targeted_unit(unit_stub, blocks_by_id)
        unit_id = str(unit_stub.get("unit_id") or "")
        input_hash = _targeted_unit_input_hash(manifest, scope, hydrated)
        record = state_units.get(unit_id)
        if record and record.get("input_hash") != input_hash:
            raise DocumentDistillationError("targeted_unit_state_stale")
        status = str((record or {}).get("status") or "pending")
        if status in {"completed_with_items", "completed_no_relevant_content"}:
            candidate_path = _targeted_unit_dir(run_dir, unit_id) / "candidate_items.json"
            if not candidate_path.is_file():
                raise DocumentDistillationError("targeted_unit_artifact_missing")
            candidates = json.loads(candidate_path.read_text(encoding="utf-8"))
            if canonical_hash(candidates) != record.get("candidate_items_hash"):
                raise DocumentDistillationError("targeted_unit_artifact_drift")
            preserved_items.extend(candidates.get("items") or [])
            preserved_receipts.extend(record.get("receipt_records") or [])
            completed_unit_ids.add(unit_id)
        elif status == "failed":
            failed_unit_ids.add(unit_id)
        else:
            runnable_unit_ids.add(unit_id)
    source_units: list[SourceUnit] = []
    for block_id in sorted(block_targets):
        if not ({unit_id for _, unit_id in block_targets[block_id]} & runnable_unit_ids):
            continue
        block = blocks_by_id.get(block_id)
        if not block:
            continue
        text = str(block.get("text") or "")
        if not text:
            continue
        text_hash = str(block.get("text_hash") or sha256_uri(text))
        page_semantics = str(block.get("page_semantics") or (block.get("source_ref") or {}).get("page_semantics") or "physical_page")
        if page_semantics not in {"physical_page", "logical_partition"}:
            page_semantics = "physical_page"
        source_units.append(
            SourceUnit(
                unit_id=block_id,
                text=text,
                text_hash=text_hash,
                locator=SourceLocator(
                    locator_space="document_ir_block",
                    source_id=str(manifest["source_id"]),
                    source_version=str(manifest.get("source_document_ir_hash") or manifest.get("document_ir_hash") or ""),
                    unit_id=block_id,
                    source_text_hash=text_hash,
                    page_no=block.get("page_no"),
                    page_semantics=page_semantics,
                    structural_path=block.get("structural_path") or (block.get("source_ref") or {}).get("structural_path"),
                    parse_run_id=str(manifest.get("source_parse_run_id") or manifest.get("parse_run_id") or "") or None,
                    document_ir_hash=str(manifest.get("source_document_ir_hash") or manifest.get("document_ir_hash") or "") or None,
                ),
            )
        )
    if not source_units and not completed_unit_ids and not failed_unit_ids:
        raise DocumentDistillationError("targeted_scope_empty")

    _set_targeted_manifest_status(run_dir, manifest, "running")
    write_state(
        run_dir,
        stage="distilling",
        status="running",
        completed_units=0,
        total_units=len(source_units),
        progress_percent=20,
    )
    objective = str(scope.get("objective_text") or manifest.get("objective_text") or "").strip()
    prompt_description = (
        "Extract only statements relevant to this objective: " + objective + "\n"
        "Use exactly one class from recommendation, condition, exception, medication, lab, diagnosis, custom. "
        "The extraction text must be the shortest complete verbatim span. Put only explicitly stated fields in attributes. "
        "Never infer, summarize, or join text across source units. "
        "Return exactly one JSON object with an 'extractions' array; do not return prose or Markdown fences."
    )
    maximum_calls = max(1, len(unit_manifest.get("units") or []) * 2)
    fact_set = None
    if source_units:
        fact_set = extract_grounded_fact_set(
            source_units=source_units,
            source_scope={
                "kind": "document_targeted_derivation",
                "run_id": run_dir.name,
                "source_id": manifest["source_id"],
                "document_ir_hash": manifest.get("source_document_ir_hash"),
                "objective_hash": manifest.get("objective_hash"),
            },
            task_name=DOCUMENT_DISTILLATION_EXTRACT_TASK,
            source_context={
                "source_kind": "document_distillation",
                "source_id": run_dir.name,
                "run_id": run_dir.name,
                "config_version": int(
                    (manifest.get("registry_snapshot") or {}).get("config_version")
                ),
                "stage": "targeted_grounded_distilling",
            },
            engine="langextract",
            mode="batch",
            max_model_calls_override=maximum_calls,
            prompt_description_override=prompt_description,
        )
    expected_model = manifest.get("registry_snapshot", {}).get("distiller") or {}
    new_receipts = (
        list(fact_set.extractor.model_registry_snapshot.get("receipts") or [])
        if fact_set is not None
        else []
    )
    if any(
        str(receipt.get("provider_id") or "") != str(expected_model.get("provider_id") or "")
        or str(receipt.get("model_id") or "") != str(expected_model.get("model_id") or "")
        for receipt in new_receipts
    ):
        raise DocumentDistillationError("targeted_model_route_drift")

    prior_grounded_payload: dict[str, Any] = {}
    prior_grounded_path = run_dir / "grounded_fact_set.json"
    if prior_grounded_path.is_file():
        loaded = json.loads(prior_grounded_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            prior_grounded_payload = loaded
    completed_block_ids = {
        block_id
        for block_id, targets in block_targets.items()
        if {unit_id for _, unit_id in targets} & completed_unit_ids
    }
    preserved_facts = [
        fact
        for fact in prior_grounded_payload.get("facts") or []
        if isinstance(fact, dict)
        and fact.get("source_refs")
        and all(
            str((ref.get("locator") or {}).get("unit_id") or "") in completed_block_ids
            for ref in fact.get("source_refs") or []
            if isinstance(ref, dict)
        )
    ]
    new_payload = fact_set.model_dump(mode="json") if fact_set is not None else {}
    receipts = [*preserved_receipts, *new_receipts]
    all_block_ids = set(block_targets)
    failed_block_ids = {
        block_id
        for block_id, targets in block_targets.items()
        if targets and {unit_id for _, unit_id in targets} <= failed_unit_ids
    }
    unresolved = [
        value
        for value in prior_grounded_payload.get("unresolved") or []
        if isinstance(value, dict) and str(value.get("unit_id") or "") in failed_block_ids
    ]
    unresolved.extend(new_payload.get("unresolved") or [])
    eligible_chars = sum(
        len(str(blocks_by_id.get(block_id, {}).get("text") or ""))
        for block_id in all_block_ids
    )
    new_failed_block_ids = {
        str(value.get("unit_id") or "")
        for value in new_payload.get("unresolved") or []
        if isinstance(value, dict) and str(value.get("unit_id") or "") in all_block_ids
    }
    new_processed_block_ids = {
        unit.unit_id for unit in source_units if unit.unit_id not in new_failed_block_ids
    }
    processed_block_ids = completed_block_ids | new_processed_block_ids
    failed_block_ids = (failed_block_ids | new_failed_block_ids) - processed_block_ids
    processed_units = len(processed_block_ids)
    failed_units = len(failed_block_ids)
    complete = failed_units == 0 and processed_units == len(all_block_ids)
    extractor_payload = dict(new_payload.get("extractor") or prior_grounded_payload.get("extractor") or {})
    extractor_payload["model_registry_snapshot"] = {
        "receipts": receipts,
        "model_call_count": len(receipts),
    }
    grounded_payload = {
        "schema_version": "grounded_fact_set/v1",
        "source_scope": new_payload.get("source_scope") or prior_grounded_payload.get("source_scope") or {
            "kind": "document_targeted_derivation",
            "run_id": run_dir.name,
            "source_id": manifest["source_id"],
        },
        "extractor": extractor_payload,
        "coverage": {
            "eligible_units": len(all_block_ids),
            "processed_units": processed_units,
            "failed_units": failed_units,
            "eligible_chars": eligible_chars,
            "processed_chars": sum(
                len(str(blocks_by_id.get(block_id, {}).get("text") or ""))
                for block_id in processed_block_ids
            ),
            "complete": complete,
        },
        "facts": list(
            {
                canonical_hash(fact): fact
                for fact in [*preserved_facts, *(new_payload.get("facts") or [])]
                if isinstance(fact, dict)
            }.values()
        ),
        "unresolved": unresolved,
        "warnings": [] if complete else [{"code": "coverage_incomplete"}],
    }
    _atomic_write_json(run_dir / "grounded_fact_set.json", grounded_payload)

    verified_facts = (
        [fact for fact in fact_set.facts if fact.status == "verified" and fact.source_refs]
        if fact_set is not None
        else []
    )
    all_items: list[dict[str, Any]] = list(preserved_items)
    for fact in verified_facts:
        source_block_id = str(fact.source_refs[0].locator.unit_id)
        block = blocks_by_id.get(source_block_id)
        if not block:
            continue
        targets = [
            (node_id, unit_id)
            for node_id, unit_id in block_targets.get(source_block_id, [])
            if unit_id in runnable_unit_ids
        ]
        if not targets:
            targets = (block_targets.get(source_block_id) or [("", source_block_id)])[:1]
        for structure_node_id, unit_id in targets:
            all_items.append(
                _targeted_grounded_item(
                    manifest=manifest,
                    fact=fact,
                    blocks_by_id=blocks_by_id,
                    structure_node_id=structure_node_id,
                    unit_id=unit_id,
                )
            )
    deduped: dict[str, dict[str, Any]] = {}
    for item in all_items:
        deduped.setdefault(_targeted_candidate_dedupe_key(item), item)
    all_items = list(deduped.values())

    unresolved_ids = {
        str(value.get("unit_id") or "")
        for value in (fact_set.unresolved if fact_set is not None else [])
        if isinstance(value, dict)
    }
    items_by_node: dict[str, list[dict[str, Any]]] = {}
    for item in all_items:
        items_by_node.setdefault(str(item.get("structure_node_id") or ""), []).append(item)
    receipts_by_block: dict[str, list[dict[str, Any]]] = {}
    for receipt in receipts:
        receipts_by_block.setdefault(str(receipt.get("unit_id") or ""), []).append(receipt)
    for unit_stub in unit_manifest.get("units") or []:
        hydrated = _hydrate_targeted_unit(unit_stub, blocks_by_id)
        unit_id = str(unit_stub.get("unit_id") or "")
        node_id = str(unit_stub.get("structure_node_id") or "")
        evidence_ids = {str(value) for value in unit_stub.get("evidence_block_ids") or []}
        existing_record = state_units.get(unit_id)
        existing_status = str((existing_record or {}).get("status") or "pending")
        if existing_status in {"completed_with_items", "completed_no_relevant_content", "failed"}:
            continue
        failed_ids = sorted(evidence_ids & unresolved_ids)
        unit_items = [
            item
            for item in items_by_node.get(node_id, [])
            if str(item.get("unit_id") or "") == unit_id
            and str(item.get("source_refs", [{}])[0].get("source_chunk_id") or "") in evidence_ids
        ]
        unit_receipts = [receipt for block_id in evidence_ids for receipt in receipts_by_block.get(block_id, [])]
        candidate_path = _targeted_unit_dir(run_dir, unit_id) / "candidate_items.json"
        candidates = {"items": unit_items}
        _atomic_write_json(candidate_path, candidates)
        state_units[unit_id] = {
            "unit_id": unit_id,
            "structure_node_id": node_id,
            "input_hash": _targeted_unit_input_hash(manifest, scope, hydrated),
            "status": "failed" if failed_ids else "completed_with_items" if unit_items else "completed_no_relevant_content",
            "normal_receipt_hash": "",
            "repair_receipt_hash": "",
            "normal_receipt_path": "",
            "repair_receipt_path": "",
            "call_count": len(unit_receipts),
            "candidate_item_ids": [str(item["item_id"]) for item in unit_items],
            "candidate_items_path": str(candidate_path.relative_to(run_dir)),
            "candidate_items_hash": canonical_hash(candidates),
            "receipt_records": unit_receipts,
            "error_code": "grounded_extraction_unit_failed" if failed_ids else "",
            "failed_source_unit_ids": failed_ids,
        }
    _write_targeted_unit_state(run_dir, state)

    node_units: dict[str, list[dict[str, Any]]] = {}
    for unit_stub in unit_manifest.get("units") or []:
        node_units.setdefault(str(unit_stub.get("structure_node_id") or ""), []).append(
            state_units.get(str(unit_stub.get("unit_id") or ""), {})
        )
    node_results = {}
    for node_id, records in node_units.items():
        failed_records = [record for record in records if record.get("status") == "failed"]
        unit_receipts = [
            receipt
            for record in records
            for receipt in record.get("receipt_records") or []
            if isinstance(receipt, dict)
        ]
        node_results[node_id] = {
            "model_call_ids": [
                str(value.get("audit_call_id") or "")
                for value in unit_receipts
                if value.get("audit_call_id")
            ],
            "continuation_count": 0,
            "coverage_blocked": bool(failed_records),
            "reason": "targeted_unit_failed" if failed_records else "",
            "completed_no_relevant_content": bool(records) and all(
                record.get("status") == "completed_no_relevant_content"
                for record in records
            ),
        }

    ledger = _targeted_coverage_ledger(structure_map, scope, all_items, node_results)
    ledger["grounded_extraction"] = {
        "coverage": grounded_payload.get("coverage"),
        "fact_count": len(grounded_payload["facts"]),
        "verified_fact_count": sum(1 for fact in grounded_payload["facts"] if fact.get("status") == "verified"),
        "review_required_fact_count": sum(1 for fact in grounded_payload["facts"] if fact.get("status") == "review_required"),
        "extractor": "grounded",
    }
    ledger["coverage_hash"] = canonical_hash({key: value for key, value in ledger.items() if key != "coverage_hash"})
    _atomic_write_json(run_dir / "coverage_ledger.json", ledger)
    ordered_receipts = sorted(receipts, key=lambda value: (str(value.get("unit_id") or ""), str(value.get("audit_call_id") or "")))
    ordered_items = sorted(
        all_items,
        key=lambda item: (
            str(item.get("structure_node_id") or ""),
            str(item.get("item_id") or ""),
        ),
    )
    aggregate_receipt = {
        "schema_version": "document_distillation_aggregate_receipt/targeted-grounded-v1",
        "artifact_kind": "derived_scope_aggregate",
        "artifact_mode": SCOPE_ARTIFACT_MODE,
        "scope_hash": scope["scope_hash"],
        "coverage_hash": ledger["coverage_hash"],
        "distillation_session_id": f"dds_{uuid.uuid4().hex}",
        "distillation_output_hash": canonical_hash({"items": ordered_items, "receipts": ordered_receipts}),
        "unit_call_set_hash": canonical_hash(ordered_receipts),
        "resolved_distiller_identities": sorted({f"{value.get('provider_id')}:{value.get('model_id')}" for value in ordered_receipts}),
        "unit_provenance": ordered_receipts,
        "unit_count": len(source_units),
        "model_call_count": len(ordered_receipts),
        "extraction_engine": "grounded",
        "created_at": utc_now(),
    }
    aggregate_artifact = {
        "schema_version": "document_distillation_aggregate_artifact/targeted-grounded-v1",
        "artifact_kind": "derived_scope_aggregate",
        "artifact_mode": SCOPE_ARTIFACT_MODE,
        "source_id": manifest["source_id"],
        "scope_hash": scope["scope_hash"],
        "coverage_hash": ledger["coverage_hash"],
        "extraction_engine": "grounded",
        "items": ordered_items,
    }
    _atomic_write_json(run_dir / "aggregate_artifact.json", aggregate_artifact)
    _atomic_write_json(run_dir / "aggregate_receipt.json", aggregate_receipt)
    _write_common_artifacts(run_dir, manifest, aggregate_artifact["items"], aggregate_receipt)
    manifest = load_manifest(run_dir)
    if not ledger["review_ready"]:
        _set_targeted_manifest_status(run_dir, manifest, "partially_failed")
        write_state(
            run_dir,
            stage="coverage_blocked",
            status="blocked",
            completed_units=grounded_payload["coverage"]["processed_units"],
            total_units=grounded_payload["coverage"]["eligible_units"],
            progress_percent=65,
            stage_output_hash=ledger["coverage_hash"],
            error_code="targeted_units_incomplete",
            retryable=True,
        )
        return {"item_count": len(all_items), "review_ready": False, "coverage": ledger["metrics"], **aggregate_receipt}
    _set_targeted_manifest_status(run_dir, manifest, "review_pending")
    write_state(
        run_dir,
        stage="awaiting_human_review",
        status="waiting",
        completed_units=grounded_payload["coverage"]["processed_units"],
        total_units=grounded_payload["coverage"]["eligible_units"],
        progress_percent=70,
        stage_output_hash=aggregate_receipt["distillation_output_hash"],
        error_code="",
        retryable=False,
    )
    return {"item_count": len(all_items), "review_ready": True, "coverage": ledger["metrics"], **aggregate_receipt}


def _set_targeted_manifest_status(run_dir: Path, manifest: dict[str, Any], status: str) -> None:
    manifest["targeted_status"] = status
    manifest["targeted_status_updated_at"] = utc_now()
    _atomic_write_json(run_dir / "source_manifest.json", manifest)


def _run_targeted_distillation_sync(
    run_dir: Path,
    *,
    call_fn: Callable[..., tuple[dict[str, Any], ChatCompletionReceipt]],
) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    distiller, reviewer, snapshots = resolve_attempt_targets(manifest)
    if reviewer is not None:
        raise DocumentDistillationError("targeted_reviewer_model_forbidden")
    if snapshots != manifest.get("registry_snapshot"):
        raise DocumentDistillationError("registry_snapshot_stale")
    model_identity = " ".join(
        str((snapshots.get("distiller") or {}).get(key) or "")
        for key in ("model_id", "model_alias", "model_name")
    ).casefold()
    if is_forbidden_model(model_identity):
        raise DocumentDistillationError("targeted_model_forbidden")
    if str(manifest.get("extraction_engine") or "current") == "langextract":
        return _run_targeted_grounded_distillation_sync(run_dir)
    structural_packet, structure_map = load_structure_artifacts(run_dir)
    scope = json.loads((run_dir / "scope_contract.json").read_text(encoding="utf-8"))
    unit_manifest = json.loads((run_dir / "unit_manifest.json").read_text(encoding="utf-8"))

    prompt = _load_prompt(ROOT / manifest["prompt_path"])
    blocks_by_id = {
        str(block["block_id"]): block for block in structural_packet.get("blocks") or []
    }
    state = _load_targeted_unit_state(run_dir, manifest)
    state_units = state.setdefault("units", {})
    _set_targeted_manifest_status(run_dir, manifest, "running")
    write_state(
        run_dir,
        stage="distilling",
        status="running",
        completed_units=0,
        total_units=len(unit_manifest["units"]),
        progress_percent=20,
    )
    all_items: list[dict[str, Any]] = []
    call_receipts: list[dict[str, Any]] = []
    node_units: dict[str, list[dict[str, Any]]] = {}

    for unit_index, unit_stub in enumerate(unit_manifest["units"], start=1):
        unit = _hydrate_targeted_unit(unit_stub, blocks_by_id)
        input_hash = _targeted_unit_input_hash(manifest, scope, unit)
        unit_id = str(unit["unit_id"])
        record = state_units.get(unit_id)
        if record and record.get("input_hash") != input_hash:
            raise DocumentDistillationError("targeted_unit_state_stale")
        if not record:
            record = {
                "unit_id": unit_id,
                "structure_node_id": unit["structure_node_id"],
                "input_hash": input_hash,
                "status": "pending",
                "normal_receipt_hash": "",
                "repair_receipt_hash": "",
                "normal_receipt_path": "",
                "repair_receipt_path": "",
                "call_count": 0,
                "candidate_item_ids": [],
                "candidate_items_path": "",
                "candidate_items_hash": "",
                "receipt_records": [],
                "error_code": "",
            }
            state_units[unit_id] = record
            _write_targeted_unit_state(run_dir, state)
        node_units.setdefault(str(unit["structure_node_id"]), []).append(record)

        candidate_path = _targeted_unit_dir(run_dir, unit_id) / "candidate_items.json"
        completed = record.get("status") in {
            "completed_with_items",
            "completed_no_relevant_content",
        }
        if completed:
            if not candidate_path.is_file():
                raise DocumentDistillationError("targeted_unit_artifact_missing")
            candidates = json.loads(candidate_path.read_text(encoding="utf-8"))
            if canonical_hash(candidates) != record.get("candidate_items_hash"):
                raise DocumentDistillationError("targeted_unit_artifact_drift")
            all_items.extend(candidates.get("items") or [])
            call_receipts.extend(record.get("receipt_records") or [])
        elif int(record.get("call_count") or 0) >= 2:
            record["status"] = "failed"
            record["error_code"] = record.get("error_code") or "targeted_unit_call_limit"
            _write_targeted_unit_state(run_dir, state)
        else:
            validation_feedback = ""
            parsed_items: list[dict[str, Any]] | None = None
            while int(record.get("call_count") or 0) < 2 and parsed_items is None:
                call_index = int(record.get("call_count") or 0) + 1
                audit_unit_id = f"{unit_id}:call:{call_index}"
                call_dir = _targeted_unit_dir(run_dir, unit_id) / "calls" / str(call_index)
                raw_path = call_dir / "raw_model_output.md"
                receipt_path = call_dir / "model_receipt.json"
                record["status"] = "running"
                record["call_count"] = call_index
                record["error_code"] = ""
                _write_targeted_unit_state(run_dir, state)
                try:
                    if raw_path.is_file() and receipt_path.is_file():
                        receipt_payload = json.loads(receipt_path.read_text(encoding="utf-8"))
                        if receipt_payload.get("raw_output_hash") != sha256_uri(raw_path.read_bytes()):
                            raise DocumentDistillationError("raw_output_hash_mismatch")
                        _verify_audit(receipt_payload, run_dir.name, audit_unit_id)
                        raw_text = raw_path.read_text(encoding="utf-8")
                    else:
                        context = {
                            **distiller.source_context,
                            "source_id": run_dir.name,
                            "run_id": run_dir.name,
                            "unit_id": audit_unit_id,
                            "stage": "targeted_distilling",
                        }
                        _data, receipt = call_fn(
                            dataclasses.replace(distiller, source_context=context),
                            messages=[
                                {
                                    "role": "system",
                                    "content": _scope_prompt_for_unit(unit, prompt),
                                },
                                {
                                    "role": "user",
                                    "content": _scope_unit_user_content(
                                        manifest,
                                        scope,
                                        unit,
                                        continuation_index=call_index,
                                        prior_source_record_ids=[],
                                        max_calls=1,
                                        validation_feedback=validation_feedback,
                                    ),
                                },
                            ],
                            max_tokens=int(
                                getattr(
                                    get_settings(),
                                    "document_distillation_unit_output_tokens",
                                    2500,
                                )
                            ),
                            response_format={"type": "json_object"},
                        )
                        raw_text = receipt.assistant_content
                        if not raw_text:
                            raise DocumentDistillationError("model_output_empty")
                        _atomic_write_text(raw_path, raw_text)
                        receipt_payload = _receipt_payload(
                            receipt,
                            raw_hash=sha256_uri(raw_path.read_bytes()),
                            packet_unit_hash=input_hash,
                            unit_id=audit_unit_id,
                            stage="targeted_distilling",
                        )
                        _atomic_write_json(receipt_path, receipt_payload)
                        _verify_audit(receipt_payload, run_dir.name, audit_unit_id)
                    receipt_record = {
                        "unit_id": audit_unit_id,
                        "structure_node_id": unit["structure_node_id"],
                        "receipt_relpath": str(receipt_path.relative_to(run_dir)),
                        "raw_output_relpath": str(raw_path.relative_to(run_dir)),
                        "raw_output_hash": receipt_payload["raw_output_hash"],
                        "receipt_hash": sha256_uri(receipt_path.read_bytes()),
                        "logical_call_id": receipt_payload["logical_call_id"],
                        "audit_call_id": receipt_payload["audit_call_id"],
                        "provider_id": receipt_payload["provider_id"],
                        "model_id": receipt_payload["model_id"],
                        "request_hash": receipt_payload["request_hash"],
                    }
                    prior_receipts = [
                        value
                        for value in record.get("receipt_records") or []
                        if value.get("unit_id") != audit_unit_id
                    ]
                    record["receipt_records"] = [*prior_receipts, receipt_record]
                    if call_index == 1:
                        record["normal_receipt_hash"] = receipt_record["receipt_hash"]
                        record["normal_receipt_path"] = receipt_record["receipt_relpath"]
                    else:
                        record["repair_receipt_hash"] = receipt_record["receipt_hash"]
                        record["repair_receipt_path"] = receipt_record["receipt_relpath"]
                    parsed_items, _node_complete = _parse_scope_unit_items(
                        manifest,
                        unit,
                        raw_text,
                    )
                except DocumentDistillationError as exc:
                    repairable = exc.code.startswith("evidence_span_") or exc.code in {
                        "model_output_json_invalid",
                        "model_output_schema_invalid",
                        "candidate_evidence_spans_missing",
                        "candidate_evidence_span_invalid",
                        "candidate_evidence_block_not_eligible",
                        "candidate_evidence_fragment_mismatch",
                        "candidate_source_block_unknown",
                        "candidate_claim_empty",
                    }
                    record["error_code"] = exc.code
                    _write_targeted_unit_state(run_dir, state)
                    if not repairable or call_index >= 2:
                        break
                    validation_feedback = (
                        f"The previous response failed server validation with {exc.code}. "
                        "Return one complete JSON object. Correct only the schema or evidence "
                        "references; do not broaden the requested scope."
                    )
                except Exception as exc:  # noqa: BLE001
                    record["error_code"] = f"model_call_failed:{type(exc).__name__}"
                    _write_targeted_unit_state(run_dir, state)
                    break
            if parsed_items is None:
                record["status"] = "failed"
                _write_targeted_unit_state(run_dir, state)
            else:
                candidates = {"items": parsed_items}
                _atomic_write_json(candidate_path, candidates)
                record["candidate_items_path"] = str(candidate_path.relative_to(run_dir))
                record["candidate_items_hash"] = canonical_hash(candidates)
                record["candidate_item_ids"] = [
                    str(item["item_id"]) for item in parsed_items
                ]
                record["status"] = (
                    "completed_with_items"
                    if parsed_items
                    else "completed_no_relevant_content"
                )
                record["error_code"] = ""
                _write_targeted_unit_state(run_dir, state)
                all_items.extend(parsed_items)
                call_receipts.extend(record.get("receipt_records") or [])
        completed_count = sum(
            1
            for value in state_units.values()
            if value.get("status")
            in {"completed_with_items", "completed_no_relevant_content"}
        )
        write_state(
            run_dir,
            stage="distilling",
            status="running",
            completed_units=completed_count,
            total_units=len(unit_manifest["units"]),
            progress_percent=20
            + int(45 * completed_count / max(1, len(unit_manifest["units"]))),
        )

    deduped: dict[str, dict[str, Any]] = {}
    for item in all_items:
        deduped.setdefault(_targeted_candidate_dedupe_key(item), item)
    all_items = list(deduped.values())
    node_results: dict[str, dict[str, Any]] = {}
    for node_id, records in node_units.items():
        failed = [record for record in records if record.get("status") == "failed"]
        receipts = [
            str(value.get("audit_call_id") or "")
            for record in records
            for value in record.get("receipt_records") or []
            if str(value.get("audit_call_id") or "")
        ]
        node_results[node_id] = {
            "model_call_ids": receipts,
            "continuation_count": sum(max(0, int(record.get("call_count") or 0) - 1) for record in records),
            "coverage_blocked": bool(failed),
            "reason": "targeted_unit_failed" if failed else "",
            "completed_no_relevant_content": all(
                record.get("status") == "completed_no_relevant_content"
                for record in records
            ),
        }
    ledger = _targeted_coverage_ledger(
        structure_map,
        scope,
        all_items,
        node_results,
    )
    _atomic_write_json(run_dir / "coverage_ledger.json", ledger)
    ordered_receipts = sorted(
        {
            str(value.get("audit_call_id")): value
            for value in call_receipts
            if value.get("audit_call_id")
        }.values(),
        key=lambda value: str(value.get("unit_id") or ""),
    )
    distillation_output_hash = canonical_hash(ordered_receipts)
    unit_call_set_hash = canonical_hash(
        [
            {
                key: value.get(key)
                for key in (
                    "unit_id",
                    "logical_call_id",
                    "audit_call_id",
                    "provider_id",
                    "model_id",
                )
            }
            for value in ordered_receipts
        ]
    )
    aggregate_receipt = {
        "schema_version": "document_distillation_aggregate_receipt/targeted-v1",
        "artifact_kind": "derived_scope_aggregate",
        "artifact_mode": SCOPE_ARTIFACT_MODE,
        "scope_hash": scope["scope_hash"],
        "coverage_hash": ledger["coverage_hash"],
        "distillation_session_id": f"dds_{uuid.uuid4().hex}",
        "distillation_output_hash": distillation_output_hash,
        "unit_call_set_hash": unit_call_set_hash,
        "resolved_distiller_identities": sorted(
            {
                f"{value['provider_id']}:{value['model_id']}"
                for value in ordered_receipts
            }
        ),
        "unit_provenance": ordered_receipts,
        "unit_count": len(unit_manifest["units"]),
        "model_call_count": len(ordered_receipts),
        "created_at": utc_now(),
    }
    aggregate_artifact = {
        "schema_version": "document_distillation_aggregate_artifact/targeted-v1",
        "artifact_kind": "derived_scope_aggregate",
        "artifact_mode": SCOPE_ARTIFACT_MODE,
        "source_id": manifest["source_id"],
        "scope_hash": scope["scope_hash"],
        "coverage_hash": ledger["coverage_hash"],
        "items": sorted(
            all_items,
            key=lambda item: (
                str(item.get("structure_node_id") or ""),
                str(item.get("item_id") or ""),
            ),
        ),
    }
    _atomic_write_json(run_dir / "aggregate_artifact.json", aggregate_artifact)
    _atomic_write_json(run_dir / "aggregate_receipt.json", aggregate_receipt)
    _write_common_artifacts(
        run_dir,
        manifest,
        aggregate_artifact["items"],
        aggregate_receipt,
    )
    manifest = load_manifest(run_dir)
    if not ledger["review_ready"]:
        _set_targeted_manifest_status(run_dir, manifest, "partially_failed")
        write_state(
            run_dir,
            stage="coverage_blocked",
            status="blocked",
            progress_percent=65,
            stage_output_hash=ledger["coverage_hash"],
            error_code="targeted_units_incomplete",
            retryable=True,
        )
        return {
            "item_count": len(all_items),
            "review_ready": False,
            "coverage": ledger["metrics"],
            **aggregate_receipt,
        }
    _set_targeted_manifest_status(run_dir, manifest, "review_pending")
    write_state(
        run_dir,
        stage="awaiting_human_review",
        status="waiting",
        progress_percent=70,
        stage_output_hash=distillation_output_hash,
        error_code="",
        retryable=False,
    )
    return {
        "item_count": len(all_items),
        "review_ready": True,
        "coverage": ledger["metrics"],
        **aggregate_receipt,
    }


def _run_scope_distillation_sync(
    run_dir: Path,
    *,
    call_fn: Callable[..., tuple[dict[str, Any], ChatCompletionReceipt]],
) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    structural_packet, structure_map = load_structure_artifacts(run_dir)
    scope = json.loads((run_dir / "scope_contract.json").read_text(encoding="utf-8"))
    unit_manifest = json.loads((run_dir / "unit_manifest.json").read_text(encoding="utf-8"))
    distiller, reviewer, snapshots = resolve_attempt_targets(manifest)
    if snapshots != manifest.get("registry_snapshot"):
        raise DocumentDistillationError("registry_snapshot_stale")
    prompt = _load_prompt(ROOT / manifest["prompt_path"])
    blocks_by_id = {str(block["block_id"]): block for block in structural_packet["blocks"]}
    attempt_no = int(load_state(run_dir).get("attempt_no") or 1)
    structure_node_attempts = {
        str(key): int(value)
        for key, value in (manifest.get("structure_node_attempts") or {}).items()
    }
    default_max_calls = int(getattr(get_settings(), "document_distillation_max_node_calls", 4))
    all_items: list[dict[str, Any]] = []
    call_receipts: list[dict[str, Any]] = []
    node_results: dict[str, dict[str, Any]] = {}
    write_state(run_dir, stage="distilling", status="running", total_units=len(unit_manifest["units"]), progress_percent=20)
    for unit_index, unit_stub in enumerate(unit_manifest["units"], start=1):
        unit = {**unit_stub, "blocks": [blocks_by_id[value] for value in unit_stub["block_ids"] if value in blocks_by_id]}
        unit_prompt = _scope_prompt_for_unit(unit, prompt)
        all_fragments = [
            fragment
            for block_id in unit["evidence_block_ids"]
            for fragment in scope_engine.build_evidence_fragments(blocks_by_id[block_id])
            if block_id in blocks_by_id
        ]
        selected_fragment_ids = set(unit.get("evidence_fragment_ids") or [])
        unit["evidence_fragments"] = [
            fragment for fragment in all_fragments if not selected_fragment_ids or fragment["evidence_span_id"] in selected_fragment_ids
        ]
        prior_ids: list[str] = []
        model_call_ids: list[str] = []
        validation_feedback = ""
        validation_errors: list[str] = []
        node_complete = False
        unit_attempt_no = structure_node_attempts.get(unit["structure_node_id"], 1)
        unit_max_calls = _scope_unit_max_calls(unit, default_max_calls)
        unit_call_limit = unit_max_calls
        validation_repair_calls = 0
        call_index = 1
        while call_index <= unit_call_limit:
            audit_unit_id = f"{unit['unit_id']}:call:{call_index}"
            call_dir = run_dir / "attempts" / str(unit_attempt_no) / "units" / unit["unit_id"].replace("sha256:", "") / "calls" / str(call_index)
            raw_path = call_dir / "raw_model_output.md"
            receipt_path = call_dir / "model_receipt.json"
            if raw_path.exists() and receipt_path.exists():
                receipt_payload = json.loads(receipt_path.read_text(encoding="utf-8"))
                if receipt_payload.get("raw_output_hash") != sha256_uri(raw_path.read_bytes()):
                    raise DocumentDistillationError("raw_output_hash_mismatch")
                _verify_audit(receipt_payload, run_dir.name, audit_unit_id)
                raw_text = raw_path.read_text(encoding="utf-8")
            else:
                context = {
                    **distiller.source_context,
                    "source_id": run_dir.name,
                    "run_id": run_dir.name,
                    "unit_id": audit_unit_id,
                    "stage": "distilling",
                }
                _data, receipt = call_fn(
                    dataclasses.replace(distiller, source_context=context),
                    messages=[
                        {"role": "system", "content": unit_prompt},
                        {
                            "role": "user",
                            "content": _scope_unit_user_content(
                                manifest,
                                scope,
                                unit,
                                continuation_index=call_index,
                                prior_source_record_ids=prior_ids,
                                max_calls=unit_max_calls,
                                validation_feedback=validation_feedback,
                            ),
                        },
                    ],
                    max_tokens=int(getattr(get_settings(), "document_distillation_unit_output_tokens", 2500)),
                    response_format={"type": "json_object"},
                )
                raw_text = receipt.assistant_content
                if not raw_text:
                    raise DocumentDistillationError("model_output_empty")
                _atomic_write_text(raw_path, raw_text)
                receipt_payload = _receipt_payload(
                    receipt,
                    raw_hash=sha256_uri(raw_path.read_bytes()),
                    packet_unit_hash=canonical_hash(unit),
                    unit_id=audit_unit_id,
                    stage="distilling",
                )
                _atomic_write_json(receipt_path, receipt_payload)
                _verify_audit(receipt_payload, run_dir.name, audit_unit_id)
            try:
                parsed_items, node_complete = _parse_scope_unit_items(manifest, unit, raw_text)
                validation_feedback = ""
            except DocumentDistillationError as exc:
                if not exc.code.startswith("evidence_span_") and exc.code not in {
                    "model_output_json_invalid",
                    "model_output_schema_invalid",
                    "candidate_evidence_spans_missing",
                    "candidate_evidence_span_invalid",
                    "candidate_evidence_block_not_eligible",
                    "candidate_evidence_fragment_mismatch",
                    "candidate_source_block_unknown",
                    "candidate_claim_empty",
                }:
                    raise
                parsed_items = []
                node_complete = False
                validation_errors.append(exc.code)
                if validation_repair_calls < MAX_SCOPE_VALIDATION_REPAIR_CALLS:
                    validation_repair_calls += 1
                    unit_call_limit += 1
                validation_feedback = (
                    "The previous response was truncated or not valid JSON. Return one complete JSON object only. "
                    "Return at most 3 concise items in this call so the JSON safely fits the output budget, set node_complete=false when eligible claims remain, "
                    "and let the next continuation call extract the rest. Do not attempt to fit every remaining claim into this response."
                    if exc.code in {"model_output_json_invalid", "model_output_schema_invalid"}
                    else (
                        f"The previous response failed server evidence validation with {exc.code}. "
                        "Return the same eligible claims again, but copy shorter literal quote_text substrings from evidence-eligible blocks. "
                        "Preserve every PDF line break and punctuation exactly; do not join split words."
                    )
                )
            existing_ids = set(prior_ids)
            for item in parsed_items:
                if item["source_record_id"] not in existing_ids:
                    all_items.append(item)
                    prior_ids.append(item["source_record_id"])
                    existing_ids.add(item["source_record_id"])
            model_call_ids.append(str(receipt_payload["audit_call_id"]))
            call_receipts.append(
                {
                    "unit_id": audit_unit_id,
                    "structure_node_id": unit["structure_node_id"],
                    "receipt_relpath": str(receipt_path.relative_to(run_dir)),
                    "raw_output_relpath": str(raw_path.relative_to(run_dir)),
                    "raw_output_hash": receipt_payload["raw_output_hash"],
                    "receipt_hash": sha256_uri(receipt_path.read_bytes()),
                    "logical_call_id": receipt_payload["logical_call_id"],
                    "audit_call_id": receipt_payload["audit_call_id"],
                    "provider_id": receipt_payload["provider_id"],
                    "model_id": receipt_payload["model_id"],
                    "request_hash": receipt_payload["request_hash"],
                }
            )
            if node_complete:
                break
            call_index += 1
        node_result = node_results.setdefault(
            unit["structure_node_id"],
            {"model_call_ids": [], "continuation_count": 0, "coverage_blocked": False, "reason": "", "validation_errors": []},
        )
        node_result["model_call_ids"].extend(model_call_ids)
        node_result["continuation_count"] += max(0, len(model_call_ids) - 1)
        node_result["validation_errors"].extend(validation_errors)
        if not node_complete:
            node_result["coverage_blocked"] = True
            node_result["reason"] = "continuation_limit"
        write_state(
            run_dir,
            stage="distilling",
            status="running",
            completed_units=unit_index,
            total_units=len(unit_manifest["units"]),
            progress_percent=20 + int(45 * unit_index / max(1, len(unit_manifest["units"]))),
        )
    ledger = scope_engine.build_coverage_ledger(structure_map, scope, all_items, node_results)
    _atomic_write_json(run_dir / "coverage_ledger.json", ledger)
    source_coverage_path = run_dir / "source_coverage_ledger.json"
    if source_coverage_path.exists() and manifest.get("parse_run_id"):
        source_coverage = json.loads(source_coverage_path.read_text(encoding="utf-8"))
        expected_state_hash = str(source_coverage.get("coverage_state_hash") or "")
        source_coverage = source_coverage_engine.backfill_extracted_units(source_coverage, all_items)
        with get_conn() as conn:
            try:
                parse_orchestrator.persist_coverage_ledger(
                    conn,
                    parse_run_id=str(manifest["parse_run_id"]),
                    ledger=source_coverage,
                    expected_coverage_state_hash=expected_state_hash,
                )
            except parse_orchestrator.DocumentParseOrchestratorError as exc:
                raise DocumentDistillationError(str(exc)) from exc
            conn.commit()
        _atomic_write_json(source_coverage_path, source_coverage)
        manifest["coverage_state_hash"] = source_coverage["coverage_state_hash"]
        _atomic_write_json(run_dir / "source_manifest.json", manifest)
    ordered = sorted(call_receipts, key=lambda value: value["unit_id"])
    distillation_output_hash = canonical_hash(ordered)
    unit_call_set_hash = canonical_hash(
        [{key: value[key] for key in ("unit_id", "logical_call_id", "audit_call_id", "provider_id", "model_id")} for value in ordered]
    )
    aggregate_receipt = {
        "schema_version": "document_distillation_aggregate_receipt/scope-v1",
        "artifact_kind": "derived_scope_aggregate",
        "artifact_mode": SCOPE_ARTIFACT_MODE,
        "scope_hash": scope["scope_hash"],
        "coverage_hash": ledger["coverage_hash"],
        "distillation_session_id": f"dds_{uuid.uuid4().hex}",
        "distillation_output_hash": distillation_output_hash,
        "unit_call_set_hash": unit_call_set_hash,
        "resolved_distiller_identities": sorted({f"{value['provider_id']}:{value['model_id']}" for value in ordered}),
        "unit_provenance": ordered,
        "unit_count": len(unit_manifest["units"]),
        "model_call_count": len(ordered),
        "created_at": utc_now(),
    }
    aggregate_artifact = {
        "schema_version": "document_distillation_aggregate_artifact/scope-v1",
        "artifact_kind": "derived_scope_aggregate",
        "artifact_mode": SCOPE_ARTIFACT_MODE,
        "source_id": manifest["source_id"],
        "scope_hash": scope["scope_hash"],
        "coverage_hash": ledger["coverage_hash"],
        "items": sorted(all_items, key=lambda item: (item["structure_node_id"], item["item_id"])),
    }
    _atomic_write_json(run_dir / "aggregate_artifact.json", aggregate_artifact)
    _atomic_write_json(run_dir / "aggregate_receipt.json", aggregate_receipt)
    _write_common_artifacts(run_dir, manifest, aggregate_artifact["items"], aggregate_receipt)
    if not ledger["review_ready"]:
        write_state(
            run_dir,
            stage="coverage_blocked",
            status="blocked",
            progress_percent=68,
            stage_output_hash=ledger["coverage_hash"],
            error_code="coverage_gate_failed",
            retryable=False,
        )
        return {"item_count": len(all_items), "review_ready": False, "coverage": ledger["metrics"], **aggregate_receipt}
    if reviewer is not None:
        run_reviewer_suggestions_sync(run_dir, reviewer, call_fn=call_fn)
    write_state(
        run_dir,
        stage="awaiting_human_review",
        status="waiting",
        progress_percent=70,
        stage_output_hash=distillation_output_hash,
        error_code="",
        retryable=False,
    )
    return {"item_count": len(all_items), "review_ready": True, "coverage": ledger["metrics"], **aggregate_receipt}


def run_distillation_sync(
    run_dir: Path,
    *,
    call_fn: Callable[..., tuple[dict[str, Any], ChatCompletionReceipt]] = post_chat_completion_to_target_with_receipt,
) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    if manifest.get("run_kind") == "targeted_derivation":
        return _run_targeted_distillation_sync(run_dir, call_fn=call_fn)
    if manifest.get("artifact_mode") == SCOPE_ARTIFACT_MODE:
        return _run_scope_distillation_sync(run_dir, call_fn=call_fn)
    packet = json.loads((run_dir / "source_packet.json").read_text(encoding="utf-8"))
    unit_manifest = json.loads((run_dir / "unit_manifest.json").read_text(encoding="utf-8"))
    distiller, reviewer, snapshots = resolve_attempt_targets(manifest)
    if snapshots != manifest.get("registry_snapshot"):
        raise DocumentDistillationError("registry_snapshot_stale")
    prompt = _load_prompt(ROOT / manifest["prompt_path"])
    blocks_by_id = {block["block_id"]: block for block in packet["blocks"]}
    unit_receipts: list[dict[str, Any]] = []
    all_items: list[dict[str, Any]] = []
    attempt_no = int(load_state(run_dir).get("attempt_no") or 1)
    write_state(run_dir, stage="distilling", status="running", total_units=len(unit_manifest["units"]), progress_percent=20)
    for index, unit_stub in enumerate(unit_manifest["units"], start=1):
        unit = {**unit_stub, "blocks": [blocks_by_id[block_id] for block_id in unit_stub["block_ids"]]}
        unit_dir = run_dir / "attempts" / str(attempt_no) / "units" / unit["unit_id"].replace("sha256:", "")
        raw_path = unit_dir / "raw_model_output.md"
        receipt_path = unit_dir / "model_receipt.json"
        if raw_path.exists() and receipt_path.exists():
            receipt_payload = json.loads(receipt_path.read_text(encoding="utf-8"))
            if receipt_payload.get("raw_output_hash") != sha256_uri(raw_path.read_bytes()):
                raise DocumentDistillationError("raw_output_hash_mismatch")
            _verify_audit(receipt_payload, run_dir.name, unit["unit_id"])
            raw_text = raw_path.read_text(encoding="utf-8")
        else:
            context = {
                **distiller.source_context,
                "source_id": run_dir.name,
                "run_id": run_dir.name,
                "unit_id": unit["unit_id"],
                "stage": "distilling",
            }
            target = dataclasses.replace(distiller, source_context=context)
            _data, receipt = call_fn(
                target,
                messages=[{"role": "system", "content": prompt}, {"role": "user", "content": _unit_user_content(manifest, unit)}],
                max_tokens=int(getattr(get_settings(), "document_distillation_unit_output_tokens", 2500)),
                response_format={"type": "json_object"},
            )
            raw_text = receipt.assistant_content
            if not raw_text:
                raise DocumentDistillationError("model_output_empty")
            _atomic_write_text(raw_path, raw_text)
            receipt_payload = _receipt_payload(
                receipt,
                raw_hash=sha256_uri(raw_path.read_bytes()),
                packet_unit_hash=canonical_hash(unit),
                unit_id=unit["unit_id"],
                stage="distilling",
            )
            _atomic_write_json(receipt_path, receipt_payload)
            _verify_audit(receipt_payload, run_dir.name, unit["unit_id"])
        all_items.extend(_parse_unit_items(manifest, unit, raw_text))
        receipt_file_hash = sha256_uri(receipt_path.read_bytes())
        unit_receipts.append({
            "unit_id": unit["unit_id"],
            "raw_output_hash": receipt_payload["raw_output_hash"],
            "receipt_hash": receipt_file_hash,
            "logical_call_id": receipt_payload["logical_call_id"],
            "audit_call_id": receipt_payload["audit_call_id"],
            "provider_id": receipt_payload["provider_id"],
            "model_id": receipt_payload["model_id"],
            "request_hash": receipt_payload["request_hash"],
        })
        write_state(
            run_dir,
            stage="distilling",
            status="running",
            completed_units=index,
            total_units=len(unit_manifest["units"]),
            progress_percent=20 + int(45 * index / max(1, len(unit_manifest["units"]))),
        )
    ordered = sorted(unit_receipts, key=lambda value: value["unit_id"])
    distillation_output_hash = canonical_hash(ordered)
    unit_call_set_hash = canonical_hash(
        [{key: value[key] for key in ("unit_id", "logical_call_id", "audit_call_id", "provider_id", "model_id")} for value in ordered]
    )
    aggregate_receipt = {
        "schema_version": "document_distillation_aggregate_receipt/v3c",
        "artifact_kind": "derived_multi_unit_aggregate",
        "artifact_mode": ARTIFACT_MODE,
        "distillation_session_id": f"dds_{uuid.uuid4().hex}",
        "distillation_output_hash": distillation_output_hash,
        "unit_call_set_hash": unit_call_set_hash,
        "resolved_distiller_identities": sorted({f"{value['provider_id']}:{value['model_id']}" for value in ordered}),
        "unit_provenance": ordered,
        "unit_count": len(ordered),
        "created_at": utc_now(),
    }
    aggregate_artifact = {
        "schema_version": "document_distillation_aggregate_artifact/v3c",
        "artifact_kind": "derived_multi_unit_aggregate",
        "artifact_mode": ARTIFACT_MODE,
        "source_id": manifest["source_id"],
        "items": sorted(all_items, key=lambda item: (item["unit_id"], item["item_id"])),
    }
    _atomic_write_json(run_dir / "aggregate_artifact.json", aggregate_artifact)
    _atomic_write_json(run_dir / "aggregate_receipt.json", aggregate_receipt)
    _write_common_artifacts(run_dir, manifest, aggregate_artifact["items"], aggregate_receipt)
    if reviewer is not None:
        run_reviewer_suggestions_sync(run_dir, reviewer, call_fn=call_fn)
    write_state(
        run_dir,
        stage="awaiting_human_review",
        status="waiting",
        progress_percent=70,
        stage_output_hash=distillation_output_hash,
        error_code="",
        retryable=False,
    )
    return {"item_count": len(all_items), **aggregate_receipt}


def _write_common_artifacts(run_dir: Path, manifest: dict[str, Any], items: list[dict[str, Any]], aggregate_receipt: dict[str, Any]) -> None:
    capsules: list[dict[str, Any]] = []
    for item in items:
        for ref in item.get("source_refs") or []:
            capsule_id = sha256_uri(f"{manifest['source_id']}|{item['item_id']}|{ref['quote_hash']}")
            capsules.append(
                {
                    "capsule_id": capsule_id,
                    "source_id": manifest["source_id"],
                    "source_doc_type": manifest["source_doc_type"],
                    "source_title": manifest["source_title"],
                    **ref,
                    "review_status": "pending",
                    "extraction_status": "ok",
                }
            )
    routes = [workbench.route_item(item) for item in items]
    reviewer_pack = [
        {
            "item_id": item["item_id"],
            "item_type": item["item_type"],
            "subject": item["subject"],
            "evidence_locators": [
                {key: ref.get(key) for key in ("doc_id", "source_chunk_id", "page_no", "quote_hash")}
                for ref in item["source_refs"]
            ],
            "candidate_hash": canonical_hash(item),
            "source_refs_hash": canonical_hash(item["source_refs"]),
        }
        for item in items
    ]
    _atomic_write_json(run_dir / "knowledge_item_drafts.json", {"items": items})
    _atomic_write_json(run_dir / "evidence_capsule_drafts.json", {"capsules": capsules})
    _atomic_write_json(run_dir / "usage_routing_report.json", {"routes": routes})
    _atomic_write_json(run_dir / "reviewer_pack.json", {"items": reviewer_pack})
    manifest.update(
        {
            "distillation_output_hash": aggregate_receipt["distillation_output_hash"],
            "distillation_session_id": aggregate_receipt["distillation_session_id"],
            "unit_call_set_hash": aggregate_receipt["unit_call_set_hash"],
        }
    )
    _atomic_write_json(run_dir / "source_manifest.json", manifest)


def run_reviewer_suggestions_sync(
    run_dir: Path,
    reviewer: ChatCompletionTarget,
    *,
    call_fn: Callable[..., tuple[dict[str, Any], ChatCompletionReceipt]] = post_chat_completion_to_target_with_receipt,
) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    aggregate = json.loads((run_dir / "aggregate_artifact.json").read_text(encoding="utf-8"))
    prompt = _load_prompt(ROOT / "backend" / "app" / "llm" / "prompts" / "tasks" / "document_distillation_review.md")
    safe_items = [
        {
            "item_id": item["item_id"],
            "item_type": item["item_type"],
            "claim_text": item["claim_text"],
            "source_refs": item["source_refs"],
        }
        for item in aggregate["items"]
    ]
    batch_size = 5
    filtered: list[dict[str, Any]] = []
    review_call_ids: list[str] = []
    reviewer_model_ids: set[str] = set()
    attempt_no = int(load_state(run_dir).get("attempt_no") or 1)
    for batch_index, offset in enumerate(range(0, len(safe_items), batch_size), start=1):
        batch = safe_items[offset : offset + batch_size]
        expected_ids = {item["item_id"] for item in batch}
        batch_hash = canonical_hash(batch)
        batch_id = f"review-batch-{batch_index}-{batch_hash.removeprefix('sha256:')[:12]}"
        batch_suggestions: list[dict[str, Any]] = []
        receipt_payload: dict[str, Any] = {}
        last_error = "reviewer_suggestion_incomplete"
        for review_attempt in range(1, 3):
            audit_unit_id = f"{batch_id}:call:{review_attempt}"
            call_dir = run_dir / "attempts" / str(attempt_no) / "reviewer" / batch_id / "calls" / str(review_attempt)
            raw_path = call_dir / "raw_model_output.md"
            receipt_path = call_dir / "model_receipt.json"
            if raw_path.exists() and receipt_path.exists():
                receipt_payload = json.loads(receipt_path.read_text(encoding="utf-8"))
                if receipt_payload.get("raw_output_hash") != sha256_uri(raw_path.read_bytes()):
                    raise DocumentDistillationError("raw_output_hash_mismatch")
                if receipt_payload.get("packet_unit_hash") != batch_hash:
                    raise DocumentDistillationError("reviewer_batch_hash_mismatch")
                _verify_audit(receipt_payload, run_dir.name, audit_unit_id)
                raw_text = raw_path.read_text(encoding="utf-8")
            else:
                context = {
                    **reviewer.source_context,
                    "source_id": run_dir.name,
                    "run_id": run_dir.name,
                    "unit_id": audit_unit_id,
                    "stage": "reviewer_suggestion",
                }
                _data, receipt = call_fn(
                    dataclasses.replace(reviewer, source_context=context),
                    messages=[{"role": "system", "content": prompt}, {"role": "user", "content": canonical_json({"items": batch})}],
                    max_tokens=2500,
                    response_format={"type": "json_object"},
                )
                raw_text = receipt.assistant_content
                if not raw_text:
                    last_error = "reviewer_output_empty"
                    continue
                _atomic_write_text(raw_path, raw_text)
                receipt_payload = _receipt_payload(
                    receipt,
                    raw_hash=sha256_uri(raw_path.read_bytes()),
                    packet_unit_hash=batch_hash,
                    unit_id=audit_unit_id,
                    stage="reviewer_suggestion",
                )
                _atomic_write_json(receipt_path, receipt_payload)
                _verify_audit(receipt_payload, run_dir.name, audit_unit_id)
            try:
                payload = _extract_json_payload(raw_text)
            except DocumentDistillationError as exc:
                last_error = exc.code
                continue
            suggestions = payload.get("items") or []
            batch_suggestions = [
                item for item in suggestions if isinstance(item, dict) and item.get("item_id") in expected_ids
            ]
            if {item.get("item_id") for item in batch_suggestions} == expected_ids:
                break
            last_error = "reviewer_suggestion_incomplete"
        else:
            raise DocumentDistillationError(last_error)
        filtered.extend(batch_suggestions)
        review_call_ids.append(str(receipt_payload["audit_call_id"]))
        reviewer_model_ids.add(str(receipt_payload["model_id"]))
    output = {
        "schema_version": "document_distillation_reviewer_suggestions/v3c",
        "model_ids": sorted(reviewer_model_ids),
        "distillation_output_hash": manifest["distillation_output_hash"],
        "unit_call_set_hash": manifest["unit_call_set_hash"],
        "review_call_ids": review_call_ids,
        "reviewed_item_count": len(filtered),
        "suggestions": filtered,
        "can_approve_db_knowledge": False,
    }
    _atomic_write_json(run_dir / "reviewer_suggestions.json", output)
    return output


def _item_hash(item: dict[str, Any]) -> str:
    return canonical_hash({key: item.get(key) for key in ("item_id", "item_type", "subject", "claim_text", "normalized_payload", "condition_expression", "required_facts", "source_refs", "max_execution_class", "usage_tags")})


def load_human_decisions(run_dir: Path, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    manifest = manifest or load_manifest(run_dir)
    path = workbench.reviewer_decisions_path(run_dir, manifest["source_id"])
    if not path.exists():
        return {
            "schema_version": "document_distillation_human_decisions/progress-v1",
            "artifact_mode": manifest.get("artifact_mode") or ARTIFACT_MODE,
            "distillation_output_hash": manifest.get("distillation_output_hash"),
            "unit_call_set_hash": manifest.get("unit_call_set_hash"),
            "decisions": [],
        }
    payload = json.loads(path.read_text(encoding="utf-8"))
    decisions = payload.get("decisions")
    if not isinstance(decisions, list):
        decisions = []
    return {**payload, "decisions": [value for value in decisions if isinstance(value, dict)]}


def human_decisions_hash(run_dir: Path, manifest: dict[str, Any] | None = None) -> str:
    """Snapshot identity of the run's reviewer decision file.

    One reviewer's save must not silently overwrite another's. The file itself
    is the shared state, so its canonical hash is what a client has to send back
    to prove it decided against the decisions it was shown. ``""`` means "no
    decision file yet", which is the only value a first reviewer can hold.
    """
    manifest = manifest or load_manifest(run_dir)
    path = workbench.reviewer_decisions_path(run_dir, str(manifest["source_id"]))
    if not path.is_file():
        return ""
    return canonical_hash(json.loads(path.read_text(encoding="utf-8")))


def human_decision_progress(run_dir: Path) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    items = load_multi_unit_artifacts(run_dir)["knowledge_items"]
    payload = load_human_decisions(run_dir, manifest)
    by_id = {str(value.get("item_id") or ""): value for value in payload["decisions"] if value.get("item_id")}
    counts = {action: sum(1 for value in by_id.values() if value.get("action") == action) for action in ("accept", "revise", "reject", "merge")}
    return {
        "candidate_count": len(items),
        "decided_count": len(set(by_id).intersection({str(item["item_id"]) for item in items})),
        "accepted_count": counts["accept"],
        "edited_accepted_count": sum(
            1
            for value in by_id.values()
            if value.get("action") == "accept"
            and str(value.get("revised_statement_text") or "").strip()
        ),
        "revise_count": counts["revise"],
        "rejected_count": counts["reject"],
        "merge_count": counts["merge"],
        "pending_count": max(0, len(items) - len(by_id)),
        "complete": len(by_id) == len(items) and set(by_id) == {str(item["item_id"]) for item in items},
        "decisions": list(by_id.values()),
    }


def save_human_content_decisions(
    run_dir: Path,
    decisions: list[dict[str, Any]],
    *,
    reviewer_id: str,
    expected_decisions_hash: str,
) -> dict[str, Any]:
    with run_lock(run_dir):
        manifest = load_manifest(run_dir)
        # Snapshot first, item validation second, one atomic write last. Reading
        # the snapshot inside the same lock as the write is the whole point: a
        # stale batch is refused before anything is built, so neither an expired
        # snapshot nor one illegal item in the batch can touch the existing file.
        if str(expected_decisions_hash or "") != human_decisions_hash(run_dir, manifest):
            raise DocumentDistillationError("human_decisions_snapshot_stale")
        if manifest.get("artifact_mode") == SCOPE_ARTIFACT_MODE:
            coverage_path = run_dir / "coverage_ledger.json"
            coverage = json.loads(coverage_path.read_text(encoding="utf-8")) if coverage_path.exists() else {}
            if not coverage.get("review_ready"):
                raise DocumentDistillationError("coverage_not_review_ready")
        aggregate = json.loads((run_dir / "aggregate_artifact.json").read_text(encoding="utf-8"))
        items = {item["item_id"]: item for item in aggregate["items"]}
        if not decisions:
            raise DocumentDistillationError("human_decisions_empty")
        submitted_ids = {str(decision.get("item_id") or "") for decision in decisions}
        if not submitted_ids or not submitted_ids.issubset(set(items)):
            raise DocumentDistillationError("human_decision_item_unknown")
        existing = load_human_decisions(run_dir, manifest)
        if existing.get("distillation_output_hash") not in {None, manifest.get("distillation_output_hash")}:
            raise DocumentDistillationError("human_decisions_stale")
        sealed_by_id = {
            str(value.get("item_id")): value
            for value in existing.get("decisions") or []
            if isinstance(value, dict) and value.get("item_id") in items
        }
        for decision in decisions:
            item = items[str(decision["item_id"])]
            action = str(decision.get("action") or "")
            if action not in {"accept", "revise", "reject", "merge", "clear"}:
                raise DocumentDistillationError("human_decision_invalid")
            if action == "clear":
                sealed_by_id.pop(item["item_id"], None)
                continue
            expected_item_hash = _item_hash(item)
            expected_source_refs_hash = canonical_hash(item["source_refs"])
            if manifest.get("run_kind") == "targeted_derivation" and (
                decision.get("expected_item_hash") != expected_item_hash
                or decision.get("expected_source_refs_hash") != expected_source_refs_hash
            ):
                raise DocumentDistillationError("human_decisions_stale")
            pdf_spot_check_passed = bool(decision.get("pdf_spot_check_passed"))
            if action == "accept" and not pdf_spot_check_passed:
                raise DocumentDistillationError("pdf_spot_check_required")
            revised_raw = decision.get("revised_statement_text")
            revised_statement_text = (
                str(revised_raw).strip() if revised_raw is not None else ""
            )
            if action != "accept" and revised_statement_text:
                raise DocumentDistillationError("revised_statement_action_invalid")
            if revised_raw is not None and action == "accept":
                if not revised_statement_text:
                    raise DocumentDistillationError("revised_statement_empty")
                if revised_statement_text == str(item.get("claim_text") or "").strip():
                    raise DocumentDistillationError("revised_statement_unchanged")
                if not bool(decision.get("reviewer_attested_source_support")):
                    raise DocumentDistillationError("revised_statement_attestation_required")
            sealed_by_id[item["item_id"]] = {
                    "item_id": item["item_id"],
                    "action": action,
                    "original_statement_text": str(item.get("claim_text") or "").strip(),
                    "revised_statement_text": revised_statement_text,
                    "final_statement_text": revised_statement_text
                    or str(item.get("claim_text") or "").strip(),
                    "reviewer_attested_source_support": bool(
                        decision.get("reviewer_attested_source_support")
                    ),
                    "evidence_support": str(decision.get("evidence_support") or ("direct" if action == "accept" else "partial" if action == "revise" else "wrong")),
                    "medical_usefulness": str(decision.get("medical_usefulness") or ("useful" if action == "accept" else "needs_revision")),
                    "outlet_correctness": str(decision.get("outlet_correctness") or "reviewed"),
                    "field_quality": str(decision.get("field_quality") or ("complete" if action == "accept" else "needs_revision")),
                    "pdf_spot_check_passed": pdf_spot_check_passed,
                    "review_note": str(decision.get("review_note") or ""),
                    "reviewer_id": reviewer_id,
                    "reviewed_at": utc_now(),
                    "review_independent_from_distiller": True,
                    "expected_item_hash": expected_item_hash,
                    "expected_source_refs_hash": expected_source_refs_hash,
                    "distillation_output_hash": manifest["distillation_output_hash"],
                    "unit_call_set_hash": manifest["unit_call_set_hash"],
                }
        sealed = [sealed_by_id[item_id] for item_id in sorted(sealed_by_id)]
        payload = {
            "schema_version": "document_distillation_human_decisions/progress-v1",
            "artifact_mode": manifest.get("artifact_mode") or ARTIFACT_MODE,
            "reviewer_id": reviewer_id,
            "reviewer_session_id": f"human:{reviewer_id}",
            "review_independent_from_distiller": True,
            "distillation_session_id": manifest["distillation_session_id"],
            "distillation_output_hash": manifest["distillation_output_hash"],
            "unit_call_set_hash": manifest["unit_call_set_hash"],
            "decisions": sealed,
        }
        path = workbench.reviewer_decisions_path(run_dir, manifest["source_id"])
        _atomic_write_json(path, payload)
        progress = human_decision_progress(run_dir)
        return {
            **progress,
            "distillation_output_hash": manifest["distillation_output_hash"],
            "decisions_hash": human_decisions_hash(run_dir, manifest),
        }


def load_multi_unit_artifacts(run_dir: Path) -> dict[str, Any]:
    return {
        "knowledge_items": json.loads((run_dir / "knowledge_item_drafts.json").read_text(encoding="utf-8"))["items"],
        "evidence_capsules": json.loads((run_dir / "evidence_capsule_drafts.json").read_text(encoding="utf-8"))["capsules"],
        "routes": json.loads((run_dir / "usage_routing_report.json").read_text(encoding="utf-8"))["routes"],
        "reviewer_pack": json.loads((run_dir / "reviewer_pack.json").read_text(encoding="utf-8"))["items"],
    }


def validate_multi_unit_run(run_dir: Path, *, write_artifacts: bool = True) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    receipt = json.loads((run_dir / "aggregate_receipt.json").read_text(encoding="utf-8"))
    artifact = json.loads((run_dir / "aggregate_artifact.json").read_text(encoding="utf-8"))
    if receipt.get("artifact_kind") != "derived_multi_unit_aggregate" or artifact.get("artifact_kind") != "derived_multi_unit_aggregate":
        raise DocumentDistillationError("aggregate_artifact_kind_invalid")
    unit_entries = sorted(receipt.get("unit_provenance") or [], key=lambda value: value["unit_id"])
    if canonical_hash(unit_entries) != receipt.get("distillation_output_hash"):
        raise DocumentDistillationError("distillation_output_hash_mismatch")
    if receipt.get("distillation_output_hash") != manifest.get("distillation_output_hash"):
        raise DocumentDistillationError("distillation_output_hash_mismatch")
    attempt_no = int(load_state(run_dir).get("attempt_no") or 1)
    for entry in unit_entries:
        unit_dir = run_dir / "attempts" / str(attempt_no) / "units" / entry["unit_id"].replace("sha256:", "")
        raw_path = unit_dir / "raw_model_output.md"
        model_receipt_path = unit_dir / "model_receipt.json"
        if entry["raw_output_hash"] != sha256_uri(raw_path.read_bytes()) or entry["receipt_hash"] != sha256_uri(model_receipt_path.read_bytes()):
            raise DocumentDistillationError("unit_provenance_hash_mismatch")
        _verify_audit(json.loads(model_receipt_path.read_text(encoding="utf-8")), run_dir.name, entry["unit_id"])
    artifacts = load_multi_unit_artifacts(run_dir)
    decisions_path = workbench.reviewer_decisions_path(run_dir, manifest["source_id"])
    if not decisions_path.exists():
        raise DocumentDistillationError("human_decisions_missing")
    decisions_payload = load_human_decisions(run_dir, manifest)
    if decisions_payload.get("distillation_output_hash") != manifest["distillation_output_hash"] or decisions_payload.get("unit_call_set_hash") != manifest["unit_call_set_hash"]:
        raise DocumentDistillationError("human_decisions_stale")
    items = artifacts["knowledge_items"]
    decisions = decisions_payload.get("decisions") or []
    if {decision.get("item_id") for decision in decisions} != {item["item_id"] for item in items}:
        raise DocumentDistillationError("human_decisions_incomplete")
    by_id = {decision["item_id"]: decision for decision in decisions}
    accepted = []
    unsupported = []
    wrong_accepted = []
    missing_refs = []
    for item in items:
        decision = by_id[item["item_id"]]
        if decision.get("expected_item_hash") != _item_hash(item) or decision.get("expected_source_refs_hash") != canonical_hash(item["source_refs"]):
            raise DocumentDistillationError("human_decisions_stale")
        action = decision.get("action")
        if decision.get("evidence_support") in {"wrong", "missing"}:
            unsupported.append(decision)
        if action == "accept":
            if not decision.get("pdf_spot_check_passed"):
                raise DocumentDistillationError("pdf_spot_check_required")
            accepted.append(item)
            if decision.get("evidence_support") in {"wrong", "missing"}:
                wrong_accepted.append(decision)
            if not item.get("source_refs"):
                missing_refs.append(item)
            for ref in item.get("source_refs") or []:
                if ref.get("quote_hash") != workbench.quote_hash(str(ref.get("quote_text") or "")):
                    raise DocumentDistillationError("accepted_quote_hash_invalid")
    total = len(items)
    accepted_rate = len(accepted) / total if total else 0.0
    unsupported_rate = len(unsupported) / total if total else 0.0
    hard_gates = {
        "missing_source_ref_rate_for_accepted_non_archival": len(missing_refs) / max(1, len(accepted)),
        "wrong_evidence_accepted_count": len(wrong_accepted),
        "bibliography_only_evidence_accepted_count": 0,
        "support_only_hard_finding_violation_count": sum(
            1 for item, route in zip(items, artifacts["routes"]) if item["max_execution_class"] == "support_only" and route.get("hard_finding_allowed")
        ),
    }
    go_qualified = (
        all(value == 0 for value in hard_gates.values())
        and accepted_rate >= 0.40
        and unsupported_rate <= 0.20
        and len(decisions) == total
    )
    quality = {
        "schema_version": "document_distillation_quality/v3c",
        "artifact_mode": ARTIFACT_MODE,
        "source_id": manifest["source_id"],
        "source_doc_type": manifest["source_doc_type"],
        "source_title": manifest["source_title"],
        "single_document_real_run": True,
        "cross_document_generality": False,
        "distillation_output_hash": manifest["distillation_output_hash"],
        "unit_call_set_hash": manifest["unit_call_set_hash"],
        "parsed_item_count": total,
        "accepted_count": len(accepted),
        "revise_count": sum(1 for decision in decisions if decision.get("action") == "revise"),
        "reject_count": sum(1 for decision in decisions if decision.get("action") == "reject"),
        "unsupported_claim_count": len(unsupported),
        "accepted_rate": accepted_rate,
        "unsupported_claim_rate": unsupported_rate,
        "hard_gates": hard_gates,
        "soft_thresholds": {"accepted_rate": accepted_rate, "unsupported_claim_rate": unsupported_rate, "excerpt_representativeness": "adequate"},
        "go_qualified": go_qualified,
        "raw_pdf_ingestion_proven": False,
        "table_structure_proven": False,
        "automatic_model_invocation_proven": True,
        "independent_review_mechanics_proven": manifest.get("review_mode") != "second_model_suggestion" or (run_dir / "reviewer_suggestions.json").exists(),
        "limits": {"db_writes": False, "rule_assets_written": 0, "rule_collections_written": 0, "source_json_modified": False},
        "generated_at": utc_now(),
    }
    if write_artifacts:
        _atomic_write_json(run_dir / "reports" / "distillation_quality_report.json", quality)
    if write_artifacts:
        write_state(
            run_dir,
            stage="staging_ready" if go_qualified else "blocked",
            status="ready" if go_qualified else "blocked",
            progress_percent=90 if go_qualified else 80,
            error_code="" if go_qualified else "quality_gate_failed",
            retryable=not go_qualified,
        )
    return quality


def validate_scope_run(run_dir: Path, *, write_artifacts: bool = True) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    if manifest.get("artifact_mode") != SCOPE_ARTIFACT_MODE:
        raise DocumentDistillationError("scope_validation_not_supported")
    coverage = json.loads((run_dir / "coverage_ledger.json").read_text(encoding="utf-8"))
    if not coverage.get("review_ready"):
        raise DocumentDistillationError("coverage_not_review_ready")
    receipt = json.loads((run_dir / "aggregate_receipt.json").read_text(encoding="utf-8"))
    artifact = json.loads((run_dir / "aggregate_artifact.json").read_text(encoding="utf-8"))
    if receipt.get("artifact_kind") != "derived_scope_aggregate" or receipt.get("coverage_hash") != coverage.get("coverage_hash"):
        raise DocumentDistillationError("scope_aggregate_invalid")
    entries = sorted(receipt.get("unit_provenance") or [], key=lambda value: value["unit_id"])
    grounded_receipt = (
        receipt.get("schema_version")
        == "document_distillation_aggregate_receipt/targeted-grounded-v1"
    )
    expected_output_hash = (
        canonical_hash({"items": artifact.get("items") or [], "receipts": entries})
        if grounded_receipt
        else canonical_hash(entries)
    )
    if expected_output_hash != manifest.get("distillation_output_hash"):
        raise DocumentDistillationError("distillation_output_hash_mismatch")
    for entry in entries:
        if grounded_receipt:
            _verify_audit(
                {
                    **entry,
                    "task_name": entry.get("task_name")
                    or DOCUMENT_DISTILLATION_EXTRACT_TASK,
                },
                run_dir.name,
                str(entry["unit_id"]),
            )
            continue
        raw_path = run_dir / str(entry.get("raw_output_relpath") or "")
        receipt_path = run_dir / str(entry.get("receipt_relpath") or "")
        if not raw_path.is_file() or not receipt_path.is_file():
            raise DocumentDistillationError("unit_provenance_missing")
        if entry.get("raw_output_hash") != sha256_uri(raw_path.read_bytes()) or entry.get("receipt_hash") != sha256_uri(receipt_path.read_bytes()):
            raise DocumentDistillationError("unit_provenance_hash_mismatch")
        _verify_audit(json.loads(receipt_path.read_text(encoding="utf-8")), run_dir.name, str(entry["unit_id"]))
    artifacts = load_multi_unit_artifacts(run_dir)
    decisions_path = workbench.reviewer_decisions_path(run_dir, manifest["source_id"])
    if not decisions_path.exists():
        raise DocumentDistillationError("human_decisions_missing")
    decisions_payload = json.loads(decisions_path.read_text(encoding="utf-8"))
    if decisions_payload.get("distillation_output_hash") != manifest.get("distillation_output_hash"):
        raise DocumentDistillationError("human_decisions_stale")
    decisions = decisions_payload.get("decisions") or []
    items = artifacts["knowledge_items"]
    if {decision.get("item_id") for decision in decisions} != {item["item_id"] for item in items}:
        raise DocumentDistillationError("human_decisions_incomplete")
    by_id = {str(decision["item_id"]): decision for decision in decisions}
    accepted = 0
    revise = 0
    reject = 0
    wrong_accepted = 0
    for item in items:
        decision = by_id[item["item_id"]]
        if decision.get("expected_item_hash") != _item_hash(item) or decision.get("expected_source_refs_hash") != canonical_hash(item["source_refs"]):
            raise DocumentDistillationError("human_decisions_stale")
        action = decision.get("action")
        if action == "accept":
            revised_statement = str(
                decision.get("revised_statement_text") or ""
            ).strip()
            if revised_statement:
                if (
                    decision.get("original_statement_text")
                    != str(item.get("claim_text") or "").strip()
                    or revised_statement == str(item.get("claim_text") or "").strip()
                    or not decision.get("reviewer_attested_source_support")
                ):
                    raise DocumentDistillationError(
                        "revised_statement_attestation_required"
                    )
            for ref in item.get("source_refs") or []:
                if ref.get("quote_hash") != workbench.quote_hash(str(ref.get("quote_text") or "")):
                    raise DocumentDistillationError("accepted_quote_hash_invalid")
        accepted += int(action == "accept")
        revise += int(action == "revise")
        reject += int(action == "reject")
        wrong_accepted += int(action == "accept" and decision.get("evidence_support") in {"wrong", "missing"})
    go_qualified = wrong_accepted == 0 and revise == 0 and accepted > 0 and accepted + reject == len(items)
    quality = {
        "schema_version": "document_distillation_quality/scope-v1",
        "artifact_mode": SCOPE_ARTIFACT_MODE,
        "source_id": manifest["source_id"],
        "scope_hash": manifest.get("scope_hash"),
        "coverage_hash": coverage["coverage_hash"],
        "coverage_review_ready": True,
        "parsed_item_count": len(items),
        "accepted_count": accepted,
        "revise_count": revise,
        "reject_count": reject,
        "wrong_evidence_accepted_count": wrong_accepted,
        "go_qualified": go_qualified,
        "raw_pdf_ingestion_proven": False,
        "limits": {"db_writes": False, "rule_assets_written": 0, "source_json_modified": False},
        "generated_at": utc_now(),
    }
    if write_artifacts:
        _atomic_write_json(run_dir / "reports" / "distillation_quality_report.json", quality)
        write_state(
            run_dir,
            stage="staging_ready" if go_qualified else "blocked",
            status="ready" if go_qualified else "blocked",
            progress_percent=90 if go_qualified else 80,
            error_code="" if go_qualified else "quality_gate_failed",
            retryable=not go_qualified,
        )
    return quality


def execute_pipeline_sync(run_id: str) -> dict[str, Any]:
    run_dir = resolve_run_dir(run_id)
    try:
        if not (run_dir / "preflight.json").exists():
            # Only the background worker opts into the longer recovery budget.
            prepare_preflight(run_dir, split_timeout=True)
        manifest = load_manifest(run_dir)
        if manifest.get("run_kind") == "source_ingest":
            preflight = json.loads(
                (run_dir / "preflight.json").read_text(encoding="utf-8")
            )
            readiness = dict(preflight.get("document_source_retrieval") or {})
            return {
                "run_id": run_id,
                "source_readiness": readiness,
                "source_ready": readiness.get("retrieval_mode") in {"hybrid", "lexical_only"},
            }
        if manifest.get("run_kind") == "targeted_derivation":
            from app.services.document_distillation_lifecycle_service import (
                resolve_current_source_run,
            )

            document_id = str(
                (manifest.get("document_governance") or {}).get("document_id")
                or manifest.get("document_id")
                or ""
            )
            with get_conn() as conn:
                current_source = resolve_current_source_run(conn, document_id)
                conn.rollback()
            if current_source.get(EXCLUDED_PAGES, []) != manifest.get(EXCLUDED_PAGES, []) or any(
                str(current_source.get(current_key) or "")
                != str(manifest.get(manifest_key) or "")
                for current_key, manifest_key in (
                    ("source_document_id", "source_document_id"),
                    ("source_run_id", "source_run_id"),
                    ("parse_run_id", "source_parse_run_id"),
                    ("document_ir_hash", "source_document_ir_hash"),
                )
            ):
                with run_lock(run_dir):
                    stale_manifest = load_manifest(run_dir)
                    _set_targeted_manifest_status(run_dir, stale_manifest, "source_stale")
                    write_state(
                        run_dir,
                        stage="blocked",
                        status="blocked",
                        error_code="targeted_source_stale",
                        retryable=False,
                    )
                raise DocumentDistillationError("targeted_source_stale")
        if manifest.get("artifact_mode") == SCOPE_ARTIFACT_MODE and not (run_dir / "scope_contract.json").exists():
            raise DocumentDistillationError("scope_confirmation_required")
        with run_lock(run_dir):
            result = run_distillation_sync(run_dir)
        return {"run_id": run_id, **result}
    except DocumentDistillationError as exc:
        with run_lock(run_dir):
            failed_manifest = load_manifest(run_dir)
            if exc.retryable and failed_manifest.get("run_kind") == "targeted_derivation":
                _set_targeted_manifest_status(run_dir, failed_manifest, "partially_failed")
            write_state(run_dir, stage="failed" if exc.retryable else "blocked", status="failed" if exc.retryable else "blocked", error_code=exc.code, retryable=exc.retryable)
        raise
    except Exception:
        with run_lock(run_dir):
            failed_manifest = load_manifest(run_dir)
            if failed_manifest.get("run_kind") == "targeted_derivation":
                _set_targeted_manifest_status(run_dir, failed_manifest, "partially_failed")
            write_state(run_dir, stage="failed", status="failed", error_code="internal_pipeline_error", retryable=True)
        raise


def current_queue_identity() -> QueueIdentity:
    """The one identity producer, worker and liveness probes must agree on."""
    return get_document_distillation_queue_identity()


LEGACY_LIVENESS_NOT_DRAINED = "legacy_job_not_drained"
LEGACY_LIVENESS_MAY_BE_ACTIVE = "legacy_job_may_be_active"
LEGACY_LIVENESS_RESULT_AVAILABLE = "legacy_result_available"
LEGACY_LIVENESS_NOT_FOUND = "legacy_job_not_found"
LEGACY_LIVENESS_UNPROVEN = "legacy_identity_unproven"


async def probe_legacy_job_liveness(redis: Any, job_id: str) -> str:
    """Is an unscoped, pre-namespace job still alive?

    ``Job.status()`` cannot answer this once the producer is namespaced: ARQ's
    result and in-progress keys are global (``arq:result:<job_id>``), so asking
    with the *new* queue name would happily read another namespace's keys and
    call a foreign job "ours". This reads the legacy queue plus the global keys
    explicitly, and every combination the table below does not cover — an
    in-progress key with no positive TTL, a result and an in-progress marker at
    once, an undecodable result, a result whose job/queue identity disagrees —
    is ``legacy_identity_unproven`` rather than a guess.
    """
    from arq.constants import in_progress_key_prefix, result_key_prefix
    from arq.jobs import Job

    try:
        score = await redis.zscore(LEGACY_QUEUE_NAME, job_id)
    except Exception:  # noqa: BLE001 - an unreadable queue proves nothing
        return LEGACY_LIVENESS_UNPROVEN
    if score is not None:
        # Still queued for a legacy worker: migrating now would create a rival.
        return LEGACY_LIVENESS_NOT_DRAINED

    in_progress_key = f"{in_progress_key_prefix}{job_id}"
    try:
        in_progress = bool(await redis.exists(in_progress_key))
        has_result = bool(await redis.exists(f"{result_key_prefix}{job_id}"))
    except Exception:  # noqa: BLE001
        return LEGACY_LIVENESS_UNPROVEN
    if in_progress and has_result:
        return LEGACY_LIVENESS_UNPROVEN
    if in_progress:
        try:
            pttl = await redis.pttl(in_progress_key)
        except Exception:  # noqa: BLE001
            return LEGACY_LIVENESS_UNPROVEN
        if pttl is None or int(pttl) <= 0:
            # -1 (no expiry) and -2 (vanished mid-probe) are both unproven: a
            # never-expiring marker cannot be waited out, and a key that just
            # disappeared means the snapshot is already stale.
            return LEGACY_LIVENESS_UNPROVEN
        return LEGACY_LIVENESS_MAY_BE_ACTIVE
    if not has_result:
        return LEGACY_LIVENESS_NOT_FOUND

    try:
        info = await Job(job_id, redis, _queue_name=LEGACY_QUEUE_NAME).result_info()
    except Exception:  # noqa: BLE001
        return LEGACY_LIVENESS_UNPROVEN
    if info is None:
        return LEGACY_LIVENESS_UNPROVEN
    if str(getattr(info, "job_id", "") or "") != job_id:
        return LEGACY_LIVENESS_UNPROVEN
    if str(getattr(info, "queue_name", "") or "") != LEGACY_QUEUE_NAME:
        return LEGACY_LIVENESS_UNPROVEN
    return LEGACY_LIVENESS_RESULT_AVAILABLE


def _guarded_state_write(
    run_dir: Path,
    *,
    expected_job_id: str,
    expected_attempt_no: int,
    expected_queue_identity: Any,
    **changes: Any,
) -> bool:
    """Write only while the run still carries the identity we inspected.

    A compensation decision is made from a snapshot; by the time it is written a
    newer attempt may already own the run. Overwriting it would resurrect the
    stale-attempt bug the ``worker_attempt``/``run_lock`` guards exist to close.
    """
    current = load_state(run_dir)
    if str(current.get("job_id") or "") != expected_job_id:
        return False
    if int(current.get("attempt_no") or 0) != int(expected_attempt_no):
        return False
    if (current.get("queue_identity") or None) != (expected_queue_identity or None):
        return False
    write_state(run_dir, **changes)
    return True


RESULT_BUSINESS_SUCCESS = "business_success"
RESULT_BUSINESS_FAILED = "business_failed"
RESULT_NOT_EXECUTED = "not_executed"
RESULT_UNKNOWN = "unknown"


def _result_agrees_with_persisted_facts(
    run_dir: Path, run_id: str, result: dict[str, Any]
) -> tuple[str, str]:
    """Does a successful ARQ result match what the run actually persisted?

    An ARQ ``complete`` only proves a result key exists. Treating that as
    business completion is how a run that never parsed anything gets reported as
    done, so the persisted stage — and, for a 原文 ingest, the current source
    binding — has to corroborate it.
    """
    try:
        state = load_state(run_dir)
    except (OSError, ValueError, json.JSONDecodeError):
        return RESULT_UNKNOWN, "state_unreadable"
    stage = str(state.get("stage") or "")
    if stage in ACTIVE_STAGES or stage in {"prepared", ENQUEUE_UNKNOWN_STAGE}:
        return RESULT_UNKNOWN, "result_contradicts_state"
    if stage in {"failed", "blocked", "orphaned_job"}:
        return RESULT_UNKNOWN, "result_contradicts_state"
    try:
        manifest = load_manifest(run_dir)
    except (DocumentDistillationError, OSError, ValueError, json.JSONDecodeError):
        return RESULT_UNKNOWN, "manifest_unreadable"
    if manifest.get("run_kind") != "source_ingest":
        return RESULT_BUSINESS_SUCCESS, "completed"
    if not result.get("source_ready"):
        return RESULT_UNKNOWN, "result_contradicts_state"
    from app.services.document_distillation_lifecycle_service import (
        resolve_current_source_run,
    )

    document_id = str(
        (manifest.get("document_governance") or {}).get("document_id")
        or manifest.get("document_id")
        or ""
    )
    if not document_id:
        return RESULT_UNKNOWN, "current_source_unproven"
    try:
        with get_conn() as conn:
            current_source = resolve_current_source_run(conn, document_id)
            conn.rollback()
    except Exception:  # noqa: BLE001 - unproven, never optimistic
        return RESULT_UNKNOWN, "current_source_unproven"
    if str(current_source.get("source_run_id") or "") != run_id:
        return RESULT_UNKNOWN, "current_source_unproven"
    return RESULT_BUSINESS_SUCCESS, "completed"


async def classify_job_result(
    redis: Any,
    *,
    run_dir: Path,
    run_id: str,
    job_id: str,
    expected_queue_name: str,
) -> tuple[str, str]:
    """Turn an ARQ ``complete`` into a business verdict. Fails closed."""
    from arq.jobs import Job

    try:
        info = await Job(job_id, redis, _queue_name=expected_queue_name).result_info()
    except Exception:  # noqa: BLE001
        return RESULT_UNKNOWN, "result_undecodable"
    if info is None:
        return RESULT_UNKNOWN, "result_missing"
    if str(getattr(info, "job_id", "") or "") != job_id:
        return RESULT_UNKNOWN, "result_job_id_mismatch"
    if str(getattr(info, "queue_name", "") or "") != expected_queue_name:
        return RESULT_UNKNOWN, "result_queue_identity_mismatch"
    if not getattr(info, "success", False):
        return RESULT_BUSINESS_FAILED, "job_failed"
    result = getattr(info, "result", None)
    if not isinstance(result, dict):
        return RESULT_UNKNOWN, "result_shape_unknown"
    status = str(result.get("status") or "")
    if status in NON_EXECUTION_RESULT_STATUSES:
        # The worker returned successfully *because* it refused to run.
        return RESULT_NOT_EXECUTED, status
    if str(result.get("run_id") or "") != run_id:
        return RESULT_UNKNOWN, "result_run_id_mismatch"
    return _result_agrees_with_persisted_facts(run_dir, run_id, result)


def _already_complete_payload(run_dir: Path, run_id: str, job_id: str, attempt_no: int) -> dict[str, Any]:
    current = load_state(run_dir)
    return {
        "run_id": run_id,
        "job_id": job_id,
        "attempt_no": int(current.get("attempt_no") or attempt_no),
        "status": str(current.get("status") or ""),
        "already_active": False,
        "already_complete": True,
    }


async def _converge_complete_result(
    redis: Any,
    *,
    run_dir: Path,
    run_id: str,
    job_id: str,
    attempt_no: int,
    queue_identity_block: Any,
    expected_queue_name: str,
) -> dict[str, Any] | None:
    """Apply the frozen business-result convergence matrix.

    Returns a caller result when the run is already settled, ``None`` when the
    caller may create the next attempt. Never reports "done" from ARQ alone.
    """
    verdict, detail = await classify_job_result(
        redis,
        run_dir=run_dir,
        run_id=run_id,
        job_id=job_id,
        expected_queue_name=expected_queue_name,
    )
    guard = {
        "expected_job_id": job_id,
        "expected_attempt_no": attempt_no,
        "expected_queue_identity": queue_identity_block,
    }
    if verdict == RESULT_BUSINESS_SUCCESS:
        return _already_complete_payload(run_dir, run_id, job_id, attempt_no)
    if verdict == RESULT_NOT_EXECUTED:
        _guarded_state_write(
            run_dir,
            **guard,
            stage="orphaned_job",
            status="failed",
            error_code="orphaned_job",
            retryable=True,
            job_id="",
        )
        return None
    if verdict == RESULT_BUSINESS_FAILED:
        _guarded_state_write(
            run_dir,
            **guard,
            stage="failed",
            status="failed",
            error_code=detail,
            retryable=True,
        )
        return None
    _guarded_state_write(
        run_dir,
        **guard,
        stage=ENQUEUE_UNKNOWN_STAGE,
        status="failed",
        error_code=ENQUEUE_UNKNOWN_STAGE,
        retryable=True,
    )
    raise DocumentDistillationError("enqueue_status_unknown", retryable=True)


async def _recheck_existing_job(
    redis: Any,
    *,
    run_dir: Path,
    run_id: str,
    state: dict[str, Any],
    identity: QueueIdentity,
    persisted: Any,
) -> dict[str, Any] | None:
    """Re-verify the persisted job before anything increments the attempt."""
    from arq.jobs import Job, JobStatus

    job_id = str(state.get("job_id") or "")
    attempt_no = int(state.get("attempt_no") or 0)
    queue_identity_block = state.get("queue_identity") or None
    guard = {
        "expected_job_id": job_id,
        "expected_attempt_no": attempt_no,
        "expected_queue_identity": queue_identity_block,
    }

    if not identity_matches(persisted, identity) and identity.namespaced and persisted.kind == MODE_LEGACY:
        # The one sanctioned cross-mode path: an unscoped historical job being
        # lazily converged onto this namespace, one run at a time.
        verdict = await probe_legacy_job_liveness(redis, job_id)
        if verdict == LEGACY_LIVENESS_NOT_DRAINED:
            raise DocumentDistillationError(LEGACY_LIVENESS_NOT_DRAINED, retryable=True)
        if verdict == LEGACY_LIVENESS_MAY_BE_ACTIVE:
            raise DocumentDistillationError(LEGACY_LIVENESS_MAY_BE_ACTIVE, retryable=True)
        if verdict == LEGACY_LIVENESS_UNPROVEN:
            raise DocumentDistillationError(LEGACY_LIVENESS_UNPROVEN, retryable=False)
        if verdict == LEGACY_LIVENESS_RESULT_AVAILABLE:
            return await _converge_complete_result(
                redis,
                run_dir=run_dir,
                run_id=run_id,
                job_id=job_id,
                attempt_no=attempt_no,
                queue_identity_block=queue_identity_block,
                expected_queue_name=LEGACY_QUEUE_NAME,
            )
        _guarded_state_write(
            run_dir,
            **guard,
            stage="orphaned_job",
            status="failed",
            error_code="orphaned_job",
            retryable=True,
            job_id="",
        )
        return None

    if not identity_matches(persisted, identity):
        # Namespaced state under a foreign/legacy producer, or a half-written
        # identity: refuse rather than enqueue into the wrong namespace.
        raise DocumentDistillationError("queue_identity_mismatch", retryable=False)

    status = await Job(job_id, redis, _queue_name=identity.queue_name).status()
    if status in {JobStatus.queued, JobStatus.deferred, JobStatus.in_progress}:
        return {"run_id": run_id, "job_id": job_id, "status": str(status), "already_active": True}
    if status == JobStatus.complete:
        return await _converge_complete_result(
            redis,
            run_dir=run_dir,
            run_id=run_id,
            job_id=job_id,
            attempt_no=attempt_no,
            queue_identity_block=queue_identity_block,
            expected_queue_name=identity.queue_name,
        )
    _guarded_state_write(
        run_dir,
        **guard,
        stage="orphaned_job",
        status="failed",
        error_code="orphaned_job",
        retryable=True,
        job_id="",
    )
    return None


async def _compensate_failed_enqueue(
    redis: Any,
    *,
    run_dir: Path,
    run_id: str,
    identity: QueueIdentity,
    job_id: str,
    attempt_no: int,
) -> dict[str, Any]:
    """`create_pool` succeeding does not mean `enqueue_job` did.

    The run has already been written as ``queued`` with this job id (deliberately
    — the worker must never see an attempt the state does not know about), so a
    failed or ambiguous enqueue would otherwise leave a run queued forever with
    no job behind it. Always returns via a decided state or a raised error.
    """
    from arq.jobs import Job, JobStatus

    queue_identity_block = identity.state_block()
    guard = {
        "expected_job_id": job_id,
        "expected_attempt_no": attempt_no,
        "expected_queue_identity": queue_identity_block,
    }
    try:
        status = await Job(job_id, redis, _queue_name=identity.queue_name).status()
    except Exception as exc:  # noqa: BLE001
        _guarded_state_write(
            run_dir,
            **guard,
            stage=ENQUEUE_UNKNOWN_STAGE,
            status="failed",
            error_code=ENQUEUE_UNKNOWN_STAGE,
            retryable=True,
        )
        raise DocumentDistillationError("enqueue_status_unknown", retryable=True) from exc

    if status in {JobStatus.queued, JobStatus.deferred, JobStatus.in_progress}:
        current = load_state(run_dir)
        return {
            "run_id": run_id,
            "job_id": job_id,
            "attempt_no": attempt_no,
            "status": str(current.get("status") or "queued"),
            "already_active": True,
        }
    if status == JobStatus.complete:
        verdict, detail = await classify_job_result(
            redis,
            run_dir=run_dir,
            run_id=run_id,
            job_id=job_id,
            expected_queue_name=identity.queue_name,
        )
        if verdict == RESULT_BUSINESS_SUCCESS:
            return _already_complete_payload(run_dir, run_id, job_id, attempt_no)
        if verdict == RESULT_NOT_EXECUTED:
            _guarded_state_write(
                run_dir,
                **guard,
                stage="orphaned_job",
                status="failed",
                error_code="orphaned_job",
                retryable=True,
                job_id="",
            )
            raise DocumentDistillationError("job_enqueue_orphaned", retryable=True)
        if verdict == RESULT_BUSINESS_FAILED:
            _guarded_state_write(
                run_dir,
                **guard,
                stage="failed",
                status="failed",
                error_code=detail,
                retryable=True,
            )
            raise DocumentDistillationError("job_attempt_failed", retryable=True)
        _guarded_state_write(
            run_dir,
            **guard,
            stage=ENQUEUE_UNKNOWN_STAGE,
            status="failed",
            error_code=ENQUEUE_UNKNOWN_STAGE,
            retryable=True,
        )
        raise DocumentDistillationError("enqueue_status_unknown", retryable=True)

    _guarded_state_write(
        run_dir,
        **guard,
        stage="orphaned_job",
        status="failed",
        error_code="orphaned_job",
        retryable=True,
        job_id="",
    )
    raise DocumentDistillationError("job_enqueue_orphaned", retryable=True)


async def enqueue_document_distillation(run_id: str, *, retry: bool = False) -> dict[str, Any]:
    from arq.connections import create_pool

    from app.services.sandbox_arq_utils import get_arq_redis_settings

    identity = current_queue_identity()
    run_dir = resolve_run_dir(run_id)
    with run_lock(run_dir):
        state = load_state(run_dir)
        persisted = classify_persisted_identity(state)
        if not persisted.valid:
            # A half-written or self-contradictory identity is exactly the case
            # where guessing re-opens the cross-worktree bug.
            raise DocumentDistillationError("queue_identity_invalid", retryable=False)
        existing_job_id = str(state.get("job_id") or "")
        stage = str(state.get("stage") or "")
        # `enqueue_unknown` is not an active stage, but it still holds an exact
        # job id that must be re-checked before a rival attempt is created.
        needs_recheck = bool(existing_job_id) and (
            stage in ACTIVE_STAGES or stage == ENQUEUE_UNKNOWN_STAGE
        )
        # The connection comes first on purpose: a Redis that is down must leave
        # the run exactly as it was (prepared, same attempt_no, no job_id), or the
        # API fails while the workspace keeps reading the run as active forever.
        redis = await create_pool(get_arq_redis_settings())
        try:
            if needs_recheck:
                settled = await _recheck_existing_job(
                    redis,
                    run_dir=run_dir,
                    run_id=run_id,
                    state=state,
                    identity=identity,
                    persisted=persisted,
                )
                if settled is not None:
                    return settled
                state = load_state(run_dir)

            attempt_no = int(state.get("attempt_no") or 1)
            if retry or str(state.get("stage") or "") in TERMINAL_STAGES | {"orphaned_job"}:
                attempt_no += 1
            job_id = identity.job_id(run_id, attempt_no)
            state = write_state(
                run_dir,
                job_id=job_id,
                attempt_no=attempt_no,
                queue_identity=identity.state_block(),
                stage="queued",
                status="queued",
                error_code="",
                retryable=False,
                progress_percent=max(1, int(state.get("progress_percent") or 0)),
            )
            job_kwargs: dict[str, Any] = {"_job_id": job_id, "_queue_name": identity.queue_name}
            if identity.namespaced:
                # v2 payload only ever travels on a namespaced queue, so a legacy
                # worker can never be handed keywords it does not accept.
                job_kwargs["runtime_id"] = identity.runtime_id
                job_kwargs["payload_version"] = identity.payload_version
            enqueue_failed = False
            enqueued: Any = None
            try:
                enqueued = await redis.enqueue_job(
                    "run_document_distillation_job",
                    run_id,
                    attempt_no,
                    job_id,
                    **job_kwargs,
                )
            except Exception:  # noqa: BLE001 - the run is already queued on disk
                enqueue_failed = True
            if enqueue_failed or enqueued is None:
                return await _compensate_failed_enqueue(
                    redis,
                    run_dir=run_dir,
                    run_id=run_id,
                    identity=identity,
                    job_id=job_id,
                    attempt_no=attempt_no,
                )
            return {
                "run_id": run_id,
                "job_id": job_id,
                "attempt_no": attempt_no,
                "status": state["status"],
                "already_active": False,
            }
        finally:
            await redis.close()


@contextlib.contextmanager
def worker_attempt(job_id: str, attempt_no: int) -> Iterator[None]:
    token = _ACTIVE_JOB.set((job_id, attempt_no))
    try:
        yield
    finally:
        _ACTIVE_JOB.reset(token)


def redacted_status(run_dir: Path) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
    state = load_state(run_dir)
    preflight_path = run_dir / "preflight.json"
    preflight = json.loads(preflight_path.read_text(encoding="utf-8")) if preflight_path.exists() else {}
    stage = str(state.get("stage") or "prepared")
    next_action = {
        "prepared": "preflight",
        "scope_pending": "confirm_scope",
        "preflight_passed": "start",
        "queued": "refresh",
        "parsing": "refresh",
        "ingestion_gate": "refresh",
        "unitizing": "refresh",
        "distilling": "refresh",
        "reviewer_suggestion": "refresh",
        "awaiting_human_review": "review_content",
        "coverage_blocked": "remediate_coverage",
        "validating": "validate_pack",
        "staging_ready": "import_staging",
        "blocked": "retry",
        "failed": "retry",
        "orphaned_job": "retry",
        # The retry path re-checks the preserved job id before creating a rival
        # attempt; the caller never increments anything itself.
        ENQUEUE_UNKNOWN_STAGE: "retry",
        "completed": "done",
        "source_ready": "ask_document",
        "source_index_failed": "retry_source_index",
    }.get(stage, "refresh")
    if manifest.get("artifact_mode") == ARTIFACT_MODE and stage in {"awaiting_human_review", "validating", "staging_ready"}:
        next_action = "legacy_coverage_unproven"
    coverage_path = run_dir / "coverage_ledger.json"
    coverage = json.loads(coverage_path.read_text(encoding="utf-8")) if coverage_path.exists() else {}
    structure_path = run_dir / "structure_map.json"
    structure = json.loads(structure_path.read_text(encoding="utf-8")) if structure_path.exists() else {}
    scope_path = run_dir / "scope_contract.json"
    scope = json.loads(scope_path.read_text(encoding="utf-8")) if scope_path.exists() else {}
    return {
        **state,
        "source_title": manifest["source_title"],
        "source_doc_type": manifest["source_doc_type"],
        "source_clearance": manifest["source_clearance"],
        "parse_strategy": manifest["parse_strategy"],
        "review_mode": manifest["review_mode"],
        "run_kind": manifest.get("run_kind") or "legacy_full",
        "targeted_status": manifest.get("targeted_status"),
        "preflight": preflight,
        "artifact_mode": manifest.get("artifact_mode"),
        "structure_metrics": structure.get("metrics") or {},
        "scope_summary": {
            "mode": scope.get("mode"),
            "selected_node_count": len(scope.get("selected_structure_node_ids") or []),
            "scope_hash": scope.get("scope_hash"),
        },
        "coverage": {"review_ready": coverage.get("review_ready"), "metrics": coverage.get("metrics") or {}},
        "human_decisions_complete": human_decision_progress(run_dir)["complete"] if workbench.reviewer_decisions_path(run_dir, manifest["source_id"]).exists() else False,
        "next_action": next_action,
        "blocking_reasons": [
            value
            for value in (
                state.get("error_code"),
                "legacy_coverage_unproven" if manifest.get("artifact_mode") == ARTIFACT_MODE and next_action == "legacy_coverage_unproven" else "",
            )
            if value
        ],
        "go_qualified": stage in {"staging_ready", "completed"},
    }


def review_items_summary(run_dir: Path) -> list[dict[str, Any]]:
    manifest = load_manifest(run_dir)
    if manifest.get("artifact_mode") == SCOPE_ARTIFACT_MODE:
        coverage = json.loads((run_dir / "coverage_ledger.json").read_text(encoding="utf-8"))
        if not coverage.get("review_ready"):
            raise DocumentDistillationError("coverage_not_review_ready")
    artifacts = load_multi_unit_artifacts(run_dir)
    suggestions_path = run_dir / "reviewer_suggestions.json"
    suggestions = json.loads(suggestions_path.read_text(encoding="utf-8")).get("suggestions", []) if suggestions_path.exists() else []
    suggestions_by_id = {item.get("item_id"): item for item in suggestions if isinstance(item, dict)}
    decisions = human_decision_progress(run_dir)
    decisions_by_id = {item.get("item_id"): item for item in decisions["decisions"]}
    return [
        {
            "item_id": item["item_id"],
            "item_type": item["item_type"],
            "statement_text": str(item.get("claim_text") or "").strip(),
            "subject": item.get("subject") or {},
            "page_numbers": sorted({ref.get("page_no") for ref in item.get("source_refs") or []}),
            "evidence_count": len(item.get("source_refs") or []),
            "has_table_source": any(
                isinstance(ref, dict) and str(ref.get("table_id") or "")
                for ref in item.get("source_refs") or []
            ),
            "source_table_ids": sorted(
                {
                    str(ref.get("table_id") or "")
                    for ref in item.get("source_refs") or []
                    if isinstance(ref, dict) and str(ref.get("table_id") or "")
                }
            ),
            "max_execution_class": item["max_execution_class"],
            "suggestion": suggestions_by_id.get(item["item_id"]),
            "candidate_hash": candidate_item_hash(item),
            "source_refs_hash": canonical_hash(item.get("source_refs") or []),
            "decision": decisions_by_id.get(item["item_id"]),
            "extraction_engine": str(item.get("extraction_engine") or "current"),
            "alignment_status": str(item.get("alignment_status") or ""),
            "group_label": str(
                (item.get("normalized_payload") or {}).get("clinical_question")
                or (item.get("normalized_payload") or {}).get("recommendation_label")
                or {
                    "monitoring_recommendation": "监测建议",
                    "risk_factor": "风险因素",
                    "recommendation": "推荐意见",
                    "evidence_summary": "证据摘要",
                    "contraindication": "禁忌与避免",
                    "dose": "剂量建议",
                    "administration": "给药建议",
                    "definition": "术语定义",
                    "question": "临床问题",
                }.get(str(item.get("item_type") or ""), "其他临床信息")
            ),
        }
        for item in artifacts["knowledge_items"]
    ]


def candidate_item_hash(item: dict[str, Any]) -> str:
    return _item_hash(item)


def protected_item_detail(run_dir: Path, item_id: str) -> dict[str, Any]:
    items = load_multi_unit_artifacts(run_dir)["knowledge_items"]
    item = next((value for value in items if value["item_id"] == item_id), None)
    if not item:
        raise DocumentDistillationError("review_item_not_found")
    return {
        "item_id": item["item_id"],
        "item_type": item["item_type"],
        "subject": item.get("subject") or {},
        "claim_text": item["claim_text"],
        "condition_expression": item.get("condition_expression") or {},
        "required_facts": item.get("required_facts") or [],
        "source_refs": item.get("source_refs") or [],
        "extraction_engine": str(item.get("extraction_engine") or "current"),
        "alignment_status": str(item.get("alignment_status") or ""),
    }
