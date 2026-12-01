"""``general_workflow_v2`` Coordinator (milestone M3).

The Coordinator is the single writer of run state.  Executors never touch
``general_runs``, ``general_run_events`` or ``workflow_trace_json``: they return
a :class:`NodeResult` and push observability records onto a thread-safe journal
that only the Coordinator thread drains and persists.  That is what makes the
frozen "one writer, executors do not share the Coordinator transaction" rule
true in production and not just in a unit test.

It also owns the ready queue, the bounded concurrency, the stable serial order
of external writes, cancellation, the 600 s run budget, per-node ceilings and
the per-node retry policy.

Iteration reuses this very scheduler for its body sub-graph; there is no second
execution system and nesting is rejected by the compiler.
"""

from __future__ import annotations
from app.llm.provider_quota import ProviderQuotaExhausted

import concurrent.futures
import json
import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from copy import copy
from functools import wraps
from typing import Any, Callable

from app.core.database import bounded_run_connection, dumps_json, loads_json, execute, fetch_one, get_conn, utc_now_iso
from app.services.general_workflow_v2_executors import (
    NODE_EXECUTORS,
    ExecutionContext,
    NodeFailure,
    NodeResult,
    RunCancelled,
    RuntimeValue,
    ValueResolver,
    WorkflowReceiptRegistry,
    outputs_summary,
)
from app.services.general_workflow_v2_registry import (
    DEFAULT_OUTPUT_PORT,
    MAX_NODE_EXECUTIONS,
    MAX_RUN_SECONDS,
    SIDE_EFFECT_NONE,
    SIDE_EFFECT_ORDER,
    SIDE_EFFECT_WRITE,
    get_node_spec,
    resolve_side_effect,
)
from app.services.knowledge_source_projection_service import (
    SCOPE_SKILL_KB,
    USAGE_DETERMINISTIC,
    project_receipt_refs_with_usage,
)

logger = logging.getLogger(__name__)

# Bounded fan-out for side-effect-free nodes.  Writes never take part in it.
MAX_PARALLEL_NODES = 4

# How often the Coordinator wakes up to drain the journal and re-check cancel.
_POLL_SECONDS = 0.05

# How often the cancel probe may actually query the database.  Cancellation is
# checked before and after every scheduling round and inside long nodes, but a
# 50-item document read must not turn into 50 round trips.
CANCEL_PROBE_INTERVAL_SECONDS = 1.0

# Per-node ceilings, always additionally capped by the remaining run budget.
# They live here rather than in the frozen registry catalog, which is the
# member-safe node contract and must not grow host scheduling fields.
NODE_TIMEOUT_SECONDS: dict[str, int] = {
    "start_input": 30,
    "document_extract": 120,
    "grounded_structure_extract": 180,
    "knowledge_retrieval": 120,
    "llm": 360,
    "template_transform": 30,
    "list_operator": 30,
    "skill": 300,
    "condition": 30,
    "merge": 30,
    # The body's own nodes are bounded individually; the container gets the
    # whole run budget.
    "iteration": MAX_RUN_SECONDS,
    # Strictly larger than the shared executor's own 30 s network ceiling, so a
    # network timeout is always reported by the executor (which knows whether
    # the write may have landed) rather than by the scheduler.
    "external_action": 60,
    "output": 30,
}

STATUS_PENDING = "pending"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
# The frozen wording for a branch a condition did not select.
STATUS_SKIPPED = "skipped"

# Ceiling for one node's reusable output snapshot inside the persisted trace.
# The trace is also what "修复后从这里继续" reads back, so a node whose value does
# not fit is marked non-reusable instead of being silently truncated into a
# value that looks complete.
MAX_RESUME_OUTPUT_BYTES = 32 * 1024

EDGE_PENDING = "pending"
EDGE_ACTIVE = "active"
EDGE_INACTIVE = "inactive"

EVENT_NODE_STARTED = "workflow_node_started"
EVENT_NODE_FINISHED = "workflow_node_finished"
EVENT_NODE_RETRY = "workflow_node_retry"

_NODE_TYPE_BUSINESS_NAMES = {
    "start_input": "接收输入",
    "document_extract": "读取资料",
    "grounded_structure_extract": "结构化事实抽取",
    "knowledge_retrieval": "检索知识",
    "llm": "生成内容",
    "template_transform": "整理内容",
    "list_operator": "处理列表",
    "skill": "调用能力",
    "condition": "判断条件",
    "merge": "合并结果",
    "iteration": "批量处理",
    "external_action": "执行外部操作",
    "output": "生成结果",
}


def _business_step_name(label: Any, node_type: Any) -> str:
    authored = " ".join(str(label or "").split()).strip()
    normalized_type = str(node_type or "")
    if authored and authored != normalized_type:
        return authored[:120]
    return _NODE_TYPE_BUSINESS_NAMES.get(normalized_type, "工作流步骤")

# Every internal exception is projected onto this stable code; the concrete
# cause is logged host-side only.
CODE_NODE_FAILED = "workflow_node_failed"
CODE_NODE_TIMEOUT = "workflow_node_timeout"
CODE_BUDGET_EXCEEDED = "workflow_run_budget_exceeded"
CODE_EXECUTION_LIMIT = "workflow_execution_limit_exceeded"


class WorkflowV2RunError(ValueError):
    """A terminal run failure carrying a stable code and the partial trace."""

    def __init__(self, code: str, message: str = "", *, trace: Any = None) -> None:
        # The run's persisted ``error_text`` leads with the stable code so the
        # failure stays machine-readable without parsing the prose.
        text = f"{code}: {message}" if message and message != code else code
        super().__init__(text)
        self.code = code
        self.message = text
        self.workflow_trace = trace


@dataclass
class _Graph:
    node_map: dict[str, dict[str, Any]]
    incoming: dict[str, list[dict[str, Any]]]
    outgoing: dict[str, list[dict[str, Any]]]
    order: list[str]


def _build_graph(nodes: Any, edges: Any) -> _Graph:
    node_map = {
        str(node.get("id") or ""): node
        for node in (nodes or [])
        if isinstance(node, dict) and node.get("id")
    }
    incoming: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in node_map}
    outgoing: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in node_map}
    for edge in edges or []:
        if not isinstance(edge, dict):
            continue
        source = str(edge.get("source") or "")
        target = str(edge.get("target") or "")
        if source in node_map and target in node_map:
            outgoing[source].append(edge)
            incoming[target].append(edge)
    # Deterministic order: the compiler already proved the graph is a DAG.
    order: list[str] = []
    degrees = {node_id: len(incoming[node_id]) for node_id in node_map}
    ready = sorted(node_id for node_id, degree in degrees.items() if degree == 0)
    while ready:
        current = ready.pop(0)
        order.append(current)
        for edge in sorted(outgoing[current], key=lambda item: str(item.get("id"))):
            target = str(edge.get("target") or "")
            degrees[target] -= 1
            if degrees[target] == 0:
                ready.append(target)
        ready.sort()
    for node_id in sorted(node_map):
        if node_id not in order:
            order.append(node_id)
    return _Graph(node_map=node_map, incoming=incoming, outgoing=outgoing, order=order)


def _effective_side_effect(node: dict[str, Any], manifest: dict[str, Any]) -> str:
    """The scheduling effect of one concrete node instance.

    ``skill`` is registry-declared as a read, but a child Skill whose exact
    frozen version binds a *write* external operation really does write.  The
    frozen dependency snapshot says so, and that is what decides whether this
    node may be scheduled concurrently.
    """

    node_type = str(node.get("type") or "")
    if node_type == "skill":
        entry = (manifest.get("skills") or {}).get(str(node.get("id") or ""))
        if isinstance(entry, dict) and entry.get("external_write_capable"):
            return SIDE_EFFECT_WRITE
        return resolve_side_effect(node)
    if node_type == "iteration":
        config = node.get("config") if isinstance(node.get("config"), dict) else {}
        body = config.get("body") if isinstance(config.get("body"), dict) else {}
        strongest = SIDE_EFFECT_NONE
        for child in body.get("nodes") or []:
            if not isinstance(child, dict):
                continue
            candidate = _effective_side_effect(child, manifest)
            if SIDE_EFFECT_ORDER.index(candidate) > SIDE_EFFECT_ORDER.index(strongest):
                strongest = candidate
        return strongest
    return resolve_side_effect(node)


@dataclass
class _RunState:
    """Everything the Coordinator owns for one run."""

    conn: Any
    run_id: str
    ctx: ExecutionContext
    progress_callback: Callable[[dict[str, Any]], None] | None
    manifest: dict[str, Any]
    hashes: dict[str, str]
    # Observability records produced anywhere (including worker threads).  Only
    # the Coordinator thread drains and persists them.
    journal: "queue.Queue[dict[str, Any]]" = field(default_factory=queue.Queue)
    trace_nodes: list[dict[str, Any]] = field(default_factory=list)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # Top-level nodes whose result was abandoned (timeout): any journal record
    # that arrives late for them is dropped rather than written.
    abandoned: set[str] = field(default_factory=set)
    execution_owner: Any = None
    executions: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)
    _last_cancel_check: float = 0.0
    _cancelled: bool = False
    # Studio-only: persist each successful top-level node's output values in the
    # checkpointed trace so a later run can reuse them instead of re-executing.
    capture_resume_outputs: bool = False
    batch_check_active: bool = False


# -- cancellation ----------------------------------------------------------
def _cancel_requested(conn: Any, run_id: str) -> bool:
    row = fetch_one(
        conn,
        "SELECT status, cancel_requested_at FROM general_runs WHERE run_id = %s",
        (run_id,),
    )
    if not row:
        return False
    from app.services.general_run_cancel_service import intent_requested
    return (
        str(row.get("status") or "") in {"cancel_requested", "cancelled"}
        or bool(row.get("cancel_requested_at"))
        or bool(intent_requested(conn, run_id))
    )


def _make_cancel_check(state: _RunState) -> Callable[[], None]:
    """A rate-limited cancel probe safe to call from executor threads.

    It never touches the Coordinator's connection: a worker thread borrows its
    own short-lived one.
    """

    def check() -> None:
        with state.lock:
            if state._cancelled:
                raise RunCancelled()
            now = time.monotonic()
            if state._last_cancel_check and now - state._last_cancel_check < CANCEL_PROBE_INTERVAL_SECONDS:
                return
            state._last_cancel_check = now
        try:
            with state.ctx.conn_factory() as probe:
                cancelled = _cancel_requested(probe, state.run_id)
        except Exception:  # noqa: BLE001 - a probe failure must not kill the run
            return
        if cancelled:
            with state.lock:
                state._cancelled = True
            raise RunCancelled()

    return check


def _make_cancel_probe(state: _RunState) -> Callable[[], bool]:
    """Non-raising cancel read for watchdog threads.

    Deliberately separate from :func:`_make_cancel_check`: a watchdog must be
    able to observe cancellation without unwinding the thread it runs on, and
    without competing for the rate limiter the executor path uses.
    """

    def probe() -> bool:
        with state.lock:
            if state._cancelled:
                return True
        try:
            with state.ctx.conn_factory() as conn:
                cancelled = _cancel_requested(conn, state.run_id)
        except Exception:  # noqa: BLE001 - a probe failure must not kill the run
            return False
        if cancelled:
            with state.lock:
                state._cancelled = True
        return bool(cancelled)

    return probe


def _make_budget_check(state: _RunState) -> Callable[[], None]:
    def check() -> None:
        if state.ctx.deadline and time.monotonic() > state.ctx.deadline:
            if getattr(state.ctx, 'encounter_batch_active', False):
                from app.services.batch_check_service import refresh_parent_child_budget
                with state.ctx.conn_factory() as probe:
                    updated = refresh_parent_child_budget(probe, state.run_id)
                if updated['remaining_seconds'] > 0:
                    state.ctx.deadline = time.monotonic() + updated['remaining_seconds']
                    return
            raise NodeFailure(CODE_BUDGET_EXCEEDED, "运行超过批次时间预算" if getattr(state, 'batch_check_active', False)
                              else "运行超过 600 秒预算")

    return check


# -- journal (the single write sequence) -----------------------------------
def _journal_event(state: _RunState, owner: str | None, event: dict[str, Any]) -> None:
    state.journal.put({"kind": "event", "owner": owner, "event": event})


def _journal_node(state: _RunState, owner: str | None, entry: dict[str, Any]) -> None:
    state.journal.put({"kind": "node", "owner": owner, "entry": entry})


def _drain_journal(state: _RunState) -> None:
    """Coordinator-only: write every pending event and checkpoint once."""

    wrote_node = False
    while True:
        try:
            record = state.journal.get_nowait()
        except queue.Empty:
            break
        owner = record.get("owner")
        if owner is not None and owner in state.abandoned:
            # A record from a node whose result was already abandoned must not
            # reopen it.
            continue
        if record["kind"] == "event":
            _write_event(state, record["event"])
        else:
            state.trace_nodes.append(record["entry"])
            wrote_node = True
    if wrote_node:
        _checkpoint(state)


def _write_event(state: _RunState, event: dict[str, Any]) -> None:
    if state.progress_callback is None:
        return
    try:
        state.progress_callback(event)
    except Exception:  # noqa: BLE001 - an event write must not fail the run
        logger.warning("workflow_v2 progress event failed for run %s", state.run_id)


def _checkpoint(state: _RunState) -> None:
    """Persist the node-level trace after every terminal node state."""

    payload = _trace_payload(state)
    try:
        execute(
            state.conn,
            "UPDATE general_runs SET workflow_trace_json = %s WHERE run_id = %s",
            (dumps_json(payload), state.run_id),
        )
        state.conn.commit()
    except Exception:  # ordinary trace checkpoints retain the existing best-effort contract
        if state.batch_check_active:
            raise NodeFailure('workflow_batch_store_failed', '批次运行状态保存失败，已停止派发')
        logger.warning("workflow_v2 checkpoint failed for run %s", state.run_id)


def _trace_payload(state: _RunState) -> dict[str, Any]:
    return {
        "format": "general_workflow_v2",
        "schema_version": 1,
        "execution_definition_hash": state.hashes.get("execution_definition_hash"),
        "dependency_manifest_hash": state.hashes.get("dependency_manifest_hash"),
        "input_schema_hash": state.hashes.get("input_schema_hash"),
        "dependency_snapshot": _dependency_snapshot(state.manifest),
        "nodes": [dict(item) for item in state.trace_nodes],
    }


def _dependency_snapshot(manifest: dict[str, Any]) -> dict[str, Any]:
    """A content-free projection of what the run was frozen against."""

    knowledge = {
        node_id: {
            "doc_ids": list((entry or {}).get("resolved_doc_ids") or []),
            "doc_count": len((entry or {}).get("resolved_doc_ids") or []),
        }
        for node_id, entry in (manifest.get("knowledge_scopes") or {}).items()
    }
    external = {
        node_id: {
            "connection_id": (entry or {}).get("connection_id"),
            "operation_id": (entry or {}).get("operation_id"),
            "effect": (entry or {}).get("effect"),
            "config_revision": (entry or {}).get("config_revision"),
        }
        for node_id, entry in (manifest.get("external_operations") or {}).items()
    }
    skills = {
        node_id: {
            "skill_id": (entry or {}).get("skill_id"),
            "skill_version_id": (entry or {}).get("skill_version_id"),
            "external_write_capable": bool((entry or {}).get("external_write_capable")),
        }
        for node_id, entry in (manifest.get("skills") or {}).items()
    }
    return {
        "skills": skills,
        "knowledge_scopes": knowledge,
        "model_routes": dict(manifest.get("model_routes") or {}),
        "resolved_model_snapshot": dict(manifest.get("resolved_model_snapshot") or {}),
        "external_operations": external,
    }


# -- node execution --------------------------------------------------------
def _execute_node(
    state: _RunState,
    node: dict[str, Any],
    resolver: ValueResolver,
    *,
    owner: str | None,
    iteration_index: int | None,
) -> tuple[NodeResult, int]:
    """Run one node under its declared error policy.  Returns (result, attempts)."""

    node_id = str(node.get("id") or "")
    node_type = str(node.get("type") or "")
    spec = get_node_spec(node_type)
    executor = NODE_EXECUTORS.get(node_type)
    if spec is None or executor is None:
        raise NodeFailure("workflow_node_unsupported", "该步骤类型不受支持")
    policy = node.get("error_policy") if isinstance(node.get("error_policy"), dict) else {}
    attempts = int(policy.get("max_attempts") or 1) if policy.get("mode") == "retry_then_stop" else 1
    retryable = set(spec.retryable_error_codes)

    kwargs: dict[str, Any] = {}
    if node_type == "external_action":
        kwargs["iteration_index"] = iteration_index

    for attempt in range(1, max(1, attempts) + 1):
        state.ctx.check_budget()
        try:
            from app.services.runtime_limits import ACTIVE_WORKFLOW_STEP

            item = getattr(state.ctx, 'user_table_item', None)
            object_key = str(item['item_key']) if isinstance(item, dict) else (
                f'{owner}:{iteration_index}' if iteration_index is not None else 'root')
            token = ACTIVE_WORKFLOW_STEP.set((node_id, object_key))
            try:
                return executor(state.ctx, node, resolver, **kwargs), attempt
            finally:
                ACTIVE_WORKFLOW_STEP.reset(token)
        except NodeFailure as exc:
            # Only the frozen whitelist may be retried.  Validation, ACL,
            # deterministic business rejections, external reads and external
            # writes are never replayed.
            if exc.code in retryable and attempt < attempts:
                _journal_event(state, owner, {
                    "event_type": EVENT_NODE_RETRY,
                    "status": "running",
                    "label": str(node.get("label") or node_type),
                    "payload": {
                        "node_id": node_id,
                        "node_type": node_type,
                        "attempt": attempt,
                        "next_attempt": attempt + 1,
                        "iteration_index": iteration_index,
                        "error_code": exc.code,
                        "display_title": f"正在重试{_business_step_name(node.get('label'), node_type)}",
                        "display_summary": f"准备进行第 {attempt + 1} 次尝试",
                    },
                })
                continue
            exc.attempts = attempt  # type: ignore[attr-defined]
            raise
    raise NodeFailure("workflow_node_unsupported", "该步骤没有执行结果")  # pragma: no cover


def _run_node_slot(
    state: _RunState,
    node: dict[str, Any],
    resolver: ValueResolver,
    *,
    owner: str | None,
    iteration_index: int | None,
) -> dict[str, Any]:
    """Execute one node and produce its trace entry.

    Runs on the Coordinator thread for serial nodes and on a worker thread for
    concurrent ones.  Either way it only *returns* data and appends to the
    journal; it never writes the database.
    """

    node_id = str(node.get("id") or "")
    node_type = str(node.get("type") or "")
    started = time.monotonic()
    _journal_event(state, owner, {
        "event_type": EVENT_NODE_STARTED,
        "status": "running",
        "label": str(node.get("label") or node_type),
        "payload": {
            "node_id": node_id,
            "node_type": node_type,
            "iteration_index": iteration_index,
            "display_title": f"正在执行{_business_step_name(node.get('label'), node_type)}",
            "display_summary": "工作流正在处理这一步",
        },
    })
    with state.lock:
        counter = getattr(state, 'execution_owner', None) or state
        counter.executions += 1
        executions = counter.executions
    if executions > MAX_NODE_EXECUTIONS:
        entry = _failure_entry(
            node,
            iteration_index=iteration_index,
            code=CODE_EXECUTION_LIMIT,
            message=f"本次运行的步骤执行次数超过 {MAX_NODE_EXECUTIONS} 次上限",
            started=started,
            attempts=0,
        )
        from app.services.runtime_limit_visibility import safe_hit as hit
        entry['limit_hits'] = [hit('execution_count_cap', phase='assess',
            limit_key='workflow.max_node_executions', effective_value=MAX_NODE_EXECUTIONS,
            used=executions-1, attempted=1, unit='executions', measurement='actual',
            source='platform_default', owner=dict(node_id=node_id), effect='incomplete')]
        return entry
    try:
        result, attempts = _execute_node(
            state, node, resolver, owner=owner, iteration_index=iteration_index,
        )
    except ProviderQuotaExhausted:
        raise
    except RunCancelled:
        # Cancellation is a run-level terminal state, never a node failure.
        raise
    except NodeFailure as exc:
        entry = _failure_entry(
            node,
            iteration_index=iteration_index,
            code=exc.code,
            message=exc.message,
            started=started,
            attempts=int(getattr(exc, "attempts", 1) or 1),
        )
        record = getattr(exc, "operation_record", None)
        if getattr(exc, 'limit_hits', None):
            entry['limit_hits'] = exc.limit_hits
        if isinstance(record, dict):
            entry["operation_record"] = record
        if exc.code == 'workflow_table_result_invalid':
            entry['rejection_diagnostics'] = getattr(exc, 'rejection_diagnostics', [])
        return entry
    except Exception as exc:  # noqa: BLE001 - internal faults get a stable code
        logger.exception(
            "workflow_v2 node %s (%s) raised an unexpected error in run %s",
            node_id, node_type, state.run_id,
        )
        return _failure_entry(
            node,
            iteration_index=iteration_index,
            code=CODE_NODE_FAILED,
            message=(f"对象步骤 {node_id} 执行失败（{type(exc).__name__}）"
                     if state.ctx.user_table_item is not None else "该步骤执行失败"),
            started=started,
            attempts=1,
        )
    entry: dict[str, Any] = {
        "node_id": node_id,
        "type": node_type,
        "label": str(node.get("label") or ""),
        "status": STATUS_SUCCESS,
        "attempts": attempts,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "iteration_index": iteration_index,
        "active_ports": list(result.active_ports),
        "source_ref_count": len(result.source_refs),
        **{key: value for key, value in (result.trace or {}).items()},
    }
    entry["_result"] = result
    return entry


def _failure_entry(
    node: dict[str, Any],
    *,
    iteration_index: int | None,
    code: str,
    message: str,
    started: float,
    attempts: int,
) -> dict[str, Any]:
    return {
        "node_id": str(node.get("id") or ""),
        "type": str(node.get("type") or ""),
        "label": str(node.get("label") or ""),
        "status": STATUS_FAILED,
        "attempts": attempts,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "iteration_index": iteration_index,
        "error_code": code,
        "error_message": message,
    }


def _finished_event(entry: dict[str, Any]) -> dict[str, Any]:
    status = str(entry.get("status") or "")
    step_name = _business_step_name(entry.get("label"), entry.get("type"))
    if status == STATUS_SKIPPED:
        display_title = f"未执行{step_name}"
        display_summary = "当前条件未进入这一步"
    elif status == STATUS_FAILED:
        display_title = f"{step_name}执行失败"
        display_summary = "这一步未能完成"
    else:
        display_title = f"{step_name}已完成"
        duration_ms = int(entry.get("duration_ms") or 0)
        display_summary = f"耗时 {duration_ms} 毫秒" if duration_ms > 0 else "这一步已处理完成"
    return {
        "event_type": EVENT_NODE_FINISHED,
        "status": status,
        "label": str(entry.get("label") or entry.get("type") or ""),
        "payload": {
            "display_title": display_title,
            "display_summary": display_summary,
            **{
                key: entry.get(key)
                for key in (
                    "node_id", "type", "label", "status", "attempts", "duration_ms",
                    "iteration_index", "matched_case", "child_run_id", "child_run_purpose", "result_completion",
                    "error_code", "effect", "test_mode", "rejection_diagnostics",
                    # Which control ports really opened. The incremental
                    # (`after_seq`) read projects step status from this exactly like
                    # the checkpointed trace does, so a branch that was not taken
                    # stays 未执行 there too.
                    "active_ports", "reused",
                )
                if entry.get(key) is not None
            },
        },
    }


# -- the scheduler ---------------------------------------------------------
def _run_graph(
    state: _RunState,
    graph: _Graph,
    resolver: ValueResolver,
    *,
    owner: str | None = None,
    iteration_index: int | None = None,
    allow_parallel: bool = True,
    seeded: dict[str, dict[str, Any]] | None = None,
    stop_after: str = "",
) -> tuple[dict[str, str], dict[str, Any] | None]:
    """Drive one scope (top-level graph or one iteration body) to completion.

    Returns ``(node_states, failure)``.  ``failure`` is ``None`` when every
    reachable node finished successfully or was legitimately not executed.
    ``owner`` is ``None`` for the top-level scope, which is also the only scope
    that drains the journal.
    """

    is_top_level = owner is None
    node_states: dict[str, str] = {node_id: STATUS_PENDING for node_id in graph.node_map}
    edge_states: dict[str, str] = {
        str(edge.get("id") or ""): EDGE_PENDING
        for edges in graph.outgoing.values()
        for edge in edges
    }
    edge_control_refs: dict[str, frozenset[str]] = {}
    position = {node_id: index for index, node_id in enumerate(graph.order)}

    def ambient_refs(node_id: str) -> frozenset[str]:
        collected: set[str] = set()
        for edge in graph.incoming.get(node_id, []):
            edge_id = str(edge.get("id") or "")
            if edge_states.get(edge_id) == EDGE_ACTIVE:
                collected.update(edge_control_refs.get(edge_id, frozenset()))
        return frozenset(collected)

    def deactivate(node_id: str) -> None:
        for edge in graph.outgoing.get(node_id, []):
            edge_states[str(edge.get("id") or "")] = EDGE_INACTIVE

    def activate(node_id: str, ports: tuple[str, ...], control: frozenset[str]) -> None:
        allowed = set(ports)
        for edge in graph.outgoing.get(node_id, []):
            edge_id = str(edge.get("id") or "")
            port = str(edge.get("source_port") or DEFAULT_OUTPUT_PORT)
            if port in allowed:
                edge_states[edge_id] = EDGE_ACTIVE
                # Control lineage only travels down the port really taken.
                edge_control_refs[edge_id] = control
            else:
                edge_states[edge_id] = EDGE_INACTIVE

    # Seeded nodes are not executed: their values were either typed in by the
    # author as a 模拟上游输入 or reused from the run being continued. They enter
    # the scheduler already terminal, with the control ports the seed declares,
    # so a condition that was seeded still routes down the branch it recorded.
    for node_id, seed in (seeded or {}).items():
        if node_id not in graph.node_map:
            continue
        node_states[node_id] = STATUS_SUCCESS
        values = seed.get("outputs") if isinstance(seed.get("outputs"), dict) else {}
        resolver.outputs[node_id] = {
            str(key): RuntimeValue(value=value) for key, value in values.items()
        }
        ports = tuple(str(item) for item in (seed.get("active_ports") or (DEFAULT_OUTPUT_PORT,)))
        activate(node_id, ports or (DEFAULT_OUTPUT_PORT,), frozenset())
        seeded_entry = {
            "node_id": node_id,
            "type": str(graph.node_map[node_id].get("type") or ""),
            "label": str(graph.node_map[node_id].get("label") or ""),
            "status": STATUS_SUCCESS,
            "iteration_index": iteration_index,
            "active_ports": list(ports or (DEFAULT_OUTPUT_PORT,)),
            # The UI must be able to say "这一步没有重新执行".
            "reused": True,
            "reuse_source": str(seed.get("source") or "reused"),
        }
        _journal_node(state, owner, seeded_entry)
        _journal_event(state, owner, _finished_event(seeded_entry))
    if is_top_level:
        _drain_journal(state)

    while True:
        state.ctx.check_budget()
        ready: list[str] = []
        progressed = False
        for node_id in graph.order:
            if node_states[node_id] != STATUS_PENDING:
                continue
            incoming = graph.incoming.get(node_id, [])
            if not incoming:
                ready.append(node_id)
                continue
            edge_ids = [str(edge.get("id") or "") for edge in incoming]
            if any(edge_states.get(edge_id) == EDGE_PENDING for edge_id in edge_ids):
                continue
            if not any(edge_states.get(edge_id) == EDGE_ACTIVE for edge_id in edge_ids):
                # Every control upstream resolved and none reached this step:
                # the branch was not taken.  That is neither success nor failure.
                node_states[node_id] = STATUS_SKIPPED
                deactivate(node_id)
                skipped_entry = {
                    "node_id": node_id,
                    "type": str(graph.node_map[node_id].get("type") or ""),
                    "label": str(graph.node_map[node_id].get("label") or ""),
                    "status": STATUS_SKIPPED,
                    "iteration_index": iteration_index,
                }
                _journal_node(state, owner, skipped_entry)
                _journal_event(state, owner, _finished_event(skipped_entry))
                progressed = True
                continue
            ready.append(node_id)
        if is_top_level:
            _drain_journal(state)
        if not ready:
            if progressed:
                continue
            break

        writes = [
            node_id for node_id in ready
            if _effective_side_effect(graph.node_map[node_id], state.manifest) == SIDE_EFFECT_WRITE
        ]
        # The fixed batch owns durable dispatch and confirms child termination
        # itself. Never abandon its coordinator in a generic node future.
        controlled_iteration = ('organize_sections' if state.ctx.document_section_definition is not None else
                                'review_objects' if state.ctx.user_table_definition is not None else
                                'check_records')
        if state.batch_check_active and controlled_iteration in ready and controlled_iteration not in writes:
            writes.append(controlled_iteration)
        write_set = set(writes)
        others = [node_id for node_id in ready if node_id not in write_set]
        writes.sort(key=lambda item: (position.get(item, 0), item))
        others.sort(key=lambda item: (position.get(item, 0), item))

        cancelled: RunCancelled | None = None
        failure: dict[str, Any] | None = None

        def project(entry: dict[str, Any]) -> dict[str, Any] | None:
            """Apply one terminal node entry to run state and journal it.

            Returns the entry when it failed, so the caller can stop the wave.
            """

            node_id = str(entry.get("node_id") or "")
            result = entry.pop("_result", None)
            failed: dict[str, Any] | None = None
            if entry.get("status") == STATUS_SUCCESS and isinstance(result, NodeResult):
                ambient = ambient_refs(node_id)
                if ambient and result.inherits_control_refs:
                    result.outputs = _apply_ambient(result.outputs, ambient)
                    entry["source_ref_count"] = len(result.source_refs)
                node_states[node_id] = STATUS_SUCCESS
                resolver.outputs[node_id] = dict(result.outputs)
                with state.lock:
                    state.artifacts.extend(result.artifacts or [])
                    state.warnings.extend(result.warnings or [])
                activate(node_id, result.active_ports, ambient | result.control_refs)
                entry["outputs_summary"] = outputs_summary(result.outputs)
                if state.capture_resume_outputs and owner is None:
                    entry["resume_outputs"] = _resume_snapshot(result.outputs)
            else:
                node_states[node_id] = STATUS_FAILED
                deactivate(node_id)
                failed = entry
            _journal_node(state, owner, entry)
            _journal_event(state, owner, _finished_event(entry))
            return failed

        # External writes (and Skills whose exact frozen version can write) run
        # one at a time on this thread, in a stable topological order.  They are
        # never handed to a discardable future, so a timeout can never leave a
        # write running in the background.  Each one is projected immediately:
        # ``stop`` is the only failure policy, so a failed write must never let
        # the next write in the same ready wave reach the network.
        for node_id in writes:
            state.ctx.check_budget()
            failure = project(
                _run_node_slot(
                    state,
                    graph.node_map[node_id],
                    resolver,
                    owner=owner,
                    iteration_index=iteration_index,
                )
            )
            if is_top_level:
                _drain_journal(state)
            if failure is not None:
                return node_states, failure
        if others:
            batch_entries, cancelled = _run_batch(
                state, graph, others, resolver,
                owner=owner,
                iteration_index=iteration_index,
                allow_parallel=allow_parallel,
            )
            for entry in sorted(
                batch_entries, key=lambda item: position.get(str(item.get("node_id")), 0)
            ):
                projected = project(entry)
                if failure is None:
                    failure = projected
        if is_top_level:
            _drain_journal(state)
        if cancelled is not None:
            # Raised only after the nodes that really finished are in the trace,
            # so a cancelled run still shows what it completed.
            raise cancelled
        if failure is not None:
            # ``stop`` is the only failure policy: no skip-on-failure, no
            # compensation, no partial success.
            return node_states, failure
        if stop_after and node_states.get(stop_after) == STATUS_SUCCESS:
            # 只测试所选步骤: the target produced its result, so nothing further
            # in the graph is part of what the author asked to test.
            return node_states, None
        state.ctx.check_budget()
    return node_states, None


def _resume_snapshot(outputs: dict[str, RuntimeValue]) -> dict[str, Any] | None:
    """A JSON-safe copy of one node's outputs, or ``None`` when it is too big.

    Returning ``None`` is load-bearing: the resume planner treats a node with no
    snapshot as not reusable, so an over-sized value blocks 「从这里继续」 instead
    of silently continuing from a truncated one.
    """

    try:
        payload = {str(key): item.value for key, item in outputs.items()}
        encoded = dumps_json(payload)
    except (TypeError, ValueError):
        return None
    if len(encoded.encode("utf-8")) > MAX_RESUME_OUTPUT_BYTES:
        return None
    return payload


def _apply_ambient(
    outputs: dict[str, RuntimeValue], ambient: frozenset[str]
) -> dict[str, RuntimeValue]:
    """Attach the taken branch's control lineage to this node's outputs.

    This is what makes "knowledge supported the condition, the branch produced a
    fixed business action" still show that knowledge, without the author having
    to map ``matched_case`` into every branch by hand.
    """

    merged: dict[str, RuntimeValue] = {}
    for key, item in outputs.items():
        merged[key] = RuntimeValue(
            value=item.value,
            refs=frozenset(item.refs | ambient),
            element_refs=item.element_refs,
            field_refs=item.field_refs,
        )
    return merged


def _run_batch(
    state: _RunState,
    graph: _Graph,
    node_ids: list[str],
    resolver: ValueResolver,
    *,
    owner: str | None,
    iteration_index: int | None,
    allow_parallel: bool,
) -> tuple[list[dict[str, Any]], RunCancelled | None]:
    """Returns ``(entries, cancelled)``.

    Cancellation is handed back rather than raised so the caller can journal the
    nodes that really finished before the run stops.
    """

    if not allow_parallel:
        # One iteration item runs its own body sequentially; the item-level
        # future already bounds it.
        return [
            _run_node_slot(
                state, graph.node_map[node_id], resolver,
                owner=owner, iteration_index=iteration_index,
            )
            for node_id in node_ids
        ], None

    is_top_level = owner is None
    entries: list[dict[str, Any]] = []
    workers = min(MAX_PARALLEL_NODES, len(node_ids))
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    cancelled: RunCancelled | None = None
    try:
        pending: dict[concurrent.futures.Future, str] = {}
        deadlines: dict[concurrent.futures.Future, float] = {}
        now = time.monotonic()
        for node_id in node_ids:
            future = pool.submit(
                _run_node_slot,
                state,
                graph.node_map[node_id],
                resolver,
                owner=owner if owner is not None else node_id,
                iteration_index=iteration_index,
            )
            pending[future] = node_id
            deadlines[future] = now + _node_timeout(state, str(graph.node_map[node_id].get("type") or ""), node_id)
        while pending:
            if is_top_level:
                _drain_journal(state)
            done, _ = concurrent.futures.wait(
                list(pending), timeout=_POLL_SECONDS,
                return_when=concurrent.futures.FIRST_COMPLETED,
            )
            for future in done:
                node_id = pending.pop(future)
                try:
                    entries.append(future.result())
                except ProviderQuotaExhausted:
                    raise
                except RunCancelled as exc:
                    cancelled = exc
                except Exception:  # noqa: BLE001 - projected onto a stable code
                    logger.exception(
                        "workflow_v2 worker for %s failed in run %s", node_id, state.run_id,
                    )
                    entries.append(_failure_entry(
                        graph.node_map[node_id],
                        iteration_index=iteration_index,
                        code=CODE_NODE_FAILED,
                        message="该步骤执行失败",
                        started=time.monotonic(),
                        attempts=1,
                    ))
            if cancelled is not None:
                break
            now = time.monotonic()
            for future in list(pending):
                pending_node = pending[future]
                # The encounter controller follows the child's persisted
                # whole-record clock. Its node must follow the same parent
                # deadline when object enumeration completes that freeze.
                dynamic_batch = (getattr(state.ctx, 'encounter_batch_active', False)
                    and pending_node == 'check_records'
                    and graph.node_map[pending_node].get('type') == 'iteration')
                deadline = state.ctx.deadline if dynamic_batch else deadlines[future]
                if now <= deadline:
                    continue
                node_id = pending.pop(future)
                future.cancel()
                # The node is abandoned: any journal record it still produces is
                # dropped, and its late result can never reach run state.
                state.abandoned.add(owner if owner is not None else node_id)
                entries.append(_failure_entry(
                    graph.node_map[node_id],
                    iteration_index=iteration_index,
                    code=CODE_NODE_TIMEOUT,
                    message="该步骤超过了允许的执行时间",
                    started=now - _node_timeout(state, str(graph.node_map[node_id].get("type") or "")),
                    attempts=1,
                ))
            try:
                state.ctx.check_budget()
            except RunCancelled as exc:
                cancelled = exc
                break
            except NodeFailure:
                # The run budget expired; stop waiting and let the caller fail.
                for future in list(pending):
                    node_id = pending.pop(future)
                    future.cancel()
                    state.abandoned.add(owner if owner is not None else node_id)
                raise
    finally:
        # Never block on an abandoned worker: shutdown must not wait.
        pool.shutdown(wait=False, cancel_futures=True)
    return entries, cancelled


def _node_timeout(state: _RunState, node_type: str, node_id: str | None = None) -> float:
    remaining = max(1.0, state.ctx.deadline - time.monotonic()) if state.ctx.deadline else MAX_RUN_SECONDS
    item_deadline = getattr(state.ctx, 'table_item_deadline', 0)
    if item_deadline and node_type != 'iteration':
        remaining = min(remaining, max(0.0, item_deadline - time.monotonic()))
    if state.batch_check_active and node_type == 'iteration':
        return remaining
    if getattr(state.ctx, 'user_table_item', None) is not None and node_type == 'skill':
        return remaining
    frozen = getattr(state.ctx, 'skill_runtime_limits', {}).get(node_id)
    if node_type == 'skill' and frozen:
        return min(float(frozen['item_seconds']), remaining)
    return min(float(NODE_TIMEOUT_SECONDS.get(node_type, MAX_RUN_SECONDS)), remaining)


# -- iteration -------------------------------------------------------------
def _make_iteration_runner(state: _RunState) -> Callable[..., NodeResult]:
    def run_body(
        *,
        node: dict[str, Any],
        node_id: str,
        items: list[Any],
        item_refs: list[frozenset[str]],
        parent_resolver: ValueResolver,
    ) -> NodeResult:
        if state.batch_check_active and node_id == 'check_records':
            from app.services.batch_check_service import execute_iteration
            values = execute_iteration(state.ctx, control_conn=state.conn)
            return NodeResult(outputs={
                'items': RuntimeValue(value=values),
                'item_statuses': RuntimeValue(value=[{'index': i, 'status': v['status'],
                    **({'error_code': v['error_code']} if v.get('error_code') else {})}
                    for i, v in enumerate(values)]),
                'count': RuntimeValue(value=len(values)),
            }, trace={'item_count': len(values), 'max_concurrency': 1,
                      'item_statuses': [{'index': i, 'status': v['status']} for i, v in enumerate(values)]})
        config = node.get("config") or {}
        body = config.get("body") if isinstance(config.get("body"), dict) else {}
        graph = _build_graph(body.get("nodes"), body.get("edges"))
        output_ref = body.get("output_ref")
        has_write = any(
            _effective_side_effect(child, state.manifest) == SIDE_EFFECT_WRITE
            for child in graph.node_map.values()
        )
        concurrency = int(config.get("max_concurrency") or 1)
        if has_write:
            # A body that writes runs strictly one item at a time, so the
            # outbound order is the item order and never interleaves.
            concurrency = 1
        concurrency = max(1, min(concurrency, len(items) or 1))

        def run_item(index: int, item_ctx=None) -> tuple[int, Any, frozenset[str], dict[str, Any]]:
            item_state = state
            if item_ctx is not None:
                item_state = copy(state)
                item_state.ctx = item_ctx
                item_state.execution_owner = state.execution_owner or state
                if item_ctx.user_table_item is not None:
                    # One timeout must not abandon every object's journal.
                    item_state.abandoned = set()
            resolver = ValueResolver(
                {},
                iteration_vars={
                    "item": RuntimeValue(value=items[index], refs=item_refs[index]),
                    "index": RuntimeValue(value=index),
                },
                parent=parent_resolver,
            )
            _, failure = _run_graph(
                item_state,
                graph,
                resolver,
                owner=node_id,
                iteration_index=index,
                # Body nodes of one item run sequentially; parallelism across
                # items is what ``max_concurrency`` controls.
                allow_parallel=bool(item_ctx is not None and item_ctx.user_table_item is not None),
            )
            if failure is not None:
                return index, None, frozenset(), failure
            resolved = resolver.resolve(output_ref, field_name="body.output_ref")
            return index, resolved.value, resolved.all_refs(), {}

        if state.ctx.document_section_definition is not None and node_id == 'organize_sections':
            from app.services.user_table_review import execute_items
            values=execute_items(state.ctx,run_item,control_conn=state.conn,
                definition=state.ctx.document_section_definition,iteration_id='organize_sections')
            return NodeResult(outputs={'items':RuntimeValue(values), 'item_statuses':RuntimeValue(
                [{'index':v['item_index'],'status':v['status']} for v in values]), 'count':RuntimeValue(len(values))},
                trace={'item_count':len(values),'max_concurrency':3})
        if state.ctx.user_table_definition is not None and node_id == 'review_objects':
            from app.services.user_table_review import execute_items
            values=execute_items(state.ctx,run_item,control_conn=state.conn)
            return NodeResult(outputs={'items':RuntimeValue(values),'item_statuses':RuntimeValue([{'index':i,'status':v['status']} for i,v in enumerate(values)]),'count':RuntimeValue(len(values))},
                              warnings=['部分对象失败，请重跑失败对象'] if any(v['status']!='success' for v in values) else [],
                              trace={'item_count':len(values),'max_concurrency':concurrency})


        from app.services.workflow_item_dispatch import ItemTask, dispatch_items
        results: list[tuple[int, Any, frozenset[str], dict[str, Any]]] = []
        def check():
            state.ctx.check_budget()
            if state.ctx.cancel_probe and state.ctx.cancel_probe():
                raise RunCancelled()
        def start(index, pool):
            stop = threading.Event()
            item_ctx = copy(state.ctx)
            parent_probe = state.ctx.cancel_probe
            item_ctx.cancel_probe = lambda: stop.is_set() or bool(parent_probe and parent_probe())
            def item_budget():
                state.ctx.check_budget()
                if stop.is_set():
                    raise RunCancelled()
            item_ctx.check_budget = item_budget
            return ItemTask(index, stop, pool.submit(run_item, index, item_ctx))
        def observe(task, stopping=False):
            if not task.future.done():
                return False
            results.append(task.future.result())
            return True
        def cancel(task, timed_out):
            task.data.set()  # child watchdogs receive the same stop signal

        dispatch_items(range(len(items)), concurrency=concurrency, start=start,
                       observe=observe, cancel=cancel, check=check)
        results.sort(key=lambda item: item[0])

        statuses: list[dict[str, Any]] = []
        values: list[Any] = []
        element_refs: list[frozenset[str]] = []
        failed_index: int | None = None
        for index, value, refs, item_failure in results:
            if item_failure:
                statuses.append({
                    "index": index,
                    "status": STATUS_FAILED,
                    "error_code": item_failure.get("error_code"),
                })
                if failed_index is None:
                    failed_index = index
                values.append(None)
                element_refs.append(frozenset())
                continue
            statuses.append({"index": index, "status": STATUS_SUCCESS})
            values.append(value)
            element_refs.append(refs)
        return NodeResult(
            outputs={
                "items": RuntimeValue(
                    value=values,
                    refs=frozenset({ref for group in element_refs for ref in group}),
                    element_refs=tuple(element_refs),
                ),
                "item_statuses": RuntimeValue(value=statuses),
                "count": RuntimeValue(value=len(values)),
            },
            warnings=["部分对象未完成，请按逐项状态查看失败范围"] if failed_index is not None else [],
            trace={
                "item_count": len(items),
                "failed_index": failed_index,
                "max_concurrency": concurrency,
                "item_statuses": statuses[:20],
            },
        )

    return run_body


# -- studio test scope -----------------------------------------------------
def _ancestor_closure(
    graph: _Graph, target: str, *, stop_at: set[str]
) -> set[str]:
    """The minimal set of steps that must run for ``target`` to produce a value.

    The walk stops at any node the author supplied a 模拟上游输入 for (or that a
    resume reuses): that node is included as a seed, but nothing behind it is,
    which is what makes 「只测试所选步骤」 a *minimal* prerequisite closure rather
    than the whole graph with a different stop condition.
    """

    closure: set[str] = set()
    stack = [target]
    while stack:
        current = stack.pop()
        if current in closure or current not in graph.node_map:
            continue
        closure.add(current)
        if current in stop_at and current != target:
            continue
        for edge in graph.incoming.get(current, []):
            stack.append(str(edge.get("source") or ""))
    return closure


def _restrict_graph(definition: dict[str, Any], keep: set[str]) -> tuple[list[Any], list[Any]]:
    nodes = [
        node for node in (definition.get("nodes") or [])
        if isinstance(node, dict) and str(node.get("id") or "") in keep
    ]
    edges = [
        edge for edge in (definition.get("edges") or [])
        if isinstance(edge, dict)
        and str(edge.get("source") or "") in keep
        and str(edge.get("target") or "") in keep
    ]
    return nodes, edges


# -- entry point -----------------------------------------------------------
def _default_conn_factory() -> Any:
    return get_conn()


def _exclusive_batch_execution(run):
    @wraps(run)
    def exclusive(conn, **kwargs):
        from app.services.batch_check_service import fixed_batch_child
        from app.services.workflow_v2_iteration_store import executor_lock
        parent = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (kwargs['parent_run_id'],)) if kwargs.get('run_purpose') == 'studio_eval' else None
        trial_batch = bool(loads_json((parent or {}).get('inputs_json'), {}).get('_batch_check'))
        from app.services.document_section_organize import qualified_definition as document_definition
        if document_definition(kwargs['workflow_definition']):
            with executor_lock(conn, kwargs['parent_run_id']) as acquired:
                if not acquired:
                    raise WorkflowV2RunError('workflow_table_executor_busy', '该批次已有执行者')
                from app.services.general_run_lifecycle_service import run_heartbeat_sync
                with run_heartbeat_sync(kwargs['parent_run_id'], conn_factory=kwargs.get('conn_factory') or _default_conn_factory):
                    return run(conn, **kwargs)
        from app.services.user_table_review import qualified_definition as user_table_definition
        if user_table_definition(kwargs['workflow_definition']):
            # The session lock is released by PostgreSQL when the executor's
            # connection dies, so a free lock proves a stranded table run.
            with executor_lock(conn, kwargs['parent_run_id']) as acquired:
                if not acquired:
                    raise WorkflowV2RunError('workflow_table_executor_busy', '该表格审核已有执行者')
                return run(conn, **kwargs)
        if (((kwargs.get('run_purpose', 'production_review') == 'production_review' and kwargs.get('version_is_published')) or trial_batch)
                and fixed_batch_child(conn, kwargs['workflow_definition']) is not None):
            # Session-scoped: checkpoints may commit, but a second continue
            # cannot take over preparation, iteration or summary generation.
            with executor_lock(conn, kwargs['parent_run_id']) as acquired:
                if not acquired:
                    raise WorkflowV2RunError('workflow_batch_executor_busy', '该批次已有执行者')
                return run(conn, **kwargs)
        return run(conn, **kwargs)
    return exclusive


@_exclusive_batch_execution
def execute_general_workflow_v2(
    conn: Any,
    *,
    parent_skill_id: str,
    workflow_definition: dict[str, Any],
    input_text: str,
    user_id: str,
    is_admin: bool,
    parent_run_id: str,
    safe_mode: bool,
    runtime_file_ids: list[str] | None,
    runtime_files: list[dict[str, Any]] | None = None,
    skill_version_id: str = "",
    version_is_published: bool = False,
    lifecycle_enforcement: str = "allow_non_active",
    run_purpose: str = "production_review",
    workflow_inputs: dict[str, Any] | None = None,
    runtime_options: dict[str, Any] | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
    conn_factory: Callable[[], Any] | None = None,
    evidence_version: dict | None = None,
) -> dict[str, Any]:
    """Run one ``general_workflow_v2`` definition and return the run result.

    ``model_override`` / ``temperature_override`` are deliberately absent: in V2
    the platform picks the model and the node config owns the generation
    parameters, so a per-request parameter can never change what a given
    execution hash means.
    """

    from app.services.external_operation_skill_tools import resolve_external_write_test_mode
    from app.services.general_workflow_v2_service import (
        prepare_workflow_v2_run,
        WorkflowV2Error,
        record_workflow_v2_run_proof,
        require_workflow_v2_enabled,
        resolve_workflow_v2_model,
        resolve_workflow_v2_test_scope,
    )
    from app.services.managed_external_operation_executor import STUDIO_EVAL_RUN_PURPOSE

    require_workflow_v2_enabled()
    from app.services.general_workflow_v2_service import workflow_v2_start_fields
    if any(f['type'] in ('encounter', 'list<encounter>') for f in workflow_v2_start_fields(workflow_definition)):
        if run_purpose != STUDIO_EVAL_RUN_PURPOSE and not version_is_published:
            raise WorkflowV2Error('workflow_encounter_published_wrapper_required',
                                  'formal encounter workflows require a published wrapper')
    from app.services import managed_workflow, workspace_material_binding
    managed = managed_workflow.definition(evidence_version or {}) is not None
    if managed:
        from app.services.general_workflow_v2_service import workflow_v2_hashes

        saved = workspace_material_binding.saved_row(conn, parent_run_id)
        identity = (parent_skill_id, skill_version_id, user_id, run_purpose)
        if not saved or (saved['skill_id'], saved['skill_version_id'], saved['user_id'], saved['run_purpose']) != identity:
            raise WorkflowV2Error('workspace_material_binding_invalid', '试跑材料绑定不可用')
        live = workspace_material_binding.read_binding(conn, saved, user_id=user_id, version=evidence_version)
        definition, _ = managed_workflow.validate_frozen(conn, evidence_version, user_id=user_id)
        manifest, hashes = definition['frozen_dependencies'], workflow_v2_hashes(definition)
        if not live or live[2].get('workflow_hashes') != hashes or not hasattr(live[0], 'workflow_inputs'):
            raise WorkflowV2Error('workspace_material_binding_invalid', '运行材料绑定不可用')
        workflow_inputs = live[0].workflow_inputs(live[1], live[2], live[3])
        if not isinstance(workflow_inputs, dict):
            raise WorkflowV2Error('workspace_material_binding_invalid', '运行材料绑定不可用')
        private_binding = live[2]['private']
    else:
        definition, manifest, hashes = prepare_workflow_v2_run(
            conn,
            parent_skill_id=parent_skill_id,
            workflow_definition=workflow_definition,
            user_id=user_id,
            is_admin=is_admin,
            skill_version_id=skill_version_id,
            version_is_published=version_is_published,
        )
    from app.services.user_table_review import qualified_definition as user_table_definition
    user_table_active = user_table_definition(definition)
    from app.services.document_section_organize import qualified_definition as document_definition
    document_active = document_definition(definition)
    batch_marker = None
    run_seconds = MAX_RUN_SECONDS
    skill_runtime_limits = {}
    limits_parent = fetch_one(conn, 'SELECT skill_version_snapshot_json,options_json,inputs_json FROM general_runs WHERE run_id=%s', (parent_run_id,))
    if loads_json((limits_parent or {}).get('skill_version_snapshot_json'), {}).get('_runtime_limits_enabled'):
        from app.services.runtime_limits import freeze_workflow_limits
        frozen_options = loads_json(limits_parent['options_json'], {}) or {}
        runtime_limits = frozen_options.get('_workflow_runtime_limits')
        if runtime_limits is None:
            inherited=(loads_json(limits_parent['skill_version_snapshot_json'],{}).get('_runtime_limits') or {}).get('workflow')
            from app.services.runtime_limits import RUN_TOKEN_CAP_OPTION, cap_workflow_limits
            # Optional caller cap (hospital batch items); absent, the frozen limits are unchanged.
            runtime_limits=cap_workflow_limits({**(inherited or freeze_workflow_limits(conn,definition,manifest)),
                'started_at':utc_now_iso()}, frozen_options.get(RUN_TOKEN_CAP_OPTION))
            execute(conn, 'UPDATE general_runs SET options_json=%s WHERE run_id=%s',
                (dumps_json({**frozen_options, '_workflow_runtime_limits':runtime_limits}), parent_run_id))
            conn.commit()
        skill_runtime_limits = runtime_limits['skills']
        from app.services.workflow_item_dispatch import remaining_budget
        run_seconds = remaining_budget(runtime_limits['T'],runtime_limits.get('started_at'))

    parent = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (parent_run_id,)) if run_purpose == 'studio_eval' else None
    trial_batch = bool(loads_json((parent or {}).get('inputs_json'), {}).get('_batch_check'))
    if (run_purpose == 'production_review' and version_is_published) or trial_batch:
        from app.services.batch_check_service import freeze_batch_if_eligible, prepare_submitted_batch
        if (loads_json((limits_parent or {}).get('inputs_json'), {}).get('_batch_check') or {}).get('preparation_state'):
            prepare_submitted_batch(conn, parent_run_id)
        batch_marker = freeze_batch_if_eligible(conn, parent_run_id, definition,
            workflow_inputs, user_id=user_id, safe_mode=safe_mode)
        if batch_marker:
            from app.services.batch_check_service import remaining_parent_budget
            run_seconds = remaining_parent_budget(conn, parent_run_id, batch_marker['budget_seconds'])
            conn.commit()
    # Studio test scope. Host-owned in exactly the same way as the external
    # write test mode: a production run always executes the whole graph no
    # matter what a caller puts in its options, and a narrowed Studio run that
    # cannot be honoured exactly is refused rather than widened. The Version
    # identity is passed so 从这里继续 re-derives its reused values from the
    # persisted original Run instead of trusting the request.
    scope_plan = resolve_workflow_v2_test_scope(
        definition,
        runtime_options={} if managed else runtime_options,
        run_purpose=run_purpose,
        conn=conn,
        skill_id=parent_skill_id,
        version_id=skill_version_id,
        user_id=user_id,
        is_admin=is_admin,
    )
    reused_objects = []
    if managed and run_purpose == 'studio_eval' and private_binding.get('execution_scope') == 'partial':
        revision = private_binding.get('revision_plan') or {}
        reused_objects = sorted(revision.get('reuse') or {})
        supports_reuse = getattr(live[0], 'supports_partial_reuse', None)
        if not reused_objects or not supports_reuse or not supports_reuse(
                live[1], definition, prepared_iteration=batch_marker):
            raise WorkflowV2Error('workspace_revision_scope_unavailable', '无法核对需要沿用的结果，请完整试跑')

    if ((user_table_active or document_active)) and scope_plan.test_scope != 'full_workflow':
        raise WorkflowV2Error('workflow_table_full_scope_required', '固定处方流程必须完整运行')
    registry = WorkflowReceiptRegistry(
        request_id=f"workflow_v2:{parent_run_id}",
        run_id=parent_run_id,
        scope=SCOPE_SKILL_KB,
    )
    options = dict(runtime_options or {})
    from app.services.runtime_limits import parent_seconds
    run_seconds = parent_seconds(run_seconds, loads_json((limits_parent or {}).get('skill_version_snapshot_json'), {}))
    ctx = ExecutionContext(
        parent_skill_id=parent_skill_id,
        parent_run_id=parent_run_id,
        user_id=user_id,
        is_admin=is_admin,
        run_purpose=run_purpose,
        safe_mode=safe_mode,
        lifecycle_enforcement=lifecycle_enforcement,
        registry=registry,
        manifest=manifest,
        evidence_version=evidence_version or {},
        runtime_file_ids=[str(item) for item in (runtime_file_ids or [])],
        runtime_files=list(runtime_files or []),
        workflow_inputs=workflow_inputs,
        input_text=input_text,
        runtime_options=options,
        external_write_test_mode=resolve_external_write_test_mode(options, run_purpose=run_purpose),
        conn_factory=lambda: bounded_run_connection(conn_factory or _default_conn_factory),
        document_section_definition=definition if document_active else None,
        workspace_material=live[3] if managed else None,
        workspace_binding=live[2] if managed else None,
        user_table_definition=definition if user_table_active else None,
        encounter_batch_active=bool(batch_marker),
        deadline=time.monotonic() + run_seconds,
    )
    ctx.skill_runtime_limits = skill_runtime_limits
    state = _RunState(
        conn=conn,
        run_id=parent_run_id,
        ctx=ctx,
        progress_callback=progress_callback,
        manifest=manifest,
        hashes=hashes,
        batch_check_active=bool(batch_marker) or (user_table_active or document_active),
    )
    ctx.cancel_check = _make_cancel_check(state)
    ctx.cancel_probe = _make_cancel_probe(state)
    ctx.budget_check = _make_budget_check(state)
    ctx.run_iteration_body = _make_iteration_runner(state)
    if (user_table_active or document_active):
        ctx.table_journal_drain = lambda: _drain_journal(state)
    # One immutable chat target for the whole run: the snapshot recorded in the
    # proof is the target every ``llm`` node actually calls.
    chat_target, model_snapshot = resolve_workflow_v2_model(definition, run_id=parent_run_id)
    if loads_json((limits_parent or {}).get('skill_version_snapshot_json'), {}).get('_runtime_limits_enabled'):
        from app.services.runtime_limits import capacity_limits
        live_options=loads_json(fetch_one(conn,'SELECT options_json FROM general_runs WHERE run_id=%s',(parent_run_id,))['options_json'],{})
        workflow_limits=live_options['_workflow_runtime_limits']
        if 'model_capacity' not in workflow_limits:
            workflow_limits['model_capacity']=capacity_limits(chat_target)
            execute(conn,'UPDATE general_runs SET options_json=%s WHERE run_id=%s',(dumps_json(live_options),parent_run_id))
            conn.commit()
    if loads_json((limits_parent or {}).get('skill_version_snapshot_json'), {}).get('_runtime_limits_enabled') and not ((user_table_active or document_active)):
        from app.services.runtime_limits import freeze_pool, children_cumulative, run_cap_total
        # A fixed record batch already froze one child per record: its pool is
        # their own caps added up, so a heavy record never starves the later ones.
        pool_c = run_cap_total(max(workflow_limits['C'], children_cumulative(conn, parent_run_id))
            if batch_marker else workflow_limits['C'], live_options)
        freeze_pool(conn,parent_run_id,dict(schema_version='runtime-limits/v1',
            **workflow_limits['model_capacity'],T=workflow_limits['T'],C=pool_c))
        conn.commit()
    if user_table_active:
        ctx.llm_invoke_factory = lambda item_ctx: _make_llm_invoke(chat_target,parent_run_id,user_table_ctx=item_ctx)
    ctx.llm_invoke = _make_llm_invoke(chat_target, parent_run_id, workflow_ctx=ctx)

    from app.services.workspace_material_binding import KEY as workspace_binding_key
    trial_material = (loads_json((limits_parent or {}).get('options_json'), {}) or {}).get(workspace_binding_key) or {}
    workspace_scope = (trial_material.get('private') or {}).get('execution_scope') if run_purpose == 'studio_eval' else None
    record_workflow_v2_run_proof(
        conn,
        run_id=parent_run_id,
        manifest=manifest,
        hashes=hashes,
        run_purpose=run_purpose,
        external_write_test_mode=ctx.external_write_test_mode,
        model_snapshot=model_snapshot,
        test_scope=scope_plan.test_scope,
        target_node_id=scope_plan.target_node_id,
        **({'execution_scope': workspace_scope, 'reused': reused_objects} if workspace_scope else {}),
    )

    # A Studio run keeps each node's value in the checkpointed trace so a later
    # "从这里继续" can reuse it; production runs keep the trace content-free.
    state.capture_resume_outputs = run_purpose == STUDIO_EVAL_RUN_PURPOSE

    full_graph = _build_graph(definition.get("nodes"), definition.get("edges"))
    if scope_plan.stop_at_target and scope_plan.target_node_id:
        keep = _ancestor_closure(
            full_graph, scope_plan.target_node_id, stop_at=set(scope_plan.seeded)
        )
        nodes, edges = _restrict_graph(definition, keep)
        graph = _build_graph(nodes, edges)
    else:
        graph = full_graph
    resolver = ValueResolver({})
    try:
        node_states, failure = _run_graph(
            state,
            graph,
            resolver,
            seeded={
                node_id: seed
                for node_id, seed in scope_plan.seeded.items()
                if node_id in graph.node_map
            },
            stop_after=scope_plan.target_node_id if scope_plan.stop_at_target else "",
        )
    except ProviderQuotaExhausted as exc:
        _drain_journal(state)
        exc.workflow_trace = _trace_payload(state)
        raise
    except RunCancelled:
        _drain_journal(state)
        # Cancellation joins the existing cancelled terminal contract: both run
        # entries map a returned ``status='cancelled'`` onto the persisted
        # cancelled state, with the partial trace preserved.
        return {
            "status": "cancelled",
            "output": "",
            "output_object": {},
            "error": "user_stop",
            "artifacts": list(state.artifacts),
            "warnings": list(state.warnings),
            "workflow_trace": _trace_payload(state),
        }
    except NodeFailure as exc:
        _drain_journal(state)
        raise WorkflowV2RunError(exc.code, exc.message, trace=_trace_payload(state)) from exc
    _drain_journal(state)
    if workspace_scope:
        from app.services.runtime_limits import workspace_trial_budget_stopped
        if workspace_trial_budget_stopped(conn, parent_run_id):
            from app.services.workflow_v2_iteration_store import stop_unstarted_for_budget

            unstarted = stop_unstarted_for_budget(conn, parent_run_id)
            return dict(status='failed', output='', output_object={}, error_code='budget_exhausted',
                error=('本次试跑的用量已用完' + (f'，还有 {unstarted} 份没有开始' if unstarted else '')
                       + '。已完成的部分照常保留，可以少选一份再试。'), workflow_trace=_trace_payload(state),
                artifacts=[], warnings=[])
    if failure is not None:
        raise WorkflowV2RunError(
            str(failure.get("error_code") or CODE_NODE_FAILED),
            str(failure.get("error_message") or ""),
            trace=_trace_payload(state),
        )

    if scope_plan.stop_at_target and scope_plan.target_node_id:
        # 只测试所选步骤: the target is the terminal step of this run, and the
        # frozen 输出 step is deliberately not part of it.
        if node_states.get(scope_plan.target_node_id) != STATUS_SUCCESS:
            raise WorkflowV2RunError(
                "workflow_selected_step_not_reached",
                "所选步骤在本次测试中没有产生结果",
                trace=_trace_payload(state),
            )
        target_outputs = resolver.outputs.get(scope_plan.target_node_id) or {}
        result: dict[str, Any] = {
            "status": "success",
            "output": "",
            "output_object": {
                str(key): item.value for key, item in target_outputs.items()
            },
            "error": None,
            "artifacts": list(state.artifacts),
            "warnings": list(state.warnings),
            "workflow_trace": _trace_payload(state),
        }
        grounded_sets = _grounded_fact_sets_from_outputs(graph, resolver)
        if grounded_sets:
            result["grounded_fact_sets"] = grounded_sets
        _checkpoint(state)
        return result

    output_ids = [
        node_id for node_id, node in graph.node_map.items() if node.get("type") == "output"
    ]
    if not output_ids or node_states.get(output_ids[0]) != STATUS_SUCCESS:
        raise WorkflowV2RunError(
            "workflow_output_missing",
            "本次运行没有到达输出步骤",
            trace=_trace_payload(state),
        )
    outputs = resolver.outputs.get(output_ids[0]) or {}

    def _output(key: str, fallback: Any) -> Any:
        item = outputs.get(key)
        return fallback if item is None else item.value

    adopted_item = outputs.get("adopted_source_refs")
    adopted = set(str(item) for item in (_output("adopted_source_refs", []) or []))
    if adopted_item is not None:
        # The taken branch's control lineage lands on the output node's own refs.
        adopted.update(adopted_item.refs)
    grounding = project_receipt_refs_with_usage(registry, sorted(adopted), usage=USAGE_DETERMINISTIC)

    result = {
        "status": "success",
        "output": _output("output_text", ""),
        "output_object": _output("output_object", {}),
        "error": None,
        "artifacts": list(state.artifacts),
        "warnings": list(state.warnings),
        "workflow_trace": _trace_payload(state),
    }
    floors = [entry.get('evidence_floor') for entry in state.trace_nodes]
    floors = [f for f in floors if isinstance(f, dict) and (f.get('findings') or f.get('needs_manual'))]
    if floors:
        from app.services.common_result_exit_service import inherit_floors
        inherit_floors(result, floors)
        result['output_object']['evidence_floor'] = result['trace']['evidence_floor']
    if not (document_active or user_table_active or batch_marker):
        from app.services.workflow_result_completion import workflow_parts, compose
        completion = compose(workflow_parts(result), status=result['status'])
        if completion:
            result['result_completion'] = completion
    if document_active:
        from app.services.document_section_organize import finalize_parent
        finalize_parent(result, result['output_object']['table'])
    if user_table_active:
        result["table_review_active"] = True
        reports = result["output_object"]["reports"]
        result["output_object"]["batch_status"] = "all_succeeded" if all(v["status"] == "success" for v in reports) else "completed_with_failures"
        if 'evidence_floor' not in result.get('trace', {}):
            from app.services.user_table_review import batch_floor
            result['trace'] = {'evidence_floor': batch_floor(reports)}
            result['evidence_floor_active'] = True
    if batch_marker:
        reports = result['output_object']['reports']
        result['batch_check_active'] = True
        result['output_object']['batch_status'] = ('all_succeeded' if all(v['status'] == 'success' for v in reports)
                                                   else 'partially_completed' if any(v.get('error_code') == 'workflow_batch_child_still_running' for v in reports)
                                                   else 'completed_with_failures')
    grounded_sets = _grounded_fact_sets_from_outputs(graph, resolver)
    if grounded_sets:
        result["grounded_fact_sets"] = grounded_sets
    if grounding.get("sources"):
        result["knowledge_grounding"] = grounding
    _checkpoint(state)
    return result


def _grounded_fact_sets_from_outputs(graph: Any, resolver: ValueResolver) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for node_id, node in graph.node_map.items():
        if str(node.get("type") or "") != "grounded_structure_extract":
            continue
        value = (resolver.outputs.get(node_id) or {}).get("object")
        if value is not None and isinstance(value.value, dict):
            results.append(value.value)
    return results


def _make_llm_invoke(target: Any, run_id: str, *, workflow_ctx=None, user_table_ctx=None) -> Callable[..., str]:
    """Bind every ``llm`` node in this run to one already-resolved chat target.

    A run therefore cannot record snapshot A in its proof and then call B.
    """

    def invoke(
        *,
        system_prompt: str,
        user_message: str,
        temperature: Any = None,
        max_tokens: Any = None,
    ) -> str:
        from app.services.general_task_service import _call_llm_raw

        source_context = {
            "source_kind": "general_run",
            "source_id": run_id,
            "general_run_id": run_id,
        }
        if user_table_ctx is not None:
            source_context.update(workflow_item_key=user_table_ctx.user_table_item['item_key'],
                workflow_item_index=user_table_ctx.user_table_item['item_index'],
                workflow_item_attempt=user_table_ctx.user_table_item['attempt'])
        if target is None:
            # Mock / disabled LLM: the existing helper owns that contract.
            text = _call_llm_raw(
                system_prompt,
                user_message,
                temperature=temperature,
                max_tokens=max_tokens,
                source_context=source_context,
            )
            return text
        from app.core.config import get_settings
        from app.llm.output_sanitizer import sanitize_llm_text
        from app.llm.registry_runtime import post_chat_completion_to_target

        execution = user_table_ctx if user_table_ctx is not None else workflow_ctx
        deadline = (user_table_ctx.table_item_deadline if user_table_ctx is not None
                    else workflow_ctx.deadline if workflow_ctx is not None else None)
        data = post_chat_completion_to_target(
            target,
            messages=[{'role': 'system', 'content': system_prompt},
                      {'role': 'user', 'content': user_message}],
            temperature=temperature, max_tokens=max_tokens,
            deadline=deadline, check_wait=execution.check_budget if execution is not None else None,
        )
        text = data["choices"][0]["message"]["content"] or ""
        from app.services.general_workflow_v2_executors import ObservedLlmText
        return ObservedLlmText(sanitize_llm_text(text, strip_think=get_settings().llm_reasoning_split).strip(),
            response=data, requested_output=max_tokens)

    return invoke


__all__ = [
    "MAX_PARALLEL_NODES",
    "NODE_TIMEOUT_SECONDS",
    "WorkflowV2RunError",
    "execute_general_workflow_v2",
]
