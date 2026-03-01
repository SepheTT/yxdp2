"""Backfill CLI: Build Tri-Graph for existing KB documents.

Usage:
    cd backend && python -m app.retrieval.linearrag.backfill [--force]
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def backfill_all(batch_size: int = 50, force: bool = False) -> dict:
    """Build Tri-Graph for all indexed KB documents that don't have trigraph data.

    Args:
        batch_size: Number of documents per batch.
        force: When True, rebuild ALL indexed documents including those
               previously marked with the empty-entity sentinel.  Existing
               trigraph data (including sentinels) is deleted by
               build_trigraph_for_document's idempotent DELETE-before-INSERT.

    Each document uses an independent connection. Failures are skipped.
    Returns: {"total": N, "success": M, "failed": K, "errors": [...]}
    """
    import uuid

    from app.core.database import execute, get_conn
    from app.retrieval.linearrag import BACKFILL_EMPTY_SENTINEL
    from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

    # Find documents needing trigraph build
    with get_conn() as conn:
        if force:
            rows = conn.execute(
                """SELECT doc_id FROM kb_documents
                   WHERE index_status = 'success'
                   ORDER BY created_at""",
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT d.doc_id
                   FROM kb_documents d
                   LEFT JOIN trigraph_entities te ON d.doc_id = te.doc_id
                   WHERE d.index_status = 'success'
                     AND te.entity_id IS NULL
                   ORDER BY d.created_at""",
            ).fetchall()
        doc_ids = [str(row["doc_id"]) for row in rows]

    total = len(doc_ids)
    success = 0
    failed = 0
    errors: list[str] = []

    for i in range(0, total, batch_size):
        batch = doc_ids[i : i + batch_size]
        for doc_id in batch:
            try:
                with get_conn() as conn:
                    stats = build_trigraph_for_document(conn, doc_id=doc_id)
                    # If document yielded zero entities, insert a sentinel row
                    # so this doc won't be re-scanned on subsequent backfill runs.
                    if stats.get("entities", 0) == 0:
                        execute(
                            conn,
                            """INSERT INTO trigraph_entities(entity_id, entity_text, entity_type, doc_id, created_at)
                               VALUES (%s, %s, %s, %s, now())
                               ON CONFLICT (entity_id) DO NOTHING""",
                            (str(uuid.uuid4()), "", BACKFILL_EMPTY_SENTINEL, doc_id),
                        )
                    conn.commit()
                    success += 1
                    logger.info("Built trigraph for %s: %s", doc_id, stats)
            except Exception as exc:
                failed += 1
                msg = f"{doc_id}: {type(exc).__name__}: {exc}"
                errors.append(msg)
                logger.warning("Failed to build trigraph for %s: %s", doc_id, exc)

    return {"total": total, "success": success, "failed": failed, "errors": errors}


if __name__ == "__main__":
    import argparse
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

    parser = argparse.ArgumentParser(description="Backfill Tri-Graph for KB documents")
    parser.add_argument("--force", action="store_true",
                        help="Rebuild ALL indexed documents (including previously empty ones)")
    parser.add_argument("--batch-size", type=int, default=50)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    from app.core.database import init_db
    init_db()

    result = backfill_all(batch_size=args.batch_size, force=args.force)
    print(f"Backfill done: {result}")
