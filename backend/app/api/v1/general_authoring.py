from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.routing import APIRoute
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from typing import Literal, Optional
from uuid import UUID

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.general_authoring import (
    AuthoringApplyRequest,
    AuthoringRevisionRequest,
    AuthoringTurnRequest,
    CreateAuthoringSessionRequest,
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
from app.services.general_authoring_session_service import (
    brief_options,
    apply_session,
    create_session,
    discard_session,
    get_session,
    run_turn,
)
from app.services.general_workflow_v2_service import (
    build_workflow_v2_catalog,
    workflow_v2_enabled,
)
from app.schemas.authoring_form import (AdoptRecordQuestionnaireRequest, CreateAuthoringFormRequest, UpdateAuthoringFormRequest, ReopenAuthoringFormRequest,
    PrepareAuthoringFormRequest, GenerateAuthoringFormRequest, WorkflowReturnContextRequest, CompleteWorkflowReturnRequest,
    BeginAuthoringFormAnalysisRequest, AnalyzeAuthoringFormTargetRequest, DraftFormFromTextRequest, DraftLightFromTextRequest,
    SaveBridgeRequest, StartBridgeGenerationRequest, PreviewBridgeRequest, SuggestBridgeReferencesRequest, SuggestBridgeMaterialsRequest, SuggestBridgeTargetsRequest)
from app.schemas.authoring_workspace import WorkspaceAction, WorkspaceCreate, WorkspaceDiagnosis, WorkspaceRun, WorkspaceUpdate
from app.schemas.authoring_writing import INVALID_WRITING_SOURCE_PRIORITIES
from app.services import authoring_form_compile_service as form_compile
from app.services import authoring_form_describe_service as form_describe
from app.services import authoring_assist_service as assist
from app.services import authoring_form_service as forms
from app.services import workflow_form_service as workflow_forms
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


@router.post('/forms/{form_draft_id}/workspace/actions')
def workspace_action_endpoint(form_draft_id: UUID, payload: WorkspaceAction, conn=Depends(get_db),
                              current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.authoring_workspace_actions import execute_action
    return _form_call(execute_action, conn, current_user, root_id=str(form_draft_id),
                      is_admin=current_user.is_admin, **payload.model_dump(mode='json'))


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


@router.get('/batch-flow/options')
def batch_flow_options_endpoint(conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.nl_batch_flow_service import options
    return ok(options(conn, user_id=current_user.user_id, is_admin=current_user.role == 'admin'))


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


class RequirementReviewRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)


class ShapeProposalRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    change_request: Optional[str] = Field(default=None, max_length=500)
    # The shape the author is editing now; a one-sentence change starts from it.
    shape: Optional[dict] = None


class ShapeConfirmRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    shape: dict
    group_confirmation: ConfirmQuestionGroupRequest | None = None


class AssistChoiceRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    key: str = Field(min_length=1, max_length=64)
    # apply / self / skip; null takes the choice back.
    choice: Optional[str] = None
    # Which look the choice answers (its "at"); a newer look in between refuses it.
    review_at: str = Field(min_length=1, max_length=40)
    expected_revision: Optional[int] = Field(default=None, ge=0)
    text: Optional[str] = Field(default=None, max_length=2000)
    revert_text: bool = False


class AssistUnderstandingRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)


class AssistTrialRoundsRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    rounds: list[dict]


def _assist_call(fn, conn, current_user, **kwargs):
    try:
        result = {'assist': fn(conn, user_id=current_user.user_id, **kwargs)}
        return ok(assist.redact_review_documents(conn, result, user_id=current_user.user_id, is_admin=current_user.role == 'admin'))
    except forms.AuthoringFormError as exc:
        raise HTTPException(status_code=exc.status_code, detail=getattr(exc, 'detail', exc.code)) from exc


@router.put('/forms/{form_draft_id}/assist/choice')
def assist_choice_endpoint(form_draft_id: UUID, payload: AssistChoiceRequest, conn=Depends(get_db),
                           current_user: CurrentUser = Depends(require_role('member'))):
    from app.services import authoring_assist_store as store
    if payload.expected_revision is not None and (payload.choice == "apply" or payload.revert_text):
        def change(conn, **kwargs):
            draft = store.change_adopted_text(conn, **kwargs)
            return dict(draft=draft, assist=draft.get('assist') or {})
        return _form_call(change, conn, current_user, form_draft_id=str(form_draft_id),
                          is_admin=current_user.role == 'admin', **payload.model_dump(exclude={'revert_text'}))
    return _assist_call(store.set_choice, conn, current_user, form_draft_id=str(form_draft_id),
                        key=payload.key, choice=payload.choice, review_at=payload.review_at, expected_revision=payload.expected_revision)


@router.put('/forms/{form_draft_id}/assist/understanding')
def assist_understanding_endpoint(form_draft_id: UUID, payload: AssistUnderstandingRequest, conn=Depends(get_db),
                                  current_user: CurrentUser = Depends(require_role('member'))):
    from app.services import authoring_assist_store as store
    return _assist_call(store.confirm_understanding, conn, current_user, form_draft_id=str(form_draft_id),
                        revision=payload.expected_revision)


@router.put('/forms/{form_draft_id}/assist/trial-rounds')
def assist_trial_rounds_endpoint(form_draft_id: UUID, payload: AssistTrialRoundsRequest, conn=Depends(get_db),
                                 current_user: CurrentUser = Depends(require_role('member'))):
    from app.services import authoring_assist_store as store
    return _assist_call(store.save_trial_rounds, conn, current_user, form_draft_id=str(form_draft_id),
                        rounds=payload.rounds, is_admin=current_user.role == 'admin')


class TrialDiagnoseRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    run_id: str = Field(min_length=8, max_length=64)
    kind: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=2000)


@router.post('/forms/{form_draft_id}/trial-diagnose')
def trial_diagnose_endpoint(form_draft_id: UUID, payload: TrialDiagnoseRequest | WorkspaceDiagnosis, conn=Depends(get_db),
                            current_user: CurrentUser = Depends(require_role('member'))):
    if isinstance(payload, WorkspaceDiagnosis):
        from app.services.authoring_workspace_service import diagnose_feedback
        return _form_call(diagnose_feedback, conn, current_user, root_id=str(form_draft_id),
                          is_admin=current_user.is_admin, **payload.model_dump(mode='json'))
    # Advice only: names a likely cause and a change; the author decides and reruns.
    from app.services import authoring_trial_diagnose_service as diagnosis
    return _form_call(diagnosis.diagnose, conn, current_user, form_draft_id=str(form_draft_id), run_id=payload.run_id,
                      feedback_kind=payload.kind, feedback_text=payload.text, is_admin=current_user.role == 'admin')


class ExampleRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    run_id: str = Field(min_length=8, max_length=64)
    label: str = Field(min_length=1, max_length=200)
    input: dict
    conclusion: str = Field(default='', max_length=100)
    note: str = Field(default='', max_length=1000)


@router.get('/forms/{form_draft_id}/examples')
def list_examples_endpoint(form_draft_id: UUID, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    from app.services import authoring_examples_service as examples
    return _form_call(examples.list_examples, conn, current_user, form_draft_id=str(form_draft_id))


@router.post('/forms/{form_draft_id}/examples')
def save_example_endpoint(form_draft_id: UUID, payload: ExampleRequest, conn=Depends(get_db),
                          current_user: CurrentUser = Depends(require_role('member'))):
    from app.services import authoring_examples_service as examples
    return _form_call(examples.save_example, conn, current_user, form_draft_id=str(form_draft_id), run_id=payload.run_id,
                      label=payload.label, input=payload.input, conclusion=payload.conclusion, note=payload.note,
                      is_admin=current_user.role == 'admin')


@router.delete('/forms/{form_draft_id}/examples/{example_id}')
def archive_example_endpoint(form_draft_id: UUID, example_id: UUID, conn=Depends(get_db),
                             current_user: CurrentUser = Depends(require_role('member'))):
    from app.services import authoring_examples_service as examples
    return _form_call(examples.archive_example, conn, current_user, form_draft_id=str(form_draft_id), example_id=str(example_id))


@router.post('/forms/{form_draft_id}/requirement-review')
def requirement_review_endpoint(form_draft_id: UUID, payload: RequirementReviewRequest, conn=Depends(get_db),
                                current_user: CurrentUser = Depends(require_role('member'))):
    # Advice only: writes nothing to the form; the look is kept beside it with the revision it saw.
    return _form_call(assist.review_form, conn, current_user, form_draft_id=str(form_draft_id),
                      expected_revision=payload.expected_revision, is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/shape-proposal')
def shape_proposal_endpoint(form_draft_id: UUID, payload: ShapeProposalRequest, conn=Depends(get_db),
                            current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(assist.propose_form_shape, conn, current_user, form_draft_id=str(form_draft_id),
                      expected_revision=payload.expected_revision, change_request=payload.change_request,
                      shape=payload.shape, is_admin=current_user.role == 'admin')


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


from app.schemas.authoring_form import SaveDecisionRequest, AnswerDecisionQuestionRequest, ConfirmDecisionRequest
from app.schemas.decision_authoring import RevisionRequest, ImportDecisionRequest, CalculateRequest, TrialConditionsRequest, RequestPackageDownload
from app.services import decision_authoring_service as decision_assist


@router.post('/forms/{form_draft_id}/decision/request-package/preview')
def request_package_preview_endpoint(form_draft_id: UUID, payload: RevisionRequest, conn=Depends(get_db),
                                     current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_assist.request_package_preview, conn, current_user, form_draft_id=str(form_draft_id),
                      **payload.model_dump(), is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/decision/request-package/download')
def request_package_download_endpoint(form_draft_id: UUID, payload: RequestPackageDownload, conn=Depends(get_db),
                                      current_user: CurrentUser = Depends(require_role('member'))):
    from fastapi.responses import Response
    try:
        content = decision_assist.download_request_package(conn, form_draft_id=str(form_draft_id),
            user_id=current_user.user_id, is_admin=current_user.role == 'admin', **payload.model_dump())
    except forms.AuthoringFormError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return Response(content, media_type='application/zip', headers={
        'Content-Disposition': 'attachment; filename="rule-request.zip"', 'Cache-Control': 'no-store'})


@router.post('/forms/{form_draft_id}/decision/import')
def import_decision_endpoint(form_draft_id: UUID, payload: ImportDecisionRequest, conn=Depends(get_db),
                             current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_assist.import_package, conn, current_user, form_draft_id=str(form_draft_id),
                      **payload.model_dump(), is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/decision/wait')
def wait_decision_endpoint(form_draft_id: UUID, payload: RevisionRequest, conn=Depends(get_db),
                           current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_assist.wait_for_package, conn, current_user, form_draft_id=str(form_draft_id),
                      **payload.model_dump(), is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/decision/calculate')
def calculate_decision_endpoint(form_draft_id: UUID, payload: CalculateRequest, conn=Depends(get_db),
                                current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_assist.calculate, conn, current_user, form_draft_id=str(form_draft_id),
                      **payload.model_dump(), is_admin=current_user.role == 'admin')


@router.put('/forms/{form_draft_id}/decision')
def save_decision_endpoint(form_draft_id: UUID, payload: SaveDecisionRequest, conn=Depends(get_db),
                           current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_assist.save, conn, current_user, form_draft_id=str(form_draft_id),
        expected_revision=payload.expected_revision, decision=payload.decision, questions=payload.questions,
        is_admin=current_user.role == 'admin')


@router.put('/forms/{form_draft_id}/decision/questions/{question_id}')
def answer_decision_endpoint(form_draft_id: UUID, question_id: str, payload: AnswerDecisionQuestionRequest, conn=Depends(get_db),
                             current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(forms.answer_decision_question, conn, current_user, form_draft_id=str(form_draft_id),
        question_id=question_id, **payload.model_dump(), is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/decision/confirm')
def confirm_decision_endpoint(form_draft_id: UUID, payload: ConfirmDecisionRequest, conn=Depends(get_db),
                              current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(forms.confirm_decision, conn, current_user, form_draft_id=str(form_draft_id),
        **payload.model_dump(), is_admin=current_user.role == 'admin')


from app.schemas.authoring_form import ReviewDecisionChapterRequest


@router.put('/forms/{form_draft_id}/decision/chapter-review')
def review_decision_chapter_endpoint(form_draft_id: UUID, payload: ReviewDecisionChapterRequest, conn=Depends(get_db),
                                    current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(forms.review_decision_chapter, conn, current_user, form_draft_id=str(form_draft_id),
        **payload.model_dump(), is_admin=current_user.role == 'admin')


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
        if method != 'get':
            row = forms._owned(conn, kwargs['form_draft_id'], current_user.user_id)
            forms.require_independent_entry(conn, row, row['form_json'])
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


# Actual-material review uses PR3 host results; these endpoints never call a model.
from app.schemas.decision_authoring import TrialVersionRequest, TrialReviewRequest, TrialExampleRequest, AcceptExampleRequest
from app.services import decision_trial_authoring_service as decision_trials


@router.post('/forms/{form_draft_id}/decision/trial-conditions')
def decision_trial_conditions_endpoint(form_draft_id: UUID, payload: TrialConditionsRequest, conn=Depends(get_db),
                                      current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_trials.trial_conditions, conn, current_user, form_draft_id=str(form_draft_id),
                      **payload.model_dump(), is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/decision/trials/{run_id}/comparison')
def decision_trial_comparison_endpoint(form_draft_id: UUID, run_id: UUID, payload: TrialVersionRequest,
                                       conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_trials.compare_trials, conn, current_user, form_draft_id=str(form_draft_id),
        run_id=str(run_id), **payload.model_dump(), is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/decision/trial-data')
def decision_trial_data_endpoint(form_draft_id: UUID, payload: TrialVersionRequest, conn=Depends(get_db),
                                 current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_trials.trial_data, conn, current_user, form_draft_id=str(form_draft_id),
                      **payload.model_dump(), is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/decision/trials/{run_id}/review')
def decision_trial_review_endpoint(form_draft_id: UUID, run_id: UUID, payload: TrialReviewRequest, conn=Depends(get_db),
                                   current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_trials.review_trial, conn, current_user, form_draft_id=str(form_draft_id), run_id=str(run_id),
                      **payload.model_dump(), is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/decision/trials/{run_id}/example')
def decision_trial_example_endpoint(form_draft_id: UUID, run_id: UUID, payload: TrialExampleRequest, conn=Depends(get_db),
                                    current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_trials.save_example, conn, current_user, form_draft_id=str(form_draft_id), run_id=str(run_id),
                      **payload.model_dump(), is_admin=current_user.role == 'admin')


@router.post('/forms/{form_draft_id}/decision/examples/recompute')
def decision_examples_recompute_endpoint(form_draft_id: UUID, payload: TrialVersionRequest, conn=Depends(get_db),
                                         current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_trials.recompute_examples, conn, current_user, form_draft_id=str(form_draft_id), **payload.model_dump())


@router.post('/forms/{form_draft_id}/decision/examples/{example_id}/accept')
def decision_example_accept_endpoint(form_draft_id: UUID, example_id: UUID, payload: AcceptExampleRequest, conn=Depends(get_db),
                                     current_user: CurrentUser = Depends(require_role('member'))):
    return _form_call(decision_trials.accept_example, conn, current_user, form_draft_id=str(form_draft_id),
                      example_id=str(example_id), **payload.model_dump())
