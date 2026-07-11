#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.execution_budget import (  # noqa: E402
    PLATFORM_CHILD_RUNS_HARD,
    PLATFORM_CODE_EXECUTIONS_HARD,
    PLATFORM_FRAME_TOOL_CALLS_HARD,
)


GATE_SCHEMA_VERSION = "execution_budget_calibration_gate_c1_v1"
PLATFORM_PROFILE_LLM_ROUNDS_HARD = 300
PLATFORM_FRAME_WALL_TIME_SECONDS_HARD = 3600
DEFAULT_AGENT_CHILD_RUNS_HARD = 2
FINALIZATION_LLM_ROUNDS_RESERVED = 1


def _cell(value: Any) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")


def _next_actions(
    *,
    missing_families: list[str],
    runtime_blockers: list[str],
    d1_complete: bool = False,
) -> list[str]:
    if missing_families or runtime_blockers:
        actions: list[str] = []
        if runtime_blockers:
            actions.append(
                "restore an approved sandbox backend without resetting or recreating protected Colima data"
            )
        if missing_families:
            actions.append(
                "run one exact successful WORK workload with shadow enabled for each missing family: "
                + ", ".join(missing_families)
            )
        actions.extend(
            [
                "rerun the read-only baseline and this C1 gate receipt",
                "manually review sample depth, percentile coverage, truncation counts, and only then freeze profile candidates",
            ]
        )
        return actions

    if d1_complete:
        return [
            "manually review D1 workload diversity, variance, cost, artifact validation, and retained failures",
            "review and harden Yibao terminal-artifact prompting before approving the clinical D2 stratum",
            "approve or amend the D2 sample manifest in a separate decision; do not freeze profiles or enable A1b",
        ]

    return [
        "approve statistical sample-depth thresholds for each profile and skill family; coverage minimums are not calibration sufficiency",
        "collect the approved stratified exact successful shadow sample set before percentile calibration",
        "rerun the read-only baseline and C1 receipt, then manually review percentile coverage and truncation counts",
        "freeze profile candidates through an explicit reviewed C1 decision before proceeding to A1b",
    ]


def build_gate_report(
    baseline: dict[str, Any],
    *,
    baseline_path: str,
    runtime_blockers: list[str],
    d1_evidence: dict[str, Any] | None = None,
    d1_evidence_path: str | None = None,
) -> dict[str, Any]:
    readiness = baseline["calibration_readiness"]
    coverage_ready = bool(readiness["ready"])
    exact_runs = [
        {
            "run_id": row.get("run_id"),
            "skill_name": row.get("skill_name"),
            "shadow_family": row.get("shadow_family"),
            "frame_total_tool_calls": row.get("frame_total_tool_calls"),
            "work_tool_calls": row.get("work_tool_calls"),
            "task_ops": row.get("task_ops"),
            "discovery_ops": row.get("discovery_ops"),
            "child_skill_calls": row.get("child_skill_calls"),
            "llm_rounds": row.get("llm_rounds"),
        }
        for row in baseline.get("run_usage", [])
        if row.get("status") == "success" and row.get("source") == "runtime_shadow_exact"
    ]

    blockers = [
        f"missing exact successful WORK workload for family: {family}"
        for family in readiness["missing_families"]
    ]
    blockers.extend(runtime_blockers)
    if not exact_runs:
        blockers.append("no exact successful runtime shadow sample")
    ready_for_manual_review = coverage_ready and not blockers
    d1_complete = bool((d1_evidence or {}).get("decision", {}).get("d1_complete"))

    return {
        "schema_version": GATE_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "baseline": {
            "path": baseline_path,
            "schema_version": baseline.get("schema_version"),
            "generated_at": baseline.get("generated_at"),
            "writes_db": baseline.get("writes_db"),
        },
        "decision": {
            "status": "ready_for_manual_review" if ready_for_manual_review else "not_ready",
            "review_verdict": "待人工评审" if ready_for_manual_review else "不接受",
            "profile_values_frozen": False,
            "proceed_to_a1b": False,
            "reason": readiness["reason"],
        },
        "platform_hard_caps_confirmed": {
            "frame_model_tool_calls": PLATFORM_FRAME_TOOL_CALLS_HARD,
            "profile_custom_llm_rounds": PLATFORM_PROFILE_LLM_ROUNDS_HARD,
            "code_executions": PLATFORM_CODE_EXECUTIONS_HARD,
            "default_agent_child_runs": DEFAULT_AGENT_CHILD_RUNS_HARD,
            "platform_child_runs": PLATFORM_CHILD_RUNS_HARD,
            "frame_wall_time_seconds": PLATFORM_FRAME_WALL_TIME_SECONDS_HARD,
            "finalization_llm_rounds_reserved": FINALIZATION_LLM_ROUNDS_RESERVED,
        },
        "coverage": readiness,
        "sample_depth_evidence": {
            "path": d1_evidence_path,
            "schema_version": (d1_evidence or {}).get("schema_version"),
            "status": (d1_evidence or {}).get("decision", {}).get("status"),
            "d1_complete": d1_complete,
            "proceed_to_d2": (d1_evidence or {}).get("decision", {}).get("proceed_to_d2"),
        },
        "exact_success_shadow_runs": exact_runs,
        "historical_success_distributions_by_family": baseline.get("usage_by_shadow_family", {}),
        "code_execution_evidence": {
            "successful_runs": baseline.get("code_execution_distribution", {}),
            "all_statuses": baseline.get("code_execution_distribution_all_statuses", {}),
            "hard_cap_confirmed": PLATFORM_CODE_EXECUTIONS_HARD,
            "default_value_frozen": None,
        },
        "profile_candidates": {
            "quick": None,
            "standard": None,
            "extended": None,
            "default_agent_profile": None,
            "adaptive_parameters": None,
            "reason": "deferred_until_c1_evidence_and_manual_review",
        },
        "data_limitations": [
            "historical trace classifications are best-effort and do not include exact LLM rounds",
            "family percentile calibration must not be inferred from missing or zero-WORK shadow workloads",
            "a statistical sample-depth threshold has not been approved; the current exact sample count is evidence, not a profile value",
        ],
        "blockers": blockers,
        "next_actions": _next_actions(
            missing_families=list(readiness["missing_families"]),
            runtime_blockers=runtime_blockers,
            d1_complete=d1_complete,
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    decision = report["decision"]
    coverage = report["coverage"]
    lines = [
        "# Runtime Execution Budget Calibration Gate C1",
        "",
        f"- schema: `{report['schema_version']}`",
        f"- generated_at: `{report['generated_at']}`",
        f"- baseline: `{report['baseline']['path']}`",
        f"- status: `{decision['status']}`",
        f"- review_verdict: `{decision['review_verdict']}`",
        f"- profile_values_frozen: `{str(decision['profile_values_frozen']).lower()}`",
        f"- proceed_to_a1b: `{str(decision['proceed_to_a1b']).lower()}`",
        f"- d1_complete: `{str(report['sample_depth_evidence']['d1_complete']).lower()}`",
        f"- proceed_to_d2: `{str(report['sample_depth_evidence']['proceed_to_d2']).lower()}`",
        "",
        "## Hard Caps",
        "",
        "These platform safety caps are confirmed independently of profile calibration.",
        "",
        "| dimension | hard cap |",
        "|---|---:|",
    ]
    for key, value in report["platform_hard_caps_confirmed"].items():
        lines.append(f"| {_cell(key)} | {_cell(value)} |")

    lines.extend(
        [
            "",
            "## Shadow Coverage",
            "",
            "| family | exact success | WORK samples | WORK calls | minimum WORK samples | result |",
            "|---|---:|---:|---:|---:|---|",
        ]
    )
    for family in coverage["required_families"]:
        count = coverage["exact_success_shadow_family_counts"][family]
        work_samples = coverage["exact_success_shadow_family_work_sample_counts"][family]
        work_calls = coverage["exact_success_shadow_family_work_call_counts"][family]
        minimum = coverage["minimum_work_samples"][family]
        result = "missing" if family in coverage["missing_families"] else "covered"
        lines.append(f"| {_cell(family)} | {count} | {work_samples} | {work_calls} | {minimum} | {result} |")

    lines.extend(
        [
            "",
            "## Exact Shadow Runs",
            "",
            "| run | skill | family | frame | work | task | discovery | child | LLM |",
            "|---|---|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for row in report["exact_success_shadow_runs"]:
        lines.append(
            f"| {_cell(row['run_id'])} | {_cell(row['skill_name'])} | {_cell(row['shadow_family'])} | "
            f"{_cell(row['frame_total_tool_calls'])} | {_cell(row['work_tool_calls'])} | "
            f"{_cell(row['task_ops'])} | {_cell(row['discovery_ops'])} | "
            f"{_cell(row['child_skill_calls'])} | {_cell(row['llm_rounds'])} |"
        )

    lines.extend(
        [
            "",
            "## Profile Decision",
            "",
            "| candidate | value | decision |",
            "|---|---|---|",
            "| quick |  | deferred |",
            "| standard |  | deferred |",
            "| extended |  | deferred |",
            "| Default Agent profile |  | deferred |",
            "| adaptive parameters |  | deferred |",
            "",
            f"Code execution successful-run distribution: `{json.dumps(report['code_execution_evidence']['successful_runs'], ensure_ascii=False, sort_keys=True)}`",
            "",
            "The code execution hard cap remains 40. Its business default is not frozen by this gate.",
            "",
            "## Blockers",
            "",
        ]
    )
    for blocker in report["blockers"]:
        lines.append(f"- {blocker}")

    lines.extend(["", "## Data Limitations", ""])
    for limitation in report["data_limitations"]:
        lines.append(f"- {limitation}")

    lines.extend(["", "## Next Actions", ""])
    for index, action in enumerate(report["next_actions"], start=1):
        lines.append(f"{index}. {action}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the C1 execution-budget calibration evidence pack.")
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path, required=True)
    parser.add_argument("--runtime-blocker", action="append", default=[])
    parser.add_argument("--d1-evidence", type=Path)
    args = parser.parse_args(argv)

    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    d1_evidence = (
        json.loads(args.d1_evidence.read_text(encoding="utf-8")) if args.d1_evidence else None
    )
    report = build_gate_report(
        baseline,
        baseline_path=str(args.baseline),
        runtime_blockers=list(args.runtime_blocker),
        d1_evidence=d1_evidence,
        d1_evidence_path=str(args.d1_evidence) if args.d1_evidence else None,
    )
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_md.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    args.output_md.write_text(render_markdown(report), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
