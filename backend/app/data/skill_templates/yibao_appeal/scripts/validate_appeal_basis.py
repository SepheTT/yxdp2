#!/usr/bin/env python3
from __future__ import annotations

from appeal_utils import OUTPUT_DIR, WORK_DIR, compact_space, load_json, source_texts_from_manifest, write_json


ALLOWED_SUPPORT = {"strong_support", "partial_support", "insufficient_info", "risk_for_appeal"}


def excerpt_in_sources(excerpt: str, sources: list[tuple[str, str]]) -> bool:
    needle = compact_space(excerpt)
    if not needle:
        return False
    return any(needle in compact_space(text) for _, text in sources)


def main() -> int:
    payload = load_json(OUTPUT_DIR / "appeal_basis.json", None)
    errors: list[dict] = []
    warnings: list[dict] = []

    if not isinstance(payload, dict):
        write_json(WORK_DIR / "appeal_validation.json", {"valid": False, "errors": [{"code": "appeal_basis_not_json"}]})
        return 1

    items = payload.get("appeal_items")
    if not isinstance(items, list) or not items:
        errors.append({"code": "appeal_items_missing"})
        items = []

    sources = source_texts_from_manifest()
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append({"code": "appeal_item_invalid", "index": idx})
            continue
        item_id = str(item.get("item_id") or f"index_{idx}")
        support = str(item.get("support_status") or "").strip()
        if support not in ALLOWED_SUPPORT:
            errors.append({"code": "support_status_invalid", "item_id": item_id, "support_status": support})
        evidence = item.get("evidence")
        if not isinstance(evidence, list):
            evidence = []
        if support != "insufficient_info" and not evidence:
            errors.append({"code": "evidence_required", "item_id": item_id})
        if support == "risk_for_appeal" and not evidence:
            errors.append({"code": "risk_for_appeal_requires_adverse_evidence", "item_id": item_id})
        for ev_idx, ev in enumerate(evidence):
            if not isinstance(ev, dict):
                errors.append({"code": "evidence_invalid", "item_id": item_id, "index": ev_idx})
                continue
            excerpt = str(ev.get("excerpt") or "").strip()
            if not excerpt:
                errors.append({"code": "excerpt_missing", "item_id": item_id, "index": ev_idx})
                continue
            if not excerpt_in_sources(excerpt, sources):
                errors.append({"code": "excerpt_not_found_in_sources", "item_id": item_id, "index": ev_idx, "excerpt": excerpt[:120]})
        if support == "insufficient_info" and evidence:
            warnings.append({"code": "insufficient_info_with_evidence", "item_id": item_id})

    result = {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "source_count": len(sources),
    }
    write_json(WORK_DIR / "appeal_validation.json", result)
    print(f"wrote {WORK_DIR / 'appeal_validation.json'} valid={result['valid']}")
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
