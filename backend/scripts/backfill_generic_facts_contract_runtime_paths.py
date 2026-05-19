"""Backfill persisted generic facts contracts to current runtime fact paths.

This repairs old copies of `generic_clinical_facts_contract_v1` embedded in
skill_versions.facts_contract_json / authoring_bundle_json. It does not add new
patient facts or change extraction behavior.
"""
from __future__ import annotations

import argparse
import copy
import json
from typing import Any

from app.core.database import dumps_json, execute, fetch_all, get_conn, init_pool
from app.services.skill_authoring_service import load_facts_contract_preset

GENERIC_CONTRACT_ID = "generic_clinical_facts_contract_v1"


def _current_generic_contract() -> dict[str, Any]:
    return load_facts_contract_preset(GENERIC_CONTRACT_ID)


def _replace_generic_contracts(payload: Any, replacement: dict[str, Any]) -> tuple[Any, bool]:
    if isinstance(payload, dict):
        if str(payload.get("contract_id") or "").strip() == GENERIC_CONTRACT_ID:
            merged = dict(payload)
            for key, value in replacement.items():
                merged[key] = copy.deepcopy(value)
            return merged, merged != payload
        changed = False
        next_payload: dict[str, Any] = {}
        for key, value in payload.items():
            next_value, item_changed = _replace_generic_contracts(value, replacement)
            changed = changed or item_changed
            next_payload[key] = next_value
        return next_payload, changed
    if isinstance(payload, list):
        changed = False
        next_payload: list[Any] = []
        for value in payload:
            next_value, item_changed = _replace_generic_contracts(value, replacement)
            changed = changed or item_changed
            next_payload.append(next_value)
        return next_payload, changed
    return payload, False


def _loads_json(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    return json.loads(text)


def backfill(*, apply: bool) -> int:
    replacement = _current_generic_contract()
    init_pool()
    updated = 0
    with get_conn() as conn:
        rows = fetch_all(
            conn,
            """
            SELECT skill_version_id, facts_contract_json, authoring_bundle_json
            FROM skill_versions
            WHERE facts_contract_json LIKE %s
               OR authoring_bundle_json LIKE %s
            """,
            (f"%{GENERIC_CONTRACT_ID}%", f"%{GENERIC_CONTRACT_ID}%"),
        )
        for row in rows:
            version_id = str(row["skill_version_id"])
            updates: dict[str, str] = {}
            for column in ("facts_contract_json", "authoring_bundle_json"):
                raw = row.get(column)
                try:
                    payload = _loads_json(raw)
                except json.JSONDecodeError:
                    continue
                next_payload, changed = _replace_generic_contracts(payload, replacement)
                if changed:
                    updates[column] = dumps_json(next_payload)
            if not updates:
                continue
            updated += 1
            print(f"{'update' if apply else 'would update'} {version_id}: {', '.join(sorted(updates))}")
            if apply:
                assignments = ", ".join(f"{column} = %s" for column in updates)
                execute(
                    conn,
                    f"UPDATE skill_versions SET {assignments} WHERE skill_version_id = %s",
                    tuple(updates.values()) + (version_id,),
                )
        if apply:
            conn.commit()
    return updated


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Write updates. Omit for dry-run.")
    args = parser.parse_args()
    count = backfill(apply=bool(args.apply))
    print(f"{'updated' if args.apply else 'would update'} {count} skill_versions")


if __name__ == "__main__":
    main()
