from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any, Iterable

from pydantic import BaseModel, ConfigDict

from app.core.config import get_settings
from app.parsing.native_document_packet import sha256_uri
from app.services.grounded_extraction.schemas import SourceUnit


RUNTIME_SOURCE_SCHEMA = "runtime_file_source/v1"
RUNTIME_SOURCE_KEY_RE = re.compile(r"runtime_[0-9a-f]{32}")


class RuntimeFileSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = RUNTIME_SOURCE_SCHEMA
    source_key: str
    run_id: str
    file_id: str
    file_sha256: str
    parser_version: str
    locator_space: str
    source_version: str
    parse_run_id: str | None = None
    document_ir_hash: str | None = None
    unit_id: str
    unit_hash: str
    structural_path: str
    page_no: int | None = None
    page_semantics: str
    text: str
    packet_hash: str


def normalize_file_sha256(value: str) -> str:
    clean = str(value or "").strip().lower()
    digest = clean.removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("runtime_source_file_sha256_invalid")
    return f"sha256:{digest}"


def runtime_source_key(
    *,
    run_id: str,
    file_sha256: str,
    parser_version: str,
    structural_path: str,
    unit_hash: str,
) -> str:
    seed = "\x1f".join(
        [
            str(run_id),
            normalize_file_sha256(file_sha256),
            str(parser_version),
            str(structural_path),
            str(unit_hash),
        ]
    )
    return "runtime_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]


def _packet_hash(payload: dict[str, Any]) -> str:
    stable = {key: value for key, value in payload.items() if key != "packet_hash"}
    raw = json.dumps(stable, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_uri(raw)


def _runtime_source_dir(run_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", str(run_id or "")):
        raise ValueError("runtime_source_run_id_invalid")
    root = (Path(get_settings().storage_root) / "artifacts").resolve()
    target = (root / run_id / "_internal" / "runtime-sources").resolve()
    if not str(target).startswith(str(root) + os.sep):
        raise ValueError("runtime_source_path_invalid")
    return target


def persist_runtime_source_units(
    *,
    run_id: str,
    file_id: str,
    file_sha256: str,
    parser_version: str,
    units: Iterable[SourceUnit],
) -> list[SourceUnit]:
    normalized_sha = normalize_file_sha256(file_sha256)
    target_dir = _runtime_source_dir(run_id)
    target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    persisted: list[SourceUnit] = []
    for unit in units:
        locator = unit.locator
        if locator.locator_space not in {
            "runtime_file_unit",
            "document_ir_block",
            "document_ir_cell",
        }:
            raise ValueError("runtime_source_locator_invalid")
        structural_path = str(locator.structural_path or "")
        if not structural_path.startswith("/"):
            raise ValueError("runtime_source_structural_path_invalid")
        key = runtime_source_key(
            run_id=run_id,
            file_sha256=normalized_sha,
            parser_version=parser_version,
            structural_path=structural_path,
            unit_hash=unit.text_hash,
        )
        locator.runtime_source_key = key
        locator.parser_version = parser_version
        locator.file_sha256 = normalized_sha
        payload: dict[str, Any] = {
            "schema_version": RUNTIME_SOURCE_SCHEMA,
            "source_key": key,
            "run_id": run_id,
            "file_id": file_id,
            "file_sha256": normalized_sha,
            "parser_version": parser_version,
            "locator_space": locator.locator_space,
            "source_version": locator.source_version,
            "parse_run_id": locator.parse_run_id,
            "document_ir_hash": locator.document_ir_hash,
            "unit_id": unit.unit_id,
            "unit_hash": unit.text_hash,
            "structural_path": structural_path,
            "page_no": locator.page_no,
            "page_semantics": locator.page_semantics,
            "text": unit.text,
        }
        payload["packet_hash"] = _packet_hash(payload)
        packet = RuntimeFileSource.model_validate(payload)
        target = target_dir / f"{key}.json"
        encoded = json.dumps(packet.model_dump(mode="json"), ensure_ascii=False, sort_keys=True).encode("utf-8")
        if target.exists():
            existing = target.read_bytes()
            if existing != encoded:
                raise ValueError("runtime_source_immutable_conflict")
        else:
            temporary = target_dir / f".{key}.{uuid.uuid4().hex}.tmp"
            try:
                with temporary.open("xb") as handle:
                    os.chmod(temporary, 0o600)
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, target)
            finally:
                if temporary.exists():
                    temporary.unlink()
        persisted.append(unit)
    return persisted


def load_runtime_source(
    *,
    run_id: str,
    source_key: str,
    expected_file_id: str | None = None,
    expected_file_sha256: str | None = None,
    expected_unit_hash: str | None = None,
) -> RuntimeFileSource:
    if not RUNTIME_SOURCE_KEY_RE.fullmatch(str(source_key or "")):
        raise ValueError("runtime_source_key_invalid")
    target = _runtime_source_dir(run_id) / f"{source_key}.json"
    if not target.is_file():
        raise ValueError("source_unavailable")
    try:
        raw = target.read_bytes()
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("runtime_source_packet_invalid")
        packet = RuntimeFileSource.model_validate(json.loads(raw))
    except (OSError, json.JSONDecodeError, TypeError) as exc:
        raise ValueError("runtime_source_packet_invalid") from exc
    if packet.schema_version != RUNTIME_SOURCE_SCHEMA or packet.source_key != source_key or packet.run_id != run_id:
        raise ValueError("document_source_identity_mismatch")
    expected_key = runtime_source_key(
        run_id=packet.run_id,
        file_sha256=packet.file_sha256,
        parser_version=packet.parser_version,
        structural_path=packet.structural_path,
        unit_hash=packet.unit_hash,
    )
    if expected_key != source_key:
        raise ValueError("document_source_identity_mismatch")
    if _packet_hash(packet.model_dump(mode="json")) != packet.packet_hash:
        raise ValueError("document_source_hash_mismatch")
    if sha256_uri(packet.text) != packet.unit_hash:
        raise ValueError("document_source_hash_mismatch")
    if expected_file_id is not None and packet.file_id != str(expected_file_id):
        raise ValueError("document_source_identity_mismatch")
    if expected_file_sha256 is not None and packet.file_sha256 != normalize_file_sha256(expected_file_sha256):
        raise ValueError("document_source_hash_mismatch")
    if expected_unit_hash is not None and packet.unit_hash != str(expected_unit_hash):
        raise ValueError("document_source_hash_mismatch")
    return packet
