from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from app.api.deps import get_db, get_user_id, require_role
from app.schemas.auth import CurrentUser
from app.core.config import get_settings
from app.schemas.common import fail, ok
from app.schemas.kb import BindExistingDocRequest, UpdateBindingRequest
from app.services.kb_service import (
    IngestEnqueueError,
    batch_enqueue_failed_reindex,
    bind_existing_doc,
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
from app.services.upload_service import save_uploaded_files

router = APIRouter(tags=["kb"])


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
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = reparse_kb_document(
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
    for doc_id in document_ids:
        try:
            bind_existing_doc(conn, skill_id, doc_id, binding_scope=binding_scope)
            bound_count += 1
        except ValueError as exc:
            if str(exc).startswith("already_bound:"):
                skipped_duplicates += 1
                continue
            errors.append(f"{doc_id}: {exc}")

    result = {"skill_id": skill_id, "bound_count": bound_count, "skipped_duplicates": skipped_duplicates}
    if errors:
        result["errors"] = errors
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
