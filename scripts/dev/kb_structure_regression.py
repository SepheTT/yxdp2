#!/usr/bin/env python3
"""Check real KB documents against fixed ingest facts after an ingest-code change (no OCR, no model, no writes).

Each case names a document by file name and a fact its retrieval projection must keep, e.g. a
continuation table row still carrying its table caption, or a label line sitting under its own
【】 section. The stored parse result of the newest live copy is re-annotated and re-projected in
memory with the current code, so a rule change shows up before any document is rebuilt.

    scripts/dev/run-with-local-env.sh backend/.venv/bin/python scripts/dev/kb_structure_regression.py
    ... kb_structure_regression.py --cases other_cases.json

In a deployed backend container, copy this file and the cases file in and run with PYTHONPATH=/app.
Exit code 1 when a case that is not a known gap fails, including a document missing from this
database (a wrong database must not pass). Output is one JSON line per case.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve()
BACKEND_ROOT = _HERE.parents[2] / "backend" if len(_HERE.parents) > 2 else None
if BACKEND_ROOT is not None and BACKEND_ROOT.is_dir() and str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

DEFAULT_CASES = _HERE.with_name("kb_structure_regression_cases.json")


def project(conn, file_name: str) -> tuple[dict | None, list[dict]]:
    from app.core.database import fetch_one
    from app.services.document_ir_repository_service import load_document_ir
    from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3
    from app.services.document_structure_annotation_service import build_document_structure_annotation

    document = fetch_one(conn, """SELECT d.doc_id, d.active_parse_run_id FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        WHERE f.original_name = %s AND f.lifecycle_status <> 'deleted' AND d.active_parse_run_id IS NOT NULL
        ORDER BY d.created_at DESC LIMIT 1""", (file_name,))
    if not document:
        return None, []
    ir = load_document_ir(conn, document["active_parse_run_id"])["document_ir"]
    ids = dict(source_document_id=document["doc_id"], parse_run_id=document["active_parse_run_id"])
    annotation = build_document_structure_annotation(ir, annotation_id="regression", **ids)
    projection = build_document_retrieval_projection_v3(
        ir, annotation, projection_id="regression",
        embedding_identity={"model": "offline", "revision": "regression", "dimension": 8}, **ids)
    return document, projection["chunks"]


def check(case: dict, chunks: list[dict]) -> tuple[bool, str]:
    def text(chunk):
        return str(chunk.get("evidence_text") or chunk.get("text") or "")

    hits = [c for c in chunks if case["text"] in text(c)]
    if not hits:
        return False, "text_not_found"
    if "also_contains" in case:
        ok = any(all(part in text(c) for part in case["also_contains"]) for c in hits)
        return ok, "" if ok else "context_missing"
    if "section" in case:
        paths = [list(c.get("section_path_json") or []) for c in hits]
        ok = any(path and path[-1] == case["section"] for path in paths)
        return ok, "" if ok else f"section_was:{paths[0]}"
    return True, ""


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    args = parser.parse_args(argv)

    from app.core.config import get_settings
    from app.core.database import get_conn

    get_settings()
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    failed = False
    with get_conn() as conn:
        projected: dict[str, tuple] = {}
        for case in cases:
            if case["file"] not in projected:
                projected[case["file"]] = project(conn, case["file"])
            document, chunks = projected[case["file"]]
            if document is None:
                ok, reason = False, "document_not_found"
            else:
                ok, reason = check(case, chunks)
            gap = case.get("known_gap")
            failed = failed or (not ok and not gap)
            print(json.dumps({"case": case["case"], "ok": ok, "reason": reason or None,
                              **({"known_gap": gap} if gap and not ok else {})}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
