#!/usr/bin/env python3
"""Check Medication Order Safety pilot artifacts for PHI/raw-content leakage.

The report intentionally emits only aggregate counts and per-artifact indexes.
It never writes artifact paths, filenames, matched tokens, source excerpts,
verbatim content, or original values.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
GUARD_SCHEMA_VERSION = "medication_order_safety_pilot_artifact_guard/v1"
DEFAULT_FORBIDDEN_PATTERNS = (
    r"(?<!\d)105(?:\.0+)?(?!\d)",
    "韩吉华",
    "脑卒中0447210",
    "/Users/ryan",
    "Downloads",
    "奥美拉唑",
    "阿司匹林",
    "泮托拉唑",
    "肌酐",
    "CRP",
    "白蛋白",
    "血红蛋白",
    "synthetic real-case runtime smoke evidence",
    "体重未见",
    "70kg",
    "manual-context.json",
    "manifest.json",
)
DEFAULT_RAW_PATTERNS = (r"\bquote\b", r"\braw text\b", r"\braw value\b")


def _compile_patterns(patterns: tuple[str, ...], *, ignore_case: bool = False) -> list[re.Pattern[str]]:
    flags = re.IGNORECASE if ignore_case else 0
    return [re.compile(pattern, flags) for pattern in patterns]


def _count_matches(text: str, patterns: list[re.Pattern[str]]) -> int:
    return sum(len(pattern.findall(text)) for pattern in patterns)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _artifact_row(index: int, path: Path) -> dict[str, Any]:
    forbidden_patterns = _compile_patterns(DEFAULT_FORBIDDEN_PATTERNS)
    raw_patterns = _compile_patterns(DEFAULT_RAW_PATTERNS, ignore_case=True)
    try:
        text = path.read_text(encoding="utf-8")
        read_error_count = 0
        error_type = ""
    except Exception as exc:
        text = ""
        read_error_count = 1
        error_type = type(exc).__name__
    forbidden_hit_count = _count_matches(text, forbidden_patterns)
    raw_marker_hit_count = _count_matches(text, raw_patterns)
    return {
        "artifact_index": index,
        "path_omitted": True,
        "filename_omitted": True,
        "checked": read_error_count == 0,
        "forbidden_content_hit_count": forbidden_hit_count,
        "raw_marker_hit_count": raw_marker_hit_count,
        "read_error_count": read_error_count,
        "error_type": error_type,
        "matched_values_omitted": True,
        "passed": read_error_count == 0 and forbidden_hit_count == 0 and raw_marker_hit_count == 0,
    }


def _summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    counters: Counter[str] = Counter()
    for row in rows:
        counters["checked_artifacts"] += int(bool(row.get("checked")))
        counters["failed_artifacts"] += int(not bool(row.get("passed")))
        counters["forbidden_content_hits"] += int(row.get("forbidden_content_hit_count") or 0)
        counters["raw_marker_hits"] += int(row.get("raw_marker_hit_count") or 0)
        counters["read_error_count"] += int(row.get("read_error_count") or 0)
    return {
        "artifact_count": len(rows),
        **{key: int(counters.get(key, 0)) for key in sorted(counters)},
    }


def _blocking_reasons(summary: dict[str, int]) -> list[str]:
    blocking: list[str] = []
    if int(summary.get("artifact_count") or 0) <= 0:
        blocking.append("no_artifacts_checked")
    if int(summary.get("read_error_count") or 0) > 0:
        blocking.append("artifact_read_errors_present")
    if int(summary.get("forbidden_content_hits") or 0) > 0:
        blocking.append("forbidden_content_hits_present")
    if int(summary.get("raw_marker_hits") or 0) > 0:
        blocking.append("raw_content_markers_present")
    return sorted(blocking)


def build_artifact_guard_report(paths: list[Path]) -> dict[str, Any]:
    rows = [_artifact_row(index, path) for index, path in enumerate(paths, start=1)]
    summary = _summary(rows)
    blocking = _blocking_reasons(summary)
    return {
        "schema_version": GUARD_SCHEMA_VERSION,
        "generated_at": _utc_now_iso(),
        "input": {
            "artifact_paths_omitted": True,
            "artifact_filenames_omitted": True,
            "matched_values_omitted": True,
            "raw_content_not_emitted": True,
        },
        "criteria": {
            "criteria_version": "medication_order_safety_pilot_artifact_guard_criteria/v1",
            "forbidden_patterns_omitted": True,
            "raw_marker_patterns_omitted": True,
        },
        "decision": {
            "decision": "passed" if not blocking else "blocked",
            "passed": not blocking,
            "blocking_reasons": blocking,
        },
        "summary": summary,
        "artifacts": rows,
        "scope_note": (
            "Pilot artifact guard only; scans sanitized artifact files for forbidden local/PHI/raw-content markers "
            "and does not read PDFs, patient facts, DB rows, or LLM outputs."
        ),
        "privacy_note": (
            "Output intentionally omits artifact paths, filenames, matched strings, source excerpts, verbatim content, "
            "and original values."
        ),
    }


def render_markdown(report: dict[str, Any]) -> str:
    decision = report.get("decision") if isinstance(report.get("decision"), dict) else {}
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    lines = [
        "# Medication Order Safety v0 Artifact Guard",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Decision: `{decision.get('decision')}`",
        f"- Passed: `{bool(decision.get('passed'))}`",
        f"- Blocking reasons: `{json.dumps(decision.get('blocking_reasons') or [], ensure_ascii=False)}`",
        "",
        "## Summary",
        "",
        f"- Artifacts: `{summary.get('artifact_count')}`",
        f"- Checked artifacts: `{summary.get('checked_artifacts')}`",
        f"- Failed artifacts: `{summary.get('failed_artifacts')}`",
        f"- Forbidden content hits: `{summary.get('forbidden_content_hits')}`",
        f"- Raw marker hits: `{summary.get('raw_marker_hits')}`",
        f"- Read errors: `{summary.get('read_error_count')}`",
        "",
        "## Artifact Matrix",
        "",
        "| Artifact | Checked | Passed | Forbidden hits | Raw marker hits | Read errors |",
        "| ---: | :---: | :---: | ---: | ---: | ---: |",
    ]
    for item in report.get("artifacts") or []:
        row = item if isinstance(item, dict) else {}
        lines.append(
            f"| {int(row.get('artifact_index') or 0)} "
            f"| `{bool(row.get('checked'))}` "
            f"| `{bool(row.get('passed'))}` "
            f"| {int(row.get('forbidden_content_hit_count') or 0)} "
            f"| {int(row.get('raw_marker_hit_count') or 0)} "
            f"| {int(row.get('read_error_count') or 0)} |"
        )
    lines.extend(["", "## Scope", "", str(report.get("scope_note") or ""), "", f"Privacy: {report.get('privacy_note')}"])
    return "\n".join(lines) + "\n"


def write_outputs(report: dict[str, Any], output_prefix: Path) -> tuple[Path, Path]:
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    json_path = output_prefix.with_suffix(".json")
    md_path = output_prefix.with_suffix(".md")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", nargs="+", type=Path, help="Artifact paths to scan. Paths are never emitted.")
    parser.add_argument(
        "--output-prefix",
        default=f"tasks/medication-order-safety-pilot-artifact-guard-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the sanitized JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    paths = [path.expanduser().resolve(strict=False) for path in args.artifacts]
    report = build_artifact_guard_report(paths)
    json_path, md_path = write_outputs(report, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {_display_path(json_path)}")
        print(f"Wrote {_display_path(md_path)}")
    return 0 if report.get("decision", {}).get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
