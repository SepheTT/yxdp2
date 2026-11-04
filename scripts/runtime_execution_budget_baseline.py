#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import get_conn  # noqa: E402
from app.services.execution_budget_audit_service import (  # noqa: E402
    build_runtime_execution_budget_baseline,
)


def _cell(value: Any) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")


def render_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    policy_rows = report["published_policy_distribution"]
    source_audit = report["source_audit"]
    usage = report["usage_distributions"]
    lines = [
        "# Runtime Execution Budget Baseline",
        "",
        f"- schema: `{report['schema_version']}`",
        f"- generated_at: `{report['generated_at']}`",
        "- writes_db: `false`",
        f"- total_runs: `{summary['total_runs']}`",
        f"- status_counts: `{json.dumps(summary['status_counts'], ensure_ascii=False, sort_keys=True)}`",
        f"- limit_hit_runs_30d: `{summary['limit_hit_run_30d_count']}`",
        f"- incomplete_runs_30d: `{summary['incomplete_run_30d_count']}`",
        f"- root_tasks_with_limit_hits_30d: `{summary['root_task_limit_hit_30d_count']}`",
        f"- tool_runtime_samples: `{summary['tool_runtime_usage_sample_count']}`",
        f"- tool_runtime_success_samples: `{summary['tool_runtime_success_sample_count']}`",
        f"- exact_shadow_samples: `{summary['exact_shadow_sample_count']}`",
        f"- exact_success_shadow_samples: `{summary['exact_success_shadow_sample_count']}`",
        f"- calibration_ready: `{str(report['calibration_readiness']['ready']).lower()}`",
        "",
        "## Published Policy Distribution",
        "",
        "| runtime_mode | protocol | policy | max_steps | count |",
        "|---|---|---|---:|---:|",
    ]
    for row in policy_rows:
        lines.append(
            f"| {_cell(row['runtime_mode'])} | {_cell(row['execution_protocol'])} | "
            f"{_cell(row['policy_state'])} | {_cell(row['max_steps'])} | {row['count']} |"
        )

    lines.extend(['', '## Normalized Limit Hits (30 days)', '',
        '| path | phase | code | effect | runs | incomplete | failed | root tasks |',
        '|---|---|---|---|---:|---:|---:|---:|'])
    for row in report['runtime_limit_statistics_30d']['groups']:
        lines.append('| ' + ' | '.join(_cell(row[key]) for key in
            ('path','phase','code','effect','run_count','incomplete_count','failed_count','root_task_count')) + ' |')

    lines.extend(
        [
            "",
            "## Usage Distributions",
            "",
            "Distributions below use successful runs only. Historical rows are best-effort reconstructions; only exact successful shadow samples are suitable for C1 calibration.",
            "",
            "| metric | count | min | p50 | p75 | p90 | p95 | p99 | max |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for metric, stats in usage.items():
        lines.append(
            "| {metric} | {count} | {min} | {p50} | {p75} | {p90} | {p95} | {p99} | {max} |".format(
                metric=_cell(metric),
                **{key: _cell(value) for key, value in stats.items()},
            )
        )

    lines.extend(
        [
            "",
            "## Legacy Max-Steps Failures By Skill (failed/error-text only)",
            "",
            f"Limits: `{json.dumps(report['legacy_max_steps_failures']['by_limit'], ensure_ascii=False)}`",
            "",
            "| skill | count |",
            "|---|---:|",
        ]
    )
    for row in report["legacy_max_steps_failures"]["by_skill"]:
        lines.append(f"| {_cell(row['skill_name'])} | {row['count']} |")

    lines.extend(
        [
            "",
            "## Source Classification",
            "",
            f"Counts: `{json.dumps(source_audit['classification_counts'], ensure_ascii=False, sort_keys=True)}`",
            "",
            "| version | skill | runtime | protocol | max_steps | source_class | confidence | reason |",
            "|---|---|---|---|---:|---|---|---|",
        ]
    )
    for row in source_audit["rows"]:
        lines.append(
            f"| {_cell(row['skill_version_id'])} | {_cell(row['skill_name'])} | "
            f"{_cell(row['runtime_mode'])} | {_cell(row['execution_protocol'])} | "
            f"{_cell(row['max_steps'])} | {_cell(row['source_class'])} | "
            f"{_cell(row['confidence'])} | {_cell(row['reason'])} |"
        )

    lines.extend(
        [
            "",
            "## Source Field Density",
            "",
            "| field | present | total | density |",
            "|---|---:|---:|---:|",
        ]
    )
    for field, stats in source_audit["field_density"].items():
        density = (stats["present"] / stats["total"]) if stats["total"] else 0
        lines.append(f"| {_cell(field)} | {stats['present']} | {stats['total']} | {density:.1%} |")

    lines.extend(
        [
            "",
            "## Managed Bootstrap Write Paths",
            "",
            "| symbol | selector | write semantics | policy semantics | migration rule |",
            "|---|---|---|---|---|",
        ]
    )
    for row in source_audit["managed_bootstrap_write_paths"]:
        lines.append(
            f"| {_cell(row['symbol'])} | {_cell(row['selector'])} | {_cell(row['write_semantics'])} | "
            f"{_cell(row['policy_semantics'])} | {_cell(row['migration_rule'])} |"
        )

    lines.extend(
        [
            "",
            "## Usage By Shadow Family",
            "",
            "| family | successful | exact shadow | work p50 | work p95 | work max | task p95 | llm p95 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for family, family_stats in report["usage_by_shadow_family"].items():
        metrics = family_stats["successful_metrics"]
        lines.append(
            f"| {_cell(family)} | {family_stats['successful_sample_count']} | "
            f"{family_stats['exact_success_shadow_sample_count']} | "
            f"{_cell(metrics['work_tool_calls']['p50'])} | {_cell(metrics['work_tool_calls']['p95'])} | "
            f"{_cell(metrics['work_tool_calls']['max'])} | {_cell(metrics['task_ops']['p95'])} | "
            f"{_cell(metrics['llm_rounds']['p95'])} |"
        )

    lines.extend(
        [
            "",
            "## Code Execution Distribution",
            "",
            f"- successful_runs: `{json.dumps(report['code_execution_distribution'], ensure_ascii=False, sort_keys=True)}`",
            f"- all_statuses: `{json.dumps(report['code_execution_distribution_all_statuses'], ensure_ascii=False, sort_keys=True)}`",
            "",
            "## C1 Gate",
            "",
            f"- ready: `{str(report['calibration_readiness']['ready']).lower()}`",
            f"- reason: `{report['calibration_readiness']['reason']}`",
            f"- family_counts: `{json.dumps(report['calibration_readiness']['exact_success_shadow_family_counts'], ensure_ascii=False, sort_keys=True)}`",
            f"- family_work_sample_counts: `{json.dumps(report['calibration_readiness']['exact_success_shadow_family_work_sample_counts'], ensure_ascii=False, sort_keys=True)}`",
            f"- family_work_call_counts: `{json.dumps(report['calibration_readiness']['exact_success_shadow_family_work_call_counts'], ensure_ascii=False, sort_keys=True)}`",
            f"- minimum_work_samples: `{json.dumps(report['calibration_readiness']['minimum_work_samples'], ensure_ascii=False, sort_keys=True)}`",
            f"- missing_families: `{json.dumps(report['calibration_readiness']['missing_families'], ensure_ascii=False)}`",
            "- Default Agent needs an exact successful sample. Ordinary, artifact-heavy, and clinical-contract families each need an exact successful sample with at least one real WORK call.",
            "- C1 must not freeze profile values until exact runtime shadow workloads exist across the approved skill families.",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the read-only runtime execution budget baseline.")
    parser.add_argument("--output-json", type=Path)
    parser.add_argument("--output-md", type=Path)
    args = parser.parse_args(argv)

    with get_conn() as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        try:
            report = build_runtime_execution_budget_baseline(conn)
        finally:
            conn.rollback()

    payload = json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n"
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
    if args.output_md:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(report), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
