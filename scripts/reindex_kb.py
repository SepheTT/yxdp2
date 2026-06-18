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
            """SELECT d.doc_id, d.doc_title, d.parse_status, d.index_status,
                      d.source_file_id, f.file_id AS joined_file_id
                 FROM kb_documents d
                 LEFT JOIN files f ON f.file_id = d.source_file_id
                ORDER BY d.created_at"""
        ).fetchall()
    else:
        docs = conn.execute(
            """SELECT d.doc_id, d.doc_title, d.parse_status, d.index_status,
                      d.source_file_id, f.file_id AS joined_file_id
                 FROM kb_documents d
                 LEFT JOIN files f ON f.file_id = d.source_file_id
                WHERE d.parse_status IN ('pending', 'failed')
                   OR d.index_status IN ('queued', 'pending', 'failed')
                ORDER BY d.created_at"""
        ).fetchall()

    if not docs:
        print("No documents need reindexing.")
        conn.close()
        return

    print(f"Found {len(docs)} documents to reindex:")
    for d in docs:
        suffix = ""
        reason = _non_indexable_reason(d)
        if reason:
            suffix = f" [will skip: {reason}]"
        print(f"  {d['doc_title']} (parse={d['parse_status']}){suffix}")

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
    skipped = 0
    for d in docs:
        doc_id = d["doc_id"]
        reason = _non_indexable_reason(d)
        if reason:
            _mark_non_indexable_skipped(conn, doc_id=doc_id, reason=reason)
            skipped += 1
            conn.commit()
            continue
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

            conn.commit()  # Must commit before enqueue so kb-worker can see the updated row.
            _enqueue_kb_ingest_job(doc_id, job_id)
            enqueued += 1
        except Exception as e:
            print(f"  Failed to enqueue {doc_id}: {e}")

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
    if skipped:
        print(f"Skipped {skipped}/{len(docs)} non-indexable placeholder documents.")
    print("The kb-worker will process them automatically.")
    print("NOTE: enqueued != done. Reindexing is asynchronous; wait until the")
    print("target docs reach is_searchable=true AND index_status='success',")
    print("then re-run verify.sh (it reports queued/pending docs as warn, not pass).")
    print("\nMonitor progress:")
    print("  docker-compose logs -f kb-worker")


def _enqueue_kb_ingest_job(doc_id: str, job_id: str) -> None:
    """Enqueue via ARQ's sorted-set protocol, not by writing Redis lists."""
    from app.services.kb_service import KB_INGEST_QUEUE_NAME, _sync_enqueue

    _sync_enqueue("index_kb_document", doc_id, _job_id=job_id, _queue_name=KB_INGEST_QUEUE_NAME)


def _non_indexable_reason(row: dict) -> str:
    """Return why a KB document cannot be parsed/indexed by kb-worker.

    Some runtime seeds carry KB placeholder rows for optional product areas
    without a source file. The kb-worker intentionally joins kb_documents to
    files before parsing; enqueueing these placeholders creates noisy
    "doc_id not found" jobs and leaves offline verify stuck in queued/pending.
    """
    if not row.get("source_file_id"):
        return "source_file_id is empty"
    if not row.get("joined_file_id"):
        return "source file row is missing"
    return ""


def _mark_non_indexable_skipped(conn, *, doc_id: str, reason: str) -> None:
    from app.core.database import execute

    execute(
        conn,
        """UPDATE kb_documents
              SET parse_status = 'skipped',
                  index_status = 'skipped',
                  is_searchable = FALSE,
                  active_job_id = NULL,
                  last_parse_error_text = NULL,
                  last_index_error_text = %s,
                  status_updated_at = NOW()
            WHERE doc_id = %s""",
        (f"offline reindex skipped non-indexable placeholder: {reason}", doc_id),
    )


def main():
    parser = argparse.ArgumentParser(description="Trigger KB reindexing")
    parser.add_argument("--all", action="store_true", help="Reindex all docs, not just pending")
    args = parser.parse_args()
    reindex_kb(reindex_all=args.all)


if __name__ == "__main__":
    main()
