"""Profile-based engine router.

Maps skill execution_profile to engine name, and dispatches workflow execution.
"""
from __future__ import annotations

from typing import Any, Optional

MEDICAL_ENGINE = "medical"
GENERAL_ENGINE = "general"

_PROFILE_TO_ENGINE = {
    "medical_strict": MEDICAL_ENGINE,
    "general_flexible": GENERAL_ENGINE,
}


def route_by_profile(execution_profile: str) -> str:
    """Return engine name for the given execution_profile.

    Raises ValueError for unknown profiles.
    """
    engine = _PROFILE_TO_ENGINE.get(execution_profile)
    if engine is None:
        raise ValueError(f"未知 execution_profile: {execution_profile}")
    return engine


def run_engine_workflow(
    engine_profile: str,
    conn: Any,
    state: dict,
    *,
    progress_callback: Optional[Any] = None,
) -> dict:
    """Dispatch workflow execution based on engine_profile.

    - medical_strict  → ReviewWorkflow (existing medical pipeline)
    - general_flexible → NotImplementedError (PR5 placeholder)
    """
    engine = route_by_profile(engine_profile)
    if engine == MEDICAL_ENGINE:
        from app.graph.workflow import ReviewWorkflow
        return ReviewWorkflow(conn, progress_callback=progress_callback).run(state)
    raise ValueError(
        "General skills should be executed via POST /api/v1/general-tasks, "
        "not through the medical review pipeline."
    )
