#!/usr/bin/env python3
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.deep_agent_tool_runtime_service import _build_document_runtime_prewarm as build_tool_runtime_prewarm
from app.services.general_agent_runtime_service import _build_document_runtime_prewarm as build_code_block_prewarm
from app.services.skill_authoring_service import resolve_skill_authoring_bundle
from scripts.eval_chart_qc_field_hints import _load_manifest

_DEFAULT_MANIFEST_PATH = _BACKEND_DIR / "tests" / "fixtures" / "chart_qc_field_eval" / "sample_manifest.json"


def _materialize_input_dir(parsed_text_path: Path) -> Path:
    runtime_root = Path(tempfile.mkdtemp(prefix="chart-qc-field-acceptance-"))
    input_dir = runtime_root / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(parsed_text_path, input_dir / parsed_text_path.name)
    return input_dir


def run_acceptance(path: str | Path | None = None) -> dict[str, Any]:
    manifest = _load_manifest(path or _DEFAULT_MANIFEST_PATH)
    manifest_path = Path(str(manifest.pop("_manifest_path")))
    fixture_root = manifest_path.parent
    authoring_bundle = resolve_skill_authoring_bundle(
        review_type="chart_qc_case_review",
        capability_type="chart_qc",
        fill_missing=True,
    )

    samples: list[dict[str, Any]] = []
    passed_count = 0

    for sample in manifest.get("samples") or []:
        parsed_text_path = (fixture_root / str(sample.get("parsed_text") or "")).resolve()
        input_dir = _materialize_input_dir(parsed_text_path)
        runtime_root = input_dir.parent
        base_version_meta = {
            "capability_type": "chart_qc",
            "applicable_review_type": "chart_qc_case_review",
            "authoring_bundle": authoring_bundle,
        }
        tool_prewarm = build_tool_runtime_prewarm(dict(base_version_meta), input_dir)
        code_block_prewarm = build_code_block_prewarm(dict(base_version_meta), input_dir)

        failures: list[str] = []
        sample_pass = True
        expected_fail_ids = sorted(str(item) for item in (sample.get("expected_high_confidence_fail_ids") or []))

        if not tool_prewarm or not code_block_prewarm:
            sample_pass = False
            failures.append("runtime prewarm returned empty bundle")
        else:
            tool_summary = tool_prewarm.get("field_check_summary") or {}
            code_block_summary = code_block_prewarm.get("field_check_summary") or {}
            if tool_summary != code_block_summary:
                sample_pass = False
                failures.append("tool_runtime and code_block field_check_summary diverged")

            actual_fail_ids = sorted(str(item) for item in (tool_summary.get("suggested_fail_item_ids") or []))
            if actual_fail_ids != expected_fail_ids:
                sample_pass = False
                failures.append(f"high_confidence_fail_ids={actual_fail_ids}, expected {expected_fail_ids}")

            tool_paths = set(tool_prewarm.get("paths") or [])
            code_block_paths = set(code_block_prewarm.get("paths") or [])
            if "/work/field_check_summary.json" not in tool_paths or "/work/field_check_summary.json" not in code_block_paths:
                sample_pass = False
                failures.append("field_check_summary.json not prewarmed in both runtimes")

        if sample_pass:
            passed_count += 1

        samples.append(
            {
                "sample_id": str(sample.get("sample_id") or ""),
                "passed": sample_pass,
                "failures": failures,
            }
        )
        shutil.rmtree(runtime_root, ignore_errors=True)

    return {
        "manifest": str(manifest_path),
        "sample_count": len(samples),
        "passed_count": passed_count,
        "failed_count": len(samples) - passed_count,
        "samples": samples,
    }


def main(argv: list[str] | None = None) -> int:
    args = list(argv or sys.argv[1:])
    report = run_acceptance(args[0] if args else None)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if int(report.get("failed_count") or 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
