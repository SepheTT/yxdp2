from __future__ import annotations

from app.core.config import Settings, get_settings

_DEFAULT_TASK_MODELS: dict[str, str] = {
    "extract_patient_facts": "MiniMax-M2.7",
    "extract_segment_facts": "MiniMax-M2.7",
    "rerank_evidence": "MiniMax-M2.7",
    "generate_report": "MiniMax-M2.7",
    "assess_medication_finding": "MiniMax-M2.7",
    "skill_reasoning": "MiniMax-M2.7",
    "compile_skill": "MiniMax-M2.7",
    "generate_chart_skill_draft": "MiniMax-M2.7",
    "run_reasoning_units": "MiniMax-M2.7",
    "strategy_review": "MiniMax-M2.7",
    "evidence_verifier": "MiniMax-M2.7",
    "document_rag_answerability": "MiniMax-M2.7",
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
