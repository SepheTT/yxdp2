from __future__ import annotations

import copy
import hashlib
import json
import logging
import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile

logger = logging.getLogger(__name__)

from pydantic import BaseModel as _BaseModel
from pydantic import Field, ValidationError, field_validator

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.schemas.common import ok
from app.services.kb_service import recommend_kb_docs_for_skill
from app.schemas.skills import (
    UpdateAgentProductProfileRequest,
    CompileSkillRequest,
    CreateSkillRequest,
    CreateSkillVersionRequest,
    PublishSkillRequest,
    RollbackSkillRequest,
    UpdateDefaultAgentAutoSelectRequest,
    ValidateSkillRequest,
)
from app.services.agent_product_profile_service import (
    AgentProductProfileServiceError,
    read_agent_product_profile,
    save_agent_product_profile,
)
from app.services.skill_access_policy import (
    can_view_skill_detail,
    check_skill_export,
    check_skill_edit,
    filter_skill_version_fields,
)
from app.services.skill_service import (
    _assert_can_transition_to_published,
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
    set_default_agent_auto_select,
    validate_version,
)
from app.services.skill_package_service import (
    get_skill_package,
    list_skill_package_files,
    read_skill_package_file,
)
from app.services.skill_normalizer.restriction import grant_approval_token, lift_restriction
from app.services.skill_normalizer.publish_gate_errors import readiness_http_detail_for_publish_gate_error
from app.services.local_skill_package_service import (
    LocalPackageUpload,
    import_local_skill_package,
    materialize_local_skill_package,
)
from app.services.remote_skill_package_service import stage_remote_skill_package
from app.services.compatibility_scanner import MAX_BUNDLE_TOTAL_BYTES, MAX_SINGLE_FILE_BYTES
from app.services.skill_resources_service import SkillResourcesError, get_skill_resources
from app.services.workflow_service import list_available_skills_for_workflow
from app.skill_runtime.archetypes import (
    compile_decision_tree_blueprint,
    compile_weighted_scoring_blueprint,
    is_decision_tree_bundle,
    is_weighted_scoring_bundle,
)

router = APIRouter(prefix="/skills", tags=["skills"])


@router.get("/runtime-capability-catalog")
def runtime_capability_catalog(conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("member"))):
    from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
    return ok(build_runtime_capability_catalog(conn, user_id=current_user.user_id, role=current_user.role,
                                               access_profile=current_user.access_profile))


@router.get("/{skill_id}/versions/{version_id}/encounter-trial-readiness")
def encounter_trial_readiness(skill_id: str, version_id: str, run_id: Optional[str] = None,
        conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("member"))):
    from app.services.patient_record_publish_service import encounter_trial_readiness as readiness, has_encounter_input
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id=%s", (skill_id,))
    if not skill or check_skill_edit(skill, current_user):
        raise HTTPException(404, "Skill not found")
    version = fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s", (skill_id, version_id))
    if not version or not has_encounter_input(version):
        raise HTTPException(404, readiness_http_detail_for_publish_gate_error(ValueError('encounter_trial_version_required')))
    try:
        return ok(readiness(conn, skill_id=skill_id, version_id=version_id, version=version,
                            role=current_user.role, run_id=run_id))
    except HTTPException as exc:
        if exc.status_code == 409 and exc.detail == 'PATIENT_RECORD_NOT_READABLE':
            detail = readiness_http_detail_for_publish_gate_error(ValueError('encounter_trial_active_record_required'))
            raise HTTPException(exc.status_code, detail=detail, headers=exc.headers) from exc
        raise


class _PendingEncounterTrial(_BaseModel):
    skill_id: str
    version_id: str
    run_id: str
    skill_name: str
    version_label: str | None
    readiness_state: Literal["needs_check"]
    trial_created_at: str | None = None
    object_display_name: str | None = None


class _PendingEncounterTrialsData(_BaseModel):
    items: list[_PendingEncounterTrial]


class _PendingEncounterTrialsResponse(_BaseModel):
    success: Literal[True]
    data: _PendingEncounterTrialsData
    error: None = None


@router.get("/encounter-trials/pending", response_model=_PendingEncounterTrialsResponse,
            description="仅管理员可用。返回待核对的候选试跑。打开指定版本和运行的试跑核对接口后才执行完整校验。")
def pending_encounter_trial_list(conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.patient_record_publish_service import pending_encounter_trials
    return ok({'items': pending_encounter_trials(conn)})


class _EncounterTrialApprovalRequest(_BaseModel):
    model_config = {"extra": "forbid"}
    run_id: str = Field(min_length=1, max_length=160)
    note: Optional[str] = Field(default=None, max_length=2000)


@router.post("/{skill_id}/versions/{version_id}/encounter-trial-approval")
def encounter_trial_approval(skill_id: str, version_id: str, payload: _EncounterTrialApprovalRequest,
        conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.patient_record_publish_service import approve_encounter_trial
    try:
        return ok(approve_encounter_trial(conn, skill_id=skill_id, version_id=version_id,
            run_id=payload.run_id, user_id=current_user.user_id, note=payload.note))
    except PermissionError as exc:
        raise HTTPException(403, readiness_http_detail_for_publish_gate_error(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, readiness_http_detail_for_publish_gate_error(exc) or str(exc)) from exc


class _RemotePackageImportRequest(_BaseModel):
    url: str = Field(..., min_length=1, max_length=4096)

_NOT_FOUND_KEYWORDS = ("not found",)
_DECISION_TREE_EDIT_ALLOWED_FIELDS = {
    "base_version_id",
    "criteria",
    "actions",
    "reassessment",
    "release_note",
    "publish",
    "regression_suite_id",
}
_DECISION_TREE_EDIT_FORBIDDEN_FIELDS = {
    "applicable_review_type",
    "capability_type",
    "execution_profile",
    "skill_scope",
    "status",
    "skill_category",
    "skill_code",
    "data_path",
    "availability",
    "branches",
    "evidence_groups",
}
_DECISION_TREE_PREVIEW_ALLOWED_FIELDS = {
    "base_version_id",
    "version_id",
    "parsed_text",
    "patient_facts",
    "criteria",
    "actions",
    "reassessment",
}
_DECISION_TREE_PREVIEW_BATCH_ALLOWED_FIELDS = {
    "base_version_id",
    "version_id",
    "cases",
    "criteria",
    "actions",
    "reassessment",
}
_DECISION_TREE_DRAFT_ALLOWED_FIELDS = {
    "base_version_id",
    "draft_text",
}
_WEIGHTED_SCORING_PREVIEW_ALLOWED_FIELDS = {
    "base_version_id",
    "version_id",
    "values",
    "patient_facts",
    "parsed_text",
    "value_sources",
    "indicators",
    "rules",
    "normalization",
}
_WEIGHTED_SCORING_PREVIEW_BATCH_ALLOWED_FIELDS = {
    "base_version_id",
    "version_id",
    "cases",
    "value_sources",
    "indicators",
    "rules",
    "normalization",
}
_WEIGHTED_SCORING_EDIT_ALLOWED_FIELDS = {
    "base_version_id",
    "value_sources",
    "indicators",
    "rules",
    "normalization",
    "release_note",
    "publish",
    "regression_suite_id",
}
_REGRESSION_SUITE_ALLOWED_FIELDS = {
    "suite_name",
    "archetype",
    "cases",
    "is_default",
}
_REGRESSION_SUITE_UPDATE_ALLOWED_FIELDS = {
    "suite_name",
    "cases",
    "is_default",
}
_WEIGHTED_SCORING_PREVIEW_JSON_MAX_BYTES = 32 * 1024
_WEIGHTED_SCORING_PREVIEW_JSON_MAX_DEPTH = 6


def _json_depth(value: Any, *, depth: int = 0) -> int:
    max_depth = depth + 1
    stack: list[tuple[Any, int]] = [(value, depth + 1)]
    while stack:
        current, current_depth = stack.pop()
        max_depth = max(max_depth, current_depth)
        if isinstance(current, dict):
            stack.extend((item, current_depth + 1) for item in current.values())
        elif isinstance(current, list):
            stack.extend((item, current_depth + 1) for item in current)
    return max_depth


def _validate_weighted_scoring_preview_json(value: dict[str, Any]) -> dict[str, Any]:
    try:
        encoded = json.dumps(value, ensure_ascii=False)
    except RecursionError as exc:
        raise ValueError("weighted_scoring_preview_json_too_deep") from exc
    except (TypeError, ValueError) as exc:
        raise ValueError("weighted_scoring_preview_json_invalid") from exc
    if len(encoded.encode("utf-8")) > _WEIGHTED_SCORING_PREVIEW_JSON_MAX_BYTES:
        raise ValueError("weighted_scoring_preview_json_too_large")
    if _json_depth(value) > _WEIGHTED_SCORING_PREVIEW_JSON_MAX_DEPTH:
        raise ValueError("weighted_scoring_preview_json_too_deep")
    return value


class _DecisionTreeEditModel(_BaseModel):
    model_config = {"extra": "forbid"}


class _DecisionTreeCriterionEdit(_DecisionTreeEditModel):
    id: str
    label: Optional[str] = None
    keywords: Optional[list[str]] = None


class _DecisionTreeActionEdit(_DecisionTreeEditModel):
    id: str
    label: Optional[str] = None
    text: Optional[str] = None


class _DecisionTreeReassessmentEdit(_DecisionTreeEditModel):
    instruction: Optional[str] = None


class _DecisionTreeLightEditRequest(_DecisionTreeEditModel):
    base_version_id: str
    criteria: list[_DecisionTreeCriterionEdit] = Field(default_factory=list)
    actions: list[_DecisionTreeActionEdit] = Field(default_factory=list)
    reassessment: Optional[_DecisionTreeReassessmentEdit] = None
    release_note: Optional[str] = None
    publish: bool = True
    regression_suite_id: Optional[str] = None


class _DecisionTreePreviewRequest(_DecisionTreeEditModel):
    base_version_id: Optional[str] = None
    version_id: Optional[str] = None
    parsed_text: str = Field(default="", max_length=20000)
    patient_facts: dict[str, Any] = Field(default_factory=dict)
    criteria: list[_DecisionTreeCriterionEdit] = Field(default_factory=list)
    actions: list[_DecisionTreeActionEdit] = Field(default_factory=list)
    reassessment: Optional[_DecisionTreeReassessmentEdit] = None


class _DecisionTreePreviewExpected(_DecisionTreeEditModel):
    matched_branch: Optional[str] = None
    outcome: Optional[str] = None
    risk_level: Optional[str] = None
    degraded_reason: Optional[str] = None
    matched_groups_contains: Optional[str] = None
    criteria: dict[str, Any] = Field(default_factory=dict)


class _DecisionTreePreviewCase(_DecisionTreeEditModel):
    name: str = Field(..., min_length=1, max_length=120)
    parsed_text: str = Field(default="", max_length=20000)
    patient_facts: dict[str, Any] = Field(default_factory=dict)
    expected: Optional[_DecisionTreePreviewExpected] = None


class _DecisionTreePreviewBatchRequest(_DecisionTreeEditModel):
    base_version_id: Optional[str] = None
    version_id: Optional[str] = None
    cases: list[_DecisionTreePreviewCase] = Field(..., min_length=1, max_length=20)
    criteria: list[_DecisionTreeCriterionEdit] = Field(default_factory=list)
    actions: list[_DecisionTreeActionEdit] = Field(default_factory=list)
    reassessment: Optional[_DecisionTreeReassessmentEdit] = None


class _DecisionTreeDraftFromTextRequest(_DecisionTreeEditModel):
    base_version_id: str
    draft_text: str = Field(..., min_length=1, max_length=12000)


class _WeightedScoringPreviewRequest(_DecisionTreeEditModel):
    base_version_id: Optional[str] = None
    version_id: Optional[str] = None
    value_sources: list["_WeightedScoringValueSourceEdit"] = Field(default_factory=list)
    indicators: list["_WeightedScoringIndicatorEdit"] = Field(default_factory=list)
    rules: list["_WeightedScoringRuleEdit"] = Field(default_factory=list)
    normalization: Optional["_WeightedScoringNormalizationEdit"] = None
    values: dict[str, Any] = Field(default_factory=dict)
    patient_facts: dict[str, Any] = Field(default_factory=dict)
    parsed_text: str = Field(default="", max_length=20000)

    @field_validator("values", "patient_facts")
    @classmethod
    def _limit_preview_json(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _validate_weighted_scoring_preview_json(value)


class _WeightedScoringValueSourceEdit(_DecisionTreeEditModel):
    source_id: str
    label: Optional[str] = None


class _WeightedScoringIndicatorEdit(_DecisionTreeEditModel):
    id: str
    label: Optional[str] = None
    weight: Optional[Any] = None


class _WeightedScoringRubricLevelEdit(_DecisionTreeEditModel):
    label: str
    new_label: Optional[str] = None
    points: Optional[Any] = None


class _WeightedScoringConditionalRuleEdit(_DecisionTreeEditModel):
    index: int = Field(..., ge=0)
    points: Optional[Any] = None


class _WeightedScoringRuleEdit(_DecisionTreeEditModel):
    indicator_id: str
    levels: list[_WeightedScoringRubricLevelEdit] = Field(default_factory=list)
    rules: list[_WeightedScoringConditionalRuleEdit] = Field(default_factory=list)
    default_points: Optional[Any] = None


class _WeightedScoringGradeRuleEdit(_DecisionTreeEditModel):
    index: int = Field(..., ge=0)
    gte: Optional[Any] = None
    lt: Optional[Any] = None
    grade: Optional[str] = None


class _WeightedScoringNormalizationEdit(_DecisionTreeEditModel):
    grade_rules: list[_WeightedScoringGradeRuleEdit] = Field(default_factory=list)


class _WeightedScoringLightEditRequest(_DecisionTreeEditModel):
    base_version_id: str
    value_sources: list[_WeightedScoringValueSourceEdit] = Field(default_factory=list)
    indicators: list[_WeightedScoringIndicatorEdit] = Field(default_factory=list)
    rules: list[_WeightedScoringRuleEdit] = Field(default_factory=list)
    normalization: Optional[_WeightedScoringNormalizationEdit] = None
    release_note: Optional[str] = None
    publish: bool = True
    regression_suite_id: Optional[str] = None


class _RegressionSuiteSaveRequest(_DecisionTreeEditModel):
    suite_name: str = Field(..., min_length=1, max_length=160)
    archetype: str
    cases: list[dict[str, Any]] = Field(..., min_length=1, max_length=20)
    is_default: bool = False


class _RegressionSuiteUpdateRequest(_DecisionTreeEditModel):
    suite_name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    cases: Optional[list[dict[str, Any]]] = Field(default=None, min_length=1, max_length=20)
    is_default: Optional[bool] = None


class _WeightedScoringPreviewExpected(_DecisionTreeEditModel):
    grade: Optional[str] = None
    degraded_reason: Optional[str] = None
    total_score: Optional[Any] = None
    total_score_gte: Optional[float] = None
    total_score_lte: Optional[float] = None
    warnings_contains: Optional[str] = None
    indicator_scores: dict[str, Any] = Field(default_factory=dict)


class _WeightedScoringPreviewCase(_DecisionTreeEditModel):
    name: str = Field(..., min_length=1, max_length=120)
    values: dict[str, Any] = Field(default_factory=dict)
    patient_facts: dict[str, Any] = Field(default_factory=dict)
    parsed_text: str = Field(default="", max_length=20000)
    expected: Optional[_WeightedScoringPreviewExpected] = None

    @field_validator("values", "patient_facts")
    @classmethod
    def _limit_preview_json(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _validate_weighted_scoring_preview_json(value)


class _WeightedScoringPreviewBatchRequest(_DecisionTreeEditModel):
    base_version_id: Optional[str] = None
    version_id: Optional[str] = None
    cases: list[_WeightedScoringPreviewCase] = Field(..., min_length=1, max_length=20)
    value_sources: list[_WeightedScoringValueSourceEdit] = Field(default_factory=list)
    indicators: list[_WeightedScoringIndicatorEdit] = Field(default_factory=list)
    rules: list[_WeightedScoringRuleEdit] = Field(default_factory=list)
    normalization: Optional[_WeightedScoringNormalizationEdit] = None


_WeightedScoringPreviewRequest.model_rebuild()


def _has_expected_assertions(expected: _DecisionTreePreviewExpected | None) -> bool:
    if expected is None:
        return False
    dumped = expected.model_dump(exclude_none=True)
    criteria = dumped.get("criteria")
    if isinstance(criteria, dict) and not criteria:
        dumped.pop("criteria", None)
    return bool(dumped)


def _raise_for_value_error(exc: ValueError) -> None:
    """Map service-layer ValueError to the correct HTTP status code."""
    raw = str(exc)
    msg = raw.lower()
    if raw == "workspace_rollback_material_unavailable":
        raise HTTPException(409, "这版固定使用的主资料已变更或无法读取。请确认主资料后创建草稿、重新试跑并发布。") from exc
    if any(kw in msg for kw in _NOT_FOUND_KEYWORDS):
        raise HTTPException(status_code=404, detail=raw) from exc
    if raw in {
        "publish_restricted_requires_approval_token",
        "approve_next_publish_forbidden",
        "lift_restriction_forbidden",
        "network_permission_admin_required",
        "batch_admin_publish_required",
        "workspace_rollback_admin_required",
    }:
        raise HTTPException(status_code=403, detail=raw) from exc
    if raw in {
        "skill_archived_must_restore_first",
        "skill_drift_repair_required",
        "skill_not_active_published",
        "skill_not_in_drift",
        "reference_published_baseline_changed",
        "reference_source_changed_regenerate_required",
        "reference_candidate_already_published",
        "workspace_rollback_requires_publication",
    }:
        raise HTTPException(status_code=409, detail=raw) from exc
    publish_gate_detail = readiness_http_detail_for_publish_gate_error(exc)
    if publish_gate_detail:
        raise HTTPException(status_code=422, detail=publish_gate_detail) from exc
    raise HTTPException(status_code=422, detail=raw) from exc


def _can_approve_next_publish(current_user: CurrentUser) -> bool:
    return current_user.role == "admin" or current_user.is_department_head


def _can_lift_restriction(current_user: CurrentUser) -> bool:
    return current_user.role == "admin" or current_user.is_department_head


def _require_skill_authoring_access(conn: Any, skill_id: str, current_user: CurrentUser) -> dict[str, Any]:
    skill = fetch_one(
        conn,
        "SELECT skill_id, owner_user_id, updated_by FROM skills WHERE skill_id = %s",
        (skill_id,),
    )
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    error = check_skill_edit(skill, current_user)
    if error:
        raise HTTPException(status_code=403, detail=error)
    return dict(skill)


@router.get("")
def get_skills(
    category: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None),
    capability_type: Optional[str] = Query(default=None),
    execution_profile: Optional[str] = Query(default=None),
    visibility_scope: Optional[str] = Query(default=None),
    tag: Optional[str] = Query(default=None),
    sort_by: str = Query(default="updated_at"),
    sort_order: str = Query(default="desc"),
    analysis_only: bool = Query(default=False),
    include_run_summary: bool = Query(default=False),
    include_material_requirements: bool = Query(default=False),
    active_published: bool = Query(default=False),
    exclude_batch_wrappers: bool = False,
    encounter_input: bool = Query(default=False),
    lifecycle_state: Optional[str] = Query(default=None),
    record_version_ids: Optional[str] = Query(default=None),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    if lifecycle_state and lifecycle_state not in {"drift", "replaced"}:
        raise HTTPException(status_code=422, detail="unsupported_lifecycle_state")
    if lifecycle_state and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="lifecycle_state_admin_only")
    try:
        items = list_skills(
            conn, category=category, status=status, keyword=keyword,
            analysis_only=analysis_only,
            user_id=current_user.user_id, role=current_user.role,
            is_department_head=current_user.is_department_head,
            department=current_user.department,
            include_run_summary=include_run_summary,
            active_published=active_published,
            lifecycle_state=lifecycle_state,
            capability_type=capability_type,
            execution_profile=execution_profile,
            visibility_scope=visibility_scope,
            tag=tag,
            sort_by=sort_by,
            sort_order=sort_order,
        )
        if exclude_batch_wrappers and items:
            from app.services.platform_batch_wrapper import platform_batch_wrapper_child
            versions = fetch_all(conn, '''SELECT DISTINCT ON (skill_id) * FROM skill_versions
                WHERE skill_id=ANY(%s) AND is_published=1
                ORDER BY skill_id,created_at DESC,skill_version_id DESC''',
                ([item['skill_id'] for item in items],))
            wrapper_ids = {version['skill_id'] for version in versions
                           if platform_batch_wrapper_child(conn, version)}
            items = [item for item in items if item['skill_id'] not in wrapper_ids]
        if encounter_input:
            if current_user.role not in {'member', 'admin'} or current_user.access_profile == 'chat_first':
                return ok([])
            from app.services.skill_run_service import resolve_public_run_target
            from app.services.patient_record_skill_input import schema_fields
            from app.services.launch_contract_service import validate_encounter_launch_contract
            candidates = fetch_all(conn, '''SELECT skill_id,input_schema_json FROM skill_versions
                WHERE skill_id=ANY(%s) AND is_published=1''', ([item['skill_id'] for item in items],)) if items else []
            declared = {v['skill_id'] for v in candidates
                        if any(f.get('type') == 'encounter' for f in schema_fields(v))}
            from app.services.published_version_display import published_version_numbers
            version_numbers = published_version_numbers(conn, [item["skill_id"] for item in items])
            runnable = []
            for item in items:
                if item['skill_id'] not in declared:
                    continue
                target = resolve_public_run_target(conn, item['skill_id'], user_id=current_user.user_id,
                                                   is_admin=current_user.is_admin,
                    **(dict(record_version_ids=[v for v in record_version_ids.split(',') if v]) if isinstance(record_version_ids,str) and record_version_ids else {}))
                version = target.get('version') or {}
                from app.services.patient_record_run_context import RECORD_INPUT_BLOCKS
                if (target['can_run'] or target.get('block_reason') in RECORD_INPUT_BLOCKS) and any(f.get('type') == 'encounter' for f in schema_fields(version)):
                    try:
                        validate_encounter_launch_contract(version)
                    except ValueError:
                        continue
                    runnable.append({**item, 'run_available': bool(target['can_run']), 'run_block_message': target.get('block_message'),
                                     'runnable_version_id': version['skill_version_id'],
                                     'runnable_version_label': version['version_label'],
                                     'runnable_version_number': version_numbers.get(version['skill_version_id'])})
            items = runnable
        if include_material_requirements is True:
            from app.services.skill_run_service import resolve_public_run_target
            from app.services.skill_material_requirements_service import material_requirements
            public_items = []
            for item in items:
                target = resolve_public_run_target(conn, item['skill_id'], user_id=current_user.user_id,
                    is_admin=current_user.role == 'admin')
                version_id = (target.get('version') or {}).get('skill_version_id')
                try:
                    requirements = material_requirements(conn, skill_id=item['skill_id'],
                        version_id=version_id, current_user=current_user)
                except ValueError:
                    continue
                public_items.append({**{key: item[key] for key in (
                    'skill_id', 'skill_name', 'skill_code', 'skill_category', 'status', 'archived_at',
                    'execution_profile', 'skill_scope', 'applicable_review_type') if key in item},
                    'runnable_version_id': version_id,
                    'description': requirements['description'], 'material_requirements': requirements})
            items = public_items
        return ok(items)
    except ValueError as exc:
        if str(exc) in {"unsupported_sort_by", "unsupported_sort_order"}:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        raise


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
        include_system=include_system and current_user.is_admin,
    )
    if not item:
        raise HTTPException(status_code=404, detail="skill package not found")
    return ok(item)


@router.get("/packages/{package_id}/files")
def get_skill_package_files(
    package_id: str,
    include_system: bool = Query(default=True),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = list_skill_package_files(
            conn,
            package_id,
            owner_user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
            include_system=include_system and current_user.is_admin,
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.get("/packages/{package_id}/files/content")
def get_skill_package_file_content(
    package_id: str,
    path: str = Query(..., min_length=1),
    include_system: bool = Query(default=True),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = read_skill_package_file(
            conn,
            package_id,
            path=path,
            owner_user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
            include_system=include_system and current_user.is_admin,
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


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
    total_upload_bytes = 0
    for index, item in enumerate(files):
        filename = str(item.filename or "").strip() or f"upload-{index}"
        per_file_limit = MAX_BUNDLE_TOTAL_BYTES if filename.lower().endswith(".zip") else MAX_SINGLE_FILE_BYTES
        chunks: list[bytes] = []
        item_size = 0
        while True:
            chunk = await item.read(1024 * 1024)
            if not chunk:
                break
            item_size += len(chunk)
            total_upload_bytes += len(chunk)
            if item_size > per_file_limit:
                raise HTTPException(status_code=413, detail="package file exceeds size limit")
            if total_upload_bytes > MAX_BUNDLE_TOTAL_BYTES:
                raise HTTPException(status_code=413, detail="package exceeds total size limit")
            chunks.append(chunk)
        uploads.append(
            LocalPackageUpload(
                filename=filename,
                content=b"".join(chunks),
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


@router.post("/packages/import-remote")
def import_remote_package(
    payload: _RemotePackageImportRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Stage a supported remote package for the current owner; create no Skill yet."""
    try:
        result = stage_remote_skill_package(
            conn,
            owner_user_id=current_user.user_id,
            source_url=payload.url,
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
            caller_is_admin=True,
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




@router.get("/{skill_id}/resources")
def get_skill_resources_item(
    skill_id: str,
    version_id: Optional[str] = Query(default=None),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    skill = get_skill_detail(conn, skill_id)
    if not skill:
        raise HTTPException(404, "skill not found")
    if check_skill_export(skill, current_user):
        _skill_install_read_version(conn, skill, current_user)
        raise HTTPException(403, "technical_skill_resources_owner_only")
    try:
        result = get_skill_resources(
            conn,
            skill_id,
            viewer_user_id=current_user.user_id,
            role=current_user.role,
            is_department_head=current_user.is_department_head,
            department=current_user.department,
            version_id=version_id,
        )
    except SkillResourcesError as exc:
        if exc.code in {"skill_not_found", "skill_version_not_found"}:
            raise HTTPException(status_code=404, detail="skill not found") from exc
        raise HTTPException(status_code=400, detail=exc.code) from exc
    return ok(result)


@router.get("/{skill_id}/versions/{version_id}/bundle-download")
def download_skill_bundle_item(
    skill_id: str,
    version_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    from app.services.content_release_service import download_general_skill_bundle
    from app.services.content_release_contract import ContentReleaseError

    skill = get_skill_detail(conn, skill_id)
    if not skill:
        raise HTTPException(404, "skill not found")
    deny = check_skill_export(skill, current_user)
    if deny:
        raise HTTPException(403, deny)
    try:
        data, package_hash = download_general_skill_bundle(conn, skill_id, version_id)
    except ContentReleaseError as exc:
        raise HTTPException(404 if exc.code == "skill_version_not_found" else 409, exc.code) from exc
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{skill_id}_{version_id}.skill.zip"',
        "X-Skill-Bundle-Hash": package_hash,
        "Cache-Control": "no-store",
    })


def _raise_for_agent_profile_error(exc: AgentProductProfileServiceError) -> None:
    if exc.code == "skill_not_found":
        raise HTTPException(status_code=404, detail=exc.code) from exc
    if exc.code == "agent_profile_edit_forbidden":
        raise HTTPException(status_code=403, detail=exc.code) from exc
    if exc.code == "approval_token_required":
        raise HTTPException(status_code=409, detail=exc.code) from exc
    raise HTTPException(
        status_code=422,
        detail={
            "code": exc.code,
            "errors": [item.payload() for item in exc.errors],
        },
    ) from exc


@router.get("/{skill_id}/agent-product-profile")
def get_agent_product_profile_item(
    skill_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    _require_skill_authoring_access(conn, skill_id, current_user)
    try:
        return ok(read_agent_product_profile(conn, skill_id))
    except AgentProductProfileServiceError as exc:
        _raise_for_agent_profile_error(exc)


@router.patch("/{skill_id}/agent-product-profile")
def update_agent_product_profile_item(
    skill_id: str,
    payload: UpdateAgentProductProfileRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    _require_skill_authoring_access(conn, skill_id, current_user)
    try:
        result = save_agent_product_profile(
            conn,
            skill_id,
            payload.profile,
            actor=current_user,
            approval_token_id=payload.approval_token_id,
        )
    except AgentProductProfileServiceError as exc:
        _raise_for_agent_profile_error(exc)
    return ok(result)


def _skill_install_read_version(conn, skill: dict, current_user: CurrentUser) -> str | None:
    from app.services.skill_access_policy import is_skill_owner_or_admin, installed_published_version_id
    if is_skill_owner_or_admin(skill, current_user):
        return None
    is_dept_visible = (current_user.is_department_head and current_user.department
                       and current_user.department == skill.get("department_id"))
    if is_dept_visible or skill.get("visibility_scope") in {"shared", "system"}:
        return None
    version_id = installed_published_version_id(conn, skill["skill_id"], user_id=current_user.user_id) if current_user.role == "member" else None
    if not version_id:
        raise HTTPException(404, "skill not found")
    return version_id


@router.get("/{skill_id}")
def get_skill_item(
    skill_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    item = get_skill_detail(conn, skill_id)
    if not item:
        raise HTTPException(status_code=404, detail="skill not found")
    installed_version_id = _skill_install_read_version(conn, item, current_user)
    from app.services.skill_access_policy import is_skill_owner_or_admin
    if not can_view_skill_detail(
        is_owner_or_admin=is_skill_owner_or_admin(item, current_user),
        installed_version_id=installed_version_id,
        get_published_version=lambda: item.get("published_version"),
    ):
        raise HTTPException(404, "skill not found")
    if installed_version_id:
        item = get_skill_detail(conn, skill_id, version_id=installed_version_id)
        if not item:
            raise HTTPException(404, "skill not found")
        # Do not expose raw authoring/profile metadata through an install.
        item = {key: value for key, value in item.items() if key in {
            "skill_id", "skill_name", "description", "status", "owner_user_id", "updated_by",
            "visibility_scope", "skill_kind", "skill_category", "skill_scope", "capability_type",
            "execution_profile", "domain_engine", "capability_family", "current_version",
            "published_version", "launch_contract", "entry_shell_policy", "preferred_entry_shell",
            "archived_reason", "runtime_adapter", "output_object_types",
        }}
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
    if not can_manage_skill_lifecycle(vars(current_user), skill, allow_owner=True):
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
    if not can_manage_skill_lifecycle(vars(current_user), skill, allow_owner=True):
        raise HTTPException(status_code=403, detail="无权管理该技能的生命周期")
    try:
        result = archive_skill(
            conn, skill_id,
            archived_by=current_user.user_id,
            reason=(payload or {}).get("reason", ""),
            replaced_by_skill_id=(payload or {}).get("replaced_by_skill_id"),
            replacement_reason=(payload or {}).get("replacement_reason"),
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
    if not can_manage_skill_lifecycle(vars(current_user), skill, allow_owner=True):
        raise HTTPException(status_code=403, detail="无权管理该技能的生命周期")
    try:
        restored = restore_skill(conn, skill_id, restored_by=current_user.user_id)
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
    version_id: str | None = None,
):
    skill = get_skill_detail(conn, skill_id)
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    installed_version_id = _skill_install_read_version(conn, skill, current_user)
    if version_id and installed_version_id and version_id != installed_version_id:
        raise HTTPException(404, "skill version not found")
    selected_version_id = version_id or installed_version_id
    try:
        items = list_skill_versions(
            conn,
            skill_id,
            viewer_user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
            **({"version_id": selected_version_id} if selected_version_id else {}),
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    if installed_version_id:
        from app.services.skill_access_policy import INSTALLED_VERSION_READ_FIELDS
        items = [{k: v for k, v in item.items() if k in INSTALLED_VERSION_READ_FIELDS}
                 for item in items if item.get("skill_version_id") == installed_version_id and item.get("is_published")]
    if version_id and not items:
        raise HTTPException(404, "skill version not found")
    items = [filter_skill_version_fields(v, current_user, skill) for v in items]
    if items:
        from app.services.published_version_display import published_version_numbers
        numbers = published_version_numbers(conn, [skill_id])
        last_activation = fetch_one(conn, """SELECT skill_version_id, caller FROM publish_attempt_audit
            WHERE skill_id=%s AND decision='allowed'
            ORDER BY ts DESC, attempt_id DESC LIMIT 1""", (skill_id,)) if any(item.get("is_published") for item in items) else None
        for item in items:
            item["published_version_number"] = numbers.get(item["skill_version_id"])
            if (item.get("is_published") and last_activation
                and last_activation["skill_version_id"] == item["skill_version_id"]
                and last_activation["caller"] == "rollback_skill"):
                item["current_release_rolled_back"] = True
    return ok(items)


def _json_column_or_default(value: Any, default: Any) -> str:
    if isinstance(value, str):
        return dumps_json(loads_json(value, default))
    if value is None:
        return dumps_json(default)
    return dumps_json(value)


def _require_trimmed_text(value: str | None, *, field_name: str, max_length: int) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip()
    if not normalized:
        raise HTTPException(status_code=400, detail={"code": f"{field_name}_required"})
    if len(normalized) > max_length:
        raise HTTPException(status_code=400, detail={"code": f"{field_name}_too_long", "max_length": max_length})
    return normalized


def _normalize_decision_tree_keywords(values: list[str] | None, *, criterion_id: str) -> list[str] | None:
    if values is None:
        return None
    normalized: list[str] = []
    for raw in values:
        item = str(raw or "").strip()
        if not item:
            continue
        if len(item) > 40:
            raise HTTPException(
                status_code=400,
                detail={"code": "decision_tree_keyword_too_long", "criterion_id": criterion_id, "max_length": 40},
            )
        if item not in normalized:
            normalized.append(item)
    if not normalized:
        raise HTTPException(
            status_code=400,
            detail={"code": "decision_tree_keywords_required", "criterion_id": criterion_id},
        )
    if len(normalized) > 24:
        raise HTTPException(
            status_code=400,
            detail={"code": "decision_tree_too_many_keywords", "criterion_id": criterion_id, "max_items": 24},
        )
    return normalized


def _load_decision_tree_base_version(conn: Any, skill_id: str, version_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT sv.*, s.skill_name, s.status AS skill_status, s.archived_at AS skill_archived_at,
               s.applicable_review_type
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_id = %s AND sv.skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not row:
        raise HTTPException(status_code=404, detail={"code": "skill_version_not_found"})
    return row


def _authoring_bundle_from_row(row: dict[str, Any], *, expected_archetype: str = "decision_tree") -> dict[str, Any]:
    if expected_archetype not in {"decision_tree", "weighted_scoring"}:
        raise HTTPException(status_code=400, detail={"code": f"unknown_expected_archetype:{expected_archetype}"})
    raw = row.get("authoring_bundle_json")
    if isinstance(raw, dict):
        bundle = raw
    else:
        bundle = loads_json(raw, {}) if isinstance(raw, str) or raw is None else {}
    if not isinstance(bundle, dict):
        raise HTTPException(status_code=400, detail={"code": f"not_{expected_archetype}_skill"})
    if expected_archetype == "decision_tree" and not is_decision_tree_bundle(bundle):
        raise HTTPException(status_code=400, detail={"code": "not_decision_tree_skill"})
    if expected_archetype == "weighted_scoring" and not is_weighted_scoring_bundle(bundle):
        raise HTTPException(status_code=400, detail={"code": "not_weighted_scoring_skill"})
    return copy.deepcopy(bundle)


def _apply_decision_tree_light_edit(
    bundle: dict[str, Any],
    payload: _DecisionTreeLightEditRequest | _DecisionTreePreviewRequest,
    *,
    edited_by: str,
    require_changes: bool = True,
    annotate_extension: bool = True,
) -> tuple[dict[str, Any], dict[str, int]]:
    config = bundle.get("archetype_config")
    if not isinstance(config, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_decision_tree_config"})

    criteria = config.get("criteria")
    actions = config.get("actions")
    if not isinstance(criteria, list) or not isinstance(actions, list):
        raise HTTPException(status_code=400, detail={"code": "invalid_decision_tree_config"})

    criteria_by_id = {str(item.get("id") or ""): item for item in criteria if isinstance(item, dict)}
    actions_by_id = {str(item.get("id") or ""): item for item in actions if isinstance(item, dict)}
    edited_counts = {"criteria": 0, "actions": 0, "reassessment": 0}

    for edit in payload.criteria:
        criterion_id = str(edit.id or "").strip()
        criterion = criteria_by_id.get(criterion_id)
        if not criterion:
            raise HTTPException(
                status_code=400,
                detail={"code": "unknown_decision_tree_criterion", "criterion_id": criterion_id},
            )
        label = _require_trimmed_text(edit.label, field_name="decision_tree_criterion_label", max_length=120)
        keywords = _normalize_decision_tree_keywords(edit.keywords, criterion_id=criterion_id)
        changed = False
        if label is not None and label != criterion.get("label"):
            criterion["label"] = label
            changed = True
        if keywords is not None and keywords != criterion.get("keywords"):
            criterion["keywords"] = keywords
            changed = True
        if changed:
            edited_counts["criteria"] += 1

    for edit in payload.actions:
        action_id = str(edit.id or "").strip()
        action = actions_by_id.get(action_id)
        if not action:
            raise HTTPException(status_code=400, detail={"code": "unknown_decision_tree_action", "action_id": action_id})
        label = _require_trimmed_text(edit.label, field_name="decision_tree_action_label", max_length=120)
        text = _require_trimmed_text(edit.text, field_name="decision_tree_action_text", max_length=1200)
        changed = False
        if label is not None and label != action.get("label"):
            action["label"] = label
            changed = True
        if text is not None and text != action.get("text"):
            action["text"] = text
            changed = True
        if changed:
            edited_counts["actions"] += 1

    if payload.reassessment is not None and payload.reassessment.instruction is not None:
        reassessment = config.setdefault("reassessment", {})
        if not isinstance(reassessment, dict):
            raise HTTPException(status_code=400, detail={"code": "invalid_decision_tree_reassessment"})
        instruction = _require_trimmed_text(
            payload.reassessment.instruction,
            field_name="decision_tree_reassessment_instruction",
            max_length=1200,
        )
        if instruction is not None and instruction != reassessment.get("instruction"):
            reassessment["instruction"] = instruction
            edited_counts["reassessment"] = 1

    if require_changes and sum(edited_counts.values()) <= 0:
        raise HTTPException(status_code=400, detail={"code": "decision_tree_no_changes"})

    if annotate_extension:
        extension = {
            "id": "decision_tree_light_edit",
            "applies_to": "criteria_actions_reassessment",
            "content": {
                "method": "safe_light_editor_v1",
            },
        }
        extensions = bundle.get("local_extensions")
        if not isinstance(extensions, list):
            extensions = []
            bundle["local_extensions"] = extensions
        replaced = False
        for index, item in enumerate(extensions):
            if isinstance(item, dict) and item.get("id") == "decision_tree_light_edit":
                extensions[index] = extension
                replaced = True
                break
        if not replaced:
            extensions.append(extension)

    try:
        compile_decision_tree_blueprint(bundle)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": str(exc)}) from exc
    return bundle, edited_counts


def _weighted_scoring_number(
    value: Any,
    *,
    field_name: str,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    if isinstance(value, bool):
        raise HTTPException(status_code=400, detail={"code": f"{field_name}_invalid"})
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail={"code": f"{field_name}_invalid"}) from exc
    if min_value is not None and number < min_value:
        raise HTTPException(status_code=400, detail={"code": f"{field_name}_invalid", "min": min_value})
    if max_value is not None and number > max_value:
        raise HTTPException(status_code=400, detail={"code": f"{field_name}_invalid", "max": max_value})
    return number


def _weighted_scoring_iter_indicators(items: list[Any]) -> list[dict[str, Any]]:
    indicators: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        indicators.append(item)
        children = item.get("children")
        if isinstance(children, list):
            indicators.extend(_weighted_scoring_iter_indicators(children))
    return indicators


def _weighted_scoring_leaf_indicators(items: list[Any]) -> list[dict[str, Any]]:
    leaves: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        children = item.get("children")
        if isinstance(children, list) and children:
            leaves.extend(_weighted_scoring_leaf_indicators(children))
        else:
            leaves.append(item)
    return leaves


def _apply_weighted_scoring_light_edit(
    bundle: dict[str, Any],
    payload: _WeightedScoringLightEditRequest | _WeightedScoringPreviewRequest | _WeightedScoringPreviewBatchRequest,
    *,
    edited_by: str,
    require_changes: bool = True,
    annotate_extension: bool = True,
) -> tuple[dict[str, Any], dict[str, int]]:
    _ = edited_by
    config = bundle.get("archetype_config")
    if not isinstance(config, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_weighted_scoring_config"})
    value_sources = config.get("value_sources")
    indicators = config.get("indicators")
    normalization = config.get("normalization")
    if not isinstance(value_sources, list) or not isinstance(indicators, list) or not isinstance(normalization, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_weighted_scoring_config"})

    sources_by_id = {str(item.get("source_id") or ""): item for item in value_sources if isinstance(item, dict)}
    all_indicators = _weighted_scoring_iter_indicators(indicators)
    indicators_by_id = {str(item.get("id") or ""): item for item in all_indicators if isinstance(item, dict)}
    leaf_by_id = {str(item.get("id") or ""): item for item in _weighted_scoring_leaf_indicators(indicators)}
    edited_counts = {"value_sources": 0, "indicators": 0, "rules": 0, "normalization": 0}

    for edit in payload.value_sources:
        source_id = str(edit.source_id or "").strip()
        source = sources_by_id.get(source_id)
        if not source:
            raise HTTPException(status_code=400, detail={"code": "unknown_weighted_scoring_value_source", "source_id": source_id})
        label = _require_trimmed_text(edit.label, field_name="weighted_scoring_value_source_label", max_length=120)
        if label is not None and label != source.get("label"):
            source["label"] = label
            edited_counts["value_sources"] += 1

    for edit in payload.indicators:
        indicator_id = str(edit.id or "").strip()
        indicator = indicators_by_id.get(indicator_id)
        if not indicator:
            raise HTTPException(status_code=400, detail={"code": "unknown_weighted_scoring_indicator", "indicator_id": indicator_id})
        changed = False
        label = _require_trimmed_text(edit.label, field_name="weighted_scoring_indicator_label", max_length=120)
        if label is not None and label != indicator.get("label"):
            indicator["label"] = label
            changed = True
        if edit.weight is not None:
            if indicator_id not in leaf_by_id:
                raise HTTPException(
                    status_code=400,
                    detail={"code": "weighted_scoring_indicator_weight_not_allowed", "indicator_id": indicator_id},
                )
            weight = _weighted_scoring_number(edit.weight, field_name="weighted_scoring_indicator_weight", min_value=0.001)
            if float(indicator.get("weight") or 0) != weight:
                indicator["weight"] = weight
                changed = True
        if changed:
            edited_counts["indicators"] += 1

    for edit in payload.rules:
        indicator_id = str(edit.indicator_id or "").strip()
        indicator = leaf_by_id.get(indicator_id)
        if not indicator:
            raise HTTPException(status_code=400, detail={"code": "unknown_weighted_scoring_indicator", "indicator_id": indicator_id})
        rule = indicator.get("scoring_rule")
        if not isinstance(rule, dict):
            raise HTTPException(status_code=400, detail={"code": "invalid_weighted_scoring_rule", "indicator_id": indicator_id})
        changed = False
        rule_type = str(rule.get("type") or "")
        if edit.levels:
            if rule_type != "rubric":
                raise HTTPException(status_code=400, detail={"code": "weighted_scoring_rule_not_rubric", "indicator_id": indicator_id})
            levels = rule.get("levels")
            if not isinstance(levels, list):
                raise HTTPException(status_code=400, detail={"code": "invalid_weighted_scoring_rule", "indicator_id": indicator_id})
            levels_by_label = {str(item.get("label") or ""): item for item in levels if isinstance(item, dict)}
            for level_edit in edit.levels:
                level_label = str(level_edit.label or "").strip()
                level = levels_by_label.get(level_label)
                if not level:
                    raise HTTPException(
                        status_code=400,
                        detail={
                            "code": "unknown_weighted_scoring_rubric_level",
                            "indicator_id": indicator_id,
                            "label": level_label,
                        },
                    )
                new_label = _require_trimmed_text(
                    level_edit.new_label,
                    field_name="weighted_scoring_rubric_level_label",
                    max_length=160,
                )
                if new_label is not None and new_label != level.get("label"):
                    if any(
                        isinstance(item, dict) and item is not level and str(item.get("label") or "") == new_label
                        for item in levels
                    ):
                        raise HTTPException(
                            status_code=400,
                            detail={
                                "code": "weighted_scoring_rubric_level_label_conflict",
                                "indicator_id": indicator_id,
                                "label": new_label,
                            },
                        )
                    level["label"] = new_label
                    changed = True
                if level_edit.points is not None:
                    points = _weighted_scoring_number(
                        level_edit.points,
                        field_name="weighted_scoring_points",
                        min_value=0,
                        max_value=10,
                    )
                    if float(level.get("points") or 0) != points:
                        level["points"] = points
                        changed = True
        if edit.rules:
            if rule_type != "conditional_points":
                raise HTTPException(
                    status_code=400,
                    detail={"code": "weighted_scoring_rule_not_conditional_points", "indicator_id": indicator_id},
                )
            rules = rule.get("rules")
            if not isinstance(rules, list):
                raise HTTPException(status_code=400, detail={"code": "invalid_weighted_scoring_rule", "indicator_id": indicator_id})
            for rule_edit in edit.rules:
                if rule_edit.index >= len(rules) or not isinstance(rules[rule_edit.index], dict):
                    raise HTTPException(
                        status_code=400,
                        detail={
                            "code": "unknown_weighted_scoring_conditional_rule",
                            "indicator_id": indicator_id,
                            "index": rule_edit.index,
                        },
                    )
                if rule_edit.points is not None:
                    points = _weighted_scoring_number(
                        rule_edit.points,
                        field_name="weighted_scoring_points",
                        min_value=0,
                        max_value=10,
                    )
                    if float(rules[rule_edit.index].get("points") or 0) != points:
                        rules[rule_edit.index]["points"] = points
                        changed = True
        if edit.default_points is not None:
            if rule_type != "conditional_points":
                raise HTTPException(
                    status_code=400,
                    detail={"code": "weighted_scoring_rule_not_conditional_points", "indicator_id": indicator_id},
                )
            default_points = _weighted_scoring_number(
                edit.default_points,
                field_name="weighted_scoring_points",
                min_value=0,
                max_value=10,
            )
            if float(rule.get("default_points") or 0) != default_points:
                rule["default_points"] = default_points
                changed = True
        if changed:
            edited_counts["rules"] += 1

    if payload.normalization is not None:
        grade_rules = normalization.get("grade_rules")
        if not isinstance(grade_rules, list):
            raise HTTPException(status_code=400, detail={"code": "invalid_weighted_scoring_normalization"})
        changed = False
        for grade_edit in payload.normalization.grade_rules:
            if grade_edit.index >= len(grade_rules) or not isinstance(grade_rules[grade_edit.index], dict):
                raise HTTPException(status_code=400, detail={"code": "unknown_weighted_scoring_grade_rule", "index": grade_edit.index})
            grade_rule = grade_rules[grade_edit.index]
            grade = _require_trimmed_text(grade_edit.grade, field_name="weighted_scoring_grade", max_length=120)
            if grade is not None and grade != grade_rule.get("grade"):
                grade_rule["grade"] = grade
                changed = True
            if grade_edit.gte is not None:
                gte = _weighted_scoring_number(grade_edit.gte, field_name="weighted_scoring_grade_threshold")
                if float(grade_rule.get("gte") or 0) != gte:
                    grade_rule["gte"] = gte
                    grade_rule.pop("lt", None)
                    changed = True
            if grade_edit.lt is not None:
                lt = _weighted_scoring_number(grade_edit.lt, field_name="weighted_scoring_grade_threshold")
                if float(grade_rule.get("lt") or 0) != lt:
                    grade_rule["lt"] = lt
                    grade_rule.pop("gte", None)
                    changed = True
        if changed:
            edited_counts["normalization"] = 1

    if require_changes and sum(edited_counts.values()) <= 0:
        raise HTTPException(status_code=400, detail={"code": "weighted_scoring_no_changes"})

    if annotate_extension:
        extension = {
            "id": "weighted_scoring_light_edit",
            "applies_to": "value_sources_indicators_rules_normalization",
            "content": {"method": "safe_weighted_scoring_light_editor_v1"},
        }
        extensions = bundle.get("local_extensions")
        if not isinstance(extensions, list):
            extensions = []
            bundle["local_extensions"] = extensions
        replaced = False
        for index, item in enumerate(extensions):
            if isinstance(item, dict) and item.get("id") == "weighted_scoring_light_edit":
                extensions[index] = extension
                replaced = True
                break
        if not replaced:
            extensions.append(extension)

    try:
        compile_weighted_scoring_blueprint(bundle)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": str(exc)}) from exc
    return bundle, edited_counts


def _persist_decision_tree_edited_version(
    conn: Any,
    *,
    skill_id: str,
    base_row: dict[str, Any],
    authoring_bundle: dict[str, Any],
    release_note: str | None,
    publish: bool,
    updated_by: str,
) -> str:
    now = utc_now_iso()
    version_id = str(uuid.uuid4())
    version_label = f"phase3b-edit-{now[:19].replace('-', '').replace(':', '')}"
    archetype = str(authoring_bundle.get("archetype") or "decision_tree")
    compile_hash = hashlib.sha256(dumps_json(authoring_bundle).encode("utf-8")).hexdigest()
    skill_row = fetch_one(
        conn,
        """
        SELECT skill_id, status, archived_at
        FROM skills
        WHERE skill_id = %s
        FOR UPDATE
        """,
        (skill_id,),
    )
    try:
        _assert_can_transition_to_published(skill_row)
    except ValueError as exc:
        _raise_for_value_error(exc)
    if publish:
        current_published = fetch_one(
            conn,
            """
            SELECT skill_version_id
            FROM skill_versions
            WHERE skill_id = %s AND is_published = 1
            FOR UPDATE
            """,
            (skill_id,),
        )
        if not current_published or str(current_published.get("skill_version_id") or "") != str(
            base_row.get("skill_version_id") or ""
        ):
            raise HTTPException(status_code=409, detail={"code": "decision_tree_base_version_not_current"})
        execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s", (skill_id,))
    execute(
        conn,
        """
        INSERT INTO skill_versions(
          skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
          skill_config_json, reasoning_schema_json, compiled_dsl_json,
          validation_result, validation_messages_json, method_compile_hash,
          authoring_source, authoring_bundle_json, output_object_types_json,
          is_published, release_note, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            version_id,
            skill_id,
            version_label,
            base_row.get("clinical_intent") or authoring_bundle.get("description") or base_row.get("skill_name"),
            "skill-builder phase3b-lite decision_tree light editor",
            _json_column_or_default(base_row.get("skill_config_json"), {}),
            _json_column_or_default(base_row.get("reasoning_schema_json"), {}),
            dumps_json({"rules": [], "artifact_first": True, "builder_version": "archetype_v1", "archetype": archetype}),
            "valid",
            dumps_json([]),
            compile_hash,
            "decision_tree_light_editor_v1",
            dumps_json(authoring_bundle),
            dumps_json(["review_artifact"]),
            1 if publish else 0,
            (release_note or "skill-builder phase3b-lite decision_tree light edit"),
            now,
        ),
    )
    if publish:
        execute(
            conn,
            "UPDATE skills SET status = %s, updated_by = %s, updated_at = %s WHERE skill_id = %s",
            ("published", updated_by, now, skill_id),
        )
    else:
        execute(
            conn,
            "UPDATE skills SET updated_by = %s, updated_at = %s WHERE skill_id = %s",
            (updated_by, now, skill_id),
        )
    return version_id


def _persist_weighted_scoring_edited_version(
    conn: Any,
    *,
    skill_id: str,
    base_row: dict[str, Any],
    authoring_bundle: dict[str, Any],
    release_note: str | None,
    publish: bool,
    updated_by: str,
) -> str:
    now = utc_now_iso()
    version_id = str(uuid.uuid4())
    version_label = f"phase4c-edit-{now[:19].replace('-', '').replace(':', '')}"
    archetype = str(authoring_bundle.get("archetype") or "weighted_scoring")
    compile_hash = hashlib.sha256(dumps_json(authoring_bundle).encode("utf-8")).hexdigest()
    skill_row = fetch_one(
        conn,
        """
        SELECT skill_id, status, archived_at
        FROM skills
        WHERE skill_id = %s
        FOR UPDATE
        """,
        (skill_id,),
    )
    try:
        _assert_can_transition_to_published(skill_row)
    except ValueError as exc:
        _raise_for_value_error(exc)
    if publish:
        current_published = fetch_one(
            conn,
            """
            SELECT skill_version_id
            FROM skill_versions
            WHERE skill_id = %s AND is_published = 1
            FOR UPDATE
            """,
            (skill_id,),
        )
        if not current_published or str(current_published.get("skill_version_id") or "") != str(
            base_row.get("skill_version_id") or ""
        ):
            raise HTTPException(status_code=409, detail={"code": "weighted_scoring_base_version_not_current"})
        execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s", (skill_id,))
    execute(
        conn,
        """
        INSERT INTO skill_versions(
          skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
          skill_config_json, reasoning_schema_json, compiled_dsl_json,
          validation_result, validation_messages_json, method_compile_hash,
          authoring_source, authoring_bundle_json, output_object_types_json,
          is_published, release_note, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            version_id,
            skill_id,
            version_label,
            base_row.get("clinical_intent") or authoring_bundle.get("description") or base_row.get("skill_name"),
            "skill-builder phase4c-lite weighted_scoring light editor",
            _json_column_or_default(base_row.get("skill_config_json"), {}),
            _json_column_or_default(base_row.get("reasoning_schema_json"), {}),
            dumps_json({"rules": [], "artifact_first": True, "builder_version": "archetype_v1", "archetype": archetype}),
            "valid",
            dumps_json([]),
            compile_hash,
            "weighted_scoring_light_editor_v1",
            dumps_json(authoring_bundle),
            dumps_json(["review_artifact"]),
            1 if publish else 0,
            (release_note or "skill-builder phase4c-lite weighted_scoring light edit"),
            now,
        ),
    )
    if publish:
        execute(
            conn,
            "UPDATE skills SET status = %s, updated_by = %s, updated_at = %s WHERE skill_id = %s",
            ("published", updated_by, now, skill_id),
        )
    else:
        execute(
            conn,
            "UPDATE skills SET updated_by = %s, updated_at = %s WHERE skill_id = %s",
            (updated_by, now, skill_id),
        )
    return version_id


def _decision_tree_preview_state(
    *,
    skill_id: str,
    bundle: dict[str, Any],
    review_type: str,
    parsed_text: str,
    patient_facts: dict[str, Any],
) -> dict[str, Any]:
    review_type = str(review_type or "").strip() or "medication_analysis_case_review"
    return {
        "run_id": "decision-tree-preview",
        "case_id": "decision-tree-preview",
        "review_types": [review_type],
        "parsed_text": parsed_text,
        "patient_facts": patient_facts,
        "clinical_decision_facts": {},
        "skill_authoring_bundle": {review_type: bundle},
        "skill_meta_bundle": {
            review_type: {
                "skill_id": skill_id,
                "reasoning_mode": "artifact_only",
                "emits_artifact": True,
                "runtime_bundle_source": "decision_tree_archetype",
                "output_object_types": ["review_artifact"],
            }
        },
        "platform_document_outputs": [],
        "runtime_options": {},
    }


def _rows_from_section(content: dict[str, Any], section_id: str) -> list[dict[str, Any]]:
    for section in content.get("sections") or []:
        if isinstance(section, dict) and section.get("section_id") == section_id:
            data = section.get("data") if isinstance(section.get("data"), dict) else {}
            rows = data.get("rows")
            return [dict(item) for item in rows if isinstance(item, dict)] if isinstance(rows, list) else []
    return []


def _structured_fields_from_section(content: dict[str, Any], section_id: str) -> dict[str, Any]:
    for section in content.get("sections") or []:
        if isinstance(section, dict) and section.get("section_id") == section_id:
            data = section.get("data")
            return dict(data) if isinstance(data, dict) else {}
    return {}


def _recommendation_items_from_section(content: dict[str, Any], section_id: str) -> list[str]:
    for section in content.get("sections") or []:
        if isinstance(section, dict) and section.get("section_id") == section_id:
            data = section.get("data") if isinstance(section.get("data"), dict) else {}
            items = data.get("items")
            return [item.strip() for item in items if isinstance(item, str) and item.strip()] if isinstance(items, list) else []
    return []


def _decision_tree_preview_data(
    *,
    skill_id: str,
    base_version_id: str,
    preview_bundle: dict[str, Any],
    review_type: str,
    parsed_text: str,
    patient_facts: dict[str, Any],
    edited_counts: dict[str, int],
) -> dict[str, Any]:
    from app.graph.nodes.generate_artifact_from_blueprint import generate_artifact_from_blueprint

    state = _decision_tree_preview_state(
        skill_id=skill_id,
        bundle=preview_bundle,
        review_type=review_type,
        parsed_text=parsed_text,
        patient_facts=patient_facts,
    )
    result_state = generate_artifact_from_blueprint(state)
    outputs = result_state.get("platform_document_outputs") or []
    output = outputs[0] if outputs and isinstance(outputs[0], dict) else {}
    content = output.get("output") if isinstance(output.get("output"), dict) else {}
    report = result_state.get("report") if isinstance(result_state.get("report"), dict) else {}
    warnings = content.get("_warnings") if isinstance(content.get("_warnings"), list) else []
    meta = content.get("_meta") if isinstance(content.get("_meta"), dict) else {}
    return {
        "skill_id": skill_id,
        "base_version_id": base_version_id,
        "artifact_kind": output.get("artifact_kind") or preview_bundle.get("artifact_kind"),
        "title": output.get("title") or preview_bundle.get("title"),
        "content": content,
        "report": report,
        "degraded": bool(output.get("degraded")),
        "degraded_reason": str(meta.get("degraded_reason") or ""),
        "warnings": [dict(item) for item in warnings if isinstance(item, dict)],
        "summary": _structured_fields_from_section(content, "decision_summary"),
        "criteria_results": _rows_from_section(content, "criteria_results"),
        "risk_groups": _rows_from_section(content, "risk_groups"),
        "recommended_actions": _recommendation_items_from_section(content, "recommended_actions"),
        "edited": edited_counts,
    }


def _expected_criterion_result(value: Any) -> str:
    if isinstance(value, bool):
        return "命中" if value else "未命中"
    return str(value or "").strip()


def _decision_tree_expectation_failures(
    *,
    expected: _DecisionTreePreviewExpected | None,
    preview: dict[str, Any],
) -> list[dict[str, Any]]:
    if expected is None:
        return []

    summary = preview.get("summary") if isinstance(preview.get("summary"), dict) else {}
    criteria_rows = preview.get("criteria_results") if isinstance(preview.get("criteria_results"), list) else []
    failures: list[dict[str, Any]] = []

    for field in ("matched_branch", "outcome", "risk_level"):
        expected_value = getattr(expected, field)
        if expected_value is None:
            continue
        actual = str(summary.get(field) or "")
        if actual != expected_value:
            failures.append({"field": field, "expected": expected_value, "actual": actual})

    if expected.degraded_reason is not None:
        actual = str(preview.get("degraded_reason") or "")
        if actual != expected.degraded_reason:
            failures.append({"field": "degraded_reason", "expected": expected.degraded_reason, "actual": actual})

    if expected.matched_groups_contains:
        actual = str(summary.get("matched_groups") or "")
        if expected.matched_groups_contains not in actual:
            failures.append(
                {
                    "field": "matched_groups",
                    "expected_contains": expected.matched_groups_contains,
                    "actual": actual,
                }
            )

    for criterion_key, raw_expected in expected.criteria.items():
        expected_result = _expected_criterion_result(raw_expected)
        exact_matches = [
            item
            for item in criteria_rows
            if isinstance(item, dict)
            and (
                str(item.get("criterion_id") or "") == criterion_key
                or str(item.get("id") or "") == criterion_key
                or str(item.get("criterion") or "") == criterion_key
            )
        ]
        contains_matches = [
            item
            for item in criteria_rows
            if isinstance(item, dict) and criterion_key in str(item.get("criterion") or "")
        ]
        if len(exact_matches) == 1:
            row = exact_matches[0]
        elif len(exact_matches) > 1:
            failures.append(
                {
                    "field": f"criteria.{criterion_key}",
                    "expected": expected_result,
                    "actual": "ambiguous_exact_match",
                }
            )
            continue
        elif len(contains_matches) == 1:
            row = contains_matches[0]
        elif len(contains_matches) > 1:
            failures.append(
                {
                    "field": f"criteria.{criterion_key}",
                    "expected": expected_result,
                    "actual": "ambiguous_contains_match",
                }
            )
            continue
        else:
            row = None
        actual = str(row.get("result") or "") if isinstance(row, dict) else ""
        if not row or actual != expected_result:
            failures.append(
                {
                    "field": f"criteria.{criterion_key}",
                    "expected": expected_result,
                    "actual": actual or "missing",
                }
            )

    return failures


def _has_weighted_scoring_expected_assertions(expected: _WeightedScoringPreviewExpected | None) -> bool:
    if expected is None:
        return False
    dumped = expected.model_dump(exclude_none=True)
    indicator_scores = dumped.get("indicator_scores")
    if isinstance(indicator_scores, dict) and not indicator_scores:
        dumped.pop("indicator_scores", None)
    return bool(dumped)


def _float_or_none(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _weighted_scoring_expectation_failures(
    *,
    expected: _WeightedScoringPreviewExpected | None,
    preview: dict[str, Any],
) -> list[dict[str, Any]]:
    if expected is None:
        return []

    summary = preview.get("summary") if isinstance(preview.get("summary"), dict) else {}
    indicator_rows = preview.get("indicator_scores") if isinstance(preview.get("indicator_scores"), list) else []
    warnings = preview.get("warnings") if isinstance(preview.get("warnings"), list) else []
    warning_codes = [str(item.get("code") or "") for item in warnings if isinstance(item, dict)]
    failures: list[dict[str, Any]] = []

    if expected.grade is not None:
        actual = str(summary.get("grade") or "")
        if actual != expected.grade:
            failures.append({"field": "grade", "expected": expected.grade, "actual": actual})
    if expected.degraded_reason is not None:
        actual = str(preview.get("degraded_reason") or "")
        if actual != expected.degraded_reason:
            failures.append({"field": "degraded_reason", "expected": expected.degraded_reason, "actual": actual})
    if expected.total_score is not None:
        actual = str(summary.get("total_score") or "")
        if actual != str(expected.total_score):
            failures.append({"field": "total_score", "expected": expected.total_score, "actual": actual})
    actual_score = _float_or_none(summary.get("total_score"))
    if expected.total_score_gte is not None:
        if actual_score is None or actual_score < expected.total_score_gte:
            failures.append({"field": "total_score", "expected_gte": expected.total_score_gte, "actual": summary.get("total_score")})
    if expected.total_score_lte is not None:
        if actual_score is None or actual_score > expected.total_score_lte:
            failures.append({"field": "total_score", "expected_lte": expected.total_score_lte, "actual": summary.get("total_score")})
    if expected.warnings_contains:
        if expected.warnings_contains not in warning_codes:
            failures.append(
                {
                    "field": "warnings",
                    "expected_contains": expected.warnings_contains,
                    "actual": ", ".join(warning_codes),
                }
            )

    for indicator_key, raw_expected in expected.indicator_scores.items():
        exact_matches = [
            item
            for item in indicator_rows
            if isinstance(item, dict)
            and (
                str(item.get("indicator_id") or "") == indicator_key
                or str(item.get("id") or "") == indicator_key
                or str(item.get("indicator") or "") == indicator_key
            )
        ]
        if len(exact_matches) != 1:
            failures.append(
                {
                    "field": f"indicator_scores.{indicator_key}",
                    "expected": raw_expected,
                    "actual": "missing" if not exact_matches else "ambiguous_exact_match",
                }
            )
            continue
        row = exact_matches[0]
        if isinstance(raw_expected, dict):
            if "points" in raw_expected and str(row.get("points") or "") != str(raw_expected.get("points")):
                failures.append(
                    {
                        "field": f"indicator_scores.{indicator_key}.points",
                        "expected": raw_expected.get("points"),
                        "actual": row.get("points"),
                    }
                )
            if "weighted_score" in raw_expected:
                expected_score = _float_or_none(raw_expected.get("weighted_score"))
                actual_weighted = _float_or_none(row.get("weighted_score"))
                if expected_score is None:
                    if str(row.get("weighted_score") or "") != str(raw_expected.get("weighted_score")):
                        failures.append(
                            {
                                "field": f"indicator_scores.{indicator_key}.weighted_score",
                                "expected": raw_expected.get("weighted_score"),
                                "actual": row.get("weighted_score"),
                            }
                        )
                elif actual_weighted is None or abs(actual_weighted - expected_score) > 0.01:
                    failures.append(
                        {
                            "field": f"indicator_scores.{indicator_key}.weighted_score",
                            "expected": raw_expected.get("weighted_score"),
                            "actual": row.get("weighted_score"),
                        }
                    )
            basis_contains = raw_expected.get("basis_contains")
            if basis_contains and str(basis_contains) not in str(row.get("basis") or ""):
                failures.append(
                    {
                        "field": f"indicator_scores.{indicator_key}.basis",
                        "expected_contains": basis_contains,
                        "actual": row.get("basis"),
                    }
                )
        else:
            actual_weighted = str(row.get("weighted_score") or "")
            if actual_weighted != str(raw_expected):
                failures.append(
                    {
                        "field": f"indicator_scores.{indicator_key}.weighted_score",
                        "expected": raw_expected,
                        "actual": actual_weighted,
                    }
                )

    return failures


def _merge_limited_keywords(existing: list[Any], additions: list[str]) -> list[str]:
    merged: list[str] = []
    for raw in list(existing or []) + additions:
        item = str(raw or "").strip()
        if item and item not in merged:
            merged.append(item[:40])
    return merged[:24]


def _sentence_with_any(text: str, keywords: list[str]) -> str:
    for sentence in [item.strip() for item in text.replace("\n", "。").split("。") if item.strip()]:
        if any(keyword in sentence for keyword in keywords):
            return sentence[:500]
    return ""


def _draft_decision_tree_edits_from_text(bundle: dict[str, Any], draft_text: str) -> dict[str, Any]:
    config = bundle.get("archetype_config") if isinstance(bundle.get("archetype_config"), dict) else {}
    text = str(draft_text or "")
    compact = "".join(text.split())
    keyword_hints = {
        "active_gi_bleeding": ["柏油样便", "便血", "呕血", "黑便", "消化道出血"],
        "mechanical_ventilation_present": ["机械通气", "呼吸机", "有创通气", "气管插管"],
        "coagulopathy": ["凝血异常", "凝血功能障碍", "INR", "血小板减少", "凝血酶原时间延长"],
        "history_gi_bleeding": ["消化道出血史", "溃疡出血史", "既往黑便"],
        "sepsis_or_shock": ["脓毒症", "感染性休克", "休克", "严重感染"],
        "icu_stay": ["ICU", "重症监护", "重症医学科"],
        "high_dose_glucocorticoid": ["大剂量激素", "糖皮质激素", "甲泼尼龙", "地塞米松", "氢化可的松"],
    }
    criteria_edits: list[dict[str, Any]] = []
    for criterion in config.get("criteria") or []:
        if not isinstance(criterion, dict):
            continue
        criterion_id = str(criterion.get("id") or "")
        additions = [item for item in keyword_hints.get(criterion_id, []) if item in compact]
        if not additions:
            continue
        keywords = _merge_limited_keywords(criterion.get("keywords") or [], additions)
        if keywords != criterion.get("keywords"):
            criteria_edits.append(
                {
                    "id": criterion_id,
                    "label": str(criterion.get("label") or criterion_id),
                    "keywords": keywords,
                }
            )

    reassessment_sentence = _sentence_with_any(text, ["每日", "复评", "停用", "停药", "转出 ICU", "风险因素解除"])
    reassessment = None
    if reassessment_sentence:
        reassessment = {
            "instruction": f"{reassessment_sentence}。AI 起草内容仅作草稿，请医生/药师按本院 SOP 复核后保存。"
        }

    return {
        "criteria": criteria_edits,
        "actions": [],
        "reassessment": reassessment,
        "draft_meta": {
            "method": "decision_tree_keyword_draft_v1",
            "source": "draft_text",
            "requires_doctor_confirmation": True,
        },
    }


def _weighted_scoring_preview_state(
    *,
    skill_id: str,
    bundle: dict[str, Any],
    review_type: str,
    values: dict[str, Any],
    parsed_text: str,
) -> dict[str, Any]:
    review_type = str(review_type or "").strip() or "medication_analysis_case_review"
    return {
        "run_id": "weighted-scoring-preview",
        "case_id": "weighted-scoring-preview-case",
        "current_case_skill_run_id": "weighted-scoring-preview-csr",
        "review_types": [review_type],
        "current_skill_id": skill_id,
        "skill_meta_bundle": {
            review_type: {
                "skill_id": skill_id,
                "output_object_types": ["review_artifact"],
                "runtime_bundle_source": "weighted_scoring_archetype",
            }
        },
        "skill_authoring_bundle": {review_type: bundle},
        "patient_facts": values,
        "parsed_text": parsed_text,
    }


def _weighted_scoring_preview_data(
    *,
    skill_id: str,
    base_version_id: str,
    bundle: dict[str, Any],
    review_type: str,
    values: dict[str, Any],
    parsed_text: str,
) -> dict[str, Any]:
    from app.graph.nodes.generate_artifact_from_blueprint import generate_artifact_from_blueprint

    state = _weighted_scoring_preview_state(
        skill_id=skill_id,
        bundle=bundle,
        review_type=review_type,
        values=values,
        parsed_text=parsed_text,
    )
    result_state = generate_artifact_from_blueprint(state)
    outputs = result_state.get("platform_document_outputs") or []
    output = outputs[0] if outputs and isinstance(outputs[0], dict) else {}
    content = output.get("output") if isinstance(output.get("output"), dict) else {}
    meta = content.get("_meta") if isinstance(content.get("_meta"), dict) else {}
    warnings = content.get("_warnings") if isinstance(content.get("_warnings"), list) else []
    return {
        "skill_id": skill_id,
        "base_version_id": base_version_id,
        "artifact_kind": output.get("artifact_kind") or bundle.get("artifact_kind"),
        "title": output.get("title") or bundle.get("title"),
        "content": content,
        "degraded": bool(output.get("degraded")),
        "degraded_reason": str(meta.get("degraded_reason") or ""),
        "warnings": [dict(item) for item in warnings if isinstance(item, dict)],
        "summary": _structured_fields_from_section(content, "scoring_summary"),
        "indicator_scores": _rows_from_section(content, "indicator_scores"),
        "value_sources": _rows_from_section(content, "value_sources"),
        "recommended_actions": _recommendation_items_from_section(content, "recommended_actions"),
    }


def _supported_regression_archetype(value: str) -> str:
    archetype = str(value or "").strip()
    if archetype not in {"decision_tree", "weighted_scoring"}:
        raise HTTPException(status_code=400, detail={"code": "unsupported_regression_suite_archetype"})
    return archetype


def _archetype_from_authoring_row(row: dict[str, Any]) -> str:
    raw = row.get("authoring_bundle_json")
    bundle = loads_json(raw, {}) if isinstance(raw, str) or raw is None else raw
    if not isinstance(bundle, dict):
        raise HTTPException(status_code=400, detail={"code": "unsupported_archetype_diff"})
    if is_decision_tree_bundle(bundle):
        return "decision_tree"
    if is_weighted_scoring_bundle(bundle):
        return "weighted_scoring"
    raise HTTPException(status_code=400, detail={"code": "unsupported_archetype_diff"})


def _validate_regression_suite_cases(archetype: str, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    try:
        if archetype == "decision_tree":
            payload = _DecisionTreePreviewBatchRequest.model_validate(
                {"base_version_id": "suite-validation", "cases": cases}
            )
            return [item.model_dump(exclude_none=True) for item in payload.cases]
        if archetype == "weighted_scoring":
            payload = _WeightedScoringPreviewBatchRequest.model_validate(
                {"base_version_id": "suite-validation", "cases": cases}
            )
            return [item.model_dump(exclude_none=True) for item in payload.cases]
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_regression_suite_cases", "errors": exc.errors()},
        ) from exc
    raise HTTPException(status_code=400, detail={"code": "unsupported_regression_suite_archetype"})


def _regression_suite_response(row: dict[str, Any]) -> dict[str, Any]:
    cases = loads_json(row.get("cases_json"), [])
    return {
        "suite_id": row.get("suite_id"),
        "skill_id": row.get("skill_id"),
        "archetype": row.get("archetype"),
        "suite_name": row.get("suite_name"),
        "cases": cases if isinstance(cases, list) else [],
        "is_default": bool(row.get("is_default")),
        "created_by": row.get("created_by"),
        "updated_by": row.get("updated_by"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _normalized_regression_suite_name(value: str) -> str:
    suite_name = str(value or "").strip()
    if not suite_name:
        raise HTTPException(status_code=422, detail={"code": "regression_suite_name_required"})
    return suite_name


def _assert_regression_suite_name_available(
    conn: Any,
    skill_id: str,
    archetype: str,
    suite_name: str,
    *,
    exclude_suite_id: str | None = None,
) -> None:
    params: tuple[Any, ...]
    sql = """
        SELECT suite_id
        FROM skill_regression_suites
        WHERE skill_id = %s
          AND archetype = %s
          AND LOWER(suite_name) = LOWER(%s)
        """
    params = (skill_id, archetype, suite_name)
    if exclude_suite_id:
        sql += " AND suite_id <> %s"
        params = (skill_id, archetype, suite_name, exclude_suite_id)
    row = fetch_one(conn, sql, params)
    if row:
        raise HTTPException(
            status_code=409,
            detail={"code": "regression_suite_name_conflict", "suite_name": suite_name},
        )


def _clear_default_regression_suite(conn: Any, skill_id: str, archetype: str) -> None:
    execute(
        conn,
        """
        UPDATE skill_regression_suites
        SET is_default = FALSE
        WHERE skill_id = %s AND archetype = %s AND is_default = TRUE
        """,
        (skill_id, archetype),
    )


def _raise_regression_suite_constraint_error(exc: Exception, *, suite_name: str) -> None:
    constraint_name = str(getattr(getattr(exc, "diag", None), "constraint_name", "") or "").lower()
    message = f"{constraint_name} {exc}".lower()
    if "uq_skill_regression_suites_name_ci" in message:
        raise HTTPException(
            status_code=409,
            detail={"code": "regression_suite_name_conflict", "suite_name": suite_name},
        ) from exc
    if "uq_skill_regression_suites_default" in message:
        raise HTTPException(
            status_code=409,
            detail={"code": "regression_suite_default_conflict"},
        ) from exc


def _load_regression_suite(conn: Any, skill_id: str, suite_id: str, *, archetype: str | None = None) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT *
        FROM skill_regression_suites
        WHERE skill_id = %s AND suite_id = %s
        """,
        (skill_id, suite_id),
    )
    if not row:
        raise HTTPException(status_code=404, detail={"code": "regression_suite_not_found"})
    if archetype is not None and str(row.get("archetype") or "") != archetype:
        raise HTTPException(status_code=400, detail={"code": "regression_suite_archetype_mismatch"})
    return row


def _load_published_authoring_row_for_skill(conn: Any, skill_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT
          sv.*,
          s.skill_name,
          s.status AS skill_status,
          s.archived_at AS skill_archived_at,
          s.applicable_review_type
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_id = %s AND sv.is_published = 1
        ORDER BY sv.created_at DESC
        LIMIT 1
        """,
        (skill_id,),
    )
    if not row:
        skill = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s", (skill_id,))
        if not skill:
            raise HTTPException(status_code=404, detail={"code": "skill_not_found"})
        raise HTTPException(status_code=400, detail={"code": "skill_no_published_version"})
    return row


def _decision_tree_batch_result_from_cases(
    *,
    skill_id: str,
    base_version_id: str,
    preview_bundle: dict[str, Any],
    review_type: str,
    cases: list[_DecisionTreePreviewCase],
    edited_counts: dict[str, int],
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for index, item in enumerate(cases):
        preview = _decision_tree_preview_data(
            skill_id=skill_id,
            base_version_id=base_version_id,
            preview_bundle=preview_bundle,
            review_type=review_type,
            parsed_text=item.parsed_text,
            patient_facts=item.patient_facts,
            edited_counts=edited_counts,
        )
        has_expected = _has_expected_assertions(item.expected)
        failures = _decision_tree_expectation_failures(expected=item.expected, preview=preview) if has_expected else []
        status = "failed" if failures else "passed"
        if not has_expected:
            status = "skipped"
        results.append(
            {
                "index": index,
                "name": item.name,
                "status": status,
                "passed": status == "passed",
                "failures": failures,
                "expected": item.expected.model_dump(exclude_none=True) if item.expected else {},
                "summary": preview["summary"],
                "criteria_results": preview["criteria_results"],
                "risk_groups": preview["risk_groups"],
                "recommended_actions": preview["recommended_actions"],
                "degraded": preview["degraded"],
                "degraded_reason": preview["degraded_reason"],
                "warnings": preview["warnings"],
            }
        )
    passed = sum(1 for item in results if item.get("status") == "passed")
    skipped = sum(1 for item in results if item.get("status") == "skipped")
    return {
        "skill_id": skill_id,
        "base_version_id": base_version_id,
        "artifact_kind": preview_bundle.get("artifact_kind"),
        "title": preview_bundle.get("title"),
        "total": len(results),
        "passed": passed,
        "failed": sum(1 for item in results if item.get("status") == "failed"),
        "skipped": skipped,
        "results": results,
        "edited": edited_counts,
    }


def _weighted_scoring_batch_result_from_cases(
    *,
    skill_id: str,
    base_version_id: str,
    preview_bundle: dict[str, Any],
    review_type: str,
    cases: list[_WeightedScoringPreviewCase],
    edited_counts: dict[str, int],
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for index, item in enumerate(cases):
        values = item.values if item.values else item.patient_facts
        preview = _weighted_scoring_preview_data(
            skill_id=skill_id,
            base_version_id=base_version_id,
            bundle=preview_bundle,
            review_type=review_type,
            values=values,
            parsed_text=item.parsed_text,
        )
        has_expected = _has_weighted_scoring_expected_assertions(item.expected)
        failures = _weighted_scoring_expectation_failures(expected=item.expected, preview=preview) if has_expected else []
        status = "failed" if failures else "passed"
        if not has_expected:
            status = "skipped"
        results.append(
            {
                "index": index,
                "name": item.name,
                "status": status,
                "passed": status == "passed",
                "failures": failures,
                "expected": item.expected.model_dump(exclude_none=True) if item.expected else {},
                "summary": preview["summary"],
                "indicator_scores": preview["indicator_scores"],
                "value_sources": preview["value_sources"],
                "recommended_actions": preview["recommended_actions"],
                "degraded": preview["degraded"],
                "degraded_reason": preview["degraded_reason"],
                "warnings": preview["warnings"],
            }
        )
    passed = sum(1 for item in results if item.get("status") == "passed")
    skipped = sum(1 for item in results if item.get("status") == "skipped")
    return {
        "skill_id": skill_id,
        "base_version_id": base_version_id,
        "artifact_kind": preview_bundle.get("artifact_kind"),
        "title": preview_bundle.get("title"),
        "total": len(results),
        "passed": passed,
        "failed": sum(1 for item in results if item.get("status") == "failed"),
        "skipped": skipped,
        "results": results,
        "edited": edited_counts,
    }


def _assert_regression_suite_gate_passed(
    conn: Any,
    *,
    skill_id: str,
    suite_id: str | None,
    archetype: str,
    base_version_id: str,
    preview_bundle: dict[str, Any],
    review_type: str,
    edited_counts: dict[str, int],
) -> dict[str, Any] | None:
    if not suite_id:
        return None
    suite = _load_regression_suite(conn, skill_id, suite_id, archetype=archetype)
    cases = _validate_regression_suite_cases(
        archetype,
        loads_json(suite.get("cases_json"), []),
    )
    if archetype == "decision_tree":
        payload = _DecisionTreePreviewBatchRequest.model_validate(
            {"base_version_id": base_version_id, "cases": cases}
        )
        result = _decision_tree_batch_result_from_cases(
            skill_id=skill_id,
            base_version_id=base_version_id,
            preview_bundle=preview_bundle,
            review_type=review_type,
            cases=payload.cases,
            edited_counts=edited_counts,
        )
    else:
        payload = _WeightedScoringPreviewBatchRequest.model_validate(
            {"base_version_id": base_version_id, "cases": cases}
        )
        result = _weighted_scoring_batch_result_from_cases(
            skill_id=skill_id,
            base_version_id=base_version_id,
            preview_bundle=preview_bundle,
            review_type=review_type,
            cases=payload.cases,
            edited_counts=edited_counts,
        )
    if int(result.get("failed") or 0) > 0:
        raise HTTPException(
            status_code=409,
            detail={"code": "regression_suite_gate_failed", "suite_id": suite_id, "result": result},
        )
    if int(result.get("passed") or 0) <= 0:
        raise HTTPException(
            status_code=409,
            detail={"code": "regression_suite_gate_not_asserted", "suite_id": suite_id, "result": result},
        )
    return result


def _append_change(
    changes: list[dict[str, Any]],
    *,
    path: str,
    label: str,
    before: Any,
    after: Any,
) -> None:
    if before != after:
        if before is None and after is not None:
            kind = "added"
        elif before is not None and after is None:
            kind = "removed"
        else:
            kind = "changed"
        changes.append({"path": path, "label": label, "before": before, "after": after, "kind": kind})


def _indexed_pairs(
    before_items: Any,
    after_items: Any,
) -> list[tuple[int, dict[str, Any] | None, dict[str, Any] | None]]:
    before_list = before_items if isinstance(before_items, list) else []
    after_list = after_items if isinstance(after_items, list) else []
    pairs: list[tuple[int, dict[str, Any] | None, dict[str, Any] | None]] = []
    for index in range(max(len(before_list), len(after_list))):
        before = before_list[index] if index < len(before_list) and isinstance(before_list[index], dict) else None
        after = after_list[index] if index < len(after_list) and isinstance(after_list[index], dict) else None
        pairs.append((index, before, after))
    return pairs


def _diff_decision_tree_bundles(base_bundle: dict[str, Any], target_bundle: dict[str, Any]) -> list[dict[str, Any]]:
    base_config = base_bundle.get("archetype_config") if isinstance(base_bundle.get("archetype_config"), dict) else {}
    target_config = target_bundle.get("archetype_config") if isinstance(target_bundle.get("archetype_config"), dict) else {}
    changes: list[dict[str, Any]] = []
    base_criteria = {str(item.get("id") or ""): item for item in base_config.get("criteria") or [] if isinstance(item, dict)}
    target_criteria = {str(item.get("id") or ""): item for item in target_config.get("criteria") or [] if isinstance(item, dict)}
    for criterion_id in sorted(set(base_criteria) | set(target_criteria)):
        before = base_criteria.get(criterion_id, {})
        after = target_criteria.get(criterion_id, {})
        _append_change(changes, path=f"criteria.{criterion_id}.label", label=f"条件 {criterion_id} 名称", before=before.get("label"), after=after.get("label"))
        _append_change(changes, path=f"criteria.{criterion_id}.keywords", label=f"条件 {criterion_id} 关键词", before=before.get("keywords"), after=after.get("keywords"))
    base_actions = {str(item.get("id") or ""): item for item in base_config.get("actions") or [] if isinstance(item, dict)}
    target_actions = {str(item.get("id") or ""): item for item in target_config.get("actions") or [] if isinstance(item, dict)}
    for action_id in sorted(set(base_actions) | set(target_actions)):
        before = base_actions.get(action_id, {})
        after = target_actions.get(action_id, {})
        _append_change(changes, path=f"actions.{action_id}.label", label=f"动作 {action_id} 标题", before=before.get("label"), after=after.get("label"))
        _append_change(changes, path=f"actions.{action_id}.text", label=f"动作 {action_id} 说明", before=before.get("text"), after=after.get("text"))
    base_reassessment = base_config.get("reassessment") if isinstance(base_config.get("reassessment"), dict) else {}
    target_reassessment = target_config.get("reassessment") if isinstance(target_config.get("reassessment"), dict) else {}
    _append_change(
        changes,
        path="reassessment.instruction",
        label="复评说明",
        before=base_reassessment.get("instruction"),
        after=target_reassessment.get("instruction"),
    )
    return changes


def _diff_weighted_scoring_bundles(base_bundle: dict[str, Any], target_bundle: dict[str, Any]) -> list[dict[str, Any]]:
    base_config = base_bundle.get("archetype_config") if isinstance(base_bundle.get("archetype_config"), dict) else {}
    target_config = target_bundle.get("archetype_config") if isinstance(target_bundle.get("archetype_config"), dict) else {}
    changes: list[dict[str, Any]] = []
    base_sources = {str(item.get("source_id") or ""): item for item in base_config.get("value_sources") or [] if isinstance(item, dict)}
    target_sources = {str(item.get("source_id") or ""): item for item in target_config.get("value_sources") or [] if isinstance(item, dict)}
    for source_id in sorted(set(base_sources) | set(target_sources)):
        _append_change(
            changes,
            path=f"value_sources.{source_id}.label",
            label=f"字段 {source_id} 名称",
            before=base_sources.get(source_id, {}).get("label"),
            after=target_sources.get(source_id, {}).get("label"),
        )
    base_indicators = {str(item.get("id") or ""): item for item in _weighted_scoring_iter_indicators(base_config.get("indicators") or [])}
    target_indicators = {str(item.get("id") or ""): item for item in _weighted_scoring_iter_indicators(target_config.get("indicators") or [])}
    for indicator_id in sorted(set(base_indicators) | set(target_indicators)):
        before = base_indicators.get(indicator_id, {})
        after = target_indicators.get(indicator_id, {})
        _append_change(changes, path=f"indicators.{indicator_id}.label", label=f"指标 {indicator_id} 名称", before=before.get("label"), after=after.get("label"))
        _append_change(changes, path=f"indicators.{indicator_id}.weight", label=f"指标 {indicator_id} 权重", before=before.get("weight"), after=after.get("weight"))
        before_rule = before.get("scoring_rule") if isinstance(before.get("scoring_rule"), dict) else {}
        after_rule = after.get("scoring_rule") if isinstance(after.get("scoring_rule"), dict) else {}
        for index, before_level, after_level in _indexed_pairs(before_rule.get("levels"), after_rule.get("levels")):
            _append_change(
                changes,
                path=f"rules.{indicator_id}.levels.{index}.label",
                label=f"{indicator_id} rubric {index + 1} 名称",
                before=before_level.get("label") if before_level else None,
                after=after_level.get("label") if after_level else None,
            )
            _append_change(
                changes,
                path=f"rules.{indicator_id}.levels.{index}.points",
                label=f"{indicator_id} rubric {index + 1} 分值",
                before=before_level.get("points") if before_level else None,
                after=after_level.get("points") if after_level else None,
            )
        for index, before_rule_item, after_rule_item in _indexed_pairs(before_rule.get("rules"), after_rule.get("rules")):
            _append_change(
                changes,
                path=f"rules.{indicator_id}.rules.{index}.points",
                label=f"{indicator_id} 条件 {index + 1} 分值",
                before=before_rule_item.get("points") if before_rule_item else None,
                after=after_rule_item.get("points") if after_rule_item else None,
            )
        _append_change(changes, path=f"rules.{indicator_id}.default_points", label=f"{indicator_id} 默认分", before=before_rule.get("default_points"), after=after_rule.get("default_points"))
    base_grade_rules = (base_config.get("normalization") or {}).get("grade_rules") if isinstance(base_config.get("normalization"), dict) else []
    target_grade_rules = (target_config.get("normalization") or {}).get("grade_rules") if isinstance(target_config.get("normalization"), dict) else []
    for index, before, after in _indexed_pairs(base_grade_rules, target_grade_rules):
        _append_change(
            changes,
            path=f"normalization.grade_rules.{index}.grade",
            label=f"等级规则 {index + 1} 名称",
            before=before.get("grade") if before else None,
            after=after.get("grade") if after else None,
        )
        _append_change(
            changes,
            path=f"normalization.grade_rules.{index}.gte",
            label=f"等级规则 {index + 1} gte",
            before=before.get("gte") if before else None,
            after=after.get("gte") if after else None,
        )
        _append_change(
            changes,
            path=f"normalization.grade_rules.{index}.lt",
            label=f"等级规则 {index + 1} lt",
            before=before.get("lt") if before else None,
            after=after.get("lt") if after else None,
        )
    return changes


@router.get("/{skill_id}/regression-suites")
def list_regression_suites(
    skill_id: str,
    archetype: Optional[str] = Query(default=None),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    _ = current_user
    params: tuple[Any, ...]
    where = "WHERE skill_id = %s"
    params = (skill_id,)
    if archetype:
        normalized = _supported_regression_archetype(archetype)
        where += " AND archetype = %s"
        params = (skill_id, normalized)
    rows = fetch_all(
        conn,
        f"""
        SELECT *
        FROM skill_regression_suites
        {where}
        ORDER BY is_default DESC, updated_at DESC, suite_name ASC
        """,
        params,
    )
    return ok([_regression_suite_response(row) for row in rows])


@router.post("/{skill_id}/regression-suites")
async def save_regression_suite(
    skill_id: str,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    unsupported = sorted((set(body) - _REGRESSION_SUITE_ALLOWED_FIELDS) | (set(body) & _DECISION_TREE_EDIT_FORBIDDEN_FIELDS))
    if unsupported:
        raise HTTPException(status_code=400, detail={"code": "unsupported_field", "fields": unsupported})
    try:
        payload = _RegressionSuiteSaveRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_regression_suite_request", "errors": exc.errors()},
        ) from exc
    archetype = _supported_regression_archetype(payload.archetype)
    suite_name = _normalized_regression_suite_name(payload.suite_name)
    cases = _validate_regression_suite_cases(archetype, payload.cases)
    skill_row = _load_published_authoring_row_for_skill(conn, skill_id)
    try:
        skill_archetype = _archetype_from_authoring_row(skill_row)
    except HTTPException as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "regression_suite_archetype_skill_mismatch",
                "skill_archetype": "unsupported",
                "suite_archetype": archetype,
            },
        ) from exc
    if skill_archetype != archetype:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "regression_suite_archetype_skill_mismatch",
                "skill_archetype": skill_archetype,
                "suite_archetype": archetype,
            },
        )
    _assert_regression_suite_name_available(conn, skill_id, archetype, suite_name)
    now = utc_now_iso()
    suite_id = str(uuid.uuid4())
    if payload.is_default:
        _clear_default_regression_suite(conn, skill_id, archetype)
    try:
        execute(
            conn,
            """
            INSERT INTO skill_regression_suites(
              suite_id, skill_id, archetype, suite_name, cases_json, is_default,
              created_by, updated_by, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                suite_id,
                skill_id,
                archetype,
                suite_name,
                dumps_json(cases),
                payload.is_default,
                current_user.user_id,
                current_user.user_id,
                now,
                now,
            ),
        )
    except Exception as exc:
        _raise_regression_suite_constraint_error(exc, suite_name=suite_name)
        raise
    return ok(
        {
            "suite_id": suite_id,
            "skill_id": skill_id,
            "archetype": archetype,
            "suite_name": suite_name,
            "cases": cases,
            "is_default": payload.is_default,
            "created_by": current_user.user_id,
            "updated_by": current_user.user_id,
            "created_at": now,
            "updated_at": now,
        }
    )


@router.patch("/{skill_id}/regression-suites/{suite_id}")
async def update_regression_suite(
    skill_id: str,
    suite_id: str,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    unsupported = sorted((set(body) - _REGRESSION_SUITE_UPDATE_ALLOWED_FIELDS) | (set(body) & _DECISION_TREE_EDIT_FORBIDDEN_FIELDS))
    if unsupported:
        raise HTTPException(status_code=400, detail={"code": "unsupported_field", "fields": unsupported})
    if not body:
        raise HTTPException(status_code=400, detail={"code": "regression_suite_update_no_changes"})
    try:
        payload = _RegressionSuiteUpdateRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_regression_suite_request", "errors": exc.errors()},
        ) from exc

    suite = _load_regression_suite(conn, skill_id, suite_id)
    archetype = _supported_regression_archetype(str(suite.get("archetype") or ""))
    suite_name = str(suite.get("suite_name") or "")
    if "suite_name" in body:
        if payload.suite_name is None:
            raise HTTPException(status_code=422, detail={"code": "regression_suite_name_required"})
        suite_name = _normalized_regression_suite_name(payload.suite_name)
        _assert_regression_suite_name_available(conn, skill_id, archetype, suite_name, exclude_suite_id=suite_id)

    cases = loads_json(suite.get("cases_json"), [])
    if not isinstance(cases, list):
        cases = []
    if "cases" in body:
        if payload.cases is None:
            raise HTTPException(status_code=422, detail={"code": "invalid_regression_suite_cases"})
        cases = _validate_regression_suite_cases(archetype, payload.cases)

    existing_is_default = bool(suite.get("is_default"))
    is_default = existing_is_default
    if "is_default" in body:
        is_default = bool(payload.is_default)
    if is_default and not existing_is_default:
        _clear_default_regression_suite(conn, skill_id, archetype)

    now = utc_now_iso()
    try:
        execute(
            conn,
            """
            UPDATE skill_regression_suites
            SET suite_name = %s,
                cases_json = %s,
                is_default = %s,
                updated_by = %s,
                updated_at = %s
            WHERE skill_id = %s AND suite_id = %s
            """,
            (
                suite_name,
                dumps_json(cases),
                is_default,
                current_user.user_id,
                now,
                skill_id,
                suite_id,
            ),
        )
    except Exception as exc:
        _raise_regression_suite_constraint_error(exc, suite_name=suite_name)
        raise
    return ok(
        {
            "suite_id": suite_id,
            "skill_id": skill_id,
            "archetype": archetype,
            "suite_name": suite_name,
            "cases": cases,
            "is_default": is_default,
            "created_by": suite.get("created_by"),
            "updated_by": current_user.user_id,
            "created_at": suite.get("created_at"),
            "updated_at": now,
        }
    )


@router.delete("/{skill_id}/regression-suites/{suite_id}")
def delete_regression_suite(
    skill_id: str,
    suite_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    _ = current_user
    _load_regression_suite(conn, skill_id, suite_id)
    execute(
        conn,
        "DELETE FROM skill_regression_suites WHERE skill_id = %s AND suite_id = %s",
        (skill_id, suite_id),
    )
    return ok({"skill_id": skill_id, "suite_id": suite_id, "deleted": True})


@router.get("/{skill_id}/archetype-version-diff")
def get_archetype_version_diff(
    skill_id: str,
    base_version_id: str = Query(...),
    target_version_id: str = Query(...),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    _ = current_user
    base_row = _load_decision_tree_base_version(conn, skill_id, base_version_id)
    target_row = _load_decision_tree_base_version(conn, skill_id, target_version_id)
    archetype = _archetype_from_authoring_row(base_row)
    if _archetype_from_authoring_row(target_row) != archetype:
        raise HTTPException(status_code=400, detail={"code": "archetype_diff_mismatch"})
    base_bundle = _authoring_bundle_from_row(base_row, expected_archetype=archetype)
    target_bundle = _authoring_bundle_from_row(target_row, expected_archetype=archetype)
    if archetype == "decision_tree":
        changes = _diff_decision_tree_bundles(base_bundle, target_bundle)
    else:
        changes = _diff_weighted_scoring_bundles(base_bundle, target_bundle)
    summary: dict[str, int] = {}
    for item in changes:
        section = str(item.get("path") or "").split(".", 1)[0] or "other"
        summary[section] = summary.get(section, 0) + 1
    return ok(
        {
            "skill_id": skill_id,
            "base_version_id": base_version_id,
            "target_version_id": target_version_id,
            "archetype": archetype,
            "total_changes": len(changes),
            "summary": summary,
            "changes": changes,
        }
    )


@router.post("/{skill_id}/decision-tree-version")
async def save_decision_tree_light_edit(
    skill_id: str,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    unsupported = sorted(
        (set(body) - _DECISION_TREE_EDIT_ALLOWED_FIELDS) | (set(body) & _DECISION_TREE_EDIT_FORBIDDEN_FIELDS)
    )
    if unsupported:
        raise HTTPException(status_code=400, detail={"code": "unsupported_field", "fields": unsupported})
    try:
        payload = _DecisionTreeLightEditRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_decision_tree_edit_request", "errors": exc.errors()},
        ) from exc
    base_version_id = str(payload.base_version_id or "").strip()
    if not base_version_id:
        raise HTTPException(status_code=400, detail={"code": "base_version_id_required"})
    base_row = _load_decision_tree_base_version(conn, skill_id, base_version_id)
    bundle = _authoring_bundle_from_row(base_row)
    edited_bundle, edited_counts = _apply_decision_tree_light_edit(
        bundle,
        payload,
        edited_by=current_user.user_id,
    )
    _assert_regression_suite_gate_passed(
        conn,
        skill_id=skill_id,
        suite_id=payload.regression_suite_id,
        archetype="decision_tree",
        base_version_id=base_version_id,
        preview_bundle=edited_bundle,
        review_type=str(base_row.get("applicable_review_type") or ""),
        edited_counts=edited_counts,
    )
    version_id = _persist_decision_tree_edited_version(
        conn,
        skill_id=skill_id,
        base_row=base_row,
        authoring_bundle=edited_bundle,
        release_note=payload.release_note,
        publish=payload.publish,
        updated_by=current_user.user_id,
    )
    return ok(
        {
            "skill_id": skill_id,
            "skill_version_id": version_id,
            "version_id": version_id,
            "status": "published" if payload.publish else "draft",
            "archetype": "decision_tree",
            "edited": edited_counts,
        }
    )


@router.post("/{skill_id}/decision-tree-preview")
async def preview_decision_tree_light_edit(
    skill_id: str,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    unsupported = sorted(
        (set(body) - _DECISION_TREE_PREVIEW_ALLOWED_FIELDS) | (set(body) & _DECISION_TREE_EDIT_FORBIDDEN_FIELDS)
    )
    if unsupported:
        raise HTTPException(status_code=400, detail={"code": "unsupported_field", "fields": unsupported})
    try:
        payload = _DecisionTreePreviewRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_decision_tree_preview_request", "errors": exc.errors()},
        ) from exc
    base_version_id = str(payload.base_version_id or payload.version_id or "").strip()
    if not base_version_id:
        raise HTTPException(status_code=400, detail={"code": "base_version_id_required"})
    base_row = _load_decision_tree_base_version(conn, skill_id, base_version_id)
    bundle = _authoring_bundle_from_row(base_row)
    preview_bundle, edited_counts = _apply_decision_tree_light_edit(
        bundle,
        payload,
        edited_by=current_user.user_id,
        require_changes=False,
        annotate_extension=False,
    )

    return ok(
        _decision_tree_preview_data(
            skill_id=skill_id,
            base_version_id=base_version_id,
            preview_bundle=preview_bundle,
            review_type=str(base_row.get("applicable_review_type") or ""),
            parsed_text=payload.parsed_text,
            patient_facts=payload.patient_facts,
            edited_counts=edited_counts,
        )
    )


@router.post("/{skill_id}/decision-tree-preview-batch")
async def preview_decision_tree_light_edit_batch(
    skill_id: str,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    unsupported = sorted(
        (set(body) - _DECISION_TREE_PREVIEW_BATCH_ALLOWED_FIELDS) | (set(body) & _DECISION_TREE_EDIT_FORBIDDEN_FIELDS)
    )
    if unsupported:
        raise HTTPException(status_code=400, detail={"code": "unsupported_field", "fields": unsupported})
    try:
        payload = _DecisionTreePreviewBatchRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_decision_tree_preview_batch_request", "errors": exc.errors()},
        ) from exc
    base_version_id = str(payload.base_version_id or payload.version_id or "").strip()
    if not base_version_id:
        raise HTTPException(status_code=400, detail={"code": "base_version_id_required"})
    base_row = _load_decision_tree_base_version(conn, skill_id, base_version_id)
    bundle = _authoring_bundle_from_row(base_row)
    preview_bundle, edited_counts = _apply_decision_tree_light_edit(
        bundle,
        payload,
        edited_by=current_user.user_id,
        require_changes=False,
        annotate_extension=False,
    )
    review_type = str(base_row.get("applicable_review_type") or "")
    return ok(
        _decision_tree_batch_result_from_cases(
            skill_id=skill_id,
            base_version_id=base_version_id,
            preview_bundle=preview_bundle,
            review_type=review_type,
            cases=payload.cases,
            edited_counts=edited_counts,
        )
    )


@router.post("/{skill_id}/decision-tree-draft-from-text")
async def draft_decision_tree_light_edit_from_text(
    skill_id: str,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    unsupported = sorted(
        (set(body) - _DECISION_TREE_DRAFT_ALLOWED_FIELDS) | (set(body) & _DECISION_TREE_EDIT_FORBIDDEN_FIELDS)
    )
    if unsupported:
        raise HTTPException(status_code=400, detail={"code": "unsupported_field", "fields": unsupported})
    try:
        payload = _DecisionTreeDraftFromTextRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_decision_tree_draft_request", "errors": exc.errors()},
        ) from exc
    base_version_id = str(payload.base_version_id or "").strip()
    if not base_version_id:
        raise HTTPException(status_code=400, detail={"code": "base_version_id_required"})
    base_row = _load_decision_tree_base_version(conn, skill_id, base_version_id)
    bundle = _authoring_bundle_from_row(base_row)
    draft = _draft_decision_tree_edits_from_text(bundle, payload.draft_text)
    validation_payload = _DecisionTreePreviewRequest.model_validate(
        {
            "base_version_id": base_version_id,
            "criteria": draft["criteria"],
            "actions": draft["actions"],
            "reassessment": draft["reassessment"],
            "parsed_text": "",
            "patient_facts": {},
        }
    )
    _, edited_counts = _apply_decision_tree_light_edit(
        bundle,
        validation_payload,
        edited_by=current_user.user_id,
        require_changes=False,
        annotate_extension=False,
    )
    return ok(
        {
            "skill_id": skill_id,
            "base_version_id": base_version_id,
            "draft": draft,
            "edited": edited_counts,
            "requires_doctor_confirmation": True,
        }
    )


@router.post("/{skill_id}/weighted-scoring-preview")
async def preview_weighted_scoring(
    skill_id: str,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    _ = current_user
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    unsupported = sorted((set(body) - _WEIGHTED_SCORING_PREVIEW_ALLOWED_FIELDS) | (set(body) & _DECISION_TREE_EDIT_FORBIDDEN_FIELDS))
    if unsupported:
        raise HTTPException(status_code=400, detail={"code": "unsupported_field", "fields": unsupported})
    try:
        payload = _WeightedScoringPreviewRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_weighted_scoring_preview_request", "errors": exc.errors()},
        ) from exc
    base_version_id = str(payload.base_version_id or payload.version_id or "").strip()
    if not base_version_id:
        raise HTTPException(status_code=400, detail={"code": "base_version_id_required"})
    base_row = _load_decision_tree_base_version(conn, skill_id, base_version_id)
    bundle = _authoring_bundle_from_row(base_row, expected_archetype="weighted_scoring")
    preview_bundle, edited_counts = _apply_weighted_scoring_light_edit(
        copy.deepcopy(bundle),
        payload,
        edited_by=current_user.user_id,
        require_changes=False,
        annotate_extension=False,
    )
    values = payload.values if payload.values else payload.patient_facts
    data = _weighted_scoring_preview_data(
        skill_id=skill_id,
        base_version_id=base_version_id,
        bundle=preview_bundle,
        review_type=str(base_row.get("applicable_review_type") or ""),
        values=values,
        parsed_text=payload.parsed_text,
    )
    data["edited"] = edited_counts
    return ok(data)


@router.post("/{skill_id}/weighted-scoring-preview-batch")
async def preview_weighted_scoring_batch(
    skill_id: str,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    unsupported = sorted(
        (set(body) - _WEIGHTED_SCORING_PREVIEW_BATCH_ALLOWED_FIELDS) | (set(body) & _DECISION_TREE_EDIT_FORBIDDEN_FIELDS)
    )
    if unsupported:
        raise HTTPException(status_code=400, detail={"code": "unsupported_field", "fields": unsupported})
    try:
        payload = _WeightedScoringPreviewBatchRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_weighted_scoring_preview_batch_request", "errors": exc.errors()},
        ) from exc
    base_version_id = str(payload.base_version_id or payload.version_id or "").strip()
    if not base_version_id:
        raise HTTPException(status_code=400, detail={"code": "base_version_id_required"})
    base_row = _load_decision_tree_base_version(conn, skill_id, base_version_id)
    bundle = _authoring_bundle_from_row(base_row, expected_archetype="weighted_scoring")
    preview_bundle, edited_counts = _apply_weighted_scoring_light_edit(
        copy.deepcopy(bundle),
        payload,
        edited_by=current_user.user_id,
        require_changes=False,
        annotate_extension=False,
    )
    review_type = str(base_row.get("applicable_review_type") or "")
    return ok(
        _weighted_scoring_batch_result_from_cases(
            skill_id=skill_id,
            base_version_id=base_version_id,
            preview_bundle=preview_bundle,
            review_type=review_type,
            cases=payload.cases,
            edited_counts=edited_counts,
        )
    )


@router.post("/{skill_id}/weighted-scoring-version")
async def save_weighted_scoring_light_edit(
    skill_id: str,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail={"code": "invalid_body", "message": "body must be an object"})
    unsupported = sorted(
        (set(body) - _WEIGHTED_SCORING_EDIT_ALLOWED_FIELDS) | (set(body) & _DECISION_TREE_EDIT_FORBIDDEN_FIELDS)
    )
    if unsupported:
        raise HTTPException(status_code=400, detail={"code": "unsupported_field", "fields": unsupported})
    try:
        payload = _WeightedScoringLightEditRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_weighted_scoring_edit_request", "errors": exc.errors()},
        ) from exc
    base_version_id = str(payload.base_version_id or "").strip()
    if not base_version_id:
        raise HTTPException(status_code=400, detail={"code": "base_version_id_required"})
    base_row = _load_decision_tree_base_version(conn, skill_id, base_version_id)
    bundle = _authoring_bundle_from_row(base_row, expected_archetype="weighted_scoring")
    edited_bundle, edited_counts = _apply_weighted_scoring_light_edit(
        bundle,
        payload,
        edited_by=current_user.user_id,
    )
    _assert_regression_suite_gate_passed(
        conn,
        skill_id=skill_id,
        suite_id=payload.regression_suite_id,
        archetype="weighted_scoring",
        base_version_id=base_version_id,
        preview_bundle=edited_bundle,
        review_type=str(base_row.get("applicable_review_type") or ""),
        edited_counts=edited_counts,
    )
    version_id = _persist_weighted_scoring_edited_version(
        conn,
        skill_id=skill_id,
        base_row=base_row,
        authoring_bundle=edited_bundle,
        release_note=payload.release_note,
        publish=payload.publish,
        updated_by=current_user.user_id,
    )
    return ok(
        {
            "skill_id": skill_id,
            "skill_version_id": version_id,
            "version_id": version_id,
            "status": "published" if payload.publish else "draft",
            "archetype": "weighted_scoring",
            "edited": edited_counts,
        }
    )


@router.post("/{skill_id}/versions")
def create_skill_version_item(
    skill_id: str,
    payload: CreateSkillVersionRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    _require_skill_authoring_access(conn, skill_id, current_user)
    try:
        from app.services.skill_reference_scope_service import reject_external
        reject_external(payload.authoring_meta)
        reject_external((payload.authoring_bundle or {}).get('authoring_meta'))
        version_id = create_skill_version(
            conn,
            skill_id,
            payload.model_dump(exclude_unset=True),
            caller_is_admin=current_user.role == "admin",
            catalog_privileged=current_user.role in ("admin", "dev"),
            caller_user_id=current_user.user_id,
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok({"version_id": version_id})


@router.post("/{skill_id}/versions/save-and-publish")
def save_and_publish_version(
    skill_id: str,
    payload: CreateSkillVersionRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Atomic create + publish for InlineSkillEditor."""
    _require_skill_authoring_access(conn, skill_id, current_user)
    try:
        from app.services.skill_reference_scope_service import reject_external
        reject_external(payload.authoring_meta)
        reject_external((payload.authoring_bundle or {}).get('authoring_meta'))
        version_id = create_skill_version(
            conn,
            skill_id,
            payload.model_dump(exclude_unset=True),
            caller_is_admin=current_user.role == "admin",
            catalog_privileged=current_user.role in ("admin", "dev"),
            caller_user_id=current_user.user_id,
        )
        warnings = publish_version(
            conn,
            skill_id,
            version_id,
            release_note="编辑器保存",
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
            caller="skills_save_and_publish",
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    conn.commit()
    batch = _try_record_batch_draft(conn, skill_id=skill_id, version_id=version_id)
    return ok({"version_id": version_id, "warnings": warnings, **batch})


@router.post("/{skill_id}/compile")
def compile_skill_version(
    skill_id: str,
    payload: CompileSkillRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    _require_skill_authoring_access(conn, skill_id, current_user)
    try:
        result = compile_version(conn, skill_id, payload.version_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("/{skill_id}/validate")
def validate_skill_version(
    skill_id: str,
    payload: ValidateSkillRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    _require_skill_authoring_access(conn, skill_id, current_user)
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
    _require_skill_authoring_access(conn, skill_id, current_user)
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
            **({'workspace_review_run_id': str(payload.workspace_review_run_id)} if payload.workspace_review_run_id else {}),
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    # The workflow compiler must resolve a durably published single capability.
    # Draft generation must never undo this publication.
    conn.commit()
    batch = _try_record_batch_draft(conn, skill_id=skill_id, version_id=payload.version_id)
    return ok({"skill_id": skill_id, "version_id": payload.version_id, "status": "published", "warnings": warnings,
        **batch})


@router.get("/{skill_id}/versions/{version_id}/workspace-review-readiness")
def workspace_review_readiness(skill_id: uuid.UUID, version_id: uuid.UUID, conn=Depends(get_db),
                               current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.authoring_workspace_identity import review_readiness

    _require_skill_authoring_access(conn, str(skill_id), current_user)
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                        (str(skill_id), str(version_id)))
    result = review_readiness(conn, version) if version else None
    if result is None:
        raise HTTPException(404, "Workspace review not found")
    return ok(result)


def _try_record_batch_draft(conn, *, skill_id: str, version_id: str) -> dict:
    try:
        from app.services.authoring_record_batch_service import materialize_record_batch_after_publish
        from app.services.patient_record_publish_service import has_encounter_input

        with conn.transaction():
            version = fetch_one(conn, 'SELECT input_schema_json,is_published FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                                (skill_id, version_id))
            if not version or not version['is_published'] or not has_encounter_input(version):
                return {}
            warnings = []
            entry = materialize_record_batch_after_publish(conn, skill_id=skill_id, version_id=version_id, publish_warnings=warnings)
            if entry:
                return {'record_batch_entry': entry, **({'record_batch_message': '；'.join(warnings)} if warnings else {})}
            reason = '该版本不满足批量草稿生成条件'
    except Exception as exc:
        # Never expose arbitrary DB/configuration exception text to the client,
        # but keep the cause in the server log.
        logger.exception('record batch draft generation failed for %s/%s', skill_id, version_id)
        reason = '生成服务暂时不可用'
        if isinstance(exc, ValueError):
            codes = {code.strip() for code in str(exc).split(';')}
            if codes & {'workflow_input_unavailable:list<encounter>', 'trial_admin_dev_required',
                        'material_blocks_trial_admin_required', 'material_template_trial_admin_required'}:
                reason = '病历批量输入尚在验收中，验收通过后可生成批量草稿'
            elif 'workflow_dependency_unresolved' in str(exc):
                reason = '暂时无法解析已发布的单份能力依赖'
            elif str(exc) == 'record_batch_owner_required':
                reason = '单份能力尚未设置所有者'
    return {'record_batch_entry': None,
            'record_batch_message': f'批量草稿暂未生成：{reason}，可在能力详情点「生成批量草稿」重试'}


@router.post("/{skill_id}/versions/{version_id}/record-batch-draft")
def create_record_batch_draft(skill_id: str, version_id: str, conn=Depends(get_db),
        current_user: CurrentUser = Depends(require_role("member"))):
    from app.services.patient_record_publish_service import has_encounter_input

    _require_skill_authoring_access(conn, skill_id, current_user)
    version = fetch_one(conn, 'SELECT input_schema_json,is_published FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                        (skill_id, version_id))
    if not version:
        raise HTTPException(404, '找不到能力版本')
    if not version['is_published'] or not has_encounter_input(version):
        raise HTTPException(422, '只能为已发布的病历能力生成批量草稿')
    conn.commit()
    return ok(_try_record_batch_draft(conn, skill_id=skill_id, version_id=version_id))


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
def get_kb_recommendations(
    skill_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    _require_skill_authoring_access(conn, skill_id, current_user)
    try:
        recommendations = recommend_kb_docs_for_skill(
            conn,
            skill_id,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(recommendations)


@router.put("/{skill_id}/versions/{version_id}/revalidate")
def revalidate_skill_version(
    skill_id: str,
    version_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    _require_skill_authoring_access(conn, skill_id, current_user)
    try:
        result = revalidate_version(conn, skill_id, version_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.patch("/{skill_id}/versions/{version_id}/default-agent-auto-select")
def update_default_agent_auto_select(
    skill_id: str,
    version_id: str,
    payload: UpdateDefaultAgentAutoSelectRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        result = set_default_agent_auto_select(
            conn,
            skill_id=skill_id,
            version_id=version_id,
            enabled=payload.enabled,
            actor_user_id=current_user.user_id,
        )
    except ValueError as exc:
        _raise_for_value_error(exc)
    return ok(result)


@router.post("/{skill_id}/rollback")
def rollback_skill_version(
    skill_id: str,
    payload: RollbackSkillRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    _require_skill_authoring_access(conn, skill_id, current_user)
    try:
        rollback_skill(conn, skill_id, payload.target_version, user_id=current_user.user_id, is_admin=current_user.role == 'admin')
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
            caller_is_admin=True,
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
        "SELECT skill_id, owner_user_id, updated_by FROM skills WHERE skill_id = %s",
        (skill_id,),
    )
    if not row:
        raise HTTPException(status_code=404, detail="skill not found")

    # Only owner or admin can change visibility
    error = check_skill_edit(row, current_user)
    if error:
        raise HTTPException(status_code=403, detail=error)
    if payload.visibility_scope == "system" and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="system_visibility_admin_only")

    execute(
        conn,
        "UPDATE skills SET visibility_scope = %s WHERE skill_id = %s",
        (payload.visibility_scope, skill_id),
    )
    return ok({"skill_id": skill_id, "visibility_scope": payload.visibility_scope})


@router.get("/{skill_id}/snapshots/diff")
def diff_skill_version_snapshots(skill_id: str, a: str, b: str, conn=Depends(get_db),
                                current_user: CurrentUser = Depends(require_role("member"))):
    skill = get_skill_detail(conn, skill_id)
    if not skill:
        raise HTTPException(404, "skill not found")
    if check_skill_edit(skill, current_user):
        raise HTTPException(403, "你没有查看这些版本文件的权限")
    from app.services.skill_snapshot_service import diff_version_snapshots
    result = diff_version_snapshots(skill_id, a, b)
    if result.get("error"):
        raise HTTPException(404, result["error"])
    return ok(result)


@router.get('/{skill_id}/versions/{version_id}/decision')
def read_decision_version(skill_id: str, version_id: str, conn=Depends(get_db),
                          current_user: CurrentUser = Depends(require_role('member'))):
    skill = get_skill_detail(conn, skill_id)
    if not skill:
        raise HTTPException(404, '找不到这个技能')
    if check_skill_edit(skill, current_user):
        raise HTTPException(403, '你没有查看这些版本文件的权限')
    from app.services.decision_rules_lifecycle import read_version_rules
    try:
        return ok(dict(decision=read_version_rules(conn, skill_id=skill_id, version_id=version_id)))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get('/{skill_id}/versions/{version_id}/decision/publish-gate')
def decision_publish_gate(skill_id: str, version_id: str, conn=Depends(get_db),
                          current_user: CurrentUser = Depends(require_role('member'))):
    skill = get_skill_detail(conn, skill_id)
    if not skill:
        raise HTTPException(404, '找不到这个技能')
    if check_skill_edit(skill, current_user):
        raise HTTPException(403, '你没有查看这些版本文件的权限')
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s', (skill_id, version_id))
    if not version:
        raise HTTPException(404, '找不到这个技能版本')
    from app.services.decision_rules_lifecycle import publish_gate
    from app.services.patient_record_publish_service import assert_encounter_publish_ready
    try:
        gate = publish_gate(conn, version)
        try:
            assert_encounter_publish_ready(conn, version)
            gate['items'].append(dict(code='record_admin_review', passed=True, message='病历核对要求已满足'))
        except ValueError:
            gate['items'].append(dict(code='record_admin_review', passed=False, message='还需要管理员核对病历内容和原文'))
            gate['ready'] = False
        return ok(gate)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
