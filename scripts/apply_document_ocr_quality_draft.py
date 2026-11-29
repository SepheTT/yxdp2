#!/usr/bin/env python3
"""Read-only validation of a curated list before rebuilding historical projections."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import psycopg

from app.core.database import fetch_one, get_conn
from app.services.document_ir_repository_service import load_document_ir_view
from app.services.document_ocr_quality import UNRELIABLE, check_document_ir
from export_document_ocr_quality import SNAPSHOT_COLUMNS, binding_snapshot, snapshot


def check_entry(conn, entry: dict) -> str:
    expected = entry["snapshot"]
    row = fetch_one(conn, f"""
        SELECT {SNAPSHOT_COLUMNS}, f.original_name
        FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
        WHERE d.doc_id=%s
    """, (expected["doc_id"],))
    if not row or snapshot(row, binding_snapshot(conn, row["file_id"])) != expected:
        return "skipped_snapshot_changed"
    if row["current_ingest_request_id"] or row["active_job_id"]:
        return "skipped_active_ingest"
    run_id = row["active_parse_run_id"]
    projection_id = row["active_retrieval_projection_id"]
    if not run_id or Path(row["original_name"]).suffix.lower() != ".pdf":
        return "skipped_no_pdf_version"
    loaded = load_document_ir_view(conn, run_id, include_unreliable=True)
    ir = loaded["document_ir"]
    if (loaded["source_document_id"] != row["doc_id"]
            or str(ir.get("source_file_sha256") or "").removeprefix("sha256:")
            != row["file_sha256"].removeprefix("sha256:")):
        return "skipped_version_owner_changed"
    quality = check_document_ir(ir, is_pdf=True)
    if quality != entry["quality"]:
        return "skipped_quality_changed"
    if quality["outcome"] != UNRELIABLE:
        return "skipped_no_action"
    if row["lifecycle_status"] != "active" or not row["is_searchable"] or not projection_id:
        return "skipped_not_serving"
    return "review_for_projection_rebuild"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("approved_list", type=Path, help="JSON array of individually approved replay entries")
    args = parser.parse_args()
    entries = json.loads(args.approved_list.read_text())
    if not isinstance(entries, list):
        parser.error("expected a JSON array of individually approved entries")
    with get_conn() as conn:
        for entry in entries:
            try:
                with conn.transaction():
                    conn.execute("SET TRANSACTION READ ONLY")
                    status = check_entry(conn, entry)
            except (psycopg.Error, OSError, ValueError):
                status = "skipped_recheck_failed"
            print(json.dumps({"doc_id": entry["snapshot"]["doc_id"], "status": status}))


if __name__ == "__main__":
    main()
