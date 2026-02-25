from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile

logger = logging.getLogger(__name__)

from app.api.deps import get_db
from app.schemas.common import ok
from app.services.kb_service import recommend_kb_docs_for_skill
from app.schemas.skills import (
    CompileSkillRequest,
    CreateSkillRequest,
    CreateSkillVersionRequest,
    PublishSkillRequest,
    RollbackSkillRequest,
    ValidateSkillRequest,
)
from app.services.skill_service import (
    compile_version,
    create_skill_from_markdown,
    create_skill,
    create_skill_version,
    get_skill_detail,
    list_skills,
    list_skill_versions,
    publish_version,
    rollback_skill,
    validate_version,
)

router = APIRouter(prefix="/skills", tags=["skills"])

_NOT_FOUND_KEYWORDS = ("not found",)


def _raise_for_value_error(exc: ValueError) -> None:
    """Map service-layer ValueError to the correct HTTP status code."""
    msg = str(exc).lower()
    if any(kw in msg for kw in _NOT_FOUND_KEYWORDS):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("")
def get_skills(
    category: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None),
    conn=Depends(get_db),
):
    return ok(list_skills(conn, category=category, status=status, keyword=keyword))


@router.post("")
def create_skill_item(payload: CreateSkillRequest, conn=Depends(get_db)):
    try:
        skill_id = create_skill(conn, payload.model_dump())
    except ValueError as exc:
        _raise_for_value_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unexpected error creating skill")
        raise HTTPException(status_code=500, detail="Internal server error") from exc
    return ok({"skill_id": skill_id})


def _decode_upload(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return content.decode(encoding)
        except Exception:  # noqa: BLE001
            continue
    return content.decode("utf-8", errors="ignore")


@router.post("/import-markdown")
async def import_markdown_to_skill(
    file: UploadFile = File(...),
    skill_name: Optional[str] = Form(default=None),
    skill_code: Optional[str] = Form(default=None),
    skill_category: Optional[str] = Form(default=None),
    applicable_review_type: Optional[str] = Form(default=None),
    version_label: Optional[str] = Form(default=None),
    conn=Depends(get_db),
):
    file_name = str(file.filename or "").strip()
    if not file_name.lower().endswith(".md"):
        raise HTTPException(status_code=400, detail="only .md file is supported")

    content = await file.read()
    markdown_text = _decode_upload(content)
    if not markdown_text.strip():
        raise HTTPException(status_code=400, detail="markdown file is empty")

    try:
        result = create_skill_from_markdown(
            conn,
            file_name=file_name,
            markdown_text=markdown_text,
            overrides={
                "skill_name": skill_name,
                "skill_code": skill_code,
                "skill_category": skill_category,
                "applicable_review_type": applicable_review_type,
                "version_label": version_label,
            },
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unexpected error importing markdown skill")
        raise HTTPException(status_code=500, detail="Internal server error") from exc

    return ok(result)


@router.get("/{skill_id}")
def get_skill_item(skill_id: str, conn=Depends(get_db)):
    item = get_skill_detail(conn, skill_id)
    if not item:
        raise HTTPException(status_code=404, detail="skill not found")
    return ok(item)


@router.get("/{skill_id}/versions")
def get_skill_versions(skill_id: str, conn=Depends(get_db)):
    try:
        items = list_skill_versions(conn, skill_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(items)


@router.post("/{skill_id}/versions")
def create_skill_version_item(skill_id: str, payload: CreateSkillVersionRequest, conn=Depends(get_db)):
    try:
        version_id = create_skill_version(conn, skill_id, payload.model_dump())
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok({"version_id": version_id})


@router.post("/{skill_id}/compile")
def compile_skill_version(skill_id: str, payload: CompileSkillRequest, conn=Depends(get_db)):
    try:
        result = compile_version(conn, skill_id, payload.version_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("/{skill_id}/validate")
def validate_skill_version(skill_id: str, payload: ValidateSkillRequest, conn=Depends(get_db)):
    try:
        result = validate_version(conn, skill_id, payload.version_id, payload.compiled_dsl)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("/{skill_id}/publish")
def publish_skill_version(skill_id: str, payload: PublishSkillRequest, conn=Depends(get_db)):
    try:
        warnings = publish_version(conn, skill_id, payload.version_id, payload.release_note)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok({"skill_id": skill_id, "version_id": payload.version_id, "status": "published", "warnings": warnings})


@router.get("/{skill_id}/kb-recommendations")
def get_kb_recommendations(skill_id: str, conn=Depends(get_db)):
    try:
        recommendations = recommend_kb_docs_for_skill(conn, skill_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(recommendations)


@router.post("/{skill_id}/rollback")
def rollback_skill_version(skill_id: str, payload: RollbackSkillRequest, conn=Depends(get_db)):
    try:
        rollback_skill(conn, skill_id, payload.target_version)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok({"skill_id": skill_id, "target_version": payload.target_version, "status": "rolled_back"})
