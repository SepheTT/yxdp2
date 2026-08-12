from __future__ import annotations

from pathlib import Path, PurePosixPath
import uuid
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso


_APP_ROOT = Path(__file__).resolve().parents[1]
_REPO_ROOT = Path(__file__).resolve().parents[3]
_MAX_PREVIEW_BYTES = 1024 * 1024


def detect_general_workflow_v2_package(file_map: dict[str, bytes]) -> bool:
    """Detect the canonical Workflow V2 definition without trusting metadata."""
    for candidate in ("workflow/definition.json", "workflow/workflow.json"):
        raw = file_map.get(candidate)
        if not raw:
            continue
        try:
            definition = loads_json(raw.decode("utf-8"), {})
        except UnicodeDecodeError:
            continue
        if isinstance(definition, dict) and definition.get("format") == "general_workflow_v2":
            return True
    return False


def create_skill_package(
    conn: Any,
    *,
    package_id: str | None = None,
    owner_user_id: str,
    source_type: str,
    source_ref: str | None = None,
    source_repo: str | None = None,
    source_path: str | None = None,
    source_branch: str | None = None,
    source_commit_sha: str | None = None,
    pack_format: str | None = None,
    bundle_root_path: str | None = None,
    manifest: dict[str, Any] | None = None,
    file_manifest: list[dict[str, Any]] | None = None,
    compatibility_status: str | None = None,
    compatibility_report: dict[str, Any] | None = None,
    import_status: str = "detected",
    materialized_skill_id: str | None = None,
    materialized_version_id: str | None = None,
) -> str:
    package_id = str(package_id or uuid.uuid4())
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO skill_packages(
          package_id, owner_user_id, source_type, source_ref, source_repo,
          source_path, source_branch, source_commit_sha, pack_format, bundle_root_path,
          manifest_json, file_manifest_json, compatibility_status, compatibility_report_json,
          import_status, materialized_skill_id, materialized_version_id, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            package_id,
            owner_user_id,
            source_type,
            source_ref,
            source_repo,
            source_path,
            source_branch,
            source_commit_sha,
            pack_format,
            bundle_root_path,
            dumps_json(manifest or {}),
            dumps_json(file_manifest or []),
            compatibility_status,
            dumps_json(compatibility_report) if compatibility_report is not None else None,
            import_status,
            materialized_skill_id,
            materialized_version_id,
            now,
            now,
        ),
    )
    return package_id


def find_personal_package_by_canonical_source(
    conn: Any,
    *,
    owner_user_id: str,
    source_type: str,
    canonical_source_ref: str,
) -> dict[str, Any] | None:
    """Return the owner's reusable non-failed stage receipt, if one exists."""
    row = fetch_one(
        conn,
        """
        SELECT p.*, s.skill_name AS materialized_skill_name
        FROM skill_packages p
        LEFT JOIN skills s ON s.skill_id = p.materialized_skill_id
        WHERE p.owner_user_id = %s
          AND p.source_type = %s
          AND p.source_ref = %s
          AND COALESCE(p.import_status, '') <> 'failed'
        ORDER BY p.updated_at DESC, p.created_at DESC
        LIMIT 1
        """,
        (owner_user_id, source_type, canonical_source_ref),
    )
    return _hydrate_package(row, expose_bundle_root_path=False) if row else None


def update_skill_package_materialization(
    conn: Any,
    package_id: str,
    *,
    materialized_skill_id: str | None = None,
    materialized_version_id: str | None = None,
    bundle_root_path: str | None = None,
    import_status: str | None = None,
) -> None:
    sets: list[str] = []
    params: list[Any] = []

    if materialized_skill_id is not None:
        sets.append("materialized_skill_id = %s")
        params.append(materialized_skill_id)
    if materialized_version_id is not None:
        sets.append("materialized_version_id = %s")
        params.append(materialized_version_id)
    if bundle_root_path is not None:
        sets.append("bundle_root_path = %s")
        params.append(bundle_root_path)
    if import_status is not None:
        sets.append("import_status = %s")
        params.append(import_status)
    if not sets:
        return

    sets.append("updated_at = %s")
    params.append(utc_now_iso())
    params.append(package_id)
    execute(
        conn,
        f"UPDATE skill_packages SET {', '.join(sets)} WHERE package_id = %s",
        tuple(params),
    )


def _hydrate_package(row: dict[str, Any], *, expose_bundle_root_path: bool = True) -> dict[str, Any]:
    item = dict(row)
    inferred_skill_id = item.get("inferred_materialized_skill_id")
    explicit_skill_id = item.get("materialized_skill_id")
    inferred_matches = bool(inferred_skill_id) and (
        not explicit_skill_id or explicit_skill_id == inferred_skill_id
    )
    if not explicit_skill_id and inferred_skill_id:
        item["materialized_skill_id"] = inferred_skill_id
    if inferred_matches and not item.get("materialized_version_id") and item.get("inferred_materialized_version_id"):
        item["materialized_version_id"] = item.get("inferred_materialized_version_id")
    if inferred_matches and not item.get("materialized_skill_name") and item.get("inferred_materialized_skill_name"):
        item["materialized_skill_name"] = item.get("inferred_materialized_skill_name")
    item.pop("inferred_materialized_skill_id", None)
    item.pop("inferred_materialized_version_id", None)
    item.pop("inferred_materialized_skill_name", None)
    item["manifest"] = loads_json(item.get("manifest_json"), {})
    item["file_manifest"] = loads_json(item.get("file_manifest_json"), [])
    item["compatibility_report"] = loads_json(item.get("compatibility_report_json"), None)
    if not expose_bundle_root_path:
        item["bundle_root_path"] = None
    return item


def list_skill_packages(
    conn: Any,
    *,
    owner_user_id: str,
    is_admin: bool = False,
    source_type: Optional[str] = None,
    import_status: Optional[str] = None,
    materialized_skill_id: Optional[str] = None,
    include_system: bool = True,
) -> list[dict[str, Any]]:
    query = """
        SELECT p.*, s.skill_name AS materialized_skill_name,
               inferred.skill_id AS inferred_materialized_skill_id,
               inferred.skill_version_id AS inferred_materialized_version_id,
               inferred.skill_name AS inferred_materialized_skill_name
        FROM skill_packages p
        LEFT JOIN skills s ON s.skill_id = p.materialized_skill_id
        LEFT JOIN LATERAL (
            SELECT sv.skill_id, sv.skill_version_id, skill.skill_name
            FROM skill_versions sv
            JOIN skills skill ON skill.skill_id = sv.skill_id
            WHERE sv.package_id = p.package_id
            ORDER BY sv.is_published DESC, sv.created_at DESC
            LIMIT 1
        ) inferred ON TRUE
        WHERE 1=1
    """
    params: list[Any] = []

    if not is_admin:
        visible_owners = [owner_user_id]
        if include_system:
            visible_owners.extend(["system", "default"])
        query += " AND p.owner_user_id = ANY(%s)"
        params.append(visible_owners)

    if source_type:
        query += " AND p.source_type = %s"
        params.append(source_type)
    if import_status:
        query += " AND p.import_status = %s"
        params.append(import_status)
    if materialized_skill_id:
        query += " AND (p.materialized_skill_id = %s OR (p.materialized_skill_id IS NULL AND inferred.skill_id = %s))"
        params.extend([materialized_skill_id, materialized_skill_id])

    query += " ORDER BY p.updated_at DESC, p.created_at DESC"
    rows = fetch_all(conn, query, tuple(params))
    return [_hydrate_package(row, expose_bundle_root_path=is_admin) for row in rows]


def get_skill_package(
    conn: Any,
    package_id: str,
    *,
    owner_user_id: str,
    is_admin: bool = False,
    include_system: bool = True,
    expose_bundle_root_path: bool | None = None,
) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT p.*, s.skill_name AS materialized_skill_name,
               inferred.skill_id AS inferred_materialized_skill_id,
               inferred.skill_version_id AS inferred_materialized_version_id,
               inferred.skill_name AS inferred_materialized_skill_name
        FROM skill_packages p
        LEFT JOIN skills s ON s.skill_id = p.materialized_skill_id
        LEFT JOIN LATERAL (
            SELECT sv.skill_id, sv.skill_version_id, skill.skill_name
            FROM skill_versions sv
            JOIN skills skill ON skill.skill_id = sv.skill_id
            WHERE sv.package_id = p.package_id
            ORDER BY sv.is_published DESC, sv.created_at DESC
            LIMIT 1
        ) inferred ON TRUE
        WHERE p.package_id = %s
        """,
        (package_id,),
    )
    if not row:
        return None

    if not is_admin:
        visible_owners = {owner_user_id}
        if include_system:
            visible_owners.update({"system", "default"})
        if str(row.get("owner_user_id") or "") not in visible_owners:
            return None

    should_expose_bundle_root_path = is_admin if expose_bundle_root_path is None else expose_bundle_root_path
    return _hydrate_package(row, expose_bundle_root_path=should_expose_bundle_root_path)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _allowed_package_roots() -> list[Path]:
    settings = get_settings()
    roots = [
        _APP_ROOT.resolve(),
        settings.storage_root.resolve(),
        (_REPO_ROOT / "storage" / "skill-templates").resolve(),
    ]
    return list(dict.fromkeys(roots))


def _resolve_package_bundle_root(item: dict[str, Any]) -> Path:
    raw_root = str(item.get("bundle_root_path") or "").strip()
    if not raw_root:
        raise ValueError("package_bundle_missing")
    root = Path(raw_root).resolve()
    if not any(root == allowed or _is_relative_to(root, allowed) for allowed in _allowed_package_roots()):
        raise ValueError("package_bundle_outside_allowed_root")
    if not root.exists() or not root.is_dir():
        raise ValueError("package_bundle_missing")
    return root


def _normalize_package_file_path(path: str) -> str:
    raw = str(path or "").replace("\\", "/").strip().strip("/")
    posix = PurePosixPath(raw)
    if (
        not raw
        or posix.is_absolute()
        or any(part in {"", ".", ".."} or part.startswith(".") for part in posix.parts)
    ):
        raise ValueError("invalid_package_file_path")
    return str(posix)


def _package_file_entry(root: Path, path: Path) -> dict[str, Any]:
    rel_path = path.relative_to(root).as_posix()
    parent = PurePosixPath(rel_path).parent.as_posix()
    return {
        "path": rel_path,
        "filename": path.name,
        "directory": "root" if parent == "." else parent,
        "size_bytes": path.stat().st_size,
        "extension": path.suffix.lstrip(".").lower(),
    }


def list_skill_package_files(
    conn: Any,
    package_id: str,
    *,
    owner_user_id: str,
    is_admin: bool = False,
    include_system: bool = True,
) -> dict[str, Any]:
    item = get_skill_package(
        conn,
        package_id,
        owner_user_id=owner_user_id,
        is_admin=is_admin,
        include_system=include_system,
        expose_bundle_root_path=True,
    )
    if not item:
        raise ValueError("skill package not found")

    root = _resolve_package_bundle_root(item)
    files = [
        _package_file_entry(root, path)
        for path in root.rglob("*")
        if path.is_file() and not any(part.startswith(".") for part in path.relative_to(root).parts)
    ]
    files.sort(key=lambda item: str(item.get("path") or ""))
    return {
        "package_id": package_id,
        "files": files,
        "total": len(files),
    }


def _decode_preview(payload: bytes) -> str:
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    return payload.decode("utf-8", errors="replace")


def read_skill_package_file(
    conn: Any,
    package_id: str,
    *,
    path: str,
    owner_user_id: str,
    is_admin: bool = False,
    include_system: bool = True,
) -> dict[str, Any]:
    item = get_skill_package(
        conn,
        package_id,
        owner_user_id=owner_user_id,
        is_admin=is_admin,
        include_system=include_system,
        expose_bundle_root_path=True,
    )
    if not item:
        raise ValueError("skill package not found")

    root = _resolve_package_bundle_root(item)
    rel_path = _normalize_package_file_path(path)
    target = (root / rel_path).resolve()
    if not _is_relative_to(target, root):
        raise ValueError("invalid_package_file_path")
    if not target.exists() or not target.is_file():
        raise ValueError("package_file_not_found")
    size = target.stat().st_size
    if size > _MAX_PREVIEW_BYTES:
        raise ValueError("package_file_too_large")

    entry = _package_file_entry(root, target)
    return {
        **entry,
        "content": _decode_preview(target.read_bytes()),
    }
