#!/usr/bin/env python3
from __future__ import annotations
import patient_db
from appeal_utils import WORK_DIR, extract_keywords, load_json, open_ro, runtime_path_to_local, write_json

NEEDS_EVIDENCE = {"confirmed", "needs_review", "needs_clinical_review"}


def main() -> int:
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    evals = load_json(WORK_DIR / "evaluations.json", {})
    if ctx.get("source_kind") != "structured":
        write_json(WORK_DIR / "evidence_candidates.json", {"items": [], "skipped": "non_structured"})
        return 0
    enc = open_ro(runtime_path_to_local(ctx["enc_db_path"]))

    out = []
    for it in evals.get("items", []):
        need = [e for e in it["evaluations"] if e["status"] in NEEDS_EVIDENCE]
        if not need:
            continue
        rows = patient_db.evidence_for_item(enc, it["mi_code"], extract_keywords(it["item_name"]), limit=20)
        candidates = [{
            "evidence_id": r["evidence_id"],
            "evidence_type": r["chunk_type"],
            "location": f"{r['source_table']}:{r['evidence_id']}",
            "excerpt": (r["chunk_text"] or "")[:500],
        } for r in rows]
        out.append({
            "mi_code": it["mi_code"], "item_name": it["item_name"],
            "violation_types": sorted({e["violation_type"] for e in need}),
            "candidates": candidates,
        })
    write_json(WORK_DIR / "evidence_candidates.json", {"items": out})
    print(f"wrote {WORK_DIR / 'evidence_candidates.json'} items={len(out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
