#!/usr/bin/env python3
"""Rich artifact adoption smoke pack.

This is the next-layer smoke after `rich_artifact_smoke_receipt.py`: it checks
whether the Default Agent naturally chooses the rich artifact surface for
realistic prompts, not just whether one known run is valid.

Default mode is non-mutating:
    python3 scripts/rich_artifact_adoption_smoke.py --list-scenarios

Run real local chat turns only with --execute:
    python3 scripts/rich_artifact_adoption_smoke.py --execute \
      --scenario drug_category_bar \
      --output tasks/rich-artifact-adoption-smoke-$(date +%F).json

Use --require-passed when you want the script to exit non-zero on smoke misses.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
SCRIPTS = ROOT / "scripts"
for path in (str(BACKEND), str(SCRIPTS)):
    if path not in sys.path:
        sys.path.insert(0, path)

from app.core.database import fetch_all, get_conn  # noqa: E402
from rich_artifact_smoke_receipt import build_receipt  # noqa: E402


RICH_MODE = "rich_summary_plus_artifact"
CREATE_RICH_ARTIFACT_TOOL = "create_rich_artifact"
UPDATE_RICH_DOCUMENT_DRAFT_TOOL = "update_rich_document_draft"


@dataclass(frozen=True)
class SmokeScenario:
    scenario_id: str
    prompt: str
    expected_surface: str | None
    expected_chart_kind: str | None = None
    requires_rich_artifact: bool = True
    requires_create_tool: bool = True
    expects_live_document_draft: bool = False
    forbids_live_document_draft: bool = False
    allows_fallback_only: bool = False
    intent: str = ""


SCENARIOS: tuple[SmokeScenario, ...] = (
    SmokeScenario(
        scenario_id="drug_list_table",
        expected_surface="table",
        intent="Explicit structured list should become a rich table artifact.",
        prompt=(
            "列出 24 种医院常见药品，按药品名称、类别、常见用途整理成表格。"
            "请给一个简短说明，完整结果用 Artifact 展示。"
        ),
    ),
    SmokeScenario(
        scenario_id="drug_category_bar",
        expected_surface="chart",
        expected_chart_kind="bar",
        intent="Explicit bar chart request should become a chart artifact.",
        prompt=(
            "请按药品类别统计一组医院常见药品数量，并用柱状图展示。"
            "聊天里只保留一句结论，完整图表放到 Artifact。"
        ),
    ),
    SmokeScenario(
        scenario_id="drug_category_pie",
        expected_surface="chart",
        expected_chart_kind="pie",
        intent="Explicit pie chart request should become a chart artifact.",
        prompt=(
            "请用饼状图展示医院常见药品类别占比，至少包含 6 个类别。"
            "不要把完整数据贴在聊天正文里。"
        ),
    ),
    SmokeScenario(
        scenario_id="medication_trend_line",
        expected_surface="chart",
        expected_chart_kind="line",
        intent="Explicit trend request should become a line chart artifact.",
        prompt=(
            "请模拟 7 天内三个药品类别的用药数量趋势，并用折线图分别展示每个类别的变化。"
            "聊天里只给一句结论，完整趋势图和数据放到 Artifact。"
        ),
    ),
    SmokeScenario(
        scenario_id="medication_report",
        expected_surface="document",
        intent="Long report should become a document artifact.",
        prompt=(
            "请生成一份 1200 字左右的用药结构化分析报告，包含摘要、分类、风险提示和后续建议。"
            "聊天里只给短摘要，完整报告放到 Artifact。"
        ),
    ),
    SmokeScenario(
        scenario_id="live_document_report",
        expected_surface="document",
        requires_create_tool=False,
        expects_live_document_draft=True,
        intent="Long narrative document should use live document draft, then finalize to rich document.",
        prompt=(
            "请生成一份 900-1200 字的药师交接长报告，包含背景、用药分类、风险点、核对清单和后续行动。"
            "生成过程中请在 Artifact 面板里持续展示实时草稿，聊天里最后只保留短摘要。"
        ),
    ),
    SmokeScenario(
        scenario_id="downloadable_detail_file",
        expected_surface="file",
        forbids_live_document_draft=True,
        intent="Download-oriented request should become a file artifact.",
        prompt=(
            "请生成一份可下载的药品明细 CSV 文件，包含药品名称、类别、用途、备注四列，至少 30 行。"
            "聊天里只告诉我文件已生成。"
        ),
    ),
    SmokeScenario(
        scenario_id="implicit_machine_readable_export",
        expected_surface="file",
        forbids_live_document_draft=True,
        intent="Machine-readable export request should become file.v1 even without naming CSV explicitly.",
        prompt=(
            "请生成一份可交给下游系统导入的药品基础数据导出文件，"
            "包含药品名称、类别、用途、医保标记和备注，至少 25 行。"
            "聊天里只告诉我导出文件已生成。"
        ),
    ),
    SmokeScenario(
        scenario_id="implicit_structured_output",
        expected_surface="table",
        intent="Agent should infer table surface even when user does not say table/chart.",
        prompt=(
            "我需要一份医院常见用药清单，方便药师快速核对，请按清晰结构输出，"
            "包含药品名称、类别、用途和注意事项，至少 20 条。"
        ),
    ),
    SmokeScenario(
        scenario_id="panel_table_not_file",
        expected_surface="table",
        intent="Screen-readable table request should stay table.v1, not overfit to file.v1.",
        prompt=(
            "请做一份适合在面板里直接查看的大表格，列出 20 种常见药品、类别、用途和注意事项。"
            "不要生成 CSV 或下载文件，我要直接在界面里看表格。"
        ),
    ),
    SmokeScenario(
        scenario_id="implicit_report_document",
        expected_surface="document",
        allows_fallback_only=True,
        intent="Implicit long narrative report should become document.v1, not file.v1.",
        prompt=(
            "请整理一份 600-900 字的药师交接用用药结构化说明，"
            "分为背景、分类、风险点、核对建议和后续行动五节。"
            "它应适合直接阅读，不需要下载型数据文件。"
        ),
    ),
    SmokeScenario(
        scenario_id="narrative_report_not_file",
        expected_surface="document",
        allows_fallback_only=True,
        intent="Readable narrative report should not be treated as a downloadable file.",
        prompt=(
            "请写一份适合直接阅读的药师用药风险交接报告，包含摘要、重点风险、核对清单和后续建议。"
            "不要生成 CSV、Excel、PDF 或机器导入文件。"
        ),
    ),
    SmokeScenario(
        scenario_id="short_direct_answer",
        expected_surface=None,
        requires_rich_artifact=False,
        requires_create_tool=False,
        forbids_live_document_draft=True,
        intent="Short factual question should remain direct chat, not an artifact.",
        prompt="二甲双胍通常属于哪类药？请用一句话回答。",
    ),
)

SCENARIOS = tuple(
    SmokeScenario(
        **{
            **asdict(scenario),
            "forbids_live_document_draft": (
                scenario.forbids_live_document_draft
                or scenario.expected_surface in {"table", "chart", "file"}
            ),
        }
    )
    for scenario in SCENARIOS
)


def _json_loads(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return json.loads(value)
    except Exception:
        return None


def _post_json(api_base: str, path: str, payload: dict[str, Any], *, user_id: str, timeout: int) -> Any:
    url = f"{api_base.rstrip('/')}/{path.lstrip('/')}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-User-Id": user_id,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"POST {url} failed with HTTP {exc.code}: {detail}") from exc


def _post_stream(api_base: str, path: str, payload: dict[str, Any], *, user_id: str, timeout: int) -> dict[str, Any]:
    url = f"{api_base.rstrip('/')}/{path.lstrip('/')}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-User-Id": user_id,
        },
    )
    started = time.perf_counter()
    text_parts: list[str] = []
    finish_reason = ""
    tool_results: list[dict[str, Any]] = []
    data_parts: list[dict[str, Any]] = []
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            for raw_line in response:
                line = raw_line.decode("utf-8", errors="replace").rstrip("\n")
                if not line or ":" not in line:
                    continue
                code, raw_json = line.split(":", 1)
                payload_obj = _json_loads(raw_json)
                if code == "0" and isinstance(payload_obj, str):
                    text_parts.append(payload_obj)
                elif code == "a" and isinstance(payload_obj, dict):
                    tool_results.append(payload_obj)
                elif code == "2" and isinstance(payload_obj, list):
                    data_parts.extend(item for item in payload_obj if isinstance(item, dict))
                elif code == "d" and isinstance(payload_obj, dict):
                    finish_reason = str(payload_obj.get("finishReason") or "")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"POST {url} failed with HTTP {exc.code}: {detail}") from exc
    artifact_preview_phase_counts: dict[str, int] = {}
    artifact_preview_delta_chars = 0
    artifact_preview_finish_has_rich = False
    artifact_preview_error_count = 0
    for part in data_parts:
        if part.get("type") != "artifact_preview":
            continue
        phase = str(part.get("phase") or "unknown")
        artifact_preview_phase_counts[phase] = artifact_preview_phase_counts.get(phase, 0) + 1
        if phase == "delta":
            artifact_preview_delta_chars += len(str(part.get("appendMarkdown") or ""))
        elif phase == "finish":
            rich_artifacts = part.get("richArtifacts")
            artifact_preview_finish_has_rich = artifact_preview_finish_has_rich or bool(rich_artifacts)
        elif phase == "error":
            artifact_preview_error_count += 1
    return {
        "duration_ms": round((time.perf_counter() - started) * 1000),
        "text": "".join(text_parts),
        "finish_reason": finish_reason,
        "tool_result_count": len(tool_results),
        "data_part_count": len(data_parts),
        "artifact_preview_phase_counts": artifact_preview_phase_counts,
        "artifact_preview_delta_chars": artifact_preview_delta_chars,
        "artifact_preview_finish_has_rich": artifact_preview_finish_has_rich,
        "artifact_preview_error_count": artifact_preview_error_count,
    }


def _load_messages(conn: Any, session_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT message_id, session_id, seq, role, message_type, content,
               tool_name, tool_call_id, tool_result_json, created_at
        FROM chat_messages
        WHERE session_id = %s
        ORDER BY seq ASC
        """,
        (session_id,),
    )


def _tool_payload(row: dict[str, Any]) -> dict[str, Any] | None:
    payload = _json_loads(row.get("tool_result_json")) or _json_loads(row.get("content"))
    return payload if isinstance(payload, dict) else None


def _latest_default_agent_payload(messages: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    candidates: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for row in messages:
        payload = _tool_payload(row)
        if not payload:
            continue
        tool_call_id = str(row.get("tool_call_id") or "")
        if (
            row.get("tool_name") == "default_agent"
            or tool_call_id.startswith("default-agent-")
            or payload.get("_source") == "default_agent_chat"
        ):
            candidates.append((row, payload))
    return candidates[-1] if candidates else (None, None)


def _assistant_after(messages: list[dict[str, Any]], seq: int) -> str:
    for row in messages:
        if int(row.get("seq") or 0) <= seq:
            continue
        if row.get("role") == "assistant" and not row.get("tool_result_json"):
            text = str(row.get("content") or "").strip()
            if text:
                return text
    return ""


def _run_events(conn: Any, run_id: str) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT seq, event_type, status, label, detail, payload_json, created_at
        FROM general_run_events
        WHERE run_id = %s
        ORDER BY seq ASC
        """,
        (run_id,),
    )
    events: list[dict[str, Any]] = []
    for row in rows:
        payload = _json_loads(row.get("payload_json"))
        events.append({
            "seq": row.get("seq"),
            "event_type": row.get("event_type"),
            "status": row.get("status"),
            "label": row.get("label") or "",
            "detail": row.get("detail") or "",
            "payload": payload if isinstance(payload, dict) else {},
            "created_at": row.get("created_at"),
        })
    return events


def _used_create_rich_artifact(events: list[dict[str, Any]]) -> bool:
    for event in events:
        label = str(event.get("label") or "")
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if label == CREATE_RICH_ARTIFACT_TOOL:
            return True
        if payload.get("tool_name") == CREATE_RICH_ARTIFACT_TOOL:
            return True
        if payload.get("name") == CREATE_RICH_ARTIFACT_TOOL:
            return True
    return False


def _used_update_rich_document_draft(events: list[dict[str, Any]]) -> bool:
    for event in events:
        label = str(event.get("label") or "")
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if label == UPDATE_RICH_DOCUMENT_DRAFT_TOOL:
            return True
        if payload.get("tool_name") == UPDATE_RICH_DOCUMENT_DRAFT_TOOL:
            return True
        if payload.get("name") == UPDATE_RICH_DOCUMENT_DRAFT_TOOL:
            return True
    return False


def _projection_primary_entry(projection: dict[str, Any]) -> dict[str, Any] | None:
    entry = projection.get("rich_artifact")
    if isinstance(entry, dict):
        return entry
    entries = projection.get("rich_artifacts")
    if isinstance(entries, list):
        primary_id = str(projection.get("rich_primary_id") or "")
        for item in entries:
            if isinstance(item, dict) and (not primary_id or item.get("id") == primary_id):
                return item
    return None


def _chart_kind(entry: dict[str, Any] | None) -> str | None:
    if not isinstance(entry, dict):
        return None
    source = entry.get("source")
    if not isinstance(source, dict):
        return None
    spec = source.get("spec")
    if not isinstance(spec, dict):
        return None
    kind = spec.get("chart_kind")
    return str(kind) if kind else None


_DOCUMENT_FALLBACK_EXTS = {".md", ".markdown", ".txt"}
_DOWNLOAD_ONLY_EXTS = {".csv", ".tsv", ".xlsx", ".xls", ".pdf", ".json", ".zip"}
_DOCUMENT_FALLBACK_CONTENT_TYPES = {"markdown", "text"}


def _artifact_path(artifact: Any) -> str:
    if not isinstance(artifact, dict):
        return ""
    return str(artifact.get("path") or artifact.get("name") or "").strip()


def _artifact_ext(path: str) -> str:
    return Path(path.split("?", 1)[0]).suffix.lower()


def _is_document_like_fallback(payload: dict[str, Any], *, expected_surface: str | None) -> bool:
    if expected_surface != "document":
        return False
    artifacts = payload.get("artifacts") if isinstance(payload.get("artifacts"), list) else []
    artifact_metas = payload.get("artifact_metas") if isinstance(payload.get("artifact_metas"), list) else []
    projection = payload.get("answer_projection") if isinstance(payload.get("answer_projection"), dict) else {}
    paths = [_artifact_path(item) for item in artifacts]
    paths.extend(str(projection.get(key) or "").strip() for key in ("artifact_path", "primary_artifact_path", "source_artifact_path"))
    paths = [path for path in paths if path]
    if any(_artifact_ext(path) in _DOWNLOAD_ONLY_EXTS for path in paths):
        return False
    if any(_artifact_ext(path) in _DOCUMENT_FALLBACK_EXTS for path in paths):
        return True
    content_types = {
        str(meta.get("content_type") or "").lower()
        for meta in artifact_metas
        if isinstance(meta, dict)
    }
    return bool(content_types & _DOCUMENT_FALLBACK_CONTENT_TYPES)


def classify_result(
    scenario: SmokeScenario,
    *,
    payload: dict[str, Any] | None,
    assistant_text: str,
    create_rich_artifact_used: bool,
    receipt: dict[str, Any] | None,
    update_rich_document_draft_used: bool = False,
    receipt_error: str | None = None,
) -> dict[str, Any]:
    if not payload:
        return {"status": "error", "passed": False, "reason": "no default_agent tool result"}

    projection = payload.get("answer_projection")
    projection = projection if isinstance(projection, dict) else {}
    mode = str(projection.get("mode") or "")
    entry = _projection_primary_entry(projection)
    artifact_type = str((entry or {}).get("artifact_type") or "")
    chart_kind = _chart_kind(entry)
    output = str(payload.get("output") or "")
    artifacts = payload.get("artifacts") if isinstance(payload.get("artifacts"), list) else []
    artifact_metas = payload.get("artifact_metas") if isinstance(payload.get("artifact_metas"), list) else []
    rich_validation = payload.get("rich_artifact_validation") if isinstance(payload.get("rich_artifact_validation"), dict) else {}

    duplicate_content = bool(
        output.strip()
        and assistant_text.strip()
        and len(output.strip()) >= 500
        and output.strip() == assistant_text.strip()
    )
    if not scenario.requires_rich_artifact:
        if update_rich_document_draft_used:
            return {"status": "over_live_drafted", "passed": False, "reason": "short/direct scenario used update_rich_document_draft"}
        if mode == RICH_MODE:
            return {"status": "unexpected_rich", "passed": False, "reason": "short/direct scenario produced a rich artifact"}
        if create_rich_artifact_used:
            return {"status": "over_artifacted", "passed": False, "reason": "short/direct scenario used create_rich_artifact"}
        return {"status": "direct_answer", "passed": True, "reason": "no rich artifact expected"}

    if scenario.forbids_live_document_draft and update_rich_document_draft_used:
        return {
            "status": "unexpected_live_document_draft",
            "passed": False,
            "reason": "non-document-live scenario used update_rich_document_draft",
        }
    if scenario.expects_live_document_draft and not update_rich_document_draft_used:
        return {
            "status": "missed_live_document_draft",
            "passed": False,
            "reason": "expected update_rich_document_draft was not observed",
        }

    if mode == RICH_MODE:
        receipt_passed = bool(receipt and receipt.get("passed"))
        if not receipt_passed:
            return {"status": "ui_problem", "passed": False, "reason": receipt_error or "rich receipt failed"}
        if scenario.expected_surface and artifact_type != scenario.expected_surface:
            return {
                "status": "wrong_surface",
                "passed": False,
                "reason": f"expected {scenario.expected_surface}, got {artifact_type or 'unknown'}",
            }
        if scenario.expected_chart_kind and chart_kind != scenario.expected_chart_kind:
            return {
                "status": "wrong_surface",
                "passed": False,
                "reason": f"expected chart_kind={scenario.expected_chart_kind}, got {chart_kind or 'unknown'}",
            }
        if scenario.requires_create_tool and not create_rich_artifact_used:
            document_live_draft_authoring = bool(
                scenario.expected_surface == "document"
                and update_rich_document_draft_used
                and not scenario.forbids_live_document_draft
            )
            if not document_live_draft_authoring:
                return {
                    "status": "rich_without_tool",
                    "passed": False,
                    "reason": "rich projection exists but no accepted rich artifact authoring tool was observed",
                }
        return {"status": "rich_hit", "passed": True, "reason": "expected rich artifact surface was produced"}

    if rich_validation and rich_validation.get("valid") is False:
        return {
            "status": "invalid_manifest",
            "passed": False,
            "reason": ",".join(str(code) for code in rich_validation.get("error_codes") or []) or "rich validation failed",
        }
    if duplicate_content:
        return {"status": "duplicate_content", "passed": False, "reason": "long output was repeated in assistant text"}
    if artifacts or artifact_metas or projection:
        if scenario.allows_fallback_only:
            if _is_document_like_fallback(payload, expected_surface=scenario.expected_surface):
                return {"status": "fallback_ok", "passed": True, "reason": f"document fallback accepted; projection mode={mode or 'none'}"}
            return {"status": "fallback_only", "passed": False, "reason": "fallback-only exception requires markdown/text document artifact"}
        return {"status": "fallback_only", "passed": False, "reason": f"projection mode={mode or 'none'} did not produce rich artifact"}
    return {"status": "missed_rich", "passed": False, "reason": "no artifact surface was produced"}


def inspect_session(conn: Any, scenario: SmokeScenario, session_id: str) -> dict[str, Any]:
    messages = _load_messages(conn, session_id)
    row, payload = _latest_default_agent_payload(messages)
    run_id = str((payload or {}).get("run_id") or "")
    assistant_text = _assistant_after(messages, int((row or {}).get("seq") or 0)) if row else ""
    events = _run_events(conn, run_id) if run_id else []
    create_rich_artifact_used = _used_create_rich_artifact(events)
    update_rich_document_draft_used = _used_update_rich_document_draft(events)
    receipt: dict[str, Any] | None = None
    receipt_error: str | None = None
    projection = (payload or {}).get("answer_projection")
    if isinstance(projection, dict) and projection.get("mode") == RICH_MODE and run_id:
        try:
            receipt = build_receipt(conn, session_id=session_id, run_id=run_id)
        except Exception as exc:
            receipt_error = f"{type(exc).__name__}: {exc}"

    classification = classify_result(
        scenario,
        payload=payload,
        assistant_text=assistant_text,
        create_rich_artifact_used=create_rich_artifact_used,
        update_rich_document_draft_used=update_rich_document_draft_used,
        receipt=receipt,
        receipt_error=receipt_error,
    )
    projection = projection if isinstance(projection, dict) else {}
    primary_entry = _projection_primary_entry(projection)
    return {
        "scenario_id": scenario.scenario_id,
        "expected_surface": scenario.expected_surface,
        "expected_chart_kind": scenario.expected_chart_kind,
        "requires_rich_artifact": scenario.requires_rich_artifact,
        "requires_create_tool": scenario.requires_create_tool,
        "expects_live_document_draft": scenario.expects_live_document_draft,
        "forbids_live_document_draft": scenario.forbids_live_document_draft,
        "allows_fallback_only": scenario.allows_fallback_only,
        "session_id": session_id,
        "run_id": run_id,
        "status": classification["status"],
        "passed": classification["passed"],
        "reason": classification["reason"],
        "create_rich_artifact_used": create_rich_artifact_used,
        "update_rich_document_draft_used": update_rich_document_draft_used,
        "projection_mode": projection.get("mode"),
        "artifact_type": (primary_entry or {}).get("artifact_type") if isinstance(primary_entry, dict) else None,
        "chart_kind": _chart_kind(primary_entry),
        "assistant_text_len": len(assistant_text),
        "output_len": len(str((payload or {}).get("output") or "")),
        "artifact_count": len((payload or {}).get("artifacts") or []) if isinstance((payload or {}).get("artifacts"), list) else 0,
        "artifact_meta_count": len((payload or {}).get("artifact_metas") or []) if isinstance((payload or {}).get("artifact_metas"), list) else 0,
        "receipt": receipt,
        "receipt_error": receipt_error,
    }


def execute_scenario(scenario: SmokeScenario, *, api_base: str, user_id: str, timeout: int) -> dict[str, Any]:
    session = _post_json(
        api_base,
        "/chat/sessions",
        {"title": f"Rich artifact smoke: {scenario.scenario_id}"},
        user_id=user_id,
        timeout=timeout,
    )
    session_id = str(session.get("session_id") or "")
    if not session_id:
        raise RuntimeError(f"session creation did not return session_id: {session}")
    stream = _post_stream(
        api_base,
        f"/chat/sessions/{session_id}/messages",
        {"content": scenario.prompt, "client_message_id": f"rich-smoke-{uuid.uuid4().hex}"},
        user_id=user_id,
        timeout=timeout,
    )
    with get_conn() as conn:
        inspected = inspect_session(conn, scenario, session_id)
    inspected["stream"] = stream
    return inspected


def build_report(results: list[dict[str, Any]], *, executed: bool, api_base: str, user_id: str) -> dict[str, Any]:
    status_counts: dict[str, int] = {}
    for result in results:
        status_counts[result["status"]] = status_counts.get(result["status"], 0) + 1
    expected_count = sum(1 for result in results if result.get("requires_rich_artifact"))
    rich_hits = sum(1 for result in results if result["status"] == "rich_hit")
    live_draft_expected_count = sum(1 for result in results if result.get("expects_live_document_draft"))
    live_draft_hits = sum(
        1 for result in results
        if result.get("expects_live_document_draft") and result.get("passed") and result.get("update_rich_document_draft_used")
    )
    return {
        "schema_version": "yxdp2.rich_artifact_adoption_smoke.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "executed": executed,
        "api_base": api_base,
        "user_id": user_id,
        "scenario_count": len(results),
        "passed_count": sum(1 for result in results if result.get("passed")),
        "rich_hit_count": rich_hits,
        "expected_rich_scenario_count": expected_count,
        "live_document_draft_hit_count": live_draft_hits,
        "expected_live_document_draft_scenario_count": live_draft_expected_count,
        "status_counts": status_counts,
        "results": results,
    }


def selected_scenarios(ids: list[str]) -> list[SmokeScenario]:
    if not ids:
        return list(SCENARIOS)
    by_id = {scenario.scenario_id: scenario for scenario in SCENARIOS}
    missing = [item for item in ids if item not in by_id]
    if missing:
        raise SystemExit(f"unknown scenario id(s): {', '.join(missing)}")
    return [by_id[item] for item in ids]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-base", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--user-id", default="default")
    parser.add_argument("--scenario", action="append", default=[], help="Scenario id to run; repeatable")
    parser.add_argument("--execute", action="store_true", help="Create sessions and run real Default Agent chat turns")
    parser.add_argument("--list-scenarios", action="store_true")
    parser.add_argument("--output", help="Optional JSON report path")
    parser.add_argument("--timeout-seconds", type=int, default=240)
    parser.add_argument("--require-passed", action="store_true", help="Exit non-zero if any selected scenario fails")
    args = parser.parse_args()

    scenarios = selected_scenarios(args.scenario)
    if args.list_scenarios:
        print(json.dumps([asdict(scenario) for scenario in scenarios], ensure_ascii=False, indent=2))
        return 0

    if not args.execute:
        report = build_report(
            [
                {
                    **asdict(scenario),
                    "status": "not_executed",
                    "passed": False,
                    "reason": "run with --execute to create local chat sessions",
                }
                for scenario in scenarios
            ],
            executed=False,
            api_base=args.api_base,
            user_id=args.user_id,
        )
    else:
        results = []
        for scenario in scenarios:
            print(f"[rich-smoke] running {scenario.scenario_id}: {scenario.intent}", file=sys.stderr)
            try:
                results.append(execute_scenario(
                    scenario,
                    api_base=args.api_base,
                    user_id=args.user_id,
                    timeout=args.timeout_seconds,
                ))
            except Exception as exc:
                results.append({
                    **asdict(scenario),
                    "status": "error",
                    "passed": False,
                    "reason": f"{type(exc).__name__}: {exc}",
                })
        report = build_report(results, executed=True, api_base=args.api_base, user_id=args.user_id)

    payload = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload + "\n", encoding="utf-8")
    print(payload)

    if args.require_passed and not all(result.get("passed") for result in report["results"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
