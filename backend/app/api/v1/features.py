from __future__ import annotations

from fastapi import APIRouter

from app.core.config import get_settings
from app.parsing.pdf_router import _is_router_enabled

router = APIRouter(tags=["features"])


@router.get("/features")
def get_features() -> dict:
    s = get_settings()
    return {
        "chat": s.feature_chat,
        "chat_artifacts": s.feature_chat_artifacts,
        "mcp": s.feature_mcp,
        "skill_studio": s.feature_skill_studio,
        "studio_max_files": s.studio_max_files,
        "scheduler": s.feature_scheduler,
        "system_kb_tab": s.feature_system_kb_tab,
        "kb_pdf_engine_router_enabled": _is_router_enabled(),
        "vlm_ocr_enabled": s.vlm_ocr_enabled,
    }
