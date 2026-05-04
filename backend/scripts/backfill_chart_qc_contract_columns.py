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
LEGACY_NO_CATALOG = "__legacy_no_catalog__"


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


def _template_id_from_row(row: dict[str, Any], contract_id: str) -> str | None:
    report_template = _loads(row.get("report_template_json"))
    template_id = report_template.get("template_id") or report_template.get("report_template_id")
    if template_id:
        return str(template_id)
    if contract_id == "shandong_chart_qc_v1":
        return "shandong_chart_qc_v1"
    if contract_id in {"chart_qc_inpatient_v1", "chart_qc_inpatient_v2"}:
        return "chart_qc_inpatient_v1"
    return None


def _catalog_fields_from_row(row: dict[str, Any], contract_id: str) -> dict[str, str | None]:
    if contract_id in {"chart_qc_inpatient_v1", "shandong_chart_qc_v1"}:
        return {"catalog_id": LEGACY_NO_CATALOG, "catalog_version": None, "catalog_hash": None}

    authoring_meta = _loads(row.get("authoring_meta_json"))
    catalog_selection = authoring_meta.get("catalog_selection")
    if not isinstance(catalog_selection, dict):
        catalog_selection = _nested_get(authoring_meta, "preset_refs", "catalog_selection")
    if not isinstance(catalog_selection, dict):
        catalog_selection = {}

    catalog_id = catalog_selection.get("catalog_id") or _nested_get(authoring_meta, "preset_refs", "catalog_id")
    catalog_version = catalog_selection.get("catalog_version") or _nested_get(
        authoring_meta,
        "preset_refs",
        "catalog_version",
    )
    catalog_hash = catalog_selection.get("catalog_hash") or _nested_get(authoring_meta, "preset_refs", "catalog_hash")
    return {
        "catalog_id": str(catalog_id).strip() if catalog_id else None,
        "catalog_version": str(catalog_version).strip() if catalog_version else None,
        "catalog_hash": str(catalog_hash).strip() if catalog_hash else None,
    }


def resolve_metadata(row: dict[str, Any]) -> dict[str, str | None]:
    contract_id, source_path = resolve_contract(row)
    catalog_fields = _catalog_fields_from_row(row, contract_id)
    return {
        "facts_contract_id": contract_id,
        "catalog_id": catalog_fields["catalog_id"],
        "catalog_version": catalog_fields["catalog_version"],
        "catalog_hash": catalog_fields["catalog_hash"],
        "report_template_id": _template_id_from_row(row, contract_id),
        "source_path": source_path,
    }


def run_backfill(*, apply: bool, skill_version_id: str | None = None) -> dict[str, int]:
    init_pg_tables()
    engine = get_engine()
    summary = {"scanned": 0, "updated": 0, "unknown": 0}
    with engine.begin() as conn:
        where_clause = ""
        params: dict[str, str] = {}
        if skill_version_id:
            where_clause = "WHERE sv.skill_version_id = :skill_version_id"
            params["skill_version_id"] = skill_version_id
        rows = conn.execute(
            text(
                f"""
                SELECT sv.skill_version_id, sv.facts_contract_id, sv.catalog_id,
                       sv.catalog_version, sv.catalog_hash, sv.report_template_id,
                       sv.facts_contract_json, sv.report_template_json, sv.authoring_meta_json,
                       s.applicable_review_type
                  FROM skill_versions sv
                  JOIN skills s ON s.skill_id = sv.skill_id
                 {where_clause}
                 ORDER BY sv.created_at ASC, sv.skill_version_id ASC
                """
            ),
            params,
        ).mappings().all()

        for row in rows:
            summary["scanned"] += 1
            metadata = resolve_metadata(dict(row))
            resolved = metadata["facts_contract_id"]
            source_path = metadata["source_path"] or "unknown"
            if resolved == UNKNOWN_LEGACY_CONTRACT:
                summary["unknown"] += 1
            current_values = {
                "facts_contract_id": row.get("facts_contract_id"),
                "catalog_id": row.get("catalog_id"),
                "catalog_version": row.get("catalog_version"),
                "catalog_hash": row.get("catalog_hash"),
                "report_template_id": row.get("report_template_id"),
            }
            should_update = any(
                (current_values[key] or None) != (metadata[key] or None)
                for key in ("facts_contract_id", "catalog_id", "catalog_version", "catalog_hash", "report_template_id")
            )
            if should_update:
                summary["updated"] += 1
            print(
                "\t".join(
                    [
                        str(row["skill_version_id"]),
                        str(row.get("applicable_review_type") or ""),
                        str(current_values.get("facts_contract_id") or ""),
                        resolved,
                        str(metadata.get("catalog_id") or ""),
                        str(metadata.get("catalog_version") or ""),
                        str(metadata.get("catalog_hash") or ""),
                        str(metadata.get("report_template_id") or ""),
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
                           SET facts_contract_id = :facts_contract_id,
                               catalog_id = :catalog_id,
                               catalog_version = :catalog_version,
                               catalog_hash = :catalog_hash,
                               report_template_id = :report_template_id
                         WHERE skill_version_id = :skill_version_id
                        """
                    ),
                    {
                        "facts_contract_id": metadata["facts_contract_id"],
                        "catalog_id": metadata["catalog_id"],
                        "catalog_version": metadata["catalog_version"],
                        "catalog_hash": metadata["catalog_hash"],
                        "report_template_id": metadata["report_template_id"],
                        "skill_version_id": row["skill_version_id"],
                    },
                )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Write updates. Default is dry-run.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Dry-run and exit non-zero if any row still needs backfill or resolves to an unknown contract.",
    )
    parser.add_argument("--skill-version-id", default=None)
    args = parser.parse_args()
    if args.apply and args.check:
        parser.error("--apply and --check cannot be used together")
    summary = run_backfill(apply=bool(args.apply), skill_version_id=args.skill_version_id)
    mode = "apply" if args.apply else "check" if args.check else "dry-run"
    print(f"{mode} summary: {summary}")
    if args.check and (summary.get("updated", 0) or summary.get("unknown", 0)):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
