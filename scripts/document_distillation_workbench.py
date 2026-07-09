#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services import document_distillation_workbench as workbench  # noqa: E402


def _resolve(path_text: Optional[str]) -> Optional[Path]:
    if not path_text:
        return None
    path = Path(path_text)
    return path if path.is_absolute() else ROOT / path


def _print(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description="Build-phase document distillation workbench")
    parser.add_argument(
        "mode",
        choices=["prepare", "seal", "parse", "review-pack", "validate", "summary", "run"],
        help="Workbench operation to perform",
    )
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--source-manifest")
    parser.add_argument("--model-profile")
    parser.add_argument("--model-or-agent")
    parser.add_argument("--distiller-session-id")
    parser.add_argument("--capture-method")
    parser.add_argument("--post-edited", action="store_true")
    parser.add_argument("--write-redacted-summary")
    args = parser.parse_args()

    run_dir = _resolve(args.run_dir)
    assert run_dir is not None
    source_manifest_path = _resolve(args.source_manifest)
    model_profile_path = _resolve(args.model_profile)
    summary_path = _resolve(args.write_redacted_summary)

    if args.mode == "prepare":
        _print(
            workbench.prepare_run(
                run_dir,
                source_manifest_path=source_manifest_path,
                model_profile_path=model_profile_path,
            )
        )
        return

    if args.mode == "seal":
        receipt = workbench.seal_raw_receipt(
            run_dir,
            model_or_agent=args.model_or_agent,
            distiller_session_id=args.distiller_session_id,
            capture_method=args.capture_method,
            post_edited=args.post_edited if args.post_edited else None,
        )
        _print({"source_id": workbench.load_manifest(run_dir)["source_id"], "raw_output_hash": receipt["raw_output_hash"]})
        return

    if args.mode == "parse":
        artifacts = workbench.parse_raw(run_dir)
        _print({"item_count": len(artifacts["knowledge_items"])})
        return

    if args.mode == "review-pack":
        artifacts = workbench.ensure_parsed_artifacts(run_dir)
        _print({"reviewer_pack_count": len(artifacts["reviewer_pack"])})
        return

    if args.mode == "validate":
        quality = workbench.validate_pack(run_dir)
        _print({"go_qualified": quality["go_qualified"], "item_count": quality["parsed_item_count"]})
        return

    if args.mode == "summary":
        if summary_path is None:
            raise SystemExit("--write-redacted-summary is required for summary mode")
        quality = workbench.validate_pack(run_dir)
        workbench.write_redacted_summary(run_dir, quality, summary_path)
        _print({"go_qualified": quality["go_qualified"], "summary": workbench._rel(summary_path)})
        return

    if args.mode == "run":
        workbench.prepare_run(
            run_dir,
            source_manifest_path=source_manifest_path,
            model_profile_path=model_profile_path,
        )
        workbench.seal_raw_receipt(
            run_dir,
            model_or_agent=args.model_or_agent,
            distiller_session_id=args.distiller_session_id,
            capture_method=args.capture_method,
            post_edited=args.post_edited if args.post_edited else None,
        )
        workbench.ensure_parsed_artifacts(run_dir)
        quality = workbench.validate_pack(run_dir)
        if summary_path is not None:
            workbench.write_redacted_summary(run_dir, quality, summary_path)
        _print({"go_qualified": quality["go_qualified"], "item_count": quality["parsed_item_count"]})
        return

    raise AssertionError(f"unhandled mode: {args.mode}")


if __name__ == "__main__":
    main()
