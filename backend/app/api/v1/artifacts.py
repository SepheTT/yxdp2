"""Artifact REST API — unified chat artifacts v1.

See tasks/unified-chat-artifacts-plan-v5.md § "后端 API 设计".
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import get_current_user
from app.core.database import get_conn
from app.schemas.auth import CurrentUser
from app.services import session_artifact_service as sas

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/artifacts", tags=["artifacts"])


def _is_admin(user: CurrentUser) -> bool:
    return (user.role or "").lower() == "admin"


def _require_artifact(
    conn, artifact_id: str, user: CurrentUser
) -> dict:
    try:
        return sas.require_artifact_owner(
            conn, artifact_id, user.user_id, is_admin=_is_admin(user)
        )
    except sas.ArtifactNotFoundError:
        raise HTTPException(status_code=404, detail="artifact not found")
    except sas.ArtifactPermissionError:
        raise HTTPException(status_code=403, detail="无权访问此 artifact")


class SaveArtifactVersionRequest(BaseModel):
    content_text: str = Field(..., min_length=1)
    base_version_number: int


@router.get("/{artifact_id}/content")
def api_get_latest_content(
    artifact_id: str,
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_conn() as conn:
        artifact = _require_artifact(conn, artifact_id, current_user)
        if not sas.is_artifact_previewable(artifact):
            raise HTTPException(status_code=415, detail="该 artifact 不支持预览")
        version_number = int(artifact.get("current_version") or 1)
        version_row = sas.get_version_row(conn, artifact_id, version_number)
        if not version_row:
            raise HTTPException(status_code=404, detail="version not found")
        content_text = sas.resolve_content(conn, version_row)
    return {
        "artifact_id": artifact_id,
        "version_number": version_number,
        "content_text": content_text,
        "edit_source": version_row.get("edit_source"),
        "edited_by_user_id": version_row.get("edited_by_user_id"),
        "is_latest": True,
        "created_at": version_row.get("created_at"),
    }


@router.get("/{artifact_id}/versions")
def api_list_versions(
    artifact_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_conn() as conn:
        _require_artifact(conn, artifact_id, current_user)
        return sas.list_versions(conn, artifact_id, page=page, page_size=page_size)


@router.get("/{artifact_id}/versions/{version_number}")
def api_get_version(
    artifact_id: str,
    version_number: int,
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_conn() as conn:
        artifact = _require_artifact(conn, artifact_id, current_user)
        if not sas.is_artifact_previewable(artifact):
            raise HTTPException(status_code=415, detail="该 artifact 不支持预览")
        version_row = sas.get_version_row(conn, artifact_id, version_number)
        if not version_row:
            raise HTTPException(status_code=404, detail="version not found")
        content_text = sas.resolve_content(conn, version_row)
    return {
        "artifact_id": artifact_id,
        "version_number": version_number,
        "content_text": content_text,
        "edit_source": version_row.get("edit_source"),
        "edited_by_user_id": version_row.get("edited_by_user_id"),
        "is_latest": int(artifact.get("current_version") or 1) == version_number,
        "created_at": version_row.get("created_at"),
    }


@router.post("/{artifact_id}/versions", status_code=201)
def api_save_user_edit(
    artifact_id: str,
    req: SaveArtifactVersionRequest,
    current_user: CurrentUser = Depends(get_current_user),
):
    with get_conn() as conn:
        _require_artifact(conn, artifact_id, current_user)
        try:
            return sas.save_user_edit(
                conn,
                artifact_id=artifact_id,
                content_text=req.content_text,
                base_version_number=req.base_version_number,
                user_id=current_user.user_id,
            )
        except sas.ArtifactValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except sas.ArtifactConflictError as exc:
            from app.services.chat_artifact_metrics import emit_artifact_metric

            emit_artifact_metric(
                "artifact_conflict_409_total",
                tags={"artifact_id": artifact_id},
                user_id=current_user.user_id,
            )
            raise HTTPException(
                status_code=409,
                detail="内容已被更新，请刷新后重试",
            )
        except sas.ArtifactNotFoundError:
            raise HTTPException(status_code=404, detail="artifact not found")
