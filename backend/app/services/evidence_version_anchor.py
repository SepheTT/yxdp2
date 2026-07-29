"""Evidence parse-version anchoring (D11).

Every KB evidence row records the exact parse run its chunk came from, so a
later reparse cannot silently move a finding onto different text, and a preview
of an existing finding keeps resolving the version it was written against.

Fail-closed rules enforced here:

* if a canonical KB evidence carries both `kb_chunk_id` and `source_chunk_id`
  they must be equal — two different ids mean the writer renumbered a chunk;
* preview of a canonical evidence must match on `source_parse_run_id`; a
  legacy row that has no parse run reads by id alone and is never guessed onto
  a canonical version.
"""
from __future__ import annotations

from typing import Any

KB_SOURCE_SCOPES = frozenset({"kb", "knowledge_base"})
KB_SOURCE_KINDS = frozenset({"kb", "kb_chunk", "kb_doc", "knowledge_base"})


class EvidenceVersionConflict(ValueError):
    """The evidence carries two different chunk identities (D11 fail-closed)."""


def _text(value: Any) -> str:
    return str(value or "").strip()


def is_kb_evidence(evidence: dict[str, Any]) -> bool:
    scope = _text(evidence.get("source_scope")).lower()
    kind = _text(evidence.get("source_kind")).lower()
    return scope in KB_SOURCE_SCOPES or kind in KB_SOURCE_KINDS


def resolve_source_parse_run_id(evidence: dict[str, Any]) -> str | None:
    """Pick the parse run a retrieval hit came from.

    Retrieval hits carry the version as `run_id` (PG/Qdrant payload) or
    `parse_run_id` (graph/local reads); an already-anchored evidence carries
    `source_parse_run_id`. Non-KB scopes never anchor a parse run.
    """
    explicit = _text(evidence.get("source_parse_run_id"))
    if explicit:
        return explicit
    if not is_kb_evidence(evidence):
        return None
    for key in ("parse_run_id", "run_id"):
        value = _text(evidence.get(key))
        if value:
            return value
    provenance = evidence.get("provenance") if isinstance(evidence.get("provenance"), dict) else {}
    return _text(provenance.get("source_parse_run_id")) or None


def assert_chunk_identity_consistent(evidence: dict[str, Any]) -> None:
    """`kb_chunk_id` and `source_chunk_id` must agree for canonical KB evidence."""
    kb_chunk_id = _text(evidence.get("kb_chunk_id"))
    source_chunk_id = _text(evidence.get("source_chunk_id"))
    if kb_chunk_id and source_chunk_id and kb_chunk_id != source_chunk_id:
        raise EvidenceVersionConflict(
            f"kb_chunk_id_source_chunk_id_mismatch:{kb_chunk_id}!={source_chunk_id}"
        )


def version_provenance(evidence: dict[str, Any]) -> dict[str, Any]:
    """The D11 provenance block merged into provenance_json / evidence_payload."""
    parse_run_id = resolve_source_parse_run_id(evidence)
    if not parse_run_id:
        return {}
    return {
        key: value
        for key, value in {
            "source_document_id": _text(evidence.get("source_id")) or _text(evidence.get("doc_id")) or None,
            "source_file_id": _text(evidence.get("file_id")) or _text(evidence.get("source_file_id")) or None,
            "source_file_sha256": _text(evidence.get("source_file_sha256")) or None,
            "source_parse_run_id": parse_run_id,
            "source_chunk_id": (
                _text(evidence.get("source_chunk_id")) or _text(evidence.get("chunk_id")) or None
            ),
            "document_ir_hash": _text(evidence.get("document_ir_hash")) or None,
            "page_no": evidence.get("page_no"),
            "paragraph_id": _text(evidence.get("paragraph_id")) or None,
        }.items()
        if value is not None
    }


def merge_provenance(existing: Any, evidence: dict[str, Any]) -> dict[str, Any]:
    """Add the version anchor to whatever provenance the writer already built."""
    base: dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
    anchor = version_provenance(evidence)
    if anchor:
        base.update(anchor)
    return base


def anchored_values(evidence: dict[str, Any]) -> tuple[str | None, dict[str, Any]]:
    """Convenience for writers: `(source_parse_run_id, provenance_anchor)`."""
    assert_chunk_identity_consistent(evidence)
    return resolve_source_parse_run_id(evidence), version_provenance(evidence)


def preview_version_matches(
    *,
    evidence_parse_run_id: str | None,
    chunk_parse_run_id: str | None,
) -> bool:
    """Preview gate: exact version when anchored, legacy-id-only otherwise.

    An evidence with no anchor is a legacy row and may resolve to a chunk with
    any version, but an anchored evidence must land on exactly its own version —
    never on whatever version happens to be active now.
    """
    anchor = _text(evidence_parse_run_id)
    if not anchor:
        return True
    return anchor == _text(chunk_parse_run_id)
