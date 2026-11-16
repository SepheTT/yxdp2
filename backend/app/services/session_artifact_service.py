"""Session artifact index + versioning service.

Unified chat artifacts v1. See tasks/unified-chat-artifacts-plan-v5.md.

Key principles:
- `session_artifacts` is an INDEX layer, not a content store.
- `edit_source='system'` v1 versions reference the authoritative source via
  `content_ref`; content is resolved on demand via resolve_content().
- `edit_source='user_edit'` versions store content_text directly.
- Optimistic locking via `base_version_number` → 409 on conflict.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any, Iterable, Optional

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso

logger = logging.getLogger(__name__)

_MAX_USER_EDIT_CHARS = 500 * 1024  # 500 KB cap for user-edit content
# Reserved pseudo-path that marks "the run's primary text output" instead of a file.
OUTPUT_PSEUDO_PATH = "__output__"
_TEXT_LIKE_CODE_EXTENSIONS = {
    ".c",
    ".cc",
    ".conf",
    ".cpp",
    ".css",
    ".csv",
    ".go",
    ".h",
    ".hpp",
    ".ini",
    ".java",
    ".js",
    ".json",
    ".jsx",
    ".log",
    ".py",
    ".rb",
    ".rs",
    ".scss",
    ".sh",
    ".sql",
    ".svg",
    ".toml",
    ".ts",
    ".tsv",
    ".tsx",
    ".xml",
    ".yaml",
    ".yml",
}


class ArtifactConflictError(Exception):
    """Raised when base_version_number does not match current_version."""


class ArtifactNotFoundError(Exception):
    """Raised when artifact or version is missing."""


class ArtifactPermissionError(Exception):
    """Raised when the requester cannot access the artifact."""


class ArtifactValidationError(Exception):
    """Raised when payload is invalid (empty content, too large, etc.)."""


# ─── Content-type helpers ───────────────────────────────────────────

_VALID_CONTENT_TYPES = {"markdown", "html", "code", "text", "svg"}


def normalize_content_type(value: Optional[str]) -> str:
    if value and value.lower() in _VALID_CONTENT_TYPES:
        return value.lower()
    return "code"


def derive_artifact_capabilities(
    content_type: Optional[str],
    source_artifact_path: Optional[str],
) -> tuple[bool, bool]:
    """Return (previewable, editable) for an artifact's effective capabilities."""
    normalized = normalize_content_type(content_type)
    source_path = str(source_artifact_path or "").strip()

    if not source_path or source_path == OUTPUT_PSEUDO_PATH:
        return True, True

    if normalized in {"html", "markdown", "text", "svg"}:
        return True, True

    suffix = Path(source_path).suffix.lower()
    if normalized == "code" and (not suffix or suffix in _TEXT_LIKE_CODE_EXTENSIONS):
        return True, True

    return False, False


def is_artifact_previewable(row: dict[str, Any]) -> bool:
    previewable, _ = derive_artifact_capabilities(
        row.get("content_type"),
        row.get("source_artifact_path"),
    )
    return bool(row.get("previewable")) and previewable


def is_artifact_editable(row: dict[str, Any]) -> bool:
    _, editable = derive_artifact_capabilities(
        row.get("content_type"),
        row.get("source_artifact_path"),
    )
    return bool(row.get("editable")) and editable


def _extension_for(content_type: str, language: Optional[str]) -> str:
    if content_type == "markdown":
        return "md"
    if content_type == "html":
        return "html"
    if content_type == "text":
        return "txt"
    return (language or "txt").lower()


def _normalize_source_artifact_path(
    source_type: str,
    source_artifact_path: Optional[str],
) -> Optional[str]:
    if source_type != "job_run":
        return None
    return source_artifact_path or OUTPUT_PSEUDO_PATH


# ─── Create ─────────────────────────────────────────────────────────


def create_artifact(
    conn,
    *,
    session_id: str,
    user_id: str,
    source_type: str,
    title: str,
    content_type: str,
    source_message_id: Optional[str] = None,
    source_run_id: Optional[str] = None,
    source_artifact_path: Optional[str] = None,
    language: Optional[str] = None,
    size_bytes: Optional[int] = None,
    editable: bool = True,
    previewable: bool = True,
    backfill_batch_id: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Create an artifact index row + v1 (system) version.

    Returns the artifact dict on success, or the *existing* row if the unique
    constraint already covered this source (idempotent). Returns None only on
    hard failure.
    """
    if source_type not in {"ai_generated", "job_run"}:
        raise ValueError(f"invalid source_type: {source_type}")
    if source_type == "ai_generated" and not source_message_id:
        raise ValueError("ai_generated artifact requires source_message_id")
    if source_type == "job_run" and not source_run_id:
        raise ValueError("job_run artifact requires source_run_id")

    if source_type == 'job_run':
        from app.services.run_process_retention import lock_reference_run
        lock_reference_run(conn, source_run_id, needs_process=False)
    norm_type = normalize_content_type(content_type)
    title = (title or "").strip() or "未命名产物"
    extension = _extension_for(norm_type, language)
    normalized_source_artifact_path = _normalize_source_artifact_path(
        source_type,
        source_artifact_path,
    )
    now = utc_now_iso()
    artifact_id = f"art_{uuid.uuid4().hex[:16]}"
    version_id = f"ver_{uuid.uuid4().hex[:16]}"

    # Build content_ref for system version
    if source_type == "ai_generated":
        content_ref = f"message:{source_message_id}"
    else:
        path = normalized_source_artifact_path or OUTPUT_PSEUDO_PATH
        if path == OUTPUT_PSEUDO_PATH:
            content_ref = f"run:{source_run_id}:output"
        else:
            content_ref = f"run:{source_run_id}:path:{path}"

    # 1) Insert artifact row (idempotent via partial unique indexes)
    cur = conn.execute(
        """
        INSERT INTO session_artifacts(
            artifact_id, session_id, user_id,
            source_type, source_message_id, source_run_id, source_artifact_path,
            title, content_type, language, file_extension, size_bytes,
            current_version, has_user_edits, previewable, editable,
            backfill_batch_id, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, FALSE, %s, %s, %s, %s, %s)
        ON CONFLICT DO NOTHING
        RETURNING artifact_id
        """,
        (
            artifact_id, session_id, user_id,
            source_type, source_message_id, source_run_id,
            normalized_source_artifact_path,
            title, norm_type, language, extension, size_bytes,
            previewable, editable,
            backfill_batch_id, now, now,
        ),
    )
    row = cur.fetchone()
    if row is None:
        # Conflict on unique index — fetch the existing artifact and return it
        existing = _find_existing_artifact(
            conn,
            session_id=session_id,
            source_type=source_type,
            source_message_id=source_message_id,
            source_run_id=source_run_id,
            source_artifact_path=normalized_source_artifact_path,
        )
        if existing:
            return existing
        # Unexpected — ON CONFLICT ate the row but none found. Surface clearly.
        logger.warning(
            "create_artifact: ON CONFLICT fired but no existing row found "
            "(session=%s source=%s)", session_id, source_type,
        )
        return None

    # psycopg row: when DictRow is registered this is a mapping; fallback if tuple
    if isinstance(row, dict):
        inserted_id = row.get("artifact_id") or artifact_id
    else:
        inserted_id = row[0] if row else artifact_id

    # 2) Insert v1 system version (content_ref, no content_text)
    execute(
        conn,
        """
        INSERT INTO artifact_versions(
            version_id, artifact_id, version_number,
            content_text, content_ref,
            edit_source, edited_by_user_id, base_version_number, created_at
        ) VALUES (%s, %s, 1, NULL, %s, 'system', NULL, NULL, %s)
        """,
        (version_id, inserted_id, content_ref, now),
    )

    return get_artifact(conn, inserted_id)


def _find_existing_artifact(
    conn,
    *,
    session_id: str,
    source_type: str,
    source_message_id: Optional[str],
    source_run_id: Optional[str],
    source_artifact_path: Optional[str],
) -> Optional[dict[str, Any]]:
    normalized_source_artifact_path = _normalize_source_artifact_path(
        source_type,
        source_artifact_path,
    )
    if source_type == "ai_generated":
        return fetch_one(
            conn,
            """
            SELECT * FROM session_artifacts
            WHERE session_id = %s
              AND source_type = 'ai_generated'
              AND source_message_id = %s
            LIMIT 1
            """,
            (session_id, source_message_id),
        )
    return fetch_one(
        conn,
        """
        SELECT * FROM session_artifacts
        WHERE session_id = %s
          AND source_type = 'job_run'
          AND source_run_id = %s
          AND COALESCE(source_artifact_path, '__output__') = COALESCE(%s, '__output__')
        LIMIT 1
        """,
        (session_id, source_run_id, normalized_source_artifact_path),
    )


def append_artifact_id_to_message(
    conn, message_id: str, artifact_id: str
) -> None:
    """Append artifact_id into chat_messages.artifact_ids_json (JSON array)."""
    if not message_id or not artifact_id:
        return
    row = fetch_one(
        conn,
        "SELECT artifact_ids_json FROM chat_messages WHERE message_id = %s",
        (message_id,),
    )
    if row is None:
        return
    raw = row.get("artifact_ids_json")
    ids: list[str] = []
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                ids = [str(x) for x in parsed if str(x).strip()]
        except (json.JSONDecodeError, TypeError):
            ids = []
    if artifact_id in ids:
        return
    ids.append(artifact_id)
    execute(
        conn,
        "UPDATE chat_messages SET artifact_ids_json = %s WHERE message_id = %s",
        (json.dumps(ids, ensure_ascii=False), message_id),
    )


# ─── Query ──────────────────────────────────────────────────────────


def get_artifact(conn, artifact_id: str) -> Optional[dict[str, Any]]:
    return fetch_one(
        conn,
        "SELECT * FROM session_artifacts WHERE artifact_id = %s",
        (artifact_id,),
    )


def _artifact_row_to_meta(row: dict[str, Any]) -> dict[str, Any]:
    """Project a session_artifacts row into the ArtifactMeta shape."""
    return {
        "artifact_id": row["artifact_id"],
        "title": row.get("title") or "",
        "content_type": row.get("content_type") or "code",
        "current_version": int(row.get("current_version") or 1),
        "editable": is_artifact_editable(row),
        "source_type": row.get("source_type") or "ai_generated",
    }


def list_session_artifact_rows(conn, session_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT * FROM session_artifacts
        WHERE session_id = %s
        ORDER BY created_at ASC, artifact_id ASC
        """,
        (session_id,),
    )


def batch_lookup_metas_by_message_ids(
    conn, message_ids: Iterable[str]
) -> dict[str, list[dict[str, Any]]]:
    ids = [m for m in message_ids if m]
    if not ids:
        return {}
    rows = fetch_all(
        conn,
        """
        SELECT artifact_id, source_message_id, title, content_type,
               current_version, editable, source_type, created_at
        FROM session_artifacts
        WHERE source_type = 'ai_generated'
          AND source_message_id = ANY(%s)
        ORDER BY created_at ASC, artifact_id ASC
        """,
        (list(ids),),
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = row.get("source_message_id")
        if not key:
            continue
        grouped.setdefault(str(key), []).append(_artifact_row_to_meta(row))
    return grouped


def batch_lookup_metas_by_run_ids(
    conn, run_ids: Iterable[str]
) -> dict[str, list[dict[str, Any]]]:
    ids = [r for r in run_ids if r]
    if not ids:
        return {}
    rows = fetch_all(
        conn,
        """
        SELECT artifact_id, source_run_id, source_artifact_path, title, content_type,
               current_version, editable, source_type, created_at
        FROM session_artifacts
        WHERE source_type = 'job_run'
          AND source_run_id = ANY(%s)
        ORDER BY created_at ASC, artifact_id ASC
        """,
        (list(ids),),
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = row.get("source_run_id")
        if not key:
            continue
        grouped.setdefault(str(key), []).append(_artifact_row_to_meta(row))
    return grouped


def list_session_artifacts_payload(
    conn, session_id: str
) -> dict[str, Any]:
    """Return {artifacts: [...], uploads: [...]} for GET /sessions/{id}/artifacts."""
    artifact_rows = list_session_artifact_rows(conn, session_id)
    artifacts = []
    for r in artifact_rows:
        source_path = str(r.get("source_artifact_path") or "").strip()
        download_run_id = None
        download_filename = None
        if (
            (r.get("source_type") or "") == "job_run"
            and source_path
            and source_path != OUTPUT_PSEUDO_PATH
        ):
            download_run_id = r.get("source_run_id")
            download_filename = source_path

        artifacts.append(
            {
                "artifact_id": r["artifact_id"],
                "title": r.get("title") or "",
                "content_type": r.get("content_type") or "code",
                "source_type": r.get("source_type") or "ai_generated",
                "current_version": int(r.get("current_version") or 1),
                "has_user_edits": bool(r.get("has_user_edits")),
                "editable": is_artifact_editable(r),
                "previewable": is_artifact_previewable(r),
                "size_bytes": r.get("size_bytes"),
                "created_at": r.get("created_at"),
                "updated_at": r.get("updated_at"),
                "download_run_id": download_run_id,
                "download_filename": download_filename,
            }
        )

    # Uploads: aggregate from chat_messages JOIN files (attachment_ids_json is TEXT/JSON-string,
    # parse in Python to avoid DB-specific JSON array operators)
    message_rows = fetch_all(
        conn,
        """
        SELECT created_at, attachment_ids_json
        FROM chat_messages
        WHERE session_id = %s
          AND attachment_ids_json IS NOT NULL
          AND attachment_ids_json != ''
        ORDER BY seq ASC
        """,
        (session_id,),
    )
    earliest_by_file: dict[str, str] = {}
    for row in message_rows:
        raw = row.get("attachment_ids_json")
        if not raw:
            continue
        try:
            ids = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(ids, list):
            continue
        created = row.get("created_at") or ""
        for fid in ids:
            key = str(fid)
            if not key:
                continue
            if key not in earliest_by_file or created < earliest_by_file[key]:
                earliest_by_file[key] = created

    uploads: list[dict[str, Any]] = []
    if earliest_by_file:
        import mimetypes as _mimetypes
        file_rows = fetch_all(
            conn,
            """
            SELECT file_id, original_name, file_size_bytes, created_at
            FROM files
            WHERE file_id = ANY(%s)
            """,
            (list(earliest_by_file.keys()),),
        )
        for fr in file_rows:
            fid = fr.get("file_id")
            if not fid:
                continue
            original_name = fr.get("original_name") or ""
            guessed = _mimetypes.guess_type(original_name)[0] or "application/octet-stream"
            uploads.append({
                "file_id": fid,
                "filename": original_name,
                "content_type": guessed,
                "size_bytes": fr.get("file_size_bytes"),
                "upload_action": "download",
                "created_at": fr.get("created_at") or earliest_by_file.get(str(fid)),
            })
        uploads.sort(key=lambda u: u.get("created_at") or "")
    return {"artifacts": artifacts, "uploads": uploads}


def list_versions(
    conn, artifact_id: str, *, page: int = 1, page_size: int = 20
) -> dict[str, Any]:
    total_row = fetch_one(
        conn,
        "SELECT COUNT(*) AS cnt FROM artifact_versions WHERE artifact_id = %s",
        (artifact_id,),
    )
    total = int((total_row or {}).get("cnt", 0))
    offset = max(0, (page - 1) * page_size)
    rows = fetch_all(
        conn,
        """
        SELECT version_number, edit_source, edited_by_user_id,
               base_version_number, created_at
        FROM artifact_versions
        WHERE artifact_id = %s
        ORDER BY version_number DESC
        LIMIT %s OFFSET %s
        """,
        (artifact_id, page_size, offset),
    )
    return {
        "versions": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def get_version_row(
    conn, artifact_id: str, version_number: int
) -> Optional[dict[str, Any]]:
    return fetch_one(
        conn,
        """
        SELECT version_id, artifact_id, version_number, content_text, content_ref,
               edit_source, edited_by_user_id, base_version_number, created_at
        FROM artifact_versions
        WHERE artifact_id = %s AND version_number = %s
        """,
        (artifact_id, version_number),
    )


# ─── Content resolution ─────────────────────────────────────────────


def resolve_content(conn, version_row: dict[str, Any]) -> str:
    """Return content_text for a version row.

    - user_edit → stored content_text directly
    - system → resolve content_ref against the authoritative source
    """
    from app.services.chat_artifact_metrics import emit_artifact_metric

    t0 = time.perf_counter()
    ref = version_row.get("content_ref") or ""
    try:
        content_text = version_row.get("content_text")
        if content_text is not None:
            return content_text

        if ref.startswith("message:"):
            message_id = ref.split(":", 1)[1]
            return _resolve_message_content(conn, message_id)
        if ref.startswith("run:"):
            return _resolve_run_content(conn, ref)
        logger.warning("unknown content_ref scheme: %r", ref)
        return ""
    finally:
        emit_artifact_metric(
            "artifact_content_resolve_latency_ms",
            metric_type="histogram",
            value=round((time.perf_counter() - t0) * 1000, 2),
            tags={"ref_type": ref.split(":", 1)[0] if ref else "inline"},
        )


def _resolve_message_content(conn, message_id: str) -> str:
    row = fetch_one(
        conn,
        "SELECT content, artifact_json FROM chat_messages WHERE message_id = %s",
        (message_id,),
    )
    if not row:
        return ""
    # Prefer artifact_json.content if available — this is the original, un-placeholdered source.
    raw = row.get("artifact_json")
    if raw:
        try:
            art = json.loads(raw)
            source = art.get("content")
            if isinstance(source, str):
                return source
        except (json.JSONDecodeError, TypeError):
            pass
    return row.get("content") or ""


def _resolve_run_content(conn, content_ref: str) -> str:
    # Formats: run:{run_id}:output  or  run:{run_id}:path:{relative}
    parts = content_ref.split(":", 3)
    if len(parts) < 3:
        return ""
    run_id = parts[1]
    kind = parts[2]
    if kind == "output":
        row = fetch_one(
            conn,
            """
            SELECT output
            FROM general_runs
            WHERE run_id = %s
            """,
            (run_id,),
        )
        return (row or {}).get("output") or ""
    if kind == "path" and len(parts) == 4:
        relative = parts[3]
        return _read_run_artifact_file(run_id, relative, conn=conn)
    return ""


def _read_run_artifact_file(run_id: str, relative_path: str, conn=None) -> str:
    from app.services.run_artifact_service import load_previewable_artifact_text

    try:
        if conn is not None:
            return load_previewable_artifact_text(
                conn,
                run_id=run_id,
                artifact_path=relative_path,
            )

        root = (Path(get_settings().storage_root) / "artifacts" / run_id).resolve()
        candidate = (root / relative_path).resolve()
        if root != candidate and not str(candidate).startswith(str(root) + "/"):
            logger.warning("artifact path traversal blocked: %s", relative_path)
            return ""
        if not candidate.is_file():
            return ""
        return candidate.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.warning("artifact read failure %s/%s: %s", run_id, relative_path, exc)
        return ""


# ─── User edit ──────────────────────────────────────────────────────


def save_user_edit(
    conn,
    *,
    artifact_id: str,
    content_text: str,
    base_version_number: int,
    user_id: str,
) -> dict[str, Any]:
    """Create a user_edit version with optimistic lock on current_version.

    Raises:
        ArtifactNotFoundError, ArtifactConflictError, ArtifactValidationError
    """
    if content_text is None:
        raise ArtifactValidationError("content_text is required")
    if not content_text.strip():
        raise ArtifactValidationError("content_text must not be empty")
    if len(content_text) > _MAX_USER_EDIT_CHARS:
        raise ArtifactValidationError(
            f"content_text exceeds {_MAX_USER_EDIT_CHARS} chars"
        )

    row = fetch_one(
        conn,
        "SELECT * FROM session_artifacts WHERE artifact_id = %s FOR UPDATE",
        (artifact_id,),
    )
    if row is None:
        raise ArtifactNotFoundError(artifact_id)
    if not is_artifact_editable(row):
        raise ArtifactValidationError("该 artifact 不支持编辑")
    current_version = int(row.get("current_version") or 1)
    if base_version_number != current_version:
        raise ArtifactConflictError(
            f"base_version_number={base_version_number} current={current_version}"
        )

    new_version = current_version + 1
    now = utc_now_iso()
    version_id = f"ver_{uuid.uuid4().hex[:16]}"
    execute(
        conn,
        """
        INSERT INTO artifact_versions(
            version_id, artifact_id, version_number,
            content_text, content_ref,
            edit_source, edited_by_user_id, base_version_number, created_at
        ) VALUES (%s, %s, %s, %s, NULL, 'user_edit', %s, %s, %s)
        """,
        (version_id, artifact_id, new_version, content_text, user_id,
         base_version_number, now),
    )
    execute(
        conn,
        """
        UPDATE session_artifacts
        SET current_version = %s,
            has_user_edits = TRUE,
            size_bytes = %s,
            updated_at = %s
        WHERE artifact_id = %s
        """,
        (new_version, len(content_text.encode("utf-8")), now, artifact_id),
    )
    conn.commit()
    from app.services.chat_artifact_metrics import emit_artifact_metric
    emit_artifact_metric(
        "artifact_edit_saved_total",
        tags={"artifact_id": artifact_id},
        user_id=user_id,
    )
    return {
        "version_id": version_id,
        "version_number": new_version,
        "edit_source": "user_edit",
        "edited_by_user_id": user_id,
        "base_version_number": base_version_number,
        "created_at": now,
    }


# ─── Permission check ───────────────────────────────────────────────


def require_artifact_owner(
    conn, artifact_id: str, user_id: str, is_admin: bool = False
) -> dict[str, Any]:
    row = get_artifact(conn, artifact_id)
    if row is None:
        raise ArtifactNotFoundError(artifact_id)
    if not is_admin and row.get("user_id") != user_id:
        raise ArtifactPermissionError(artifact_id)
    return row
