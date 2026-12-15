#!/usr/bin/env python3
"""Rebuild the retrieval projection of documents whose index still holds parser self-descriptions.

MinerU sometimes answers a text-free region (QR code, ruler line) with a sentence about the image
("The image provided is a QR code ...") or a placeholder ("[QR Code]"). New projections exclude them
(document_parser_self_description.py); documents indexed earlier keep them until their projection is
rebuilt. This script does that from the stored IR (projection_repair pinned to the active parse run):
no re-parse, no MinerU call, every chunk of the document is embedded again.

    python scripts/ops/repair_parser_self_description.py --scan [--doc-ids FILE]
    python scripts/ops/repair_parser_self_description.py --execute [--doc-ids FILE]
    python scripts/ops/repair_parser_self_description.py --rollback --doc-ids FILE

--scan only reads: one JSON line per document whose active searchable chunks contain a
self-description (count, total chunks), plus a summary. --doc-ids limits both modes to a frozen list
(one doc_id per line). --execute runs one projection_repair per document and checks afterwards:
  - no active searchable chunk of the document is a self-description;
  - active chunks other than self-descriptions: same count and same (page, text) multiset as before;
  - every active chunk has a Qdrant point (when Qdrant is configured).
A second --scan should report nothing.

Rollback: deploy the previous backend (without the rule), copy this file in and run --rollback with
the same --doc-ids list (save the --scan output first). Each listed document gets one projection_repair,
which under the old rules rebuilds the old projection from the same IR; checked: repair succeeded,
chunk count grew back by the reported self-description count is shown, every active chunk has a
Qdrant point.

In a deployed backend container, copy this file in and run, e.g.
    docker exec -w /app -e PYTHONPATH=/app <backend-container> python /tmp/repair_parser_self_description.py --scan
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

_HERE = Path(__file__).resolve()
BACKEND_ROOT = _HERE.parents[2] / "backend" if len(_HERE.parents) > 2 else None
if BACKEND_ROOT is not None and BACKEND_ROOT.is_dir() and str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

ACTIVE_CHUNKS = """
SELECT c.chunk_id, c.page_no, coalesce(c.evidence_text, c.chunk_text) AS text
  FROM retrieval_chunks c
 WHERE c.doc_id = %s AND c.source_scope = 'kb' AND c.lifecycle_status = 'active' AND c.is_searchable
"""
CANDIDATES = """
SELECT DISTINCT c.doc_id, d.active_parse_run_id
  FROM retrieval_chunks c JOIN kb_documents d ON d.doc_id = c.doc_id
  JOIN files f ON f.file_id = d.source_file_id
 WHERE c.source_scope = 'kb' AND c.lifecycle_status = 'active' AND c.is_searchable
   AND coalesce(f.lifecycle_status, 'active') = 'active'
   AND coalesce(c.evidence_text, c.chunk_text) !~ '[一-龥]'
   AND length(coalesce(c.evidence_text, c.chunk_text)) <= 1000
 ORDER BY c.doc_id
"""


def _matcher():
    try:
        from app.services.document_parser_self_description import is_parser_self_description
    except ImportError:  # previous backend, during --rollback
        return None
    return is_parser_self_description


def snapshot(conn, doc_id: str) -> dict:
    is_parser_self_description = _matcher() or (lambda _text: False)
    rows = conn.execute(ACTIVE_CHUNKS, (doc_id,)).fetchall()
    targets = [r for r in rows if is_parser_self_description(r["text"])]
    others = Counter((r["page_no"], r["text"]) for r in rows if not is_parser_self_description(r["text"]))
    return {"chunk_ids": [str(r["chunk_id"]) for r in rows], "total": len(rows),
            "self_descriptions": len(targets), "others": others}


def missing_vectors(chunk_ids: list[str]) -> int | None:
    from app.core.config import get_settings
    from app.retrieval.vector_qdrant import _point_id, _qdrant_request

    settings = get_settings()
    if settings.vector_backend != "qdrant" or not settings.qdrant_url:
        return None
    url = f"{settings.qdrant_url.rstrip('/')}/collections/{settings.qdrant_collection}/points"
    found = 0
    for start in range(0, len(chunk_ids), 256):
        window = chunk_ids[start:start + 256]
        code, data = _qdrant_request("POST", url, {"ids": [_point_id(c) for c in window],
                                                   "with_vector": False, "with_payload": False})
        if code >= 300:
            raise RuntimeError(f"Qdrant read failed: status={code}")
        found += len(data.get("result") or [])
    return len(chunk_ids) - found


def repair(conn, doc_id: str, parse_run_id: str, *, rollback: bool = False) -> dict:
    from app.services.canonical_ingest_service import run_canonical_ingest
    from app.services.document_ingest_request_service import create_ingest_request
    from app.services.text_supplement_contract import SupplementError

    before = snapshot(conn, doc_id)
    item = {"doc_id": doc_id, "parse_run_id": parse_run_id, "before_total": before["total"],
            "before_self_descriptions": before["self_descriptions"]}
    try:
        request = create_ingest_request(conn, doc_id=doc_id, operation_kind="projection_repair",
                                        target_parse_run_id=parse_run_id,
                                        created_by="ops-repair-parser-self-description")
    except SupplementError as exc:
        conn.rollback()
        return dict(item, status="skipped", reason=exc.code)
    conn.commit()
    try:
        result = run_canonical_ingest(conn, request_id=request["request_id"])
    except Exception as exc:
        conn.rollback()
        return dict(item, status="error", request_id=request["request_id"],
                    error=f"{type(exc).__name__}: {exc}"[:300])
    after = snapshot(conn, doc_id)
    checks = {"repaired": result.get("status") == "success"}
    if not rollback:
        checks["self_descriptions_gone"] = after["self_descriptions"] == 0
        checks["other_chunks_unchanged"] = after["others"] == before["others"]
    missing = missing_vectors(after["chunk_ids"])
    if missing is not None:
        checks["vectors_present"] = missing == 0
    return dict(item, status=result.get("status"), request_id=request["request_id"],
                projection_id=result.get("projection_id"), after_total=after["total"],
                after_self_descriptions=after["self_descriptions"],
                **({"missing_vectors": missing} if missing else {}),
                checks=checks, ok=all(checks.values()))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--scan", action="store_true")
    mode.add_argument("--execute", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    parser.add_argument("--doc-ids", type=Path, help="file with one doc_id per line (frozen list)")
    args = parser.parse_args(argv)

    from app.core.config import get_settings
    from app.core.database import get_conn
    from app.services.document_ingest_contract import MODE_ACTIVE, unified_ingest_mode

    get_settings()
    if args.rollback and not args.doc_ids:
        parser.error("--rollback needs --doc-ids")
    if not args.scan and unified_ingest_mode() != MODE_ACTIVE:
        print(json.dumps({"status": "stopped", "reason": "ingest_mode_not_active"}, ensure_ascii=False))
        return 2
    wanted = None
    if args.doc_ids:
        wanted = {line.strip() for line in args.doc_ids.read_text().splitlines() if line.strip()}
    counts, failed = Counter(), False
    with get_conn() as conn:
        candidates = [(r["doc_id"], r["active_parse_run_id"]) for r in conn.execute(CANDIDATES).fetchall()
                      if wanted is None or r["doc_id"] in wanted]
        if args.rollback:
            candidates = [(r["doc_id"], r["active_parse_run_id"]) for r in conn.execute(
                "SELECT doc_id, active_parse_run_id FROM kb_documents WHERE doc_id = ANY(%s) ORDER BY doc_id",
                (sorted(wanted),)).fetchall()]
        for doc_id, parse_run_id in candidates:
            if args.rollback:
                outcome = repair(conn, doc_id, parse_run_id, rollback=True)
                counts["ok" if outcome.get("ok") else outcome.get("status") or "failed"] += 1
                failed = failed or not outcome.get("ok")
                print(json.dumps(outcome, ensure_ascii=False, default=str), flush=True)
                continue
            state = snapshot(conn, doc_id)
            if not state["self_descriptions"]:
                continue
            if args.scan:
                counts["to_repair"] += 1
                counts["self_descriptions"] += state["self_descriptions"]
                print(json.dumps({"doc_id": doc_id, "parse_run_id": parse_run_id,
                                  "self_descriptions": state["self_descriptions"], "total": state["total"]},
                                 ensure_ascii=False), flush=True)
                continue
            outcome = repair(conn, doc_id, parse_run_id)
            counts["ok" if outcome.get("ok") else outcome.get("status") or "failed"] += 1
            failed = failed or not outcome.get("ok")
            print(json.dumps(outcome, ensure_ascii=False, default=str), flush=True)
    print(json.dumps({"summary": dict(counts), "mode": "scan" if args.scan else "rollback" if args.rollback else "execute"}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
