"""Immutable artifact repository for Structure Annotation v1.

The repository has no schema dependency.  Gate-1/ingest code may supply two
small callbacks to read/write its DB record; unit tests and shadow builders can
use the filesystem artifact alone.
"""
from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Callable

from app.services.document_distillation_scope import canonical_hash
from app.services.document_structure_annotation_service import (
    validate_document_structure_annotation,
)


ANNOTATION_FILE = "structure_annotation.json"
MANIFEST_FILE = "structure_annotation_manifest.json"
MANIFEST_SCHEMA_VERSION = "document_structure_annotation_manifest/v1"


class StructureAnnotationRepositoryError(ValueError):
    pass


def repository_root() -> Path:
    configured = os.getenv("DOCUMENT_STRUCTURE_ANNOTATION_STORAGE_ROOT", "").strip()
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parents[3] / "storage" / "document-structure-annotations"


def _safe_component(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if not text or "/" in text or "\\" in text or text.startswith("."):
        raise StructureAnnotationRepositoryError(f"unsafe_path_component:{label}")
    return text


def generation_dir(
    source_document_id: str,
    parse_run_id: str,
    annotation_id: str,
    projection_write_token: str,
    *,
    storage_root: Path | None = None,
) -> Path:
    return (
        (storage_root or repository_root())
        / _safe_component(source_document_id, "source_document_id")
        / _safe_component(parse_run_id, "parse_run_id")
        / _safe_component(annotation_id, "annotation_id")
        / "generations"
        / _safe_component(projection_write_token, "projection_write_token")
    )


def _write_json(path: Path, value: Any) -> str:
    body = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        handle.write(body)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    return canonical_hash(value)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError) as exc:
        raise StructureAnnotationRepositoryError(f"artifact_unreadable:{path.name}") from exc


def _callback(
    fn: Callable[..., Any] | None,
    conn: Any,
    *args: Any,
) -> Any:
    if fn is None:
        return None
    return fn(conn, *args) if conn is not None else fn(*args)


def persist_structure_annotation(
    annotation: dict[str, Any],
    *,
    projection_write_token: str,
    storage_root: Path | None = None,
    conn: Any = None,
    find_by_identity: Callable[..., dict[str, Any] | None] | None = None,
    save_record: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Persist one immutable generation and optionally publish its record.

    ``find_by_identity`` receives ``(conn?, parse_run_id, identity_hash)``.
    ``save_record`` receives ``(conn?, record)``.  A verified record carrying a
    different hash is a nondeterministic rebuild and is rejected before bytes
    are written.
    """
    validate_document_structure_annotation(annotation)
    existing = _callback(
        find_by_identity,
        conn,
        str(annotation["parse_run_id"]),
        str(annotation["annotation_identity_hash"]),
    )
    if existing and str(existing.get("status") or "") == "verified":
        if str(existing.get("annotation_hash") or "") != str(annotation["annotation_hash"]):
            raise StructureAnnotationRepositoryError("annotation_nondeterministic")

    target = generation_dir(
        str(annotation["source_document_id"]),
        str(annotation["parse_run_id"]),
        str(annotation["annotation_id"]),
        projection_write_token,
        storage_root=storage_root,
    )
    staging = target.parent / f".staging_{target.name}_{uuid.uuid4().hex}"
    staging.mkdir(parents=True, exist_ok=False)
    try:
        annotation_file_hash = _write_json(staging / ANNOTATION_FILE, annotation)
        manifest = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "annotation_id": annotation["annotation_id"],
            "source_document_id": annotation["source_document_id"],
            "parse_run_id": annotation["parse_run_id"],
            "document_ir_hash": annotation["document_ir_hash"],
            "annotation_identity_hash": annotation["annotation_identity_hash"],
            "annotation_hash": annotation["annotation_hash"],
            "projection_write_token": str(projection_write_token),
            "artifact_hashes": {ANNOTATION_FILE: annotation_file_hash},
        }
        manifest_hash = _write_json(staging / MANIFEST_FILE, manifest)
        if target.exists():
            loaded = verify_structure_annotation_artifact(
                {
                    "generation_dir": str(target),
                    "manifest_hash": manifest_hash,
                }
            )
            if str(loaded["annotation_hash"]) != str(annotation["annotation_hash"]):
                raise StructureAnnotationRepositoryError("annotation_nondeterministic")
            shutil.rmtree(staging)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    artifact_paths = {
        "generation_dir": str(target),
        "projection_write_token": str(projection_write_token),
        "manifest_hash": manifest_hash,
        "files": {
            ANNOTATION_FILE: str(target / ANNOTATION_FILE),
            MANIFEST_FILE: str(target / MANIFEST_FILE),
        },
        "hashes": {
            ANNOTATION_FILE: annotation_file_hash,
            MANIFEST_FILE: manifest_hash,
        },
    }
    record = {
        "annotation_id": annotation["annotation_id"],
        "schema_version": annotation["schema_version"],
        "source_document_id": annotation["source_document_id"],
        "parse_run_id": annotation["parse_run_id"],
        "document_ir_hash": annotation["document_ir_hash"],
        "ruleset_version": annotation["ruleset_version"],
        "annotation_identity_hash": annotation["annotation_identity_hash"],
        "annotation_hash": annotation["annotation_hash"],
        "status": "staged",
        "artifact_path": str(target / ANNOTATION_FILE),
        "artifact_paths": artifact_paths,
        "metrics": annotation.get("metrics") or {},
    }
    _callback(save_record, conn, record)
    return {"record": record, "artifact_paths": artifact_paths, "manifest": manifest}


def verify_structure_annotation_artifact(
    artifact_paths: dict[str, Any],
    *,
    document_ir: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw_generation = str((artifact_paths or {}).get("generation_dir") or "").strip()
    if not raw_generation:
        raise StructureAnnotationRepositoryError("artifact_paths_missing")
    generation = Path(raw_generation)
    manifest = _read_json(generation / MANIFEST_FILE)
    if str(manifest.get("schema_version") or "") != MANIFEST_SCHEMA_VERSION:
        raise StructureAnnotationRepositoryError("artifact_manifest_schema_mismatch")
    expected_manifest_hash = str((artifact_paths or {}).get("manifest_hash") or "")
    if expected_manifest_hash and canonical_hash(manifest) != expected_manifest_hash:
        raise StructureAnnotationRepositoryError("artifact_manifest_hash_mismatch")
    annotation = _read_json(generation / ANNOTATION_FILE)
    expected_file_hash = str((manifest.get("artifact_hashes") or {}).get(ANNOTATION_FILE) or "")
    if not expected_file_hash or canonical_hash(annotation) != expected_file_hash:
        raise StructureAnnotationRepositoryError("artifact_hash_mismatch:structure_annotation.json")
    for field in (
        "annotation_id",
        "source_document_id",
        "parse_run_id",
        "document_ir_hash",
        "annotation_identity_hash",
        "annotation_hash",
    ):
        if str(manifest.get(field) or "") != str(annotation.get(field) or ""):
            raise StructureAnnotationRepositoryError(f"artifact_manifest_mismatch:{field}")
    try:
        return validate_document_structure_annotation(annotation, document_ir=document_ir)
    except ValueError as exc:
        raise StructureAnnotationRepositoryError(str(exc)) from exc


def load_structure_annotation(
    record: dict[str, Any],
    *,
    document_ir: dict[str, Any] | None = None,
) -> dict[str, Any]:
    paths = record.get("artifact_paths") if isinstance(record, dict) else None
    if not isinstance(paths, dict):
        artifact_path = str((record or {}).get("artifact_path") or "")
        if not artifact_path:
            raise StructureAnnotationRepositoryError("artifact_paths_missing")
        paths = {"generation_dir": str(Path(artifact_path).parent)}
    annotation = verify_structure_annotation_artifact(paths, document_ir=document_ir)
    for field in ("annotation_id", "annotation_identity_hash", "annotation_hash"):
        expected = str((record or {}).get(field) or "")
        if expected and expected != str(annotation.get(field) or ""):
            raise StructureAnnotationRepositoryError(f"record_artifact_mismatch:{field}")
    return annotation


__all__ = [
    "ANNOTATION_FILE",
    "MANIFEST_FILE",
    "StructureAnnotationRepositoryError",
    "generation_dir",
    "load_structure_annotation",
    "persist_structure_annotation",
    "repository_root",
    "verify_structure_annotation_artifact",
]
