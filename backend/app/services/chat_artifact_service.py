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


KNOWLEDGE_GROUNDING_KEY = "knowledge_grounding"

# The frozen display schema of app.services.knowledge_source_projection_service.
# Validation here is fail-closed: anything that is not exactly that shape is
# dropped rather than shown, so a malformed/tampered row can never render as an
# auditable-looking citation.
_GROUNDING_TOP_KEYS = frozenset({"status", "scope", "sources"})
_LEGACY_GROUNDING_SOURCE_KEYS = frozenset(
    {
        "source_ref",
        "source_kind",
        "document_id",
        "document_name",
        "chunk_id",
        "page_no",
        "locator_kind",
        "excerpt",
        "usage",
        "runtime_owner",
        "origin_run_id",
    }
)
_GROUNDING_SOURCE_KEYS = _LEGACY_GROUNDING_SOURCE_KEYS | frozenset(
    {"parse_run_id", "projection_id"}
)
_TYPED_GROUNDING_SOURCE_KEYS = _GROUNDING_SOURCE_KEYS | frozenset(
    {"retrieval_tier", "lifecycle_identity", "lifecycle_hash"}
)
_SEALED_SOURCE_KEYS = frozenset(
    {"evidence_text_hash", "receipt_seal_version", "receipt_seal"}
)
_SEALED_LEGACY_GROUNDING_SOURCE_KEYS = (
    _LEGACY_GROUNDING_SOURCE_KEYS | _SEALED_SOURCE_KEYS
)
_SEALED_GROUNDING_SOURCE_KEYS = _GROUNDING_SOURCE_KEYS | _SEALED_SOURCE_KEYS
_SEALED_TYPED_GROUNDING_SOURCE_KEYS = (
    _TYPED_GROUNDING_SOURCE_KEYS | _SEALED_SOURCE_KEYS
)


def _opt_str(value: Any, *, max_chars: Optional[int] = None) -> bool:
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    return max_chars is None or len(value) <= max_chars


def _valid_grounding_source(source: Any) -> bool:
    from app.services.knowledge_source_projection_service import (
        EXCERPT_MAX_CHARS,
        LOCATOR_KIND_CHUNK,
        LOCATOR_KIND_FILE_UNIT,
        LOCATOR_KIND_PAGE,
        LOCATOR_KIND_REFERENCE_FILE,
        LOCATOR_KINDS,
        RUNTIME_OWNERS,
        SOURCE_KIND_KB,
        USAGES,
        _file_locator,
        valid_sent_window,
    )

    source_keys = set(source.keys()) if isinstance(source, dict) else set()
    if source_keys == _SEALED_TYPED_GROUNDING_SOURCE_KEYS | {'delivery_window', 'sent_window'}:
        if (source['locator_kind'] != LOCATOR_KIND_CHUNK or not source['origin_run_id']
                or not valid_sent_window(source)):
            return False
        source_keys = _SEALED_TYPED_GROUNDING_SOURCE_KEYS
    file_unit = source_keys == _SEALED_GROUNDING_SOURCE_KEYS | {'file_locator', 'delivery_window'}
    if file_unit:
        window, excerpt = source['delivery_window'], source['excerpt']
        if (source.get('locator_kind') != LOCATOR_KIND_FILE_UNIT or source.get('document_id') is not None
                or any(source.get(key) is not None for key in ('parse_run_id', 'projection_id', 'chunk_id', 'page_no'))
                or not source.get('origin_run_id') or not isinstance(window, list) or len(window) != 2
                or not isinstance(excerpt, str) or not 0 < len(excerpt) <= EXCERPT_MAX_CHARS
                or any(type(value) is not int for value in window)
                or not 0 <= window[0] < window[1] or len(excerpt) != window[1] - window[0]):
            return False
        try:
            locator = _file_locator(source['file_locator'], start=window[0], end=window[1], text=excerpt)
        except ValueError:
            return False
        if source['evidence_text_hash'] != locator['window_hash']:
            return False
        source_keys = _SEALED_GROUNDING_SOURCE_KEYS
    if not isinstance(source, dict) or source_keys not in {
        _LEGACY_GROUNDING_SOURCE_KEYS,
        _GROUNDING_SOURCE_KEYS,
        _TYPED_GROUNDING_SOURCE_KEYS,
        _SEALED_LEGACY_GROUNDING_SOURCE_KEYS,
        _SEALED_GROUNDING_SOURCE_KEYS,
        _SEALED_TYPED_GROUNDING_SOURCE_KEYS,
    }:
        return False
    if not (isinstance(source["source_ref"], str) and source["source_ref"]):
        return False
    if source["source_kind"] != SOURCE_KIND_KB:
        return False
    if not file_unit and not (isinstance(source["document_id"], str) and source["document_id"]):
        return False
    if not (isinstance(source["document_name"], str) and source["document_name"]):
        return False
    if source["locator_kind"] not in LOCATOR_KINDS:
        return False
    if (source["locator_kind"] == LOCATOR_KIND_FILE_UNIT) != file_unit:
        return False
    if source["usage"] not in USAGES:
        return False
    if source["runtime_owner"] not in RUNTIME_OWNERS:
        return False
    if not _opt_str(source["chunk_id"]) or not _opt_str(source["origin_run_id"]):
        return False
    has_pair_fields = source_keys in {
        _GROUNDING_SOURCE_KEYS,
        _TYPED_GROUNDING_SOURCE_KEYS,
        _SEALED_GROUNDING_SOURCE_KEYS,
        _SEALED_TYPED_GROUNDING_SOURCE_KEYS,
    }
    has_typed_fields = source_keys in {
        _TYPED_GROUNDING_SOURCE_KEYS,
        _SEALED_TYPED_GROUNDING_SOURCE_KEYS,
    }
    has_seal_fields = source_keys in {
        _SEALED_LEGACY_GROUNDING_SOURCE_KEYS,
        _SEALED_GROUNDING_SOURCE_KEYS,
        _SEALED_TYPED_GROUNDING_SOURCE_KEYS,
    }
    if has_pair_fields:
        if not _opt_str(source["parse_run_id"]) or not _opt_str(source["projection_id"]):
            return False
        if (source["parse_run_id"] is None) != (source["projection_id"] is None):
            return False
    if has_typed_fields:
        if not _opt_str(source["retrieval_tier"]):
            return False
        if not _opt_str(source["lifecycle_identity"]) or not _opt_str(
            source["lifecycle_hash"]
        ):
            return False
        tier = source["retrieval_tier"]
        has_pair = source["parse_run_id"] is not None
        has_lifecycle = source["lifecycle_identity"] is not None
        if tier == "canonical":
            if not has_pair or has_lifecycle or source["lifecycle_hash"] is not None:
                return False
        elif tier in {"approved_derived", "seed"}:
            if has_pair or not has_lifecycle or source["lifecycle_hash"] is None:
                return False
        else:
            return False
    if has_seal_fields:
        from app.services.knowledge_source_projection_service import (
            RECEIPT_SEAL_VERSION,
        )

        if not _opt_str(source["evidence_text_hash"], max_chars=200):
            return False
        if source["receipt_seal_version"] != RECEIPT_SEAL_VERSION:
            return False
        seal = source["receipt_seal"]
        if not isinstance(seal, str) or not re.fullmatch(r"[0-9a-f]{64}", seal):
            return False
    if not _opt_str(source["excerpt"], max_chars=EXCERPT_MAX_CHARS):
        return False
    page_no = source["page_no"]
    if isinstance(page_no, bool) or not (page_no is None or isinstance(page_no, int)):
        return False
    if isinstance(page_no, int) and page_no <= 0:
        return False

    # Locator invariants of the minting path: a pinpoint kind must carry its
    # pinpoint, and a whole-document handle must not pretend to have one.
    if source["locator_kind"] == LOCATOR_KIND_CHUNK and source["chunk_id"] is None:
        return False
    if source["locator_kind"] == LOCATOR_KIND_PAGE and page_no is None:
        return False
    if source["locator_kind"] == LOCATOR_KIND_REFERENCE_FILE and (
        source["chunk_id"] is not None or page_no is not None or source["excerpt"] is not None
    ):
        return False
    return True


def validate_knowledge_grounding(value: Any) -> Optional[dict[str, Any]]:
    """Return `value` when it is exactly the frozen display payload, else None."""
    from app.services.knowledge_source_projection_service import (
        KNOWLEDGE_GROUNDING_SCOPES,
        KNOWLEDGE_GROUNDING_STATUSES,
        STATUS_USED,
    )

    if not isinstance(value, dict) or set(value.keys()) != _GROUNDING_TOP_KEYS:
        return None
    if value["status"] not in KNOWLEDGE_GROUNDING_STATUSES:
        return None
    if value["scope"] not in KNOWLEDGE_GROUNDING_SCOPES:
        return None
    sources = value["sources"]
    if not isinstance(sources, list):
        return None
    if any(not _valid_grounding_source(source) for source in sources):
        return None
    # The projection guarantees sources are the *adopted* ones, so a non-empty
    # source list and status=used imply each other.
    if bool(sources) != (value["status"] == STATUS_USED):
        return None
    return value


def _load_artifact_payload(artifact_json_raw: Optional[str]) -> Optional[dict[str, Any]]:
    if not artifact_json_raw:
        return None
    try:
        payload = json.loads(artifact_json_raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def merge_knowledge_grounding(
    artifact_json_raw: Optional[str], knowledge_grounding: Any
) -> Optional[str]:
    """Merge a valid frozen `knowledge_grounding` into an artifact_json string.

    Returns the new artifact_json (or the input unchanged when there is nothing
    valid to merge). Only the `knowledge_grounding` key is written — any real
    artifact already in the payload is preserved untouched. A row that has no
    artifact yet becomes a source-only payload.
    """
    grounding = validate_knowledge_grounding(knowledge_grounding)
    if grounding is None:
        return artifact_json_raw
    payload = _load_artifact_payload(artifact_json_raw)
    if payload is None and artifact_json_raw:
        # Unparseable/non-dict existing value: never clobber it.
        logger.warning("artifact_json not a JSON object, skipping knowledge_grounding merge")
        return artifact_json_raw
    merged = dict(payload or {})
    merged[KNOWLEDGE_GROUNDING_KEY] = grounding
    return json.dumps(merged, ensure_ascii=False)


def extract_knowledge_grounding(artifact_json_raw: Optional[str]) -> Optional[dict[str, Any]]:
    """Read back a valid frozen `knowledge_grounding` from artifact_json."""
    payload = _load_artifact_payload(artifact_json_raw)
    if payload is None:
        return None
    return validate_knowledge_grounding(payload.get(KNOWLEDGE_GROUNDING_KEY))


def artifact_json_has_artifact(artifact_json_raw: Optional[str]) -> bool:
    """False only for a payload that carries nothing but `knowledge_grounding`.

    Source-only metadata must never make the message look like it has an
    artifact. Every other payload keeps its historical truthiness.
    """
    if not artifact_json_raw:
        return False
    payload = _load_artifact_payload(artifact_json_raw)
    if payload is None:
        return True
    metadata_only_keys = {
        KNOWLEDGE_GROUNDING_KEY,
        "controlled_excerpt_publication",
        "composable_evidence_publications",
        "composable_evidence_completion",
        "composable_response_parts",
        "controlled_protocol_completion",
    }
    return not set(payload.keys()).issubset(metadata_only_keys)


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
