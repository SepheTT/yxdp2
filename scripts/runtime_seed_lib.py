#!/usr/bin/env python3
"""Runtime seed package helpers.

These helpers intentionally live in scripts/ instead of backend services so a
middle-machine operator can export the runnable baseline without starting an
extra API workflow.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings, normalize_stored_path  # noqa: E402

PACKAGE_SCHEMA_VERSION = "runtime-seed/v1"

TABLE_ORDER = [
    "departments",
    "users",
    "files",
    "system_settings",
    "skills",
    "skill_packages",
    "skill_versions",
    "skill_market_listings",
    "skill_installs",
    "skill_version_external_interfaces",
    "external_tenants",
    "external_api_keys",
    "external_skill_exposures",
    "llm_provider",
    "llm_model_registry",
    "llm_task_routing",
    "llm_config_version",
    "rule_collections",
    "rule_assets",
    "kb_documents",
    "rule_asset_sources",
    "skill_kb_bindings",
]

RUNTIME_TABLES = set(TABLE_ORDER)

JSON_TEXT_HINTS = (
    "_json",
    "json",
    "capabilities",
)

UNIQUE_FALLBACK_KEYS = {
    "users": ("username",),
}

UNIQUE_FALLBACK_PRESERVE_COLUMNS = {
    "users": {"password_hash"},
}

REFERENCE_KEY_COLUMNS = {
    "users": "user_id",
    "files": "file_id",
    "skills": "skill_id",
    "skill_packages": "package_id",
    "skill_versions": "skill_version_id",
    "skill_market_listings": "listing_id",
    "external_tenants": "tenant_id",
    "external_api_keys": "api_key_id",
    "external_skill_exposures": "exposure_id",
    "llm_provider": "provider_id",
    "llm_model_registry": "model_id",
    "rule_collections": "collection_id",
    "rule_assets": "rule_id",
    "kb_documents": "doc_id",
}

REFERENCE_CHECKS = (
    ("skill_packages", "materialized_skill_id", "skills"),
    ("skill_versions", "skill_id", "skills"),
    ("skill_versions", "package_id", "skill_packages"),
    ("skill_market_listings", "skill_id", "skills"),
    ("skill_market_listings", "version_id", "skill_versions"),
    ("skill_installs", "listing_id", "skill_market_listings"),
    ("skill_installs", "installed_skill_id", "skills"),
    ("skill_installs", "installed_version_id", "skill_versions"),
    ("skill_version_external_interfaces", "skill_id", "skills"),
    ("skill_version_external_interfaces", "skill_version_id", "skill_versions"),
    ("external_api_keys", "tenant_id", "external_tenants"),
    ("external_skill_exposures", "tenant_id", "external_tenants"),
    ("external_skill_exposures", "skill_id", "skills"),
    ("external_skill_exposures", "skill_version_id", "skill_versions"),
    ("external_skill_exposures", "created_by", "users"),
    ("llm_model_registry", "provider_id", "llm_provider"),
    ("llm_task_routing", "model_id", "llm_model_registry"),
    ("rule_collections", "asset_doc_id", "kb_documents"),
    ("rule_assets", "collection_id", "rule_collections"),
    ("kb_documents", "source_file_id", "files"),
    ("rule_asset_sources", "rule_id", "rule_assets"),
    ("rule_asset_sources", "source_file_id", "files"),
    ("rule_asset_sources", "kb_doc_id", "kb_documents"),
    ("skill_kb_bindings", "skill_id", "skills"),
    ("skill_kb_bindings", "doc_id", "kb_documents"),
)

STORAGE_KEY_RE = re.compile(
    r"(?P<key>(?:branding|uploads|bundles|skill-assets|skill-snapshots|skill-templates|external|artifacts)/"
    r"[A-Za-z0-9._/@=:+,%\-\u4e00-\u9fff]+)"
)


class RuntimeSeedError(RuntimeError):
    pass


def _json_default(value: Any) -> str:
    if isinstance(value, (datetime,)):
        return value.isoformat()
    return str(value)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_file(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.is_file() and _sha256_file(src) == _sha256_file(dest):
        return
    shutil.copy2(src, dest)


def _read_jsonish(value: Any) -> Any:
    if isinstance(value, str):
        raw = value.strip()
        if raw and raw[0] in "[{":
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return value
    return value


def _maybe_json_db_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        try:
            from psycopg.types.json import Jsonb

            return Jsonb(value)
        except Exception:
            return json.dumps(value, ensure_ascii=False)
    return value


def _table_exists(conn: Any, table: str) -> bool:
    row = conn.execute("SELECT to_regclass(%s) AS name", (f"public.{table}",)).fetchone()
    return bool(row and row.get("name"))


def _table_columns(conn: Any, table: str) -> list[str]:
    rows = conn.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        ORDER BY ordinal_position
        """,
        (table,),
    ).fetchall()
    return [str(row["column_name"]) for row in rows]


def _primary_key_columns(conn: Any, table: str) -> list[str]:
    rows = conn.execute(
        """
        SELECT a.attname AS column_name
        FROM pg_index i
        JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
        WHERE i.indrelid = %s::regclass AND i.indisprimary
        ORDER BY array_position(i.indkey, a.attnum)
        """,
        (f"public.{table}",),
    ).fetchall()
    return [str(row["column_name"]) for row in rows]


def _fetch_all(conn: Any, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    rows = conn.execute(sql, tuple(params)).fetchall()
    return [dict(row) for row in rows]


def _fetch_scalar_set(conn: Any, sql: str, params: Iterable[Any] = ()) -> set[str]:
    rows = conn.execute(sql, tuple(params)).fetchall()
    result: set[str] = set()
    for row in rows:
        value = next(iter(dict(row).values()), None)
        if value is not None and str(value).strip():
            result.add(str(value))
    return result


def _query_by_ids(conn: Any, table: str, id_col: str, ids: set[str], *, order_col: str | None = None) -> list[dict[str, Any]]:
    if not ids or not _table_exists(conn, table):
        return []
    placeholders = ",".join(["%s"] * len(ids))
    order = f" ORDER BY {_quote_ident(order_col)}" if order_col else ""
    return _fetch_all(
        conn,
        f"SELECT * FROM {_quote_ident(table)} WHERE {_quote_ident(id_col)} IN ({placeholders}){order}",
        tuple(sorted(ids)),
    )


def _normalize_storage_key(value: str | None) -> str:
    raw = str(value or "").strip().replace("\\", "/")
    while raw.startswith("/"):
        raw = raw[1:]
    parts = [part for part in raw.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        raise RuntimeSeedError(f"unsafe storage key: {value}")
    return "/".join(parts)


def _relative_under(path: Path, root: Path) -> str | None:
    try:
        return path.resolve(strict=False).relative_to(root.resolve(strict=False)).as_posix()
    except ValueError:
        return None


def _candidate_paths(raw_path: str | None, storage_root: Path) -> list[Path]:
    raw = str(raw_path or "").strip()
    if not raw:
        return []
    candidates: list[Path] = []
    candidates.append(Path(raw))
    normalized = normalize_stored_path(raw)
    if normalized and normalized != raw:
        candidates.append(Path(normalized))
    marker = "/storage/"
    idx = raw.find(marker)
    if idx != -1:
        candidates.append(storage_root / raw[idx + len(marker) :])
    if raw.startswith("/data/storage/"):
        candidates.append(storage_root / raw[len("/data/storage/") :])
    if raw.startswith("/app/app/"):
        candidates.append(BACKEND_DIR / "app" / raw[len("/app/app/") :])
    if raw.startswith("/app/"):
        candidates.append(REPO_ROOT / raw[len("/app/") :])
    marker_backend_app = "/backend/app/"
    idx_backend_app = raw.find(marker_backend_app)
    if idx_backend_app != -1:
        candidates.append(BACKEND_DIR / "app" / raw[idx_backend_app + len(marker_backend_app) :])
    marker_repo = "/yxdp2/"
    idx_repo = raw.find(marker_repo)
    if idx_repo != -1:
        candidates.append(REPO_ROOT / raw[idx_repo + len(marker_repo) :])
    return list(dict.fromkeys(candidates))


def _resolve_existing_file(
    *,
    storage_root: Path,
    storage_key: str | None = None,
    stored_path: str | None = None,
) -> Path | None:
    candidates: list[Path] = []
    key = _normalize_storage_key(storage_key)
    if key:
        candidates.append(storage_root / key)
    candidates.extend(_candidate_paths(stored_path, storage_root))
    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return candidate
    return None


def _resolve_existing_dir(raw_path: str | None, storage_root: Path) -> tuple[Path, str, str] | None:
    for candidate in _candidate_paths(raw_path, storage_root):
        if not candidate.exists() or not candidate.is_dir():
            continue
        storage_rel = _relative_under(candidate, storage_root)
        if storage_rel:
            return candidate, "storage", storage_rel
        repo_rel = _relative_under(candidate, REPO_ROOT)
        if repo_rel:
            return candidate, "repo", repo_rel
        return candidate, "absolute", hashlib.sha256(str(candidate).encode("utf-8")).hexdigest()[:16]
    return None


def _extract_storage_keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        result: set[str] = set()
        for nested in value.values():
            result.update(_extract_storage_keys(nested))
        return result
    if isinstance(value, list):
        result: set[str] = set()
        for nested in value:
            result.update(_extract_storage_keys(nested))
        return result
    if not isinstance(value, str):
        return set()
    found: set[str] = set()
    for match in STORAGE_KEY_RE.finditer(value):
        key = _normalize_storage_key(match.group("key"))
        if key and "." in Path(key).name:
            found.add(key)
    return found


@dataclass
class ExportOptions:
    output_dir: Path
    package_name: str | None
    external_key_mode: str
    llm_key_mode: str
    include_all_published_versions: bool
    strict_assets: bool = False
    kb_scope: str = "system"
    include_deleted_kb: bool = False


def _load_runtime_rows(conn: Any, options: ExportOptions) -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    rows: dict[str, list[dict[str, Any]]] = {table: [] for table in TABLE_ORDER}
    stats: dict[str, Any] = {
        "warnings": [],
        "external_key_mode": options.external_key_mode,
        "llm_key_mode": options.llm_key_mode,
        "kb_scope": options.kb_scope,
        "include_deleted_kb": options.include_deleted_kb,
    }

    rows["departments"] = _fetch_all(conn, "SELECT * FROM departments ORDER BY department_id") if _table_exists(conn, "departments") else []
    rows["users"] = _fetch_all(
        conn,
        """
        SELECT *
        FROM users
        WHERE role = 'admin'
           OR user_id LIKE %s
           OR user_id IN (
                SELECT created_by FROM external_skill_exposures WHERE created_by IS NOT NULL
           )
        ORDER BY user_id
        """,
        ("external_facade:%",),
    ) if _table_exists(conn, "users") else []
    rows["system_settings"] = _fetch_all(conn, "SELECT * FROM system_settings ORDER BY setting_key") if _table_exists(conn, "system_settings") else []

    skills = _fetch_all(conn, "SELECT * FROM skills WHERE COALESCE(status, '') <> 'archived' ORDER BY skill_name, skill_id")
    rows["skills"] = skills
    skill_ids = {str(row["skill_id"]) for row in skills if row.get("skill_id")}
    exposure_version_ids = _fetch_scalar_set(conn, "SELECT DISTINCT skill_version_id FROM external_skill_exposures WHERE skill_version_id IS NOT NULL") if _table_exists(conn, "external_skill_exposures") else set()
    listing_version_ids = set()
    if _table_exists(conn, "skill_market_listings"):
        listing_version_ids.update(_fetch_scalar_set(conn, "SELECT DISTINCT version_id FROM skill_market_listings WHERE version_id IS NOT NULL"))
        listing_version_ids.update(_fetch_scalar_set(conn, "SELECT DISTINCT latest_imported_version_id FROM skill_market_listings WHERE latest_imported_version_id IS NOT NULL"))
    install_version_ids = _fetch_scalar_set(conn, "SELECT DISTINCT installed_version_id FROM skill_installs WHERE installed_version_id IS NOT NULL") if _table_exists(conn, "skill_installs") else set()
    referenced_version_ids = exposure_version_ids | listing_version_ids | install_version_ids

    if skill_ids:
        placeholders = ",".join(["%s"] * len(skill_ids))
        if options.include_all_published_versions:
            version_sql = f"""
                SELECT *
                FROM skill_versions
                WHERE skill_id IN ({placeholders})
                  AND (
                    COALESCE(is_published, 0) = 1
                    OR skill_version_id = ANY(%s)
                  )
                ORDER BY skill_id, created_at
            """
            rows["skill_versions"] = _fetch_all(conn, version_sql, [*sorted(skill_ids), sorted(referenced_version_ids)])
        else:
            version_sql = f"""
                SELECT DISTINCT ON (skill_id) *
                FROM skill_versions
                WHERE skill_id IN ({placeholders})
                  AND (
                    COALESCE(is_published, 0) = 1
                    OR skill_version_id = ANY(%s)
                  )
                ORDER BY skill_id, COALESCE(is_published, 0) DESC, created_at DESC
            """
            rows["skill_versions"] = _fetch_all(conn, version_sql, [*sorted(skill_ids), sorted(referenced_version_ids)])

    version_ids = {str(row["skill_version_id"]) for row in rows["skill_versions"] if row.get("skill_version_id")}
    version_skill_ids = {str(row["skill_id"]) for row in rows["skill_versions"] if row.get("skill_id")}
    package_ids = {str(row.get("package_id")) for row in rows["skill_versions"] if row.get("package_id")}

    rows["skill_packages"] = _query_by_ids(conn, "skill_packages", "package_id", package_ids, order_col="package_id")

    if version_skill_ids and _table_exists(conn, "skill_market_listings"):
        placeholders = ",".join(["%s"] * len(version_skill_ids))
        rows["skill_market_listings"] = _fetch_all(
            conn,
            f"""
            SELECT *
            FROM skill_market_listings
            WHERE skill_id IN ({placeholders})
               OR version_id = ANY(%s)
            ORDER BY listing_id
            """,
            [*sorted(version_skill_ids), sorted(version_ids)],
        )
    listing_ids = {str(row["listing_id"]) for row in rows["skill_market_listings"] if row.get("listing_id")}
    rows["skill_installs"] = _query_by_ids(conn, "skill_installs", "listing_id", listing_ids, order_col="install_id")

    rows["skill_version_external_interfaces"] = _query_by_ids(
        conn,
        "skill_version_external_interfaces",
        "skill_version_id",
        version_ids,
        order_col="skill_version_id",
    )

    rows["external_tenants"] = _fetch_all(conn, "SELECT * FROM external_tenants ORDER BY tenant_id") if _table_exists(conn, "external_tenants") else []
    if options.external_key_mode == "preserve_hash":
        rows["external_api_keys"] = _fetch_all(conn, "SELECT * FROM external_api_keys ORDER BY tenant_id, api_key_id") if _table_exists(conn, "external_api_keys") else []
    else:
        stats["warnings"].append("external_api_keys omitted because external_key_mode=metadata_only")
        rows["external_api_keys"] = []
    rows["external_skill_exposures"] = _fetch_all(conn, "SELECT * FROM external_skill_exposures ORDER BY tenant_id, external_skill_id") if _table_exists(conn, "external_skill_exposures") else []

    if _table_exists(conn, "llm_provider"):
        providers = _fetch_all(conn, "SELECT * FROM llm_provider ORDER BY provider_name")
        if options.llm_key_mode == "skeleton":
            for provider in providers:
                provider["api_key_cipher"] = ""
                provider["api_key_kid"] = "manual-required"
                provider["status"] = "disabled"
            stats["warnings"].append("llm_provider exported in skeleton mode; provider keys must be re-entered after import")
        rows["llm_provider"] = providers
    rows["llm_model_registry"] = _fetch_all(conn, "SELECT * FROM llm_model_registry ORDER BY sort_order, model_alias") if _table_exists(conn, "llm_model_registry") else []
    rows["llm_task_routing"] = _fetch_all(conn, "SELECT * FROM llm_task_routing ORDER BY task_name, capability") if _table_exists(conn, "llm_task_routing") else []
    rows["llm_config_version"] = _fetch_all(conn, "SELECT * FROM llm_config_version ORDER BY singleton") if _table_exists(conn, "llm_config_version") else []

    rows["rule_collections"] = (
        _fetch_all(
            conn,
            """
            SELECT *
            FROM rule_collections
            WHERE asset_doc_id IS NULL
               OR (
                    status IN ('signed', 'published')
                    AND signed_by IS NOT NULL
                    AND signed_at IS NOT NULL
               )
            ORDER BY collection_id
            """,
        )
        if _table_exists(conn, "rule_collections")
        else []
    )
    collection_ids = {
        str(row.get("collection_id"))
        for row in rows["rule_collections"]
        if row.get("collection_id")
    }
    asset_doc_ids = {
        str(row.get("asset_doc_id"))
        for row in rows["rule_collections"]
        if row.get("asset_doc_id")
    }
    if collection_ids and _table_exists(conn, "rule_assets"):
        rows["rule_assets"] = _fetch_all(
            conn,
            """
            SELECT ra.*
            FROM rule_assets ra
            JOIN rule_collections rc ON rc.collection_id = ra.collection_id
            WHERE ra.collection_id = ANY(%s)
              AND (
                    rc.asset_doc_id IS NULL
                    OR ra.status = 'published'
              )
            ORDER BY ra.collection_id, ra.rule_id
            """,
            (sorted(collection_ids),),
        )
    else:
        rows["rule_assets"] = []
    rule_ids = {
        str(row.get("rule_id"))
        for row in rows["rule_assets"]
        if row.get("rule_id")
    }
    if rule_ids and _table_exists(conn, "rule_asset_sources"):
        rows["rule_asset_sources"] = _query_by_ids(conn, "rule_asset_sources", "rule_id", rule_ids, order_col="rule_id")
        rows["rule_asset_sources"].sort(key=lambda row: (str(row.get("rule_id") or ""), str(row.get("source_id") or "")))
    else:
        rows["rule_asset_sources"] = []

    rule_doc_ids = {
        str(row.get("kb_doc_id"))
        for row in rows["rule_asset_sources"]
        if row.get("kb_doc_id")
    }
    bound_doc_ids: set[str] = set()
    if version_skill_ids and _table_exists(conn, "skill_kb_bindings"):
        bound_doc_ids = _fetch_scalar_set(
            conn,
            """
            SELECT DISTINCT b.doc_id
            FROM skill_kb_bindings b
            WHERE b.skill_id = ANY(%s)
              AND b.doc_id IS NOT NULL
              AND (
                    COALESCE(b.binding_role, 'reference') <> 'asset'
                    OR b.doc_id = ANY(%s)
              )
            """,
            (sorted(version_skill_ids), sorted(asset_doc_ids)),
        )
    required_doc_ids = rule_doc_ids | bound_doc_ids | asset_doc_ids
    if _table_exists(conn, "kb_documents"):
        if options.kb_scope == "all":
            kb_docs = _fetch_all(conn, "SELECT * FROM kb_documents ORDER BY doc_id")
        else:
            kb_docs = _fetch_all(
                conn,
                """
                SELECT *
                FROM kb_documents
                WHERE visibility_scope = 'system'
                   OR kb_tier = 'system'
                   OR owner_user_id = 'system'
                   OR doc_id = ANY(%s)
                ORDER BY doc_id
                """,
                (sorted(required_doc_ids),),
            )

        def is_deleted_doc(doc: dict[str, Any]) -> bool:
            lifecycle = str(doc.get("lifecycle_status") or doc.get("status") or "").strip().lower()
            return lifecycle == "deleted"

        def is_system_doc(doc: dict[str, Any]) -> bool:
            return (
                str(doc.get("visibility_scope") or "").strip() == "system"
                or str(doc.get("kb_tier") or "").strip() == "system"
                or str(doc.get("owner_user_id") or "").strip() == "system"
            )

        filtered_docs: list[dict[str, Any]] = []
        excluded_deleted = 0
        excluded_unbound = 0
        for doc in kb_docs:
            doc_id = str(doc.get("doc_id") or "")
            if str(doc.get("doc_type") or "").strip() == "distilled_asset" and doc_id not in asset_doc_ids:
                excluded_unbound += 1
                continue
            if not options.include_deleted_kb and is_deleted_doc(doc):
                excluded_deleted += 1
                continue
            if options.kb_scope == "system-bound":
                if doc_id not in required_doc_ids or not is_system_doc(doc):
                    excluded_unbound += 1
                    continue
            filtered_docs.append(doc)
        if not options.include_deleted_kb and filtered_docs and _table_exists(conn, "files"):
            source_file_ids = {
                str(doc.get("source_file_id"))
                for doc in filtered_docs
                if doc.get("source_file_id")
            }
            source_files = _query_by_ids(conn, "files", "file_id", source_file_ids)
            deleted_source_file_ids = {
                str(file_row.get("file_id"))
                for file_row in source_files
                if str(file_row.get("lifecycle_status") or "").strip().lower() == "deleted"
            }
            if deleted_source_file_ids:
                kept_docs: list[dict[str, Any]] = []
                for doc in filtered_docs:
                    if str(doc.get("source_file_id") or "") in deleted_source_file_ids:
                        excluded_deleted += 1
                        continue
                    kept_docs.append(doc)
                filtered_docs = kept_docs
        rows["kb_documents"] = filtered_docs
        stats["excluded_kb_documents"] = {
            "deleted": excluded_deleted,
            "unbound_or_non_system": excluded_unbound,
        }

    kb_doc_ids = {str(row["doc_id"]) for row in rows["kb_documents"] if row.get("doc_id")}
    if kb_doc_ids and _table_exists(conn, "skill_kb_bindings"):
        placeholders = ",".join(["%s"] * len(kb_doc_ids))
        rows["skill_kb_bindings"] = _fetch_all(
            conn,
            f"""
            SELECT *
            FROM skill_kb_bindings
            WHERE skill_id = ANY(%s)
              AND doc_id IN ({placeholders})
              AND (
                    COALESCE(binding_role, 'reference') <> 'asset'
                    OR doc_id = ANY(%s)
              )
            ORDER BY binding_id
            """,
            [sorted(version_skill_ids), *sorted(kb_doc_ids), sorted(asset_doc_ids)],
        )

    file_ids: set[str] = set()
    for doc in rows["kb_documents"]:
        if doc.get("source_file_id"):
            file_ids.add(str(doc["source_file_id"]))
    for source in rows["rule_asset_sources"]:
        if source.get("source_file_id"):
            file_ids.add(str(source["source_file_id"]))
    for version in rows["skill_versions"]:
        if version.get("skill_md_file_id"):
            file_ids.add(str(version["skill_md_file_id"]))
    rows["files"] = _query_by_ids(conn, "files", "file_id", file_ids, order_col="file_id")

    return rows, stats


def _db_truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in {"1", "true", "t", "yes", "y"}


def _build_asset_manifest(
    *,
    rows: dict[str, list[dict[str, Any]]],
    staging_dir: Path,
    storage_root: Path,
) -> tuple[list[dict[str, Any]], list[str]]:
    assets: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_archive_paths: set[str] = set()

    def add_file_asset(*, source: str, src: Path, archive_path: str, target_storage_key: str | None = None) -> None:
        archive_path = _normalize_storage_key(archive_path)
        if archive_path in seen_archive_paths:
            return
        seen_archive_paths.add(archive_path)
        dest = staging_dir / archive_path
        _copy_file(src, dest)
        stat = src.stat()
        assets.append(
            {
                "asset_id": str(uuid.uuid4()),
                "kind": "file",
                "source": source,
                "archive_path": archive_path,
                "target_storage_key": target_storage_key,
                "sha256": _sha256_file(src),
                "size_bytes": stat.st_size,
            }
        )

    for row in rows.get("files", []):
        storage_backend = str(row.get("storage_backend") or "local")
        if storage_backend == "virtual":
            continue
        storage_key = _normalize_storage_key(row.get("storage_key"))
        src = _resolve_existing_file(
            storage_root=storage_root,
            storage_key=storage_key,
            stored_path=row.get("stored_path"),
        )
        if not src:
            warnings.append(f"file asset missing: file_id={row.get('file_id')} storage_key={storage_key} stored_path={row.get('stored_path')}")
            continue
        target_key = storage_key or f"uploads/{Path(row.get('stored_path') or src.name).name}"
        add_file_asset(
            source=f"files:{row.get('file_id')}",
            src=src,
            archive_path=f"storage/{target_key}",
            target_storage_key=target_key,
        )

    setting_storage_keys: set[str] = set()
    for row in rows.get("system_settings", []):
        setting_storage_keys.update(_extract_storage_keys(_read_jsonish(row.get("setting_value_json"))))
    for key in sorted(setting_storage_keys):
        src = _resolve_existing_file(storage_root=storage_root, storage_key=key)
        if not src:
            warnings.append(f"system_settings storage asset missing: {key}")
            continue
        add_file_asset(
            source="system_settings",
            src=src,
            archive_path=f"storage/{key}",
            target_storage_key=key,
        )

    bundle_paths: dict[str, bool] = {}

    def add_bundle_ref(raw: Any, *, required: bool) -> None:
        if not raw:
            return
        key = str(raw)
        bundle_paths[key] = bool(bundle_paths.get(key)) or required

    for table in ("skill_versions", "skill_packages"):
        for row in rows.get(table, []):
            if table == "skill_versions":
                version_published = _db_truthy(row.get("is_published"))
                bundle_ready = str(row.get("bundle_status") or "").strip().lower() == "ready"
                runtime_ready = (
                    str(row.get("runtime_status") or "").strip().lower() == "ready"
                    and bool(row.get("runtime_adapter"))
                )
                required_bundle = (
                    (version_published and bundle_ready)
                    or runtime_ready
                )
                add_bundle_ref(row.get("bundle_root_path"), required=required_bundle)
                # Snapshot paths are useful for audit if present, but old rows may
                # contain developer-machine paths. Do not make runtime seed strict
                # depend on a missing snapshot when the materialized bundle exists.
                add_bundle_ref(row.get("snapshot_path"), required=False)
            else:
                add_bundle_ref(row.get("bundle_root_path"), required=True)
                add_bundle_ref(row.get("snapshot_path"), required=False)
    for raw, required in sorted(bundle_paths.items()):
        resolved = _resolve_existing_dir(raw, storage_root)
        if not resolved:
            if required:
                warnings.append(f"bundle dir missing: {raw}")
            continue
        src_dir, location_kind, rel = resolved
        if location_kind == "storage":
            root_archive = f"storage/{rel}"
            target_prefix = rel
        elif location_kind == "repo":
            root_archive = f"repo/{rel}"
            target_prefix = None
        else:
            root_archive = f"absolute-assets/{rel}"
            target_prefix = None
        for root, _, names in os.walk(src_dir):
            for name in names:
                src = Path(root) / name
                rel_file = src.relative_to(src_dir).as_posix()
                target_key = f"{target_prefix}/{rel_file}" if target_prefix else None
                add_file_asset(
                    source=f"bundle:{raw}",
                    src=src,
                    archive_path=f"{root_archive}/{rel_file}",
                    target_storage_key=target_key,
                )

    return assets, warnings


def export_runtime_seed(options: ExportOptions) -> Path:
    import psycopg
    from psycopg.rows import dict_row

    settings = get_settings()
    storage_root = Path(settings.storage_root)
    options.output_dir.mkdir(parents=True, exist_ok=True)
    package_name = options.package_name or f"runtime-seed-{datetime.now().strftime('%Y%m%d-%H%M%S')}.tar.gz"
    if not package_name.endswith(".tar.gz"):
        package_name += ".tar.gz"
    tar_path = options.output_dir / package_name

    with psycopg.connect(settings.pg_dsn, row_factory=dict_row) as conn:
        rows, stats = _load_runtime_rows(conn, options)

    with tempfile.TemporaryDirectory(prefix="runtime-seed-export-") as tmp:
        staging = Path(tmp)
        assets, asset_warnings = _build_asset_manifest(rows=rows, staging_dir=staging, storage_root=storage_root)
        stats["warnings"].extend(asset_warnings)
        if options.strict_assets and asset_warnings:
            raise RuntimeSeedError(
                "runtime seed export blocked by missing assets; rerun without --strict-assets to allow warnings"
            )

        manifest = {
            "schema_version": PACKAGE_SCHEMA_VERSION,
            "exported_at": _utc_now(),
            "source": {
                "repo_root": str(REPO_ROOT),
                "storage_root": str(storage_root),
            },
            "options": {
                "external_key_mode": options.external_key_mode,
                "llm_key_mode": options.llm_key_mode,
                "include_all_published_versions": options.include_all_published_versions,
                "strict_assets": options.strict_assets,
                "kb_scope": options.kb_scope,
                "include_deleted_kb": options.include_deleted_kb,
            },
            "tables": rows,
            "assets": assets,
            "stats": {
                "table_counts": {table: len(items) for table, items in rows.items()},
                "asset_count": len(assets),
                "warnings": stats["warnings"],
            },
        }
        seed_file = staging / "runtime_seed.json"
        seed_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")

        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(seed_file, arcname="runtime_seed.json")
            for asset in assets:
                archive_path = str(asset["archive_path"])
                tar.add(staging / archive_path, arcname=archive_path)

    return tar_path


def _load_package(package_path: Path) -> tuple[dict[str, Any], Path, tempfile.TemporaryDirectory[str] | None]:
    if package_path.is_dir():
        seed_file = package_path / "runtime_seed.json"
        if not seed_file.exists():
            raise RuntimeSeedError(f"runtime_seed.json not found in {package_path}")
        return json.loads(seed_file.read_text(encoding="utf-8")), package_path, None
    if not package_path.exists():
        raise RuntimeSeedError(f"package not found: {package_path}")
    tmp = tempfile.TemporaryDirectory(prefix="runtime-seed-import-")
    target = Path(tmp.name)
    with tarfile.open(package_path, "r:gz") as tar:
        tar.extractall(target)
    seed_file = target / "runtime_seed.json"
    if not seed_file.exists():
        tmp.cleanup()
        raise RuntimeSeedError("runtime_seed.json not found in package")
    return json.loads(seed_file.read_text(encoding="utf-8")), target, tmp


def _runtime_reference_errors(manifest: dict[str, Any]) -> list[str]:
    tables = manifest.get("tables") or {}
    key_sets: dict[str, set[str]] = {}
    for table, key_col in REFERENCE_KEY_COLUMNS.items():
        key_sets[table] = {
            str(row.get(key_col))
            for row in tables.get(table, []) or []
            if row.get(key_col)
        }

    errors: list[str] = []
    for table, source_col, target_table in REFERENCE_CHECKS:
        target_keys = key_sets.get(target_table, set())
        missing: set[str] = set()
        for row in tables.get(table, []) or []:
            value = row.get(source_col)
            if value and str(value) not in target_keys:
                missing.add(str(value))
        if missing:
            sample = ", ".join(sorted(missing)[:10])
            suffix = "" if len(missing) <= 10 else f", ... (+{len(missing) - 10})"
            errors.append(f"{table}.{source_col} references missing {target_table}: {sample}{suffix}")
    return errors


def validate_runtime_seed_package(package_path: Path) -> dict[str, Any]:
    manifest, root, tmp = _load_package(package_path)
    try:
        if manifest.get("schema_version") != PACKAGE_SCHEMA_VERSION:
            raise RuntimeSeedError(f"unsupported schema_version: {manifest.get('schema_version')}")
        missing: list[str] = []
        mismatched: list[str] = []
        for asset in manifest.get("assets") or []:
            path = root / str(asset.get("archive_path") or "")
            if not path.exists() or not path.is_file():
                missing.append(str(asset.get("archive_path")))
                continue
            digest = _sha256_file(path)
            if digest != asset.get("sha256"):
                mismatched.append(str(asset.get("archive_path")))
        table_counts = {table: len(items or []) for table, items in (manifest.get("tables") or {}).items()}
        reference_errors = _runtime_reference_errors(manifest)
        return {
            "ok": not missing and not mismatched and not reference_errors,
            "schema_version": manifest.get("schema_version"),
            "table_counts": table_counts,
            "asset_count": len(manifest.get("assets") or []),
            "missing_assets": missing,
            "mismatched_assets": mismatched,
            "reference_errors": reference_errors,
            "warnings": (manifest.get("stats") or {}).get("warnings") or [],
        }
    finally:
        if tmp:
            tmp.cleanup()


def _rebase_storage_path(raw: Any, storage_root: Path) -> Any:
    value = str(raw or "").strip()
    if not value:
        return raw
    marker = "/storage/"
    idx = value.find(marker)
    if idx != -1:
        return str(storage_root / value[idx + len(marker) :])
    if value.startswith("/data/storage/"):
        return str(storage_root / value[len("/data/storage/") :])
    return raw


def _prepare_row_for_import(table: str, row: dict[str, Any], *, storage_root: Path, assets_by_key: dict[str, dict[str, Any]]) -> dict[str, Any]:
    prepared = dict(row)
    if table == "files":
        storage_backend = str(prepared.get("storage_backend") or "local")
        storage_key = _normalize_storage_key(prepared.get("storage_key"))
        if storage_backend != "virtual":
            if not storage_key:
                raise RuntimeSeedError(f"file row missing storage_key: {prepared.get('file_id')}")
            prepared["storage_key"] = storage_key
            prepared["stored_path"] = str(storage_root / storage_key)
            if storage_key in assets_by_key:
                prepared["storage_status"] = "available"
            else:
                prepared["storage_status"] = "missing"
    if table in {"skill_versions", "skill_packages"}:
        for field in ("bundle_root_path", "snapshot_path"):
            if field in prepared:
                prepared[field] = _rebase_storage_path(prepared.get(field), storage_root)
    return prepared


def _upsert_row(conn: Any, table: str, row: dict[str, Any], *, force: bool, dry_run: bool) -> str:
    pk_cols = _primary_key_columns(conn, table)
    if not pk_cols:
        raise RuntimeSeedError(f"table has no primary key: {table}")
    columns = [col for col in _table_columns(conn, table) if col in row]
    if not columns:
        return "skipped"
    where = " AND ".join([f"{_quote_ident(col)} = %s" for col in pk_cols])
    pk_values = [row.get(col) for col in pk_cols]
    exists = conn.execute(f"SELECT 1 FROM {_quote_ident(table)} WHERE {where} LIMIT 1", pk_values).fetchone()
    if exists and not force:
        return "skipped"
    unique_cols = UNIQUE_FALLBACK_KEYS.get(table)
    unique_values: list[Any] = []
    unique_where = ""
    unique_exists = None
    if not exists and unique_cols and all(row.get(col) not in {None, ""} for col in unique_cols):
        unique_where = " AND ".join([f"{_quote_ident(col)} = %s" for col in unique_cols])
        unique_values = [row.get(col) for col in unique_cols]
        unique_exists = conn.execute(
            f"SELECT 1 FROM {_quote_ident(table)} WHERE {unique_where} LIMIT 1",
            unique_values,
        ).fetchone()
        if unique_exists and not force:
            return "skipped"
    if dry_run:
        if unique_exists:
            return "would_update_by_unique"
        return "would_update" if exists else "would_insert"
    values = [_maybe_json_db_value(row.get(col)) for col in columns]
    if exists:
        update_cols = [col for col in columns if col not in pk_cols]
        if not update_cols:
            return "skipped"
        assignments = ", ".join([f"{_quote_ident(col)} = %s" for col in update_cols])
        params = [_maybe_json_db_value(row.get(col)) for col in update_cols] + pk_values
        conn.execute(f"UPDATE {_quote_ident(table)} SET {assignments} WHERE {where}", params)
        return "updated"
    if unique_exists:
        preserve_cols = set(UNIQUE_FALLBACK_PRESERVE_COLUMNS.get(table, set()))
        update_cols = [col for col in columns if col not in preserve_cols]
        if not update_cols:
            return "skipped"
        assignments = ", ".join([f"{_quote_ident(col)} = %s" for col in update_cols])
        params = [_maybe_json_db_value(row.get(col)) for col in update_cols] + unique_values
        conn.execute(f"UPDATE {_quote_ident(table)} SET {assignments} WHERE {unique_where}", params)
        return "updated_by_unique"
    placeholders = ", ".join(["%s"] * len(columns))
    col_sql = ", ".join(_quote_ident(col) for col in columns)
    conn.execute(f"INSERT INTO {_quote_ident(table)} ({col_sql}) VALUES ({placeholders})", values)
    return "inserted"


def _replace_runtime_tables(conn: Any) -> list[str]:
    tables = [table for table in reversed(TABLE_ORDER) if table != "users" and _table_exists(conn, table)]
    if not tables:
        return []
    table_sql = ", ".join(_quote_ident(table) for table in tables)
    conn.execute(f"TRUNCATE TABLE {table_sql} CASCADE")
    return tables


def import_runtime_seed(
    *,
    package_path: Path,
    force: bool,
    dry_run: bool,
    replace_runtime: bool,
) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row

    validation = validate_runtime_seed_package(package_path)
    if not validation["ok"]:
        raise RuntimeSeedError(f"package validation failed: {validation}")

    manifest, root, tmp = _load_package(package_path)
    try:
        settings = get_settings()
        storage_root = Path(settings.storage_root)
        assets = manifest.get("assets") or []
        assets_by_key = {
            str(asset.get("target_storage_key")): asset
            for asset in assets
            if asset.get("target_storage_key")
        }

        copied_assets = 0
        for asset in assets:
            target_key = _normalize_storage_key(asset.get("target_storage_key"))
            if not target_key:
                continue
            src = root / str(asset.get("archive_path") or "")
            dest = storage_root / target_key
            if dry_run:
                continue
            _copy_file(src, dest)
            copied_assets += 1

        table_results: dict[str, dict[str, int]] = {}
        with psycopg.connect(settings.pg_dsn, row_factory=dict_row) as conn:
            if replace_runtime:
                if dry_run:
                    table_results["_replace_runtime"] = {"would_truncate": len([table for table in TABLE_ORDER if table != "users"])}
                else:
                    truncated = _replace_runtime_tables(conn)
                    table_results["_replace_runtime"] = {"truncated": len(truncated)}
            for table in TABLE_ORDER:
                items = (manifest.get("tables") or {}).get(table) or []
                if not items:
                    continue
                if not _table_exists(conn, table):
                    table_results[table] = {"missing_table": len(items)}
                    continue
                counts: dict[str, int] = {}
                for item in items:
                    row = _prepare_row_for_import(table, dict(item), storage_root=storage_root, assets_by_key=assets_by_key)
                    action = _upsert_row(conn, table, row, force=force, dry_run=dry_run)
                    counts[action] = counts.get(action, 0) + 1
                table_results[table] = counts
            if dry_run:
                conn.rollback()
            else:
                conn.commit()
        return {
            "ok": True,
            "dry_run": dry_run,
            "copied_assets": copied_assets,
            "table_results": table_results,
            "warnings": (manifest.get("stats") or {}).get("warnings") or [],
        }
    finally:
        if tmp:
            tmp.cleanup()


def export_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export a runtime seed package for offline deployment.")
    parser.add_argument("--output-dir", default=str(REPO_ROOT / "deploy-seed"))
    parser.add_argument("--package-name")
    parser.add_argument(
        "--external-key-mode",
        choices=["preserve_hash", "metadata_only"],
        default="preserve_hash",
        help="preserve_hash keeps existing external token hashes; metadata_only omits API keys.",
    )
    parser.add_argument(
        "--llm-key-mode",
        choices=["preserve_cipher", "skeleton"],
        default="skeleton",
        help="preserve_cipher requires compatible SETTINGS_ENCRYPTION_KEY in target; skeleton disables providers for manual key entry.",
    )
    parser.add_argument("--latest-published-only", action="store_true", help="Only export one latest published version per skill.")
    parser.add_argument("--strict-assets", action="store_true", help="Fail export when a referenced file or bundle is missing.")
    parser.add_argument(
        "--kb-scope",
        choices=["system-bound", "system", "all"],
        default="system",
        help=(
            "system-bound exports non-deleted system KB that is skill-bound or rule-referenced; "
            "system exports non-deleted system KB plus rule-referenced KB; "
            "all exports non-deleted KB from all owners."
        ),
    )
    parser.add_argument(
        "--include-deleted-kb",
        action="store_true",
        help="Include deleted KB documents in the seed. Keep disabled for hospital runtime delivery.",
    )
    args = parser.parse_args(argv)
    path = export_runtime_seed(
        ExportOptions(
            output_dir=Path(args.output_dir),
            package_name=args.package_name,
            external_key_mode=args.external_key_mode,
            llm_key_mode=args.llm_key_mode,
            include_all_published_versions=not args.latest_published_only,
            strict_assets=args.strict_assets,
            kb_scope=args.kb_scope,
            include_deleted_kb=args.include_deleted_kb,
        )
    )
    print(json.dumps({"ok": True, "package": str(path)}, ensure_ascii=False))
    return 0


def import_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import a runtime seed package.")
    parser.add_argument("--package", required=True)
    parser.add_argument("--force", action="store_true", help="Update existing rows.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--replace-runtime",
        action="store_true",
        help="Dangerous: truncate imported runtime tables before import; intended for fresh offline installs.",
    )
    args = parser.parse_args(argv)
    result = import_runtime_seed(
        package_path=Path(args.package),
        force=args.force,
        dry_run=args.dry_run,
        replace_runtime=args.replace_runtime,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, default=_json_default))
    return 0


def validate_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a runtime seed package without importing it.")
    parser.add_argument("--package", required=True)
    args = parser.parse_args(argv)
    result = validate_runtime_seed_package(Path(args.package))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=_json_default))
    return 0 if result.get("ok") else 1
