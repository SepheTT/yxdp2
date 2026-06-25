from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from app.services.tool_runtime.task_tools import RuntimeTaskState


@dataclass
class ToolRuntimeCounters:
    """Mutable per-run counters owned by the dispatch context."""

    tool_calls_executed: int = 0
    protocol_errors: int = 0
    constrained_stall_rounds: int = 0
    extraction_done: bool = False
    html_output_write_count: int = 0
    auto_bootstrap_written: bool = False
    prewrite_rounds_since_extraction: int = 0
    _last_tc_sig: str | None = None
    _tc_repeat_count: int = 0

    def get(self, name: str, default: Any = None) -> Any:
        return getattr(self, name, default)

    def set(self, name: str, value: Any) -> None:
        if not hasattr(self, name):
            raise AttributeError(f"unknown tool-runtime counter: {name}")
        setattr(self, name, value)

    def bump(self, name: str, amount: int = 1) -> Any:
        if not hasattr(self, name):
            raise AttributeError(f"unknown tool-runtime counter: {name}")
        value = getattr(self, name)
        value += amount
        setattr(self, name, value)
        return value


@dataclass
class OrchestrationState:
    """Mutable per-parent-run budget for Default Agent child skill calls."""

    max_child_runs: int = 2
    hard_cap: int = 3
    child_runs_started: int = 0

    def reserve_child_run(self) -> int:
        limit = min(max(0, int(self.max_child_runs or 0)), max(0, int(self.hard_cap or 0)))
        if self.child_runs_started >= limit:
            raise ValueError(f"child skill run budget exceeded: max {limit}")
        self.child_runs_started += 1
        return self.child_runs_started

    def snapshot(self) -> dict[str, Any]:
        limit = min(max(0, int(self.max_child_runs or 0)), max(0, int(self.hard_cap or 0)))
        return {
            "max_child_runs": limit,
            "child_runs_started": self.child_runs_started,
            "remaining_child_runs": max(0, limit - self.child_runs_started),
        }


@dataclass
class SandboxDispatchContext:
    """Mutable sandbox execution state shared by tool handlers and the loop."""

    session: Any
    warnings: list[str]
    trace_steps: list[dict[str, Any]]
    emit: Callable[..., Any]
    strategy: dict[str, Any]
    version_meta: dict[str, Any]
    prewarmed_scan_bundle: dict[str, Any] | None = None
    yibao_runtime_active: bool = False
    host_conn: Any | None = None
    evidence_ledger: Any | None = None
    linearrag_trace: list[dict[str, Any]] = field(default_factory=list)
    coverage_events: list[dict[str, Any]] = field(default_factory=list)
    counters: ToolRuntimeCounters = field(default_factory=ToolRuntimeCounters)
    task_state: RuntimeTaskState = field(default_factory=RuntimeTaskState)
    orchestration_state: OrchestrationState = field(default_factory=OrchestrationState)
