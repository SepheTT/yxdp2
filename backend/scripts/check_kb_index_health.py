"""Check KB chunk/index count consistency.

Read-only diagnostic for kb_chunks -> retrieval_chunks -> Qdrant. It reports
documents where the local KB source table and retrieval indexes disagree.
"""
from __future__ import annotations

import argparse
import json
from typing import Any

from app.core.database import fetch_all, get_conn, init_pool
from app.retrieval.pg_fts import ensure_pg_schema, get_retrieval_chunks_table
from app.retrieval.vector_qdrant import count_qdrant_points_by_doc


def inspect_kb_index_health(*, limit: int, include_qdrant: bool) -> dict[str, Any]:
    init_pool()
    ensure_pg_schema()
    rc_table = get_retrieval_chunks_table()
    with get_conn() as conn:
        rows = fetch_all(
            conn,
            f"""
            SELECT
              d.doc_id,
              d.doc_title,
              d.parse_status,
              d.index_status,
              d.is_searchable,
              COALESCE(kc.local_cnt, 0) AS local_cnt,
              COALESCE(rc.remote_cnt, 0) AS retrieval_cnt
            FROM kb_documents d
            LEFT JOIN (
              SELECT doc_id, COUNT(1) AS local_cnt
              FROM kb_chunks
              GROUP BY doc_id
            ) kc ON kc.doc_id = d.doc_id
            LEFT JOIN (
              SELECT doc_id, COUNT(1) AS remote_cnt
              FROM {rc_table}
              WHERE source_scope = 'kb'
              GROUP BY doc_id
            ) rc ON rc.doc_id = d.doc_id
            WHERE COALESCE(kc.local_cnt, 0) > 0
               OR COALESCE(rc.remote_cnt, 0) > 0
            ORDER BY d.created_at DESC
            LIMIT %s
            """,
            (max(1, int(limit)),),
        )

    items: list[dict[str, Any]] = []
    mismatch_count = 0
    qdrant_error_count = 0
    for row in rows:
        local_cnt = int(row.get("local_cnt") or 0)
        retrieval_cnt = int(row.get("retrieval_cnt") or 0)
        qdrant_cnt: int | None = None
        qdrant_error: str | None = None
        if include_qdrant:
            try:
                qdrant_cnt = count_qdrant_points_by_doc(str(row.get("doc_id") or ""))
            except Exception as exc:  # noqa: BLE001
                qdrant_error = str(exc)[:200]
                qdrant_error_count += 1

        mismatches: list[str] = []
        if local_cnt != retrieval_cnt:
            mismatches.append("kb_chunks_vs_retrieval_chunks")
        if include_qdrant and qdrant_cnt is not None and local_cnt != qdrant_cnt:
            mismatches.append("kb_chunks_vs_qdrant")
        if qdrant_error:
            mismatches.append("qdrant_count_error")
        if mismatches:
            mismatch_count += 1
        items.append(
            {
                "doc_id": row.get("doc_id"),
                "doc_title": row.get("doc_title"),
                "parse_status": row.get("parse_status"),
                "index_status": row.get("index_status"),
                "is_searchable": bool(row.get("is_searchable")),
                "kb_chunks_count": local_cnt,
                "retrieval_chunks_count": retrieval_cnt,
                "qdrant_points_count": qdrant_cnt,
                "qdrant_error": qdrant_error,
                "mismatches": mismatches,
            }
        )

    return {
        "checked": len(items),
        "mismatched": mismatch_count,
        "qdrant_errors": qdrant_error_count,
        "items": items,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--skip-qdrant", action="store_true", help="Only compare kb_chunks and retrieval_chunks.")
    parser.add_argument("--only-mismatches", action="store_true")
    args = parser.parse_args()

    report = inspect_kb_index_health(limit=args.limit, include_qdrant=not args.skip_qdrant)
    if args.only_mismatches:
        report["items"] = [item for item in report["items"] if item["mismatches"]]
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
