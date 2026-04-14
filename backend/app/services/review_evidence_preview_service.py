from __future__ import annotations

import hashlib
import logging
import mimetypes
import uuid
from pathlib import Path
from typing import Any, Literal, Optional

from app.core.config import normalize_stored_path
from app.core.database import execute, fetch_one, utc_now_iso
from app.services.review_access_policy import check_review_read_access

logger = logging.getLogger(__name__)


class ReviewEvidencePreviewError(Exception):
    status_code = 400

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class ReviewEvidencePreviewForbidden(ReviewEvidencePreviewError):
    status_code = 403


class ReviewEvidencePreviewNotFound(ReviewEvidencePreviewError):
    status_code = 404


def etag_matches(if_none_match: Optional[str], etag: str) -> bool:
    raw = str(if_none_match or "").strip()
    if not raw:
        return False
    for candidate in raw.split(","):
        token = candidate.strip()
        if token == "*":
            return True
        if token == etag or token == f"W/{etag}" or token.removeprefix("W/") == etag:
            return True
    return False


def _ensure_review_access(
    conn: Any,
    *,
    run_id: str,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
    im_subject: Optional[str] = None,
) -> None:
    acl_error = check_review_read_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
        im_subject=im_subject,
    )
    if acl_error == "run_not_found":
        raise ReviewEvidencePreviewNotFound("run_not_found")
    if acl_error:
        raise ReviewEvidencePreviewForbidden("access_denied")


def _guess_content_type(original_name: str) -> str:
    return mimetypes.guess_type(original_name)[0] or "application/octet-stream"


def _preview_supported(content_type: str) -> Literal["pdf", "download"]:
    return "pdf" if content_type == "application/pdf" else "download"


def _compute_etag(
    *,
    source_kind: str,
    source_id: str,
    stored_path: str,
    file_sha256: Optional[str],
) -> str:
    normalized_sha = str(file_sha256 or "").strip()
    if normalized_sha:
        token = normalized_sha[:12]
    else:
        stat = Path(stored_path).stat()
        raw = f"{stored_path}:{stat.st_mtime_ns}:{stat.st_size}".encode("utf-8")
        token = hashlib.sha256(raw).hexdigest()[:12]
    return f"\"{source_kind}-{source_id}-{token}\""


def _require_existing_file(stored_path: str) -> Path:
    file_path = Path(normalize_stored_path(stored_path))
    if not file_path.exists():
        raise ReviewEvidencePreviewNotFound("source_file_missing")
    return file_path


def _resolve_kb_source_file(
    conn: Any,
    *,
    run_id: str,
    source_id: str,
    allow_missing: bool = False,
) -> Optional[dict[str, Any]]:
    row = fetch_one(
        conn,
        """
        SELECT 1
        FROM evidence_links ev
        JOIN findings f ON f.finding_id = ev.finding_id
        WHERE f.run_id = %s
          AND ev.source_kind = 'kb'
          AND ev.source_id = %s
        LIMIT 1
        """,
        (run_id, source_id),
    )
    if not row:
        raise ReviewEvidencePreviewNotFound("source_not_in_run")

    file_row = fetch_one(
        conn,
        """
        SELECT
          f.file_id,
          f.stored_path,
          f.original_name,
          f.file_sha256,
          f.file_size_bytes
        FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        WHERE d.doc_id = %s
        LIMIT 1
        """,
        (source_id,),
    )
    if not file_row:
        if allow_missing:
            return None
        raise ReviewEvidencePreviewNotFound("source_not_found")

    if not file_row.get("stored_path"):
        if allow_missing:
            return None
        raise ReviewEvidencePreviewNotFound("source_not_found")

    try:
        file_path = _require_existing_file(str(file_row["stored_path"]))
    except ReviewEvidencePreviewNotFound:
        if allow_missing:
            return None
        raise

    resolved = dict(file_row)
    resolved["stored_path"] = str(file_path)
    return resolved


def _resolve_case_source_file(
    conn: Any,
    *,
    run_id: str,
    source_id: str,
) -> dict[str, Any]:
    file_row = fetch_one(
        conn,
        """
        SELECT
          f.file_id,
          f.stored_path,
          f.original_name,
          f.file_sha256,
          f.file_size_bytes
        FROM review_runs rr
        JOIN review_case_files rcf ON rcf.case_id = rr.case_id
        JOIN files f ON f.file_id = rcf.file_id
        WHERE rr.run_id = %s
          AND f.file_id = %s
        LIMIT 1
        """,
        (run_id, source_id),
    )
    if not file_row or not file_row.get("stored_path"):
        raise ReviewEvidencePreviewNotFound("source_not_found")

    file_path = _require_existing_file(str(file_row["stored_path"]))
    resolved = dict(file_row)
    resolved["stored_path"] = str(file_path)
    return resolved


def resolve_review_document_source(
    conn: Any,
    *,
    run_id: str,
    source_kind: Literal["kb", "case"],
    source_id: str,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
    im_subject: Optional[str] = None,
) -> dict[str, Any]:
    _ensure_review_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
        im_subject=im_subject,
    )

    if source_kind == "kb":
        file_row = _resolve_kb_source_file(conn, run_id=run_id, source_id=source_id)
    else:
        file_row = _resolve_case_source_file(conn, run_id=run_id, source_id=source_id)

    original_name = str(file_row.get("original_name") or "document")
    stored_path = str(file_row["stored_path"])
    content_type = _guess_content_type(original_name)
    content_length = int(file_row.get("file_size_bytes") or Path(stored_path).stat().st_size)
    etag = _compute_etag(
        source_kind=source_kind,
        source_id=source_id,
        stored_path=stored_path,
        file_sha256=file_row.get("file_sha256"),
    )

    return {
        "source_kind": source_kind,
        "source_id": source_id,
        "file_id": file_row.get("file_id"),
        "original_name": original_name,
        "stored_path": stored_path,
        "content_type": content_type,
        "preview_supported": _preview_supported(content_type),
        "etag": etag,
        "content_length": content_length,
        "file_sha256": file_row.get("file_sha256"),
    }


def resolve_review_kb_evidence_chunk(
    conn: Any,
    *,
    run_id: str,
    evidence_id: str,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
    im_subject: Optional[str] = None,
) -> dict[str, Any]:
    _ensure_review_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
        im_subject=im_subject,
    )

    evidence = fetch_one(
        conn,
        """
        SELECT
          ev.evidence_id,
          ev.source_id,
          ev.source_chunk_id,
          ev.doc_title,
          ev.doc_version,
          ev.page_no,
          ev.paragraph_id,
          ev.quote_text
        FROM evidence_links ev
        JOIN findings f ON f.finding_id = ev.finding_id
        WHERE f.run_id = %s
          AND ev.evidence_id = %s
          AND ev.source_kind = 'kb'
        LIMIT 1
        """,
        (run_id, evidence_id),
    )
    if not evidence:
        raise ReviewEvidencePreviewNotFound("evidence_not_found")

    source_id = str(evidence.get("source_id") or "").strip()
    source_chunk_id = str(evidence.get("source_chunk_id") or "").strip()
    if not source_id or not source_chunk_id:
        raise ReviewEvidencePreviewNotFound("evidence_source_missing")

    chunk = fetch_one(
        conn,
        """
        SELECT
          kc.kb_chunk_id,
          kc.doc_id,
          kc.page_no,
          kc.paragraph_id,
          kc.chunk_text
        FROM kb_chunks kc
        WHERE kc.kb_chunk_id = %s
          AND kc.doc_id = %s
        LIMIT 1
        """,
        (source_chunk_id, source_id),
    )
    if not chunk:
        raise ReviewEvidencePreviewNotFound("chunk_not_found")

    original_preview_available = False
    source_info = _resolve_kb_source_file(
        conn,
        run_id=run_id,
        source_id=source_id,
        allow_missing=True,
    )
    if source_info:
        content_type = _guess_content_type(str(source_info.get("original_name") or "document"))
        original_preview_available = _preview_supported(content_type) == "pdf"

    return {
        "evidence_id": str(evidence["evidence_id"]),
        "source_kind": "kb",
        "source_id": source_id,
        "source_chunk_id": source_chunk_id,
        "doc_title": evidence.get("doc_title"),
        "doc_version": evidence.get("doc_version"),
        "page_no": chunk.get("page_no") if chunk.get("page_no") is not None else evidence.get("page_no"),
        "paragraph_id": chunk.get("paragraph_id") or evidence.get("paragraph_id"),
        "quote_text": evidence.get("quote_text"),
        "chunk_text": chunk.get("chunk_text") or "",
        "original_preview_available": original_preview_available,
    }


def record_review_document_access(
    conn: Any,
    *,
    run_id: str,
    user_id: str,
    source_kind: str,
    source_id: str,
    access_type: Literal["kb_chunk", "meta", "download"],
    client_ip: Optional[str] = None,
    user_agent: Optional[str] = None,
    evidence_id: Optional[str] = None,
    source_chunk_id: Optional[str] = None,
    requested_page_no: Optional[int] = None,
) -> None:
    savepoint_name = f"review_document_access_log_{uuid.uuid4().hex}"
    savepoint_ident = f'"{savepoint_name}"'
    try:
        execute(conn, f"SAVEPOINT {savepoint_ident}")
        execute(
            conn,
            """
            INSERT INTO review_document_access_log(
              access_id, run_id, user_id, client_ip, user_agent, evidence_id,
              source_kind, source_id, source_chunk_id, requested_page_no,
              access_type, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid.uuid4()),
                run_id,
                user_id,
                client_ip,
                user_agent,
                evidence_id,
                source_kind,
                source_id,
                source_chunk_id,
                requested_page_no,
                access_type,
                utc_now_iso(),
            ),
        )
        execute(conn, f"RELEASE SAVEPOINT {savepoint_ident}")
    except Exception:
        try:
            execute(conn, f"ROLLBACK TO SAVEPOINT {savepoint_ident}")
        except Exception:
            logger.warning(
                "review_document_access_audit_rollback_failed",
                extra={
                    "run_id": run_id,
                    "user_id": user_id,
                    "source_kind": source_kind,
                    "source_id": source_id,
                    "source_chunk_id": source_chunk_id,
                    "requested_page_no": requested_page_no,
                    "access_type": access_type,
                },
                exc_info=True,
            )
        finally:
            try:
                execute(conn, f"RELEASE SAVEPOINT {savepoint_ident}")
            except Exception:
                logger.warning(
                    "review_document_access_audit_release_failed",
                    extra={
                        "run_id": run_id,
                        "user_id": user_id,
                        "source_kind": source_kind,
                        "source_id": source_id,
                        "source_chunk_id": source_chunk_id,
                        "requested_page_no": requested_page_no,
                        "access_type": access_type,
                    },
                    exc_info=True,
                )
        logger.warning(
            "review_document_access_audit_failed",
            extra={
                "run_id": run_id,
                "user_id": user_id,
                "source_kind": source_kind,
                "source_id": source_id,
                "source_chunk_id": source_chunk_id,
                "requested_page_no": requested_page_no,
                "access_type": access_type,
            },
            exc_info=True,
        )
