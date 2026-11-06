"""Library folder CRUD service.

Phase 2: visibility enforced via object_access_policy (department-aware).
"""
from __future__ import annotations

import uuid
from typing import Any, Optional

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.services.object_access_policy import build_object_read_where, _lookup_user_department


def _folder_visibility_where(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    table_alias: str = "lf",
) -> tuple[str, list]:
    """Build folder visibility via unified policy."""
    role = "admin" if is_admin else "member"
    department = None if is_admin else _lookup_user_department(conn, user_id)
    return build_object_read_where(
        user_id=user_id, role=role, department=department,
        table_alias=table_alias, owner_column="owner_user_id",
    )


def list_folders(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    scope: Optional[str] = None,
    file_filters: Optional[dict[str, Any]] = None,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    vis_sql, vis_params = _folder_visibility_where(conn, user_id=user_id, is_admin=is_admin)
    where_clauses = [vis_sql, "lf.deleted_at IS NULL"]
    params: list = list(vis_params)
    if not include_archived:
        where_clauses.append(active_folder_tree_sql('lf.folder_id'))

    if scope in ("system", "user"):
        where_clauses.append("lf.visibility_scope = %s")
        params.append(scope)

    where_sql = " AND ".join(where_clauses)
    if file_filters is not None:
        from app.services.library_file_service import library_file_base_where
        clauses, file_params = library_file_base_where(
            conn, user_id=user_id, is_admin=is_admin, **file_filters,
        )
        # Aggregate before joining folders: zero matches must keep the folder
        # visible, and counts must never include files outside the user's ACL.
        rows = fetch_all(conn, f"""
            SELECT lf.*, COALESCE(fc.file_count, 0) AS file_count
            FROM library_folders lf
            LEFT JOIN (
                SELECT f.folder_id, COUNT(1) AS file_count
                FROM files f
                LEFT JOIN kb_documents kd ON kd.source_file_id = f.file_id
                WHERE {' AND '.join(clauses)}
                GROUP BY f.folder_id
            ) fc ON fc.folder_id = lf.folder_id
            WHERE {where_sql}
            ORDER BY lf.sort_order, lf.created_at
        """, tuple(file_params + params))
        return [dict(r) for r in rows]

    rows = fetch_all(conn, f"""
        SELECT lf.folder_id, lf.folder_name, lf.visibility_scope,
               lf.owner_user_id, lf.parent_folder_id, lf.sort_order,
               lf.created_at, lf.updated_at, lf.lifecycle_status,
               COUNT(f.file_id) AS file_count
        FROM library_folders lf
        LEFT JOIN files f ON f.folder_id = lf.folder_id
            AND f.lifecycle_status != 'deleted'
        WHERE {where_sql}
        GROUP BY lf.folder_id, lf.folder_name, lf.visibility_scope,
                 lf.owner_user_id, lf.parent_folder_id, lf.sort_order,
                 lf.created_at, lf.updated_at, lf.lifecycle_status
        ORDER BY lf.sort_order, lf.created_at
    """, tuple(params))

    return [dict(r) for r in rows]


def folder_file_totals(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    file_filters: dict[str, Any],
) -> dict[str, int]:
    """The tree's top node and its 未归类 node, counted with the list's own filter."""
    from app.services.library_file_service import library_file_base_where
    clauses, params = library_file_base_where(conn, user_id=user_id, is_admin=is_admin, **file_filters)
    row = fetch_one(conn, f"""
        SELECT COUNT(1) AS all_count,
               COUNT(1) FILTER (WHERE f.folder_id IS NULL OR f.folder_id = '') AS unfiled_count
        FROM files f
        LEFT JOIN kb_documents kd ON kd.source_file_id = f.file_id
        WHERE {' AND '.join(clauses)}
    """, tuple(params))
    return {"all": int((row or {}).get("all_count") or 0), "unfiled": int((row or {}).get("unfiled_count") or 0)}


def _check_folder_write_permission(
    folder: dict[str, Any],
    *,
    user_id: str,
    is_admin: bool = False,
) -> None:
    if is_admin:
        return  # admin has full write access (global superadmin per plan)
    scope = folder.get("visibility_scope", "user")
    owner = folder.get("owner_user_id", "")
    if scope == "system":
        raise ValueError("PERMISSION_DENIED")
    elif owner != user_id:
        raise ValueError("PERMISSION_DENIED")


def create_folder(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    folder_name: str,
    parent_folder_id: Optional[str] = None,
    visibility_scope: str = "user",
) -> dict[str, Any]:
    if not folder_name or not folder_name.strip():
        raise ValueError("FOLDER_NAME_REQUIRED")

    if visibility_scope == "system" and not is_admin:
        raise ValueError("PERMISSION_DENIED")

    # Validate parent folder if specified
    if parent_folder_id:
        parent = fetch_one(conn, """
            SELECT folder_id, visibility_scope, owner_user_id
            FROM library_folders
            WHERE folder_id = %s AND deleted_at IS NULL
        """, (parent_folder_id,))
        if not parent:
            raise ValueError("PARENT_FOLDER_NOT_FOUND")
        if parent["visibility_scope"] != visibility_scope:
            raise ValueError("PARENT_FOLDER_SCOPE_MISMATCH")
        # Write access: admin can create subfolders anywhere (global superadmin)
        if not is_admin:
            if parent["visibility_scope"] == "user" and parent["owner_user_id"] != user_id:
                raise ValueError("PERMISSION_DENIED")

    # Determine owner: system scope → "system"; admin creating in another user's folder → inherit parent owner
    if visibility_scope == "system":
        effective_owner = "system"
    elif parent_folder_id and is_admin and parent and parent["owner_user_id"] != user_id:
        effective_owner = parent["owner_user_id"]
    else:
        effective_owner = user_id

    folder_id = str(uuid.uuid4())
    now = utc_now_iso()
    execute(conn, """
        INSERT INTO library_folders
            (folder_id, visibility_scope, owner_user_id, parent_folder_id,
             folder_name, sort_order, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, 0, %s, %s)
    """, (folder_id, visibility_scope, effective_owner, parent_folder_id,
          folder_name.strip(), now, now))
    conn.commit()

    return {
        "folder_id": folder_id,
        "folder_name": folder_name.strip(),
        "visibility_scope": visibility_scope,
        "owner_user_id": effective_owner,
        "parent_folder_id": parent_folder_id,
        "sort_order": 0,
        "created_at": now,
        "updated_at": now,
        "file_count": 0,
    }


def get_or_create_folder(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    folder_name: str,
    parent_folder_id: Optional[str] = None,
    visibility_scope: str = "user",
) -> dict[str, Any]:
    """Get existing folder or create if not found. Uses INSERT ON CONFLICT for concurrency safety."""
    if not folder_name or not folder_name.strip():
        raise ValueError("FOLDER_NAME_REQUIRED")

    if visibility_scope == "system" and not is_admin:
        raise ValueError("PERMISSION_DENIED")

    name = folder_name.strip()
    parent_key = parent_folder_id or ""

    # Determine owner: admin creating in another user's tree inherits parent owner
    if visibility_scope == "system":
        effective_owner = "system"
    elif parent_folder_id and is_admin:
        _parent_row = fetch_one(conn, "SELECT owner_user_id FROM library_folders WHERE folder_id = %s", (parent_folder_id,))
        if _parent_row and _parent_row["owner_user_id"] != user_id:
            effective_owner = _parent_row["owner_user_id"]
        else:
            effective_owner = user_id
    else:
        effective_owner = user_id

    # Try to find existing active folder first
    if visibility_scope == "system":
        existing = fetch_one(conn, """
            SELECT * FROM library_folders
            WHERE COALESCE(parent_folder_id, '') = %s
              AND folder_name = %s
              AND visibility_scope = 'system'
              AND deleted_at IS NULL
        """, (parent_key, name))
    else:
        existing = fetch_one(conn, """
            SELECT * FROM library_folders
            WHERE COALESCE(parent_folder_id, '') = %s
              AND folder_name = %s
              AND owner_user_id = %s
              AND visibility_scope = 'user'
              AND deleted_at IS NULL
        """, (parent_key, name, effective_owner))

    if existing:
        return dict(existing)

    # Create new folder — use savepoint so conflict only rolls back this INSERT
    folder_id = str(uuid.uuid4())
    now = utc_now_iso()
    try:
        with conn.transaction():
            execute(conn, """
                INSERT INTO library_folders
                    (folder_id, visibility_scope, owner_user_id, parent_folder_id,
                     folder_name, sort_order, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, 0, %s, %s)
            """, (folder_id, visibility_scope, effective_owner, parent_folder_id,
                  name, now, now))
    except Exception:
        # Savepoint rolled back — only the INSERT above is undone, not the outer tx.
        # Re-fetch: concurrent insert won the race.
        if visibility_scope == "system":
            existing = fetch_one(conn, """
                SELECT * FROM library_folders
                WHERE COALESCE(parent_folder_id, '') = %s
                  AND folder_name = %s
                  AND visibility_scope = 'system'
                  AND deleted_at IS NULL
            """, (parent_key, name))
        else:
            existing = fetch_one(conn, """
                SELECT * FROM library_folders
                WHERE COALESCE(parent_folder_id, '') = %s
                  AND folder_name = %s
                  AND owner_user_id = %s
                  AND visibility_scope = 'user'
                  AND deleted_at IS NULL
            """, (parent_key, name, effective_owner))
        if existing:
            return dict(existing)
        raise ValueError("FOLDER_CREATE_FAILED")

    return {
        "folder_id": folder_id,
        "folder_name": name,
        "visibility_scope": visibility_scope,
        "owner_user_id": effective_owner,
        "parent_folder_id": parent_folder_id,
        "sort_order": 0,
        "created_at": now,
        "updated_at": now,
        "file_count": 0,
    }


def rename_folder(
    conn,
    *,
    folder_id: str,
    user_id: str,
    is_admin: bool = False,
    new_name: str,
) -> dict[str, Any]:
    if not new_name or not new_name.strip():
        raise ValueError("FOLDER_NAME_REQUIRED")

    folder = _get_folder_or_raise(conn, folder_id=folder_id, user_id=user_id, is_admin=is_admin)
    _check_folder_write_permission(folder, user_id=user_id, is_admin=is_admin)
    now = utc_now_iso()
    execute(conn, """
        UPDATE library_folders SET folder_name = %s, updated_at = %s
        WHERE folder_id = %s
    """, (new_name.strip(), now, folder_id))
    conn.commit()

    folder["folder_name"] = new_name.strip()
    folder["updated_at"] = now
    return folder


def move_folder(
    conn,
    *,
    folder_id: str,
    user_id: str,
    is_admin: bool = False,
    parent_folder_id: Optional[str],
) -> dict[str, Any]:
    """Put a folder under another folder of the same tree, or at the top ("" / None)."""
    folder = _get_folder_or_raise(conn, folder_id=folder_id, user_id=user_id, is_admin=is_admin)
    _check_folder_write_permission(folder, user_id=user_id, is_admin=is_admin)
    target = parent_folder_id or None
    if target:
        parent = _get_folder_or_raise(conn, folder_id=target, user_id=user_id, is_admin=is_admin)
        _check_folder_write_permission(parent, user_id=user_id, is_admin=is_admin)
        same_tree = (parent["visibility_scope"] == folder["visibility_scope"]
                     and (folder["visibility_scope"] == "system" or parent["owner_user_id"] == folder["owner_user_id"]))
        if not same_tree:
            raise ValueError("FOLDER_MOVE_INVALID")
        # Walk up from the target: reaching the folder itself means a cycle.
        cursor, seen = target, set()
        while cursor and cursor not in seen:
            if cursor == folder_id:
                raise ValueError("FOLDER_MOVE_INVALID")
            seen.add(cursor)
            row = fetch_one(conn, "SELECT parent_folder_id FROM library_folders WHERE folder_id = %s", (cursor,))
            cursor = (row or {}).get("parent_folder_id")
    now = utc_now_iso()
    execute(conn, """
        UPDATE library_folders SET parent_folder_id = %s, updated_at = %s
        WHERE folder_id = %s
    """, (target, now, folder_id))
    conn.commit()
    folder["parent_folder_id"] = target
    folder["updated_at"] = now
    return folder


def delete_folder(
    conn,
    *,
    folder_id: str,
    user_id: str,
    is_admin: bool = False,
) -> dict[str, Any]:
    folder = _get_folder_or_raise(conn, folder_id=folder_id, user_id=user_id, is_admin=is_admin)
    _check_folder_write_permission(folder, user_id=user_id, is_admin=is_admin)

    # Only files still in use block deletion: archived ones are not listed, so a
    # folder that looks empty must be deletable. They are detached below.
    file_count_row = fetch_one(conn, """
        SELECT COUNT(1) AS cnt FROM files
        WHERE folder_id = %s AND lifecycle_status = 'active'
    """, (folder_id,))
    if int((file_count_row or {}).get("cnt", 0)) > 0:
        raise ValueError("FOLDER_NOT_EMPTY")

    # Reject if folder has non-deleted child folders
    child_count_row = fetch_one(conn, """
        SELECT COUNT(1) AS cnt FROM library_folders
        WHERE parent_folder_id = %s AND deleted_at IS NULL
    """, (folder_id,))
    if int((child_count_row or {}).get("cnt", 0)) > 0:
        raise ValueError("FOLDER_NOT_EMPTY")

    now = utc_now_iso()
    execute(conn, "UPDATE files SET folder_id = NULL WHERE folder_id = %s", (folder_id,))
    execute(conn, """
        UPDATE library_folders SET deleted_at = %s, updated_at = %s
        WHERE folder_id = %s
    """, (now, now, folder_id))
    conn.commit()

    return {
        "folder_id": folder_id,
        "deleted": True,
        "visibility_scope": folder.get("visibility_scope"),
    }


def _get_folder_or_raise(
    conn,
    *,
    folder_id: str,
    user_id: str,
    is_admin: bool = False,
) -> dict[str, Any]:
    vis_sql, vis_params = _folder_visibility_where(conn, user_id=user_id, is_admin=is_admin, table_alias="library_folders")
    row = fetch_one(conn, f"""
        SELECT * FROM library_folders
        WHERE folder_id = %s AND deleted_at IS NULL AND {vis_sql}
    """, (folder_id, *vis_params))
    if not row:
        raise ValueError("FOLDER_NOT_FOUND")
    return dict(row)


def active_folder_tree_sql(folder_expression):
    # Expression is an owner-supplied SQL identifier, never a user value. UNION
    # terminates even a corrupt cycle. Descendants inherit archive visibility;
    # their independent states and every contained file state stay unchanged.
    return f"""NOT EXISTS (WITH RECURSIVE ancestry AS (
        SELECT folder_id,parent_folder_id,lifecycle_status FROM library_folders WHERE folder_id={folder_expression}
        UNION SELECT p.folder_id,p.parent_folder_id,p.lifecycle_status FROM library_folders p
        JOIN ancestry a ON p.folder_id=a.parent_folder_id)
        SELECT 1 FROM ancestry WHERE lifecycle_status='archived')"""


def set_folder_lifecycle(conn, *, folder_id, user_id, action, is_admin=False):
    import json
    if action not in ('archive','restore'):
        raise ValueError('INVALID_LIFECYCLE_ACTION')
    folder = fetch_one(conn, 'SELECT * FROM library_folders WHERE folder_id=%s AND deleted_at IS NULL FOR UPDATE', (folder_id,))
    if not folder:
        raise ValueError('FOLDER_NOT_FOUND')
    _check_folder_write_permission(folder,user_id=user_id,is_admin=is_admin)
    desired = 'archived' if action == 'archive' else 'active'
    if folder.get('lifecycle_status','active') != desired:
        now = utc_now_iso()
        event = dict(action=action,actor=user_id,at=now,from_status=folder.get('lifecycle_status','active'),to_status=desired)
        execute(conn, """UPDATE library_folders SET lifecycle_status=%s,updated_at=%s,
            lifecycle_history_json=(COALESCE(lifecycle_history_json,'[]')::jsonb || %s::jsonb)::text
            WHERE folder_id=%s""", (desired,now,json.dumps([event]),folder_id))
        conn.commit()
    return dict(fetch_one(conn,'SELECT * FROM library_folders WHERE folder_id=%s',(folder_id,)))
