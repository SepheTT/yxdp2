from __future__ import annotations

from app.core.config import Settings, get_settings

_DEFAULT_TASK_MODELS: dict[str, str] = {
    "extract_patient_facts": "deepseek-v4-flash",
    "extract_segment_facts": "deepseek-v4-flash",
    "rerank_evidence": "deepseek-v4-flash",
    "generate_report": "deepseek-v4-flash",
    "assess_medication_finding": "deepseek-v4-flash",
    "skill_reasoning": "deepseek-v4-flash",
    "compile_skill": "deepseek-v4-flash",
    "generate_chart_skill_draft": "deepseek-v4-flash",
    "run_reasoning_units": "deepseek-v4-flash",
    "strategy_review": "deepseek-v4-flash",
    "evidence_verifier": "deepseek-v4-flash",
    "document_rag_answerability": "deepseek-v4-flash",
    "document_rag_answerability_v2": "qwen3.6-27b",
}


def resolve_task_model(task_name: str, *, fallback: str | None = None, settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    task_key = str(task_name or "").strip()
    if getattr(cfg, "model_registry_enabled", "false") == "true":
        try:
            from app.core.database import get_conn
            from app.services.llm_registry_service import resolve_model_name_for_task

            with get_conn() as conn:
                return resolve_model_name_for_task(conn, task_key, fallback=fallback or cfg.llm_model_name)
        except Exception:
            pass
    if not task_key:
        return fallback or cfg.llm_model_name
    if task_key in cfg.llm_task_model_overrides:
        return cfg.llm_task_model_overrides[task_key]
    if getattr(cfg, "llm_force_default_model_for_tasks", False):
        return cfg.llm_model_name
    if task_key in _DEFAULT_TASK_MODELS:
        return _DEFAULT_TASK_MODELS[task_key]
    return fallback or cfg.llm_model_name


def default_task_model_map() -> dict[str, str]:
    return dict(_DEFAULT_TASK_MODELS)
