from __future__ import annotations

import logging
import urllib.parse
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse

from app.api.deps import get_current_user_short, get_db, require_role
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.general_tasks import GeneralTaskRequest
from app.services.general_task_service import create_general_task, get_general_task
from app.services.skill_result_view_service import general_task_reader_view
from app.services.general_run_event_service import list_general_run_events
from app.services.general_run_knowledge_source_service import (
    ERR_RUN_ACCESS_DENIED,
    ERR_RUN_NOT_FOUND,
    ERR_SOURCE_ACCESS_DENIED,
    ResolvedKnowledgeSource,
    resolve_general_run_knowledge_source,
)
from app.services.skill_run_router_service import map_general_task_error

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/general-tasks", tags=["general-tasks"])


def _general_tasks_compat_headers() -> dict[str, str]:
    return {
        "Deprecation": "true",
        "Link": '</api/v1/skill-runs>; rel="successor-version"',
    }


def _require_general_engine() -> None:
    """Feature flag gate — same pattern as market.py _require_feature_flag."""
    if not get_settings().feature_general_engine:
        raise HTTPException(status_code=404, detail="general engine feature is disabled")


@router.post("", dependencies=[Depends(_require_general_engine)])
def create_task_endpoint(
    payload: GeneralTaskRequest,
    response: Response,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    response.headers.update(_general_tasks_compat_headers())
    try:
        result = create_general_task(
            conn, payload.model_dump(),
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        mapped = map_general_task_error(exc)
        raise HTTPException(status_code=mapped.status_code, detail=mapped.detail) from exc
    return ok(result)


@router.get("/{run_id}", dependencies=[Depends(_require_general_engine)])
def get_task_endpoint(
    run_id: str,
    response: Response,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    response.headers.update(_general_tasks_compat_headers())
    # Phase 2: unified object access check
    from app.services.object_access_policy import check_object_read_access
    acl_error = check_object_read_access(
        conn, table_name="general_runs", id_column="run_id", id_value=run_id,
        user_id=current_user.user_id, role=current_user.role, owner_column="user_id", run_purpose="production_review",
    )
    if acl_error == "not_found":
        raise HTTPException(status_code=404, detail="general task not found")
    if acl_error:
        raise HTTPException(status_code=403, detail="access denied")

    try:
        result = get_general_task(conn, run_id, reader_user_id=current_user.user_id)
    except (HTTPException, ValueError, TypeError, KeyError, OSError) as exc:
        raise HTTPException(status_code=403, detail='主资料不可用') from exc
    if not result:
        raise HTTPException(status_code=404, detail="general task not found")
    return ok(general_task_reader_view(
        conn, result, user_id=current_user.user_id, role=current_user.role,
        technical_access=current_user.role == 'admin',
    ))


@router.get("/{run_id}/events", dependencies=[Depends(_require_general_engine)])
def get_task_events_endpoint(
    run_id: str,
    response: Response,
    after_seq: int = 0,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    response.headers.update(_general_tasks_compat_headers())
    from app.services.object_access_policy import check_object_read_access
    acl_error = check_object_read_access(
        conn, table_name="general_runs", id_column="run_id", id_value=run_id,
        user_id=current_user.user_id, role=current_user.role, owner_column="user_id",
    )
    if acl_error == "not_found":
        raise HTTPException(status_code=404, detail="general task not found")
    if acl_error:
        raise HTTPException(status_code=403, detail="access denied")
    if current_user.role != 'admin':
        raise HTTPException(403, '只有管理员可查看技术详情')
    return ok({"items": list_general_run_events(conn, run_id, after_seq=after_seq)})


# ─── Knowledge source preview ─────────────────────────────────────
#
# Both endpoints go through the same resolver, so the metadata a reader sees and
# the bytes they can fetch are authorized by one identical chain of checks.


def _resolve_knowledge_source(
    conn, *, run_id: str, source_ref: str, current_user: CurrentUser
) -> ResolvedKnowledgeSource:
    try:
        return resolve_general_run_knowledge_source(
            conn,
            run_id=run_id,
            source_ref=source_ref,
            user_id=current_user.user_id,
            role=current_user.role,
        )
    except ValueError as exc:
        code = str(exc)
        if code == ERR_RUN_NOT_FOUND:
            raise HTTPException(status_code=404, detail="general task not found") from exc
        if code in (ERR_RUN_ACCESS_DENIED, ERR_SOURCE_ACCESS_DENIED):
            raise HTTPException(status_code=403, detail="access denied") from exc
        # Everything else — not served by this run, ambiguous ref, stale locator,
        # missing document/file — is one indistinguishable 404 so a caller cannot
        # use the response to probe what exists.
        raise HTTPException(status_code=404, detail="knowledge source not found") from exc


def _build_download_disposition(original_name: str) -> str:
    """ASCII-safe filename plus RFC 5987 `filename*` for non-ASCII names."""
    try:
        original_name.encode("ascii")
        ascii_fallback = original_name
    except UnicodeEncodeError:
        ascii_fallback = f"document{Path(original_name).suffix or ''}"
    encoded = urllib.parse.quote(original_name)
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


@router.get(
    "/{run_id}/knowledge-sources/{source_ref}/meta",
    dependencies=[Depends(_require_general_engine)],
)
def get_knowledge_source_meta_endpoint(
    run_id: str,
    source_ref: str,
    response: Response,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    response.headers.update(_general_tasks_compat_headers())
    resolved = _resolve_knowledge_source(
        conn, run_id=run_id, source_ref=source_ref, current_user=current_user
    )
    response.headers["ETag"] = resolved.etag
    response.headers["Cache-Control"] = "private, no-cache"
    return ok(resolved.to_meta())


@router.get("/{run_id}/knowledge-sources/{source_ref}/citation-location", dependencies=[Depends(_require_general_engine)])
def get_run_citation_location(run_id: str, source_ref: str,
                              current_user: CurrentUser = Depends(get_current_user_short), geometry_only: bool = False):
    from app.api.deps import ROLE_HIERARCHY
    from app.core.database import get_conn
    from app.services.citation_location_service import prepare_for_view, citation_location

    if ROLE_HIERARCHY.get(current_user.role, -1) < ROLE_HIERARCHY["member"]:
        raise HTTPException(403, "requires member role")
    with get_conn() as conn:
        resolved = _resolve_knowledge_source(conn, run_id=run_id, source_ref=source_ref, current_user=current_user)
        citation = prepare_for_view(conn, resolved.citation_pointer or {}, current_user, resolved=resolved)
        conn.rollback()
    return citation_location(citation, geometry_only=geometry_only)


@router.get(
    "/{run_id}/knowledge-sources/{source_ref}/download",
    dependencies=[Depends(_require_general_engine)],
)
def download_knowledge_source_endpoint(
    run_id: str,
    source_ref: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    resolved = _resolve_knowledge_source(
        conn, run_id=run_id, source_ref=source_ref, current_user=current_user
    )
    headers = _general_tasks_compat_headers()
    headers["Cache-Control"] = "private, no-cache"
    headers["ETag"] = resolved.etag
    headers["X-Source-File-Sha256"] = str(resolved.file_sha256 or "").removeprefix("sha256:")
    headers["Content-Disposition"] = _build_download_disposition(resolved.original_name)
    return FileResponse(
        path=str(resolved.file_path),
        media_type=resolved.content_type,
        headers=headers,
    )
