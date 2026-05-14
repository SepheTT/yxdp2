from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any

from app.core.database import fetch_all
from app.services.skill_normalizer.llm_budget import aggregate_llm_budget_for_run


DEFAULT_CHART_QC_SKILL_ID = "6be6d766-3256-4128-9749-39808aaddf08"
_TERMINAL_STATUSES = {"success", "succeeded", "failed", "cancelled", "canceled", "error"}
_ACTIVE_STATUSES = {"enqueueing", "queued", "running"}
_JSON_PARSE_PATTERNS = (
    "jsondecodeerror",
    "json decode",
    "invalid json",
    "expecting value",
    "extra data",
    "unterminated string",
    "llm_output_parse_failed",
    "json_parse_failed",
    "json_parse_truncated",
    "unsupported_batched_response",
)
_HTTP_ERROR_PATTERNS = (
    "timeout",
    "timed out",
    "readtimeout",
    "connecttimeout",
    "httpx.timeout",
    "connection",
    "429",
    "5xx",
    "http_error",
    "httperror",
    "rate_limit",
    "rate limit",
)
_EVENT_WINDOW_GRACE_MS = 5000
_PROMPT_TEXT_COLUMN_CANDIDATES = (
    "prompt_text",
    "prompt_json",
    "request_text",
    "request_json",
    "request_messages_json",
    "messages_json",
    "input_text",
    "input_json",
)
_RESPONSE_TEXT_COLUMN_CANDIDATES = (
    "response_text",
    "response_json",
    "raw_response",
    "output_text",
    "output_json",
    "completion_text",
    "completion_json",
)


def _percentile(values: list[int], percentile: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * percentile
    lower = int(rank)
    upper = min(lower + 1, len(ordered) - 1)
    weight = rank - lower
    return int(round(ordered[lower] * (1 - weight) + ordered[upper] * weight))


def _summary(values: list[int]) -> dict[str, int | None]:
    clean = [int(value) for value in values if value is not None]
    if not clean:
        return {"p50": None, "p95": None, "max": None}
    return {
        "p50": int(median(clean)),
        "p95": _percentile(clean, 0.95),
        "max": max(clean),
    }


def _safe_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (TypeError, json.JSONDecodeError):
        return default


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    raw = str(value).strip()
    if not raw:
        return None
    raw = raw.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _duration_ms(start: datetime | None, end: datetime | None) -> int | None:
    if start is None or end is None:
        return None
    return max(0, int((end - start).total_seconds() * 1000))


def _duration_for_run(row: dict[str, Any]) -> int | None:
    try:
        value = row.get("duration_ms")
        if value is not None:
            return max(0, int(value))
    except (TypeError, ValueError):
        pass
    return _duration_ms(_parse_dt(row.get("started_at")), _parse_dt(row.get("ended_at")))


def _placeholders(count: int) -> str:
    return ",".join(["%s"] * count)


def _fetch_runs(
    conn: Any,
    *,
    skill_id: str,
    run_ids: list[str],
    limit: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    if run_ids:
        placeholders = _placeholders(len(run_ids))
        rows = fetch_all(
            conn,
            f"""
            SELECT rr.run_id, rr.case_id, rr.review_types_json, rr.primary_skill_id,
                   rr.status, rr.duration_ms, rr.created_at, rr.started_at,
                   rr.ended_at, rr.cancel_requested_at, rr.error_text,
                   rr.warning_text, rr.trace_json, rr.runtime_options_json,
                   qr.qc_run_id, qr.skill_id AS qc_skill_id, qr.status AS qc_status,
                   qr.execution_path, qr.model_name, qr.started_at AS qc_started_at,
                   qr.completed_at AS qc_completed_at, qr.error_text AS qc_error_text
              FROM review_runs rr
              LEFT JOIN LATERAL (
                SELECT qc_run_id, skill_id, status, execution_path, model_name,
                       started_at, completed_at, error_text, is_active, sequence_no
                  FROM qc_run
                 WHERE review_run_id = rr.run_id
                 ORDER BY CASE WHEN skill_id = %s THEN 0 ELSE 1 END,
                          is_active DESC,
                          sequence_no DESC NULLS LAST,
                          started_at DESC NULLS LAST
                 LIMIT 1
              ) qr ON TRUE
             WHERE rr.run_id IN ({placeholders})
             ORDER BY rr.created_at DESC, rr.run_id DESC
            """,
            (skill_id, *run_ids),
        )
        found = {str(row.get("run_id") or "") for row in rows}
        missing = [run_id for run_id in run_ids if run_id not in found]
        return rows, missing

    rows = fetch_all(
        conn,
        """
        SELECT rr.run_id, rr.case_id, rr.review_types_json, rr.primary_skill_id,
               rr.status, rr.duration_ms, rr.created_at, rr.started_at,
               rr.ended_at, rr.cancel_requested_at, rr.error_text,
               rr.warning_text, rr.trace_json, rr.runtime_options_json,
               qr.qc_run_id, qr.skill_id AS qc_skill_id, qr.status AS qc_status,
               qr.execution_path, qr.model_name, qr.started_at AS qc_started_at,
               qr.completed_at AS qc_completed_at, qr.error_text AS qc_error_text
          FROM review_runs rr
          LEFT JOIN LATERAL (
            SELECT qc_run_id, skill_id, status, execution_path, model_name,
                   started_at, completed_at, error_text, is_active, sequence_no
              FROM qc_run
             WHERE review_run_id = rr.run_id
               AND (
                 skill_id = %s
                 OR capability_type = 'chart_qc'
                 OR execution_path = 'v2_declarative'
               )
             ORDER BY CASE WHEN skill_id = %s THEN 0 ELSE 1 END,
                      is_active DESC,
                      sequence_no DESC NULLS LAST,
                      started_at DESC NULLS LAST
             LIMIT 1
          ) qr ON TRUE
         WHERE rr.primary_skill_id = %s
            OR rr.review_types_json ILIKE '%%chart_qc%%'
            OR rr.selected_skills_json ILIKE %s
            OR EXISTS (
              SELECT 1
                FROM qc_run qr2
               WHERE qr2.review_run_id = rr.run_id
                 AND (qr2.skill_id = %s OR qr2.capability_type = 'chart_qc')
            )
         ORDER BY rr.created_at DESC, rr.run_id DESC
         LIMIT %s
        """,
        (skill_id, skill_id, skill_id, f"%{skill_id}%", skill_id, max(1, int(limit))),
    )
    return rows, []


def _fetch_active_counts(conn: Any, *, skill_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT rr.status, COUNT(*)::int AS count
          FROM review_runs rr
         WHERE rr.status IN ('enqueueing', 'queued', 'running')
           AND (
             rr.primary_skill_id = %s
             OR rr.review_types_json ILIKE '%%chart_qc%%'
             OR EXISTS (
               SELECT 1
                 FROM qc_run qr
                WHERE qr.review_run_id = rr.run_id
                  AND (qr.skill_id = %s OR qr.capability_type = 'chart_qc')
             )
           )
         GROUP BY rr.status
         ORDER BY rr.status
        """,
        (skill_id, skill_id),
    )


def _fetch_events(conn: Any, *, run_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not run_ids:
        return {}
    rows = fetch_all(
        conn,
        f"""
        SELECT run_id, seq, event_type, status, label, detail, payload_json, created_at
          FROM review_run_events
         WHERE run_id IN ({_placeholders(len(run_ids))})
         ORDER BY run_id, seq, created_at
        """,
        tuple(run_ids),
    )
    by_run: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_run[str(row.get("run_id") or "")].append(row)
    return dict(by_run)


def _llm_audit_filter(
    *,
    run_ids: list[str],
    qc_run_ids: list[str],
) -> tuple[str, tuple[Any, ...]]:
    clauses: list[str] = []
    params: list[Any] = []
    if run_ids:
        placeholders = _placeholders(len(run_ids))
        clauses.append(f"run_id IN ({placeholders})")
        params.extend(run_ids)
        clauses.append(f"(source_kind = 'review_run' AND source_id IN ({placeholders}))")
        params.extend(run_ids)
    if qc_run_ids:
        placeholders = _placeholders(len(qc_run_ids))
        clauses.append(f"qc_run_id IN ({placeholders})")
        params.extend(qc_run_ids)
        clauses.append(f"(source_kind = 'qc_run' AND source_id IN ({placeholders}))")
        params.extend(qc_run_ids)
    return " OR ".join(f"({clause})" for clause in clauses), tuple(params)


def _fetch_source_cache(conn: Any, *, run_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not run_ids:
        return {}
    rows = fetch_all(
        conn,
        f"""
        SELECT rr.run_id,
               f.file_id,
               f.original_name,
               f.file_size_bytes,
               sf.source_file_id,
               sf.page_count AS source_page_count,
               COUNT(pp.pdf_page_id)::int AS page_cache_count,
               COUNT(pp.pdf_page_id) FILTER (
                 WHERE COALESCE(pp.raw_text, '') <> ''
               )::int AS raw_text_page_count,
               COUNT(pp.pdf_page_id) FILTER (
                 WHERE COALESCE(pp.ocr_text, '') <> ''
               )::int AS ocr_text_page_count,
               COUNT(pp.pdf_page_id) FILTER (
                 WHERE COALESCE(pp.text_source, '') ILIKE '%%ocr%%'
               )::int AS text_source_ocr_count
          FROM review_runs rr
          JOIN review_case_files rcf ON rcf.case_id = rr.case_id
          JOIN files f ON f.file_id = rcf.file_id
          LEFT JOIN source_file sf ON sf.storage_file_id = f.file_id
          LEFT JOIN pdf_page pp ON pp.source_file_id = sf.source_file_id
         WHERE rr.run_id IN ({_placeholders(len(run_ids))})
         GROUP BY rr.run_id, f.file_id, f.original_name, f.file_size_bytes,
                  sf.source_file_id, sf.page_count
         ORDER BY rr.run_id, f.original_name, f.file_id
        """,
        tuple(run_ids),
    )
    by_run: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_run[str(row.get("run_id") or "")].append(row)
    return dict(by_run)


def _fetch_llm_audit_rows(
    conn: Any,
    *,
    run_ids: list[str],
    qc_run_ids: list[str],
) -> list[dict[str, Any]]:
    if not run_ids and not qc_run_ids:
        return []
    where_sql, params = _llm_audit_filter(run_ids=run_ids, qc_run_ids=qc_run_ids)
    return fetch_all(
        conn,
        f"""
        SELECT audit_call_id, logical_call_id, retry_index, source_kind, source_id,
               run_id, qc_run_id, task_name, status_code, elapsed_ms,
               prompt_tokens, completion_tokens, error_kind, error_text,
               generation_params_json, created_at
          FROM llm_call_audit
         WHERE {where_sql}
         ORDER BY created_at, audit_call_id
        """,
        params,
    )


def _quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _inspect_llm_audit_text_availability(
    conn: Any,
    *,
    run_ids: list[str],
    qc_run_ids: list[str],
) -> dict[str, Any]:
    column_rows = fetch_all(
        conn,
        """
        SELECT column_name
          FROM information_schema.columns
         WHERE table_schema = current_schema()
           AND table_name = 'llm_call_audit'
         ORDER BY column_name
        """,
        (),
    )
    columns = {str(row.get("column_name") or "") for row in column_rows}
    prompt_columns = [name for name in _PROMPT_TEXT_COLUMN_CANDIDATES if name in columns]
    response_columns = [name for name in _RESPONSE_TEXT_COLUMN_CANDIDATES if name in columns]
    result: dict[str, Any] = {
        "checked": True,
        "prompt_text_columns_present": prompt_columns,
        "response_text_columns_present": response_columns,
        "prompt_text_nonempty_count": 0,
        "response_text_nonempty_count": 0,
        "has_prompt_text": False,
        "has_response_text": False,
    }
    if not run_ids and not qc_run_ids:
        return result
    where_sql, params = _llm_audit_filter(run_ids=run_ids, qc_run_ids=qc_run_ids)

    def _nonempty_count(names: list[str]) -> int:
        if not names:
            return 0
        checks = [
            f"NULLIF(TRIM(({_quote_identifier(name)})::text), '') IS NOT NULL"
            for name in names
        ]
        rows = fetch_all(
            conn,
            f"""
            SELECT COUNT(*)::int AS count
              FROM llm_call_audit
             WHERE ({where_sql})
               AND ({' OR '.join(checks)})
            """,
            params,
        )
        return int((rows[0] if rows else {}).get("count") or 0)

    result["prompt_text_nonempty_count"] = _nonempty_count(prompt_columns)
    result["response_text_nonempty_count"] = _nonempty_count(response_columns)
    result["has_prompt_text"] = result["prompt_text_nonempty_count"] > 0
    result["has_response_text"] = result["response_text_nonempty_count"] > 0
    return result


def _run_window(row: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    return (
        _parse_dt(row.get("started_at")) or _parse_dt(row.get("qc_started_at")),
        _parse_dt(row.get("ended_at")) or _parse_dt(row.get("qc_completed_at")),
    )


def _event_gap_summary(events: list[dict[str, Any]], row: dict[str, Any]) -> dict[str, Any]:
    raw_times = [
        _parse_dt(event.get("created_at"))
        for event in events
    ]
    raw_times = [item for item in raw_times if item is not None]
    window_start, window_end = _run_window(row)
    grace = timedelta(milliseconds=_EVENT_WINDOW_GRACE_MS)
    lower = window_start - grace if window_start is not None else None
    upper = window_end + grace if window_end is not None else None
    parsed: list[datetime] = []
    outside_count = 0
    before_count = 0
    after_count = 0
    for event_time in raw_times:
        before = lower is not None and event_time < lower
        after = upper is not None and event_time > upper
        if before or after:
            outside_count += 1
            before_count += 1 if before else 0
            after_count += 1 if after else 0
            continue
        parsed.append(event_time)
    gaps: list[int] = []
    for previous, current in zip(parsed, parsed[1:]):
        gaps.append(max(0, int((current - previous).total_seconds() * 1000)))
    raw_max_gap_ms = max(gaps) if gaps else None
    max_gap_ms = raw_max_gap_ms
    clamped_to_duration = False
    duration_ms = _duration_for_run(row)
    if raw_max_gap_ms is not None and duration_ms is not None and raw_max_gap_ms > duration_ms:
        max_gap_ms = duration_ms
        clamped_to_duration = True
    return {
        "event_count": len(events),
        "window_event_count": len(parsed),
        "events_outside_run_window": outside_count,
        "events_before_run_window": before_count,
        "events_after_run_window": after_count,
        "window_filter_applied": window_start is not None or window_end is not None,
        "max_gap_ms": max_gap_ms,
        "raw_max_gap_ms": raw_max_gap_ms,
        "silent_interval_clamped_to_duration": clamped_to_duration,
        "first_event_at": parsed[0].isoformat() if parsed else None,
        "last_event_at": parsed[-1].isoformat() if parsed else None,
    }


def _terminal_time(row: dict[str, Any], events: list[dict[str, Any]]) -> datetime | None:
    candidates: list[datetime] = []
    for key in ("ended_at", "qc_completed_at"):
        parsed = _parse_dt(row.get(key))
        if parsed is not None:
            candidates.append(parsed)
    for event in events:
        status = str(event.get("status") or "").strip().lower()
        if status in _TERMINAL_STATUSES:
            parsed = _parse_dt(event.get("created_at"))
            if parsed is not None:
                candidates.append(parsed)
    return max(candidates) if candidates else None


def _cancel_latency_ms(row: dict[str, Any], events: list[dict[str, Any]]) -> int | None:
    cancel_at = _parse_dt(row.get("cancel_requested_at"))
    if cancel_at is None:
        return None
    terminal_at = _terminal_time(row, events)
    if terminal_at is None or terminal_at <= cancel_at:
        return None
    return _duration_ms(cancel_at, terminal_at)


def _text_has_json_parse_failure(text: str) -> bool:
    lower = text.lower()
    return any(pattern in lower for pattern in _JSON_PARSE_PATTERNS)


def _text_has_http_error(text: str) -> bool:
    lower = text.lower()
    return any(pattern in lower for pattern in _HTTP_ERROR_PATTERNS)


def _iter_trace_items(trace: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    items: list[tuple[str, dict[str, Any]]] = []
    for key in ("runtime_diagnostics", "warnings", "errors", "llm_events"):
        raw = trace.get(key)
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    items.append((key, item))
    return items


def _json_failure_entries(row: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    run_id = str(row.get("run_id") or "")
    trace = _safe_json(row.get("trace_json"), {})
    if isinstance(trace, dict):
        for bucket, item in _iter_trace_items(trace):
            text = json.dumps(item, ensure_ascii=False, default=str)
            if _text_has_json_parse_failure(text):
                unit = str(item.get("unit_id") or item.get("unit_name") or item.get("batch_id") or "")
                entries.append(
                    {
                        "run_id": run_id,
                        "source": f"trace.{bucket}",
                        "node": str(item.get("node") or item.get("task") or item.get("unit_name") or "unknown"),
                        "unit": unit,
                        "code": str(item.get("code") or item.get("error_code") or item.get("validation_error") or "json_parse_failure"),
                    }
                )
    for key in ("error_text", "warning_text", "qc_error_text"):
        value = str(row.get(key) or "")
        if value and _text_has_json_parse_failure(value):
            entries.append({"run_id": run_id, "source": key, "node": "review_run", "unit": "", "code": "json_parse_failure"})
    for event in events:
        text = " ".join(
            str(event.get(key) or "")
            for key in ("event_type", "status", "label", "detail", "payload_json")
        )
        if _text_has_json_parse_failure(text):
            entries.append(
                {
                    "run_id": run_id,
                    "source": "review_run_events",
                    "node": str(event.get("event_type") or "event"),
                    "unit": "",
                    "code": "json_parse_failure",
                }
            )
    return entries


def _json_failure_identity(entry: dict[str, str]) -> tuple[str, str, str]:
    node_or_unit = entry.get("unit") or entry.get("node") or "unknown"
    return (
        entry.get("run_id") or "",
        node_or_unit,
        entry.get("code") or "json_parse_failure",
    )


def _summarize_json_failures(entries: list[dict[str, str]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for entry in entries:
        key = (
            entry.get("source") or "unknown",
            entry.get("node") or "unknown",
            entry.get("code") or "json_parse_failure",
        )
        item = grouped.setdefault(key, {"run_ids": set(), "identities": set(), "entry_count": 0})
        item["entry_count"] += 1
        item["run_ids"].add(str(entry.get("run_id") or ""))
        item["identities"].add(_json_failure_identity(entry))
    return [
        {
            "source": source,
            "node_or_task": node,
            "code": code,
            "entry_count": int(item["entry_count"]),
            "unique_failure_count": len(item["identities"]),
            "run_count": len(item["run_ids"]),
            "run_ids": sorted(item["run_ids"]),
        }
        for (source, node, code), item in sorted(grouped.items())
    ]


def _summarize_llm_audit(
    rows: list[dict[str, Any]],
    qc_run_to_run: dict[str, str],
    *,
    text_availability: dict[str, Any],
) -> dict[str, Any]:
    task_summary: dict[str, dict[str, Any]] = {}
    total_prompt_tokens = 0
    total_completion_tokens = 0
    error_entries: list[dict[str, Any]] = []
    for row in rows:
        task = str(row.get("task_name") or "unknown")
        item = task_summary.setdefault(
            task,
            {
                "task_name": task,
                "logical_call_ids": set(),
                "attempt_count": 0,
                "error_attempt_count": 0,
                "elapsed_ms_values": [],
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "run_ids": set(),
                "unit_ids": set(),
            },
        )
        item["attempt_count"] += 1
        logical_call_id = str(row.get("logical_call_id") or row.get("audit_call_id") or "")
        if logical_call_id:
            item["logical_call_ids"].add(logical_call_id)
        run_id = str(row.get("run_id") or "")
        if not run_id and row.get("qc_run_id"):
            run_id = qc_run_to_run.get(str(row.get("qc_run_id") or ""), "")
        if run_id:
            item["run_ids"].add(run_id)
        audit_metadata = _audit_metadata_from_generation_params(row.get("generation_params_json"))
        unit_id = str(audit_metadata.get("unit_id") or "").strip()
        if not unit_id and audit_metadata.get("segment_index") not in (None, ""):
            unit_id = f"segment:{audit_metadata.get('segment_index')}"
        if unit_id:
            item["unit_ids"].add(unit_id)
        prompt_tokens = int(row.get("prompt_tokens") or 0)
        completion_tokens = int(row.get("completion_tokens") or 0)
        item["prompt_tokens"] += prompt_tokens
        item["completion_tokens"] += completion_tokens
        total_prompt_tokens += prompt_tokens
        total_completion_tokens += completion_tokens
        if row.get("elapsed_ms") is not None:
            try:
                item["elapsed_ms_values"].append(max(0, int(row.get("elapsed_ms") or 0)))
            except (TypeError, ValueError):
                pass
        status_code = row.get("status_code")
        try:
            status_is_error = status_code is not None and int(status_code) >= 400
        except (TypeError, ValueError):
            status_is_error = False
        error_text = " ".join(str(row.get(key) or "") for key in ("error_kind", "error_text", "status_code"))
        if status_is_error or str(row.get("error_kind") or "").strip():
            item["error_attempt_count"] += 1
            error_entries.append(
                {
                    "run_id": run_id,
                    "task_name": task,
                    "error_kind": str(row.get("error_kind") or ""),
                    "status_code": row.get("status_code"),
                    "http_or_timeout": _text_has_http_error(error_text),
                }
            )
    tasks: list[dict[str, Any]] = []
    for task, item in sorted(task_summary.items()):
        elapsed_values = item.pop("elapsed_ms_values")
        logical_call_ids = item.pop("logical_call_ids")
        run_ids = item.pop("run_ids")
        unit_ids = item.pop("unit_ids")
        item["logical_call_count"] = len(logical_call_ids)
        item["run_count"] = len(run_ids)
        item["unit_count"] = len(unit_ids)
        item["unit_ids"] = sorted(unit_ids)[:8]
        item["total_tokens"] = int(item["prompt_tokens"]) + int(item["completion_tokens"])
        item["elapsed_ms"] = _summary(elapsed_values)
        tasks.append(item)
    return {
        "attempt_sink": "llm_call_audit",
        "parse_result_sink": "review_runs.trace_json.llm_events",
        "audit_attempt_count": len(rows),
        "task_breakdown": tasks,
        "total_prompt_tokens": total_prompt_tokens,
        "total_completion_tokens": total_completion_tokens,
        "total_tokens": total_prompt_tokens + total_completion_tokens,
        "error_attempt_count": len(error_entries),
        "http_or_timeout_error_count": sum(1 for item in error_entries if item["http_or_timeout"]),
        "error_entries": error_entries,
        "has_prompt_tokens": any(int(row.get("prompt_tokens") or 0) > 0 for row in rows),
        "has_completion_tokens": any(int(row.get("completion_tokens") or 0) > 0 for row in rows),
        "text_availability": text_availability,
        "has_prompt_text": bool(text_availability.get("has_prompt_text")),
        "has_response_text": bool(text_availability.get("has_response_text")),
    }


def _audit_metadata_from_generation_params(value: Any) -> dict[str, Any]:
    payload = _safe_json(value, {}) if isinstance(value, str) else value
    if not isinstance(payload, dict):
        return {}
    metadata = payload.get("audit_metadata")
    return metadata if isinstance(metadata, dict) else {}


def _trace_llm_events(row: dict[str, Any]) -> list[dict[str, Any]]:
    trace = _safe_json(row.get("trace_json"), {})
    if not isinstance(trace, dict):
        return []
    events = trace.get("llm_events")
    return [item for item in events if isinstance(item, dict)] if isinstance(events, list) else []


def _summarize_unit_profile(rows: list[dict[str, Any]]) -> dict[str, Any]:
    units: dict[str, dict[str, Any]] = {}
    for row in rows:
        run_id = str(row.get("run_id") or "")
        for event in _trace_llm_events(row):
            unit_id = str(event.get("unit_id") or event.get("batch_id") or "unknown")
            item = units.setdefault(
                unit_id,
                {
                    "unit_id": unit_id,
                    "run_ids": set(),
                    "checkpoint_ids": set(),
                    "call_count": 0,
                    "latency_ms_total": 0,
                    "latency_ms_max": 0,
                    "prompt_chars_total": 0,
                    "response_chars_total": 0,
                    "parse_failure_count": 0,
                    "selected_section_ids_available": False,
                },
            )
            item["run_ids"].add(run_id)
            item["call_count"] += 1
            latency_ms = int(event.get("latency_ms") or 0)
            item["latency_ms_total"] += latency_ms
            item["latency_ms_max"] = max(item["latency_ms_max"], latency_ms)
            item["prompt_chars_total"] += int(event.get("prompt_chars") or 0)
            item["response_chars_total"] += int(event.get("response_chars") or 0)
            if event.get("parse_ok") is False:
                item["parse_failure_count"] += 1
            for checkpoint_id in event.get("checkpoint_ids") or []:
                if str(checkpoint_id).strip():
                    item["checkpoint_ids"].add(str(checkpoint_id))
    top_units: list[dict[str, Any]] = []
    for item in units.values():
        run_ids = item.pop("run_ids")
        checkpoint_ids = item.pop("checkpoint_ids")
        call_count = max(1, int(item["call_count"]))
        item["run_count"] = len(run_ids)
        item["checkpoint_ids"] = sorted(checkpoint_ids)
        item["latency_ms_avg"] = int(round(int(item["latency_ms_total"]) / call_count))
        top_units.append(item)
    top_units.sort(key=lambda item: (int(item["latency_ms_total"]), int(item["prompt_chars_total"])), reverse=True)
    return {
        "unit_level_trace_available": bool(top_units),
        "selected_section_ids_available": any(bool(item.get("selected_section_ids_available")) for item in top_units),
        "top_units": top_units[:20],
    }


def _summarize_source_cache(files_by_run: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    file_count = 0
    files_with_cache = 0
    raw_pages = 0
    ocr_pages = 0
    cache_backed_runs: set[str] = set()
    scanned_heavy_runs: set[str] = set()
    born_digital_runs: set[str] = set()
    mixed_runs: set[str] = set()
    run_items: list[dict[str, Any]] = []
    for run_id, files in files_by_run.items():
        run_raw = 0
        run_ocr = 0
        run_cache_pages = 0
        for file_row in files:
            file_count += 1
            cache_pages = int(file_row.get("page_cache_count") or 0)
            raw = int(file_row.get("raw_text_page_count") or 0)
            # Some rows set both ocr_text and text_source='vlm_ocr'. Count pages,
            # not OCR indicators, so the two signals should not be summed.
            ocr = max(
                int(file_row.get("ocr_text_page_count") or 0),
                int(file_row.get("text_source_ocr_count") or 0),
            )
            if cache_pages > 0:
                files_with_cache += 1
                cache_backed_runs.add(run_id)
            raw_pages += raw
            ocr_pages += ocr
            run_raw += raw
            run_ocr += ocr
            run_cache_pages += cache_pages
        if run_cache_pages:
            if run_ocr > run_raw:
                pdf_mix = "scanned_or_ocr_heavy"
                scanned_heavy_runs.add(run_id)
            elif run_raw > 0 and run_ocr == 0:
                pdf_mix = "born_digital_or_text_layer"
                born_digital_runs.add(run_id)
            elif run_raw > 0 and run_ocr > 0:
                pdf_mix = "mixed"
                mixed_runs.add(run_id)
            else:
                pdf_mix = "cache_exists_source_unknown"
        else:
            pdf_mix = "no_current_page_cache"
        run_items.append(
            {
                "run_id": run_id,
                "file_count": len(files),
                "page_cache_count": run_cache_pages,
                "raw_text_page_count": run_raw,
                "ocr_text_page_count": run_ocr,
                "pdf_source_mix": pdf_mix,
            }
        )
    return {
        "file_count": file_count,
        "files_with_current_page_cache": files_with_cache,
        "runs_with_current_page_cache": len(cache_backed_runs),
        "raw_text_page_count": raw_pages,
        "ocr_text_page_count": ocr_pages,
        "born_digital_or_text_layer_run_count": len(born_digital_runs),
        "scanned_or_ocr_heavy_run_count": len(scanned_heavy_runs),
        "mixed_run_count": len(mixed_runs),
        "run_breakdown": sorted(run_items, key=lambda item: item["run_id"]),
        "before_run_cache_observable": False,
        "cache_observation_note": "Current pdf_page cache is observable; whether it existed before each run is not persisted.",
    }


def build_chart_qc_stabilization_baseline(
    conn: Any,
    *,
    skill_id: str = DEFAULT_CHART_QC_SKILL_ID,
    run_ids: list[str] | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    normalized_run_ids = [str(run_id).strip() for run_id in (run_ids or []) if str(run_id).strip()]
    rows, missing_run_ids = _fetch_runs(conn, skill_id=skill_id, run_ids=normalized_run_ids, limit=limit)
    selected_run_ids = [str(row.get("run_id") or "") for row in rows if str(row.get("run_id") or "")]
    qc_run_to_run = {
        str(row.get("qc_run_id") or ""): str(row.get("run_id") or "")
        for row in rows
        if str(row.get("qc_run_id") or "")
    }
    qc_run_ids = list(qc_run_to_run)
    events_by_run = _fetch_events(conn, run_ids=selected_run_ids)
    files_by_run = _fetch_source_cache(conn, run_ids=selected_run_ids)
    audit_rows = _fetch_llm_audit_rows(conn, run_ids=selected_run_ids, qc_run_ids=qc_run_ids)
    llm_text_availability = _inspect_llm_audit_text_availability(
        conn,
        run_ids=selected_run_ids,
        qc_run_ids=qc_run_ids,
    )
    active_counts = _fetch_active_counts(conn, skill_id=skill_id)

    durations: list[int] = []
    event_gaps: list[int] = []
    cancel_latencies: list[int] = []
    cancel_latency_unmeasurable_count = 0
    json_failure_entries: list[dict[str, str]] = []
    run_items: list[dict[str, Any]] = []
    for row in rows:
        run_id = str(row.get("run_id") or "")
        events = events_by_run.get(run_id, [])
        duration = _duration_for_run(row)
        if duration is not None:
            durations.append(duration)
        event_summary = _event_gap_summary(events, row)
        if event_summary.get("max_gap_ms") is not None:
            event_gaps.append(int(event_summary["max_gap_ms"]))
        cancel_latency = _cancel_latency_ms(row, events)
        if cancel_latency is not None:
            cancel_latencies.append(cancel_latency)
        elif _parse_dt(row.get("cancel_requested_at")) is not None:
            cancel_latency_unmeasurable_count += 1
        json_failure_entries.extend(_json_failure_entries(row, events))
        run_items.append(
            {
                "run_id": run_id,
                "status": row.get("status"),
                "qc_status": row.get("qc_status"),
                "duration_ms": duration,
                "created_at": row.get("created_at"),
                "cancel_requested_at": str(row.get("cancel_requested_at") or "") or None,
                "cancel_to_terminal_ms": cancel_latency,
                "event_count": event_summary["event_count"],
                "window_event_count": event_summary["window_event_count"],
                "events_outside_run_window": event_summary["events_outside_run_window"],
                "max_silent_interval_ms": event_summary["max_gap_ms"],
                "raw_max_silent_interval_ms": event_summary["raw_max_gap_ms"],
                "silent_interval_clamped_to_duration": event_summary["silent_interval_clamped_to_duration"],
                "qc_run_id": row.get("qc_run_id"),
                "execution_path": row.get("execution_path"),
                "model_name": row.get("model_name"),
            }
        )

    json_failure_summary = _summarize_json_failures(json_failure_entries)
    json_unique_failures = {_json_failure_identity(entry) for entry in json_failure_entries}
    llm_summary = _summarize_llm_audit(
        audit_rows,
        qc_run_to_run,
        text_availability=llm_text_availability,
    )
    source_cache = _summarize_source_cache(files_by_run)
    unit_profile = _summarize_unit_profile(rows)
    instrumentation_gaps: list[str] = []
    if not llm_summary["audit_attempt_count"]:
        instrumentation_gaps.append("llm_call_audit has no rows for selected runs.")
    if not llm_text_availability.get("prompt_text_columns_present"):
        instrumentation_gaps.append("llm_call_audit schema has no prompt text columns; only token/hash metadata is observable.")
    if not llm_text_availability.get("response_text_columns_present"):
        instrumentation_gaps.append("llm_call_audit schema has no response text columns; only token/hash metadata is observable.")
    if cancel_latency_unmeasurable_count:
        instrumentation_gaps.append(
            "cancel_to_terminal cannot be measured for "
            f"{cancel_latency_unmeasurable_count} cancelled run(s) because cancel and terminal timestamps collapse."
        )
    if not unit_profile["unit_level_trace_available"]:
        instrumentation_gaps.append("trace_json.llm_events has no unit-level latency/profile data for selected runs.")
    if not unit_profile["selected_section_ids_available"]:
        instrumentation_gaps.append("selected section ids are not persisted in current llm_events.")
    if not source_cache["before_run_cache_observable"]:
        instrumentation_gaps.append("source PDF page cache is observable only as current state, not before-run state.")

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "skill_id": skill_id,
        "data_source": [
            "review_runs",
            "qc_run",
            "review_run_events",
            "llm_call_audit",
            "review_runs.trace_json",
            "review_case_files/files/source_file/pdf_page",
        ],
        "sample": {
            "requested_run_ids": normalized_run_ids,
            "selected_run_ids": selected_run_ids,
            "missing_run_ids": missing_run_ids,
            "run_count": len(selected_run_ids),
            "preferred_minimum_run_count": 10,
            "sample_too_small": len(selected_run_ids) < 10,
            "selection_mode": "explicit_run_ids" if normalized_run_ids else "recent_chart_qc_runs",
            "limit": limit,
        },
        "metrics": {
            "wall_clock_duration_ms": _summary(durations),
            "max_silent_interval_ms": _summary(event_gaps),
            "cancel_to_terminal_ms": _summary(cancel_latencies),
            "cancel_to_terminal_unmeasurable_count": cancel_latency_unmeasurable_count,
            "active_nonterminal_runs": {
                "total": sum(int(row.get("count") or 0) for row in active_counts),
                "by_status": active_counts,
                "tracked_statuses": sorted(_ACTIVE_STATUSES),
            },
        },
        "json_parse_failures": {
            "entry_count": len(json_failure_entries),
            "unique_failure_count": len(json_unique_failures),
            "signature_count": len(json_failure_summary),
            "by_node_or_task": json_failure_summary,
        },
        "llm_audit": llm_summary,
        "source_pdf_cache": source_cache,
        "accel0_unit_profile": unit_profile,
        "runs": run_items,
        "instrumentation_gaps": instrumentation_gaps,
        "notes": [
            "Performance conclusions are provisional when sample_too_small is true.",
            "Before S1 progress events, max_silent_interval is dominated by sparse lifecycle events; after S1 it should behave as a true heartbeat metric.",
            "This snapshot is read-only and does not mutate runtime state.",
        ],
    }


def _fmt_ms(value: int | None) -> str:
    if value is None:
        return "n/a"
    if value >= 1000:
        return f"{value / 1000:.1f}s"
    return f"{value}ms"


def _fmt_int(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        return str(int(value))
    except (TypeError, ValueError):
        return str(value)


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(str(cell).replace("\n", " ") for cell in row) + " |")
    return "\n".join(lines)


def render_chart_qc_stabilization_baseline_markdown(snapshot: dict[str, Any]) -> str:
    sample = snapshot["sample"]
    metrics = snapshot["metrics"]
    llm_audit = snapshot["llm_audit"]
    source_cache = snapshot["source_pdf_cache"]
    unit_profile = snapshot["accel0_unit_profile"]
    generated_date = str(snapshot.get("generated_at") or date.today().isoformat())[:10]
    lines: list[str] = [
        "# Chart QC V2 Stabilization Baseline",
        "",
        f"Date: {generated_date}",
        f"Skill ID: `{snapshot.get('skill_id')}`",
        f"Generated at: `{snapshot.get('generated_at')}`",
        "",
        "## 1. Sample",
        "",
        _table(
            ["Metric", "Value"],
            [
                ["selection_mode", sample.get("selection_mode")],
                ["run_count", sample.get("run_count")],
                ["preferred_minimum_run_count", sample.get("preferred_minimum_run_count")],
                ["sample_too_small", sample.get("sample_too_small")],
                ["missing_run_ids", ", ".join(sample.get("missing_run_ids") or []) or "none"],
            ],
        ),
    ]
    if sample.get("sample_too_small"):
        lines.extend(["", "> Warning: N < 10. Performance conclusions are provisional."])

    wall = metrics["wall_clock_duration_ms"]
    silent = metrics["max_silent_interval_ms"]
    cancel = metrics["cancel_to_terminal_ms"]
    active = metrics["active_nonterminal_runs"]
    lines.extend(
        [
            "",
            "## 2. Stabilization Metrics",
            "",
            _table(
                ["Metric", "P50", "P95", "Max"],
                [
                    ["wall_clock_duration", _fmt_ms(wall["p50"]), _fmt_ms(wall["p95"]), _fmt_ms(wall["max"])],
                    ["max_silent_interval_between_events", _fmt_ms(silent["p50"]), _fmt_ms(silent["p95"]), _fmt_ms(silent["max"])],
                    ["cancel_requested_to_terminal", _fmt_ms(cancel["p50"]), _fmt_ms(cancel["p95"]), _fmt_ms(cancel["max"])],
                ],
            ),
            "",
            f"Active non-terminal chart-QC runs now: **{active.get('total')}**",
        ]
    )
    if metrics.get("cancel_to_terminal_unmeasurable_count"):
        lines.append(
            f"Cancel latency unmeasurable runs: **{metrics.get('cancel_to_terminal_unmeasurable_count')}**"
        )

    json_failures = snapshot["json_parse_failures"]
    lines.extend(
        [
            "",
            "## 3. JSON Parse Failures",
            "",
            f"Raw failure entries: **{json_failures.get('entry_count')}**",
            f"Unique failure identities: **{json_failures.get('unique_failure_count')}**",
            f"Grouped signatures: **{json_failures.get('signature_count')}**",
            "",
            "Entry count is the raw observation count; global unique identities dedupe by run plus unit/node plus code. Per-row distinct identities are scoped to that source group and should not be summed.",
        ]
    )
    failure_rows = [
        [
            item["source"],
            item["node_or_task"],
            item["code"],
            item["entry_count"],
            item["unique_failure_count"],
            item["run_count"],
            ", ".join(item["run_ids"]),
        ]
        for item in json_failures.get("by_node_or_task") or []
    ]
    lines.append(_table(["Source", "Node/Task", "Code", "Entries", "Distinct In Group", "Run Count", "Run IDs"], failure_rows) if failure_rows else "No JSON parse failure signatures found in selected runs.")

    task_rows = [
        [
            item["task_name"],
            item["logical_call_count"],
            item["attempt_count"],
            item["error_attempt_count"],
            item.get("unit_count", 0),
            _fmt_ms(item["elapsed_ms"]["p50"]),
            _fmt_ms(item["elapsed_ms"]["p95"]),
            item["total_tokens"],
        ]
        for item in llm_audit.get("task_breakdown") or []
    ]
    lines.extend(
        [
            "",
            "## 4. LLM Audit / Cost Profile",
            "",
            _table(
                ["Metric", "Value"],
                [
                    ["attempt_sink", llm_audit.get("attempt_sink")],
                    ["parse_result_sink", llm_audit.get("parse_result_sink")],
                    ["audit_attempt_count", llm_audit.get("audit_attempt_count")],
                    ["error_attempt_count", llm_audit.get("error_attempt_count")],
                    ["http_or_timeout_error_count", llm_audit.get("http_or_timeout_error_count")],
                    ["total_tokens", llm_audit.get("total_tokens")],
                    ["prompt_tokens_available", llm_audit.get("has_prompt_tokens")],
                    ["prompt_text_available", llm_audit.get("has_prompt_text")],
                    ["response_text_available", llm_audit.get("has_response_text")],
                    [
                        "prompt_text_columns_present",
                        ", ".join((llm_audit.get("text_availability") or {}).get("prompt_text_columns_present") or []) or "none",
                    ],
                    [
                        "response_text_columns_present",
                        ", ".join((llm_audit.get("text_availability") or {}).get("response_text_columns_present") or []) or "none",
                    ],
                ],
            ),
            "",
            _table(["Task", "Logical Calls", "Attempts", "Errors", "Unit Count", "P50 Latency", "P95 Latency", "Tokens"], task_rows) if task_rows else "No llm_call_audit rows found for selected runs.",
        ]
    )

    unit_rows = [
        [
            item["unit_id"],
            item["call_count"],
            _fmt_ms(item["latency_ms_total"]),
            _fmt_ms(item["latency_ms_max"]),
            item["prompt_chars_total"],
            item["response_chars_total"],
            item["parse_failure_count"],
            ", ".join(item["checkpoint_ids"][:5]) + (" ..." if len(item["checkpoint_ids"]) > 5 else ""),
        ]
        for item in unit_profile.get("top_units") or []
    ]
    lines.extend(
        [
            "",
            "## 5. Accel-0 Unit Profile",
            "",
            _table(
                ["Metric", "Value"],
                [
                    ["unit_level_trace_available", unit_profile.get("unit_level_trace_available")],
                    ["selected_section_ids_available", unit_profile.get("selected_section_ids_available")],
                ],
            ),
            "",
            _table(["Unit", "Calls", "Total Latency", "Max Latency", "Prompt Chars", "Response Chars", "Parse Failures", "Checkpoint IDs"], unit_rows) if unit_rows else "No unit-level llm_events found in trace_json.",
        ]
    )

    source_rows = [
        [
            item["run_id"],
            item["file_count"],
            item["page_cache_count"],
            item["raw_text_page_count"],
            item["ocr_text_page_count"],
            item["pdf_source_mix"],
        ]
        for item in source_cache.get("run_breakdown") or []
    ]
    lines.extend(
        [
            "",
            "## 6. Source PDF Cache / OCR Observability",
            "",
            _table(
                ["Metric", "Value"],
                [
                    ["file_count", source_cache.get("file_count")],
                    ["files_with_current_page_cache", source_cache.get("files_with_current_page_cache")],
                    ["runs_with_current_page_cache", source_cache.get("runs_with_current_page_cache")],
                    ["born_digital_or_text_layer_run_count", source_cache.get("born_digital_or_text_layer_run_count")],
                    ["scanned_or_ocr_heavy_run_count", source_cache.get("scanned_or_ocr_heavy_run_count")],
                    ["mixed_run_count", source_cache.get("mixed_run_count")],
                    ["before_run_cache_observable", source_cache.get("before_run_cache_observable")],
                ],
            ),
            "",
            str(source_cache.get("cache_observation_note") or ""),
            "",
            _table(["Run", "Files", "Cached Pages", "Raw Pages", "OCR Pages", "PDF Source Mix"], source_rows) if source_rows else "No source files found for selected runs.",
        ]
    )

    run_rows = [
        [
            item["run_id"],
            item["status"],
            item["qc_status"],
            _fmt_ms(item["duration_ms"]),
            f"{item.get('window_event_count')}/{item.get('event_count')}",
            item.get("events_outside_run_window"),
            _fmt_ms(item["max_silent_interval_ms"]),
            item.get("silent_interval_clamped_to_duration"),
            _fmt_ms(item["cancel_to_terminal_ms"]),
            item["execution_path"] or "",
            item["model_name"] or "",
        ]
        for item in snapshot.get("runs") or []
    ]
    lines.extend(
        [
            "",
            "## 7. Runs",
            "",
            _table(["Run", "Status", "QC Status", "Duration", "Events window/all", "Events Outside Window", "Max Silent", "Silent Clamped", "Cancel Latency", "Path", "Model"], run_rows) if run_rows else "No runs selected.",
        ]
    )

    gaps = snapshot.get("instrumentation_gaps") or []
    lines.extend(["", "## 8. Instrumentation Gaps", ""])
    if gaps:
        lines.extend(f"- {gap}" for gap in gaps)
    else:
        lines.append("- None detected for selected metrics.")
    lines.extend(["", "## 9. Notes", ""])
    lines.extend(f"- {note}" for note in snapshot.get("notes") or [])
    lines.append("")
    return "\n".join(lines)


def build_chart_qc_baseline_snapshot(
    conn,
    *,
    run_ids: list[str],
    shared_fixture_ids: list[str],
    fixture_hashes: dict[str, str],
    baseline_kind: str,
) -> dict[str, Any]:
    normalized_run_ids = [str(run_id).strip() for run_id in run_ids if str(run_id).strip()]
    if not normalized_run_ids:
        raise ValueError("baseline_requires_run_ids")
    normalized_fixture_ids = [
        str(fixture_id).strip()
        for fixture_id in shared_fixture_ids
        if str(fixture_id).strip()
    ]
    if len(normalized_fixture_ids) < 2:
        raise ValueError("baseline_requires_two_shared_fixture_ids")

    placeholders = ",".join(["%s"] * len(normalized_run_ids))
    rows = fetch_all(
        conn,
        f"""
        SELECT run_id, status, duration_ms, created_at, run_purpose, primary_skill_id
          FROM review_runs
         WHERE run_id IN ({placeholders})
         ORDER BY created_at, run_id
        """,
        tuple(normalized_run_ids),
    )
    rows_by_id = {str(row.get("run_id") or ""): row for row in rows}
    missing = [run_id for run_id in normalized_run_ids if run_id not in rows_by_id]
    if missing:
        raise ValueError(f"baseline_run_not_found:{','.join(missing)}")

    run_items: list[dict[str, Any]] = []
    durations: list[int] = []
    logical_calls: list[int] = []
    total_tokens: list[int] = []
    for run_id in normalized_run_ids:
        row = rows_by_id[run_id]
        duration_ms = int(row.get("duration_ms") or 0)
        budget = aggregate_llm_budget_for_run(conn, run_id=run_id)
        calls = int(budget.get("logical_call_count") or 0)
        tokens = int(budget.get("total_tokens") or 0)
        durations.append(duration_ms)
        logical_calls.append(calls)
        total_tokens.append(tokens)
        run_items.append(
            {
                "run_id": run_id,
                "status": row.get("status"),
                "run_purpose": row.get("run_purpose"),
                "primary_skill_id": row.get("primary_skill_id"),
                "duration_ms": duration_ms,
                "llm_logical_call_count": calls,
                "llm_total_tokens": tokens,
            }
        )

    return {
        "baseline_kind": baseline_kind,
        "run_count": len(run_items),
        "shared_fixture_ids": normalized_fixture_ids,
        "shared_fixture_hashes": {
            fixture_id: str(fixture_hashes.get(fixture_id) or "").strip()
            for fixture_id in normalized_fixture_ids
        },
        "metrics": {
            "duration_ms_p50": int(median(durations)),
            "duration_ms_p95": _percentile(durations, 0.95),
            "llm_logical_call_count_p50": int(median(logical_calls)),
            "llm_logical_call_count_p95": _percentile(logical_calls, 0.95),
            "llm_total_tokens_p50": int(median(total_tokens)),
            "llm_total_tokens_p95": _percentile(total_tokens, 0.95),
        },
        "runs": run_items,
    }


__all__ = [
    "DEFAULT_CHART_QC_SKILL_ID",
    "build_chart_qc_baseline_snapshot",
    "build_chart_qc_stabilization_baseline",
    "render_chart_qc_stabilization_baseline_markdown",
]
