"""Compare non-target evidence between two frozen page-repair snapshots."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from app.services.document_parser_self_description import PARSER_TEXT_SOURCE_TYPES

NO_TEXT = re.compile(r"\[no text(?: detected)?\]", re.IGNORECASE)


def non_target_evidence(document_ir, projection, target_pages):
    # Use the bound IR source, so authored or confirmed text with the same
    # literal still participates in the comparison.
    placeholders = {
        block["block_id"] for block in document_ir["blocks"]
        if (block.get("source_ref") or {}).get("source_type") in PARSER_TEXT_SOURCE_TYPES
        and NO_TEXT.fullmatch(str(block.get("text") or "").strip())
    }
    return Counter(
        (chunk["page_no"], chunk["evidence_text"], tuple(ref.get("bbox") or ()), ref.get("block_kind"))
        for chunk in projection["chunks"]
        if chunk["page_no"] not in target_pages
        for ref in (chunk["source_ref"],)
        if not (ref.get("block_id") in placeholders and NO_TEXT.fullmatch(chunk["evidence_text"].strip()))
    )


def compare_frozen(before, after):
    from app.services.document_ir_repository_service import load_document_ir
    from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
    from scripts.ops.kb_package import connection

    pages = set(before["target_pages"])
    if before["doc_id"] != after["doc_id"] or pages != set(after["target_pages"]):
        raise ValueError("page_repair_snapshot_scope_changed")
    states = []
    with connection(readonly=True) as conn:
        for snapshot in (before, after):
            fields = snapshot["fields"]
            loaded = load_document_ir(conn, fields["parse_run_id"])
            row = conn.execute(
                """SELECT * FROM document_retrieval_projections
                    WHERE projection_id=%s AND parse_run_id=%s AND source_document_id=%s""",
                (fields["projection_id"], fields["parse_run_id"], snapshot["doc_id"]),
            ).fetchone()
            if not row or row["projection_hash"] != fields["projection_hash"]:
                raise ValueError("page_repair_snapshot_projection_changed")
            ir = loaded["document_ir"]
            states.append(non_target_evidence(ir, load_retrieval_projection(row, document_ir=ir), pages))
    old, new = states
    return {"removed": list((old - new).items()), "added": list((new - old).items())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    result = compare_frozen(*(json.loads(path.read_text()) for path in (args.before, args.after)))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if result["removed"] or result["added"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
