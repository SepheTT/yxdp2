#!/usr/bin/env python3
"""Read-only Phase-0 probe for the exact document vision model.

This script reads the configured exact vision route and calls the provider, but
deliberately suppresses runtime audit persistence so it cannot mutate PostgreSQL
or any active document state.  Results are written only to the requested local
JSON path.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import _load_env_file  # noqa: E402
from app.core.database import get_conn  # noqa: E402
from app.llm.client import LLMClient  # noqa: E402
from app.services.document_visual_structure_service import (  # noqa: E402
    VISUAL_STRUCTURE_TASK,
    VisualStructureCandidate,
)
from app.services.document_visual_table_service import (  # noqa: E402
    VISUAL_TABLE_TASK,
    VisualTableCandidate,
    normalize_visual_table_candidate,
    validate_visual_table_candidate,
)
from app.services.llm_registry_service import (  # noqa: E402
    resolve_provider_for_exact_task_route,
)


class ReadOnlyEvaluationClient(LLMClient):
    """Keep the exact production transport while making Phase 0 DB-read-only."""

    def _record_attempt_audit(self, **_: Any) -> None:
        return None


def _is_loopback(value: str) -> bool:
    return (urlsplit(str(value or "")).hostname or "").lower() in {
        "127.0.0.1",
        "localhost",
        "::1",
    }


def _mime_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".png":
        return "image/png"
    if suffix in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if suffix == ".webp":
        return "image/webp"
    raise ValueError("phase0_image_type_unsupported")


def _sanitized_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "task",
        "model_name",
        "model_id",
        "model_alias",
        "provider_id",
        "config_version",
        "prompt_hash",
        "asset_hash",
        "llm_mode",
        "llm_generation_params",
    }
    return {key: receipt.get(key) for key in sorted(allowed) if key in receipt}


def run(args: argparse.Namespace) -> dict[str, Any]:
    if args.env_root:
        env_root = Path(args.env_root).expanduser().resolve(strict=True)
        _load_env_file(env_root / ".env")
        _load_env_file(env_root / "backend" / ".env")
    image_path = Path(args.image).expanduser().resolve(strict=True)
    image_bytes = image_path.read_bytes()
    with get_conn() as conn:
        base_route = resolve_provider_for_exact_task_route(
            conn,
            task_name=VISUAL_STRUCTURE_TASK,
            capability="vision",
        )
    if not _is_loopback(base_route.api_base) and not args.allow_external:
        raise RuntimeError("phase0_external_transmission_requires_allow_external")

    if args.kind == "table":
        task_name = VISUAL_TABLE_TASK
        output_model = VisualTableCandidate
        tool_name = "submit_document_visual_table_v1"
        resolved = replace(base_route, task_name=task_name)
    else:
        task_name = VISUAL_STRUCTURE_TASK
        output_model = VisualStructureCandidate
        tool_name = "submit_document_visual_structure_v1"
        resolved = base_route

    image_hash = "sha256:" + hashlib.sha256(image_bytes).hexdigest()
    client = ReadOnlyEvaluationClient()
    if args.candidate_input:
        if args.kind != "flowchart":
            raise ValueError("phase0_candidate_input_only_supported_for_flowchart")
        candidate_document = json.loads(
            Path(args.candidate_input).expanduser().resolve(strict=True).read_text(encoding="utf-8")
        )
        payload = VisualStructureCandidate.model_validate(
            candidate_document.get("candidate") or candidate_document
        ).model_dump()
        receipt = dict(candidate_document.get("receipt") or {})
    else:
        payload, receipt = client.call_structured_multimodal_exact(
            task_name=task_name,
            context={
                "phase": "phase0_read_only_model_fit",
                "asset_id": args.asset_id,
                "expected_kind": args.kind,
                "image_coordinate_space": "crop_normalized_1000",
                "asset_hash": image_hash,
            },
            image_bytes=image_bytes,
            image_mime_type=_mime_type(image_path),
            output_model=output_model,
            resolved=resolved,
            source_context={
                "source_kind": "document_visual_phase0",
                "source_id": args.asset_id,
                "asset_hash": image_hash,
            },
            structured_tool_name=tool_name,
        )
    normalized_payload = normalize_visual_table_candidate(payload) if args.kind == "table" else payload
    validation = (
        validate_visual_table_candidate(normalized_payload)
        if args.kind == "table"
        else {"schema_valid": True}
    )
    result = {
        "schema_version": "document_visual_phase0_result/v1",
        "asset_id": args.asset_id,
        "kind": args.kind,
        "image": {
            "path": str(image_path),
            "asset_hash": image_hash,
            "byte_length": len(image_bytes),
        },
        "candidate": normalized_payload,
        "validation": validation,
        "receipt": _sanitized_receipt(receipt),
        "read_only_guarantees": {
            "database_writes": False,
            "active_document_changes": False,
            "vector_writes": False,
        },
    }
    result["result_hash"] = "sha256:" + hashlib.sha256(
        json.dumps(result, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", choices=("table", "flowchart"), required=True)
    parser.add_argument("--asset-id", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--candidate-input",
        help="Reuse a prior flowchart candidate JSON so an edge-only verification can be repeated independently.",
    )
    parser.add_argument(
        "--env-root",
        help="Optional existing repo root whose .env files unlock the encrypted read-only model route.",
    )
    parser.add_argument(
        "--allow-external",
        action="store_true",
        help="Explicitly authorize sending this evaluation image to the configured external exact vision route.",
    )
    args = parser.parse_args()
    result = run(args)
    output_path = Path(args.output).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "asset_id": result["asset_id"],
        "kind": result["kind"],
        "model_name": result["receipt"].get("model_name"),
        "valid": result["validation"].get("valid", result["validation"].get("schema_valid")),
        "output": str(output_path),
        "result_hash": result["result_hash"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
