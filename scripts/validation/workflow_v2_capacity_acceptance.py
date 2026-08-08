#!/usr/bin/env python3
"""Frozen 9.5 capacity acceptance for ``general_workflow_v2``.

Test-only. Two measurements, both on this machine, neither touching an LLM, the
network or the database:

1. **Exact 20 nodes / 40 edges.** A legal graph at both frozen ceilings at once,
   normalized + validated + hashed repeatedly; reports p95 against the 500 ms
   budget. The shape is 1 start fanning out to 14 template steps, three
   ``wait_all`` merges taking 8 / 7 / 7 of them (templates feed more than one
   merge — that overlap is what makes 40 edges reachable at 20 nodes), a final
   ``wait_all`` merge over those three, and one output.

2. **Exactly 500 fake-executor node calls.** The frozen per-run execution budget
   is 500 including top-level steps, so no single legal run can make 500 body
   calls; the acceptance asks for 500 scheduling calls, not one run. This drives
   two real coordinator runs (450 + 50) inside one timed window and checks
   ordering, terminal uniqueness and event-sequence integrity per run.

Run:

    FEATURE_GENERAL_WORKFLOW_V2=true PYTHONPATH=backend \\
      python3 scripts/validation/workflow_v2_capacity_acceptance.py
"""

from __future__ import annotations

import json
import statistics
import threading
import time
from typing import Any
from unittest.mock import MagicMock

REPETITIONS = 60
GRAPH_BUDGET_MS = 500
SCHEDULING_TARGET = 500
SCHEDULING_BUDGET_S = 5.0


def ref(node_id: str, output_key: str, path: list[Any] | None = None) -> dict[str, Any]:
    return {"scope": "node", "node_id": node_id, "output_key": output_key, "path": path or []}


def node(node_id: str, node_type: str, label: str, config: dict[str, Any], index: int) -> dict[str, Any]:
    return {
        "id": node_id, "type": node_type, "node_version": 1, "label": label,
        "position": {"x": 120 + (index % 5) * 320, "y": 120 + (index // 5) * 200},
        "config": config, "error_policy": {"mode": "stop", "max_attempts": 1},
    }


# -- 1. exact 20 nodes / 40 edges ------------------------------------------


def exact_cap_definition() -> dict[str, Any]:
    nodes = [node("start_1", "start_input", "开始",
                  {"fields": [{"key": "q", "label": "问题", "type": "text", "required": True, "description": ""}]}, 0)]
    edges = []
    templates = [f"t_{i}" for i in range(1, 15)]
    for i, tid in enumerate(templates, start=1):
        nodes.append(node(tid, "template_transform", f"处理{i}",
                          {"template": "第%d步：{{v}}" % i, "inputs": {"v": ref("start_1", "q")}}, i))
        edges.append({"id": f"e_fan_{i}", "source": "start_1", "source_port": "default",
                      "target": tid, "target_port": "control"})

    # 8 / 7 / 7 = 22 merge in-edges over 14 templates: the overlap is deliberate.
    groups = [templates[0:8], templates[6:13], templates[7:14]]
    merge_ids = []
    for gi, group in enumerate(groups, start=1):
        mid = f"merge_{gi}"
        merge_ids.append(mid)
        nodes.append(node(mid, "merge", f"汇总{gi}",
                          {"mode": "wait_all",
                           "inputs": [{"key": f"k{gi}_{j}", "value_ref": ref(tid, "text")}
                                      for j, tid in enumerate(group, start=1)]}, 14 + gi))
        for tid in group:
            edges.append({"id": f"e_m{gi}_{tid}", "source": tid, "source_port": "default",
                          "target": mid, "target_port": "control"})

    nodes.append(node("merge_final", "merge", "总汇总",
                      {"mode": "wait_all",
                       "inputs": [{"key": f"m{i}", "value_ref": ref(mid, "values", [f"k{i}_1"])}
                                  for i, mid in enumerate(merge_ids, start=1)]}, 18))
    for mid in merge_ids:
        edges.append({"id": f"e_final_{mid}", "source": mid, "source_port": "default",
                      "target": "merge_final", "target_port": "control"})

    nodes.append(node("out_20", "output", "输出",
                      {"fields": [{"key": "answer", "label": "回答", "primary": True, "nullable": False,
                                   "value_ref": ref("merge_final", "values", ["m1"])}]}, 19))
    edges.append({"id": "e_out", "source": "merge_final", "source_port": "default",
                  "target": "out_20", "target_port": "control"})
    return {"format": "general_workflow_v2", "schema_version": 1, "frozen_dependencies": None,
            "nodes": nodes, "edges": edges}


def measure_graph() -> dict[str, Any]:
    from app.services.general_workflow_v2_registry import MAX_TOP_LEVEL_EDGES, MAX_TOP_LEVEL_NODES
    from app.services.general_workflow_v2_service import (
        normalize_workflow_v2_definition, validate_general_workflow_v2_definition, workflow_v2_hashes,
    )

    definition = exact_cap_definition()
    samples: list[float] = []
    status, issues = None, []
    for _ in range(REPETITIONS):
        started = time.perf_counter()
        normalized = normalize_workflow_v2_definition(definition)
        status, issues, _resolved = validate_general_workflow_v2_definition(workflow_definition=normalized)
        workflow_v2_hashes(normalized)
        samples.append((time.perf_counter() - started) * 1000.0)
    samples.sort()
    p95 = samples[int(len(samples) * 0.95) - 1]
    return {
        "node_cap": MAX_TOP_LEVEL_NODES, "edge_cap": MAX_TOP_LEVEL_EDGES,
        "nodes": len(definition["nodes"]), "edges": len(definition["edges"]),
        "validation": status, "issues": [f"{i.code}:{i.message}" for i in issues][:5],
        "repetitions": len(samples),
        "p50_ms": round(samples[len(samples) // 2], 3), "p95_ms": round(p95, 3),
        "max_ms": round(samples[-1], 3), "mean_ms": round(statistics.mean(samples), 3),
        "budget_ms": GRAPH_BUDGET_MS,
        "pass": status == "pass"
                and len(definition["nodes"]) == MAX_TOP_LEVEL_NODES
                and len(definition["edges"]) == MAX_TOP_LEVEL_EDGES
                and p95 <= GRAPH_BUDGET_MS,
    }


# -- 2. exactly 500 fake-executor node calls -------------------------------


def scheduling_definition(items: int, body: int) -> dict[str, Any]:
    body_nodes, body_edges = [], []
    for i in range(1, body + 1):
        body_nodes.append({
            "id": f"b_{i}", "type": "template_transform", "node_version": 1, "label": f"体{i}",
            "position": {"x": 100 * i, "y": 100}, "error_policy": {"mode": "stop", "max_attempts": 1},
            "config": {"template": "第%d：{{v}}" % i,
                       "inputs": {"v": ({"scope": "iteration", "output_key": "item", "path": []}
                                        if i == 1 else ref(f"b_{i-1}", "text"))}},
        })
        if i > 1:
            body_edges.append({"id": f"be_{i}", "source": f"b_{i-1}", "source_port": "default",
                               "target": f"b_{i}", "target_port": "control"})
    return {
        "format": "general_workflow_v2", "schema_version": 1, "frozen_dependencies": None,
        "nodes": [
            node("start_1", "start_input", "开始",
                 {"fields": [{"key": "items", "label": "条目", "type": "list<file>",
                              "required": False, "description": ""}]}, 0),
            node("loop_2", "iteration", "逐项处理",
                 {"items_ref": ref("start_1", "items"), "max_concurrency": 4,
                  "body": {"nodes": body_nodes, "edges": body_edges,
                           "output_ref": ref(f"b_{body}", "text")}}, 1),
            node("out_3", "output", "输出",
                 {"fields": [{"key": "answer", "label": "回答", "primary": True, "nullable": False,
                              "value_ref": ref("loop_2", "items")}]}, 2),
        ],
        "edges": [
            {"id": "e1", "source": "start_1", "source_port": "default", "target": "loop_2", "target_port": "control"},
            {"id": "e2", "source": "loop_2", "source_port": "default", "target": "out_3", "target_port": "control"},
        ],
    }


def measure_scheduling() -> dict[str, Any]:
    from app.services import general_workflow_v2_executors as executors
    from app.services import general_workflow_v2_runtime as runtime
    from app.services.general_workflow_v2_executors import NodeResult, RuntimeValue

    calls: list[str] = []
    lock = threading.Lock()
    plan = [(50, 9), (10, 5)]  # 450 + 50 = 500 body calls, each run inside its own budget

    def fake_start(items: int):
        def _run(ctx, node_, resolver, **_kw):
            return NodeResult(outputs={"items": RuntimeValue(value=[f"item-{i}" for i in range(items)])},
                              trace={"field_keys": ["items"], "provided_field_keys": ["items"]})
        return _run

    def fake_template(ctx, node_, resolver, **_kw):
        with lock:
            calls.append(str(node_.get("id")))
        return NodeResult(outputs={"text": RuntimeValue(value=f"ok:{node_.get('id')}")}, trace={"variable_keys": []})

    def fake_output(ctx, node_, resolver, **_kw):
        return NodeResult(outputs={}, trace={"primary_key": "answer"})

    original = dict(executors.NODE_EXECUTORS)
    runs: list[dict[str, Any]] = []
    started = time.perf_counter()
    try:
        for run_index, (items, body) in enumerate(plan, start=1):
            executors.NODE_EXECUTORS.update({"start_input": fake_start(items),
                                             "template_transform": fake_template,
                                             "output": fake_output})
            runtime.NODE_EXECUTORS.update(executors.NODE_EXECUTORS)
            before = len(calls)
            events: list[dict[str, Any]] = []
            result = runtime.execute_general_workflow_v2(
                MagicMock(),
                parent_skill_id="m6-capacity",
                workflow_definition=scheduling_definition(items, body),
                input_text="", user_id="default", is_admin=True,
                parent_run_id=f"m6-capacity-run-{run_index}", safe_mode=False,
                runtime_file_ids=[], workflow_inputs={},
                progress_callback=lambda event: events.append(dict(event)),
                conn_factory=lambda: MagicMock(),
            )
            trace = result.get("workflow_trace") or {}
            entries = trace.get("nodes") or []
            terminal_keys = [f"{e.get('node_id')}#{e.get('iteration_index')}" for e in entries]
            finished = [e for e in events if e.get("event_type") == "workflow_node_finished"]
            finished_keys = [f"{(e.get('payload') or {}).get('node_id')}#"
                             f"{(e.get('payload') or {}).get('iteration_index')}" for e in finished]
            body_terminals = [e for e in entries if e.get("node_id") == f"b_{body}"
                              and e.get("iteration_index") is not None]
            order = [e.get("iteration_index") for e in body_terminals]
            payload_max = max((len(json.dumps(e.get("payload") or {}, ensure_ascii=False)) for e in events), default=0)
            runs.append({
                "run": run_index, "items": items, "body_nodes": body,
                "status": result.get("status"),
                "executor_calls": len(calls) - before,
                "terminal_entries": len(entries),
                "duplicate_terminal_keys": len(terminal_keys) - len(set(terminal_keys)),
                "duplicate_finished_events": len(finished_keys) - len(set(finished_keys)),
                "event_count": len(events),
                "order_preserved": order == list(range(items)),
                "trace_bytes": len(json.dumps(trace, ensure_ascii=False)),
                "max_event_payload_bytes": payload_max,
            })
    finally:
        executors.NODE_EXECUTORS.clear()
        executors.NODE_EXECUTORS.update(original)
        runtime.NODE_EXECUTORS.clear()
        runtime.NODE_EXECUTORS.update(original)
    elapsed = time.perf_counter() - started

    total = sum(item["executor_calls"] for item in runs)
    return {
        "target_calls": SCHEDULING_TARGET, "total_executor_calls": total,
        "runs": runs, "elapsed_s": round(elapsed, 3), "budget_s": SCHEDULING_BUDGET_S,
        "trace_limit_bytes": 1024 * 1024, "event_payload_limit_bytes": 32 * 1024,
        "pass": total == SCHEDULING_TARGET and elapsed <= SCHEDULING_BUDGET_S
                and all(item["status"] == "success" and item["order_preserved"]
                        and item["duplicate_terminal_keys"] == 0
                        and item["duplicate_finished_events"] == 0
                        and item["trace_bytes"] <= 1024 * 1024
                        and item["max_event_payload_bytes"] <= 32 * 1024 for item in runs),
    }


def main() -> int:
    report = {"graph_20_nodes_40_edges": measure_graph(), "scheduling_500_calls": measure_scheduling()}
    report["pass"] = report["graph_20_nodes_40_edges"]["pass"] and report["scheduling_500_calls"]["pass"]
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
