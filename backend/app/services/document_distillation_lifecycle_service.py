from __future__ import annotations

import hashlib
import json
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.services.knowledge_item_service import build_approved_source_grounding_candidates


def _id(prefix: str, *parts: object) -> str:
    value = "|".join(str(part or "") for part in parts)
    return f"{prefix}_{hashlib.sha256(value.encode()).hexdigest()[:32]}"


def _hash(value: object) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def projected_kb_doc_id(version_id: str) -> str:
    return _id("distilled_kb_doc", version_id)


def _set_projected_version_searchable(conn: Any, version_id: str, searchable: bool) -> bool:
    doc_id = projected_kb_doc_id(version_id)
    projection = fetch_one(conn, "SELECT index_status FROM kb_documents WHERE doc_id=%s FOR UPDATE", (doc_id,))
    if not projection:
        return False
    from app.retrieval.pg_fts import get_retrieval_chunks_table

    table_name = get_retrieval_chunks_table()
    if searchable:
        # Derived KB version contract: null-run rows only (D14).
        chunk_count = int((fetch_one(conn, "SELECT COUNT(*) AS n FROM kb_chunks WHERE doc_id=%s AND parse_run_id IS NULL", (doc_id,)) or {}).get("n") or 0)
        retrieval_count = int((fetch_one(conn, f"SELECT COUNT(*) AS n FROM {table_name} WHERE doc_id=%s AND source_scope='kb'", (doc_id,)) or {}).get("n") or 0)
        if projection.get("index_status") != "success" or chunk_count <= 0 or retrieval_count != chunk_count:
            execute(conn, "UPDATE kb_documents SET is_searchable=FALSE,status_updated_at=NOW() WHERE doc_id=%s", (doc_id,))
            execute(conn, f"UPDATE {table_name} SET is_searchable=FALSE,updated_at=NOW() WHERE doc_id=%s AND source_scope='kb'", (doc_id,))
            return False
    execute(conn, "UPDATE kb_documents SET is_searchable=%s,status_updated_at=NOW() WHERE doc_id=%s", (searchable, doc_id))
    execute(
        conn,
        f"UPDATE {table_name} SET is_searchable=%s,lifecycle_status=%s,updated_at=NOW() WHERE doc_id=%s AND source_scope='kb'",
        (searchable, "active" if searchable else "superseded", doc_id),
    )
    return searchable


def set_projected_version_searchable(conn: Any, version_id: str, searchable: bool) -> bool:
    """Synchronize both PG projection gates for an already projected version."""
    existed = bool(fetch_one(conn, "SELECT doc_id FROM kb_documents WHERE doc_id=%s", (projected_kb_doc_id(version_id),)))
    _set_projected_version_searchable(conn, version_id, searchable)
    return existed


def _projection_summary(conn: Any, version: dict[str, Any]) -> dict[str, Any]:
    doc_id = projected_kb_doc_id(str(version["version_id"]))
    row = fetch_one(conn, "SELECT index_status,is_searchable,last_index_error_text FROM kb_documents WHERE doc_id=%s", (doc_id,))
    if not row:
        return {
            "projected_kb_doc_id": doc_id,
            "projection_status": "not_published",
            "projection_searchable": False,
            "retrieval_mode": None,
            "semantic_ready": False,
        }
    vector_health: dict[str, Any] = {
        "retrieval_mode": "lexical_only",
        "semantic_ready": False,
        "expected_vector_count": 0,
        "actual_vector_count": 0,
    }
    if version.get("lifecycle_status") in {"superseded", "archived"}:
        status = "superseded"
    elif row.get("index_status") == "failed":
        status = "failed"
    elif bool(row.get("is_searchable")) and row.get("index_status") == "success":
        status = "searchable"
        from app.retrieval.vector_qdrant import distilled_vector_health

        chunk_count = int(
            (
                fetch_one(
                    conn,
                    "SELECT COUNT(*) AS n FROM kb_chunks WHERE doc_id=%s AND parse_run_id IS NULL",
                    (doc_id,),
                )
                or {}
            ).get("n")
            or 0
        )
        vector_health = distilled_vector_health(doc_id, expected_count=chunk_count)
    else:
        status = "publishing"
    return {
        "projected_kb_doc_id": doc_id,
        "projection_status": status,
        "projection_searchable": bool(row.get("is_searchable")),
        "projection_error": row.get("last_index_error_text"),
        **vector_health,
    }


def create_document(
    conn: Any,
    *,
    title: str,
    owner_user_id: str,
    source_authority: str,
    logical_source_key: str,
    source_document_id: str | None = None,
) -> dict[str, Any]:
    document_id = _id("doc", owner_user_id, source_authority, logical_source_key)
    now = utc_now_iso()
    existing = fetch_one(conn, "SELECT * FROM distilled_documents WHERE document_id=%s", (document_id,))
    if existing:
        if existing["title"] != title:
            raise ValueError("distilled_document_identity_conflict")
        # Back-fill the canonical link for a workbench document created before
        # the convergence. Read paths still never repoint an existing binding;
        # the only exception is the verified-activation reconciliation below.
        if source_document_id and not str(existing.get("source_document_id") or "").strip():
            execute(
                conn,
                "UPDATE distilled_documents SET source_document_id=%s, updated_at=%s WHERE document_id=%s",
                (source_document_id, now, document_id),
            )
            return fetch_one(
                conn, "SELECT * FROM distilled_documents WHERE document_id=%s", (document_id,)
            ) or existing
        return existing
    execute(conn, """INSERT INTO distilled_documents(document_id,title,owner_user_id,source_authority,logical_source_key,source_document_id,status,created_at,updated_at)
      VALUES(%s,%s,%s,%s,%s,%s,'active',%s,%s)""", (document_id, title, owner_user_id, source_authority, logical_source_key, source_document_id, now, now))
    return fetch_one(conn, "SELECT * FROM distilled_documents WHERE document_id=%s", (document_id,)) or {}


def rebind_source_document(
    conn: Any,
    *,
    document_id: str,
    expected_source_document_id: str,
    new_source_document_id: str,
) -> bool:
    """CAS one active workbench binding without committing the caller transaction."""
    if not document_id or not expected_source_document_id or not new_source_document_id:
        raise ValueError("distilled_document_rebind_identity_missing")
    row = fetch_one(
        conn,
        """UPDATE distilled_documents
              SET source_document_id=%s, updated_at=%s
            WHERE document_id=%s
              AND source_document_id=%s
              AND status='active'
        RETURNING document_id""",
        (
            new_source_document_id,
            utc_now_iso(),
            document_id,
            expected_source_document_id,
        ),
    )
    return bool(row)


def _rebind_receipt(
    *,
    status: str,
    new_source: dict[str, Any],
    document_id: str | None = None,
    old_source_document_id: str | None = None,
    old_file_id: str | None = None,
) -> dict[str, Any]:
    return {
        "status": status,
        "document_id": document_id,
        "old_source_document_id": old_source_document_id,
        "new_source_document_id": new_source.get("doc_id"),
        "old_file_id": old_file_id,
        "new_file_id": new_source.get("file_id"),
        "logical_source_key": (
            f"source-file:{new_source.get('file_sha256')}"
            if str(new_source.get("file_sha256") or "")
            else None
        ),
        "source_file_sha256": new_source.get("file_sha256"),
    }


def reconcile_reuploaded_source_document(
    conn: Any,
    *,
    new_source_document_id: str,
) -> dict[str, Any]:
    """Rebind one byte-identical deleted/re-uploaded source, or fail closed.

    This helper is intentionally activation-only. It opens a SAVEPOINT before
    locking the candidate, then rechecks versions while holding the same row
    lock used by ``register_version``. Any optional reconciliation error is
    isolated from the already-verified canonical activation.
    """
    savepoint = "document_knowledge_reconciliation"
    fallback = _rebind_receipt(
        status="error_isolated",
        new_source={"doc_id": new_source_document_id},
    )
    execute(conn, f"SAVEPOINT {savepoint}")
    try:
        receipt = _reconcile_reuploaded_source_document_locked(
            conn,
            new_source_document_id=new_source_document_id,
        )
        if receipt.get("status") == "version_pinned":
            execute(conn, f"ROLLBACK TO SAVEPOINT {savepoint}")
        execute(conn, f"RELEASE SAVEPOINT {savepoint}")
        return receipt
    except Exception:  # noqa: BLE001 - optional repair may never abort activation
        try:
            execute(conn, f"ROLLBACK TO SAVEPOINT {savepoint}")
            execute(conn, f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            pass
        return fallback


def _reconcile_reuploaded_source_document_locked(
    conn: Any,
    *,
    new_source_document_id: str,
) -> dict[str, Any]:
    new_source = fetch_one(
        conn,
        """SELECT kd.doc_id, kd.is_searchable,
                  f.file_id, f.file_sha256, f.owner_user_id,
                  f.visibility_scope, f.source_channel, f.lifecycle_status
             FROM kb_documents kd
             JOIN files f ON f.file_id=kd.source_file_id
            WHERE kd.doc_id=%s""",
        (new_source_document_id,),
    ) or {"doc_id": new_source_document_id}
    base = _rebind_receipt(status="identity_mismatch", new_source=new_source)
    if (
        str(new_source.get("doc_id") or "") != new_source_document_id
        or str(new_source.get("lifecycle_status") or "") != "active"
        or not bool(new_source.get("is_searchable"))
        or not str(new_source.get("file_sha256") or "")
        or not str(new_source.get("owner_user_id") or "")
    ):
        return base

    logical_source_key = f"source-file:{new_source['file_sha256']}"
    candidates = fetch_all(
        conn,
        """SELECT document_id, source_document_id
             FROM distilled_documents
            WHERE owner_user_id=%s
              AND logical_source_key=%s
              AND status='active'
            ORDER BY document_id""",
        (new_source["owner_user_id"], logical_source_key),
    )
    if not candidates:
        return _rebind_receipt(status="no_candidate", new_source=new_source)
    if len(candidates) != 1:
        return _rebind_receipt(status="ambiguous", new_source=new_source)

    candidate = candidates[0]
    document_id = str(candidate.get("document_id") or "")
    old_source_document_id = str(candidate.get("source_document_id") or "")
    candidate_receipt = _rebind_receipt(
        status="identity_mismatch",
        new_source=new_source,
        document_id=document_id or None,
        old_source_document_id=old_source_document_id or None,
    )
    if not document_id or not old_source_document_id:
        return candidate_receipt
    if old_source_document_id == new_source_document_id:
        locked = fetch_one(
            conn,
            """SELECT source_document_id
                 FROM distilled_documents
                WHERE document_id=%s AND status='active'
                FOR UPDATE""",
            (document_id,),
        )
        if str((locked or {}).get("source_document_id") or "") != new_source_document_id:
            status = "cas_lost"
        elif fetch_one(
            conn,
            "SELECT version_id FROM distilled_document_versions WHERE document_id=%s LIMIT 1",
            (document_id,),
        ):
            status = "version_pinned"
        else:
            status = "already_bound"
        return {
            **candidate_receipt,
            "status": status,
            "old_file_id": new_source.get("file_id"),
        }

    old_source = fetch_one(
        conn,
        """SELECT kd.doc_id, f.file_id, f.file_sha256, f.owner_user_id,
                  f.visibility_scope, f.source_channel, f.lifecycle_status
             FROM kb_documents kd
             JOIN files f ON f.file_id=kd.source_file_id
            WHERE kd.doc_id=%s""",
        (old_source_document_id,),
    ) or {}
    candidate_receipt["old_file_id"] = old_source.get("file_id")
    same_identity = all(
        str(old_source.get(key) or "") == str(new_source.get(key) or "")
        for key in ("file_sha256", "owner_user_id", "visibility_scope", "source_channel")
    )
    if (
        str(old_source.get("doc_id") or "") != old_source_document_id
        or str(old_source.get("lifecycle_status") or "") != "deleted"
        or not same_identity
    ):
        return candidate_receipt

    competing_active = fetch_one(
        conn,
        """SELECT kd.doc_id
             FROM kb_documents kd
             JOIN files f ON f.file_id=kd.source_file_id
            WHERE kd.doc_id<>%s
              AND f.file_id<>%s
              AND f.owner_user_id=%s
              AND f.visibility_scope=%s
              AND f.source_channel=%s
              AND f.file_sha256=%s
              AND f.lifecycle_status='active'
            LIMIT 1""",
        (
            new_source_document_id,
            new_source["file_id"],
            new_source["owner_user_id"],
            new_source["visibility_scope"],
            new_source["source_channel"],
            new_source["file_sha256"],
        ),
    )
    if competing_active:
        return {**candidate_receipt, "status": "active_owner_conflict"}

    locked = fetch_one(
        conn,
        """SELECT source_document_id
             FROM distilled_documents
            WHERE document_id=%s AND status='active'
            FOR UPDATE""",
        (document_id,),
    )
    locked_source_id = str((locked or {}).get("source_document_id") or "")
    if locked_source_id == new_source_document_id:
        status = "already_bound"
    elif locked_source_id != old_source_document_id:
        status = "cas_lost"
    elif fetch_one(
        conn,
        "SELECT version_id FROM distilled_document_versions WHERE document_id=%s LIMIT 1",
        (document_id,),
    ):
        status = "version_pinned"
    elif rebind_source_document(
        conn,
        document_id=document_id,
        expected_source_document_id=old_source_document_id,
        new_source_document_id=new_source_document_id,
    ):
        status = "rebound"
    else:
        status = "cas_lost"
    return {**candidate_receipt, "status": status}


def list_documents(conn: Any, *, owner_user_id: str | None = None, current_only: bool = False) -> list[dict[str, Any]]:
    clauses = ["d.status='active'"]
    params: list[Any] = []
    if owner_user_id:
        clauses.append("d.owner_user_id=%s")
        params.append(owner_user_id)
    if current_only:
        clauses.append("v.lifecycle_status='current'")
    rows = fetch_all(conn, f"""SELECT d.*,v.version_id AS current_version_id,v.version_number AS current_version_number,
      v.run_id AS current_run_id,v.collection_id AS current_collection_id,v.source_manifest_id AS current_source_manifest_id
      FROM distilled_documents d LEFT JOIN distilled_document_versions v
        ON v.document_id=d.document_id AND v.lifecycle_status='current'
      WHERE {' AND '.join(clauses)} ORDER BY d.updated_at DESC""", tuple(params))
    if not current_only:
        return rows
    return [row for row in rows if build_approved_source_grounding_candidates(conn, row["current_collection_id"], limit=1)]


def get_document(conn: Any, document_id: str, *, lock: bool = False) -> dict[str, Any]:
    row = fetch_one(conn, f"SELECT * FROM distilled_documents WHERE document_id=%s{' FOR UPDATE' if lock else ''}", (document_id,))
    if not row:
        raise ValueError("distilled_document_not_found")
    return row


def register_version(conn: Any, *, document_id: str, run_id: str, collection_id: str, source_manifest_id: str,
                     source_file_sha256: str, scope_hash: str = "", distillation_config_hash: str = "",
                     parse_run_id: str | None = None, coverage_hash: str | None = None,
                     table_asset_hash: str | None = None,
                     coverage_complete: bool = False, structure_blocker_count: int = 0, unsupported_table_count: int = 0,
                     parent_version_id: str | None = None, created_by: str, operation_id: str | None = None,
                     merge_target_result_refs: list[dict[str, Any]] | None = None,
                     merge_hash: str | None = None) -> dict[str, Any]:
    """Register a staged version.

    ``merge_target_result_refs``/``merge_hash`` are the merge-publish extension:
    they are written inside *this* registration transaction so a merge version
    can never exist without the input refs that explain it. A merge service must
    not reach around version lifecycle to persist them separately.
    """
    get_document(conn, document_id, lock=True)
    collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id=%s FOR UPDATE", (collection_id,))
    if not collection:
        raise ValueError("distilled_version_collection_not_found")
    existing = fetch_one(conn, "SELECT * FROM distilled_document_versions WHERE document_id=%s AND source_manifest_id=%s", (document_id, source_manifest_id))
    if existing:
        expected = (run_id, collection_id, source_file_sha256, scope_hash or None, parse_run_id, coverage_hash,
                    table_asset_hash, distillation_config_hash or None,
                    bool(coverage_complete), int(structure_blocker_count), int(unsupported_table_count))
        actual = (existing["run_id"], existing["collection_id"], existing["source_file_sha256"], existing.get("scope_hash"),
                  existing.get("parse_run_id"), existing.get("coverage_hash"), existing.get("table_asset_hash"),
                  existing.get("distillation_config_hash"), bool(existing.get("coverage_complete")),
                  int(existing.get("structure_blocker_count") or 0), int(existing.get("unsupported_table_count") or 0))
        if actual != expected:
            raise ValueError("distilled_version_identity_conflict")
        return existing
    if fetch_one(conn, "SELECT version_id FROM distilled_document_versions WHERE run_id=%s OR collection_id=%s", (run_id, collection_id)):
        raise ValueError("distilled_version_binding_conflict")
    if parent_version_id:
        parent = fetch_one(conn, "SELECT document_id FROM distilled_document_versions WHERE version_id=%s", (parent_version_id,))
        if not parent or parent["document_id"] != document_id:
            raise ValueError("distilled_version_parent_mismatch")
    number = int((fetch_one(conn, "SELECT COALESCE(MAX(version_number),0)+1 AS n FROM distilled_document_versions WHERE document_id=%s", (document_id,)) or {})["n"])
    version_id = _id("version", document_id, source_manifest_id)
    now = utc_now_iso()
    execute(conn, """INSERT INTO distilled_document_versions(version_id,document_id,version_number,parent_version_id,run_id,collection_id,
      source_manifest_id,source_file_sha256,scope_hash,parse_run_id,coverage_hash,table_asset_hash,distillation_config_hash,collection_content_hash,
      merge_target_result_refs_json,merge_hash,coverage_complete,
      structure_blocker_count,unsupported_table_count,lifecycle_status,created_by,created_at,updated_at)
      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'staged',%s,%s,%s)""",
      (version_id, document_id, number, parent_version_id, run_id, collection_id, source_manifest_id, source_file_sha256,
       scope_hash or None, parse_run_id, coverage_hash, table_asset_hash, distillation_config_hash or None,
       collection.get("content_hash"),
       json.dumps(merge_target_result_refs, ensure_ascii=False, sort_keys=True) if merge_target_result_refs else None,
       merge_hash or None,
       coverage_complete,
       structure_blocker_count, unsupported_table_count, created_by, now, now))
    _event(conn, document_id, None, version_id, "register", created_by, "version registered", operation_id=operation_id)
    return get_version(conn, document_id, version_id)


def list_versions(conn: Any, document_id: str) -> list[dict[str, Any]]:
    get_document(conn, document_id)
    rows = fetch_all(conn, "SELECT * FROM distilled_document_versions WHERE document_id=%s ORDER BY version_number DESC", (document_id,))
    for row in rows:
        row.update(_projection_summary(conn, row))
    return rows


def get_version(conn: Any, document_id: str, version_id: str, *, lock: bool = False) -> dict[str, Any]:
    row = fetch_one(conn, f"SELECT * FROM distilled_document_versions WHERE document_id=%s AND version_id=%s{' FOR UPDATE' if lock else ''}", (document_id, version_id))
    if not row:
        raise ValueError("distilled_version_not_found")
    return row


def mark_in_review(conn: Any, document_id: str, version_id: str, *, actor: str) -> dict[str, Any]:
    row = get_version(conn, document_id, version_id, lock=True)
    if row["lifecycle_status"] != "staged":
        raise ValueError("distilled_version_transition_invalid")
    _validate_binding(conn, row, require_consumable=False)
    now = utc_now_iso()
    execute(conn, "UPDATE distilled_document_versions SET lifecycle_status='in_review',updated_at=%s WHERE version_id=%s", (now, version_id))
    return get_version(conn, document_id, version_id)


def activate_version(conn: Any, document_id: str, version_id: str, *, actor: str, reason: str,
                     expected_current_version_id: str | None = None, action: str = "activate") -> dict[str, Any]:
    get_document(conn, document_id, lock=True)
    target = get_version(conn, document_id, version_id, lock=True)
    if target["lifecycle_status"] not in {"in_review", "superseded"}:
        raise ValueError("distilled_version_transition_invalid")
    _validate_binding(conn, target, require_consumable=True)
    current = fetch_one(conn, "SELECT * FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current' FOR UPDATE", (document_id,))
    current_id = current and current["version_id"]
    if expected_current_version_id is not None and current_id != expected_current_version_id:
        raise ValueError("distilled_version_expected_current_mismatch")
    now = utc_now_iso()
    before = _hash({"current": current_id, "target": target["lifecycle_status"]})
    if current and current_id != version_id:
        execute(conn, "UPDATE distilled_document_versions SET lifecycle_status='superseded',superseded_at=%s,updated_at=%s WHERE version_id=%s", (now, now, current_id))
        _set_projected_version_searchable(conn, str(current_id), False)
        _event(conn, document_id, current_id, version_id, "supersede", actor, reason)
    execute(conn, "UPDATE distilled_document_versions SET lifecycle_status='current',activated_at=%s,superseded_at=NULL,updated_at=%s WHERE version_id=%s", (now, now, version_id))
    _set_projected_version_searchable(conn, version_id, True)
    _event(conn, document_id, current_id, version_id, action, actor, reason, before, _hash({"current": version_id}))
    return get_version(conn, document_id, version_id)


def archive_version(conn: Any, document_id: str, version_id: str, *, actor: str, reason: str) -> dict[str, Any]:
    row = get_version(conn, document_id, version_id, lock=True)
    if row["lifecycle_status"] == "current":
        raise ValueError("distilled_version_current_archive_forbidden")
    now = utc_now_iso()
    execute(conn, "UPDATE distilled_document_versions SET lifecycle_status='archived',updated_at=%s WHERE version_id=%s", (now, version_id))
    _set_projected_version_searchable(conn, version_id, False)
    _event(conn, document_id, version_id, None, "archive", actor, reason)
    return get_version(conn, document_id, version_id)


def current_version(conn: Any, document_id: str, *, require_consumable: bool = True) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current'", (document_id,))
    if not row:
        raise ValueError("distilled_document_current_version_not_found")
    _validate_binding(conn, row, require_consumable=require_consumable)
    return row


def _source_parse_context(conn: Any, parse_row: dict[str, Any]) -> dict[str, Any]:
    from app.retrieval.pg_fts import get_retrieval_chunks_table

    table_name = get_retrieval_chunks_table()
    source_run_id = str(parse_row.get("distillation_run_id") or "")
    legacy_chunk_count = int(
        (
            fetch_one(
                conn,
                f"""SELECT COUNT(*) AS n FROM {table_name}
                    WHERE run_id=%s AND source_scope='document_source'
                      AND is_searchable IS TRUE""",
                (source_run_id,),
            )
            or {}
        ).get("n")
        or 0
    )
    # D10/D13: once the file has a canonical parse run the source text lives in
    # the KB projection under `source_document_id`, and that document's *active*
    # pointer — not this parse run — decides what an ordinary question may read.
    # A parse run that is not the active one must not be served as source text.
    parse_run_id = str(parse_row.get("parse_run_id") or "")
    source_document_id = str(parse_row.get("source_document_id") or "")
    canonical_active_parse_run_id = ""
    canonical_active_retrieval_projection_id = ""
    canonical_index_status = ""
    canonical_searchable = False
    canonical_chunk_count = 0
    if source_document_id:
        doc_row = fetch_one(
            conn,
            """SELECT active_parse_run_id,active_retrieval_projection_id,
                      index_status,is_searchable
               FROM kb_documents WHERE doc_id=%s""",
            (source_document_id,),
        )
        canonical_active_parse_run_id = str((doc_row or {}).get("active_parse_run_id") or "")
        canonical_active_retrieval_projection_id = str(
            (doc_row or {}).get("active_retrieval_projection_id") or ""
        )
        canonical_index_status = str((doc_row or {}).get("index_status") or "")
        canonical_searchable = bool((doc_row or {}).get("is_searchable"))
        canonical_chunk_count = int(
            (
                fetch_one(
                    conn,
                    f"""SELECT COUNT(*) AS n FROM {table_name}
                        WHERE source_scope='kb' AND doc_id=%s AND run_id=%s
                          AND projection_id=%s
                          AND is_searchable IS TRUE
                          AND lifecycle_status='active'""",
                    (
                        source_document_id,
                        parse_run_id,
                        canonical_active_retrieval_projection_id,
                    ),
                )
                or {}
            ).get("n")
            or 0
        )
    canonical_ready = bool(
        source_document_id
        and canonical_active_parse_run_id
        and canonical_active_parse_run_id == parse_run_id
        and canonical_active_retrieval_projection_id
        and canonical_index_status == "success"
        and canonical_searchable
        and canonical_chunk_count > 0
    )
    source_kind = "canonical" if source_document_id else "legacy"
    source_chunk_count = canonical_chunk_count if source_document_id else legacy_chunk_count
    return {
        "document_id": str(parse_row.get("document_id") or ""),
        "source_kind": source_kind,
        "source_scope": "kb" if source_document_id else "document_source",
        "source_run_id": source_run_id or None,
        "parse_run_id": parse_run_id,
        "source_document_id": source_document_id or None,
        "canonical_active_parse_run_id": canonical_active_parse_run_id or None,
        "canonical_active_retrieval_projection_id": (
            canonical_active_retrieval_projection_id or None
        ),
        "retrieval_projection_id": canonical_active_retrieval_projection_id or None,
        "canonical_source_ready": canonical_ready,
        "canonical_index_status": canonical_index_status or None,
        "canonical_searchable": canonical_searchable,
        "document_ir_hash": str(parse_row.get("document_ir_hash") or ""),
        "source_file_id": str(parse_row.get("source_file_id") or ""),
        "source_file_sha256": str(parse_row.get("source_file_sha256") or ""),
        "parse_status": str(parse_row.get("parse_status") or ""),
        "source_index_status": "ready" if source_chunk_count > 0 and (not source_document_id or canonical_ready) else "failed",
        "source_chunk_count": source_chunk_count,
    }


def resolve_current_source_run(conn: Any, document_id: str, *, lock: bool = False) -> dict[str, Any]:
    """Resolve the newest successful parse identity for a document.

    The parse table is the identity/order authority.  Filesystem mtimes and
    derivation run mtimes are deliberately excluded.
    """
    document = get_document(conn, document_id, lock=lock)
    source_document_id = str(document.get("source_document_id") or "").strip()
    if source_document_id:
        # A linked canonical document is authoritative. Resolve the exact active
        # parse pointer; never fall back to a legacy workbench run, which would
        # make the UI appear ready while reading a different source.
        parse_row = fetch_one(
            conn,
            """SELECT p.*
               FROM document_parse_runs p
               JOIN files f ON f.file_id=p.source_file_id
               JOIN kb_documents k ON k.doc_id=p.source_document_id
              WHERE p.source_document_id=%s
                AND p.parse_run_id=k.active_parse_run_id
                AND p.parse_status='success'
                AND NULLIF(BTRIM(p.document_ir_hash),'') IS NOT NULL
                AND f.file_sha256=p.source_file_sha256
              FOR UPDATE""" if lock else """SELECT p.*
               FROM document_parse_runs p
               JOIN files f ON f.file_id=p.source_file_id
               JOIN kb_documents k ON k.doc_id=p.source_document_id
              WHERE p.source_document_id=%s
                AND p.parse_run_id=k.active_parse_run_id
                AND p.parse_status='success'
                AND NULLIF(BTRIM(p.document_ir_hash),'') IS NOT NULL
                AND f.file_sha256=p.source_file_sha256""",
            (source_document_id,),
        )
    else:
        parse_row = fetch_one(
            conn,
            """SELECT p.*
               FROM document_parse_runs p
               JOIN files f ON f.file_id=p.source_file_id
              WHERE p.document_id=%s
                AND p.parse_status='success'
                AND NULLIF(BTRIM(p.document_ir_hash),'') IS NOT NULL
                AND f.file_sha256=p.source_file_sha256
              ORDER BY p.created_at DESC,p.parse_run_id DESC
              LIMIT 1""",
            (document_id,),
        )
    if not parse_row:
        raise ValueError("source_run_not_ready")
    context = _source_parse_context(conn, parse_row)
    from app.services.document_ocr_quality import EXCLUDED_PAGES, unreliable_pages

    if excluded := unreliable_pages(loads_json(parse_row.get("ocr_quality_json"), None)):
        context[EXCLUDED_PAGES] = excluded
    # `document_parse_runs.document_id` is empty for canonical ingest rows. The
    # workbench document remains the public owner of this source projection, so
    # every resolver result must carry that caller-scoped identity.
    context["document_id"] = document_id
    return context


def _source_for_version(conn: Any, version: dict[str, Any]) -> dict[str, Any]:
    parse_run_id = str(version.get("parse_run_id") or "")
    if not parse_run_id:
        raise ValueError("source_run_not_ready")
    row = fetch_one(
        conn,
        """SELECT p.* FROM document_parse_runs p
           JOIN files f ON f.file_id=p.source_file_id
           JOIN distilled_documents d ON d.document_id=%s
          WHERE p.parse_run_id=%s
            AND (p.document_id=%s OR p.source_document_id=d.source_document_id)
            AND p.parse_status='success'
            AND f.file_sha256=p.source_file_sha256""",
        (version["document_id"], parse_run_id, version["document_id"]),
    )
    if not row:
        raise ValueError("source_run_not_ready")
    context = _source_parse_context(conn, row)
    context["document_id"] = str(version["document_id"])
    return context


def resolve_chat_context(conn: Any, document_id: str, *, lock: bool = False) -> dict[str, Any]:
    doc = get_document(conn, document_id, lock=lock)
    version = fetch_one(
        conn,
        "SELECT * FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current'",
        (document_id,),
    )
    if not version:
        source = resolve_current_source_run(conn, document_id, lock=False)
        if not _source_context_is_answerable(source):
            raise ValueError("document_source_index_unavailable")
        return {
            "context_type": "document_source_qa",
            "document_id": document_id,
            "document_title": doc["title"],
            "source_title": doc["title"],
            "retrieval_mode": "document_source",
            **source,
        }
    _validate_binding(conn, version, require_consumable=True)
    context = {"context_type": "distilled_document_validation", "document_id": document_id, "document_title": doc["title"], "source_title": doc["title"], "version_id": version["version_id"],
            "version_number": version["version_number"], "run_id": version["run_id"], "collection_id": version["collection_id"],
            "source_manifest_id": version["source_manifest_id"], "scope_hash": version.get("scope_hash"),
            "collection_content_hash": version.get("collection_content_hash"),
            "retrieval_mode": "explicit_document_lexical_v1"}
    if version.get("parse_run_id"):
        source = _source_for_version(conn, version)
        context.update(source)
        kb_doc_id = projected_kb_doc_id(str(version["version_id"]))
        projection = fetch_one(
            conn,
            """SELECT doc_id FROM kb_documents
               WHERE doc_id=%s AND source_channel='distillation'
                 AND index_status='success' AND is_searchable IS TRUE""",
            (kb_doc_id,),
        )
        if not projection:
            raise ValueError("distilled_document_projection_unavailable")
        context["kb_doc_id"] = kb_doc_id
        context["retrieval_mode"] = "explicit_document_exact_kb_v2"
    return context


def _source_context_is_answerable(source: dict[str, Any]) -> bool:
    if bool(source.get("canonical_source_ready")):
        return True
    return int(source.get("source_chunk_count") or 0) > 0


def get_current_derived_document(conn: Any, document_id: str) -> dict[str, Any]:
    document = get_document(conn, document_id)
    version = fetch_one(
        conn,
        """SELECT * FROM distilled_document_versions
           WHERE document_id=%s AND lifecycle_status='current'""",
        (document_id,),
    )
    if not version:
        return {
            "document_id": document_id,
            "document_title": document.get("title"),
            "current_version": None,
            "objective": None,
            "source": None,
            "sections": [],
            "item_count": 0,
        }
    collection = fetch_one(
        conn,
        """SELECT source_summary_json FROM knowledge_item_collections
           WHERE collection_id=%s""",
        (version["collection_id"],),
    )
    if not collection:
        raise ValueError("distilled_version_collection_not_found")
    source_summary = (
        json.loads(collection.get("source_summary_json") or "{}")
        if not isinstance(collection.get("source_summary_json"), dict)
        else dict(collection["source_summary_json"])
    )
    parse_row = fetch_one(
        conn,
        """SELECT parse_run_id,distillation_run_id,source_document_id,document_ir_hash,
                  source_file_id,source_file_sha256
           FROM document_parse_runs WHERE parse_run_id=%s""",
        (version.get("parse_run_id"),),
    )
    if not parse_row:
        raise ValueError("document_source_parse_missing")
    rows = fetch_all(
        conn,
        """SELECT item_id,item_type,claim_text,source_refs_json,
                  review_decision_json
           FROM knowledge_items
           WHERE collection_id=%s AND review_status='approved' AND stale IS FALSE
           ORDER BY item_id""",
        (version["collection_id"],),
    )
    sections_by_label: dict[str, dict[str, Any]] = {}
    for row in rows:
        refs = (
            json.loads(row.get("source_refs_json") or "[]")
            if not isinstance(row.get("source_refs_json"), list)
            else list(row["source_refs_json"])
        )
        decision = (
            json.loads(row.get("review_decision_json") or "{}")
            if not isinstance(row.get("review_decision_json"), dict)
            else dict(row["review_decision_json"])
        )
        section_label = next(
            (
                str(ref.get("section") or "").strip()
                for ref in refs
                if isinstance(ref, dict) and str(ref.get("section") or "").strip()
            ),
            "未分组",
        )
        pages = sorted(
            {
                int(ref["page_no"])
                for ref in refs
                if isinstance(ref, dict) and ref.get("page_no") is not None
            }
        )
        evidence = [
            {
                "page_no": ref.get("page_no"),
                "quote_text": str(ref.get("quote_text") or ""),
                "quote_hash": str(ref.get("quote_hash") or ""),
                "paragraph_id": str(ref.get("paragraph_id") or ""),
                "source_chunk_id": str(ref.get("source_chunk_id") or ""),
                "document_block_id": str(ref.get("document_block_id") or ""),
                "table_id": str(ref.get("table_id") or "") or None,
                "row_id": str(ref.get("row_id") or "") or None,
                "cell_ids": list(ref.get("cell_ids") or []),
                "cell_header_paths": (
                    dict(ref.get("cell_header_paths") or {})
                    if isinstance(ref.get("cell_header_paths"), dict)
                    else {}
                ),
            }
            for ref in refs
            if isinstance(ref, dict)
        ]
        item = {
            "item_id": str(row["item_id"]),
            "item_type": str(row.get("item_type") or "other"),
            "original_statement_text": str(
                decision.get("original_statement_text")
                or row.get("claim_text")
                or ""
            ),
            "statement_text": str(row.get("claim_text") or ""),
            "review_action": str(decision.get("action") or "accept"),
            "was_edited": bool(
                str(decision.get("revised_statement_text") or "").strip()
            ),
            "page_numbers": pages,
            "evidence": evidence,
        }
        section = sections_by_label.setdefault(
            section_label,
            {"section": section_label, "page_numbers": set(), "items": []},
        )
        section["page_numbers"].update(pages)
        section["items"].append(item)
    sections = sorted(
        (
            {
                **section,
                "page_numbers": sorted(section["page_numbers"]),
                "items": sorted(
                    section["items"],
                    key=lambda item: (
                        item["page_numbers"][0]
                        if item["page_numbers"]
                        else 10**9,
                        item["item_id"],
                    ),
                ),
            }
            for section in sections_by_label.values()
        ),
        key=lambda section: (
            section["page_numbers"][0] if section["page_numbers"] else 10**9,
            section["section"],
        ),
    )
    return {
        "document_id": document_id,
        "document_title": document.get("title"),
        "current_version": {
            "version_id": version["version_id"],
            "version_number": version["version_number"],
            "collection_id": version["collection_id"],
            "published_at": version.get("activated_at") or version.get("updated_at"),
        },
        "objective": {
            "text": str(source_summary.get("objective_text") or ""),
            "hash": str(source_summary.get("objective_hash") or ""),
        },
        "source": {
            "source_run_id": str(
                source_summary.get("source_run_id")
                or parse_row.get("distillation_run_id")
                or ""
            ),
            "source_document_id": str(
                source_summary.get("source_document_id")
                or parse_row.get("source_document_id")
                or ""
            ) or None,
            "parse_run_id": str(parse_row.get("parse_run_id") or ""),
            "document_ir_hash": str(parse_row.get("document_ir_hash") or ""),
            "source_file_id": str(parse_row.get("source_file_id") or ""),
            "source_file_sha256": str(
                parse_row.get("source_file_sha256") or ""
            ),
        },
        "sections": sections,
        "item_count": len(rows),
    }


def validate_pinned_source_context(conn: Any, context: dict[str, Any]) -> dict[str, Any]:
    if context.get("context_type") != "document_source_qa":
        raise ValueError("document_source_context_invalid")
    document_id = str(context.get("document_id") or "")
    source_document_id = str(context.get("source_document_id") or "").strip()
    source_owner_type = str(context.get("source_owner_type") or "").strip()
    if source_owner_type not in {"", "library_document"}:
        raise ValueError("document_source_context_invalid")
    if source_owner_type == "library_document":
        library_file_id = str(context.get("library_file_id") or "").strip()
        pinned_projection_id = str(context.get("retrieval_projection_id") or "").strip()
        if (
            not document_id
            or document_id != source_document_id
            or not library_file_id
            or library_file_id != str(context.get("source_file_id") or "").strip()
            or not pinned_projection_id
        ):
            raise ValueError("document_source_context_invalid")
        parse_row = fetch_one(
            conn,
            """SELECT p.* FROM document_parse_runs p
               JOIN files f ON f.file_id=p.source_file_id
               JOIN kb_documents k ON k.doc_id=p.source_document_id
               JOIN document_retrieval_projections rp
                 ON rp.projection_id=k.active_retrieval_projection_id
                AND rp.source_document_id=k.doc_id
                AND rp.parse_run_id=k.active_parse_run_id
              WHERE p.parse_run_id=%s AND p.source_document_id=%s
                AND k.active_parse_run_id=p.parse_run_id
                AND k.active_retrieval_projection_id=%s
                AND rp.status='active'
                AND k.index_status='success' AND k.is_searchable IS TRUE
                AND p.parse_status='success'
                AND f.file_id=%s AND f.file_sha256=%s
                AND f.lifecycle_status='active'""",
            (
                str(context.get("parse_run_id") or ""),
                source_document_id,
                pinned_projection_id,
                str(context.get("source_file_id") or ""),
                str(context.get("source_file_sha256") or ""),
            ),
        )
    else:
        document = get_document(conn, document_id)
        if source_document_id and source_document_id != str(document.get("source_document_id") or ""):
            raise ValueError("document_source_context_mismatch")
        if source_document_id:
            parse_row = fetch_one(
                conn,
                """SELECT p.* FROM document_parse_runs p
                   JOIN files f ON f.file_id=p.source_file_id
                   JOIN kb_documents k ON k.doc_id=p.source_document_id
                  WHERE p.parse_run_id=%s AND p.source_document_id=%s
                    AND k.active_parse_run_id=p.parse_run_id
                    AND p.parse_status='success'
                    AND f.file_id=%s AND f.file_sha256=%s""",
                (
                    str(context.get("parse_run_id") or ""),
                    source_document_id,
                    str(context.get("source_file_id") or ""),
                    str(context.get("source_file_sha256") or ""),
                ),
            )
        else:
            parse_row = fetch_one(
                conn,
                """SELECT p.* FROM document_parse_runs p
                   JOIN files f ON f.file_id=p.source_file_id
                  WHERE p.parse_run_id=%s AND p.distillation_run_id=%s
                    AND p.document_id=%s AND p.parse_status='success'
                    AND f.file_id=%s AND f.file_sha256=%s""",
                (
                    str(context.get("parse_run_id") or ""),
                    str(context.get("source_run_id") or ""),
                    document_id,
                    str(context.get("source_file_id") or ""),
                    str(context.get("source_file_sha256") or ""),
                ),
            )
    if not parse_row:
        raise ValueError("document_source_context_mismatch")
    if str(parse_row.get("document_ir_hash") or "") != str(context.get("document_ir_hash") or ""):
        raise ValueError("document_source_context_mismatch")
    resolved = _source_parse_context(conn, parse_row)
    resolved["document_id"] = document_id
    if source_owner_type == "library_document":
        resolved["source_owner_type"] = source_owner_type
        resolved["library_file_id"] = str(context.get("library_file_id") or "")
    pinned_projection_id = str(context.get("retrieval_projection_id") or "").strip()
    if pinned_projection_id and pinned_projection_id != str(
        resolved.get("retrieval_projection_id") or ""
    ):
        raise ValueError("document_source_context_mismatch")
    if not _source_context_is_answerable(resolved):
        raise ValueError("document_source_index_unavailable")
    return resolved


DOCUMENT_SET_ENTRY_TYPES = {"distilled_document_validation", "document_source_qa"}
# Keys that only a validated distilled version may own. `source_document_id` is
# deliberately absent: it names the canonical *raw* source document, not an
# approved owner, so a source-only entry is allowed to carry it.
DISTILLED_OWNER_KEYS = (
    "version_id",
    "version_number",
    "run_id",
    "collection_id",
    "source_manifest_id",
    "scope_hash",
    "collection_content_hash",
    "kb_doc_id",
)
VERSION_IDENTITY_KEYS = (
    "document_id",
    "version_id",
    "run_id",
    "collection_id",
    "source_manifest_id",
    "collection_content_hash",
)
SOURCE_IDENTITY_KEYS = (
    "document_id",
    "source_document_id",
    "source_run_id",
    "parse_run_id",
    "document_ir_hash",
    "source_file_id",
    "source_file_sha256",
)
VERSION_PARSE_RUN_KEYS = (
    "source_run_id",
    "parse_run_id",
    "document_ir_hash",
    "source_file_id",
    "source_file_sha256",
    "kb_doc_id",
)


def _entry_value(entry: dict[str, Any], key: str) -> str:
    return str(entry.get(key) or "").strip()


def _has_complete_version_identity(entry: dict[str, Any]) -> bool:
    if any(not _entry_value(entry, key) for key in VERSION_IDENTITY_KEYS):
        return False
    present = [key for key in VERSION_PARSE_RUN_KEYS if _entry_value(entry, key)]
    if present and len(present) != len(VERSION_PARSE_RUN_KEYS):
        return False
    return True


def _has_complete_source_identity(entry: dict[str, Any]) -> bool:
    common = (
        "document_id",
        "parse_run_id",
        "document_ir_hash",
        "source_file_id",
        "source_file_sha256",
    )
    return all(_entry_value(entry, key) for key in common) and bool(
        _entry_value(entry, "source_run_id")
        or _entry_value(entry, "source_document_id")
    )


def _has_no_distilled_owner_key(entry: dict[str, Any]) -> bool:
    return not any(_entry_value(entry, key) for key in DISTILLED_OWNER_KEYS)


def document_set_entry_type(entry: dict[str, Any]) -> str:
    """Resolve one set entry to exactly one validated shape, or fail closed."""

    if not isinstance(entry, dict):
        raise ValueError("document_set_context_invalid")
    declared = str(entry.get("context_type") or "").strip()
    # A library-owned canonical context uses ``document_id`` as its KB identity,
    # not as a distilled-document identity.  Multi-document/legacy upgrade
    # paths still assume distilled ownership, so this additive single-document
    # context must never enter them implicitly.
    if _entry_value(entry, "source_owner_type") == "library_document":
        raise ValueError("document_set_context_invalid")
    if declared and declared not in DOCUMENT_SET_ENTRY_TYPES:
        raise ValueError("document_set_context_invalid")
    if declared == "distilled_document_validation":
        if not _has_complete_version_identity(entry):
            raise ValueError("document_set_context_invalid")
        return declared
    if declared == "document_source_qa":
        if _entry_value(entry, "version_id") or not _has_no_distilled_owner_key(entry):
            raise ValueError("document_set_context_invalid")
        if not _has_complete_source_identity(entry):
            raise ValueError("document_set_context_invalid")
        return declared
    # Legacy entry with no inner type: infer only when exactly one shape is
    # complete. There is no fallback from a failed distilled validation to
    # source validation.
    if _entry_value(entry, "version_id"):
        if not _has_complete_version_identity(entry):
            raise ValueError("document_set_context_invalid")
        return "distilled_document_validation"
    if _has_complete_source_identity(entry) and _has_no_distilled_owner_key(entry):
        return "document_source_qa"
    raise ValueError("document_set_context_invalid")


def resolve_document_set_chat_context(
    conn: Any,
    document_ids: list[str],
    *,
    user_id: str,
    is_admin: bool = False,
) -> dict[str, Any]:
    normalized = [str(value or "").strip() for value in document_ids]
    if not 1 <= len(normalized) <= 5 or any(not value for value in normalized):
        raise ValueError("distilled_document_set_size_invalid")
    if len(set(normalized)) != len(normalized):
        raise ValueError("distilled_document_set_duplicate")
    documents: list[dict[str, Any]] = []
    for document_id in normalized:
        # Keep the inner context_type: a source-only document and a validated
        # distilled version need different pinned-identity validation.
        documents.append(dict(resolve_chat_context(conn, document_id)))
    if not is_admin:
        from app.services.library_access_service import resolve_readable_doc_ids

        readable = set(
            str(value)
            for value in resolve_readable_doc_ids(conn, user_id=str(user_id), is_admin=False)
        )
        denied: list[str] = []
        for entry in documents:
            evidence_doc_id = str(
                entry.get("kb_doc_id") or entry.get("source_document_id") or ""
            ).strip()
            if not evidence_doc_id or evidence_doc_id not in readable:
                denied.append(str(entry.get("document_id") or ""))
        if denied:
            raise ValueError("document_set_not_readable")
    return {
        "context_type": "distilled_document_set_qa",
        "documents": documents,
        "document_count": len(documents),
        "retrieval_mode": "explicit_document_set_lexical_v1",
    }


def validate_pinned_context(conn: Any, context: dict[str, Any]) -> dict[str, Any]:
    version = get_version(conn, str(context.get("document_id") or ""), str(context.get("version_id") or ""))
    if version["lifecycle_status"] != "current":
        raise ValueError("document_version_superseded")
    for key in ("run_id", "collection_id", "source_manifest_id"):
        if str(context.get(key) or "") != str(version.get(key) or ""):
            raise ValueError("document_context_version_mismatch")
    context_hash = str(context.get("collection_content_hash") or "")
    version_hash = str(version.get("collection_content_hash") or "")
    if not context_hash or not version_hash or context_hash != version_hash:
        raise ValueError("document_context_content_hash_mismatch")
    if version.get("parse_run_id"):
        source = _source_for_version(conn, version)
        for key in (
            "source_run_id",
            "parse_run_id",
            "document_ir_hash",
            "source_file_id",
            "source_file_sha256",
        ):
            if str(context.get(key) or "") != str(source.get(key) or ""):
                raise ValueError("document_source_context_mismatch")
        expected_kb_doc_id = projected_kb_doc_id(str(version["version_id"]))
        if str(context.get("kb_doc_id") or "") != expected_kb_doc_id:
            raise ValueError("document_context_kb_doc_mismatch")
        projection = fetch_one(
            conn,
            """SELECT doc_id FROM kb_documents
               WHERE doc_id=%s AND source_channel='distillation'
                 AND index_status='success' AND is_searchable IS TRUE""",
            (expected_kb_doc_id,),
        )
        if not projection:
            raise ValueError("document_context_projection_unavailable")
    _validate_binding(conn, version, require_consumable=True)
    return version


def upgrade_legacy_pinned_context(conn: Any, context: dict[str, Any]) -> dict[str, Any]:
    """Fill projection-era pins for an otherwise exact legacy chat context.

    Older sessions predate ``collection_content_hash`` and ``kb_doc_id``.  The
    strict validator must continue rejecting missing or changed hashes, so the
    compatibility step is deliberately separate and only runs when every
    immutable version identity already matches the current pinned version.
    """
    if str(context.get("collection_content_hash") or "") and str(context.get("source_run_id") or ""):
        return context
    document_id = str(context.get("document_id") or "").strip()
    if not document_id:
        return context
    fresh = resolve_chat_context(conn, document_id)
    identity_keys = ("document_id", "version_id", "run_id", "collection_id", "source_manifest_id")
    if any(str(context.get(key) or "") != str(fresh.get(key) or "") for key in identity_keys):
        return context
    upgraded = dict(context)
    for key in (
        "collection_content_hash",
        "kb_doc_id",
        "scope_hash",
        "retrieval_mode",
        "source_run_id",
        "parse_run_id",
        "document_ir_hash",
        "source_file_id",
        "source_file_sha256",
    ):
        if key in fresh and not upgraded.get(key):
            upgraded[key] = fresh[key]
    return upgraded


def _upgrade_legacy_document_set_entry(conn: Any, entry: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(entry, dict):
        return entry
    if str(entry.get("context_type") or "").strip():
        return entry
    document_id = str(entry.get("document_id") or "").strip()
    if not document_id:
        return entry
    # A pre-typing entry may also predate the projection-era pins; upgrade
    # those first so shape inference sees the complete identity.
    upgraded = (
        entry
        if str(entry.get("version_id") or "").strip() == ""
        else upgrade_legacy_pinned_context(conn, entry)
    )
    try:
        entry_type = document_set_entry_type(upgraded)
    except ValueError:
        return entry
    upgraded = dict(upgraded)
    upgraded["context_type"] = entry_type
    if entry_type == "document_source_qa":
        try:
            fresh = resolve_chat_context(conn, document_id)
        except ValueError:
            return upgraded
        if str(fresh.get("context_type") or "") != "document_source_qa":
            return upgraded
        for key in SOURCE_IDENTITY_KEYS + (
            "source_document_id",
            "retrieval_mode",
            "document_title",
            "source_title",
        ):
            if key in fresh and not upgraded.get(key):
                upgraded[key] = fresh[key]
    return upgraded


def upgrade_legacy_document_set_context(conn: Any, context: dict[str, Any]) -> dict[str, Any]:
    documents = context.get("documents")
    if context.get("context_type") != "distilled_document_set_qa" or not isinstance(documents, list):
        return context
    upgraded_documents: list[Any] = []
    for value in documents:
        if not isinstance(value, dict):
            upgraded_documents.append(value)
            continue
        if str(value.get("context_type") or "").strip():
            upgraded_documents.append(
                upgrade_legacy_pinned_context(conn, value)
                if value.get("context_type") == "distilled_document_validation"
                else value
            )
            continue
        upgraded_documents.append(_upgrade_legacy_document_set_entry(conn, value))
    if upgraded_documents == documents:
        return context
    upgraded = dict(context)
    upgraded["documents"] = upgraded_documents
    return upgraded


def validate_document_set_context(conn: Any, context: dict[str, Any]) -> list[dict[str, Any]]:
    documents = context.get("documents")
    if context.get("context_type") != "distilled_document_set_qa" or not isinstance(documents, list):
        raise ValueError("document_set_context_invalid")
    if not 1 <= len(documents) <= 5 or any(not isinstance(value, dict) for value in documents):
        raise ValueError("document_set_context_invalid")
    document_ids = [str(value.get("document_id") or "") for value in documents]
    if any(not value for value in document_ids) or len(set(document_ids)) != len(document_ids):
        raise ValueError("document_set_context_invalid")
    # The set is validated as one unit: every entry must pass its own pinned
    # contract before any of them is usable.
    validated: list[dict[str, Any]] = []
    for entry in documents:
        entry_type = document_set_entry_type(entry)
        if entry_type == "document_source_qa":
            validated.append(
                validate_pinned_source_context(
                    conn, {**entry, "context_type": "document_source_qa"}
                )
            )
        else:
            validated.append(validate_pinned_context(conn, entry))
    return validated


def list_events(conn: Any, document_id: str) -> list[dict[str, Any]]:
    get_document(conn, document_id)
    return fetch_all(conn, "SELECT * FROM distilled_document_version_events WHERE document_id=%s ORDER BY created_at,event_id", (document_id,))


def compare_versions(conn: Any, document_id: str, left_id: str, right_id: str) -> dict[str, Any]:
    left, right = get_version(conn, document_id, left_id), get_version(conn, document_id, right_id)
    rows = fetch_all(conn, "SELECT collection_id,stable_item_key,item_hash,source_refs_hash FROM knowledge_items WHERE collection_id IN (%s,%s)", (left["collection_id"], right["collection_id"]))
    groups = {left["collection_id"]: {}, right["collection_id"]: {}}
    for row in rows:
        groups[row["collection_id"]][row.get("stable_item_key") or row["item_hash"]] = row
    lk, rk = set(groups[left["collection_id"]]), set(groups[right["collection_id"]])
    changed = [key for key in lk & rk if (groups[left["collection_id"]][key]["item_hash"], groups[left["collection_id"]][key]["source_refs_hash"]) != (groups[right["collection_id"]][key]["item_hash"], groups[right["collection_id"]][key]["source_refs_hash"])]
    return {"added_count": len(rk-lk), "removed_count": len(lk-rk), "changed_count": len(changed), "unchanged_count": len((lk & rk)-set(changed))}


def _validate_binding(conn: Any, version: dict[str, Any], *, require_consumable: bool) -> None:
    collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id=%s", (version["collection_id"],))
    if not collection or collection.get("stale") or collection.get("status") == "archived":
        raise ValueError("distilled_version_collection_unavailable")
    if version.get("collection_content_hash") and collection.get("content_hash") != version.get("collection_content_hash"):
        raise ValueError("distilled_version_content_hash_drift")
    item_manifest = fetch_one(conn, "SELECT source_manifest_id FROM knowledge_items WHERE collection_id=%s LIMIT 1", (version["collection_id"],))
    if item_manifest and item_manifest.get("source_manifest_id") != version["source_manifest_id"]:
        raise ValueError("distilled_version_manifest_drift")
    if not version.get("coverage_complete") or int(version.get("structure_blocker_count") or 0) or int(version.get("unsupported_table_count") or 0):
        raise ValueError("distilled_version_coverage_blocked")
    if require_consumable and not build_approved_source_grounding_candidates(conn, version["collection_id"], limit=1):
        raise ValueError("distilled_version_no_consumable_items")


def _event(conn: Any, document_id: str, from_id: str | None, to_id: str | None, action: str, actor: str,
           reason: str, before: str | None = None, after: str | None = None, operation_id: str | None = None) -> None:
    now = utc_now_iso()
    event_id = _id("event", document_id, action, from_id, to_id, operation_id or now)
    execute(conn, """INSERT INTO distilled_document_version_events(event_id,document_id,from_version_id,to_version_id,action,actor_user_id,reason,before_state_hash,after_state_hash,operation_id,created_at)
      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (event_id, document_id, from_id, to_id, action, actor, reason, before, after, operation_id, now))
