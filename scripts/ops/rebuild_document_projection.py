#!/usr/bin/env python3
"""Rebuild the retrieval projection of KB documents from their stored IR (no OCR, no re-parse).

Use after a projection-rendering change (for example continuation tables inheriting their
caption and headers) so already-ingested documents pick it up. Uploads after the change
get it automatically.

    python scripts/ops/rebuild_document_projection.py --dry-run DOC_ID [DOC_ID ...]
    python scripts/ops/rebuild_document_projection.py --execute DOC_ID [DOC_ID ...]

--dry-run only reads: it lists each document's active parse version and the tables the
current projection code treats as continuations. --execute runs the existing
projection_repair request for the active parse version; the previous projection is kept
and superseded, never edited in place. Output is one JSON line per document.

In a deployed backend container (no repo checkout), copy this file in and run, e.g.
    docker exec -w /app -e PYTHONPATH=/app <backend-container> python /tmp/rebuild_document_projection.py --dry-run DOC_ID
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Inside a repo checkout, import the checkout's backend; inside a deployed backend container there is
# no repo layout, so copy the script anywhere and run it with PYTHONPATH pointing at the app (e.g. /app).
_HERE = Path(__file__).resolve()
BACKEND_ROOT = _HERE.parents[2] / "backend" if len(_HERE.parents) > 2 else None
if BACKEND_ROOT is not None and BACKEND_ROOT.is_dir() and str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


def plan(conn, doc_id: str) -> dict:
    from app.core.database import fetch_one
    from app.services.document_ir_repository_service import load_document_ir
    from app.services.document_retrieval_projection_service import resolve_table_continuations

    document = fetch_one(conn, "SELECT doc_title, active_parse_run_id FROM kb_documents WHERE doc_id=%s", (doc_id,))
    if not document:
        return dict(doc_id=doc_id, status="not_found")
    parse_run_id = document.get("active_parse_run_id")
    if not parse_run_id:
        return dict(doc_id=doc_id, status="no_active_parse_run")
    view = resolve_table_continuations(load_document_ir(conn, parse_run_id)["document_ir"])
    continuations = [dict(order_index=t.get("order_index"), page_no=t.get("page_no"), caption=t["caption"])
                     for t in view.get("tables") or [] if t.get("_continuation_source_table_id")]
    return dict(doc_id=doc_id, status="planned", doc_title=document.get("doc_title"),
                parse_run_id=parse_run_id, continuation_tables=continuations)


def rebuild(conn, doc_id: str, parse_run_id: str) -> dict:
    from app.services.canonical_ingest_service import run_canonical_ingest
    from app.services.document_ingest_request_service import create_ingest_request

    request = create_ingest_request(conn, doc_id=doc_id, operation_kind="projection_repair",
                                    target_parse_run_id=parse_run_id, created_by="ops-projection-rebuild")
    conn.commit()
    result = run_canonical_ingest(conn, request_id=request["request_id"])
    return dict(doc_id=doc_id, status=result.get("status"), request_id=result.get("request_id"),
                parse_run_id=result.get("parse_run_id"), projection_id=result.get("projection_id"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    parser.add_argument("doc_ids", nargs="+")
    args = parser.parse_args(argv)

    from app.core.config import get_settings
    from app.core.database import get_conn
    from app.services.document_ingest_contract import MODE_ACTIVE, unified_ingest_mode

    get_settings()  # load the process configuration before reading the ingest mode
    if args.execute and unified_ingest_mode() != MODE_ACTIVE:
        print(json.dumps(dict(status="stopped", reason="ingest_mode_not_active"), ensure_ascii=False))
        return 2
    failed = False
    with get_conn() as conn:
        for doc_id in args.doc_ids:
            planned = plan(conn, doc_id)
            if args.execute and planned["status"] == "planned":
                planned = rebuild(conn, doc_id, planned["parse_run_id"])
            failed = failed or planned["status"] not in ("planned", "success")
            print(json.dumps(planned, ensure_ascii=False), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
