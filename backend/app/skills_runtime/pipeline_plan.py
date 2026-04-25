from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.skills_runtime.pipeline_contracts import PipelineBlockContract, get_pipeline_block_contract


@dataclass(frozen=True)
class PipelineStepPlan:
    step: str
    sequence_no: int
    config: dict[str, Any] = field(default_factory=dict)
    scope: str = "per_skill"
    contract: PipelineBlockContract | None = None


@dataclass(frozen=True)
class CompiledPipelinePlan:
    capability_type: str
    steps: tuple[PipelineStepPlan, ...] = ()
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    @property
    def is_valid(self) -> bool:
        return not self.errors

    @property
    def shared_steps(self) -> tuple[PipelineStepPlan, ...]:
        return tuple(step for step in self.steps if step.scope == "shared")

    @property
    def per_skill_steps(self) -> tuple[PipelineStepPlan, ...]:
        return tuple(step for step in self.steps if step.scope != "shared")


def compile_pipeline_plan(
    raw_pipeline: Any,
    *,
    capability_type: str,
) -> CompiledPipelinePlan:
    """Compile declarative skill.md pipeline metadata into an executable plan.

    This is intentionally side-effect free. Runtime code can use the same plan
    for hardcoded-vs-declarative A/B tests before V2 is allowed to drive the
    production review worker.
    """
    capability = str(capability_type or "").strip()
    warnings: list[str] = []
    errors: list[str] = []
    seen_sequence_numbers: set[int] = set()
    steps: list[PipelineStepPlan] = []

    for fallback_index, item in enumerate(_normalize_pipeline(raw_pipeline)):
        sequence_no = _sequence_no(item, fallback_index)
        if sequence_no in seen_sequence_numbers:
            errors.append(f"duplicate pipeline sequence_no: {sequence_no}")
        seen_sequence_numbers.add(sequence_no)

        step_name = str(item.get("step") or "").strip()
        contract = get_pipeline_block_contract(step_name)
        if contract is None:
            errors.append(f"unknown pipeline step: {step_name}")
            scope = "per_skill"
        else:
            scope = contract.scope
            if "*" not in contract.capabilities and capability not in contract.capabilities:
                errors.append(f"{step_name} is only supported for: {', '.join(contract.capabilities)}")

        config = item.get("config")
        steps.append(
            PipelineStepPlan(
                step=step_name,
                sequence_no=sequence_no,
                config=config if isinstance(config, dict) else {},
                scope=scope,
                contract=contract,
            )
        )

    if not steps:
        errors.append("pipeline must contain at least one step")

    sorted_steps = tuple(sorted(steps, key=lambda step: (step.sequence_no, step.step)))
    return CompiledPipelinePlan(
        capability_type=capability,
        steps=sorted_steps,
        warnings=tuple(warnings),
        errors=tuple(errors),
    )


def pipeline_plan_to_dict(plan: CompiledPipelinePlan) -> dict[str, Any]:
    return {
        "capability_type": plan.capability_type,
        "is_valid": plan.is_valid,
        "warnings": list(plan.warnings),
        "errors": list(plan.errors),
        "steps": [_step_plan_to_dict(step) for step in plan.steps],
    }


def _step_plan_to_dict(step: PipelineStepPlan) -> dict[str, Any]:
    contract = step.contract
    return {
        "step": step.step,
        "sequence_no": step.sequence_no,
        "config": step.config,
        "scope": step.scope,
        "contract": None if contract is None else {
            "version": contract.version,
            "inputs": list(contract.inputs),
            "outputs": list(contract.outputs),
            "side_effects": list(contract.side_effects),
            "capabilities": list(contract.capabilities),
            "raises_skill_failure": list(contract.raises_skill_failure),
            "raises_system_failure": list(contract.raises_system_failure),
            "cancellable": contract.cancellable,
            "idempotency": contract.idempotency,
            "version_compat": contract.version_compat,
        },
    }


def _normalize_pipeline(raw_pipeline: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_pipeline, list):
        return []
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(raw_pipeline):
        if isinstance(item, str):
            step = item.strip()
            config: dict[str, Any] = {}
            sequence_no = index
        elif isinstance(item, dict):
            sequence_no = _sequence_no(item, index)
            if "step" in item:
                step = str(item.get("step") or "").strip()
                config = {
                    str(key): value
                    for key, value in item.items()
                    if str(key) not in {"step", "name", "sequence_no"}
                }
            elif len(item) == 1:
                step, value = next(iter(item.items()))
                step = str(step or "").strip()
                config = value if isinstance(value, dict) else {"value": value}
            else:
                step = str(item.get("name") or "").strip()
                config = {
                    str(key): value
                    for key, value in item.items()
                    if str(key) not in {"name", "sequence_no"}
                }
        else:
            continue
        if not step:
            continue
        normalized.append(
            {
                "step": step[:120],
                "sequence_no": sequence_no,
                "config": config,
            }
        )
    return normalized


def _sequence_no(item: dict[str, Any], fallback: int) -> int:
    try:
        return int(item.get("sequence_no"))
    except (AttributeError, TypeError, ValueError):
        return fallback
