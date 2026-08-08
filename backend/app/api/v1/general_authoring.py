from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.general_authoring import (
    AuthoringApplyRequest,
    AuthoringCandidateRequest,
    AuthoringRevisionRequest,
    AuthoringTurnRequest,
    CreateAuthoringSessionRequest,
    GenerateAuthoringDraftRequest,
    RevisionRequest,
    UpdateAuthoringDraftRequest,
)
from app.services.general_authoring_draft_store import (
    DraftAccessDenied,
    DraftConflict,
    DraftNotFound,
    DraftStoreUnavailable,
    GeneralAuthoringDraftStore,
)
from app.services.general_authoring_service import (
    apply_authoring_draft,
    generate_authoring_draft,
    update_authoring_draft,
)
from app.services.general_authoring_session_service import (
    apply_session,
    authoring_readiness as session_readiness,
    cancel_turn,
    create_session,
    discard_session,
    get_session,
    run_turn,
    submit_candidate,
    undo_session,
)
from app.services.general_workflow_v2_service import (
    build_workflow_v2_catalog,
    workflow_v2_enabled,
)
from app.services.managed_external_connection_service import build_operation_catalog

router = APIRouter(prefix="/general-authoring", tags=["general-authoring"])

_PRIVATE_AUTHORING_FIELDS = frozenset({
    "owner_user_id",
    "authoring_model",
    "apply_lease_expires_at",
    "created_at",
    "updated_at",
})


def _public_authoring_payload(value: dict) -> dict:
    """Project Redis-internal state to the member-safe public contract."""
    return {key: item for key, item in value.items() if key not in _PRIVATE_AUTHORING_FIELDS}


def _raise_authoring_error(exc: Exception) -> None:
    if isinstance(exc, (DraftNotFound, DraftAccessDenied)):
        raise HTTPException(status_code=404, detail="authoring draft not found") from exc
    if isinstance(exc, DraftConflict):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, DraftStoreUnavailable) or str(exc) == "draft_store_unavailable":
        raise HTTPException(status_code=503, detail="draft_store_unavailable") from exc
    value = str(exc)
    if value in {"resource_not_accessible", "resource_not_ready"}:
        raise HTTPException(status_code=422, detail=value) from exc
    if (
        value in {"request_cancelled", "route_unavailable", "authoring_model_unqualified"}
        or "exact task route" in value
    ):
        raise HTTPException(status_code=409, detail=value) from exc
    raise HTTPException(status_code=422, detail=value or type(exc).__name__) from exc


def _raise_session_error(exc: Exception) -> None:
    """Map session failures to the frozen reason codes."""
    if isinstance(exc, DraftNotFound):
        raise HTTPException(status_code=404, detail="session_expired") from exc
    if isinstance(exc, DraftAccessDenied):
        raise HTTPException(status_code=404, detail="resource_access_denied") from exc
    if isinstance(exc, DraftConflict):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, DraftStoreUnavailable):
        raise HTTPException(status_code=503, detail="draft_store_unavailable") from exc
    reason = getattr(exc, "reason_code", None)
    if reason in {
        "revision_conflict",
        "turn_in_progress",
        "apply_in_progress",
        "request_conflict",
        "base_version_conflict",
        "authoring_route_changed",
        "route_unavailable",
        "authoring_model_unqualified",
    }:
        raise HTTPException(status_code=409, detail=reason) from exc
    if reason:
        raise HTTPException(status_code=422, detail=reason) from exc
    _raise_authoring_error(exc)


@router.get("/readiness")
def get_authoring_readiness(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    return ok(session_readiness(conn))


@router.get("/workflow-v2/catalog")
def get_workflow_v2_catalog_endpoint(
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Member-safe projection of the V2 node registry.

    The catalog carries labels, ports, config schemas and the stable error
    vocabulary only — never validator hooks, executor keys or any host id.
    While the feature flag is off the endpoint does not exist.
    """
    if not workflow_v2_enabled():
        raise HTTPException(status_code=404, detail="workflow_v2_disabled")
    return ok(build_workflow_v2_catalog())


@router.get("/external-operation-catalog")
def get_external_operation_catalog_endpoint(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Member-safe projection of the managed external operation catalog.

    Authors and the authoring model only ever see business names, read/write
    effect and field contracts for operations that are active on a connection
    that is active and freshly checked. Address, auth type, secret state and
    revision internals never appear here, so a model cannot invent a target and
    a member cannot read the information centre's credentials configuration.
    """

    return ok(build_operation_catalog(conn))


@router.post("/sessions")
def create_session_endpoint(
    payload: CreateAuthoringSessionRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(
            create_session(
                conn,
                payload=payload.model_dump(),
                user_id=current_user.user_id,
                is_admin=current_user.role == "admin",
            )
        )
    except Exception as exc:  # noqa: BLE001
        _raise_session_error(exc)


@router.get("/sessions/{session_id}")
def get_session_endpoint(
    session_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(get_session(conn, session_id=session_id, user_id=current_user.user_id))
    except Exception as exc:  # noqa: BLE001
        _raise_session_error(exc)


@router.post("/sessions/{session_id}/turns")
def run_turn_endpoint(
    session_id: str,
    payload: AuthoringTurnRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(
            run_turn(
                conn,
                session_id=session_id,
                turn_id=payload.turn_id,
                expected_revision=payload.expected_revision,
                message=payload.message,
                user_id=current_user.user_id,
                is_admin=current_user.role == "admin",
            )
        )
    except Exception as exc:  # noqa: BLE001
        _raise_session_error(exc)


@router.post("/sessions/{session_id}/turns/{turn_id}/cancel")
def cancel_turn_endpoint(
    session_id: str,
    turn_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(cancel_turn(conn, session_id=session_id, turn_id=turn_id, user_id=current_user.user_id))
    except Exception as exc:  # noqa: BLE001
        _raise_session_error(exc)


@router.put("/sessions/{session_id}/candidate")
def submit_candidate_endpoint(
    session_id: str,
    payload: AuthoringCandidateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(
            submit_candidate(
                conn,
                session_id=session_id,
                expected_revision=payload.expected_revision,
                candidate=payload.candidate,
                user_id=current_user.user_id,
                is_admin=current_user.role == "admin",
            )
        )
    except Exception as exc:  # noqa: BLE001
        _raise_session_error(exc)


@router.post("/sessions/{session_id}/undo")
def undo_session_endpoint(
    session_id: str,
    payload: AuthoringRevisionRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(
            undo_session(
                conn,
                session_id=session_id,
                expected_revision=payload.expected_revision,
                user_id=current_user.user_id,
            )
        )
    except Exception as exc:  # noqa: BLE001
        _raise_session_error(exc)


@router.post("/sessions/{session_id}/discard")
def discard_session_endpoint(
    session_id: str,
    payload: AuthoringRevisionRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(
            discard_session(
                conn,
                session_id=session_id,
                expected_revision=payload.expected_revision,
                user_id=current_user.user_id,
            )
        )
    except Exception as exc:  # noqa: BLE001
        _raise_session_error(exc)


@router.post("/sessions/{session_id}/apply")
def apply_session_endpoint(
    session_id: str,
    payload: AuthoringApplyRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        return ok(
            apply_session(
                conn,
                session_id=session_id,
                expected_revision=payload.expected_revision,
                apply_request_id=payload.apply_request_id,
                user_id=current_user.user_id,
                is_admin=current_user.role == "admin",
            )
        )
    except Exception as exc:  # noqa: BLE001
        _raise_session_error(exc)


@router.post("/drafts/generate")
def generate_draft_endpoint(
    payload: GenerateAuthoringDraftRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        draft = generate_authoring_draft(
            conn,
            payload=payload,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except Exception as exc:  # mapped to stable API semantics below
        _raise_authoring_error(exc)
    return ok(_public_authoring_payload(draft))


@router.get("/requests/{request_id}")
def get_request_endpoint(
    request_id: str,
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = GeneralAuthoringDraftStore().get_request(
            user_id=current_user.user_id,
            request_id=request_id,
        )
    except Exception as exc:
        _raise_authoring_error(exc)
    return ok(_public_authoring_payload(result))


@router.post("/requests/{request_id}/cancel")
def cancel_request_endpoint(
    request_id: str,
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = GeneralAuthoringDraftStore().cancel_request(
            user_id=current_user.user_id,
            request_id=request_id,
        )
    except Exception as exc:
        _raise_authoring_error(exc)
    return ok(_public_authoring_payload(result))


@router.get("/drafts/{draft_id}")
def get_draft_endpoint(
    draft_id: str,
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = GeneralAuthoringDraftStore().get_draft(
            user_id=current_user.user_id,
            draft_id=draft_id,
        )
    except Exception as exc:
        _raise_authoring_error(exc)
    return ok(_public_authoring_payload(result))


@router.put("/drafts/{draft_id}")
def update_draft_endpoint(
    draft_id: str,
    payload: UpdateAuthoringDraftRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = update_authoring_draft(
            conn,
            draft_id=draft_id,
            payload=payload,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except Exception as exc:
        _raise_authoring_error(exc)
    return ok(_public_authoring_payload(result))


@router.post("/drafts/{draft_id}/discard")
def discard_draft_endpoint(
    draft_id: str,
    payload: RevisionRequest,
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = GeneralAuthoringDraftStore().discard_draft(
            user_id=current_user.user_id,
            draft_id=draft_id,
            revision=payload.revision,
        )
    except Exception as exc:
        _raise_authoring_error(exc)
    return ok(_public_authoring_payload(result))


@router.post("/drafts/{draft_id}/apply")
def apply_draft_endpoint(
    draft_id: str,
    payload: RevisionRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = apply_authoring_draft(
            conn,
            draft_id=draft_id,
            revision=payload.revision,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except Exception as exc:
        _raise_authoring_error(exc)
    return ok(_public_authoring_payload(result))
