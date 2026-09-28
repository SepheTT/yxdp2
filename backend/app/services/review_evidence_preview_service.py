from __future__ import annotations

from app.services.document_figure_text_access import exclude_figure_text_sql

import base64
import hashlib
import logging
import mimetypes
import uuid
from pathlib import Path
from typing import Any, Literal, Mapping, Optional

from app.core.database import execute, fetch_one, loads_json, utc_now_iso
from app.core.storage import StorageKeyError, require_local_path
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


def _file_name_for_preview(file_row: Mapping[str, Any]) -> str:
    original_name = str(file_row.get("original_name") or "").strip()
    if original_name:
        return original_name

    storage_key = str(file_row.get("storage_key") or "").strip()
    if storage_key:
        return Path(storage_key).name

    stored_path = str(file_row.get("stored_path") or "").strip()
    if stored_path:
        return stored_path.replace("\\", "/").rsplit("/", 1)[-1]

    return "document"


def _compute_etag(
    *,
    source_kind: str,
    source_id: str,
    resolved_path: str,
    file_sha256: Optional[str],
) -> str:
    normalized_sha = str(file_sha256 or "").strip()
    if normalized_sha:
        token = normalized_sha[:12]
    else:
        stat = Path(resolved_path).stat()
        raw = f"{resolved_path}:{stat.st_mtime_ns}:{stat.st_size}".encode("utf-8")
        token = hashlib.sha256(raw).hexdigest()[:12]
    return f"\"{source_kind}-{source_id}-{token}\""


def _require_existing_file(file_row: Mapping[str, Any]) -> Path:
    try:
        file_path = require_local_path(file_row)
    except (FileNotFoundError, StorageKeyError, ValueError) as exc:
        logger.warning("Failed to resolve review evidence source file", exc_info=exc)
        raise ReviewEvidencePreviewNotFound("source_file_missing")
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
          f.storage_backend,
          f.storage_key,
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

    if not file_row.get("stored_path") and not file_row.get("storage_key"):
        if allow_missing:
            return None
        raise ReviewEvidencePreviewNotFound("source_not_found")

    try:
        file_path = _require_existing_file(file_row)
    except ReviewEvidencePreviewNotFound:
        if allow_missing:
            return None
        raise

    resolved = dict(file_row)
    resolved["resolved_path"] = str(file_path)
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
          f.storage_backend,
          f.storage_key,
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
    if not file_row or (not file_row.get("stored_path") and not file_row.get("storage_key")):
        raise ReviewEvidencePreviewNotFound("source_not_found")

    file_path = _require_existing_file(file_row)
    resolved = dict(file_row)
    resolved["resolved_path"] = str(file_path)
    return resolved


def _decode_base64url_no_padding(value: str) -> str:
    token = str(value or "").strip()
    if not token:
        raise ReviewEvidencePreviewNotFound("invalid_table_cell_source_id")
    try:
        padded = token + "=" * ((4 - len(token) % 4) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except Exception as exc:
        raise ReviewEvidencePreviewNotFound("invalid_table_cell_source_id") from exc


def _parse_table_cell_source_id(source_id: str) -> tuple[str, str, str]:
    parts = str(source_id or "").split(":")
    if len(parts) != 3 or not all(parts):
        raise ReviewEvidencePreviewNotFound("invalid_table_cell_source_id")
    file_id, sheet_token, cell_coord = parts
    return file_id, _decode_base64url_no_padding(sheet_token), cell_coord.upper()


def _load_table_cell_preview_window(
    *,
    file_path: Path,
    sheet_name: str,
    cell_coord: str,
    row_radius: int = 5,
    col_radius: int = 2,
) -> dict[str, Any]:
    try:
        from openpyxl import load_workbook
        from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter
    except ImportError as exc:
        raise ReviewEvidencePreviewNotFound("table_cell_preview_dependency_missing") from exc

    try:
        workbook = load_workbook(file_path, read_only=True, data_only=True)
    except Exception as exc:
        raise ReviewEvidencePreviewNotFound("table_cell_workbook_unreadable") from exc
    try:
        if sheet_name not in workbook.sheetnames:
            raise ReviewEvidencePreviewNotFound("table_cell_sheet_not_found")
        try:
            row_idx, col_idx = coordinate_to_tuple(cell_coord)
        except Exception as exc:
            raise ReviewEvidencePreviewNotFound("invalid_table_cell_source_id") from exc
        sheet = workbook[sheet_name]
        min_row = max(1, row_idx - row_radius)
        max_row = row_idx + row_radius
        min_col = max(1, col_idx - col_radius)
        max_col = col_idx + col_radius
        rows: list[dict[str, Any]] = []
        for row_number, cells in enumerate(
            sheet.iter_rows(min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col),
            start=min_row,
        ):
            row_cells: list[dict[str, Any]] = []
            for col_number, cell in enumerate(cells, start=min_col):
                value = getattr(cell, "value", None)
                coord = f"{get_column_letter(col_number)}{row_number}"
                row_cells.append(
                    {
                        "coord": coord,
                        "row_idx": row_number,
                        "col_letter": get_column_letter(col_number),
                        "value": "" if value is None else str(value),
                        "is_target": coord.upper() == cell_coord.upper(),
                    }
                )
            rows.append({"row_idx": row_number, "cells": row_cells})
        return {
            "sheet_name": sheet_name,
            "target_cell": cell_coord.upper(),
            "row_radius": row_radius,
            "col_radius": col_radius,
            "rows": rows,
        }
    finally:
        workbook.close()


def _resolve_table_cell_source_meta(
    conn: Any,
    *,
    run_id: str,
    source_id: str,
) -> dict[str, Any]:
    evidence = fetch_one(
        conn,
        """
        SELECT ev.evidence_id, ev.source_id, ev.provenance_json, ev.quote_text
        FROM evidence_links ev
        JOIN findings f ON f.finding_id = ev.finding_id
        WHERE f.run_id = %s
          AND ev.source_kind = 'table_cell'
          AND ev.source_id = %s
        LIMIT 1
        """,
        (run_id, source_id),
    )
    if not evidence:
        raise ReviewEvidencePreviewNotFound("source_not_in_run")

    file_id, sheet_name, cell_coord = _parse_table_cell_source_id(source_id)
    provenance = loads_json(evidence.get("provenance_json"), {})
    if not isinstance(provenance, dict) or not provenance:
        raise ReviewEvidencePreviewNotFound("table_cell_provenance_missing")

    file_row = _resolve_case_source_file(conn, run_id=run_id, source_id=file_id)
    original_name = _file_name_for_preview(file_row)
    resolved_path = str(file_row["resolved_path"])
    content_type = _guess_content_type(original_name)
    content_length = int(file_row.get("file_size_bytes") or Path(resolved_path).stat().st_size)
    etag = _compute_etag(
        source_kind="table_cell",
        source_id=source_id,
        resolved_path=resolved_path,
        file_sha256=file_row.get("file_sha256"),
    )
    preview_window = _load_table_cell_preview_window(
        file_path=Path(resolved_path),
        sheet_name=sheet_name,
        cell_coord=cell_coord,
    )

    return {
        "source_kind": "table_cell",
        "source_id": source_id,
        "file_id": file_id,
        "original_name": original_name,
        "resolved_path": resolved_path,
        "content_type": content_type,
        "preview_supported": "table_cell",
        "etag": etag,
        "content_length": content_length,
        "file_sha256": file_row.get("file_sha256"),
        "evidence_id": evidence.get("evidence_id"),
        "cell": {
            "sheet_name": sheet_name,
            "cell_coord": cell_coord,
            "row_idx": provenance.get("row_idx"),
            "col_letter": provenance.get("col_letter"),
            "col_name": provenance.get("col_name"),
            "raw_value": provenance.get("raw_value"),
            "evidence_subtype": provenance.get("evidence_subtype"),
        },
        "provenance": provenance,
        "preview_window": preview_window,
    }


def resolve_review_document_source(
    conn: Any,
    *,
    run_id: str,
    source_kind: Literal["kb", "case", "table_cell"],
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

    if source_kind == "table_cell":
        return _resolve_table_cell_source_meta(conn, run_id=run_id, source_id=source_id)
    if source_kind == "kb":
        file_row = _resolve_kb_source_file(conn, run_id=run_id, source_id=source_id)
    else:
        file_row = _resolve_case_source_file(conn, run_id=run_id, source_id=source_id)

    original_name = _file_name_for_preview(file_row)
    resolved_path = str(file_row["resolved_path"])
    content_type = _guess_content_type(original_name)
    content_length = int(file_row.get("file_size_bytes") or Path(resolved_path).stat().st_size)
    etag = _compute_etag(
        source_kind=source_kind,
        source_id=source_id,
        resolved_path=resolved_path,
        file_sha256=file_row.get("file_sha256"),
    )

    return {
        "source_kind": source_kind,
        "source_id": source_id,
        "file_id": file_row.get("file_id"),
        "original_name": original_name,
        "resolved_path": resolved_path,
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
          ev.quote_text,
          ev.source_parse_run_id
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
    source_parse_run_id = str(evidence.get("source_parse_run_id") or "").strip() or None
    if not source_id or not source_chunk_id:
        raise ReviewEvidencePreviewNotFound("evidence_source_missing")

    chunk = fetch_one(
        conn,
        f"""
        SELECT
          kc.kb_chunk_id,
          kc.doc_id,
          kc.page_no,
          kc.paragraph_id,
          kc.chunk_text
          , kc.parse_run_id
        FROM kb_chunks kc
        WHERE kc.kb_chunk_id = %s
          AND kc.doc_id = %s
          AND {exclude_figure_text_sql("kc.source_ref_json")}
        LIMIT 1
        """,
        (source_chunk_id, source_id),
    )
    if not chunk:
        raise ReviewEvidencePreviewNotFound("chunk_not_found")
    # D11: an anchored evidence previews its own parse version, even after the
    # document moved on. A version mismatch fails closed rather than showing
    # whatever text the current active version happens to hold.
    from app.services.evidence_version_anchor import preview_version_matches

    if not preview_version_matches(
        evidence_parse_run_id=source_parse_run_id,
        chunk_parse_run_id=chunk.get("parse_run_id"),
    ):
        raise ReviewEvidencePreviewNotFound("chunk_parse_version_mismatch")

    original_preview_available = False
    source_info = _resolve_kb_source_file(
        conn,
        run_id=run_id,
        source_id=source_id,
        allow_missing=True,
    )
    if source_info:
        content_type = _guess_content_type(_file_name_for_preview(source_info))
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
    access_type: Literal[
        "kb_chunk",
        "table_cell_preview",
        "meta",
        "download",
        "case_processing_summary",
        "page_text",
        "page_text_compare",
        "section_inspect",
        "structured_facts_full",
        "case_chunk_inspect",
        "audit_trace_download",
        "finding_evidence_anchor",
        "finding_span_view",
        "finding_cache_hit",
    ],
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
