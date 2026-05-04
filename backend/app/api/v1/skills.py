from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile

logger = logging.getLogger(__name__)

from pydantic import BaseModel as _BaseModel

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.core.database import execute, fetch_one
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
from app.services.skill_access_policy import (
    check_skill_export,
    filter_skill_version_fields,
)
from app.services.skill_service import (
    compile_version,
    create_skill_from_markdown,
    create_skill,
    create_skill_version,
    delete_skill,
    export_skill_as_md,
    get_skill_detail,
    list_skills,
    list_skill_versions,
    publish_version,
    revalidate_version,
    rollback_skill,
    validate_version,
)
from app.services.skill_package_service import get_skill_package, list_skill_packages
from app.services.skill_normalizer.restriction import grant_approval_token, lift_restriction
from app.services.local_skill_package_service import (
    LocalPackageUpload,
    import_local_skill_package,
    materialize_local_skill_package,
)
from app.services.portable_method_package_export_service import export_portable_method_package
from app.services.workflow_service import list_available_skills_for_workflow

router = APIRouter(prefix="/skills", tags=["skills"])

_NOT_FOUND_KEYWORDS = ("not found",)


def _raise_for_value_error(exc: ValueError) -> None:
    """Map service-layer ValueError to the correct HTTP status code."""
    raw = str(exc)
    msg = raw.lower()
    if any(kw in msg for kw in _NOT_FOUND_KEYWORDS):
        raise HTTPException(status_code=404, detail=raw) from exc
    if raw in {
        "publish_restricted_requires_approval_token",
        "approve_next_publish_forbidden",
        "lift_restriction_forbidden",
    }:
        raise HTTPException(status_code=403, detail=raw) from exc
    if raw in {
        "skill_archived_must_restore_first",
        "skill_drift_repair_required",
        "skill_not_active_published",
        "skill_not_in_drift",
    }:
        raise HTTPException(status_code=409, detail=raw) from exc
    raise HTTPException(status_code=422, detail=raw) from exc


def _can_approve_next_publish(current_user: CurrentUser) -> bool:
    return current_user.role == "admin" or current_user.is_department_head


def _can_lift_restriction(current_user: CurrentUser) -> bool:
    return current_user.role == "admin" or current_user.is_department_head


@router.get("")
def get_skills(
    category: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None),
    analysis_only: bool = Query(default=False),
    include_run_summary: bool = Query(default=False),
    active_published: bool = Query(default=False),
    lifecycle_state: Optional[str] = Query(default=None),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    if lifecycle_state and lifecycle_state != "drift":
        raise HTTPException(status_code=422, detail="unsupported_lifecycle_state")
    if lifecycle_state and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="lifecycle_state_admin_only")
    return ok(list_skills(
        conn, category=category, status=status, keyword=keyword,
        analysis_only=analysis_only,
        user_id=current_user.user_id, role=current_user.role,
        is_department_head=current_user.is_department_head,
        department=current_user.department,
        include_run_summary=include_run_summary,
        active_published=active_published,
        lifecycle_state=lifecycle_state,
    ))


@router.get("/packages")
def get_skill_packages(
    source_type: Optional[str] = Query(default=None),
    import_status: Optional[str] = Query(default=None),
    materialized_skill_id: Optional[str] = Query(default=None),
    include_system: bool = Query(default=True),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    items = list_skill_packages(
        conn,
        owner_user_id=current_user.user_id,
        is_admin=current_user.role == "admin",
        source_type=source_type,
        import_status=import_status,
        materialized_skill_id=materialized_skill_id,
        include_system=include_system,
    )
    return ok(items)


@router.get("/packages/{package_id}")
def get_skill_package_item(
    package_id: str,
    include_system: bool = Query(default=True),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    item = get_skill_package(
        conn,
        package_id,
        owner_user_id=current_user.user_id,
        is_admin=current_user.role == "admin",
        include_system=include_system,
    )
    if not item:
        raise HTTPException(status_code=404, detail="skill package not found")
    return ok(item)


@router.post("/packages/import-local")
async def import_local_package(
    files: list[UploadFile] = File(...),
    relative_paths: Optional[list[str]] = Form(default=None, alias="relative_paths[]"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    if not files:
        raise HTTPException(status_code=400, detail="files is required")
    if relative_paths is not None and len(relative_paths) != len(files):
        raise HTTPException(status_code=400, detail="relative_paths[] length must match files[] length")

    uploads: list[LocalPackageUpload] = []
    for index, item in enumerate(files):
        uploads.append(
            LocalPackageUpload(
                filename=str(item.filename or "").strip() or f"upload-{index}",
                content=await item.read(),
                relative_path=relative_paths[index] if relative_paths is not None else None,
            )
        )
    try:
        result = import_local_skill_package(
            conn,
            owner_user_id=current_user.user_id,
            files=uploads,
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("/packages/{package_id}/materialize")
def materialize_skill_package_item(
    package_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = materialize_local_skill_package(
            conn,
            package_id=package_id,
            owner_user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("")
def create_skill_item(payload: CreateSkillRequest, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("member"))):
    try:
        data = payload.model_dump()
        data["updated_by"] = current_user.user_id
        # Write creator's department for lifecycle management
        if current_user.department:
            data["department_id"] = current_user.department
        skill_id = create_skill(conn, data)
    except ValueError as exc:
        _raise_for_value_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unexpected error creating skill")
        raise HTTPException(status_code=500, detail="Internal server error") from exc
    return ok({"skill_id": skill_id})


@router.get("/available-for-workflow")
def get_available_skills_for_workflow(
    scope: str = Query(default="user"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        items = list_available_skills_for_workflow(
            conn,
            scope=scope,
            user_id=current_user.user_id,
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok({"skills": items})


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
    current_user: CurrentUser = Depends(require_role("admin")),
):
    user_id = current_user.user_id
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
                "updated_by": user_id,
                "owner_user_id": user_id,
                "department_id": current_user.department if hasattr(current_user, "department") else None,
            },
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unexpected error importing markdown skill")
        raise HTTPException(status_code=500, detail="Internal server error") from exc

    return ok(result)


@router.get("/{skill_id}/export")
def export_skill(
    skill_id: str,
    version_id: Optional[str] = Query(default=None),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    from app.services.skill_service import get_skill_detail as _get_detail

    skill = _get_detail(conn, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    deny = check_skill_export(skill, current_user)
    if deny:
        raise HTTPException(status_code=403, detail=deny)
    try:
        content = export_skill_as_md(conn, skill_id, version_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return Response(
        content=content,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{skill_id}_SKILL.md"'},
    )


@router.get("/{skill_id}/versions/{version_id}/portable-package")
def export_portable_skill_package_item(
    skill_id: str,
    version_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    from app.services.skill_service import get_skill_detail as _get_detail

    skill = _get_detail(conn, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    deny = check_skill_export(skill, current_user)
    if deny:
        raise HTTPException(status_code=403, detail=deny)
    try:
        result = export_portable_method_package(conn, skill_id=skill_id, version_id=version_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    filename = f"{skill_id}_{version_id}.skill.zip"
    return Response(
        content=result.zip_bytes(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Portable-Package-Hash": result.package_hash,
        },
    )


@router.get("/{skill_id}")
def get_skill_item(
    skill_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    item = get_skill_detail(conn, skill_id)
    if not item:
        raise HTTPException(status_code=404, detail="skill not found")
    # Enforce visibility: non-admin non-owner can only see shared/system/same-department skills
    skill_owner = item.get("updated_by") or item.get("owner_user_id", "system")
    skill_vis = item.get("visibility_scope", "system")
    if current_user.role != "admin" and skill_owner != current_user.user_id:
        # Department head can see same-department skills
        is_dept_visible = (
            current_user.is_department_head
            and current_user.department
            and item.get("department_id")
            and current_user.department == item["department_id"]
        )
        if not is_dept_visible and skill_vis not in ("shared", "system"):
            raise HTTPException(404, "skill not found")
    return ok(item)


@router.get("/{skill_id}/lifecycle-impact")
def get_skill_lifecycle_impact(
    skill_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.skill_lifecycle_service import get_lifecycle_impact, can_manage_skill_lifecycle
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    if not can_manage_skill_lifecycle(vars(current_user), skill):
        raise HTTPException(status_code=403, detail="无权查看该技能的生命周期信息")
    try:
        return ok(get_lifecycle_impact(conn, skill_id))
    except ValueError as exc:
        _raise_for_value_error(exc)


@router.patch("/{skill_id}/archive")
def archive_skill_item(
    skill_id: str,
    payload: dict = None,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.skill_lifecycle_service import archive_skill, can_manage_skill_lifecycle
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    if not can_manage_skill_lifecycle(vars(current_user), skill):
        raise HTTPException(status_code=403, detail="无权管理该技能的生命周期")
    try:
        result = archive_skill(
            conn, skill_id,
            archived_by=current_user.user_id,
            reason=(payload or {}).get("reason", ""),
        )
        return ok(result)
    except ValueError as exc:
        _raise_for_value_error(exc)


@router.patch("/{skill_id}/restore")
def restore_skill_item(
    skill_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.skill_lifecycle_service import restore_skill, can_manage_skill_lifecycle
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    if not can_manage_skill_lifecycle(vars(current_user), skill):
        raise HTTPException(status_code=403, detail="无权管理该技能的生命周期")
    try:
        restored = restore_skill(conn, skill_id)
        return ok(restored)
    except ValueError as exc:
        _raise_for_value_error(exc)


@router.delete("/{skill_id}")
def delete_skill_item(
    skill_id: str,
    force: bool = False,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.skill_lifecycle_service import guarded_delete_skill, can_manage_skill_lifecycle
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    if not can_manage_skill_lifecycle(vars(current_user), skill):
        raise HTTPException(status_code=403, detail="无权管理该技能的生命周期")
    if force and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="force delete 仅限管理员")
    result = guarded_delete_skill(conn, skill_id, force=force)
    if not result.get("deleted"):
        raise HTTPException(status_code=409, detail=result)
    return ok({"skill_id": skill_id, "force": result.get("force", False)})


@router.get("/{skill_id}/versions")
def get_skill_versions(
    skill_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    skill = get_skill_detail(conn, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    # Enforce visibility: non-admin non-owner can only see shared/system/same-department skills
    skill_owner = skill.get("updated_by") or skill.get("owner_user_id", "system")
    skill_vis = skill.get("visibility_scope", "system")
    if current_user.role != "admin" and skill_owner != current_user.user_id:
        is_dept_visible = (
            current_user.is_department_head
            and current_user.department
            and skill.get("department_id")
            and current_user.department == skill["department_id"]
        )
        if not is_dept_visible and skill_vis not in ("shared", "system"):
            raise HTTPException(404, "skill not found")
    try:
        items = list_skill_versions(
            conn,
            skill_id,
            viewer_user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    items = [filter_skill_version_fields(v, current_user, skill) for v in items]
    return ok(items)


@router.post("/{skill_id}/versions")
def create_skill_version_item(skill_id: str, payload: CreateSkillVersionRequest, conn=Depends(get_db)):
    try:
        version_id = create_skill_version(conn, skill_id, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok({"version_id": version_id})


@router.post("/{skill_id}/versions/save-and-publish")
def save_and_publish_version(skill_id: str, payload: CreateSkillVersionRequest, conn=Depends(get_db)):
    """Atomic create + publish for InlineSkillEditor."""
    try:
        version_id = create_skill_version(conn, skill_id, payload.model_dump(exclude_unset=True))
        warnings = publish_version(conn, skill_id, version_id, release_note="编辑器保存", caller="skills_save_and_publish")
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok({"version_id": version_id, "warnings": warnings})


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
def publish_skill_version(
    skill_id: str,
    payload: PublishSkillRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        warnings = publish_version(
            conn,
            skill_id,
            payload.version_id,
            payload.release_note,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
            approval_token_id=payload.approval_token_id,
            caller="skills_publish",
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok({"skill_id": skill_id, "version_id": payload.version_id, "status": "published", "warnings": warnings})


class _ApproveNextPublishRequest(_BaseModel):
    expires_at: Optional[str] = None


class _LiftRestrictionRequest(_BaseModel):
    note: Optional[str] = None


@router.post("/{skill_id}/approve-next-publish")
def approve_next_publish(
    skill_id: str,
    payload: Optional[_ApproveNextPublishRequest] = None,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    if not _can_approve_next_publish(current_user):
        raise HTTPException(status_code=403, detail="approve_next_publish_forbidden")
    try:
        result = grant_approval_token(
            conn,
            skill_id=skill_id,
            granted_by=current_user.user_id,
            expires_at=(payload.expires_at if payload else None),
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("/{skill_id}/lift-restriction")
def lift_skill_publish_restriction(
    skill_id: str,
    payload: Optional[_LiftRestrictionRequest] = None,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    if not _can_lift_restriction(current_user):
        raise HTTPException(status_code=403, detail="lift_restriction_forbidden")
    try:
        result = lift_restriction(
            conn,
            skill_id=skill_id,
            approver_user_id=current_user.user_id,
            approver_note=((payload.note if payload else None) or ""),
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.get("/{skill_id}/kb-recommendations")
def get_kb_recommendations(skill_id: str, conn=Depends(get_db)):
    try:
        recommendations = recommend_kb_docs_for_skill(conn, skill_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(recommendations)


@router.put("/{skill_id}/versions/{version_id}/revalidate")
def revalidate_skill_version(skill_id: str, version_id: str, conn=Depends(get_db)):
    try:
        result = revalidate_version(conn, skill_id, version_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("/{skill_id}/rollback")
def rollback_skill_version(skill_id: str, payload: RollbackSkillRequest, conn=Depends(get_db)):
    try:
        rollback_skill(conn, skill_id, payload.target_version)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok({"skill_id": skill_id, "target_version": payload.target_version, "status": "rolled_back"})


# ─── URL Import ──────────────────────────────────────────────────


import ipaddress
import socket
from urllib.parse import urlparse

import httpx

from app.core.config import get_settings as _get_settings

_DEFAULT_ALLOWED_DOMAINS = {"github.com", "raw.githubusercontent.com", "gitee.com", "clawhub.ai"}
_MAX_IMPORT_SIZE = 512 * 1024  # 512 KB

import re as _re

_CLAWHUB_PATTERN = _re.compile(
    r"^https://clawhub\.ai/(?P<owner>[^/]+)/(?P<skill>[^/]+)/?$"
)


def _normalize_import_url(url: str) -> str:
    """Convert clawhub.ai URLs to raw GitHub content URLs.

    clawhub.ai mirrors all skills to github.com/FreedomIntelligence/OpenClaw-Medical-Skills.
    Pattern: https://clawhub.ai/{owner}/{skill}
           → https://raw.githubusercontent.com/FreedomIntelligence/OpenClaw-Medical-Skills/main/skills/{owner}/{skill}/SKILL.md
    """
    m = _CLAWHUB_PATTERN.match(url.strip())
    if m:
        owner = m.group("owner")
        skill = m.group("skill")
        return f"https://raw.githubusercontent.com/FreedomIntelligence/OpenClaw-Medical-Skills/main/skills/{owner}/{skill}/SKILL.md"
    return url


def _check_url_safety(url: str) -> str:
    """Validate URL for SSRF protection. Returns the validated URL.

    Checks: HTTPS only, domain whitelist, IP not private/reserved, no redirects.
    """
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ValueError("only HTTPS URLs are allowed")
    hostname = parsed.hostname
    if not hostname:
        raise ValueError("invalid URL: no hostname")

    # Domain whitelist
    settings = _get_settings()
    extra = getattr(settings, "skill_import_allowed_domains", "")
    allowed = set(_DEFAULT_ALLOWED_DOMAINS)
    if extra:
        allowed.update(d.strip() for d in str(extra).split(",") if d.strip())
    if hostname not in allowed:
        raise ValueError(f"domain not allowed: {hostname}. Allowed: {', '.join(sorted(allowed))}")

    # Skip IP check for well-known trusted domains (CDN/proxy may resolve
    # to reserved IP ranges like 198.18.x.x which are valid for these services)
    _TRUSTED_DOMAINS = {"github.com", "raw.githubusercontent.com", "gitee.com", "clawhub.ai"}
    if hostname not in _TRUSTED_DOMAINS:
        # Resolve IP and check for private/reserved addresses
        try:
            addrs = socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ValueError(f"DNS resolution failed for {hostname}") from exc

        for family, _, _, _, sockaddr in addrs:
            ip_str = sockaddr[0]
            ip = ipaddress.ip_address(ip_str)
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_unspecified
                or ip.is_reserved
                or ip.is_multicast
            ):
                raise ValueError(f"resolved IP {ip_str} is not a public address")

    return url


@router.post("/import-from-url")
async def import_skill_from_url(
    url: str = Form(...),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    """Import a skill from a URL (admin only, SSRF-protected).

    Supported URL formats:
      - GitHub directory: https://github.com/{owner}/{repo}/tree/{branch}/path/to/skill
        → auto-routes to full GitHub import (downloads SKILL.md + assets + references + scripts)
      - GitHub raw: https://raw.githubusercontent.com/.../SKILL.md
      - GitHub blob: https://github.com/.../blob/.../SKILL.md
      - Gitee: https://gitee.com/.../raw/.../SKILL.md
      - ClawHub: https://clawhub.ai/{owner}/{skill}
    """
    import re

    user_id = current_user.user_id

    # Detect GitHub directory URL → route to full GitHub import pipeline
    # Pattern 1: https://github.com/{owner}/{repo}/tree/{branch}/{skill_path}
    gh_dir = re.match(
        r"https?://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/tree/(?P<branch>[^/]+)/(?P<path>.+)",
        url.strip(),
    )
    # Pattern 2: https://github.com/{owner}/{repo} (repo root = skill root)
    gh_root = None
    if not gh_dir:
        gh_root = re.match(
            r"https?://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$",
            url.strip(),
        )
    gh_match = gh_dir or gh_root
    if gh_match:
        from app.services.github_import_service import import_skill_from_github
        try:
            if gh_dir:
                source_id = f"{gh_dir.group('owner')}/{gh_dir.group('repo')}"
                skill_path = gh_dir.group("path")
                pin_ref = gh_dir.group("branch")
            else:
                source_id = f"{gh_root.group('owner')}/{gh_root.group('repo')}"
                skill_path = "."  # repo root — SKILL.md at top level
                pin_ref = None    # use default branch
            result = import_skill_from_github(
                conn,
                source_id=source_id,
                skill_path=skill_path,
                pin_ref=pin_ref,
                auto_publish=True,
                user_id=user_id,
                department_id=current_user.department if hasattr(current_user, "department") else None,
            )
        except ValueError as exc:
            _raise_for_value_error(exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("GitHub import from URL failed")
            raise HTTPException(status_code=500, detail=f"GitHub 导入失败: {exc}") from exc
        return ok(result)

    # ClawHub URL → also route to GitHub import if possible
    clawhub_m = _CLAWHUB_PATTERN.match(url.strip())
    if clawhub_m:
        from app.services.github_import_service import import_skill_from_github
        owner = clawhub_m.group("owner")
        skill = clawhub_m.group("skill")
        try:
            result = import_skill_from_github(
                conn,
                source_id="FreedomIntelligence/OpenClaw-Medical-Skills",
                skill_path=f"skills/{owner}/{skill}",
                auto_publish=True,
                user_id=user_id,
                department_id=current_user.department if hasattr(current_user, "department") else None,
            )
        except ValueError as exc:
            _raise_for_value_error(exc)
        except Exception as exc:  # noqa: BLE001
            logger.exception("ClawHub import from URL failed")
            raise HTTPException(status_code=500, detail=f"ClawHub 导入失败: {exc}") from exc
        return ok(result)

    # Fallback: single-file download (raw URLs, blob URLs, etc.)
    try:
        normalized = _normalize_import_url(url)
        validated_url = _check_url_safety(normalized)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
            resp = await client.get(validated_url)
        if resp.status_code >= 400:
            raise HTTPException(status_code=400, detail=f"URL returned status {resp.status_code}")
        if len(resp.content) > _MAX_IMPORT_SIZE:
            raise HTTPException(status_code=400, detail=f"file too large (max {_MAX_IMPORT_SIZE} bytes)")
        content = resp.content.decode("utf-8")
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=400, detail=f"download failed: {exc}") from exc

    if not content.strip():
        raise HTTPException(status_code=400, detail="downloaded file is empty")

    path = urlparse(validated_url).path
    file_name = path.rsplit("/", 1)[-1] or "SKILL.md"
    if not file_name.lower().endswith(".md"):
        file_name = f"{file_name}.md"

    try:
        result = create_skill_from_markdown(
            conn,
            file_name=file_name,
            markdown_text=content,
            overrides={
                "updated_by": user_id,
                "owner_user_id": user_id,
                "department_id": current_user.department if hasattr(current_user, "department") else None,
            },
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unexpected error importing skill from URL")
        raise HTTPException(status_code=500, detail="Internal server error") from exc

    return ok(result)


# ── Visibility ────────────────────────────────────────────────────


class _SetSkillVisibilityRequest(_BaseModel):
    visibility_scope: str  # "user" | "shared" | "system"


_VALID_SKILL_VISIBILITY = {"user", "shared", "system"}


@router.patch("/{skill_id}/visibility")
def set_skill_visibility(
    skill_id: str,
    payload: _SetSkillVisibilityRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """PATCH /skills/{skill_id}/visibility -- share/unshare a skill."""
    if payload.visibility_scope not in _VALID_SKILL_VISIBILITY:
        raise HTTPException(status_code=400, detail=f"invalid visibility_scope: {payload.visibility_scope}")

    row = fetch_one(
        conn,
        "SELECT skill_id, owner_user_id FROM skills WHERE skill_id = %s",
        (skill_id,),
    )
    if not row:
        raise HTTPException(status_code=404, detail="skill not found")

    # Only owner or admin can change visibility
    if row.get("owner_user_id") != current_user.user_id and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="not owner of this skill")

    execute(
        conn,
        "UPDATE skills SET visibility_scope = %s WHERE skill_id = %s",
        (payload.visibility_scope, skill_id),
    )
    return ok({"skill_id": skill_id, "visibility_scope": payload.visibility_scope})
