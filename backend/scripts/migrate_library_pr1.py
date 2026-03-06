#!/usr/bin/env python3
"""PR1-library: Backfill migration for unified library schema.

Idempotent — safe to run multiple times.

Handles:
1. files.owner_user_id backfill from uploaded_by (3-category rule)
2. files.visibility_scope / source_channel defaults
3. kb_documents.visibility_scope / owner_user_id / is_searchable backfill
4. kb_documents.parse_sources_json backfill from compound parse_status
5. retrieval_chunks new column defaults (lifecycle_status, is_searchable)

Usage:
    cd backend && source .venv/bin/activate
    python scripts/migrate_library_pr1.py [--dry-run]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# Allow running from backend/ or project root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import get_settings  # noqa: E402
from app.core.database_pg import get_engine, init_pg_tables  # noqa: E402
from sqlalchemy import text  # noqa: E402


def _parse_compound_status(compound: str) -> tuple[str, list[str]]:
    """Parse compound parse_status like 'success_docling_ocrmypdf' into
    (status, sources_list).

    Returns:
        (parse_status, parse_sources_json_list)

    Examples:
        'success_docling' -> ('success', ['docling'])
        'success_docling_ocrmypdf' -> ('success', ['docling', 'ocrmypdf'])
        'success_placeholder' -> ('success', [])
        'success_paddle_ocr' -> ('success', ['paddleocr'])
        'success_textlayer' -> ('success', ['textlayer'])
        'pending' -> ('pending', [])
        'failed' -> ('failed', [])
        'running' -> ('running', [])
    """
    if not compound:
        return ("pending", [])

    compound = compound.strip().lower()

    # Non-success statuses
    if compound in ("pending", "running", "failed"):
        return (compound, [])

    # Must start with 'success'
    if not compound.startswith("success"):
        return (compound, [])

    # Plain 'success' with no suffix
    if compound == "success":
        return ("success", [])

    # Strip 'success_' prefix
    suffix = compound[len("success_"):]
    if not suffix:
        return ("success", [])

    # Special cases
    if suffix == "placeholder":
        return ("success", [])

    # Normalize 'paddle_ocr' -> 'paddleocr'
    suffix = suffix.replace("paddle_ocr", "paddleocr")

    # Split remaining by underscore to get sources
    sources = [s for s in suffix.split("_") if s]
    return ("success", sources)


def run_migration(*, dry_run: bool = False) -> None:
    if not dry_run:
        # Ensure schema columns exist (DDL — not transactional, cannot rollback)
        init_pg_tables()
    else:
        print("  [DRY RUN] Skipping init_pg_tables() — DDL is not rollback-safe")

    engine = get_engine()
    with engine.begin() as conn:
        # ── Step 0: Dedup kb_documents.source_file_id ──
        # Required before the unique index can be created.
        # Cascade-deletes orphaned kb_chunks and skill_kb_bindings.
        dup_count = conn.execute(text("""
            SELECT COUNT(*) AS cnt FROM (
                SELECT source_file_id
                FROM kb_documents
                WHERE source_file_id IS NOT NULL
                GROUP BY source_file_id
                HAVING COUNT(*) > 1
            ) dupes
        """)).scalar()

        if dup_count and dup_count > 0:
            print(f"  Found {dup_count} duplicated source_file_id groups, deduping...")
            conn.execute(text("""
                WITH dups AS (
                    SELECT doc_id FROM (
                        SELECT doc_id,
                               ROW_NUMBER() OVER (
                                   PARTITION BY source_file_id
                                   ORDER BY created_at DESC, doc_id DESC
                               ) AS rn
                        FROM kb_documents
                        WHERE source_file_id IS NOT NULL
                    ) ranked
                    WHERE rn > 1
                )
                DELETE FROM kb_chunks WHERE doc_id IN (SELECT doc_id FROM dups)
            """))
            conn.execute(text("""
                WITH dups AS (
                    SELECT doc_id FROM (
                        SELECT doc_id,
                               ROW_NUMBER() OVER (
                                   PARTITION BY source_file_id
                                   ORDER BY created_at DESC, doc_id DESC
                               ) AS rn
                        FROM kb_documents
                        WHERE source_file_id IS NOT NULL
                    ) ranked
                    WHERE rn > 1
                )
                DELETE FROM skill_kb_bindings WHERE doc_id IN (SELECT doc_id FROM dups)
            """))
            result = conn.execute(text("""
                DELETE FROM kb_documents
                WHERE doc_id IN (
                    SELECT doc_id FROM (
                        SELECT doc_id,
                               ROW_NUMBER() OVER (
                                   PARTITION BY source_file_id
                                   ORDER BY created_at DESC, doc_id DESC
                               ) AS rn
                        FROM kb_documents
                        WHERE source_file_id IS NOT NULL
                    ) ranked
                    WHERE rn > 1
                )
            """))
            print(f"  Deduped: deleted {result.rowcount} duplicate kb_documents")
        else:
            print("  No source_file_id duplicates found")

        # Now create unique index (safe after dedup)
        conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_kb_documents_source_file
            ON kb_documents(source_file_id)
            WHERE source_file_id IS NOT NULL
        """))
        print("  Unique index uq_kb_documents_source_file ensured")
        # ── Step 1: Backfill files.owner_user_id ──
        # Category A: known user (non-'default') -> owner_user_id = uploaded_by
        result = conn.execute(text("""
            UPDATE files
            SET owner_user_id = uploaded_by,
                visibility_scope = 'user'
            WHERE owner_user_id IS NULL
              AND uploaded_by IS NOT NULL
              AND uploaded_by != 'default'
        """))
        print(f"  files: backfilled {result.rowcount} rows with known user_id")

        # Category B: uploaded_by='default' AND has system KB doc
        result = conn.execute(text("""
            UPDATE files
            SET owner_user_id = 'system',
                visibility_scope = 'system'
            WHERE owner_user_id IS NULL
              AND (uploaded_by = 'default' OR uploaded_by IS NULL)
              AND file_id IN (
                  SELECT source_file_id FROM kb_documents
                  WHERE source_file_id IS NOT NULL
              )
        """))
        print(f"  files: backfilled {result.rowcount} rows as system (default + has KB doc)")

        # Category C: uploaded_by='default' AND no system KB doc
        result = conn.execute(text("""
            UPDATE files
            SET owner_user_id = 'legacy_default',
                visibility_scope = 'user'
            WHERE owner_user_id IS NULL
              AND (uploaded_by = 'default' OR uploaded_by IS NULL)
        """))
        print(f"  files: backfilled {result.rowcount} rows as legacy_default")

        # ── Step 2: Backfill files.source_channel ──
        result = conn.execute(text("""
            UPDATE files
            SET source_channel = 'legacy'
            WHERE source_channel IS NULL
        """))
        print(f"  files: set source_channel=legacy for {result.rowcount} rows")

        # ── Step 3: Backfill kb_documents ──
        # Copy visibility_scope and owner_user_id from files via source_file_id
        result = conn.execute(text("""
            UPDATE kb_documents kd
            SET visibility_scope = f.visibility_scope,
                owner_user_id = f.owner_user_id,
                source_channel = f.source_channel
            FROM files f
            WHERE kd.source_file_id = f.file_id
              AND kd.owner_user_id IS NULL
              AND f.owner_user_id IS NOT NULL
        """))
        print(f"  kb_documents: backfilled {result.rowcount} rows from files join")

        # For kb_documents without source_file_id, mark as system
        result = conn.execute(text("""
            UPDATE kb_documents
            SET visibility_scope = 'system',
                owner_user_id = 'system',
                source_channel = 'legacy'
            WHERE owner_user_id IS NULL
              AND source_file_id IS NULL
        """))
        print(f"  kb_documents: backfilled {result.rowcount} orphan rows as system")

        # ── Step 4: Backfill kb_documents.is_searchable ──
        result = conn.execute(text("""
            UPDATE kb_documents
            SET is_searchable = TRUE
            WHERE index_status = 'success'
              AND (is_searchable IS NULL OR is_searchable = FALSE)
        """))
        print(f"  kb_documents: set is_searchable=true for {result.rowcount} indexed docs")

        # ── Step 5: Backfill kb_documents.parse_sources_json + normalize parse_status ──
        # Fetch all rows with compound parse_status and no parse_sources_json
        rows = conn.execute(text("""
            SELECT doc_id, parse_status
            FROM kb_documents
            WHERE parse_sources_json IS NULL
              AND parse_status IS NOT NULL
        """)).fetchall()

        updated_count = 0
        for row in rows:
            doc_id = row[0]
            compound = row[1]
            new_status, sources = _parse_compound_status(compound)
            sources_json = json.dumps(sources)
            conn.execute(
                text("""
                    UPDATE kb_documents
                    SET parse_sources_json = :sources_json,
                        parse_status = :new_status
                    WHERE doc_id = :doc_id
                      AND parse_sources_json IS NULL
                """),
                {"doc_id": doc_id, "sources_json": sources_json, "new_status": new_status},
            )
            updated_count += 1
        print(f"  kb_documents: backfilled parse_sources_json + normalized parse_status for {updated_count} docs")

        if dry_run:
            print("\n  [DRY RUN] Rolling back all changes.")
            conn.rollback()
        else:
            print("\n  Migration committed.")


if __name__ == "__main__":
    dry_run = "--dry-run" in sys.argv
    print(f"PR1-library migration (dry_run={dry_run})")
    print(f"  PG_DSN: {get_settings().pg_dsn[:40]}...")
    run_migration(dry_run=dry_run)
    print("Done.")
