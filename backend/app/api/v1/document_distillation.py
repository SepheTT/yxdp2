from __future__ import annotations

import json
import logging
import re
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.api.deps import require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.services import document_distillation_workbench as workbench
from app.services.document_distillation_pipeline import (
    DocumentDistillationError,
    SCOPE_ARTIFACT_MODE,
    bind_model_authorization,
    confirm_distillation_scope,
    create_run_manifest,
    bind_document_governance,
    enqueue_document_distillation,
    human_decision_progress,
    human_decisions_hash,
    load_structure_artifacts,
    load_manifest as load_pipeline_manifest,
    prepare_preflight,
    protected_item_detail,
    redacted_status,
    review_items_summary,
    save_human_content_decisions,
    save_scope_resolutions,
    validate_multi_unit_run,
    validate_scope_run,
)
from app.services.document_distillation_operator import (
    inspect_distillation_run,
    run_operator_step,
)
from app.services.llm_registry_service import list_registry
from app.services.knowledge_item_service import import_workbench_run_to_knowledge_staging
from app.services.knowledge_item_service import (
    apply_knowledge_item_review_decisions,
    build_approved_source_grounding_candidates,
    export_knowledge_item_reviewer_pack,
)
from app.services.chat_service import create_session
from app.services.document_grounded_chat_service import list_remediation_cases
from app.services.document_distillation_repair_service import (
    activate_repair_revision,
    approve_and_activate_repair_revision,
    create_typed_repair_revision,
    decide_repair_revision,
    list_repair_revisions,
    load_remediation_repair_context,
    refresh_existing_skill_projection_after_repair,
    resolve_remediation_case_after_repairs,
    stage_repair_revision,
    triage_remediation_case,
)
from app.services.document_distillation_lifecycle_service import (
    activate_version, archive_version, compare_versions, create_document,
    get_current_derived_document, get_document, list_documents, list_events, list_versions, mark_in_review,
    register_version, resolve_chat_context, resolve_current_source_run, resolve_document_set_chat_context,
)
from app.core.storage import StorageKeyError, require_local_path
from app.services.document_parse_orchestrator_service import (
    DocumentParseOrchestratorError,
    build_parse_plan,
)
from app.services.document_distillation_workspace_service import (
    LIBRARY_PROJECTION_MAX_DOCUMENT_IDS,
    build_library_projection,
    get_document_workspace,
    list_document_remediation_cases,
    list_workspace_tasks,
    resolve_document_knowledge_for_file,
    resolve_document_source_recovery,
    scan_unfinished_task_counts,
)
from app.services.document_distillation_publish_service import publish_reviewed_distillation_version
from app.services.document_target_result_service import (
    resolve_document_target_results,
    save_target_result,
    sync_stale_target_run_manifests,
    target_result_summary,
)
from app.services.document_target_merge_service import (
    preview_target_merge,
    publish_target_merge,
)
from app.services.document_distillation_followup_service import (
    create_related_redistillation_run,
    create_retest_session,
    list_related_candidates,
)
from app.services.document_distillation_skill_projection_service import (
    finalize_deferred_semantic_projection,
    project_current_version_to_skill_kb,
    public_projection_result,
)
from app.services.document_parse_orchestrator_service import (
    DocumentParseOrchestratorError,
    load_document_table_preview,
    load_source_coverage_ledger,
    persist_coverage_ledger,
)
from app.services.document_source_coverage_service import CoverageStateConflict, apply_coverage_updates
from app.services.upload_service import resolve_uploaded_file_id, save_uploaded_files
from app.services.document_source_retrieval_service import (
    DEFAULT_SOURCE_CHUNK_PAGE_SIZE,
    MAX_SOURCE_CHUNK_PAGE_SIZE,
    MAX_SOURCE_CHUNK_QUERY_CHARS,
    read_current_source_chunks,
    retry_document_source_index,
)
from app.services.document_targeted_derivation_service import (
    create_targeted_derivation,
    preview_targeted_scope,
    reauthorize_targeted_derivation,
    set_targeted_status,
)


router = APIRouter(prefix="/document-distillation", tags=["document-distillation"])
logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[4]
WORKBENCH_ROOT = ROOT / "storage" / "document-distillation-workbench"
RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")

FORBIDDEN_RESPONSE_KEYS = {
    "quote_text",
    "quote_excerpt",
    "claim_text",
    "claim_excerpt",
    "section",
    "raw_model_output",
    "raw_model_outputs",
    "source_packet_text",
    "reviewer_note",
    "review_note",
}


class PrepareRunRequest(BaseModel):
    source_manifest: Optional[dict[str, Any]] = None
    source_packet_text: Optional[str] = None
    prompt_text: Optional[str] = None
    model_profile: Optional[dict[str, Any]] = None


class SealRunRequest(BaseModel):
    model_or_agent: str = Field(min_length=1)
    distiller_session_id: str = Field(min_length=1)
    capture_method: str = "manual_capture"
    post_edited: bool = False


class ImportStagingRequest(BaseModel):
    collection_id: Optional[str] = None
    apply: bool = False


class ApplyReviewRequest(BaseModel):
    decision_pack: Optional[dict[str, Any]] = None
    apply: bool = False


class HumanContentDecision(BaseModel):
    item_id: str = Field(min_length=1)
    action: str
    evidence_support: Optional[str] = None
    medical_usefulness: Optional[str] = None
    outlet_correctness: Optional[str] = None
    field_quality: Optional[str] = None
    pdf_spot_check_passed: bool = False
    revised_statement_text: Optional[str] = None
    reviewer_attested_source_support: bool = False
    expected_item_hash: Optional[str] = None
    expected_source_refs_hash: Optional[str] = None
    review_note: str = ""


class HumanContentDecisionsRequest(BaseModel):
    # Required, and empty-string-valid: "" is the honest snapshot of a run whose
    # reviewer decision file does not exist yet. Making it optional would let a
    # client that never read the current decisions overwrite another reviewer's.
    expected_decisions_hash: str
    decisions: list[HumanContentDecision]


class DistillationScopeRequest(BaseModel):
    mode: str = "full"
    objective_text: str = ""
    selected_structure_node_ids: list[str] = Field(default_factory=list)
    selected_knowledge_types: list[str] = Field(default_factory=list)
    desired_outlets: list[str] = Field(default_factory=list)


class ScopeResolutionRequest(BaseModel):
    expected_structure_map_hash: str
    expected_scope_hash: str
    decisions: list[dict[str, Any]] = Field(default_factory=list)


class ApproveForChatRequest(BaseModel):
    collection_id: str = Field(min_length=1)
    item_ids: list[str] = Field(default_factory=list)
    apply: bool = False


class CreateDocumentChatRequest(BaseModel):
    collection_id: Optional[str] = None
    document_id: Optional[str] = None
    model_name: Optional[str] = None


class CreateDocumentSetChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Existing document-set sessions retain their established five-document
    # ceiling.  The new controlled comparison contract applies its separate
    # three-document limit during server-owned enrollment.
    document_ids: list[str] = Field(min_length=1, max_length=5)
    model_name: Optional[str] = None
    controlled_excerpt_experiment: bool = False


class CreateDistilledDocumentRequest(BaseModel):
    title: str = Field(min_length=1)
    source_authority: str = Field(min_length=1)
    logical_source_key: str = Field(min_length=1)


class RegisterDistilledVersionRequest(BaseModel):
    run_id: str = Field(min_length=1)
    collection_id: str = Field(min_length=1)
    source_manifest_id: str = Field(min_length=1)
    source_file_sha256: str = Field(min_length=1)
    scope_hash: str = ""
    distillation_config_hash: str = ""
    coverage_complete: bool = False
    structure_blocker_count: int = 0
    unsupported_table_count: int = 0
    parent_version_id: Optional[str] = None
    operation_id: Optional[str] = None


class VersionTransitionRequest(BaseModel):
    apply: bool = False
    reason: str = ""
    expected_current_version_id: Optional[str] = None


class RemediationTriageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    triage_action: Literal["knowledge_repair", "retrieval_followup", "redistill", "no_action"]
    note: str = ""


class RepairEvidenceSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["approved_ref", "structural_block", "candidate_ref"]
    item_id: Optional[str] = None
    ref_index: Optional[int] = None
    structural_block_id: Optional[str] = None
    candidate_item_id: Optional[str] = None
    expected_candidate_hash: Optional[str] = None


class TypedRepairProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repair_type: Literal["claim_correction", "citation_replacement", "omission", "retraction"]
    target_item_id: Optional[str] = None
    claim_text: str = ""
    knowledge_category: Optional[str] = None
    topic: Optional[str] = None
    evidence_selections: list[RepairEvidenceSelection] = Field(default_factory=list)
    note: str = ""


class RepairDecisionRequest(BaseModel):
    decision: str
    note: str = ""


class RepairMutationRequest(BaseModel):
    apply: bool = False
    expected_proposal_hash: str = ""
    expected_item_hash: str = ""
    expected_source_refs_hash: str = ""


class ApproveAndActivateRepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = ""


class RegisterRunDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: Optional[str] = None


class PublishReviewedVersionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    apply: bool = False
    expected_current_version_id: str | None
    expected_scope_hash: Optional[str] = None
    expected_decisions_hash: Optional[str] = None
    expected_parse_run_id: Optional[str] = None
    expected_coverage_state_hash: Optional[str] = None
    expected_table_asset_hash: Optional[str] = None
    allow_coverage_regression: bool = False


class TargetedScopePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective_text: str = Field(min_length=1)


class CreateTargetedDerivationRequest(BaseModel):
    """Targets are baselined on the source anchor, never on the current version.

    `expected_current_version_id` is deliberately gone: it made a target created
    before another target's publish permanently unusable.
    """

    model_config = ConfigDict(extra="forbid")

    objective_text: str = Field(min_length=1)
    objective_hash: str = Field(min_length=1)
    # Legacy source runs carry this value. Canonical sources intentionally do
    # not: their immutable identity is source_document_id + parse_run_id + IR hash.
    source_run_id: str = ""
    source_document_id: Optional[str] = None
    parse_run_id: str = Field(min_length=1)
    document_ir_hash: str = Field(min_length=1)
    selected_structure_node_ids: list[str] = Field(min_length=1)
    model_transmission_authorized: bool


class TargetedDerivationMutationRequest(BaseModel):
    """Retry/reauthorize changes no version, so it takes no version guard."""

    model_config = ConfigDict(extra="forbid")


class SaveTargetResultRequest(BaseModel):
    """The full server-side snapshot a 独立保存 must prove it read.

    Every hash comes from a server response (target review status/coverage and
    review-items); the page may not fill any of them in from local state, and
    `expected_result_revision` is absent only on the very first save.
    """

    model_config = ConfigDict(extra="forbid")

    expected_scope_hash: str = Field(min_length=1)
    expected_decisions_hash: str = Field(min_length=1)
    expected_parse_run_id: str = Field(min_length=1)
    expected_coverage_state_hash: str = Field(min_length=1)
    expected_table_asset_hash: str = Field(min_length=1)
    expected_result_revision: Optional[int] = None


class TargetMergeConflictSelection(BaseModel):
    """Selections are addressed by the preview's stable ids, never by array index."""

    model_config = ConfigDict(extra="forbid")

    conflict_group_id: str = Field(min_length=1)
    selected_candidate_ids: list[str] = Field(min_length=1)


class TargetMergePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_result_ids: list[str] = Field(min_length=1)
    conflict_selections: list[TargetMergeConflictSelection] = Field(default_factory=list)
    allow_coverage_regression: bool = False


class TargetMergePublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_result_ids: list[str] = Field(min_length=1)
    conflict_selections: list[TargetMergeConflictSelection] = Field(default_factory=list)
    allow_coverage_regression: bool = False
    # The document-level CAS: two merges must not replace the current version
    # concurrently.
    expected_current_version_id: str | None
    # Recomputed server-side; a preview that predates a re-save fails closed.
    expected_merge_hash: str = Field(min_length=1)


def _conflict_selection_map(
    selections: list[TargetMergeConflictSelection],
) -> dict[str, list[str]]:
    mapped: dict[str, list[str]] = {}
    for selection in selections:
        if selection.conflict_group_id in mapped:
            raise ValueError("target_merge_conflict_selection_invalid")
        mapped[selection.conflict_group_id] = list(selection.selected_candidate_ids)
    return mapped


class DiscardTargetedDerivationRequest(BaseModel):
    """Discard takes no version guard: it changes no version."""

    model_config = ConfigDict(extra="forbid")


class SourceCoverageUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    coverage_unit_id: str = Field(min_length=1)
    coverage_status: Optional[Literal["extracted", "no_eligible_knowledge", "excluded_with_reason"]] = None
    reason: str = ""
    spot_check_decision: Optional[Literal["confirmed", "structure_mismatch"]] = None

    @model_validator(mode="after")
    def validate_action(self) -> SourceCoverageUpdate:
        if self.coverage_status is None and self.spot_check_decision is None:
            raise ValueError("coverage_update_action_required")
        return self


class SourceCoverageUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_coverage_state_hash: str = Field(min_length=1)
    updates: list[SourceCoverageUpdate] = Field(min_length=1)


TABLE_COVERAGE_CHILD_TYPES = {
    "table_caption",
    "table_footnote",
    "table_row",
    "table_cell",
}


def _prepare_source_coverage_updates(
    conn: Any,
    *,
    parse_row: dict[str, Any],
    ledger: dict[str, Any],
    updates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    units_by_id = {
        str(unit.get("coverage_unit_id") or ""): unit
        for unit in ledger.get("units") or []
        if str(unit.get("coverage_unit_id") or "")
    }
    if len({str(update.get("coverage_unit_id") or "") for update in updates}) != len(updates):
        raise ValueError("coverage_update_duplicate_unit")
    table_rows = fetch_all(
        conn,
        "SELECT table_id,structure_status FROM document_tables WHERE parse_run_id=%s",
        (parse_row["parse_run_id"],),
    )
    table_statuses = {
        str(row.get("table_id") or ""): str(row.get("structure_status") or "")
        for row in table_rows
        if str(row.get("table_id") or "")
    }

    not_a_table_ids: set[str] = set()
    for update in updates:
        unit = units_by_id.get(str(update.get("coverage_unit_id") or ""))
        if unit is None:
            raise ValueError("coverage_unit_not_found")
        source_ref = unit.get("source_ref") if isinstance(unit.get("source_ref"), dict) else {}
        table_id = str(source_ref.get("table_id") or "")
        if (
            unit.get("unit_type") == "table"
            and update.get("coverage_status") == "excluded_with_reason"
            and str(update.get("reason") or "").strip() == "not_a_table"
        ):
            if update.get("spot_check_decision") is not None:
                raise ValueError("coverage_not_a_table_mixed_update")
            if str(parse_row.get("parse_strategy") or "") != "fast":
                raise ValueError("coverage_not_a_table_strategy_forbidden")
            if table_statuses.get(table_id) not in {"placeholder", "needs_human_review"}:
                raise ValueError("coverage_not_a_table_structure_forbidden")
            not_a_table_ids.add(table_id)

    prepared: list[dict[str, Any]] = []
    for update in updates:
        unit = units_by_id[str(update.get("coverage_unit_id") or "")]
        source_ref = unit.get("source_ref") if isinstance(unit.get("source_ref"), dict) else {}
        table_id = str(source_ref.get("table_id") or "")
        is_not_a_table_parent = (
            unit.get("unit_type") == "table"
            and update.get("coverage_status") == "excluded_with_reason"
            and str(update.get("reason") or "").strip() == "not_a_table"
        )
        if table_id in not_a_table_ids and not is_not_a_table_parent:
            raise ValueError("coverage_not_a_table_mixed_update")

        spot_check_decision = update.get("spot_check_decision")
        if spot_check_decision:
            if unit.get("unit_type") != "table" or not table_id:
                raise ValueError("coverage_spot_check_table_required")
            if spot_check_decision == "confirmed":
                if table_statuses.get(table_id) != "structured":
                    raise ValueError("coverage_table_confirmation_unproven")
            else:
                update = {
                    **update,
                    "coverage_status": "needs_human_review",
                    "reason": "table_structure_mismatch",
                }

        if unit.get("unit_type") == "table" and update.get("coverage_status") is not None:
            if is_not_a_table_parent:
                continue
            if spot_check_decision != "structure_mismatch":
                raise ValueError("coverage_table_parent_status_forbidden")
        prepared.append(update)

    for table_id in sorted(not_a_table_ids):
        for unit_id, unit in sorted(units_by_id.items()):
            source_ref = unit.get("source_ref") if isinstance(unit.get("source_ref"), dict) else {}
            if str(source_ref.get("table_id") or "") != table_id:
                continue
            if unit.get("unit_type") not in {"table", *TABLE_COVERAGE_CHILD_TYPES}:
                continue
            prepared.append(
                {
                    "coverage_unit_id": unit_id,
                    "coverage_status": "excluded_with_reason",
                    "reason": "not_a_table",
                    **({"spot_check_decision": None} if unit.get("unit_type") == "table" else {}),
                }
            )
    return prepared


class RedistillRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["related", "full"] = "related"
    selected_structure_node_ids: list[str] = Field(default_factory=list)


class RetestSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_name: Optional[str] = None


def _repair_revision_summary(row: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "repair_revision_id", "case_id", "run_id", "collection_id", "repair_type", "target_item_id",
        "target_stable_item_key", "proposal_hash", "source_manifest_id_before", "source_manifest_id_after",
        "replacement_item_id", "replacement_review_status", "replacement_item_hash", "replacement_source_refs_hash",
        "status", "created_by", "reviewed_by",
        "created_at", "updated_at", "activated_at",
    }
    return {key: value for key, value in row.items() if key in allowed}


def _validate_typed_repair_payload(payload: dict[str, Any]) -> TypedRepairProposalRequest:
    try:
        return TypedRepairProposalRequest.model_validate(payload)
    except ValidationError as exc:
        raise _api_error(400, "repair_request_invalid") from exc


def _api_error(status_code: int, code: str, message: str | None = None) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message or code})


PHASE_B_ERROR_MESSAGES = {
    "coverage_state_conflict": "覆盖状态已更新，请刷新概览后重新提交。",
    "coverage_state_hash_mismatch": "覆盖状态已更新，请刷新概览后重新提交。",
    "coverage_state_hash_drift": "数据库覆盖状态校验失败，请刷新；若问题持续，请重新解析该文档。",
    "coverage_unit_state_hash_mismatch": "覆盖明细校验失败，请刷新；若问题持续，请重新解析该文档。",
    "distilled_publish_expected_coverage_required": "发布依据不完整，请刷新内容审核页面后重新预览并发布。",
    "distilled_publish_parse_incomplete": "文档解析尚未完成，请先完成或重试解析。",
    "distilled_publish_coverage_empty": "源内容覆盖尚未生成，请先完成预处理。",
    "distilled_publish_coverage_blocked": "请返回概览处理全部源内容阻断后再发布。",
    "distilled_publish_coverage_item_drift": "覆盖单元与已审核候选不一致，请刷新并重新审核。",
    "distilled_publish_coverage_item_mapping_drift": "已审核知识与覆盖映射不一致，请刷新并重新审核。",
    "distilled_publish_table_unconfirmed": "引用了尚未确认结构的表格，请先完成表格抽查。",
    "distilled_publish_coverage_regression": "新版本覆盖小于当前版本，请确认覆盖缩窄后重新发布。",
    "distilled_publish_parse_binding_mismatch": "解析运行绑定已变化，请刷新页面后重新预览。",
    "distilled_publish_source_file_drift": "源文件已变化，请重新解析并审核。",
    "distilled_publish_parse_run_drift": "解析运行已变化，请刷新页面后重新预览。",
    "distilled_publish_coverage_state_drift": "覆盖状态已变化，请刷新页面后重新预览。",
    "distilled_publish_table_asset_drift": "表格资产已变化，请刷新页面后重新预览。",
    "distilled_publish_version_drift": "已发布版本与当前审核依据不一致，请刷新页面。",
    "human_decisions_snapshot_stale": "审核决定已被其他审核者更新，请刷新审核页面后重新提交本批。",
    "targeted_draft_conflict": "该目标当前不在待审核状态，请刷新目标队列后重新选择。",
    "current_version_conflict": "当前整理结果已经变化，这个目标需要重新整理后才能发布。",
    "targeted_draft_already_active": "已有一个正在执行或待恢复的目标整理，请先完成或放弃它。",
    "targeted_model_route_required": "尚未配置文档定向整理模型，请先配置 document_distillation_extract 任务路由。",
    "targeted_model_route_drift": "文档定向整理模型路由已经变化，请刷新范围并重新授权。",
    "document_source_run_not_found": "这份文档还没有可用的原文处理结果，请先完成或重试原文解析。",
    "document_source_index_unavailable": "原文切片索引当前不可用，请先重试原文索引后再查看。",
    # 队列归属与提交补偿：一律说明"本次没有开始处理"，绝不把排队写入当成已完成。
    "queue_identity_mismatch": "这个任务属于另一个运行实例，当前实例不会执行它，请确认后端与文档处理进程使用同一运行实例。",
    "queue_identity_invalid": "这个任务的队列归属记录不完整，无法安全重试，请先检查该任务的运行记录。",
    "legacy_job_not_drained": "这份文档还有旧版本队列中的任务没有处理完，请先等待或按受控流程处理后再重试。",
    "legacy_job_may_be_active": "这份文档的旧任务可能仍在执行，请稍后再重试。",
    "legacy_identity_unproven": "无法确认这份文档旧任务的归属和状态，已停止自动处理，请人工确认后再重试。",
    "job_enqueue_orphaned": "任务提交没有成功，当前没有任何进程在处理它，请重新提交。",
    "job_attempt_failed": "上一次处理已经失败，请重新提交原文解析。",
    "enqueue_status_unknown": "无法确认任务是否提交成功，系统会在下次重试时先复核这次提交，请稍后再试。",
    "target_result_conflict": "这个目标的保存结果已被更新，请刷新审核页面后重新保存。",
    "target_result_document_mismatch": "该保存结果不属于这份文档。",
    "target_result_no_retained_items": "至少保留一条内容后才能保存这个目标。",
    "target_result_item_incomplete": "保留的候选缺少可保存的内容，请刷新审核页面。",
    "target_result_not_found": "找不到这个目标的保存结果，请刷新目标队列。",
    "target_merge_input_required": "请先选择要合并的已保存目标。",
    "target_merge_input_invalid": "合并输入不合法，请重新选择已保存目标。",
    "target_merge_input_stale": "有目标的原文已变化或已失效，请移除后重新预览。",
    "target_merge_conflict": "有目标在预览之后被重新保存，请刷新合并预览后重新发布。",
    "target_merge_conflict_unresolved": "还有冲突分组没有选择保留项，请先在抽屉中逐项确认。",
    "target_merge_conflict_selection_invalid": "冲突选择已失效，请刷新合并预览后重新选择。",
    "target_merge_coverage_regression": "合并结果覆盖小于当前整理结果，请确认覆盖缩窄后再发布。",
    "target_merge_result_empty": "本次合并没有可发布的内容。",
    "target_merge_collection_conflict": "这次合并已经生成过内容，请刷新当前整理结果。",
    "target_merge_item_conflict": "这次合并已经生成过内容，请刷新当前整理结果。",
    "target_merge_item_count_mismatch": "合并内容与预期条数不一致，请刷新预览后重试。",
    "target_merge_item_invalid": "合并内容未通过知识校验，请刷新预览后重试。",
    "target_merge_knowledge_review_blocked": "合并内容未通过知识审核校验，请刷新预览后重试。",
    "target_merge_source_ref_incomplete": "有保留内容缺少完整原文依据，无法合并发布。",
    "source_run_not_ready": "这份文档还没有可用的原文处理结果，请先完成或重试原文解析。",
    "document_source_already_available": "这份文档已经有可用的原文处理结果，无需重试原文解析。",
    "document_source_run_not_retryable": "这份文档没有可恢复的原文处理运行，请联系管理员处理。",
    "document_source_run_status_unavailable": "原文处理运行状态暂时不可用，请稍后重试。",
}

# Read-side translation of the source identity/index failures into the shared
# DocumentDistillationError mapping. Kept local so the retry endpoint's existing
# error contract is untouched.
SOURCE_CHUNK_ERROR_CODES = {
    "source_run_not_ready": "document_source_run_not_found",
    "document_source_index_unavailable": "document_source_index_unavailable",
}


def _resolve_run_dir(run_id: str) -> Path:
    run_id = (run_id or "").strip()
    if not run_id or not RUN_ID_RE.fullmatch(run_id):
        raise _api_error(400, "invalid_run_id")
    if run_id == "." or ".." in run_id or "/" in run_id or "\\" in run_id:
        raise _api_error(400, "invalid_run_id")

    root = WORKBENCH_ROOT.resolve()
    run_dir = (WORKBENCH_ROOT / run_id).resolve()
    try:
        run_dir.relative_to(root)
    except ValueError as exc:
        raise _api_error(403, "run_path_forbidden") from exc
    return run_dir


def _new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"distill-{stamp}-{secrets.token_hex(5)}"


def _relative_to_repo(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError as exc:
        raise _api_error(403, "run_path_forbidden") from exc


def _sha256_uri_text(text: str) -> str:
    return workbench.sha256_uri_text(text)


def _path_from_manifest(value: Any) -> Path:
    text = str(value or "").strip()
    if not text:
        raise _api_error(400, "source_manifest_required", "manifest path field is empty")
    candidate = Path(text)
    if candidate.is_absolute():
        resolved = candidate.resolve()
    else:
        resolved = (ROOT / candidate).resolve()
    root = WORKBENCH_ROOT.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise _api_error(403, "run_path_forbidden", "manifest path must remain inside workbench root") from exc
    return resolved


def _materialize_prepare_inputs(run_dir: Path, payload: PrepareRunRequest) -> tuple[Path | None, Path | None]:
    api_dir = run_dir / "_api_inputs"
    api_dir.mkdir(parents=True, exist_ok=True)

    manifest_path: Path | None = None
    if payload.source_manifest is not None:
        manifest = dict(payload.source_manifest)
        if payload.source_packet_text is not None:
            packet_path = run_dir / "source_packet.md"
            packet_path.parent.mkdir(parents=True, exist_ok=True)
            packet_path.write_text(payload.source_packet_text.rstrip() + "\n", encoding="utf-8")
            manifest["source_packet_path"] = _relative_to_repo(packet_path)
            manifest["source_packet_hash"] = _sha256_uri_text(packet_path.read_text(encoding="utf-8"))
        elif manifest.get("source_packet_path"):
            _path_from_manifest(manifest["source_packet_path"])

        if payload.prompt_text is not None:
            prompt_path = run_dir / "distillation_prompt.md"
            prompt_path.parent.mkdir(parents=True, exist_ok=True)
            prompt_path.write_text(payload.prompt_text.rstrip() + "\n", encoding="utf-8")
            manifest["prompt_path"] = _relative_to_repo(prompt_path)
            manifest["prompt_hash"] = _sha256_uri_text(prompt_path.read_text(encoding="utf-8"))
        elif manifest.get("prompt_path"):
            _path_from_manifest(manifest["prompt_path"])

        manifest_path = api_dir / "source_manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    profile_path: Path | None = None
    if payload.model_profile is not None:
        profile_path = api_dir / "model_profile.json"
        profile_path.write_text(json.dumps(payload.model_profile, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return manifest_path, profile_path


def _sanitize_payload(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            if key in FORBIDDEN_RESPONSE_KEYS:
                continue
            sanitized[key] = _sanitize_payload(item)
        return sanitized
    if isinstance(value, list):
        return [_sanitize_payload(item) for item in value]
    return value


def _map_exception(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    text = str(exc) or exc.__class__.__name__
    lower = text.lower()
    if isinstance(exc, CoverageStateConflict) or text in {"coverage_state_conflict", "coverage_state_hash_mismatch"}:
        return _api_error(409, text, PHASE_B_ERROR_MESSAGES.get(text))
    if isinstance(exc, DocumentParseOrchestratorError):
        if text in {"coverage_state_conflict", "coverage_state_hash_drift", "coverage_unit_state_hash_mismatch"}:
            return _api_error(409, text, PHASE_B_ERROR_MESSAGES.get(text))
        if text.endswith("_not_found"):
            return _api_error(404, text)
        return _api_error(400, text)
    if text in {
        "remediation_case_no_longer_repairable",
        "remediation_case_run_mismatch",
        "remediation_case_has_unfinished_repairs",
        "remediation_case_has_no_activated_repair",
        "repair_revision_run_mismatch",
        "repair_revision_state_conflict",
        "repair_revision_not_approved",
        "repair_revision_not_staged",
        "repair_target_item_drift",
        "repair_target_item_unavailable",
        "repair_target_item_mismatch",
        "repair_proposal_hash_mismatch",
        "repair_source_refs_hash_mismatch",
        "repair_item_hash_mismatch",
        "repair_quote_hash_mismatch",
        "repair_capsules_not_approved",
        "repair_knowledge_review_blocked",
        "repair_reviewer_not_independent",
        "repair_evidence_block_hash_mismatch",
        "repair_candidate_hash_mismatch",
        "repair_candidate_already_accepted",
        "repair_candidate_already_approved",
        "repair_candidate_document_mismatch",
        "distilled_publish_scope_drift",
        "distilled_publish_decision_drift",
        "distilled_publish_accepted_count_mismatch",
        "distilled_publish_knowledge_review_blocked",
        "distilled_publish_parse_binding_mismatch",
        "distilled_publish_source_file_drift",
        "distilled_publish_parse_incomplete",
        "distilled_publish_parse_run_drift",
        "distilled_publish_coverage_state_drift",
        "distilled_publish_table_asset_drift",
        "distilled_publish_coverage_empty",
        "distilled_publish_coverage_blocked",
        "distilled_publish_coverage_item_drift",
        "distilled_publish_coverage_item_mapping_drift",
        "distilled_publish_table_unconfirmed",
        "distilled_publish_coverage_regression",
        "distilled_publish_expected_coverage_required",
        "distilled_publish_version_drift",
        "distilled_run_already_registered",
        "redistill_related_scope_required",
        "remediation_case_not_redistill",
        "source_reparse_required",
        "targeted_draft_already_active",
        "targeted_source_stale",
        "targeted_scope_stale",
        "targeted_unit_state_stale",
        "targeted_unit_artifact_drift",
        "targeted_unit_artifact_missing",
        "targeted_units_incomplete",
        "targeted_candidate_mapping_drift",
        "targeted_source_ref_invalid",
        "targeted_draft_conflict",
        "targeted_reauthorization_not_allowed",
        "targeted_reauthorization_not_required",
        "current_version_conflict",
        "table_structure_untrusted",
        # 独立保存 / 合并发布 fail-closed states. Every one of these means "refresh
        # and look again", never "we published something anyway".
        "target_result_conflict",
        "target_result_document_mismatch",
        "target_result_no_retained_items",
        "target_result_item_incomplete",
        "target_merge_input_stale",
        "target_merge_conflict",
        "target_merge_conflict_unresolved",
        "target_merge_coverage_regression",
        "target_merge_result_empty",
        "target_merge_collection_conflict",
        "target_merge_item_conflict",
        "target_merge_item_count_mismatch",
        "target_merge_knowledge_review_blocked",
        "target_merge_source_ref_incomplete",
        "source_run_not_ready",
    }:
        return _api_error(409, text, PHASE_B_ERROR_MESSAGES.get(text))
    if text.startswith("target_merge_item_invalid:"):
        return _api_error(409, "target_merge_item_invalid", PHASE_B_ERROR_MESSAGES.get("target_merge_item_invalid"))
    if text in {
        "target_merge_input_required",
        "target_merge_input_invalid",
        "target_merge_conflict_selection_invalid",
    }:
        return _api_error(400, text, PHASE_B_ERROR_MESSAGES.get(text))
    if text.endswith("_not_found") or text.endswith("_missing"):
        return _api_error(404, text)
    if text in {
        "repair_evidence_role_forbidden",
        "repair_evidence_block_unavailable",
        "repair_evidence_page_margin_contaminated",
        "repair_table_cell_provenance_required",
    }:
        return _api_error(403, text)
    if text in {
        "remediation_triage_action_invalid",
        "repair_type_invalid",
        "repair_target_item_required",
        "repair_target_item_not_in_answer",
        "repair_omission_target_forbidden",
        "repair_knowledge_category_forbidden",
        "repair_knowledge_category_invalid",
        "repair_claim_text_required",
        "repair_proposal_incomplete",
        "repair_source_refs_incomplete",
        "repair_evidence_selection_required",
        "repair_evidence_selection_invalid",
        "repair_evidence_block_unsafe",
        "repair_retraction_evidence_forbidden",
        "repair_retraction_source_refs_forbidden",
        "redistill_mode_invalid",
        "targeted_objective_required",
        "targeted_objective_hash_mismatch",
        "targeted_scope_empty",
        "model_transmission_not_authorized",
        "targeted_model_forbidden",
        "targeted_reviewer_model_forbidden",
        "targeted_status_invalid",
        "targeted_run_required",
        "revised_statement_action_invalid",
        "revised_statement_empty",
        "revised_statement_unchanged",
        "revised_statement_attestation_required",
    }:
        return _api_error(400, text)
    if text.startswith("distilled_") or text.startswith("document_version_") or text.startswith("repair_version_"):
        if text.endswith("_not_found"):
            return _api_error(404, text)
        return _api_error(409, text)
    if isinstance(exc, DocumentDistillationError) and exc.code in {
        # Nothing is running and nothing was proven: the caller may retry, but
        # the request itself did not enqueue work, so it must not read as 409
        # "your input was wrong".
        "job_enqueue_orphaned",
        "job_attempt_failed",
        "enqueue_status_unknown",
        "legacy_job_not_drained",
        "legacy_job_may_be_active",
    }:
        return _api_error(503, exc.code, PHASE_B_ERROR_MESSAGES.get(exc.code))
    if isinstance(exc, DocumentDistillationError):
        status = 404 if exc.code.endswith("_not_found") or exc.code.endswith("_missing") else 409
        if exc.code in {
            "invalid_run_id",
            "source_type_unsupported",
            "source_clearance_invalid",
            "human_decision_invalid",
            "scope_mode_invalid",
            "scope_selection_required",
            "scope_structure_node_unknown",
            "resolution_action_invalid",
            "resolution_reason_required",
        }:
            status = 400
        if exc.code in {"source_clearance_blocked", "phi_input_forbidden", "run_path_forbidden"}:
            status = 403
        return _api_error(status, exc.code, PHASE_B_ERROR_MESSAGES.get(exc.code))
    if "decision_pack_required" in text:
        return _api_error(400, "decision_pack_required")
    if "collection_id_required" in text:
        return _api_error(400, "collection_id_required")
    if "source manifest" in lower or "source_manifest" in lower:
        return _api_error(400, "source_manifest_required")
    if "workbench_pack_not_go_qualified" in text:
        return _api_error(409, "workbench_pack_not_go_qualified")
    if "raw receipt" in lower or "hash mismatch" in lower or "raw_output_hash" in lower:
        return _api_error(409, "receipt_invalid")
    if "reviewer" in lower and ("independent" in lower or "session" in lower):
        return _api_error(409, "reviewer_not_independent")
    if "not found" in lower or "missing" in lower:
        return _api_error(404, "not_found")
    if text.startswith("coverage_"):
        return _api_error(400, text)
    if isinstance(exc, (AssertionError, ValueError)):
        return _api_error(400, "bad_request")
    return _api_error(500, "internal_error", "document distillation request failed")


def _ok(payload: Any) -> dict[str, Any]:
    return ok(_sanitize_payload(payload))


def _targeted_source_anchor(manifest: dict[str, Any]) -> dict[str, Any]:
    """The scope/source hashes a target's 独立保存 has to echo back.

    Read from the DB rather than from the run directory: the coverage state and
    table asset hashes belong to the parse run, and a run artifact copy of them
    would be exactly the stale snapshot the save gate is meant to catch.
    """
    parse_run_id = str(manifest.get("source_parse_run_id") or manifest.get("parse_run_id") or "")
    anchor: dict[str, Any] = {
        "source_run_id": str(manifest.get("source_run_id") or ""),
        "source_document_id": str(manifest.get("source_document_id") or ""),
        "parse_run_id": parse_run_id,
        "document_ir_hash": str(
            manifest.get("source_document_ir_hash") or manifest.get("document_ir_hash") or ""
        ),
        "coverage_state_hash": "",
        "table_asset_hash": "",
    }
    if not parse_run_id:
        return anchor
    with get_conn() as conn:
        row = fetch_one(
            conn,
            "SELECT coverage_state_hash,table_asset_hash FROM document_parse_runs WHERE parse_run_id=%s",
            (parse_run_id,),
        )
        conn.rollback()
    anchor["coverage_state_hash"] = str((row or {}).get("coverage_state_hash") or "")
    anchor["table_asset_hash"] = str((row or {}).get("table_asset_hash") or "")
    return anchor


def _sync_staled_target_runs(entries: list[dict[str, Any]]) -> None:
    """Write `source_stale` into run manifests *after* the DB closed the results.

    The database status is authoritative; this is a best-effort artifact sync. A
    manifest that cannot be written is logged and nothing more, because the next
    read compares source anchors again and still refuses the stale result.
    """
    by_document: dict[str, list[str]] = {}
    for entry in entries or []:
        document_id = str((entry or {}).get("document_id") or "")
        run_id = str((entry or {}).get("run_id") or "")
        if document_id and run_id:
            by_document.setdefault(document_id, []).append(run_id)
    for document_id, run_ids in by_document.items():
        failed = sync_stale_target_run_manifests(run_ids, document_id=document_id)
        if failed:
            logger.warning(
                "target results closed as stale but manifest sync failed document_id=%s run_ids=%s",
                document_id,
                ",".join(failed),
            )


@router.get("/workspace")
def api_document_distillation_workspace(
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """The 文档知识任务 queue: unfinished work only, one row per task.

    No longer a document index — completed documents live in the library. It is
    also read-only now: closing stale anchors was moved to the single-document
    workspace, save-result and merge preview, because a queue that no longer
    walks finished documents cannot be the place that converges their state.
    """
    del _current_user
    try:
        with get_conn() as conn:
            result = list_workspace_tasks(conn, WORKBENCH_ROOT)
            conn.rollback()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/target-activity-summary")
def api_document_target_activity_summary(
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """Counts only, for the 资料库 entry's compact activity chip.

    Read-only and deliberately small: it returns *unfinished task* counts — the
    same rows `/document-distillation` lists — never the queue itself and never a
    saved result payload. Counting targets instead made the chip advertise work
    that had already been saved and had no row to click through to.
    """
    del _current_user
    try:
        with get_conn() as conn:
            result = scan_unfinished_task_counts(conn, WORKBENCH_ROOT)
            conn.rollback()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/library-projection")
def api_document_library_projection(
    document_id: list[str] = Query(default=[]),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """The 资料库 file table's 文档知识 column, for one page of files.

    Read-only, payload-free and admin-only. It returns target *counts* and the two
    task identities a library row needs — never a candidate, a review decision or
    `result_items_json`.

    This is the one cross-document read allowed to walk the workbench, and it does
    so once per request. `list_library_files` and the availability resolver stay
    forbidden from scanning it, so a failure here degrades one column instead of
    taking the file list down with it.
    """
    del _current_user
    requested = [value.strip() for value in dict.fromkeys(document_id or []) if value and value.strip()]
    if len(requested) > LIBRARY_PROJECTION_MAX_DOCUMENT_IDS:
        raise _api_error(
            400,
            "too_many_document_ids",
            f"一次最多查询 {LIBRARY_PROJECTION_MAX_DOCUMENT_IDS} 个文档。",
        )
    try:
        with get_conn() as conn:
            result = build_library_projection(conn, WORKBENCH_ROOT, requested)
            conn.rollback()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/documents/{document_id}/workspace")
def api_document_distillation_document_workspace(
    document_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        with get_conn() as conn:
            result = get_document_workspace(conn, document_id, WORKBENCH_ROOT)
            conn.commit()
        _sync_staled_target_runs(result.pop("staled_target_runs", []))
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/documents/{document_id}/remediation-cases")
def api_document_distillation_document_remediation_cases(
    document_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        with get_conn() as conn:
            return _ok({"document_id": document_id, "cases": list_document_remediation_cases(conn, document_id)})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/source-index/retry")
def api_retry_document_source_index(
    document_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        with get_conn() as conn:
            source = resolve_current_source_run(conn, document_id)
            if source.get("source_document_id"):
                # Canonical sources have no workbench run directory and must be
                # repaired by the canonical ingest owner. Re-entering the
                # legacy source-index writer here would either fail on an empty
                # run id or create a second, unowned projection.
                from app.services.document_ingest_contract import (
                    OPERATION_PROJECTION_REPAIR,
                )
                from app.services.kb_service import (
                    IngestEnqueueError,
                    enqueue_canonical_ingest,
                )

                canonical = fetch_one(
                    conn,
                    "SELECT index_status,is_searchable,active_parse_run_id FROM kb_documents WHERE doc_id=%s",
                    (str(source["source_document_id"]),),
                )
                if not canonical or str(canonical.get("active_parse_run_id") or "") != str(source["parse_run_id"]):
                    raise ValueError("source_reparse_required")
                if source.get("canonical_source_ready"):
                    result = {
                        "retrieval_mode": "canonical_kb",
                        "semantic_ready": True,
                        "reused": True,
                        "status": "ready",
                    }
                else:
                    try:
                        result = enqueue_canonical_ingest(
                            conn,
                            doc_id=str(source["source_document_id"]),
                            operation_kind=OPERATION_PROJECTION_REPAIR,
                            created_by="document_source_index_retry",
                            target_parse_run_id=str(source["parse_run_id"]),
                            job_action="document-source-repair",
                        )
                    except IngestEnqueueError as exc:
                        raise _api_error(503, "ingest_queue_unavailable") from exc
                    result = {
                        **result,
                        "retrieval_mode": "canonical_kb",
                        "parse_run_id": str(source["parse_run_id"]),
                        "status": "queued",
                    }
            else:
                result = retry_document_source_index(
                    conn,
                    run_dir=_resolve_run_dir(str(source["source_run_id"])),
                    document_id=document_id,
                    source_run_id=str(source["source_run_id"]),
                    parse_run_id=str(source["parse_run_id"]),
                    document_ir_hash=str(source["document_ir_hash"]),
                )
            conn.rollback()
        return _ok(
            {
                "document_id": document_id,
                "source_run_id": source.get("source_run_id"),
                "source_document_id": source.get("source_document_id"),
                "parse_run_id": source["parse_run_id"],
                "document_ir_hash": source["document_ir_hash"],
                "source_readiness": result,
            }
        )
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/source-run/retry")
async def api_retry_document_source_run(
    document_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """Re-enqueue *this document's own* 原文 run, and only that one.

    The run is resolved from the document, never from the request: there is no
    run id in the path or the body, so a caller cannot aim this at another
    document's run. Everything the resolver cannot prove is a 409 with zero
    enqueue — no document, file or run is created here, and an existing
    `current_source` is refused outright because an empty 原文 index is
    `/source-index/retry`'s job, not another OCR pass.
    """
    del _current_user
    try:
        with get_conn() as conn:
            try:
                recovery = resolve_document_source_recovery(
                    conn, WORKBENCH_ROOT, document_id
                )
            finally:
                # Strictly read-only: the resolver only queries.
                conn.rollback()
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc

    reason = str(recovery.get("reason") or "")
    if reason == "distilled_document_not_found":
        raise _api_error(404, "distilled_document_not_found")
    if not recovery.get("retryable"):
        if reason == "current_source_available":
            code = "document_source_already_available"
        elif reason == "document_source_index_unavailable":
            # A current source exists but its slice index is empty: the
            # answerable-source message would be wrong here, and rebuilding
            # the index (not another OCR pass) is `/source-index/retry`'s job.
            code = "document_source_index_unavailable"
        else:
            code = "document_source_run_not_retryable"
        raise _api_error(409, code, PHASE_B_ERROR_MESSAGES.get(code))

    run_id = str(recovery["run_id"])
    try:
        result = await enqueue_document_distillation(run_id, retry=True)
    except DocumentDistillationError as exc:
        raise _map_exception(exc) from exc
    except Exception as exc:  # noqa: BLE001
        # The run and the document are untouched, so this is a retryable
        # infrastructure failure. Reporting it as `queued` would claim work that
        # was never enqueued.
        logger.exception("document source run retry failed for run %s", run_id)
        raise _api_error(
            503,
            "document_source_run_status_unavailable",
            PHASE_B_ERROR_MESSAGES.get("document_source_run_status_unavailable"),
        ) from exc
    return _ok(
        {
            "document_id": document_id,
            "run_state": recovery.get("run_state"),
            "recovery_action": "retried_existing_run",
            **result,
        }
    )


@router.get("/documents/{document_id}/source-chunks")
def api_list_document_source_chunks(
    document_id: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(DEFAULT_SOURCE_CHUNK_PAGE_SIZE, ge=1, le=MAX_SOURCE_CHUNK_PAGE_SIZE),
    q: str = Query("", max_length=MAX_SOURCE_CHUNK_QUERY_CHARS),
    page_no: int | None = Query(None, ge=1),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """Read the current source run's 原文切片 — the basis of document QA.

    Strictly read-only: the identity comes from the database, never from the
    client, and nothing is written, re-indexed or re-parsed on this path. `q`
    and `page_no` only narrow that same read; neither selects another run and
    neither starts a retrieval or re-index action.
    """
    del _current_user
    try:
        with get_conn() as conn:
            try:
                source = resolve_current_source_run(conn, document_id)
                source_chunk_kwargs: dict[str, Any] = {
                    "document_id": document_id,
                    "source_run_id": str(source.get("source_run_id") or ""),
                    "parse_run_id": str(source["parse_run_id"]),
                    "source_file_id": str(source["source_file_id"]),
                    "offset": offset,
                    "limit": limit,
                    "q": q.strip(),
                    "page_no": page_no,
                }
                if source.get("source_document_id"):
                    source_chunk_kwargs["source_document_id"] = str(source["source_document_id"])
                payload = read_current_source_chunks(conn, **source_chunk_kwargs)
            except ValueError as exc:
                code = SOURCE_CHUNK_ERROR_CODES.get(str(exc))
                if not code:
                    raise
                raise DocumentDistillationError(code) from exc
            finally:
                conn.rollback()
        return _ok(payload)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/targeted-scope-preview")
def api_preview_targeted_scope(
    document_id: str,
    payload: TargetedScopePreviewRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            result = preview_targeted_scope(
                conn,
                document_id=document_id,
                objective_text=payload.objective_text,
                actor_user_id=current_user.user_id,
            )
            conn.rollback()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/targeted-derivations")
def api_create_targeted_derivation(
    document_id: str,
    payload: CreateTargetedDerivationRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            result = create_targeted_derivation(
                conn,
                document_id=document_id,
                objective_text=payload.objective_text,
                objective_hash=payload.objective_hash,
                source_run_id=payload.source_run_id,
                source_document_id=payload.source_document_id,
                parse_run_id=payload.parse_run_id,
                document_ir_hash=payload.document_ir_hash,
                selected_structure_node_ids=payload.selected_structure_node_ids,
                model_transmission_authorized=payload.model_transmission_authorized,
                created_by=current_user.user_id,
            )
            conn.commit()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/targeted-derivations/{run_id}/discard")
def api_discard_targeted_derivation(
    document_id: str,
    run_id: str,
    payload: DiscardTargetedDerivationRequest,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user, payload
    try:
        with get_conn() as conn:
            # Discarding writes the named target's own manifest and nothing
            # else — it never touches the document's current version. Requiring
            # the current version to still equal this target's creation baseline
            # is what left a target superseded by another publish with no way
            # out of the queue at all.
            document = get_document(conn, document_id)
            result = set_targeted_status(
                run_id,
                "discarded",
                expected_document_id=str(document["document_id"]),
            )
            conn.rollback()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/targeted-derivations/{run_id}/reauthorize-model")
def api_reauthorize_targeted_derivation_model(
    document_id: str,
    run_id: str,
    payload: TargetedDerivationMutationRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del payload
    try:
        with get_conn() as conn:
            result = reauthorize_targeted_derivation(
                conn,
                document_id=document_id,
                run_id=run_id,
                reauthorized_by=current_user.user_id,
            )
            conn.commit()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/targeted-derivations/{run_id}/save-result")
def api_save_document_target_result(
    document_id: str,
    run_id: str,
    payload: SaveTargetResultRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """独立保存: write this one target's current saved result and nothing else.

    Never registers a version, never projects into any KB, never calls the legacy
    single-run publish, and never moves the run out of `review_pending` — the
    target stays re-openable and the document's current 整理结果 is untouched.
    """
    try:
        run_dir = _resolve_run_dir(run_id)
        with get_conn() as conn:
            result = save_target_result(
                conn,
                document_id=document_id,
                run_id=run_id,
                run_dir=run_dir,
                actor_user_id=current_user.user_id,
                expected_scope_hash=payload.expected_scope_hash,
                expected_decisions_hash=payload.expected_decisions_hash,
                expected_parse_run_id=payload.expected_parse_run_id,
                expected_coverage_state_hash=payload.expected_coverage_state_hash,
                expected_table_asset_hash=payload.expected_table_asset_hash,
                expected_result_revision=payload.expected_result_revision,
            )
            conn.commit()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        if str(exc) == "targeted_source_stale":
            _sync_staled_target_runs([{"run_id": run_id, "document_id": document_id}])
        raise _map_exception(exc) from exc


@router.get("/documents/{document_id}/target-results")
def api_list_document_target_results(
    document_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        with get_conn() as conn:
            resolved = resolve_document_target_results(conn, document_id)
            summaries = [target_result_summary(row) for row in resolved["results"]]
            staled = list(resolved["staled_run_ids"])
            conn.commit()
        _sync_staled_target_runs(
            [{"run_id": run_id, "document_id": document_id} for run_id in staled]
        )
        return _ok({"document_id": document_id, "target_results": summaries})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/target-merge/preview")
def api_preview_document_target_merge(
    document_id: str,
    payload: TargetMergePreviewRequest,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        selections = _conflict_selection_map(payload.conflict_selections)
        with get_conn() as conn:
            result = preview_target_merge(
                conn,
                document_id=document_id,
                target_result_ids=payload.target_result_ids,
                conflict_selections=selections,
                allow_coverage_regression=payload.allow_coverage_regression,
            )
            staled = list(result.get("staled_run_ids") or [])
            conn.commit()
        _sync_staled_target_runs(
            [{"run_id": run_id, "document_id": document_id} for run_id in staled]
        )
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/target-merge/publish")
def api_publish_document_target_merge(
    document_id: str,
    payload: TargetMergePublishRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """合并发布: the only path that creates a document-level current 整理结果 here.

    The whole materialize → approve → register → stage → activate chain runs in one
    transaction, so a CAS mismatch or an unverifiable projection leaves neither a
    staged version nor an orphan collection behind.
    """
    try:
        selections = _conflict_selection_map(payload.conflict_selections)
        with get_conn() as conn:
            try:
                result = publish_target_merge(
                    conn,
                    document_id=document_id,
                    target_result_ids=payload.target_result_ids,
                    expected_current_version_id=payload.expected_current_version_id,
                    expected_merge_hash=payload.expected_merge_hash,
                    conflict_selections=selections,
                    allow_coverage_regression=payload.allow_coverage_regression,
                    actor_user_id=current_user.user_id,
                )
            except Exception:
                conn.rollback()
                raise
            conn.commit()
        result = finalize_deferred_semantic_projection(result)
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/intakes")
async def api_document_distillation_intake(
    file: UploadFile = File(...),
    source_title: str = Form(...),
    source_doc_type: str = Form("other"),
    source_authority: str = Form("unknown"),
    document_id: str = Form(""),
    source_clearance: str = Form("local_only"),
    phi_attestation: bool = Form(False),
    parse_strategy: str = Form("fast"),
    ocr_transmission_authorized: bool = Form(False),
    model_transmission_authorized: bool = Form(False),
    model_id: str = Form(""),
    reviewer_model_id: str = Form(""),
    review_mode: str = Form("human_only"),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".pdf", ".docx", ".md", ".txt"}:
        raise _api_error(400, "source_type_unsupported")
    if source_clearance == "blocked":
        raise _api_error(403, "source_clearance_blocked")
    if phi_attestation:
        raise _api_error(403, "phi_input_forbidden")
    run_id = _new_run_id()
    run_dir = _resolve_run_dir(run_id)
    document_committed = False
    try:
        with get_conn() as conn:
            result = save_uploaded_files(
                conn,
                files=[file],
                user_id=current_user.user_id,
                source_channel="document_distillation",
                visibility_scope="user",
                owner_user_id=current_user.user_id,
                check_extension=True,
            )
            file_id = resolve_uploaded_file_id(result)
            row = fetch_one(conn, "SELECT * FROM files WHERE file_id=%s", (file_id,))
            if not row:
                raise DocumentDistillationError("source_file_not_found")
            parent_version_id: str | None = None
            if document_id.strip():
                document = get_document(conn, document_id.strip(), lock=True)
                current = fetch_one(
                    conn,
                    "SELECT version_id FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current' FOR UPDATE",
                    (document["document_id"],),
                )
                parent_version_id = str((current or {}).get("version_id") or "") or None
            else:
                logical_source_key = f"source-file:{row.get('file_sha256') or file_id}"
                document = create_document(
                    conn,
                    title=source_title.strip() or str(row.get("original_name") or "未命名文档"),
                    owner_user_id=current_user.user_id,
                    source_authority=source_authority.strip() or "unknown",
                    logical_source_key=logical_source_key,
                )
            manifest = create_run_manifest(
                run_dir,
                file_row=row,
                source_title=source_title,
                source_doc_type=source_doc_type,
                source_authority=source_authority,
                source_clearance=source_clearance,
                phi_attestation=phi_attestation,
                parse_strategy=parse_strategy,
                ocr_transmission_authorized=ocr_transmission_authorized,
                model_transmission_authorized=False,
                model_id="",
                reviewer_model_id="",
                review_mode="human_only",
                created_by=current_user.user_id,
                run_kind="source_ingest",
            )
            bind_document_governance(
                run_dir,
                document_id=str(document["document_id"]),
                logical_source_key=str(document["logical_source_key"]),
                parent_version_id=parent_version_id,
            )
            conn.commit()
            document_committed = True
        enqueue_result = await enqueue_document_distillation(run_id)
        return _ok(
            {
                "document_id": document["document_id"],
                "run_id": run_id,
                "source_title": manifest["source_title"],
                "stage": str(enqueue_result.get("stage") or "queued"),
                "next_action": "refresh",
                "source_readiness": None,
            }
        )
    except Exception as exc:  # noqa: BLE001
        # Once the document row is committed the run directory is the only thing
        # that can prove what that document's source was meant to be. Deleting it
        # after a failed enqueue produces a document with no source and no way to
        # recover; keeping it lets the next request retry the same run.
        if not document_committed and run_dir.exists():
            shutil.rmtree(run_dir, ignore_errors=True)
        raise _map_exception(exc) from exc


class LibraryFileIntakeRequest(BaseModel):
    """Library entry deliberately accepts *fewer* fields than multipart intake.

    No ``document_id`` (new versions stay in the document workbench), and no
    model authorisation or targeted scope — establishing 文档知识 only ever means
    "parse the source and make it answerable".
    """

    model_config = ConfigDict(extra="forbid")

    source_title: str = Field(min_length=1)
    source_doc_type: str = "other"
    source_authority: str = "unknown"
    source_clearance: str = "local_only"
    parse_strategy: str = "fast"
    ocr_transmission_authorized: bool = False


_LIBRARY_INTAKE_SUFFIXES = {".pdf", ".docx", ".md", ".txt"}


def _ensure_canonical_source_ingest(
    conn: Any, *, file_row: dict[str, Any], created_by: str
) -> dict[str, Any]:
    """Make sure the file's canonical document exists and is being ingested.

    Phase 4/7: "建立文档知识" stopped meaning "parse this file a second time".
    The canonical document owns the only parse and the only index; this just
    resolves or creates that document and ensures an ingest request exists.

    Already-served documents are left alone — re-ingesting a ready document
    would allocate a pointless new version.
    """
    from app.services.document_ingest_contract import OPERATION_ENSURE
    from app.services.document_ingest_request_service import IngestRequestConflict
    from app.services.kb_service import IngestEnqueueError, enqueue_canonical_ingest
    from app.services.upload_service import create_pending_kb_document

    file_id = str(file_row.get("file_id") or "")
    doc = fetch_one(
        conn,
        """SELECT doc_id, index_status, active_parse_run_id, current_ingest_request_id
             FROM kb_documents WHERE source_file_id = %s""",
        (file_id,),
    )
    if not doc:
        doc_meta = create_pending_kb_document(
            conn,
            file_record={
                "file_id": file_id,
                "original_name": file_row.get("original_name"),
                "stored_path": file_row.get("stored_path"),
                "storage_backend": file_row.get("storage_backend"),
                "storage_key": file_row.get("storage_key"),
                "storage_status": file_row.get("storage_status"),
                "visibility_scope": file_row.get("visibility_scope"),
                "owner_user_id": file_row.get("owner_user_id"),
                "source_channel": file_row.get("source_channel") or "library_upload",
            },
        )
        conn.commit()
        doc = {"doc_id": doc_meta["doc_id"], "index_status": "pending",
               "active_parse_run_id": None, "current_ingest_request_id": None}

    doc_id = str(doc["doc_id"])
    if str(doc.get("active_parse_run_id") or "").strip():
        return {"doc_id": doc_id, "stage": "source_ready", "request_id": None}
    if str(doc.get("current_ingest_request_id") or "").strip():
        return {
            "doc_id": doc_id,
            "stage": "queued",
            "request_id": str(doc["current_ingest_request_id"]),
        }
    try:
        result = enqueue_canonical_ingest(
            conn,
            doc_id=doc_id,
            operation_kind=OPERATION_ENSURE,
            created_by=f"document_knowledge_intake:{created_by}",
            job_action="doc-knowledge-intake",
        )
    except IngestRequestConflict as exc:
        conn.rollback()
        return {"doc_id": doc_id, "stage": "queued", "request_id": exc.request_id}
    except IngestEnqueueError as exc:
        raise _api_error(503, "ingest_queue_unavailable") from exc
    return {
        "doc_id": doc_id,
        "stage": "deferred" if result.get("status") == "deferred" else "queued",
        "request_id": result.get("request_id"),
    }


@router.post("/library-files/{file_id}/intake")
async def api_document_distillation_library_file_intake(
    file_id: str,
    payload: LibraryFileIntakeRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    if payload.source_clearance == "blocked":
        raise _api_error(403, "source_clearance_blocked")

    source_authority = payload.source_authority.strip() or "unknown"
    pending_enqueue: tuple[str, bool] | None = None
    response: dict[str, Any] = {}
    run_dir: Path | None = None
    try:
        with get_conn() as conn:
            # The exact file row is the linearization boundary: two concurrent
            # requests for this file cannot both decide it is unlinked.
            row = fetch_one(
                conn, "SELECT * FROM files WHERE file_id=%s FOR UPDATE", (file_id,)
            )
            if not row:
                raise _api_error(404, "source_file_not_found")
            if str(row.get("owner_user_id") or "") != current_user.user_id or str(
                row.get("visibility_scope") or ""
            ) != "user":
                raise _api_error(403, "source_file_forbidden")
            if str(row.get("lifecycle_status") or "") != "active":
                raise _api_error(409, "source_file_inactive")
            if (
                Path(str(row.get("original_name") or "")).suffix.lower()
                not in _LIBRARY_INTAKE_SUFFIXES
            ):
                raise _api_error(400, "source_type_unsupported")

            knowledge = resolve_document_knowledge_for_file(
                conn,
                WORKBENCH_ROOT,
                file_id=file_id,
                owner_user_id=current_user.user_id,
                source_authority=source_authority,
            )
            status = str(knowledge.get("relationship_status") or "")

            if status == "ready":
                response = {
                    "document_id": knowledge.get("document_id"),
                    "run_id": knowledge.get("run_id"),
                    "stage": "source_ready",
                    "next_action": "open_document",
                    "reused_existing_document": True,
                    "recovery_action": "none",
                }
            elif status == "recoverable_run" and knowledge.get("run_id"):
                if str(knowledge.get("run_state") or "") == "terminal_not_recoverable":
                    # Blocked / non-retryable: re-enqueuing would bump the attempt
                    # and rewrite the terminal stage back to queued, destroying the
                    # error that explains what went wrong.
                    raise _api_error(409, "document_knowledge_run_not_recoverable")
                # The run artifacts survive: retry that exact run, never a new one.
                pending_enqueue = (str(knowledge["run_id"]), True)
                response = {
                    "document_id": knowledge.get("document_id"),
                    "run_id": knowledge.get("run_id"),
                    "stage": "queued",
                    "next_action": "open_document",
                    "reused_existing_document": True,
                    "recovery_action": "retried_existing_run",
                }
            elif status in {"unlinked", "identity_only_orphan", "recoverable_run"}:
                # `recoverable_run` reaches here only with no run_id at all, i.e.
                # the run artifacts are gone. Recovery then means a fresh
                # source-ingest on the document that already exists.
                orphan_recovery = status != "unlinked"
                # Everything below commits a document and a run, so the source has
                # to be provably parseable *first*. storage_status is a cached
                # projection; only resolving the path proves the bytes exist, and
                # only the parse plan proves this strategy is authorised. Both are
                # the same checks the worker performs — just moved ahead of the
                # point of no return.
                try:
                    source_path = require_local_path(row)
                    # `require_local_path` resolves a path, it does not prove the
                    # bytes are there: strict mode returns the storage path
                    # unconditionally, and legacy mode falls back to it when
                    # neither candidate exists. `is_file()` rather than `exists()`
                    # — a directory exists but has nothing to parse.
                    if not source_path.is_file():
                        raise _api_error(409, "source_file_unavailable")
                    build_parse_plan(
                        source_path=source_path,
                        requested_strategy=payload.parse_strategy,
                        ocr_transmission_authorized=payload.ocr_transmission_authorized,
                    )
                except StorageKeyError as exc:
                    raise _api_error(409, "source_file_unavailable") from exc
                except OSError as exc:
                    raise _api_error(409, "source_file_unavailable") from exc

                # Phase 4/7: this entry point no longer creates a second source
                # ingest. The file's canonical document owns the parse and the
                # index; intake only makes sure that ingest exists and reports
                # its state. The workbench document is kept as the *derivation*
                # identity and is now linked to the canonical document (D2).
                canonical = _ensure_canonical_source_ingest(
                    conn, file_row=row, created_by=current_user.user_id
                )
                if orphan_recovery:
                    document = get_document(
                        conn, str(knowledge["document_id"]), lock=True
                    )
                    if not str(document.get("source_document_id") or "").strip():
                        execute(
                            conn,
                            """UPDATE distilled_documents SET source_document_id=%s, updated_at=NOW()::text
                                WHERE document_id=%s""",
                            (canonical["doc_id"], document["document_id"]),
                        )
                else:
                    document = create_document(
                        conn,
                        title=payload.source_title.strip()
                        or str(row.get("original_name") or "未命名文档"),
                        owner_user_id=current_user.user_id,
                        source_authority=source_authority,
                        logical_source_key=(
                            f"source-file:{row.get('file_sha256') or file_id}"
                        ),
                        source_document_id=canonical["doc_id"],
                    )
                conn.commit()
                response = {
                    "document_id": document["document_id"],
                    "run_id": None,
                    "source_document_id": canonical["doc_id"],
                    "ingest_request_id": canonical.get("request_id"),
                    "stage": canonical["stage"],
                    "next_action": "open_document",
                    "reused_existing_document": orphan_recovery,
                    "recovery_action": (
                        "created_orphan_recovery_run" if orphan_recovery else "none"
                    ),
                }
            elif status == "identity_unproven":
                raise _api_error(409, "document_knowledge_file_identity_unproven")
            elif str(knowledge.get("run_state") or "") == "binding_drift":
                # The manifest and the document row disagree about this source —
                # a different failure from "several documents match", and one the
                # user resolves by re-checking the binding, not by picking one.
                raise _api_error(409, "document_knowledge_binding_drift")
            else:
                raise _api_error(409, "document_knowledge_file_ambiguous")
    except Exception as exc:  # noqa: BLE001
        # A run directory that is already bound to a committed document must
        # survive: deleting it is what turns a failed enqueue into an
        # undiagnosable orphan with no way back.
        if run_dir is not None and pending_enqueue is None and run_dir.exists():
            shutil.rmtree(run_dir, ignore_errors=True)
        raise _map_exception(exc) from exc

    if pending_enqueue is not None:
        run_id, retry = pending_enqueue
        try:
            if retry:
                await enqueue_document_distillation(run_id, retry=True)
            else:
                await enqueue_document_distillation(run_id)
        except Exception as exc:  # noqa: BLE001
            # The document row is committed and the run artifacts are preserved,
            # so this is a retryable infrastructure failure — the next request can
            # recover the same run. Surfacing it as an opaque 500 would hide that.
            logger.exception("document knowledge enqueue failed for run %s", run_id)
            raise _api_error(503, "document_knowledge_run_status_unavailable") from exc
    return _ok(response)


@router.post("/runs/{run_id}/register-document")
def api_document_distillation_register_run_document(
    run_id: str,
    payload: RegisterRunDocumentRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    run_dir = _resolve_run_dir(run_id)
    try:
        manifest = load_pipeline_manifest(run_dir)
        with get_conn() as conn:
            parent_version_id: str | None = None
            if payload.document_id:
                document = get_document(conn, payload.document_id, lock=True)
                current = fetch_one(
                    conn,
                    "SELECT version_id FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current' FOR UPDATE",
                    (document["document_id"],),
                )
                parent_version_id = str((current or {}).get("version_id") or "") or None
            else:
                document = create_document(
                    conn,
                    title=str(manifest.get("source_title") or run_id),
                    owner_user_id=current_user.user_id,
                    source_authority=str(manifest.get("source_authority") or "unknown"),
                    logical_source_key=f"source-file:{manifest.get('source_file_sha256') or manifest.get('source_file_id')}",
                )
            binding = bind_document_governance(
                run_dir,
                document_id=str(document["document_id"]),
                logical_source_key=str(document["logical_source_key"]),
                parent_version_id=parent_version_id,
            )
            conn.commit()
        return _ok({"run_id": run_id, "document": document, "binding": binding})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/runs/{run_id}/status")
def api_document_distillation_status(
    run_id: str,
    collection_id: Optional[str] = Query(default=None),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    run_dir = _resolve_run_dir(run_id)
    try:
        manifest_path = run_dir / "source_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
        payload = redacted_status(run_dir) if manifest.get("artifact_mode") in {"multi_unit_v1", SCOPE_ARTIFACT_MODE} else inspect_distillation_run(run_dir, collection_id=collection_id)
        payload.pop("run_dir", None)
        payload["run_id"] = run_id
        if manifest.get("run_kind") == "targeted_derivation":
            # The complete drift snapshot a 独立保存 must send back. It is returned
            # here explicitly so the review page never has to borrow the legacy
            # publish preview (`apply:false`) just to learn these hashes.
            payload["target_source_anchor"] = _targeted_source_anchor(manifest)
        return _ok(payload)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/models")
def api_document_distillation_models(
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    with get_conn() as conn:
        registry = list_registry(conn)
        conn.rollback()
    providers = {
        provider.get("provider_id"): provider.get("display_name") or provider.get("provider_name")
        for provider in registry.get("providers", [])
    }
    models = [
        {
            "model_id": model.get("model_id"),
            "model_alias": model.get("model_alias"),
            "model_name": model.get("model_name"),
            "display_name": model.get("display_name"),
            "provider_id": model.get("provider_id"),
            "provider_name": providers.get(model.get("provider_id")),
            "status": model.get("status"),
            "capabilities": model.get("capabilities") or [],
        }
        for model in registry.get("models", [])
        if model.get("status") == "enabled" and "chat" in (model.get("capabilities") or [])
    ]
    return _ok({"models": models, "registry_mode": registry.get("effective_model_registry_mode") or registry.get("model_registry_enabled")})


@router.post("/runs/{run_id}/source")
def api_document_distillation_upload_source(
    run_id: str,
    file: UploadFile = File(...),
    source_title: str = Form(...),
    source_doc_type: str = Form("other"),
    source_authority: str = Form("unknown"),
    source_clearance: str = Form("local_only"),
    phi_attestation: bool = Form(False),
    parse_strategy: str = Form("fast"),
    ocr_transmission_authorized: bool = Form(False),
    model_transmission_authorized: bool = Form(False),
    model_id: str = Form(""),
    reviewer_model_id: str = Form(""),
    review_mode: str = Form("human_only"),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    run_dir = _resolve_run_dir(run_id)
    if Path(file.filename or "").suffix.lower() not in {".pdf", ".docx", ".md", ".txt"}:
        raise _api_error(400, "source_type_unsupported")
    if source_clearance == "blocked":
        raise _api_error(403, "source_clearance_blocked")
    if phi_attestation:
        raise _api_error(403, "phi_input_forbidden")
    try:
        with get_conn() as conn:
            result = save_uploaded_files(
                conn,
                files=[file],
                user_id=current_user.user_id,
                source_channel="document_distillation",
                visibility_scope="user",
                owner_user_id=current_user.user_id,
                check_extension=True,
            )
            file_id = resolve_uploaded_file_id(result)
            row = fetch_one(conn, "SELECT * FROM files WHERE file_id = %s", (file_id,))
            if not row:
                raise DocumentDistillationError("source_file_not_found")
            manifest = create_run_manifest(
                run_dir,
                file_row=row,
                source_title=source_title,
                source_doc_type=source_doc_type,
                source_authority=source_authority,
                source_clearance=source_clearance,
                phi_attestation=phi_attestation,
                parse_strategy=parse_strategy,
                ocr_transmission_authorized=ocr_transmission_authorized,
                model_transmission_authorized=model_transmission_authorized,
                model_id=model_id,
                reviewer_model_id=reviewer_model_id,
                review_mode=review_mode,
                created_by=current_user.user_id,
            )
            bind_model_authorization(run_dir)
            conn.commit()
        return _ok(
            {
                "run_id": run_id,
                "source_file_id": manifest["source_file_id"],
                "source_file_sha256": manifest["source_file_sha256"],
                "source_title": manifest["source_title"],
                "stage": "prepared",
            }
        )
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/preflight")
def api_document_distillation_preflight(
    run_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        return _ok({"run_id": run_id, **prepare_preflight(_resolve_run_dir(run_id))})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/runs/{run_id}/structure")
def api_document_distillation_structure(
    run_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        _packet, structure = load_structure_artifacts(_resolve_run_dir(run_id))
        return _ok({"run_id": run_id, "structure": structure})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.put("/runs/{run_id}/scope")
def api_document_distillation_scope(
    run_id: str,
    payload: DistillationScopeRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        result = confirm_distillation_scope(
            _resolve_run_dir(run_id),
            payload.model_dump(),
            confirmed_by=current_user.user_id,
        )
        return _ok({"run_id": run_id, **result})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/runs/{run_id}/coverage")
def api_document_distillation_coverage(
    run_id: str,
    table_id: Optional[str] = Query(default=None),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        path = _resolve_run_dir(run_id) / "coverage_ledger.json"
        file_coverage = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        source_coverage = None
        table_preview = None
        with get_conn() as conn:
            try:
                parse_row, ledger = load_source_coverage_ledger(conn, distillation_run_id=run_id)
                summaries = fetch_all(
                    conn,
                    """SELECT table_id,page_no,page_numbers_json,caption_json,header_rows_json,structure_status
                       FROM document_tables WHERE parse_run_id=%s ORDER BY order_index,table_id""",
                    (parse_row["parse_run_id"],),
                )
                for summary in summaries:
                    for source_key, target_key in (
                        ("page_numbers_json", "page_numbers"),
                        ("caption_json", "caption"),
                        ("header_rows_json", "headers"),
                    ):
                        raw = summary.pop(source_key, None)
                        try:
                            summary[target_key] = json.loads(raw) if raw else []
                        except (TypeError, ValueError):
                            summary[target_key] = []
                source_coverage = {
                    **ledger,
                    "blocking_unit_count": int((ledger.get("metrics") or {}).get("blocking_unit_count") or 0),
                    "table_summaries": summaries,
                    "table_asset_hash": parse_row.get("table_asset_hash"),
                    "parse_status": parse_row.get("parse_status"),
                }
                if table_id:
                    table_preview = load_document_table_preview(
                        conn,
                        parse_run_id=str(parse_row["parse_run_id"]),
                        table_id=table_id,
                    )
            except DocumentParseOrchestratorError as exc:
                if str(exc) != "parse_run_not_found":
                    raise
            conn.rollback()
        if file_coverage is None and source_coverage is None:
            raise DocumentDistillationError("coverage_ledger_missing")
        return _ok(
            {
                "run_id": run_id,
                "coverage": file_coverage,
                "source_coverage": source_coverage,
                **({"table_preview": table_preview} if table_preview is not None else {}),
            }
        )
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.put("/runs/{run_id}/coverage")
def api_update_document_distillation_coverage(
    run_id: str,
    payload: SourceCoverageUpdateRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            parse_row, ledger = load_source_coverage_ledger(conn, distillation_run_id=run_id, lock=True)
            prepared_updates = _prepare_source_coverage_updates(
                conn,
                parse_row=parse_row,
                ledger=ledger,
                updates=[
                    value.model_dump(exclude_unset=True, exclude_none=True)
                    for value in payload.updates
                ],
            )
            updated = apply_coverage_updates(
                ledger,
                prepared_updates,
                expected_coverage_state_hash=payload.expected_coverage_state_hash,
                reviewer_user_id=current_user.user_id,
                reviewed_at=utc_now_iso(),
            )
            persist_coverage_ledger(
                conn,
                parse_run_id=str(parse_row["parse_run_id"]),
                ledger=updated,
                expected_coverage_state_hash=payload.expected_coverage_state_hash,
            )
            conn.commit()
        return _ok(
            {
                "run_id": run_id,
                "source_coverage": {
                    **updated,
                    "blocking_unit_count": int((updated.get("metrics") or {}).get("blocking_unit_count") or 0),
                    "table_asset_hash": parse_row.get("table_asset_hash"),
                    "parse_status": parse_row.get("parse_status"),
                },
            }
        )
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.put("/runs/{run_id}/resolutions")
def api_document_distillation_resolutions(
    run_id: str,
    payload: ScopeResolutionRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        result = save_scope_resolutions(
            _resolve_run_dir(run_id),
            payload.model_dump(),
            reviewer_id=current_user.user_id,
        )
        return _ok({"run_id": run_id, **result})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/start")
async def api_document_distillation_start(
    run_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        return _ok(await enqueue_document_distillation(run_id, retry=False))
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/retry")
async def api_document_distillation_retry(
    run_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        return _ok(await enqueue_document_distillation(run_id, retry=True))
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/runs/{run_id}/review-items")
def api_document_distillation_review_items(
    run_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        run_dir = _resolve_run_dir(run_id)
        return _ok(
            {
                "run_id": run_id,
                "items": review_items_summary(run_dir),
                # The snapshot these items were read against; a save must send
                # it back so a stale batch fails instead of overwriting.
                "decisions_hash": human_decisions_hash(run_dir),
            }
        )
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/runs/{run_id}/review-progress")
def api_document_distillation_review_progress(
    run_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        return _ok({"run_id": run_id, **human_decision_progress(_resolve_run_dir(run_id))})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/runs/{run_id}/review-items/{item_id}/evidence")
def api_document_distillation_review_item_evidence(
    run_id: str,
    item_id: str,
    response: Response,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    response.headers["Cache-Control"] = "no-store"
    try:
        return ok(protected_item_detail(_resolve_run_dir(run_id), item_id))
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.api_route("/runs/{run_id}/content-decisions", methods=["POST", "PATCH"])
def api_document_distillation_content_decisions(
    run_id: str,
    payload: HumanContentDecisionsRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        decisions = [decision.model_dump() for decision in payload.decisions]
        run_dir = _resolve_run_dir(run_id)
        manifest = load_pipeline_manifest(run_dir)
        if manifest.get("artifact_mode") != SCOPE_ARTIFACT_MODE:
            raise DocumentDistillationError("legacy_coverage_unproven")
        result = save_human_content_decisions(
            run_dir,
            decisions,
            reviewer_id=current_user.user_id,
            expected_decisions_hash=payload.expected_decisions_hash,
        )
        quality = validate_scope_run(run_dir) if result.get("complete") else None
        return _ok({"run_id": run_id, **result, "quality": quality})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/sync-accepted-staging")
def api_document_distillation_sync_accepted_staging(
    run_id: str,
    payload: ImportStagingRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            result = import_workbench_run_to_knowledge_staging(
                conn,
                _resolve_run_dir(run_id),
                collection_id=payload.collection_id,
                owner_user_id=current_user.user_id,
                dry_run=not payload.apply,
                accepted_subset=True,
            )
            if payload.apply:
                conn.commit()
                result.update({"committed": True, "rolled_back": False})
            else:
                conn.rollback()
                result.update({"committed": False, "rolled_back": True, "writes_db": False})
        return _ok({"run_id": run_id, **result})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/approve-for-chat")
def api_document_distillation_approve_for_chat(
    run_id: str,
    payload: ApproveForChatRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        run_dir = _resolve_run_dir(run_id)
        manifest = load_pipeline_manifest(run_dir)
        with get_conn() as conn:
            pack = export_knowledge_item_reviewer_pack(conn, payload.collection_id)
            source_summary = (pack.get("collection") or {}).get("source_summary") or {}
            if source_summary.get("source_id") != manifest.get("source_id"):
                raise DocumentDistillationError("collection_run_mismatch")
            selected = set(payload.item_ids)
            items = [
                item
                for item in pack.get("items") or []
                if item.get("item_id") in selected or item.get("workbench_item_id") in selected
            ]
            matched = {
                selected_id
                for item in items
                for selected_id in (item.get("item_id"), item.get("workbench_item_id"))
                if selected_id in selected
            }
            if not items or matched != selected:
                raise DocumentDistillationError("approval_items_invalid")
            decision_pack = {
                "collection_id": payload.collection_id,
                "source_manifest_id": (pack.get("collection") or {}).get("source_manifest_id"),
                "reviewer_user_id": current_user.user_id,
                "decisions": [
                    {
                        "item_id": item["item_id"],
                        "decision": "approved",
                        "review_note": "Approved for document Q&A; support-only; no hard finding.",
                        "expected_collection_id": payload.collection_id,
                        "expected_source_manifest_id": (pack.get("collection") or {}).get("source_manifest_id"),
                        "expected_item_hash": (item.get("drift_guard") or {}).get("item_hash"),
                        "expected_source_refs_hash": (item.get("drift_guard") or {}).get("source_refs_hash"),
                    }
                    for item in items
                ],
            }
            result = apply_knowledge_item_review_decisions(conn, decision_pack, dry_run=not payload.apply)
            if payload.apply:
                conn.commit()
                result["committed"] = True
            else:
                conn.rollback()
                result.update({"committed": False, "rolled_back": True})
        return _ok({"run_id": run_id, **result})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/chat-session")
def api_document_distillation_chat_session(
    run_id: str,
    payload: CreateDocumentChatRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        if payload.document_id:
            with get_conn() as conn:
                context = resolve_chat_context(conn, payload.document_id)
                session = create_session(conn, user_id=current_user.user_id, title=f"问文档：{context['document_title']}", model_name=payload.model_name, document_context=context)
            return _ok(session)
        if not payload.collection_id:
            raise DocumentDistillationError("collection_id_required")
        run_dir = _resolve_run_dir(run_id)
        manifest = load_pipeline_manifest(run_dir)
        scope = json.loads((run_dir / "scope_contract.json").read_text(encoding="utf-8"))
        with get_conn() as conn:
            collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id = %s", (payload.collection_id,))
            if not collection:
                raise DocumentDistillationError("knowledge_collection_missing")
            source_summary = json.loads(collection.get("source_summary_json") or "{}")
            if source_summary.get("source_id") != manifest.get("source_id"):
                raise DocumentDistillationError("collection_run_mismatch")
            if not build_approved_source_grounding_candidates(conn, payload.collection_id, query="", limit=1):
                raise DocumentDistillationError("approved_document_knowledge_required")
            context = {
                "context_type": "distilled_document_validation",
                "run_id": run_id,
                "collection_id": payload.collection_id,
                "source_id": manifest.get("source_id"),
                "source_title": manifest.get("source_title"),
                "source_doc_type": manifest.get("source_doc_type"),
                "source_manifest_id": source_summary.get("source_manifest_id"),
                "scope_hash": scope.get("scope_hash"),
                "distillation_output_hash": manifest.get("distillation_output_hash"),
            }
            session = create_session(
                conn,
                user_id=current_user.user_id,
                title=f"问文档：{manifest.get('source_title') or manifest.get('source_id')}",
                model_name=payload.model_name,
                document_context=context,
            )
        return _ok(session)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents")
def api_create_distilled_document(payload: CreateDistilledDocumentRequest, current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            row = create_document(conn, title=payload.title, owner_user_id=current_user.user_id, source_authority=payload.source_authority, logical_source_key=payload.logical_source_key)
            conn.commit()
        return _ok(row)
    except Exception as exc: raise _map_exception(exc) from exc


@router.get("/documents")
def api_list_distilled_documents(current_only: bool = False, _current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    with get_conn() as conn:
        rows = list_documents(conn, current_only=current_only)
    return _ok({"documents": rows})


@router.get("/current-documents")
def api_list_current_distilled_documents(_current_user: CurrentUser = Depends(require_role("member"))) -> dict[str, Any]:
    with get_conn() as conn:
        rows = list_documents(conn, current_only=True)
    return _ok({"documents": rows})


@router.get("/documents/{document_id}")
def api_get_distilled_document(document_id: str, _current_user: CurrentUser = Depends(require_role("member"))) -> dict[str, Any]:
    try:
        with get_conn() as conn: return _ok(get_document(conn, document_id))
    except Exception as exc: raise _map_exception(exc) from exc


@router.get("/documents/{document_id}/current-derived")
def api_get_current_derived_document(
    document_id: str,
    response: Response,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        with get_conn() as conn:
            result = get_current_derived_document(conn, document_id)
        response.headers["Cache-Control"] = "no-store"
        return ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/versions")
def api_register_distilled_version(document_id: str, payload: RegisterDistilledVersionRequest, current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            row = register_version(conn, document_id=document_id, created_by=current_user.user_id, **payload.model_dump())
            conn.commit()
        return _ok(row)
    except Exception as exc: raise _map_exception(exc) from exc


@router.get("/documents/{document_id}/versions")
def api_list_distilled_versions(document_id: str, _current_user: CurrentUser = Depends(require_role("member"))) -> dict[str, Any]:
    try:
        with get_conn() as conn: return _ok({"versions": list_versions(conn, document_id)})
    except Exception as exc: raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/versions/{version_id}/mark-in-review")
def api_mark_version_in_review(document_id: str, version_id: str, payload: VersionTransitionRequest, current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            if not payload.apply: return _ok({"dry_run": True, "next_status": "in_review"})
            row = mark_in_review(conn, document_id, version_id, actor=current_user.user_id); conn.commit()
        return _ok(row)
    except Exception as exc: raise _map_exception(exc) from exc


def _activate_api(document_id: str, version_id: str, payload: VersionTransitionRequest, current_user: CurrentUser, action: str) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            if not payload.apply: return _ok({"dry_run": True, "next_status": "current"})
            row = activate_version(conn, document_id, version_id, actor=current_user.user_id, reason=payload.reason, expected_current_version_id=payload.expected_current_version_id, action=action); conn.commit()
        return _ok(row)
    except Exception as exc: raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/versions/{version_id}/activate")
def api_activate_distilled_version(document_id: str, version_id: str, payload: VersionTransitionRequest, current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    return _activate_api(document_id, version_id, payload, current_user, "activate")


@router.post("/documents/{document_id}/versions/{version_id}/rollback")
def api_rollback_distilled_version(document_id: str, version_id: str, payload: VersionTransitionRequest, current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    return _activate_api(document_id, version_id, payload, current_user, "rollback")


@router.post("/documents/{document_id}/versions/{version_id}/archive")
def api_archive_distilled_version(document_id: str, version_id: str, payload: VersionTransitionRequest, current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            if not payload.apply: return _ok({"dry_run": True, "next_status": "archived"})
            row = archive_version(conn, document_id, version_id, actor=current_user.user_id, reason=payload.reason); conn.commit()
        return _ok(row)
    except Exception as exc: raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/versions/{version_id}/publish-skill-kb")
def api_publish_distilled_version_to_skill_kb(
    document_id: str,
    version_id: str,
    payload: VersionTransitionRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del current_user
    try:
        with get_conn() as conn:
            result = project_current_version_to_skill_kb(
                conn,
                document_id=document_id,
                version_id=version_id,
                apply=payload.apply,
                defer_semantic=payload.apply,
            )
            if payload.apply:
                conn.commit()
                result = finalize_deferred_semantic_projection(result)
            else:
                conn.rollback()
        return _ok(result)
    except Exception as exc:
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/runs/{run_id}/publish-reviewed-version")
def api_publish_reviewed_distillation_version(
    document_id: str,
    run_id: str,
    payload: PublishReviewedVersionRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        run_dir = _resolve_run_dir(run_id)
        manifest = load_pipeline_manifest(run_dir)
        if (
            payload.apply
            and manifest.get("run_kind") != "targeted_derivation"
            and not all(
                [
                    payload.expected_parse_run_id,
                    payload.expected_coverage_state_hash,
                    payload.expected_table_asset_hash,
                ]
            )
        ):
            raise ValueError("distilled_publish_expected_coverage_required")
        with get_conn() as conn:
            result = publish_reviewed_distillation_version(
                conn,
                document_id=document_id,
                run_dir=run_dir,
                actor_user_id=current_user.user_id,
                expected_current_version_id=payload.expected_current_version_id,
                expected_scope_hash=payload.expected_scope_hash,
                expected_decisions_hash=payload.expected_decisions_hash,
                expected_parse_run_id=payload.expected_parse_run_id,
                expected_coverage_state_hash=payload.expected_coverage_state_hash,
                expected_table_asset_hash=payload.expected_table_asset_hash,
                allow_coverage_regression=payload.allow_coverage_regression,
                enforce_coverage_regression=payload.apply,
            )
            if payload.apply:
                conn.commit()
                if manifest.get("run_kind") == "targeted_derivation":
                    try:
                        set_targeted_status(
                            run_id,
                            "published",
                            expected_document_id=document_id,
                        )
                    except Exception:  # noqa: BLE001 - database commit is authoritative
                        logger.exception(
                            "targeted publish committed but manifest status sync failed "
                            "document_id=%s run_id=%s version_id=%s",
                            document_id,
                            run_id,
                            result.get("version_id"),
                        )
                        result["artifact_sync_warning"] = (
                            "targeted_status_manifest_sync_failed"
                        )
                result = finalize_deferred_semantic_projection(result)
                result.update({"committed": True, "rolled_back": False, "dry_run": False})
            else:
                conn.rollback()
                result = public_projection_result(result)
                result.update({"committed": False, "rolled_back": True, "dry_run": True, "writes_db": False})
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        if str(exc) == "targeted_source_stale":
            try:
                set_targeted_status(
                    run_id,
                    "source_stale",
                    expected_document_id=document_id,
                )
            except Exception:  # noqa: BLE001 - preserve the publish error
                pass
        raise _map_exception(exc) from exc


@router.get("/documents/{document_id}/version-events")
def api_distilled_version_events(document_id: str, _current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    try:
        with get_conn() as conn: return _ok({"events": list_events(conn, document_id)})
    except Exception as exc: raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/chat-session")
def api_create_current_document_chat(document_id: str, payload: CreateDocumentChatRequest, current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            context = resolve_chat_context(conn, document_id, lock=True)
            session = create_session(conn, user_id=current_user.user_id, title=f"问文档：{context['document_title']}", model_name=payload.model_name, document_context=context)
        return _ok(session)
    except Exception as exc: raise _map_exception(exc) from exc


@router.get("/documents/{document_id}/remediation-cases/{case_id}/related-candidates")
def api_document_distillation_related_candidates(
    document_id: str,
    case_id: str,
    q: str = Query(default=""),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        with get_conn() as conn:
            case = fetch_one(
                conn,
                """SELECT c.run_id FROM document_distillation_remediation_cases c
                   JOIN distilled_document_versions v ON v.version_id=c.version_id
                   WHERE c.case_id=%s AND v.document_id=%s""",
                (case_id, document_id),
            )
            if not case:
                raise ValueError("remediation_case_not_found")
            result = list_related_candidates(
                conn,
                document_id=document_id,
                case_id=case_id,
                run_dir=_resolve_run_dir(str(case["run_id"])),
                query=q,
            )
            conn.rollback()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/remediation-cases/{case_id}/redistill")
def api_document_distillation_redistill(
    document_id: str,
    case_id: str,
    payload: RedistillRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    new_run_id = _new_run_id()
    new_run_dir = _resolve_run_dir(new_run_id)
    try:
        with get_conn() as conn:
            case = fetch_one(conn, "SELECT run_id FROM document_distillation_remediation_cases WHERE case_id=%s", (case_id,))
            if not case:
                raise ValueError("remediation_case_not_found")
            result = create_related_redistillation_run(
                conn,
                document_id=document_id,
                case_id=case_id,
                parent_run_dir=_resolve_run_dir(str(case["run_id"])),
                new_run_dir=new_run_dir,
                mode=payload.mode,
                selected_structure_node_ids=payload.selected_structure_node_ids,
                created_by=current_user.user_id,
            )
            conn.commit()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        if new_run_dir.exists():
            shutil.rmtree(new_run_dir, ignore_errors=True)
        raise _map_exception(exc) from exc


@router.post("/documents/{document_id}/remediation-cases/{case_id}/retest-session")
def api_document_distillation_retest_session(
    document_id: str,
    case_id: str,
    payload: RetestSessionRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        with get_conn() as conn:
            result = create_retest_session(
                conn,
                document_id=document_id,
                case_id=case_id,
                user_id=current_user.user_id,
                model_name=payload.model_name,
            )
            conn.commit()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/document-set/chat-session")
def api_create_document_set_chat(
    payload: CreateDocumentSetChatRequest,
    current_user: CurrentUser = Depends(require_role("member")),
) -> dict[str, Any]:
    created_controlled_session_id = ""
    try:
        with get_conn() as conn:
            context = resolve_document_set_chat_context(
                conn,
                payload.document_ids,
                user_id=current_user.user_id,
                is_admin=current_user.role == "admin",
            )
            if payload.controlled_excerpt_experiment and not 2 <= len(payload.document_ids) <= 3:
                raise ValueError("agent_controlled_scope_invalid")
            titles = [str(value.get("document_title") or "") for value in context["documents"]]
            summary = "、".join(value for value in titles[:2] if value)
            if len(titles) > 2:
                summary = f"{summary}等{len(titles)}份文档"
            session = create_session(
                conn,
                user_id=current_user.user_id,
                title=f"问资料：{summary or '已审核文档'}",
                model_name=payload.model_name,
                document_context=(None if payload.controlled_excerpt_experiment else context),
                runtime_kind=("pi_v1" if payload.controlled_excerpt_experiment else "legacy"),
            )
            if payload.controlled_excerpt_experiment:
                created_controlled_session_id = str(session["session_id"])
            if payload.controlled_excerpt_experiment:
                from app.services.agent_controlled_excerpt_contract_service import (
                    enroll_controlled_publication_scope_contract,
                )

                file_ids = [
                    str(document.get("source_file_id") or "")
                    for document in context["documents"]
                ]
                if any(not value for value in file_ids):
                    raise ValueError("agent_controlled_scope_source_file_required")
                contract = enroll_controlled_publication_scope_contract(
                    conn,
                    chat_session_id=str(session["session_id"]),
                    actor_user_id=current_user.user_id,
                    is_admin=current_user.role == "admin",
                    scope_kind="explicit_comparison",
                    file_ids=file_ids,
                )
                session = {
                    **session,
                    "controlled_publication_mode": contract["mode"],
                    "controlled_publication_contract_version": contract["contract_version"],
                }
                conn.commit()
        if payload.controlled_excerpt_experiment:
            from app.services.agent_runtime_chat_adapter import ensure_runtime_session_binding
            from app.services.agent_runtime_node_client import AgentRuntimeNodeClient

            node = AgentRuntimeNodeClient()
            try:
                ensure_runtime_session_binding(
                    chat_session_id=str(session["session_id"]),
                    subject_user_id=current_user.user_id,
                    department_id=current_user.department,
                    node=node,
                )
            finally:
                node.close()
        return _ok(session)
    except Exception as exc:
        if created_controlled_session_id:
            from app.services.chat_service import archive_session

            with get_conn() as cleanup_conn:
                archive_session(cleanup_conn, created_controlled_session_id)
        raise _map_exception(exc) from exc


@router.get("/documents/{document_id}/compare")
def api_compare_distilled_versions(document_id: str, left: str, right: str, _current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    try:
        with get_conn() as conn: return _ok(compare_versions(conn, document_id, left, right))
    except Exception as exc: raise _map_exception(exc) from exc


@router.get("/runs/{run_id}/remediation-cases")
def api_document_distillation_remediation_cases(
    run_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        _resolve_run_dir(run_id)
        with get_conn() as conn:
            rows = list_remediation_cases(conn, run_id)
            conn.rollback()
        return _ok({"run_id": run_id, "cases": rows})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/runs/{run_id}/repair-revisions")
def api_document_distillation_repair_revisions(run_id: str, _current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    del _current_user
    _resolve_run_dir(run_id)
    with get_conn() as conn:
        rows = list_repair_revisions(conn, run_id)
        conn.rollback()
    return _ok({"run_id": run_id, "revisions": [_repair_revision_summary(row) for row in rows]})


@router.get("/runs/{run_id}/remediation-cases/{case_id}/repair-context")
def api_document_distillation_repair_context(
    run_id: str,
    case_id: str,
    q: str = Query(default=""),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    run_dir = _resolve_run_dir(run_id)
    try:
        with get_conn() as conn:
            result = load_remediation_repair_context(conn, case_id=case_id, run_dir=run_dir, query=q)
            if result.get("case", {}).get("case_id") != case_id:
                raise ValueError("remediation_case_not_found")
            case = fetch_one(conn, "SELECT run_id FROM document_distillation_remediation_cases WHERE case_id=%s", (case_id,)) or {}
            if case.get("run_id") != run_id:
                raise ValueError("remediation_case_run_mismatch")
            conn.rollback()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/remediation-cases/{case_id}/repair-revisions")
def api_document_distillation_create_repair(run_id: str, case_id: str, payload: dict[str, Any], current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    run_dir = _resolve_run_dir(run_id)
    try:
        validated = _validate_typed_repair_payload(payload)
        with get_conn() as conn:
            result = create_typed_repair_revision(
                conn,
                case_id=case_id,
                payload=validated.model_dump(),
                run_dir=run_dir,
                user_id=current_user.user_id,
            )
            if result.get("run_id") != run_id:
                conn.rollback()
                raise ValueError("remediation_case_run_mismatch")
            conn.commit()
        return _ok(_repair_revision_summary(result))
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/repair-revisions/{revision_id}/decision")
def api_document_distillation_decide_repair(run_id: str, revision_id: str, payload: RepairDecisionRequest, current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    _resolve_run_dir(run_id)
    try:
        with get_conn() as conn:
            result = decide_repair_revision(conn, revision_id, decision=payload.decision, user_id=current_user.user_id, note=payload.note)
            if result.get("run_id") != run_id:
                conn.rollback()
                raise ValueError("repair_revision_run_mismatch")
            conn.commit()
        return _ok(_repair_revision_summary(result))
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/repair-revisions/{revision_id}/stage")
def api_document_distillation_stage_repair(run_id: str, revision_id: str, payload: RepairMutationRequest, current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    _resolve_run_dir(run_id)
    try:
        with get_conn() as conn:
            result = stage_repair_revision(conn, revision_id, user_id=current_user.user_id)
            revision = fetch_one(conn, "SELECT run_id FROM document_distillation_repair_revisions WHERE repair_revision_id=%s", (revision_id,)) or {}
            if revision.get("run_id") != run_id:
                conn.rollback()
                raise ValueError("repair_revision_run_mismatch")
            if payload.apply:
                conn.commit()
            else:
                conn.rollback()
                result.update({"dry_run": True, "rolled_back": True})
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/repair-revisions/{revision_id}/activate")
def api_document_distillation_activate_repair(run_id: str, revision_id: str, payload: RepairMutationRequest, current_user: CurrentUser = Depends(require_role("admin"))) -> dict[str, Any]:
    _resolve_run_dir(run_id)
    try:
        with get_conn() as conn:
            result = activate_repair_revision(
                conn,
                revision_id,
                user_id=current_user.user_id,
                expected_proposal_hash=payload.expected_proposal_hash,
                expected_item_hash=payload.expected_item_hash,
                expected_source_refs_hash=payload.expected_source_refs_hash,
            )
            revision = fetch_one(conn, "SELECT run_id FROM document_distillation_repair_revisions WHERE repair_revision_id=%s", (revision_id,)) or {}
            if revision.get("run_id") != run_id:
                conn.rollback()
                raise ValueError("repair_revision_run_mismatch")
            if payload.apply:
                conn.commit()
            else:
                conn.rollback()
                result.update({"dry_run": True, "rolled_back": True})
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/repair-revisions/{revision_id}/approve-and-activate")
def api_document_distillation_approve_and_activate_repair(
    run_id: str,
    revision_id: str,
    payload: ApproveAndActivateRepairRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    _resolve_run_dir(run_id)
    try:
        with get_conn() as conn:
            activation = approve_and_activate_repair_revision(
                conn,
                revision_id,
                user_id=current_user.user_id,
                note=payload.note,
            )
            revision = fetch_one(conn, "SELECT run_id FROM document_distillation_repair_revisions WHERE repair_revision_id=%s", (revision_id,)) or {}
            if revision.get("run_id") != run_id:
                conn.rollback()
                raise ValueError("repair_revision_run_mismatch")
            conn.commit()
        projection = {"projection_status": "not_published", "projection_searchable": False}
        if activation.get("projection_previously_published"):
            with get_conn() as projection_conn:
                projection = refresh_existing_skill_projection_after_repair(projection_conn, activation)
                projection_conn.commit()
        return _ok({**activation, "knowledge_status": "activated", **projection})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/repair-revisions/{revision_id}/reject")
def api_document_distillation_reject_repair(
    run_id: str,
    revision_id: str,
    payload: RepairDecisionRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    _resolve_run_dir(run_id)
    try:
        with get_conn() as conn:
            result = decide_repair_revision(conn, revision_id, decision="rejected", user_id=current_user.user_id, note=payload.note)
            if result.get("run_id") != run_id:
                conn.rollback()
                raise ValueError("repair_revision_run_mismatch")
            conn.commit()
        return _ok(_repair_revision_summary(result))
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/remediation-cases/{case_id}/resolve")
def api_document_distillation_resolve_remediation_case(
    run_id: str,
    case_id: str,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    _resolve_run_dir(run_id)
    try:
        with get_conn() as conn:
            result = resolve_remediation_case_after_repairs(
                conn,
                case_id=case_id,
                run_id=run_id,
                user_id=current_user.user_id,
            )
            conn.commit()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.patch("/runs/{run_id}/remediation-cases/{case_id}/triage")
def api_document_distillation_remediation_triage(
    run_id: str,
    case_id: str,
    payload: RemediationTriageRequest,
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        _resolve_run_dir(run_id)
        with get_conn() as conn:
            result = triage_remediation_case(
                conn,
                case_id=case_id,
                triage_action=payload.triage_action,
                note=payload.note,
                user_id=current_user.user_id,
            )
            if result.get("run_id") != run_id:
                conn.rollback()
                raise DocumentDistillationError("remediation_case_run_mismatch")
            conn.commit()
        return _ok(result)
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/prepare")
def api_document_distillation_prepare(
    run_id: str,
    payload: PrepareRunRequest,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    run_dir = _resolve_run_dir(run_id)
    try:
        manifest_path, profile_path = _materialize_prepare_inputs(run_dir, payload)
        result = run_operator_step("prepare", run_dir, source_manifest=manifest_path, model_profile=profile_path)
        return _ok({"run_id": run_id, **result})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/seal")
def api_document_distillation_seal(
    run_id: str,
    payload: SealRunRequest,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    run_dir = _resolve_run_dir(run_id)
    try:
        result = run_operator_step(
            "seal",
            run_dir,
            model_or_agent=payload.model_or_agent,
            distiller_session_id=payload.distiller_session_id,
            capture_method=payload.capture_method,
            post_edited=payload.post_edited,
        )
        return _ok({"run_id": run_id, **result})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/parse")
def api_document_distillation_parse(
    run_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        return _ok({"run_id": run_id, **run_operator_step("parse", _resolve_run_dir(run_id))})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/review-pack")
def api_document_distillation_review_pack(
    run_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        return _ok({"run_id": run_id, **run_operator_step("review-pack", _resolve_run_dir(run_id))})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/validate")
def api_document_distillation_validate(
    run_id: str,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    try:
        return _ok({"run_id": run_id, **run_operator_step("validate", _resolve_run_dir(run_id))})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/import-staging")
def api_document_distillation_import_staging(
    run_id: str,
    payload: ImportStagingRequest,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    run_dir = _resolve_run_dir(run_id)
    try:
        result = run_operator_step("import-staging", run_dir, collection_id=payload.collection_id, apply=payload.apply)
        return _ok({"run_id": run_id, **result})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/export-db-review-pack")
def api_document_distillation_export_db_review_pack(
    run_id: str,
    collection_id: Optional[str] = Query(default=None),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    if not collection_id:
        raise _api_error(400, "collection_id_required")
    try:
        result = run_operator_step("export-db-review-pack", _resolve_run_dir(run_id), collection_id=collection_id)
        return _ok({"run_id": run_id, **result})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.post("/runs/{run_id}/apply-review")
def api_document_distillation_apply_review(
    run_id: str,
    payload: ApplyReviewRequest,
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    if not payload.decision_pack:
        raise _api_error(400, "decision_pack_required")
    try:
        result = run_operator_step("apply-review", _resolve_run_dir(run_id), decision_pack=payload.decision_pack, apply=payload.apply)
        return _ok({"run_id": run_id, **result})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc


@router.get("/runs/{run_id}/source-grounding")
def api_document_distillation_source_grounding(
    run_id: str,
    collection_id: Optional[str] = Query(default=None),
    query: str = Query(default=""),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    del _current_user
    if not collection_id:
        raise _api_error(400, "collection_id_required")
    try:
        result = run_operator_step("query-source-grounding", _resolve_run_dir(run_id), collection_id=collection_id, query=query)
        return _ok({"run_id": run_id, **result})
    except Exception as exc:  # noqa: BLE001
        raise _map_exception(exc) from exc
