#!/usr/bin/env python3
from __future__ import annotations
import patient_db
import rule_db
from appeal_utils import RULE_DB_PATH, WORK_DIR, load_json, open_ro, runtime_path_to_local, write_json


def main() -> int:
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    if ctx.get("source_kind") != "structured":
        write_json(WORK_DIR / "rule_matches.json", {"items": [], "matched_item_count": 0, "skipped": "non_structured"})
        return 0
    enc = open_ro(runtime_path_to_local(ctx["enc_db_path"]))
    rule = open_ro(RULE_DB_PATH)
    region = ctx.get("region")

    items, matched = [], 0
    for it in patient_db.iter_billed_items(enc):  # 已按 mi_code 去重
        rules = rule_db.applicable_rules(rule, it["mi_code"], region)
        if not rules:
            continue
        meta = rule_db.item_meta(rule, it["mi_code"], region) or {}
        items.append({
            "mi_code": it["mi_code"],
            "item_name": it["item_name"],
            "surcharge_type": meta.get("surcharge_type", 0),
            "surcharge_types": sorted(rule_db.surcharge_types(rule, it["mi_code"])),
            "rules": rules,
        })
        matched += 1
    write_json(WORK_DIR / "rule_matches.json", {"items": items, "matched_item_count": matched})
    print(f"wrote {WORK_DIR / 'rule_matches.json'} matched={matched}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
