from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from app.services.rich_artifact_manifest import (
    PRODUCER,
    SCHEMA_VERSION,
    SIDECAR_PATH,
    normalize_output_path,
)
from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec
from app.services.tool_runtime.sandbox_tool_display import runtime_filename_only


UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME = "update_rich_document_draft"

_MAX_DELTA_CHARS = 8 * 1024
_MAX_DRAFT_CHARS = 256 * 1024
_SAFE_OUTPUT_PATH_RE = r"^(?:(?:/output/|output/)|(?=[^/]))(?!.*(?:^|/)\.\.(?:/|$))(?!.*(?:^|/)\.(?:/|$)).+\.(md|markdown|txt)$"
_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")


@dataclass
class RichDocumentDraft:
    draft_id: str
    preview_id: str
    tool_call_id: str
    run_id: str
    title: str
    output_path: str
    content: str = ""
    next_seq: int = 1
    finished: bool = False
    sidecar_written: bool = False
    error: str = ""


UPDATE_RICH_DOCUMENT_DRAFT_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME,
        "description": (
            "Create and update a live document draft in the Artifact panel for a long readable "
            "Default Agent report. Use only for document.v1 reports/plans/checklists. "
            "Do not use for tables, charts, downloadable files, or short answers."
        ),
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "oneOf": [
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["action", "title", "output_path"],
                    "properties": {
                        "action": {"const": "start"},
                        "title": {"type": "string", "minLength": 1, "maxLength": 120},
                        "output_path": {"type": "string", "pattern": _SAFE_OUTPUT_PATH_RE},
                    },
                },
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["action", "draft_id", "markdown_delta"],
                    "properties": {
                        "action": {"const": "append"},
                        "draft_id": {"type": "string", "minLength": 1},
                        "markdown_delta": {"type": "string", "minLength": 1, "maxLength": _MAX_DELTA_CHARS},
                    },
                },
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["action", "draft_id"],
                    "properties": {
                        "action": {"const": "finish"},
                        "draft_id": {"type": "string", "minLength": 1},
                    },
                },
            ],
        },
    },
}


def build_rich_document_draft_tool_specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name=UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME,
            realm=Realm.SANDBOX,
            access="write",
            side_effect=True,
            mints_evidence=False,
        )
    ]


def build_rich_document_draft_tool_catalog() -> dict[str, ToolBuilder]:
    return {
        UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME: ToolBuilder(
            schema=UPDATE_RICH_DOCUMENT_DRAFT_SCHEMA,
            build_executor=lambda _run_ctx, dispatch_ctx: (
                lambda args: _update_rich_document_draft(args, dispatch_ctx=dispatch_ctx)
            ),
            redact_args=redact_update_rich_document_draft_args,
            redact_result=redact_update_rich_document_draft_result,
            display_projection=display_update_rich_document_draft,
        )
    }


def redact_update_rich_document_draft_args(args: dict[str, Any]) -> dict[str, Any]:
    redacted = dict(args or {})
    if isinstance(redacted.get("markdown_delta"), str):
        redacted["markdown_delta"] = {"chars": len(redacted["markdown_delta"])}
    return redacted


def display_update_rich_document_draft(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, str]:
    payload = payload if isinstance(payload, dict) else {}
    action = str(args.get("action") or payload.get("action") or "").strip()
    title = str(args.get("title") or payload.get("title") or "").strip()
    path = str(args.get("output_path") or payload.get("artifact_path") or "").strip()
    parts = [part for part in (title, runtime_filename_only(path), action) if part]
    return {"display_title": "更新文档草稿", "display_summary": " · ".join(parts) or "实时生成文档"}


def redact_update_rich_document_draft_result(payload: dict[str, Any]) -> dict[str, Any]:
    result = dict(payload or {})
    result.pop("content", None)
    result.pop("markdown_delta", None)
    return result


def build_document_preview_id(*, tool_call_id: str, run_id: str, output_path: str) -> str:
    normalized_path = normalize_output_path(output_path)
    seed = f"{tool_call_id}:{run_id}:{normalized_path}"
    return f"preview-{uuid.uuid5(uuid.NAMESPACE_URL, seed).hex[:16]}"


def _update_rich_document_draft(args: dict[str, Any], *, dispatch_ctx: Any) -> ToolDispatchResult:
    if not isinstance(args, dict):
        return ToolDispatchResult(_error("args_invalid", "arguments must be an object"))
    action = str(args.get("action") or "").strip()
    if action == "start":
        return ToolDispatchResult(_start_draft(args, dispatch_ctx=dispatch_ctx))
    if action == "append":
        return ToolDispatchResult(_append_draft(args, dispatch_ctx=dispatch_ctx))
    if action == "finish":
        return ToolDispatchResult(_finish_draft(args, dispatch_ctx=dispatch_ctx))
    return ToolDispatchResult(_error("action_invalid", "action must be start, append, or finish"))


def _start_draft(args: dict[str, Any], *, dispatch_ctx: Any) -> dict[str, Any]:
    if dispatch_ctx.rich_document_primary_published or dispatch_ctx.rich_document_primary_started:
        return _error("primary_rich_artifact_already_started", "only one primary live document draft is allowed")
    output = _normalize_text_output_path(args.get("output_path"))
    if not output["ok"]:
        return output
    title = str(args.get("title") or "").strip()
    if not title or len(title) > 120:
        return _error("title_invalid", "title is required and must be <= 120 chars")
    version_meta = getattr(dispatch_ctx, "version_meta", None)
    default_agent_tool_call_id = ""
    if isinstance(version_meta, dict):
        default_agent_tool_call_id = str(version_meta.get("default_agent_chat_tool_call_id") or "").strip()
    tool_call_id = default_agent_tool_call_id or str(getattr(dispatch_ctx, "current_tool_call_id", "") or "")
    run_id = str(getattr(dispatch_ctx, "run_id", "") or "")
    if not tool_call_id or not run_id:
        return _error("runtime_context_missing", "tool call id and run id are required")
    draft_id = f"draft-{uuid.uuid4().hex[:12]}"
    preview_id = build_document_preview_id(
        tool_call_id=tool_call_id,
        run_id=run_id,
        output_path=output["path"],
    )
    draft = RichDocumentDraft(
        draft_id=draft_id,
        preview_id=preview_id,
        tool_call_id=tool_call_id,
        run_id=run_id,
        title=title,
        output_path=output["path"],
    )
    dispatch_ctx.rich_document_drafts[draft_id] = draft
    dispatch_ctx.rich_document_primary_started = True
    dispatch_ctx.emit_transient({
        "type": "artifact_preview",
        "phase": "start",
        "source": "default_agent",
        "toolCallId": tool_call_id,
        "runId": run_id,
        "previewId": preview_id,
        "renderer": "document.v1",
        "title": title,
        "contentType": "markdown",
        "language": "markdown",
        "artifactPath": output["path"],
        "canAutoOpen": True,
    })
    return {
        "ok": True,
        "draft_id": draft_id,
        "preview_id": preview_id,
        "artifact_path": output["path"],
        "title": title,
    }


def _append_draft(args: dict[str, Any], *, dispatch_ctx: Any) -> dict[str, Any]:
    draft = _get_draft(dispatch_ctx, args.get("draft_id"))
    if isinstance(draft, dict):
        return draft
    if draft.finished:
        return _error("draft_already_finished", "draft is already finished")
    delta = str(args.get("markdown_delta") or "")
    if not delta:
        return _error("markdown_delta_missing", "markdown_delta is required")
    if len(delta) > _MAX_DELTA_CHARS:
        return _error("markdown_delta_too_large", f"markdown_delta exceeds {_MAX_DELTA_CHARS} chars")
    if len(draft.content) + len(delta) > _MAX_DRAFT_CHARS:
        draft.error = "draft_too_large"
        dispatch_ctx.emit_transient(_error_event(draft, "草稿超过大小上限，已停止实时追加。"))
        return _error("draft_too_large", f"draft exceeds {_MAX_DRAFT_CHARS} chars")
    seq = draft.next_seq
    draft.next_seq += 1
    draft.content += delta
    dispatch_ctx.emit_transient({
        "type": "artifact_preview",
        "phase": "delta",
        "source": "default_agent",
        "toolCallId": draft.tool_call_id,
        "runId": draft.run_id,
        "previewId": draft.preview_id,
        "renderer": "document.v1",
        "seq": seq,
        "appendMarkdown": delta,
    })
    return {
        "ok": True,
        "draft_id": draft.draft_id,
        "preview_id": draft.preview_id,
        "seq": seq,
        "chars": len(delta),
        "total_chars": len(draft.content),
    }


def _finish_draft(args: dict[str, Any], *, dispatch_ctx: Any) -> dict[str, Any]:
    draft = _get_draft(dispatch_ctx, args.get("draft_id"))
    if isinstance(draft, dict):
        return draft
    if draft.finished:
        return _error("draft_already_finished", "draft is already finished")
    if not draft.content.strip():
        return _error("draft_empty", "draft content is empty")
    session = dispatch_ctx.require_session(f"tool:{UPDATE_RICH_DOCUMENT_DRAFT_TOOL_NAME}")
    manifest = _manifest(draft)
    manifest_json = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))
    writes = [
        (f"/output/{draft.output_path}", draft.content),
        (f"/output/{SIDECAR_PATH}", manifest_json),
    ]
    for path, content in writes:
        ok, err = session.write_text_file(path, content, append=False)
        if not ok:
            draft.error = "write_failed"
            dispatch_ctx.emit_transient(_error_event(draft, err or "文档草稿写入失败"))
            return _error("write_failed", err or "failed to write document draft", path=path)
    draft.finished = True
    draft.sidecar_written = True
    dispatch_ctx.rich_document_primary_published = True
    return {
        "ok": True,
        "draft_id": draft.draft_id,
        "preview_id": draft.preview_id,
        "artifact_path": draft.output_path,
        "manifest_path": f"/output/{SIDECAR_PATH}",
        "chars": len(draft.content),
    }


def _get_draft(dispatch_ctx: Any, value: Any) -> RichDocumentDraft | dict[str, Any]:
    draft_id = str(value or "").strip()
    draft = dispatch_ctx.rich_document_drafts.get(draft_id)
    if not draft:
        return _error("draft_not_found", "draft_id does not reference an active draft")
    return draft


def _normalize_text_output_path(value: Any) -> dict[str, Any]:
    raw = str(value or "").strip().replace("\\", "/")
    if raw.startswith("/") and not raw.startswith("/output/"):
        return _error("path_outside_output", "path must be under /output")
    if not raw.startswith("/output/") and not raw.startswith("output/"):
        raw = f"output/{raw}"
    normalized = normalize_output_path(raw)
    if not normalized:
        return _error("path_outside_output", "path is invalid or outside /output")
    if normalized == SIDECAR_PATH:
        return _error("path_is_internal_sidecar", "artifact_manifest.json is internal")
    if PurePosixPath(normalized).suffix.lower() not in {".md", ".markdown", ".txt"}:
        return _error("fallback_ext_unsupported", "live document draft must be .md, .markdown, or .txt")
    return {"ok": True, "path": normalized}


def _manifest(draft: RichDocumentDraft) -> dict[str, Any]:
    entry_id = _entry_id(draft.title, draft.output_path)
    return {
        "schema_version": SCHEMA_VERSION,
        "producer": PRODUCER,
        "primary_artifact_id": entry_id,
        "artifacts": [{
            "id": entry_id,
            "role": "primary",
            "title": draft.title,
            "artifact_type": "document",
            "renderer": "document.v1",
            "source": {"kind": "path", "path": draft.output_path},
            "fallback": {"kind": "path", "path": draft.output_path, "required": True},
        }],
    }


def _entry_id(title: str, path: str) -> str:
    raw = f"{PurePosixPath(path).stem}-document".lower()
    slug = re.sub(r"[^a-z0-9._-]+", "-", raw).strip("-._")
    if not slug:
        slug = "document-artifact"
    slug = slug[:80].strip("-._") or "document-artifact"
    if _ID_RE.fullmatch(slug):
        return slug
    fallback = re.sub(r"[^a-z0-9._-]+", "-", title.lower()).strip("-._")[:80]
    return fallback if fallback and _ID_RE.fullmatch(fallback) else "document-artifact"


def _error_event(draft: RichDocumentDraft, message: str) -> dict[str, Any]:
    return {
        "type": "artifact_preview",
        "phase": "error",
        "source": "default_agent",
        "toolCallId": draft.tool_call_id,
        "runId": draft.run_id,
        "previewId": draft.preview_id,
        "renderer": "document.v1",
        "title": draft.title,
        "contentType": "markdown",
        "language": "markdown",
        "artifactPath": draft.output_path,
        "message": message,
    }


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": code, "message": message, **extra}
