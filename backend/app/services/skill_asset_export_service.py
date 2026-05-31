from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Mapping

from app.core.config import get_settings
from app.core.database import dumps_json, fetch_all, fetch_one, get_pool, loads_json, utc_now_iso
from app.core.storage import require_local_path
from app.services.portable_method_package_contract import (
    build_checksums_manifest,
    sha256_uri,
)
from app.services.portable_method_package_export_service import export_portable_method_package


SKILL_ASSET_SCHEMA_VERSION = "skill-asset-export/v1"
_VALID_EXPORT_TYPES = {"release", "backup"}
_VALID_STATUSES = {"draft", "exported", "failed"}

logger = logging.getLogger(__name__)


class SkillAssetExportError(ValueError):
    pass


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _json_bytes(value: Any) -> bytes:
    return _canonical_json_bytes(value)


def _loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    return loads_json(value, default)


def _safe_path_part(value: Any, fallback: str) -> str:
    raw = str(value or "").strip()
    raw = raw.replace("\\", "_").replace("/", "_")
    raw = re.sub(r"[\x00-\x1f\x7f]+", "_", raw)
    raw = raw.strip(" .")
    return raw or fallback


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _sha256_from_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _storage_scoped_local_path(file_row: Mapping[str, Any]) -> Path:
    path = require_local_path(file_row)
    resolved = path.resolve(strict=False)
    storage_root = get_settings().storage_root.resolve(strict=False)
    if not _is_relative_to(resolved, storage_root):
        raise SkillAssetExportError(f"kb_source_path_outside_storage:{file_row.get('doc_id')}")
    return resolved


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return str(value)


def _manifest_package_hash(manifest: Mapping[str, Any]) -> str:
    payload = dict(manifest)
    payload.pop("package_hash", None)
    return sha256_uri(_canonical_json_bytes(payload))


def _asset_skill_hash(skill_checksums: Mapping[str, Any]) -> str:
    return sha256_uri(_canonical_json_bytes(skill_checksums))


def _relative_manifest_path(path: Path) -> str:
    try:
        return str(path.resolve(strict=False).relative_to(get_settings().skill_asset_repo_root.resolve(strict=False)))
    except ValueError:
        return str(path)


def _load_export_row(conn: Any, export_id: str) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM skill_asset_exports WHERE export_id = %s", (export_id,))
    if not row:
        raise SkillAssetExportError("skill_asset_export_not_found")
    return dict(row)


def _project_export_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "export_id": row.get("export_id"),
        "export_type": row.get("export_type"),
        "source_env": row.get("source_env"),
        "target_env": row.get("target_env"),
        "status": row.get("status"),
        "git_repo": row.get("git_repo"),
        "git_branch": row.get("git_branch"),
        "git_commit_sha": row.get("git_commit_sha"),
        "manifest_path": row.get("manifest_path"),
        "strict": bool(row.get("strict", True)),
        "items": _loads(row.get("items_json"), []),
        "result": _loads(row.get("result_json"), None),
        "error_text": row.get("error_text"),
        "created_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _load_skill_version_for_item(conn: Any, *, skill_id: str, version_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_name, s.skill_code, s.skill_category,
               s.applicable_review_type, s.execution_profile, s.capability_type,
               s.skill_kind, s.domain_engine, sv.skill_version_id, sv.version_label,
               sv.is_published, sv.snapshot_digest, sv.snapshot_path,
               sv.method_version, sv.method_compile_hash, sv.created_at AS version_created_at
        FROM skills s
        JOIN skill_versions sv ON sv.skill_id = s.skill_id
        WHERE s.skill_id = %s AND sv.skill_version_id = %s
        LIMIT 1
        """,
        (skill_id, version_id),
    )
    if not row:
        raise SkillAssetExportError(f"skill_version_not_found:{skill_id}:{version_id}")
    if not bool(row.get("is_published")):
        raise SkillAssetExportError(f"skill_version_not_published:{skill_id}:{version_id}")
    return dict(row)


def create_skill_asset_export(
    conn: Any,
    *,
    export_type: str,
    source_env: str,
    target_env: str | None,
    strict: bool,
    items: list[dict[str, Any]],
    created_by: str,
) -> dict[str, Any]:
    normalized_type = str(export_type or "").strip()
    if normalized_type not in _VALID_EXPORT_TYPES:
        raise SkillAssetExportError("invalid_export_type")
    source_env = str(source_env or "").strip()
    if not source_env:
        raise SkillAssetExportError("source_env_required")
    target_env = str(target_env or "").strip() or None
    if normalized_type == "release" and not target_env:
        raise SkillAssetExportError("target_env_required_for_release")
    if normalized_type == "backup":
        target_env = None
    if not items:
        raise SkillAssetExportError("items_required")

    projected_items: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    seen_versions: set[tuple[str, str]] = set()
    seen_asset_paths: set[tuple[str, str]] = set()
    for raw in items:
        skill_id = str((raw or {}).get("skill_id") or "").strip()
        version_id = str((raw or {}).get("skill_version_id") or "").strip()
        if not skill_id or not version_id:
            raise SkillAssetExportError("item_skill_and_version_required")
        version_key = (skill_id, version_id)
        if version_key in seen_versions:
            raise SkillAssetExportError(f"duplicate_skill_version_in_export:{skill_id}:{version_id}")
        seen_versions.add(version_key)
        row = _load_skill_version_for_item(conn, skill_id=skill_id, version_id=version_id)
        skill_code = str(row.get("skill_code") or "")
        if normalized_type == "release" and skill_code in seen_codes:
            raise SkillAssetExportError(f"duplicate_skill_code_in_release:{skill_code}")
        seen_codes.add(skill_code)
        asset_key = (
            _safe_path_part(skill_code, skill_id),
            _safe_path_part(row.get("version_label"), version_id),
        )
        if asset_key in seen_asset_paths:
            raise SkillAssetExportError(f"duplicate_skill_asset_path:{asset_key[0]}/{asset_key[1]}")
        seen_asset_paths.add(asset_key)
        projected_items.append(
            {
                "skill_id": skill_id,
                "skill_code": skill_code,
                "skill_version_id": version_id,
                "version_label": row.get("version_label"),
                "snapshot_digest": row.get("snapshot_digest"),
                "asset_path": None,
                "required": bool((raw or {}).get("required", True)),
                "export_status": "draft",
                "error_text": None,
            }
        )

    export_id = str(uuid.uuid4())
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO skill_asset_exports(
          export_id, export_type, source_env, target_env, status, strict,
          items_json, created_by, created_at, updated_at
        )
        VALUES (%s, %s, %s, %s, 'draft', %s, %s, %s, %s, %s)
        """,
        (
            export_id,
            normalized_type,
            source_env,
            target_env,
            strict,
            dumps_json(projected_items),
            created_by,
            now,
            now,
        ),
    )
    return get_skill_asset_export(conn, export_id)


def get_skill_asset_export(conn: Any, export_id: str) -> dict[str, Any]:
    return _project_export_row(_load_export_row(conn, export_id))


def _external_interface_for_version(conn: Any, *, skill_id: str, version_id: str) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT schema_version, interface_json, source, created_by, created_at, updated_at
        FROM skill_version_external_interfaces
        WHERE skill_id = %s AND skill_version_id = %s
        LIMIT 1
        """,
        (skill_id, version_id),
    )
    if not row:
        return None
    payload = _loads(row.get("interface_json"), {})
    if not isinstance(payload, dict):
        payload = {}
    return {
        "schema_version": row.get("schema_version"),
        "interface_json": payload,
        "source": row.get("source"),
        "created_by": row.get("created_by"),
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


def _is_externally_exposed(conn: Any, *, skill_id: str, version_id: str) -> bool:
    row = fetch_one(
        conn,
        """
        SELECT 1 AS ok
        FROM external_skill_exposures
        WHERE skill_id = %s
          AND skill_version_id = %s
          AND status IN ('active', 'suspended')
        LIMIT 1
        """,
        (skill_id, version_id),
    )
    return bool(row)


def _load_kb_docs(conn: Any, skill_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows = fetch_all(
        conn,
        """
        SELECT skb.binding_id, skb.binding_scope, skb.priority, skb.binding_role,
               d.doc_id, d.doc_title, d.doc_type, d.version_label, d.source_file_id,
               d.visibility_scope, d.owner_user_id, d.kb_tier, d.index_status, d.is_searchable,
               f.original_name, f.file_sha256, f.file_size_bytes, f.storage_backend,
               f.storage_key, f.stored_path, f.storage_status
        FROM skill_kb_bindings skb
        JOIN kb_documents d ON d.doc_id = skb.doc_id
        LEFT JOIN files f ON f.file_id = d.source_file_id
        WHERE skb.skill_id = %s
          AND skb.enabled IS TRUE
          AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
        ORDER BY skb.priority DESC, skb.created_at ASC, d.doc_id ASC
        """,
        (skill_id,),
    )
    exportable: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if not item.get("source_file_id"):
            skipped.append({"doc_id": item.get("doc_id"), "reason": "source_file_id_null_seed_doc"})
            continue
        if str(item.get("storage_backend") or "local").lower() != "local":
            skipped.append({"doc_id": item.get("doc_id"), "reason": "non_local_storage_backend"})
            continue
        exportable.append(item)
    return exportable, skipped


def _load_data_tables(conn: Any, skill_id: str) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT table_id, skill_id, source_file_id, pg_table_name, original_name,
               sheet_name, column_names, row_count, owner_user_id, created_at, updated_at
        FROM skill_data_tables
        WHERE skill_id = %s AND enabled = TRUE
        ORDER BY created_at ASC, pg_table_name ASC
        """,
        (skill_id,),
    )
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        parsed = _loads(item.get("column_names"), [])
        item["column_names"] = parsed if isinstance(parsed, list) else []
        result.append(item)
    return result


def _data_table_csv_bytes(conn: Any, table: Mapping[str, Any]) -> tuple[bytes, list[str], int]:
    pg_table_name = str(table.get("pg_table_name") or "").strip()
    if not pg_table_name:
        raise SkillAssetExportError("data_table_pg_table_name_missing")
    table_sql = _quote_ident(pg_table_name)
    cursor = conn.execute(f"SELECT * FROM {table_sql} LIMIT 0")
    columns: list[str] = []
    for desc in cursor.description or []:
        name = getattr(desc, "name", None)
        if name is None:
            name = desc[0]
        columns.append(str(name))
    if not columns:
        columns = [str(item) for item in table.get("column_names") or [] if str(item or "").strip()]
    if not columns:
        raise SkillAssetExportError(f"data_table_columns_missing:{pg_table_name}")
    order_by = ", ".join(_quote_ident(column) for column in columns)
    rows = conn.execute(f"SELECT * FROM {table_sql} ORDER BY {order_by}").fetchall()
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for row in rows:
        mapping = dict(row)
        writer.writerow([_csv_cell(mapping.get(column)) for column in columns])
    return buffer.getvalue().encode("utf-8"), columns, len(rows)


def _add_file(
    files: dict[str, bytes],
    path: str,
    payload: bytes,
    *,
    total: dict[str, int],
) -> None:
    settings = get_settings()
    if path in files:
        raise SkillAssetExportError(f"duplicate_asset_path:{path}")
    if len(payload) > settings.skill_asset_max_file_bytes:
        raise SkillAssetExportError(f"skill_asset_file_too_large:{path}")
    total["bytes"] += len(payload)
    total["count"] += 1
    if total["bytes"] > settings.skill_asset_max_total_bytes:
        raise SkillAssetExportError("skill_asset_total_size_exceeded")
    if total["count"] > settings.skill_asset_max_file_count:
        raise SkillAssetExportError("skill_asset_file_count_exceeded")
    files[path] = payload


def _build_skill_asset_files(
    conn: Any,
    *,
    skill_row: Mapping[str, Any],
    export_created_at: str,
    required: bool,
    total: dict[str, int],
) -> tuple[dict[str, bytes], dict[str, Any]]:
    skill_id = str(skill_row["skill_id"])
    version_id = str(skill_row["skill_version_id"])
    skill_code = str(skill_row.get("skill_code") or skill_id)
    version_label = str(skill_row.get("version_label") or version_id)
    skill_path = f"skills/{_safe_path_part(skill_code, skill_id)}/{_safe_path_part(version_label, version_id)}"
    files: dict[str, bytes] = {}

    portable = export_portable_method_package(
        conn,
        skill_id=skill_id,
        version_id=version_id,
        exported_at=export_created_at,
    )
    for path, payload in portable.files.items():
        _add_file(files, f"{skill_path}/method/{path}", payload, total=total)

    external_exposed = _is_externally_exposed(conn, skill_id=skill_id, version_id=version_id)
    external_interface = _external_interface_for_version(conn, skill_id=skill_id, version_id=version_id)
    if external_exposed and external_interface is None:
        raise SkillAssetExportError(f"external_interface_missing_for_exposed_skill:{skill_code}")
    if external_interface is not None:
        _add_file(files, f"{skill_path}/external_interface.json", _json_bytes(external_interface), total=total)

    kb_docs, skipped_kb_docs = _load_kb_docs(conn, skill_id)
    kb_manifest: list[dict[str, Any]] = []
    for doc in kb_docs:
        path = _storage_scoped_local_path(doc)
        if not path.is_file():
            raise SkillAssetExportError(f"kb_source_file_missing:{doc.get('doc_id')}")
        file_name = _safe_path_part(doc.get("original_name"), f"{doc.get('doc_id')}.bin")
        doc_prefix = f"{skill_path}/kb_docs/{_safe_path_part(doc.get('doc_id'), 'doc')}"
        _add_file(files, f"{doc_prefix}/{file_name}", path.read_bytes(), total=total)
        metadata = {
            "doc_id": doc.get("doc_id"),
            "doc_title": doc.get("doc_title"),
            "doc_type": doc.get("doc_type"),
            "version_label": doc.get("version_label"),
            "source_file_id": doc.get("source_file_id"),
            "original_name": doc.get("original_name"),
            "sha256": _sha256_from_file(path),
            "visibility_scope": doc.get("visibility_scope"),
            "kb_tier": doc.get("kb_tier"),
            "index_status": doc.get("index_status"),
            "is_searchable": doc.get("is_searchable"),
            "file_size_bytes": doc.get("file_size_bytes"),
            "binding": {
                "binding_scope": doc.get("binding_scope"),
                "priority": doc.get("priority"),
                "binding_role": doc.get("binding_role") or "reference",
            },
        }
        _add_file(files, f"{doc_prefix}/metadata.json", _json_bytes(metadata), total=total)
        kb_manifest.append(metadata)

    table_manifest: list[dict[str, Any]] = []
    for table in _load_data_tables(conn, skill_id):
        csv_payload, columns, row_count = _data_table_csv_bytes(conn, table)
        table_prefix = f"{skill_path}/data_tables/{_safe_path_part(table.get('table_id'), 'table')}"
        _add_file(files, f"{table_prefix}/data.csv", csv_payload, total=total)
        metadata = {
            "table_id": table.get("table_id"),
            "source_file_id": table.get("source_file_id"),
            "pg_table_name": table.get("pg_table_name"),
            "original_name": table.get("original_name"),
            "sheet_name": table.get("sheet_name"),
            "column_names": columns,
            "row_count": row_count,
            "owner_user_id": table.get("owner_user_id"),
            "sha256": sha256_uri(csv_payload),
        }
        _add_file(files, f"{table_prefix}/metadata.json", _json_bytes(metadata), total=total)
        table_manifest.append(metadata)

    skill_checksums = build_checksums_manifest({path.removeprefix(f"{skill_path}/"): payload for path, payload in files.items()})
    _add_file(files, f"{skill_path}/checksums.json", _json_bytes(skill_checksums), total=total)
    item_manifest = {
        "skill_id": skill_id,
        "skill_code": skill_code,
        "skill_version_id": version_id,
        "version_label": version_label,
        "snapshot_digest": skill_row.get("snapshot_digest"),
        "asset_path": skill_path,
        "asset_skill_hash": _asset_skill_hash(skill_checksums),
        "external_exposed": external_exposed,
        "external_interface_exported": external_interface is not None,
        "kb_docs": [
            {"doc_id": item.get("doc_id"), "metadata_path": f"{skill_path}/kb_docs/{_safe_path_part(item.get('doc_id'), 'doc')}/metadata.json"}
            for item in kb_manifest
        ],
        "skipped_kb_docs": skipped_kb_docs,
        "data_tables": [
            {"table_id": item.get("table_id"), "metadata_path": f"{skill_path}/data_tables/{_safe_path_part(item.get('table_id'), 'table')}/metadata.json"}
            for item in table_manifest
        ],
        "method_package_hash": portable.package_hash,
        "required": required,
    }
    return files, item_manifest


def build_skill_asset_export_payload(conn: Any, export_id: str) -> dict[str, Any]:
    row = _load_export_row(conn, export_id)
    status = str(row.get("status") or "")
    if status not in _VALID_STATUSES:
        raise SkillAssetExportError(f"invalid_export_status:{status}")
    items = _loads(row.get("items_json"), [])
    if not isinstance(items, list) or not items:
        raise SkillAssetExportError("export_items_missing")

    total = {"bytes": 0, "count": 0}
    files: dict[str, bytes] = {}
    manifest_skills: list[dict[str, Any]] = []
    export_created_at = str(row.get("created_at") or "")
    if not export_created_at:
        raise SkillAssetExportError("export_created_at_missing")
    for raw_item in items:
        skill_id = str((raw_item or {}).get("skill_id") or "").strip()
        version_id = str((raw_item or {}).get("skill_version_id") or "").strip()
        required = bool((raw_item or {}).get("required", True))
        skill_row = _load_skill_version_for_item(conn, skill_id=skill_id, version_id=version_id)
        skill_files, item_manifest = _build_skill_asset_files(
            conn,
            skill_row=skill_row,
            export_created_at=export_created_at,
            required=required,
            total=total,
        )
        overlap = set(files).intersection(skill_files)
        if overlap:
            raise SkillAssetExportError(f"duplicate_asset_path:{sorted(overlap)[0]}")
        files.update(skill_files)
        manifest_skills.append(item_manifest)

    manifest = {
        "schema_version": SKILL_ASSET_SCHEMA_VERSION,
        "export_type": row.get("export_type"),
        "export_id": row.get("export_id"),
        "source_env": row.get("source_env"),
        "target_env": row.get("target_env"),
        "created_at": row.get("created_at"),
        "created_by": row.get("created_by"),
        "package_hash": "sha256:pending",
        "skills": manifest_skills,
    }
    manifest["package_hash"] = _manifest_package_hash(manifest)
    _add_file(files, "manifest.json", _json_bytes(manifest), total=total)
    _add_file(files, "checksums.json", _json_bytes(build_checksums_manifest(files)), total=total)
    return {
        "export": _project_export_row(row),
        "manifest": manifest,
        "files": files,
        "summary": {
            "file_count": len(files),
            "total_size_bytes": sum(len(payload) for payload in files.values()),
            "skill_count": len(manifest_skills),
            "asset_skill_hashes": [
                {
                    "skill_code": item.get("skill_code"),
                    "version_label": item.get("version_label"),
                    "asset_skill_hash": item.get("asset_skill_hash"),
                }
                for item in manifest_skills
            ],
        },
    }


def preflight_skill_asset_export(conn: Any, export_id: str) -> dict[str, Any]:
    try:
        payload = build_skill_asset_export_payload(conn, export_id)
    except SkillAssetExportError as exc:
        if str(exc) == "skill_asset_export_not_found":
            raise
        return {
            "ok": False,
            "export_id": export_id,
            "error": str(exc),
        }
    except Exception as exc:
        return {
            "ok": False,
            "export_id": export_id,
            "error": str(exc),
        }
    return {
        "ok": True,
        "export_id": export_id,
        "manifest": payload["manifest"],
        "summary": payload["summary"],
    }


def _write_payload_files(root: Path, files: Mapping[str, bytes]) -> None:
    for raw_path, payload in sorted(files.items()):
        rel = Path(raw_path)
        if rel.is_absolute() or ".." in rel.parts:
            raise SkillAssetExportError(f"unsafe_asset_path:{raw_path}")
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)


def _export_result_from_row(row: Mapping[str, Any]) -> dict[str, Any] | None:
    result = _loads(row.get("result_json"), None)
    if isinstance(result, dict) and result.get("manifest_path"):
        return {
            "ok": True,
            "export_id": row.get("export_id"),
            **result,
        }
    manifest_path = row.get("manifest_path")
    if manifest_path:
        return {
            "ok": True,
            "export_id": row.get("export_id"),
            "manifest_path": manifest_path,
        }
    return None


def _payload_matches_existing_dir(final_dir: Path, payload: Mapping[str, Any]) -> bool:
    files = payload.get("files")
    if not isinstance(files, Mapping):
        return False
    for path in ("manifest.json", "checksums.json"):
        expected = files.get(path)
        if not isinstance(expected, bytes):
            return False
        target = final_dir / path
        if not target.is_file() or target.read_bytes() != expected:
            return False
    return True


def _exported_items_from_manifest(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    updated_items: list[dict[str, Any]] = []
    for item in payload["manifest"].get("skills") or []:
        updated_items.append(
            {
                "skill_id": item.get("skill_id"),
                "skill_code": item.get("skill_code"),
                "skill_version_id": item.get("skill_version_id"),
                "version_label": item.get("version_label"),
                "snapshot_digest": item.get("snapshot_digest"),
                "asset_path": item.get("asset_path"),
                "asset_skill_hash": item.get("asset_skill_hash"),
                "required": item.get("required", True),
                "export_status": "exported",
                "error_text": None,
            }
        )
    return updated_items


def _mark_exported(
    conn: Any,
    *,
    export_id: str,
    final_dir: Path,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    now = utc_now_iso()
    result = {
        "manifest_path": str(final_dir / "manifest.json"),
        "relative_manifest_path": _relative_manifest_path(final_dir / "manifest.json"),
        "summary": payload["summary"],
        "package_hash": payload["manifest"].get("package_hash"),
    }
    conn.execute(
        """
        UPDATE skill_asset_exports
           SET status = 'exported',
               manifest_path = %s,
               items_json = %s,
               result_json = %s,
               error_text = NULL,
               updated_at = %s
         WHERE export_id = %s
        """,
        (
            str(final_dir / "manifest.json"),
            dumps_json(_exported_items_from_manifest(payload)),
            dumps_json(result),
            now,
            export_id,
        ),
    )
    return {
        "ok": True,
        "export_id": export_id,
        **result,
    }


def _mark_export_failed_autocommit(export_id: str, error_text: str) -> None:
    now = utc_now_iso()
    with get_pool().connection() as failure_conn:
        previous_autocommit = failure_conn.autocommit
        failure_conn.autocommit = True
        try:
            failure_conn.execute(
                """
                UPDATE skill_asset_exports
                   SET status = 'failed', error_text = %s, updated_at = %s
                 WHERE export_id = %s
                   AND status <> 'exported'
                """,
                (error_text, now, export_id),
            )
        finally:
            failure_conn.autocommit = previous_autocommit


def _commit_export_transaction(conn: Any) -> None:
    commit = getattr(conn, "commit", None)
    if callable(commit):
        commit()


def export_skill_asset_export(conn: Any, export_id: str) -> dict[str, Any]:
    try:
        payload = build_skill_asset_export_payload(conn, export_id)
        export_type = str(payload["export"].get("export_type") or "release")
        base_dir = get_settings().skill_asset_repo_root / ("backups" if export_type == "backup" else "releases")
        final_dir = base_dir / export_id
        temp_dir = base_dir / f".{export_id}.tmp-{uuid.uuid4().hex[:8]}"
        lock_key = f"skill_asset_export:{base_dir.resolve(strict=False)}"
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (lock_key,))
        if final_dir.exists():
            row = _load_export_row(conn, export_id)
            if str(row.get("status") or "") == "exported":
                existing = _export_result_from_row(row)
                if existing is not None:
                    return existing
            if final_dir.is_dir() and _payload_matches_existing_dir(final_dir, payload):
                result = _mark_exported(conn, export_id=export_id, final_dir=final_dir, payload=payload)
                _commit_export_transaction(conn)
                return result
            raise SkillAssetExportError(f"asset_export_path_exists:{final_dir}")
        if temp_dir.exists():
            shutil.rmtree(temp_dir)
        temp_dir.mkdir(parents=True, exist_ok=False)
        try:
            _write_payload_files(temp_dir, payload["files"])
            os.replace(temp_dir, final_dir)
        except Exception:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise
        result = _mark_exported(conn, export_id=export_id, final_dir=final_dir, payload=payload)
        _commit_export_transaction(conn)
        return result
    except Exception as exc:
        rollback = getattr(conn, "rollback", None)
        if callable(rollback):
            try:
                rollback()
            except Exception:
                logger.exception("Failed to roll back skill asset export transaction after error")
        try:
            _mark_export_failed_autocommit(export_id, str(exc))
        except Exception:
            logger.exception("Failed to persist skill asset export failure status")
        raise
