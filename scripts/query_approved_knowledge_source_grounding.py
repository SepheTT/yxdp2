#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import get_conn  # noqa: E402
from app.services.knowledge_item_service import build_approved_source_grounding_candidates  # noqa: E402


def _resolve(path_text: str) -> Path:
    path = Path(path_text)
    return path if path.is_absolute() else ROOT / path


def _hash_text(text: Any) -> str:
    return "sha256:" + hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _redact_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    refs = []
    for ref in candidate.get("source_refs") or []:
        if not isinstance(ref, dict):
            continue
        refs.append(
            {
                "doc_id": ref.get("doc_id"),
                "doc_title": ref.get("doc_title"),
                "source_chunk_id": ref.get("source_chunk_id"),
                "page_no": ref.get("page_no"),
                "section_hash": _hash_text(ref.get("section")),
                "quote_hash": ref.get("quote_hash"),
            }
        )
    return {
        "item_id": candidate.get("item_id"),
        "collection_id": candidate.get("collection_id"),
        "item_type": candidate.get("item_type"),
        "claim_hash": _hash_text(candidate.get("claim_text")),
        "source_refs": refs,
        "can_emit_hard_finding": False,
        "consumer_surface": "source_grounding",
        "review_status": candidate.get("review_status"),
        "max_execution_class": candidate.get("max_execution_class"),
        "score": candidate.get("score"),
    }


def build_report(collection_id: str, query: str, limit: int) -> dict[str, Any]:
    with get_conn() as conn:
        candidates = build_approved_source_grounding_candidates(
            conn,
            collection_id,
            query=query,
            limit=limit,
        )
        conn.rollback()
    redacted = [_redact_candidate(candidate) for candidate in candidates]
    return {
        "collection_id": collection_id,
        "query": query,
        "limit": limit,
        "item_count": len(redacted),
        "results": redacted,
        "hard_findings_emitted": 0,
        "rule_assets_written": 0,
        "rule_collections_written": 0,
        "writes_db": False,
        "redacted": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Query approved support-only knowledge source-grounding candidates")
    parser.add_argument("--collection-id", required=True)
    parser.add_argument("--query", default="")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--out-json")
    args = parser.parse_args()

    report = build_report(args.collection_id, args.query, args.limit)
    if args.out_json:
        out_path = _resolve(args.out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
