#!/usr/bin/env python3
"""Find KB documents left behind by an ingest-rule upgrade and bring them up to the current rules.

Rule upgrades only reach new uploads; documents ingested earlier keep the old result until they are
redone. Run this after deploying a change to structure rules, table continuation or MinerU page/table
admission:

    python scripts/ops/refresh_stale_documents.py --scan
    python scripts/ops/refresh_stale_documents.py --execute

--scan only reads. Each live document gets at most one action:
  replay      the active parse was made under older parser rules (or dropped whole pages under the
              legacy table_page_safety check) and its saved MinerU result can be re-parsed under the
              current rules (ensure request; no OCR call)
  reparse     a web page indexed before readable-text extraction (raw tags and site menus in
              the index); reparse request, parsed on this server, no OCR call
  projection  the active projection was built with an older structure ruleset, current rules find
              continuation tables it lacks, or some of its vectors are hash placeholders written when
              the embedding service failed during ingest (projection_repair request from stored IR;
              no OCR call; the redo embeds every chunk again)
  needs_ocr   a re-parse is due but the saved result cannot be replayed; reported only, never
              executed, because redoing it would send the file to MinerU again
--execute runs replay, reparse and projection actions; previous versions are kept and superseded. Output is one
JSON line per affected document plus a summary line. A second --scan should then report nothing to do.

In a deployed backend container (no repo checkout), copy this file in and run, e.g.
    docker exec -w /app -e PYTHONPATH=/app <backend-container> python /tmp/refresh_stale_documents.py --scan
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

# Inside a repo checkout, import the checkout's backend; inside a deployed backend container there is
# no repo layout, so copy the script anywhere and run it with PYTHONPATH pointing at the app (e.g. /app).
_HERE = Path(__file__).resolve()
BACKEND_ROOT = _HERE.parents[2] / "backend" if len(_HERE.parents) > 2 else None
if BACKEND_ROOT is not None and BACKEND_ROOT.is_dir() and str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

LIVE_DOCUMENTS = """
SELECT d.doc_id, d.active_parse_run_id, f.original_name, f.file_sha256,
       p.source_file_sha256 AS run_file_sha256, p.structure_repair_id, p.parse_strategy AS run_strategy,
       p.parse_fact_identity_hash, p.parse_policy_snapshot_json,
       (SELECT a.ruleset_version FROM retrieval_chunks x JOIN document_structure_annotations a
          ON a.annotation_id = x.structure_annotation_id
        WHERE x.doc_id = d.doc_id AND x.lifecycle_status = 'active' LIMIT 1) AS ruleset_version,
       (SELECT count(DISTINCT y.source_ref_json->>'table_id') FROM retrieval_chunks y
        WHERE y.doc_id = d.doc_id AND y.lifecycle_status = 'active'
          AND y.source_ref_json->>'serialized_evidence_kind' LIKE 'table_row/continuation-%%') AS continuation_tables,
       (SELECT count(*) FROM retrieval_chunks z WHERE z.doc_id = d.doc_id AND z.lifecycle_status = 'active'
          AND z.chunk_text ~ '</?(span|a|div|li|ul|td|tr|script)[ >/]|onclick=') AS markup_chunks
FROM kb_documents d
JOIN files f ON f.file_id = d.source_file_id
JOIN document_parse_runs p ON p.parse_run_id = d.active_parse_run_id
-- Ingest redoes only active files (an archived one fails source_file_not_active).
WHERE coalesce(f.lifecycle_status, 'active') = 'active'
ORDER BY d.doc_id
"""


def _sha(value) -> str:
    return str(value or "").removeprefix("sha256:")


def placeholder_vectors(conn, doc_id) -> int:
    """Count the document's indexed chunks whose vector is the hash placeholder, not a real embedding.

    Ingest used to index the placeholder when the embedding service timed out. Without an embedding
    key every vector is a placeholder on purpose, so nothing is counted then.
    """
    from app.core.config import get_settings
    from app.llm.embedding import _hash_embed
    from app.retrieval.vector_qdrant import _point_id, _qdrant_request

    settings = get_settings()
    if (settings.vector_backend != "qdrant" or not settings.qdrant_url
            or not (settings.embedding_api_key or settings.llm_api_key)):
        return 0
    rows = conn.execute(
        "SELECT chunk_id, coalesce(search_text, chunk_text) AS text FROM retrieval_chunks"
        " WHERE doc_id = %s AND lifecycle_status = 'active' AND source_scope = 'kb'", (doc_id,)).fetchall()
    url = f"{settings.qdrant_url.rstrip('/')}/collections/{settings.qdrant_collection}/points"
    found = 0
    for start in range(0, len(rows), 256):
        window = rows[start:start + 256]
        code, data = _qdrant_request("POST", url, {"ids": [_point_id(str(r["chunk_id"])) for r in window],
                                                   "with_vector": True, "with_payload": False})
        if code >= 300:
            raise RuntimeError(f"Qdrant read failed: status={code}")
        vectors = {point["id"]: point.get("vector") for point in data.get("result") or []}
        for r in window:
            vector = vectors.get(_point_id(str(r["chunk_id"])))
            placeholder = _hash_embed(str(r["text"] or ""), dim=settings.embedding_dim)
            if vector and max(abs(x - y) for x, y in zip(vector, placeholder)) < 1e-4:
                found += 1
    return found


def classify(conn, row: dict) -> dict | None:
    """Return the action this document needs under the current rules, or None when it is current."""
    from app.services.document_ingest_contract import STRUCTURE_RULESET_VERSION, parse_fact_identity_hash
    from app.services.document_parse_orchestrator_service import EXTERNAL_PARSE_STRATEGIES
    from app.services.document_ir_repository_service import load_document_ir
    from app.services.document_retrieval_projection_service import resolve_table_continuations

    base = dict(doc_id=row["doc_id"], name=row["original_name"], parse_run_id=row["active_parse_run_id"])
    try:
        saved = load_document_ir(conn, row["active_parse_run_id"])
    except Exception as exc:
        return dict(base, action="unreadable", reasons=[type(exc).__name__])
    document_ir = saved["document_ir"]

    reparse = []
    dropped_pages = (saved.get("table_page_safety") or {}).get("excluded_page_numbers") or []
    if dropped_pages:
        reparse.append(f"dropped_pages:{len(dropped_pages)}")
    snapshot = row["parse_policy_snapshot_json"]
    snapshot = json.loads(snapshot) if isinstance(snapshot, str) else snapshot
    stale_parse = row["parse_fact_identity_hash"] != parse_fact_identity_hash(
        source_file_sha256=row["run_file_sha256"], effective_parse_strategy=row["run_strategy"],
        parse_policy_snapshot=snapshot or {})
    name = str(row["original_name"] or "").lower()
    if (name.endswith((".html", ".htm")) and not row["structure_repair_id"]
            and int(row["markup_chunks"] or 0) > 0):
        # A web page indexed before readable-text extraction (tags and site
        # menus in the index). Parsed on this server; no OCR call.
        return dict(base, action="reparse", reasons=[f"web_page_markup:{row['markup_chunks']}"])
    if stale_parse and row["run_strategy"] == "mineru_table_first":
        reparse.append("parser_rules:old")
    if reparse:
        # Same conditions canonical_ingest uses to reuse the saved MinerU result for an ensure request;
        # if any fails, ensure would call MinerU instead.
        replayable = (row["run_strategy"] == "mineru_table_first" and not row["structure_repair_id"]
                      and _sha(row["run_file_sha256"]) == _sha(row["file_sha256"]) and bool(saved.get("raw_ocr_payload")))
        return dict(base, action="replay" if replayable else "needs_ocr", reasons=reparse,
                    **({"dropped_pages": dropped_pages} if dropped_pages else {}))

    reasons = []
    if row["ruleset_version"] and row["ruleset_version"] != STRUCTURE_RULESET_VERSION:
        reasons.append("old_ruleset:" + row["ruleset_version"])
    if document_ir.get("tables"):
        found = sum(1 for t in resolve_table_continuations(document_ir)["tables"] if t.get("_continuation_source_table_id"))
        if found > int(row["continuation_tables"] or 0):
            reasons.append(f"continuations:{row['continuation_tables'] or 0}->{found}")
    placeholders = placeholder_vectors(conn, row["doc_id"])
    if placeholders:
        reasons.append(f"placeholder_vectors:{placeholders}")
    return dict(base, action="projection", reasons=reasons) if reasons else None


def run(conn, item: dict) -> dict:
    from app.services.canonical_ingest_service import run_canonical_ingest
    from app.services.document_ingest_request_service import create_ingest_request

    from app.services.text_supplement_contract import SupplementError

    try:
        if item["action"] in ("replay", "reparse"):
            # A stale web page keeps its parse identity, so only an explicit reparse redoes it.
            request = create_ingest_request(conn, doc_id=item["doc_id"],
                                            operation_kind="ensure" if item["action"] == "replay" else "reparse",
                                            created_by="ops-refresh-stale-documents")
        else:
            request = create_ingest_request(conn, doc_id=item["doc_id"], operation_kind="projection_repair",
                                            target_parse_run_id=item["parse_run_id"], created_by="ops-refresh-stale-documents")
    except SupplementError as exc:
        conn.rollback()
        return dict(item, status="skipped", reason=exc.code, message="含有效正文补录，请由所有者确认后重新解析。")
    conn.commit()
    try:
        result = run_canonical_ingest(conn, request_id=request["request_id"])
    except Exception as exc:
        conn.rollback()
        return dict(item, status="error", request_id=request["request_id"], error=f"{type(exc).__name__}: {exc}"[:300])
    return dict(item, status=result.get("status"), request_id=request["request_id"],
                new_parse_run_id=result.get("parse_run_id"), projection_id=result.get("projection_id"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--scan", action="store_true")
    mode.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)

    from psycopg.rows import dict_row
    from app.core.config import get_settings
    from app.core.database import get_conn
    from app.services.document_ingest_contract import MODE_ACTIVE, unified_ingest_mode

    get_settings()  # load the process configuration before reading the ingest mode
    if args.execute and unified_ingest_mode() != MODE_ACTIVE:
        print(json.dumps(dict(status="stopped", reason="ingest_mode_not_active"), ensure_ascii=False))
        return 2
    counts, failed = Counter(), False
    with get_conn() as conn:
        conn.row_factory = dict_row
        rows = conn.execute(LIVE_DOCUMENTS).fetchall()
        for row in rows:
            item = classify(conn, row)
            if item is None:
                continue
            counts[item["action"]] += 1
            if args.execute and item["action"] in ("replay", "reparse", "projection"):
                item = run(conn, item)
                failed = failed or item["status"] not in {"success", "skipped"}
                counts["status:" + str(item["status"])] += 1
            print(json.dumps(item, ensure_ascii=False), flush=True)
    print(json.dumps(dict(summary=True, live_documents=len(rows), **counts), ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
