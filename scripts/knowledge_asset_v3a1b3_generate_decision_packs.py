#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.knowledge_item_service import (  # noqa: E402
    dumps_json,
    load_json,
    source_refs_provenance_complete,
)


DEFAULT_REPAIR_CANDIDATES = ROOT / "tasks/knowledge-asset-v3a1b2-high-value-repair-candidates-2026-07-08.json"
DEFAULT_REVIEWER_PACK = ROOT / "tasks/knowledge-asset-v3a1b2-reviewer-pack-post-pilot-2026-07-08.json"
DEFAULT_REVIEW_DECISIONS = ROOT / "tasks/knowledge-asset-v3a1b2-review-pilot-decisions-2026-07-08.json"
DEFAULT_REPAIR_DECISIONS = ROOT / "tasks/knowledge-asset-v3a1b3-repair-review-decisions-2026-07-08.json"
DEFAULT_REPAIR_SUMMARY = ROOT / "tasks/knowledge-asset-v3a1b3-repair-review-summary-2026-07-08.md"
DEFAULT_NEEDS_DECISIONS = ROOT / "tasks/knowledge-asset-v3a1b3-needs-revision-decisions-2026-07-08.json"
DEFAULT_NEEDS_SUMMARY = ROOT / "tasks/knowledge-asset-v3a1b3-needs-revision-summary-2026-07-08.md"
DEFAULT_PATCH_HANDOFF = ROOT / "tasks/knowledge-asset-v3a1b4-source-patch-import-handoff-2026-07-08.md"
DEFAULT_CARRYOVER_HANDOFF = ROOT / "tasks/knowledge-asset-v3a1b5-carryover-handoff-2026-07-08.md"


GASTRO_TRIGGER_RECORDS = {
    "gastroprotection_risk_model.json:medication_triggers:NSAID",
    "gastroprotection_risk_model.json:medication_triggers:anticoagulant",
    "gastroprotection_risk_model.json:medication_triggers:antiplatelet",
    "gastroprotection_risk_model.json:medication_triggers:glucocorticoid",
}

CLASS_FALLBACK_RECORD = "dose_table.json:entries:ppi_class_single_dose_pilot_v1"

NEEDS_REVISION_DECISIONS = {
    "administration_constraints.json:entries:lansoprazole_iv_drip_admin_v2": {
        "decision": "fix_candidate",
        "claim_rewrite_required": True,
        "source_ref_replacement_required": False,
        "review_note": (
            "Source refs directly support the administration constraints, but the imported claim_text is a raw drug "
            "dict. v3a-1b4 should fix adapter/item claim generation from source_note or structured admin fields, "
            "not replace the evidence."
        ),
    },
    "dose_regimens.json:entries:esomeprazole_oral_erosive_reflux_adult_v1": {
        "decision": "fix_candidate",
        "claim_rewrite_required": True,
        "source_ref_replacement_required": False,
        "review_note": (
            "The label quote supports the 40mg qd erosive reflux regimen, but the imported claim_text is a raw drug "
            "dict. Fix claim generation from single_dose/frequency/indication_text before review."
        ),
    },
    "dose_regimens.json:entries:esomeprazole_oral_reflux_maintenance_adult_v1": {
        "decision": "fix_candidate",
        "claim_rewrite_required": True,
        "source_ref_replacement_required": False,
        "review_note": (
            "This is adjacent esomeprazole maintenance-dose material, not a DB merge in this round. The source quote "
            "supports 20mg qd maintenance therapy, but claim generation must become explicit before approval."
        ),
    },
    "gastroprotection_risk_model.json:entries:antithrombotic_or_nsaid_gastroprotection_v0": {
        "decision": "manual_source_required",
        "claim_rewrite_required": False,
        "source_ref_replacement_required": True,
        "review_note": (
            "Current refs are bibliography chunks, not direct rule text. Find direct guideline text for the screening "
            "model before any source patch."
        ),
    },
    "sup_risk_factors.json:entries:acute_renal_failure_or_rrt": {
        "decision": "manual_source_required",
        "claim_rewrite_required": False,
        "source_ref_replacement_required": True,
        "review_note": (
            "Current quote discusses acute non-variceal upper GI bleeding treatment and does not anchor acute renal "
            "failure/RRT as an SUP risk factor."
        ),
    },
    "gastroprotection_risk_model.json:risk_factors:gi_ulcer_or_bleeding_history": {
        "decision": "merge_candidate",
        "survivor_stable_item_key": "sha256:3c9265444b27d45b3c53e08c175081e7682b857b4d457df50fc05f69f7cb738a",
        "claim_rewrite_required": False,
        "source_ref_replacement_required": True,
        "review_note": (
            "Duplicate/overlapping concept with approved sup_risk_factors ulcer/GI bleeding history item. v3a-1b4/v3a-1b5 "
            "must define merge/orphan semantics before deleting or deactivating anything."
        ),
    },
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate v3a-1b3 decision packs and handoff specs.")
    parser.add_argument("--repair-candidates", type=Path, default=DEFAULT_REPAIR_CANDIDATES)
    parser.add_argument("--reviewer-pack", type=Path, default=DEFAULT_REVIEWER_PACK)
    parser.add_argument("--review-decisions", type=Path, default=DEFAULT_REVIEW_DECISIONS)
    parser.add_argument("--repair-decisions-out", type=Path, default=DEFAULT_REPAIR_DECISIONS)
    parser.add_argument("--repair-summary-out", type=Path, default=DEFAULT_REPAIR_SUMMARY)
    parser.add_argument("--needs-decisions-out", type=Path, default=DEFAULT_NEEDS_DECISIONS)
    parser.add_argument("--needs-summary-out", type=Path, default=DEFAULT_NEEDS_SUMMARY)
    parser.add_argument("--patch-handoff-out", type=Path, default=DEFAULT_PATCH_HANDOFF)
    parser.add_argument("--carryover-handoff-out", type=Path, default=DEFAULT_CARRYOVER_HANDOFF)
    args = parser.parse_args()

    repair_candidates = load_json(args.repair_candidates)
    reviewer_pack = load_json(args.reviewer_pack)
    review_decisions = load_json(args.review_decisions)

    repair_pack = build_repair_decision_pack(repair_candidates)
    needs_pack = build_needs_revision_decision_pack(reviewer_pack, review_decisions)
    validate_decision_packs(repair_pack, needs_pack, repair_candidates, reviewer_pack)

    patch_handoff = render_patch_handoff(repair_pack, needs_pack)
    carryover_handoff = render_carryover_handoff()

    _write_json(args.repair_decisions_out, repair_pack)
    _write_text(args.repair_summary_out, render_repair_summary(repair_pack))
    _write_json(args.needs_decisions_out, needs_pack)
    _write_text(args.needs_summary_out, render_needs_summary(needs_pack))
    _write_text(args.patch_handoff_out, patch_handoff)
    _write_text(args.carryover_handoff_out, carryover_handoff)
    print(f"wrote {args.repair_decisions_out}")
    print(f"wrote {args.repair_summary_out}")
    print(f"wrote {args.needs_decisions_out}")
    print(f"wrote {args.needs_summary_out}")
    print(f"wrote {args.patch_handoff_out}")
    print(f"wrote {args.carryover_handoff_out}")
    return 0


def build_repair_decision_pack(repair_candidates: dict[str, Any]) -> dict[str, Any]:
    items = repair_candidates.get("items") if isinstance(repair_candidates.get("items"), list) else []
    decisions = [_repair_decision_for_item(item) for item in items if isinstance(item, dict)]
    return {
        "schema_version": "knowledge_asset_v3a1b3_repair_decisions_v1",
        "scope": {
            "source": "v3a-1b2 high-value evidence repair candidates",
            "record_count": len(decisions),
            "writes_db": False,
            "source_json_modified": False,
            "machine_decision_not_clinical_signoff": True,
        },
        "decision_counts": _count_by(decisions, "decision"),
        "items": decisions,
        "writes_db": False,
        "source_json_modified": False,
    }


def _repair_decision_for_item(item: dict[str, Any]) -> dict[str, Any]:
    record_id = _text(item.get("source_record_id"))
    source_file = _text(item.get("source_file"))
    item_type = _text(item.get("item_type_hint"))
    base = {
        "source_file": source_file,
        "source_record_id": record_id,
        "item_type_hint": item_type,
        "claim_text": _text(item.get("claim_text")),
        "support_level": _text(item.get("support_level")),
        "candidate_source_ref_count": len(item.get("candidate_source_refs") or []),
        "accepted_source_refs": [],
        "claim_rewrite_required": False,
        "owner_ref_rewrite_required": False,
        "machine_decision_not_clinical_signoff": True,
    }
    if record_id == CLASS_FALLBACK_RECORD:
        return {
            **base,
            "decision": "manual_source_required",
            "review_note": "Class-level fallback must not inherit drug-specific PPI source_refs. Find a true class-level source before patching.",
        }
    if record_id in GASTRO_TRIGGER_RECORDS:
        refs = _target_owned_refs(item)
        if not source_refs_provenance_complete(refs):
            return {
                **base,
                "decision": "manual_source_required",
                "review_note": "Candidate trigger quote did not pass provenance validation after owner remap.",
            }
        trigger = record_id.rsplit(":", 1)[-1]
        return {
            **base,
            "decision": "patch_candidate",
            "accepted_source_refs": refs,
            "claim_rewrite_required": False,
            "owner_ref_rewrite_required": True,
            "review_note": (
                f"Broad gastroprotection risk-factor quote explicitly names the trigger class `{trigger}` or its "
                "clinical class. v3a-1b4 must remap owner_type/owner_id to this medication_trigger record before patching."
            ),
        }
    if source_file == "dose_table.json":
        return {
            **base,
            "decision": "manual_source_required",
            "review_note": (
                "Same-drug dose_regimens refs are not enough to support this broad dose_table fallback range. "
                "Find direct dose_table-level evidence or rewrite the claim/range before patching."
            ),
        }
    return {
        **base,
        "decision": "defer",
        "review_note": "No v3a-1b3 decision rule matched this candidate; defer rather than patch.",
    }


def _target_owned_refs(item: dict[str, Any]) -> list[dict[str, Any]]:
    owner_type = _text(item.get("item_type_hint"))
    owner_id = _text(item.get("source_record_id"))
    refs: list[dict[str, Any]] = []
    for ref in item.get("candidate_source_refs") or []:
        if not isinstance(ref, dict):
            continue
        updated = dict(ref)
        updated["owner_type"] = owner_type
        updated["owner_id"] = owner_id
        refs.append(updated)
    return refs


def build_needs_revision_decision_pack(
    reviewer_pack: dict[str, Any],
    review_decisions: dict[str, Any],
) -> dict[str, Any]:
    review_note_by_item_id = {
        _text(decision.get("item_id")): _text(decision.get("review_note"))
        for decision in review_decisions.get("decisions") or []
        if isinstance(decision, dict) and _text(decision.get("decision")) == "needs_revision"
    }
    decisions: list[dict[str, Any]] = []
    for item in reviewer_pack.get("items") or []:
        if not isinstance(item, dict) or _text(item.get("review_status")) != "needs_revision":
            continue
        record_id = _text(item.get("source_record_id"))
        template = NEEDS_REVISION_DECISIONS.get(record_id)
        if template is None:
            template = {
                "decision": "defer",
                "claim_rewrite_required": False,
                "source_ref_replacement_required": False,
                "review_note": "No predefined v3a-1b3 decision. Defer rather than source patch.",
            }
        decision = {
            "old_item_id": _text(item.get("item_id")),
            "stable_item_key": _text(item.get("stable_item_key")),
            "source_file": _source_file_from_record_id(record_id),
            "source_record_id": record_id,
            "item_type": _text(item.get("item_type")),
            "claim_text": _text(item.get("claim_text")),
            "decision": _text(template.get("decision")),
            "survivor_stable_item_key": _text(template.get("survivor_stable_item_key")) or None,
            "claim_rewrite_required": bool(template.get("claim_rewrite_required")),
            "source_ref_replacement_required": bool(template.get("source_ref_replacement_required")),
            "pilot_review_note": review_note_by_item_id.get(_text(item.get("item_id")), ""),
            "review_note": _text(template.get("review_note")),
            "machine_decision_not_clinical_signoff": True,
        }
        decisions.append(decision)
    return {
        "schema_version": "knowledge_asset_v3a1b3_needs_revision_decisions_v1",
        "scope": {
            "source": "v3a-1b2 review pilot needs_revision items",
            "record_count": len(decisions),
            "writes_db": False,
            "source_json_modified": False,
            "machine_decision_not_clinical_signoff": True,
        },
        "decision_counts": _count_by(decisions, "decision"),
        "items": sorted(decisions, key=lambda item: _text(item.get("source_record_id"))),
        "writes_db": False,
        "source_json_modified": False,
    }


def validate_decision_packs(
    repair_pack: dict[str, Any],
    needs_pack: dict[str, Any],
    repair_candidates: dict[str, Any],
    reviewer_pack: dict[str, Any],
) -> None:
    repair_source_ids = {
        _text(item.get("source_record_id"))
        for item in repair_candidates.get("items") or []
        if isinstance(item, dict)
    }
    repair_decision_ids = {
        _text(item.get("source_record_id"))
        for item in repair_pack.get("items") or []
        if isinstance(item, dict)
    }
    if repair_source_ids != repair_decision_ids:
        raise ValueError("repair_decision_coverage_mismatch")
    if len(repair_decision_ids) != 11:
        raise ValueError("repair_decision_count_mismatch")
    needs_source_ids = {
        _text(item.get("source_record_id"))
        for item in reviewer_pack.get("items") or []
        if isinstance(item, dict) and _text(item.get("review_status")) == "needs_revision"
    }
    needs_decision_ids = {
        _text(item.get("source_record_id"))
        for item in needs_pack.get("items") or []
        if isinstance(item, dict)
    }
    if needs_source_ids != needs_decision_ids:
        raise ValueError("needs_revision_decision_coverage_mismatch")
    if len(needs_decision_ids) != 6:
        raise ValueError("needs_revision_decision_count_mismatch")
    for item in repair_pack.get("items") or []:
        refs = item.get("accepted_source_refs") if isinstance(item.get("accepted_source_refs"), list) else []
        if refs and not source_refs_provenance_complete(refs):
            raise ValueError(f"accepted_source_refs_incomplete:{item.get('source_record_id')}")
        if _text(item.get("source_record_id")) == CLASS_FALLBACK_RECORD and refs:
            raise ValueError("class_fallback_has_accepted_refs")
        if refs and not item.get("owner_ref_rewrite_required"):
            raise ValueError(f"borrowed_refs_missing_owner_rewrite_flag:{item.get('source_record_id')}")
    for item in needs_pack.get("items") or []:
        if _text(item.get("decision")) == "merge_candidate" and not _text(item.get("survivor_stable_item_key")):
            raise ValueError(f"merge_candidate_missing_survivor:{item.get('source_record_id')}")
    if repair_pack.get("writes_db") or repair_pack.get("source_json_modified"):
        raise ValueError("repair_pack_claims_write")
    if needs_pack.get("writes_db") or needs_pack.get("source_json_modified"):
        raise ValueError("needs_pack_claims_write")


def render_repair_summary(pack: dict[str, Any]) -> str:
    lines = [
        "# Knowledge Asset v3a-1b3 Repair Review Decisions",
        "",
        f"- record_count: `{pack.get('scope', {}).get('record_count')}`",
        f"- decision_counts: `{dumps_json(pack.get('decision_counts') or {})}`",
        f"- writes_db: `{pack.get('writes_db')}`",
        f"- source_json_modified: `{pack.get('source_json_modified')}`",
        "- note: decisions are machine evidence-chain candidates, not clinical sign-off.",
        "",
    ]
    for item in pack.get("items") or []:
        lines.extend(
            [
                f"## `{item.get('source_record_id')}`",
                "",
                f"- source_file: `{item.get('source_file')}`",
                f"- item_type_hint: `{item.get('item_type_hint')}`",
                f"- decision: `{item.get('decision')}`",
                f"- accepted_source_ref_count: `{len(item.get('accepted_source_refs') or [])}`",
                f"- claim_rewrite_required: `{item.get('claim_rewrite_required')}`",
                f"- owner_ref_rewrite_required: `{item.get('owner_ref_rewrite_required')}`",
                f"- review_note: {item.get('review_note')}",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def render_needs_summary(pack: dict[str, Any]) -> str:
    lines = [
        "# Knowledge Asset v3a-1b3 Needs-Revision Decisions",
        "",
        f"- record_count: `{pack.get('scope', {}).get('record_count')}`",
        f"- decision_counts: `{dumps_json(pack.get('decision_counts') or {})}`",
        f"- writes_db: `{pack.get('writes_db')}`",
        f"- source_json_modified: `{pack.get('source_json_modified')}`",
        "- note: decisions are machine evidence-chain candidates, not clinical sign-off.",
        "",
    ]
    for item in pack.get("items") or []:
        lines.extend(
            [
                f"## `{item.get('source_record_id')}`",
                "",
                f"- old_item_id: `{item.get('old_item_id')}`",
                f"- stable_item_key: `{item.get('stable_item_key')}`",
                f"- decision: `{item.get('decision')}`",
                f"- survivor_stable_item_key: `{item.get('survivor_stable_item_key')}`",
                f"- claim_rewrite_required: `{item.get('claim_rewrite_required')}`",
                f"- source_ref_replacement_required: `{item.get('source_ref_replacement_required')}`",
                f"- pilot_review_note: {item.get('pilot_review_note')}",
                f"- review_note: {item.get('review_note')}",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def render_patch_handoff(repair_pack: dict[str, Any], needs_pack: dict[str, Any]) -> str:
    patch_items = [item for item in repair_pack.get("items") or [] if _text(item.get("decision")) == "patch_candidate"]
    excluded = [item for item in repair_pack.get("items") or [] if _text(item.get("decision")) != "patch_candidate"]
    needs = needs_pack.get("items") or []
    lines = [
        "# Knowledge Asset v3a-1b4 Source Patch/Import Handoff",
        "",
        "This handoff is generated by v3a-1b3. It is not a source patch.",
        "",
        "## Must Keep",
        "",
        "- Re-validate every accepted source_ref with `source_refs_provenance_complete` before writing source JSON.",
        "- Rewrite `owner_type` and `owner_id` to the target source record for borrowed refs.",
        "- Patch only records listed as `patch_candidate`; all other records are excluded.",
        "- Re-run adapter probe before DB import.",
        "- Assert rule_assets and rule_collections counts are unchanged.",
        "- These are machine evidence-chain decisions, not clinical sign-off.",
        "",
        "## Patch Candidates",
        "",
    ]
    if not patch_items:
        lines.append("- none")
    for item in patch_items:
        lines.extend(
            [
                f"### `{item.get('source_record_id')}`",
                "",
                f"- source_file: `{item.get('source_file')}`",
                f"- accepted_source_ref_count: `{len(item.get('accepted_source_refs') or [])}`",
                f"- owner_ref_rewrite_required: `{item.get('owner_ref_rewrite_required')}`",
                f"- claim_rewrite_required: `{item.get('claim_rewrite_required')}`",
                f"- review_note: {item.get('review_note')}",
                "",
            ]
        )
    lines.extend(["## Excluded Repair Records", ""])
    for item in excluded:
        lines.append(f"- `{item.get('source_record_id')}` -> `{item.get('decision')}`: {item.get('review_note')}")
    lines.extend(["", "## Needs-Revision Follow-Up", ""])
    for item in needs:
        lines.append(
            f"- `{item.get('source_record_id')}` -> `{item.get('decision')}`; "
            f"claim_rewrite={item.get('claim_rewrite_required')}; "
            f"source_ref_replacement={item.get('source_ref_replacement_required')}; "
            f"survivor={item.get('survivor_stable_item_key')}"
        )
    lines.extend(
        [
            "",
            "## Mandatory v3a-1b4 Tests",
            "",
            "- source patch dry-run writes nothing.",
            "- source patch only changes target records named in this handoff.",
            "- borrowed refs are owner-remapped to target records.",
            "- class-level fallback remains unpatched unless a true class-level source is added.",
            "- adapter probe after patch has no new `source_ref_incomplete` failures.",
            "- DB import creates a new collection and does not alter rule_assets/rule_collections.",
            "",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def render_carryover_handoff() -> str:
    return """# Knowledge Asset v3a-1b5 Carryover Handoff

Cross-collection review carryover is a net-new capability. The current importer does not do it.

## Required Inputs

- old_collection_id
- new_collection_id
- source_manifest_id for the new collection
- dry_run flag, default true

## Matching Rule

- Match old and new items by `stable_item_key`.
- Do not match by `item_id`; item_id/versioned identity may change when source_manifest_id changes.
- Old collection must never be modified.
- New collection must not be modified in dry-run mode.

## Approved Carryover Rule

- `approved -> approved` only when both `item_hash` and `source_refs_hash` are unchanged.
- If source_refs changed, even because of an approved source_ref repair, the new item returns to `pending`.
- If claim_text, normalized_payload, condition_expression, or required_facts changed, the new item returns to `pending` or `needs_revision`.
- No source_ref-repair exception is allowed for automatic approved carryover.

## Merge/Orphan Rule

- `merge_candidate` records from v3a-1b3 are labels only.
- Before any merge-like apply, v3a-1b5 must define old orphan handling and survivor mapping.

## Mandatory Tests

- carryover dry-run writes nothing.
- approved unchanged item carries over.
- approved item with changed source_refs_hash does not carry over as approved.
- changed claim/item_hash does not carry over as approved.
- old collection row counts and statuses remain unchanged.
- new collection receives only allowed status updates.
"""


def _source_file_from_record_id(record_id: str) -> str:
    return record_id.split(":", 1)[0] if ":" in record_id else ""


def _count_by(items: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        value = _text(item.get(key) or "<missing>")
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items()))


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps_json(value) + "\n", encoding="utf-8")


def _write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


if __name__ == "__main__":
    raise SystemExit(main())
