#!/usr/bin/env python3
"""Backfill skill_versions contract/catalog columns for Chart QC v2 rollout.

Default mode is dry-run. Pass --apply to write updates.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database_pg import get_engine, init_pg_tables  # noqa: E402
from app.services.skill_normalizer.registry import get_review_type_entry  # noqa: E402

KNOWN_CONTRACT_IDS = {
    "chart_qc_inpatient_v1",
    "chart_qc_inpatient_v2",
    "shandong_chart_qc_v1",
    "generic_clinical_facts_contract_v1",
}
UNKNOWN_LEGACY_CONTRACT = "__unknown_legacy_contract__"


def _loads(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _nested_get(payload: dict[str, Any], *path: str) -> Any:
    current: Any = payload
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _registry_default_contract(review_type: str | None) -> str | None:
    entry = get_review_type_entry(str(review_type or "").strip())
    contract_id = getattr(entry, "facts_contract_id", None)
    return str(contract_id) if contract_id else None


def resolve_contract(row: dict[str, Any]) -> tuple[str, str]:
    facts_contract = _loads(row.get("facts_contract_json"))
    contract_id = facts_contract.get("contract_id")
    if contract_id and str(contract_id) in KNOWN_CONTRACT_IDS:
        return str(contract_id), "facts_contract_json.contract_id"

    report_template = _loads(row.get("report_template_json"))
    if report_template.get("template_id") == "shandong_chart_qc_v1":
        return "shandong_chart_qc_v1", "report_template_json.template_id"

    authoring_meta = _loads(row.get("authoring_meta_json"))
    preset_contract = _nested_get(authoring_meta, "preset_refs", "facts_contract_id")
    if preset_contract and str(preset_contract) in KNOWN_CONTRACT_IDS:
        return str(preset_contract), "authoring_meta_json.preset_refs.facts_contract_id"

    registry_default = _registry_default_contract(row.get("applicable_review_type"))
    if registry_default:
        return registry_default, "registry.default_facts_contract"

    return UNKNOWN_LEGACY_CONTRACT, "unknown"


def run_backfill(*, apply: bool, skill_version_id: str | None = None) -> dict[str, int]:
    init_pg_tables()
    engine = get_engine()
    summary = {"scanned": 0, "updated": 0, "unknown": 0}
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                """
                SELECT sv.skill_version_id, sv.facts_contract_id, sv.facts_contract_json,
                       sv.report_template_json, sv.authoring_meta_json,
                       s.applicable_review_type
                  FROM skill_versions sv
                  JOIN skills s ON s.skill_id = sv.skill_id
                 WHERE (:skill_version_id IS NULL OR sv.skill_version_id = :skill_version_id)
                 ORDER BY sv.created_at ASC, sv.skill_version_id ASC
                """
            ),
            {"skill_version_id": skill_version_id},
        ).mappings().all()

        for row in rows:
            summary["scanned"] += 1
            resolved, source_path = resolve_contract(dict(row))
            if resolved == UNKNOWN_LEGACY_CONTRACT:
                summary["unknown"] += 1
            current = row.get("facts_contract_id")
            should_update = current != resolved
            if should_update:
                summary["updated"] += 1
            print(
                "\t".join(
                    [
                        str(row["skill_version_id"]),
                        str(row.get("applicable_review_type") or ""),
                        str(current or ""),
                        resolved,
                        source_path,
                        "update" if should_update else "skip",
                    ]
                )
            )
            if apply and should_update:
                conn.execute(
                    text(
                        """
                        UPDATE skill_versions
                           SET facts_contract_id = :facts_contract_id
                         WHERE skill_version_id = :skill_version_id
                        """
                    ),
                    {
                        "facts_contract_id": resolved,
                        "skill_version_id": row["skill_version_id"],
                    },
                )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Write updates. Default is dry-run.")
    parser.add_argument("--skill-version-id", default=None)
    args = parser.parse_args()
    summary = run_backfill(apply=bool(args.apply), skill_version_id=args.skill_version_id)
    mode = "apply" if args.apply else "dry-run"
    print(f"{mode} summary: {summary}")


if __name__ == "__main__":
    main()
