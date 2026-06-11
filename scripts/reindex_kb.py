#!/usr/bin/env python3
"""Trigger KB reindexing for all pending documents.

Scans kb_documents for records with parse_status='pending' and enqueues
them to the kb_worker via ARQ Redis queue.

Prerequisites:
  - Redis must be running
  - kb-worker must be running (will consume the queued tasks)

Usage:
    cd backend && source .venv/bin/activate
    python ../scripts/reindex_kb.py
    python ../scripts/reindex_kb.py --all    # Re-queue all docs, not just pending
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))


def reindex_kb(*, reindex_all: bool = False):
    import psycopg
    from psycopg.rows import dict_row
    from app.core.config import get_settings

    settings = get_settings()
    conn = psycopg.connect(settings.pg_dsn, row_factory=dict_row)

    if reindex_all:
        docs = conn.execute(
            "SELECT doc_id, doc_title, parse_status FROM kb_documents ORDER BY created_at"
        ).fetchall()
    else:
        docs = conn.execute(
            """SELECT doc_id, doc_title, parse_status FROM kb_documents
               WHERE parse_status IN ('pending', 'failed')
                  OR index_status IN ('queued', 'pending', 'failed')
               ORDER BY created_at"""
        ).fetchall()

    if not docs:
        print("No documents need reindexing.")
        conn.close()
        return

    print(f"Found {len(docs)} documents to reindex:")
    for d in docs:
        print(f"  {d['doc_title']} (parse={d['parse_status']})")

    # Check Redis connectivity
    import redis
    redis_url = settings.redis_url or "redis://127.0.0.1:6379"
    try:
        r = redis.from_url(redis_url)
        r.ping()
        print(f"\nRedis OK ({redis_url})")
    except Exception as e:
        print(f"\nERROR: Cannot connect to Redis ({redis_url}): {e}")
        print("Please start Redis first: docker-compose up -d redis")
        conn.close()
        sys.exit(1)

    # Enqueue tasks
    import uuid
    from app.core.database import execute

    enqueued = 0
    for d in docs:
        doc_id = d["doc_id"]
        job_id = f"seed-reindex-{uuid.uuid4()}"
        try:
            # Reset status to pending/queued
            execute(
                conn,
                """UPDATE kb_documents
                   SET parse_status = 'pending', index_status = 'queued',
                       is_searchable = FALSE, active_job_id = %s,
                       status_updated_at = NOW()
                   WHERE doc_id = %s""",
                (job_id, doc_id),
            )

            # Enqueue via ARQ's Redis protocol
            import json
            import time
            job_data = {
                "function": "index_kb_document",
                "args": [doc_id],
                "kwargs": {},
                "job_id": job_id,
                "enqueue_time_ms": int(time.time() * 1000),
                "queue_name": "arq:kb_ingest",
            }
            r.rpush("arq:kb_ingest", json.dumps(job_data))
            enqueued += 1
        except Exception as e:
            print(f"  Failed to enqueue {doc_id}: {e}")

    conn.commit()

    # Post-enqueue status snapshot (PR4: output only, core flow unchanged).
    # Enqueued docs are now parse_status='pending' / index_status='queued';
    # the kb-worker flips them to index_status='success' + is_searchable=true
    # when done (or index_status='failed' on error).
    try:
        status_rows = conn.execute(
            """SELECT COALESCE(index_status, '(null)') AS k, COUNT(*) AS n
                 FROM kb_documents GROUP BY 1 ORDER BY 1"""
        ).fetchall()
        print("\nCurrent kb_documents index_status counts:")
        for row in status_rows:
            print(f"  {row['k']}: {row['n']}")
    except Exception as e:
        print(f"\n(status snapshot unavailable: {e})")
    conn.close()

    print(f"\nEnqueued {enqueued}/{len(docs)} documents for reindexing.")
    print("The kb-worker will process them automatically.")
    print("NOTE: enqueued != done. Reindexing is asynchronous; wait until the")
    print("target docs reach is_searchable=true AND index_status='success',")
    print("then re-run verify.sh (it reports queued/pending docs as warn, not pass).")
    print("\nMonitor progress:")
    print("  docker-compose logs -f kb-worker")


def main():
    parser = argparse.ArgumentParser(description="Trigger KB reindexing")
    parser.add_argument("--all", action="store_true", help="Reindex all docs, not just pending")
    args = parser.parse_args()
    reindex_kb(reindex_all=args.all)


if __name__ == "__main__":
    main()
