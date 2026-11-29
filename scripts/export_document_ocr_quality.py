#!/usr/bin/env python3
"""Stream candidate source units from the backend container in a read-only transaction."""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from app.core.database import fetch_all, get_conn
from app.services.document_ir_repository_service import load_document_ir_view
from app.services.document_ocr_quality import pdf_source_units
from app.services.library_file_service import _file_capability_references

SNAPSHOT_COLUMNS = """d.doc_id, d.active_parse_run_id, d.active_retrieval_projection_id, d.latest_parse_run_id,
    d.is_searchable, d.current_ingest_request_id, d.active_job_id,
    f.file_id, f.file_sha256, f.lifecycle_status"""


def binding_snapshot(conn, file_id: str) -> list[dict]:
    refs = _file_capability_references(conn, file_id=file_id, user_id="ocr-quality-audit", is_admin=True)
    return sorted(
        ({k: entry[k] for k in ("reference_type", "count", "skill_id") if k in entry}
         for entry in refs["delete_blockers"]),
        key=lambda entry: (entry["reference_type"], entry.get("skill_id", "")),
    )


def snapshot(row: dict, bindings: list[dict]) -> dict:
    return {key: row.get(key) for key in (
        "doc_id", "file_id", "file_sha256", "lifecycle_status", "is_searchable",
        "active_parse_run_id", "active_retrieval_projection_id",
        "latest_parse_run_id",
        "current_ingest_request_id", "active_job_id",
    )} | {"bindings": bindings}


def main() -> None:
    with get_conn() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        rows = fetch_all(conn, f"""
            SELECT {SNAPSHOT_COLUMNS}, d.doc_type, d.doc_title, d.kb_tier, d.source_channel,
                   f.original_name, f.folder_id, folder.folder_name
            FROM kb_documents d LEFT JOIN files f ON f.file_id=d.source_file_id
            LEFT JOIN library_folders folder ON folder.folder_id=f.folder_id
            WHERE (COALESCE(f.lifecycle_status,'active')='active' AND d.is_searchable IS TRUE)
               OR f.lifecycle_status='archived'
            ORDER BY d.doc_id
        """)
        for row in rows:
            suffix = Path(row["original_name"] or "").suffix.lower()
            bindings = binding_snapshot(conn, row["file_id"]) if row["file_id"] else fetch_all(
                conn, """SELECT DISTINCT skill_id, 'knowledge_source' AS reference_type
                    FROM skill_kb_bindings WHERE doc_id=%s AND enabled IS TRUE ORDER BY skill_id""",
                (row["doc_id"],),
            )
            result = dict(
                snapshot=snapshot(row, bindings),
                **{key: row[key] for key in ("doc_type", "doc_title", "kb_tier", "source_channel", "folder_id", "folder_name")},
                source_suffix=suffix, coverage="skipped_non_pdf", units=[],
            )
            if not row["file_id"]:
                result["coverage"] = "no_source_file"
            if suffix == ".pdf":
                try:
                    ir = load_document_ir_view(conn, row["active_parse_run_id"], include_unreliable=True)["document_ir"]
                except (OSError, ValueError):
                    result["coverage"] = "ir_unavailable"
                else:
                    units = pdf_source_units(ir, is_pdf=True)
                    result.update(coverage="available", units=[asdict(unit) for unit in units])
            print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
