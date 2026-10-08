from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import logging
import threading

from app.core.config import get_settings
from app.core.private_file_sources import exclude_private_source_channels
from app.core.database import dumps_json, execute, fetch_all, fetch_one, get_conn, loads_json, utc_now_iso
from app.core.storage import (
    FileResolverError,
    STORAGE_BACKEND_LOCAL,
    STORAGE_BACKEND_VIRTUAL,
    StorageKeyError,
    require_local_path,
    resolver_error_code,
)
from app.graph.evidence_utils import is_valid_evidence_item, normalize_evidence_source_scope
from app.graph.profile_router import route_by_profile, run_engine_workflow
from app.graph.progress import ProgressCallback, ProgressEvent, cleanup, push_complete, push_error, push_event
from app.graph.state import GraphState
from app.schemas.reviews import CreateReviewRequest, PatientContext, RuntimeOptions
from app.services.launch_input_validator import validate_launch_input_files
from app.services.launch_contract_service import infer_launch_contract
from app.services.chart_qc_0519_result_policy import normalize_chart_qc_0519_public_detail
from app.services.review_run_event_service import append_review_run_event, record_review_cancelled_broadcast
from app.services.trace_view_service import (
    PHASE1_TRACE_VERSION,
    build_review_run_trace_payload,
    parse_review_run_trace_view,
)
from app.services.visibility_policy import visibility_where

_logger = logging.getLogger(__name__)


_TERMINAL_REVIEW_STATUSES = {"success", "failed", "blocked", "cancelled", "partial_failed"}
_SELECTED_SKILL_SNAPSHOT_SCHEMA_VERSION = "v1"
_SNAPSHOT_V1_REQUIRED_RUNTIME_ADAPTERS = {"clinical_table_batch", "clinical_prescription_json"}
_ABORT_REVIEW_POOL_CACHE: dict[str, Any] = {}
_ABORT_REVIEW_POOL_LOCK: asyncio.Lock | None = None


class SnapshotSchemaError(ValueError):
    """Raised when a retry cannot safely inherit the frozen selected skill snapshot."""


def _validate_review_launch_input(
    conn: Any,
    payload: CreateReviewRequest,
    *,
    selected_skill_ids: list[str],
    case_id_override: Optional[str] = None,
) -> None:
    validate_launch_input_files(
        conn,
        skill_ids=selected_skill_ids,
        file_ids=list(payload.file_ids or []),
        case_id=case_id_override,
    )


def _get_abort_review_pool_lock() -> asyncio.Lock:
    global _ABORT_REVIEW_POOL_LOCK
    if _ABORT_REVIEW_POOL_LOCK is None:
        _ABORT_REVIEW_POOL_LOCK = asyncio.Lock()
    return _ABORT_REVIEW_POOL_LOCK


def _progress_event_dict(event: ProgressEvent | dict[str, Any]) -> dict[str, Any]:
    if isinstance(event, ProgressEvent):
        return event.to_dict()
    return dict(event or {})


def _append_review_progress_event(conn: Any, run_id: str, event: ProgressEvent | dict[str, Any]) -> dict[str, Any]:
    event_dict = _progress_event_dict(event)
    return append_review_run_event(
        conn,
        run_id,
        event_type=str(event_dict.get("type") or event_dict.get("status") or "progress"),
        status=str(event_dict.get("status") or "progress"),
        label=str(event_dict.get("label") or event_dict.get("node") or ""),
        detail=str(event_dict.get("detail") or ""),
        payload=event_dict,
    )


def _append_review_terminal_event(
    conn: Any,
    run_id: str,
    *,
    event_type: str,
    status: str,
    label: str,
    detail: str = "",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    event_payload = {
        "type": event_type,
        "status": status,
        "node": "__terminal__",
        "label": label,
    }
    if detail:
        event_payload["detail"] = detail
    if payload:
        event_payload.update(payload)
    return append_review_run_event(
        conn,
        run_id,
        event_type=event_type,
        status=status,
        label=label,
        detail=detail,
        payload=event_payload,
    )


def claim_review_run_for_execution(conn: Any, run_id: str) -> dict[str, Any]:
    """Atomically claim a queued review run for execution.

    Returns a small status payload:
    - claimed=True  -> caller now owns execution and status is committed as running
    - claimed=False -> run was already claimed/finished/missing; caller should skip
    """
    started_at = utc_now_iso()
    claimed = fetch_one(
        conn,
        """
        UPDATE review_runs
        SET status = %s,
            started_at = %s,
            ended_at = NULL,
            duration_ms = NULL
        WHERE run_id = %s
          AND status = %s
          AND cancel_requested_at IS NULL
        RETURNING status, engine_profile, started_at, run_purpose
        """,
        ("running", started_at, run_id, "queued"),
    )
    if claimed:
        conn.commit()
        return {
            "claimed": True,
            "status": "running",
            "engine_profile": claimed.get("engine_profile"),
            "started_at": claimed.get("started_at"),
            "run_purpose": claimed.get("run_purpose") or "production_review",
        }

    current = fetch_one(
        conn,
        "SELECT status, engine_profile, started_at, run_purpose FROM review_runs WHERE run_id = %s",
        (run_id,),
    )
    return {
        "claimed": False,
        "status": str((current or {}).get("status") or "missing"),
        "engine_profile": (current or {}).get("engine_profile"),
        "started_at": (current or {}).get("started_at"),
        "run_purpose": (current or {}).get("run_purpose") or "production_review",
    }


async def _enqueue_review_workflow_job(redis_url: str, run_id: str, *, job_id: str | None = None) -> None:
    from arq.connections import create_pool, RedisSettings

    redis = await create_pool(RedisSettings.from_dsn(redis_url))
    try:
        await redis.enqueue_job("run_review_workflow", run_id, _job_id=job_id or run_id)
    finally:
        close_coro = getattr(redis, "aclose", None)
        if close_coro is not None:
            await close_coro()
        else:
            await redis.close()


async def _abort_review_workflow_job(redis_url: str, run_id: str) -> bool:
    from arq.connections import create_pool, RedisSettings
    from arq.constants import default_queue_name
    from arq.jobs import Job

    lock = _get_abort_review_pool_lock()
    async with lock:
        redis = _ABORT_REVIEW_POOL_CACHE.get(redis_url)
        if redis is None:
            redis = await create_pool(RedisSettings.from_dsn(redis_url))
            _ABORT_REVIEW_POOL_CACHE[redis_url] = redis

    job = Job(run_id, redis, _queue_name=default_queue_name)
    try:
        return await job.abort(timeout=0)
    except TimeoutError:
        return False
    except Exception as exc:
        _logger.info("abort_job best-effort failed for %s: %s", run_id, exc)
        return False


def _mark_review_run_failed(
    run_id: str,
    error_text: str,
    *,
    error_stage: str,
    only_if_status: str | None = None,
) -> None:
    """Persist a failed review status via a fresh connection.

    Leave `only_if_status` unset for execution paths that already own the run.
    Pass it for looser/racy paths such as enqueue fallback, where we should only
    downgrade a row from a specific prior state.
    """
    message = str(error_text or "review_failed")[:500]
    trace_payload = build_review_run_trace_payload(
        errors=[message],
        error_stage=error_stage,
    )
    sql = """
        UPDATE review_runs
        SET status = %s,
            error_text = %s,
            trace_json = %s,
            trace_version = %s,
            ended_at = %s
        WHERE run_id = %s
    """
    params: list[Any] = [
        "failed",
        message,
        dumps_json(trace_payload) if trace_payload is not None else None,
        PHASE1_TRACE_VERSION if trace_payload is not None else None,
        utc_now_iso(),
        run_id,
    ]
    if only_if_status:
        sql += " AND status = %s"
        params.append(only_if_status)

    with get_conn() as conn:
        execute(conn, sql, tuple(params))
        conn.commit()


def _mark_review_run_enqueue_failed(run_id: str, error_text: str, *, only_if_status: str = "queued") -> None:
    _mark_review_run_failed(
        run_id,
        error_text,
        error_stage="enqueue",
        only_if_status=only_if_status,
    )


def _log_review_enqueue_failure(run_id: str, exc: Exception, *, only_if_status: str = "queued") -> None:
    _logger.exception("Failed to enqueue review workflow for run_id=%s", run_id, exc_info=exc)
    try:
        _mark_review_run_enqueue_failed(run_id, str(exc), only_if_status=only_if_status)
    except Exception:
        _logger.exception("Failed to persist enqueue failure for run_id=%s", run_id)


def _consume_review_enqueue_result(done_task: Any) -> None:
    try:
        done_task.result()
    except BaseException as exc:
        import asyncio as _asyncio
        if isinstance(exc, _asyncio.CancelledError):
            return
        if not getattr(exc, "_review_enqueue_logged", False):
            _logger.exception("enqueue done callback double-failure")


def janitor_cleanup_stale_review_runs(
    conn: Any | None = None,
    *,
    max_age_minutes: int = 40,
    max_enqueue_minutes: int = 5,
) -> int:
    """Mark stale enqueueing/queued/running review runs as failed during startup recovery."""
    if conn is None:
        with get_conn() as managed_conn:
            cleaned = janitor_cleanup_stale_review_runs(
                managed_conn,
                max_age_minutes=max_age_minutes,
                max_enqueue_minutes=max_enqueue_minutes,
            )
            managed_conn.commit()
            return cleaned

    now_dt = datetime.now(timezone.utc)
    running_cutoff_iso = (now_dt - timedelta(minutes=max_age_minutes)).isoformat()
    enqueue_cutoff_iso = (now_dt - timedelta(minutes=max_enqueue_minutes)).isoformat()
    stale_rows = fetch_all(
        conn,
        """SELECT run_id,
                  status,
                  COALESCE(enqueued_at, started_at::timestamptz, created_at::timestamptz) AS activity_at
           FROM review_runs
           WHERE (
                status = 'enqueueing'
                AND COALESCE(created_at::timestamptz, started_at::timestamptz, enqueued_at) < %s::timestamptz
           ) OR (
                status IN ('queued', 'running')
                AND COALESCE(enqueued_at, started_at::timestamptz, created_at::timestamptz) < %s::timestamptz
           )""",
        (enqueue_cutoff_iso, running_cutoff_iso),
    )
    if not stale_rows:
        return 0

    now = utc_now_iso()
    cleaned = 0
    for row in stale_rows:
        run_id = str(row.get("run_id") or "").strip()
        if not run_id:
            continue
        status = str(row.get("status") or "").strip() or "running"
        if status == "enqueueing":
            reason = f"stale review run auto-recovered after {max_enqueue_minutes}m enqueue timeout"
            event_label = "排队超时"
            event_payload = {"error_stage": "startup_recovery", "max_enqueue_minutes": max_enqueue_minutes}
        else:
            reason = f"stale review run auto-recovered after {max_age_minutes}m timeout"
            event_label = "运行已过期"
            event_payload = {"error_stage": "startup_recovery", "max_age_minutes": max_age_minutes}
        trace_payload = build_review_run_trace_payload(
            errors=[reason],
            error_stage="startup_recovery",
        )
        result = conn.execute(
            """UPDATE review_runs
               SET status = 'failed',
                   error_text = COALESCE(error_text, %s),
                   trace_json = COALESCE(trace_json, %s),
                   trace_version = CASE WHEN trace_json IS NULL THEN %s ELSE trace_version END,
                   ended_at = COALESCE(ended_at, %s)
               WHERE run_id = %s
                 AND status = %s""",
            (
                reason[:500],
                dumps_json(trace_payload) if trace_payload is not None else None,
                PHASE1_TRACE_VERSION if trace_payload is not None else None,
                now,
                run_id,
                status,
            ),
        )
        if int(getattr(result, "rowcount", 0) or 0) <= 0:
            continue
        conn.execute(
            """UPDATE qc_run
               SET status = 'failed',
                   error_text = COALESCE(error_text, %s),
                   completed_at = COALESCE(completed_at, %s)
               WHERE review_run_id = %s
                 AND is_active = TRUE
                 AND status IN ('pending', 'running')""",
            (reason[:500], now, run_id),
        )
        _append_review_terminal_event(
            conn,
            run_id,
            event_type="error",
            status="failed",
            label=event_label,
            detail=reason,
            payload=event_payload,
        )
        _logger.warning("Janitor marked stale review run as failed: %s", run_id)
        cleaned += 1
    conn.commit()
    return cleaned


def _extract_medication_name(
    trigger_conditions: "dict | list[str]",
    *,
    reasoning_path: str | None = None,
    recommendation: str | None = None,
) -> str | None:
    # ---- dict format (new structured trigger_conditions) ----
    if isinstance(trigger_conditions, dict):
        target_meds = trigger_conditions.get("target_medications")
        if target_meds and isinstance(target_meds, list) and len(target_meds) > 0:
            return str(target_meds[0]).strip() or None
        med_text = trigger_conditions.get("target_medication_text")
        if med_text and str(med_text).strip():
            return str(med_text).strip()
        title = trigger_conditions.get("title")
        if title and str(title).strip():
            return str(title).strip()
        # fall through to reasoning/recommendation heuristic below

    # ---- list[dict] format (reasoning_units checkpoints) ----
    if isinstance(trigger_conditions, list) and trigger_conditions and isinstance(trigger_conditions[0], dict):
        pass  # no medication info in checkpoint format, fall through

    # ---- list[str] format (legacy) ----
    elif isinstance(trigger_conditions, list):
        for raw in trigger_conditions:
            text = str(raw or "")
            related = re.search(r"(?:关联用药|目标用药)\s*[=:：]\s*([^\n；;]+)", text)
            if related:
                values = [part.strip() for part in re.split(r"[、,，/]", related.group(1)) if part.strip()]
                if values:
                    return values[0]

        for raw in trigger_conditions:
            text = str(raw or "")
            match = re.search(r"(?:病历用药|用药)\s*[=:：]\s*([^\s；;，,]+)", text)
            if match:
                value = match.group(1).strip()
                if value:
                    return value

        for raw in trigger_conditions:
            text = str(raw or "")
            checkpoint = re.search(r"(?:检查点|条件)\s*[=:：]\s*([^\n；;]{2,80})", text)
            if checkpoint:
                value = checkpoint.group(1).strip()
                if value:
                    return value

    merged = f"{reasoning_path or ''} {recommendation or ''}"
    match = re.search(r"[\"]([^\"]{1,24})[\"]", merged)
    if match:
        candidate = match.group(1).strip()
        if re.search(r"[\u4e00-\u9fffA-Za-z]", candidate):
            return candidate
    return None


def _finding_type_text(finding_type: str, medication_name: str | None) -> str:
    target = medication_name or "该检查点"
    if finding_type in ("ok", "reasonable"):
        return f"{target}：判定为合理"
    if finding_type in ("issue", "unreasonable"):
        return f"{target}：判定为不合理"
    if finding_type == "needs_plan":
        return f"{target}：当前证据不足以完全定性，暂列待核验"
    # to_verify / insufficient / insufficient_info / unknown → unified insufficient
    return f"{target}：当前信息不足，无法完成有效判断"


# ── Read-only semantic mismatch check (PR1-R2) ──
_STRONG_ISSUE_WORDS = re.compile(
    r"(判定不合理|判定为不合理|明确不合理|禁忌冲突|禁忌症冲突|明确不推荐|"
    r"严重冲突|用药错误|方案错误|必须停用|立即停药)"
)
_INSUFFICIENT_WORDS = re.compile(
    r"(信息不足无法判定|无法判定|证据不足以定性|缺乏.*判定依据|"
    r"现有信息不足|无法确定是否合理|尚无法判定)"
)


def _check_semantic_mismatch(finding: dict) -> str | None:
    """Read-only check: detect label vs text semantic conflict. Returns warning text or None."""
    ft = str(finding.get("finding_type") or "").lower()
    reasoning = str(finding.get("reasoning_path") or "")
    recommendation = str(finding.get("recommendation") or "")
    combined = f"{reasoning} {recommendation}"

    if ft == "needs_plan" and _STRONG_ISSUE_WORDS.search(combined):
        return "文案含强不合理判定语义，与待核验标签可能存在冲突"
    if ft == "issue" and _INSUFFICIENT_WORDS.search(combined):
        return "文案含信息不足语义，与不合理标签可能存在冲突"
    return None


def _format_evidence_ref(evidence: dict) -> str:
    source_scope = normalize_evidence_source_scope(evidence)
    source_label = "指南" if source_scope == "kb" else "病历" if source_scope == "case" else "证据"
    doc_title = str(evidence.get("doc_title") or "unknown")
    page = evidence.get("page_no")
    paragraph = str(evidence.get("paragraph_id") or "").strip()
    page_part = f"p.{page}" if page is not None else "p.-"
    para_part = f" {paragraph}" if paragraph else ""
    quote = " ".join(str(evidence.get("quote_text") or "").split())
    if len(quote) > 36:
        quote = quote[:36] + "..."
    return f"{source_label}: {doc_title} {page_part}{para_part} | {quote}"


def _doc_title_key(value: str) -> str:
    text = " ".join(str(value or "").split()).lower()
    text = re.sub(r"\[[^\]]{0,40}发布\]", "", text)
    text = re.sub(r"（[^）]{0,40}发布）", "", text)
    text = re.sub(r"\d{4}年\d{1,2}月(?:\d{1,2}日)?", "", text)
    text = re.sub(r"\.(pdf|docx|doc|txt|md)$", "", text)
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", text)
    return text


def _build_citation_summary(evidence: list[dict]) -> list[str]:
    # Filter to valid evidence only (excludes cross-domain, empty scope)
    # Keeps display consistent with _compute_citation_mix counting.
    valid_evidence = [item for item in evidence if is_valid_evidence_item(item)]
    kb_items = [item for item in valid_evidence if normalize_evidence_source_scope(item) == "kb"]
    case_items = [item for item in valid_evidence if normalize_evidence_source_scope(item) == "case"]
    fallback_items = [item for item in valid_evidence if item not in kb_items and item not in case_items]

    selected: list[dict] = []
    if case_items:
        selected.append(case_items[0])
    if kb_items:
        seen_kb_docs: set[str] = set()
        for item in kb_items:
            title = str(item.get("doc_title") or "").strip()
            title_key = _doc_title_key(title)
            if title_key and title_key in seen_kb_docs:
                continue
            if title_key:
                seen_kb_docs.add(title_key)
            selected.append(item)
            if len(seen_kb_docs) >= 3:
                break
    selected.extend(case_items[1:2])
    if not selected and fallback_items:
        selected.extend(fallback_items[:3])

    summaries: list[str] = []
    seen: set[str] = set()
    for item in selected:
        text = _format_evidence_ref(item)
        if text in seen:
            continue
        seen.add(text)
        summaries.append(text)
    return summaries[:4]


def _compute_citation_mix(findings: list[dict]) -> dict[str, float | int]:
    skill_kb_citation_count = 0
    case_record_citation_count = 0
    for finding in findings or []:
        for item in finding.get("evidence") or []:
            if not is_valid_evidence_item(item):
                continue
            scope = normalize_evidence_source_scope(item)
            if scope == "kb":
                skill_kb_citation_count += 1
            elif scope == "case":
                case_record_citation_count += 1
    total = skill_kb_citation_count + case_record_citation_count
    citation_mix_ratio = round(skill_kb_citation_count / total, 4) if total > 0 else 0.0
    return {
        "skill_kb_citation_count": skill_kb_citation_count,
        "case_record_citation_count": case_record_citation_count,
        "citation_mix_ratio": citation_mix_ratio,
    }


def _citation_mix_line(detail: dict) -> str:
    kb = int(detail.get("skill_kb_citation_count") or 0)
    case = int(detail.get("case_record_citation_count") or 0)
    try:
        ratio = float(detail.get("citation_mix_ratio") or 0.0)
    except (TypeError, ValueError):
        ratio = 0.0
    ratio = max(0.0, min(1.0, ratio))
    return f"指南 {kb} 条 / 病历 {case} 条（指南占比 {ratio:.0%}）"


def _build_conclusion_text(finding: dict) -> str:
    finding_type = str(finding.get("finding_type") or "insufficient")
    medication_name = finding.get("medication_name")
    verdict = _finding_type_text(finding_type, medication_name)
    reasoning = " ".join(str(finding.get("reasoning_path") or "").split())
    reasoning = re.sub(r"^[^。]{0,40}判定：[^。]{0,20}。?", "", reasoning).strip()
    reasoning = reasoning.replace("判定依据：", "").strip()
    for marker in [
        "人话解释：",
        "病历具体情况：",
        "病历用药方案：",
        "指南具体条款：",
        "冲突点：",
        "一致点：",
        "核验点：",
        "病历证据：",
        "指南证据：",
        "；引用：",
        "引用：",
    ]:
        if marker in reasoning:
            reasoning = reasoning.split(marker, 1)[0].strip()
    if len(reasoning) > 120:
        reasoning = reasoning[:120] + "..."
    citations = finding.get("citation_summary") or []
    citation_text = f"；引用：{'; '.join(citations)}" if citations else ""
    # R2: read-only semantic mismatch warning (does NOT modify finding_type)
    mismatch_warning = _check_semantic_mismatch(finding)
    warning_text = f" [!] {mismatch_warning}" if mismatch_warning else ""
    if reasoning:
        return f"{verdict}。理由：{reasoning}{citation_text}{warning_text}"
    return f"{verdict}{citation_text}{warning_text}"


def _split_trigger_items(trigger_conditions: "dict | list") -> list[str]:
    # ---- list[dict] format (reasoning_units checkpoints) ----
    if isinstance(trigger_conditions, list) and trigger_conditions and isinstance(trigger_conditions[0], dict):
        output: list[str] = []
        for item in trigger_conditions:
            cp_id = str(item.get("checkpoint_id") or "").strip()
            check = str(item.get("check") or "").strip()
            text = f"检查点={cp_id}: {check}" if check else f"检查点={cp_id}"
            output.append(text)
        return output

    # ---- dict format (new structured trigger_conditions) ----
    if isinstance(trigger_conditions, dict):
        output: list[str] = []
        for key, value in trigger_conditions.items():
            if value is None:
                continue
            if isinstance(value, list):
                formatted = ", ".join(str(v) for v in value if v is not None)
                if formatted:
                    output.append(f"{key}={formatted}")
            else:
                text = str(value).strip()
                if text:
                    output.append(f"{key}={text}")
        return output

    # ---- list[str] format (legacy) ----
    output_list: list[str] = []
    seen: set[str] = set()
    for raw in trigger_conditions or []:
        text = str(raw or "").replace("\r\n", "\n").replace("|", "；").replace("｜", "；").strip()
        if not text:
            continue
        for segment in re.split(r"[；;\n]+", text):
            item = segment.strip()
            if not item or item in seen:
                continue
            seen.add(item)
            output_list.append(item)
    return output_list


def _split_reasoning_lines(reasoning_path: str | None) -> list[str]:
    text = str(reasoning_path or "").replace("\r\n", "\n").strip()
    if not text:
        return []

    by_lines = [line.strip() for line in re.split(r"\n+", text) if line.strip()]
    if len(by_lines) > 1:
        return by_lines

    normalized = text
    for marker in (
        "结论：",
        "人话解释：",
        "判定依据：",
        "病历具体情况：",
        "病历用药方案：",
        "指南具体条款：",
        "冲突点：",
        "一致点：",
        "核验点：",
        "病历证据：",
        "指南证据：",
    ):
        normalized = re.sub(rf"\s*({re.escape(marker)})", r"\n\1", normalized)
    by_markers = [line.strip() for line in re.split(r"\n+", normalized) if line.strip()]
    if len(by_markers) > 1:
        return by_markers

    by_sentences = [
        line.strip()
        for line in re.split(r"\n+", re.sub(r"([。！？；;])(?=\S)", r"\1\n", normalized))
        if line.strip()
    ]
    return by_sentences or [text]


def _parse_reasoning_sections(reasoning_path: str | None) -> dict[str, str]:
    sections = {
        "conclusion": "",
        "plain_reason": "",
        "reason": "",
        "case_condition": "",
        "regimen": "",
        "guideline_clause": "",
        "conflict_point": "",
        "alignment_point": "",
        "verify_point": "",
        "case_evidence": "",
        "kb_evidence": "",
    }
    for line in _split_reasoning_lines(reasoning_path):
        text = str(line or "").strip()
        if not text:
            continue
        if text.startswith("结论："):
            sections["conclusion"] = text.removeprefix("结论：").strip()
            continue
        if text.startswith("人话解释："):
            sections["plain_reason"] = text.removeprefix("人话解释：").strip()
            continue
        if text.startswith("判定依据："):
            sections["reason"] = text.removeprefix("判定依据：").strip()
            continue
        if text.startswith("病历具体情况："):
            sections["case_condition"] = text.removeprefix("病历具体情况：").strip()
            continue
        if text.startswith("病历用药方案："):
            sections["regimen"] = text.removeprefix("病历用药方案：").strip()
            continue
        if text.startswith("指南具体条款："):
            sections["guideline_clause"] = text.removeprefix("指南具体条款：").strip()
            continue
        if text.startswith("冲突点："):
            sections["conflict_point"] = text.removeprefix("冲突点：").strip()
            continue
        if text.startswith("一致点："):
            sections["alignment_point"] = text.removeprefix("一致点：").strip()
            continue
        if text.startswith("核验点："):
            sections["verify_point"] = text.removeprefix("核验点：").strip()
            continue
        if text.startswith("病历证据："):
            sections["case_evidence"] = text.removeprefix("病历证据：").strip()
            continue
        if text.startswith("指南证据："):
            sections["kb_evidence"] = text.removeprefix("指南证据：").strip()
            continue
        if not sections["reason"]:
            sections["reason"] = text
    return sections


def _format_evidence_detail(item: dict) -> str:
    source_scope = normalize_evidence_source_scope(item)
    source_label = "指南" if source_scope == "kb" else "病历" if source_scope == "case" else "证据"
    doc_title = str(item.get("doc_title") or "unknown")
    page_no = item.get("page_no")
    paragraph = str(item.get("paragraph_id") or "").strip()
    score = item.get("retrieval_score")
    page_part = f"p.{page_no}" if page_no is not None else "p.-"
    paragraph_part = f" {paragraph}" if paragraph else ""
    score_part = f" | score={float(score):.2f}" if isinstance(score, (int, float)) else ""
    quote = " ".join(str(item.get("quote_text") or "").split())
    if len(quote) > 140:
        quote = quote[:140] + "..."
    return f"[{source_label}] {doc_title} {page_part}{paragraph_part}{score_part}：{quote}"


def _pick_scope_evidence(evidence: list[dict], scope: str, limit: int = 2) -> list[str]:
    matched = [item for item in (evidence or []) if normalize_evidence_source_scope(item) == scope]
    return [_format_evidence_detail(item) for item in matched[:limit]]


def _finding_problem_title(finding: dict) -> str:
    tc = finding.get("trigger_conditions")
    # list[dict] format (reasoning_units checkpoints) — extract check text
    if isinstance(tc, list) and tc and isinstance(tc[0], dict):
        for item in tc:
            check = str(item.get("check") or "").strip()
            if check:
                return check[:60]
            cp_id = str(item.get("checkpoint_id") or "").strip()
            if cp_id:
                return f"检查点 {cp_id}"
    # If trigger_conditions is a dict, try its title first
    if isinstance(tc, dict):
        title = tc.get("title", "")
        if title and str(title).strip():
            return str(title).strip()
    med = finding.get("medication_name") or _extract_medication_name(
        tc or [],
        reasoning_path=finding.get("reasoning_path"),
        recommendation=finding.get("recommendation"),
    )
    if med:
        return str(med).strip()
    subject = re.search(r"\"([^\"]{1,40})\"", str(finding.get("reasoning_path") or ""))
    if subject:
        return subject.group(1).strip()
    return "该检查点"


def _review_type_label(review_type: str) -> str:
    labels = {
        "stroke_medication_review": "脑卒中用药分析",
        "pneumonia_medication_review": "肺炎用药分析",
        "ppi_medication_review": "PPI 用药分析",
        "antibiotic_medication_review": "抗菌药用药分析",
        "medication_analysis_case_review": "全量用药分析",
        "chart_qc_case_review": "病历质控",
    }
    key = str(review_type or "").strip()
    return labels.get(key, key or "-")


def _safe_get(item: dict, key: str, default="") -> str:
    """Safe accessor for aggregated finding fields."""
    val = item.get(key)
    if val is None:
        return str(default)
    return str(val)


_CLINICAL_OUTCOME_LABEL = {
    "blocked": "阻断",
    "issue_present": "存在用药问题",
    "needs_plan": "部分待核验",
    "ok": "用药合理",
    "insufficient": "信息不足",
}


def _clinical_outcome_label(outcome: str) -> str:
    return _CLINICAL_OUTCOME_LABEL.get(outcome, outcome or "-")


_REPORTING_CANONICAL_TYPE: dict[str, str] = {
    "issue": "issue",
    "unreasonable": "issue",
    "needs_plan": "needs_plan",
    "to_verify": "insufficient",
    "ok": "ok",
    "reasonable": "ok",
    "insufficient": "insufficient",
    "insufficient_info": "insufficient",
}


def _get_reporting_counts(detail: dict) -> dict[str, int]:
    """Compute finding-type counts using the same source as doctor report.

    Priority: aggregated_findings_json (post-dedup snapshot) > detail["findings"].
    This is the single truth source for both clinical_outcome and doctor report.
    """
    import json as _json

    counts: dict[str, int] = {"issue": 0, "needs_plan": 0, "ok": 0, "insufficient": 0}

    if str(detail.get("status") or "").lower() == "blocked":
        return counts

    agg_json = detail.get("aggregated_findings_json")
    raw_findings: list[dict] = []
    if agg_json:
        try:
            raw_findings = list(_json.loads(agg_json))
        except (ValueError, TypeError):
            raw_findings = list(detail.get("findings") or [])
    else:
        raw_findings = list(detail.get("findings") or [])

    for f in raw_findings:
        raw_ft = str(f.get("finding_type") or "").lower()
        ft = _REPORTING_CANONICAL_TYPE.get(raw_ft, raw_ft)
        if ft in counts:
            counts[ft] += 1

    return counts


def _derive_clinical_outcome(detail: dict) -> str:
    """Derive clinical conclusion from findings (P0-3, round-7).

    Uses _get_reporting_counts to ensure same truth source as doctor report.
    Priority: blocked > issue_present > needs_plan > ok > insufficient.
    This is a display-only field — not stored in DB.
    """
    status = str(detail.get("status") or "").lower()
    if status == "blocked":
        return "blocked"

    final_outcome = str(detail.get("final_outcome") or "").lower()
    if final_outcome == "blocked":
        return "blocked"

    counts = _get_reporting_counts(detail)

    if counts["issue"] > 0:
        return "issue_present"
    if counts["needs_plan"] > 0:
        return "needs_plan"
    if counts["ok"] > 0:
        return "ok"
    return "insufficient"


def _build_doctor_report(detail: dict) -> dict:
    AGGREGATOR_VERSION = "v1"

    _CANONICAL_TYPE = _REPORTING_CANONICAL_TYPE

    _RISK_RANK = {"high": 0, "medium": 1, "low": 2}

    run_id = str(detail.get("run_id") or "")
    case_name = str(detail.get("case_name") or "-")
    patient_id = str(detail.get("patient_id_masked") or "-")
    review_types = [_review_type_label(str(item)) for item in (detail.get("review_types") or []) if str(item or "").strip()]

    # Blocked runs should not emit misleading doctor findings assembled from pre-bind raw outputs.
    if str(detail.get("status") or "").lower() == "blocked":
        errors = detail.get("errors") or []
        blocked_reason = ""
        if isinstance(errors, list) and errors:
            first = errors[0]
            if isinstance(first, dict):
                blocked_reason = str(first.get("message") or "").strip()
            else:
                blocked_reason = str(first).strip()
        overall_summary = str(detail.get("overall_summary") or "").strip()
        headline = "任务被阻断，未产出可发布的结构化分析结果。"
        summary_text = overall_summary or headline
        if blocked_reason and blocked_reason not in summary_text:
            summary_text = f"{summary_text} 原因：{blocked_reason}"

        lines = [
            f"# 完整报告 · 用药分析（Run: {run_id}）",
            "",
            "## 基本信息",
            f"- 案例名称：{case_name}",
            f"- 患者标识：{patient_id}",
            f"- 分析类型：{', '.join(review_types) if review_types else '-'}",
            f"- 任务状态：{detail.get('status')}",
            f"- 临床结论：{_clinical_outcome_label(detail.get('clinical_outcome', ''))}",
            f"- 流程结论：{detail.get('final_outcome')}",
            f"- 总体风险：{detail.get('overall_risk_level') or '-'}",
            f"- 引用结构：{_citation_mix_line(detail)}",
            "",
            "## 医生可读总结",
            f"- {summary_text}",
            "",
            "## 下一步建议",
        ]
        if "no_bindings" in blocked_reason:
            lines.append("- 所选技能尚未绑定任何知识库文献，请先在「知识库绑定」中完成绑定。")
        lines.extend(
            [
                "- 请确认绑定文献索引状态为 success。",
                "- 完成绑定后重新发起分析。",
            ]
        )

        return {
            "aggregator_version": AGGREGATOR_VERSION,
            "headline": headline,
            "counts": {"issue": 0, "needs_plan": 0, "ok": 0, "insufficient": 0},
            "items": [],
            "markdown": "\n".join(lines).strip(),
        }

    # Prefer aggregated findings (post-dedup, capped, schema-validated) over raw
    import json as _json
    agg_json = detail.get("aggregated_findings_json")
    used_aggregated = False
    if agg_json:
        try:
            raw_findings = list(_json.loads(agg_json))
            used_aggregated = True
        except (ValueError, TypeError):
            raw_findings = list(detail.get("findings") or [])
    else:
        raw_findings = list(detail.get("findings") or [])

    findings: list[dict] = []
    if used_aggregated:
        # aggregated_findings_json is already post-dedup + capped, avoid re-aggregating.
        for f in raw_findings:
            item = dict(f)
            raw_ft = str(item.get("finding_type") or "").lower()
            item["finding_type"] = _CANONICAL_TYPE.get(raw_ft, raw_ft)
            findings.append(item)
    else:
        # --- dedupe_key aggregation ---
        groups: dict[str, list[dict]] = {}
        ungrouped: list[dict] = []
        for f in raw_findings:
            dk = f.get("dedupe_key")  # top-level dedupe_key (reasoning_units)
            if not dk:
                tc = f.get("trigger_conditions")
                if isinstance(tc, dict):
                    dk = tc.get("dedupe_key")
                elif isinstance(tc, list) and tc and isinstance(tc[0], dict):
                    dk = str(tc[0].get("checkpoint_id") or "")
            if dk:
                groups.setdefault(str(dk), []).append(f)
            else:
                ungrouped.append(f)

        for dk, members in groups.items():
            if len(members) == 1:
                merged = dict(members[0])
            else:
                # keep highest risk_level
                best = min(members, key=lambda m: _RISK_RANK.get(str(m.get("risk_level") or "").lower(), 9))
                merged = dict(best)
                # merge evidence (up to 3)
                all_evidence: list[dict] = []
                seen_ev: set[str] = set()
                for m in members:
                    for ev in (m.get("evidence") or []):
                        ev_key = str(ev.get("quote_text") or "") + str(ev.get("doc_title") or "")
                        if ev_key not in seen_ev:
                            seen_ev.add(ev_key)
                            all_evidence.append(ev)
                merged["evidence"] = all_evidence[:3]
                # merge recommendations (up to 3 bullets)
                recs: list[str] = []
                seen_recs: set[str] = set()
                for m in members:
                    rec = str(m.get("recommendation") or "").strip()
                    if rec and rec not in seen_recs:
                        seen_recs.add(rec)
                        recs.append(rec)
                merged["recommendation"] = "; ".join(recs[:3])
            # map finding_type through canonical
            raw_ft = str(merged.get("finding_type") or "").lower()
            merged["finding_type"] = _CANONICAL_TYPE.get(raw_ft, raw_ft)
            findings.append(merged)

        for f in ungrouped:
            ff = dict(f)
            raw_ft = str(ff.get("finding_type") or "").lower()
            ff["finding_type"] = _CANONICAL_TYPE.get(raw_ft, raw_ft)
            findings.append(ff)

    counts = {"issue": 0, "needs_plan": 0, "ok": 0, "insufficient": 0}
    for item in findings:
        f_type = str(item.get("finding_type") or "").lower()
        if f_type in counts:
            counts[f_type] += 1

    headline = (
        f"本次分析共识别 {len(findings)} 个检查点："
        f"不合理 {counts['issue']} 项，待核验 {counts['needs_plan']} 项，合理 {counts['ok']} 项。"
    )
    if counts["issue"] <= 0 and counts["needs_plan"] > 0:
        headline += " 当前未发现明确不合理项，但存在待补证据项。"
    if len(findings) == 0:
        headline = "本次未产出可核验的结构化分析结果。"

    doctor_items: list[dict] = []
    for finding in sorted(findings, key=_finding_sort_key):
        sections = _parse_reasoning_sections(finding.get("reasoning_path"))
        problem = _finding_problem_title(finding)
        finding_type = str(finding.get("finding_type") or "insufficient")
        case_evidence = _pick_scope_evidence(finding.get("evidence") or [], "case", limit=2)
        kb_evidence = _pick_scope_evidence(finding.get("evidence") or [], "kb", limit=3)
        if not case_evidence:
            case_note = sections.get("case_evidence", "")
            if case_note:
                case_evidence = [f"病历摘要：{case_note}"]
        if not kb_evidence:
            kb_note = sections.get("kb_evidence", "")
            if kb_note:
                kb_evidence = [f"指南摘要：{kb_note}"]
        if finding_type in ("issue", "unreasonable"):
            reason = (
                sections.get("plain_reason")
                or sections.get("conflict_point")
                or sections.get("reason")
                or finding.get("conclusion_text")
                or "未提取到稳定判定依据。"
            )
        else:
            reason = (
                sections.get("plain_reason")
                or sections.get("reason")
                or sections.get("verify_point")
                or sections.get("alignment_point")
                or finding.get("conclusion_text")
                or "未提取到稳定判定依据。"
            )
        doctor_items.append(
            {
                "finding_id": finding.get("finding_id"),
                "finding_type": finding_type,
                "risk_level": finding.get("risk_level"),
                "problem": problem,
                "reason": str(reason).strip(),
                "plain_reason": str(sections.get("plain_reason") or "").strip(),
                "recommendation": str(finding.get("recommendation") or "").strip(),
                "case_condition": str(sections.get("case_condition") or "").strip(),
                "regimen": str(sections.get("regimen") or "").strip(),
                "guideline_clause": str(sections.get("guideline_clause") or "").strip(),
                "conflict_point": str(sections.get("conflict_point") or "").strip(),
                "case_evidence": case_evidence,
                "kb_evidence": kb_evidence,
            }
        )

    lines = [
        f"# 完整报告 · 用药分析（Run: {run_id}）",
        "",
        "## 基本信息",
        f"- 案例名称：{case_name}",
        f"- 患者标识：{patient_id}",
        f"- 分析类型：{', '.join(review_types) if review_types else '-'}",
        f"- 任务状态：{detail.get('status')}",
        f"- 临床结论：{_clinical_outcome_label(detail.get('clinical_outcome', ''))}",
        f"- 流程结论：{detail.get('final_outcome')}",
        f"- 总体风险：{detail.get('overall_risk_level') or '-'}",
        f"- 引用结构：{_citation_mix_line(detail)}",
        "",
        "## 医生可读总结",
        f"- {headline}",
        "",
        "## 不合理项（需优先处理）",
    ]

    unreasonable_items = [item for item in doctor_items if item.get("finding_type") in ("issue", "unreasonable")]
    if not unreasonable_items:
        lines.append("- 本次未识别到明确「不合理」项。")
    else:
        for idx, item in enumerate(unreasonable_items, start=1):
            lines.append(f"### {idx}. {item['problem']}")
            lines.append(f"- 结论：不合理（risk={item.get('risk_level') or '-'})")
            if item.get("plain_reason"):
                lines.append(f"- 人话解释：{item.get('plain_reason')}")
            if item.get("case_condition"):
                lines.append(f"- 病历具体情况：{item.get('case_condition')}")
            if item.get("regimen"):
                lines.append(f"- 病历用药方案：{item.get('regimen')}")
            if item.get("guideline_clause"):
                lines.append(f"- 指南具体条款：{item.get('guideline_clause')}")
            lines.append(f"- 冲突点：{item.get('conflict_point') or item.get('reason') or '-'}")
            lines.append("- 病历证据：")
            for evidence in item.get("case_evidence") or ["-"]:
                lines.append(f"  - {evidence}")
            lines.append("- 指南证据：")
            for evidence in item.get("kb_evidence") or ["-"]:
                lines.append(f"  - {evidence}")
            lines.append(f"- 处理建议：{item.get('recommendation') or '-'}")
            lines.append("")

    lines.extend(
        [
            "## 其他项（待核验/合理）",
        ]
    )
    others = [item for item in doctor_items if item.get("finding_type") not in ("issue", "unreasonable")]
    if not others:
        lines.append("- 无。")
    else:
        for idx, item in enumerate(others, start=1):
            ft_label = {"needs_plan": "待核验", "ok": "合理", "insufficient": "信息不足"}.get(
                _safe_get(item, "finding_type"), _safe_get(item, "finding_type")
            )
            lines.append(f"### {idx}. {_safe_get(item, 'problem', '未知项')} [{ft_label}]")
            lines.append(f"- 原因：{_safe_get(item, 'reason', '-')}")
            if item.get("plain_reason"):
                lines.append(f"- 人话解释：{_safe_get(item, 'plain_reason')}")
            case_ev = item.get("case_evidence") or []
            kb_ev = item.get("kb_evidence") or []
            if case_ev:
                lines.append("- 病历证据：")
                for ev in case_ev:
                    lines.append(f"  - {ev}")
            if kb_ev:
                lines.append("- 指南证据：")
                for ev in kb_ev:
                    lines.append(f"  - {ev}")
            lines.append(f"- 建议：{_safe_get(item, 'recommendation', '-')}")
            lines.append("")

    return {
        "aggregator_version": AGGREGATOR_VERSION,
        "headline": headline,
        "counts": counts,
        "items": doctor_items,
        "markdown": "\n".join(lines).strip(),
    }


def _finding_sort_key(finding: dict) -> tuple[int, int]:
    risk_order = {"high": 0, "medium": 1, "low": 2}
    type_order = {"issue": 0, "unreasonable": 0, "needs_plan": 1, "to_verify": 3, "ok": 2, "reasonable": 2, "insufficient": 3, "insufficient_info": 3}
    risk = str(finding.get("risk_level") or "").lower()
    f_type = str(finding.get("finding_type") or "").lower()
    return (risk_order.get(risk, 9), type_order.get(f_type, 9))


def _assert_review_types(review_types: list[str]) -> None:
    valid: set[str] = {
        "stroke_medication_review",
        "pneumonia_medication_review",
        "ppi_medication_review",
        "antibiotic_medication_review",
        "medication_analysis_case_review",
        "pharma_education_case_review",
        "chart_qc_case_review",
    }
    if not review_types:
        raise ValueError("review_types cannot be empty")
    unsupported = [item for item in review_types if item not in valid]
    if unsupported:
        raise ValueError(f"unsupported review_types: {unsupported}")


def validate_and_prepare_graph_input(
    conn,
    skill_ids: list[str],
    *,
    user_id: str = "system",
    role: str = "admin",
) -> tuple[list[str], list[str]]:
    """Validate skill_ids and bridge to review_types for graph.

    Returns (review_types, validated_skill_ids).
    Validates:
    1. All skills exist and user has access
    2. Only analysis-type skills (execution_profile='medical_strict',
       applicable_review_type != 'general_task')
    3. Multiple skills may share one applicable_review_type. The legacy
       review_types list is deduped while v1 execution remains skill_id-based.
    4. Each skill has a published version
    """
    if not skill_ids:
        raise ValueError("skill_ids cannot be empty")
    normalized_skill_ids = [str(item or "").strip() for item in skill_ids if str(item or "").strip()]
    if len(normalized_skill_ids) != len(skill_ids):
        raise ValueError("skill_ids cannot contain empty values")
    if len(normalized_skill_ids) != len(set(normalized_skill_ids)):
        raise ValueError("skill_ids cannot contain duplicates")

    vis_sql, vis_params = visibility_where(user_id=user_id, role=role, table_alias="s")

    placeholders = ",".join(["%s"] * len(normalized_skill_ids))
    rows = fetch_all(
        conn,
        f"SELECT s.skill_id, s.applicable_review_type, s.execution_profile "
        f"FROM skills s WHERE s.skill_id IN ({placeholders}) AND ({vis_sql})",
        tuple(normalized_skill_ids) + tuple(vis_params),
    )

    found_ids = {r["skill_id"] for r in rows}
    denied = set(normalized_skill_ids) - found_ids
    if denied:
        raise ValueError(f"no access to skills: {denied}")

    for r in rows:
        if r["execution_profile"] != "medical_strict":
            raise ValueError(f"skill {r['skill_id']} is not an analysis skill")
        if r["applicable_review_type"] == "general_task":
            raise ValueError(f"skill {r['skill_id']} is a general task skill")

    by_id = {str(r["skill_id"]): r for r in rows}
    review_types: list[str] = []
    seen_review_types: set[str] = set()
    for skill_id in normalized_skill_ids:
        review_type = str(by_id[skill_id]["applicable_review_type"])
        if review_type not in seen_review_types:
            seen_review_types.add(review_type)
            review_types.append(review_type)

    # Validate published versions
    _assert_selected_skills(conn, normalized_skill_ids, review_types)

    return review_types, normalized_skill_ids


def _assert_selected_skills(conn: Any, selected_skill_ids: list[str], review_types: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in selected_skill_ids or []:
        skill_id = str(raw or "").strip()
        if not skill_id:
            continue
        if skill_id in seen:
            raise ValueError("selected_skill_ids cannot contain duplicates")
        seen.add(skill_id)
        normalized.append(skill_id)

    if not normalized:
        return []

    placeholders = ",".join("%s" for _ in normalized)
    rows = fetch_all(
        conn,
        f"""
        SELECT s.skill_id, s.applicable_review_type,
               MAX(CASE WHEN sv.is_published = 1 THEN 1 ELSE 0 END) AS has_published
        FROM skills s
        LEFT JOIN skill_versions sv ON sv.skill_id = s.skill_id
        WHERE s.skill_id IN ({placeholders})
        GROUP BY s.skill_id, s.applicable_review_type
        """,
        tuple(normalized),
    )
    by_id = {str(item["skill_id"]): item for item in rows}

    not_found = [skill_id for skill_id in normalized if skill_id not in by_id]
    if not_found:
        raise ValueError(f"selected_skill_ids not found: {not_found}")

    no_published = [skill_id for skill_id in normalized if int(by_id[skill_id].get("has_published") or 0) <= 0]
    if no_published:
        raise ValueError(f"selected skills have no published version: {no_published}")

    incompatible = [
        skill_id
        for skill_id in normalized
        if str(by_id[skill_id].get("applicable_review_type") or "") not in review_types
    ]
    if incompatible:
        raise ValueError(f"selected skills not compatible with review_types: {incompatible}")

    return normalized


def _find_selected_published_skill_for_review_type(conn: Any, review_type: str, selected_skill_ids: list[str]) -> dict | None:
    if not selected_skill_ids:
        return None
    placeholders = ",".join("%s" for _ in selected_skill_ids)
    return fetch_one(
        conn,
        f"""
        SELECT s.skill_id, s.skill_name, s.skill_code, s.applicable_review_type,
               s.execution_profile,
               sv.skill_version_id, sv.version_label, sv.output_object_types_json,
               COALESCE(kb.bound_doc_count, 0) AS bound_doc_count
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        LEFT JOIN (
          SELECT skill_id, COUNT(1) AS bound_doc_count
          FROM skill_kb_bindings
          WHERE enabled IS TRUE AND (binding_role IS NULL OR binding_role = 'reference')
          GROUP BY skill_id
        ) kb ON kb.skill_id = s.skill_id
        WHERE s.applicable_review_type = %s AND sv.is_published = 1
          AND s.skill_id IN ({placeholders})
        ORDER BY COALESCE(kb.bound_doc_count, 0) DESC, sv.created_at DESC
        LIMIT 1
        """,
        tuple([review_type, *selected_skill_ids]),
    )


def _find_auto_published_skill_for_review_type(conn: Any, review_type: str) -> dict | None:
    return fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_name, s.skill_code, s.applicable_review_type,
               s.execution_profile,
               sv.skill_version_id, sv.version_label,
               COALESCE(kb.bound_doc_count, 0) AS bound_doc_count
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        LEFT JOIN (
          SELECT skill_id, COUNT(1) AS bound_doc_count
          FROM skill_kb_bindings
          WHERE enabled IS TRUE AND (binding_role IS NULL OR binding_role = 'reference')
          GROUP BY skill_id
        ) kb ON kb.skill_id = s.skill_id
        WHERE s.applicable_review_type = %s AND sv.is_published = 1
          AND (sv.output_object_types_json IS NULL OR sv.output_object_types_json NOT LIKE '%%review_artifact%%')
        ORDER BY COALESCE(kb.bound_doc_count, 0) DESC, sv.created_at DESC
        LIMIT 1
        """,
        (review_type,),
    )


def _find_bound_doc_fallback_skill_for_review_type(conn: Any, review_type: str) -> dict | None:
    return fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_name, s.skill_code, s.applicable_review_type,
               s.execution_profile,
               sv.skill_version_id, sv.version_label,
               COALESCE(kb.bound_doc_count, 0) AS bound_doc_count
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        JOIN (
          SELECT skill_id, COUNT(1) AS bound_doc_count
          FROM skill_kb_bindings
          WHERE enabled IS TRUE AND (binding_role IS NULL OR binding_role = 'reference')
          GROUP BY skill_id
        ) kb ON kb.skill_id = s.skill_id
        WHERE sv.is_published = 1 AND s.applicable_review_type = %s
          AND (sv.output_object_types_json IS NULL OR sv.output_object_types_json NOT LIKE '%%review_artifact%%')
        ORDER BY kb.bound_doc_count DESC, sv.created_at DESC
        LIMIT 1
        """,
        (review_type,),
    )


def _resolve_effective_skill_for_review_type(
    conn: Any,
    review_type: str,
    selected_skill_ids: list[str],
) -> tuple[dict | None, str]:
    source = "auto"
    row = _find_selected_published_skill_for_review_type(conn, review_type, selected_skill_ids)
    if row:
        source = "selected"
    if not row:
        row = _find_auto_published_skill_for_review_type(conn, review_type)
    if not row:
        return None, source

    if source != "selected" and int(row.get("bound_doc_count") or 0) <= 0:
        fallback = _find_bound_doc_fallback_skill_for_review_type(conn, review_type)
        if fallback and int(fallback.get("bound_doc_count") or 0) > 0:
            row = fallback
            source = "bound_fallback"

    return row, source


def _is_artifact_only_output(raw: Any) -> bool:
    parsed = loads_json(raw, []) if isinstance(raw, str) else raw
    return parsed == ["review_artifact"]


def assert_kb_bindings_ready(
    conn: Any,
    selected_skill_ids: list[str],
    review_types: list[str],
    *,
    strict_mode: bool,
    allow_case_only: bool,
) -> None:
    """Fail fast when strict mode requires KB-bound skills but bindings are missing."""
    if not strict_mode or allow_case_only:
        return

    if selected_skill_ids:
        placeholders = ",".join("%s" for _ in selected_skill_ids)
        rows = fetch_all(
            conn,
            f"""
            SELECT s.skill_id, s.skill_name,
                   MAX(sv.output_object_types_json) AS output_object_types_json,
                   COUNT(CASE WHEN skb.enabled IS TRUE THEN skb.binding_id END) AS binding_count
            FROM skills s
            LEFT JOIN skill_versions sv ON sv.skill_id = s.skill_id AND sv.is_published = 1
            LEFT JOIN skill_kb_bindings skb ON skb.skill_id = s.skill_id
              AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
            WHERE s.skill_id IN ({placeholders})
            GROUP BY s.skill_id, s.skill_name
            """,
            tuple(selected_skill_ids),
        )

        missing_selected: list[str] = []
        for row in rows:
            if _is_artifact_only_output(row.get("output_object_types_json")):
                continue
            if int(row.get("binding_count") or 0) > 0:
                continue
            skill_name = str(row.get("skill_name") or "").strip()
            skill_id = str(row.get("skill_id") or "").strip()
            if skill_name:
                missing_selected.append(f"{skill_name}({skill_id})")
            else:
                missing_selected.append(skill_id)
        if missing_selected:
            raise ValueError(
                "strict_mode 已开启，所选技能未绑定知识库文献："
                + ", ".join(missing_selected)
                + "。请先完成技能-文献绑定后重试，或关闭严格模式。"
            )

    missing_by_review_type: list[str] = []
    for review_type in review_types:
        row, source = _resolve_effective_skill_for_review_type(conn, review_type, selected_skill_ids)
        if not row:
            missing_by_review_type.append(f"{review_type}: 未找到已发布技能")
            continue
        if int(row.get("bound_doc_count") or 0) > 0:
            continue
        if source == "selected" and _is_artifact_only_output(row.get("output_object_types_json")):
            continue
        skill_id = str(row.get("skill_id") or "").strip()
        skill_name = str(row.get("skill_name") or "").strip()
        label = f"{skill_name}({skill_id})" if skill_name else skill_id
        missing_by_review_type.append(f"{review_type}: {label} 来源={source}")

    if missing_by_review_type:
        raise ValueError(
            "strict_mode 已开启，但存在 review_type 无可用知识库绑定技能："
            + "; ".join(missing_by_review_type)
            + "。请先完成技能-文献绑定后重试，或关闭严格模式。"
        )


_assert_kb_bindings_ready = assert_kb_bindings_ready


def _bound_reference_doc_ids(conn: Any, selected_skill_ids: list[str]) -> set[str]:
    normalized = [str(skill_id or "").strip() for skill_id in selected_skill_ids if str(skill_id or "").strip()]
    if not normalized:
        return set()
    placeholders = ",".join("%s" for _ in normalized)
    rows = fetch_all(
        conn,
        f"""
        SELECT DISTINCT doc_id
        FROM skill_kb_bindings
        WHERE skill_id IN ({placeholders})
          AND enabled IS TRUE
          AND (binding_role IS NULL OR binding_role = 'reference')
        """,
        tuple(normalized),
    )
    return {str(row.get("doc_id") or "").strip() for row in rows if str(row.get("doc_id") or "").strip()}


def _file_display_name(row: dict[str, Any]) -> str:
    name = str(row.get("original_name") or "").strip()
    file_id = str(row.get("file_id") or "").strip()
    if name and file_id:
        return f"{name}({file_id})"
    return name or file_id or "unknown"


def _assert_source_files_available(files: list[dict]) -> list[dict]:
    """Fail fast when a review source file row no longer has readable local content.

    This intentionally stays read-only. Library listing and startup reconcile own
    the storage_status cache; review creation only enforces the launch gate. This
    creation-time gate is unconditional; ALLOW_MISSING_SOURCE_CACHE_FALLBACK only
    relaxes the run-time parse_pdf race fallback.
    """
    unavailable: list[str] = []
    for row in files:
        backend = str(row.get("storage_backend") or STORAGE_BACKEND_LOCAL).strip().lower()
        if backend == STORAGE_BACKEND_VIRTUAL:
            unavailable.append(f"{_file_display_name(row)} -> VIRTUAL_FILE_HAS_NO_SOURCE_CONTENT")
            continue
        if backend != STORAGE_BACKEND_LOCAL:
            continue
        try:
            path = require_local_path(row)
            if path.is_file() and os.access(path, os.R_OK):
                continue
            detail = f"{_file_display_name(row)} -> {path}"
        except (FileResolverError, StorageKeyError) as exc:
            code = resolver_error_code(exc) or exc.__class__.__name__
            detail = f"{_file_display_name(row)} -> {code}"
        except Exception as exc:
            detail = f"{_file_display_name(row)} -> {exc.__class__.__name__}"
        unavailable.append(detail)

    if unavailable:
        raise ValueError(
            "source_file_missing_on_disk: 原始病例文件不可用，已停止创建分析任务；"
            "请重新上传病例文件，或用 scripts/restore_missing_upload.py 恢复 storage 源文件。"
            "缺失文件: "
            + "; ".join(unavailable)
        )
    return files


def _load_files(conn: Any, file_ids: list[str]) -> list[dict]:
    files: list[dict] = []
    for file_id in file_ids:
        row = fetch_one(
            conn,
            f"""
            SELECT *
            FROM files
            WHERE file_id = %s
              AND {exclude_private_source_channels('source_channel')}
              AND COALESCE(lifecycle_status, 'active') = 'active'
            """,
            (file_id,),
        )
        if not row:
            raise ValueError(f"file_id not found: {file_id}")
        files.append(row)
    return _assert_source_files_available(files)


def _load_external_facade_artifact_file(
    conn: Any,
    *,
    file_id: str,
    external_run_id: str,
    artifact_id: str,
    facade_user_id: str,
) -> dict:
    row = fetch_one(
        conn,
        """
        SELECT f.*
        FROM files f
        JOIN external_run_artifacts a ON a.imported_file_id = f.file_id
        WHERE f.file_id = %s
          AND a.external_run_id = %s
          AND a.artifact_id = %s
          AND f.owner_user_id = %s
          AND f.source_channel = 'external_facade'
          AND f.lifecycle_status = 'active'
        LIMIT 1
        """,
        (file_id, external_run_id, artifact_id, facade_user_id),
    )
    if not row:
        raise ValueError("external facade artifact file not found for this run")
    return _assert_source_files_available([dict(row)])[0]


def _sanitize_debug_override_runtime(runtime_options: dict[str, Any]) -> dict[str, Any]:
    reason = str(runtime_options.get("debug_override_reason") or "").strip()
    if not reason:
        runtime_options["debug_override_reason"] = None
        runtime_options["debug_override_authorized"] = False
        runtime_options["debug_override_actor"] = None
        runtime_options["debug_override_source"] = None
        runtime_options["debug_override_requested_at"] = None
        return runtime_options

    runtime_options["debug_override_reason"] = reason[:200]
    authorized = bool(runtime_options.get("debug_override_authorized"))
    if not authorized:
        raise ValueError(
            "debug_override_reason is set but not authorized; "
            "API call must include a valid X-Debug-Override-Token"
        )
    runtime_options["debug_override_authorized"] = True
    runtime_options["debug_override_actor"] = str(runtime_options.get("debug_override_actor") or "api_token_user")[:120]
    runtime_options["debug_override_source"] = str(runtime_options.get("debug_override_source") or "api/reviews")[:120]
    runtime_options["debug_override_requested_at"] = str(
        runtime_options.get("debug_override_requested_at") or utc_now_iso()
    )[:64]
    return runtime_options


def _resolve_engine_profile(conn: Any, selected_skill_ids: list[str], review_types: list[str]) -> str:
    """Return the single execution_profile for the *effective* skills.

    Always resolves per review_type using the same 3-tier fallback as
    ``load_skill_version`` (selected → auto → bound_fallback) so the
    profile matches whatever skills will actually execute — even when
    ``selected_skill_ids`` only covers a subset of ``review_types``.

    Returns ``"medical_strict"`` as fallback when no skills are resolved.
    Raises ``ValueError`` when the resolved skills have mixed profiles.
    """
    profiles: set[str] = set()
    for rt in review_types:
        row, _ = _resolve_effective_skill_for_review_type(conn, rt, selected_skill_ids)
        if row:
            profiles.add(row.get("execution_profile") or "medical_strict")

    if not profiles:
        return "medical_strict"
    if len(profiles) > 1:
        raise ValueError("所有生效技能的 execution_profile 必须一致")
    return profiles.pop()


def _apply_engine_routing(conn: Any, selected_skill_ids: list[str], review_types: list[str]) -> str:
    """Resolve engine profile, validate engine availability, and return the profile string.

    When feature_skill_profile_router is OFF, always returns "medical_strict".
    """
    settings = get_settings()
    if not settings.feature_skill_profile_router:
        return "medical_strict"

    engine_profile = _resolve_engine_profile(conn, selected_skill_ids, review_types)
    engine = route_by_profile(engine_profile)
    if engine == "general":
        raise ValueError("通用技能应通过 POST /api/v1/general-tasks 执行，不支持 POST /reviews")
    return engine_profile


def _resolve_review_approval_and_dept(conn, selected_skill_ids: list[str], user_id: str) -> tuple[str, Optional[str]]:
    """Determine initial approval_status and department_id for a new review run.

    Returns (approval_status, department_id).
    """
    # Check if any selected skill requires approval before export
    approval_status = "none"
    if selected_skill_ids:
        row = fetch_one(
            conn,
            "SELECT COUNT(*) AS cnt FROM skills "
            "WHERE skill_id = ANY(%s) AND require_approval_before_export = true",
            (selected_skill_ids,),
        )
        if row and row["cnt"] > 0:
            approval_status = "pending"

    # Snapshot user's current department
    department_id = None
    if user_id and user_id != "system":
        from app.services.auth_service import get_user_by_id
        u = get_user_by_id(conn, user_id)
        if u:
            department_id = u.get("department") or None

    return approval_status, department_id


def _dict_or_empty(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    parsed = loads_json(raw, None) if isinstance(raw, str) else None
    return parsed if isinstance(parsed, dict) else {}


def _text_or_none(value: Any) -> str | None:
    normalized = str(value or "").strip()
    return normalized or None


def _resolve_snapshot_runtime_adapter(row: dict[str, Any], authoring_bundle: dict[str, Any]) -> str:
    from app.services.skill_service import _normalize_runtime_adapter

    return _normalize_runtime_adapter(
        row.get("runtime_adapter") or authoring_bundle.get("runtime_adapter"),
        execution_profile=str(row.get("execution_profile") or ""),
        runtime_mode=str(row.get("runtime_mode") or "default"),
    )


def _resolve_snapshot_product_id(
    row: dict[str, Any],
    authoring_bundle: dict[str, Any],
    authoring_meta: dict[str, Any],
) -> str:
    # ProductRegistry skills write authoring_bundle.product_id. Older/manual skills
    # predate ProductRegistry, so skill_code is the stable legacy product key.
    return (
        _text_or_none(authoring_bundle.get("product_id"))
        or _text_or_none(authoring_meta.get("product_id"))
        or _text_or_none(row.get("skill_code"))
        or _text_or_none(row.get("skill_id"))
        or "unknown_skill_product"
    )


def _build_authoring_bundle_snapshot(
    row: dict[str, Any],
    *,
    product_id: str,
    runtime_adapter: str,
) -> dict[str, Any]:
    authoring_bundle = dict(_dict_or_empty(row.get("authoring_bundle_json")))
    capability_bundle = authoring_bundle.get("capability_bundle")
    capability_bundle = capability_bundle if isinstance(capability_bundle, dict) else {}
    authoring_meta = _dict_or_empty(row.get("authoring_meta_json"))

    snapshot = dict(authoring_bundle)
    snapshot["product_id"] = product_id
    snapshot.setdefault("review_type", row.get("applicable_review_type"))
    snapshot["runtime_adapter"] = runtime_adapter
    snapshot.setdefault("execution_profile", row.get("execution_profile"))
    for key in (
        "facts_contract_preset",
        "section_schema_preset",
        "report_template_preset",
        "parser_preset",
    ):
        if snapshot.get(key) is None:
            snapshot[key] = capability_bundle.get(key)
    if authoring_meta and "authoring_meta" not in snapshot:
        snapshot["authoring_meta"] = authoring_meta
    snapshot["launch_contract"] = infer_launch_contract(skill=row, version=row)
    return snapshot


def _selected_skill_snapshot_from_row(
    row: dict[str, Any],
    *,
    skill_id: str,
    sequence_no: int,
    attempt_no: int = 1,
) -> dict[str, Any]:
    authoring_bundle = _dict_or_empty(row.get("authoring_bundle_json"))
    authoring_meta = _dict_or_empty(row.get("authoring_meta_json"))
    runtime_adapter = _resolve_snapshot_runtime_adapter(row, authoring_bundle)
    product_id = _resolve_snapshot_product_id(row, authoring_bundle, authoring_meta)
    return {
        "skill_id": skill_id,
        "skill_version_id": row.get("skill_version_id"),
        "version_label": row.get("version_label"),
        "capability_type": row.get("capability_type") or "legacy_case_review",
        "review_type": row.get("applicable_review_type"),
        "sequence_no": sequence_no,
        "attempt_no": attempt_no,
        "snapshot_schema_version": _SELECTED_SKILL_SNAPSHOT_SCHEMA_VERSION,
        "product_id": product_id,
        "runtime_adapter": runtime_adapter,
        "authoring_bundle_snapshot": _build_authoring_bundle_snapshot(
            row,
            product_id=product_id,
            runtime_adapter=runtime_adapter,
        ),
    }


def _selected_skill_snapshot_v0_from_row(
    row: dict[str, Any],
    *,
    skill_id: str,
    sequence_no: int,
    attempt_no: int = 1,
) -> dict[str, Any]:
    return {
        "skill_id": skill_id,
        "skill_version_id": row.get("skill_version_id"),
        "version_label": row.get("version_label"),
        "capability_type": row.get("capability_type") or "legacy_case_review",
        "review_type": row.get("applicable_review_type"),
        "sequence_no": sequence_no,
        "attempt_no": attempt_no,
    }


def _validate_selected_skill_snapshot_v1(snapshot: Any) -> list[dict[str, Any]]:
    if not isinstance(snapshot, list) or not snapshot:
        raise SnapshotSchemaError("selected_skills_json_missing")
    normalized: list[dict[str, Any]] = []
    for item in snapshot:
        if not isinstance(item, dict):
            raise SnapshotSchemaError("snapshot_v1_required")
        if item.get("snapshot_schema_version") != _SELECTED_SKILL_SNAPSHOT_SCHEMA_VERSION:
            raise SnapshotSchemaError("snapshot_v1_required")
        if not _text_or_none(item.get("product_id")):
            raise SnapshotSchemaError("snapshot_product_id_missing")
        if not _text_or_none(item.get("runtime_adapter")):
            raise SnapshotSchemaError("snapshot_runtime_adapter_missing")
        bundle_snapshot = item.get("authoring_bundle_snapshot")
        if not isinstance(bundle_snapshot, dict) or not bundle_snapshot:
            raise SnapshotSchemaError("authoring_bundle_snapshot_missing")
        if not isinstance(bundle_snapshot.get("launch_contract"), dict) or not bundle_snapshot.get("launch_contract"):
            raise SnapshotSchemaError("launch_contract_missing")
        if item.get("runtime_adapter") == "clinical_table_batch" and not isinstance(bundle_snapshot.get("parser_preset"), dict):
            raise SnapshotSchemaError("parser_preset_missing_for_table_batch")
        normalized.append(dict(item))
    return normalized


def _bump_selected_skill_snapshot_attempt(snapshot: list[dict[str, Any]]) -> list[dict[str, Any]]:
    bumped: list[dict[str, Any]] = []
    for item in snapshot:
        row = dict(item)
        try:
            attempt_no = int(row.get("attempt_no") or 1)
        except (TypeError, ValueError):
            attempt_no = 1
        row["attempt_no"] = attempt_no + 1
        bumped.append(row)
    return bumped


def _resolve_selected_skill_snapshots(
    conn: Any,
    selected_skill_ids: list[str],
    *,
    force_v1: bool = False,
) -> list[dict[str, Any]]:
    """Freeze selected skill metadata for v1 orchestration.

    PR4 stores the v1 snapshot on review_runs.selected_skills_json while the
    legacy workflow still runs. Retry paths copy this snapshot instead of
    resolving latest skill versions again.
    """
    if not selected_skill_ids:
        return []
    placeholders = ",".join(["%s"] * len(selected_skill_ids))
    rows = fetch_all(
        conn,
        f"""
        SELECT s.skill_id,
               s.skill_code,
               s.applicable_review_type,
               s.execution_profile,
               s.skill_scope,
               s.domain_engine,
               s.default_launch_contract_json,
               COALESCE(s.capability_type, 'legacy_case_review') AS capability_type,
               latest.skill_version_id,
               latest.version_label,
               latest.runtime_mode,
               latest.runtime_adapter,
               latest.authoring_bundle_json,
               latest.authoring_meta_json,
               latest.runtime_bundle_json,
               latest.launch_contract_json
        FROM skills s
        LEFT JOIN LATERAL (
            SELECT sv.skill_version_id, sv.version_label, sv.runtime_mode, sv.runtime_adapter,
                   sv.authoring_bundle_json, sv.authoring_meta_json, sv.runtime_bundle_json,
                   sv.launch_contract_json
            FROM skill_versions sv
            WHERE sv.skill_id = s.skill_id
            ORDER BY
                CASE WHEN sv.is_published = 1 THEN 0 ELSE 1 END,
                sv.created_at DESC,
                sv.skill_version_id DESC
            LIMIT 1
        ) AS latest ON TRUE
        WHERE s.skill_id IN ({placeholders})
        """,
        tuple(selected_skill_ids),
    )
    by_id = {str(row.get("skill_id")): row for row in rows}
    snapshots: list[dict[str, Any]] = []
    use_v1 = force_v1 or (getattr(get_settings(), "feature_selected_skill_snapshot_v1", False) is True)
    for sequence_no, skill_id in enumerate(selected_skill_ids):
        row = by_id.get(str(skill_id)) or {}
        runtime_adapter = str(row.get("runtime_adapter") or "").strip()
        if use_v1 or runtime_adapter in _SNAPSHOT_V1_REQUIRED_RUNTIME_ADAPTERS:
            snapshots.append(
                _selected_skill_snapshot_from_row(
                    row,
                    skill_id=skill_id,
                    sequence_no=sequence_no,
                    attempt_no=1,
                )
            )
        else:
            snapshots.append(
                _selected_skill_snapshot_v0_from_row(
                    row,
                    skill_id=skill_id,
                    sequence_no=sequence_no,
                    attempt_no=1,
                )
            )
    return _pin_prescription_terminology(conn, snapshots)


def _pin_prescription_terminology(conn: Any, snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """New old-engine runs select once; retries retain selected_skills_json.

    These table/JSON inputs have no confirmed encounter hospital. Never infer
    a hospital from the uploader or a skill/version ID.
    """
    targets = [item for item in snapshots
               if item.get("runtime_adapter") in _SNAPSHOT_V1_REQUIRED_RUNTIME_ADAPTERS]
    if targets:
        from app.services.terminology_store import select_for_version

        selected = select_for_version(conn)
        for item in targets:
            item["terminology_ref"] = selected["snapshot"].ref
            item["terminology_identity"] = selected["identity"]
    return snapshots


def _split_skill_version_bundle(raw: Any) -> tuple[list[str], list[dict[str, Any]]]:
    """Return legacy display labels plus structured v1 skill-version rows.

    audit_runs.skill_version_bundle_json is intentionally dual-format during
    PR1: older rows store a string list, newer rows store dict rows. The API
    keeps skill_versions_used as string[] so existing exports/UI keep working.
    """
    if isinstance(raw, str):
        raw = loads_json(raw, [])
    if isinstance(raw, dict):
        entries = raw.get("items") if isinstance(raw.get("items"), list) else [raw]
    elif isinstance(raw, list):
        entries = raw
    else:
        entries = []

    labels: list[str] = []
    bundle: list[dict[str, Any]] = []
    for item in entries:
        if isinstance(item, dict):
            row = dict(item)
            bundle.append(row)
            label = row.get("version_label") or row.get("skill_version_id") or row.get("skill_id")
            if label:
                labels.append(str(label))
        elif item is not None:
            labels.append(str(item))
    return labels, bundle


def _normalize_case_version(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 1
    return parsed if parsed >= 1 else 1


def _ensure_review_case(
    conn: Any,
    payload: CreateReviewRequest,
    *,
    now: str,
    user_id: str,
    department_id: Optional[str] = None,
    case_id_override: Optional[str] = None,
) -> tuple[str, int]:
    if case_id_override:
        existing = fetch_one(
            conn,
            "SELECT case_id, case_version FROM review_cases WHERE case_id = %s",
            (case_id_override,),
        )
        if not existing:
            raise ValueError("case not found")
        return str(existing["case_id"]), _normalize_case_version(existing.get("case_version"))

    case_id = str(uuid.uuid4())
    execute(
        conn,
        """
        INSERT INTO review_cases(
          case_id, case_name, patient_id_masked, source_type, visit_date, patient_context_json,
          owner_user_id, department_id, case_status, case_version, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            case_id,
            payload.case_name,
            payload.patient_id_masked,
            payload.source_type,
            payload.visit_date.isoformat() if payload.visit_date else None,
            dumps_json(payload.patient_context.model_dump()),
            user_id,
            department_id,
            "active",
            1,
            now,
        ),
    )

    for index, file_id in enumerate(payload.file_ids, start=1):
        execute(
            conn,
            "INSERT INTO review_case_files(case_file_id, case_id, file_id, file_order, created_at) VALUES (%s, %s, %s, %s, %s)",
            (str(uuid.uuid4()), case_id, file_id, index, now),
        )

    return case_id, 1


def _freeze_review_kb_scope(conn: Any, runtime_options: dict[str, Any], readable_doc_ids: list[str]) -> None:
    """Freeze one effective review scope, after intersecting request and ACL.

    An omitted selector means all currently readable documents; an explicitly
    supplied empty selector means none. Request selectors are consumed here,
    never persisted as a second frozen scope. `_accessible_kb_doc_ids` remains
    the review runtime's canonical snapshot (including an intentional []).
    """
    context = runtime_options.get("skill_run_context")
    context = dict(context) if isinstance(context, dict) else {}
    scope = context.get("kb_scope", {})
    if not isinstance(scope, dict):
        raise ValueError("review_kb_scope_malformed")
    def ids(key: str) -> list[str]:
        value = scope.get(key, [])
        if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
            raise ValueError("review_kb_scope_malformed")
        return list(dict.fromkeys(item.strip() for item in value))
    docs, collections = ids("doc_ids"), ids("collection_ids")
    readable = list(dict.fromkeys(readable_doc_ids))
    if docs:
        requested = set(docs)
    elif collections:
        rows = fetch_all(conn, """SELECT DISTINCT d.doc_id FROM kb_documents d
            JOIN files f ON f.file_id=d.source_file_id WHERE f.folder_id=ANY(%s)""", (collections,))
        requested = {row["doc_id"] for row in rows}
    elif "doc_ids" in scope or "collection_ids" in scope:
        requested = set()
    else:
        requested = set(readable)
    runtime_options["_accessible_kb_doc_ids"] = [doc_id for doc_id in readable if doc_id in requested]
    context.pop("kb_scope", None)
    if "skill_run_context" in runtime_options:
        runtime_options["skill_run_context"] = context
    # Review RuntimeOptions does not expose a top-level selector. Never retain
    # a caller-supplied competing snapshot in the persisted run.
    runtime_options.pop("kb_scope", None)


def create_review(
    conn: Any,
    payload: CreateReviewRequest,
    *,
    user_id: str = "system",
    case_id_override: Optional[str] = None,
) -> tuple[str, str]:
    review_types, selected_skill_ids = _resolve_review_input(conn, payload, user_id=user_id)
    selected_skill_snapshots = _resolve_selected_skill_snapshots(conn, selected_skill_ids)
    _load_files(conn, payload.file_ids)
    _validate_review_launch_input(
        conn,
        payload,
        selected_skill_ids=selected_skill_ids,
        case_id_override=case_id_override,
    )
    engine_profile = _apply_engine_routing(conn, selected_skill_ids, review_types)

    now = utc_now_iso()
    run_id = str(uuid.uuid4())
    runtime_options = payload.runtime_options.model_dump()
    runtime_options["selected_skill_ids"] = selected_skill_ids
    runtime_options["_user_id"] = user_id
    runtime_options = _sanitize_debug_override_runtime(runtime_options)

    from app.services.library_access_service import resolve_readable_doc_ids

    _user_role = "admin"
    if user_id != "system":
        from app.services.auth_service import get_user_by_id

        _u = get_user_by_id(conn, user_id)
        if _u:
            _user_role = _u.get("role", "admin")
    _freeze_review_kb_scope(conn, runtime_options, resolve_readable_doc_ids(
        conn,
        user_id=user_id,
        is_admin=(_user_role == "admin"),
    ))

    # Freeze PDF parse strategy (consistent with queued review creation path)
    from app.services.system_settings_service import get_kb_default_pdf_parse_strategy as _get_ps
    runtime_options["_parse_strategy"] = _get_ps(conn)
    _assert_kb_bindings_ready(
        conn,
        selected_skill_ids,
        review_types,
        strict_mode=bool(runtime_options.get("strict_mode", True)),
        allow_case_only=bool(runtime_options.get("allow_case_only", False)),
    )

    # Phase 1: resolve approval status and department snapshot
    _approval_status, _dept_id = _resolve_review_approval_and_dept(conn, selected_skill_ids, user_id)

    case_id, case_version = _ensure_review_case(
        conn,
        payload,
        now=now,
        user_id=user_id,
        department_id=_dept_id,
        case_id_override=case_id_override,
    )

    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, skill_ids_json, selected_skills_json, runner_scope, primary_skill_id,
          status, final_outcome, runtime_options_json, engine_profile, case_snapshot_version, owner_user_id, visibility_scope,
          department_id, approval_status, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            dumps_json(review_types),
            dumps_json(selected_skill_ids),
            dumps_json(selected_skill_snapshots),
            "case",
            selected_skill_ids[0] if len(selected_skill_ids) == 1 else None,
            "queued",
            "normal",
            dumps_json(runtime_options),
            engine_profile,
            case_version,
            user_id,
            "user",
            _dept_id,
            _approval_status,
            now,
        ),
    )

    claim = claim_review_run_for_execution(conn, run_id)
    if not claim.get("claimed"):
        return run_id, str(claim.get("status") or "queued")

    try:
        state = _build_workflow_state(conn, run_id)
        effective_engine_profile = str(claim.get("engine_profile") or engine_profile or "medical_strict")
        final_state = run_engine_workflow(effective_engine_profile, conn, state)
        conn.commit()
        return run_id, final_state["status"]
    except Exception as exc:
        _mark_review_run_failed(run_id, str(exc), error_stage="execution")
        raise


def _resolve_review_input(
    conn: Any, payload: CreateReviewRequest, *, user_id: str = "system", role: str = "",
) -> tuple[list[str], list[str]]:
    """Bridge skill_ids → review_types for dual-stack transition.

    Returns (review_types, selected_skill_ids).
    - If payload.skill_ids is provided: validate via bridge, derive review_types
    - If only payload.review_types is provided (legacy): use directly
    - At least one of skill_ids or review_types must be non-empty
    """
    # Resolve user role for visibility check
    _user_role = role
    if not _user_role:
        _user_role = "admin"
        if user_id != "system":
            from app.services.auth_service import get_user_by_id
            _u = get_user_by_id(conn, user_id)
            if _u:
                _user_role = _u.get("role", "member")  # default to member, not admin

    if payload.skill_ids:
        # New path: skill_ids → review_types via bridge
        review_types, selected_skill_ids = validate_and_prepare_graph_input(
            conn, payload.skill_ids, user_id=user_id, role=_user_role,
        )
        return review_types, selected_skill_ids

    # Legacy path: review_types directly — still enforce skill visibility
    review_types = payload.review_types or []
    _assert_review_types(review_types)
    selected = payload.runtime_options.selected_skill_ids
    selected_skill_ids = _assert_selected_skills(conn, selected, review_types)
    # Validate visibility on resolved skills (same as skill_ids path)
    if selected_skill_ids:
        from app.services.visibility_policy import visibility_where
        vis_sql, vis_params = visibility_where(user_id=user_id, role=_user_role, table_alias="")
        placeholders = ",".join(["%s"] * len(selected_skill_ids))
        accessible = fetch_all(
            conn,
            f"SELECT skill_id FROM skills WHERE skill_id IN ({placeholders}) AND ({vis_sql})",
            tuple(selected_skill_ids) + tuple(vis_params),
        )
        accessible_ids = {r["skill_id"] for r in accessible}
        denied = set(selected_skill_ids) - accessible_ids
        if denied:
            raise ValueError(f"no access to skills: {denied}")
    return review_types, selected_skill_ids


def create_review_async(conn: Any, payload: CreateReviewRequest, *, user_id: str = "system") -> tuple[str, str]:
    """Create a review and enqueue processing to the ARQ worker.

    Returns immediately with status 'queued'. The actual workflow
    processing happens asynchronously in the background worker.
    """
    review_types, selected_skill_ids = _resolve_review_input(conn, payload, user_id=user_id)
    selected_skill_snapshots = _resolve_selected_skill_snapshots(conn, selected_skill_ids)
    _load_files(conn, payload.file_ids)
    _validate_review_launch_input(
        conn,
        payload,
        selected_skill_ids=selected_skill_ids,
    )
    engine_profile = _apply_engine_routing(conn, selected_skill_ids, review_types)

    now = utc_now_iso()
    run_id = str(uuid.uuid4())
    runtime_options = payload.runtime_options.model_dump()
    runtime_options["selected_skill_ids"] = selected_skill_ids
    runtime_options["_user_id"] = user_id
    runtime_options = _sanitize_debug_override_runtime(runtime_options)

    from app.services.library_access_service import resolve_readable_doc_ids

    _user_role = "admin"
    if user_id != "system":
        from app.services.auth_service import get_user_by_id

        _u = get_user_by_id(conn, user_id)
        if _u:
            _user_role = _u.get("role", "admin")
    _freeze_review_kb_scope(conn, runtime_options, resolve_readable_doc_ids(
        conn,
        user_id=user_id,
        is_admin=(_user_role == "admin"),
    ))

    # Freeze PDF parse strategy (consistent with queued review creation path)
    from app.services.system_settings_service import get_kb_default_pdf_parse_strategy as _get_ps2
    runtime_options["_parse_strategy"] = _get_ps2(conn)

    _assert_kb_bindings_ready(
        conn,
        selected_skill_ids,
        review_types,
        strict_mode=bool(runtime_options.get("strict_mode", True)),
        allow_case_only=bool(runtime_options.get("allow_case_only", False)),
    )

    case_id, case_version = _ensure_review_case(
        conn,
        payload,
        now=now,
        user_id=user_id,
    )

    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, skill_ids_json, selected_skills_json, runner_scope, primary_skill_id,
          status, final_outcome, runtime_options_json, engine_profile, case_snapshot_version, owner_user_id, visibility_scope, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            dumps_json(review_types),
            dumps_json(selected_skill_ids),
            dumps_json(selected_skill_snapshots),
            "case",
            selected_skill_ids[0] if len(selected_skill_ids) == 1 else None,
            "queued",
            "normal",
            dumps_json(runtime_options),
            engine_profile,
            case_version,
            user_id,
            "user",
            now,
        ),
    )
    _append_review_terminal_event(
        conn,
        run_id,
        event_type="queued",
        status="queued",
        label="排队中",
        payload={"node": "__queued__"},
    )
    conn.commit()

    # Enqueue to ARQ worker for async processing
    try:
        import asyncio

        settings = get_settings()

        async def _enqueue():
            await _enqueue_review_workflow_job(settings.redis_url, run_id)

        async def _enqueue_with_observability() -> None:
            try:
                await _enqueue()
            except Exception as exc:
                _log_review_enqueue_failure(run_id, exc)
                setattr(exc, "_review_enqueue_logged", True)
                raise

        # If we're already in an event loop, schedule enqueue in the background and
        # return queued immediately. Any later enqueue failure is recorded via
        # _enqueue_with_observability instead of falling back to inline execution.
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(_enqueue_with_observability())
            task.add_done_callback(_consume_review_enqueue_result)
        except RuntimeError:
            asyncio.run(_enqueue_with_observability())

    except Exception:
        # Only enqueue setup / no-event-loop failures fall back to inline processing.
        claim = claim_review_run_for_execution(conn, run_id)
        if not claim.get("claimed"):
            return run_id, str(claim.get("status") or "queued")
        state = _build_workflow_state(conn, run_id)
        effective_engine_profile = str(claim.get("engine_profile") or engine_profile or "medical_strict")
        final_state = run_engine_workflow(effective_engine_profile, conn, state)
        conn.commit()
        return run_id, final_state["status"]

    return run_id, "queued"


async def create_review_queued(
    conn: Any,
    payload: CreateReviewRequest,
    *,
    user_id: str = "system",
    role: str = "",
    case_id_override: Optional[str] = None,
    inherited_snapshot: Optional[list[dict[str, Any]]] = None,
) -> tuple[str, str]:
    """Create a case review run and hand it off to the durable ARQ queue."""
    review_types, selected_skill_ids = _resolve_review_input(conn, payload, user_id=user_id, role=role)
    if inherited_snapshot is not None:
        if getattr(get_settings(), "feature_retry_inherit_snapshot", False) is not True:
            raise SnapshotSchemaError("retry_inherit_snapshot_disabled")
        selected_skill_snapshots = _bump_selected_skill_snapshot_attempt(
            _validate_selected_skill_snapshot_v1(inherited_snapshot)
        )
    else:
        selected_skill_snapshots = _resolve_selected_skill_snapshots(conn, selected_skill_ids)
    _load_files(conn, payload.file_ids)
    _validate_review_launch_input(
        conn,
        payload,
        selected_skill_ids=selected_skill_ids,
        case_id_override=case_id_override,
    )
    engine_profile = _apply_engine_routing(conn, selected_skill_ids, review_types)

    now = utc_now_iso()
    run_id = str(uuid.uuid4())
    runtime_options = payload.runtime_options.model_dump()
    runtime_options["selected_skill_ids"] = selected_skill_ids
    runtime_options["_user_id"] = user_id
    runtime_options = _sanitize_debug_override_runtime(runtime_options)

    from app.services.library_access_service import resolve_readable_doc_ids
    from app.services.system_settings_service import get_kb_default_pdf_parse_strategy

    _user_role = "admin"
    if user_id != "system":
        from app.services.auth_service import get_user_by_id

        _u = get_user_by_id(conn, user_id)
        if _u:
            _user_role = _u.get("role", "admin")

    _freeze_review_kb_scope(conn, runtime_options, resolve_readable_doc_ids(
        conn,
        user_id=user_id,
        is_admin=(_user_role == "admin"),
    ))
    runtime_options["_parse_strategy"] = get_kb_default_pdf_parse_strategy(conn)

    _assert_kb_bindings_ready(
        conn,
        selected_skill_ids,
        review_types,
        strict_mode=bool(runtime_options.get("strict_mode", True)),
        allow_case_only=bool(runtime_options.get("allow_case_only", False)),
    )

    _approval_status, _dept_id = _resolve_review_approval_and_dept(conn, selected_skill_ids, user_id)
    case_id, case_version = _ensure_review_case(
        conn,
        payload,
        now=now,
        user_id=user_id,
        department_id=_dept_id,
        case_id_override=case_id_override,
    )

    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, skill_ids_json, selected_skills_json, runner_scope, primary_skill_id,
          status, final_outcome, runtime_options_json, engine_profile, case_snapshot_version, owner_user_id, visibility_scope,
          department_id, approval_status, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            dumps_json(review_types),
            dumps_json(selected_skill_ids),
            dumps_json(selected_skill_snapshots),
            "case",
            selected_skill_ids[0] if len(selected_skill_ids) == 1 else None,
            "enqueueing",
            "normal",
            dumps_json(runtime_options),
            engine_profile,
            case_version,
            user_id,
            "user",
            _dept_id,
            _approval_status,
            now,
        ),
    )
    _append_review_terminal_event(
        conn,
        run_id,
        event_type="enqueueing",
        status="enqueueing",
        label="排队中",
        payload={"node": "__enqueueing__"},
    )
    conn.commit()

    settings = get_settings()
    try:
        await _enqueue_review_workflow_job(settings.redis_url, run_id)
    except Exception as exc:
        _log_review_enqueue_failure(run_id, exc, only_if_status="enqueueing")
        current = fetch_one(conn, "SELECT status FROM review_runs WHERE run_id = %s", (run_id,)) or {}
        current_status = str(current.get("status") or "failed").strip() or "failed"
        if current_status == "cancelled":
            return run_id, "cancelled"
        try:
            with get_conn() as err_conn:
                _append_review_terminal_event(
                    err_conn,
                    run_id,
                    event_type="error",
                    status="failed",
                    label="排队失败",
                    detail=str(exc)[:500],
                )
                err_conn.commit()
        except Exception:
            _logger.exception("Failed to append enqueue error event for run_id=%s", run_id)
        try:
            push_error(run_id, str(exc)[:500])
        except Exception:
            _logger.exception("Failed to emit enqueue error progress for run_id=%s", run_id)
        return run_id, "failed"

    enqueued_at = utc_now_iso()
    update_result = execute(
        conn,
        """
        UPDATE review_runs
        SET status = %s,
            enqueued_at = %s
        WHERE run_id = %s
          AND status = %s
        """,
        ("queued", enqueued_at, run_id, "enqueueing"),
    )
    conn.commit()
    if getattr(update_result, "rowcount", 0):
        _append_review_terminal_event(
            conn,
            run_id,
            event_type="queued",
            status="queued",
            label="排队中",
            payload={"node": "__queued__"},
        )
        conn.commit()
        push_event(run_id, ProgressEvent(node="__queued__", status="queued", label="排队中"))
        return run_id, "queued"

    current = fetch_one(conn, "SELECT status FROM review_runs WHERE run_id = %s", (run_id,)) or {}
    return run_id, str(current.get("status") or "queued")


_EXTERNAL_REVIEW_RUNTIME_OPTION_KEYS = {
    "strict_mode",
    "evidence_detail_level",
    "allow_insufficient_judgement",
    "allow_case_only",
    "strict_high_risk_gate",
    "cross_bucket_dedup",
}


def _external_review_runtime_options(raw: Any) -> RuntimeOptions:
    if not isinstance(raw, dict):
        raw = {}
    safe = {
        str(key): value
        for key, value in raw.items()
        if str(key) in _EXTERNAL_REVIEW_RUNTIME_OPTION_KEYS and not str(key).startswith("_")
    }
    return RuntimeOptions(**safe)


def _external_selected_skill_snapshots(
    conn: Any,
    selected_skill_ids: list[str],
    skill_version_id: str,
) -> list[dict[str, Any]]:
    if not skill_version_id:
        raise ValueError("case_review_pdf requires skill_version_id")
    if len(selected_skill_ids) != 1:
        raise ValueError("case_review_pdf requires exactly one selected skill for a pinned version")
    row = fetch_one(
        conn,
        """
        SELECT s.skill_id,
               s.skill_code,
               s.applicable_review_type,
               s.execution_profile,
               s.skill_scope,
               s.domain_engine,
               s.default_launch_contract_json,
               COALESCE(s.capability_type, 'legacy_case_review') AS capability_type,
               sv.skill_version_id,
               sv.version_label,
               sv.runtime_mode,
               sv.runtime_adapter,
               sv.authoring_bundle_json,
               sv.authoring_meta_json,
               sv.runtime_bundle_json,
               sv.launch_contract_json
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_version_id = %s
          AND sv.skill_id = %s
          AND sv.is_published = 1
        LIMIT 1
        """,
        (skill_version_id, selected_skill_ids[0]),
    )
    if not row:
        raise ValueError("case_review_pdf pinned skill_version_id is not available")
    runtime_adapter = str(row.get("runtime_adapter") or "").strip()
    if (
        getattr(get_settings(), "feature_selected_skill_snapshot_v1", False) is not True
        and runtime_adapter not in _SNAPSHOT_V1_REQUIRED_RUNTIME_ADAPTERS
    ):
        return [
            _selected_skill_snapshot_v0_from_row(
                dict(row),
                skill_id=str(row.get("skill_id") or selected_skill_ids[0]),
                sequence_no=0,
                attempt_no=1,
            )
        ]
    return _pin_prescription_terminology(conn, [
        _selected_skill_snapshot_from_row(
            dict(row),
            skill_id=str(row.get("skill_id") or selected_skill_ids[0]),
            sequence_no=0,
            attempt_no=1,
        )
    ])


def _external_case_review_kb_docs_required(conn: Any, skill_version_id: str) -> bool:
    version_id = str(skill_version_id or "").strip()
    if not version_id:
        return True
    row = fetch_one(
        conn,
        "SELECT launch_contract_json FROM skill_versions WHERE skill_version_id = %s LIMIT 1",
        (version_id,),
    )
    launch_contract = loads_json((row or {}).get("launch_contract_json"), {})
    return not (isinstance(launch_contract, dict) and launch_contract.get("needs_kb_docs") is False)


async def submit_external_review(
    conn: Any,
    *,
    tenant_id: str,
    facade_user_id: str,
    external_run_id: str,
    exposure_id: str,
    selected_skill_ids: list[str],
    kb_doc_ids: list[str],
    artifact_file_id: str,
    artifact_id: str,
    mode: str,
    idempotency_key: str | None,
    request_options: dict,
) -> dict[str, str]:
    """Submit an externally-owned case PDF through the review runtime.

    This intentionally overlaps with create_review_queued but diverges where the
    facade needs stricter trust boundaries: KB scope is an explicit allowlist
    intersection, and review_runs.external_run_id is written in the INSERT.
    """
    if not selected_skill_ids:
        raise ValueError("case_review_pdf requires selected_skill_ids")
    request_options = request_options if isinstance(request_options, dict) else {}
    skill_version_id = str(request_options.get("skill_version_id") or "").strip()
    kb_docs_required = _external_case_review_kb_docs_required(conn, skill_version_id)
    configured_kb_doc_ids = [str(doc_id or "").strip() for doc_id in (kb_doc_ids or []) if str(doc_id or "").strip()]
    if kb_docs_required and not configured_kb_doc_ids:
        raise ValueError("case_review_pdf requires kb_doc_ids")

    runtime_options_raw = request_options.get("runtime_options")
    runtime_options_model = _external_review_runtime_options(runtime_options_raw if isinstance(runtime_options_raw, dict) else {})
    payload = CreateReviewRequest(
        case_name=str(request_options.get("case_name") or f"external case {external_run_id}")[:200],
        patient_id_masked=str(request_options.get("patient_id_masked") or f"external:{external_run_id[-8:]}")[:120],
        file_ids=[artifact_file_id],
        source_type="other",
        skill_ids=selected_skill_ids,
        patient_context=PatientContext(**(request_options.get("patient_context") if isinstance(request_options.get("patient_context"), dict) else {})),
        runtime_options=runtime_options_model,
    )

    review_types, selected_skill_ids = _resolve_review_input(conn, payload, user_id=facade_user_id, role="member")
    selected_skill_snapshots = _external_selected_skill_snapshots(conn, selected_skill_ids, skill_version_id)
    _load_external_facade_artifact_file(
        conn,
        file_id=artifact_file_id,
        external_run_id=external_run_id,
        artifact_id=artifact_id,
        facade_user_id=facade_user_id,
    )
    _validate_review_launch_input(
        conn,
        payload,
        selected_skill_ids=selected_skill_ids,
    )
    engine_profile = _apply_engine_routing(conn, selected_skill_ids, review_types)

    from app.services.library_access_service import resolve_readable_doc_ids
    from app.services.system_settings_service import get_kb_default_pdf_parse_strategy

    allowed_doc_ids: list[str] = []
    if kb_docs_required:
        readable_doc_ids = set(
            str(doc_id)
            for doc_id in resolve_readable_doc_ids(conn, user_id=facade_user_id, is_admin=False)
        )
        bound_doc_ids = _bound_reference_doc_ids(conn, selected_skill_ids)
        allowed_doc_ids = [
            doc_id for doc_id in configured_kb_doc_ids if doc_id in readable_doc_ids and doc_id in bound_doc_ids
        ]
        if not allowed_doc_ids:
            raise ValueError("case_review_pdf KB scope is empty")

    now = utc_now_iso()
    run_id = str(uuid.uuid4())
    runtime_options = payload.runtime_options.model_dump()
    runtime_options["selected_skill_ids"] = selected_skill_ids
    runtime_options["_user_id"] = facade_user_id
    _freeze_review_kb_scope(conn, runtime_options, allowed_doc_ids)
    runtime_options["_parse_strategy"] = get_kb_default_pdf_parse_strategy(conn)
    runtime_options["version_id_for_run"] = skill_version_id
    runtime_options = _sanitize_debug_override_runtime(runtime_options)

    if kb_docs_required:
        _assert_kb_bindings_ready(
            conn,
            selected_skill_ids,
            review_types,
            strict_mode=bool(runtime_options.get("strict_mode", True)),
            allow_case_only=bool(runtime_options.get("allow_case_only", False)),
        )
    _approval_status, _dept_id = _resolve_review_approval_and_dept(conn, selected_skill_ids, facade_user_id)
    case_id, case_version = _ensure_review_case(
        conn,
        payload,
        now=now,
        user_id=facade_user_id,
        department_id=_dept_id,
    )

    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, skill_ids_json, selected_skills_json, runner_scope, primary_skill_id,
          status, final_outcome, runtime_options_json, engine_profile, case_snapshot_version, owner_user_id, visibility_scope,
          department_id, approval_status, external_run_id, runtime_origin, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            dumps_json(review_types),
            dumps_json(selected_skill_ids),
            dumps_json(selected_skill_snapshots),
            "case",
            selected_skill_ids[0] if len(selected_skill_ids) == 1 else None,
            "enqueueing",
            "normal",
            dumps_json(runtime_options),
            engine_profile,
            case_version,
            facade_user_id,
            "user",
            _dept_id,
            _approval_status,
            external_run_id,
            "external_facade",
            now,
        ),
    )
    _append_review_terminal_event(
        conn,
        run_id,
        event_type="enqueueing",
        status="enqueueing",
        label="排队中",
        payload={"node": "__enqueueing__"},
    )
    conn.commit()

    settings = get_settings()
    try:
        await _enqueue_review_workflow_job(settings.redis_url, run_id)
    except Exception as exc:
        _log_review_enqueue_failure(run_id, exc, only_if_status="enqueueing")
        try:
            push_error(run_id, str(exc)[:500])
        except Exception:
            _logger.exception("Failed to emit enqueue error progress for run_id=%s", run_id)
        return {"kind": "review_run", "run_id": run_id, "case_id": case_id, "status": "failed"}

    enqueued_at = utc_now_iso()
    update_result = execute(
        conn,
        """
        UPDATE review_runs
        SET status = %s,
            enqueued_at = %s
        WHERE run_id = %s
          AND status = %s
        """,
        ("queued", enqueued_at, run_id, "enqueueing"),
    )
    conn.commit()
    if getattr(update_result, "rowcount", 0):
        _append_review_terminal_event(
            conn,
            run_id,
            event_type="queued",
            status="queued",
            label="排队中",
            payload={"node": "__queued__"},
        )
        conn.commit()
        push_event(run_id, ProgressEvent(node="__queued__", status="queued", label="排队中"))

    return {"kind": "review_run", "run_id": run_id, "case_id": case_id, "status": "queued"}


async def submit_external_prescription_json_review(
    conn: Any,
    *,
    tenant_id: str,
    facade_user_id: str,
    external_run_id: str,
    exposure_id: str,
    selected_skill_ids: list[str],
    skill_version_id: str,
    kb_doc_ids: list[str],
    prescription_json: dict[str, Any],
    mode: str,
    idempotency_key: str | None,
    request_options: dict,
) -> dict[str, str]:
    """Submit externally-owned prescription JSON through the clinical review runtime."""
    if len(selected_skill_ids) != 1:
        raise ValueError("clinical_prescription_review requires exactly one selected skill")
    configured_kb_doc_ids = [str(doc_id or "").strip() for doc_id in (kb_doc_ids or []) if str(doc_id or "").strip()]
    if not configured_kb_doc_ids:
        raise ValueError("clinical_prescription_review requires kb_doc_ids")
    if not str(skill_version_id or "").strip():
        raise ValueError("clinical_prescription_review requires skill_version_id")

    request_options = request_options if isinstance(request_options, dict) else {}
    runtime_options_raw = request_options.get("runtime_options")
    runtime_options_model = _external_review_runtime_options(runtime_options_raw if isinstance(runtime_options_raw, dict) else {})
    job_id = str(request_options.get("job_id") or prescription_json.get("job_id") or external_run_id).strip()
    facade_patient_id = f"external:{external_run_id[-8:]}"
    payload = CreateReviewRequest(
        case_name=f"PPI-Single {job_id}"[:200],
        patient_id_masked=facade_patient_id[:120],
        file_ids=[],
        source_type="other",
        skill_ids=selected_skill_ids,
        patient_context=PatientContext(),
        runtime_options=runtime_options_model,
    )

    review_types, selected_skill_ids = _resolve_review_input(conn, payload, user_id=facade_user_id, role="member")
    selected_skill_snapshots = _external_selected_skill_snapshots(conn, selected_skill_ids, skill_version_id)
    if str(selected_skill_snapshots[0].get("runtime_adapter") or "") != "clinical_prescription_json":
        raise ValueError("clinical_prescription_review requires a clinical_prescription_json skill version")
    _validate_review_launch_input(
        conn,
        payload,
        selected_skill_ids=selected_skill_ids,
    )
    engine_profile = _apply_engine_routing(conn, selected_skill_ids, review_types)

    from app.services.library_access_service import resolve_readable_doc_ids
    from app.services.system_settings_service import get_kb_default_pdf_parse_strategy

    readable_doc_ids = set(
        str(doc_id)
        for doc_id in resolve_readable_doc_ids(conn, user_id=facade_user_id, is_admin=False)
    )
    bound_doc_ids = _bound_reference_doc_ids(conn, selected_skill_ids)
    allowed_doc_ids = [
        doc_id for doc_id in configured_kb_doc_ids if doc_id in readable_doc_ids and doc_id in bound_doc_ids
    ]
    if not allowed_doc_ids:
        raise ValueError("clinical_prescription_review KB scope is empty")

    now = utc_now_iso()
    run_id = str(uuid.uuid4())
    runtime_options = payload.runtime_options.model_dump()
    runtime_options["selected_skill_ids"] = selected_skill_ids
    runtime_options["_user_id"] = facade_user_id
    _freeze_review_kb_scope(conn, runtime_options, allowed_doc_ids)
    runtime_options["_parse_strategy"] = get_kb_default_pdf_parse_strategy(conn)
    runtime_options["version_id_for_run"] = skill_version_id
    runtime_options["skill_run_context"] = {
        **(runtime_options.get("skill_run_context") if isinstance(runtime_options.get("skill_run_context"), dict) else {}),
        "inline_input": {
            **(
                runtime_options.get("skill_run_context", {}).get("inline_input")
                if isinstance(runtime_options.get("skill_run_context"), dict)
                and isinstance(runtime_options.get("skill_run_context", {}).get("inline_input"), dict)
                else {}
            ),
            "prescription_json": prescription_json,
        },
    }
    runtime_options = _sanitize_debug_override_runtime(runtime_options)

    _assert_kb_bindings_ready(
        conn,
        selected_skill_ids,
        review_types,
        strict_mode=bool(runtime_options.get("strict_mode", True)),
        allow_case_only=bool(runtime_options.get("allow_case_only", False)),
    )
    _approval_status, _dept_id = _resolve_review_approval_and_dept(conn, selected_skill_ids, facade_user_id)
    case_id, case_version = _ensure_review_case(
        conn,
        payload,
        now=now,
        user_id=facade_user_id,
        department_id=_dept_id,
    )

    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, skill_ids_json, selected_skills_json, runner_scope, primary_skill_id,
          status, final_outcome, runtime_options_json, engine_profile, case_snapshot_version, owner_user_id, visibility_scope,
          department_id, approval_status, external_run_id, runtime_origin, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            dumps_json(review_types),
            dumps_json(selected_skill_ids),
            dumps_json(selected_skill_snapshots),
            "case",
            selected_skill_ids[0],
            "enqueueing",
            "normal",
            dumps_json(runtime_options),
            engine_profile,
            case_version,
            facade_user_id,
            "user",
            _dept_id,
            _approval_status,
            external_run_id,
            "external_facade",
            now,
        ),
    )
    _append_review_terminal_event(
        conn,
        run_id,
        event_type="enqueueing",
        status="enqueueing",
        label="排队中",
        payload={"node": "__enqueueing__"},
    )
    conn.commit()

    settings = get_settings()
    try:
        await _enqueue_review_workflow_job(settings.redis_url, run_id)
    except Exception as exc:
        _log_review_enqueue_failure(run_id, exc, only_if_status="enqueueing")
        try:
            push_error(run_id, str(exc)[:500])
        except Exception:
            _logger.exception("Failed to emit enqueue error progress for run_id=%s", run_id)
        return {"kind": "review_run", "run_id": run_id, "case_id": case_id, "status": "failed"}

    enqueued_at = utc_now_iso()
    update_result = execute(
        conn,
        """
        UPDATE review_runs
        SET status = %s,
            enqueued_at = %s
        WHERE run_id = %s
          AND status = %s
        """,
        ("queued", enqueued_at, run_id, "enqueueing"),
    )
    conn.commit()
    if getattr(update_result, "rowcount", 0):
        _append_review_terminal_event(
            conn,
            run_id,
            event_type="queued",
            status="queued",
            label="排队中",
            payload={"node": "__queued__"},
        )
        conn.commit()
        push_event(run_id, ProgressEvent(node="__queued__", status="queued", label="排队中"))

    return {"kind": "review_run", "run_id": run_id, "case_id": case_id, "status": "queued"}



def _build_retry_review_payload(
    conn: Any,
    run_id: str,
    reason: str = "manual_retry",
    runtime_options_patch: Optional[dict[str, Any]] = None,
    user_id: str = "system",
) -> tuple[CreateReviewRequest, str, str, list[dict[str, Any]]]:
    base = fetch_one(conn, "SELECT * FROM review_runs WHERE run_id = %s", (run_id,))
    if not base:
        raise ValueError("run not found")

    case = fetch_one(conn, "SELECT * FROM review_cases WHERE case_id = %s", (base["case_id"],))
    files = fetch_all(conn, "SELECT file_id FROM review_case_files WHERE case_id = %s", (base["case_id"],))

    runtime_opts = loads_json(base["runtime_options_json"], {})
    if isinstance(runtime_options_patch, dict) and runtime_options_patch:
        runtime_opts.update(runtime_options_patch)
    runtime_opts["retry_reason"] = reason
    runtime_opts["retry_parent_run_id"] = run_id

    # PR5: preserve original run's user_id for retrieval scope;
    # fall back to caller's identity if the original run has none.
    effective_user_id = runtime_opts.get("_user_id") or user_id

    # Reconstruct with both skill_ids (new) and review_types (legacy fallback)
    saved_skill_ids = loads_json(base.get("skill_ids_json"), [])
    saved_review_types = loads_json(base["review_types_json"], [])
    if getattr(get_settings(), "feature_retry_inherit_snapshot", False) is not True:
        raise SnapshotSchemaError("retry_inherit_snapshot_disabled")
    inherited_snapshot = _validate_selected_skill_snapshot_v1(
        loads_json(base.get("selected_skills_json"), [])
    )

    payload = CreateReviewRequest(
        case_name=case["case_name"],
        patient_id_masked=case["patient_id_masked"],
        file_ids=[item["file_id"] for item in files],
        source_type=case["source_type"] or "other",
        visit_date=case["visit_date"],
        skill_ids=saved_skill_ids,
        review_types=saved_review_types if not saved_skill_ids else None,
        patient_context=loads_json(case["patient_context_json"], {}),
        runtime_options=runtime_opts,
    )

    return payload, effective_user_id, str(base["case_id"]), inherited_snapshot


async def retry_review_queued(
    conn: Any,
    run_id: str,
    reason: str = "manual_retry",
    runtime_options_patch: Optional[dict[str, Any]] = None,
    user_id: str = "system",
    role: str = "",
) -> tuple[str, str]:
    payload, effective_user_id, case_id, inherited_snapshot = _build_retry_review_payload(
        conn,
        run_id,
        reason=reason,
        runtime_options_patch=runtime_options_patch,
        user_id=user_id,
    )

    return await create_review_queued(
        conn,
        payload,
        user_id=effective_user_id,
        role=role,
        case_id_override=case_id,
        inherited_snapshot=inherited_snapshot,
    )


def _build_workflow_state(conn: Any, run_id: str) -> GraphState:
    run = fetch_one(conn, "SELECT * FROM review_runs WHERE run_id = %s", (run_id,))
    case = fetch_one(conn, "SELECT * FROM review_cases WHERE case_id = %s", (run["case_id"],))
    case_files = fetch_all(
        conn,
        """
        SELECT
          f.*,
          rcf.file_order
        FROM review_case_files rcf
        JOIN files f ON f.file_id = rcf.file_id
        WHERE rcf.case_id = %s
        ORDER BY COALESCE(rcf.file_order, 2147483647) ASC, rcf.created_at ASC, rcf.case_file_id ASC
        """,
        (run["case_id"],),
    )

    rt_opts = loads_json(run["runtime_options_json"], {})
    selected_skills = loads_json(run.get("selected_skills_json"), [])
    primary_snapshot = selected_skills[0] if selected_skills and isinstance(selected_skills[0], dict) else {}
    preloaded_skill_config = primary_snapshot.get("authoring_bundle_snapshot")
    preloaded_skill_config = preloaded_skill_config if isinstance(preloaded_skill_config, dict) else {}
    case_version = _normalize_case_version(run.get("case_snapshot_version") or case.get("case_version"))
    effective_user_id = (
        str(rt_opts.get("_user_id") or "").strip()
        or str(run.get("owner_user_id") or "").strip()
        or "system"
    )
    return GraphState(
        run_id=run_id,
        case_id=run["case_id"],
        case_version=case_version,
        user_id=effective_user_id,
        review_types=loads_json(run["review_types_json"], []),
        selected_skills=selected_skills,
        product_id=str(primary_snapshot.get("product_id") or ""),
        runtime_adapter=str(primary_snapshot.get("runtime_adapter") or ""),
        preloaded_skill_config=preloaded_skill_config,
        terminology_ref=primary_snapshot.get("terminology_ref"),
        terminology_identity=primary_snapshot.get("terminology_identity"),
        runtime_options=rt_opts,
        patient_context=loads_json(case["patient_context_json"], {}),
        files=case_files,
        llm_events=[],
        errors=[],
        warnings=[],
        flags={"insufficient_info": False, "blocked": False},
    )


def _normalize_date_filter(raw: Optional[str], *, is_end: bool) -> Optional[str]:
    if not raw:
        return None

    value = raw.strip()
    if not value:
        return None

    try:
        if "T" in value:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            day = date.fromisoformat(value)
            dt = datetime.combine(day, time.max if is_end else time.min)

        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except ValueError:
        return value


# ── Shared-safe helpers ──────────────────────────────────────────


def to_shared_safe_list_item(item: dict) -> dict:
    """Mask PII from a review list item for shared/system visibility."""
    item["case_name"] = f"共享分析 #{item['run_id'][:6]}"
    item.pop("patient_id_masked", None)
    return item


def _extract_platform_document_outputs(run: dict) -> list:
    """Extract platform_document_outputs from analysis_result_json."""
    ar_json = run.get("analysis_result_json")
    if not ar_json:
        return []
    ar = loads_json(ar_json, {})
    outputs = ar.get("platform_document_outputs")
    if isinstance(outputs, list):
        return outputs
    return []


def to_shared_safe_detail(detail: dict) -> dict:
    """Strip PII and case-specific data from a shared review detail."""
    detail["is_shared_safe"] = True
    detail["case_name"] = f"共享分析 #{detail['run_id'][:6]}"
    detail.pop("patient_id_masked", None)
    detail.pop("parsed_text", None)
    detail.pop("patient_facts", None)
    detail.pop("clinical_decision_facts", None)
    detail.pop("aggregated_findings_json", None)
    detail.pop("missing_facts_raw_json", None)
    detail.pop("overall_summary", None)  # may contain patient-specific narrative
    detail["platform_document_outputs"] = []  # v7: return empty list in shared-safe view
    for finding in detail.get("findings", []):
        kb_only = [
            e for e in finding.get("evidence", [])
            if normalize_evidence_source_scope(e) != "case"
        ]
        finding["evidence"] = kb_only
        finding.pop("trigger_conditions", None)
        finding.pop("trigger_conditions_json", None)
        finding.pop("reasoning_path", None)
        # Rebuild citation_summary and conclusion_text from kb-only evidence
        finding["citation_summary"] = [
            f"指南: {e.get('doc_title', '')} p.{e.get('page_no', '?')} | {(e.get('quote_text') or '')[:60]}"
            for e in kb_only[:4]
        ]
        # Strip raw recommendation (may contain patient-specific facts)
        ft = finding.get("finding_type", "")
        finding["recommendation"] = {
            "issue": "建议结合指南进一步评估。",
            "needs_plan": "建议补充相关信息后再次评估。",
            "ok": "当前评估未发现异常。",
            "insufficient": "信息不足，建议补充后重新分析。",
        }.get(ft, "请参考指南进行评估。")
        finding["conclusion_text"] = finding["recommendation"]
    dr = detail.get("doctor_report") or {}
    dr.pop("items", None)
    dr.pop("markdown", None)
    dr["_shared_safe"] = True
    detail.pop("case_files", None)
    detail["case_record_citation_count"] = 0
    detail["citation_mix_ratio"] = 1.0
    return detail


def list_reviews(
    conn: Any,
    *,
    status: Optional[str] = None,
    review_type: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    keyword: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
    owner_im_subject: Optional[str] = None,
    user_id: str = "system",
    role: str = "admin",
    department: Optional[str] = None,
    is_department_head: bool = False,
) -> dict:
    where_clauses: list[str] = []
    params: list = []

    # ── Visibility filtering via unified review access helper ──
    from app.services.review_access_policy import build_review_read_where
    vis_sql, vis_params = build_review_read_where(
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
        im_subject=owner_im_subject,
    )
    where_clauses.append(vis_sql)
    params.extend(vis_params)
    where_clauses.append("rr.external_run_id IS NULL")
    if status:
        where_clauses.append("rr.status = %s")
        params.append(status)
    if review_type:
        where_clauses.append("rr.review_types_json LIKE %s")
        params.append(f'%"{review_type}"%')
    if date_from:
        where_clauses.append("rr.created_at >= %s")
        params.append(_normalize_date_filter(date_from, is_end=False) or date_from)
    if date_to:
        where_clauses.append("rr.created_at <= %s")
        params.append(_normalize_date_filter(date_to, is_end=True) or date_to)
    if keyword:
        like_value = f"%{keyword}%"
        if role == "admin":
            # Admin can search by all fields
            where_clauses.append("(rr.run_id LIKE %s OR rc.case_name LIKE %s OR rc.patient_id_masked LIKE %s)")
            params.extend([like_value, like_value, like_value])
        else:
            # Non-admin: only search run_id and own case_name (not shared cases' hidden fields)
            where_clauses.append(
                "(rr.run_id LIKE %s OR (rr.owner_user_id = %s AND rc.case_name LIKE %s))"
            )
            params.extend([like_value, user_id, like_value])

    where_sql = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    base_sql = """
    FROM review_runs rr
    JOIN review_cases rc ON rc.case_id = rr.case_id
    """

    total_row = fetch_one(conn, f"SELECT COUNT(1) AS total {base_sql}{where_sql}", tuple(params))
    total = int(total_row["total"]) if total_row and total_row.get("total") is not None else 0

    offset = (page - 1) * page_size
    rows = fetch_all(
        conn,
        f"""
        SELECT rr.run_id, rr.case_id, rr.review_types_json, rr.status, rr.final_outcome, rr.created_at,
               rr.duration_ms, rr.engine_profile, rr.owner_user_id, rr.visibility_scope,
               rc.case_name, rc.patient_id_masked
        {base_sql}
        {where_sql}
        ORDER BY rr.created_at DESC
        LIMIT %s OFFSET %s
        """,
        tuple([*params, page_size, offset]),
    )

    for row in rows:
        row["review_types"] = loads_json(row.pop("review_types_json"), [])
        row["operator"] = row.get("owner_user_id") or "system"
    items = rows
    # Apply shared-safe masking for items the current user doesn't own
    if role != "admin":
        items = [
            to_shared_safe_list_item(r)
            if r.get("owner_user_id") != user_id
               and r.get("visibility_scope") in ("shared", "system")
            else r
            for r in items
        ]
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def get_review_detail(
    conn: Any,
    run_id: str,
    *,
    current_user_id: str = "system",
    current_user_role: str = "admin",
    current_user_department: Optional[str] = None,
    current_user_is_department_head: bool = False,
    im_subject: Optional[str] = None,
) -> Optional[dict]:
    # ── Access control via unified helper ──
    from app.services.review_access_policy import check_review_read_access
    acl_error = check_review_read_access(
        conn,
        run_id=run_id,
        user_id=current_user_id,
        role=current_user_role,
        department=current_user_department,
        is_department_head=current_user_is_department_head,
        im_subject=im_subject,
    )
    if acl_error:
        return None

    run = fetch_one(conn, "SELECT * FROM review_runs WHERE run_id = %s", (run_id,))
    if not run:
        return None

    case = fetch_one(conn, "SELECT * FROM review_cases WHERE case_id = %s", (run["case_id"],))
    blocked_run = str(run.get("status") or "").lower() == "blocked"

    findings: list[dict] = []
    review_artifacts: list[dict] = []
    runtime_findings_payload: dict[str, Any] = {"case_skill_runs": [], "findings": [], "warnings": []}
    if not blocked_run:
        from app.skill_runtime.load_findings import load_review_artifacts, load_review_findings

        evidence_map: dict[str, list] = {}
        runtime_findings_payload = load_review_findings(conn, run_id)
        review_artifacts = load_review_artifacts(conn, run_id)
        if runtime_findings_payload.get("case_skill_runs"):
            findings = list(runtime_findings_payload.get("findings") or [])
        else:
            findings = fetch_all(
                conn,
                "SELECT * FROM findings WHERE run_id = %s ORDER BY created_at ASC",
                (run_id,),
            )

            # Batch-fetch all evidence to avoid N+1 queries
            finding_ids = [f["finding_id"] for f in findings]
            if finding_ids:
                all_evidence = fetch_all(
                    conn,
                    "SELECT * FROM evidence_links WHERE finding_id = ANY(%s) ORDER BY created_at ASC",
                    (finding_ids,),
                )
                for ev in all_evidence:
                    item = dict(ev)
                    provenance = loads_json(item.get("provenance_json"), None)
                    if isinstance(provenance, dict):
                        item["provenance"] = provenance
                    evidence_map.setdefault(item["finding_id"], []).append(item)

        for finding in findings:
            evidence = finding.get("evidence") or evidence_map.get(finding["finding_id"], [])
            if "trigger_conditions_json" in finding:
                finding["trigger_conditions"] = loads_json(finding.pop("trigger_conditions_json"), [])
            elif not isinstance(finding.get("trigger_conditions"), list):
                finding["trigger_conditions"] = []
            finding["blocked"] = bool(finding.get("blocked"))
            finding["evidence"] = evidence
            finding["medication_name"] = _extract_medication_name(
                finding["trigger_conditions"],
                reasoning_path=finding.get("reasoning_path"),
                recommendation=finding.get("recommendation"),
            )
            finding["citation_summary"] = _build_citation_summary(evidence)
            finding["conclusion_text"] = _build_conclusion_text(finding)
            # v7: extract source/rule_ref/reference from trigger_conditions
            tc0 = finding["trigger_conditions"][0] if finding["trigger_conditions"] else {}
            if isinstance(tc0, dict):
                finding.setdefault("source", tc0.get("source"))
                finding.setdefault("rule_ref", tc0.get("rule_ref"))
                finding.setdefault("reference", tc0.get("reference"))

    # Enrich findings with stability fields from analysis_result_json
    ar_json = run.get("analysis_result_json")
    analysis_result_payload = loads_json(ar_json, {}) if ar_json else {}
    if not isinstance(analysis_result_payload, dict):
        analysis_result_payload = {}
    table_batch_report = None
    if ar_json and findings:
        ar_findings = analysis_result_payload.get("findings") or []
        # Build lookup by finding_id (analysis_result uses short IDs, DB uses run_id::short_id)
        ar_by_short_id: dict[str, dict] = {}
        for af in ar_findings:
            short_id = str(af.get("finding_id") or "")
            ar_by_short_id[short_id] = af
        for finding in findings:
            full_id = finding.get("finding_id", "")
            short_id = full_id.split("::", 1)[1] if "::" in full_id else full_id
            ar_finding = ar_by_short_id.get(short_id, {})
            finding["insufficient_cause"] = ar_finding.get("insufficient_cause")
            finding["degraded_from"] = ar_finding.get("degraded_from")
            finding["raw_reasoning_path"] = ar_finding.get("raw_reasoning_path")
    if ar_json and str(run.get("result_schema_version") or "") == "table_batch_report_v2":
        candidate = analysis_result_payload.get("table_batch_report") if isinstance(analysis_result_payload, dict) else None
        if isinstance(candidate, dict):
            from app.graph.nodes.generate_table_batch_report import refresh_table_batch_human_facing_views

            table_batch_report = refresh_table_batch_human_facing_views(candidate)
    report_payload = analysis_result_payload.get("report") if isinstance(analysis_result_payload, dict) else None
    llm_runtime_failure = bool(
        isinstance(report_payload, dict)
        and report_payload.get("llm_runtime_failure") is True
    )

    citation_mix = _compute_citation_mix(findings)

    audit = fetch_one(
        conn,
        "SELECT * FROM audit_runs WHERE run_id = %s ORDER BY created_at DESC LIMIT 1",
        (run_id,),
    )
    skill_version_labels, skill_version_bundle = _split_skill_version_bundle(
        audit["skill_version_bundle_json"] if audit else []
    )

    detail = {
        "run_id": run_id,
        "case_name": case["case_name"] if case else None,
        "patient_id_masked": case["patient_id_masked"] if case else None,
        "review_types": loads_json(run["review_types_json"], []),
        "status": run["status"],
        "result_schema_version": run.get("result_schema_version"),
        "final_outcome": run["final_outcome"],
        "engine_profile": run.get("engine_profile", "medical_strict"),
        "owner_user_id": run.get("owner_user_id"),
        "visibility_scope": run.get("visibility_scope", "user"),
        "overall_risk_level": run["overall_risk_level"],
        "overall_summary": run["overall_summary"],
        "errors": loads_json(run["error_text"], []) if run.get("error_text") else [],
        "warnings": loads_json(run["warning_text"], []) if run.get("warning_text") else [],
        "model_info": (
            f"{audit['model_name']} ({audit['model_version']})"
            if audit and audit.get("model_name")
            else get_settings().default_model_name
        ),
        "skill_versions_used": skill_version_labels,
        "skill_version_bundle": skill_version_bundle,
        "kb_snapshot_id": audit["kb_snapshot_id"] if audit else None,
        "created_at": run.get("created_at"),
        "started_at": run.get("started_at"),
        "ended_at": run.get("ended_at"),
        "duration_ms": run.get("duration_ms"),
        "aggregated_findings_json": run.get("aggregated_findings_json"),
        "missing_facts_raw_json": run.get("missing_facts_raw_json"),
        "skill_kb_citation_count": citation_mix["skill_kb_citation_count"],
        "case_record_citation_count": citation_mix["case_record_citation_count"],
        "citation_mix_ratio": citation_mix["citation_mix_ratio"],
        "case_skill_runs": runtime_findings_payload.get("case_skill_runs") or [],
        "artifacts": review_artifacts,
        "findings": findings,
        "table_batch_report": table_batch_report,
        "llm_runtime_failure": llm_runtime_failure,
        # Phase 1: approval fields
        "approval_status": run.get("approval_status") or "none",
        "approved_by": run.get("approved_by"),
        "approved_at": run.get("approved_at"),
        "department_id": run.get("department_id"),
        # PR-B4: platform context for result page display
        "platform_context": loads_json(run.get("platform_context_json"), None),
        # v7: platform document outputs (summary/education)
        "platform_document_outputs": _extract_platform_document_outputs(run),
    }
    trace_view, trace_version = parse_review_run_trace_view(run, audit_row=audit)
    detail["trace"] = trace_view
    detail["trace_version"] = trace_version
    detail = normalize_chart_qc_0519_public_detail(detail)
    detail["clinical_outcome"] = _derive_clinical_outcome(detail)
    detail["doctor_report"] = _build_doctor_report(detail)

    # Display-only knowledge sources, projected from the final findings' already
    # validated KB evidence. Read-only: no gate, status or query is involved, and
    # the key is omitted entirely when there is nothing openable to show.
    from app.services.knowledge_source_projection_service import (
        project_clinical_evidence_grounding,
    )

    knowledge_grounding = project_clinical_evidence_grounding(
        detail.get("findings") or [], run_id=run_id
    )
    if knowledge_grounding.get("sources"):
        detail["knowledge_grounding"] = knowledge_grounding

    # ── can_* capability flags ──
    _owner = run.get("owner_user_id") or "system"
    _is_owner = (_owner == current_user_id)
    _approval = detail["approval_status"]
    _run_status = str(run.get("status") or "")
    _run_success = (_run_status == "success")
    _run_exportable = _run_status in {"success", "partial_failed"}
    _same_dept = bool(
        current_user_department and run.get("department_id")
        and current_user_department == run.get("department_id")
    )
    detail["can_export"] = _run_exportable and _approval in ("none", "approved")
    detail["can_approve"] = (
        _run_success
        and _approval == "pending"
        and current_user_is_department_head
        and _same_dept
        and not _is_owner
        and current_user_role != "viewer"
    )
    detail["can_retry"] = _is_owner or current_user_role == "admin"
    detail["can_share"] = _is_owner or current_user_role == "admin"

    # ── Shared-safe masking for non-owner, non-admin access ──
    if current_user_role != "admin" and not _is_owner:
        detail = to_shared_safe_detail(detail)

    return detail


def export_doctor_markdown(conn: Any, run_id: str) -> str:
    detail = get_review_detail(conn, run_id)
    if not detail:
        raise ValueError("run not found")
    doctor_report = detail.get("doctor_report") or {}
    text = str(doctor_report.get("markdown") or "").strip()
    if not text:
        raise ValueError("doctor report is empty")
    artifacts = _exportable_artifacts(detail)
    if artifacts:
        text = "\n".join([text, "", *_artifact_markdown_lines(artifacts)])
    report_path = get_settings().reports_dir / f"{run_id}.doctor.md"
    Path(report_path).write_text(text, encoding="utf-8")
    return text


def export_review_markdown(conn: Any, run_id: str) -> str:
    detail = get_review_detail(conn, run_id)
    if not detail:
        raise ValueError("run not found")

    findings = sorted(_exportable_findings(detail), key=_finding_sort_key)
    artifacts = _exportable_artifacts(detail)
    failed_case_skill_runs = [
        row
        for row in (detail.get("case_skill_runs") or [])
        if str(row.get("status") or "") == "failed"
    ]

    lines = [
        f"# 用药分析报告 {run_id}",
        "",
        "## 一、总体结论",
        f"- 任务状态：{detail['status']}",
        f"- 临床结论：{_clinical_outcome_label(detail.get('clinical_outcome', ''))}",
        f"- 流程结论：{detail['final_outcome']}",
        f"- 风险等级：{detail.get('overall_risk_level')}",
        f"- 总体摘要：{detail.get('overall_summary')}",
        f"- 模型：{detail.get('model_info')}",
        f"- 技能版本：{', '.join(detail.get('skill_versions_used') or []) or '-'}",
        f"- 知识库快照：{detail.get('kb_snapshot_id') or '-'}",
        "",
    ]

    if str(detail.get("status") or "") == "partial_failed":
        lines.extend(
            [
                "## 运行提示",
                "- 本次 review 部分 skill 失败。以下报告只导出已成功 skill 的 findings / artifact。",
            ]
        )
        if failed_case_skill_runs:
            lines.append("- 失败 skill：")
            for row in failed_case_skill_runs:
                label = row.get("version_label") or row.get("skill_id") or row.get("case_skill_run_id")
                error_text = row.get("error_text") or "-"
                lines.append(f"  - {label}（{row.get('capability_type') or '-'}）：{error_text}")
        lines.append("")

    lines.append("## 二、重点发现")

    if not findings:
        lines.append("- 暂无结构化 findings。")
    else:
        for idx, finding in enumerate(findings, start=1):
            medication = finding.get("medication_name") or _extract_medication_name(
                finding.get("trigger_conditions") or [],
                reasoning_path=finding.get("reasoning_path"),
                recommendation=finding.get("recommendation"),
            )
            title = medication or _finding_problem_title(finding)
            lines.append(
                f"### {idx}) {title} · {finding.get('finding_type')} · risk={finding.get('risk_level') or 'unknown'}"
            )
            lines.append(f"- 结论：{finding.get('conclusion_text') or _build_conclusion_text(finding)}")
            lines.append("- 推理链路：")
            reasoning_lines = _split_reasoning_lines(finding.get("reasoning_path"))
            if not reasoning_lines:
                lines.append("  - -")
            else:
                for item in reasoning_lines:
                    lines.append(f"  - {item}")
            lines.append(f"- 建议：{finding.get('recommendation') or '-'}")
            lines.append("- 触发条件：")
            trigger_items = _split_trigger_items(finding.get("trigger_conditions") or [])
            if not trigger_items:
                lines.append("  - -")
            else:
                for item in trigger_items:
                    lines.append(f"  - {item}")
            lines.append("- 证据引用：")
            evidence = finding.get("evidence", [])
            if not evidence:
                lines.append("  - 无")
            for item in evidence:
                source_scope = normalize_evidence_source_scope(item)
                source_label = "指南" if source_scope == "kb" else "病历" if source_scope == "case" else "证据"
                lines.append(
                    "  - "
                    + f"[{source_label}] {item.get('doc_title')} p.{item.get('page_no')} "
                    + f"{item.get('paragraph_id') or ''}：{item.get('quote_text')}"
                )
            lines.append("")

    lines.extend(["", *_artifact_markdown_lines(artifacts)])

    report_text = "\n".join(lines)
    report_path = get_settings().reports_dir / f"{run_id}.md"
    Path(report_path).write_text(report_text, encoding="utf-8")
    return report_text


def _exportable_case_skill_run_ids(detail: dict[str, Any]) -> set[str]:
    case_skill_runs = detail.get("case_skill_runs") or []
    if str(detail.get("status") or "") != "partial_failed":
        return {
            str(row.get("case_skill_run_id"))
            for row in case_skill_runs
            if row.get("case_skill_run_id")
        }
    return {
        str(row.get("case_skill_run_id"))
        for row in case_skill_runs
        if row.get("case_skill_run_id") and str(row.get("status") or "") == "succeeded"
    }


def _exportable_findings(detail: dict[str, Any]) -> list[dict[str, Any]]:
    findings = [dict(row) for row in (detail.get("findings") or [])]
    allowed_case_skill_run_ids = _exportable_case_skill_run_ids(detail)
    if str(detail.get("status") or "") != "partial_failed" or not allowed_case_skill_run_ids:
        return findings
    return [
        row
        for row in findings
        if str(row.get("case_skill_run_id") or "") in allowed_case_skill_run_ids
    ]


def _exportable_artifacts(detail: dict[str, Any]) -> list[dict[str, Any]]:
    artifacts = [dict(row) for row in (detail.get("artifacts") or [])]
    allowed_case_skill_run_ids = _exportable_case_skill_run_ids(detail)
    if str(detail.get("status") or "") != "partial_failed" or not allowed_case_skill_run_ids:
        return artifacts
    return [
        row
        for row in artifacts
        if str(row.get("case_skill_run_id") or "") in allowed_case_skill_run_ids
    ]


def _artifact_markdown_lines(artifacts: list[dict[str, Any]]) -> list[str]:
    lines = ["## 三、交付物"]
    if not artifacts:
        lines.append("- 暂无交付物。")
        return lines
    for idx, artifact in enumerate(artifacts, start=1):
        title = artifact.get("title") or artifact.get("artifact_kind") or f"交付物 {idx}"
        lines.append(f"### {idx}) {title}")
        lines.append(f"- 类型：{artifact.get('artifact_kind') or '-'}")
        lines.append(f"- 状态：{artifact.get('status') or '-'}")
        content = artifact.get("content_json")
        if isinstance(content, str):
            content = loads_json(content, {})
        if not isinstance(content, dict):
            content = {}
        summary = str(content.get("summary") or content.get("overall_summary") or "").strip()
        if summary:
            lines.append(f"- 摘要：{summary}")
        sections = content.get("sections")
        if isinstance(sections, list) and sections:
            lines.append("- 内容：")
            for section in sections:
                if not isinstance(section, dict):
                    continue
                heading = section.get("title") or section.get("heading") or section.get("section_id") or "未命名段落"
                body = section.get("content") or section.get("body") or section.get("text") or ""
                lines.append(f"  - **{heading}**：{body or '-'}")
        lines.append("")
    return lines
