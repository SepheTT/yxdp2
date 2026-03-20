"""System settings API — PDF parse engine configuration."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.system_settings_service import (
    get_pdf_engine_info,
    set_kb_default_pdf_parse_strategy,
)

router = APIRouter(prefix="/settings", tags=["settings"])


class PdfParseEngineUpdate(BaseModel):
    default_engine: str


@router.get("/pdf-parse-engine")
def get_pdf_parse_engine(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Get current PDF parse engine configuration."""
    return ok(get_pdf_engine_info(conn))


@router.patch("/pdf-parse-engine")
def update_pdf_parse_engine(
    payload: PdfParseEngineUpdate,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Update default PDF parse engine. Admin only."""
    try:
        new_strategy = set_kb_default_pdf_parse_strategy(
            conn,
            strategy=payload.default_engine,
            updated_by=current_user.user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return ok(get_pdf_engine_info(conn))
