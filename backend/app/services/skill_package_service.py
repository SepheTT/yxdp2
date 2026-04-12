from __future__ import annotations

import uuid
from typing import Any, Optional

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso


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


def _hydrate_package(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item["manifest"] = loads_json(item.get("manifest_json"), {})
    item["file_manifest"] = loads_json(item.get("file_manifest_json"), [])
    item["compatibility_report"] = loads_json(item.get("compatibility_report_json"), None)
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
        SELECT p.*, s.skill_name AS materialized_skill_name
        FROM skill_packages p
        LEFT JOIN skills s ON s.skill_id = p.materialized_skill_id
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
        query += " AND p.materialized_skill_id = %s"
        params.append(materialized_skill_id)

    query += " ORDER BY p.updated_at DESC, p.created_at DESC"
    rows = fetch_all(conn, query, tuple(params))
    return [_hydrate_package(row) for row in rows]


def get_skill_package(
    conn: Any,
    package_id: str,
    *,
    owner_user_id: str,
    is_admin: bool = False,
    include_system: bool = True,
) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT p.*, s.skill_name AS materialized_skill_name
        FROM skill_packages p
        LEFT JOIN skills s ON s.skill_id = p.materialized_skill_id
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

    return _hydrate_package(row)
