#!/usr/bin/env python3
"""Run a local PDF through Medication Order Safety v0 readiness closure.

The script is intentionally sanitized. It runs parse/chunk/patient-fact
extraction, then emits only readiness counts and non-PHI execution metadata.
It never writes raw PDF text, patient identifiers, input filenames, drug names,
lab names, quotes, or raw values to the output artifact.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


from scripts.medication_order_safety_real_case_readiness import (  # noqa: E402
    ORDER_CP_ID,
    RENAL_CP_ID,
    build_readiness_report,
)


def _runtime_imports() -> tuple[Any, Any, Any]:
    from app.core.config import reset_runtime_caches
    from app.graph.nodes.chunk_and_index import chunk_and_index
    from app.graph.nodes.extract_patient_facts import extract_patient_facts
    from app.graph.nodes.parse_pdf import parse_pdf

    reset_runtime_caches()
    return parse_pdf, chunk_and_index, extract_patient_facts


def _base_state(case_pdf: Path, *, upload_filename: str, parse_strategy: str) -> dict[str, Any]:
    return {
        "run_id": "local-medication-order-safety-real-case-closure",
        "case_id": "local-sanitized-case",
        "user_id": "local-script",
        "review_types": ["medication_order_safety_review"],
        "product_id": "medication_order_safety_case_review",
        "runtime_adapter": "clinical_case",
        "runtime_options": {"_parse_strategy": parse_strategy},
        "patient_context": {
            "manual_notes": "",
            "chief_complaint": "",
            "known_allergies": "",
            "comorbidities": [],
        },
        "files": [
            {
                "file_id": "local-sanitized-file",
                "file_order": 1,
                "original_name": upload_filename,
                "stored_path": str(case_pdf),
                "storage_backend": "local",
            }
        ],
        "case_basic": {},
        "llm_events": [],
        "flags": {},
        "errors": [],
        "warnings": [],
    }


def _safe_issue_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items or []:
        node = str(item.get("node") or "unknown").strip() or "unknown"
        counts[node] = counts.get(node, 0) + 1
    return dict(sorted(counts.items()))


def build_closure_report_from_state(
    state: dict[str, Any],
    *,
    allow_external_llm: bool,
    parse_strategy: str,
) -> dict[str, Any]:
    patient_facts = state.get("patient_facts") if isinstance(state.get("patient_facts"), dict) else {}
    readiness = build_readiness_report([patient_facts] if patient_facts else [])
    order_status = (
        ((readiness.get("cases") or [{}])[0].get("checkpoint_readiness") or {}).get(ORDER_CP_ID) or {}
    ).get("expected_status")
    renal_status = (
        ((readiness.get("cases") or [{}])[0].get("checkpoint_readiness") or {}).get(RENAL_CP_ID) or {}
    ).get("expected_status")
    return {
        "schema_version": "medication_order_safety_real_case_closure/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input": {
            "source_kind": "local_pdf",
            "input_path_omitted": True,
            "input_filename_omitted": True,
            "upload_filename_sanitized": True,
            "raw_pdf_not_committed": True,
        },
        "runtime": {
            "parse_strategy": parse_strategy,
            "external_llm_allowed": bool(allow_external_llm),
            "default_mode": "mock_llm_no_external_call" if not allow_external_llm else "external_llm_allowed_by_user",
        },
        "extraction_summary": {
            "parse_error_count": len(state.get("errors") or []),
            "parse_warning_count": len(state.get("warnings") or []),
            "parse_error_nodes": _safe_issue_counts(state.get("errors") or []),
            "parse_warning_nodes": _safe_issue_counts(state.get("warnings") or []),
            "parsed_text_chars": len(str(state.get("parsed_text") or "")),
            "parsed_page_count": len(state.get("parsed_pages") or []),
            "chunk_count": len(state.get("chunks") or []),
            "llm_event_count": len(state.get("llm_events") or []),
            "patient_facts_present": bool(patient_facts),
            "raw_text_omitted": True,
            "raw_values_omitted": True,
        },
        "checkpoint_summary": {
            ORDER_CP_ID: order_status,
            RENAL_CP_ID: renal_status,
        },
        "readiness": readiness,
        "scope_note": (
            "Real-case pilot closure preflight only; no new L1 fields, graph branch, reasoning_mode, "
            "deterministic engine, PPI full review, DDI review, or clinical validation claim."
        ),
        "privacy_note": (
            "Output intentionally omits patient identifiers, input filenames, drug names, lab names, "
            "source excerpts, original document contents, and original measurement/order values."
        ),
    }


def run_pdf_closure(
    case_pdf: Path,
    *,
    upload_filename: str,
    parse_strategy: str,
    allow_external_llm: bool,
) -> dict[str, Any]:
    if not case_pdf.is_file():
        raise FileNotFoundError(f"case PDF not found: {case_pdf}")
    if not allow_external_llm:
        os.environ["LLM_MOCK_MODE"] = "true"
        os.environ["MODEL_REGISTRY_ENABLED"] = "false"

    parse_pdf, chunk_and_index, extract_patient_facts = _runtime_imports()
    state = _base_state(case_pdf, upload_filename=upload_filename, parse_strategy=parse_strategy)
    state = parse_pdf(state)
    if not state.get("errors"):
        state = chunk_and_index(state)
        state = extract_patient_facts(state)
    return build_closure_report_from_state(
        state,
        allow_external_llm=allow_external_llm,
        parse_strategy=parse_strategy,
    )


def render_markdown(report: dict[str, Any]) -> str:
    readiness = report.get("readiness") if isinstance(report.get("readiness"), dict) else {}
    extraction = report.get("extraction_summary") or {}
    checkpoint_summary = report.get("checkpoint_summary") or {}
    lines = [
        "# Medication Order Safety v0 Real-Case Closure",
        "",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Default mode: `{(report.get('runtime') or {}).get('default_mode')}`",
        f"- Parsed text chars: `{extraction.get('parsed_text_chars')}`",
        f"- Parsed pages: `{extraction.get('parsed_page_count')}`",
        f"- Chunks: `{extraction.get('chunk_count')}`",
        f"- LLM events: `{extraction.get('llm_event_count')}`",
        f"- Parse errors: `{extraction.get('parse_error_count')}`",
        f"- Parse warnings: `{extraction.get('parse_warning_count')}`",
        "",
        "## Checkpoint Summary",
        "",
    ]
    for checkpoint_id in (ORDER_CP_ID, RENAL_CP_ID):
        lines.append(f"- `{checkpoint_id}`: `{checkpoint_summary.get(checkpoint_id)}`")
    lines.extend(["", "## Launch-Fact Coverage", "", "| Fact proxy | Cases | Percent |", "| --- | ---: | ---: |"])
    for key, value in sorted((readiness.get("coverage") or {}).items()):
        item = value if isinstance(value, dict) else {}
        lines.append(f"| `{key}` | {int(item.get('cases') or 0)} | {float(item.get('percent') or 0):.2f}% |")
    lines.extend(["", "## Sanitized Counts", ""])
    for item in readiness.get("cases") or []:
        counts = item.get("counts") or {}
        lines.append(
            f"- Case `{item.get('case_index')}`: orders=`{counts.get('medication_orders')}`, "
            f"complete_source_backed_orders=`{counts.get('complete_source_backed_orders')}`, "
            f"key_labs=`{counts.get('key_labs')}`, "
            f"source_backed_renal_labs=`{counts.get('source_backed_renal_labs')}`"
        )
    lines.extend(["", "## Readiness Reasons", ""])
    for checkpoint_id, counts in (readiness.get("checkpoint_reason_counts") or {}).items():
        lines.append(f"### `{checkpoint_id}`")
        if counts:
            for reason, count in sorted(counts.items()):
                lines.append(f"- `{reason}`: `{count}`")
        else:
            lines.append("- None.")
        lines.append("")
    lines.extend(
        [
            "## Scope",
            "",
            str(report.get("scope_note") or ""),
            "",
            f"Privacy: {report.get('privacy_note')}",
        ]
    )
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
    parser.add_argument("--case-pdf", type=Path, required=True, help="Local PDF to parse. The path is never emitted.")
    parser.add_argument(
        "--upload-filename",
        default="medication-order-safety-real-case.pdf",
        help="Sanitized filename passed into the parser. The value is not emitted.",
    )
    parser.add_argument("--parse-strategy", default="legacy", choices=["legacy", "docling"], help="PDF parse strategy.")
    parser.add_argument(
        "--allow-external-llm",
        action="store_true",
        help="Allow configured external LLM calls. Default forces LLM_MOCK_MODE=true.",
    )
    parser.add_argument(
        "--output-prefix",
        default=f"tasks/medication-order-safety-real-case-closure-{date.today().isoformat()}",
        help="Output path prefix. The script writes .json and .md files.",
    )
    parser.add_argument("--print-json", action="store_true", help="Also print the sanitized JSON report to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    report = run_pdf_closure(
        args.case_pdf.expanduser().resolve(strict=False),
        upload_filename=str(args.upload_filename or "medication-order-safety-real-case.pdf"),
        parse_strategy=str(args.parse_strategy or "legacy"),
        allow_external_llm=bool(args.allow_external_llm),
    )
    json_path, md_path = write_outputs(report, REPO_ROOT / args.output_prefix)
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"Wrote {_display_path(json_path)}")
        print(f"Wrote {_display_path(md_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
