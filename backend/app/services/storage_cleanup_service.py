from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from app.core.advisory_locks import STORAGE_MAINTENANCE_LOCK_ID, StorageMaintenanceLocked
from app.core.database import execute, fetch_all, fetch_one

_ALLOWED_CLEANUP_ENVS = {"local", "staging"}
_TARGET_SOURCE_CHANNELS = ("library_upload", "kb_upload")
_REFERENCE_TABLE_SPECS = (
    ("review_case_files", "file_id"),
    ("library_saved_artifacts", "file_id"),
    ("rule_asset_candidate_rows", "source_file_id"),
    ("rule_asset_sources", "source_file_id"),
    ("skill_data_tables", "source_file_id"),
    ("sandbox_runs", "test_file_id"),
)
_FILE_ID_BATCH_SIZE = 500
_CLEANUP_LOCK_TABLES = (
    "files",
    "kb_documents",
    "kb_chunks",
    "review_case_files",
    "library_saved_artifacts",
    "rule_asset_candidate_rows",
    "rule_asset_sources",
    "skill_data_tables",
    "sandbox_runs",
)


def validate_cleanup_environment(env: str) -> str:
    normalized = str(env or "").strip().lower()
    if not normalized:
        raise ValueError("cleanup requires explicit --env=<local|staging>")
    if normalized == "production":
        raise ValueError("cleanup refuses to run against production")
    if normalized not in _ALLOWED_CLEANUP_ENVS:
        raise ValueError(f"cleanup only supports environments: {', '.join(sorted(_ALLOWED_CLEANUP_ENVS))}")
    return normalized


def _iter_batches(items: list[str], size: int = _FILE_ID_BATCH_SIZE) -> Iterable[list[str]]:
    for idx in range(0, len(items), size):
        yield items[idx:idx + size]


def _target_files(conn: Any) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT
          file_id,
          original_name,
          source_channel,
          created_at
        FROM files
        WHERE lifecycle_status = 'active'
          AND storage_key IS NULL
          AND source_channel = ANY(%s)
        ORDER BY created_at NULLS LAST, file_id
        """,
        (list(_TARGET_SOURCE_CHANNELS),),
    )


def _blocking_file_references(conn: Any, *, file_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not file_ids:
        return {}

    blocked: dict[str, list[dict[str, Any]]] = {}
    for batch in _iter_batches(file_ids):
        for ref_table, id_column in _REFERENCE_TABLE_SPECS:
            rows = fetch_all(
                conn,
                f"""
                SELECT {id_column} AS file_id, COUNT(*) AS ref_count
                FROM {ref_table}
                WHERE {id_column} = ANY(%s)
                GROUP BY {id_column}
                ORDER BY {id_column}
                """,
                (batch,),
            )
            for row in rows:
                file_id = str(row.get("file_id") or "").strip()
                if not file_id:
                    continue
                blocked.setdefault(file_id, []).append(
                    {
                        "ref_table": ref_table,
                        "ref_count": int(row.get("ref_count") or 0),
                    }
                )
    return blocked


def _target_docs(conn: Any, *, file_ids: list[str]) -> list[dict[str, Any]]:
    if not file_ids:
        return []
    return fetch_all(
        conn,
        """
        SELECT
          doc_id,
          doc_title,
          source_file_id
        FROM kb_documents
        WHERE source_file_id = ANY(%s)
        ORDER BY created_at NULLS LAST, doc_id
        """,
        (file_ids,),
    )


def _acquire_cleanup_advisory_lock(conn: Any) -> None:
    row = fetch_one(
        conn,
        "SELECT pg_try_advisory_xact_lock(%s) AS locked",
        (STORAGE_MAINTENANCE_LOCK_ID,),
    ) or {}
    if not bool(row.get("locked")):
        raise StorageMaintenanceLocked("cleanup is already running in another transaction")


def _target_chunk_count(conn: Any, *, doc_ids: list[str]) -> int:
    if not doc_ids:
        return 0
    row = fetch_one(
        conn,
        # Document deletion: explicitly all-versions (D14 all-versions branch).
        "SELECT COUNT(*) AS cnt FROM kb_chunks WHERE doc_id = ANY(%s)",
        (doc_ids,),
    )
    return int((row or {}).get("cnt") or 0)


def plan_legacy_storage_cleanup(conn: Any, *, sample_limit: int = 5) -> dict[str, Any]:
    candidate_files = _target_files(conn)
    candidate_file_ids = [str(row["file_id"]) for row in candidate_files]
    blocked_refs = _blocking_file_references(conn, file_ids=candidate_file_ids)
    blocked_file_ids = set(blocked_refs.keys())
    files = [row for row in candidate_files if str(row.get("file_id") or "") not in blocked_file_ids]
    file_ids = [str(row["file_id"]) for row in files]
    docs = _target_docs(conn, file_ids=file_ids)
    doc_ids = [str(row["doc_id"]) for row in docs]
    chunk_count = _target_chunk_count(conn, doc_ids=doc_ids)
    doc_source_file_ids = {str(row.get("source_file_id") or "") for row in docs if str(row.get("source_file_id") or "")}

    source_channel_counts = Counter(str(row.get("source_channel") or "unknown") for row in files)
    doc_samples = [
        {
            "doc_id": str(row.get("doc_id") or ""),
            "doc_title": str(row.get("doc_title") or ""),
            "source_file_id": str(row.get("source_file_id") or ""),
            "cleanup_action": "delete_with_source_file",
        }
        for row in docs[:sample_limit]
    ]
    files_with_docs = [
        row for row in files
        if str(row["file_id"]) in doc_source_file_ids
    ]
    files_without_docs = [
        row for row in files
        if str(row["file_id"]) not in doc_source_file_ids
    ]
    files_with_docs_sample = [
        {
            "file_id": str(row.get("file_id") or ""),
            "original_name": str(row.get("original_name") or ""),
            "source_channel": str(row.get("source_channel") or ""),
            "cleanup_action": "delete_file_and_linked_kb_documents",
        }
        for row in files_with_docs[:sample_limit]
    ]
    file_samples = [
        {
            "file_id": str(row.get("file_id") or ""),
            "original_name": str(row.get("original_name") or ""),
            "source_channel": str(row.get("source_channel") or ""),
        }
        for row in files_without_docs[:sample_limit]
    ]
    blocked_channel_counts = Counter(
        str(row.get("source_channel") or "unknown")
        for row in candidate_files
        if str(row.get("file_id") or "") in blocked_file_ids
    )
    blocked_file_samples = [
        {
            "file_id": str(row.get("file_id") or ""),
            "original_name": str(row.get("original_name") or ""),
            "source_channel": str(row.get("source_channel") or ""),
            "references": blocked_refs.get(str(row.get("file_id") or ""), []),
        }
        for row in candidate_files
        if str(row.get("file_id") or "") in blocked_file_ids
    ][:sample_limit]
    blocked_reference_counts = Counter(
        ref["ref_table"]
        for refs in blocked_refs.values()
        for ref in refs
    )

    return {
        "to_delete": {
            "files_count": len(files),
            "kb_documents_count": len(docs),
            "kb_chunks_count": chunk_count,
            "source_channel_counts": dict(source_channel_counts),
            "files_with_kb_documents_count": len(files_with_docs),
        },
        "blocked": {
            "files_count": len(blocked_file_ids),
            "source_channel_counts": dict(blocked_channel_counts),
            "reference_counts": dict(blocked_reference_counts),
            "files_sample": blocked_file_samples,
        },
        "files_count": len(files),
        "candidate_files_count": len(candidate_files),
        "kb_documents_count": len(docs),
        "kb_chunks_count": chunk_count,
        "files_with_kb_documents_count": len(files_with_docs),
        "files_with_kb_documents_sample": files_with_docs_sample,
        "kb_documents_deleted_with_files_count": len(docs),
        "kb_documents_deleted_with_files_sample": doc_samples,
        "source_channel_counts": dict(source_channel_counts),
        "blocked_files_count": len(blocked_file_ids),
        "blocked_source_channel_counts": dict(blocked_channel_counts),
        "blocked_reference_counts": dict(blocked_reference_counts),
        "blocked_files_sample": blocked_file_samples,
        "affected_documents_sample": doc_samples,
        "files_without_documents_sample": file_samples,
        "target_file_ids": file_ids,
        "target_doc_ids": doc_ids,
    }


def apply_legacy_storage_cleanup(
    conn: Any,
    *,
    env: str,
    sample_limit: int = 5,
    maintenance_window: bool = False,
) -> dict[str, Any]:
    """Apply cleanup in local/staging only.

    Callers should run this in a maintenance window with no concurrent writes.
    Per-file savepoints protect the batch from individual late FK conflicts, but
    they do not eliminate races with other sessions creating new references.
    """
    normalized_env = validate_cleanup_environment(env)
    if not maintenance_window:
        raise ValueError("cleanup apply requires explicit maintenance_window confirmation")
    execute(conn, "SET LOCAL lock_timeout = '5s'")
    _acquire_cleanup_advisory_lock(conn)
    execute(
        conn,
        f"LOCK TABLE {', '.join(_CLEANUP_LOCK_TABLES)} IN SHARE ROW EXCLUSIVE MODE",
    )
    report = plan_legacy_storage_cleanup(conn, sample_limit=sample_limit)
    doc_ids = list(report["target_doc_ids"])
    file_ids = list(report["target_file_ids"])

    if doc_ids:
        # Deleting the document removes every parse version of it: explicit
        # all-versions delete (D14), never used for a version replacement.
        execute(conn, "DELETE FROM kb_chunks WHERE doc_id = ANY(%s)", (doc_ids,))
        execute(conn, "DELETE FROM kb_documents WHERE doc_id = ANY(%s)", (doc_ids,))
    deleted_file_count = 0
    late_blocked_reasons: dict[str, str] = {}
    for idx, file_id in enumerate(file_ids):
        savepoint_name = f"cleanup_file_{idx}"
        execute(conn, f"SAVEPOINT {savepoint_name}")
        try:
            deleted = fetch_one(
                conn,
                """
                DELETE FROM files
                WHERE file_id = %s
                  AND lifecycle_status = 'active'
                  AND storage_key IS NULL
                  AND source_channel = ANY(%s)
                RETURNING file_id, original_name, source_channel
                """,
                (file_id, list(_TARGET_SOURCE_CHANNELS)),
            )
            execute(conn, f"RELEASE SAVEPOINT {savepoint_name}")
            if deleted:
                deleted_file_count += 1
            else:
                late_blocked_reasons[file_id] = "not_deleted_on_recheck"
        except Exception:
            execute(conn, f"ROLLBACK TO SAVEPOINT {savepoint_name}")
            execute(conn, f"RELEASE SAVEPOINT {savepoint_name}")
            late_blocked_reasons[file_id] = "delete_blocked_during_apply"

    late_blocked_refs = _blocking_file_references(conn, file_ids=list(late_blocked_reasons))
    late_blocked_files = [
        {
            "file_id": file_id,
            "references": late_blocked_refs.get(file_id, []),
            "reason": reason,
        }
        for file_id, reason in late_blocked_reasons.items()
    ]

    report["deleted_counts"] = {
        "kb_chunks": int(report["kb_chunks_count"]),
        "kb_documents": int(report["kb_documents_count"]),
        "files": deleted_file_count,
    }
    report["planned_file_count"] = len(file_ids)
    report["late_blocked_files_count"] = len(late_blocked_files)
    report["late_blocked_files_sample"] = late_blocked_files[:sample_limit]
    report["apply_consistent"] = deleted_file_count + len(late_blocked_files) == len(file_ids)
    if late_blocked_files:
        report["apply_warning"] = "some files became blocked or could not be deleted during apply"
    report["environment"] = normalized_env
    report["maintenance_window_required"] = True
    return report
