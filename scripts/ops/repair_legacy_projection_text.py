#!/usr/bin/env python3
"""Restore legacy retrieval text from the hash-verified, active kb_chunks copy.

Default/--scan is read-only (BEGIN READ ONLY, Qdrant reads only). --execute
repairs one document per transaction; rerun after any failure. No source text,
hash, projection identity or vector is changed. JSONL output contains IDs/counts,
never configuration, source text or raw exceptions.

    python scripts/ops/repair_legacy_projection_text.py --scan
    python scripts/ops/repair_legacy_projection_text.py --execute

In a backend container without the repo, stream this file to python - --scan
with PYTHONPATH=/app. This script does not initialize or migrate the database.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

_HERE = Path(__file__).resolve()
_BACKEND = _HERE.parents[2] / "backend" if len(_HERE.parents) > 2 else None
if _BACKEND is not None and _BACKEND.is_dir():
    sys.path.insert(0, str(_BACKEND))

LIVE_DOCUMENTS = """
SELECT d.doc_id, d.active_parse_run_id, d.active_retrieval_projection_id
FROM kb_documents d JOIN files f ON f.file_id=d.source_file_id
WHERE coalesce(f.lifecycle_status, 'active')='active'
  AND d.active_parse_run_id IS NOT NULL AND d.active_retrieval_projection_id IS NOT NULL
"""


class RepairError(ValueError):
    """Only fixed, non-sensitive reason codes may reach operational output."""


def _require(condition, code):
    if not condition:
        raise RepairError(code)


def inspect_chunk(canonical, pg, payload):
    """Plan only known legacy strip/truncate repairs; reject other corruption."""
    from app.services.document_retrieval_projection_service import chunk_text_hash

    evidence, search = canonical.get("evidence_text"), canonical.get("search_text")
    for field, text in (("evidence_text_hash", evidence), ("search_text_hash", search)):
        _require(isinstance(text, str) and bool(text)
                 and chunk_text_hash(text) == canonical.get(field), "canonical_hash_invalid")
    _require(canonical.get("chunk_text") == evidence
             and canonical.get("text_hash") == canonical["evidence_text_hash"], "canonical_text_invalid")
    _require(pg is not None, "pg_copy_missing")
    _require(payload is not None, "qdrant_copy_missing")
    identity = {
        "chunk_id": canonical["kb_chunk_id"], "doc_id": canonical["doc_id"],
        "run_id": canonical["parse_run_id"], "projection_id": canonical["projection_id"],
        "projection_write_token": canonical["projection_write_token"],
        "text_hash": canonical["text_hash"],
        "evidence_text_hash": canonical["evidence_text_hash"],
        "search_text_hash": canonical["search_text_hash"],
        "source_unit_id": canonical["source_unit_id"],
    }
    for label, copy in (("pg", pg), ("qdrant", payload)):
        _require(copy.get("source_scope") == "kb"
                 and all(copy.get(key) == value for key, value in identity.items()), label + "_identity_changed")

    updates = {}
    # chunk_text remains a bounded display preview under the current writer.
    for field, current, legacy in (
        ("evidence_text", evidence, evidence.strip()[:6000]),
        ("search_text", search, search.strip()[:12000]),
        ("chunk_text", evidence[:6000], evidence.strip()[:6000]),
    ):
        if pg.get(field) != current:
            _require(pg.get(field) == legacy, "pg_text_not_legacy")
            updates[field] = current
    vector_text = payload.get("text") != evidence
    if vector_text:
        _require(payload.get("text") == evidence[:1200], "qdrant_text_not_legacy")
    return {"canonical": canonical, "pg": pg, "pg_updates": updates, "qdrant_update": vector_text}


class QdrantCopy:
    def __init__(self, settings):
        _require(settings.vector_backend == "qdrant" and bool(settings.qdrant_url), "qdrant_required")
        self.url = f"{settings.qdrant_url.rstrip('/')}/collections/{settings.qdrant_collection}/points"

    def request(self, suffix, data):
        from app.retrieval.vector_qdrant import _qdrant_request
        code, result = _qdrant_request("POST", self.url + suffix, data)
        _require(code == 200 and result.get("status") == "ok", "qdrant_request_failed")
        return result.get("result")

    def read(self, rows):
        from app.retrieval.vector_qdrant import _point_id
        found = {}
        for offset in range(0, len(rows), 256):
            window = rows[offset:offset + 256]
            points = self.request("", {"ids": [_point_id(r["kb_chunk_id"]) for r in window],
                                       "with_payload": True, "with_vector": False})
            for point in points or []:
                payload = point.get("payload") or {}
                chunk_id = payload.get("chunk_id")
                _require(point.get("id") == _point_id(str(chunk_id)), "qdrant_point_identity_changed")
                found[chunk_id] = payload
        return found

    def restore(self, canonical):
        from app.retrieval.vector_qdrant import _point_id
        # set-payload merges this single field; vectors/other payload fields stay intact.
        self.request("/payload?wait=true", {"points": [_point_id(canonical["kb_chunk_id"])],
                                           "payload": {"text": canonical["evidence_text"]}})


def load_copies(conn, doc):
    rows = conn.execute("""
        SELECT row_to_json(k) AS canonical, row_to_json(r) AS pg
        FROM kb_chunks k LEFT JOIN retrieval_chunks r ON r.chunk_id=k.kb_chunk_id
        WHERE k.doc_id=%s AND k.parse_run_id=%s AND k.projection_id=%s
        ORDER BY k.kb_chunk_id
        """, (doc["doc_id"], doc["active_parse_run_id"], doc["active_retrieval_projection_id"])).fetchall()
    _require(bool(rows), "canonical_chunks_missing")
    return rows


def inspect_document(conn, doc, vector):
    rows = load_copies(conn, doc)
    payloads = vector.read([r["canonical"] for r in rows])
    plans, blocked = [], Counter()
    for row in rows:
        canonical = row["canonical"]
        try:
            plan = inspect_chunk(canonical, row["pg"], payloads.get(canonical["kb_chunk_id"]))
            if plan["pg_updates"] or plan["qdrant_update"]:
                plans.append(plan)
        except RepairError as exc:
            blocked[str(exc)] += 1
    return plans, blocked


def apply_plans(conn, plans, vector):
    from app.services.document_ingest_contract import analyze_search_text

    for plan in plans:
        canonical, pg = plan["canonical"], plan["pg"]
        if plan["pg_updates"]:
            evidence, search = canonical["evidence_text"], canonical["search_text"]
            # Compare-and-set protects against a concurrent copy writer. Hashes and
            # identities are deliberately absent from SET, even when they are wrong.
            result = conn.execute("""
                UPDATE retrieval_chunks SET evidence_text=%s, search_text=%s, chunk_text=%s,
                    chunk_tsv=to_tsvector('simple', %s), updated_at=now()
                WHERE chunk_id=%s AND doc_id=%s AND run_id=%s AND projection_id=%s
                  AND projection_write_token=%s AND evidence_text_hash=%s AND search_text_hash=%s
                  AND text_hash=%s AND source_unit_id=%s
                  AND evidence_text IS NOT DISTINCT FROM %s AND search_text IS NOT DISTINCT FROM %s
                  AND chunk_text IS NOT DISTINCT FROM %s
                """, (evidence, search, evidence[:6000], analyze_search_text(search[:12000]),
                      canonical["kb_chunk_id"], canonical["doc_id"], canonical["parse_run_id"],
                      canonical["projection_id"], canonical["projection_write_token"],
                      canonical["evidence_text_hash"], canonical["search_text_hash"],
                      canonical["text_hash"], canonical["source_unit_id"], pg["evidence_text"],
                      pg["search_text"], pg["chunk_text"]))
            _require(result.rowcount == 1, "pg_copy_changed_during_repair")
        if plan["qdrant_update"]:
            vector.restore(canonical)


def process_document(conn, doc, vector, *, execute=False):
    # Hold the active pointers and file lifecycle stable throughout a repair.
    current = conn.execute(LIVE_DOCUMENTS + " AND d.doc_id=%s" +
                           (" FOR SHARE OF d, f" if execute else ""), (doc["doc_id"],)).fetchone()
    _require(current == doc, "active_document_changed")
    plans, blocked = inspect_document(conn, doc, vector)
    result = dict(doc_id=doc["doc_id"], affected_chunks=len(plans),
                  pg_chunks=sum(bool(p["pg_updates"]) for p in plans),
                  qdrant_chunks=sum(p["qdrant_update"] for p in plans),
                  blocked_chunks=sum(blocked.values()), reasons=dict(blocked), status="scan")
    if execute and not blocked and plans:
        apply_plans(conn, plans, vector)
        remaining, invalid = inspect_document(conn, doc, vector)
        _require(not remaining and not invalid, "repair_recheck_failed")
        result["status"] = "repaired"
    elif blocked:
        result["status"] = "blocked"  # No write to any chunk in this document.
    return result


def run(conn, vector, *, execute=False):
    counts = Counter({key: 0 for key in (
        "scanned_documents", "affected_documents", "affected_chunks", "pg_chunks", "qdrant_chunks",
        "blocked_chunks", "failed_documents", "repaired_documents")})
    # Discovery and every scan transaction are explicitly read-only.
    conn.execute("BEGIN READ ONLY")
    docs = conn.execute(LIVE_DOCUMENTS + " ORDER BY d.doc_id").fetchall()
    conn.rollback()
    for doc in docs:
        try:
            conn.execute("BEGIN" if execute else "BEGIN READ ONLY")
            conn.execute("SET LOCAL lock_timeout='3s'")
            item = process_document(conn, doc, vector, execute=execute)
            if execute and item["status"] == "repaired":
                conn.commit()
            else:
                conn.rollback()
        except Exception as exc:
            conn.rollback()
            # Never print raw DB/network exceptions: they may include credentials/text.
            item = dict(doc_id=doc["doc_id"], status="error",
                        reason=str(exc) if isinstance(exc, RepairError) else type(exc).__name__)
        counts["scanned_documents"] += 1
        if item.get("affected_chunks"):
            counts["affected_documents"] += 1
        for key in ("affected_chunks", "pg_chunks", "qdrant_chunks", "blocked_chunks"):
            counts[key] += item.get(key, 0)
        if item["status"] in {"error", "blocked"}:
            counts["failed_documents"] += 1
        if item["status"] == "repaired":
            counts["repaired_documents"] += 1
        if item.get("affected_chunks") or item["status"] in {"error", "blocked"}:
            print(json.dumps(item, ensure_ascii=False), flush=True)
    summary = dict(summary=True, mode="execute" if execute else "scan", **counts)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 1 if counts["failed_documents"] else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--scan", action="store_true")
    modes.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    try:
        import psycopg
        from psycopg.rows import dict_row
        from app.core.config import get_settings
        settings = get_settings()
        vector = QdrantCopy(settings)
        with psycopg.connect(settings.pg_dsn, row_factory=dict_row) as conn:
            return run(conn, vector, execute=args.execute)
    except Exception as exc:
        print(json.dumps(dict(status="error", reason=str(exc) if isinstance(exc, RepairError)
                              else type(exc).__name__)), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
