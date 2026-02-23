"""Progress event model for streaming workflow status to clients."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Optional, Protocol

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
    "apply_guardrails": "输出质控",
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
    "apply_guardrails",
    "generate_report",
    "finalize",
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

    def to_dict(self) -> dict:
        return {
            "node": self.node,
            "status": self.status,
            "label": self.label or NODE_LABELS.get(self.node, self.node),
            "detail": self.detail,
            "elapsed_s": round(self.elapsed_s, 2),
            "step_index": self.step_index,
            "total_steps": self.total_steps,
        }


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

        callback(ProgressEvent(
            node=node_name,
            status="start",
            label=label,
            step_index=step_index,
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
            ))
            raise

    return wrapped
