"""Offline causal comparison; run with the isolated test environment in report.md."""
from __future__ import annotations

import json
import subprocess
from collections import Counter
from pathlib import Path

from backend.tests.unit.test_text_supplement_table_continuation import (
    EXPORT, changed_boundary_units, chunk_key, operations, rebuild, ref, unit_id,
)
from app.services import text_supplement_contract as supplement
from app.services.document_retrieval_projection_service import figure_caption


def content_map(chunks, tables_only=False):
    return {chunk_key(c): (c["evidence_text"], c["search_text"])
            for c in chunks if not tables_only or ref(c).get("table_id")}


def main():
    # Execute the immutable main implementation in a separate namespace; do not
    # switch the worktree or overwrite any file to reproduce the defect.
    source = subprocess.check_output([
        "git", "show", "cd051ac30:backend/app/services/text_supplement_contract.py"], text=True)
    original = dict(vars(supplement))
    exec(compile(source, "main:text_supplement_contract.py", "exec"), original)
    data = json.loads(EXPORT.read_text())
    output = {"base_commit": subprocess.check_output(
        ["git", "rev-parse", "cd051ac30"], text=True).strip(),
        "export_sha256": supplement.sha256_uri(EXPORT.read_bytes()), "documents": {}}
    for doc_id, sample in data.items():
        base = sample["before"]["bundle"]["document_ir"]
        ops = operations(sample)
        plain_ir, _, plain = rebuild(doc_id, sample, base)
        buggy_ir, _, buggy = rebuild(doc_id, sample, original["apply_operations"](base, ops))
        fixed_ir, _, fixed = rebuild(doc_id, sample, supplement.apply_operations(base, ops))
        exported = content_map(sample["before"]["chunks"])
        normal = content_map(plain["chunks"])
        exported_continuations = {
            chunk_key(c): (c["evidence_text"], c["search_text"])
            for c in sample["before"]["chunks"]
            if ref(c).get("serialized_evidence_kind") == "table_row/continuation-v2"}
        boundary = changed_boundary_units(plain_ir, fixed_ir, ops)
        def outside(projection):
            return Counter((chunk_key(c), c["evidence_text"]) for c in projection["chunks"]
                           if unit_id(c) not in boundary)
        raw_text_deltas = [key for key in exported.keys() & normal.keys()
                           if exported[key][0] != normal[key][0]]
        buggy_map = content_map(buggy["chunks"])
        fixed_map = content_map(fixed["chunks"])
        plain_chunks = {chunk_key(c): c for c in plain["chunks"]}
        fixed_chunks = {chunk_key(c): c for c in fixed["chunks"]}
        triggers = []
        tids = {ref(c)["table_id"] for c in sample["before"]["chunks"]
                if chunk_key(c) in exported_continuations}
        ordered = sorted(base["tables"], key=lambda t: t["order_index"])
        for index, target in enumerate(ordered):
            if target["table_id"] not in tids:
                continue
            prior = ordered[index - 1]
            pair = []
            for t in (prior, target):
                buggy_t = next(x for x in buggy_ir["tables"] if x["table_id"] == t["table_id"])
                after_t = next(x for x in sample["after"]["bundle"]["document_ir"]["tables"]
                               if x["table_id"] == t["table_id"])
                pair.append({k: t.get(k) for k in (
                    "table_id", "page_numbers", "order_index", "page_order_index", "column_count", "caption")})
                pair[-1].update(buggy_order_index=buggy_t["order_index"],
                                exported_after_order_index=after_t["order_index"])
            triggers.append(pair)
        output["documents"][doc_id] = {
            "operations": len(ops), "chunks_export_before": len(sample["before"]["chunks"]),
            "chunks_ordinary": len(plain["chunks"]), "chunks_buggy": len(buggy["chunks"]),
            "chunks_fixed": len(fixed["chunks"]), "continuation_windows": len(exported_continuations),
            "ordinary_table_content_matches_export_before": content_map(plain["chunks"], True) == content_map(sample["before"]["chunks"], True),
            "buggy_table_content_matches_export_after": content_map(buggy["chunks"], True) == content_map(sample["after"]["chunks"], True),
            "buggy_continuation_changed_windows": sum(buggy_map.get(k) != v for k, v in exported_continuations.items()),
            "fixed_continuation_changed_windows": sum(fixed_map.get(k) != v for k, v in exported_continuations.items()),
            "fixed_all_table_content_matches_export_before": content_map(fixed["chunks"], True) == content_map(sample["before"]["chunks"], True),
            "figure_count": len(base["figures"]),
            "buggy_figure_captions_changed": sum(
                figure_caption(base, old) != figure_caption(buggy_ir, new)
                for old, new in zip(base["figures"], buggy_ir["figures"])),
            "fixed_figure_captions_changed": sum(
                figure_caption(base, old) != figure_caption(fixed_ir, new)
                for old, new in zip(base["figures"], fixed_ir["figures"])),
            "outside_boundary_removed": sum((outside(plain) - outside(fixed)).values()),
            "outside_boundary_added": sum((outside(fixed) - outside(plain)).values()),
            "outside_boundary_windows": sum(outside(plain).values()),
            "ordinary_historical_body_whitespace_deltas": len(raw_text_deltas),
            "ordinary_historical_body_deltas_all_whitespace_only": all(
                exported[k][0].strip() == normal[k][0].strip() for k in raw_text_deltas),
            "section_path_changes_on_existing_windows": sum(
                plain_chunks[k]["section_path_json"] != fixed_chunks[k]["section_path_json"]
                for k in plain_chunks.keys() & fixed_chunks.keys()),
            "reading_groups_before_after": [len(p.get("reading_groups") or []) for p in (plain, fixed)],
            "table_pairs": triggers,
        }
    path = Path(__file__).parent / "evidence/offline-comparison.json"
    path.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
