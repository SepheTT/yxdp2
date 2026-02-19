from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_db
from app.schemas.common import ok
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
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok({"skill_id": skill_id})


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
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ok(items)


@router.post("/{skill_id}/versions")
def create_skill_version_item(skill_id: str, payload: CreateSkillVersionRequest, conn=Depends(get_db)):
    try:
        version_id = create_skill_version(conn, skill_id, payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ok({"version_id": version_id})


@router.post("/{skill_id}/compile")
def compile_skill_version(skill_id: str, payload: CompileSkillRequest, conn=Depends(get_db)):
    try:
        result = compile_version(conn, skill_id, payload.version_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ok(result)


@router.post("/{skill_id}/validate")
def validate_skill_version(skill_id: str, payload: ValidateSkillRequest, conn=Depends(get_db)):
    try:
        result = validate_version(conn, skill_id, payload.version_id, payload.compiled_dsl)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ok(result)


@router.post("/{skill_id}/publish")
def publish_skill_version(skill_id: str, payload: PublishSkillRequest, conn=Depends(get_db)):
    try:
        publish_version(conn, skill_id, payload.version_id, payload.release_note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok({"skill_id": skill_id, "version_id": payload.version_id, "status": "published"})


@router.post("/{skill_id}/rollback")
def rollback_skill_version(skill_id: str, payload: RollbackSkillRequest, conn=Depends(get_db)):
    try:
        rollback_skill(conn, skill_id, payload.target_version)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok({"skill_id": skill_id, "target_version": payload.target_version, "status": "rolled_back"})
