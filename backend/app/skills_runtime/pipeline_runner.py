from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from app.skills_runtime.pipeline_plan import CompiledPipelinePlan, PipelineStepPlan


@dataclass(frozen=True)
class PipelineExecutionContext:
    conn: Any | None = None
    review_run_id: str = ""
    case_skill_run_id: str = ""
    skill_id: str = ""
    capability_type: str = ""


StepHandler = Callable[[dict[str, Any], PipelineStepPlan, PipelineExecutionContext], Optional[dict[str, Any]]]


class PipelineRunnerError(RuntimeError):
    pass


class MissingPipelineStepHandler(PipelineRunnerError):
    pass


class InvalidPipelinePlan(PipelineRunnerError):
    pass


class PipelineStepRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, StepHandler] = {}

    def register(self, step: str, handler: StepHandler) -> None:
        step_name = str(step or "").strip()
        if not step_name:
            raise ValueError("step name is required")
        self._handlers[step_name] = handler

    def get(self, step: str) -> StepHandler | None:
        return self._handlers.get(str(step or "").strip())


def run_compiled_pipeline(
    plan: CompiledPipelinePlan,
    state: dict[str, Any],
    *,
    context: PipelineExecutionContext,
    registry: PipelineStepRegistry,
    scopes: set[str] | None = None,
) -> dict[str, Any]:
    """Execute a compiled declarative pipeline through an explicit registry."""
    if not plan.is_valid:
        raise InvalidPipelinePlan("; ".join(plan.errors) or "invalid pipeline plan")

    allowed_scopes = set(scopes or {"shared", "per_skill"})
    current_state = dict(state or {})
    current_state["current_capability_type"] = context.capability_type or plan.capability_type
    if context.case_skill_run_id:
        current_state.setdefault(
            "current_case_skill_run",
            {
                "case_skill_run_id": context.case_skill_run_id,
                "skill_id": context.skill_id,
                "capability_type": context.capability_type or plan.capability_type,
            },
        )

    for step in plan.steps:
        if step.scope not in allowed_scopes:
            continue
        handler = registry.get(step.step)
        if handler is None:
            raise MissingPipelineStepHandler(f"missing handler for pipeline step: {step.step}")
        current_state["current_pipeline_step"] = {
            "step": step.step,
            "sequence_no": step.sequence_no,
            "scope": step.scope,
            "config": step.config,
        }
        updated = handler(current_state, step, context)
        if updated is not None:
            current_state = updated

    return current_state
