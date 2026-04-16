from __future__ import annotations

from app.core.config import Settings, get_settings

_DEFAULT_TASK_MODELS: dict[str, str] = {
    "extract_patient_facts": "MiniMax-M2.5",
    "extract_segment_facts": "MiniMax-M2.5",
    "rerank_evidence": "MiniMax-M2.5",
    "generate_report": "MiniMax-M2.5",
    "assess_medication_finding": "MiniMax-M2.5",
    "skill_reasoning": "MiniMax-M2.5",
    "compile_skill": "MiniMax-M2.5",
    "generate_chart_skill_draft": "MiniMax-M2.5",
    "run_reasoning_units": "MiniMax-M2.5",
}


def resolve_task_model(task_name: str, *, fallback: str | None = None, settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    task_key = str(task_name or "").strip()
    if not task_key:
        return fallback or cfg.llm_model_name
    if task_key in cfg.llm_task_model_overrides:
        return cfg.llm_task_model_overrides[task_key]
    if task_key in _DEFAULT_TASK_MODELS:
        return _DEFAULT_TASK_MODELS[task_key]
    return fallback or cfg.llm_model_name


def default_task_model_map() -> dict[str, str]:
    return dict(_DEFAULT_TASK_MODELS)
