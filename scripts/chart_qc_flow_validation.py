#!/usr/bin/env python3
"""Run or summarize the Chart-QC flow validation pack.

By default this script is read-only and summarizes explicitly supplied run ids.
Pass --execute to create new runs through /api/v1/skill-runs.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import close_pool, fetch_all, fetch_one, get_conn, loads_json


DEFAULT_BACKEND_URL = "http://127.0.0.1:8000"
DEFAULT_USER_ID = "flow-validator"
DEFAULT_CHART_QC_SKILL_ID = "6be6d766-3256-4128-9749-39808aaddf08"
DEFAULT_CASE_ID = "04a613e9-31ad-4531-b481-e248883ed75b"
DEFAULT_GENERAL_SKILL_ID = "bf1badb5-706f-4d74-b419-8dac408c7f3c"
DEFAULT_GENERAL_INPUT = "神经内科护士站电话"
DEFAULT_MEDICATION_SKILL_ID = "0b87c2d0-8688-428b-9754-72faddb2ae45"
TERMINAL_STATUSES = {"success", "failed", "cancelled", "partial_failed"}
LONG_EVENT_GAP_WARNING_SECONDS = 240.0
LONG_EVENT_GAP_WARNING_CODE = "chart_qc_long_event_gap_observed"
PHI_BOUNDARY_OPERATOR_NOTE = (
    "PHI boundary: local source PDF path and real patient identifiers are not written to output artifacts."
)


def _default_json_output() -> Path:
    today = date.today().isoformat()
    return REPO_ROOT / "tasks" / f"chart-qc-flow-validation-pack-{today}.json"


def _default_markdown_output() -> Path:
    today = date.today().isoformat()
    return REPO_ROOT / "tasks" / f"chart-qc-flow-validation-pack-{today}.md"


def _json_default(value: Any) -> str:
    return str(value)


def _operator_notes(validation_notes: list[str] | tuple[str, ...] | None) -> list[str]:
    notes = [PHI_BOUNDARY_OPERATOR_NOTE]
    for note in validation_notes or []:
        note_text = str(note or "").strip()
        if note_text and note_text not in notes:
            notes.append(note_text)
    return notes


def _http_json(
    *,
    backend_url: str,
    method: str,
    path: str,
    user_id: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        backend_url.rstrip("/") + path,
        data=data,
        method=method.upper(),
        headers={
            "Content-Type": "application/json",
            "X-User-Id": user_id,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} failed: HTTP {exc.code}: {detail}") from exc
    return json.loads(raw or "{}")


def _http_upload_file(
    *,
    backend_url: str,
    user_id: str,
    file_path: Path,
    upload_filename: str,
) -> list[str]:
    if not file_path.is_file():
        raise FileNotFoundError(f"case input file not found: {file_path}")

    boundary = f"----chart-qc-flow-validation-{int(time.time() * 1000)}"
    content_type = mimetypes.guess_type(upload_filename)[0] or "application/octet-stream"
    file_bytes = file_path.read_bytes()
    body = b"".join(
        [
            f"--{boundary}\r\n".encode("utf-8"),
            (
                'Content-Disposition: form-data; name="files"; '
                f'filename="{upload_filename}"\r\n'
            ).encode("utf-8"),
            f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"),
            file_bytes,
            b"\r\n",
            f"--{boundary}--\r\n".encode("utf-8"),
        ]
    )
    request = urllib.request.Request(
        backend_url.rstrip("/") + "/api/v1/files",
        data=body,
        method="POST",
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
            "X-User-Id": user_id,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"POST /api/v1/files failed: HTTP {exc.code}: {detail}") from exc

    payload = json.loads(raw or "{}")
    data = payload.get("data") if isinstance(payload, dict) else {}
    file_ids = data.get("file_ids") if isinstance(data, dict) else None
    if not isinstance(file_ids, list) or not all(str(item).strip() for item in file_ids):
        raise RuntimeError(f"file upload response did not contain file_ids: {payload}")
    return [str(item) for item in file_ids]


def _create_skill_run(
    *,
    backend_url: str,
    user_id: str,
    skill_id: str,
    case_id: str | None = None,
    input_files: list[str] | None = None,
    input_text: str | None = None,
    case_options: dict[str, Any] | None = None,
    debug_source: str,
) -> str:
    options = dict(case_options or {})
    options["debug_override_source"] = debug_source
    payload: dict[str, Any] = {
        "skill_id": skill_id,
        "runtime_options": {"options": options},
    }
    if input_files:
        payload["input_files"] = input_files
    elif case_id:
        payload["case_id"] = case_id
    if input_text:
        payload["input_text"] = input_text
    response = _http_json(
        backend_url=backend_url,
        method="POST",
        path="/api/v1/skill-runs",
        user_id=user_id,
        payload=payload,
    )
    data = response.get("data") if isinstance(response, dict) else None
    run_id = str((data or {}).get("run_id") or "").strip()
    if not run_id:
        raise RuntimeError(f"create skill-run response did not contain run_id: {response}")
    return run_id


def _assert_medication_skill_actionable(skill_id: str) -> None:
    """Fail fast when the selected medication smoke target cannot emit findings."""
    with get_conn() as conn:
        row = fetch_one(
            conn,
            """
            SELECT s.skill_name, sv.skill_version_id, sv.version_label, sv.compiled_dsl_json
              FROM skills s
              LEFT JOIN LATERAL (
                  SELECT skill_version_id, version_label, compiled_dsl_json
                    FROM skill_versions
                   WHERE skill_id = s.skill_id
                     AND is_published = 1
                   ORDER BY created_at DESC
                   LIMIT 1
              ) sv ON true
             WHERE s.skill_id = %s
            """,
            (skill_id,),
        )
    if not row:
        raise RuntimeError(f"medication smoke skill not found: {skill_id}")

    dsl = loads_json(row.get("compiled_dsl_json"), {})
    rules = dsl.get("rules") if isinstance(dsl, dict) else []
    actionable_count = sum(
        1
        for rule in (rules or [])
        if isinstance(rule, dict)
        and rule.get("runtime_enabled") is not False
        and rule.get("emits_finding") is not False
    )
    if actionable_count <= 0:
        skill_name = row.get("skill_name") or skill_id
        version_label = row.get("version_label") or row.get("skill_version_id") or "unpublished"
        raise RuntimeError(
            "medication smoke skill has no actionable compiled rules: "
            f"{skill_name} ({skill_id}), version={version_label}. "
            "Choose a published case skill with compiled_dsl_json.rules where "
            "runtime_enabled and emits_finding are not false."
        )


def _cancel_skill_run(*, backend_url: str, user_id: str, run_id: str) -> dict[str, Any]:
    return _http_json(
        backend_url=backend_url,
        method="POST",
        path=f"/api/v1/skill-runs/{run_id}/cancel",
        user_id=user_id,
        payload={},
    )


def _skill_run_detail(*, backend_url: str, user_id: str, run_id: str) -> dict[str, Any]:
    response = _http_json(
        backend_url=backend_url,
        method="GET",
        path=f"/api/v1/skill-runs/{run_id}",
        user_id=user_id,
    )
    return response.get("data") if isinstance(response.get("data"), dict) else response


def _poll_terminal(
    *,
    backend_url: str,
    user_id: str,
    run_id: str,
    timeout_seconds: int,
    poll_interval_seconds: int,
) -> dict[str, Any]:
    deadline = time.time() + timeout_seconds
    last_status = ""
    while time.time() < deadline:
        detail = _skill_run_detail(backend_url=backend_url, user_id=user_id, run_id=run_id)
        status = str(detail.get("status") or "").strip().lower()
        if status != last_status:
            print(f"{run_id}: status={status or 'unknown'}")
            last_status = status
        if status in TERMINAL_STATUSES:
            return detail
        time.sleep(max(1, poll_interval_seconds))
    raise TimeoutError(f"run did not reach terminal state within {timeout_seconds}s: {run_id}")


def _parse_event_timestamp(event: dict[str, Any]) -> datetime | None:
    raw = str(event.get("created_at") or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _event_ref(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "seq": event.get("seq"),
        "event_type": event.get("event_type"),
        "status": event.get("status"),
        "label": event.get("label"),
        "created_at": _json_default(event.get("created_at")) if event.get("created_at") is not None else None,
    }


def _event_gap_summary(events: list[dict[str, Any]], *, limit: int = 5) -> dict[str, Any]:
    stamped_events: list[tuple[dict[str, Any], datetime]] = []
    for event in events:
        stamp = _parse_event_timestamp(event)
        if stamp is not None:
            stamped_events.append((event, stamp))
    gaps = [
        {
            "gap_seconds": (right_stamp - left_stamp).total_seconds(),
            "from_event": _event_ref(left_event),
            "to_event": _event_ref(right_event),
        }
        for (left_event, left_stamp), (right_event, right_stamp) in zip(stamped_events, stamped_events[1:])
    ]
    if not gaps:
        return {"max_event_gap_seconds": 0.0, "p95_event_gap_seconds": 0.0, "top_event_gaps": []}
    gap_seconds = [float(item["gap_seconds"]) for item in gaps]
    sorted_gaps = sorted(gap_seconds)
    p95_index = min(len(sorted_gaps) - 1, int(round(0.95 * (len(sorted_gaps) - 1))))
    return {
        "max_event_gap_seconds": max(gap_seconds),
        "p95_event_gap_seconds": sorted_gaps[p95_index],
        "top_event_gaps": sorted(gaps, key=lambda item: float(item["gap_seconds"]), reverse=True)[:limit],
    }


def _review_row(conn: Any, run_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT rr.*,
               qr.qc_run_id,
               qr.status AS qc_run_status,
               qr.execution_path,
               qr.error_text AS qc_run_error_text,
               qr.model_name AS qc_model_name,
               qr.skill_id AS qc_skill_id
          FROM review_runs rr
          LEFT JOIN LATERAL (
            SELECT qc_run_id, status, execution_path, error_text, model_name, skill_id
              FROM qc_run
             WHERE review_run_id = rr.run_id
             ORDER BY is_active DESC, sequence_no ASC, attempt_no ASC, created_at ASC
             LIMIT 1
          ) qr ON TRUE
         WHERE rr.run_id = %s
        """,
        (run_id,),
    )
    return dict(row or {})


def _general_row(conn: Any, run_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT run_id, skill_id, skill_version_id, status, duration_ms,
               error_text, output, output_object_json, warnings_json,
               started_at, ended_at
          FROM general_runs
         WHERE run_id = %s
        """,
        (run_id,),
    )
    return dict(row or {})


def _run_case_id(conn: Any, run_id: str) -> str:
    row = fetch_one(conn, "SELECT case_id FROM review_runs WHERE run_id = %s", (run_id,))
    return str((row or {}).get("case_id") or "").strip()


def _wait_for_run_case_id(run_id: str, *, timeout_seconds: int = 30) -> str:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        with get_conn() as conn:
            case_id = _run_case_id(conn, run_id)
        if case_id:
            return case_id
        time.sleep(0.5)
    return ""


def _review_events(conn: Any, run_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in fetch_all(
            conn,
            """
            SELECT seq, event_type, status, label, created_at
              FROM review_run_events
             WHERE run_id = %s
             ORDER BY seq
            """,
            (run_id,),
        )
    ]


def _general_events(conn: Any, run_id: str) -> list[dict[str, Any]]:
    return [
        dict(row)
        for row in fetch_all(
            conn,
            """
            SELECT seq, event_type, status, label, created_at
              FROM general_run_events
             WHERE run_id = %s
             ORDER BY seq
            """,
            (run_id,),
        )
    ]


def _llm_audit_breakdown(conn: Any, run_id: str) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT task_name,
               model_name,
               model_alias,
               model_id,
               count(*) AS count,
               avg(elapsed_ms) AS avg_elapsed_ms,
               max(elapsed_ms) AS max_elapsed_ms,
               sum(CASE WHEN error_kind IS NOT NULL
                         OR error_text IS NOT NULL
                         OR coalesce(status_code, 200) >= 400
                        THEN 1 ELSE 0 END) AS error_rows
          FROM llm_call_audit
         WHERE run_id = %s
         GROUP BY task_name, model_name, model_alias, model_id
         ORDER BY task_name, model_name
        """,
        (run_id,),
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        for key in ("avg_elapsed_ms",):
            if item.get(key) is not None:
                item[key] = float(item[key])
        out.append(item)
    return out


def _actual_llm_model_names(rows: list[dict[str, Any]]) -> list[str]:
    names: list[str] = []
    for row in rows:
        model_name = str(row.get("model_name") or "").strip()
        if model_name and model_name not in names:
            names.append(model_name)
    return names


def _trace_retry_recovery_map(trace: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    llm_events = trace.get("llm_events") if isinstance(trace, dict) else []
    recovery: dict[tuple[str, str], dict[str, Any]] = {}
    for event in llm_events or []:
        if not isinstance(event, dict) or not event.get("parse_retry_attempted"):
            continue
        task_name = str(event.get("task") or "").strip()
        if task_name == "extract_segment_facts" and event.get("segment_index") is not None:
            try:
                segment_key = str(int(event.get("segment_index")) + 1)
            except (TypeError, ValueError):
                segment_key = str(event.get("segment_index"))
            detail = event.get("parse_detail") if isinstance(event.get("parse_detail"), dict) else {}
            recovery[(task_name, segment_key)] = {
                "parse_retry_attempted": bool(event.get("parse_retry_attempted")),
                "parse_retry_recovered": bool(event.get("parse_retry_recovered")),
                "initial_error_code": event.get("initial_error_code") or detail.get("initial_error_code"),
                "retry_error_code": event.get("retry_error_code") or detail.get("retry_error_code"),
            }
    return recovery


def _semantic_retry_rows(
    conn: Any,
    run_id: str,
    *,
    retry_recovery: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT task_name,
               generation_params_json->'audit_metadata'->>'segment_index' AS segment_index,
               generation_params_json->'audit_metadata'->>'retry_attempt' AS retry_attempt,
               generation_params_json->'audit_metadata'->>'retry_reason' AS retry_reason,
               generation_params_json->'audit_metadata'->>'retry_of_segment_index' AS retry_of_segment_index,
               generation_params_json->'audit_metadata'->>'retry_of_batch_id' AS retry_of_batch_id,
               retry_index,
               status_code,
               error_kind,
               error_text
          FROM llm_call_audit
         WHERE run_id = %s
           AND generation_params_json->'audit_metadata'->>'retry_attempt' IS NOT NULL
         ORDER BY created_at
        """,
        (run_id,),
    )
    enriched: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        key = None
        if item.get("task_name") == "extract_segment_facts":
            segment_key = str(item.get("retry_of_segment_index") or item.get("segment_index") or "").strip()
            key = ("extract_segment_facts", segment_key)
        if key and retry_recovery and key in retry_recovery:
            item.update(retry_recovery[key])
        else:
            item.setdefault("parse_retry_attempted", None)
            item.setdefault("parse_retry_recovered", None)
            item.setdefault("initial_error_code", None)
            item.setdefault("retry_error_code", None)
        enriched.append(item)
    return enriched


def _chart_qc_version(conn: Any, skill_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT skill_version_id, version_label, reasoning_schema_json
          FROM skill_versions
         WHERE skill_id = %s AND is_published = 1
         ORDER BY created_at DESC
         LIMIT 1
        """,
        (skill_id,),
    )
    if not row:
        return {}
    reasoning_schema = loads_json(row.get("reasoning_schema_json"), {})
    return {
        "skill_version_id": row.get("skill_version_id"),
        "version_label": row.get("version_label"),
        "effective_max_parallel": (reasoning_schema if isinstance(reasoning_schema, dict) else {}).get("max_parallel"),
    }


def _trace_counts(row: dict[str, Any]) -> dict[str, Any]:
    trace = loads_json(row.get("trace_json"), {})
    analysis = loads_json(row.get("analysis_result_json"), {})
    diagnostics = trace.get("runtime_diagnostics") if isinstance(trace, dict) else []
    warnings = trace.get("warnings") if isinstance(trace, dict) else []
    llm_events = trace.get("llm_events") if isinstance(trace, dict) else []
    segment_diagnostics = [
        item
        for item in (diagnostics or [])
        if isinstance(item, dict)
        and (item.get("task") == "extract_segment_facts" or item.get("node") == "extract_patient_facts")
    ]
    report = analysis.get("report") if isinstance(analysis, dict) else {}
    return {
        "analysis_degraded": analysis.get("degraded") if isinstance(analysis, dict) else None,
        "manual_review_recommended": analysis.get("manual_review_recommended") if isinstance(analysis, dict) else None,
        "finding_count": len(analysis.get("findings") or []) if isinstance(analysis, dict) else 0,
        "report_finding_count": len((report or {}).get("findings") or []) if isinstance(report, dict) else 0,
        "trace_llm_event_count": len(llm_events or []),
        "runtime_diagnostic_count": len(diagnostics or []),
        "segment_diagnostic_count": len(segment_diagnostics),
        "warning_count": len(warnings or []),
    }


def _git_sha() -> str | None:
    try:
        return (
            subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, text=True)
            .strip()
            or None
        )
    except Exception:
        return None


def _case_run_summary(conn: Any, run_id: str, *, backend_url: str, user_id: str) -> dict[str, Any]:
    row = _review_row(conn, run_id)
    events = _review_events(conn, run_id)
    trace = loads_json(row.get("trace_json"), {})
    retry_recovery = _trace_retry_recovery_map(trace if isinstance(trace, dict) else {})
    detail: dict[str, Any] = {}
    try:
        api_detail = _skill_run_detail(backend_url=backend_url, user_id=user_id, run_id=run_id)
        detail = {
            "success": True,
            "status": api_detail.get("status"),
            "analysis_result_present": bool(api_detail.get("analysis_result")),
            "events_count": len(api_detail.get("events") or []),
            "warnings_count": len(api_detail.get("warnings") or []),
        }
    except Exception as exc:
        detail = {"success": False, "error": str(exc)}
    llm_audit_breakdown = _llm_audit_breakdown(conn, run_id)
    summary = {
        "run_id": run_id,
        "case_id": row.get("case_id"),
        "status": row.get("status"),
        "final_outcome": row.get("final_outcome"),
        "duration_ms": row.get("duration_ms"),
        "error_text": row.get("error_text"),
        "analysis_result_present": bool(row.get("analysis_result_json")),
        "qc_run_id": row.get("qc_run_id"),
        "qc_run_status": row.get("qc_run_status"),
        "qc_run_error_text": row.get("qc_run_error_text"),
        "execution_path": row.get("execution_path"),
        "qc_manifest_model_name": row.get("qc_model_name"),
        "model_name": row.get("qc_model_name"),
        "model_name_source": "qc_run_manifest_env_fallback_not_actual_call_model",
        "actual_llm_model_names": _actual_llm_model_names(llm_audit_breakdown),
        "actual_llm_model_source": "llm_call_audit",
        "event_count": len(events),
        **_event_gap_summary(events),
        **_trace_counts(row),
        "llm_audit_breakdown": llm_audit_breakdown,
        "semantic_retry_rows": _semantic_retry_rows(conn, run_id, retry_recovery=retry_recovery),
        "api_detail": detail,
    }
    return summary


def _general_run_summary(conn: Any, run_id: str, *, backend_url: str, user_id: str) -> dict[str, Any]:
    row = _general_row(conn, run_id)
    events = _general_events(conn, run_id)
    detail: dict[str, Any]
    try:
        api_detail = _skill_run_detail(backend_url=backend_url, user_id=user_id, run_id=run_id)
        detail = {
            "success": True,
            "status": api_detail.get("status"),
            "analysis_result_present": bool(api_detail.get("analysis_result")),
            "events_count": len(api_detail.get("events") or []),
            "warnings_count": len(api_detail.get("warnings") or []),
        }
    except Exception as exc:
        detail = {"success": False, "error": str(exc)}
    return {
        "run_id": run_id,
        "skill_id": row.get("skill_id"),
        "skill_version_id": row.get("skill_version_id"),
        "status": row.get("status"),
        "duration_ms": row.get("duration_ms"),
        "error_text": row.get("error_text"),
        "output": row.get("output"),
        "event_count": len(events),
        **_event_gap_summary(events),
        "api_detail": detail,
    }


def _execute_runs(args: argparse.Namespace) -> dict[str, str]:
    run_ids: dict[str, str] = {}
    uploaded_file_ids: list[str] = []
    shared_uploaded_case_id = ""
    case_options: dict[str, Any] = {}
    if args.case_input_file:
        uploaded_file_ids = _http_upload_file(
            backend_url=args.backend_url,
            user_id=args.user_id,
            file_path=Path(args.case_input_file).expanduser().resolve(strict=False),
            upload_filename=args.upload_filename,
        )
        case_options = {
            "case_name": args.case_name,
            "patient_id_masked": args.patient_id_masked,
            "source_type": args.source_type,
        }
        print(f"uploaded case input file as file_id(s): {', '.join(uploaded_file_ids)}")

    if not args.skip_full_flow and not args.full_flow_run_id:
        run_ids["full_flow"] = _create_skill_run(
            backend_url=args.backend_url,
            user_id=args.user_id,
            skill_id=args.chart_qc_skill_id,
            case_id=None if uploaded_file_ids else args.case_id,
            input_files=uploaded_file_ids or None,
            case_options=case_options,
            debug_source="chart-qc-flow-validation-script/full-flow",
        )
        if uploaded_file_ids:
            shared_uploaded_case_id = _wait_for_run_case_id(run_ids["full_flow"])
    if not args.skip_cancel and not args.cancel_run_id:
        cancel_run_id = _create_skill_run(
            backend_url=args.backend_url,
            user_id=args.user_id,
            skill_id=args.chart_qc_skill_id,
            case_id=shared_uploaded_case_id or (None if uploaded_file_ids else args.case_id),
            input_files=(uploaded_file_ids if uploaded_file_ids and not shared_uploaded_case_id else None),
            case_options=case_options,
            debug_source="chart-qc-flow-validation-script/cancel",
        )
        run_ids["cancel"] = cancel_run_id
        if uploaded_file_ids and not shared_uploaded_case_id:
            shared_uploaded_case_id = _wait_for_run_case_id(cancel_run_id)
        time.sleep(max(1, args.cancel_after_seconds))
        _cancel_skill_run(backend_url=args.backend_url, user_id=args.user_id, run_id=cancel_run_id)
    if not args.skip_general and not args.general_run_id:
        run_ids["general"] = _create_skill_run(
            backend_url=args.backend_url,
            user_id=args.user_id,
            skill_id=args.general_skill_id,
            input_text=args.general_input,
            debug_source="chart-qc-flow-validation-script/general",
        )
    if not args.skip_medication and not args.medication_run_id:
        _assert_medication_skill_actionable(args.medication_skill_id)
        run_ids["medication"] = _create_skill_run(
            backend_url=args.backend_url,
            user_id=args.user_id,
            skill_id=args.medication_skill_id,
            case_id=shared_uploaded_case_id or (None if uploaded_file_ids else args.case_id),
            input_files=(uploaded_file_ids if uploaded_file_ids and not shared_uploaded_case_id else None),
            case_options=case_options,
            debug_source="chart-qc-flow-validation-script/medication",
        )
    return run_ids


def _wait_for_runs(args: argparse.Namespace, run_ids: dict[str, str]) -> None:
    for label, run_id in run_ids.items():
        timeout = args.full_flow_timeout_seconds if label == "full_flow" else args.timeout_seconds
        _poll_terminal(
            backend_url=args.backend_url,
            user_id=args.user_id,
            run_id=run_id,
            timeout_seconds=timeout,
            poll_interval_seconds=args.poll_interval_seconds,
        )


def build_snapshot(args: argparse.Namespace) -> dict[str, Any]:
    created: dict[str, str] = {}
    if args.execute:
        created = _execute_runs(args)
        _wait_for_runs(args, created)

    full_flow_run_id = args.full_flow_run_id or created.get("full_flow") or ""
    cancel_run_id = args.cancel_run_id or created.get("cancel") or ""
    general_run_id = args.general_run_id or created.get("general") or ""
    medication_run_id = args.medication_run_id or created.get("medication") or ""

    with get_conn() as conn:
        version = _chart_qc_version(conn, args.chart_qc_skill_id)
        chart_qc: dict[str, Any] = {
            "skill_id": args.chart_qc_skill_id,
            "case_id": args.case_id,
            **version,
        }
        if full_flow_run_id and not args.skip_full_flow:
            full_flow_summary = _case_run_summary(
                conn,
                full_flow_run_id,
                backend_url=args.backend_url,
                user_id=args.user_id,
            )
            chart_qc["full_flow_run"] = full_flow_summary
            if full_flow_summary.get("case_id"):
                chart_qc["case_id"] = full_flow_summary["case_id"]
        if cancel_run_id and not args.skip_cancel:
            chart_qc["cancel_flow_run"] = _case_run_summary(
                conn,
                cancel_run_id,
                backend_url=args.backend_url,
                user_id=args.user_id,
            )

        cross_skill: dict[str, Any] = {}
        if general_run_id and not args.skip_general:
            cross_skill["general_skill"] = {
                "skill_id": args.general_skill_id,
                **_general_run_summary(conn, general_run_id, backend_url=args.backend_url, user_id=args.user_id),
            }
        if medication_run_id and not args.skip_medication:
            cross_skill["medication_case_skill"] = {
                "skill_id": args.medication_skill_id,
                **_case_run_summary(conn, medication_run_id, backend_url=args.backend_url, user_id=args.user_id),
            }

    verdict = _verdict(chart_qc=chart_qc, cross_skill=cross_skill)
    return {
        "schema_version": "chart-qc-flow-validation-pack/v3",
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "scope": {
            "max_parallel_3_or_4_enabled": False,
            "execute_mode": bool(args.execute),
            "purpose": "Validate current max_parallel=2 Chart-QC flow, cancel flow, and cross-skill smoke.",
        },
        "environment": {
            "backend_url": args.backend_url,
            "auth_mode": f"AUTH_DEBUG_MODE with X-User-Id={args.user_id}",
            "llm_mock_mode": False,
            "git_sha_at_pack_build": _git_sha(),
            "git_sha_at_execute": args.git_sha_at_execute or (_git_sha() if args.execute else None),
            "case_input_source": (
                args.case_input_source
                or ("uploaded_file" if args.case_input_file else "existing_case_id")
            ),
            "case_upload_filename": (
                args.upload_filename
                if (args.case_input_file or args.case_input_source == "uploaded_file")
                else None
            ),
        },
        "operator_notes": _operator_notes(args.validation_note),
        "chart_qc": chart_qc,
        "cross_skill_smoke": cross_skill,
        "verdict": verdict,
    }


def _is_success(summary: dict[str, Any] | None) -> bool:
    return bool(summary) and str(summary.get("status") or "").lower() == "success"


def _is_cancelled(summary: dict[str, Any] | None) -> bool:
    return bool(summary) and str(summary.get("status") or "").lower() == "cancelled"


def _verdict(*, chart_qc: dict[str, Any], cross_skill: dict[str, Any]) -> dict[str, Any]:
    full_flow = chart_qc.get("full_flow_run") if isinstance(chart_qc.get("full_flow_run"), dict) else None
    cancel_flow = chart_qc.get("cancel_flow_run") if isinstance(chart_qc.get("cancel_flow_run"), dict) else None
    general = cross_skill.get("general_skill") if isinstance(cross_skill.get("general_skill"), dict) else None
    medication = (
        cross_skill.get("medication_case_skill")
        if isinstance(cross_skill.get("medication_case_skill"), dict)
        else None
    )
    failures: list[str] = []
    warnings: list[str] = []
    if full_flow and not _is_success(full_flow):
        failures.append("chart_qc_full_flow_not_success")
    if cancel_flow and not _is_cancelled(cancel_flow):
        failures.append("chart_qc_cancel_not_cancelled")
    if general and not _is_success(general):
        failures.append("general_skill_not_success")
    if medication and not _is_success(medication):
        failures.append("medication_case_skill_not_success")
    if full_flow and int(full_flow.get("segment_diagnostic_count") or 0) > 0:
        warnings.append("chart_qc_segment_diagnostics_present")
    if full_flow and int(full_flow.get("runtime_diagnostic_count") or 0) > 0:
        warnings.append("chart_qc_runtime_diagnostics_present")
    if full_flow and float(full_flow.get("max_event_gap_seconds") or 0) > LONG_EVENT_GAP_WARNING_SECONDS:
        warnings.append(LONG_EVENT_GAP_WARNING_CODE)
    status = "fail" if failures else ("pass_with_known_warning" if warnings else "pass")
    return {
        "flow_pack_status": status,
        "failures": failures,
        "warnings": warnings,
        "max_parallel_decision": "Keep max_parallel=2. Do not enable max_parallel=3 or 4.",
    }


def render_markdown(snapshot: dict[str, Any]) -> str:
    chart_qc = snapshot.get("chart_qc") or {}
    cross = snapshot.get("cross_skill_smoke") or {}
    environment = snapshot.get("environment") or {}
    full_flow = chart_qc.get("full_flow_run") or {}
    cancel = chart_qc.get("cancel_flow_run") or {}
    general = cross.get("general_skill") or {}
    medication = cross.get("medication_case_skill") or {}
    verdict = snapshot.get("verdict") or {}

    lines = [
        "# Chart-QC Flow Validation Pack",
        "",
        f"Generated at: `{snapshot.get('generated_at')}`",
        "",
        "## Scope",
        "",
        "This validation intentionally keeps `max_parallel=3/4` out of scope.",
        "",
        "## Chart-QC Version",
        "",
        f"- Skill id: `{chart_qc.get('skill_id')}`",
        f"- Published version: `{chart_qc.get('skill_version_id')}`",
        f"- Version label: `{chart_qc.get('version_label')}`",
        f"- Effective `reasoning_schema.max_parallel`: `{chart_qc.get('effective_max_parallel')}`",
        f"- Source case: `{full_flow.get('case_id') or chart_qc.get('case_id')}`",
        f"- Case input source: `{environment.get('case_input_source')}`",
        f"- Case upload filename: `{environment.get('case_upload_filename') or 'n/a'}`",
        f"- Git SHA at pack build: `{environment.get('git_sha_at_pack_build') or 'unknown'}`",
        f"- Git SHA at execute: `{environment.get('git_sha_at_execute') or 'n/a'}`",
        "",
    ]

    notes = snapshot.get("operator_notes") or []
    if notes:
        lines.extend(["## Operator Notes", ""])
        for note in notes:
            lines.append(f"- {note}")
        lines.append("")

    if full_flow:
        lines.extend(
            [
                "## 1. Chart-QC Full Flow",
                "",
                f"- Run id: `{full_flow.get('run_id')}`",
                f"- Case id: `{full_flow.get('case_id')}`",
                f"- Status: `{full_flow.get('status')}`",
                f"- Final outcome: `{full_flow.get('final_outcome')}`",
                f"- `qc_run.status`: `{full_flow.get('qc_run_status')}`",
                f"- Execution path: `{full_flow.get('execution_path')}`",
                f"- Actual LLM models (`llm_call_audit`): `{', '.join(full_flow.get('actual_llm_model_names') or []) or 'n/a'}`",
                f"- `qc_run.model_name` manifest fallback: `{full_flow.get('qc_manifest_model_name') or full_flow.get('model_name') or 'n/a'}`",
                f"- Duration: `{full_flow.get('duration_ms')} ms`",
                f"- Persisted events: `{full_flow.get('event_count')}`",
                f"- Max event gap: `{float(full_flow.get('max_event_gap_seconds') or 0):.3f}s`",
                f"- P95 event gap: `{float(full_flow.get('p95_event_gap_seconds') or 0):.3f}s`",
                f"- `runtime_diagnostics`: `{full_flow.get('runtime_diagnostic_count')}`",
                f"- Segment diagnostics: `{full_flow.get('segment_diagnostic_count')}`",
                f"- Trace `llm_events`: `{full_flow.get('trace_llm_event_count')}`",
                f"- Trace warnings: `{full_flow.get('warning_count')}`",
                "",
                "Top event gaps:",
                "",
                "| gap | from seq | from status | from label | to seq | to status | to label |",
                "| ---: | ---: | --- | --- | ---: | --- | --- |",
            ]
        )
        for gap in full_flow.get("top_event_gaps") or []:
            from_event = gap.get("from_event") if isinstance(gap.get("from_event"), dict) else {}
            to_event = gap.get("to_event") if isinstance(gap.get("to_event"), dict) else {}
            lines.append(
                f"| {float(gap.get('gap_seconds') or 0):.3f}s | "
                f"{from_event.get('seq')} | `{from_event.get('status')}` | `{from_event.get('label')}` | "
                f"{to_event.get('seq')} | `{to_event.get('status')}` | `{to_event.get('label')}` |"
            )
        lines.extend(
            [
                "",
                "LLM audit breakdown:",
                "",
                "| task | model | calls | avg elapsed | max elapsed | error rows |",
                "| --- | --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in full_flow.get("llm_audit_breakdown") or []:
            lines.append(
                f"| `{row.get('task_name')}` | `{row.get('model_name') or 'n/a'}` | {row.get('count')} | "
                f"{float(row.get('avg_elapsed_ms') or 0):.0f} ms | {row.get('max_elapsed_ms')} ms | "
                f"{row.get('error_rows')} |"
            )
        lines.append("")
        if full_flow.get("semantic_retry_rows"):
            lines.extend(
                [
                    "Semantic retry rows:",
                    "",
                    "| task | segment | retry_attempt | recovered | initial_error | retry_error | retry_reason | retry_index | status_code | provider error |",
                    "| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | --- |",
                ]
            )
            for row in full_flow.get("semantic_retry_rows") or []:
                lines.append(
                    f"| `{row.get('task_name')}` | `{row.get('segment_index') or row.get('retry_of_batch_id')}` | "
                    f"`{row.get('retry_attempt')}` | `{row.get('parse_retry_recovered')}` | "
                    f"`{row.get('initial_error_code')}` | `{row.get('retry_error_code')}` | "
                    f"`{row.get('retry_reason')}` | {row.get('retry_index')} | {row.get('status_code')} | "
                    f"{row.get('error_kind') or row.get('error_text') or 'none'} |"
                )
            lines.append("")

    if cancel:
        lines.extend(
            [
                "## 2. Chart-QC Cancel Flow",
                "",
                f"- Run id: `{cancel.get('run_id')}`",
                f"- Case id: `{cancel.get('case_id')}`",
                f"- Final `review_runs.status`: `{cancel.get('status')}`",
                f"- Final `qc_run.status`: `{cancel.get('qc_run_status')}`",
                f"- `qc_run.error_text`: `{cancel.get('qc_run_error_text')}`",
                f"- Execution path: `{cancel.get('execution_path')}`",
                f"- Persisted events: `{cancel.get('event_count')}`",
                "",
            ]
        )

    if general:
        lines.extend(
            [
                "## 3. General Skill Smoke",
                "",
                f"- Skill id: `{general.get('skill_id')}`",
                f"- Run id: `{general.get('run_id')}`",
                f"- Status: `{general.get('status')}`",
                f"- Duration: `{general.get('duration_ms')} ms`",
                f"- Output: `{general.get('output')}`",
                "",
            ]
        )

    if medication:
        lines.extend(
            [
                "## 4. Medication Case-Skill Smoke",
                "",
                f"- Skill id: `{medication.get('skill_id')}`",
                f"- Run id: `{medication.get('run_id')}`",
                f"- Case id: `{medication.get('case_id')}`",
                f"- Status: `{medication.get('status')}`",
                f"- Duration: `{medication.get('duration_ms')} ms`",
                f"- Persisted events: `{medication.get('event_count')}`",
                f"- `analysis_result` present: `{bool(medication.get('analysis_result_present'))}`",
                "",
            ]
        )

    lines.extend(
        [
            "## Verdict",
            "",
            f"Flow status: `{verdict.get('flow_pack_status')}`.",
            "",
            f"- Failures: `{', '.join(verdict.get('failures') or []) or 'none'}`",
            f"- Warnings: `{', '.join(verdict.get('warnings') or []) or 'none'}`",
            f"- Decision: `{verdict.get('max_parallel_decision')}`",
            "",
        ]
    )
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run or summarize the Chart-QC flow validation pack")
    parser.add_argument("--execute", action="store_true", help="Create and wait for validation runs")
    parser.add_argument("--backend-url", default=DEFAULT_BACKEND_URL)
    parser.add_argument("--user-id", default=DEFAULT_USER_ID)
    parser.add_argument("--chart-qc-skill-id", default=DEFAULT_CHART_QC_SKILL_ID)
    parser.add_argument("--case-id", default=DEFAULT_CASE_ID)
    parser.add_argument(
        "--case-input-file",
        default="",
        help=(
            "Upload this local PDF as a fresh case input for execute-mode case runs. "
            "The local path is not written to output artifacts."
        ),
    )
    parser.add_argument(
        "--upload-filename",
        default="chart-qc-validation.pdf",
        help="Sanitized filename sent to /api/v1/files when --case-input-file is used",
    )
    parser.add_argument(
        "--case-input-source",
        default="",
        choices=["", "existing_case_id", "uploaded_file", "external_case"],
        help="Override the recorded case input source for read-only packs built from existing run ids.",
    )
    parser.add_argument("--case-name", default="Chart-QC flow validation case")
    parser.add_argument("--patient-id-masked", default="FLOW-VALIDATION")
    parser.add_argument("--source-type", default="inpatient", choices=["inpatient", "outpatient", "other"])
    parser.add_argument("--general-skill-id", default=DEFAULT_GENERAL_SKILL_ID)
    parser.add_argument("--general-input", default=DEFAULT_GENERAL_INPUT)
    parser.add_argument("--medication-skill-id", default=DEFAULT_MEDICATION_SKILL_ID)
    parser.add_argument("--full-flow-run-id", default="")
    parser.add_argument("--cancel-run-id", default="")
    parser.add_argument("--general-run-id", default="")
    parser.add_argument("--medication-run-id", default="")
    parser.add_argument(
        "--git-sha-at-execute",
        default="",
        help="Record the git SHA used when the summarized runs were originally executed.",
    )
    parser.add_argument("--skip-full-flow", action="store_true")
    parser.add_argument("--skip-cancel", action="store_true")
    parser.add_argument("--skip-general", action="store_true")
    parser.add_argument("--skip-medication", action="store_true")
    parser.add_argument("--cancel-after-seconds", type=int, default=15)
    parser.add_argument("--poll-interval-seconds", type=int, default=10)
    parser.add_argument("--timeout-seconds", type=int, default=600)
    parser.add_argument("--full-flow-timeout-seconds", type=int, default=1800)
    parser.add_argument("--json-output", default=str(_default_json_output()))
    parser.add_argument("--markdown-output", default=str(_default_markdown_output()))
    parser.add_argument(
        "--validation-note",
        action="append",
        default=[],
        help="Add an operator note to the generated markdown/json validation pack.",
    )
    parser.add_argument("--stdout", action="store_true", help="Also print markdown to stdout")
    args = parser.parse_args(argv)
    if args.case_input_file and not args.execute:
        parser.error("--case-input-file is only supported with --execute")
    if not args.execute and not any(
        [
            args.full_flow_run_id,
            args.cancel_run_id,
            args.general_run_id,
            args.medication_run_id,
        ]
    ):
        parser.error("read-only mode requires at least one --*-run-id, or pass --execute")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        snapshot = build_snapshot(args)
        json_output = Path(args.json_output).expanduser().resolve(strict=False)
        markdown_output = Path(args.markdown_output).expanduser().resolve(strict=False)
        json_output.parent.mkdir(parents=True, exist_ok=True)
        markdown_output.parent.mkdir(parents=True, exist_ok=True)
        json_output.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2, default=_json_default),
            encoding="utf-8",
        )
        markdown = render_markdown(snapshot)
        markdown_output.write_text(markdown, encoding="utf-8")
        if args.stdout:
            print(markdown)
        print(f"Wrote {json_output}")
        print(f"Wrote {markdown_output}")
        return 0 if snapshot.get("verdict", {}).get("flow_pack_status") != "fail" else 1
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
