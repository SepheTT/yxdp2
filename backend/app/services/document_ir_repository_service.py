"""Canonical Document IR artifact repository (D3).

Artifacts live under a path that has nothing to do with distillation:

    storage/document-ir/<source_document_id>/<parse_run_id>/generations/<token>/

Each lease epoch writes into its own hidden temp directory and is promoted with
one atomic rename after hashing, so a late worker from an expired lease can at
worst leave an unreferenced generation behind — it can never overwrite the
generation the database points at.

`document_parse_runs.artifact_paths_json` is the only pointer that matters: the
loader always reads the generation named there and re-verifies every hash.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any

from app.core.database import dumps_json, fetch_one, loads_json
from app.services.document_distillation_scope import canonical_hash

# The five canonical JSON artifacts of a parse run (D3).
MANIFEST_FILE = "source_manifest.json"
SOURCE_PACKET_FILE = "source_packet.json"
DOCUMENT_IR_FILE = "document_ir.json"
STRUCTURAL_PACKET_FILE = "structural_packet.json"
STRUCTURE_MAP_FILE = "structure_map.json"
RAW_OCR_FILE = "raw_ocr_payload.json"
COVERAGE_LEDGER_FILE = "coverage_ledger.json"
VISUAL_STRUCTURE_SHADOW_FILE = "visual_structure_shadow.json"
TABLE_PAGE_SAFETY_FILE = "table_page_safety.json"
TABLE_PAGE_ALIGNMENT_FILE = "table_page_alignment.json"

MANIFEST_TRACKED_FILES = (
    SOURCE_PACKET_FILE,
    DOCUMENT_IR_FILE,
    STRUCTURAL_PACKET_FILE,
    STRUCTURE_MAP_FILE,
)

SOURCE_MANIFEST_SCHEMA = "document_ir_source_manifest/v1"


class DocumentIrRepositoryError(ValueError):
    pass


def repository_root() -> Path:
    root = os.getenv("DOCUMENT_IR_STORAGE_ROOT", "").strip()
    if root:
        return Path(root)
    return Path(__file__).resolve().parents[3] / "storage" / "document-ir"


def parse_run_dir(source_document_id: str, parse_run_id: str) -> Path:
    document_key = _safe_component(source_document_id, "source_document_id")
    run_key = _safe_component(parse_run_id, "parse_run_id")
    return repository_root() / document_key / run_key


def generation_dir(source_document_id: str, parse_run_id: str, projection_write_token: str) -> Path:
    token = _safe_component(projection_write_token, "projection_write_token")
    return parse_run_dir(source_document_id, parse_run_id) / "generations" / token


def _safe_component(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if not text or "/" in text or "\\" in text or text.startswith("."):
        raise DocumentIrRepositoryError(f"unsafe_path_component:{label}")
    return text


def _write_json(path: Path, value: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        handle.write(body)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    return canonical_hash(value)


def persist_document_ir(
    *,
    source_document_id: str,
    parse_run_id: str,
    projection_write_token: str,
    manifest: dict[str, Any],
    source_packet: dict[str, Any],
    document_ir: dict[str, Any],
    structural_packet: dict[str, Any] | None = None,
    structure_map: dict[str, Any] | None = None,
    raw_ocr_payload: Any | None = None,
    coverage_ledger: dict[str, Any] | None = None,
    visual_structure_shadow: dict[str, Any] | None = None,
    table_page_safety: dict[str, Any] | None = None,
    table_page_alignment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write one immutable generation and return its artifact path/hash map."""
    target = generation_dir(source_document_id, parse_run_id, projection_write_token)
    staging = target.parent / f".staging_{projection_write_token}_{uuid.uuid4().hex}"
    if staging.exists():  # pragma: no cover - uuid collision
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)

    try:
        hashes: dict[str, str] = {
            SOURCE_PACKET_FILE: _write_json(staging / SOURCE_PACKET_FILE, source_packet),
            DOCUMENT_IR_FILE: _write_json(staging / DOCUMENT_IR_FILE, document_ir),
            STRUCTURAL_PACKET_FILE: _write_json(
                staging / STRUCTURAL_PACKET_FILE, structural_packet or {}
            ),
            STRUCTURE_MAP_FILE: _write_json(staging / STRUCTURE_MAP_FILE, structure_map or {}),
        }
        raw_artifact_hash = ""
        if raw_ocr_payload is not None:
            raw_artifact_hash = _write_json(staging / RAW_OCR_FILE, raw_ocr_payload)
        coverage_state_hash = ""
        if coverage_ledger is not None:
            coverage_state_hash = _write_json(staging / COVERAGE_LEDGER_FILE, coverage_ledger)
        visual_shadow_hash = ""
        if visual_structure_shadow is not None:
            visual_shadow_hash = _write_json(
                staging / VISUAL_STRUCTURE_SHADOW_FILE,
                visual_structure_shadow,
            )
            hashes[VISUAL_STRUCTURE_SHADOW_FILE] = visual_shadow_hash
        table_page_safety_hash = ""
        if table_page_safety is not None:
            from app.services.document_table_page_safety_service import (
                validate_table_page_safety_receipt,
            )

            validate_table_page_safety_receipt(table_page_safety)
            table_page_safety_hash = _write_json(
                staging / TABLE_PAGE_SAFETY_FILE,
                table_page_safety,
            )
            hashes[TABLE_PAGE_SAFETY_FILE] = table_page_safety_hash
        if table_page_alignment is not None:
            hashes[TABLE_PAGE_ALIGNMENT_FILE] = _write_json(
                staging / TABLE_PAGE_ALIGNMENT_FILE, table_page_alignment
            )

        full_manifest = {
            **manifest,
            "schema_version": SOURCE_MANIFEST_SCHEMA,
            "source_document_id": str(source_document_id),
            "parse_run_id": str(parse_run_id),
            "projection_write_token": str(projection_write_token),
            "document_ir_hash": str(document_ir.get("ir_hash") or ""),
            "artifact_hashes": hashes,
            "raw_artifact_hash": raw_artifact_hash or None,
            "coverage_state_hash": coverage_state_hash or None,
            "visual_structure_shadow_hash": visual_shadow_hash or None,
        }
        if table_page_safety_hash:
            full_manifest["table_page_safety_hash"] = table_page_safety_hash
        manifest_hash = _write_json(staging / MANIFEST_FILE, full_manifest)

        # Promote atomically only after every byte is on disk and hashed.
        if target.exists():
            # Same token re-running the same stage: replace its own generation.
            shutil.rmtree(target, ignore_errors=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    artifact_paths = {
        "generation_dir": str(target),
        "projection_write_token": str(projection_write_token),
        "manifest_hash": manifest_hash,
        "files": {name: str(target / name) for name in MANIFEST_TRACKED_FILES},
        "hashes": hashes,
    }
    if raw_artifact_hash:
        artifact_paths["files"][RAW_OCR_FILE] = str(target / RAW_OCR_FILE)
        artifact_paths["hashes"][RAW_OCR_FILE] = raw_artifact_hash
    if coverage_state_hash:
        artifact_paths["files"][COVERAGE_LEDGER_FILE] = str(target / COVERAGE_LEDGER_FILE)
        artifact_paths["hashes"][COVERAGE_LEDGER_FILE] = coverage_state_hash
    if visual_shadow_hash:
        artifact_paths["files"][VISUAL_STRUCTURE_SHADOW_FILE] = str(
            target / VISUAL_STRUCTURE_SHADOW_FILE
        )
        artifact_paths["hashes"][VISUAL_STRUCTURE_SHADOW_FILE] = visual_shadow_hash
    if table_page_safety_hash:
        artifact_paths["files"][TABLE_PAGE_SAFETY_FILE] = str(
            target / TABLE_PAGE_SAFETY_FILE
        )
        artifact_paths["hashes"][TABLE_PAGE_SAFETY_FILE] = table_page_safety_hash
    if table_page_alignment is not None:
        artifact_paths["files"][TABLE_PAGE_ALIGNMENT_FILE] = str(
            target / TABLE_PAGE_ALIGNMENT_FILE
        )
        artifact_paths["hashes"][TABLE_PAGE_ALIGNMENT_FILE] = hashes[TABLE_PAGE_ALIGNMENT_FILE]
    return {
        "artifact_paths": artifact_paths,
        "manifest": full_manifest,
        "manifest_hash": manifest_hash,
        "raw_artifact_hash": raw_artifact_hash,
        "coverage_state_hash": coverage_state_hash,
        "visual_structure_shadow_hash": visual_shadow_hash,
        "table_page_safety_hash": table_page_safety_hash,
    }


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise DocumentIrRepositoryError(f"artifact_unreadable:{path.name}") from exc


def verify_document_ir_artifacts(
    artifact_paths: dict[str, Any],
    *,
    expected_document_ir_hash: str = "",
) -> dict[str, Any]:
    """Re-hash the generation the DB points at. Fail closed on any mismatch.

    Retrieval chunks are a projection, never a fallback source of truth, so a
    corrupt generation raises instead of being reconstructed from the index.
    """
    files = (artifact_paths or {}).get("files") or {}
    hashes = (artifact_paths or {}).get("hashes") or {}
    if not files:
        raise DocumentIrRepositoryError("artifact_paths_missing")
    loaded: dict[str, Any] = {}
    for name, path in files.items():
        value = _read_json(Path(path))
        expected = str(hashes.get(name) or "")
        if expected and canonical_hash(value) != expected:
            raise DocumentIrRepositoryError(f"artifact_hash_mismatch:{name}")
        loaded[name] = value
    document_ir = loaded.get(DOCUMENT_IR_FILE) or {}
    if expected_document_ir_hash and str(document_ir.get("ir_hash") or "") != expected_document_ir_hash:
        raise DocumentIrRepositoryError("document_ir_hash_mismatch")
    return loaded


def load_document_ir(conn: Any, parse_run_id: str) -> dict[str, Any]:
    """Load one parse run's IR from its DB-pinned generation, hash-verified."""
    run_key = str(parse_run_id or "").strip()
    if not run_key:
        raise DocumentIrRepositoryError("parse_run_id_required")
    row = fetch_one(
        conn,
        """SELECT parse_run_id, source_document_id, document_ir_hash, artifact_paths_json,
                  raw_artifact_hash, coverage_state_hash, parse_status, ocr_quality_json
             FROM document_parse_runs WHERE parse_run_id = %s""",
        (run_key,),
    )
    if not row:
        raise DocumentIrRepositoryError("parse_run_not_found")
    artifact_paths = loads_json(row.get("artifact_paths_json"), {}) or {}
    if not isinstance(artifact_paths, dict) or not artifact_paths.get("files"):
        raise DocumentIrRepositoryError("artifact_paths_missing")
    loaded = verify_document_ir_artifacts(
        artifact_paths,
        expected_document_ir_hash=str(row.get("document_ir_hash") or ""),
    )
    return {
        "parse_run_id": run_key,
        "source_document_id": row.get("source_document_id"),
        "document_ir": loaded.get(DOCUMENT_IR_FILE) or {},
        "ocr_quality": loads_json(row.get("ocr_quality_json"), None),
        "source_packet": loaded.get(SOURCE_PACKET_FILE) or {},
        "structural_packet": loaded.get(STRUCTURAL_PACKET_FILE) or {},
        "structure_map": loaded.get(STRUCTURE_MAP_FILE) or {},
        "manifest": _read_json(Path(artifact_paths["generation_dir"]) / MANIFEST_FILE),
        "visual_structure_shadow": loaded.get(VISUAL_STRUCTURE_SHADOW_FILE),
        "table_page_safety": loaded.get(TABLE_PAGE_SAFETY_FILE),
        "table_page_alignment": loaded.get(TABLE_PAGE_ALIGNMENT_FILE),
        "raw_ocr_payload": loaded.get(RAW_OCR_FILE),
        "raw_artifact_hash": str(row.get("raw_artifact_hash") or ""),
        "coverage_ledger": loaded.get(COVERAGE_LEDGER_FILE),
        "artifact_paths": artifact_paths,
    }


def load_document_ir_view(
    conn: Any, parse_run_id: str, *, shared: bool = False, include_unreliable: bool = False,
) -> dict[str, Any]:
    """Load only the immutable Document IR needed by retrieval hydration.

    The full repository loader verifies every parse artifact, including the raw
    OCR payload. Retrieval only needs ``document_ir.json`` and has a strict
    deadline, so re-reading and re-hashing the whole generation on every Chat
    request is both unnecessary and unsafe for availability. This lightweight
    view remains fail-closed: the DB-pinned file hash and the IR identity stored
    on ``document_parse_runs`` must both match.

    ``shared=True`` returns a per-process cached view keyed by the DB-pinned
    identity and the file's mtime/size, so retrieval stops re-reading and
    re-hashing large IRs on every query. Shared views are read-only for callers.
    Evidence consumers see only admitted pages. Offline audit can read raw IR.
    """
    run_key = str(parse_run_id or "").strip()
    if not run_key:
        raise DocumentIrRepositoryError("parse_run_id_required")
    row = fetch_one(
        conn,
        """SELECT parse_run_id, source_document_id, document_ir_hash, artifact_paths_json, ocr_quality_json
             FROM document_parse_runs WHERE parse_run_id = %s""",
        (run_key,),
    )
    if not row:
        raise DocumentIrRepositoryError("parse_run_not_found")
    artifact_paths = loads_json(row.get("artifact_paths_json"), {}) or {}
    files = artifact_paths.get("files") if isinstance(artifact_paths, dict) else None
    hashes = artifact_paths.get("hashes") if isinstance(artifact_paths, dict) else None
    document_ir_path = str((files or {}).get(DOCUMENT_IR_FILE) or "").strip()
    expected_file_hash = str((hashes or {}).get(DOCUMENT_IR_FILE) or "").strip()
    if not document_ir_path or not expected_file_hash:
        raise DocumentIrRepositoryError("document_ir_artifact_identity_missing")
    expected_ir_hash = str(row.get("document_ir_hash") or "").strip()
    from app.services.document_ocr_quality import filter_ir_for_ocr_quality, unreliable_pages
    pages = [] if include_unreliable else unreliable_pages(loads_json(row.get("ocr_quality_json"), None))
    cache_key = None
    if shared:
        try:
            stat = Path(document_ir_path).stat()
        except OSError:
            stat = None
        if stat is not None:
            cache_key = (run_key, str(row.get("source_document_id") or ""), document_ir_path,
                         expected_file_hash, expected_ir_hash, tuple(pages), stat.st_mtime_ns, stat.st_size)
            with _SHARED_VIEWS_LOCK:
                cached = _SHARED_VIEWS.get(cache_key)
                if cached is not None:
                    _SHARED_VIEWS.move_to_end(cache_key)
                    return cached[0]
    document_ir = _read_json(Path(document_ir_path))
    if canonical_hash(document_ir) != expected_file_hash:
        raise DocumentIrRepositoryError(f"artifact_hash_mismatch:{DOCUMENT_IR_FILE}")
    if expected_ir_hash and str(document_ir.get("ir_hash") or "") != expected_ir_hash:
        raise DocumentIrRepositoryError("document_ir_hash_mismatch")
    view = {
        "parse_run_id": run_key,
        "source_document_id": row.get("source_document_id"),
        "document_ir": filter_ir_for_ocr_quality(document_ir, pages),
        "artifact_paths": artifact_paths,
    }
    if cache_key is not None and cache_key[-1] <= _SHARED_VIEWS_MAX_FILE_BYTES:
        global _shared_view_bytes
        with _SHARED_VIEWS_LOCK:
            if cache_key not in _SHARED_VIEWS:
                _SHARED_VIEWS[cache_key] = (view, cache_key[-1])
                _shared_view_bytes += cache_key[-1]
            while _shared_view_bytes > _SHARED_VIEWS_MAX_FILE_BYTES:
                _, (_, size) = _SHARED_VIEWS.popitem(last=False)
                _shared_view_bytes -= size
    return view


# Budget by IR file size; parsed views take about twice that in memory.
_SHARED_VIEWS_MAX_FILE_BYTES = int(os.environ.get("DOCUMENT_IR_SHARED_CACHE_MB", "128")) * 1024 * 1024
_SHARED_VIEWS: OrderedDict[tuple, tuple[dict[str, Any], int]] = OrderedDict()
_SHARED_VIEWS_LOCK = threading.Lock()
_shared_view_bytes = 0


def artifact_paths_json(artifact_paths: dict[str, Any]) -> str:
    return dumps_json(artifact_paths)
