#!/usr/bin/env python3
from __future__ import annotations
import patient_db
from appeal_utils import DEFAULT_REGION, WORK_DIR, display_path, ensure_dirs, find_enc_sqlite, open_ro, write_json


def main() -> int:
    ensure_dirs()
    enc = find_enc_sqlite()
    if enc is None:
        write_json(WORK_DIR / "audit_context.json", {"source_kind": "none", "error": "no_enc_sqlite"})
        return 2
    conn = open_ro(enc)
    encounter = patient_db.get_encounter(conn)
    ctx = {
        "source_kind": "structured",
        "capabilities": {"rule_match": True, "deterministic_eval": True},
        "enc_db_path": display_path(enc),
        "encounter_id": encounter.get("encounter_id"),
        "encounter_type": encounter.get("encounter_type"),
        "demographics": patient_db.get_demographics(conn),
        "region": DEFAULT_REGION,
        "mode": "self_audit",
    }
    write_json(WORK_DIR / "audit_context.json", ctx)
    print(f"wrote {WORK_DIR / 'audit_context.json'} source=structured mode=self_audit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
