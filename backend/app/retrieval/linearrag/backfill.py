"""Backfill CLI: Build Tri-Graph for existing KB documents.

Usage:
    cd backend && python -m app.retrieval.linearrag.backfill [--force] [--domain general] [--fix-entity-count] [--scan-stale]
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def backfill_all(batch_size: int = 50, force: bool = False, domain: str = "medical") -> dict:
    """Build Tri-Graph for all indexed KB documents that don't have trigraph data.

    Args:
        batch_size: Number of documents per batch.
        force: When True, rebuild ALL indexed documents including those
               previously marked with the empty-entity sentinel.
        domain: 'medical' (default) or 'general'. Controls which NER strategy
                is used for entity extraction.

    Each document uses an independent connection. Failures are skipped.
    Returns: {"total": N, "success": M, "failed": K, "errors": [...]}
    """
    import uuid

    from app.core.database import execute, get_conn
    from app.retrieval.linearrag import BACKFILL_EMPTY_SENTINEL
    from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document

    # Find documents needing trigraph build
    with get_conn() as conn:
        # D14: completeness is judged per *active parse run*, never doc-only —
        # a document whose graph belongs to a superseded version still needs a
        # build for the version that is actually being served.
        if force:
            rows = conn.execute(
                """SELECT doc_id, active_parse_run_id FROM kb_documents
                   WHERE index_status = 'success'
                   ORDER BY created_at""",
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT d.doc_id, d.active_parse_run_id
                   FROM kb_documents d
                   LEFT JOIN trigraph_entities te
                     ON te.doc_id = d.doc_id
                    AND ((d.active_parse_run_id IS NOT NULL AND te.parse_run_id = d.active_parse_run_id)
                         OR (d.active_parse_run_id IS NULL AND te.parse_run_id IS NULL))
                   WHERE d.index_status = 'success'
                     AND te.entity_id IS NULL
                   ORDER BY d.created_at""",
            ).fetchall()
        targets = [
            (str(row["doc_id"]), str(row.get("active_parse_run_id") or "") or None)
            for row in rows
        ]
        doc_ids = [doc_id for doc_id, _ in targets]
        run_by_doc = dict(targets)

    total = len(doc_ids)
    success = 0
    failed = 0
    errors: list[str] = []

    for i in range(0, total, batch_size):
        batch = doc_ids[i : i + batch_size]
        for doc_id in batch:
            try:
                with get_conn() as conn:
                    stats = build_trigraph_for_document(
                        conn,
                        doc_id=doc_id,
                        domain=domain,
                        parse_run_id=run_by_doc.get(doc_id),
                    )
                    entity_count = stats.get("entities", 0)
                    # If document yielded zero entities, insert a sentinel row
                    # so this doc won't be re-scanned on subsequent backfill runs.
                    if entity_count == 0:
                        execute(
                            conn,
                            """INSERT INTO trigraph_entities(entity_id, entity_text, entity_type, doc_id,
                                 parse_run_id, created_at)
                               VALUES (%s, %s, %s, %s, %s, now())
                               ON CONFLICT (entity_id) DO NOTHING""",
                            (str(uuid.uuid4()), "", BACKFILL_EMPTY_SENTINEL, doc_id,
                             run_by_doc.get(doc_id)),
                        )
                    # Update graph metadata
                    execute(
                        conn,
                        """UPDATE kb_documents
                           SET graph_status = 'success', graph_domain = %s,
                               graph_entity_count = %s, graph_built_at = NOW(),
                               graph_domain_stale = FALSE
                           WHERE doc_id = %s""",
                        (domain, entity_count, doc_id),
                    )
                    conn.commit()
                    success += 1
                    logger.info("Built trigraph for %s (domain=%s): %s", doc_id, domain, stats)
            except Exception as exc:
                failed += 1
                msg = f"{doc_id}: {type(exc).__name__}: {exc}"
                errors.append(msg)
                logger.warning("Failed to build trigraph for %s: %s", doc_id, exc)

    return {"total": total, "success": success, "failed": failed, "errors": errors}


def fix_entity_counts() -> dict:
    """Backfill graph_entity_count for documents with graph_status='success'."""
    from app.core.database import execute, get_conn
    from app.retrieval.linearrag import BACKFILL_EMPTY_SENTINEL

    with get_conn() as conn:
        rows = conn.execute(
            """SELECT d.doc_id, COUNT(te.entity_id) AS cnt
               FROM kb_documents d
               LEFT JOIN trigraph_entities te
                 ON te.doc_id = d.doc_id AND te.entity_type != %s
                AND ((d.active_parse_run_id IS NOT NULL AND te.parse_run_id = d.active_parse_run_id)
                     OR (d.active_parse_run_id IS NULL AND te.parse_run_id IS NULL))
               WHERE d.graph_status = 'success'
               GROUP BY d.doc_id""",
            (BACKFILL_EMPTY_SENTINEL,),
        ).fetchall()

        updated = 0
        for r in rows:
            execute(
                conn,
                "UPDATE kb_documents SET graph_entity_count = %s WHERE doc_id = %s",
                (r["cnt"], r["doc_id"]),
            )
            updated += 1
        conn.commit()

    return {"scanned": len(rows), "updated": updated}


if __name__ == "__main__":
    import argparse
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

    parser = argparse.ArgumentParser(description="Backfill Tri-Graph for KB documents")
    parser.add_argument("--force", action="store_true",
                        help="Rebuild ALL indexed documents (including previously empty ones)")
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument("--domain", default="medical", choices=["medical", "general"],
                        help="NER domain to use for entity extraction (default: medical)")
    parser.add_argument("--fix-entity-count", action="store_true",
                        help="Backfill graph_entity_count for existing successful graphs")
    parser.add_argument("--scan-stale", action="store_true",
                        help="Scan and mark/clear stale graph_domain flags")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    from app.core.database import init_db
    init_db()

    if args.fix_entity_count:
        result = fix_entity_counts()
        print(f"Fix entity counts done: {result}")
    elif args.scan_stale:
        from app.core.database import get_conn
        from app.services.trigraph_orchestrator import scan_stale_domains
        with get_conn() as conn:
            result = scan_stale_domains(conn)
            conn.commit()
        print(f"Scan stale done: {result}")
    else:
        result = backfill_all(batch_size=args.batch_size, force=args.force, domain=args.domain)
        print(f"Backfill done: {result}")
