#!/usr/bin/env python3
"""Run the rich artifact adoption and UX smoke pack as one receipt.

Default mode is read-only and prints the planned artifact paths. Use
`--execute` to create real local chat sessions, capture browser screenshots, and
write a JSON/Markdown quality receipt under the output directory.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _json_load(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _status_counts(results: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for result in results:
        key = str(result.get("status") or ("passed" if result.get("passed") else "failed"))
        counts[key] = counts.get(key, 0) + 1
    return counts


def build_quality_summary(
    *,
    output_dir: Path,
    adoption_report: dict[str, Any],
    ux_report: dict[str, Any] | None,
    adoption_report_path: Path,
    ux_report_path: Path,
) -> dict[str, Any]:
    adoption_results = [item for item in adoption_report.get("results") or [] if isinstance(item, dict)]
    ux_results = [item for item in (ux_report or {}).get("results") or [] if isinstance(item, dict)]
    scenario_count = int(adoption_report.get("scenario_count") or len(adoption_results))
    adoption_passed_count = int(adoption_report.get("passed_count") or 0)
    ux_result_count = int((ux_report or {}).get("result_count") or len(ux_results))
    ux_passed_count = int((ux_report or {}).get("passed_count") or 0)
    failed_adoption = [
        {
            "scenario_id": str(item.get("scenario_id") or ""),
            "status": str(item.get("status") or ""),
            "reason": str(item.get("reason") or ""),
            "session_id": str(item.get("session_id") or ""),
        }
        for item in adoption_results
        if not item.get("passed")
    ]
    failed_ux = [
        {
            "scenario_id": str(item.get("scenario_id") or ""),
            "viewport": str(item.get("viewport") or ""),
            "renderer": item.get("renderer"),
            "reason": str(item.get("reason") or ""),
            "screenshot_path": str(item.get("screenshot_path") or ""),
        }
        for item in ux_results
        if not item.get("passed")
    ]
    file_downloads = [
        {
            "scenario_id": str(item.get("scenario_id") or ""),
            "viewport": str(item.get("viewport") or ""),
            "filename": str(item.get("download_filename") or ""),
            "passed": bool(item.get("download_passed")),
        }
        for item in ux_results
        if item.get("download_tested")
    ]
    visual_screenshots = [
        {
            "scenario_id": str(item.get("scenario_id") or ""),
            "viewport": str(item.get("viewport") or ""),
            "renderer": str(item.get("renderer") or item.get("expected_renderer") or ""),
            "screenshot_path": str(item.get("screenshot_path") or ""),
            "passed": bool(item.get("passed")),
        }
        for item in ux_results
        if item.get("screenshot_path")
    ]
    adoption_passed = scenario_count > 0 and adoption_passed_count == scenario_count
    ux_passed = ux_result_count > 0 and ux_passed_count == ux_result_count
    return {
        "schema_version": "yxdp2.rich_artifact_quality_pack.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "passed": adoption_passed and ux_passed,
        "output_dir": str(output_dir),
        "artifacts": {
            "adoption_report": str(adoption_report_path),
            "ux_report": str(ux_report_path),
            "screenshot_dir": str((ux_report or {}).get("screenshot_dir") or output_dir / "ux"),
        },
        "adoption": {
            "passed": adoption_passed,
            "passed_count": adoption_passed_count,
            "scenario_count": scenario_count,
            "rich_hit_count": int(adoption_report.get("rich_hit_count") or 0),
            "status_counts": adoption_report.get("status_counts") or _status_counts(adoption_results),
            "failed": failed_adoption,
        },
        "ux": {
            "passed": ux_passed,
            "passed_count": ux_passed_count,
            "result_count": ux_result_count,
            "status_counts": (ux_report or {}).get("status_counts") or _status_counts(ux_results),
            "failed": failed_ux,
            "file_downloads": file_downloads,
        },
        "visual_review": {
            "required": True,
            "note": "Smoke checks reachability and renderer presence; inspect screenshots for visual quality.",
            "screenshots": visual_screenshots,
        },
        "scenarios": [
            {
                "scenario_id": str(item.get("scenario_id") or ""),
                "status": str(item.get("status") or ""),
                "surface": item.get("artifact_type") or item.get("expected_surface"),
                "projection_mode": item.get("projection_mode"),
                "session_id": str(item.get("session_id") or ""),
                "passed": bool(item.get("passed")),
            }
            for item in adoption_results
        ],
    }


def render_markdown(summary: dict[str, Any]) -> str:
    lines = [
        "# Rich Artifact Quality Pack",
        "",
        f"- Status: {'PASS' if summary.get('passed') else 'FAIL'}",
        f"- Generated at: {summary.get('generated_at')}",
        f"- Output dir: `{summary.get('output_dir')}`",
        f"- Adoption: {summary['adoption']['passed_count']}/{summary['adoption']['scenario_count']}",
        f"- UX: {summary['ux']['passed_count']}/{summary['ux']['result_count']}",
        f"- Live document UX: {summary.get('live_document_ux', {}).get('passed_count', 0)}/{summary.get('live_document_ux', {}).get('result_count', 0)}",
        f"- Rich hits: {summary['adoption']['rich_hit_count']}",
        "",
        "## Scenario Results",
        "",
        "| Scenario | Status | Surface | Projection | Session |",
        "| --- | --- | --- | --- | --- |",
    ]
    for item in summary.get("scenarios") or []:
        lines.append(
            "| {scenario_id} | {status} | {surface} | {projection_mode} | {session_id} |".format(
                scenario_id=item.get("scenario_id") or "",
                status=item.get("status") or "",
                surface=item.get("surface") or "",
                projection_mode=item.get("projection_mode") or "",
                session_id=item.get("session_id") or "",
            )
        )
    downloads = summary["ux"].get("file_downloads") or []
    if downloads:
        lines.extend(["", "## File Download Checks", "", "| Scenario | Viewport | Filename | Passed |", "| --- | --- | --- | --- |"])
        for item in downloads:
            lines.append(
                "| {scenario_id} | {viewport} | {filename} | {passed} |".format(
                    scenario_id=item.get("scenario_id") or "",
                    viewport=item.get("viewport") or "",
                    filename=item.get("filename") or "",
                    passed="yes" if item.get("passed") else "no",
                )
            )
    screenshots = summary.get("visual_review", {}).get("screenshots") or []
    if screenshots:
        lines.extend([
            "",
            "## Visual Review Screenshots",
            "",
            "> Smoke pass confirms reachability, not visual quality. Inspect these screenshots before declaring the surface polished.",
            "",
            "| Scenario | Viewport | Renderer | Screenshot |",
            "| --- | --- | --- | --- |",
        ])
        for item in screenshots:
            lines.append(
                "| {scenario_id} | {viewport} | {renderer} | `{screenshot_path}` |".format(
                    scenario_id=item.get("scenario_id") or "",
                    viewport=item.get("viewport") or "",
                    renderer=item.get("renderer") or "",
                    screenshot_path=item.get("screenshot_path") or "",
                )
            )
    if summary["adoption"].get("failed") or summary["ux"].get("failed"):
        lines.extend(["", "## Failures", ""])
        for item in summary["adoption"].get("failed") or []:
            lines.append(f"- adoption `{item['scenario_id']}`: {item['status']} - {item['reason']}")
        for item in summary["ux"].get("failed") or []:
            lines.append(f"- ux `{item['scenario_id']}`/{item['viewport']}: {item['reason']}")
    live_ux = summary.get("live_document_ux") or {}
    if live_ux:
        lines.extend([
            "",
            "## Live Document UX",
            "",
            f"- Status: {'PASS' if live_ux.get('passed') else 'FAIL'}",
            f"- Results: {live_ux.get('passed_count')}/{live_ux.get('result_count')}",
        ])
        for item in live_ux.get("failed") or []:
            lines.append(f"- `{item.get('scenario_id')}`/{item.get('viewport')}: {item.get('reason')}")
    return "\n".join(lines) + "\n"


def _run(command: list[str], *, cwd: Path) -> int:
    print("+ " + " ".join(command), flush=True)
    return subprocess.run(command, cwd=str(cwd), text=True).returncode


def build_paths(output_dir: Path) -> dict[str, Path]:
    return {
        "adoption_report": output_dir / "adoption.json",
        "ux_dir": output_dir / "ux",
        "ux_report": output_dir / "ux" / "rich-artifact-ux-smoke-report.json",
        "live_ux_dir": output_dir / "live-ux",
        "live_ux_report": output_dir / "live-ux" / "rich-document-live-ux-smoke-report.json",
        "summary_json": output_dir / "quality-summary.json",
        "summary_md": output_dir / "quality-summary.md",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="/tmp/yxdp2-rich-artifact-quality-pack")
    parser.add_argument("--api-base", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--frontend-base", default="http://127.0.0.1:3000")
    parser.add_argument("--user-id", default="default")
    parser.add_argument("--scenario", action="append", default=[], help="Scenario id to run; repeatable")
    parser.add_argument("--viewport", action="append", choices=["desktop", "mobile"], default=[], help="UX viewport; repeatable")
    parser.add_argument("--timeout-ms", type=int, default=30000)
    parser.add_argument("--include-live-document-ux", action="store_true", help="Run focused live document draft UX smoke")
    parser.add_argument("--live-timeout-ms", type=int, default=90000)
    parser.add_argument("--execute", action="store_true", help="Create real chat runs and capture browser screenshots")
    parser.add_argument("--require-passed", action="store_true", help="Exit non-zero if adoption or UX checks fail")
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    paths = build_paths(output_dir)
    viewports = args.viewport or ["desktop", "mobile"]

    if not args.execute:
        plan = {
            "schema_version": "yxdp2.rich_artifact_quality_pack.plan.v1",
            "output_dir": str(output_dir),
            "adoption_report": str(paths["adoption_report"]),
            "ux_report": str(paths["ux_report"]),
            "viewports": viewports,
            "scenarios": args.scenario,
            "include_live_document_ux": args.include_live_document_ux,
            "note": "Pass --execute to create real chat sessions and screenshots.",
        }
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0

    output_dir.mkdir(parents=True, exist_ok=True)
    adoption_cmd = [
        sys.executable,
        str(SCRIPTS / "rich_artifact_adoption_smoke.py"),
        "--execute",
        "--api-base",
        args.api_base,
        "--user-id",
        args.user_id,
        "--output",
        str(paths["adoption_report"]),
    ]
    for scenario in args.scenario:
        adoption_cmd.extend(["--scenario", scenario])
    adoption_code = _run(adoption_cmd, cwd=ROOT)

    ux_cmd = [
        sys.executable,
        str(SCRIPTS / "rich_artifact_ux_smoke.py"),
        "--adoption-report",
        str(paths["adoption_report"]),
        "--output-dir",
        str(paths["ux_dir"]),
        "--frontend-base",
        args.frontend_base,
        "--user-id",
        args.user_id,
        "--timeout-ms",
        str(args.timeout_ms),
        "--execute",
    ]
    for viewport in viewports:
        ux_cmd.extend(["--viewport", viewport])
    for scenario in args.scenario:
        ux_cmd.extend(["--scenario", scenario])
    ux_code = _run(ux_cmd, cwd=ROOT) if paths["adoption_report"].exists() else 1
    live_ux_code: int | None = None
    if args.include_live_document_ux:
        live_ux_cmd = [
            sys.executable,
            str(SCRIPTS / "rich_document_live_ux_smoke.py"),
            "--output-dir",
            str(paths["live_ux_dir"]),
            "--api-base",
            args.api_base,
            "--frontend-base",
            args.frontend_base,
            "--user-id",
            args.user_id,
            "--timeout-ms",
            str(args.live_timeout_ms),
            "--execute",
        ]
        for viewport in viewports:
            live_ux_cmd.extend(["--viewport", viewport])
        live_ux_code = _run(live_ux_cmd, cwd=ROOT)

    adoption_report = _json_load(paths["adoption_report"])
    ux_report = _json_load(paths["ux_report"]) if paths["ux_report"].exists() else None
    summary = build_quality_summary(
        output_dir=output_dir,
        adoption_report=adoption_report,
        ux_report=ux_report,
        adoption_report_path=paths["adoption_report"],
        ux_report_path=paths["ux_report"],
    )
    summary["commands"] = {
        "adoption_exit_code": adoption_code,
        "ux_exit_code": ux_code,
        "live_ux_exit_code": live_ux_code,
    }
    if args.include_live_document_ux:
        live_ux_report = _json_load(paths["live_ux_report"]) if paths["live_ux_report"].exists() else None
        live_ux_results = [item for item in (live_ux_report or {}).get("results") or [] if isinstance(item, dict)]
        live_ux_result_count = int((live_ux_report or {}).get("result_count") or len(live_ux_results))
        live_ux_passed_count = int((live_ux_report or {}).get("passed_count") or 0)
        live_ux_passed = live_ux_result_count > 0 and live_ux_passed_count == live_ux_result_count
        summary["passed"] = bool(summary.get("passed")) and live_ux_passed
        summary["artifacts"]["live_ux_report"] = str(paths["live_ux_report"])
        summary["live_document_ux"] = {
            "passed": live_ux_passed,
            "passed_count": live_ux_passed_count,
            "result_count": live_ux_result_count,
            "failed": [
                {
                    "scenario_id": str(item.get("scenario_id") or ""),
                    "viewport": str(item.get("viewport") or ""),
                    "reason": str(item.get("reason") or ""),
                    "session_id": str(item.get("session_id") or ""),
                }
                for item in live_ux_results
                if not item.get("passed")
            ],
        }
    _write_json(paths["summary_json"], summary)
    paths["summary_md"].write_text(render_markdown(summary), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.require_passed and not summary.get("passed"):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
