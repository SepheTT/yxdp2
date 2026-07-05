#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from app.core.database import get_conn
from app.services.knowledge_asset_preflight import validate_asset_draft_payload
from app.services.rule_asset_service import import_candidate
from app.skills_runtime.prescription_review_engine.facts import load_builtin_clinical_dictionaries


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def _load_chunks(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    payload = _load_json(path)
    if isinstance(payload, dict):
        return {str(key): str(value or "") for key, value in payload.items()}
    if isinstance(payload, list):
        result: dict[str, str] = {}
        for item in payload:
            if not isinstance(item, dict):
                continue
            chunk_id = str(item.get("chunk_id") or item.get("source_chunk_id") or "").strip()
            if chunk_id:
                result[chunk_id] = str(item.get("text") or item.get("content") or "")
        return result
    return {}


def cmd_draft(args: argparse.Namespace) -> int:
    payload = {
        "rules": [],
        "dictionaries": load_builtin_clinical_dictionaries(),
    }
    _write_json(Path(args.output), payload)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    draft = _load_json(Path(args.draft))
    report = validate_asset_draft_payload(draft, chunk_lookup=_load_chunks(Path(args.chunks) if args.chunks else None))
    _write_json(Path(args.output), report)
    return 0 if report.get("status") == "accepted" else 2


def cmd_import(args: argparse.Namespace) -> int:
    draft = _load_json(Path(args.draft))
    report = validate_asset_draft_payload(draft, chunk_lookup=_load_chunks(Path(args.chunks) if args.chunks else None))
    if report.get("status") != "accepted":
        _write_json(Path(args.report), report)
        return 2
    with get_conn() as conn:
        result = import_candidate(
            conn,
            args.collection_id,
            rules=draft.get("rules") or [],
            dictionaries=draft.get("dictionaries") or {},
            source_traces={},
        )
        conn.commit()
    _write_json(Path(args.report), {"preflight": report, "import": result})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Draft, validate, and import PPI knowledge asset candidates.")
    sub = parser.add_subparsers(dest="command", required=True)

    draft = sub.add_parser("draft")
    draft.add_argument("--output", required=True)
    draft.set_defaults(func=cmd_draft)

    validate = sub.add_parser("validate")
    validate.add_argument("--draft", required=True)
    validate.add_argument("--chunks")
    validate.add_argument("--output", required=True)
    validate.set_defaults(func=cmd_validate)

    import_cmd = sub.add_parser("import")
    import_cmd.add_argument("--draft", required=True)
    import_cmd.add_argument("--chunks")
    import_cmd.add_argument("--collection-id", required=True)
    import_cmd.add_argument("--report", required=True)
    import_cmd.set_defaults(func=cmd_import)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
