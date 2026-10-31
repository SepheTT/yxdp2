"""Deep Agent runtime service for general_flexible + runtime_mode=deep_agent.

Orchestrates: bound file resolution → sandbox staging → agent execution → artifact collection.
"""
from __future__ import annotations

from app.services.general_run_lifecycle_service import GeneralRunCancelled, check_general_run_control

from app.services.document_figure_text_access import exclude_figure_text_sql

import json as _json
import hashlib
import logging
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_all, fetch_one, utc_now_iso
from app.core.storage import FILE_RESOLVER_MODE_STRICT, FileResolverError, require_local_path, resolver_error_code
from app.llm.registry_runtime import next_visible_output_recovery_budget
from app.services.artifact_file_validation import (
    build_persist_receipt,
    filter_valid_output_artifacts,
    validate_artifact_file,
)
from app.services.launch_contract_service import finalize_runtime_completion

logger = logging.getLogger(__name__)
_LEGACY_ASSEMBLE_REPORT_RE = re.compile(r"(?:^|[\s;&|])(?:python(?:3)?\s+)?(?:/skill/scripts/)?assemble_report\.py(?:\s|$)")
_LEGACY_SCAN_STRUCTURE_RE = re.compile(r"(?:^|[\s;&|])(?:python(?:3)?\s+)?(?:/skill/scripts/)?scan_structure\.py(?:\s|$)")
_EXECUTION_STDERR_EXCERPT_CHARS = 2000
_EXECUTION_RECOVERY_MAX_TOKENS = 4096
_ENVELOPE_RECOVERY_MAX_TOKENS = 8192
# Empty-response classes that carry current-response evidence of a recoverable
# cause. Everything else fails closed rather than burning another blind round.
_EMPTY_ENVELOPE_BUDGET_RECOVERABLE = frozenset({"truncated", "reasoning_only"})
_EMPTY_ENVELOPE_PROMPT_RECOVERABLE = frozenset({"sanitized_away"})
_ENVELOPE_RECOVERY_MESSAGES = {
    "empty_response": (
        "[系统] 你上一次响应没有可用正文。这是本次运行唯一一次分类恢复机会。"
        "请只输出当前代码协议要求的最终 plan/code，不要输出内部推理过程或工具控制标记；"
        "如果无法继续，请直接说明原因，不要声称已经生成结果。"
    ),
    "truncated_response": (
        "[系统] 你上一次输出在长度上限处被截断（finish_reason=length），没有完整结束，"
        "已被丢弃。这是本次运行唯一一次分类恢复机会。"
        "请重新输出完整、可直接使用的最终 plan/code，不要输出内部推理过程或工具控制标记；"
        "如果预算不足以一次给出全部内容，请只输出下一步可执行的最小完整代码块。"
    ),
}


class DeepAgentError(RuntimeError):
    """Carries partial trace for failed deep agent runs."""

    def __init__(self, message: str, partial_trace: dict | None = None):
        super().__init__(message)
        self.partial_trace = partial_trace


class EvidenceConvergenceInputError(DeepAgentError):
    """Raised when an Evidence-Convergence (ECL) run receives malformed input.

    Phase A only defines the contract; runtime capture + write-back of
    error_stage is deferred to A4b. The stable stage string lets the failure
    surface distinctly from a generic execution error.
    """

    error_stage = "convergence_input_invalid"


def _runtime_input_display_name(file_row: dict[str, Any]) -> str:
    legacy_name = str(file_row.get("stored_path") or "").replace("\\", "/").rsplit("/", 1)[-1]
    raw_name = (
        file_row.get("_staged_name")
        or file_row.get("original_name")
        or Path(str(file_row.get("storage_key") or "")).name
        or legacy_name
    )
    return str(raw_name or "file")


def _collect_stage_file_warnings(files: list[dict[str, Any]], *, label: str) -> list[str]:
    warnings: list[str] = []
    for file_row in files:
        error = str(file_row.get("_stage_error") or "").strip()
        if not error:
            continue
        file_id = str(file_row.get("file_id") or "").strip() or "unknown-file"
        warnings.append(f"{label}_file_skipped:{file_id}({error})")
    return warnings


def _iter_promptable_files(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [file_row for file_row in files if not str(file_row.get("_stage_error") or "").strip()]


def _load_version_meta_object(version_meta: dict[str, Any], field_name: str) -> dict[str, Any] | None:
    value = version_meta.get(field_name)
    if isinstance(value, dict):
        return value
    raw = version_meta.get(f"{field_name}_json")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = _json.loads(raw)
        except (ValueError, TypeError):
            return None
        if isinstance(parsed, dict):
            return parsed
    return None


def _resolve_runtime_authoring_bundle(version_meta: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(version_meta, dict):
        return None
    existing = version_meta.get("authoring_bundle")
    if isinstance(existing, dict):
        return existing

    from app.services.skill_authoring_service import resolve_skill_authoring_bundle

    explicit_fields = {
        field_name
        for field_name in ("section_schema", "facts_contract", "report_template", "authoring_meta")
        if version_meta.get(field_name) is not None or version_meta.get(f"{field_name}_json") is not None
    }
    bundle = resolve_skill_authoring_bundle(
        review_type=str(
            version_meta.get("applicable_review_type")
            or version_meta.get("review_type")
            or ""
        ),
        capability_type=str(version_meta.get("capability_type") or ""),
        section_schema=_load_version_meta_object(version_meta, "section_schema"),
        facts_contract=_load_version_meta_object(version_meta, "facts_contract"),
        report_template=_load_version_meta_object(version_meta, "report_template"),
        authoring_meta=_load_version_meta_object(version_meta, "authoring_meta"),
        fill_missing=True,
        explicit_fields=explicit_fields,
    )
    if any(isinstance(bundle.get(key), dict) for key in ("section_schema", "facts_contract", "report_template", "authoring_meta")):
        version_meta["authoring_bundle"] = bundle
        return bundle
    return None


def _document_runtime_contract_active(version_meta: dict[str, Any] | None) -> bool:
    if not isinstance(version_meta, dict):
        return False
    work_files = [str(item).strip() for item in (version_meta.get("prewarmed_work_files") or []) if str(item).strip()]
    return any(item.endswith("/facts_contract_summary.json") for item in work_files)


def _code_block_uses_legacy_assemble_report(code_block: str, lang: str, version_meta: dict[str, Any] | None) -> bool:
    if not _document_runtime_contract_active(version_meta):
        return False
    normalized = " ".join(str(code_block or "").split()).strip()
    if not normalized:
        return False
    if lang == "bash":
        return bool(_LEGACY_ASSEMBLE_REPORT_RE.search(normalized))
    return "assemble_report.py" in normalized


def _code_block_uses_legacy_scan_structure(code_block: str, lang: str, version_meta: dict[str, Any] | None) -> bool:
    if not _document_runtime_contract_active(version_meta):
        return False
    normalized = " ".join(str(code_block or "").split()).strip()
    if not normalized:
        return False
    if lang == "bash":
        return bool(_LEGACY_SCAN_STRUCTURE_RE.search(normalized))
    return "scan_structure.py" in normalized


def _find_document_runtime_source_file(input_dir: Path) -> tuple[str, str] | None:
    if not input_dir.is_dir():
        return None

    parsed_candidates = sorted(path for path in input_dir.iterdir() if path.is_file() and path.name.endswith(".parsed.txt"))
    for candidate in parsed_candidates:
        try:
            content = candidate.read_text(encoding="utf-8")
        except OSError:
            continue
        if content.strip():
            return candidate.name, content

    text_candidates = sorted(path for path in input_dir.iterdir() if path.is_file() and path.suffix.lower() == ".txt")
    for candidate in text_candidates:
        try:
            content = candidate.read_text(encoding="utf-8")
        except OSError:
            continue
        if "<<<PAGE " in content and content.strip():
            return candidate.name, content
    return None


def _build_document_runtime_prewarm(version_meta: dict[str, Any], input_dir: Path) -> dict[str, Any] | None:
    from app.services.document_runtime_service import build_document_scan_bundle
    from app.services.document_rule_citation_service import (
        build_rule_citation_registry_from_directory,
        merge_rule_citation_registries,
    )

    authoring_bundle = _resolve_runtime_authoring_bundle(version_meta)
    if not isinstance(authoring_bundle, dict):
        return None
    section_schema = authoring_bundle.get("section_schema")
    facts_contract = authoring_bundle.get("facts_contract")
    if not isinstance(section_schema, dict) or not isinstance(facts_contract, dict):
        return None

    source = _find_document_runtime_source_file(input_dir)
    if not source:
        return None
    source_file, parsed_text = source
    scan_bundle = build_document_scan_bundle(
        parsed_text=parsed_text,
        section_schema=section_schema,
        facts_contract=facts_contract,
        source_file=source_file,
    )
    existing_registry = version_meta.get("rule_citation_registry") if isinstance(version_meta, dict) else None
    scanned_registry = build_rule_citation_registry_from_directory(input_dir)
    rule_citation_registry = merge_rule_citation_registries(existing_registry, scanned_registry)

    work_files: list[tuple[str, str]] = [
        (
            "/work/scan_summary.json",
            _json.dumps(scan_bundle.get("scan_summary") or {}, ensure_ascii=False, indent=2),
        )
    ]
    contract_summary = scan_bundle.get("contract_summary") or {}
    if contract_summary:
        work_files.append(
            (
                "/work/facts_contract_summary.json",
                _json.dumps(contract_summary, ensure_ascii=False, indent=2),
            )
        )
    field_check_summary = scan_bundle.get("field_check_summary") or {}
    if field_check_summary:
        work_files.append(
            (
                "/work/field_check_summary.json",
                _json.dumps(field_check_summary, ensure_ascii=False, indent=2),
            )
        )
    if rule_citation_registry:
        work_files.append(
            (
                "/work/rule_citation_registry.json",
                _json.dumps(rule_citation_registry, ensure_ascii=False, indent=2),
            )
        )
    for section in scan_bundle.get("section_files") or []:
        index = int(section.get("index") or 0)
        work_files.append(
            (
                f"/work/section_{index}.json",
                _json.dumps(section, ensure_ascii=False, indent=2),
            )
        )
    for batch in scan_bundle.get("batch_files") or []:
        batch_file = str(batch.get("batch_file") or "").strip()
        if not batch_file:
            continue
        work_files.append(
            (
                f"/work/{batch_file}",
                _json.dumps(batch, ensure_ascii=False, indent=2),
            )
        )
    for template in scan_bundle.get("result_template_files") or []:
        template_file = str(template.get("template_file") or "").strip()
        payload = template.get("payload")
        if not template_file or not isinstance(payload, dict):
            continue
        work_files.append(
            (
                f"/work/{template_file}",
                _json.dumps(payload, ensure_ascii=False, indent=2),
            )
        )

    return {
        "source_file": source_file,
        "scan_bundle": scan_bundle,
        "field_check_summary": scan_bundle.get("field_check_summary") or {},
        "rule_citation_registry": rule_citation_registry,
        "work_files": work_files,
        "paths": [path for path, _content in work_files],
    }


def _build_prewarmed_work_file_section(version_meta: dict[str, Any] | None) -> str:
    if not isinstance(version_meta, dict):
        return ""
    work_files = [str(item).strip() for item in (version_meta.get("prewarmed_work_files") or []) if str(item).strip()]
    if not work_files:
        return ""

    source_file = str(version_meta.get("document_runtime_source_file") or "").strip()
    intro = "- 以下 /work 文件已依据当前版本真源预生成，优先复用，不要重新扫描原文覆盖它们。\n"
    intro += "- 这些文件已完全替代 legacy `scan_structure.py`；`scan_structure.py` 仅作为平台预热文件缺失时的安全兜底，当预热文件存在时绝对禁止执行。\n"
    if source_file:
        intro += f"- 源文件：`{source_file}`\n"
    if any(item.endswith("/facts_contract_summary.json") for item in work_files):
        intro += "- `facts_contract_summary.json` 描述了必须产出的 `result_*.json`、字段契约与对应模板。\n"
    if any(item.endswith("/field_check_summary.json") for item in work_files):
        intro += "- `field_check_summary.json` 提供字段级确定性提示；高置信度 fail/review 项应优先参考，避免遗漏显式空值或占位符。\n"
    if any(item.endswith("/rule_citation_registry.json") for item in work_files):
        intro += "- `rule_citation_registry.json` 提供规则编号到真实参考文档摘录的映射；生成报告或说明依据时优先复用它。\n"
    if any("/result_template_" in item for item in work_files):
        intro += "- `result_template_*.json` 是结果骨架示例；请参照它们生成对应的 `result_*.json`，不要把模板文件当成最终结果。\n"
        intro += "- 当契约要求的 `result_*.json` 已写完整后，系统会自动校验并补全 `/output/report.md`；legacy `assemble_report.py` 仅用于平台预热文件缺失时的安全兜底，预热存在时绝对禁止执行。\n"
    lines = "\n".join(f"- {path}" for path in work_files[:12])
    if len(work_files) > 12:
        lines += f"\n- 以及其余 {len(work_files) - 12} 个同类文件"
    return f"\n## 已预热运行文件\n{intro}{lines}\n"


def _load_document_result_files(session: Any) -> list[dict[str, Any]]:
    ok, entries, _err = session.list_directory("/work", recursive=False, max_entries=400)
    if not ok:
        return []

    result_files: list[dict[str, Any]] = []
    for entry in entries:
        if entry.get("type") != "file":
            continue
        rel_path = str(entry.get("path") or "").strip()
        name = Path(rel_path).name
        if not name.startswith("result_") or not name.endswith(".json"):
            continue
        # prewarm writes result_template_*.json as skeletons; those are NOT
        # LLM-produced results. Skip to avoid feeding them to the validator.
        if name.startswith("result_template_"):
            continue
        runtime_path = f"/work/{rel_path}" if rel_path else f"/work/{name}"
        ok_read, payload = session.read_text_file(runtime_path, max_chars=256 * 1024, offset=0)
        if not ok_read:
            continue
        try:
            parsed = _json.loads(payload)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            # Inject source filename so validator can do precise per-file
            # attribution when the same checklist_category has multiple batches.
            parsed.setdefault("_source_file", name)
            result_files.append(parsed)
    return result_files


def _output_has_report_artifact(session: Any) -> bool:
    ok, entries, _err = session.list_directory("/output", recursive=True, max_entries=200)
    if not ok:
        return False
    return any(
        entry.get("type") == "file" and Path(str(entry.get("path") or "")).name == "report.md"
        for entry in entries
    )


def _format_contract_fatal_summary(fatal_errors: list[dict[str, Any]]) -> str:
    """Short actionable summary of contract-validation fatals for LLM retry prompts.

    Kept to ≤3 lines so the DeepAgentError message stays readable. Full list is
    still shipped via ``partial_trace.fatal_errors`` for audit.
    """
    if not fatal_errors:
        return ""
    lines: list[str] = []
    for item in fatal_errors[:3]:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "error").strip()
        result_file = str(item.get("result_file") or "").strip()
        message = str(item.get("message") or "").strip()
        prefix = f"[{code}]" + (f" {result_file}" if result_file else "")
        lines.append(f"{prefix}: {message}")
    extra = len(fatal_errors) - 3
    if extra > 0:
        lines.append(f"...(+{extra} more errors)")
    return " | ".join(lines)


# ─── Context compression helpers ─────────────────────────────────────

_CONTEXT_CHAR_LIMIT = 48000
_PROTECTED_COUNT = 2  # system + original user


def _maybe_trim_history(messages: list[dict], trace_steps: list[dict]) -> None:
    """Trim oldest turn units when total chars exceed limit.

    Protects messages[0] (system) and messages[1] (original user request).
    A turn unit is: assistant + following user = 2 msgs, or standalone assistant = 1 msg.
    """
    total = sum(len(m.get("content", "") or "") for m in messages)
    trimmed = 0

    while total > _CONTEXT_CHAR_LIMIT and len(messages) > _PROTECTED_COUNT:
        idx = _PROTECTED_COUNT
        if idx >= len(messages):
            break
        # Determine turn size: assistant + following user = 2, standalone = 1
        turn_size = 1
        if (messages[idx].get("role") == "assistant"
                and idx + 1 < len(messages)
                and messages[idx + 1].get("role") == "user"):
            turn_size = 2

        for _ in range(turn_size):
            if len(messages) <= _PROTECTED_COUNT:
                break
            removed = messages.pop(_PROTECTED_COUNT)
            total -= len(removed.get("content", "") or "")
            trimmed += 1

    if trimmed > 0:
        trace_steps.append({
            "tool": "context_trim",
            "messages_removed": trimmed,
            "remaining_messages": len(messages),
            "remaining_chars": total,
            "timestamp": utc_now_iso(),
        })


# ─── Bound file resolution ──────────────────────────────────────────

def resolve_bound_files(
    conn: Any,
    skill_id: str,
    *,
    user_id: str = "system",
    is_admin: bool = False,
    selected_doc_ids: list[str] | None = None,
    selected_collection_ids: list[str] | None = None,
    reference_doc_ids: list[str] | None = None,
) -> list[dict]:
    """Resolve bound files for a skill: skill_kb_bindings → kb_documents → files.

    Returns list of dicts with file_id, stored_path, file_sha256, original_name.
    Only includes files that are searchable, active, AND readable by the caller.
    """
    from app.services.library_access_service import resolve_readable_doc_ids_for_skill

    # Get doc_ids the caller can actually read AND that are bound to this skill
    readable_doc_ids = resolve_readable_doc_ids_for_skill(
        conn, user_id=user_id, is_admin=is_admin, skill_id=skill_id,
    ) if reference_doc_ids is None else reference_doc_ids
    selected_doc_id_set = {
        str(item or "").strip()
        for item in (selected_doc_ids or [])
        if str(item or "").strip()
    }
    selected_collection_id_set = {
        str(item or "").strip()
        for item in (selected_collection_ids or [])
        if str(item or "").strip()
    }

    if selected_doc_id_set and reference_doc_ids is None:
        readable_doc_ids = [doc_id for doc_id in readable_doc_ids if doc_id in selected_doc_id_set]
    if not readable_doc_ids:
        return []

    placeholders = ", ".join(["%s"] * len(readable_doc_ids))
    rows = fetch_all(conn, f"""
        SELECT f.file_id, f.stored_path, f.storage_backend, f.storage_key,
               f.file_sha256, f.original_name, kd.doc_id, f.folder_id
        FROM kb_documents kd
        JOIN files f ON f.file_id = kd.source_file_id
        WHERE kd.doc_id IN ({placeholders})
          AND kd.is_searchable IS TRUE
          AND f.lifecycle_status = 'active'
        ORDER BY f.original_name
    """, tuple(readable_doc_ids))

    result = []
    for r in rows:
        d = dict(r)
        if reference_doc_ids is None and selected_collection_id_set and not selected_doc_id_set and str(d.get("folder_id") or "") not in selected_collection_id_set:
            continue
        d["stored_path"] = str(require_local_path(d))
        result.append(d)
    return result


def freeze_bound_files_snapshot(files: list[dict]) -> str:
    """Create a storage-aware JSON snapshot of bound files for immutable audit."""
    snapshot = [
        {
            "file_id": f["file_id"],
            "stored_path": f["stored_path"],
            "storage_backend": f.get("storage_backend"),
            "storage_key": f.get("storage_key"),
            "file_sha256": f["file_sha256"],
            "original_name": f.get("original_name"),
        }
        for f in files
    ]
    return dumps_json(snapshot)


# ─── DinD path mapping ───────────────────────────────────────────────


# ─── Host staging ────────────────────────────────────────────────────

def _get_staged_dir() -> Path:
    settings = get_settings()
    return Path(settings.sandbox_staged_dir)


def _stage_file_list(staged_dir: Path, files: list[dict]) -> None:
    """Copy a list of file dicts into staged_dir with dedup and path-traversal protection."""
    from app.core.config import normalize_stored_path

    strict_mode = get_settings().file_resolver_mode == FILE_RESOLVER_MODE_STRICT
    for bf in files:
        required_runtime_input = bf.get("_required_runtime_input") is True
        raw_path = str(bf.get("stored_path") or "")
        src = Path("")
        if bf.get("storage_key") or bf.get("storage_backend"):
            try:
                src = require_local_path(bf)
            except FileResolverError as exc:
                if strict_mode:
                    bf["_stage_error"] = resolver_error_code(exc) or "FILE_RESOLUTION_FAILED"
                    logger.warning(
                        "Skipping runtime file staging in strict mode for file_id=%s: %s",
                        bf.get("file_id"),
                        bf["_stage_error"],
                    )
                    if required_runtime_input:
                        raise ValueError(bf["_stage_error"]) from exc
                    continue
                src = Path(normalize_stored_path(raw_path)) if raw_path else Path("")
            except Exception as exc:
                if strict_mode:
                    bf["_stage_error"] = "FILE_RESOLUTION_FAILED"
                    logger.warning(
                        "Skipping runtime file staging in strict mode for file_id=%s after unexpected resolver failure",
                        bf.get("file_id"),
                        exc_info=exc,
                    )
                    if required_runtime_input:
                        raise ValueError(bf["_stage_error"]) from exc
                    continue
                src = Path(normalize_stored_path(raw_path)) if raw_path else Path("")
        else:
            src = Path(raw_path)
            if not src.is_file():
                # Rebase path for cross-environment compatibility (Docker ↔ local)
                src = Path(normalize_stored_path(raw_path)) if raw_path else Path("")
        if src.is_file():
            raw_name = bf.get("_staged_name") or bf.get("original_name") or src.name
            dest_name = Path(raw_name).name  # strips directory components
            if not dest_name or dest_name in (".", ".."):
                dest_name = src.name
            dest = staged_dir / dest_name
            if dest.exists():
                stem = dest.stem
                suffix = dest.suffix
                stable_id = str(bf.get("artifact_id") or bf.get("file_id") or "input")[:24]
                dest = staged_dir / f"{stem}_{stable_id}{suffix}"
            shutil.copy2(str(src), str(dest))
            bf["_staged_name"] = dest.name
            if required_runtime_input:
                expected_hash = str(bf.get("_expected_sha256") or "").strip().lower()
                if not dest.is_file():
                    raise ValueError("required_runtime_input_staging_failed")
                actual_hash = hashlib.sha256(dest.read_bytes()).hexdigest()
                if not expected_hash or actual_hash != expected_hash:
                    dest.unlink(missing_ok=True)
                    raise ValueError("required_runtime_input_hash_mismatch")
        else:
            bf["_stage_error"] = "required_runtime_input_missing"
            logger.warning("File not found on disk: %s (also tried: %s)", raw_path, normalize_stored_path(raw_path))
            if required_runtime_input:
                raise ValueError("required_runtime_input_missing")


def stage_input_files(run_id: str, bound_files: list[dict], *, runtime_files: list[dict] | None = None) -> Path:
    """Copy bound files and runtime-uploaded files to a host temp dir for Docker bind mount.

    Returns the host directory path (to mount as /input:ro).

    For runtime PDF files that have been OCR'd into kb_chunks, an additional
    `.parsed.txt` file is exported alongside the original PDF so that sandbox
    scripts can read the text content directly (without needing pymupdf).
    """
    staged_dir = _get_staged_dir() / run_id / "input"
    staged_dir.mkdir(parents=True, exist_ok=True)

    _stage_file_list(staged_dir, bound_files)
    if runtime_files:
        _stage_file_list(staged_dir, runtime_files)
        _export_parsed_text_for_pdfs(staged_dir, runtime_files)

    return staged_dir


def _export_parsed_text_for_pdfs(staged_dir: Path, runtime_files: list[dict]) -> None:
    """For PDF runtime files with KB-parsed chunks, export a .parsed.txt alongside."""
    from app.core.database import fetch_all, fetch_one, get_conn

    for rf in runtime_files:
        file_name = str(rf.get("original_name") or rf.get("storage_key") or rf.get("stored_path") or "")
        if not file_name.lower().endswith(".pdf"):
            continue
        file_id = rf.get("file_id")
        if not file_id:
            continue
        staged_name = rf.get("_staged_name", "")
        if not staged_name:
            continue

        try:
            with get_conn() as conn:
                doc_row = fetch_one(conn,
                    """SELECT doc_id, active_parse_run_id, active_retrieval_projection_id
                         FROM kb_documents
                        WHERE source_file_id = %s AND is_searchable = TRUE""",
                    (file_id,))
                if not doc_row:
                    continue
                # D14: active-only, and the query must pin the scope as well as
                # the run. Without `source_scope` this would also pick up the
                # document_source / case rows that share this doc_id, and
                # without the run it would interleave a staged rebuild's text
                # with the version that is actually being served.
                chunks = fetch_all(conn,
                    f"""SELECT page_no, chunk_text FROM retrieval_chunks
                        WHERE doc_id = %s
                          AND source_scope = 'kb'
                          AND run_id IS NOT DISTINCT FROM %s
                          AND projection_id IS NOT DISTINCT FROM %s
                          AND {exclude_figure_text_sql("source_ref_json")}
                        ORDER BY paragraph_id""",
                    (
                        doc_row["doc_id"],
                        doc_row.get("active_parse_run_id"),
                        doc_row.get("active_retrieval_projection_id"),
                    ))
                if not chunks:
                    continue

            # Clean HTML artifacts and group by page_no
            from app.services.general_task_service import _clean_ocr_html

            pages: dict[int, list[str]] = {}
            last_page = 1
            for c in chunks:
                pg = c.get("page_no")
                if pg is None:
                    pg = last_page
                else:
                    pg = int(pg)
                    last_page = pg
                pages.setdefault(pg, []).append(_clean_ocr_html(c["chunk_text"]))

            # Build page-structured text with <<<PAGE N>>> markers
            parts: list[str] = []
            for pg in sorted(pages.keys()):
                parts.append(f"<<<PAGE {pg}>>>")
                parts.append("\n".join(pages[pg]))
            text = "\n".join(parts)

            txt_name = Path(staged_name).stem + ".parsed.txt"
            txt_path = staged_dir / txt_name
            txt_path.write_text(text, encoding="utf-8")
            logger.info("Exported parsed text for %s → %s (%d chars, %d pages)", staged_name, txt_name, len(text), len(pages))
        except Exception:
            logger.warning("Failed to export parsed text for %s", staged_name, exc_info=True)


def cleanup_staged_dir(run_id: str) -> None:
    """Remove the host staged directory for a run."""
    staged_dir = _get_staged_dir() / run_id
    if staged_dir.exists():
        shutil.rmtree(str(staged_dir), ignore_errors=True)


def janitor_cleanup_stale(max_age_hours: int = 2) -> int:
    """Clean up staged directories older than max_age_hours. Returns count removed."""
    staged_root = _get_staged_dir()
    if not staged_root.exists():
        return 0

    import os
    now = time.time()
    removed = 0
    for entry in staged_root.iterdir():
        if entry.is_dir():
            age_hours = (now - entry.stat().st_mtime) / 3600
            if age_hours > max_age_hours:
                shutil.rmtree(str(entry), ignore_errors=True)
                removed += 1
                logger.info("Janitor cleaned stale staged dir: %s (age=%.1fh)", entry.name, age_hours)
    return removed


# ─── Artifact persistence ────────────────────────────────────────────

def _get_artifacts_dir() -> Path:
    settings = get_settings()
    return Path(settings.storage_root) / "artifacts"


def _persist_artifacts(run_id: str, staged_output_dir: Path, artifacts: list[dict]) -> list[dict]:
    """Move artifacts from staged output dir to persistent storage.

    Returns updated artifact list with persistent stored_path.
    """
    persist_dir = _get_artifacts_dir() / run_id
    persist_dir.mkdir(parents=True, exist_ok=True)

    updated = []
    for art in artifacts:
        src = staged_output_dir / art["path"]
        if not src.is_file():
            logger.warning("Artifact source not found: %s", src)
            continue
        validation = validate_artifact_file(src, art.get("path") or art.get("name"))
        if not validation.valid:
            logger.warning("Skipping invalid artifact file: %s (%s)", src, validation.reason)
            continue
        dest = persist_dir / art["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        updated.append({
            **art,
            "stored_path": str(dest),
        })

    return updated


def _filter_invalid_output_artifacts(staged_output_dir: Path, artifacts: list[dict]) -> tuple[list[dict], list[dict]]:
    """Filter files whose extension claims a binary deliverable but bytes disagree."""
    return filter_valid_output_artifacts(staged_output_dir, artifacts)


def _artifact_validation_warning(rejection: dict) -> str:
    validation = rejection.get("validation") if isinstance(rejection, dict) else {}
    reason = validation.get("reason") if isinstance(validation, dict) else "invalid_artifact_file"
    path = rejection.get("path") or rejection.get("name") or "unknown"
    return f"invalid_output_artifact_skipped:{path}({reason})"


# ─── Sandbox execution ───────────────────────────────────────────────

def run_deep_agent(
    *,
    run_id: str,
    system_prompt: str,
    user_input: str,
    bound_files: list[dict],
    agent_policy: dict,
    version_meta: dict,
    llm_config: Optional[dict] = None,
    runtime_files: list[dict] | None = None,
    progress_callback: Any | None = None,
) -> dict:
    """Execute a deep agent run in sandbox.

    Returns dict with keys: output, artifacts, warnings, trace, sandbox_session_id.
    """
    from app.services.decision_rules_lifecycle import declaration as decision_declaration
    decision_declaration(version_meta or {})
    settings = get_settings()
    image = agent_policy.get("sandbox_image") or settings.sandbox_image
    max_steps = agent_policy.get("max_steps", 60)
    timeout = settings.sandbox_timeout_seconds
    warnings: list[str] = []

    # Stage input files
    input_dir = stage_input_files(run_id, bound_files, runtime_files=runtime_files)
    warnings.extend(_collect_stage_file_warnings(bound_files, label="bound"))
    if runtime_files:
        warnings.extend(_collect_stage_file_warnings(runtime_files, label="runtime"))
    run_staged_dir = _get_staged_dir() / run_id
    output_dir = run_staged_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    sandbox_session_id = str(uuid.uuid4())
    artifacts: list[dict] = []
    # Completion evidence for the host verdict below; declared here so a run that
    # produced nothing still reaches the finalizer with an explicit empty receipt.
    completion_rejected: list[dict] = []
    persist_receipt: dict[str, Any] = {}
    output_text = ""
    last_stderr = ""  # for classify_exit disambiguation

    # Initialized before try — safe to reference in DeepAgentError packaging
    trace_steps: list[dict] = []
    llm_call_count = 0
    total_start = time.monotonic()
    last_success_output = ""
    prewarmed_scan_bundle: dict[str, Any] | None = None

    # Planning mode vs single-step mode (mutually exclusive)
    planning_enabled = settings.deep_agent_planning
    awaiting_final_answer = False
    use_await_guard = not planning_enabled
    allow_followup = bool(agent_policy.get("allow_followup_code_after_success", False))
    _session_backend = "unknown"  # updated once session is created
    default_llm_max_tokens = 2048

    def _emit_progress(
        *,
        event_type: str = "progress",
        status: str = "running",
        label: str,
        detail: str = "",
        payload: Optional[dict[str, Any]] = None,
    ) -> None:
        if progress_callback is None:
            return
        progress_callback(
            {
                "event_type": event_type,
                "status": status,
                "label": label,
                "detail": detail,
                "payload": payload or {},
            }
        )

    def _build_partial_trace() -> dict:
        return {
            "steps": trace_steps,
            "planning_enabled": planning_enabled,
            "total_llm_calls": llm_call_count,
            "total_duration_ms": int((time.monotonic() - total_start) * 1000),
            "sandbox_backend": _session_backend,
        }

    try:
        from app.services.sandbox_backend_adapter import create_sandbox_session, classify_exit

        # Mount bundle directory if available
        skill_dir = version_meta.get("bundle_root_path") if version_meta else None
        # Path mapping is handled inside the adapter — pass raw paths
        with create_sandbox_session(
            image=image,
            input_dir=str(input_dir),
            skill_dir=skill_dir,
            timeout=agent_policy.get("timeout_override") or timeout,
            network_disabled=agent_policy.get("network_enabled") is not True,
            run_id=run_id,
        ) as session:
            _session_backend = session.backend_name
            _emit_progress(
                event_type="sandbox_ready",
                label="沙箱已启动",
                detail=f"backend={session.backend_name}",
                payload={"backend": session.backend_name, "start_ms": session.start_ms},
            )
            prewarm = _build_document_runtime_prewarm(version_meta, input_dir)
            if prewarm:
                _emit_progress(
                    event_type="document_runtime_prewarm_started",
                    label="预热文书运行文件",
                    detail=prewarm["source_file"],
                    payload={"source_file": prewarm["source_file"]},
                )
                failed_path = ""
                failed_error = ""
                for runtime_path, content in prewarm["work_files"]:
                    ok, err = session.write_text_file(runtime_path, content, append=False)
                    if not ok:
                        failed_path = runtime_path
                        failed_error = err or "unknown error"
                        break
                if failed_path:
                    warnings.append("document_runtime_prewarm_failed")
                    trace_steps.append(
                        {
                            "step": 0,
                            "tool": "document_runtime_prewarm",
                            "error": failed_error,
                            "path": failed_path,
                            "timestamp": utc_now_iso(),
                        }
                    )
                else:
                    version_meta["prewarmed_work_files"] = list(prewarm["paths"])
                    version_meta["document_runtime_source_file"] = prewarm["source_file"]
                    version_meta["rule_citation_registry"] = prewarm.get("rule_citation_registry") or {}
                    prewarmed_scan_bundle = prewarm["scan_bundle"]
                    trace_steps.append(
                        {
                            "step": 0,
                            "tool": "document_runtime_prewarm",
                            "source_file": prewarm["source_file"],
                            "sections_found": int(
                                (prewarm["scan_bundle"].get("scan_summary") or {}).get("sections_found") or 0
                            ),
                            "batch_count": len(prewarm["scan_bundle"].get("batch_files") or []),
                            "rule_citation_count": len(prewarm.get("rule_citation_registry") or {}),
                            "timestamp": utc_now_iso(),
                        }
                    )
                    _emit_progress(
                        event_type="document_runtime_prewarm_finished",
                        label="文书运行文件已预热",
                        detail=prewarm["source_file"],
                        payload={"file_count": len(prewarm["paths"])},
                    )
            # Build agent instructions
            file_lines = [
                f"- /input/{_runtime_input_display_name(bf)}"
                for bf in _iter_promptable_files(bound_files)
            ]
            if runtime_files:
                file_lines.extend(
                    f"- /input/{_runtime_input_display_name(rf)}  [用户上传]"
                    for rf in _iter_promptable_files(runtime_files)
                )
            file_listing = "\n".join(file_lines)
            skill_section = ""
            if skill_dir:
                skill_section = (
                    f"- 技能资源在 /skill 目录下（只读），包含脚本、参考文件和资源\n"
                )
            prewarmed_work_section = _build_prewarmed_work_file_section(version_meta)

            # The active runtime manifest is the executable truth.  Imported or
            # manually revised versions can legitimately lack a compatibility
            # report even though the selected image contains a pinned Node toolchain.
            # Hiding Node in that case makes the generic fallback instruction below
            # override a Skill that explicitly requires a Node library (for example,
            # a presentation Skill that requires PptxGenJS).
            from app.services.sandbox_build_service import get_active_packages_for_prompt

            _pkgs = get_active_packages_for_prompt()
            _py_list = _pkgs.get("python", [])
            _npm_list = _pkgs.get("npm", [])
            capabilities = (version_meta.get("required_capabilities") or []) if version_meta else []
            has_node = "node_runtime" in capabilities or bool(_npm_list)
            if has_node:
                runtime_line = "- 已预装：Python 3.11 + Node.js 20（ESM 模式）\n"
                lang_line = "- 可以用 ```python 或 ```javascript（ESM）代码块\n"
                cjs_line = (
                    "- 如需 CommonJS，先写入 /work/*.cjs，再用 ```bash 代码块运行 node /work/xxx.cjs；"
                    "也可直接运行 /skill 下已有的 .cjs 脚本\n"
                )
            else:
                runtime_line = "- 已预装：Python 3.11\n"
                lang_line = "- 可以用 ```python 代码块\n"
                cjs_line = ""

            # Truncate to 20 packages for prompt brevity
            if len(_py_list) > 20:
                py_pkg_line = f"- Python 包：{'、'.join(_py_list[:20])}等 {len(_py_list)} 个包\n"
            else:
                py_pkg_line = f"- Python 包：{'、'.join(_py_list)}\n" if _py_list else ""
            if has_node and _npm_list:
                npm_pkg_line = f"- Node.js 全局包：{'、'.join(_npm_list)}\n"
            else:
                npm_pkg_line = ""

            instructions = (
                f"{system_prompt}\n\n"
                f"## 可用文件\n{file_listing}\n\n"
                f"## 沙箱环境\n"
                f"{runtime_line}"
                f"{py_pkg_line}"
                f"{lang_line}"
                f"{cjs_line}"
                f"{npm_pkg_line}"
                f"- /input — 绑定文件（只读）\n"
                f"{skill_section}"
                f"{prewarmed_work_section}"
                f"- /work — 工作目录\n"
                f"- /output — 结果文件写到此处\n"
                f"{'- 已启用联网，可进行 HTTP 请求' if agent_policy.get('network_enabled') is True else '- 不能联网，不能额外安装包'}\n"
                f"- 最多 {max_steps} 步\n"
            )

            # Output and HTML rules
            instructions += (
                "\n## 重要：代码执行方式\n"
                "- 你必须使用 ```python 或 ```bash 代码块来执行代码\n"
                "- 禁止使用 function call、tool_call 或任何非代码块格式来执行操作\n"
                "- 写文件请用 Python 代码：open('/output/xxx', 'w').write(content)\n"
                "- 如果写入 /work 或 /output 下的子目录文件，先创建父目录（例如 Path('/output/foo').mkdir(parents=True, exist_ok=True)）\n"
                "- 不要使用 write_file、create_file 等不存在的工具\n"
                "\n## 输出规则\n"
                "- 生成 PPT 时遵循当前 Skill 明确指定的库和流程；仅在 Skill 未指定时默认使用 python-pptx。"
                "生成 Excel 默认用 openpyxl，生成 Word 默认用 python-docx\n"
                "- 大文件（HTML、PPT、代码、数据等）必须写到 /output/ 目录，不要直接 print 到 stdout\n"
                "- stdout 有字符限制，超长输出会被截断导致结果不完整\n"
                "- 小段文本结果可以直接 print\n"
                "\n## HTML 输出规则\n"
                "如果生成 HTML 文件到 /output：\n"
                "- 禁止引用外部 URL（CDN、远程图片、fetch 等），运行时环境不保证外部网络可用\n"
                "- 所有 CSS 必须用 <style> 内联\n"
                "- 所有 JS 必须用 <script> 内联\n"
                "- 图片使用 SVG 内联或 data: URI\n"
                "- 如需生成幻灯片/PPT 样式的 HTML，在 <body> 标签上添加 data-artifact-mode=\"slides\"，"
                "每页用 <section class=\"slide\"> 包裹\n"
            )

            # Context compression instructions (v16 Phase 3)
            if settings.deep_agent_context_compression and planning_enabled:
                offload_hint = (
                    "- 如果某步输出过长，系统会将完整输出保存到 /work/step_N_stdout.txt，\n"
                    "  你可以在后续代码中读取该文件：\n"
                    "  Python: data = open('/work/step_N_stdout.txt').read()\n"
                    "  Bash:   cat /work/step_N_stdout.txt\n"
                )
                if has_node:
                    offload_hint += (
                        "  JavaScript (ESM): import { readFileSync } from 'node:fs'; "
                        "const data = readFileSync('/work/step_N_stdout.txt', 'utf8')\n"
                    )
                instructions += offload_hint

            # Planning instructions (v16 Phase 2)
            if planning_enabled:
                instructions += (
                    "\n## 执行策略\n"
                    "- 简单任务（单文件、单步骤可完成）：直接写代码执行\n"
                    "- 复杂任务（多文件、需要分阶段、预计 >1 次执行、需要错误恢复）：\n"
                    "  先输出 <<<PLAN>>>...<<<END_PLAN>>> 规划，再逐步执行\n"
                )

            # ReAct-style agent loop: LLM sees full conversation history
            import re as _re
            from app.services.general_task_service import call_llm_raw_messages_envelope

            _PLAN_RE = _re.compile(r"<<<PLAN>>>(.*?)<<<END_PLAN>>>", _re.DOTALL)
            _REPLAN_RE = _re.compile(r"<<<REPLAN>>>(.*?)<<<END_REPLAN>>>", _re.DOTALL)

            configured_max_tokens = None
            llm_kwargs: dict = {"max_tokens": default_llm_max_tokens}
            if llm_config:
                configured_max_tokens = llm_config.get("max_tokens")
                llm_kwargs = {
                    "model": llm_config.get("model", "") or "",
                    "temperature": llm_config.get("temperature"),
                    "max_tokens": llm_config.get("max_tokens") or default_llm_max_tokens,
                }

            # Build initial messages list
            messages: list[dict[str, str]] = [
                {"role": "system", "content": instructions},
                {"role": "user", "content": user_input},
            ]

            # While state machine: plan/exec/forced-continue tracked independently
            plan_used = 0
            plan_budget = 3 if planning_enabled else 0
            exec_count = 0
            SAFETY_CAP = max_steps * 2 + 10
            iteration = 0
            execution_error_context: dict[str, Any] | None = None
            execution_recovery_attempts = 0
            execution_recovery_budget_pending = False
            # One classified recovery per run, shared by every envelope trigger
            # (empty or budget-truncated). The two never stack.
            envelope_recovery_attempts = 0
            envelope_budget_pending = False
            llm_source_context = {
                "source_kind": "general_run",
                "source_id": run_id,
                "general_run_id": run_id,
                "run_id": run_id,
            }

            # Offload reference tracking (two-phase detection)
            prev_offload_trace_idx: Optional[int] = None
            prev_offload_path: str = ""

            def _flush_pending_offload() -> None:
                nonlocal prev_offload_path, prev_offload_trace_idx
                if prev_offload_path and prev_offload_trace_idx is not None:
                    if prev_offload_trace_idx < len(trace_steps):
                        trace_steps[prev_offload_trace_idx].setdefault("offload_referenced", False)
                        trace_steps[prev_offload_trace_idx].setdefault("offload_ref_and_exec_ok", False)
                    prev_offload_path = ""
                    prev_offload_trace_idx = None

            def _schedule_execution_error_recovery(trigger: str) -> None:
                nonlocal execution_recovery_attempts, execution_recovery_budget_pending
                if execution_error_context is None or execution_recovery_attempts >= 1:
                    raise DeepAgentError(
                        "model_output_unusable_after_execution_error",
                        partial_trace=_build_partial_trace(),
                    )
                execution_recovery_attempts += 1
                execution_recovery_budget_pending = True
                trace_index = int(execution_error_context["trace_index"])
                if 0 <= trace_index < len(trace_steps):
                    trace_steps[trace_index]["recovery_attempt"] = execution_recovery_attempts
                trace_steps.append(
                    {
                        "step": iteration,
                        "tool": "execution_error_recovery",
                        "trigger": trigger,
                        "recovery_attempt": execution_recovery_attempts,
                        "exit_code": execution_error_context["exit_code"],
                        "timestamp": utc_now_iso(),
                    }
                )
                if "execution_error_recovery" not in warnings:
                    warnings.append("execution_error_recovery")
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "[系统] 上一步代码执行失败，且你刚才的响应为空或代码块不完整。"
                            "这是唯一一次专用恢复机会。请基于下面的有界错误摘要重新输出一个完整、"
                            "可执行的代码块，必须同时包含开始和结束的 ``` 标记；"
                            "如果无法继续，请明确说明失败，不要声称已经生成结果。\n"
                            f"exit_code={execution_error_context['exit_code']}\n"
                            f"stderr_tail:\n{execution_error_context['stderr_excerpt']}"
                        ),
                    }
                )

            def _raise_unresolved_execution_error(
                trigger: str,
                *,
                model_output: str = "",
            ) -> None:
                if execution_error_context is None:
                    return
                _flush_pending_offload()
                terminal_step = {
                    "step": iteration,
                    "tool": "execution_error_terminal",
                    "status": "failed",
                    "trigger": trigger,
                    "exit_code": execution_error_context["exit_code"],
                    "recovery_attempt": execution_recovery_attempts,
                    "timestamp": utc_now_iso(),
                }
                model_output_excerpt = str(model_output or "").strip()[:500]
                if model_output_excerpt:
                    terminal_step["model_output_excerpt"] = model_output_excerpt
                trace_steps.append(terminal_step)
                if "execution_failed_without_successful_recovery" not in warnings:
                    warnings.append("execution_failed_without_successful_recovery")
                _emit_progress(
                    event_type="execution_error_terminal",
                    status="error",
                    label="代码执行失败且未恢复",
                    detail=model_output_excerpt or "执行循环结束前没有后续成功步骤",
                    payload={
                        "iteration": iteration,
                        "exit_code": execution_error_context["exit_code"],
                        "trigger": trigger,
                    },
                )
                raise DeepAgentError(
                    "execution_failed_without_successful_recovery",
                    partial_trace=_build_partial_trace(),
                )

            def _record_envelope_incident(
                envelope: Any,
                *,
                trigger: str,
                recovered: bool,
            ) -> None:
                """Evidence for an unusable answer. Content-free by construction."""
                metadata = envelope.trace_metadata()
                if trigger == "truncated_response":
                    step_name = "llm_truncated_envelope"
                    label = "模型输出被长度上限截断"
                    detail = f"finish_reason={metadata.get('finish_reason')}"
                else:
                    step_name = "llm_empty_envelope"
                    label = "模型返回空响应"
                    detail = f"empty_class={metadata.get('empty_class')}"
                trace_steps.append(
                    {
                        "step": iteration,
                        "tool": step_name,
                        "status": "recovering" if recovered else "failed",
                        "trigger": trigger,
                        "recovery_ordinal": envelope_recovery_attempts,
                        **metadata,
                        "timestamp": utc_now_iso(),
                    }
                )
                _emit_progress(
                    event_type=step_name,
                    status="running" if recovered else "error",
                    label=label,
                    detail=detail,
                    payload={
                        "iteration": iteration,
                        "trigger": trigger,
                        "recovery_ordinal": envelope_recovery_attempts,
                        **metadata,
                    },
                )

            def _schedule_envelope_recovery(envelope: Any, *, trigger: str) -> bool:
                """At most one classified recovery per run, only with live evidence.

                Empty and budget-truncated responses share this single allowance, so
                the two evidence paths can never stack retries within one run.
                """
                nonlocal envelope_recovery_attempts, envelope_budget_pending
                if envelope_recovery_attempts >= 1:
                    return False
                if trigger == "truncated_response":
                    # The provider itself proved the ceiling was the cause.
                    envelope_budget_pending = True
                elif envelope.empty_class in _EMPTY_ENVELOPE_BUDGET_RECOVERABLE:
                    envelope_budget_pending = True
                elif envelope.empty_class not in _EMPTY_ENVELOPE_PROMPT_RECOVERABLE:
                    return False
                envelope_recovery_attempts += 1
                if "llm_empty_envelope_recovery" not in warnings:
                    warnings.append("llm_empty_envelope_recovery")
                messages.append(
                    {"role": "user", "content": _ENVELOPE_RECOVERY_MESSAGES[trigger]}
                )
                return True

            while iteration < SAFETY_CAP:
                check_general_run_control(run_id)
                iteration += 1
                step_start = time.monotonic()

                # Context compression: trim before LLM call
                if settings.deep_agent_context_compression:
                    _maybe_trim_history(messages, trace_steps)

                # Call LLM with full conversation history
                effective_llm_kwargs = dict(llm_kwargs)
                if configured_max_tokens is None:
                    if planning_enabled and exec_count == 0 and plan_used == 0:
                        effective_llm_kwargs["max_tokens"] = 1024
                    else:
                        effective_llm_kwargs["max_tokens"] = default_llm_max_tokens
                if execution_recovery_budget_pending:
                    if configured_max_tokens is None:
                        effective_llm_kwargs["max_tokens"] = max(
                            int(effective_llm_kwargs.get("max_tokens") or 0),
                            _EXECUTION_RECOVERY_MAX_TOKENS,
                        )
                    execution_recovery_budget_pending = False
                if envelope_budget_pending:
                    # The previous response proved its own budget was insufficient.
                    # A length stop can consume both reasoning and visible code
                    # budget. Use the existing 8192 cap for this sole recovery;
                    # 4096 was itself exhausted before a complete code block in
                    # real runs. Do not add another retry or raise global limits.
                    recovery_budget = next_visible_output_recovery_budget(
                        requested_max_tokens=envelope.requested_max_tokens,
                        finish_reason=envelope.finish_reason,
                        raw_content_present=envelope.raw_content_present,
                        reasoning_present=envelope.reasoning_present,
                        tool_calls_present=envelope.tool_calls_present,
                        floor=(
                            _ENVELOPE_RECOVERY_MAX_TOKENS
                            if envelope.truncated_by_budget
                            else _EXECUTION_RECOVERY_MAX_TOKENS
                        ),
                        cap=_ENVELOPE_RECOVERY_MAX_TOKENS,
                    )
                    effective_llm_kwargs["max_tokens"] = max(
                        int(effective_llm_kwargs.get("max_tokens") or 0),
                        recovery_budget or _EXECUTION_RECOVERY_MAX_TOKENS,
                    )
                    envelope_budget_pending = False

                _emit_progress(
                    event_type="llm_wait",
                    # User-facing copy is the run phase; payload.iteration keeps
                    # the internal counter for trace/audit consumers.
                    label="正在思考…",
                    detail=f"已执行 {exec_count} 步代码，等待模型响应",
                    payload={
                        "iteration": iteration,
                        "exec_count": exec_count,
                        "max_tokens": effective_llm_kwargs.get("max_tokens"),
                    },
                )
                envelope = call_llm_raw_messages_envelope(
                    messages,
                    source_context=llm_source_context,
                    **effective_llm_kwargs,
                )
                llm_response = envelope.sanitized_content
                llm_call_count += 1

                # Empty response: classify from this response's own evidence.
                if not llm_response.strip():
                    if execution_error_context is not None:
                        # The execution-error recovery stays the sole owner here;
                        # the two recoveries never stack.
                        _record_envelope_incident(
                            envelope,
                            trigger="empty_response",
                            recovered=execution_recovery_attempts < 1,
                        )
                        _schedule_execution_error_recovery("empty_response")
                        continue
                    recovered = _schedule_envelope_recovery(
                        envelope,
                        trigger=(
                            "truncated_response" if envelope.truncated_by_budget
                            else "empty_response"
                        ),
                    )
                    _record_envelope_incident(
                        envelope,
                        trigger="empty_response",
                        recovered=recovered,
                    )
                    if recovered:
                        continue
                    if envelope_recovery_attempts >= 1:
                        raise DeepAgentError(
                            f"llm_empty_after_recovery:{envelope.empty_class}",
                            partial_trace=_build_partial_trace(),
                        )
                    raise DeepAgentError(
                        f"LLM returned empty response:{envelope.empty_class}",
                        partial_trace=_build_partial_trace(),
                    )

                # Non-empty but budget-truncated: the provider proved this text is
                # partial, so it must never reach history, code extraction, or the
                # final answer. Intercepting here also takes over the legacy
                # text-shape fence retry, but only when finish_reason=length.
                if envelope.truncated_by_budget:
                    if execution_error_context is not None:
                        _record_envelope_incident(
                            envelope,
                            trigger="truncated_response",
                            recovered=execution_recovery_attempts < 1,
                        )
                        _schedule_execution_error_recovery("truncated_response")
                        continue
                    recovered = _schedule_envelope_recovery(
                        envelope,
                        trigger="truncated_response",
                    )
                    _record_envelope_incident(
                        envelope,
                        trigger="truncated_response",
                        recovered=recovered,
                    )
                    if recovered:
                        continue
                    raise DeepAgentError(
                        "llm_truncated_after_recovery:length",
                        partial_trace=_build_partial_trace(),
                    )

                messages.append({"role": "assistant", "content": llm_response})

                # ── 1. Sentinel detection (planning mode only) ──
                if planning_enabled:
                    clean_text = _re.sub(r"```[\s\S]*?```", "", llm_response)
                    plan_match = _PLAN_RE.search(clean_text)
                    replan_match = _REPLAN_RE.search(clean_text)

                    if plan_match or replan_match:
                        if plan_budget <= 0:
                            # Budget exhausted: strip sentinel, continue parsing
                            stripped = _PLAN_RE.sub("", llm_response)
                            stripped = _REPLAN_RE.sub("", stripped).strip()
                            if not stripped:
                                # Sentinel-only → forced continue
                                messages.append({"role": "user", "content":
                                    "[系统] 规划预算已耗尽，请直接执行代码或输出最终结果。"})
                                warnings.append("plan_budget exhausted, forced continue")
                                continue
                            # Has remaining content → update and fall through
                            llm_response = stripped
                            messages[-1] = {"role": "assistant", "content": llm_response}
                        else:
                            plan_budget -= 1
                            plan_used += 1
                            plan_text = (plan_match or replan_match).group(1).strip()
                            trace_steps.append({
                                "step": iteration,
                                "tool": "replan" if replan_match else "plan",
                                "plan_text": plan_text[:2000],
                                "timestamp": utc_now_iso(),
                            })
                            _emit_progress(
                                event_type="plan",
                                label="规划完成",
                                detail=plan_text[:200],
                                payload={"iteration": iteration, "tool": "replan" if replan_match else "plan"},
                            )
                            messages.append({
                                "role": "user",
                                "content": (
                                    "[系统] 计划已记录。现在不要重复计划，请直接执行下一步；"
                                    "如果需要操作，请输出代码块；如果任务已经完成，请直接输出最终结果。"
                                ),
                            })
                            continue  # Does not consume exec_count

                # ── 2. Code extraction + execution ──
                extracted = _extract_code_block(llm_response)
                if extracted:
                    # awaiting_final_answer guard (single-step mode only)
                    if use_await_guard and awaiting_final_answer and not allow_followup:
                        warnings.append(
                            "Model returned extra code after successful execution; "
                            "falling back to last execution result"
                        )
                        output_text = last_success_output or output_text or "代码执行成功（无文本输出）。"
                        _flush_pending_offload()
                        break

                    exec_count += 1
                    if exec_count > max_steps:
                        warnings.append(f"max_steps ({max_steps}) reached")
                        _flush_pending_offload()
                        break

                    code_block, lang = extracted

                    # ── Offload phase 1: detect reference in code (before execute) ──
                    _prev_offload_referenced = False
                    if prev_offload_path:
                        _prev_offload_referenced = prev_offload_path in code_block
                        if prev_offload_trace_idx is not None and prev_offload_trace_idx < len(trace_steps):
                            trace_steps[prev_offload_trace_idx]["offload_referenced"] = _prev_offload_referenced

                    if not agent_policy.get("allow_code_execution", True):
                        warnings.append(f"Step {exec_count}: code execution disabled by policy")
                        output_text = llm_response
                        break

                    if _code_block_uses_legacy_assemble_report(code_block, lang, version_meta):
                        warnings.append("code_block_legacy_assemble_report_blocked")
                        observation = (
                            "[系统] 平台预热文件已存在，legacy assemble_report.py 被禁止执行。"
                            "assemble_report.py 仅用于平台预热文件缺失时的安全兜底，不是主路径。"
                            "请写入契约要求的 `result_*.json`，系统会自动校验并补全 `/output/report.md`。"
                        )
                        trace_steps.append({
                            "step": iteration,
                            "tool": "blocked_legacy_assemble_report",
                            "language": lang,
                            "timestamp": utc_now_iso(),
                        })
                        messages.append({"role": "user", "content": observation})
                        continue

                    if _code_block_uses_legacy_scan_structure(code_block, lang, version_meta):
                        warnings.append("code_block_legacy_scan_structure_blocked")
                        observation = (
                            "[系统] 平台预热文件已存在，legacy scan_structure.py 被禁止执行。"
                            "scan_structure.py 仅用于平台预热文件缺失时的安全兜底，不是主路径。"
                            "请直接读取 `/work/scan_summary.json`、`/work/batch_*.json` 和 `/work/result_template_*.json`。"
                        )
                        trace_steps.append({
                            "step": iteration,
                            "tool": "blocked_legacy_scan_structure",
                            "language": lang,
                            "timestamp": utc_now_iso(),
                        })
                        messages.append({"role": "user", "content": observation})
                        continue

                    # Build command based on language
                    # For Python/JS: write to temp file to avoid shell quoting issues with large code
                    if lang == "javascript":
                        if len(code_block) > 500:
                            cmd = f"cat > /work/_step.mjs << '__CODEEOF__'\n{code_block}\n__CODEEOF__\ncd /work && node --input-type=module /work/_step.mjs"
                        else:
                            cmd = f"cd /work && node --input-type=module -e {_shell_quote(code_block)}"
                    elif lang == "bash":
                        cmd = f"cd /work && bash -c {_shell_quote(code_block)}"
                    else:
                        if len(code_block) > 500:
                            cmd = f"cat > /work/_step.py << '__CODEEOF__'\n{code_block}\n__CODEEOF__\ncd /work && python3 /work/_step.py"
                        else:
                            cmd = f"cd /work && python3 -c {_shell_quote(code_block)}"

                    # Execute in sandbox
                    cmd_summary = code_block[:100]
                    _emit_progress(
                        event_type="execute",
                        label=f"执行第 {exec_count} 步代码",
                        detail=cmd_summary,
                        payload={"iteration": iteration, "exec_count": exec_count, "language": lang},
                    )
                    exit_code, stdout, stderr = session.execute_command(cmd, timeout=30)
                    last_stderr = stderr
                    duration_ms = int((time.monotonic() - step_start) * 1000)
                    stderr_excerpt, stderr_truncated = _bounded_stderr_excerpt(stderr)

                    trace_steps.append({
                        "step": iteration,
                        "tool": "execute",
                        "command_summary": cmd_summary,
                        "exit_code": exit_code,
                        "duration_ms": duration_ms,
                        "timestamp": utc_now_iso(),
                    })
                    execute_trace_index = len(trace_steps) - 1

                    # ── Offload phase 2: backfill exec_ok (after execute) ──
                    if prev_offload_path and prev_offload_trace_idx is not None:
                        if prev_offload_trace_idx < len(trace_steps):
                            trace_steps[prev_offload_trace_idx]["offload_ref_and_exec_ok"] = (
                                _prev_offload_referenced and exit_code == 0
                            )
                        prev_offload_path = ""
                        prev_offload_trace_idx = None

                    if exit_code != 0:
                        trace_steps[execute_trace_index].update(
                            {
                                "stderr_excerpt": stderr_excerpt,
                                "stderr_truncated": stderr_truncated,
                                "recovery_attempt": execution_recovery_attempts,
                            }
                        )
                        execution_error_context = {
                            "trace_index": execute_trace_index,
                            "exit_code": exit_code,
                            "stderr_excerpt": stderr_excerpt,
                        }
                        warnings.append(f"Step {exec_count}: command failed (exit={exit_code})")
                        _emit_progress(
                            event_type="execute_failed",
                            status="error",
                            label=f"第 {exec_count} 步执行失败",
                            detail=stderr_excerpt[-200:],
                            payload={"iteration": iteration, "exec_count": exec_count, "exit_code": exit_code},
                        )
                        observation = f"执行失败 (exit={exit_code})，以下为 stderr 尾部摘要:\n{stderr_excerpt}"
                        if "is not running" in stderr:
                            warnings.append("Sandbox container stopped, aborting remaining steps")
                            _flush_pending_offload()
                            raise DeepAgentError(
                                "Sandbox container stopped mid-execution",
                                partial_trace=_build_partial_trace(),
                            )
                    else:
                        execution_error_context = None
                        last_success_output = stdout[:32000] if stdout else ""
                        output_text = last_success_output
                        _emit_progress(
                            event_type="execute_done",
                            label=f"第 {exec_count} 步执行完成",
                            detail=(stdout[:200] if stdout else "执行成功，无输出"),
                            payload={"iteration": iteration, "exec_count": exec_count, "exit_code": exit_code},
                        )
                        if use_await_guard:
                            awaiting_final_answer = True

                        # Offload: only in planning mode when stdout was truncated
                        offload_prefix = ""
                        if (settings.deep_agent_context_compression
                                and planning_enabled
                                and session.last_stdout_was_truncated):
                            offload_path = f"/work/step_{exec_count}_stdout.txt"
                            ok = session.offload_last_stdout(offload_path)
                            if ok:
                                preview, line_count = session.get_last_stdout_preview(10)
                                offload_prefix = (
                                    f"输出过长（{line_count} 行），完整内容在 {offload_path}。\n"
                                    f"前 10 行预览：\n{preview}\n"
                                    f"如需完整数据，请在代码中读取该文件。\n\n"
                                )
                                trace_steps.append({
                                    "tool": "offload",
                                    "file": offload_path,
                                    "line_count": line_count,
                                    "timestamp": utc_now_iso(),
                                })
                                prev_offload_trace_idx = len(trace_steps) - 1
                                prev_offload_path = offload_path

                        # Dual-template observation = offload prefix + mode-specific suffix
                        content_preview = offload_prefix if offload_prefix else (
                            (stdout[:4000] if stdout else "(执行成功，无输出)") + "\n\n"
                        )
                        if planning_enabled:
                            observation = (
                                f"{content_preview}"
                                f"[系统] 第 {exec_count} 步执行成功。如任务尚未完成，请继续执行下一步。"
                                f"严禁编造数据，必须使用上述执行结果中的真实数据。"
                            )
                        else:
                            observation = (
                                f"{content_preview}"
                                f"[系统] 代码执行成功。请直接用文字回答用户问题，不要再写代码块。"
                                f"严禁编造数据，必须使用上述执行结果中的真实数据。"
                            )

                    messages.append({"role": "user", "content": observation})
                else:
                    # ── 3. No code block → final answer ──
                    if _has_unclosed_explicit_code_block(llm_response):
                        if execution_error_context is not None:
                            _schedule_execution_error_recovery("unclosed_code_block")
                            continue
                        warnings.append("incomplete_code_block_retry")
                        messages.append({
                            "role": "user",
                            "content": (
                                "[系统] 你的代码块输出被截断了。请重新输出完整代码块，"
                                "必须同时包含开始和结束的 ``` 标记，不要只输出解释。"
                            ),
                        })
                        continue
                    if execution_error_context is not None:
                        _raise_unresolved_execution_error(
                            "plain_text_after_execution_error",
                            model_output=llm_response,
                        )
                    output_text = llm_response
                    _emit_progress(
                        event_type="final_answer",
                        label="生成最终结果",
                        detail=llm_response[:200],
                        payload={"iteration": iteration},
                    )
                    _flush_pending_offload()
                    break

            # While normal exit (SAFETY_CAP) → fallback or fail
            if execution_error_context is not None:
                _raise_unresolved_execution_error("loop_ended_with_execution_error")
            _flush_pending_offload()
            if not output_text and last_success_output:
                output_text = last_success_output
                warnings.append("SAFETY_CAP reached, using last successful output")
            elif not output_text:
                raise DeepAgentError(
                    "Agent loop exhausted without producing output",
                    partial_trace=_build_partial_trace(),
                )

            authoring_bundle = _resolve_runtime_authoring_bundle(version_meta)
            report_template = (
                authoring_bundle.get("report_template")
                if isinstance(authoring_bundle, dict)
                else None
            )
            if (
                prewarmed_scan_bundle
                and isinstance(report_template, dict)
                and not _output_has_report_artifact(session)
            ):
                result_files = _load_document_result_files(session)
                if result_files:
                    from app.services.document_report_service import assemble_document_report

                    try:
                        assembled = assemble_document_report(
                            scan_bundle=prewarmed_scan_bundle,
                            result_files=result_files,
                            report_template=report_template,
                            citation_registry=version_meta.get("rule_citation_registry"),
                        )
                        contract_validation = assembled.get("contract_validation") or {}
                        contract_error_count = len(contract_validation.get("errors") or [])
                        contract_warning_count = len(contract_validation.get("warnings") or [])
                        publishable = bool(assembled.get("publishable"))
                        fatal_errors = list(assembled.get("fatal_errors") or [])
                        # Refuse to publish /output/report.md when contract
                        # validation produced fatal errors — run must fail so
                        # the missing sections surface instead of a silent
                        # partial report.
                        if not publishable:
                            summary = _format_contract_fatal_summary(fatal_errors)
                            warnings.append("document_result_contract_invalid")
                            trace_steps.append(
                                {
                                    "step": iteration + 1,
                                    "tool": "document_report_autofill",
                                    "result_file_count": len(result_files),
                                    "warning_count": len(assembled.get("warnings") or []),
                                    "contract_warning_count": contract_warning_count,
                                    "contract_error_count": contract_error_count,
                                    "publishable": False,
                                    "fatal_errors": fatal_errors[:20],
                                    "timestamp": utc_now_iso(),
                                }
                            )
                            _emit_progress(
                                event_type="document_report_autofill_failed",
                                label="契约校验失败，拒绝发布报告",
                                payload={
                                    "result_file_count": len(result_files),
                                    "contract_error_count": contract_error_count,
                                    "reason": "contract_validation_failed",
                                },
                            )
                            raise DeepAgentError(
                                f"contract validation failed ({contract_error_count} error(s)); "
                                f"/output/report.md NOT written. {summary}",
                                partial_trace={
                                    "steps": trace_steps,
                                    "fatal_errors": fatal_errors,
                                    "contract_validation": contract_validation,
                                },
                            )
                        ok, err = session.write_text_file(
                            "/output/report.md",
                            assembled["report_markdown"],
                            append=False,
                        )
                        if ok:
                            trace_steps.append(
                                {
                                    "step": iteration + 1,
                                    "tool": "document_report_autofill",
                                    "result_file_count": len(result_files),
                                    "warning_count": len(assembled.get("warnings") or []),
                                    "contract_warning_count": contract_warning_count,
                                    "contract_error_count": contract_error_count,
                                    "publishable": True,
                                    "timestamp": utc_now_iso(),
                                }
                            )
                            _emit_progress(
                                event_type="document_report_autofill_finished",
                                label="已自动补全报告",
                                payload={
                                    "result_file_count": len(result_files),
                                    "warning_count": len(assembled.get("warnings") or []),
                                    "contract_warning_count": contract_warning_count,
                                    "contract_error_count": contract_error_count,
                                },
                            )
                        else:
                            warnings.append("document_report_autofill_failed")
                            trace_steps.append(
                                {
                                    "step": iteration + 1,
                                    "tool": "document_report_autofill",
                                    "error": err or "unknown error",
                                    "timestamp": utc_now_iso(),
                                }
                            )
                    except DeepAgentError:
                        # Publishable=False: propagate so the run is marked failed.
                        raise
                    except Exception as exc:
                        warnings.append("document_report_autofill_failed")
                        trace_steps.append(
                            {
                                "step": iteration + 1,
                                "tool": "document_report_autofill",
                                "error": str(exc),
                                "timestamp": utc_now_iso(),
                            }
                        )

            # Collect output artifacts
            artifacts = session.collect_output_artifacts(str(output_dir))

        # Move artifacts to persistent storage before staged dir cleanup
        if artifacts:
            artifacts, rejected_artifacts = _filter_invalid_output_artifacts(output_dir, artifacts)
            completion_rejected = list(rejected_artifacts)
            for rejected in rejected_artifacts:
                warning = _artifact_validation_warning(rejected)
                warnings.append(warning)
                trace_steps.append(
                    {
                        "step": exec_count + 1,
                        "tool": "artifact_file_validation",
                        "status": "skipped",
                        "artifact": rejected.get("path") or rejected.get("name"),
                        "validation": rejected.get("validation"),
                        "timestamp": utc_now_iso(),
                    }
                )
                _emit_progress(
                    event_type="artifact_validation_skipped",
                    status="warning",
                    label="已跳过无效结果文件",
                    detail=warning,
                    payload={
                        "artifact": rejected.get("path") or rejected.get("name"),
                        "validation": rejected.get("validation"),
                    },
                )
            valid_candidates = list(artifacts)
            artifacts = _persist_artifacts(run_id, output_dir, artifacts)
            persist_receipt = build_persist_receipt(
                valid_candidates,
                artifacts,
                rejected=completion_rejected,
            )

    except GeneralRunCancelled:
        raise
    except DeepAgentError:
        raise
    except Exception as exc:
        logger.exception("Deep agent execution failed for run %s", run_id)
        # Flush any pending offload trace before packaging error
        _poidx = locals().get("prev_offload_trace_idx")
        _popath = locals().get("prev_offload_path", "")
        if _popath and _poidx is not None and _poidx < len(trace_steps):
            trace_steps[_poidx].setdefault("offload_referenced", False)
            trace_steps[_poidx].setdefault("offload_ref_and_exec_ok", False)
        raise DeepAgentError(
            f"sandbox execution failed: {exc}",
            partial_trace=_build_partial_trace(),
        ) from exc
    finally:
        # Always clean up staged dir (input files + any remaining temp output)
        cleanup_staged_dir(run_id)

    total_duration_ms = int((time.monotonic() - total_start) * 1000)

    # Classify final sandbox exit reason from last execute_command
    last_exit_code = trace_steps[-1].get("exit_code", 0) if trace_steps else 0
    sandbox_exit_reason = classify_exit(last_exit_code, last_stderr)

    trace = {
        "steps": trace_steps,
        "plan_count": plan_used,
        "exec_count": exec_count,
        "planning_enabled": planning_enabled,
        "total_llm_calls": llm_call_count,
        "total_duration_ms": total_duration_ms,
        "sandbox_start_ms": session.start_ms,
        "sandbox_exit_reason": sandbox_exit_reason,
        "sandbox_backend": session.backend_name,
    }

    # Same host completion gate as tool_runtime_v1, same fixed ordering: the
    # verdict is computed only after collect → validate → persist, never inside
    # the model loop. Without it a code_block_v1 skill could still declare an
    # artifact deliverable and finish "successfully" on model text alone.
    completion_verdict = finalize_runtime_completion(
        version_meta,
        output_text=output_text,
        persist_receipt=(
            persist_receipt
            or build_persist_receipt([], artifacts, rejected=completion_rejected)
        ),
    )
    result: dict[str, Any] = {
        "output": output_text,
        "artifacts": artifacts,
        "warnings": warnings,
        "trace": trace,
        "sandbox_session_id": sandbox_session_id,
    }
    trace["completion_contract"] = completion_verdict.to_trace()
    result["completion_contract_status"] = completion_verdict.contract_status
    if not completion_verdict.ok:
        result["status"] = "failed"
        result["error"] = (
            f"{completion_verdict.error_code}: {completion_verdict.detail}"
        )[:500]
        result["error_code"] = completion_verdict.error_code
        result["failure_class"] = completion_verdict.failure_class
        result["retryable"] = completion_verdict.retryable
        warnings.append(f"completion_contract_failed:{completion_verdict.error_code}")
        _emit_progress(
            event_type="completion_contract_failed",
            status="error",
            label="未满足完成契约",
            detail=completion_verdict.detail[:200],
            payload={
                "error_code": completion_verdict.error_code,
                "failure_class": completion_verdict.failure_class,
                "retryable": completion_verdict.retryable,
            },
        )
    return result


def _extract_code_block(text: str) -> Optional[tuple[str, str]]:
    """Extract code from markdown code blocks.

    Returns (code, language) or None.
    language: "python" | "javascript" | "bash"
    """
    import re
    # First try blocks with explicit language tag
    match = re.search(r"```(python|javascript|js|bash|sh)\s*\n(.*?)```", text, re.DOTALL)
    if match:
        lang = match.group(1)
        code = match.group(2).strip()
        if lang in ("js", "javascript"):
            lang = "javascript"
        elif lang in ("bash", "sh"):
            lang = "bash"
        return (code, lang)
    # Some OpenAI-compatible reasoning endpoints serialize an explicitly
    # requested code block with their full-width DSML language delimiter
    # instead of Markdown fences.  It carries the same trust boundary as the
    # fenced model output above, so accept only the same fixed language
    # allowlist.  A closing DSML tag is optional because these endpoints often
    # use the language marker as a start token and terminate at end-of-message.
    match = re.search(
        r"<\s*｜｜\s*DSML\s*｜｜\s*(python|javascript|js|bash|sh)\s*>\s*\n"
        r"(.*?)"
        r"(?:</\s*｜｜\s*DSML\s*｜｜\s*(?:python|javascript|js|bash|sh)\s*>|"
        r"<\s*｜｜\s*DSML\s*｜｜\s*end\s*>|\Z)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if match:
        lang = match.group(1).lower()
        code = match.group(2).strip()
        if lang in ("js", "javascript"):
            lang = "javascript"
        elif lang in ("bash", "sh"):
            lang = "bash"
        return (code, lang)
    # The same response protocol may use a language-neutral `ll_code` marker.
    # Do not execute it by default: infer only from an unambiguous first code
    # statement and otherwise keep treating the response as plain text.
    match = re.search(
        r"<\s*｜｜\s*DSML\s*｜｜\s*ll_code\s*>\s*\n"
        r"(.*?)"
        r"(?:</\s*｜｜\s*DSML\s*｜｜\s*ll_code\s*>|"
        r"<\s*｜｜\s*DSML\s*｜｜\s*end\s*>|\Z)",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if match:
        code = match.group(1).strip()
        first = next((line.strip() for line in code.splitlines() if line.strip()), "")
        if re.match(
            r"^(?:from\s+[A-Za-z_][\w.]*\s+import\b|import\s+[A-Za-z_][\w.]*(?:\s*,|\s|$)|"
            r"def\s+\w+\s*\(|class\s+\w+\b|with\s+.+:|@[A-Za-z_])",
            first,
        ):
            return (code, "python")
        if re.match(r"^(?:const|let|var)\s+\w+|^import\s+.+\s+from\s+['\"]|^#!/.*\bnode\b", first):
            return (code, "javascript")
        if re.match(r"^#!/.*\b(?:ba|z|k)?sh\b", first):
            return (code, "bash")
    # No unlabeled fallback — only explicit language tags trigger execution.
    # Prevents formatted text (tables, ASCII art) from being mis-extracted as code.
    return None


def _has_unclosed_explicit_code_block(text: str) -> bool:
    """Detect truncated explicit code fences like ```python without a closing fence."""
    import re

    match = re.search(r"```(python|javascript|js|bash|sh)\s*\n", text, re.DOTALL)
    if not match:
        return False
    return "```" not in text[match.end():]


def _bounded_stderr_excerpt(
    stderr: str,
    *,
    max_chars: int = _EXECUTION_STDERR_EXCERPT_CHARS,
) -> tuple[str, bool]:
    """Return a bounded stderr tail so the exception location remains visible."""
    text = str(stderr or "")
    limit = max(1, int(max_chars))
    if len(text) <= limit:
        return text, False
    return text[-limit:], True


def _shell_quote(s: str) -> str:
    """Quote a string for shell execution."""
    import shlex
    return shlex.quote(s)
