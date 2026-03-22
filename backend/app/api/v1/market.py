from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from app.api.deps import get_db, get_current_user, require_role
from app.schemas.auth import CurrentUser
from app.core.config import get_settings
from app.schemas.common import ok
from app.schemas.github_import import GitHubImportRequest
from app.schemas.market import (
    CreateListingRequest,
    InstallSkillRequest,
    PublishListingRequest,
    RefreshListingRequest,
    SwitchVersionRequest,
    UpdateListingRequest,
)
from app.services.github_import_service import (
    RuntimeUpgradeRequired,
    get_sources,
    import_skill_from_github,
    list_skills_in_source,
    preview_skill,
    refresh_from_source,
)
from app.services.market_service import (
    create_listing,
    get_listing,
    install_skill,
    list_installs,
    list_listings,
    switch_version,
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


# ─── Admin endpoints ─────────────────────────────────────────────────


@router.post("/listings", dependencies=[Depends(_require_feature_flag)])
def create_listing_endpoint(
    payload: CreateListingRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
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
    current_user: CurrentUser = Depends(require_role("admin")),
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
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """List configured GitHub source repositories."""
    return ok(get_sources())


@router.get("/github-sources/{source_id}/skills", dependencies=[Depends(_require_feature_flag)])
def list_github_skills(
    source_id: str,
    current_user: CurrentUser = Depends(require_role("admin")),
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
    current_user: CurrentUser = Depends(require_role("admin")),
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
    current_user: CurrentUser = Depends(require_role("admin")),
    conn=Depends(get_db),
):
    """Import a SKILL.md from GitHub into the skill market."""
    try:
        result = import_skill_from_github(
            conn,
            source_id=payload.source_id,
            skill_path=payload.skill_path,
            pin_ref=payload.pin_ref,
            runtime_mode=payload.runtime_mode,
            auto_publish=payload.auto_publish,
            user_id=current_user.user_id,
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


# ─── Governance endpoints (admin-only) ──────────────────────────────


@router.post("/listings/{listing_id}/publish", dependencies=[Depends(_require_feature_flag)])
def publish_listing_endpoint(
    listing_id: str,
    payload: PublishListingRequest = PublishListingRequest(),
    current_user: CurrentUser = Depends(require_role("admin")),
    conn=Depends(get_db),
):
    """Publish a listing (promote skill+version+listing → published)."""
    try:
        from app.services.skill_service import publish_listing
        result = publish_listing(conn, listing_id, version_id=payload.version_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("/listings/{listing_id}/unpublish", dependencies=[Depends(_require_feature_flag)])
def unpublish_listing_endpoint(
    listing_id: str,
    current_user: CurrentUser = Depends(require_role("admin")),
    conn=Depends(get_db),
):
    """Unpublish a listing (set status to draft)."""
    try:
        from app.services.skill_service import unpublish_listing
        result = unpublish_listing(conn, listing_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("/listings/{listing_id}/refresh", dependencies=[Depends(_require_feature_flag)])
def refresh_listing_endpoint(
    listing_id: str,
    payload: RefreshListingRequest = RefreshListingRequest(),
    current_user: CurrentUser = Depends(require_role("admin")),
    conn=Depends(get_db),
):
    """Refresh a listing from its GitHub source, creating a new version."""
    try:
        result = refresh_from_source(conn, listing_id, runtime_mode=payload.runtime_mode)
    except RuntimeUpgradeRequired as exc:
        return JSONResponse(
            status_code=422,
            content={
                "detail": str(exc),
                "error_code": "runtime_upgrade_required",
                "suggested_runtime_mode": exc.suggested_runtime_mode,
            },
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("/listings/{listing_id}/revalidate", dependencies=[Depends(_require_feature_flag)])
def revalidate_listing_endpoint(
    listing_id: str,
    current_user: CurrentUser = Depends(require_role("admin")),
    conn=Depends(get_db),
):
    """Re-run deep_agent preflight on a listing's latest version."""
    try:
        from app.services.skill_service import revalidate_version
        listing = get_listing(conn, listing_id)
        if not listing:
            raise ValueError(f"listing not found: {listing_id}")
        vid = listing.get("latest_imported_version_id") or listing.get("version_id")
        if not vid:
            raise ValueError("no version to revalidate")
        result = revalidate_version(conn, listing["skill_id"], vid)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.get("/listings/{listing_id}/compatibility-report", dependencies=[Depends(_require_feature_flag)])
def get_compatibility_report(
    listing_id: str,
    current_user: CurrentUser = Depends(require_role("admin")),
    conn=Depends(get_db),
):
    """Get the compatibility report for a listing's latest version."""
    import json
    listing = get_listing(conn, listing_id)
    if not listing:
        raise HTTPException(status_code=404, detail="listing not found")
    vid = listing.get("latest_imported_version_id") or listing.get("version_id")
    if not vid:
        raise HTTPException(status_code=404, detail="no version found")

    from app.core.database import fetch_one as _fetch_one
    version = _fetch_one(
        conn,
        "SELECT compatibility_status, compatibility_report_json FROM skill_versions WHERE skill_version_id = %s",
        (vid,),
    )
    if not version:
        raise HTTPException(status_code=404, detail="version not found")

    report = {}
    if version.get("compatibility_report_json"):
        try:
            report = json.loads(version["compatibility_report_json"])
        except (json.JSONDecodeError, TypeError):
            pass

    return ok({
        "version_id": vid,
        "compatibility_status": version.get("compatibility_status"),
        "report": report,
    })


# ─── User endpoints ──────────────────────────────────────────────────


@router.get("/listings", dependencies=[Depends(_require_feature_flag)])
def browse_listings(
    keyword: Optional[str] = Query(None),
    tag: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    include_all: bool = Query(False),
    current_user: CurrentUser = Depends(get_current_user),
    conn=Depends(get_db),
):
    """Browse published listings. Pass include_all=true with admin role to see all statuses."""
    if include_all and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="include_all requires admin role")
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
    current_user: CurrentUser = Depends(require_role("member")),
    conn=Depends(get_db),
):
    try:
        result = install_skill(
            conn, listing_id,
            user_id=current_user.user_id,
            pin_version=payload.pin_version,
            version_id=payload.version_id,
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.put("/installs/{install_id}/switch-version", dependencies=[Depends(_require_feature_flag)])
def switch_version_endpoint(
    install_id: str,
    payload: SwitchVersionRequest,
    current_user: CurrentUser = Depends(require_role("member")),
    conn=Depends(get_db),
):
    """Switch an installed skill to a different version."""
    try:
        result = switch_version(conn, install_id, payload.version_id, user_id=current_user.user_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.delete("/installs/{install_id}", dependencies=[Depends(_require_feature_flag)])
def uninstall_skill_endpoint(
    install_id: str,
    current_user: CurrentUser = Depends(require_role("member")),
    conn=Depends(get_db),
):
    try:
        result = uninstall_skill(conn, install_id, user_id=current_user.user_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.get("/installs", dependencies=[Depends(_require_feature_flag)])
def list_user_installs(
    status: Optional[str] = Query(None),
    current_user: CurrentUser = Depends(require_role("member")),
    conn=Depends(get_db),
):
    rows = list_installs(conn, current_user.user_id, status=status)
    return ok(rows)
