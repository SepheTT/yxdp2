#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.document_distillation_operator import (  # noqa: E402
    inspect_distillation_run,
    run_operator_step,
    write_json,
)


def _resolve(path_text: str | None) -> Path | None:
    if not path_text:
        return None
    path = Path(path_text)
    return path if path.is_absolute() else ROOT / path


def _load_json(path_text: str | None) -> dict[str, Any] | None:
    path = _resolve(path_text)
    if path is None:
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise SystemExit(f"JSON object required: {path}")
    return payload


def _emit(payload: dict[str, Any], out_json: str | None) -> None:
    if out_json:
        write_json(out_json, payload)
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description="Operator entry for build-phase document distillation")
    parser.add_argument(
        "mode",
        choices=[
            "status",
            "prepare",
            "seal",
            "parse",
            "review-pack",
            "validate",
            "summary",
            "import-staging",
            "export-db-review-pack",
            "apply-review",
            "query-source-grounding",
        ],
    )
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--source-manifest")
    parser.add_argument("--model-profile")
    parser.add_argument("--model-or-agent")
    parser.add_argument("--distiller-session-id")
    parser.add_argument("--capture-method")
    parser.add_argument("--post-edited", action="store_true")
    parser.add_argument("--collection-id")
    parser.add_argument("--decision-pack")
    parser.add_argument("--query", default="")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--out-json")
    args = parser.parse_args()

    if args.mode == "status":
        payload = inspect_distillation_run(args.run_dir, collection_id=args.collection_id)
        _emit(payload, args.out_json)
        return

    payload = run_operator_step(
        args.mode,
        args.run_dir,
        source_manifest=args.source_manifest,
        model_profile=args.model_profile,
        model_or_agent=args.model_or_agent,
        distiller_session_id=args.distiller_session_id,
        capture_method=args.capture_method,
        post_edited=args.post_edited if args.post_edited else None,
        collection_id=args.collection_id,
        decision_pack=_load_json(args.decision_pack),
        query=args.query,
        apply=args.apply,
    )
    _emit(payload, args.out_json)


if __name__ == "__main__":
    main()
