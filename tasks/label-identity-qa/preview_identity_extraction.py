#!/usr/bin/env python3
"""Preview explicit identity lines from a local export. No database access."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from app.services.document_identity_extractor import (
    READ_ONLY_EXTRACTOR_VERSION, _WINDOW_LABELS, anchors, comparison_product_value, digest,
    single_window_products,
)


def read(path):
    return json.loads(path.read_text())


def checked(row, start, end, identity):
    current = identity.get("source_snapshot") or {}
    if not all(current.get(key) for key in ("source_file_id", "file_sha256", "parse_run_id",
                                           "projection_id", "projection_hash")):
        return False
    if (row.get("source_ref") or {}).get("window_count") != 1 or (row.get("parse_run_id"), row.get("projection_id")) != (
        current["parse_run_id"], current["projection_id"]
    ):
        return False
    document = dict(doc_id=row["doc_id"], source_file_id=current["source_file_id"],
                    file_sha256=current["file_sha256"], active_parse_run_id=current["parse_run_id"],
                    active_retrieval_projection_id=current["projection_id"],
                    active_projection_hash=current["projection_hash"])
    hit = dict(row, text=row["chunk_text"])
    return bool(anchors([(0, len(hit["text"]), hit, 0)], start, end, document))


def preview(rows, cards):
    candidates = defaultdict(lambda: defaultdict(dict))
    coverage = defaultdict(Counter)
    conflicts, changes, eligible = [], [], []
    eligibility = Counter()
    for row in rows:
        doc = row["doc_id"]
        identity = cards.get(doc, {})
        by_field = candidates[doc]
        if identity.get("doc_type", row.get("doc_type")) != "drug_label":
            continue
        for field, value, start, end in single_window_products(row["chunk_text"]):
            comparison = comparison_product_value(value)
            by_value = by_field[field]
            key = digest(comparison)
            anchored = checked(row, start, end, identity)
            if key not in by_value or anchored:
                by_value[key] = dict(value=value, comparison=comparison, page_no=row["page_no"],
                                     chunk_id=row["chunk_id"], char_start=start, char_end=end,
                                     hash_checked=anchored)
    types = {row["doc_id"]: row.get("doc_type", "unknown") for row in rows}
    for doc_id, by_field in sorted(candidates.items()):
        identity = cards.get(doc_id, {})
        counts = coverage[identity.get("doc_type", types[doc_id])]
        counts["documents"] += 1
        counts["documents_with_field"] += bool(by_field)
        counts["documents_with_conflict"] += any(len(v) > 1 for v in by_field.values())
        draft = identity.get("draft_product") or {}
        related = []
        for field, variants in sorted(by_field.items()):
            if len(variants) != 1:
                conflicts.append(dict(doc_id=doc_id, field=field, candidates=list(variants.values())))
                continue
            result, = variants.values()
            counts[field] += 1
            counts["hash_checked_" + field] += result["hash_checked"]
            old = draft.get(field)
            if old == "[REDACTED]":
                counts["draft_redacted_" + field] += 1
                continue
            if comparison_product_value(old) != result["comparison"]:
                change = dict(doc_id=doc_id, field=field, old=old, **result)
                changes.append(change)
                related.append(change)
        if not related:
            eligibility["no_candidate_difference"] += 1
        elif identity.get("has_card") or identity.get("human_events") or identity.get("has_manual_basis"):
            eligibility["human_review_protected"] += 1
        elif any(len(v) > 1 for v in by_field.values()):
            eligibility["conflicting_evidence"] += 1
        elif ("label_order_unreliable" not in (identity.get("draft_issues") or [])
              or identity.get("has_draft") is not True):
            eligibility["no_order_unreliable_draft"] += 1
        elif (identity.get("has_card") is not False or type(identity.get("rev")) is not int
              or identity.get("human_events") != [] or identity.get("has_manual_basis") is not False
              or not all(x["hash_checked"] for x in related)):
            eligibility["missing_verified_source_or_review_state"] += 1
        else:
            eligible.append(dict(doc_id=doc_id, revision=identity["rev"],
                                 source_snapshot=identity["source_snapshot"],
                                 fields=[x["field"] for x in related]))
    return dict(extractor_version=READ_ONLY_EXTRACTOR_VERSION,
                coverage={kind: {**counts, "percent": {
                    field: round(100 * counts[field] / counts["documents"], 2)
                    for field in _WINDOW_LABELS}}
                    for kind, counts in sorted(coverage.items())},
                draft_differences=changes, conflicts=conflicts,
                writeback_eligible=eligible, eligibility_counts=dict(eligibility))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chunks", type=Path)
    parser.add_argument("--drafts", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    cards = {row["doc_id"]: row for row in read(args.drafts)} if args.drafts else {}
    result = preview(read(args.chunks), cards)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(dict(coverage=result["coverage"], differences=len(result["draft_differences"]),
                          conflicts=len(result["conflicts"]), eligible=len(result["writeback_eligible"]),
                          eligibility_counts=result["eligibility_counts"]), ensure_ascii=False))


if __name__ == "__main__":
    main()
