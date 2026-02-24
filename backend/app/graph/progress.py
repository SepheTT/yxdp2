"""Progress event model for streaming workflow status to clients."""
from __future__ import annotations

import asyncio
import json
import logging
import time
import threading
from dataclasses import dataclass
from typing import Callable

logger = logging.getLogger(__name__)

# ─── Node name → Chinese label mapping ────────────────────────────────

NODE_LABELS: dict[str, str] = {
    "ingest_case": "读取病历文件",
    "parse_pdf": "解析 PDF 文档",
    "chunk_and_index": "分段索引",
    "extract_patient_facts": "提取患者信息",
    "load_skill_version": "加载 Skill 版本",
    "run_skill_reasoning": "执行 Skill 推理",
    "retrieve_evidence": "检索证据",
    "bind_evidence": "绑定证据",
    "assess_findings": "AI 评估结果",
    "postprocess_findings": "结果后处理",
    "generate_report": "生成报告",
    "finalize": "完成任务",
    # Blocked paths
    "blocked_ingest": "输入校验失败",
    "blocked_skills": "缺少已发布 Skill",
}

# Ordered list of main-path nodes for progress bar (12 nodes total)
MAIN_NODE_ORDER: list[str] = [
    "ingest_case",
    "parse_pdf",
    "chunk_and_index",
    "extract_patient_facts",
    "load_skill_version",
    "run_skill_reasoning",
    "retrieve_evidence",
    "bind_evidence",
    "assess_findings",
    "postprocess_findings",
    "generate_report",
    "finalize",
]

# ─── Phase groups for UI display ──────────────────────────────────────

PHASE_GROUPS: list[dict] = [
    {
        "phase": 1,
        "label": "解析病历文档",
        "nodes": ["ingest_case", "parse_pdf", "chunk_and_index"],
    },
    {
        "phase": 2,
        "label": "提取患者信息",
        "nodes": ["extract_patient_facts", "load_skill_version"],
    },
    {
        "phase": 3,
        "label": "AI 推理与证据检索",
        "nodes": ["run_skill_reasoning", "retrieve_evidence", "bind_evidence", "assess_findings", "postprocess_findings"],
    },
    {
        "phase": 4,
        "label": "生成审方报告",
        "nodes": ["generate_report", "finalize"],
    },
]


@dataclass
class ProgressEvent:
    """A single progress update from the workflow."""

    node: str
    status: str          # "start" | "done" | "error" | "skip"
    label: str = ""
    detail: str = ""
    elapsed_s: float = 0.0
    step_index: int = 0  # 0-based index in MAIN_NODE_ORDER
    total_steps: int = len(MAIN_NODE_ORDER)
    phase: int = 0       # 1-4, computed from PHASE_GROUPS

    def to_dict(self) -> dict:
        return {
            "node": self.node,
            "status": self.status,
            "label": self.label or NODE_LABELS.get(self.node, self.node),
            "detail": self.detail,
            "elapsed_s": round(self.elapsed_s, 2),
            "step_index": self.step_index,
            "total_steps": self.total_steps,
            "phase": self.phase,
        }


def _get_phase(node_name: str) -> int:
    """Return 1-based phase number for a node, or 0 if not found."""
    for group in PHASE_GROUPS:
        if node_name in group["nodes"]:
            return group["phase"]
    return 0


# Callback type: a function that receives a ProgressEvent
ProgressCallback = Callable[[ProgressEvent], None]


def noop_callback(event: ProgressEvent) -> None:
    """Default no-op callback when no progress tracking is needed."""
    pass


def make_node_wrapper(
    node_fn,
    node_name: str,
    callback: ProgressCallback,
    timer: dict,
):
    """Wrap a LangGraph node function to emit start/done progress events."""

    def wrapped(state):
        step_index = MAIN_NODE_ORDER.index(node_name) if node_name in MAIN_NODE_ORDER else -1
        label = NODE_LABELS.get(node_name, node_name)
        phase = _get_phase(node_name)

        callback(ProgressEvent(
            node=node_name,
            status="start",
            label=label,
            step_index=step_index,
            phase=phase,
        ))

        t0 = time.monotonic()
        try:
            result = node_fn(state)
            elapsed = time.monotonic() - t0
            callback(ProgressEvent(
                node=node_name,
                status="done",
                label=label,
                elapsed_s=elapsed,
                step_index=step_index,
                phase=phase,
            ))
            return result
        except Exception as exc:
            elapsed = time.monotonic() - t0
            callback(ProgressEvent(
                node=node_name,
                status="error",
                label=label,
                detail=str(exc)[:200],
                elapsed_s=elapsed,
                step_index=step_index,
                phase=phase,
            ))
            raise

    return wrapped


# ─── In-memory progress store for SSE ────────────────────────────────

_progress_store: dict[str, dict] = {}
_subscribers: dict[str, list[asyncio.Queue]] = {}
_lock = threading.Lock()


def push_event(run_id: str, event: ProgressEvent) -> None:
    """Write a progress event and notify all SSE subscribers."""
    event_dict = event.to_dict()
    with _lock:
        if run_id not in _progress_store:
            _progress_store[run_id] = {
                "events": [],
                "current_node": None,
                "current_phase": 0,
                "done": False,
                "error": None,
            }
        store = _progress_store[run_id]
        store["events"].append(event_dict)
        store["current_node"] = event.node
        store["current_phase"] = event.phase

        if event.status == "error":
            store["error"] = event.detail
        if event.node == "finalize" and event.status == "done":
            store["done"] = True

        queues = list(_subscribers.get(run_id, []))

    # Notify subscribers outside the lock
    for q in queues:
        try:
            q.put_nowait(event_dict)
        except Exception:
            pass


def push_complete(run_id: str, final_status: str = "success") -> None:
    """Push a synthetic 'complete' event to signal workflow end."""
    complete_dict = {
        "type": "complete",
        "status": final_status,
        "node": "__complete__",
    }
    with _lock:
        if run_id in _progress_store:
            _progress_store[run_id]["done"] = True
            _progress_store[run_id]["events"].append(complete_dict)
        queues = list(_subscribers.get(run_id, []))

    for q in queues:
        try:
            q.put_nowait(complete_dict)
        except Exception:
            pass


def push_error(run_id: str, error_msg: str) -> None:
    """Push a synthetic 'error' event when workflow fails."""
    error_dict = {
        "type": "error",
        "status": "error",
        "node": "__error__",
        "detail": error_msg[:500],
    }
    with _lock:
        if run_id in _progress_store:
            _progress_store[run_id]["done"] = True
            _progress_store[run_id]["error"] = error_msg[:500]
            _progress_store[run_id]["events"].append(error_dict)
        queues = list(_subscribers.get(run_id, []))

    for q in queues:
        try:
            q.put_nowait(error_dict)
        except Exception:
            pass


def get_progress(run_id: str) -> dict | None:
    """Get current progress snapshot for a run."""
    with _lock:
        return _progress_store.get(run_id)


async def subscribe(run_id: str):
    """Async generator that yields new progress events for SSE streaming."""
    queue: asyncio.Queue = asyncio.Queue()

    # Replay existing events and register subscriber
    with _lock:
        store = _progress_store.get(run_id)
        if store:
            for event in store["events"]:
                queue.put_nowait(event)
        if not _subscribers.get(run_id):
            _subscribers[run_id] = []
        _subscribers[run_id].append(queue)

    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=30.0)
            except asyncio.TimeoutError:
                # Send keepalive
                yield {"type": "keepalive"}
                continue

            yield event

            # Stop on complete or error terminal events
            if event.get("type") in ("complete", "error"):
                break
    finally:
        with _lock:
            subs = _subscribers.get(run_id, [])
            if queue in subs:
                subs.remove(queue)


def cleanup(run_id: str) -> None:
    """Remove progress data for a completed run."""
    with _lock:
        _progress_store.pop(run_id, None)
        _subscribers.pop(run_id, None)
