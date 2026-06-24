from __future__ import annotations

from fastapi import APIRouter, Depends

from app.core.config import get_settings
from app.api.deps import get_db
from app.parsing.pdf_router import _is_router_enabled
from app.services.llm_registry_service import phase0_status

router = APIRouter(tags=["features"])


@router.get("/features")
def get_features(conn=Depends(get_db)) -> dict:
    s = get_settings()
    payload = {
        "chat": s.feature_chat,
        "chat_artifacts": s.feature_chat_artifacts,
        "default_agent_chat": s.feature_default_agent_chat,
        "mcp": s.feature_mcp,
        "skill_studio": s.feature_skill_studio,
        "studio_max_files": s.studio_max_files,
        "scheduler": s.feature_scheduler,
        "skill_market": s.feature_skill_market,
        "general_engine": s.feature_general_engine,
        "system_kb_tab": s.feature_system_kb_tab,
        "product_registry_v1": s.feature_product_registry_v1,
        "product_registry_llm_intent": s.feature_product_registry_llm_intent,
        "clinical_table_batch": s.feature_clinical_table_batch,
        "launch_input_validator": s.feature_launch_input_validator,
        "launch_contract_v2_infer": s.feature_launch_contract_v2_infer,
        "selected_skill_snapshot_v1": s.feature_selected_skill_snapshot_v1,
        "retry_inherit_snapshot": s.feature_retry_inherit_snapshot,
        "kb_pdf_engine_router_enabled": _is_router_enabled(),
        "vlm_ocr_enabled": s.vlm_ocr_enabled,
        "model_registry_enabled": s.model_registry_enabled,
    }
    payload.update(phase0_status(conn))
    return payload
