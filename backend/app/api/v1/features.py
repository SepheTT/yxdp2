from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.config import get_settings
from app.api.deps import get_db
from app.parsing.pdf_router import _is_router_enabled
from app.services.llm_registry_service import phase0_status

router = APIRouter(tags=["features"])

AUDITED_FEATURE_FLAG_KEYS: tuple[str, ...] = (
    "chat",
    "chat_artifacts",
    "default_agent_chat",
    "default_agent_preflight",
    "default_agent_kb_grounding_v2",
    "mcp",
    "skill_studio",
    "scheduler",
    "skill_market",
    "general_engine",
    "system_kb_tab",
    "product_registry_v1",
    "product_registry_llm_intent",
    "product_shell_v1",
    "agent_catalog_v1",
    "agent_workspace_v1",
    "execution_view_v1",
    "work_context_v1",
    "clinical_table_batch",
    "launch_input_validator",
    "launch_contract_v2_infer",
    "selected_skill_snapshot_v1",
    "retry_inherit_snapshot",
    "general_workflow_v2",
    "kb_pdf_engine_router_enabled",
    "vlm_ocr_enabled",
    "model_registry_enabled",
)
FEATURE_METADATA_KEYS = frozenset({"studio_max_files"})


def _assert_audited_feature_payload(payload: dict) -> None:
    expected = set(AUDITED_FEATURE_FLAG_KEYS) | FEATURE_METADATA_KEYS
    actual = set(payload)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        raise RuntimeError(f"feature flag audit contract mismatch: missing={missing}, extra={extra}")


@router.get("/features")
def get_features(conn=Depends(get_db)) -> dict:
    s = get_settings()
    payload = {
        "chat": s.feature_chat,
        "chat_artifacts": s.feature_chat_artifacts,
        "default_agent_chat": s.feature_default_agent_chat,
        "default_agent_preflight": s.feature_default_agent_preflight,
        "default_agent_kb_grounding_v2": s.feature_default_agent_kb_grounding_v2,
        "mcp": s.feature_mcp,
        "skill_studio": s.feature_skill_studio,
        "studio_max_files": s.studio_max_files,
        "scheduler": s.feature_scheduler,
        "skill_market": s.feature_skill_market,
        "general_engine": s.feature_general_engine,
        "system_kb_tab": s.feature_system_kb_tab,
        "product_registry_v1": s.feature_product_registry_v1,
        "product_registry_llm_intent": s.feature_product_registry_llm_intent,
        "product_shell_v1": s.feature_product_shell_v1,
        "agent_catalog_v1": s.feature_agent_catalog_v1,
        "agent_workspace_v1": s.feature_agent_workspace_v1,
        "execution_view_v1": s.feature_execution_view_v1,
        "work_context_v1": s.feature_work_context_v1,
        "clinical_table_batch": s.feature_clinical_table_batch,
        "launch_input_validator": s.feature_launch_input_validator,
        "launch_contract_v2_infer": s.feature_launch_contract_v2_infer,
        "selected_skill_snapshot_v1": s.feature_selected_skill_snapshot_v1,
        "retry_inherit_snapshot": s.feature_retry_inherit_snapshot,
        "general_workflow_v2": s.feature_general_workflow_v2,
        "kb_pdf_engine_router_enabled": _is_router_enabled(),
        "vlm_ocr_enabled": s.vlm_ocr_enabled,
        "model_registry_enabled": s.model_registry_enabled,
    }
    _assert_audited_feature_payload(payload)
    payload.update(phase0_status(conn))
    return payload
