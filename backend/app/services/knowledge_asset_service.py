from __future__ import annotations

import hashlib
import uuid
from typing import Any

from app.core.database import execute, fetch_one, utc_now_iso


DISTILLED_ASSET_DOC_TYPE = "distilled_asset"
ASSET_BINDING_ROLE = "asset"


def _asset_digest(collection_id: str) -> str:
    return hashlib.sha256(str(collection_id).encode("utf-8")).hexdigest()


def _asset_doc_id(collection_id: str) -> str:
    return f"asset-doc-{_asset_digest(collection_id)[:32]}"


def _asset_file_id(collection_id: str) -> str:
    return f"asset-file-{_asset_digest(collection_id)[:32]}"


def register_asset_identity(
    conn: Any,
    *,
    collection_id: str,
    title: str,
    kb_tier: str,
    owner_user_id: str,
) -> str:
    """Create or update the non-searchable KB identity row for a rule collection."""
    collection = fetch_one(
        conn,
        "SELECT collection_id FROM rule_collections WHERE collection_id = %s",
        (collection_id,),
    )
    if not collection:
        raise ValueError("rule collection not found")

    digest = _asset_digest(collection_id)
    file_id = _asset_file_id(collection_id)
    doc_id = _asset_doc_id(collection_id)
    now = utc_now_iso()
    original_name = f"{title or collection_id}.asset.json"

    execute(
        conn,
        """
        INSERT INTO files(
          file_id, original_name, storage_backend, storage_key, storage_status,
          file_sha256, file_size_bytes, uploaded_by, created_at,
          visibility_scope, owner_user_id, source_channel, lifecycle_status
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (file_id) DO UPDATE SET
          original_name = EXCLUDED.original_name,
          storage_backend = EXCLUDED.storage_backend,
          storage_key = EXCLUDED.storage_key,
          storage_status = EXCLUDED.storage_status,
          file_sha256 = EXCLUDED.file_sha256,
          file_size_bytes = EXCLUDED.file_size_bytes,
          visibility_scope = EXCLUDED.visibility_scope,
          owner_user_id = EXCLUDED.owner_user_id,
          source_channel = EXCLUDED.source_channel,
          lifecycle_status = EXCLUDED.lifecycle_status
        """,
        (
            file_id,
            original_name,
            "virtual",
            None,
            "available",
            digest,
            0,
            owner_user_id,
            now,
            "system",
            owner_user_id,
            "distillation",
            "active",
        ),
    )
    execute(
        conn,
        """
        INSERT INTO kb_documents(
          doc_id, doc_title, doc_type, version_label, source_file_id,
          upload_status, parse_status, index_status, created_at,
          visibility_scope, owner_user_id, source_channel, is_searchable, kb_tier
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (doc_id) DO UPDATE SET
          doc_title = EXCLUDED.doc_title,
          doc_type = EXCLUDED.doc_type,
          source_file_id = EXCLUDED.source_file_id,
          upload_status = EXCLUDED.upload_status,
          parse_status = EXCLUDED.parse_status,
          index_status = EXCLUDED.index_status,
          visibility_scope = EXCLUDED.visibility_scope,
          owner_user_id = EXCLUDED.owner_user_id,
          source_channel = EXCLUDED.source_channel,
          is_searchable = EXCLUDED.is_searchable,
          kb_tier = EXCLUDED.kb_tier
        """,
        (
            doc_id,
            title or collection_id,
            DISTILLED_ASSET_DOC_TYPE,
            "asset",
            file_id,
            "success",
            "success",
            "success",
            now,
            "system",
            owner_user_id,
            "distillation",
            False,
            kb_tier,
        ),
    )
    execute(
        conn,
        "UPDATE rule_collections SET asset_doc_id = %s, updated_at = %s WHERE collection_id = %s",
        (doc_id, now, collection_id),
    )
    return doc_id


def bind_asset_to_skill(conn: Any, *, skill_id: str, asset_doc_id: str) -> dict[str, Any]:
    """Bind a distilled asset identity document to a skill."""
    if not fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s", (skill_id,)):
        raise ValueError("skill not found")
    doc = fetch_one(
        conn,
        "SELECT doc_id, doc_type FROM kb_documents WHERE doc_id = %s",
        (asset_doc_id,),
    )
    if not doc:
        raise ValueError("asset doc not found")
    if doc.get("doc_type") != DISTILLED_ASSET_DOC_TYPE:
        raise ValueError("doc is not a distilled asset")

    binding_id = str(uuid.uuid4())
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO skill_kb_bindings(
          binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            binding_id,
            skill_id,
            asset_doc_id,
            "specific_skill",
            True,
            0,
            ASSET_BINDING_ROLE,
            now,
        ),
    )
    return {
        "binding_id": binding_id,
        "skill_id": skill_id,
        "doc_id": asset_doc_id,
        "binding_scope": "specific_skill",
        "enabled": True,
        "priority": 0,
        "binding_role": ASSET_BINDING_ROLE,
        "created_at": now,
    }
