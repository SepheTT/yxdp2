#!/usr/bin/env python3
"""Build a Document RAG clean-reset dry-run manifest from read-only input.

This command intentionally has no database/Qdrant/filesystem deletion adapter.
It accepts an inventory JSON produced by an operator-owned read-only collector
and emits a signed manifest.  Physical execution lives behind the separately
gated service callback and cannot be selected from this CLI.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.services.document_rag_reset_service import (  # noqa: E402
    DocumentRagResetError,
    build_reset_manifest,
    run_reset_saga,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build a read-only Document RAG reset manifest")
    parser.add_argument("--input", required=True, help="read-only collector JSON")
    parser.add_argument("--output", help="optional manifest JSON output path")
    parser.add_argument("--reset-operation-id", required=True)
    parser.add_argument("--generated-at", required=True, help="explicit ISO timestamp for deterministic review")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="reserved; always rejected because this CLI has no mutation adapter",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.execute:
        print("ERROR: physical_reset_execution_not_available_in_dry_run_cli", file=sys.stderr)
        return 2
    try:
        payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
        manifest = build_reset_manifest(
            reset_operation_id=args.reset_operation_id,
            inventory=dict(payload.get("inventory") or {}),
            catalog_fks=list(payload.get("catalog_fks") or []),
            semantic_references=list(payload.get("semantic_references") or []),
            dependency_records=dict(payload.get("dependency_records") or {}),
            preserved_inventory=dict(payload.get("preserved_inventory") or {}),
            catalog_scan_complete=payload.get("catalog_scan_complete") is True,
            semantic_scan_complete=payload.get("semantic_scan_complete") is True,
            generated_at=args.generated_at,
        )
        result = {
            "manifest": manifest,
            "saga_preview": run_reset_saga(manifest),
        }
    except (OSError, json.JSONDecodeError, DocumentRagResetError) as exc:
        print(f"ERROR: {type(exc).__name__}:{exc}", file=sys.stderr)
        return 2
    rendered = json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0 if manifest["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
