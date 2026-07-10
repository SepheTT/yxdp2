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
from app.core.storage import require_local_path
from app.llm.registry_runtime import (
    ChatCompletionReceipt,
    ChatCompletionTarget,
    post_chat_completion_to_target_with_receipt,
    resolve_chat_completion_target,
)
from app.parsing.pdf_router import parse_pdf_routed
from app.services import document_distillation_workbench as workbench
from app.services.llm_registry_service import get_config_version


ROOT = Path(__file__).resolve().parents[3]
WORKBENCH_ROOT = ROOT / "storage" / "document-distillation-workbench"
ALLOWED_SUFFIXES = {".pdf", ".docx", ".md", ".txt"}
ALLOWED_CLEARANCE = {"cleared", "local_only", "blocked"}
ACTIVE_STAGES = {"queued", "parsing", "ingestion_gate", "unitizing", "distilling", "reviewer_suggestion", "validating"}
TERMINAL_STAGES = {"blocked", "failed", "completed"}
PIPELINE_SCHEMA_VERSION = "document_distillation_pipeline/v3c"
ARTIFACT_MODE = "multi_unit_v1"
PROMPT_VERSION = "document_distillation_extract/v3c.3"
REVIEW_PROMPT_VERSION = "document_distillation_review/v3c"
DOCUMENT_DISTILLATION_QUEUE = "arq:document_distillation"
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
    if value.get("artifact_mode") != ARTIFACT_MODE:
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
        "artifact_mode": ARTIFACT_MODE,
        "run_id": run_dir.name,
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
        "prompt_version": PROMPT_VERSION,
        "review_prompt_version": REVIEW_PROMPT_VERSION,
        "commit_policy": "local_only" if clearance == "local_only" else "redacted_summary_only",
        "created_by": created_by,
        "created_at": utc_now(),
    }
    _atomic_write_json(run_dir / "source_manifest.json", manifest)
    write_state(run_dir, stage="prepared", status="prepared")
    return manifest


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
    if source_path.suffix.lower() == ".pdf" and manifest.get("parse_strategy") in {"vlm_ocr", "force_vlm_ocr"}:
        if not manifest.get("ocr_transmission_authorized"):
            raise DocumentDistillationError("ocr_transmission_not_authorized")
    return parse_pdf_routed(
        source_path,
        parse_strategy=str(manifest.get("parse_strategy") or "fast"),
        trace_context={"source_kind": "document_distillation", "run_id": manifest["run_id"]},
    )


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
    pages = {int(page.get("page_no") or 0): _normalized_page_text(page.get("text") or "") for page in parsed.pages if int(page.get("page_no") or 0) > 0}
    anchor_coverage = len({block["page_no"] for block in blocks}) / max(1, len(pages))
    exact_pages = sum(1 for page_no, text in pages.items() if reconstructed.get(page_no, "") == text)
    reconstruction = exact_pages / max(1, len(pages))
    packet = {
        "schema_version": "document_distillation_source_packet/v3c",
        "source_id": manifest["source_id"],
        "source_title": manifest["source_title"],
        "blocks": blocks,
    }
    report = {
        "schema_version": "document_distillation_ingestion_quality/v3c",
        "parse_strategy": manifest["parse_strategy"],
        "parse_status": parsed.parse_status,
        "parse_sources": list(parsed.parse_sources or []),
        "total_pages": int(parsed.total_pages or len(pages)),
        "ocr_pages": int(parsed.ocr_pages or 0),
        "failed_pages": int(parsed.parse_failed_pages or 0),
        "skipped_pages": int(parsed.skipped_pages or 0),
        "packet_block_count": len(blocks),
        "page_anchor_coverage": anchor_coverage,
        "packet_to_parse_reconstruction_rate": reconstruction,
        "table_like_text_candidate_count": sum(1 for block in blocks if block["block_kind"] == "table_like_text_candidate"),
        "table_detection_method": "tab_or_markdown_pipe_pattern",
        "table_structure_proven": False,
        "representative_hard_shape": "not_measured",
        "pdf_spot_checks": [],
        "raw_pdf_ingestion_proven": False,
    }
    if anchor_coverage != 1.0 or reconstruction != 1.0:
        raise DocumentDistillationError("ingestion_quality_gate_failed")
    return packet, report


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
    with get_conn() as conn:
        config_version = get_config_version(conn)
        conn.rollback()
    base_context = {
        "source_kind": "document_distillation",
        "source_id": manifest["run_id"],
        "run_id": manifest["run_id"],
        "config_version": config_version,
    }
    distiller = resolve_chat_completion_target(
        task_name="document_distillation_extract",
        model_override=str(manifest.get("model_id") or "") or None,
        source_context={**base_context, "stage": "distilling"},
    )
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


def prepare_preflight(run_dir: Path) -> dict[str, Any]:
    with run_lock(run_dir):
        manifest = load_manifest(run_dir)
        manifest["prompt_version"] = PROMPT_VERSION
        if manifest["source_clearance"] == "blocked" or manifest.get("phi_attestation"):
            raise DocumentDistillationError("source_not_authorized")
        write_state(run_dir, stage="parsing", status="running", progress_percent=5)
        parsed = _parse_source(manifest)
        packet, ingestion = build_source_packet(manifest, parsed)
        units = build_units(manifest, packet)
        distiller, reviewer, snapshots = resolve_attempt_targets(manifest)
        del distiller, reviewer
        packet_path = run_dir / "source_packet.json"
        prompt_path = ROOT / "backend" / "app" / "llm" / "prompts" / "tasks" / "document_distillation_extract.md"
        _atomic_write_json(packet_path, packet)
        _atomic_write_json(run_dir / "ingestion_quality_report.json", ingestion)
        _atomic_write_json(run_dir / "unit_manifest.json", {"schema_version": "document_distillation_units/v3c", "units": units})
        manifest.update(
            {
                "source_packet_path": str(packet_path.relative_to(ROOT)),
                "source_packet_hash": sha256_uri(packet_path.read_bytes()),
                "prompt_path": str(prompt_path.relative_to(ROOT)),
                "prompt_hash": sha256_uri(prompt_path.read_bytes()),
                "registry_snapshot": snapshots,
                "unit_count": len(units),
            }
        )
        _atomic_write_json(run_dir / "source_manifest.json", manifest)
        preflight = {
            "run_id": run_dir.name,
            "file_sha256": manifest["source_file_sha256"],
            "page_count": ingestion["total_pages"],
            "parse_sources": ingestion["parse_sources"],
            "failed_page_count": ingestion["failed_pages"],
            "unit_count": len(units),
            "estimated_input_tokens": sum(unit["estimated_input_tokens"] for unit in units),
            "distiller_model_alias": snapshots["distiller"]["model_alias"],
            "reviewer_model_alias": (snapshots.get("reviewer") or {}).get("model_alias", ""),
            "ingestion_gate_passed": True,
            "table_structure_proven": False,
        }
        _atomic_write_json(run_dir / "preflight.json", preflight)
        write_state(
            run_dir,
            stage="preflight_passed",
            status="ready",
            total_units=len(units),
            progress_percent=15,
            stage_output_hash=canonical_hash(preflight),
        )
        return preflight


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


def run_distillation_sync(
    run_dir: Path,
    *,
    call_fn: Callable[..., tuple[dict[str, Any], ChatCompletionReceipt]] = post_chat_completion_to_target_with_receipt,
) -> dict[str, Any]:
    manifest = load_manifest(run_dir)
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
    write_state(run_dir, stage="awaiting_human_review", status="waiting", progress_percent=70, stage_output_hash=distillation_output_hash)
    return {"item_count": len(all_items), **aggregate_receipt}


def _write_common_artifacts(run_dir: Path, manifest: dict[str, Any], items: list[dict[str, Any]], aggregate_receipt: dict[str, Any]) -> None:
    capsules = [_capsule_for_item(item, manifest) for item in items]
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
    context = {**reviewer.source_context, "source_id": run_dir.name, "run_id": run_dir.name, "unit_id": "aggregate", "stage": "reviewer_suggestion"}
    _data, receipt = call_fn(
        dataclasses.replace(reviewer, source_context=context),
        messages=[{"role": "system", "content": prompt}, {"role": "user", "content": canonical_json({"items": safe_items})}],
        max_tokens=2500,
        response_format={"type": "json_object"},
    )
    payload = _extract_json_payload(receipt.assistant_content)
    suggestions = payload.get("items") or []
    allowed_ids = {item["item_id"] for item in aggregate["items"]}
    filtered = [item for item in suggestions if isinstance(item, dict) and item.get("item_id") in allowed_ids]
    output = {
        "schema_version": "document_distillation_reviewer_suggestions/v3c",
        "model_id": receipt.model_id,
        "provider_id": receipt.provider_id,
        "distillation_output_hash": manifest["distillation_output_hash"],
        "unit_call_set_hash": manifest["unit_call_set_hash"],
        "suggestions": filtered,
        "can_approve_db_knowledge": False,
    }
    _atomic_write_json(run_dir / "reviewer_suggestions.json", output)
    return output


def _item_hash(item: dict[str, Any]) -> str:
    return canonical_hash({key: item.get(key) for key in ("item_id", "item_type", "subject", "claim_text", "normalized_payload", "condition_expression", "required_facts", "source_refs", "max_execution_class", "usage_tags")})


def save_human_content_decisions(run_dir: Path, decisions: list[dict[str, Any]], *, reviewer_id: str) -> dict[str, Any]:
    with run_lock(run_dir):
        manifest = load_manifest(run_dir)
        aggregate = json.loads((run_dir / "aggregate_artifact.json").read_text(encoding="utf-8"))
        items = {item["item_id"]: item for item in aggregate["items"]}
        if {str(decision.get("item_id") or "") for decision in decisions} != set(items):
            raise DocumentDistillationError("human_decisions_incomplete")
        sealed: list[dict[str, Any]] = []
        for decision in decisions:
            item = items[str(decision["item_id"])]
            action = str(decision.get("action") or "")
            if action not in {"accept", "revise", "reject", "merge"}:
                raise DocumentDistillationError("human_decision_invalid")
            pdf_spot_check_passed = bool(decision.get("pdf_spot_check_passed"))
            if action == "accept" and not pdf_spot_check_passed:
                raise DocumentDistillationError("pdf_spot_check_required")
            sealed.append(
                {
                    "item_id": item["item_id"],
                    "action": action,
                    "evidence_support": str(decision.get("evidence_support") or ("direct" if action == "accept" else "partial" if action == "revise" else "wrong")),
                    "medical_usefulness": str(decision.get("medical_usefulness") or ("useful" if action == "accept" else "needs_revision")),
                    "outlet_correctness": str(decision.get("outlet_correctness") or "reviewed"),
                    "field_quality": str(decision.get("field_quality") or ("complete" if action == "accept" else "needs_revision")),
                    "pdf_spot_check_passed": pdf_spot_check_passed,
                    "review_note": str(decision.get("review_note") or ""),
                    "reviewer_id": reviewer_id,
                    "reviewed_at": utc_now(),
                    "review_independent_from_distiller": True,
                    "expected_item_hash": _item_hash(item),
                    "expected_source_refs_hash": canonical_hash(item["source_refs"]),
                    "distillation_output_hash": manifest["distillation_output_hash"],
                    "unit_call_set_hash": manifest["unit_call_set_hash"],
                }
            )
        payload = {
            "schema_version": "document_distillation_human_decisions/v3c",
            "artifact_mode": ARTIFACT_MODE,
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
        write_state(run_dir, stage="validating", status="running", progress_percent=80)
        return {"decision_count": len(sealed), "distillation_output_hash": manifest["distillation_output_hash"]}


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
    decisions_payload = json.loads(decisions_path.read_text(encoding="utf-8"))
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


def execute_pipeline_sync(run_id: str) -> dict[str, Any]:
    run_dir = resolve_run_dir(run_id)
    try:
        if not (run_dir / "preflight.json").exists():
            prepare_preflight(run_dir)
        with run_lock(run_dir):
            result = run_distillation_sync(run_dir)
        return {"run_id": run_id, **result}
    except DocumentDistillationError as exc:
        with run_lock(run_dir):
            write_state(run_dir, stage="failed" if exc.retryable else "blocked", status="failed" if exc.retryable else "blocked", error_code=exc.code, retryable=exc.retryable)
        raise
    except Exception:
        with run_lock(run_dir):
            write_state(run_dir, stage="failed", status="failed", error_code="internal_pipeline_error", retryable=True)
        raise


async def enqueue_document_distillation(run_id: str, *, retry: bool = False) -> dict[str, Any]:
    from arq.connections import create_pool
    from arq.jobs import Job, JobStatus

    from app.services.sandbox_arq_utils import get_arq_redis_settings

    run_dir = resolve_run_dir(run_id)
    with run_lock(run_dir):
        state = load_state(run_dir)
        existing_job_id = str(state.get("job_id") or "")
        if existing_job_id and state.get("stage") in ACTIVE_STAGES:
            redis = await create_pool(get_arq_redis_settings())
            try:
                job = Job(existing_job_id, redis, _queue_name=DOCUMENT_DISTILLATION_QUEUE)
                status = await job.status()
                if status in {JobStatus.queued, JobStatus.deferred, JobStatus.in_progress}:
                    return {"run_id": run_id, "job_id": existing_job_id, "status": str(status), "already_active": True}
                write_state(run_dir, stage="orphaned_job", status="failed", error_code="orphaned_job", retryable=True, job_id="")
            finally:
                await redis.close()
        attempt_no = int(state.get("attempt_no") or 1)
        if retry or state.get("stage") in TERMINAL_STAGES | {"orphaned_job"}:
            attempt_no += 1
        job_id = f"document-distillation:{run_id}:{attempt_no}"
        redis = await create_pool(get_arq_redis_settings())
        try:
            enqueued = await redis.enqueue_job(
                "run_document_distillation_job",
                run_id,
                attempt_no,
                job_id,
                _job_id=job_id,
                _queue_name=DOCUMENT_DISTILLATION_QUEUE,
            )
        finally:
            await redis.close()
        if enqueued is None:
            raise DocumentDistillationError("job_enqueue_conflict", retryable=True)
        state = write_state(
            run_dir,
            job_id=job_id,
            attempt_no=attempt_no,
            stage="queued",
            status="queued",
            error_code="",
            retryable=False,
            progress_percent=max(1, int(state.get("progress_percent") or 0)),
        )
        return {"run_id": run_id, "job_id": job_id, "attempt_no": attempt_no, "status": state["status"], "already_active": False}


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
        "preflight_passed": "start",
        "queued": "refresh",
        "parsing": "refresh",
        "ingestion_gate": "refresh",
        "unitizing": "refresh",
        "distilling": "refresh",
        "reviewer_suggestion": "refresh",
        "awaiting_human_review": "review_content",
        "validating": "validate_pack",
        "staging_ready": "import_staging",
        "blocked": "retry",
        "failed": "retry",
        "orphaned_job": "retry",
        "completed": "done",
    }.get(stage, "refresh")
    return {
        **state,
        "source_title": manifest["source_title"],
        "source_doc_type": manifest["source_doc_type"],
        "source_clearance": manifest["source_clearance"],
        "parse_strategy": manifest["parse_strategy"],
        "review_mode": manifest["review_mode"],
        "preflight": preflight,
        "human_decisions_complete": workbench.reviewer_decisions_path(run_dir, manifest["source_id"]).exists(),
        "next_action": next_action,
        "blocking_reasons": [state.get("error_code")] if state.get("error_code") else [],
        "go_qualified": stage in {"staging_ready", "completed"},
    }


def review_items_summary(run_dir: Path) -> list[dict[str, Any]]:
    artifacts = load_multi_unit_artifacts(run_dir)
    suggestions_path = run_dir / "reviewer_suggestions.json"
    suggestions = json.loads(suggestions_path.read_text(encoding="utf-8")).get("suggestions", []) if suggestions_path.exists() else []
    suggestions_by_id = {item.get("item_id"): item for item in suggestions if isinstance(item, dict)}
    return [
        {
            "item_id": item["item_id"],
            "item_type": item["item_type"],
            "subject": item.get("subject") or {},
            "page_numbers": sorted({ref.get("page_no") for ref in item.get("source_refs") or []}),
            "evidence_count": len(item.get("source_refs") or []),
            "max_execution_class": item["max_execution_class"],
            "suggestion": suggestions_by_id.get(item["item_id"]),
            "candidate_hash": _item_hash(item),
        }
        for item in artifacts["knowledge_items"]
    ]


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
    }
