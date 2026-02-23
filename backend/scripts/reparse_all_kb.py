#!/usr/bin/env python3
"""Batch reparse all KB documents with new semantic chunking + contextual enrichment.

Usage:
    cd backend
    .venv/bin/python3 scripts/reparse_all_kb.py
"""
from __future__ import annotations

import subprocess
import sys
import time
import traceback


def _mac_notify(title: str, message: str) -> None:
    """Send a macOS desktop notification."""
    try:
        subprocess.run([
            "osascript", "-e",
            f'display notification "{message}" with title "{title}" sound name "Glass"'
        ], timeout=5, check=False)
    except Exception:
        pass
from pathlib import Path

# Ensure the backend root is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import init_db, get_conn, fetch_all
from app.services.kb_service import reparse_kb_document


def main() -> None:
    print("=== KB Reparse: Schema Migration + Semantic Rechunking ===\n")

    # Step 1: Run schema migration (adds new columns if needed)
    print("[1/3] Running schema migration...")
    init_db()
    print("  ✅ Schema migration complete\n")

    # Step 2: Get all KB documents
    with get_conn() as conn:
        docs = fetch_all(conn, "SELECT doc_id, doc_title, parse_status FROM kb_documents ORDER BY created_at")

    total = len(docs)
    print(f"[2/3] Found {total} KB documents\n")

    if total == 0:
        print("No documents to reparse.")
        return

    # Step 3: Reparse each document
    print(f"[3/3] Reparsing {total} documents with semantic chunking...\n")
    success = 0
    failed = 0
    first_error = None
    start = time.time()

    for idx, doc in enumerate(docs, 1):
        doc_id = doc["doc_id"]
        title = doc["doc_title"]
        short_title = title[:50] + "..." if len(title) > 50 else title

        try:
            with get_conn() as conn:
                result = reparse_kb_document(conn, doc_id)
                # get_conn's context manager auto-commits on success
            chunk_count = result.get("chunk_count", "?")
            avg_len = result.get("avg_chunk_len", "?")
            print(f"  [{idx}/{total}] ✅ {short_title} → {chunk_count} chunks (avg {avg_len} chars)")
            success += 1
        except Exception as e:
            err_msg = str(e)[:120]
            print(f"  [{idx}/{total}] ❌ {short_title} → {err_msg}")
            if not first_error:
                first_error = traceback.format_exc()
            failed += 1

    elapsed = time.time() - start
    print(f"\n=== Done in {elapsed:.1f}s ===")
    print(f"  Success: {success}/{total}")
    if failed:
        print(f"  Failed:  {failed}/{total}")

    if first_error:
        print(f"\n=== First Error Traceback ===")
        print(first_error[:2000])

    # Final stats
    try:
        with get_conn() as conn:
            stats = fetch_all(
                conn,
                """
                SELECT COUNT(*) as total_chunks,
                       ROUND(AVG(LENGTH(chunk_text))) as avg_len,
                       MIN(LENGTH(chunk_text)) as min_len,
                       MAX(LENGTH(chunk_text)) as max_len
                FROM kb_chunks
                """
            )[0]
            enriched = fetch_all(
                conn,
                "SELECT COUNT(*) as cnt FROM kb_chunks WHERE context_prefix IS NOT NULL AND context_prefix != ''"
            )[0]["cnt"]

        print(f"\n=== New KB Stats ===")
        print(f"  Total chunks: {stats['total_chunks']}")
        print(f"  Avg length:   {stats['avg_len']} chars")
        print(f"  Range:         [{stats['min_len']}-{stats['max_len']}]")
        print(f"  Enriched:      {enriched}/{stats['total_chunks']}")
    except Exception as e:
        print(f"\nStats query error: {e}")

    # macOS desktop notification
    if failed == 0:
        _mac_notify("KB Reparse ✅", f"全部完成 {success}/{total}，共 {elapsed:.0f}s")
    else:
        _mac_notify("KB Reparse ⚠️", f"成功 {success}/{total}，失败 {failed}/{total}")


if __name__ == "__main__":
    main()
