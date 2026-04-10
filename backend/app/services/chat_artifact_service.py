"""Artifact extraction and restoration for chat messages.

Extracts <artifact> tags from assistant text, stores content separately
in artifact_json, and replaces with a unique placeholder in message content.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

_ARTIFACT_RE = re.compile(
    r'<artifact\s+type="([^"]+)"(?:\s+title="([^"]*)")?[^>]*>([\s\S]*?)</artifact>'
)

_KNOWN_TYPES = {"markdown", "html", "code", "text"}
_MAX_ARTIFACT_CHARS = 50_000
_MAX_TITLE_CHARS = 100
_TITLE_FORBIDDEN = set('"<>]:\n\r')


def _sanitize_title(raw: str) -> str:
    """Clean title: single line, <=100 chars, no forbidden characters."""
    cleaned = "".join(c for c in raw if c not in _TITLE_FORBIDDEN)
    return cleaned.strip()[:_MAX_TITLE_CHARS]


def _make_placeholder(art_type: str, title: str, content: str) -> str:
    """Create a unique placeholder unlikely to collide with message text."""
    h = hashlib.md5(content.encode("utf-8", errors="replace")).hexdigest()[:8]
    return f"[__artifact__{h}:{art_type}:{title}]"


def extract_artifact(raw_text: str) -> tuple[str, Optional[dict[str, str]]]:
    """Extract first artifact from assistant text.

    Returns (processed_content, artifact_dict_or_None).

    Safety: count ALL <artifact> open/close tags in raw text.
    Only extracts when exactly 1 open + 1 close (no stripping, no heuristics).
    Code-fenced examples make open_count>1 → safe skip (false negative).
    """
    open_count = len(re.findall(r'<artifact\s', raw_text))
    close_count = raw_text.count('</artifact>')

    if open_count == 1 and close_count == 0:
        # LLM likely hit token limit before generating </artifact>.
        # Auto-close: append the closing tag so extraction can proceed.
        logger.info("artifact missing closing tag, auto-appending </artifact>")
        raw_text = raw_text + "\n</artifact>"
        close_count = 1

    if open_count != 1 or close_count != 1:
        if open_count > 0:
            logger.warning(
                "artifact tags malformed (open=%d close=%d), skipping extraction",
                open_count, close_count,
            )
        return raw_text, None

    match = _ARTIFACT_RE.search(raw_text)
    if not match:
        logger.info("artifact start tag present but syntax invalid, skipping extraction")
        return raw_text, None

    # Check if the match is inside a fenced code block (``` ... ```)
    for fence in re.finditer(r'```[\s\S]*?```', raw_text):
        if fence.start() <= match.start() and match.end() <= fence.end():
            logger.info("artifact is inside a fenced code block, skipping extraction")
            return raw_text, None

    # Normalize unknown type to "code"
    raw_type = match.group(1)
    art_type = raw_type if raw_type in _KNOWN_TYPES else "code"

    title = _sanitize_title(match.group(2) or "")
    content = match.group(3)

    # Too large → skip
    if len(content) > _MAX_ARTIFACT_CHARS:
        logger.info("artifact too large (%d chars), skipping extraction", len(content))
        return raw_text, None

    # Success — replace with unique placeholder (positional, no collision risk)
    placeholder = _make_placeholder(art_type, title, content)
    new_text = raw_text[:match.start()] + placeholder + raw_text[match.end():]
    artifact = {"type": art_type, "title": title, "content": content, "placeholder": placeholder}
    return new_text, artifact


def restore_artifact_in_content(content: str, artifact_json_raw: Optional[str]) -> str:
    """Restore artifact tag from artifact_json into content (for UI delivery)."""
    if not artifact_json_raw:
        return content
    try:
        art = json.loads(artifact_json_raw)
        placeholder = art.get("placeholder") or f'[artifact:{art["type"]}:{art["title"]}]'
        restored = f'<artifact type="{art["type"]}" title="{art["title"]}">{art["content"]}</artifact>'
        return content.replace(placeholder, restored, 1)
    except (json.JSONDecodeError, KeyError, TypeError):
        return content


def restore_artifact_as_plaintext(content: str, artifact_json_raw: Optional[str]) -> str:
    """Restore artifact as plain text (no XML tags). Used when feature is disabled."""
    if not artifact_json_raw:
        return content
    try:
        art = json.loads(artifact_json_raw)
        placeholder = art.get("placeholder") or f'[artifact:{art["type"]}:{art["title"]}]'
        # Show title + content as readable text, no XML wrapper
        plain = f'[{art.get("title") or "Artifact"}]\n{art["content"]}'
        return content.replace(placeholder, plain, 1)
    except (json.JSONDecodeError, KeyError, TypeError):
        return content


def bridge_ai_artifact_to_session(
    conn,
    *,
    session_id: str,
    user_id: str,
    message_id: str,
    artifact_dict: dict[str, Any],
) -> Optional[dict[str, Any]]:
    """Write an extracted AI artifact into session_artifacts + artifact_versions.

    Called immediately after a successful extract_artifact() — no flag gate here
    (upstream call site is already gated by settings.feature_chat_artifacts).
    Returns the persisted artifact row, or None on failure.
    """
    try:
        from app.services.chat_artifact_metrics import emit_artifact_metric
        from app.services.session_artifact_service import (
            append_artifact_id_to_message,
            create_artifact,
            normalize_content_type,
        )
        raw_type = str(artifact_dict.get("type") or "code")
        norm_type = normalize_content_type(raw_type)
        title = str(artifact_dict.get("title") or "AI 生成")
        content = str(artifact_dict.get("content") or "")
        size = len(content.encode("utf-8"))
        artifact_row = create_artifact(
            conn,
            session_id=session_id,
            user_id=user_id,
            source_type="ai_generated",
            source_message_id=message_id,
            title=title,
            content_type=norm_type,
            size_bytes=size,
            editable=True,
            previewable=True,
        )
        if artifact_row and artifact_row.get("artifact_id"):
            append_artifact_id_to_message(
                conn, message_id, artifact_row["artifact_id"]
            )
            emit_artifact_metric(
                "ai_artifact_indexing_total",
                tags={"content_type": norm_type},
                user_id=user_id,
                session_id=session_id,
            )
        return artifact_row
    except Exception:
        logger.exception(
            "bridge_ai_artifact_to_session failed for message %s", message_id
        )
        return None


_SUMMARY_MAX_CHARS = 4000  # enough for incremental edits, prevents full 50k bloat

def artifact_to_summary(content: str, artifact_json_raw: Optional[str]) -> str:
    """Replace artifact placeholder with summary + truncated source (for LLM history).

    Includes up to 4000 chars of the artifact source so the model can do
    follow-up edits like "把按钮改成绿色" without regenerating from scratch.
    """
    if not artifact_json_raw:
        return content
    try:
        art = json.loads(artifact_json_raw)
        placeholder = art.get("placeholder") or f'[artifact:{art["type"]}:{art["title"]}]'
        source = art.get("content", "")
        if len(source) > _SUMMARY_MAX_CHARS:
            source = source[:_SUMMARY_MAX_CHARS] + "\n... (truncated)"
        summary = f'[之前生成的 {art["type"]} artifact: {art["title"]}]\n{source}\n[/artifact]'
        return content.replace(placeholder, summary, 1)
    except (json.JSONDecodeError, KeyError, TypeError):
        return content
