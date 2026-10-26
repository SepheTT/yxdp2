from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Callable

from app.services.tool_runtime.task_tools import RuntimeTaskState
from app.services.tool_runtime.capability_decision_state import CapabilityDecisionState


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
    shadow_llm_rounds: int = 0
    shadow_frame_total_tool_calls: int = 0
    shadow_work_tool_calls: int = 0
    shadow_task_ops: int = 0
    shadow_discovery_ops: int = 0
    shadow_child_skill_calls: int = 0
    shadow_unknown_tool_calls: int = 0
    shadow_model_tool_steps_traced: int = 0
    shadow_tool_results_succeeded: int = 0
    shadow_tool_results_failed: int = 0
    shadow_novel_work_results: int = 0
    shadow_repeated_work_results: int = 0
    _last_tc_sig: str | None = None
    _tc_repeat_count: int = 0
    _shadow_work_result_digests: set[str] = field(default_factory=set)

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

    def record_shadow_tool_call(self, budget_class: str) -> None:
        self.shadow_frame_total_tool_calls += 1
        field_name = {
            "work": "shadow_work_tool_calls",
            "task": "shadow_task_ops",
            "discovery": "shadow_discovery_ops",
            "child_skill": "shadow_child_skill_calls",
        }.get(budget_class, "shadow_unknown_tool_calls")
        self.bump(field_name)

    def record_shadow_tool_result(self, budget_class: str, *, ok: bool, preview: str) -> None:
        if ok:
            self.shadow_tool_results_succeeded += 1
        else:
            self.shadow_tool_results_failed += 1
        if budget_class != "work" or not ok:
            return
        digest = hashlib.sha256(preview.encode("utf-8", errors="replace")).hexdigest()
        if digest in self._shadow_work_result_digests:
            self.shadow_repeated_work_results += 1
            return
        self._shadow_work_result_digests.add(digest)
        self.shadow_novel_work_results += 1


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
    kb_read_progress: dict[str, dict[str, Any]] = field(default_factory=dict)
    prewarmed_scan_bundle: dict[str, Any] | None = None
    yibao_runtime_active: bool = False
    host_conn: Any | None = None
    network_tools_enabled: bool = False
    # Resolved managed external operations for this exact skill version, grouped
    # by effect ({"read": [...], "write": [...]}). Populated by the host from
    # version_meta.skill_config_json only; empty for every other runtime, which
    # is what keeps the two external tools out of the default tool set.
    external_operation_bindings: dict[str, list[dict[str, Any]]] = field(
        default_factory=lambda: {"read": [], "write": []}
    )
    # Studio test option for real external writes ("real" | "sample"). Reads are
    # always real. Defaults to "real" so a sample run is always explicit.
    external_write_test_mode: str = "real"
    evidence_ledger: Any | None = None
    linearrag_trace: list[dict[str, Any]] = field(default_factory=list)
    kb_search_audit: list[dict[str, Any]] = field(default_factory=list)
    coverage_events: list[dict[str, Any]] = field(default_factory=list)
    reference_tool_gaps: dict[str, dict[str, Any]] = field(default_factory=dict)
    reference_tool_short_circuits: dict[str, int] = field(default_factory=dict)
    counters: ToolRuntimeCounters = field(default_factory=ToolRuntimeCounters)
    task_state: RuntimeTaskState = field(default_factory=RuntimeTaskState)
    orchestration_state: OrchestrationState = field(default_factory=OrchestrationState)
    capability_decision_state: CapabilityDecisionState = field(default_factory=CapabilityDecisionState)
    sandbox_manager: Any | None = None
    transient_event_callback: Callable[[dict[str, Any]], Any] | None = None
    rich_document_drafts: dict[str, Any] = field(default_factory=dict)
    rich_document_primary_started: bool = False
    rich_document_primary_published: bool = False
    budget_shadow_enabled: bool = False
    budget_shadow_resolution: dict[str, Any] = field(default_factory=dict)
    # Allowlisted Default Agent KB scope summary (mode/doc_count/sample titles/
    # excluded reason counts). None for non-Default-Agent runs. Surfaced in the
    # result trace so the UI can show what KB range was searched.
    default_agent_kb_scope: dict[str, Any] | None = None
    # This run's private HostReceiptRegistry (knowledge_source_projection_service).
    # Set only for the Default Agent chat substrate; None everywhere else, which
    # keeps every other runtime's payload unchanged. Receipts are minted by the
    # host for knowledge it actually served in *this* run, so a ref or title from
    # another run can never resolve here.
    knowledge_receipt_registry: Any | None = None
    # Pi async jobs reserve these authorization budgets in the acceptance
    # transaction.  The shared executor must not spend the same budget twice.
    pre_reserved_tools: set[str] = field(default_factory=set)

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
