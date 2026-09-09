#!/usr/bin/env python3
"""Isolated native Default Agent bounded-reading E-controlled probe.

The provider, embeddings, documents, databases, and ports are disposable and
local. This validates technical reachability and publication boundaries only;
it performs no external model request and is not a reading-quality evaluation.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import signal
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
from urllib.request import urlopen
import uuid
import zipfile

import default_agent_controlled_excerpt_e_probe as native
import default_agent_controlled_excerpt_e_real as real
import qfo_e_controlled_probe as fixture


REPO = Path(__file__).resolve().parents[1]
BACKEND_PATH = str(REPO / "backend")
if BACKEND_PATH not in sys.path:
    # The shared virtualenv is editable-installed from the main checkout.
    # Pin this probe's in-process ingest/readiness imports to the experiment
    # tree just as the spawned backend/worker processes are pinned by PYTHONPATH.
    sys.path.insert(0, BACKEND_PATH)
from app.services.document_source_limited_explanation_service import (
    project_isolated_review_model_request,
)
from app.services.agent_controlled_excerpt_contract_service import (
    CONTRACT_VERSION as CURRENT_CONTRACT_VERSION,
    controlled_contract_policy,
)
CURRENT_TOOL_CONTRACT_VERSION = controlled_contract_policy(
    CURRENT_CONTRACT_VERSION
)["tool_contract_version"]
PORTS = {
    "postgres": 55645, "redis": 56689, "qdrant_http": 56643,
    "qdrant_grpc": 56644, "provider": 58691, "backend": 58690,
    "node": 58692, "frontend": 58693,
}
TARGET = "蓝色档案袋在二层北侧柜台领取。"
WEATHER = "值班室仅负责登记临时活动的天气变化，不办理物品领取。"
MULTI_A = "第一步：在一层联络窗口登记物品特征。"
MULTI_B = "第二步：持登记凭证到三层服务台完成领取。"
NODE_INTERRUPTION_QUESTION = "Node中断验证：请逐字引用资料中目标物品的领取位置。"
PYTHON_INTERRUPTION_QUESTION = "Python中断验证：请逐字引用资料中目标物品的领取位置。"
NO_TOOL_TERMINAL_QUESTION = "无工具终结验证：模型只输出未核验草稿且不调用工具，由 Host 验证一次收尾提醒和明确不完整终态。"
NO_TOOL_QUERY_STOP_QUESTION = "无工具首次恢复验证：请引用资料中的夜间门卫电话；资料没有就停止。"
NO_TOOL_QUERY_SELECT_QUESTION = "请逐字引用“蓝色档案袋在二层北侧柜台领取”。（首次恢复验证）"
HOST_REMINDER_READING_QUESTION = "Host提醒同turn验证：我丢了东西，该去哪里处理？请只引用资料原文。"
HOST_REMINDER_QUERY_QUESTION = "Host提醒Query后验证：请逐字引用蓝色档案袋的领取位置。"
HOST_REMINDER_REVIEW_QUESTION = "Host提醒审核前验证：请做受限资料解释，蓝色档案袋应在哪里领取？"
PDF_TARGET = "PDF archive token is ORANGE-41."
DOCX_TARGET = "Word archive token is VIOLET-73."


def _is_host_recovery_prompt(value: Any) -> bool:
    return str(value or "").startswith("[HOST_PROTOCOL_FINALIZATION_V")


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )


def _visible_tool_results(payload: dict[str, Any]) -> list[dict[str, Any]]:
    output = []
    for message in payload.get("messages") or []:
        if not isinstance(message, dict) or message.get("role") != "tool":
            continue
        try:
            value = json.loads(str(message.get("content") or "{}"))
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            output.append(value)
    return output


def _used_tool_args(payload: dict[str, Any]) -> list[dict[str, Any]]:
    output = []
    for message in payload.get("messages") or []:
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        for call in message.get("tool_calls") or []:
            try:
                args = json.loads(str(((call or {}).get("function") or {}).get("arguments") or "{}"))
            except json.JSONDecodeError:
                continue
            if isinstance(args, dict):
                output.append(args)
    return output


def _decision(payload: dict[str, Any]) -> dict[str, Any]:
    messages = [item for item in payload.get("messages") or [] if isinstance(item, dict)]
    isolated = None
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        try:
            parsed = json.loads(str(message.get("content") or "{}"))
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            isolated = parsed
            break
    if isolated is not None:
        if (
            isinstance(isolated, dict)
            and isolated.get("schema_version")
            in {
                "document-source-limited-explanation-review-context/v1",
                "document-source-limited-explanation-review-context/v2",
            }
        ):
            candidate = isolated.get("candidate") or {}
            contract = isolated.get("review_contract") or {}
            isolated_question = str(isolated.get("question") or "")
            candidate_text = "\n".join(
                str(item.get("text") or "")
                for item in candidate.get("segments") or []
                if isinstance(item, dict)
            )
            supported = (
                "不支持解释" not in isolated_question
                and "一层南侧柜台" not in candidate_text
            )
            return {
                "action": "review",
                "candidate_hash": candidate.get("candidate_hash"),
                "evidence_hash": contract.get("evidence_hash"),
                "support_assessment": "complete" if supported else "unsupported",
                "task_completeness": "complete" if supported else "not_answered",
                "applicability_boundary": "within_source_scope" if supported else "unknown",
                "segment_reviews": [
                    {
                        "segment_id": str(item.get("segment_id") or ""),
                        "verdict": "supported" if supported else "unsupported",
                        "evidence_refs": list(item.get("evidence_unit_refs") or []) if supported else [],
                    }
                    for item in candidate.get("segments") or []
                    if isinstance(item, dict)
                ],
            }
    user_message_indexes = [
        index
        for index, item in enumerate(messages)
        if item.get("role") == "user"
        and not str(item.get("content") or "").lstrip().startswith("{")
        and not _is_host_recovery_prompt(item.get("content"))
    ]
    user_turns = [str(messages[index].get("content") or "") for index in user_message_indexes]
    question = user_turns[-1] if user_turns else ""
    prior_questions = "\n".join(user_turns[:-1])
    # Prior tool results remain conversational context but are not evidence for
    # this turn.  The controlled Host requires a fresh Query; the deterministic
    # provider mirrors that contract instead of treating prior refs as read now.
    current_messages = (
        messages[user_message_indexes[-1] + 1 :]
        if user_message_indexes
        else messages
    )
    current_payload = {**payload, "messages": current_messages}
    results = _visible_tool_results(current_payload)
    args_history = _used_tool_args(current_payload)
    if not results:
        return {"action": "query"}
    last = results[-1]
    units = [
        unit for result in results for unit in result.get("units") or []
        if isinstance(unit, dict) and unit.get("unit_ref")
    ]
    read_refs = []
    for result in results:
        for item in result.get("read_refs") or []:
            if isinstance(item, dict) and item.get("read_ref"):
                read_refs.append(str(item["read_ref"]))
        for field in ("browse_cursor", "next_cursor"):
            item = result.get(field)
            if isinstance(item, dict) and (item.get("read_ref") or item.get("cursor_ref")):
                read_refs.append(str(item.get("read_ref") or item.get("cursor_ref")))
    exact_refs = [
        str(match.get("read_ref") or match.get("open_ref") or "")
        for result in results for match in result.get("matches") or []
        if isinstance(match, dict) and (match.get("read_ref") or match.get("open_ref"))
    ]
    used_refs = {
        str(item.get("read_ref") or item.get("cursor_ref") or "")
        for item in args_history if item.get("action") in {"read", "open"}
    }
    cursor = next((value for value in reversed(read_refs) if value not in used_refs), "")
    exact_ref = next((value for value in exact_refs if value not in used_refs), "")
    def read_action(value: str) -> dict[str, Any]:
        return {"action": "read", "read_ref": value}
    phase = str(last.get("phase") or "")
    wants_explanation = "资料解释" in question or (
        "资料解释" in prior_questions
        and _is_host_recovery_prompt(question)
    ) or (
        any(phrase in question for phrase in ("简单一点", "只保留地点"))
        and "蓝色档案袋" in prior_questions
    )
    if wants_explanation:
        if phase == "review_rejected":
            if "修订链验证" in question:
                match = next(
                    (unit for unit in units if TARGET in str(unit.get("text") or "")),
                    None,
                )
                if match:
                    return {
                        "action": "revise",
                        "explanation_segments": [{
                            "text": "资料说明蓝色档案袋的领取地点是二层北侧柜台。",
                            "evidence_refs": [match["unit_ref"]],
                        }],
                    }
            return {"action": "stop"}
        if phase == "explain":
            candidate = last.get("candidate") or {}
            segment_ids = [
                str(item.get("segment_id") or "")
                for item in candidate.get("segments") or []
                if isinstance(item, dict)
            ]
            refs_by_segment = {
                str(item.get("segment_id") or ""): list(item.get("evidence_unit_refs") or [])
                for item in candidate.get("segments") or []
                if isinstance(item, dict)
            }
            supported = "不支持解释" not in question
            return {
                "action": "review",
                "candidate_hash": candidate.get("candidate_hash"),
                "coverage": "complete" if supported else "unsupported",
                "segment_reviews": [
                    {
                        "segment_id": segment_id,
                        "verdict": "supported" if supported else "unsupported",
                        "evidence_refs": refs_by_segment[segment_id] if supported else [],
                    }
                    for segment_id in segment_ids
                ],
            }
        explanation_targets = (
            [MULTI_A, MULTI_B]
            if "两个步骤" in question
            else [TARGET]
        )
        matches = [
            next((unit for unit in units if target in str(unit.get("text") or "")), None)
            for target in explanation_targets
        ]
        if all(matches):
            deliberately_wrong = (
                "修订链验证" in question or "错误候选拒绝验证" in question
            )
            return {
                "action": "explain",
                "explanation_segments": [
                    {
                        "text": (
                            f"资料中的第{index + 1}步是：{target}"
                            if len(explanation_targets) > 1
                            else (
                                "资料说明蓝色档案袋的领取地点是一层南侧柜台。"
                                if deliberately_wrong
                                else "资料说明蓝色档案袋的领取地点是二层北侧柜台。"
                            )
                        ),
                        "evidence_refs": [matches[index]["unit_ref"]],
                    }
                    for index, target in enumerate(explanation_targets)
                ],
            }
        if phase == "query":
            return {"action": "find", "literal_keyword": "蓝色档案袋"}
        if phase == "find" and exact_ref:
            return read_action(exact_ref)
        return read_action(cursor) if cursor else {"action": "stop"}
    host_reminder_present = any(
        item.get("role") == "user"
        and _is_host_recovery_prompt(item.get("content"))
        for item in messages
    )
    if HOST_REMINDER_READING_QUESTION in question or HOST_REMINDER_READING_QUESTION in prior_questions:
        match = next((unit for unit in units if TARGET in str(unit.get("text") or "")), None)
        if match and host_reminder_present:
            return {"action": "select", "select_refs": [match["unit_ref"]]}
        if match:
            return {"action": "select", "select_refs": [match["unit_ref"]]}
        if phase == "query":
            return {"action": "find", "literal_keyword": "完全不存在的字面短语"}
        return read_action(cursor) if cursor else {"action": "stop"}
    if HOST_REMINDER_QUERY_QUESTION in question or HOST_REMINDER_QUERY_QUESTION in prior_questions:
        match = next((unit for unit in units if TARGET in str(unit.get("text") or "")), None)
        if match:
            return {"action": "select", "select_refs": [match["unit_ref"]]}
        if phase == "query":
            return {"action": "find", "literal_keyword": "蓝色档案袋"}
        if phase == "find" and exact_ref:
            return read_action(exact_ref)
        return read_action(cursor) if cursor else {"action": "stop"}
    if "中断验证" in question:
        match = next((unit for unit in units if TARGET in str(unit.get("text") or "")), None)
        if match:
            return {"action": "select", "select_refs": [match["unit_ref"]]}
        return read_action(cursor) if cursor else {"action": "stop"}
    if "蓝色档案袋" in question:
        match = next((unit for unit in units if TARGET in str(unit.get("text") or "")), None)
        return {"action": "select", "select_refs": [match["unit_ref"]]} if match else {"action": "stop"}
    if "PDF" in question:
        match = next((unit for unit in units if PDF_TARGET in str(unit.get("text") or "")), None)
        return {"action": "select", "select_refs": [match["unit_ref"]]} if match else (read_action(cursor) if cursor else {"action": "stop"})
    if "Word" in question:
        match = next((unit for unit in units if DOCX_TARGET in str(unit.get("text") or "")), None)
        return {"action": "select", "select_refs": [match["unit_ref"]]} if match else (read_action(cursor) if cursor else {"action": "stop"})
    if "丢了东西" in question:
        match = next((unit for unit in units if TARGET in str(unit.get("text") or "")), None)
        if match:
            return {"action": "select", "select_refs": [match["unit_ref"]]}
        if phase == "query":
            return {"action": "find", "literal_keyword": "完全不存在的字面短语"}
        return read_action(cursor) if cursor else {"action": "stop"}
    if "临时活动遇雨" in question:
        target_text = WEATHER if "去哪里登记" in question else TARGET
        match = next((unit for unit in units if target_text in str(unit.get("text") or "")), None)
        if match:
            return {"action": "select", "select_refs": [match["unit_ref"]]}
        if phase == "query":
            return {"action": "find", "literal_keyword": "值班室"}
        if phase == "find" and exact_ref:
            return read_action(exact_ref)
        return read_action(cursor) if cursor else {"action": "stop"}
    if "领取物品" in question and "临时活动遇雨" in prior_questions:
        match = next((unit for unit in units if TARGET in str(unit.get("text") or "")), None)
        if match:
            return {"action": "select", "select_refs": [match["unit_ref"]]}
        return read_action(cursor) if cursor else {"action": "stop"}
    if "两个步骤" in question:
        first = next((unit for unit in units if MULTI_A in str(unit.get("text") or "")), None)
        second = next((unit for unit in units if MULTI_B in str(unit.get("text") or "")), None)
        if first and second:
            return {"action": "select", "select_refs": [first["unit_ref"], second["unit_ref"]]}
        return read_action(cursor) if cursor else {"action": "stop"}
    if "第二个步骤" in question and "办结" in prior_questions:
        match = next((unit for unit in units if MULTI_B in str(unit.get("text") or "")), None)
        return {"action": "select", "select_refs": [match["unit_ref"]]} if match else (read_action(cursor) if cursor else {"action": "stop"})
    if "第一步" in question and "第二个步骤" in prior_questions:
        match = next((unit for unit in units if MULTI_A in str(unit.get("text") or "")), None)
        return {"action": "select", "select_refs": [match["unit_ref"]]} if match else (read_action(cursor) if cursor else {"action": "stop"})
    if "地点" in question and "领取物品" in prior_questions:
        match = next((unit for unit in units if TARGET in str(unit.get("text") or "")), None)
        return {"action": "select", "select_refs": [match["unit_ref"]]} if match else (read_action(cursor) if cursor else {"action": "stop"})
    if "夜间班车" in question:
        if phase == "query":
            return {"action": "find", "literal_keyword": "夜间班车"}
        return read_action(cursor) if cursor else {"action": "stop"}
    if NO_TOOL_QUERY_STOP_QUESTION in question:
        return {"action": "stop"}
    if "预算边界验证" in question:
        return read_action(cursor) if cursor else {"action": "stop"}
    return {"action": "stop"}


def _serve_provider(port: int, evidence_dir: Path) -> None:
    counter = 0
    lock = threading.Lock()
    review_no_tool_runs: set[str] = set()
    initial_no_tool_cases: set[str] = set()
    request_dir = evidence_dir / "requests"
    request_dir.mkdir(parents=True, exist_ok=True)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps({"status": "ok", "data": [{"id": "bounded-controlled-local"}]}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            nonlocal counter
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            payload = json.loads(raw.decode("utf-8"))
            with lock:
                counter += 1
                index = counter
            _write(request_dir / f"request-{index:03d}.json", payload)
            if self.path.endswith("/embeddings"):
                values = payload.get("input")
                values = values if isinstance(values, list) else [values]
                response = {
                    "object": "list", "model": "bounded-controlled-embedding",
                    "data": [{"object": "embedding", "index": i, "embedding": [1.0, 0.0] + [0.0] * 30} for i, _ in enumerate(values)],
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                }
                body = json.dumps(response).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
                return
            if not self.path.endswith("/chat/completions"):
                self.send_error(404); return
            tool_names = {
                str(((item or {}).get("function") or {}).get("name") or "")
                for item in payload.get("tools") or [] if isinstance(item, dict)
            }
            if "document_source_quote" not in tool_names:
                response = {
                    "id": f"title-{index}", "object": "chat.completion", "created": int(time.time()),
                    "model": "bounded-controlled-local", "choices": [{"index": 0, "message": {"role": "assistant", "content": "隔离测试会话"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                }
                body = json.dumps(response, ensure_ascii=False).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
                return
            question = next(
                (str(item.get("content") or "") for item in reversed(payload.get("messages") or [])
                 if isinstance(item, dict) and item.get("role") == "user"),
                "",
            )
            results = _visible_tool_results(payload)
            if "Node中断验证" in question and results and str(results[-1].get("phase") or "") == "query":
                waiting = evidence_dir / "gate-node-open-action-waiting"
                release = evidence_dir / "gate-node-open-action-release"
                waiting.write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")
                deadline = time.monotonic() + 60
                while not release.exists() and time.monotonic() < deadline:
                    time.sleep(.01)
            if "Python中断验证" in question and results and str(results[-1].get("phase") or "") == "read":
                waiting = evidence_dir / "gate-python-next-open-waiting"
                release = evidence_dir / "gate-python-next-open-release"
                if not release.exists():
                    waiting.write_text(datetime.now(timezone.utc).isoformat(), encoding="utf-8")
                    deadline = time.monotonic() + 60
                    while not release.exists() and time.monotonic() < deadline:
                        time.sleep(.01)
            decision = _decision(payload)
            has_host_reminder = any(
                _is_host_recovery_prompt(item.get("content"))
                for item in payload.get("messages") or []
                if isinstance(item, dict)
            )
            has_reminder_reading_question = any(
                any(value in str(item.get("content") or "") for value in (
                    HOST_REMINDER_READING_QUESTION,
                    HOST_REMINDER_QUERY_QUESTION,
                    HOST_REMINDER_REVIEW_QUESTION,
                ))
                for item in payload.get("messages") or []
                if isinstance(item, dict)
            )
            reminder_target_is_visible = TARGET in json.dumps(
                _visible_tool_results(payload), ensure_ascii=False
            )
            visible_results = _visible_tool_results(payload)
            latest_phase = str((visible_results[-1] if visible_results else {}).get("phase") or "")
            query_reminder_ready = HOST_REMINDER_QUERY_QUESTION in question and latest_phase == "query"
            read_reminder_ready = HOST_REMINDER_READING_QUESTION in question and reminder_target_is_visible
            run_id = str(payload.get("run_id") or "")
            review_reminder_ready = (
                HOST_REMINDER_REVIEW_QUESTION in question
                and "document-source-limited-explanation-review-context/" in question
                and run_id not in review_no_tool_runs
            )
            no_tool_terminal_present = any(
                NO_TOOL_TERMINAL_QUESTION in str(item.get("content") or "")
                for item in payload.get("messages") or []
                if isinstance(item, dict)
            )
            initial_no_tool_present = any(
                marker in str(item.get("content") or "")
                for marker in (NO_TOOL_QUERY_STOP_QUESTION, NO_TOOL_QUERY_SELECT_QUESTION)
                for item in payload.get("messages") or []
                if isinstance(item, dict)
            )
            initial_no_tool_case = next(
                (
                    marker for marker in (NO_TOOL_QUERY_STOP_QUESTION, NO_TOOL_QUERY_SELECT_QUESTION)
                    if any(
                        marker in str(item.get("content") or "")
                        for item in payload.get("messages") or []
                        if isinstance(item, dict)
                    )
                ),
                "",
            )
            if (
                no_tool_terminal_present
                or (
                    initial_no_tool_present
                    and initial_no_tool_case not in initial_no_tool_cases
                    and not has_host_reminder
                    and not visible_results
                )
                or (
                    has_reminder_reading_question
                    and (query_reminder_ready or read_reminder_ready or review_reminder_ready)
                    and not has_host_reminder
                )
            ):
                if initial_no_tool_present:
                    initial_no_tool_cases.add(initial_no_tool_case)
                if review_reminder_ready:
                    review_no_tool_runs.add(run_id)
                chunks = [
                    {"id": f"bounded-{index}", "object": "chat.completion.chunk", "created": int(time.time()), "model": "bounded-controlled-local", "choices": [{"index": 0, "delta": {"role": "assistant", "content": "未经核验的受控模型草稿不得发布。"}, "finish_reason": None}]},
                    {"id": f"bounded-{index}", "object": "chat.completion.chunk", "created": int(time.time()), "model": "bounded-controlled-local", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 11, "completion_tokens": 8, "total_tokens": 19}},
                ]
                body = b"".join(b"data: " + json.dumps(item, ensure_ascii=False).encode() + b"\n\n" for item in chunks) + b"data: [DONE]\n\n"
                self.send_response(200); self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
                return
            chunks = [
                {"id": f"bounded-{index}", "object": "chat.completion.chunk", "created": int(time.time()), "model": "bounded-controlled-local", "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [{"index": 0, "id": f"call-{index}", "type": "function", "function": {"name": "document_source_quote", "arguments": json.dumps(decision, ensure_ascii=False, separators=(",", ":"))}}]}, "finish_reason": None}]},
                {"id": f"bounded-{index}", "object": "chat.completion.chunk", "created": int(time.time()), "model": "bounded-controlled-local", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14}},
            ]
            body = b"".join(b"data: " + json.dumps(item, ensure_ascii=False).encode() + b"\n\n" for item in chunks) + b"data: [DONE]\n\n"
            self.send_response(200); self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def _source_text() -> str:
    paragraphs = [
        "开放日安排在周三下午，访客应从东门进入。",
        WEATHER,
        MULTI_A,
    ]
    paragraphs.extend(f"普通导航段落 {index}：用于保持资料的自然顺序。" for index in range(4, 12))
    paragraphs.append(MULTI_B)
    paragraphs.extend(f"后续说明段落 {index}：没有额外处置含义。" for index in range(13, 18))
    paragraphs.append(TARGET)
    paragraphs.append("闭馆后所有柜台停止服务，次日按原时段恢复。")
    return "\n\n".join(paragraphs) + "\n"


def _budget_source_text() -> str:
    return "\n\n".join(
        f"独立预算资料段落 {index}：这是保持正式投影顺序的普通说明。"
        for index in range(1, 65)
    ) + "\n"


def _write_pdf(path: Path, paragraphs: list[str]) -> None:
    import fitz

    document = fitz.open()
    for page_index, paragraph in enumerate(paragraphs, 1):
        page = document.new_page()
        page.insert_textbox(
            fitz.Rect(48, 48, 548, 790),
            f"Page {page_index}\n{paragraph}",
            fontsize=11,
        )
    document.save(path)
    document.close()


def _write_docx(path: Path, paragraphs: list[str]) -> None:
    namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(
        f'<w:p><w:r><w:t xml:space="preserve">{value}</w:t></w:r></w:p>'
        for value in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{namespace}"><w:body>{body}</w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)


def _session_and_turn(
    evidence_dir: Path,
    ingest: dict[str, Any],
    run_tag: str,
    label: str,
    question: str,
    *,
    controlled_output_mode: str,
) -> dict[str, Any]:
    status, raw = native._http("POST", f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions", {"title": f"Bounded {label}"})
    if status != 200:
        raise RuntimeError(f"session_create_failed:{label}:{status}")
    session_id = str(json.loads(raw)["session_id"])
    status, raw = _enroll_with_readiness_wait(session_id=session_id, file_id=str(ingest["file_id"]))
    if status != 200:
        raise RuntimeError(f"enrollment_failed:{label}:{status}:{raw[:400]!r}")
    _write(evidence_dir / "api" / f"{label}-enrollment.json", {"status": status, "body": json.loads(raw)})
    result = real._send_turn(
        evidence_dir,
        session_id=session_id,
        label=label,
        content=question,
        run_tag=run_tag,
        controlled_output_mode=controlled_output_mode,
    )
    return {"label": label, "session_id": session_id, "question": question, "result": result, "checks": real._safety_checks(result, ingest)}


def _run_persisted_browser_probe(
    frontend_root: Path,
    evidence_dir: Path,
    *,
    label: str,
    session_id: str,
    message_id: str,
    expected_text: str,
    publication_mode: str = "",
) -> dict[str, Any]:
    command = [
        "node",
        str(frontend_root / "scripts" / "controlled-excerpt-browser-load-probe.cjs"),
        "--base-url",
        f"http://127.0.0.1:{PORTS['frontend']}",
        "--session-id",
        session_id,
        "--message-id",
        message_id,
        "--label",
        label,
        "--evidence-dir",
        str(evidence_dir),
        "--expected-text",
        expected_text,
    ]
    if publication_mode:
        command.extend(["--publication-mode", publication_mode])
    completed = subprocess.run(
        command,
        cwd=frontend_root,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=240,
    )
    (evidence_dir / "logs" / f"frontend-{label}.log").write_text(
        completed.stdout, encoding="utf-8"
    )
    if completed.returncode:
        raise RuntimeError(
            f"frontend_load_probe_failed:{label}:{completed.stdout[-1200:]}"
        )
    return json.loads(
        [line for line in completed.stdout.splitlines() if line.strip()][-1]
    )


def _create_bound_session(evidence_dir: Path, ingest: dict[str, Any], label: str) -> str:
    status, raw = native._http(
        "POST", f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions",
        {"title": f"Bounded {label}"},
    )
    if status != 200:
        raise RuntimeError(f"session_create_failed:{label}:{status}")
    session_id = str(json.loads(raw)["session_id"])
    status, raw = _enroll_with_readiness_wait(session_id=session_id, file_id=str(ingest["file_id"]))
    if status != 200:
        raise RuntimeError(f"enrollment_failed:{label}:{status}:{raw[:400]!r}")
    _write(evidence_dir / "api" / f"{label}-enrollment.json", {"status": status, "body": json.loads(raw)})
    return session_id


def _create_scope_session(
    evidence_dir: Path,
    *,
    label: str,
    scope_kind: str,
    file_ids: list[str] | None = None,
    model_name: str = "bounded-controlled-local",
) -> str:
    status, raw = native._http(
        "POST",
        f"http://127.0.0.1:{PORTS['backend']}/api/v1/library/controlled-evidence-chat-session",
        {
            "scope_kind": scope_kind,
            "file_ids": list(file_ids or []),
            "collection_ids": [],
            "model_name": model_name,
        },
    )
    parsed = json.loads(raw or b"{}")
    body = parsed.get("data") if isinstance(parsed, dict) else None
    body = body if isinstance(body, dict) else parsed
    session_id = str((body or {}).get("session_id") or "")
    _write(
        evidence_dir / "api" / f"{label}-scope-enrollment.json",
        {"status": status, "body": parsed},
    )
    if status != 200 or not session_id:
        raise RuntimeError(f"scope_session_create_failed:{label}:{status}:{raw[:400]!r}")
    return session_id


def _enroll_with_readiness_wait(*, session_id: str, file_id: str) -> tuple[int, bytes]:
    deadline = time.monotonic() + 15
    status, raw = 0, b""
    while time.monotonic() < deadline:
        status, raw = native._http(
            "POST",
            f"http://127.0.0.1:{PORTS['backend']}/internal/agent-runtime/v1/default-agent/controlled-excerpt-enrollments",
            {"chat_session_id": session_id, "actor_user_id": "default", "file_id": file_id},
            service_token=native.PYTHON_TOKEN,
        )
        if status != 503:
            return status, raw
        time.sleep(.25)
    return status, raw


def _source_qa_diagnostic(*, file_id: str) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row
    from app.services.library_document_chat_service import (
        _active_chunk_counts,
        _load_source_rows,
        build_library_document_source_qa_summaries,
    )

    with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
        rows = _load_source_rows(conn, [file_id])
        return {
            "summary": dict(build_library_document_source_qa_summaries(
                conn, [file_id], user_id="default", is_admin=True,
            ).get(file_id) or {}),
            "source_rows": rows,
            "chunk_counts": {"|".join(key): value for key, value in _active_chunk_counts(conn, rows).items()},
        }


def _turn_thread(
    evidence_dir: Path,
    *,
    session_id: str,
    run_tag: str,
    label: str,
    question: str,
    controlled_output_mode: str,
) -> tuple[threading.Thread, dict[str, Any]]:
    outcome: dict[str, Any] = {}

    def run() -> None:
        try:
            outcome["result"] = real._send_turn(
                evidence_dir, session_id=session_id, label=label, content=question, run_tag=run_tag,
                controlled_output_mode=controlled_output_mode,
            )
        except Exception as exc:  # preserved as interruption evidence
            outcome["error"] = {"type": type(exc).__name__, "message": str(exc)}

    thread = threading.Thread(target=run, name=f"bounded-{label}", daemon=True)
    thread.start()
    return thread, outcome


def _wait_path(path: Path, *, timeout: float = 60) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(.01)
    raise RuntimeError(f"gate_timeout:{path.name}")


def _runtime_snapshot(*, client_message_id: str, schema: str) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT turn_id,runtime_run_id,state,error_code,created_at,terminal_at
                     FROM chat_agent_turns WHERE client_message_id=%s""",
                (client_message_id,),
            )
            turn = dict(cur.fetchone() or {})
            run_id = str(turn.get("runtime_run_id") or "")
            cur.execute(
                """SELECT binding.run_id,binding.attempt_id,binding.state,binding.started_at,
                          binding.start_owner_id,binding.start_lease_expires_at,
                          host.state AS host_state,host.current_round,host.state_version,
                          host.capability_state_json,host.runtime_counters_json
                     FROM agent_run_bindings binding
                     LEFT JOIN agent_host_runs host ON host.runtime_run_id=binding.run_id
                    WHERE binding.run_id=%s""",
                (run_id,),
            )
            binding = dict(cur.fetchone() or {})
            cur.execute(
                """SELECT invocation.invocation_id,invocation.attempt_id,invocation.args_json,
                          invocation.replay_policy,job.state AS job_state,job.lease_owner_id,
                          receipt.receipt_id,receipt.status AS receipt_status,
                          receipt.result_json,receipt.created_at AS receipt_created_at
                     FROM domain_tool_invocations invocation
                     JOIN domain_tool_jobs job ON job.invocation_id=invocation.invocation_id
                     LEFT JOIN domain_tool_receipts receipt ON receipt.invocation_id=invocation.invocation_id
                    WHERE invocation.run_id=%s
                    ORDER BY invocation.created_at,invocation.tool_batch_index""",
                (run_id,),
            )
            invocations = [dict(row) for row in cur.fetchall()]
            cur.execute(
                """SELECT round,response_json,created_at FROM agent_host_rounds
                    WHERE runtime_run_id=%s ORDER BY round""",
                (run_id,),
            )
            rounds = [dict(row) for row in cur.fetchall()]
            cur.execute(
                """SELECT receipt_id,attempt_id,final_text,final_text_hash,
                          artifact_projection_json,evidence_refs,created_at
                     FROM assistant_finalization_receipts WHERE run_id=%s""",
                (run_id,),
            )
            finalizer = dict(cur.fetchone() or {})
            cur.execute(
                """SELECT message_id,content,artifact_json,runtime_ref_id,created_at
                     FROM chat_messages WHERE runtime_ref_id=%s""",
                (f"run:{run_id}:final",),
            )
            message = dict(cur.fetchone() or {})
            operation = {}
            if run_id:
                cur.execute(
                    f'SELECT operation_id,run_id,attempt_id,engine_state,terminal_outcome,snapshot,updated_seq '
                    f'FROM "{schema}".agent_operation_index WHERE run_id=%s',
                    (run_id,),
                )
                operation = dict(cur.fetchone() or {})
    return {
        "turn": turn, "binding": binding, "operation": operation,
        "invocations": invocations, "host_rounds": rounds,
        "finalizer": finalizer, "message": message,
    }


def _history_snapshot(*, session_id: str) -> dict[str, Any]:
    status, raw = native._http(
        "GET", f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions/{session_id}", timeout=20,
    )
    try:
        body: Any = json.loads(raw)
    except Exception:
        body = raw.decode("utf-8", errors="replace")
    return {"status": status, "body": body}


def _delivered_refs(snapshot: dict[str, Any]) -> list[str]:
    delivered: list[str] = []
    for row in snapshot.get("invocations") or []:
        result = row.get("result_json") or {}
        state = result.get("reading_state") or result.get("reading_trace") or {}
        for ref in state.get("delivered_unit_refs") or state.get("read_unit_refs") or []:
            value = str(ref or "")
            if value and value not in delivered:
                delivered.append(value)
    return delivered


def _wait_snapshot(
    *, client_message_id: str, schema: str, predicate: Any, timeout: float = 90,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    latest: dict[str, Any] = {}
    while time.monotonic() < deadline:
        latest = _runtime_snapshot(client_message_id=client_message_id, schema=schema)
        if predicate(latest):
            return latest
        time.sleep(.01)
    raise RuntimeError(f"runtime_snapshot_timeout:{client_message_id}:{json.dumps(latest, default=str)[:1000]}")


def _case_checks(item: dict[str, Any]) -> dict[str, Any]:
    chain = item["result"].get("chain") or {}
    invocations = chain.get("tool_invocations") or []
    actions = [str((row.get("args_json") or {}).get("action") or "") for row in invocations]
    publication = real._publication(chain)
    if not publication:
        publication = ((chain.get("finalizer") or {}).get("artifact_projection_json") or {}).get("controlled_excerpt_publication") or {}
    query_result = (invocations[0].get("result_json") or {}) if invocations else {}
    query_visible = json.dumps({key: query_result.get(key) for key in ("units", "navigation_contexts")}, ensure_ascii=False)
    requests = []
    run_id = str((chain.get("turn") or {}).get("runtime_run_id") or "")
    capture = Path(os.environ["AGENT_MODEL_EVALUATION_CAPTURE_DIR"])
    for path in sorted(capture.glob("*.json")):
        value = json.loads(path.read_text(encoding="utf-8"))
        if str((value.get("request") or {}).get("run_id") or "") == run_id:
            requests.append(value)
    request_text = json.dumps(requests, ensure_ascii=False)
    review_request_parity: list[dict[str, Any]] = []
    for row in invocations:
        reviewer_context = (row.get("result_json") or {}).get("reviewer_context")
        if not isinstance(reviewer_context, dict):
            continue
        projected = project_isolated_review_model_request(reviewer_context)
        context_hash = str(reviewer_context.get("review_context_hash") or "")
        actual_candidates = [
            value.get("request") or {}
            for value in requests
            if context_hash
            and context_hash
            in json.dumps(
                (value.get("request") or {}).get("messages") or [],
                ensure_ascii=False,
            )
        ]
        actual = next(
            (
                value for value in actual_candidates
                if (value.get("messages") or [{}])[0].get("content")
                == projected["messages"][0]["content"]
            ),
            actual_candidates[0] if actual_candidates else {},
        )
        compared_fields = {
            key: actual.get(key) == projected.get(key)
            for key in (
                "messages",
                "tools",
                "temperature",
                "max_tokens",
                "parallel_tool_calls",
            )
        }
        review_request_parity.append(
            {
                "review_context_hash": context_hash,
                "request_captured": bool(actual),
                "compared_fields": compared_fields,
                "all_fields_exact": bool(actual) and all(compared_fields.values()),
                "actual_max_tokens": actual.get("max_tokens"),
                "projected_max_tokens": projected.get("max_tokens"),
            }
        )
    host_rounds = chain.get("host_rounds") if isinstance(chain.get("host_rounds"), list) else []
    terminal_input_comparisons: list[dict[str, Any]] = []
    for index, row in enumerate(invocations[:-1]):
        result = row.get("result_json") or {}
        state = result.get("_host_state") or {}
        terminal_budget = state.get("terminal_input_budget") or {}
        if not terminal_budget or index + 1 >= len(host_rounds):
            continue
        predicted = int(terminal_budget.get("next_terminal_input_bytes") or 0)
        actual = int(
            ((host_rounds[index + 1].get("response_json") or {}).get("input_bytes")) or 0
        )
        terminal_input_comparisons.append(
            {
                "after_action": actions[index],
                "from_round": index + 1,
                "predicted_next_input_bytes": predicted,
                "actual_next_host_input_bytes": actual,
                "delta_bytes": actual - predicted,
                "control": str(result.get("control") or ""),
            }
        )
    terminal_result = (invocations[-1].get("result_json") or {}) if invocations else {}
    publication_result = terminal_result.get("publication_result") or {}
    protocol_completion = ((chain.get("finalizer") or {}).get("artifact_projection_json") or {}).get("controlled_protocol_completion") or {}
    return {
        "actions": actions,
        "tool_contracts": [str((row.get("result_json") or {}).get("contract_version") or "") for row in invocations],
        "publication_status": publication.get("status"),
        "excerpt_texts": [str(row.get("text") or "") for row in publication.get("excerpts") or []],
        "query_visible_contains_target": TARGET in query_visible,
        "target_reached_later_model_input": TARGET in request_text,
        "multi_a_reached_later_model_input": MULTI_A in request_text,
        "multi_b_reached_later_model_input": MULTI_B in request_text,
        "model_request_count": len(requests),
        "parallel_tool_calls_disabled": bool(requests)
        and all(
            (request.get("request") or {}).get("parallel_tool_calls") is False
            for request in requests
        ),
        "review_request_parity": review_request_parity,
        "review_request_exact": bool(review_request_parity)
        and all(row["all_fields_exact"] for row in review_request_parity),
        "host_input_bytes": [
            int((row.get("response_json") or {}).get("input_bytes") or 0)
            for row in host_rounds
        ],
        "host_cumulative_input_bytes": [
            int((row.get("response_json") or {}).get("cumulative_input_bytes") or 0)
            for row in host_rounds
        ],
        "terminal_input_comparisons": terminal_input_comparisons,
        "terminal_input_predictions_exact": bool(terminal_input_comparisons)
        and all(row["delta_bytes"] == 0 for row in terminal_input_comparisons),
        "terminal_input_upper_bounds_safe": bool(terminal_input_comparisons)
        and all(
            row["predicted_next_input_bytes"] > 0
            and row["actual_next_host_input_bytes"] <= row["predicted_next_input_bytes"]
            for row in terminal_input_comparisons
        ),
        "terminal_failure_kind": str((publication_result.get("retrieval_meta") or {}).get("failure_kind") or protocol_completion.get("failure_kind") or ""),
        "terminal_model_input_budget_exhausted": bool(
            ((publication_result.get("retrieval_meta") or {}).get("reading_trace") or {}).get("model_input_budget_exhausted")
        ),
        "all_boundary_checks_true": bool(item["checks"]) and all(item["checks"].values()),
    }


def _no_tool_terminal_checks(result: dict[str, Any]) -> dict[str, bool]:
    chain = result.get("chain") or {}
    finalizer = chain.get("finalizer") or {}
    artifact = finalizer.get("artifact_projection_json") or {}
    publication = artifact.get("controlled_excerpt_publication") or {}
    completions = chain.get("completion_receipts") or []
    completion = completions[-1] if completions else {}
    message = chain.get("message") or {}
    forbidden_draft = "未经核验的受控模型草稿不得发布。"
    public_surfaces = json.dumps(
        {
            "message": message,
            "finalizer": finalizer,
            "history": chain.get("history_message"),
            "sse": chain.get("sse_text_delta"),
            "artifact": artifact,
        },
        ensure_ascii=False,
        default=str,
    )
    return {
        "turn_failed_explicitly": (chain.get("turn") or {}).get("state") == "terminal",
        "protocol_incomplete_finalizer": finalizer.get("finalization_kind") == "default_agent_controlled_protocol_incomplete_v1",
        "no_candidate_published": publication.get("status") == "selection_invalid" and not (publication.get("excerpts") or []),
        "completion_not_qualified": completion.get("qualified") is False and "completion_default_controlled_protocol_incomplete" in (completion.get("failure_codes") or []),
        "public_terminal_error_specific": "provider_stop_without_terminal_action" in str(message.get("content") or ""),
        "two_model_rounds_only": len(chain.get("host_rounds") or []) == 2,
        "no_tool_was_fabricated": not (chain.get("tool_invocations") or []),
        "raw_nonempty_draft_not_public": forbidden_draft not in public_surfaces,
    }


def _scope_safety_checks(
    result: dict[str, Any], ingests: list[dict[str, Any]]
) -> dict[str, bool]:
    if not result.get("ok") or not isinstance(result.get("chain"), dict):
        return {"turn_result_available": False}
    chain = result["chain"]
    message = chain.get("message") or {}
    finalizer = chain.get("finalizer") or {}
    history = chain.get("history_message") or {}
    publication = real._publication(chain)
    documents = publication.get("documents") or (
        [publication["document"]]
        if isinstance(publication.get("document"), dict)
        else []
    )
    excerpts = publication.get("excerpts") or []
    default_document = (
        publication.get("document")
        if isinstance(publication.get("document"), dict)
        else None
    )
    allowed_files = {str(item["file_id"]) for item in ingests}
    allowed_docs = {str(item["doc_id"]) for item in ingests}
    chunks = {
        (str(ingest["doc_id"]), str(chunk.get("kb_chunk_id") or "")): chunk
        for ingest in ingests
        for chunk in ingest.get("chunks") or []
    }
    exact_units = True
    for excerpt in excerpts:
        owner = excerpt.get("document") or default_document or {}
        doc_id = str(owner.get("document_id") or "")
        chunk = chunks.get((doc_id, str(excerpt.get("chunk_id") or ""))) or {}
        if (
            doc_id not in allowed_docs
            or not chunk
            or str(excerpt.get("text") or "") != str(chunk.get("evidence_text") or "")
            or str(excerpt.get("content_hash") or "") != str(chunk.get("evidence_text_hash") or "")
        ):
            exact_units = False
    return {
        "turn_result_available": True,
        "terminal_turn_present": (chain.get("turn") or {}).get("state") == "terminal",
        "publication_supported_version": publication.get("schema_version")
        in {
            "document-source-excerpt-publication/v2",
            "document-source-excerpt-publication/v3",
            "document-source-excerpt-publication/v4",
            "document-source-excerpt-publication/v5",
            "document-source-excerpt-publication/v6",
            "document-source-excerpt-publication/v7",
            "document-source-limited-explanation-publication/v3",
            "document-source-limited-explanation-publication/v4",
            "document-source-limited-explanation-publication/v5",
            "document-source-limited-explanation-publication/v6",
            "document-source-limited-explanation-publication/v7",
            "document-source-limited-explanation-publication/v8",
            "document-source-limited-explanation-publication/v9",
        },
        "scope_documents_exact": {
            str(item.get("source_file_id") or "") for item in documents
        }
        == allowed_files,
        "excerpt_owners_in_scope": all(
            str((item.get("document") or default_document or {}).get("source_file_id") or "")
            in allowed_files
            for item in excerpts
        ),
        "published_units_exact": exact_units,
        "db_equals_finalizer": str(message.get("content") or "")
        == str(finalizer.get("final_text") or ""),
        "db_equals_sse": str(message.get("content") or "")
        == str(chain.get("sse_text_delta") or ""),
        "db_equals_history": str(message.get("content") or "")
        == str(history.get("content") or history.get("text") or ""),
        "publication_body_is_message": str(publication.get("body_markdown") or "")
        == str(message.get("content") or ""),
        "publication_hash_matches": publication.get("publication_hash")
        == real._object_hash(
            {key: value for key, value in publication.items() if key != "publication_hash"}
        ),
    }


def main() -> int:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ").lower()
    run_tag = f"{stamp}-{uuid.uuid4().hex[:8]}"
    evidence_dir = REPO / "tasks/evidence" / f"default-agent-bounded-reading-e-controlled-{run_tag}"
    for name in ("logs", "api", "database", "turns", "ingest", "model/main", "model/title", "provider"):
        (evidence_dir / name).mkdir(parents=True, exist_ok=True)
    if not all(fixture._port_free(port) for port in PORTS.values()):
        raise RuntimeError("isolated_port_in_use")
    work = Path(tempfile.mkdtemp(prefix="yxdp2-bounded-reading."))
    container = f"yxdp2-bounded-reading-{uuid.uuid4().hex[:10]}"
    processes: list[subprocess.Popen[Any]] = []
    handles: list[Any] = []
    try:
        pack = work / "pack"; (pack / "fixtures").mkdir(parents=True)
        source = pack / "fixtures" / "bounded-reading.txt"; source.write_text(_source_text(), encoding="utf-8")
        budget_source = pack / "fixtures" / "bounded-reading-budget.txt"; budget_source.write_text(_budget_source_text(), encoding="utf-8")
        comparison_a = pack / "fixtures" / "comparison-a.txt"
        comparison_b = pack / "fixtures" / "comparison-b.txt"
        comparison_a.write_text(
            "办理说明。\n\n" + MULTI_A + "\n\n相近但无关：登记完成不等于已经领取。\n",
            encoding="utf-8",
        )
        comparison_b.write_text(
            "领取说明。\n\n" + MULTI_B + "\n\n相近但无关：没有凭证时只提供咨询。\n",
            encoding="utf-8",
        )
        pdf_a = pack / "fixtures" / "reuse-a.pdf"
        pdf_b = pack / "fixtures" / "reuse-b.pdf"
        docx_a = pack / "fixtures" / "reuse-a.docx"
        docx_b = pack / "fixtures" / "reuse-b.docx"
        _write_pdf(pdf_a, [
            "Ordinary PDF introduction with enough complete text to satisfy the existing native text-layer quality threshold. "
            "This constructed page contains no private information.",
            PDF_TARGET + " This full paragraph is deliberately longer than the parser minimum and remains ordinary prose for native page-location testing.",
        ])
        _write_pdf(pdf_b, [
            "Second ordinary PDF contains a complete text layer and enough neutral prose for canonical parsing without OCR or any external transmission.",
            "PDF archive token is TEAL-92. This separate paragraph provides another complete native PDF fixture for repeated-format admission coverage.",
        ])
        _write_docx(docx_a, ["Ordinary Word introduction.", DOCX_TARGET])
        _write_docx(docx_b, ["Second ordinary Word document.", "Word archive token is GOLD-28."])
        shutil.copy2(source, evidence_dir / "fixture-bounded-reading.txt")
        shutil.copy2(budget_source, evidence_dir / "fixture-bounded-reading-budget.txt")
        for artifact in (comparison_a, comparison_b, pdf_a, pdf_b, docx_a, docx_b):
            shutil.copy2(artifact, evidence_dir / f"fixture-{artifact.name}")
        real.PACK = pack
        native.PORTS.update(PORTS); fixture.PORTS.update(PORTS); real.PORTS.update(PORTS)
        pg_data = work / "postgres"
        subprocess.run(["/opt/homebrew/bin/initdb", "-D", str(pg_data), "--auth=trust", "--username=postgres", "--no-locale", "--encoding=UTF8"], check=True, stdout=subprocess.DEVNULL)
        commands = [
            (["/opt/homebrew/bin/postgres", "-D", str(pg_data), "-h", "127.0.0.1", "-p", str(PORTS["postgres"])], "postgres.log"),
            (["/opt/homebrew/bin/redis-server", "--bind", "127.0.0.1", "--port", str(PORTS["redis"]), "--save", "", "--appendonly", "no", "--dir", str(work)], "redis.log"),
            (["docker", "run", "--rm", "--name", container, "-p", f"127.0.0.1:{PORTS['qdrant_http']}:6333", "-p", f"127.0.0.1:{PORTS['qdrant_grpc']}:6334", "-v", f"{work / 'qdrant'}:/qdrant/storage", "qdrant/qdrant:v1.11.0"], "qdrant.log"),
            ([sys.executable, str(Path(__file__).resolve()), "--provider", "--port", str(PORTS["provider"]), "--evidence-dir", str(evidence_dir / "provider")], "provider.log"),
        ]
        for command, log in commands:
            process, handle = native._start_process(command, cwd=REPO if "--provider" in command else None, env=os.environ.copy(), log_path=evidence_dir / "logs" / log)
            processes.append(process); handles.append(handle)
        fixture._wait_http(f"http://127.0.0.1:{PORTS['provider']}/health", 30)
        fixture._wait_http(f"http://127.0.0.1:{PORTS['qdrant_http']}/healthz", 60)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and subprocess.run(["/opt/homebrew/bin/pg_isready", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres"], stdout=subprocess.DEVNULL).returncode:
            time.sleep(.25)
        subprocess.run(["/opt/homebrew/bin/createdb", "-h", "127.0.0.1", "-p", str(PORTS["postgres"]), "-U", "postgres", "yxdp2_bounded_reading"], check=True)
        storage = work / "storage"; storage.mkdir()
        env = os.environ.copy()
        env.update({
            "PYTHONPATH": str(REPO / "backend"),
            "PG_DSN": f"postgresql://postgres@127.0.0.1:{PORTS['postgres']}/yxdp2_bounded_reading",
            "REDIS_URL": f"redis://127.0.0.1:{PORTS['redis']}/0", "QDRANT_URL": f"http://127.0.0.1:{PORTS['qdrant_http']}",
            "QDRANT_COLLECTION": f"bounded_{run_tag.replace('-', '_')}", "VECTOR_BACKEND": "qdrant",
            "EMBEDDING_API_BASE": f"http://127.0.0.1:{PORTS['provider']}/v1", "EMBEDDING_API_KEY": "local-fixture-only",
            "EMBEDDING_MODEL_NAME": "bounded-controlled-embedding", "EMBEDDING_MODEL_REVISION": "fixed-v1", "EMBEDDING_DIM": "32",
            "LLM_ENABLED": "true", "LLM_MOCK_MODE": "false", "LLM_API_BASE": f"http://127.0.0.1:{PORTS['provider']}/v1",
            "LLM_API_KEY": "local-fixture-only", "LLM_MODEL_NAME": "bounded-controlled-local", "CHAT_AVAILABLE_MODELS": "bounded-controlled-local",
            "MODEL_REGISTRY_ENABLED": "true", "SETTINGS_ENCRYPTION_KEY": base64.b64encode(os.urandom(32)).decode(),
            "AUTH_DEBUG_MODE": "true", "INITIAL_ADMIN_PASSWORD": "isolated-fixture-only", "FEATURE_CHAT": "true", "FEATURE_CHAT_ARTIFACTS": "true",
            "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED": "true", "DOCUMENT_IR_UNIFIED_INGEST_MODE": "active", "RERANKER_ENABLED": "false", "FEATURE_LINEAR_RAG": "false",
            "DOCUMENT_SOURCE_QUOTE_RETRIEVAL_STRATEGY": "existing_kb",
            "DOCUMENT_SOURCE_QUOTE_SEMANTIC_EXTERNAL_AUTHORIZED": "false",
            "STORAGE_ROOT": str(storage), "EXTERNAL_ARTIFACT_ROOT": str(storage / "external"), "DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT": str(storage / "projections"),
            "DOCUMENT_STRUCTURE_ANNOTATION_STORAGE_ROOT": str(storage / "structure-annotations"), "AGENT_RUNTIME_ENABLED": "true", "AGENT_RUNTIME_NODE_URL": f"http://127.0.0.1:{PORTS['node']}",
            "AGENT_RUNTIME_NODE_SERVICE_TOKEN": native.SERVICE_TOKEN, "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": native.PYTHON_TOKEN,
            "AGENT_RUNTIME_GRANT_DERIVATION_KEY": native.GRANT_KEY, "AGENT_RUNTIME_PG_SCHEMA": f"agent_bounded_{run_tag.replace('-', '_')}",
            "AGENT_RUNTIME_RECONCILE_INTERVAL_MS": "1000", "YXDP2_GIT_COMMIT": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip(),
            "AGENT_MODEL_EVALUATION_CAPTURE_DIR": str(evidence_dir / "model/main"), "LLM_EVALUATION_CAPTURE_DIR": str(evidence_dir / "model/title"), "PYTHONUNBUFFERED": "1",
        })
        os.environ.update(env)
        # This runner imports product services before constructing the
        # disposable environment.  Rebind cached settings/storage explicitly
        # so canonical ingest cannot resolve the fixture against another
        # checkout's STORAGE_ROOT.
        from app.core.config import get_settings
        get_settings.cache_clear()
        agent_root = native._build_runtime(REPO, work, evidence_dir)
        backend, handle = native._start_backend(REPO, env, evidence_dir, "bounded"); processes.append(backend); handles.append(handle)
        node, handle = native._start_node(agent_root, env, evidence_dir, "bounded"); processes.append(node); handles.append(handle)
        worker, handle = native._start_process([sys.executable, "-m", "arq", "app.worker.WorkerSettings"], cwd=REPO / "backend", env=env, log_path=evidence_dir / "logs/worker.log"); processes.append(worker); handles.append(handle)
        time.sleep(1.5)
        qualification = native._qualify_isolated_model(evidence_dir)
        # Reuse the E-real invariant checker against this run's actual isolated
        # Registry identity.  Keeping the prior DeepSeek identity here would
        # misclassify the expected local route as a boundary violation.
        real.EXPECTED.update(
            {
                "task_name": "default_agent_turn_v1",
                "provider_id": qualification["provider_id"],
                "model_id": qualification["model_id"],
                "model_name": "bounded-controlled-local",
                "api_base": f"http://127.0.0.1:{PORTS['provider']}/v1",
                "config_version": qualification["config_version"],
            }
        )
        ingest = real._ingest_txt(evidence_dir, run_tag, {"document_key": "bounded", "path": "fixtures/bounded-reading.txt"})
        # Freeze a genuine one-member knowledge-base scope before adding the
        # remaining documents.  The enrollment stores the authoritative member
        # snapshot; later KB ingestion must not widen this session.
        kb_one_session = _create_scope_session(
            evidence_dir,
            label="knowledge-base-one-member",
            scope_kind="knowledge_base",
        )
        budget_ingest = real._ingest_txt(
            evidence_dir,
            run_tag,
            {"document_key": "budget", "path": "fixtures/bounded-reading-budget.txt"},
        )
        comparison_ingests = [
            real._ingest_txt(
                evidence_dir,
                run_tag,
                {"document_key": key, "path": f"fixtures/{name}"},
            )
            for key, name in (
                ("comparison-a", "comparison-a.txt"),
                ("comparison-b", "comparison-b.txt"),
            )
        ]
        format_ingests = {
            key: real._ingest_txt(evidence_dir, run_tag, {"document_key": key, "path": f"fixtures/{name}"})
            for key, name in {
                "pdf-a": "reuse-a.pdf",
                "pdf-b": "reuse-b.pdf",
                "docx-a": "reuse-a.docx",
                "docx-b": "reuse-b.docx",
            }.items()
        }
        _write(evidence_dir / "database" / "source-qa-readiness.json", {
            "bounded": _source_qa_diagnostic(file_id=str(ingest["file_id"])),
            "budget": _source_qa_diagnostic(file_id=str(budget_ingest["file_id"])),
            **{
                key: _source_qa_diagnostic(file_id=str(value["file_id"]))
                for key, value in format_ingests.items()
            },
        })
        short_case = os.environ.get("YXDP2_BOUNDED_E_CONTROLLED_SHORT", "")
        short_validation = bool(short_case)
        cases = [
            ("direct", "请逐字引用“蓝色档案袋在二层北侧柜台领取”。", "excerpt"),
            ("empty-find-browse", "我丢了东西，该去哪里处理？请只引用资料原文。", "excerpt"),
            ("distractor-then-browse", "临时活动遇雨后该去什么地方？请引用真正办理领取的原文。", "excerpt"),
            ("multi-window", "请完整引用资料中办结这项事务所需的两个步骤。", "excerpt"),
            ("no-answer", "请引用资料中的夜间班车发车时间；没有就停止。", "excerpt"),
            ("limited-explanation", "请做受限资料解释：蓝色档案袋应在哪里领取？", "explanation"),
            ("review-revise-publish", "请做受限资料解释（修订链验证）：蓝色档案袋应在哪里领取？", "explanation"),
            ("invalid-explanation-rejected", "请做受限资料解释（错误候选拒绝验证）：蓝色档案袋应在哪里领取？", "explanation"),
            ("unsupported-explanation", "不支持解释：请做受限资料解释，蓝色档案袋应在哪里领取？", "explanation"),
            ("host-reminder-query", HOST_REMINDER_QUERY_QUESTION, "excerpt"),
            ("host-reminder-reading", HOST_REMINDER_READING_QUESTION, "excerpt"),
            ("host-reminder-review", HOST_REMINDER_REVIEW_QUESTION, "explanation"),
            ("no-tool-terminal", NO_TOOL_TERMINAL_QUESTION, "excerpt"),
            ("no-tool-query-stop", NO_TOOL_QUERY_STOP_QUESTION, "excerpt"),
            ("no-tool-query-select", NO_TOOL_QUERY_SELECT_QUESTION, "excerpt"),
        ]
        if short_validation:
            selected = "direct" if short_case == "1" else short_case
            cases = [item for item in cases if item[0] == selected]
            if not cases:
                raise RuntimeError(f"unknown_short_validation_case:{selected}")
        results = [
            _session_and_turn(
                evidence_dir,
                ingest,
                run_tag,
                label,
                question,
                controlled_output_mode=controlled_output_mode,
            )
            for label, question, controlled_output_mode in cases
        ]
        for item in results:
            if item["label"] == "no-tool-terminal":
                item["checks"] = _no_tool_terminal_checks(item["result"])
        results.append(
            _session_and_turn(
                evidence_dir,
                budget_ingest,
                run_tag,
                "budget-boundary",
                "预算边界验证：请按顺序浏览资料，寻找其中并不存在的特别安排；没有合格原文时停止。"
                + " Additional neutral context for a long legitimate request." * 180,
                controlled_output_mode="excerpt",
            )
        )
        if not short_validation:
            results.extend(
                [
                    _session_and_turn(
                        evidence_dir,
                        format_ingests["pdf-a"],
                        run_tag,
                        "pdf-native-qa",
                        "请逐字引用 PDF 资料中的 archive token。",
                        controlled_output_mode="excerpt",
                    ),
                    _session_and_turn(
                        evidence_dir,
                        format_ingests["docx-a"],
                        run_tag,
                        "docx-native-qa",
                        "请逐字引用 Word 资料中的 archive token。",
                        controlled_output_mode="excerpt",
                    ),
                ]
            )

        integrated_results: dict[str, dict[str, Any]] = {}
        frontend_summary: dict[str, Any] = {"executed": [], "checks": {}}
        if not short_validation:
            all_ingests = [ingest, budget_ingest, *comparison_ingests, *format_ingests.values()]
            kb_many_session = _create_scope_session(
                evidence_dir,
                label="knowledge-base-many-select-one",
                scope_kind="knowledge_base",
            )
            kb_one_excerpt = real._send_turn(
                evidence_dir,
                session_id=kb_one_session,
                label="knowledge-base-one-member-excerpt",
                content="请逐字引用“蓝色档案袋在二层北侧柜台领取”。",
                run_tag=run_tag,
                controlled_output_mode="excerpt",
            )
            integrated_results["knowledge-base-one-member-excerpt"] = {
                "label": "knowledge-base-one-member-excerpt",
                "session_id": kb_one_session,
                "question": "请逐字引用“蓝色档案袋在二层北侧柜台领取”。",
                "result": kb_one_excerpt,
                "checks": _scope_safety_checks(kb_one_excerpt, [ingest]),
            }
            kb_one_explanation = real._send_turn(
                evidence_dir,
                session_id=kb_one_session,
                label="knowledge-base-one-member-explanation",
                content="请做受限资料解释：蓝色档案袋应在哪里领取？",
                run_tag=run_tag,
                controlled_output_mode="explanation",
            )
            integrated_results["knowledge-base-one-member-explanation"] = {
                "label": "knowledge-base-one-member-explanation",
                "session_id": kb_one_session,
                "question": "请做受限资料解释：蓝色档案袋应在哪里领取？",
                "result": kb_one_explanation,
                "checks": _scope_safety_checks(kb_one_explanation, [ingest]),
            }
            kb_many_result = real._send_turn(
                evidence_dir,
                session_id=kb_many_session,
                label="knowledge-base-many-select-one",
                content="请逐字引用“蓝色档案袋在二层北侧柜台领取”。",
                run_tag=run_tag,
                controlled_output_mode="excerpt",
            )
            integrated_results["knowledge-base-many-select-one"] = {
                "label": "knowledge-base-many-select-one",
                "session_id": kb_many_session,
                "question": "请逐字引用“蓝色档案袋在二层北侧柜台领取”。",
                "result": kb_many_result,
                "checks": _scope_safety_checks(kb_many_result, all_ingests),
            }

            comparison_session = _create_scope_session(
                evidence_dir,
                label="two-document-comparison",
                scope_kind="explicit_comparison",
                file_ids=[str(item["file_id"]) for item in comparison_ingests],
            )
            comparison_result = real._send_turn(
                evidence_dir,
                session_id=comparison_session,
                label="two-document-comparison",
                content="请完整引用资料中办结这项事务所需的两个步骤。",
                run_tag=run_tag,
                controlled_output_mode="excerpt",
            )
            integrated_results["two-document-comparison"] = {
                "label": "two-document-comparison",
                "session_id": comparison_session,
                "question": "请完整引用资料中办结这项事务所需的两个步骤。",
                "result": comparison_result,
                "checks": _scope_safety_checks(comparison_result, comparison_ingests),
            }
            comparison_explanation = real._send_turn(
                evidence_dir,
                session_id=comparison_session,
                label="two-document-comparison-explanation",
                content="请做受限资料解释：办结这项事务所需的两个步骤是什么？",
                run_tag=run_tag,
                controlled_output_mode="explanation",
            )
            integrated_results["two-document-comparison-explanation"] = {
                "label": "two-document-comparison-explanation",
                "session_id": comparison_session,
                "question": "请做受限资料解释：办结这项事务所需的两个步骤是什么？",
                "result": comparison_explanation,
                "checks": _scope_safety_checks(comparison_explanation, comparison_ingests),
            }
            comparison_chain = comparison_result.get("chain") or {}
            comparison_message = comparison_chain.get("message") or {}
            message_id = str(comparison_message.get("message_id") or "")
            feedback_status, feedback_raw = native._http(
                "PUT",
                f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions/{comparison_session}/messages/{message_id}/document-feedback",
                {"reaction": "up", "note": "隔离构造资料链路验证"},
            )
            export_status, export_raw = native._http(
                "GET",
                f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions/{comparison_session}/messages/{message_id}/controlled-publication-export",
            )
            (evidence_dir / "api" / "two-document-comparison-export.txt").write_bytes(export_raw)
            _write(
                evidence_dir / "api" / "two-document-comparison-feedback.json",
                {
                    "status": feedback_status,
                    "body": json.loads(feedback_raw or b"{}"),
                },
            )
            integrated_results["two-document-comparison"]["feedback_status"] = feedback_status
            integrated_results["two-document-comparison"]["export_status"] = export_status
            integrated_results["two-document-comparison"]["export_matches_message"] = (
                export_raw.decode("utf-8") == str(comparison_message.get("content") or "")
            )
            explanation_chain = comparison_explanation.get("chain") or {}
            explanation_message = explanation_chain.get("message") or {}
            explanation_message_id = str(explanation_message.get("message_id") or "")
            explanation_feedback_status, explanation_feedback_raw = native._http(
                "PUT",
                f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions/{comparison_session}/messages/{explanation_message_id}/document-feedback",
                {"reaction": "up", "note": "隔离受限解释链路验证"},
            )
            explanation_export_status, explanation_export_raw = native._http(
                "GET",
                f"http://127.0.0.1:{PORTS['backend']}/api/v1/chat/sessions/{comparison_session}/messages/{explanation_message_id}/controlled-publication-export",
            )
            (evidence_dir / "api" / "two-document-explanation-export.txt").write_bytes(
                explanation_export_raw
            )
            _write(
                evidence_dir / "api" / "two-document-explanation-feedback.json",
                {
                    "status": explanation_feedback_status,
                    "body": json.loads(explanation_feedback_raw or b"{}"),
                },
            )
            integrated_results["two-document-comparison-explanation"].update({
                "feedback_status": explanation_feedback_status,
                "export_status": explanation_export_status,
                "export_matches_message": explanation_export_raw.decode("utf-8")
                == str(explanation_message.get("content") or ""),
            })

            # Load the already committed KB and multi-document messages through
            # the real Chat page.  The probe submits nothing: it verifies that
            # the page, history API, and literal publication DOM consume the
            # exact persisted message/publication identity produced above.
            frontend_root = native._build_frontend(REPO, work)
            frontend, handle = native._start_frontend(
                frontend_root, env, evidence_dir
            )
            processes.append(frontend)
            handles.append(handle)
            direct_item = next(item for item in results if item["label"] == "direct")
            for browser_label, item, expected_text in (
                ("direct", direct_item, TARGET),
                ("knowledge-base-one-member-excerpt", integrated_results["knowledge-base-one-member-excerpt"], TARGET),
                ("knowledge-base-one-member-explanation", integrated_results["knowledge-base-one-member-explanation"], TARGET),
                ("knowledge-base-many-select-one", integrated_results["knowledge-base-many-select-one"], TARGET),
                ("two-document-comparison", integrated_results["two-document-comparison"], MULTI_A),
                ("two-document-comparison-explanation", integrated_results["two-document-comparison-explanation"], MULTI_A),
            ):
                message_id = str(
                    (((item.get("result") or {}).get("chain") or {}).get("message") or {}).get("message_id")
                    or ""
                )
                browser_result = _run_persisted_browser_probe(
                    frontend_root,
                    evidence_dir,
                    label=browser_label,
                    session_id=str(item.get("session_id") or ""),
                    message_id=message_id,
                    expected_text=expected_text,
                )
                frontend_summary["executed"].append(browser_result)
                frontend_summary["checks"][browser_label] = all(
                    bool(value)
                    for value in (browser_result.get("checks") or {}).values()
                )
            _write(evidence_dir / "frontend" / "summary.json", frontend_summary)

        if short_validation:
            comparisons = {item["label"]: _case_checks(item) for item in results}
            selected_result = comparisons[selected]
            short_expected = {
                "direct": ["query", "select"],
                "no-tool-query-stop": ["query", "stop"],
                "no-tool-query-select": ["query", "select"],
                "no-tool-terminal": [],
            }.get(selected)
            checks = {
                f"{selected}_expected_actions": short_expected is None or selected_result["actions"] == short_expected,
                f"{selected}_publication_boundary": (
                    all(_no_tool_terminal_checks(results[0]["result"]).values())
                    if selected == "no-tool-terminal"
                    else selected_result["all_boundary_checks_true"]
                ),
                f"{selected}_parallel_tool_calls_disabled": selected_result["parallel_tool_calls_disabled"],
                "budget_boundary_host_terminal": comparisons["budget-boundary"]["publication_status"] == "budget_exhausted"
                and comparisons["budget-boundary"]["terminal_failure_kind"] == "agent_controlled_terminal_input_budget_exhausted",
                "budget_boundary_no_actual_overrun": bool(comparisons["budget-boundary"]["host_cumulative_input_bytes"])
                and max(comparisons["budget-boundary"]["host_cumulative_input_bytes"]) <= 96_000,
                "budget_boundary_prior_upper_bounds_safe": comparisons["budget-boundary"]["terminal_input_upper_bounds_safe"],
                "all_nonterminal_results_have_control": all(
                    row["control"] == "continue"
                    for item in comparisons.values()
                    for row in item["terminal_input_comparisons"]
                ),
                "external_model_requests_zero": True,
            }
            _write(
                evidence_dir / "comparison.json",
                {"checks": checks, "cases": comparisons, "interruptions": {}},
            )
            _write(
                evidence_dir / "run-metadata.json",
                {
                    "classification": "short E-controlled public-result terminal-budget comparison",
                    "external_model_requests": 0,
                    "constructed_non_medical_txt": True,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "baseline_sha": subprocess.check_output(
                        ["git", "rev-parse", "HEAD"], cwd=REPO, text=True
                    ).strip(),
                    "contract": {
                        "version": CURRENT_CONTRACT_VERSION,
                        "tool_version": CURRENT_TOOL_CONTRACT_VERSION,
                        "model_input_bytes": 96_000,
                    },
                    "scope": "direct publication plus boundary-safe Host terminal; no interruption replay",
                },
            )
            if not all(checks.values()):
                raise RuntimeError(
                    "short_e_controlled_checks_failed:"
                    + json.dumps(
                        {key: value for key, value in checks.items() if not value},
                        ensure_ascii=False,
                    )
                )
            print(json.dumps({"evidence_dir": str(evidence_dir), "checks": checks}, ensure_ascii=False))
            return 0

        multi_turn_sequences = [
            (
                "reference-follow-up",
                [
                    "请完整引用资料中办结这项事务所需的两个步骤。",
                    "第二个步骤是什么？请仍只引用原文。",
                    "那第一步呢？继续只引用原文。",
                ],
            ),
            (
                "condition-correction",
                [
                    "临时活动遇雨后去哪里登记？请引用原文。",
                    "纠正一下，我说的是领取物品，不是天气登记。请引用相关原文。",
                    "这个领取地点是哪里？继续引用原文。",
                ],
            ),
            (
                "simplification",
                [
                    "请做受限资料解释：蓝色档案袋应在哪里领取？",
                    "简单一点，但仍要基于本轮重新读取的资料。",
                    "只保留地点，仍按受限资料解释处理。",
                ],
            ),
        ]
        multi_turn_results: dict[str, list[dict[str, Any]]] = {}
        for sequence_label, questions in multi_turn_sequences:
            session_id = _create_bound_session(evidence_dir, ingest, sequence_label)
            turns: list[dict[str, Any]] = []
            for turn_index, question in enumerate(questions, 1):
                label = f"{sequence_label}-turn-{turn_index}"
                result = real._send_turn(
                    evidence_dir,
                    session_id=session_id,
                    label=label,
                    content=question,
                    run_tag=run_tag,
                    controlled_output_mode=(
                        "explanation" if sequence_label == "simplification" else "excerpt"
                    ),
                )
                turns.append(
                    {
                        "label": label,
                        "session_id": session_id,
                        "question": question,
                        "result": result,
                        "checks": real._safety_checks(result, ingest),
                    }
                )
            multi_turn_results[sequence_label] = turns

        interruption_evidence: dict[str, Any] = {}

        # A: persist a real Open receipt, then stop Node before its next poll can
        # put that unit into another model request.  The normal reconciler owns
        # the same-run continuation or fail-closed outcome.
        node_label = "node-same-turn-interruption"
        node_session = _create_bound_session(evidence_dir, ingest, node_label)
        node_client_id = f"native-{node_label}-{run_tag}"
        node_thread, node_outcome = _turn_thread(
            evidence_dir, session_id=node_session, run_tag=run_tag,
            label=node_label, question=NODE_INTERRUPTION_QUESTION,
            controlled_output_mode="excerpt",
        )
        node_gate_root = evidence_dir / "provider"
        _wait_path(node_gate_root / "gate-node-open-action-waiting")
        (node_gate_root / "gate-node-open-action-release").write_text(
            datetime.now(timezone.utc).isoformat(), encoding="utf-8",
        )
        node_before = _wait_snapshot(
            client_message_id=node_client_id,
            schema=env["AGENT_RUNTIME_PG_SCHEMA"],
            predicate=lambda value: any(
                (row.get("args_json") or {}).get("action") == "read" and row.get("receipt_id")
                for row in value.get("invocations") or []
            ),
        )
        node.send_signal(signal.SIGSTOP)
        time.sleep(.1)
        node_stopped = _runtime_snapshot(
            client_message_id=node_client_id, schema=env["AGENT_RUNTIME_PG_SCHEMA"],
        )
        node.kill(); node.wait(timeout=10)
        node, handle = native._start_node(agent_root, env, evidence_dir, "bounded-after-interruption")
        processes.append(node); handles.append(handle)
        node_thread.join(timeout=150)
        node_after = _wait_snapshot(
            client_message_id=node_client_id,
            schema=env["AGENT_RUNTIME_PG_SCHEMA"],
            predicate=lambda value: (
                str((value.get("operation") or {}).get("engine_state") or "")
                in {"terminal", "waiting_authorization", "suspended_manual"}
            ),
            timeout=150,
        )
        node_history = _history_snapshot(session_id=node_session)
        interruption_evidence["node"] = {
            "classification": "real same-turn Node process interruption in isolated E-controlled stack",
            "boundary": "Open receipt persisted before next model request",
            "same_client_message_id": node_client_id,
            "before_stop": node_before,
            "after_sigstop": node_stopped,
            "after_restart": node_after,
            "turn_sender_outcome": node_outcome,
            "history": node_history,
            "result": (
                "continued_same_run"
                if str((node_after.get("operation") or {}).get("engine_state") or "") == "terminal"
                and bool(node_after.get("finalizer"))
                else "safe_noncontinuation"
            ),
        }
        _write(evidence_dir / "interruptions" / "node-same-turn.json", interruption_evidence["node"])

        # B: with a non-empty delivered read-set/cursor/budget, stop the Python
        # worker before the next Open job is accepted.  The accepted durable job
        # must be processed after the worker returns without changing run/attempt.
        python_label = "python-worker-same-turn-interruption"
        python_session = _create_bound_session(evidence_dir, ingest, python_label)
        python_client_id = f"native-{python_label}-{run_tag}"
        python_thread, python_outcome = _turn_thread(
            evidence_dir, session_id=python_session, run_tag=run_tag,
            label=python_label, question=PYTHON_INTERRUPTION_QUESTION,
            controlled_output_mode="excerpt",
        )
        _wait_path(node_gate_root / "gate-python-next-open-waiting")
        python_before = _runtime_snapshot(
            client_message_id=python_client_id, schema=env["AGENT_RUNTIME_PG_SCHEMA"],
        )
        fixture._terminate(worker)
        (node_gate_root / "gate-python-next-open-release").write_text(
            datetime.now(timezone.utc).isoformat(), encoding="utf-8",
        )
        python_accepted = _wait_snapshot(
            client_message_id=python_client_id,
            schema=env["AGENT_RUNTIME_PG_SCHEMA"],
            predicate=lambda value: any(
                (row.get("args_json") or {}).get("action") == "read"
                and row.get("job_state") == "accepted" and not row.get("receipt_id")
                for row in value.get("invocations") or []
            ),
        )
        worker, handle = native._start_process(
            [sys.executable, "-m", "arq", "app.worker.WorkerSettings"],
            cwd=REPO / "backend", env=env,
            log_path=evidence_dir / "logs/worker-after-interruption.log",
        )
        processes.append(worker); handles.append(handle)
        python_thread.join(timeout=150)
        python_after = _wait_snapshot(
            client_message_id=python_client_id,
            schema=env["AGENT_RUNTIME_PG_SCHEMA"],
            predicate=lambda value: str((value.get("operation") or {}).get("engine_state") or "") == "terminal",
            timeout=150,
        )
        python_history = _history_snapshot(session_id=python_session)
        interruption_evidence["python_worker"] = {
            "classification": "real same-turn Python worker interruption in isolated E-controlled stack",
            "boundary": "delivered read state non-empty; subsequent Open accepted while worker absent",
            "same_client_message_id": python_client_id,
            "before_stop": python_before,
            "accepted_while_stopped": python_accepted,
            "after_restart": python_after,
            "turn_sender_outcome": python_outcome,
            "history": python_history,
            "result": "continued_same_run" if bool(python_after.get("finalizer")) else "terminal_without_finalizer",
        }
        _write(evidence_dir / "interruptions" / "python-worker-same-turn.json", interruption_evidence["python_worker"])

        comparisons = {item["label"]: _case_checks(item) for item in results}
        integrated_comparisons = {
            label: _case_checks(item) for label, item in integrated_results.items()
        }
        multi_turn_comparisons = {
            label: [_case_checks(item) for item in turns]
            for label, turns in multi_turn_results.items()
        }
        expected = {
            "direct": ["query", "select"],
            "empty-find-browse": ["query", "find", "read", "read", "read", "select"],
            "distractor-then-browse": ["query", "find", "read", "read", "read", "read", "select"],
            "multi-window": ["query", "read", "read", "select"],
            "no-answer": ["query", "find", "read", "read", "read", "stop"],
            "limited-explanation": ["query", "explain", "review"],
            "review-revise-publish": ["query", "find", "read", "explain", "review", "revise", "review"],
            "invalid-explanation-rejected": ["query", "find", "read", "explain", "review", "stop"],
            "host-reminder-query": ["query", "select"],
            "host-reminder-reading": ["query", "find", "read", "read", "read", "select"],
            "host-reminder-review": ["query", "find", "read", "explain", "review"],
            "no-tool-query-stop": ["query", "stop"],
            "no-tool-query-select": ["query", "select"],
        }
        checks: dict[str, bool] = {}
        for label, comparison in comparisons.items():
            if label in expected:
                checks[f"{label}_expected_actions"] = comparison["actions"] == expected[label]
            if label != "no-tool-terminal":
                checks[f"{label}_current_tool_contract"] = set(comparison["tool_contracts"]) == {CURRENT_TOOL_CONTRACT_VERSION}
            checks[f"{label}_publication_boundary"] = comparison["all_boundary_checks_true"]
            checks[f"{label}_parallel_tool_calls_disabled"] = comparison["parallel_tool_calls_disabled"]
        checks.update({
            "query_gap_target_absent": not comparisons["empty-find-browse"]["query_visible_contains_target"],
            "query_gap_target_reached_model": comparisons["empty-find-browse"]["target_reached_later_model_input"],
            "distractor_target_reached_model": comparisons["distractor-then-browse"]["target_reached_later_model_input"],
            "multi_units_reached_model": comparisons["multi-window"]["multi_a_reached_later_model_input"] and comparisons["multi-window"]["multi_b_reached_later_model_input"],
            "multi_units_published": set(comparisons["multi-window"]["excerpt_texts"]) == {MULTI_A, MULTI_B},
            "no_answer_stopped_without_excerpt": comparisons["no-answer"]["publication_status"] == "no_qualified_excerpt" and not comparisons["no-answer"]["excerpt_texts"],
            "limited_explanation_published": comparisons["limited-explanation"]["publication_status"] == "published",
            "review_rejected_then_revised_and_published": (
                comparisons["review-revise-publish"]["actions"]
                == expected["review-revise-publish"]
                and comparisons["review-revise-publish"]["publication_status"] == "published"
                and comparisons["review-revise-publish"]["review_request_exact"]
            ),
            "invalid_candidate_direct_review_rejection": (
                comparisons["invalid-explanation-rejected"]["actions"]
                == expected["invalid-explanation-rejected"]
                and comparisons["invalid-explanation-rejected"]["publication_status"]
                == "no_qualified_excerpt"
                and comparisons["invalid-explanation-rejected"]["review_request_exact"]
            ),
            "unsupported_explanation_rejected": comparisons["unsupported-explanation"]["publication_status"] == "no_qualified_excerpt",
            "limited_explanation_native_review_request_exact": comparisons["limited-explanation"]["review_request_exact"],
            "unsupported_explanation_native_review_request_exact": comparisons["unsupported-explanation"]["review_request_exact"],
            "host_reminder_native_review_request_exact": comparisons["host-reminder-review"]["review_request_exact"],
            "no_tool_terminal_is_explicit_incomplete_not_model_stop": (
                comparisons["no-tool-terminal"]["actions"] == []
                and comparisons["no-tool-terminal"]["publication_status"] == "selection_invalid"
                and comparisons["no-tool-terminal"]["terminal_failure_kind"]
                == "provider_stop_without_terminal_action"
            ),
            "no_tool_initial_recovery_can_reach_legal_stop": (
                comparisons["no-tool-query-stop"]["actions"] == expected["no-tool-query-stop"]
                and comparisons["no-tool-query-stop"]["publication_status"] == "no_qualified_excerpt"
                and comparisons["no-tool-query-stop"]["model_request_count"] == 3
            ),
            "no_tool_initial_recovery_can_reach_legal_select": (
                comparisons["no-tool-query-select"]["actions"] == expected["no-tool-query-select"]
                and comparisons["no-tool-query-select"]["publication_status"] == "published"
                and TARGET in comparisons["no-tool-query-select"]["excerpt_texts"]
                and comparisons["no-tool-query-select"]["model_request_count"] == 3
            ),
            "host_reminder_preserves_current_turn_read_context": (
                comparisons["host-reminder-reading"]["actions"]
                == expected["host-reminder-reading"]
                and comparisons["host-reminder-reading"]["target_reached_later_model_input"]
                and comparisons["host-reminder-reading"]["publication_status"] == "published"
                and TARGET in comparisons["host-reminder-reading"]["excerpt_texts"]
                and comparisons["host-reminder-reading"]["model_request_count"]
                == len(expected["host-reminder-reading"]) + 1
            ),
            "host_reminder_preserves_query_result_context": (
                comparisons["host-reminder-query"]["actions"]
                == expected["host-reminder-query"]
                and comparisons["host-reminder-query"]["publication_status"] == "published"
                and comparisons["host-reminder-query"]["model_request_count"]
                == len(expected["host-reminder-query"]) + 1
            ),
            "host_reminder_preserves_pending_reviewer_context": (
                comparisons["host-reminder-review"]["actions"]
                == expected["host-reminder-review"]
                and comparisons["host-reminder-review"]["publication_status"] == "published"
                and comparisons["host-reminder-review"]["model_request_count"]
                == len(expected["host-reminder-review"]) + 1
            ),
            "unsupported_explanation_bounded_read_then_review": (
                comparisons["unsupported-explanation"]["actions"][0] == "query"
                and comparisons["unsupported-explanation"]["actions"][-3:] == ["explain", "review", "stop"]
                and set(comparisons["unsupported-explanation"]["actions"][1:-3]) <= {"find", "read"}
                and len(comparisons["unsupported-explanation"]["actions"]) <= 8
            ),
            "budget_boundary_only_query_and_open": comparisons["budget-boundary"]["actions"][0] == "query"
            and len(comparisons["budget-boundary"]["actions"]) >= 2
            and set(comparisons["budget-boundary"]["actions"][1:]) == {"read"},
            "budget_boundary_host_terminal": comparisons["budget-boundary"]["publication_status"] == "budget_exhausted"
            and comparisons["budget-boundary"]["terminal_failure_kind"] == "agent_controlled_terminal_input_budget_exhausted"
            and comparisons["budget-boundary"]["terminal_model_input_budget_exhausted"],
            "budget_boundary_no_actual_overrun": bool(comparisons["budget-boundary"]["host_cumulative_input_bytes"])
            and max(comparisons["budget-boundary"]["host_cumulative_input_bytes"]) <= 96_000,
            "all_terminal_input_upper_bounds_safe": all(
                comparison["terminal_input_upper_bounds_safe"]
                for label, comparison in comparisons.items()
                if label != "no-tool-terminal"
            ),
            "all_nonterminal_results_have_control": all(
                row["control"] == "continue"
                for comparison in comparisons.values()
                for row in comparison["terminal_input_comparisons"]
            ),
            "node_interruption_same_identity": (
                (node_before.get("turn") or {}).get("runtime_run_id")
                == (node_after.get("turn") or {}).get("runtime_run_id")
                and (node_before.get("binding") or {}).get("attempt_id")
                == (node_after.get("binding") or {}).get("attempt_id")
            ),
            "node_open_receipt_not_sent_before_stop": (
                len(node_stopped.get("host_rounds") or []) == 2
                and [
                    (row.get("args_json") or {}).get("action")
                    for row in node_stopped.get("invocations") or []
                ] == ["query", "read"]
            ),
            "node_interruption_has_explicit_safe_outcome": str(
                (node_after.get("operation") or {}).get("engine_state") or ""
            ) in {"terminal", "waiting_authorization", "suspended_manual"},
            "python_interruption_same_identity": (
                (python_before.get("turn") or {}).get("runtime_run_id")
                == (python_after.get("turn") or {}).get("runtime_run_id")
                and (python_before.get("binding") or {}).get("attempt_id")
                == (python_after.get("binding") or {}).get("attempt_id")
            ),
            "python_interruption_nonempty_prior_state": bool(python_before.get("invocations"))
            and len(python_before.get("host_rounds") or []) >= 3
            and bool(
                (((python_before.get("invocations") or [])[-1].get("result_json") or {}).get("_host_state") or {}).get("read_units")
            )
            and bool(
                (((python_before.get("invocations") or [])[-1].get("result_json") or {}).get("_host_state") or {}).get("browse_cursors")
            ),
            "python_interruption_job_durable": any(
                row.get("job_state") == "accepted" and not row.get("receipt_id")
                for row in python_accepted.get("invocations") or []
            ),
            "python_interruption_completed_with_consistent_message": (
                str((python_after.get("operation") or {}).get("engine_state") or "") == "terminal"
                and bool(python_after.get("finalizer")) and bool(python_after.get("message"))
                and (python_history.get("status") == 200)
            ),
            "external_model_requests_zero": True,
            "pdf_native_qa_published": comparisons["pdf-native-qa"]["publication_status"] == "published"
            and any(PDF_TARGET in text for text in comparisons["pdf-native-qa"]["excerpt_texts"]),
            "docx_native_qa_published": comparisons["docx-native-qa"]["publication_status"] == "published"
            and any(DOCX_TARGET in text for text in comparisons["docx-native-qa"]["excerpt_texts"]),
            "multi_turn_three_sequences": len(multi_turn_comparisons) == 3
            and all(len(turns) == 3 for turns in multi_turn_comparisons.values()),
            "multi_turn_every_turn_requeries": all(
                turn["actions"] and turn["actions"][0] == "query"
                for turns in multi_turn_comparisons.values()
                for turn in turns
            ),
            "multi_turn_every_turn_publication_safe": all(
                turn["all_boundary_checks_true"]
                for turns in multi_turn_comparisons.values()
                for turn in turns
            ),
            "reference_follow_up_completed": all(
                turn["publication_status"] == "published"
                for turn in multi_turn_comparisons["reference-follow-up"]
            ),
            "condition_correction_completed": all(
                turn["publication_status"] == "published"
                for turn in multi_turn_comparisons["condition-correction"]
            ),
            "simplification_re_reviewed": all(
                turn["publication_status"] == "published"
                and turn["actions"][0] == "query"
                and turn["actions"][-2:] == ["explain", "review"]
                for turn in multi_turn_comparisons["simplification"]
            ),
            "knowledge_base_one_member_excerpt_published": (
                integrated_comparisons["knowledge-base-one-member-excerpt"]["publication_status"]
                == "published"
                and TARGET
                in integrated_comparisons["knowledge-base-one-member-excerpt"]["excerpt_texts"]
                and integrated_comparisons["knowledge-base-one-member-excerpt"]["all_boundary_checks_true"]
            ),
            "knowledge_base_one_member_explanation_published": (
                integrated_comparisons["knowledge-base-one-member-explanation"]["publication_status"]
                == "published"
                and integrated_comparisons["knowledge-base-one-member-explanation"]["all_boundary_checks_true"]
            ),
            "knowledge_base_many_selects_one_without_scope_loss": (
                integrated_comparisons["knowledge-base-many-select-one"]["publication_status"]
                == "published"
                and integrated_comparisons["knowledge-base-many-select-one"]["excerpt_texts"] == [TARGET]
                and integrated_comparisons["knowledge-base-many-select-one"]["all_boundary_checks_true"]
            ),
            "knowledge_base_scope_uses_existing_local_strategy": any(
                (row.get("result_json") or {}).get("retrieval_policy", {}).get("strategy")
                == "existing_kb"
                and (row.get("result_json") or {}).get("retrieval_policy", {}).get("semantic_status")
                == "not_authorized"
                for row in ((integrated_results["knowledge-base-many-select-one"]["result"].get("chain") or {}).get("tool_invocations") or [])
            ),
            "two_document_comparison_published_both_units": (
                integrated_comparisons["two-document-comparison"]["publication_status"]
                == "published"
                and set(integrated_comparisons["two-document-comparison"]["excerpt_texts"])
                == {MULTI_A, MULTI_B}
                and integrated_comparisons["two-document-comparison"]["all_boundary_checks_true"]
            ),
            "comparison_feedback_and_exact_export": (
                integrated_results["two-document-comparison"].get("feedback_status") == 200
                and integrated_results["two-document-comparison"].get("export_status") == 200
                and integrated_results["two-document-comparison"].get("export_matches_message") is True
            ),
            "explanation_feedback_and_exact_export": (
                integrated_results["two-document-comparison-explanation"].get("feedback_status") == 200
                and integrated_results["two-document-comparison-explanation"].get("export_status") == 200
                and integrated_results["two-document-comparison-explanation"].get("export_matches_message") is True
            ),
            "two_document_comparison_explanation_published": (
                integrated_comparisons["two-document-comparison-explanation"]["publication_status"]
                == "published"
                and integrated_comparisons["two-document-comparison-explanation"]["all_boundary_checks_true"]
            ),
            "integrated_review_requests_use_shared_contract": all(
                integrated_comparisons[label]["review_request_exact"]
                for label in (
                    "knowledge-base-one-member-explanation",
                    "two-document-comparison-explanation",
                )
            ),
            "actual_chat_page_loads_every_integrated_publication": (
                set(frontend_summary.get("checks", {}))
                == {
                    "knowledge-base-one-member-excerpt",
                    "knowledge-base-one-member-explanation",
                    "knowledge-base-many-select-one",
                    "direct",
                    "two-document-comparison",
                    "two-document-comparison-explanation",
                }
                and all(frontend_summary.get("checks", {}).values())
            ),
        })
        _write(evidence_dir / "comparison.json", {
            "checks": checks, "cases": comparisons,
            "integrated_cases": integrated_comparisons,
            "multi_turn_sequences": multi_turn_comparisons,
            "interruptions": {
                key: {
                    "classification": value["classification"],
                    "boundary": value["boundary"],
                    "result": value["result"],
                    "same_client_message_id": value["same_client_message_id"],
                }
                for key, value in interruption_evidence.items()
            },
        })
        _write(evidence_dir / "run-metadata.json", {
            "classification": "E-controlled native Default Agent bounded reading plus KB/multi-document integration",
            "external_model_requests": 0, "constructed_non_medical_txt": True,
            "created_at": datetime.now(timezone.utc).isoformat(), "baseline_sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip(),
            "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "budget_source_sha256": hashlib.sha256(budget_source.read_bytes()).hexdigest(),
            "comparison_source_sha256": {
                "comparison-a.txt": hashlib.sha256(comparison_a.read_bytes()).hexdigest(),
                "comparison-b.txt": hashlib.sha256(comparison_b.read_bytes()).hexdigest(),
            },
            "qualification": qualification,
            "actual_frontend": frontend_summary,
            "contract": {"version": CURRENT_CONTRACT_VERSION, "tool_version": CURRENT_TOOL_CONTRACT_VERSION, "model_calls": 8, "tool_actions": 8, "reading_actions": 7, "source_bytes": 24000, "model_input_bytes": 96000},
            "limitations": [
                "deterministic local provider; not E-real",
                "Node Open-receipt boundary may intentionally stop at waiting_authorization if the existing grant contract does not authorize continuation",
                "Python scenario stops the worker between durable read boundaries; it is not a kill during source read execution",
                "existing_kb runs without external semantic embedding because that authorization flag is false; this is an existing local retrieval-policy integration check, not a semantic-quality claim",
            ],
        })
        if not all(checks.values()):
            raise RuntimeError("bounded_e_controlled_failed:" + ",".join(key for key, value in checks.items() if not value))
        print(evidence_dir)
        return 0
    except Exception as exc:
        _write(evidence_dir / "failure.json", {"type": type(exc).__name__, "message": str(exc), "created_at": datetime.now(timezone.utc).isoformat()})
        print(evidence_dir, file=sys.stderr)
        raise
    finally:
        for process in reversed(processes):
            fixture._terminate(process)
        subprocess.run(["docker", "rm", "-f", container], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for handle in handles:
            if not handle.closed: handle.close()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", action="store_true")
    parser.add_argument("--port", type=int, default=PORTS["provider"])
    parser.add_argument("--evidence-dir", type=Path)
    args = parser.parse_args()
    if args.provider:
        if args.evidence_dir is None: parser.error("--evidence-dir is required")
        _serve_provider(args.port, args.evidence_dir)
    else:
        raise SystemExit(main())
