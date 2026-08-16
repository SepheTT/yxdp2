#!/usr/bin/env python3
"""Read-only three-way consistency check for canonical document projections.

For each document this compares the exact *active* parse/projection pair across
the three places it must be identical (plan §9.2):

    set(kb_chunks.kb_chunk_id       where parse/projection = active)
 == set(retrieval_chunks.chunk_id   where source_scope='kb' and parse/projection = active)
 == set(Qdrant payload chunk_id     where source_scope='kb' and parse/projection = active)

and compares the builder's full-text ``text_hash`` sets rather than the stored
display text, because PG and Qdrant may truncate for display/transport while the
hash is always computed over the canonical chunk text (D10).

It also asserts the negative half of the contract: an active run must have no
rows or points carrying a projection token other than the one that was
activated, otherwise a fenced worker's leftovers are being served.

Exit codes (frozen by §10):

    0  every checked document is consistent
    1  at least one consistency failure
    2  a dependency was unavailable, so the result is inconclusive

"Inconclusive" is never reported as success: a missing Qdrant is exactly the
condition under which a silent pass would be most misleading.

Usage:
    python scripts/document_ir_index_consistency.py --doc <doc_id>
    python scripts/document_ir_index_consistency.py --allowlist <file.txt>
    python scripts/document_ir_index_consistency.py --all [--limit N]
    python scripts/document_ir_index_consistency.py --all --json report.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

EXIT_OK = 0
EXIT_INCONSISTENT = 1
EXIT_INCONCLUSIVE = 2


class Inconclusive(RuntimeError):
    """A dependency was unavailable; the check could not be completed."""


def _load_documents(conn: Any, *, doc_ids: list[str] | None, limit: int | None) -> list[dict[str, Any]]:
    from app.core.database import fetch_all

    sql = """
        SELECT doc_id, doc_title, source_channel, active_parse_run_id,
               active_retrieval_projection_id,
               latest_parse_run_id, index_status, availability_state,
               active_projection_hash
          FROM kb_documents
    """
    params: tuple[Any, ...] = ()
    if doc_ids:
        sql += " WHERE doc_id = ANY(%s)"
        params = (doc_ids,)
    sql += " ORDER BY created_at DESC"
    if limit:
        sql += f" LIMIT {int(limit)}"
    return [dict(row) for row in fetch_all(conn, sql, params)]


def _local_projection(
    conn: Any, doc_id: str, run_id: str, projection_id: str
) -> dict[str, Any]:
    from app.core.database import fetch_all

    rows = fetch_all(
        conn,
        """SELECT kb_chunk_id, text_hash, projection_status, projection_write_token
             FROM kb_chunks
            WHERE doc_id = %s AND parse_run_id = %s AND projection_id = %s""",
        (doc_id, run_id, projection_id),
    )
    return {
        "ids": {str(row["kb_chunk_id"]) for row in rows},
        "text_hashes": {str(row.get("text_hash") or "") for row in rows},
        "tokens": {str(row.get("projection_write_token") or "") for row in rows},
        "unverified": [
            str(row["kb_chunk_id"])
            for row in rows
            if str(row.get("projection_status") or "") != "verified"
        ],
        "count": len(rows),
    }


def _pg_projection(
    conn: Any, doc_id: str, run_id: str, projection_id: str
) -> dict[str, Any]:
    from app.core.database import fetch_all
    from app.retrieval.pg_fts import get_retrieval_chunks_table

    table = get_retrieval_chunks_table()
    rows = fetch_all(
        conn,
        f"""SELECT chunk_id, text_hash, is_searchable, projection_write_token
              FROM {table}
             WHERE source_scope = 'kb' AND doc_id = %s AND run_id = %s
               AND projection_id = %s""",
        (doc_id, run_id, projection_id),
    )
    return {
        "ids": {str(row["chunk_id"]) for row in rows},
        "text_hashes": {str(row.get("text_hash") or "") for row in rows},
        "tokens": {str(row.get("projection_write_token") or "") for row in rows},
        "not_searchable": [
            str(row["chunk_id"]) for row in rows if not row.get("is_searchable")
        ],
        "count": len(rows),
    }


def _qdrant_projection(doc_id: str, run_id: str, projection_id: str) -> dict[str, Any]:
    """Exact-run scroll. Raises `Inconclusive` when Qdrant cannot be reached.

    A doc-level count is deliberately *not* accepted as a substitute: it cannot
    tell an active version from a staged one, which is the whole property being
    checked here.
    """
    try:
        from app.retrieval.vector_qdrant import scroll_qdrant_chunk_identities_by_run
    except ImportError as exc:  # pragma: no cover - primitive not built yet
        raise Inconclusive(f"qdrant_run_scroll_unavailable:{exc}") from exc
    try:
        points = scroll_qdrant_chunk_identities_by_run(
            run_id,
            projection_id=projection_id,
        )
    except Exception as exc:  # noqa: BLE001 - any transport failure is inconclusive
        raise Inconclusive(f"qdrant_unavailable:{exc}") from exc
    if points is None:
        raise Inconclusive("qdrant_disabled")
    return {
        "ids": {str(point.get("chunk_id") or "") for point in points},
        "text_hashes": {str(point.get("text_hash") or "") for point in points},
        "tokens": {str(point.get("projection_write_token") or "") for point in points},
        "count": len(points),
    }


def check_document(conn: Any, document: dict[str, Any]) -> dict[str, Any]:
    doc_id = str(document["doc_id"])
    run_id = str(document.get("active_parse_run_id") or "").strip()
    projection_id = str(
        document.get("active_retrieval_projection_id") or ""
    ).strip()
    result: dict[str, Any] = {
        "doc_id": doc_id,
        "doc_title": document.get("doc_title"),
        "source_channel": document.get("source_channel"),
        "active_parse_run_id": run_id or None,
        "active_retrieval_projection_id": projection_id or None,
        "availability_state": document.get("availability_state"),
        "status": "ok",
        "failures": [],
    }
    if not run_id:
        # Legacy / derived documents keep `run_id IS NULL` on purpose (D12): they
        # are not canonical source projections and are not a failure here.
        result["status"] = "skipped_legacy"
        return result
    if not projection_id:
        result["status"] = "inconclusive"
        result["reason"] = "active_projection_missing"
        return result

    local = _local_projection(conn, doc_id, run_id, projection_id)
    pg = _pg_projection(conn, doc_id, run_id, projection_id)
    try:
        qdrant = _qdrant_projection(doc_id, run_id, projection_id)
    except Inconclusive as exc:
        result["status"] = "inconclusive"
        result["reason"] = str(exc)
        result["counts"] = {"local": local["count"], "pg": pg["count"], "qdrant": None}
        return result

    result["counts"] = {"local": local["count"], "pg": pg["count"], "qdrant": qdrant["count"]}
    failures: list[str] = result["failures"]

    if local["count"] == 0:
        failures.append("active_run_has_no_local_chunks")
    if local["ids"] != pg["ids"]:
        failures.append(
            f"id_set_mismatch_local_vs_pg:+{len(local['ids'] - pg['ids'])}/-{len(pg['ids'] - local['ids'])}"
        )
    if local["ids"] != qdrant["ids"]:
        failures.append(
            f"id_set_mismatch_local_vs_qdrant:+{len(local['ids'] - qdrant['ids'])}"
            f"/-{len(qdrant['ids'] - local['ids'])}"
        )
    # Compare the builder's full-text hashes, never the possibly truncated text.
    if local["text_hashes"] != pg["text_hashes"]:
        failures.append("text_hash_mismatch_local_vs_pg")
    if local["text_hashes"] != qdrant["text_hashes"]:
        failures.append("text_hash_mismatch_local_vs_qdrant")
    if local["unverified"]:
        failures.append(f"local_rows_not_verified:{len(local['unverified'])}")
    if pg["not_searchable"]:
        failures.append(f"pg_rows_not_searchable:{len(pg['not_searchable'])}")

    # Negative half: exactly one projection token may exist for an active run.
    tokens = {token for token in (local["tokens"] | pg["tokens"] | qdrant["tokens"]) if token}
    if len(tokens) > 1:
        failures.append(f"multiple_projection_tokens:{len(tokens)}")
    result["projection_tokens"] = sorted(tokens)

    if failures:
        result["status"] = "failed"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--doc", help="check a single doc_id")
    group.add_argument("--allowlist", help="file with one doc_id per line")
    group.add_argument("--all", action="store_true", help="read-only summary over every document")
    parser.add_argument("--limit", type=int, default=None, help="cap documents scanned with --all")
    parser.add_argument("--json", dest="json_out", help="write the full report to this path")
    args = parser.parse_args(argv)

    doc_ids: list[str] | None = None
    if args.doc:
        doc_ids = [args.doc.strip()]
    elif args.allowlist:
        path = Path(args.allowlist)
        if not path.is_file():
            print(f"allowlist not found: {path}", file=sys.stderr)
            return EXIT_INCONCLUSIVE
        doc_ids = [
            line.strip()
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        if not doc_ids:
            print("allowlist is empty", file=sys.stderr)
            return EXIT_INCONCLUSIVE

    try:
        from app.core.database import get_conn
    except Exception as exc:  # noqa: BLE001
        print(f"backend import failed: {exc}", file=sys.stderr)
        return EXIT_INCONCLUSIVE

    try:
        with get_conn() as conn:
            documents = _load_documents(conn, doc_ids=doc_ids, limit=args.limit)
            results = [check_document(conn, document) for document in documents]
    except Exception as exc:  # noqa: BLE001 - a dead database is inconclusive
        print(f"database unavailable: {exc}", file=sys.stderr)
        return EXIT_INCONCLUSIVE

    failed = [row for row in results if row["status"] == "failed"]
    inconclusive = [row for row in results if row["status"] == "inconclusive"]
    checked = [row for row in results if row["status"] in {"ok", "failed"}]
    report = {
        "mode": "doc" if args.doc else "allowlist" if args.allowlist else "all",
        "documents_seen": len(results),
        "documents_checked": len(checked),
        "documents_skipped_legacy": sum(1 for row in results if row["status"] == "skipped_legacy"),
        "documents_failed": len(failed),
        "documents_inconclusive": len(inconclusive),
        "results": results,
    }
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
        )

    for row in failed:
        print(f"FAIL {row['doc_id']} run={row['active_parse_run_id']}: {', '.join(row['failures'])}")
    for row in inconclusive:
        print(f"INCONCLUSIVE {row['doc_id']}: {row.get('reason')}")
    print(
        f"checked={len(checked)} failed={len(failed)} "
        f"inconclusive={len(inconclusive)} legacy_skipped={report['documents_skipped_legacy']}"
    )

    if failed:
        return EXIT_INCONSISTENT
    if inconclusive or not checked:
        # No canonical document could be verified end to end — that is not a pass.
        return EXIT_INCONCLUSIVE
    return EXIT_OK


if __name__ == "__main__":
    os.environ.setdefault("PYTHONPYCACHEPREFIX", "/tmp/pycache")
    raise SystemExit(main())
