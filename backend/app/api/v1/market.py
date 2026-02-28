from __future__ import annotations

import logging
import secrets
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from app.api.deps import get_db, require_admin
from app.core.config import get_settings
from app.schemas.common import ok
from app.schemas.github_import import GitHubImportRequest
from app.schemas.market import CreateListingRequest, InstallSkillRequest, UpdateListingRequest
from app.services.github_import_service import (
    get_sources,
    import_skill_from_github,
    list_skills_in_source,
    preview_skill,
)
from app.services.market_service import (
    create_listing,
    get_listing,
    install_skill,
    list_installs,
    list_listings,
    uninstall_skill,
    update_listing,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/market", tags=["market"])


def _require_feature_flag() -> None:
    """Dependency that gates all market routes on the feature flag."""
    if not get_settings().feature_skill_market:
        raise HTTPException(status_code=404, detail="skill market feature is disabled")


def _raise_for_value_error(exc: ValueError) -> None:
    msg = str(exc).lower()
    if "not found" in msg:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    raise HTTPException(status_code=422, detail=str(exc)) from exc


def _is_valid_admin_token(token: Optional[str]) -> bool:
    """Check admin token without raising. Returns True if valid."""
    expected = get_settings().admin_token
    if not expected or not token:
        return False
    return secrets.compare_digest(token, expected)


# ─── Admin endpoints ─────────────────────────────────────────────────
# Feature flag dependency runs BEFORE require_admin, so flag-off → 404 (not 403).


@router.post("/listings", dependencies=[Depends(_require_feature_flag)])
def create_listing_endpoint(
    payload: CreateListingRequest,
    _role: str = Depends(require_admin),
    conn=Depends(get_db),
):
    try:
        result = create_listing(conn, payload.model_dump())
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.patch("/listings/{listing_id}", dependencies=[Depends(_require_feature_flag)])
def update_listing_endpoint(
    listing_id: str,
    payload: UpdateListingRequest,
    _role: str = Depends(require_admin),
    conn=Depends(get_db),
):
    try:
        result = update_listing(conn, listing_id, payload.model_dump(exclude_none=True))
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


# ─── GitHub Import endpoints (admin-only) ────────────────────────────


@router.get("/github-sources", dependencies=[Depends(_require_feature_flag)])
def list_github_sources(
    _role: str = Depends(require_admin),
):
    """List configured GitHub source repositories."""
    return ok(get_sources())


@router.get("/github-sources/{source_id}/skills", dependencies=[Depends(_require_feature_flag)])
def list_github_skills(
    source_id: str,
    _role: str = Depends(require_admin),
):
    """List importable SKILL.md files in a GitHub source (supports nested paths)."""
    try:
        entries = list_skills_in_source(source_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(entries)


@router.get("/github-sources/{source_id}/preview", dependencies=[Depends(_require_feature_flag)])
def preview_github_skill(
    source_id: str,
    skill_path: str = Query(..., description="Skill path (may contain slashes)"),
    _role: str = Depends(require_admin),
):
    """Preview a SKILL.md: frontmatter, body excerpt, resolved commit SHA."""
    try:
        result = preview_skill(source_id, skill_path)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("/import-from-github", dependencies=[Depends(_require_feature_flag)])
def import_from_github(
    payload: GitHubImportRequest,
    _role: str = Depends(require_admin),
    conn=Depends(get_db),
):
    """Import a SKILL.md from GitHub into the skill market."""
    try:
        result = import_skill_from_github(
            conn,
            source_id=payload.source_id,
            skill_path=payload.skill_path,
            pin_ref=payload.pin_ref,
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


# ─── User endpoints ──────────────────────────────────────────────────


@router.get("/listings", dependencies=[Depends(_require_feature_flag)])
def browse_listings(
    keyword: Optional[str] = Query(None),
    tag: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    include_all: bool = Query(False),
    x_admin_token: Optional[str] = Header(None, alias="X-Admin-Token"),
    conn=Depends(get_db),
):
    """Browse published listings. Pass include_all=true with admin token to see all statuses."""
    if include_all:
        if not _is_valid_admin_token(x_admin_token):
            raise HTTPException(status_code=403, detail="include_all requires valid admin token")
    rows = list_listings(conn, keyword=keyword, tag=tag, status=status, include_all=include_all)
    return ok(rows)


@router.get("/listings/{listing_id}", dependencies=[Depends(_require_feature_flag)])
def get_listing_detail(listing_id: str, conn=Depends(get_db)):
    item = get_listing(conn, listing_id)
    if not item:
        raise HTTPException(status_code=404, detail="listing not found")
    return ok(item)


@router.post("/listings/{listing_id}/install", dependencies=[Depends(_require_feature_flag)])
def install_skill_endpoint(
    listing_id: str,
    payload: InstallSkillRequest,
    conn=Depends(get_db),
):
    try:
        result = install_skill(conn, listing_id, pin_version=payload.pin_version)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.delete("/installs/{install_id}", dependencies=[Depends(_require_feature_flag)])
def uninstall_skill_endpoint(install_id: str, conn=Depends(get_db)):
    try:
        result = uninstall_skill(conn, install_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.get("/installs", dependencies=[Depends(_require_feature_flag)])
def list_user_installs(
    status: Optional[str] = Query(None),
    conn=Depends(get_db),
):
    rows = list_installs(conn, "system", status=status)
    return ok(rows)
