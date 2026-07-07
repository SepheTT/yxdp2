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
    max_list_skills_calls: int = 2
    list_skills_calls: int = 0
    list_skills_keywords_seen: set[str] = field(default_factory=set)

    def reserve_child_run(self) -> int:
        limit = min(max(0, int(self.max_child_runs or 0)), max(0, int(self.hard_cap or 0)))
        if self.child_runs_started >= limit:
            raise ValueError(f"child skill run budget exceeded: max {limit}")
        self.child_runs_started += 1
        return self.child_runs_started

    def reserve_list_skills(self, keyword: str | None = None) -> tuple[bool, dict[str, Any] | None]:
        """Soft loop-control for skill discovery.

        This is deliberately not an authorization boundary. It only prevents a
        parent Default Agent run from repeatedly listing the same Skills instead
        of choosing from already returned candidates.
        """

        normalized_keyword = str(keyword or "").strip().lower()
        limit = max(1, int(self.max_list_skills_calls or 1))
        repeated_keyword = normalized_keyword in self.list_skills_keywords_seen
        if self.list_skills_calls >= limit or repeated_keyword:
            return False, {
                "ok": False,
                "code": "list_skills_repeat_limit",
                "error": "list_skills has already returned candidates for this run; choose from the existing candidates instead of listing again.",
                "display_title": "已列出可用技能",
                "display_summary": "请从已有候选中选择 skill_id，不要重复列出",
                "budget": self.snapshot(),
            }
        self.list_skills_calls += 1
        self.list_skills_keywords_seen.add(normalized_keyword)
        return True, None

    def snapshot(self) -> dict[str, Any]:
        limit = min(max(0, int(self.max_child_runs or 0)), max(0, int(self.hard_cap or 0)))
        return {
            "max_child_runs": limit,
            "child_runs_started": self.child_runs_started,
            "remaining_child_runs": max(0, limit - self.child_runs_started),
            "max_list_skills_calls": max(1, int(self.max_list_skills_calls or 1)),
            "list_skills_calls": self.list_skills_calls,
        }


@dataclass
class SandboxDispatchContext:
    """Mutable sandbox execution state shared by tool handlers and the loop."""

    session: Any | None
    warnings: list[str]
    trace_steps: list[dict[str, Any]]
    emit: Callable[..., Any]
    strategy: dict[str, Any]
    version_meta: dict[str, Any]
    agent_policy: dict[str, Any] = field(default_factory=dict)
    prewarmed_scan_bundle: dict[str, Any] | None = None
    yibao_runtime_active: bool = False
    host_conn: Any | None = None
    network_tools_enabled: bool = False
    evidence_ledger: Any | None = None
    linearrag_trace: list[dict[str, Any]] = field(default_factory=list)
    kb_search_audit: list[dict[str, Any]] = field(default_factory=list)
    coverage_events: list[dict[str, Any]] = field(default_factory=list)
    counters: ToolRuntimeCounters = field(default_factory=ToolRuntimeCounters)
    task_state: RuntimeTaskState = field(default_factory=RuntimeTaskState)
    orchestration_state: OrchestrationState = field(default_factory=OrchestrationState)
    sandbox_manager: Any | None = None
    transient_event_callback: Callable[[dict[str, Any]], Any] | None = None
    rich_document_drafts: dict[str, Any] = field(default_factory=dict)
    rich_document_primary_started: bool = False
    rich_document_primary_published: bool = False

    def require_session(self, reason: str) -> Any:
        """Return a live sandbox session, creating it lazily when needed."""

        if self.session is not None:
            return self.session
        if self.sandbox_manager is None:
            raise RuntimeError(f"sandbox session required but no manager is available: {reason}")
        self.session = self.sandbox_manager.ensure(reason)
        return self.session

    def emit_transient(self, event: dict[str, Any]) -> None:
        """Emit non-durable live-preview data to the chat SSE path."""

        if self.transient_event_callback is None:
            return
        self.transient_event_callback(event)
