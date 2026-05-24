#!/usr/bin/env python3
"""Run the full sanitized Medication Order Safety pilot closeout chain.

This orchestrator runs batch preflight, acceptance, outcome matrix, operations
pack, candidate smoke, synthetic pilot smoke, artifact guard, and current-status
index. Local manifest paths are never emitted in output artifacts.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


from scripts.medication_order_safety_batch_preflight import (  # noqa: E402
    MANUAL_CONTEXT_ALLOW,
    MANUAL_CONTEXT_SOURCE_ONLY,
    _load_manifest,
    build_batch_preflight_report,
    write_outputs as write_batch_outputs,
)
from scripts.medication_order_safety_pilot_acceptance import (  # noqa: E402
    build_acceptance_report,
    write_outputs as write_acceptance_outputs,
)
from scripts.medication_order_safety_pilot_artifact_guard import (  # noqa: E402
    build_artifact_guard_report,
    write_outputs as write_guard_outputs,
)
from scripts.medication_order_safety_pilot_candidate_smoke import (  # noqa: E402
    build_candidate_smoke_report,
    write_outputs as write_candidate_outputs,
)
from scripts.medication_order_safety_pilot_current_status import (  # noqa: E402
    build_current_status_report,
    write_outputs as write_current_status_outputs,
)
from scripts.medication_order_safety_pilot_operations_pack import (  # noqa: E402
    build_operations_pack,
    write_outputs as write_operations_outputs,
)
from scripts.medication_order_safety_pilot_outcome_matrix import (  # noqa: E402
    build_outcome_matrix,
    write_outputs as write_outcome_outputs,
)
from scripts.medication_order_safety_pilot_smoke import run_scenarios  # noqa: E402
from scripts.medication_order_safety_pilot_source_backed_closeout import (  # noqa: E402
    build_source_backed_closeout_report,
    write_outputs as write_source_backed_closeout_outputs,
)


PILOT_SMOKE_SCENARIOS = [
    "missing_context",
    "disallowed_pass",
    "renal_missingness",
    "order_subset_issue",
    "source_backed_issue",
]


def _output_prefix(base: str, suffix: str) -> Path:
    return REPO_ROOT / f"{base}-{suffix}"


def _write_pilot_smoke(report: dict[str, Any], output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output_path


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def run_closeout(
    *,
    manifest_path: Path,
    output_prefix_base: str,
    parse_strategy: str,
    allow_external_llm: bool,
    manual_context_mode: str = MANUAL_CONTEXT_ALLOW,
) -> dict[str, Any]:
    manifest_path = manifest_path.expanduser().resolve(strict=False)
    manifest = _load_manifest(manifest_path)
    written_paths: list[Path] = []

    batch_report = build_batch_preflight_report(
        manifest,
        manifest_base_dir=manifest_path.parent,
        parse_strategy=parse_strategy,
        allow_external_llm=allow_external_llm,
        manual_context_mode=manual_context_mode,
    )
    written_paths.extend(write_batch_outputs(batch_report, _output_prefix(output_prefix_base, "batch-preflight")))

    acceptance_report = build_acceptance_report(batch_report)
    written_paths.extend(write_acceptance_outputs(acceptance_report, _output_prefix(output_prefix_base, "acceptance")))

    outcome_report = build_outcome_matrix(batch_report)
    written_paths.extend(write_outcome_outputs(outcome_report, _output_prefix(output_prefix_base, "outcome-matrix")))

    operations_report = build_operations_pack(acceptance_report, outcome_report)
    written_paths.extend(write_operations_outputs(operations_report, _output_prefix(output_prefix_base, "operations-pack")))

    candidate_report = build_candidate_smoke_report(
        manifest,
        operations_report,
        manifest_base_dir=manifest_path.parent,
        parse_strategy=parse_strategy,
        allow_external_llm=allow_external_llm,
        manual_context_mode=manual_context_mode,
    )
    written_paths.extend(write_candidate_outputs(candidate_report, _output_prefix(output_prefix_base, "candidate-smoke")))

    pilot_smoke_report = run_scenarios(PILOT_SMOKE_SCENARIOS)
    pilot_smoke_path = _write_pilot_smoke(pilot_smoke_report, _output_prefix(output_prefix_base, "pilot-smoke").with_suffix(".json"))
    written_paths.append(pilot_smoke_path)

    guard_report = build_artifact_guard_report(written_paths)
    written_paths.extend(write_guard_outputs(guard_report, _output_prefix(output_prefix_base, "artifact-guard")))

    current_status_report = build_current_status_report(
        batch=batch_report,
        acceptance=acceptance_report,
        outcome=outcome_report,
        operations=operations_report,
        candidate_smoke=candidate_report,
        pilot_smoke=pilot_smoke_report,
        artifact_guard=guard_report,
    )
    written_paths.extend(
        write_current_status_outputs(current_status_report, _output_prefix(output_prefix_base, "current-status"))
    )

    source_backed_closeout_report = build_source_backed_closeout_report(
        batch=batch_report,
        acceptance=acceptance_report,
        outcome=outcome_report,
        operations=operations_report,
        candidate_smoke=candidate_report,
        pilot_smoke=pilot_smoke_report,
        current_status=current_status_report,
        artifact_guard=guard_report,
    )
    written_paths.extend(
        write_source_backed_closeout_outputs(
            source_backed_closeout_report,
            _output_prefix(output_prefix_base, "source-backed-closeout"),
        )
    )

    return {
        "current_status": current_status_report,
        "source_backed_closeout": source_backed_closeout_report,
        "written_paths": written_paths,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True, help="Local batch manifest. The path is never emitted.")
    parser.add_argument(
        "--parse-strategy",
        default="force_vlm_ocr",
        choices=["fast", "vlm_ocr", "force_vlm_ocr"],
        help="PDF parse strategy. Default force_vlm_ocr requires a configured OCR adapter; pass fast for offline pilots.",
    )
    parser.add_argument(
        "--allow-external-llm",
        action="store_true",
        help="Allow configured external LLM calls. Default keeps the chain in mock-LLM mode.",
    )
    parser.add_argument(
        "--source-backed-only",
        action="store_true",
        help="Ignore manifest manual-context sidecars and evaluate only source-backed PDF facts.",
    )
    parser.add_argument(
        "--output-prefix-base",
        default=f"tasks/medication-order-safety-pilot-closeout-{date.today().isoformat()}",
        help="Base output path prefix. Stage suffixes are appended before .json/.md.",
    )
    parser.add_argument("--print-json", action="store_true", help="Print the sanitized current-status JSON to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    result = run_closeout(
        manifest_path=args.manifest,
        output_prefix_base=str(args.output_prefix_base),
        parse_strategy=str(args.parse_strategy or "force_vlm_ocr"),
        allow_external_llm=bool(args.allow_external_llm),
        manual_context_mode=MANUAL_CONTEXT_SOURCE_ONLY if args.source_backed_only else MANUAL_CONTEXT_ALLOW,
    )
    current_status = result["current_status"]
    if args.print_json:
        print(json.dumps(current_status, ensure_ascii=False, indent=2))
    else:
        for path in result["written_paths"]:
            print(f"Wrote {_display_path(path)}")
    return 0 if current_status.get("decision", {}).get("ready_for_pilot_smoke") else 1


if __name__ == "__main__":
    raise SystemExit(main())
