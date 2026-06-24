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
