#!/usr/bin/env python3
"""Read-only active-run PDF coverage audit. JSON lines, metadata only.

Run with the backend Python and --dsn (or PG_DSN). No app configuration/.env,
OCR, model, service control or reparse call is loaded.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.parsing.page_coverage import pdf_page_states


def audit(conn):
    documents = conn.execute("""SELECT d.doc_id,d.active_parse_run_id,d.total_pages,
        f.stored_path,f.storage_backend FROM kb_documents d
        LEFT JOIN files f ON f.file_id=d.source_file_id
        WHERE d.active_parse_run_id IS NOT NULL ORDER BY d.doc_id""").fetchall()
    for d in documents:
        run = d["active_parse_run_id"]
        chunks = {r["page_no"] for r in conn.execute(
            'SELECT DISTINCT page_no FROM kb_chunks WHERE doc_id=%s AND parse_run_id=%s', (d["doc_id"], run))}
        units = {r["page_no"] for r in conn.execute(
            'SELECT DISTINCT page_no FROM document_blocks WHERE parse_run_id=%s', (run,))}
        for row in conn.execute('SELECT page_no,page_numbers_json FROM document_tables WHERE parse_run_id=%s', (run,)):
            numbers = json.loads(row["page_numbers_json"] or '[]')
            units.update(numbers or [row["page_no"]])
        units.update(r["page_no"] for r in conn.execute(
            'SELECT DISTINCT page_no FROM document_table_cells WHERE parse_run_id=%s', (run,)))
        path = Path(d["stored_path"]) if d.get("stored_path") else None
        if path and path.suffix.lower() != '.pdf':
            continue
        error = None
        try:
            states = pdf_page_states(path) if path and path.is_file() else None
            if states is None:
                error = 'source_unavailable'
        except Exception:
            states, error = None, 'source_check_unavailable'
        if states is None:
            states = {n: 'source_check_unavailable' for n in range(1, int(d["total_pages"] or 0) + 1)}
        missing = [{"page_no": n, "classification": "true_blank" if state == 'blank' else
                    'source_check_unavailable' if state == 'source_check_unavailable' else 'suspected_page_loss',
                    "source_state": state, "has_ir_units": n in units, "has_chunks": n in chunks}
                   for n, state in states.items() if n not in chunks or n not in units]
        if missing or error:
            yield {"doc_id": d["doc_id"], "active_parse_run_id": run,
                   "missing_pages": missing, **({"error": error} if error else {})}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn', default=os.environ.get('PG_DSN'))
    args = parser.parse_args()
    if not args.dsn:
        parser.error('--dsn or PG_DSN is required (no .env is read)')
    import psycopg
    from psycopg.rows import dict_row
    # libpq enforces read-only even before the first SQL statement.
    with psycopg.connect(args.dsn, options='-c default_transaction_read_only=on', row_factory=dict_row) as conn:
        conn.execute('SET default_transaction_read_only=on')
        for result in audit(conn):
            print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
