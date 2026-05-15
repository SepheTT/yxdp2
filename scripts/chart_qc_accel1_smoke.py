#!/usr/bin/env python3
"""Run a controlled chart-QC Accel-1 provider smoke.

This runner does not create review_runs or mutate published skill versions.
It reconstructs the run_reasoning_units input from:

- the latest published chart-QC skill version
- a source review run's cached document sections
- the source review run's clinical facts, when available

It then runs a small serial/parallel comparison through the real LLM provider.
"""
from __future__ import annotations

import argparse
import copy
import json
import statistics
import time
import uuid
from pathlib import Path
from typing import Any

from app.core.database import fetch_all, fetch_one, get_conn, loads_json
from app.graph.nodes.run_reasoning_units import run_reasoning_units


DEFAULT_SKILL_ID = "6be6d766-3256-4128-9749-39808aaddf08"
DEFAULT_SOURCE_RUN_ID = "8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c"
DEFAULT_BASELINE_JSON = "tasks/chart-qc-v2-stabilization-baseline-2026-05-14.json"
DEFAULT_OUTPUT = "tasks/chart-qc-accel1-smoke-2026-05-15.json"
REVIEW_TYPE = "chart_qc_case_review"


def _load_json_file(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def _top_unit_ids(path: str, limit: int) -> list[str]:
    data = _load_json_file(path)
    units = ((data.get("accel0_unit_profile") or {}).get("top_units") or [])
    ids: list[str] = []
    for unit in units:
        unit_id = str(unit.get("unit_id") or "").strip()
        if unit_id:
            ids.append(unit_id)
        if len(ids) >= limit:
            break
    return ids


def _latest_published_version(conn: Any, skill_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT skill_version_id, version_label, reasoning_schema_json,
               section_schema_json, facts_contract_json, authoring_meta_json
        FROM skill_versions
        WHERE skill_id = %s AND is_published = 1
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (skill_id,),
    )
    if not row:
        raise RuntimeError(f"published skill version not found for skill_id={skill_id}")
    return row


def _source_run(conn: Any, run_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT run_id, case_id, case_snapshot_version, status, analysis_result_json
        FROM review_runs
        WHERE run_id = %s
        """,
        (run_id,),
    )
    if not row:
        raise RuntimeError(f"source review_run not found: {run_id}")
    return row


def _document_sections(conn: Any, *, case_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT sections_json, section_schema_hash, source_run_id, updated_at
        FROM case_document_sections
        WHERE case_id = %s AND section_status = 'ready'
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (case_id,),
    )
    if not row:
        raise RuntimeError(f"ready case_document_sections cache not found for case_id={case_id}")
    sections = loads_json(row.get("sections_json"), {})
    if not isinstance(sections, dict) or not sections.get("section_files"):
        raise RuntimeError(f"case_document_sections cache has no section_files for case_id={case_id}")
    return {
        "sections": sections,
        "section_schema_hash": row.get("section_schema_hash"),
        "source_run_id": row.get("source_run_id"),
        "updated_at": row.get("updated_at"),
    }


def _subset_reasoning_schema(schema: dict[str, Any], unit_ids: list[str], max_parallel: int) -> dict[str, Any]:
    selected = set(unit_ids)
    units = [
        copy.deepcopy(unit)
        for unit in (schema.get("reasoning_units") or [])
        if str(unit.get("unit_id") or "") in selected
    ]
    missing = [unit_id for unit_id in unit_ids if not any(str(unit.get("unit_id") or "") == unit_id for unit in units)]
    if missing:
        raise RuntimeError(f"selected unit_ids missing from reasoning_schema: {missing}")
    out = copy.deepcopy(schema)
    out["reasoning_units"] = units
    out["total_units"] = len(units)
    out["total_items"] = sum(len(unit.get("checkpoints") or []) for unit in units)
    if max_parallel > 1:
        out["max_parallel"] = max_parallel
    else:
        out.pop("max_parallel", None)
    return out


def _build_state(
    *,
    mode: str,
    repeat_idx: int,
    source_run: dict[str, Any],
    version: dict[str, Any],
    sections: dict[str, Any],
    reasoning_schema: dict[str, Any],
) -> dict[str, Any]:
    analysis = loads_json(source_run.get("analysis_result_json"), {})
    section_schema = loads_json(version.get("section_schema_json"), {})
    facts_contract = loads_json(version.get("facts_contract_json"), {})
    authoring_meta = loads_json(version.get("authoring_meta_json"), {})
    smoke_run_id = f"accel1-smoke-{mode}-{repeat_idx}-{uuid.uuid4().hex[:8]}"
    return {
        "run_id": smoke_run_id,
        "case_id": source_run.get("case_id"),
        "case_version": int(source_run.get("case_snapshot_version") or 1),
        "current_capability_type": "chart_qc",
        "runtime_options": {
            "accel1_smoke": True,
            "source_run_id": source_run.get("run_id"),
            "mode": mode,
            "repeat_idx": repeat_idx,
        },
        "review_types": [REVIEW_TYPE],
        "skill_meta_bundle": {
            REVIEW_TYPE: {
                "reasoning_mode": "platform_prompt",
                "reasoning_schema": reasoning_schema,
                "clinical_intent": str(authoring_meta.get("clinical_intent") or "山东病历质控"),
                "logic_notes": str(authoring_meta.get("logic_notes") or ""),
            }
        },
        "skill_authoring_bundle": {
            REVIEW_TYPE: {
                "section_schema": section_schema,
                "facts_contract": facts_contract,
            }
        },
        "document_sections_bundle": {REVIEW_TYPE: sections},
        "patient_facts": {},
        "clinical_decision_facts": (analysis.get("clinical_facts") if isinstance(analysis, dict) else {}) or {},
        "llm_events": [],
        "warnings": [],
        "errors": [],
        "flags": {},
    }


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    idx = (len(ordered) - 1) * pct
    lower = int(idx)
    upper = min(lower + 1, len(ordered) - 1)
    weight = idx - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _summarize_attempt(state: dict[str, Any], elapsed_s: float, *, mode: str, max_parallel: int, repeat_idx: int) -> dict[str, Any]:
    events = state.get("llm_events") or []
    latencies = [
        float(event.get("latency_ms") or 0)
        for event in events
        if isinstance(event, dict) and event.get("latency_ms") is not None
    ]
    llm_error_events = [
        event
        for event in events
        if isinstance(event, dict)
        and str(event.get("error_code") or "").strip()
    ]
    transport_error_events = [
        event
        for event in llm_error_events
        if str(event.get("error_code") or "").startswith("llm_provider_")
        or str(event.get("error_code") or "") in {"llm_call_failed", "llm_call_timeout"}
    ]
    parse_failures = [
        event
        for event in events
        if isinstance(event, dict) and event.get("parse_ok") is False
    ]
    unrecovered_parse_failures = [
        event
        for event in parse_failures
        if not event.get("parse_retry_recovered")
        and not event.get("parse_retry_superseded")
    ]
    parse_retry_recovered = [
        event
        for event in parse_failures
        if event.get("parse_retry_recovered")
    ]
    findings = state.get("findings") or []
    outcomes = state.get("unit_outcomes") or []
    return {
        "mode": mode,
        "repeat_idx": repeat_idx,
        "max_parallel": max_parallel,
        "smoke_run_id": state.get("run_id"),
        "elapsed_s": round(elapsed_s, 3),
        "llm_call_count": len(events),
        "llm_error_event_count": len(llm_error_events),
        "transport_error_count": len(transport_error_events),
        "parse_failure_count": len(parse_failures),
        "unrecovered_parse_failure_count": len(unrecovered_parse_failures),
        "parse_retry_recovered_count": len(parse_retry_recovered),
        "finding_count": len(findings),
        "unit_outcome_count": len(outcomes),
        "latency_ms": {
            "p50": _percentile(latencies, 0.5),
            "p95": _percentile(latencies, 0.95),
            "max": max(latencies) if latencies else None,
            "sum": sum(latencies) if latencies else 0,
        },
        "error_codes": sorted({str(event.get("error_code")) for event in llm_error_events if isinstance(event, dict)}),
        "warning_count": len(state.get("warnings") or []),
        "runtime_diagnostic_count": len(state.get("runtime_diagnostics") or []),
    }


def _run_attempt(
    *,
    mode: str,
    repeat_idx: int,
    max_parallel: int,
    source_run: dict[str, Any],
    version: dict[str, Any],
    sections: dict[str, Any],
    reasoning_schema: dict[str, Any],
) -> dict[str, Any]:
    state = _build_state(
        mode=mode,
        repeat_idx=repeat_idx,
        source_run=source_run,
        version=version,
        sections=sections,
        reasoning_schema=reasoning_schema,
    )
    t0 = time.monotonic()
    try:
        run_reasoning_units(state)
    except Exception as exc:
        elapsed_s = time.monotonic() - t0
        summary = _summarize_attempt(state, elapsed_s, mode=mode, max_parallel=max_parallel, repeat_idx=repeat_idx)
        summary["fatal_error"] = f"{type(exc).__name__}: {str(exc)[:500]}"
        return summary
    elapsed_s = time.monotonic() - t0
    return _summarize_attempt(state, elapsed_s, mode=mode, max_parallel=max_parallel, repeat_idx=repeat_idx)


def _aggregate(attempts: list[dict[str, Any]]) -> dict[str, Any]:
    by_mode: dict[str, list[dict[str, Any]]] = {}
    for attempt in attempts:
        by_mode.setdefault(str(attempt.get("mode")), []).append(attempt)
    out: dict[str, Any] = {}
    for mode, rows in by_mode.items():
        elapsed = [float(row.get("elapsed_s") or 0) for row in rows]
        calls = [int(row.get("llm_call_count") or 0) for row in rows]
        out[mode] = {
            "attempt_count": len(rows),
            "elapsed_s_p50": statistics.median(elapsed) if elapsed else None,
            "elapsed_s_min": min(elapsed) if elapsed else None,
            "elapsed_s_max": max(elapsed) if elapsed else None,
            "llm_call_count_total": sum(calls),
            "llm_error_event_count_total": sum(int(row.get("llm_error_event_count") or 0) for row in rows),
            "transport_error_count_total": sum(int(row.get("transport_error_count") or 0) for row in rows),
            "parse_failure_count_total": sum(int(row.get("parse_failure_count") or 0) for row in rows),
            "unrecovered_parse_failure_count_total": sum(
                int(row.get("unrecovered_parse_failure_count") or 0) for row in rows
            ),
            "parse_retry_recovered_count_total": sum(
                int(row.get("parse_retry_recovered_count") or 0) for row in rows
            ),
            "fatal_error_count": sum(1 for row in rows if row.get("fatal_error")),
        }
    if "serial" in out and "parallel2" in out:
        serial_p50 = out["serial"].get("elapsed_s_p50")
        parallel_p50 = out["parallel2"].get("elapsed_s_p50")
        if serial_p50 and parallel_p50:
            out["parallel2_vs_serial"] = {
                "elapsed_s_delta": round(float(serial_p50) - float(parallel_p50), 3),
                "improvement_pct": round((float(serial_p50) - float(parallel_p50)) / float(serial_p50) * 100, 2),
            }
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skill-id", default=DEFAULT_SKILL_ID)
    parser.add_argument("--source-run-id", default=DEFAULT_SOURCE_RUN_ID)
    parser.add_argument("--baseline-json", default=DEFAULT_BASELINE_JSON)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--unit-id", action="append", help="Explicit reasoning unit_id to run; may be repeated")
    parser.add_argument("--unit-limit", type=int, default=10)
    parser.add_argument("--serial-repeats", type=int, default=2)
    parser.add_argument("--parallel-repeats", type=int, default=1)
    parser.add_argument("--parallel", type=int, default=2)
    args = parser.parse_args()

    selected_unit_ids = [str(unit_id).strip() for unit_id in args.unit_id or [] if str(unit_id).strip()]
    if not selected_unit_ids:
        selected_unit_ids = _top_unit_ids(args.baseline_json, args.unit_limit)
    if not selected_unit_ids:
        raise RuntimeError("no selected unit ids from baseline")

    with get_conn() as conn:
        version = _latest_published_version(conn, args.skill_id)
        source_run = _source_run(conn, args.source_run_id)
        section_cache = _document_sections(conn, case_id=str(source_run.get("case_id")))

    base_reasoning_schema = loads_json(version.get("reasoning_schema_json"), {})
    sections = section_cache["sections"]
    attempts: list[dict[str, Any]] = []

    for idx in range(args.serial_repeats):
        schema = _subset_reasoning_schema(base_reasoning_schema, selected_unit_ids, max_parallel=1)
        attempts.append(
            _run_attempt(
                mode="serial",
                repeat_idx=idx + 1,
                max_parallel=1,
                source_run=source_run,
                version=version,
                sections=sections,
                reasoning_schema=schema,
            )
        )
        print(json.dumps(attempts[-1], ensure_ascii=False), flush=True)

    for idx in range(args.parallel_repeats):
        schema = _subset_reasoning_schema(base_reasoning_schema, selected_unit_ids, max_parallel=args.parallel)
        attempts.append(
            _run_attempt(
                mode=f"parallel{args.parallel}",
                repeat_idx=idx + 1,
                max_parallel=args.parallel,
                source_run=source_run,
                version=version,
                sections=sections,
                reasoning_schema=schema,
            )
        )
        print(json.dumps(attempts[-1], ensure_ascii=False), flush=True)

    report = {
        "schema_version": "chart-qc-accel1-smoke/v1",
        "generated_at_unix": time.time(),
        "source_run_id": args.source_run_id,
        "skill_id": args.skill_id,
        "skill_version_id": version.get("skill_version_id"),
        "version_label": version.get("version_label"),
        "selected_unit_ids": selected_unit_ids,
        "section_cache": {
            "section_schema_hash": section_cache.get("section_schema_hash"),
            "source_run_id": section_cache.get("source_run_id"),
            "section_file_count": len((sections or {}).get("section_files") or []),
        },
        "attempts": attempts,
        "aggregate": _aggregate(attempts),
        "notes": [
            "This is a smoke measurement, not full Accel-1 acceptance.",
            "Finding drift is logged by count only; clinical gold-set review is not included.",
            "The run uses real provider behavior when LLM_MOCK_MODE=false.",
        ],
    }
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
