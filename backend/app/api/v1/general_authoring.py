from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from uuid import UUID

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.general_authoring import (
    SkillBriefEditRequest,
    SkillBriefConfirmRequest,
    AuthoringApplyRequest,
    BundleAssetOperationRequest,
    AuthoringCandidateRequest,
    AuthoringRevisionRequest,
    AuthoringTurnRequest,
    CreateAuthoringSessionRequest,
    GenerateAuthoringDraftRequest,
    ExperimentalAgentAuthoringDraftCreateRequest,
    ExperimentalAgentAuthoringRunCreateRequest,
    ExperimentalAgentAuthoringSessionCreateRequest,
    RevisionRequest,
    UpdateAuthoringDraftRequest,
)
from app.core.general_authoring_limits import AUTHORING_MESSAGE_TOO_LONG
from app.core.config import get_settings
from app.core.database import fetch_one
from app.services.agent_authoring_revision_service import (
    AgentAuthoringError,
    create_authoring_draft,
    owned_authoring_draft,
)
from app.services.agent_runtime_node_client import AgentRuntimeNodeClient
from app.services.agent_session_binding_service import AgentBindingError, provision_run, provision_session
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
    brief_options,
    operate_bundle_asset,
    edit_brief,
    confirm_brief,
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
from app.schemas.authoring_form import (CreateAuthoringFormRequest, UpdateAuthoringFormRequest, ReopenAuthoringFormRequest,
    PrepareAuthoringFormRequest, GenerateAuthoringFormRequest, WorkflowReturnContextRequest, CompleteWorkflowReturnRequest,
    BeginAuthoringFormAnalysisRequest, AnalyzeAuthoringFormTargetRequest, DraftFormFromTextRequest)
from app.services import authoring_form_compile_service as form_compile
from app.services import authoring_form_describe_service as form_describe
from app.services import authoring_form_service as forms
from app.services import workflow_form_service as workflow_forms

router = APIRouter(prefix="/general-authoring", tags=["general-authoring"])

# Form persistence uses the router's existing Skill Studio feature gate and
# member role; no model-readiness/session/experimental flag is required.


def _form_call(fn, conn, current_user, **kwargs):
    try:
        return ok(fn(conn, user_id=current_user.user_id, **kwargs))
    except forms.AuthoringFormError as exc:
        raise HTTPException(status_code=exc.status_code, detail=getattr(exc, 'detail', exc.code)) from exc
    except Exception as exc:
        _raise_session_error(exc)


@router.post("/forms")
def create_form_endpoint(payload: CreateAuthoringFormRequest, conn=Depends(get_db),
                         current_user: CurrentUser = Depends(require_role("member"))):
    return _form_call(forms.create_form, conn, current_user,
                      create_request_id=str(payload.create_request_id), form=payload.form,
                      is_admin=current_user.role == "admin")


@router.get("/forms")
def list_forms_endpoint(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                        conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("member"))):
    return _form_call(forms.list_forms, conn, current_user, page=page, page_size=page_size)


@router.post('/forms/reopen')
def reopen_form_endpoint(payload: ReopenAuthoringFormRequest, conn=Depends(get_db),
                         current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(forms.reopen_version_form, conn, current_user, skill_id=payload.skill_id,
                      version_id=payload.version_id, create_request_id=str(payload.create_request_id),
                      is_admin=current_user.role == 'admin')


@router.post('/forms/draft-from-text')
def draft_form_from_text_endpoint(payload: DraftFormFromTextRequest, conn=Depends(get_db),
                                  current_user: CurrentUser = Depends(require_role('member'))):
    # Suggestion only, before any draft exists: no form id/revision; writes no form or
    # authoring draft (the platform model-call audit record is still kept).
    return _form_call(form_describe.draft_form_from_text, conn, current_user, text=payload.text)


@router.get("/forms/{form_draft_id}")
def get_form_endpoint(form_draft_id: UUID, conn=Depends(get_db),
                      current_user: CurrentUser = Depends(require_role("member"))):
    return _form_call(forms.get_form, conn, current_user, form_draft_id=str(form_draft_id), is_admin=current_user.role == 'admin')


@router.put("/forms/{form_draft_id}")
def update_form_endpoint(form_draft_id: UUID, payload: UpdateAuthoringFormRequest, conn=Depends(get_db),
                         current_user: CurrentUser = Depends(require_role("member"))):
    return _form_call(forms.update_form, conn, current_user, form_draft_id=str(form_draft_id),
                      expected_revision=payload.expected_revision, form=payload.form, preview_run_id=payload.preview_run_id,
                      is_admin=current_user.role == "admin")


@router.delete("/forms/{form_draft_id}")
def archive_form_endpoint(form_draft_id: UUID, expected_revision: int = Query(..., ge=0), conn=Depends(get_db),
                          current_user: CurrentUser = Depends(require_role("member"))):
    return _form_call(forms.archive_form, conn, current_user, form_draft_id=str(form_draft_id),
                      expected_revision=expected_revision)


@router.post('/forms/{form_draft_id}/prepare')
def prepare_form_endpoint(form_draft_id: UUID, payload: PrepareAuthoringFormRequest, conn=Depends(get_db),
                          current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(form_compile.prepare_form, conn, current_user, form_draft_id=str(form_draft_id),
                      is_admin=current_user.role == 'admin', **payload.model_dump())


@router.post('/forms/{form_draft_id}/generate')
def generate_form_endpoint(form_draft_id: UUID, payload: GenerateAuthoringFormRequest, conn=Depends(get_db),
                           current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(form_compile.generate_form, conn, current_user, form_draft_id=str(form_draft_id),
                      is_admin=current_user.role == 'admin', **payload.model_dump())


@router.post('/forms/{form_draft_id}/workflow-return-context')
def workflow_return_context_endpoint(form_draft_id: UUID, payload: WorkflowReturnContextRequest,
    conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(workflow_forms.create_return_context, conn, current_user, form_draft_id=str(form_draft_id),
        is_admin=current_user.role == 'admin', **payload.model_dump())


@router.post('/forms/{form_draft_id}/workflow-return-context/{context_id}/complete')
def complete_workflow_return_endpoint(form_draft_id: UUID, context_id: UUID, payload: CompleteWorkflowReturnRequest,
    conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(workflow_forms.complete_return_context, conn, current_user,
        form_draft_id=str(form_draft_id), context_id=str(context_id), is_admin=current_user.role == 'admin', **payload.model_dump())

def _analysis_call(method, conn, current_user, **kwargs):
    from app.services.authoring_form_analysis_service import AuthoringFormAnalysisService
    try:
        return ok(getattr(AuthoringFormAnalysisService(), method)(conn,
            user_id=current_user.user_id, is_admin=current_user.role == 'admin', **kwargs))
    except forms.AuthoringFormError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except DraftNotFound as exc:
        raise HTTPException(status_code=404, detail='analysis_expired') from exc
    except Exception as exc:
        _raise_session_error(exc)


@router.post('/forms/{form_draft_id}/analyses')
def begin_form_analysis_endpoint(form_draft_id: UUID, payload: BeginAuthoringFormAnalysisRequest,
                                 conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    return _analysis_call('begin', conn, current_user, form_draft_id=str(form_draft_id), **payload.model_dump())


@router.post('/forms/{form_draft_id}/analyses/{analysis_id}/targets')
def analyze_form_target_endpoint(form_draft_id: UUID, analysis_id: str, payload: AnalyzeAuthoringFormTargetRequest,
                                 conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    return _analysis_call('analyze_target', conn, current_user, form_draft_id=str(form_draft_id),
                          analysis_id=analysis_id, **payload.model_dump())


@router.get('/forms/{form_draft_id}/analyses/{analysis_id}')
def get_form_analysis_endpoint(form_draft_id: UUID, analysis_id: str,
                               conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    return _analysis_call('get', conn, current_user, form_draft_id=str(form_draft_id), analysis_id=analysis_id)


@router.post('/forms/{form_draft_id}/analyses/{analysis_id}/cancel')
def cancel_form_analysis_endpoint(form_draft_id: UUID, analysis_id: str,
                                  conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    return _analysis_call('cancel', conn, current_user, form_draft_id=str(form_draft_id), analysis_id=analysis_id)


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
        if reason == 'resource_binding_invalid':
            raise HTTPException(status_code=422, detail=getattr(exc, 'detail', None) or str(exc)) from exc
        if getattr(exc, "detail", None) == AUTHORING_MESSAGE_TOO_LONG:
            raise HTTPException(status_code=422, detail=AUTHORING_MESSAGE_TOO_LONG) from exc
        raise HTTPException(status_code=422, detail=reason) from exc
    _raise_authoring_error(exc)


def _raise_experimental_agent_error(exc: Exception) -> None:
    code = getattr(exc, "code", None) or str(exc) or type(exc).__name__
    if isinstance(exc, AgentAuthoringError):
        raise HTTPException(status_code=exc.status_code, detail={"code": code}) from exc
    if isinstance(exc, AgentBindingError):
        status = 409 if code in {
            "agent_authoring_session_already_active",
            "agent_session_binding_conflict",
            "agent_run_binding_conflict",
            "agent_run_provisioning_failed",
        } else 422
        raise HTTPException(status_code=status, detail={"code": code}) from exc
    raise HTTPException(status_code=503, detail={"code": code}) from exc


def _require_agent_authoring_owner(conn, *, draft_id: str, current_user: CurrentUser) -> None:
    if not current_user.department:
        raise AgentAuthoringError("authoring_draft_department_required")
    owned_authoring_draft(
        conn,
        draft_id=draft_id,
        owner_user_id=current_user.user_id,
        owner_department_id=current_user.department,
    )


@router.post("/agent-runtime/experimental/drafts", include_in_schema=False)
def create_experimental_agent_draft_endpoint(
    payload: ExperimentalAgentAuthoringDraftCreateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        if not current_user.department:
            raise AgentAuthoringError("authoring_draft_department_required")
        return ok(create_authoring_draft(
            conn,
            create_request_id=payload.create_request_id,
            candidate_snapshot=payload.candidate_snapshot,
            owner_user_id=current_user.user_id,
            owner_department_id=current_user.department,
        ))
    except Exception as exc:  # noqa: BLE001
        _raise_experimental_agent_error(exc)


@router.post("/agent-runtime/experimental/drafts/{draft_id}/sessions", include_in_schema=False)
def create_experimental_agent_session_endpoint(
    draft_id: str,
    payload: ExperimentalAgentAuthoringSessionCreateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    node: AgentRuntimeNodeClient | None = None
    try:
        _require_agent_authoring_owner(conn, draft_id=draft_id, current_user=current_user)
        node = AgentRuntimeNodeClient()
        binding = provision_session(
            request_id=payload.request_id,
            session_id=payload.session_id,
            subject_user_id=current_user.user_id,
            department_id=str(current_user.department),
            resource_kind="authoring_draft",
            resource_id=draft_id,
            runtime_profile="authoring_revision_v1",
            node=node,
            allow_authoring=bool(
                get_settings().agent_runtime_enabled
                and get_settings().agent_runtime_experimental_authoring_enabled
            ),
        )
        return ok({
            "session_id": str(binding["session_id"]),
            "runtime_profile": str(binding["runtime_profile"]),
            "binding_state": str(binding["state"]),
            "draft_id": draft_id,
        })
    except Exception as exc:  # noqa: BLE001
        _raise_experimental_agent_error(exc)
    finally:
        if node is not None:
            node.close()


@router.post("/agent-runtime/experimental/sessions/{session_id}/runs", include_in_schema=False)
def create_experimental_agent_run_endpoint(
    session_id: str,
    payload: ExperimentalAgentAuthoringRunCreateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    node: AgentRuntimeNodeClient | None = None
    try:
        settings = get_settings()
        if not settings.agent_runtime_enabled or not settings.agent_runtime_experimental_authoring_enabled:
            raise AgentAuthoringError("agent_experimental_authoring_forbidden", status_code=403)
        binding = fetch_one(
            conn,
            """
            SELECT * FROM agent_session_bindings
            WHERE session_id = %s AND state = 'active'
              AND subject_user_id = %s AND department_id = %s
              AND resource_kind = 'authoring_draft'
              AND runtime_profile = 'authoring_revision_v1'
            """,
            (session_id, current_user.user_id, current_user.department),
        )
        if binding is None:
            raise AgentAuthoringError("agent_authoring_session_not_found", status_code=404)
        node = AgentRuntimeNodeClient()
        result = provision_run(
            body={
                "run_id": payload.run_id,
                "session_id": session_id,
                "initial_messages": [{
                    "role": "user",
                    "content": payload.message,
                    "timestamp": payload.message_timestamp_ms,
                }],
                "prepare_request_id": payload.prepare_request_id,
            },
            allowed_tools=["authoring.draft.get", "authoring.draft.revise"],
            max_effect="draft_write",
            grant_expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
            node=node,
        )
        return ok(result)
    except Exception as exc:  # noqa: BLE001
        _raise_experimental_agent_error(exc)
    finally:
        if node is not None:
            node.close()


@router.get("/readiness")
def get_authoring_readiness(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    return ok(session_readiness(conn))


@router.get("/workflow-v2/catalog")
def get_workflow_v2_catalog_endpoint(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Member-safe projection of the V2 node registry.

    The catalog carries labels, ports, config schemas and the stable error
    vocabulary only — never validator hooks, executor keys or any host id.
    While the feature flag is off the endpoint does not exist.
    """
    if not workflow_v2_enabled():
        raise HTTPException(status_code=404, detail="workflow_v2_disabled")
    return ok(build_workflow_v2_catalog(conn, user_id=_current_user.user_id, role=_current_user.role))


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

    from app.services.runtime_capability_catalog_service import catalog_operation_view
    return ok(catalog_operation_view(conn, user_id=_current_user.user_id, role=_current_user.role))


@router.get("/brief-options")
def brief_options_endpoint(conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("member"))):
    try:
        return ok(brief_options(conn, user_id=current_user.user_id, is_admin=current_user.role == "admin"))
    except Exception as exc:
        _raise_session_error(exc)


@router.put("/sessions/{session_id}/brief")
def edit_brief_endpoint(session_id: str, payload: SkillBriefEditRequest, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("member"))):
    try:
        return ok(edit_brief(conn, session_id=session_id, payload=payload.model_dump(), user_id=current_user.user_id, is_admin=current_user.role == "admin"))
    except Exception as exc:
        _raise_session_error(exc)


@router.post("/sessions/{session_id}/brief/confirm")
def confirm_brief_endpoint(session_id: str, payload: SkillBriefConfirmRequest, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("member"))):
    try:
        return ok(confirm_brief(conn, session_id=session_id, payload=payload.model_dump(), user_id=current_user.user_id, is_admin=current_user.role == "admin"))
    except Exception as exc:
        _raise_session_error(exc)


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


@router.post('/sessions/{session_id}/bundle-assets/operations')
def bundle_asset_operation_endpoint(session_id: str, payload: BundleAssetOperationRequest,
    conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    try:
        return ok(operate_bundle_asset(conn, session_id=session_id, payload=payload.model_dump(),
            user_id=current_user.user_id, is_admin=current_user.role == 'admin'))
    except Exception as exc:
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
                brief_review_hash=payload.brief_review_hash,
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
