"""Public platform branding API."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.api.deps import get_db
from app.schemas.common import ok
from app.services.branding_service import (
    get_public_branding,
    resolve_login_logo,
    resolve_product_logo,
)

router = APIRouter(prefix="/branding", tags=["branding"])


@router.get("")
def get_branding(conn=Depends(get_db)):
    return ok(get_public_branding(conn))


@router.get("/login-logo")
def get_login_logo(conn=Depends(get_db)):
    try:
        path, content_type = resolve_login_logo(conn)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path=str(path),
        media_type=content_type,
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/product-logo")
def get_product_logo(conn=Depends(get_db)):
    try:
        path, content_type = resolve_product_logo(conn)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(
        path=str(path),
        media_type=content_type,
        headers={"Cache-Control": "public, max-age=300"},
    )
