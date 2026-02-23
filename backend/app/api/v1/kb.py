from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.api.deps import get_db
from app.schemas.common import ok
from app.services.kb_service import (
    bind_docs_to_skill,
    create_kb_document,
    create_kb_document_async,
    list_kb_documents,
    reindex_all_kb_documents,
    reindex_kb_document,
    reparse_kb_document,
)
from app.services.review_service import _load_files

router = APIRouter(tags=["kb"])


@router.post("/kb/documents")
def upload_kb_documents(
    files: list[UploadFile] = File(...),
    doc_type: str = Form(default="guideline"),
    version_label: Optional[str] = Form(default=None),
    effective_date: Optional[date] = Form(default=None),
    conn=Depends(get_db),
):
    if not files:
        raise HTTPException(status_code=400, detail="files is required")

    from app.api.v1.files import upload_files

    # Reuse file upload logic then map to kb docs.
    upload_result = upload_files(files=files, conn=conn)
    file_ids = upload_result["data"]["file_ids"]

    doc_ids: list[str] = []
    index_statuses: list[str] = []
    for file_id in file_ids:
        file_row = _load_files(conn, [file_id])[0]
        doc_id, index_status = create_kb_document_async(
            conn,
            file_id=file_id,
            doc_title=file_row["original_name"],
            doc_type=doc_type,
            version_label=version_label,
            effective_date=effective_date.isoformat() if effective_date else None,
        )
        doc_ids.append(doc_id)
        index_statuses.append(index_status)

    return ok({"doc_ids": doc_ids, "index_statuses": index_statuses})


@router.get("/kb/documents")
def get_kb_documents(conn=Depends(get_db)):
    return ok(list_kb_documents(conn))


@router.post("/kb/documents/{doc_id}/reparse")
def reparse_kb(doc_id: str, conn=Depends(get_db)):
    try:
        result = reparse_kb_document(conn, doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok(result)


@router.post("/kb/documents/{doc_id}/reindex")
def reindex_kb(doc_id: str, conn=Depends(get_db)):
    try:
        result = reindex_kb_document(conn, doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok(result)


@router.post("/kb/reindex-all")
def reindex_all_kb(conn=Depends(get_db)):
    result = reindex_all_kb_documents(conn)
    return ok(result)


@router.post("/skills/{skill_id}/kb-bindings")
def bind_kb(skill_id: str, payload: dict, conn=Depends(get_db)):
    document_ids = payload.get("document_ids", [])
    binding_scope = payload.get("binding_scope", "specific_skill")

    try:
        count = bind_docs_to_skill(conn, skill_id, document_ids, binding_scope)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return ok({"skill_id": skill_id, "bound_count": count})
