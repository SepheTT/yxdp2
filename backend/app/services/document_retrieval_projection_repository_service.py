"""Immutable artifact repository for Retrieval Projection v3.

This layer intentionally knows nothing about the not-yet-wired additive DB
schema.  Callers may provide identity lookup and record writer callbacks while
the pure artifact path remains independently replayable.
"""
from __future__ import annotations

import json
import os
import shutil
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import Lock
from typing import Any, Callable

from app.services.document_distillation_scope import canonical_hash, sha256_uri
from app.services.document_retrieval_projection_service import (
    validate_document_retrieval_projection_v3,
)


PROJECTION_FILE = "retrieval_projection.json"
MANIFEST_FILE = "retrieval_projection_manifest.json"
MANIFEST_SCHEMA_VERSION = "document_retrieval_projection_manifest/v1"
_REUSE_VERIFICATION = ContextVar("reuse_projection_verification", default=False)
_VERIFIED_ARTIFACTS = OrderedDict()
_VERIFIED_ARTIFACTS_LOCK = Lock()
_VERIFIED_ARTIFACTS_MAX = 128


class RetrievalProjectionRepositoryError(ValueError):
    pass


@contextmanager
def reuse_verified_projection_artifacts():
    token = _REUSE_VERIFICATION.set(True)
    try:
        yield
    finally:
        _REUSE_VERIFICATION.reset(token)


def repository_root() -> Path:
    configured = os.getenv("DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT", "").strip()
    if configured:
        return Path(configured)
    return Path(__file__).resolve().parents[3] / "storage" / "document-retrieval-projections"


def _safe_component(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if not text or "/" in text or "\\" in text or text.startswith("."):
        raise RetrievalProjectionRepositoryError(f"unsafe_path_component:{label}")
    return text


def generation_dir(
    source_document_id: str,
    parse_run_id: str,
    projection_id: str,
    projection_write_token: str,
    *,
    storage_root: Path | None = None,
) -> Path:
    return (
        (storage_root or repository_root())
        / _safe_component(source_document_id, "source_document_id")
        / _safe_component(parse_run_id, "parse_run_id")
        / _safe_component(projection_id, "projection_id")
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


def _read_json(path: Path, raw: bytes | None = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8") if raw is None else raw.decode("utf-8"))
    except (OSError, TypeError, ValueError) as exc:
        raise RetrievalProjectionRepositoryError(f"artifact_unreadable:{path.name}") from exc


def _read_stamped_artifact(path: Path):
    try:
        with path.open("rb") as handle:
            raw = handle.read()
            stat = os.fstat(handle.fileno())
    except OSError as exc:
        raise RetrievalProjectionRepositoryError(f"artifact_unreadable:{path.name}") from exc
    # Compare the same bytes that will be decoded. Equal timestamps and sizes
    # alone cannot prove an artifact stayed unchanged.
    return raw, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, sha256_uri(raw))


def _callback(fn: Callable[..., Any] | None, conn: Any, *args: Any) -> Any:
    if fn is None:
        return None
    return fn(conn, *args) if conn is not None else fn(*args)


def persist_retrieval_projection(
    projection: dict[str, Any],
    *,
    projection_write_token: str,
    storage_root: Path | None = None,
    conn: Any = None,
    find_by_identity: Callable[..., dict[str, Any] | None] | None = None,
    save_record: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Persist one immutable projection generation with nondeterminism guard."""
    validate_document_retrieval_projection_v3(projection)
    existing = _callback(
        find_by_identity,
        conn,
        str(projection["source_document_id"]),
        str(projection["parse_run_id"]),
        str(projection["projection_identity_hash"]),
    )
    if existing and str(existing.get("status") or "") in {"verified", "active", "superseded"}:
        if str(existing.get("projection_hash") or "") != str(projection["projection_hash"]):
            raise RetrievalProjectionRepositoryError("projection_nondeterministic")

    target = generation_dir(
        str(projection["source_document_id"]),
        str(projection["parse_run_id"]),
        str(projection["projection_id"]),
        projection_write_token,
        storage_root=storage_root,
    )
    staging = target.parent / f".staging_{target.name}_{uuid.uuid4().hex}"
    staging.mkdir(parents=True, exist_ok=False)
    try:
        projection_file_hash = _write_json(staging / PROJECTION_FILE, projection)
        manifest = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "projection_id": projection["projection_id"],
            "source_document_id": projection["source_document_id"],
            "parse_run_id": projection["parse_run_id"],
            "structure_annotation_id": projection["structure_annotation_id"],
            "document_ir_hash": projection["document_ir_hash"],
            "annotation_hash": projection["annotation_hash"],
            "projection_identity_hash": projection["projection_identity_hash"],
            "projection_hash": projection["projection_hash"],
            "projection_write_token": str(projection_write_token),
            "artifact_hashes": {PROJECTION_FILE: projection_file_hash},
        }
        manifest_hash = _write_json(staging / MANIFEST_FILE, manifest)
        if target.exists():
            loaded = verify_retrieval_projection_artifact(
                {
                    "generation_dir": str(target),
                    "manifest_hash": manifest_hash,
                }
            )
            if str(loaded["projection_hash"]) != str(projection["projection_hash"]):
                raise RetrievalProjectionRepositoryError("projection_nondeterministic")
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
            PROJECTION_FILE: str(target / PROJECTION_FILE),
            MANIFEST_FILE: str(target / MANIFEST_FILE),
        },
        "hashes": {
            PROJECTION_FILE: projection_file_hash,
            MANIFEST_FILE: manifest_hash,
        },
    }
    record = {
        "projection_id": projection["projection_id"],
        "source_document_id": projection["source_document_id"],
        "parse_run_id": projection["parse_run_id"],
        "structure_annotation_id": projection["structure_annotation_id"],
        "schema_version": projection["schema_version"],
        "projection_identity_hash": projection["projection_identity_hash"],
        "projection_hash": projection["projection_hash"],
        "status": "staged",
        "write_token": str(projection_write_token),
        "chunk_count": len(projection.get("chunks") or []),
        "parent_count": len(projection.get("semantic_parents") or []),
        "stats": projection.get("stats") or {},
        "artifact_path": str(target / PROJECTION_FILE),
        "artifact_paths": artifact_paths,
    }
    _callback(save_record, conn, record)
    return {"record": record, "artifact_paths": artifact_paths, "manifest": manifest}


def verify_retrieval_projection_artifact(
    artifact_paths: dict[str, Any],
    *,
    document_ir: dict[str, Any] | None = None,
    structure_annotation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw_generation = str((artifact_paths or {}).get("generation_dir") or "").strip()
    if not raw_generation:
        raise RetrievalProjectionRepositoryError("artifact_paths_missing")
    generation = Path(raw_generation)
    manifest_path = generation / MANIFEST_FILE
    projection_path = generation / PROJECTION_FILE
    expected_manifest_hash = str((artifact_paths or {}).get("manifest_hash") or "")
    key = None
    manifest_raw = projection_raw = None
    if _REUSE_VERIFICATION.get():
        manifest_raw, manifest_stamp = _read_stamped_artifact(manifest_path)
        projection_raw, projection_stamp = _read_stamped_artifact(projection_path)
        key = (
            generation, expected_manifest_hash, manifest_stamp, projection_stamp,
            None if document_ir is None else canonical_hash(document_ir),
            None if structure_annotation is None else canonical_hash(structure_annotation),
        )
        with _VERIFIED_ARTIFACTS_LOCK:
            verified = key in _VERIFIED_ARTIFACTS
            if verified:
                _VERIFIED_ARTIFACTS.move_to_end(key)
        if verified:
            # Return a fresh value. The process keeps only verification keys.
            return _read_json(projection_path, projection_raw)

    manifest = _read_json(manifest_path, manifest_raw)
    if str(manifest.get("schema_version") or "") != MANIFEST_SCHEMA_VERSION:
        raise RetrievalProjectionRepositoryError("artifact_manifest_schema_mismatch")
    if expected_manifest_hash and canonical_hash(manifest) != expected_manifest_hash:
        raise RetrievalProjectionRepositoryError("artifact_manifest_hash_mismatch")
    projection = _read_json(projection_path, projection_raw)
    expected_file_hash = str((manifest.get("artifact_hashes") or {}).get(PROJECTION_FILE) or "")
    if not expected_file_hash or canonical_hash(projection) != expected_file_hash:
        raise RetrievalProjectionRepositoryError("artifact_hash_mismatch:retrieval_projection.json")
    for field in (
        "projection_id",
        "source_document_id",
        "parse_run_id",
        "structure_annotation_id",
        "document_ir_hash",
        "annotation_hash",
        "projection_identity_hash",
        "projection_hash",
    ):
        if str(manifest.get(field) or "") != str(projection.get(field) or ""):
            raise RetrievalProjectionRepositoryError(f"artifact_manifest_mismatch:{field}")
    try:
        validated = validate_document_retrieval_projection_v3(
            projection,
            document_ir=document_ir,
            structure_annotation=structure_annotation,
        )
    except ValueError as exc:
        raise RetrievalProjectionRepositoryError(str(exc)) from exc
    if key is not None:
        with _VERIFIED_ARTIFACTS_LOCK:
            _VERIFIED_ARTIFACTS[key] = None
            _VERIFIED_ARTIFACTS.move_to_end(key)
            if len(_VERIFIED_ARTIFACTS) > _VERIFIED_ARTIFACTS_MAX:
                _VERIFIED_ARTIFACTS.popitem(last=False)
    return validated


def load_retrieval_projection(
    record: dict[str, Any],
    *,
    document_ir: dict[str, Any] | None = None,
    structure_annotation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    paths = record.get("artifact_paths") if isinstance(record, dict) else None
    if not isinstance(paths, dict):
        artifact_path = str((record or {}).get("artifact_path") or "")
        if not artifact_path:
            raise RetrievalProjectionRepositoryError("artifact_paths_missing")
        paths = {"generation_dir": str(Path(artifact_path).parent)}
    projection = verify_retrieval_projection_artifact(
        paths,
        document_ir=document_ir,
        structure_annotation=structure_annotation,
    )
    for field in ("projection_id", "projection_identity_hash", "projection_hash"):
        expected = str((record or {}).get(field) or "")
        if expected and expected != str(projection.get(field) or ""):
            raise RetrievalProjectionRepositoryError(f"record_artifact_mismatch:{field}")
    return projection


__all__ = [
    "MANIFEST_FILE",
    "PROJECTION_FILE",
    "RetrievalProjectionRepositoryError",
    "generation_dir",
    "load_retrieval_projection",
    "persist_retrieval_projection",
    "repository_root",
    "verify_retrieval_projection_artifact",
]
