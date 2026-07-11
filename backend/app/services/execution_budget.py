from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


SHADOW_SCHEMA_VERSION = "execution_budget_shadow_v1"
PLATFORM_FRAME_TOOL_CALLS_HARD = 300
PLATFORM_CODE_EXECUTIONS_HARD = 40
PLATFORM_CHILD_RUNS_HARD = 3
TOOL_RUNTIME_DEFAULT_MAX_STEPS = 300
LEGACY_DEFAULT_MAX_STEPS = 60


@dataclass(frozen=True)
class ShadowExecutionBudgetResolution:
    """Read-only A1a projection; never used to enforce a runtime limit."""

    schema_version: str
    runtime_mode: str
    execution_protocol: str
    applicable: bool
    source: str
    enforcement_mode: str
    configured_profile: str | None
    configured_max_steps: int | None
    legacy_steps_hard: int | None
    llm_rounds_hard: int | None
    code_executions_shadow_hard: int | None
    child_skill_runs_hard: int | None
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["warnings"] = list(self.warnings)
        return payload


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer():
        number = int(value)
        return number if number > 0 else None
    if isinstance(value, str):
        try:
            number = int(value.strip())
        except (TypeError, ValueError):
            return None
        return number if number > 0 else None
    return None


def _bounded(value: int, upper: int) -> int:
    return min(max(1, value), upper)


def resolve_execution_budget_shadow(
    agent_policy: Any,
    *,
    runtime_mode: str,
    execution_protocol: str,
) -> ShadowExecutionBudgetResolution:
    """Resolve legacy policy into an audit-only projection.

    A1a deliberately leaves the real runner on its existing max_steps and
    timeout paths. The returned object is trace metadata only.
    """

    mode = str(runtime_mode or "default").strip() or "default"
    protocol = str(execution_protocol or "code_block_v1").strip() or "code_block_v1"
    if mode != "deep_agent":
        return ShadowExecutionBudgetResolution(
            schema_version=SHADOW_SCHEMA_VERSION,
            runtime_mode=mode,
            execution_protocol=protocol,
            applicable=False,
            source="not_applicable",
            enforcement_mode="unchanged",
            configured_profile=None,
            configured_max_steps=None,
            legacy_steps_hard=None,
            llm_rounds_hard=None,
            code_executions_shadow_hard=None,
            child_skill_runs_hard=None,
            warnings=(),
        )

    warnings: list[str] = []
    if isinstance(agent_policy, dict):
        policy = agent_policy
    else:
        policy = {}
        warnings.append("legacy_policy_missing" if agent_policy is None else "legacy_policy_invalid")

    configured_profile = str(policy.get("execution_budget_profile") or "").strip() or None
    configured_max_steps = _positive_int(policy.get("max_steps"))
    if configured_max_steps is None:
        if "max_steps" in policy:
            warnings.append("legacy_max_steps_invalid")
        else:
            warnings.append("legacy_max_steps_missing")
        effective_steps = (
            TOOL_RUNTIME_DEFAULT_MAX_STEPS
            if protocol == "tool_runtime_v1"
            else LEGACY_DEFAULT_MAX_STEPS
        )
        source = "protocol_default"
    else:
        effective_steps = configured_max_steps
        source = "legacy_max_steps"

    if configured_profile:
        source = "explicit_profile_pending_calibration"
        warnings.append("execution_budget_profile_shadow_only")

    legacy_steps_hard = _bounded(effective_steps, PLATFORM_FRAME_TOOL_CALLS_HARD)
    if effective_steps > PLATFORM_FRAME_TOOL_CALLS_HARD:
        warnings.append("legacy_max_steps_shadow_clamped")

    child_runs = _positive_int(policy.get("max_child_skill_runs_per_parent")) or 2
    child_runs = min(child_runs, PLATFORM_CHILD_RUNS_HARD)

    if protocol == "tool_runtime_v1":
        llm_rounds_hard = legacy_steps_hard + 6
        code_shadow_hard = None
    else:
        llm_rounds_hard = legacy_steps_hard * 2 + 10
        code_shadow_hard = min(legacy_steps_hard, PLATFORM_CODE_EXECUTIONS_HARD)
        if legacy_steps_hard > PLATFORM_CODE_EXECUTIONS_HARD:
            warnings.append("legacy_code_execution_would_clamp")

    return ShadowExecutionBudgetResolution(
        schema_version=SHADOW_SCHEMA_VERSION,
        runtime_mode=mode,
        execution_protocol=protocol,
        applicable=True,
        source=source,
        enforcement_mode="legacy_aggregate_shadow",
        configured_profile=configured_profile,
        configured_max_steps=configured_max_steps,
        legacy_steps_hard=legacy_steps_hard,
        llm_rounds_hard=llm_rounds_hard,
        code_executions_shadow_hard=code_shadow_hard,
        child_skill_runs_hard=child_runs,
        warnings=tuple(warnings),
    )


def build_execution_budget_shadow_snapshot(
    resolution: dict[str, Any],
    counters: Any,
    trace_steps: list[dict[str, Any]],
) -> dict[str, Any]:
    traced_model_steps = int(getattr(counters, "shadow_model_tool_steps_traced", 0) or 0)
    return {
        "schema_version": SHADOW_SCHEMA_VERSION,
        "mode": "observe_only",
        "enforcement_changed": False,
        "resolution": dict(resolution),
        "usage": {
            "legacy_tool_calls_executed": int(getattr(counters, "tool_calls_executed", 0) or 0),
            "llm_rounds": int(getattr(counters, "shadow_llm_rounds", 0) or 0),
            "frame_total_tool_calls": int(getattr(counters, "shadow_frame_total_tool_calls", 0) or 0),
            "work_tool_calls": int(getattr(counters, "shadow_work_tool_calls", 0) or 0),
            "task_ops": int(getattr(counters, "shadow_task_ops", 0) or 0),
            "discovery_ops": int(getattr(counters, "shadow_discovery_ops", 0) or 0),
            "child_skill_calls": int(getattr(counters, "shadow_child_skill_calls", 0) or 0),
            "unknown_tool_calls": int(getattr(counters, "shadow_unknown_tool_calls", 0) or 0),
            "tool_results_succeeded": int(getattr(counters, "shadow_tool_results_succeeded", 0) or 0),
            "tool_results_failed": int(getattr(counters, "shadow_tool_results_failed", 0) or 0),
            "novel_work_result_count": int(getattr(counters, "shadow_novel_work_results", 0) or 0),
            "repeated_work_result_count": int(getattr(counters, "shadow_repeated_work_results", 0) or 0),
            "runtime_internal_ops_observed": max(0, len(trace_steps) - traced_model_steps),
            "trace_steps_total": len(trace_steps),
        },
        "classification": {
            "model_tool_source": "runtime_tool_set",
            "internal_ops_source": "trace_steps_minus_traced_model_steps",
            "quality": "exact_model_calls_best_effort_internal_ops",
        },
    }
