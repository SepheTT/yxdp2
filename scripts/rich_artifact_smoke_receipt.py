#!/usr/bin/env python3
"""Read-only rich artifact smoke receipt.

This script verifies the durable invariants after a real Default Agent smoke:

- the selected tool result used rich_summary_plus_artifact
- the internal artifact_manifest.json sidecar is not visible in session_artifacts
- the primary fallback/source artifact row exists and can resolve content
- the assistant answer stayed shorter than the fallback content

Usage:
    python3 scripts/rich_artifact_smoke_receipt.py --session-id <chat-session-id>
    python3 scripts/rich_artifact_smoke_receipt.py --session-id <id> --run-id <run-id> --output /tmp/receipt.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import fetch_all, get_conn  # noqa: E402
from app.services.session_artifact_service import get_version_row, resolve_content  # noqa: E402


def _json_loads(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return json.loads(value)
    except Exception:
        return None


def _normalize_path(path: Any) -> str:
    raw = str(path or "").strip().replace("\\", "/")
    raw = raw.lstrip("/")
    return raw[len("output/"):] if raw.startswith("output/") else raw


def _load_messages(conn: Any, session_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT message_id, session_id, seq, role, message_type, content,
               tool_name, tool_call_id, tool_result_json, created_at
        FROM chat_messages
        WHERE session_id = %s
        ORDER BY seq ASC
        """,
        (session_id,),
    )


def _load_artifacts(conn: Any, session_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT artifact_id, session_id, source_type, source_run_id,
               source_artifact_path, title, content_type, current_version,
               previewable, editable, created_at
        FROM session_artifacts
        WHERE session_id = %s
        ORDER BY created_at ASC, artifact_id ASC
        """,
        (session_id,),
    )


def _tool_payload(row: dict[str, Any]) -> dict[str, Any] | None:
    payload = _json_loads(row.get("tool_result_json")) or _json_loads(row.get("content"))
    return payload if isinstance(payload, dict) else None


def _select_rich_tool_result(messages: list[dict[str, Any]], run_id: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
    candidates: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for row in messages:
        payload = _tool_payload(row)
        if not payload:
            continue
        projection = payload.get("answer_projection")
        if not isinstance(projection, dict):
            continue
        if projection.get("mode") != "rich_summary_plus_artifact":
            continue
        if run_id and str(payload.get("run_id") or "") != run_id:
            continue
        candidates.append((row, payload))
    if not candidates:
        raise RuntimeError("no rich_summary_plus_artifact tool result found for this session/run")
    return candidates[-1]


def _primary_entry(projection: dict[str, Any]) -> dict[str, Any] | None:
    rich_artifacts = projection.get("rich_artifacts")
    entries = rich_artifacts if isinstance(rich_artifacts, list) else []
    if isinstance(projection.get("rich_artifact"), dict):
        entry = projection["rich_artifact"]
        if not any(isinstance(item, dict) and item.get("id") == entry.get("id") for item in entries):
            entries = [entry, *entries]
    primary_id = str(projection.get("rich_primary_id") or "")
    if primary_id:
        for entry in entries:
            if isinstance(entry, dict) and str(entry.get("id") or "") == primary_id:
                return entry
    return entries[0] if entries and isinstance(entries[0], dict) else None


def _entry_artifact_source(entry: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(entry, dict):
        return {}
    fallback = entry.get("fallback")
    if isinstance(fallback, dict):
        return fallback
    source = entry.get("source")
    if isinstance(source, dict) and source.get("kind") == "path":
        return source
    return {}


def _assistant_summary_after(messages: list[dict[str, Any]], seq: int) -> dict[str, Any] | None:
    for row in messages:
        if int(row.get("seq") or 0) <= seq:
            continue
        if row.get("role") != "assistant":
            continue
        if row.get("tool_result_json"):
            continue
        content = str(row.get("content") or "").strip()
        if content:
            return row
    return None


def build_receipt(conn: Any, *, session_id: str, run_id: str | None = None) -> dict[str, Any]:
    messages = _load_messages(conn, session_id)
    if not messages:
        raise RuntimeError(f"session has no chat_messages: {session_id}")
    artifacts = _load_artifacts(conn, session_id)
    tool_row, payload = _select_rich_tool_result(messages, run_id)
    projection = payload["answer_projection"]
    entry = _primary_entry(projection)
    source = _entry_artifact_source(entry)
    source_artifact_id = str(source.get("artifact_id") or projection.get("artifact_id") or "")
    source_path = _normalize_path(source.get("path"))
    artifact_row = next((row for row in artifacts if row.get("artifact_id") == source_artifact_id), None)
    row_path = _normalize_path((artifact_row or {}).get("source_artifact_path"))

    resolved_len = 0
    resolved_error = None
    if artifact_row:
        try:
            version = get_version_row(conn, source_artifact_id, int(artifact_row.get("current_version") or 1))
            if version:
                resolved_len = len(resolve_content(conn, version) or "")
            else:
                resolved_error = "version_missing"
        except Exception as exc:  # pragma: no cover - smoke diagnostic path
            resolved_error = f"{type(exc).__name__}: {exc}"

    assistant_row = _assistant_summary_after(messages, int(tool_row.get("seq") or 0))
    assistant_text = str((assistant_row or {}).get("content") or "")
    visible_sidecars = [
        {
            "artifact_id": row.get("artifact_id"),
            "path": row.get("source_artifact_path"),
            "title": row.get("title"),
        }
        for row in artifacts
        if _normalize_path(row.get("source_artifact_path")) == "artifact_manifest.json"
        or _normalize_path(row.get("title")) == "artifact_manifest.json"
    ]

    checks = {
        "projection_mode_rich": projection.get("mode") == "rich_summary_plus_artifact",
        "projection_auto_open": projection.get("auto_open") is True,
        "sidecar_hidden": len(visible_sidecars) == 0,
        "primary_artifact_row_found": artifact_row is not None,
        "primary_path_matches": bool(source_path and row_path and source_path == row_path),
        "primary_content_resolved": resolved_len > 0 and resolved_error is None,
        "assistant_answer_shorter_than_artifact": bool(assistant_text) and resolved_len > len(assistant_text),
    }
    return {
        "schema_version": "yxdp2.rich_artifact_smoke_receipt.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "session_id": session_id,
        "run_id": payload.get("run_id"),
        "tool_call_id": tool_row.get("tool_call_id"),
        "tool_seq": tool_row.get("seq"),
        "assistant_seq": (assistant_row or {}).get("seq"),
        "projection": {
            "mode": projection.get("mode"),
            "reason": projection.get("reason"),
            "artifact_id": projection.get("artifact_id"),
            "rich_primary_id": projection.get("rich_primary_id"),
            "hidden_sidecar_paths": projection.get("hidden_sidecar_paths") or [],
            "line_count": projection.get("line_count"),
            "char_count": projection.get("char_count"),
        },
        "primary_artifact": {
            "entry_id": (entry or {}).get("id") if isinstance(entry, dict) else None,
            "type": (entry or {}).get("artifact_type") if isinstance(entry, dict) else None,
            "renderer": (entry or {}).get("renderer") if isinstance(entry, dict) else None,
            "title": (entry or {}).get("title") if isinstance(entry, dict) else None,
            "artifact_id": source_artifact_id,
            "manifest_path": source_path,
            "row_path": row_path,
            "content_type": (artifact_row or {}).get("content_type"),
            "resolved_content_len": resolved_len,
            "resolved_error": resolved_error,
        },
        "assistant_text_len": len(assistant_text),
        "visible_sidecars": visible_sidecars,
        "session_artifact_count": len(artifacts),
        "checks": checks,
        "passed": all(checks.values()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session-id", required=True, help="Chat session id to inspect")
    parser.add_argument("--run-id", help="Optional general run id to select")
    parser.add_argument("--output", help="Optional JSON output path")
    args = parser.parse_args()

    with get_conn() as conn:
        receipt = build_receipt(conn, session_id=args.session_id, run_id=args.run_id)

    payload = json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0 if receipt.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
