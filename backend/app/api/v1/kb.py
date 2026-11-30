from __future__ import annotations

from app.services.document_figure_text_access import exclude_figure_text_sql

import logging
import math
import mimetypes
import urllib.parse
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import Body, APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.api.deps import get_db, get_user_id, require_role
from app.api.reference_source_access import (
    REFERENCE_SOURCE_CACHE_CONTROL, authorize_reference_document_read,
)
from app.core.database import fetch_all, fetch_one
from app.core.storage import StorageKeyError, require_local_path
from app.schemas.auth import CurrentUser
from app.core.config import get_settings
from app.schemas.common import fail, ok
from app.schemas.kb import BindExistingDocRequest, UpdateBindingRequest
from app.services.kb_service import (
    IngestEnqueueError,
    batch_enqueue_failed_reindex,
    bind_existing_doc,
    commit_and_verify_bindings,
    create_kb_document,
    create_kb_document_async,
    delete_binding,
    ensure_kb_chunk_index,
    get_selectable_kb,
    list_kb_documents,
    list_skill_bindings,
    rebuild_remote_index,
    reindex_kb_document,
    reparse_kb_document,
    update_binding,
)
from app.services.document_version_scope_service import active_version_predicate
from app.services.document_retrieval_diagnostics_service import (
    DocumentRetrievalDiagnosticsError,
    get_retrieval_diagnostics,
    preview_retrieval,
)
from app.services.upload_service import reject_structured_runtime_documents, save_uploaded_files

# D14: chunk reads on this admin surface are pinned to the document's
# active parse run; staged versions are only visible to verification APIs.
_ACTIVE_CHUNK_VERSION = active_version_predicate(alias="kc")

router = APIRouter(tags=["kb"])
logger = logging.getLogger(__name__)


def _display_name_for_file(file_row: dict) -> str:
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


# ─── Feature gate ────────────────────────────────────────────────────


def _require_kb_flex_feature() -> None:
    """Dependency that gates KB flex binding routes on the feature flag."""
    if not get_settings().feature_kb_flex_binding:
        raise HTTPException(status_code=404, detail="kb flex binding feature is disabled")


# ─── Existing KB document endpoints (unchanged) ─────────────────────


@router.post("/kb/documents")
def upload_kb_documents(
    files: list[UploadFile] = File(...),
    doc_type: str = Form(default="guideline"),
    version_label: Optional[str] = Form(default=None),
    effective_date: Optional[date] = Form(default=None),
    kb_tier: Optional[str] = Form(default=None),
    department_id: Optional[str] = Form(default=None),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    if not files:
        raise HTTPException(status_code=400, detail="files is required")
    reject_structured_runtime_documents(files)

    # Phase 1: validate kb_tier + department_id consistency
    if kb_tier and kb_tier not in ("system", "department", "personal"):
        raise HTTPException(status_code=400, detail="kb_tier must be system/department/personal")
    if kb_tier == "department" and not department_id:
        raise HTTPException(status_code=400, detail="department_id required when kb_tier=department")
    if kb_tier in ("system", "personal") and department_id:
        department_id = None  # ignore department_id for non-department tiers

    # Admin upload default: system (service layer fallback handles None)
    effective_kb_tier = kb_tier or "system"

    upload_result = save_uploaded_files(
        conn,
        files=files,
        user_id=user_id,
        source_channel="kb_upload",
        visibility_scope="system",
        owner_user_id="system",
    )

    doc_ids: list[str] = []
    index_statuses: list[str] = []
    failed: list[dict] = []
    for rec in upload_result.uploaded:
        try:
            doc_id, index_status = create_kb_document_async(
                conn,
                file_id=rec["file_id"],
                doc_title=rec["original_name"],
                doc_type=doc_type,
                version_label=version_label,
                effective_date=effective_date.isoformat() if effective_date else None,
                kb_tier=effective_kb_tier,
                department_id=department_id,
            )
            doc_ids.append(doc_id)
            index_statuses.append(index_status)
        except IngestEnqueueError as exc:
            failed.append({"doc_id": exc.doc_id, "file_name": rec["original_name"], "error": "任务队列不可用"})

    if failed and not doc_ids:
        return JSONResponse(status_code=503, content=fail("任务队列不可用", code="queue_unavailable",
            data={"failed": failed}))
    if failed:
        return JSONResponse(status_code=207, content=ok({
            "doc_ids": doc_ids, "index_statuses": index_statuses,
            "failed": failed, "partial_success": True,
        }))
    return JSONResponse(status_code=201, content=ok({"doc_ids": doc_ids, "index_statuses": index_statuses}))


@router.get("/kb/documents")
def get_kb_documents(
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    return ok(list_kb_documents(conn, user_id=current_user.user_id, role=current_user.role))


@router.post("/kb/documents/{doc_id}/reparse")
def reparse_kb(
    doc_id: str,
    body: dict = Body(default={}),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = reparse_kb_document(
            conn,
            doc_id,
            current_user_id=current_user.user_id,
            current_user_role=current_user.role,
            text_supplement_ack=body.get("text_supplement_ack"),
            expected_active_pair=body.get("expected_active_pair"),
        )
    except ValueError as exc:
        from app.services.text_supplement_contract import SupplementError

        if isinstance(exc, SupplementError):
            raise HTTPException(exc.status, detail=exc.detail) from exc
        msg = str(exc)
        if "permission denied" in msg.lower():
            raise HTTPException(status_code=403, detail=msg) from exc
        if "正在处理中" in msg:
            raise HTTPException(status_code=409, detail=msg) from exc
        if "任务队列不可用" in msg:
            return JSONResponse(status_code=503, content=fail(msg, code="queue_unavailable",
                data={"doc_id": doc_id}))
        raise HTTPException(status_code=400, detail=msg) from exc
    return JSONResponse(status_code=202, content=ok(result))


@router.post("/kb/documents/{doc_id}/reindex")
def reindex_kb(
    doc_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = reindex_kb_document(
            conn, doc_id,
            current_user_id=current_user.user_id,
            current_user_role=current_user.role,
        )
    except ValueError as exc:
        msg = str(exc)
        if "permission denied" in msg.lower():
            raise HTTPException(status_code=403, detail=msg) from exc
        if "正在处理中" in msg:
            raise HTTPException(status_code=409, detail=msg) from exc
        if "任务队列不可用" in msg:
            return JSONResponse(status_code=503, content=fail(msg, code="queue_unavailable",
                data={"doc_id": doc_id}))
        raise HTTPException(status_code=400, detail=msg) from exc
    return JSONResponse(status_code=202, content=ok(result))


@router.post("/kb/reindex-all")
def reindex_all_kb(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    result = batch_enqueue_failed_reindex(conn)
    return ok(result)


# ─── Document preview & download endpoints ──────────────────────────


@router.get("/kb/documents/{doc_id}/chunks", dependencies=[Depends(authorize_reference_document_read)])
def get_kb_document_chunks(
    doc_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Return paginated chunks for a KB document. Always 200 with status fields."""
    doc = fetch_one(
        conn,
        """SELECT doc_id, doc_title, parse_status, parse_strategy,
                  index_status, last_parse_error_text
           FROM kb_documents WHERE doc_id = %s""",
        (doc_id,),
    )
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")

    # Total chunk count (document-level, not page-level)
    # D14: chunk count/preview show the *active* parse version only; a staged
    # rebuild must not change what the admin sees for the served document.
    count_row = fetch_one(
        conn,
        f"SELECT COUNT(*) AS cnt FROM kb_chunks kc WHERE kc.doc_id = %s AND {_ACTIVE_CHUNK_VERSION} AND {exclude_figure_text_sql('kc.source_ref_json')}",
        (doc_id,),
    )
    total_chunks = (count_row or {}).get("cnt", 0)

    # Stale: parse_status != 'success' AND total_chunks > 0
    stale = doc["parse_status"] != "success" and total_chunks > 0

    # Paginated chunks ordered by chunk_order ASC
    offset = (page - 1) * page_size
    chunks = fetch_all(
        conn,
        f"""SELECT kc.chunk_order, kc.page_no, kc.chunk_text
           FROM kb_chunks kc
           WHERE kc.doc_id = %s AND {_ACTIVE_CHUNK_VERSION} AND {exclude_figure_text_sql('kc.source_ref_json')}
           ORDER BY kc.chunk_order ASC
           LIMIT %s OFFSET %s""",
        (doc_id, page_size, offset),
    )

    chunk_pages = math.ceil(total_chunks / page_size) if total_chunks > 0 else 0
    has_more = page < chunk_pages

    return ok({
        "doc_id": doc["doc_id"],
        "doc_title": doc["doc_title"],
        "parse_status": doc["parse_status"],
        "parse_strategy": doc.get("parse_strategy"),
        "index_status": doc["index_status"],
        "last_parse_error_text": doc.get("last_parse_error_text"),
        "total_chunks": total_chunks,
        "chunk_pages": chunk_pages if chunk_pages > 0 else None,
        "page": page,
        "page_size": page_size,
        "has_more": has_more,
        "stale": stale,
        "chunks": [
            {
                "chunk_order": c["chunk_order"],
                "page_no": c.get("page_no"),
                "chunk_text": c["chunk_text"],
            }
            for c in chunks
        ],
    })


def _raise_retrieval_diagnostics_http_error(
    exc: DocumentRetrievalDiagnosticsError,
) -> None:
    raise HTTPException(status_code=exc.status, detail=exc.code) from exc


class RetrievalDiagnosticsPreviewBody(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    display_limit: int = Field(default=12, ge=1, le=36)


@router.get("/kb/documents/{doc_id}/retrieval-diagnostics", dependencies=[Depends(authorize_reference_document_read)])
def get_kb_retrieval_diagnostics(
    doc_id: str,
    view: str = Query(default="summary"),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    section: str | None = Query(default=None, max_length=500),
    node_id: str | None = Query(default=None, max_length=500),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        return ok(
            get_retrieval_diagnostics(
                conn,
                doc_id,
                view=view,
                cursor=cursor,
                limit=limit,
                section=section,
                node_id=node_id,
            )
        )
    except DocumentRetrievalDiagnosticsError as exc:
        _raise_retrieval_diagnostics_http_error(exc)


@router.post("/kb/documents/{doc_id}/retrieval-diagnostics/preview", dependencies=[Depends(authorize_reference_document_read)])
def post_kb_retrieval_diagnostics_preview(
    doc_id: str,
    body: RetrievalDiagnosticsPreviewBody,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        return ok(
            preview_retrieval(
                conn,
                doc_id,
                actor_user_id=current_user.user_id,
                query=body.query,
                display_limit=body.display_limit,
            )
        )
    except DocumentRetrievalDiagnosticsError as exc:
        _raise_retrieval_diagnostics_http_error(exc)


@router.get("/kb/documents/{doc_id}/download")
def download_kb_document(
    doc_id: str,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
    reference_source: bool = Depends(authorize_reference_document_read),
):
    """Download the original file associated with a KB document."""
    doc = fetch_one(
        conn,
        "SELECT doc_id, source_file_id FROM kb_documents WHERE doc_id = %s",
        (doc_id,),
    )
    if not doc:
        raise HTTPException(status_code=404, detail="文档不存在")
    if not doc.get("source_file_id"):
        raise HTTPException(status_code=404, detail="原始文件未关联")

    file_row = fetch_one(
        conn,
        "SELECT storage_backend, storage_key, stored_path, original_name FROM files WHERE file_id = %s",
        (doc["source_file_id"],),
    )
    if not file_row:
        raise HTTPException(status_code=404, detail="文件记录不存在")

    try:
        file_path = require_local_path(file_row)
    except (FileNotFoundError, StorageKeyError, ValueError) as exc:
        logger.warning("Failed to resolve KB source file for download", exc_info=exc)
        raise HTTPException(status_code=404, detail="原始文件已丢失")
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="原始文件已丢失")

    original_name = _display_name_for_file(file_row)
    content_type = mimetypes.guess_type(original_name)[0] or "application/octet-stream"

    # ASCII-safe fallback + RFC 5987 filename*
    # Use original name as-is if it's pure ASCII, otherwise fall back to generic name
    suffix = Path(original_name).suffix or ""
    try:
        original_name.encode("ascii")
        ascii_fallback = original_name
    except UnicodeEncodeError:
        ascii_fallback = f"document{suffix}"
    encoded_name = urllib.parse.quote(original_name)

    return FileResponse(
        path=str(file_path),
        media_type=content_type,
        headers={
            **({"Cache-Control": REFERENCE_SOURCE_CACHE_CONTROL} if reference_source is True else {}),
            "Content-Disposition": (
                f'attachment; filename="{ascii_fallback}"; '
                f"filename*=UTF-8''{encoded_name}"
            ),
        },
    )


# ─── Admin maintenance endpoints ─────────────────────────────────────


@router.post("/kb/repair")
def repair_kb(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Manually trigger startup repair logic (advisory-locked)."""
    repaired = ensure_kb_chunk_index(conn)
    conn.commit()
    return ok({"repaired": repaired})


@router.post("/kb/rebuild-remote-index")
def rebuild_remote_index_kb(
    force: bool = False,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    """Enqueue remote index rebuild for docs with local chunks. Admin-only.

    Pass ?force=true to rebuild all docs regardless of remote count
    (use when Qdrant was wiped but PG FTS is intact).
    """
    result = rebuild_remote_index(conn, force=force)
    return JSONResponse(status_code=202, content=ok(result))


# ─── Legacy binding endpoint (retrofitted with admin + flag + new service) ───


@router.post("/skills/{skill_id}/kb-bindings", dependencies=[Depends(_require_kb_flex_feature)])
def bind_kb(
    skill_id: str,
    payload: dict,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Legacy batch binding endpoint. Always creates reference bindings.
    For sample bindings, use POST /kb-bindings/bind with binding_role.

    Accepts both 'document_ids' and 'doc_ids' as the key for the list of doc IDs.
    Returns 400 if no valid document IDs are provided.
    """
    document_ids = payload.get("document_ids") or payload.get("doc_ids") or []
    binding_scope = payload.get("binding_scope", "specific_skill")

    if not document_ids:
        raise HTTPException(status_code=400, detail="请提供 document_ids 或 doc_ids 列表")

    bound_count = 0
    skipped_duplicates = 0
    errors: list[str] = []
    expected: list[dict] = []
    for doc_id in document_ids:
        try:
            expected.append(bind_existing_doc(conn, skill_id, doc_id, binding_scope=binding_scope))
            bound_count += 1
        except ValueError as exc:
            if str(exc).startswith("already_bound:"):
                skipped_duplicates += 1
                expected.append({"doc_id": doc_id})
                continue
            errors.append(f"{doc_id}: {exc}")

    result = {"skill_id": skill_id, "bound_count": bound_count, "skipped_duplicates": skipped_duplicates}
    if errors:
        conn.rollback()
        raise HTTPException(status_code=400, detail={"errors": errors})
    try:
        commit_and_verify_bindings(conn, skill_id, expected)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ok(result)


# ─── PR-K: KB Flex Binding Management Endpoints ─────────────────────
# Feature flag dependency runs BEFORE require_role, so flag-off → 404 (not 403).


@router.get("/skills/{skill_id}/kb-selectable", dependencies=[Depends(_require_kb_flex_feature)])
def get_selectable_kb_api(
    skill_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    return ok(get_selectable_kb(conn, skill_id))


@router.get("/skills/{skill_id}/kb-bindings", dependencies=[Depends(_require_kb_flex_feature)])
def list_skill_bindings_api(
    skill_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    return ok(list_skill_bindings(conn, skill_id))


@router.post("/skills/{skill_id}/kb-bindings/bind", dependencies=[Depends(_require_kb_flex_feature)])
def bind_existing_doc_api(
    skill_id: str,
    payload: BindExistingDocRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        result = bind_existing_doc(
            conn,
            skill_id,
            payload.doc_id,
            binding_scope=payload.binding_scope,
            enabled=payload.enabled,
            priority=payload.priority,
            binding_role=payload.binding_role or "reference",
        )
        commit_and_verify_bindings(conn, skill_id, [result])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok(result)


@router.put("/skills/{skill_id}/kb-bindings/{binding_id}", dependencies=[Depends(_require_kb_flex_feature)])
def update_binding_api(
    skill_id: str,
    binding_id: str,
    payload: UpdateBindingRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        result = update_binding(
            conn,
            skill_id,
            binding_id,
            enabled=payload.enabled,
            priority=payload.priority,
        )
        commit_and_verify_bindings(conn, skill_id, [result])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok(result)


@router.delete("/skills/{skill_id}/kb-bindings/{binding_id}", dependencies=[Depends(_require_kb_flex_feature)])
def delete_binding_api(
    skill_id: str,
    binding_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        result = delete_binding(conn, skill_id, binding_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok(result)
