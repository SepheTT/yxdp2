#!/usr/bin/env python3
"""Validate ppi_single_agentic_findings_v1 result JSON."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


ALLOWED_STATUSES = {
    "reasonable",
    "needs_review",
    "unreasonable",
    "insufficient_info",
    "blocked",
}
NON_PASS_STATUSES = {"needs_review", "unreasonable"}
ALLOWED_DIMENSIONS = {
    "indication",
    "drug_selection",
    "dose_frequency_route_duration",
    "administration",
    "ddi",
    "contraindication",
    "special_population",
    "duplicate_therapy",
    "insufficient_info",
}


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_evidence(path: str, evidence: Any, require_source_evidence: bool, errors: list[str]) -> None:
    if not isinstance(evidence, list):
        errors.append(f"{path}.evidence must be a list")
        return
    if require_source_evidence and not evidence:
        errors.append(f"{path}.evidence is required for non-pass findings")
        return

    source_backed = 0
    for idx, item in enumerate(evidence):
        item_path = f"{path}.evidence[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{item_path} must be an object")
            continue
        # Reject a raw, unresolved 翻书 lead dumped as evidence. A lead object carries
        # channel / lead_id at the TOP level (provenance.channel is the nested form); resolved
        # evidence carries provenance.resolved_from_lead_id instead, never a top-level lead_id.
        # Lightweight local guard; the "proven via resolve/tool trace" hard gate stays for A4 (G6).
        provenance = item.get("provenance")
        prov_channel = provenance.get("channel") if isinstance(provenance, dict) else None
        if (
            item.get("channel") == "search_kb_lead"
            or prov_channel == "search_kb_lead"
            or "lead_id" in item
        ):
            errors.append(f"{item_path} looks like an unresolved search_kb_lead; resolve via resolve-lead before citing")
            continue
        source_type = item.get("source_type")
        is_table_cell = source_type == "table_cell"
        has_title = _is_text(item.get("doc_title"))
        has_quote = _is_text(item.get("quote_text"))
        has_raw_value = _is_text(item.get("raw_value"))

        if is_table_cell:
            if not (has_quote or has_raw_value):
                errors.append(f"{item_path}.quote_text or raw_value is required for table_cell evidence")
        elif has_title or has_quote:
            if not has_title:
                errors.append(f"{item_path}.doc_title is required when quote_text is present")
            if not has_quote:
                errors.append(f"{item_path}.quote_text is required when doc_title is present")
            if has_title and has_quote:
                source_backed += 1
        if not (has_title or has_quote or has_raw_value):
            errors.append(f"{item_path} is an empty evidence shell")

    if require_source_evidence and source_backed == 0:
        errors.append(f"{path}.evidence must include at least one source-backed citation")


def validate(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["result must be a JSON object"]
    if data.get("schema_version") != "ppi_single_agentic_findings_v1":
        errors.append("schema_version must be ppi_single_agentic_findings_v1")
    records = data.get("records")
    if not isinstance(records, list):
        errors.append("records must be a list")
        return errors

    for r_idx, record in enumerate(records):
        r_path = f"records[{r_idx}]"
        if not isinstance(record, dict):
            errors.append(f"{r_path} must be an object")
            continue
        if not _is_text(record.get("record_id")):
            errors.append(f"{r_path}.record_id is required")
        findings = record.get("findings")
        if not isinstance(findings, list):
            errors.append(f"{r_path}.findings must be a list")
            continue
        for f_idx, finding in enumerate(findings):
            f_path = f"{r_path}.findings[{f_idx}]"
            if not isinstance(finding, dict):
                errors.append(f"{f_path} must be an object")
                continue
            if not _is_text(finding.get("finding_id")):
                errors.append(f"{f_path}.finding_id is required")
            dimension = finding.get("dimension")
            if dimension not in ALLOWED_DIMENSIONS:
                errors.append(f"{f_path}.dimension must be one of {sorted(ALLOWED_DIMENSIONS)}")
            status = finding.get("status")
            if status not in ALLOWED_STATUSES:
                errors.append(f"{f_path}.status must be one of {sorted(ALLOWED_STATUSES)}")
            if not _is_text(finding.get("conclusion")):
                errors.append(f"{f_path}.conclusion is required")
            if status not in {"insufficient_info", "blocked"} and not _is_text(finding.get("reasoning")):
                errors.append(f"{f_path}.reasoning is required")
            _validate_evidence(
                f_path,
                finding.get("evidence"),
                status in NON_PASS_STATUSES,
                errors,
            )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    args = parser.parse_args()
    errors = validate(_load(args.input))
    result = {"ok": not errors, "errors": errors}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
