from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.routing import APIRoute
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from typing import Literal
from uuid import UUID

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.general_authoring import (
    ExperimentalAgentAuthoringDraftCreateRequest,
    ExperimentalAgentAuthoringRunCreateRequest,
    ExperimentalAgentAuthoringSessionCreateRequest,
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
)
from app.schemas.authoring_form import (AdoptRecordQuestionnaireRequest, CreateAuthoringFormRequest, UpdateAuthoringFormRequest, ReopenAuthoringFormRequest,
    PrepareAuthoringFormRequest, GenerateAuthoringFormRequest,
    DraftFormFromTextRequest, DraftLightFromTextRequest,
    SaveBridgeRequest, StartBridgeGenerationRequest, PreviewBridgeRequest, SuggestBridgeReferencesRequest, SuggestBridgeMaterialsRequest, SuggestBridgeTargetsRequest)
from app.schemas.authoring_workspace import WorkspaceAction, WorkspaceCreate, WorkspaceDiagnosis, WorkspaceRun, WorkspaceUpdate
from app.schemas.authoring_writing import INVALID_WRITING_SOURCE_PRIORITIES
from app.services import authoring_form_compile_service as form_compile
from app.services import authoring_form_describe_service as form_describe
from app.services import authoring_assist_service as assist
from app.services import authoring_form_service as forms
from app.schemas.authoring_questions import ConfirmQuestionRequest, CompleteQuestionnaireRequest, ConfirmQuestionGroupRequest

_FORM_DRAFT_ID_ADAPTER = TypeAdapter(UUID)


def _questionnaire_action_guard(request: Request, conn=Depends(get_db),
                                current_user: CurrentUser = Depends(require_role('member'))):
    raw_draft_id = request.path_params.get('form_draft_id')
    if not raw_draft_id:
        return
    try:
        draft_id = _FORM_DRAFT_ID_ADAPTER.validate_python(raw_draft_id)
    except ValidationError:
        # Let the route's UUID parameter return its usual validation response.
        return
    suffix = request.url.path.split('/forms/' + raw_draft_id, 1)[-1]
    try:
        row = forms._owned(conn, str(draft_id), current_user.user_id)
        if (row.get('assist_json') or {}).get('workspace_source'):
            raise forms.AuthoringFormError('form_not_found', 404)
        if suffix in {'', '/record-questionnaire', '/creation-route', '/shape-confirm', '/complete', '/bridge/generation'} or (suffix.startswith(('/questions/', '/question-groups/')) and suffix.endswith('/confirm')):
            return
        if suffix in {'/bridge', '/bridge/candidates', '/bridge/preview', '/bridge/reference-suggestions', '/bridge/material-suggestions', '/bridge/target-suggestions', '/prepare', '/generate'}:
            from app.services.authoring_light import is_light
            if forms.is_question_form(row) and is_light(row['form_json']['authoring_questions']):
                # Each handler validates the persisted complete checkpoint.
                return
        forms.reject_question_form(row)
    except forms.AuthoringFormError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


class _QuestionnaireValidationRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()
        async def handler(request):
            try:
                return await original(request)
            except RequestValidationError as exc:
                if any(error['type'] == INVALID_WRITING_SOURCE_PRIORITIES
                        or ('writing_section_source_priorities' in error['loc'] and error['type'] != 'extra_forbidden')
                        for error in exc.errors()):
                    return JSONResponse(status_code=422, content={'detail': INVALID_WRITING_SOURCE_PRIORITIES})
                # FastAPI's default error echoes invalid input. An unpaired
                # surrogate then makes the error response itself fail UTF-8.
                try:
                    body = await request.json()
                except ValueError:
                    raise exc
                new_flow = isinstance(body, dict) and (body.get('authoring_flow') == 'questions_v1'
                    or isinstance(body.get('form'), dict) and 'authoring_questions' in body['form'])
                if new_flow or '/bridge' in request.url.path or '/questions/' in request.url.path or '/question-groups/' in request.url.path or request.url.path.endswith('/complete'):
                    return JSONResponse(status_code=422, content={'detail': {'code': 'questionnaire_input_invalid',
                        'message': '填写内容的格式、字符或容量未通过检查；已保存的草稿保持不变。'}})
                raise
        return handler


router = APIRouter(prefix="/general-authoring", tags=["general-authoring"], route_class=_QuestionnaireValidationRoute,
                   dependencies=[Depends(_questionnaire_action_guard)])


@router.get('/forms/{form_draft_id}/bridge')
def get_bridge_endpoint(form_draft_id: UUID, source_id: str | None = None, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_runtime_bridge import get_bridge
    return _form_call(get_bridge, conn, current_user, form_draft_id=str(form_draft_id), source_id=source_id, is_admin=current_user.is_admin)


@router.put('/forms/{form_draft_id}/bridge')
def save_bridge_endpoint(form_draft_id: UUID, payload: SaveBridgeRequest, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_runtime_bridge import save_bridge
    return _form_call(save_bridge, conn, current_user, form_draft_id=str(form_draft_id), payload=payload.model_dump(mode='json'), is_admin=current_user.is_admin)


@router.get('/forms/{form_draft_id}/bridge/generation')
def get_bridge_generation_endpoint(form_draft_id: UUID, conn=Depends(get_db),
                                   current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_bridge_generation_service import get_generation
    return _form_call(get_generation, conn, current_user, form_draft_id=str(form_draft_id), is_admin=current_user.is_admin)


@router.post('/forms/{form_draft_id}/bridge/generation', status_code=202)
def start_bridge_generation_endpoint(form_draft_id: UUID, payload: StartBridgeGenerationRequest, conn=Depends(get_db),
                                     current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_bridge_generation_service import start_generation
    return _form_call(start_generation, conn, current_user, form_draft_id=str(form_draft_id),
        is_admin=current_user.is_admin, **payload.model_dump())


@router.post('/forms/{form_draft_id}/bridge/reference-suggestions')
def suggest_bridge_references_endpoint(form_draft_id: UUID, payload: SuggestBridgeReferencesRequest, conn=Depends(get_db), current_user: CurrentUser=Depends(require_role('member'))):
    from app.services.authoring_runtime_bridge import suggest_bridge_references
    return _form_call(suggest_bridge_references,conn,current_user,form_draft_id=str(form_draft_id),
        payload=payload.model_dump(mode='json'),is_admin=current_user.is_admin)


@router.post('/forms/{form_draft_id}/bridge/material-suggestions')
def suggest_bridge_materials_endpoint(form_draft_id: UUID, payload: SuggestBridgeMaterialsRequest, conn=Depends(get_db), current_user: CurrentUser=Depends(require_role('member'))):
    from app.services.authoring_runtime_bridge import suggest_bridge_materials
    return _form_call(suggest_bridge_materials,conn,current_user,form_draft_id=str(form_draft_id),
        payload=payload.model_dump(mode='json'),is_admin=current_user.is_admin)


@router.post('/forms/{form_draft_id}/bridge/target-suggestions')
def suggest_bridge_targets_endpoint(form_draft_id: UUID, payload: SuggestBridgeTargetsRequest, conn=Depends(get_db), current_user: CurrentUser=Depends(require_role('member'))):
    from app.services.authoring_runtime_bridge import suggest_bridge_targets
    return _form_call(suggest_bridge_targets, conn, current_user, form_draft_id=str(form_draft_id),
        payload=payload.model_dump(mode='json'), is_admin=current_user.is_admin)


@router.get('/forms/{form_draft_id}/bridge/candidates')
def bridge_candidates_endpoint(form_draft_id: UUID, source_id: str, version_id: UUID, search: str = Query('', max_length=1000),
                               page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), conn=Depends(get_db),
                               current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_runtime_bridge import candidates
    return _form_call(candidates, conn, current_user, form_draft_id=str(form_draft_id), source_id=source_id, version_id=str(version_id),
        search=search, page=page, page_size=page_size, is_admin=current_user.is_admin)


@router.post('/forms/{form_draft_id}/bridge/preview')
def bridge_preview_endpoint(form_draft_id: UUID, payload: PreviewBridgeRequest, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_runtime_bridge import preview
    return _form_call(preview, conn, current_user, form_draft_id=str(form_draft_id), payload=payload.model_dump(mode='json'), is_admin=current_user.is_admin)

# Form persistence uses the router's existing Skill Studio feature gate and
# member role; no model-readiness/session/experimental flag is required.


def _form_call(fn, conn, current_user, **kwargs):
    try:
        result = fn(conn, user_id=current_user.user_id, **kwargs)
        return ok(assist.redact_review_documents(conn, result, user_id=current_user.user_id,
                                                is_admin=current_user.role == 'admin') if isinstance(result, dict) else result)
    except HTTPException:
        raise
    except forms.AuthoringFormError as exc:
        raise HTTPException(status_code=exc.status_code, detail=getattr(exc, 'detail', exc.code)) from exc
    except Exception as exc:
        _raise_session_error(exc)


@router.post("/forms")
def create_form_endpoint(payload: CreateAuthoringFormRequest, conn=Depends(get_db),
                         current_user: CurrentUser = Depends(require_role("member"))):
    return _form_call(forms.create_form, conn, current_user,
                      create_request_id=str(payload.create_request_id), form=payload.form,
                      authoring_flow=payload.authoring_flow,
                      is_admin=current_user.role == "admin")


@router.post('/forms/workspaces')
def create_workspace_endpoint(payload: WorkspaceCreate, conn=Depends(get_db),
                              current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_workspace_service import create_workspace
    return _form_call(create_workspace, conn, current_user, create_request_id=str(payload.create_request_id),
                      adapter_key=payload.adapter_key, form=payload.form, is_admin=current_user.is_admin)


@router.put('/forms/{form_draft_id}/workspace')
def update_workspace_endpoint(form_draft_id: UUID, payload: WorkspaceUpdate, conn=Depends(get_db),
                              current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_workspace_service import update_workspace
    args = payload.model_dump(mode='json', exclude={'form'}, exclude_unset=True)
    return _form_call(update_workspace, conn, current_user, root_id=str(form_draft_id),
                      form=payload.form, is_admin=current_user.is_admin, **args)


@router.post('/forms/{form_draft_id}/workspace/runs')
async def run_workspace_endpoint(form_draft_id: UUID, payload: WorkspaceRun, conn=Depends(get_db),
                                 current_user: CurrentUser = Depends(require_role('member'))):
    from app.api.v1.skill_test import _require_saved_version_preview, _saved_version_preview_headers
    from app.services.authoring_workspace_service import start_attempt
    _require_saved_version_preview()
    try:
        response, run_id = await start_attempt(conn, root_id=str(form_draft_id), actor=current_user,
                                               **payload.model_dump(mode='json'))
    except forms.AuthoringFormError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except HTTPException:
        raise
    except Exception as exc:
        _raise_session_error(exc)
    return response if response is not None else JSONResponse(ok({'run_id': run_id}),
                                                    headers=_saved_version_preview_headers(run_id))


@router.post('/forms/{form_draft_id}/workspace/revision-preview')
def preview_workspace_revision_endpoint(form_draft_id: UUID, payload: WorkspaceRun, conn=Depends(get_db),
                                        current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_workspace_service import prepare_revision_preview
    return _form_call(prepare_revision_preview, conn, current_user, root_id=str(form_draft_id),
                      is_admin=current_user.is_admin, **payload.model_dump(mode='json'))


@router.post('/forms/{form_draft_id}/workspace/actions')
def workspace_action_endpoint(form_draft_id: UUID, payload: WorkspaceAction, conn=Depends(get_db),
                              current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_workspace_actions import execute_action
    return _form_call(execute_action, conn, current_user, root_id=str(form_draft_id),
                      is_admin=current_user.is_admin, **payload.model_dump(mode='json'))


@router.post('/forms/{form_draft_id}/workspace/report-template')
def upload_report_template(form_draft_id: UUID, expected_workspace_revision: int,
                           outline: Literal['single', 'batch'], file: UploadFile = File(...),
                           conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.compatibility_scanner import MAX_SINGLE_FILE_BYTES
    from app.services.report_blueprint_workspace import save_template

    return _form_call(save_template, conn, current_user, root_id=str(form_draft_id),
        expected_workspace_revision=expected_workspace_revision, outline=outline,
        filename=file.filename or '', data=file.file.read(MAX_SINGLE_FILE_BYTES + 1), is_admin=current_user.is_admin)


@router.get('/forms/{form_draft_id}/workspace/report/{run_id}')
def report_trial(form_draft_id: UUID, run_id: UUID, conn=Depends(get_db),
                 current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.report_blueprint_workspace import preview
    try:
        return JSONResponse(ok(preview(conn, str(form_draft_id), str(run_id), current_user)),
                            headers={'Cache-Control': 'private, no-store'})
    except forms.AuthoringFormError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@router.post('/forms/{form_draft_id}/workspace/report/{run_id}/prose')
def report_trial_prose(form_draft_id: UUID, run_id: UUID, expected_workspace_revision: int, conn=Depends(get_db),
                       current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.report_blueprint_workspace import regenerate
    try:
        return JSONResponse(ok(regenerate(conn, str(form_draft_id), str(run_id), current_user, expected_workspace_revision)),
                            headers={'Cache-Control': 'private, no-store'})
    except forms.AuthoringFormError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@router.get('/forms/{form_draft_id}/workspace/report/{run_id}/word')
def report_trial_word(form_draft_id: UUID, run_id: UUID, conn=Depends(get_db),
                     current_user: CurrentUser = Depends(require_role('member'))):
    from app.api.v1.skill_runs import report_word_response
    from app.services.report_blueprint_word import WordTemplateError
    from app.services.report_blueprint_workspace import trial_word

    try:
        return report_word_response(trial_word(conn, str(form_draft_id), str(run_id), current_user))
    except forms.AuthoringFormError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except (OSError, WordTemplateError) as exc:
        raise HTTPException(409, 'Word 模板无法读取。') from exc


class BatchReportPreviewRequest(BaseModel):
    outline: dict | None = None
    expected_workspace_revision: int | None = None


@router.post('/forms/{form_draft_id}/workspace/report/{run_id}/batch')
def report_trial_batch(form_draft_id: UUID, run_id: UUID, payload: BatchReportPreviewRequest,
                       conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.report_blueprint_workspace import batch_preview

    try:
        view = batch_preview(conn, str(form_draft_id), str(run_id), current_user, raw=payload.outline,
                             generate_revision=payload.expected_workspace_revision)
        return JSONResponse(ok(view), headers={'Cache-Control': 'private, no-store'})
    except forms.AuthoringFormError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@router.get("/forms")
def list_forms_endpoint(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                        conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("member"))):
    return _form_call(forms.list_forms, conn, current_user, page=page, page_size=page_size, is_admin=current_user.role == 'admin')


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


@router.post('/forms/light-draft-from-text')
def draft_light_from_text_endpoint(payload: DraftLightFromTextRequest, conn=Depends(get_db),
                                   current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_light import draft_from_text
    return _form_call(draft_from_text, conn, current_user, text=payload.text,
                      suggest_standard_sources=payload.suggest_standard_sources)


@router.get('/forms/bridge-availability')
def bridge_availability_endpoint(conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    # Same read-only approval owner as Bridge; never expose runtime defaults,
    # credentials, or a second flag that can drift from the generation gate.
    from app.services.packet_v2_contract import authoring_bridge_runtime
    try:
        authoring_bridge_runtime(conn, user_id=current_user.user_id, is_admin=current_user.is_admin)
    except forms.AuthoringFormError as exc:
        if exc.code != 'bridge_runtime_approval_required':
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
        return ok({'available': False, 'reason': exc.code})
    return ok({'available': True})


@router.get("/forms/{form_draft_id}")
def get_form_endpoint(form_draft_id: UUID, conn=Depends(get_db),
                      current_user: CurrentUser = Depends(require_role("member"))):
    return _form_call(forms.get_form, conn, current_user, form_draft_id=str(form_draft_id), is_admin=current_user.role == 'admin')


@router.put("/forms/{form_draft_id}")
def update_form_endpoint(form_draft_id: UUID, payload: UpdateAuthoringFormRequest, conn=Depends(get_db),
                         current_user: CurrentUser = Depends(require_role("member"))):
    return _form_call(forms.update_form, conn, current_user, form_draft_id=str(form_draft_id),
                      expected_revision=payload.expected_revision, form=payload.form, preview_run_id=payload.preview_run_id,
                      request_id=payload.request_id, questionnaire_edits=payload.questionnaire_edits,
                      is_admin=current_user.role == "admin")


@router.post('/forms/{form_draft_id}/record-questionnaire')
def adopt_record_questionnaire_endpoint(form_draft_id: UUID, payload: AdoptRecordQuestionnaireRequest, conn=Depends(get_db),
                                        current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(forms.adopt_record_questionnaire, conn, current_user, form_draft_id=str(form_draft_id),
                      expected_revision=payload.expected_revision, is_admin=current_user.is_admin)


class CreationRouteRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0)
    route: Literal['single', 'batch']


@router.post('/forms/{form_draft_id}/creation-route')
def switch_creation_route_endpoint(form_draft_id: UUID, payload: CreationRouteRequest,
                                  conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(forms.switch_creation_route, conn, current_user, form_draft_id=str(form_draft_id),
                      is_admin=current_user.role == 'admin', **payload.model_dump())


@router.post('/forms/{form_draft_id}/questions/{question_id}/confirm')
def confirm_question_endpoint(form_draft_id: UUID, question_id: UUID, payload: ConfirmQuestionRequest,
                              conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(forms.confirm_question, conn, current_user, form_draft_id=str(form_draft_id),
        question_id=str(question_id), payload=payload.model_dump(), is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/complete')
def complete_questionnaire_endpoint(form_draft_id: UUID, payload: CompleteQuestionnaireRequest,
                                    conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(forms.complete_question_form, conn, current_user, form_draft_id=str(form_draft_id),
        payload=payload.model_dump(), is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/question-groups/{group_id}/confirm')
def confirm_question_group_endpoint(form_draft_id: UUID, group_id: str, payload: ConfirmQuestionGroupRequest,
                                    conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(forms.confirm_question_group, conn, current_user, form_draft_id=str(form_draft_id),
        group_id=group_id, payload=payload.model_dump(), is_admin=current_user.role == 'admin')


@router.delete("/forms/{form_draft_id}")
def archive_form_endpoint(form_draft_id: UUID, expected_revision: int = Query(..., ge=0), conn=Depends(get_db),
                          current_user: CurrentUser = Depends(require_role("member"))):
    return _form_call(forms.archive_form, conn, current_user, form_draft_id=str(form_draft_id),
                      expected_revision=expected_revision)


class ShapeConfirmRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    shape: dict
    group_confirmation: ConfirmQuestionGroupRequest | None = None


@router.post('/forms/{form_draft_id}/trial-diagnose')
def trial_diagnose_endpoint(form_draft_id: UUID, payload: WorkspaceDiagnosis, conn=Depends(get_db),
                            current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_workspace_service import diagnose_feedback
    return _form_call(diagnose_feedback, conn, current_user, root_id=str(form_draft_id),
                      is_admin=current_user.is_admin, **payload.model_dump(mode='json'))


@router.post('/forms/{form_draft_id}/shape-confirm')
def shape_confirm_endpoint(form_draft_id: UUID, payload: ShapeConfirmRequest, conn=Depends(get_db),
                           current_user: CurrentUser = Depends(require_role('member'))):
    from pydantic import ValidationError
    try:
        return _form_call(assist.confirm_form_shape, conn, current_user, form_draft_id=str(form_draft_id),
                          expected_revision=payload.expected_revision, shape=payload.shape,
                          **({'group_confirmation': payload.group_confirmation.model_dump()} if payload.group_confirmation else {}),
                          is_admin=current_user.role == 'admin')
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail='author_shape_invalid') from exc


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
        value in {"request_cancelled", "route_unavailable"}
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
    }:
        raise HTTPException(status_code=409, detail=reason) from exc
    if reason:
        if reason == 'candidate_invalid':
            # Validator details can contain prose, resource names or paths.
            # Only an exact host-owned capability identifier may leave here.
            from app.services.runtime_capability_catalog_service import public_capability_blocking
            blocking = public_capability_blocking(getattr(exc, 'detail', None))
            if blocking:
                raise HTTPException(status_code=422, detail={'code': reason, 'blocking': blocking}) from exc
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


# Actual-material review uses PR3 host results; these endpoints never call a model.


