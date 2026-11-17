from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Iterable

from app.core.database import fetch_all
from app.services.default_agent_constants import (
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
    DEFAULT_AGENT_VERSION_ID,
    DEFAULT_AGENT_VERSION_V1_ID,
)


AUDIT_SCHEMA_VERSION = "execution_budget_baseline_v1"
REQUIRED_SHADOW_FAMILIES = (
    "default_agent",
    "ordinary_tool_runtime",
    "artifact_heavy",
    "clinical_contract",
)
REQUIRED_SHADOW_FAMILY_MIN_WORK_SAMPLES = {
    "default_agent": 0,
    "ordinary_tool_runtime": 1,
    "artifact_heavy": 1,
    "clinical_contract": 1,
}
MANAGED_BOOTSTRAP_WRITE_PATHS = ()

_INTERNAL_TOOL_NAMES = {
    "artifact_file_validation",
    "cancel_check",
    "document_report_autofill",
    "document_runtime_prewarm",
    "evidence_token_contract_finalize",
    "protocol_error",
    "tool_call_batch_truncated",
    "yibao_finalize_schema_check",
}


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _json_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    return parsed if isinstance(parsed, list) else []


def percentile_summary(values: Iterable[int]) -> dict[str, int | None]:
    ordered = sorted(int(value) for value in values)
    if not ordered:
        return {"count": 0, "min": None, "p50": None, "p75": None, "p90": None, "p95": None, "p99": None, "max": None}

    def nearest_rank(percent: int) -> int:
        index = max(0, math.ceil((percent / 100) * len(ordered)) - 1)
        return ordered[index]

    return {
        "count": len(ordered),
        "min": ordered[0],
        "p50": nearest_rank(50),
        "p75": nearest_rank(75),
        "p90": nearest_rank(90),
        "p95": nearest_rank(95),
        "p99": nearest_rank(99),
        "max": ordered[-1],
    }


def classify_historical_trace_step(step: Any) -> str:
    if not isinstance(step, dict):
        return "unknown"
    tool = str(step.get("tool") or "").strip()
    if not tool:
        return "unknown"
    if tool.startswith("task_"):
        return "task"
    if tool == "list_skills":
        return "discovery"
    if tool == "run_skill":
        return "child_skill"
    lower = tool.lower()
    if (
        tool in _INTERNAL_TOOL_NAMES
        or lower.endswith("(auto)")
        or "finalize" in lower
        or "autofill" in lower
        or "autobootstrap" in lower
        or lower.startswith("document_runtime_prewarm")
    ):
        return "internal"
    if "args" in step and ("result_preview" in step or "duration_ms" in step):
        return "work"
    return "unknown"


def reconstruct_historical_usage(trace: dict[str, Any]) -> dict[str, Any]:
    steps = trace.get("steps") if isinstance(trace.get("steps"), list) else []
    counts = Counter(classify_historical_trace_step(step) for step in steps)
    frame_total = sum(counts[name] for name in ("work", "task", "discovery", "child_skill"))
    return {
        "source": "historical_trace_reconstruction",
        "classification_quality": "best_effort",
        "frame_total_tool_calls": frame_total,
        "work_tool_calls": counts["work"],
        "task_ops": counts["task"],
        "discovery_ops": counts["discovery"],
        "child_skill_calls": counts["child_skill"],
        "runtime_internal_ops_observed": counts["internal"],
        "unknown_trace_steps": counts["unknown"],
        "trace_steps_total": len(steps),
        "llm_rounds": None,
    }


def extract_run_usage(trace: dict[str, Any]) -> dict[str, Any]:
    shadow = trace.get("execution_budget_shadow")
    if isinstance(shadow, dict) and isinstance(shadow.get("usage"), dict):
        usage = dict(shadow["usage"])
        usage.update(
            {
                "source": "runtime_shadow_exact",
                "classification_quality": str(
                    (shadow.get("classification") or {}).get("quality") or "exact"
                ),
                "unknown_trace_steps": int(usage.get("unknown_tool_calls") or 0),
            }
        )
        return usage
    return reconstruct_historical_usage(trace)


def classify_version_source(row: dict[str, Any]) -> dict[str, str]:
    skill_id = str(row.get("skill_id") or "")
    version_id = str(row.get("skill_version_id") or "")
    runtime_adapter = str(row.get("runtime_adapter") or "")
    source_ref = str(row.get("source_ref") or "")
    source_type = str(row.get("source_type") or "")
    authoring_source = str(row.get("authoring_source") or "")
    package_id = str(row.get("package_id") or "")
    origin_listing_id = str(row.get("origin_listing_id") or "")
    owner_user_id = str(row.get("owner_user_id") or "")

    if (
        skill_id == DEFAULT_AGENT_SKILL_ID
        and version_id in {DEFAULT_AGENT_VERSION_ID, DEFAULT_AGENT_VERSION_V1_ID}
        and runtime_adapter == DEFAULT_AGENT_RUNTIME_ADAPTER
    ):
        return {
            "source_class": "platform_default_agent",
            "confidence": "high",
            "reason": (
                "fixed current default-agent skill/version/runtime-adapter ids"
                if version_id == DEFAULT_AGENT_VERSION_ID
                else "fixed historical default-agent v1 skill/version/runtime-adapter ids"
            ),
            "lifecycle": "current" if version_id == DEFAULT_AGENT_VERSION_ID else "history",
        }

    external_markers = " ".join((source_type, authoring_source, source_ref)).lower()
    if origin_listing_id or any(token in external_markers for token in ("github", "external_import", "market")):
        return {
            "source_class": "external_import",
            "confidence": "high" if origin_listing_id else "medium",
            "reason": "origin listing or external-import source marker",
        }

    seed_markers = " ".join((source_type, authoring_source, source_ref, package_id)).lower()
    if any(token in seed_markers for token in ("repo_seed", "platform_seed", "seed_skill", "skill-template")):
        return {
            "source_class": "repo_managed_seed",
            "confidence": "high",
            "reason": "repo/platform seed marker",
        }
    if "seed" in seed_markers:
        return {
            "source_class": "repo_managed_seed",
            "confidence": "medium",
            "reason": "generic seed marker; manifest digest requires A0 review",
        }

    if owner_user_id and owner_user_id != "system":
        return {
            "source_class": "user_owned",
            "confidence": "high",
            "reason": "non-system owner and no managed/import marker",
        }

    return {
        "source_class": "unknown_intent",
        "confidence": "low",
        "reason": "insufficient or conflicting source markers",
    }


def classify_shadow_skill_family(row: dict[str, Any]) -> str:
    skill_id = str(row.get("skill_id") or "")
    if skill_id == DEFAULT_AGENT_SKILL_ID:
        return "default_agent"
    name = str(row.get("skill_name") or "").lower()
    if any(token in name for token in ("ppt", "slide", "xlsx", "spreadsheet", "table", "表格")):
        return "artifact_heavy"
    if any(token in name for token in ("ppi", "病历", "质控", "医保", "medication", "处方", "药")):
        return "clinical_contract"
    return "ordinary_tool_runtime"


def evaluate_shadow_family_readiness(
    exact_successful_usage: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    rows = list(exact_successful_usage)
    family_counts = Counter(str(row.get("shadow_family") or "unknown") for row in rows)
    work_sample_counts = Counter(
        str(row.get("shadow_family") or "unknown")
        for row in rows
        if int(row.get("work_tool_calls") or 0) > 0
    )
    work_call_counts: Counter[str] = Counter()
    for row in rows:
        work_call_counts[str(row.get("shadow_family") or "unknown")] += int(
            row.get("work_tool_calls") or 0
        )

    missing = []
    for family in REQUIRED_SHADOW_FAMILIES:
        if family_counts.get(family, 0) == 0:
            missing.append(family)
            continue
        if work_sample_counts.get(family, 0) < REQUIRED_SHADOW_FAMILY_MIN_WORK_SAMPLES[family]:
            missing.append(family)

    return {
        "ready": not missing,
        "required_families": list(REQUIRED_SHADOW_FAMILIES),
        "minimum_work_samples": dict(REQUIRED_SHADOW_FAMILY_MIN_WORK_SAMPLES),
        "exact_success_shadow_family_counts": {
            family: family_counts.get(family, 0) for family in REQUIRED_SHADOW_FAMILIES
        },
        "exact_success_shadow_family_work_sample_counts": {
            family: work_sample_counts.get(family, 0) for family in REQUIRED_SHADOW_FAMILIES
        },
        "exact_success_shadow_family_work_call_counts": {
            family: work_call_counts.get(family, 0) for family in REQUIRED_SHADOW_FAMILIES
        },
        "missing_families": missing,
        "reason": "required_shadow_workloads_present" if not missing else "missing_required_shadow_workloads",
    }


def _policy_max_steps(value: Any) -> int | None:
    policy = _json_object(value)
    raw = policy.get("max_steps")
    if isinstance(raw, bool):
        return None
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _distribution(rows: list[dict[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    counts: Counter[tuple[Any, ...]] = Counter(tuple(row.get(key) for key in keys) for row in rows)
    return [
        {**{key: group[index] for index, key in enumerate(keys)}, "count": count}
        for group, count in sorted(counts.items(), key=lambda item: tuple(str(value) for value in item[0]))
    ]


def _usage_distributions(run_usage: list[dict[str, Any]]) -> dict[str, Any]:
    metric_names = (
        "frame_total_tool_calls",
        "work_tool_calls",
        "task_ops",
        "discovery_ops",
        "child_skill_calls",
        "runtime_internal_ops_observed",
        "unknown_trace_steps",
        "llm_rounds",
    )
    result = {}
    for metric in metric_names:
        result[metric] = percentile_summary(
            row[metric] for row in run_usage if isinstance(row.get(metric), int)
        )
    return result


def additional_limit_rows(conn, *, since):
    """Existing terminal owners only; fetch safe projections, never chat prose.

    A report generation is independent of its parent execution. Match its
    request+snapshot exactly, so an old failed report cannot taint a new one.
    """
    from app.services.runtime_limit_visibility import safe_build_visibility as build_visibility
    chat = fetch_all(conn, """SELECT COALESCE(t.runtime_run_id,t.dispatch_context_json->>'runtime_run_id',t.turn_id) AS run_id,
        CASE WHEN t.dispatch_context_json ? 'source_qa' THEN 'source_qa' ELSE 'ordinary_chat' END AS runtime_mode,
        COALESCE(m.result->>'status',CASE WHEN t.error_code IS NOT NULL THEN 'failed' ELSE 'success' END) AS status,
        COALESCE(m.result->'runtime_limits',t.dispatch_context_json#>'{source_qa_execution,runtime_limits}') AS visibility,
        t.dispatch_context_json->'runtime_limit_hits' AS limit_hits
        FROM chat_agent_turns t LEFT JOIN LATERAL (
            SELECT COALESCE(NULLIF(cm.tool_result_json,''),'{}')::jsonb AS result FROM chat_messages cm
            WHERE cm.session_id=t.chat_session_id AND cm.runtime_ref_id='run:' ||
                COALESCE(t.runtime_run_id,t.dispatch_context_json->>'runtime_run_id') || ':terminal'
            ORDER BY cm.created_at DESC LIMIT 1
        ) m ON true WHERE t.state='terminal' AND t.terminal_at>=%s""", (since,))
    reports = fetch_all(conn, """SELECT b.parent_run_id,b.started_at,b.status,
        e.payload_json::jsonb->'runtime_limits' AS visibility
        FROM batch_reports b LEFT JOIN LATERAL (
            SELECT payload_json FROM general_run_events e WHERE e.run_id=b.parent_run_id
                AND e.event_type='batch_report_limits'
                AND e.payload_json::jsonb->>'report_started_at'=b.started_at
                AND (e.payload_json::jsonb->>'snapshot_hash') IS NOT DISTINCT FROM b.snapshot_hash
            ORDER BY seq DESC LIMIT 1
        ) e ON true WHERE b.status IN ('done','failed') AND b.started_at>=%s""", (since.isoformat(),))
    rows=[]
    for record in chat:
        visibility=_json_object(record.get('visibility'))
        if not visibility:
            visibility=build_visibility(status=record['status'],trace=dict(limit_hits=record.get('limit_hits') or []))
        rows.append(dict(run_id=record['run_id'],runtime_mode=record['runtime_mode'],status=record['status'],
            trace_json=dict(runtime_limits=visibility),result_completion=visibility.get('result_completion')))
    for record in reports:
        identity='report:'+record['parent_run_id']+':'+str(record['started_at'])
        visibility=_json_object(record.get('visibility'))
        status='success' if record['status']=='done' else 'failed'
        c=(visibility.get('result_completion') or {}).copy()
        if visibility.get('organization_completion')=='incomplete' or status=='failed':
            from app.services.runtime_limit_visibility import safe_derive as derive
            c=derive({},status='failed',error_target=record)
        rows.append(dict(run_id=identity,stats_owner=identity,parent_run_id=record['parent_run_id'],
            runtime_mode='batch_report',status=status,trace_json=dict(runtime_limits=visibility),result_completion=c or None))
    return rows


def normalized_limit_statistics(rows):
    from app.services.runtime_limit_visibility import safe_projection
    result = safe_projection(_normalized_limit_statistics, rows, fallback={},
        error_code='runtime_limits_statistics_failed')
    # A partial traversal cannot establish exact run counts (including zero).
    return ({'runtime_limits_error': result['runtime_limits_error']}
        if result.get('runtime_limits_error') else result)


def _normalized_limit_statistics(rows):
    """Distinct run counts, never sums of reasons or parent+child counts."""
    from app.services.runtime_limit_visibility import safe_build_visibility as build_visibility
    from app.services.check_result_completion import saved_trace
    from app.services.runtime_limit_visibility import safe_for_saved_run as for_saved_run
    groups, hit_runs, incomplete, roots = {}, set(), set(), set()
    diagnostic = {}
    parents = {r['run_id']: r.get('parent_run_id') for r in rows}
    for row in rows:
        run_id = row['run_id']
        root, seen = run_id, set()
        while parents.get(root) and root not in seen:
            seen.add(root)
            root = parents[root]
        report = _json_object(row.get('output_object_json'))
        version = _json_object(row.get('skill_version_snapshot_json'))
        c = row.get('result_completion') if isinstance(row.get('result_completion'), dict) else None
        c = c or for_saved_run(row, error_target=diagnostic)
        visibility = build_visibility(report=report, status=row.get('status'), trace=saved_trace(row),
            frozen=version.get('_runtime_limits'), completion=c, run_id=run_id, error_target=diagnostic)
        if visibility.get('runtime_limits_error'):
            diagnostic['runtime_limits_error'] = visibility['runtime_limits_error']
        if (visibility.get('result_completion') or c or {}).get('state') == 'incomplete':
            incomplete.add(run_id)
        for entry in visibility.get('hits') or []:
            owner = row.get('stats_owner') or (entry.get('owner') or {}).get('run_id') or run_id
            key = (row.get('runtime_mode') or 'unknown', entry.get('phase') or 'unknown', entry['code'], entry['effect'])
            group = groups.setdefault(key, dict(runs=set(), incomplete=set(), failed=set(), roots=set()))
            group['runs'].add(owner)
            if entry['effect'] == 'incomplete':
                group['incomplete'].add(owner)
            if row.get('status') == 'failed':
                group['failed'].add(owner)
            group['roots'].add(root)
            hit_runs.add(owner)
            roots.add(root)
    return dict(**diagnostic, hit_run_count=len(hit_runs), incomplete_run_count=len(incomplete), root_task_hit_count=len(roots),
        groups=[dict(path=k[0], phase=k[1], code=k[2], effect=k[3], run_count=len(g['runs']),
            incomplete_count=len(g['incomplete']), failed_count=len(g['failed']), root_task_count=len(g['roots']))
            for k, g in sorted(groups.items())])


def build_runtime_execution_budget_baseline(conn: Any) -> dict[str, Any]:
    run_rows = fetch_all(
        conn,
        """
        SELECT gr.run_id, gr.skill_id, s.skill_name, gr.skill_version_id,
               gr.runtime_mode, gr.execution_protocol, gr.status, gr.error_text,
               gr.agent_trace_json, gr.trace_json, gr.output_object_json, gr.options_json,
               gr.skill_version_snapshot_json, gr.parent_run_id, gr.created_at, gr.cancel_requested_at
        FROM general_runs gr
        LEFT JOIN skills s ON s.skill_id = gr.skill_id
        ORDER BY gr.created_at ASC
        """,
    )
    version_rows = fetch_all(
        conn,
        """
        SELECT sv.skill_version_id, sv.skill_id, s.skill_name, sv.runtime_mode,
               sv.execution_protocol, sv.agent_policy_json, sv.runtime_adapter,
               sv.source_ref, sv.source_type, sv.authoring_source, sv.package_id,
               sv.origin_listing_id, sv.bundle_root_path, sv.compatibility_status,
               sv.is_published, s.owner_user_id, s.visibility_scope
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.is_published = 1
          AND (sv.agent_policy_json IS NOT NULL OR sv.runtime_mode = 'deep_agent')
        ORDER BY s.skill_name, sv.skill_version_id
        """,
    )

    status_counts = Counter(str(row.get("status") or "unknown") for row in run_rows)
    max_step_failures = [
        row for row in run_rows
        if row.get("status") == "failed" and "exceeded max_steps" in str(row.get("error_text") or "")
    ]
    recent_cutoff = datetime.now(timezone.utc).timestamp() - (30 * 24 * 60 * 60)

    def is_recent(row: dict[str, Any]) -> bool:
        try:
            return datetime.fromisoformat(str(row.get("created_at") or "").replace("Z", "+00:00")).timestamp() >= recent_cutoff
        except (TypeError, ValueError):
            return False

    failures_by_skill = Counter(str(row.get("skill_name") or row.get("skill_id") or "unknown") for row in max_step_failures)
    failures_by_limit: Counter[str] = Counter()
    for row in max_step_failures:
        match = re.search(r"max_steps\s*\((\d+)\)", str(row.get("error_text") or ""))
        failures_by_limit[match.group(1) if match else "unknown"] += 1

    tool_runtime_usage: list[dict[str, Any]] = []
    usage_by_skill: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in run_rows:
        if row.get("execution_protocol") != "tool_runtime_v1":
            continue
        trace = _json_object(row.get("agent_trace_json"))
        usage = extract_run_usage(trace)
        item = {
            "run_id": row.get("run_id"),
            "skill_id": row.get("skill_id"),
            "skill_name": row.get("skill_name"),
            "status": row.get("status"),
            "shadow_family": classify_shadow_skill_family(row),
            **usage,
        }
        tool_runtime_usage.append(item)
        usage_by_skill[str(row.get("skill_name") or row.get("skill_id") or "unknown")].append(item)

    code_exec_values: list[int] = []
    successful_code_exec_values: list[int] = []
    for row in run_rows:
        if row.get("runtime_mode") != "deep_agent" or row.get("execution_protocol") != "code_block_v1":
            continue
        trace = _json_object(row.get("agent_trace_json"))
        exec_count = trace.get("exec_count")
        if isinstance(exec_count, int):
            code_exec_values.append(exec_count)
            if row.get("status") == "success":
                successful_code_exec_values.append(exec_count)

    source_rows: list[dict[str, Any]] = []
    density_fields = (
        "source_ref",
        "source_type",
        "authoring_source",
        "package_id",
        "origin_listing_id",
        "runtime_adapter",
        "owner_user_id",
    )
    for row in version_rows:
        source = classify_version_source(row)
        source_rows.append(
            {
                "skill_version_id": row.get("skill_version_id"),
                "skill_id": row.get("skill_id"),
                "skill_name": row.get("skill_name"),
                "runtime_mode": row.get("runtime_mode"),
                "execution_protocol": row.get("execution_protocol"),
                "max_steps": _policy_max_steps(row.get("agent_policy_json")),
                "policy_present": row.get("agent_policy_json") is not None,
                **{field: row.get(field) for field in density_fields},
                **source,
            }
        )

    source_counts = Counter(row["source_class"] for row in source_rows)
    field_density = {
        field: {
            "present": sum(1 for row in source_rows if row.get(field) not in (None, "")),
            "total": len(source_rows),
        }
        for field in density_fields
    }
    exact_shadow_count = sum(1 for row in tool_runtime_usage if row.get("source") == "runtime_shadow_exact")
    successful_usage = [row for row in tool_runtime_usage if row.get("status") == "success"]
    exact_successful_usage = [
        row for row in successful_usage if row.get("source") == "runtime_shadow_exact"
    ]
    calibration_readiness = evaluate_shadow_family_readiness(exact_successful_usage)
    from app.services.runtime_limit_visibility import safe_projection
    normalized = safe_projection(lambda: normalized_limit_statistics([row for row in run_rows if is_recent(row)] +
        additional_limit_rows(conn,since=datetime.fromtimestamp(recent_cutoff,tz=timezone.utc))),
        fallback={}, error_code='runtime_limits_statistics_failed')

    return {
        "schema_version": AUDIT_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "writes_db": False,
        "summary": {
            "total_runs": len(run_rows),
            "status_counts": dict(sorted(status_counts.items())),
            "limit_hit_run_30d_count": normalized['hit_run_count'],
            "incomplete_run_30d_count": normalized['incomplete_run_count'],
            "root_task_limit_hit_30d_count": normalized['root_task_hit_count'],
            "published_budget_audit_version_count": len(version_rows),
            "tool_runtime_usage_sample_count": len(tool_runtime_usage),
            "tool_runtime_success_sample_count": len(successful_usage),
            "exact_shadow_sample_count": exact_shadow_count,
            "exact_success_shadow_sample_count": len(exact_successful_usage),
            "historical_reconstruction_sample_count": len(tool_runtime_usage) - exact_shadow_count,
        },
        "runtime_limit_statistics_30d": normalized,
        "legacy_max_steps_failures": {
            'metric': 'legacy_failed_error_text_only',
            'count': len(max_step_failures),
            'recent_count': sum(1 for row in max_step_failures if is_recent(row)),
            "by_skill": [
                {"skill_name": skill_name, "count": count}
                for skill_name, count in failures_by_skill.most_common()
            ],
            "by_limit": [
                {"max_steps": limit, "count": count}
                for limit, count in sorted(failures_by_limit.items(), key=lambda item: item[0])
            ],
            "run_ids": [row.get("run_id") for row in max_step_failures],
        },
        "published_policy_distribution": _distribution(
            [
                {
                    **row,
                    "policy_state": "present" if row.get("agent_policy_json") is not None else "null",
                    "max_steps": _policy_max_steps(row.get("agent_policy_json")),
                }
                for row in version_rows
            ],
            ("runtime_mode", "execution_protocol", "policy_state", "max_steps"),
        ),
        "usage_distributions": _usage_distributions(successful_usage),
        "usage_distributions_all_statuses": _usage_distributions(tool_runtime_usage),
        "usage_by_skill": {
            skill_name: {
                "sample_count": len(items),
                "exact_shadow_count": sum(1 for item in items if item.get("source") == "runtime_shadow_exact"),
                "metrics": _usage_distributions(items),
            }
            for skill_name, items in sorted(usage_by_skill.items())
        },
        "usage_by_shadow_family": {
            family: {
                "successful_sample_count": len(family_successful),
                "exact_success_shadow_sample_count": len(family_exact),
                "successful_metrics": _usage_distributions(family_successful),
                "exact_success_shadow_metrics": _usage_distributions(family_exact),
            }
            for family in REQUIRED_SHADOW_FAMILIES
            for family_successful in [[
                row for row in successful_usage if row.get("shadow_family") == family
            ]]
            for family_exact in [[
                row for row in family_successful if row.get("source") == "runtime_shadow_exact"
            ]]
        },
        "code_execution_distribution": percentile_summary(successful_code_exec_values),
        "code_execution_distribution_all_statuses": percentile_summary(code_exec_values),
        "source_audit": {
            "classification_counts": dict(sorted(source_counts.items())),
            "field_density": field_density,
            "managed_bootstrap_write_paths": [dict(row) for row in MANAGED_BOOTSTRAP_WRITE_PATHS],
            "rows": source_rows,
        },
        "run_usage": tool_runtime_usage,
        "calibration_readiness": calibration_readiness,
    }
