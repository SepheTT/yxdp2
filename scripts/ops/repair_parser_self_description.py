#!/usr/bin/env python3
"""Rebuild the retrieval projection of documents whose index still holds parser self-descriptions.

MinerU sometimes answers a text-free region (QR code, ruler line) with a sentence about the image
("The image provided is a QR code ...") or a placeholder ("[QR Code]"). New projections exclude them
(document_parser_self_description.py); documents indexed earlier keep them until their projection is
rebuilt. This script does that from the stored IR (projection_repair pinned to the active parse run):
no re-parse, no MinerU call, every chunk of the document is embedded again.

    python scripts/ops/repair_parser_self_description.py --scan [--doc-ids FILE]
    python scripts/ops/repair_parser_self_description.py --execute --manifest FILE [--doc-ids FILE]
    python scripts/ops/repair_parser_self_description.py --rollback --manifest FILE

Precheck (all modes, before any request is created): a projection_repair re-runs the OCR quality
check on the stored IR and excludes every page it flags. A document is skipped, with doc_id,
parse_run_id, pages and reason, when that check would exclude a page the active projection does not
exclude yet, when its IR cannot be loaded, or when its active parse run/projection is not what the
run expects. Such documents need separate handling; this script never changes their pages.

--scan only reads: one JSON line per candidate (parse_run_id, projection_id, self-description count,
total chunks, precheck result) and a summary. --doc-ids limits --scan/--execute to a list: bare
doc_ids or the --scan JSONL; an empty list, an id that is not a candidate, or one id listed with two
different versions is an error. parse_run_id/projection_id given in the list are the versions the
run expects: a document whose active version changed since is skipped (parse_run_changed /
projection_changed). A listed document that no longer holds any self-description is reported
(not_matched) and makes the run exit non-zero; a full scan just passes over such documents.

--execute appends one JSON line per document to --manifest (doc_id, original parse_run_id and
projection_id, original chunk total and (page, text) digest, new projection_id, checks) and checks:
no self-description left, all other chunks unchanged apart from boundary whitespace, every active
chunk has a Qdrant point. The first failed check stops the run; the manifest keeps what is needed to
roll back what was changed.

--rollback (after redeploying the previous backend) reads the manifest, handles only documents that
were changed, requires their active parse run and projection to be exactly the ones the repair left,
runs the same precheck, repairs once more and requires the original chunk total and (page, text)
digest back. Any mismatch is reported as a failure.

In a deployed backend container, copy this file in and run, e.g.
    docker exec -w /app -e PYTHONPATH=/app <backend-container> python /tmp/repair_parser_self_description.py --scan
"""
from __future__ import annotations

import argparse
import hashlib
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
SELECT DISTINCT c.doc_id
  FROM retrieval_chunks c JOIN kb_documents d ON d.doc_id = c.doc_id
  JOIN files f ON f.file_id = d.source_file_id
 WHERE c.source_scope = 'kb' AND c.lifecycle_status = 'active' AND c.is_searchable
   AND coalesce(f.lifecycle_status, 'active') = 'active'
   AND coalesce(c.evidence_text, c.chunk_text) !~ '[一-龥]'
   AND length(coalesce(c.evidence_text, c.chunk_text)) <= 1000
 ORDER BY c.doc_id
"""


class RunError(Exception):
    """A condition that makes the whole run unsafe to continue."""


def _matcher():
    try:
        from app.services.document_parser_self_description import is_parser_self_description
    except ImportError:  # previous backend, during --rollback
        return None
    return is_parser_self_description


def digest(pairs) -> str:
    """Order-independent digest of a (page, text) multiset."""
    items = sorted(json.dumps([page, text], ensure_ascii=False) for page, text in pairs)
    return "sha256:" + hashlib.sha256("\n".join(items).encode("utf-8")).hexdigest()


def snapshot(conn, doc_id: str) -> dict:
    match = _matcher() or (lambda _text: False)
    rows = conn.execute(ACTIVE_CHUNKS, (doc_id,)).fetchall()
    pairs = [(r["page_no"], r["text"]) for r in rows]
    # Older index writes stripped boundary whitespace; canonical evidence now
    # preserves the exact IR slice. Keep the raw pairs for the rollback digest.
    return {"chunk_ids": [str(r["chunk_id"]) for r in rows], "total": len(rows),
            "digest": digest(pairs), "self_descriptions": sum(1 for _, t in pairs if match(t)),
            "others": Counter((page, text.strip()) for page, text in pairs if not match(text))}


def new_excluded_pages(document_ir: dict, *, is_pdf: bool, active_pages) -> list[int]:
    """Pages the repair's OCR quality check would newly exclude (same call as canonical ingest)."""
    from app.services.document_ocr_quality import check_document_ir, unreliable_pages

    quality = check_document_ir(document_ir, is_pdf=True) if is_pdf else None
    return sorted(set(unreliable_pages(quality)) - set(active_pages or []))


def precheck(conn, doc_id: str, *, expect_parse_run_id: str | None = None,
             expect_projection_id: str | None = None) -> dict:
    """Read-only gate run before any request is created. ok=False means skip this document."""
    from app.services.canonical_ingest_service import _load_document, _source_path
    from app.services.document_ir_repository_service import load_document_ir
    from app.services.document_ocr_quality import EXCLUDED_PAGES

    base = {"doc_id": doc_id}
    try:
        document = _load_document(conn, doc_id)
    except Exception as exc:
        return dict(base, ok=False, reason=f"document_unreadable:{type(exc).__name__}")
    parse_run_id = str(document.get("active_parse_run_id") or "")
    projection_id = str(document.get("active_retrieval_projection_id") or "")
    base.update(parse_run_id=parse_run_id, projection_id=projection_id)
    if not parse_run_id or not projection_id:
        return dict(base, ok=False, reason="no_active_projection")
    if expect_parse_run_id is not None and parse_run_id != expect_parse_run_id:
        return dict(base, ok=False, reason="parse_run_changed", expected_parse_run_id=expect_parse_run_id)
    if expect_projection_id is not None and projection_id != expect_projection_id:
        return dict(base, ok=False, reason="projection_changed", expected_projection_id=expect_projection_id)
    row = conn.execute(
        "SELECT stats_json FROM document_retrieval_projections WHERE projection_id = %s AND status = 'active'",
        (projection_id,)).fetchone()
    if not row:
        return dict(base, ok=False, reason="active_projection_missing")
    stats = json.loads(row["stats_json"] or "{}") if isinstance(row["stats_json"], str) else (row["stats_json"] or {})
    active_pages = list(stats.get(EXCLUDED_PAGES) or [])
    try:
        is_pdf = _source_path(document).suffix.lower() == ".pdf"
        document_ir = load_document_ir(conn, parse_run_id)["document_ir"]
        pages = new_excluded_pages(document_ir, is_pdf=is_pdf, active_pages=active_pages)
    except Exception as exc:
        return dict(base, ok=False, reason=f"ir_unreadable:{type(exc).__name__}")
    if pages:
        return dict(base, ok=False, reason="ocr_quality_would_exclude_new_pages", pages=pages,
                    active_excluded_pages=active_pages)
    return dict(base, ok=True)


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


def run_repair(conn, doc_id: str, parse_run_id: str) -> dict:
    from app.services.canonical_ingest_service import run_canonical_ingest
    from app.services.document_ingest_request_service import create_ingest_request
    from app.services.text_supplement_contract import SupplementError

    try:
        request = create_ingest_request(conn, doc_id=doc_id, operation_kind="projection_repair",
                                        target_parse_run_id=parse_run_id,
                                        created_by="ops-repair-parser-self-description")
    except SupplementError as exc:
        conn.rollback()
        return {"status": "skipped", "reason": exc.code}
    conn.commit()
    try:
        result = run_canonical_ingest(conn, request_id=request["request_id"])
    except Exception as exc:
        conn.rollback()
        return {"status": "error", "request_id": request["request_id"],
                "error": f"{type(exc).__name__}: {exc}"[:300]}
    return {"status": result.get("status"), "request_id": request["request_id"],
            "new_projection_id": result.get("projection_id")}


def _current_projection(conn, doc_id: str) -> str:
    row = conn.execute("SELECT active_retrieval_projection_id FROM kb_documents WHERE doc_id = %s",
                       (doc_id,)).fetchone()
    return str((row or {}).get("active_retrieval_projection_id") or "")


def execute_one(conn, gate: dict, manifest) -> dict:
    doc_id, parse_run_id = gate["doc_id"], gate["parse_run_id"]
    before = snapshot(conn, doc_id)
    entry = {"event": "repair", "doc_id": doc_id, "parse_run_id": parse_run_id,
             "before_projection_id": gate["projection_id"], "before_total": before["total"],
             "before_digest": before["digest"], "before_self_descriptions": before["self_descriptions"]}
    outcome = run_repair(conn, doc_id, parse_run_id)
    after = snapshot(conn, doc_id)
    entry.update(outcome, after_projection_id=_current_projection(conn, doc_id),
                 after_total=after["total"], after_self_descriptions=after["self_descriptions"])
    entry["changed"] = entry["after_projection_id"] != entry["before_projection_id"]
    if outcome.get("status") == "skipped" and not entry["changed"]:
        # Refused before any write (e.g. an active text supplement): nothing to check or roll back.
        entry.update(ok=True, checks={})
        manifest.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        manifest.flush()
        return entry
    checks = {"repaired": outcome.get("status") == "success",
              "self_descriptions_gone": after["self_descriptions"] == 0,
              "other_chunks_unchanged": after["others"] == before["others"]}
    missing = missing_vectors(after["chunk_ids"]) if entry["changed"] else None
    if missing is not None:
        checks["vectors_present"] = missing == 0
        entry["missing_vectors"] = missing
    entry.update(checks=checks, ok=all(checks.values()))
    manifest.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    manifest.flush()
    return entry


def rollback_one(conn, entry: dict) -> dict:
    doc_id = entry["doc_id"]
    gate = precheck(conn, doc_id, expect_parse_run_id=entry["parse_run_id"],
                    expect_projection_id=entry["after_projection_id"])
    if not gate["ok"]:
        return dict(gate, event="rollback", checks={"precheck": False})
    outcome = run_repair(conn, doc_id, entry["parse_run_id"])
    after = snapshot(conn, doc_id)
    checks = {"repaired": outcome.get("status") == "success",
              "parse_run_unchanged": str(conn.execute(
                  "SELECT active_parse_run_id FROM kb_documents WHERE doc_id = %s",
                  (doc_id,)).fetchone()["active_parse_run_id"]) == entry["parse_run_id"],
              "original_total_back": after["total"] == entry["before_total"],
              "original_text_back": after["digest"] == entry["before_digest"]}
    missing = missing_vectors(after["chunk_ids"])
    if missing is not None:
        checks["vectors_present"] = missing == 0
    return {"event": "rollback", "doc_id": doc_id, "parse_run_id": entry["parse_run_id"], **outcome,
            "after_total": after["total"], "checks": checks, "ok": all(checks.values())}


VERSION_FIELDS = ("parse_run_id", "projection_id")


def read_doc_ids(path: Path) -> dict[str, dict]:
    """doc_id -> versions the list expects (parse_run_id/projection_id from --scan JSONL; none for bare ids)."""
    wanted: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("{"):
            record = json.loads(line)
            if "doc_id" not in record:  # scan summary line
                continue
            doc_id = str(record["doc_id"])
            versions = {k: str(record[k]) for k in VERSION_FIELDS if record.get(k) not in (None, "")}
        else:
            doc_id, versions = line, {}
        known = wanted.setdefault(doc_id, {})
        for key, value in versions.items():
            if known.get(key, value) != value:
                raise RunError(f"doc_id_version_conflict:{doc_id}:{key}:{known[key]}!={value}")
            known[key] = value
    if not wanted:
        raise RunError(f"empty_doc_id_list:{path}")
    return dict(sorted(wanted.items()))


def read_manifest(path: Path) -> list[dict]:
    if not path.is_file():
        raise RunError(f"manifest_missing:{path}")
    entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    changed = [e for e in entries if e.get("event") == "repair" and e.get("changed")]
    if not changed:
        raise RunError("manifest_has_no_changed_document")
    seen = Counter(e["doc_id"] for e in changed)
    if any(n > 1 for n in seen.values()):
        raise RunError("manifest_has_duplicate_document")
    for e in changed:
        for field in ("parse_run_id", "after_projection_id", "before_total", "before_digest"):
            if e.get(field) in (None, ""):
                raise RunError(f"manifest_entry_incomplete:{e.get('doc_id')}:{field}")
    return changed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--scan", action="store_true")
    mode.add_argument("--execute", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    parser.add_argument("--doc-ids", type=Path, help="doc_id per line, or --scan JSONL output")
    parser.add_argument("--manifest", type=Path, help="execution manifest (JSONL): written by --execute, read by --rollback")
    args = parser.parse_args(argv)
    if (args.execute or args.rollback) and not args.manifest:
        parser.error("--execute and --rollback need --manifest")
    if args.rollback and args.doc_ids:
        parser.error("--rollback takes its documents from --manifest")

    from app.core.config import get_settings
    from app.core.database import get_conn
    from app.services.document_ingest_contract import MODE_ACTIVE, unified_ingest_mode

    get_settings()
    counts, failed = Counter(), False
    try:
        if not args.scan and unified_ingest_mode() != MODE_ACTIVE:
            raise RunError("ingest_mode_not_active")
        with get_conn() as conn:
            if args.rollback:
                for entry in read_manifest(args.manifest):
                    outcome = rollback_one(conn, entry)
                    counts["ok" if outcome.get("ok") else "failed"] += 1
                    print(json.dumps(outcome, ensure_ascii=False, default=str), flush=True)
                    if not outcome.get("ok"):
                        failed = True
                        raise RunError(f"rollback_failed:{entry['doc_id']}")
                return 0
            candidates = [r["doc_id"] for r in conn.execute(CANDIDATES).fetchall()]
            expected: dict[str, dict] = {}
            if args.doc_ids:
                expected = read_doc_ids(args.doc_ids)
                unmatched = sorted(set(expected) - set(candidates))
                if unmatched:
                    raise RunError(f"doc_ids_not_candidates:{len(unmatched)}:{','.join(unmatched[:10])}")
                candidates = list(expected)
            manifest = open(args.manifest, "a", encoding="utf-8") if args.execute else None
            try:
                for doc_id in candidates:
                    state = snapshot(conn, doc_id)
                    if not state["self_descriptions"]:
                        if args.doc_ids:
                            # A listed document must still hold what the list was made for.
                            failed = True
                            counts["not_matched:no_self_description"] += 1
                            print(json.dumps({"doc_id": doc_id, "event": "not_matched",
                                              "reason": "no_self_description", "total": state["total"]},
                                             ensure_ascii=False), flush=True)
                        continue
                    versions = expected.get(doc_id, {})
                    gate = precheck(conn, doc_id, expect_parse_run_id=versions.get("parse_run_id"),
                                    expect_projection_id=versions.get("projection_id"))
                    if not gate["ok"]:
                        counts["skipped:" + gate["reason"].split(":")[0]] += 1
                        print(json.dumps(dict(gate, event="skipped",
                                              self_descriptions=state["self_descriptions"]),
                                         ensure_ascii=False), flush=True)
                        continue
                    if args.scan:
                        counts["to_repair"] += 1
                        counts["self_descriptions"] += state["self_descriptions"]
                        print(json.dumps({"doc_id": doc_id, "parse_run_id": gate["parse_run_id"],
                                          "projection_id": gate["projection_id"],
                                          "self_descriptions": state["self_descriptions"],
                                          "total": state["total"], "precheck": "ok"},
                                         ensure_ascii=False), flush=True)
                        continue
                    entry = execute_one(conn, gate, manifest)
                    counts["skipped:" + str(entry.get("reason")) if entry.get("status") == "skipped"
                           else "ok" if entry["ok"] else "failed"] += 1
                    print(json.dumps(entry, ensure_ascii=False, default=str), flush=True)
                    if not entry["ok"]:
                        failed = True
                        raise RunError(f"check_failed:{doc_id}; stopped, roll back with --manifest")
            finally:
                if manifest:
                    manifest.close()
    except RunError as exc:
        failed = True
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), flush=True)
    finally:
        print(json.dumps({"summary": dict(counts), "failed": failed,
                          "mode": "scan" if args.scan else "rollback" if args.rollback else "execute"},
                         ensure_ascii=False), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
