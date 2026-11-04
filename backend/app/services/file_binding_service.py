"""File-bindings facade — Skill ↔ File binding using file_id semantics.

Translates file_id → doc_id under the hood, reusing skill_kb_bindings.
Enforces:
- Caller can read the file (visibility model)
- File has a kb_document with is_searchable=true (reference) or doc_id exists (sample)
- 409 FILE_NOT_READY_FOR_BINDING when file exists but doc not ready
"""
from __future__ import annotations

from app.core.database import fetch_all, fetch_one
from app.core.private_file_sources import exclude_private_source_channels
from app.services.kb_service import bind_existing_doc, delete_binding
from app.services.library_file_service import _visibility_where

_VALID_KB_BINDING_ROLES = {None, "reference", "sample"}


def _resolve_file_doc(
    conn,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool = False,
    binding_role: str | None = None,
    allow_unready_reference: bool = False,
) -> dict:
    """Resolve file_id to a readable file + its kb_document.

    Returns dict with file + doc columns.
    Raises ValueError with semantic error codes.

    For sample bindings, only requires doc_id to exist (not is_searchable).
    """
    vis_sql, vis_params = _visibility_where(
        conn, user_id=user_id, is_admin=is_admin, table_alias="f"
    )

    row = fetch_one(
        conn,
        f"""
        SELECT f.file_id, f.original_name, f.visibility_scope, f.owner_user_id,
               f.lifecycle_status,
               d.doc_id, d.is_searchable, d.index_status
        FROM files f
        LEFT JOIN kb_documents d ON d.source_file_id = f.file_id
        WHERE f.file_id = %s
          AND f.lifecycle_status = 'active'
          AND {exclude_private_source_channels('f.source_channel')}
          AND {vis_sql}
        """,
        (file_id, *vis_params),
    )

    if not row:
        raise ValueError("FILE_NOT_FOUND")

    if not row.get("doc_id"):
        raise ValueError("FILE_NOT_READY_FOR_BINDING")

    if binding_role == "sample":
        pass  # sample: doc_id exists is enough, no need for is_searchable
    else:
        if not row.get("is_searchable") and not allow_unready_reference:
            raise ValueError("FILE_NOT_READY_FOR_BINDING")

    return dict(row)


def list_file_bindings(
    conn,
    *,
    skill_id: str,
    user_id: str,
    is_admin: bool = False,
) -> list[dict]:
    """List file-bindings for a skill, filtered by caller's file visibility.

    Only returns bindings whose underlying file the caller can read
    (system files visible to all, user files visible to owner, legacy_default
    visible only to admins).
    """
    vis_sql, vis_params = _visibility_where(
        conn, user_id=user_id, is_admin=is_admin, table_alias="f"
    )

    rows = fetch_all(
        conn,
        f"""
        SELECT skb.binding_id, skb.skill_id, skb.doc_id,
               skb.binding_scope, skb.enabled, skb.priority, skb.created_at,
               skb.binding_role,
               d.doc_title, d.source_file_id AS file_id,
               f.original_name AS file_name
        FROM skill_kb_bindings skb
        JOIN kb_documents d ON d.doc_id = skb.doc_id
        LEFT JOIN files f ON f.file_id = d.source_file_id
        WHERE skb.skill_id = %s
          AND (
            -- file-backed bindings: enforce visibility on the file
            (d.source_file_id IS NOT NULL AND f.file_id IS NOT NULL
             AND f.lifecycle_status = 'active'
             AND {exclude_private_source_channels('f.source_channel')}
             AND {vis_sql})
            OR
            -- legacy bindings without a backing file: visible to admins only
            (d.source_file_id IS NULL AND %s)
          )
        ORDER BY skb.priority DESC, skb.created_at DESC
        """,
        (skill_id, *vis_params, is_admin),
    )
    return [dict(r) for r in rows]


def create_file_binding(
    conn,
    *,
    skill_id: str,
    file_id: str,
    user_id: str,
    is_admin: bool = False,
    binding_scope: str = "specific_skill",
    enabled: bool = True,
    priority: int = 0,
    binding_role: str | None = None,
    allow_unready_reference: bool = False,
) -> dict:
    """Bind a file to a skill. Translates file_id → doc_id internally.

    Args:
        binding_role: "reference", "sample", or None (treated as "reference").

    Raises:
        ValueError("FILE_NOT_FOUND") — file not visible to caller
        ValueError("FILE_NOT_READY_FOR_BINDING") — no doc or not searchable
        ValueError("already_bound: ...") — duplicate binding
        ValueError("skill not found") — skill_id invalid
    """
    if binding_role not in _VALID_KB_BINDING_ROLES:
        raise ValueError(f"invalid binding_role: {binding_role}")

    file_doc = _resolve_file_doc(
        conn, file_id=file_id, user_id=user_id, is_admin=is_admin,
        binding_role=binding_role,
        allow_unready_reference=allow_unready_reference,
    )
    doc_id = file_doc["doc_id"]

    result = bind_existing_doc(
        conn,
        skill_id,
        doc_id,
        binding_scope=binding_scope,
        enabled=enabled,
        priority=priority,
        binding_role=binding_role or "reference",
    )

    # Enrich response with file semantics
    result["file_id"] = file_id
    result["file_name"] = file_doc.get("original_name")
    return result


def delete_file_binding(
    conn,
    *,
    skill_id: str,
    binding_id: str,
    user_id: str,
    is_admin: bool = False,
) -> dict:
    """Delete a file-binding after verifying caller can read the bound file.

    Raises:
        ValueError("BINDING_NOT_FOUND") — binding not found for skill
        ValueError("PERMISSION_DENIED") — caller cannot read the bound file
    """
    # Load the binding + its file to check visibility
    row = fetch_one(
        conn,
        """
        SELECT skb.binding_id, d.source_file_id,
               f.visibility_scope, f.owner_user_id, f.lifecycle_status
        FROM skill_kb_bindings skb
        JOIN kb_documents d ON d.doc_id = skb.doc_id
        LEFT JOIN files f ON f.file_id = d.source_file_id
        WHERE skb.binding_id = %s AND skb.skill_id = %s
        """,
        (binding_id, skill_id),
    )
    if not row:
        raise ValueError("BINDING_NOT_FOUND")

    # Check caller can read the underlying file
    source_file_id = row.get("source_file_id")
    if source_file_id:
        scope = row.get("visibility_scope", "user")
        owner = row.get("owner_user_id", "")
        if scope == "system":
            pass  # visible to all
        elif owner in ("default", "legacy_default"):
            if not is_admin:
                raise ValueError("PERMISSION_DENIED")
        elif owner != user_id and not is_admin:
            raise ValueError("PERMISSION_DENIED")
    else:
        # Legacy binding without file — admin only
        if not is_admin:
            raise ValueError("PERMISSION_DENIED")

    return delete_binding(conn, skill_id, binding_id)
