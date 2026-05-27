#!/usr/bin/env python3
from __future__ import annotations
import patient_db
from appeal_utils import WORK_DIR, extract_keywords, load_json, open_ro, runtime_path_to_local, write_json

NEEDS_EVIDENCE = {"confirmed", "needs_review", "needs_clinical_review"}


def main() -> int:
    ctx = load_json(WORK_DIR / "audit_context.json", {})
    source = ctx.get("source_kind")
    if source == "text":
        import text_source
        idx = load_json(WORK_DIR / "text_index.json", {}).get("chunks", [])
        appeal = []
        for p in load_json(WORK_DIR / "notice_points.json", {}).get("points", []):
            kws = extract_keywords(p.get("alleged_item") or "", p.get("raw_text") or "")
            rows = text_source.search(idx, kws, limit=20)
            appeal.append({
                "point_id": p["point_id"], "alleged_item": p.get("alleged_item"), "mi_code": None,
                "candidates": [{"evidence_id": r["evidence_id"], "evidence_type": "text",
                                "location": r["location"], "excerpt": r["text"][:500]} for r in rows],
            })
        write_json(WORK_DIR / "evidence_candidates.json", {"items": [], "appeal_items": appeal, "source_kind": "text"})
        print(f"wrote {WORK_DIR / 'evidence_candidates.json'} (text) appeal={len(appeal)}")
        return 0
    if source != "structured":
        write_json(WORK_DIR / "evidence_candidates.json", {"items": [], "appeal_items": [], "skipped": "non_structured"})
        return 0
    evals = load_json(WORK_DIR / "evaluations.json", {})
    enc = open_ro(runtime_path_to_local(ctx["enc_db_path"]))

    out = []
    for it in evals.get("items", []):
        need = [e for e in it["evaluations"] if e["status"] in NEEDS_EVIDENCE]
        if not need:
            continue
        rows = patient_db.evidence_for_item(enc, it["mi_code"], extract_keywords(it["item_name"]), limit=20)
        out.append({
            "mi_code": it["mi_code"], "item_name": it["item_name"],
            "violation_types": sorted({e["violation_type"] for e in need}),
            "candidates": [{"evidence_id": r["evidence_id"], "evidence_type": r["chunk_type"],
                            "location": f"{r['source_table']}:{r['evidence_id']}", "excerpt": (r["chunk_text"] or "")[:500]}
                           for r in rows],
        })

    appeal = []
    for p in load_json(WORK_DIR / "notice_points.json", {}).get("points", []):
        mi = p.get("matched_mi_code") if p.get("match_status") == "matched" else None
        kws = extract_keywords(p.get("alleged_item") or "", p.get("raw_text") or "")
        if p.get("alleged_violation_type") == "same_incision_discount":
            names = p.get("involved_items") or []
            rows = patient_db.evidence_for_item_names(enc, names, limit=20)
        else:
            rows = patient_db.evidence_for_item(enc, mi, kws, limit=20) if mi else []
        appeal.append({
            "point_id": p["point_id"], "alleged_item": p.get("alleged_item"), "mi_code": mi,
            "involved_items": p.get("involved_items") or [],
            "candidates": [{"evidence_id": r["evidence_id"], "evidence_type": r["chunk_type"],
                            "location": f"{r['source_table']}:{r['evidence_id']}", "excerpt": (r["chunk_text"] or "")[:500]}
                           for r in rows],
        })

    write_json(WORK_DIR / "evidence_candidates.json", {"items": out, "appeal_items": appeal})
    print(f"wrote {WORK_DIR / 'evidence_candidates.json'} items={len(out)} appeal={len(appeal)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
