"""Resolve a persisted knowledge source (general run or chat message) to a file.

Why this module exists
----------------------
`trace_json.knowledge_grounding` tells a reader *which* documents an answer
adopted. Opening one of them is a different, higher-privilege act: it serves
document bytes. So this resolver never treats the projection as an authorization
token — the projection supplies a pointer and nothing else, and every step from
pointer to bytes is re-checked against live state:

1. The run must be readable by the caller (`general_runs` ACL).
2. The pointer must be a member of that run's own persisted, schema-valid
   grounding payload, matched on an **exact** `source_ref`. Zero matches and more
   than one match both fail — an ambiguous pointer names no single source.
   The entry must also carry a valid server HMAC seal; old unsealed entries are
   display-only, and any persisted-field substitution fails before byte access.
3. When the entry was inherited from another run (`origin_run_id`), that run's
   ACL is checked too, so a source cannot be laundered through a parent run.
4. The document must be in the caller's **currently** readable set — the ACL that
   holds at read time, not the one that held when the run executed.
5. The locator must still resolve exactly as it was served: a chunk id under the
   same document (and the same page when the receipt pinned one), or a page that
   still exists. When the served candidate carried an evidence hash, the live
   chunk/page must match it too. A stale locator means the document changed under
   the citation, and serving different bytes under an old citation is worse than
   refusing.

Only then is the backing file resolved, through the central storage resolver.
Every failure is closed (raise, never degrade), and no value this module returns
carries a filesystem path.

`resolve_chat_message_knowledge_source` serves the same act for a normal chat
answer. It swaps steps 1–3 for a narrower pointer test — the entry must be a
member of the grounding payload persisted on *that one* `chat_messages` row,
addressed by `session_id` **and** `message_id` together — and then reuses steps
4–5 verbatim. Session authorization is not its job: the API layer must have
already proven exact session ownership before this module is allowed to see a
session id at all. Nothing here reads document-context / DocumentGroundedAnswer
state; that route has its own resolver and its own policy.
"""
from __future__ import annotations

import hashlib
import logging
import mimetypes
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from app.core.database import fetch_one, loads_json
from app.core.storage import FileResolverError, StorageKeyError, require_local_path
from app.services.chat_artifact_service import (
    extract_knowledge_grounding,
    validate_knowledge_grounding,
)
from app.services.knowledge_source_projection_service import (
    LOCATOR_KIND_CHUNK,
    LOCATOR_KIND_FILE_UNIT,
    LOCATOR_KIND_PAGE,
    LOCATOR_KIND_REFERENCE_FILE,
    SOURCE_KIND_KB,
    verify_persisted_source_receipt_seal,
)
from app.services.library_access_service import resolve_readable_doc_ids
from app.services.object_access_policy import check_object_read_access

logger = logging.getLogger(__name__)

# Error codes. The API layer maps these to status codes; the split is
# deliberately coarse so a caller cannot probe existence through the difference
# between "this source is not yours" and "this source is not there".
ERR_RUN_NOT_FOUND = "KNOWLEDGE_SOURCE_RUN_NOT_FOUND"
ERR_RUN_ACCESS_DENIED = "KNOWLEDGE_SOURCE_RUN_ACCESS_DENIED"
ERR_MESSAGE_NOT_FOUND = "KNOWLEDGE_SOURCE_MESSAGE_NOT_FOUND"
ERR_SOURCE_NOT_FOUND = "KNOWLEDGE_SOURCE_NOT_FOUND"
ERR_SOURCE_ACCESS_DENIED = "KNOWLEDGE_SOURCE_ACCESS_DENIED"
ERR_SOURCE_UNAVAILABLE = "KNOWLEDGE_SOURCE_UNAVAILABLE"

PREVIEW_PDF = "pdf"
PREVIEW_DOWNLOAD = "download"

_PDF_CONTENT_TYPE = "application/pdf"
_DEFAULT_CONTENT_TYPE = "application/octet-stream"
_MAX_SOURCE_REF_CHARS = 120


@dataclass(frozen=True)
class ResolvedKnowledgeSource:
    """A verified source plus the one local path the caller is allowed to send.

    `file_path` is host-internal: `to_meta()` never includes it, so a metadata
    response cannot leak where the file lives.
    """

    source_ref: str
    document_id: str
    document_name: str
    original_name: str
    content_type: str
    preview_supported: str
    etag: str
    content_length: int
    file_path: Path
    # Host-internal backing identity for callers that must compare exact files.
    # These fields deliberately remain outside ``to_meta()``.
    file_id: str | None = None
    file_sha256: str | None = None
    file_unit_ordinal: int | None = None
    file_unit_excerpt: str | None = None
    citation_pointer: dict[str, Any] | None = None

    def to_meta(self) -> dict[str, Any]:
        """The exact public metadata shape. Seven keys, no path, no locator."""
        payload = {
            "source_kind": SOURCE_KIND_KB,
            "source_id": self.document_id,
            "original_name": self.original_name,
            "content_type": self.content_type,
            "preview_supported": self.preview_supported,
            "etag": self.etag,
            "content_length": self.content_length,
        }
        if self.file_unit_ordinal is not None:
            payload['file_unit_ordinal'] = self.file_unit_ordinal
            payload['file_unit_excerpt'] = self.file_unit_excerpt
        return payload


def resolve_general_run_knowledge_source(
    conn,
    *,
    run_id: str,
    source_ref: str,
    user_id: str,
    role: str,
) -> ResolvedKnowledgeSource:
    """Resolve `source_ref` of general run `run_id` to a verified backing file.

    Raises `ValueError` carrying one of the `ERR_*` codes on any failure. There is
    no partial success: either every check above passed, or nothing is returned.
    """
    clean_run_id = str(run_id or "").strip()
    clean_ref = str(source_ref or "").strip()
    if not clean_run_id:
        raise ValueError(ERR_RUN_NOT_FOUND)
    if not clean_ref or len(clean_ref) > _MAX_SOURCE_REF_CHARS:
        raise ValueError(ERR_SOURCE_NOT_FOUND)

    is_admin = role == "admin"

    _require_general_run_read_access(conn, run_id=clean_run_id, user_id=user_id, role=role)
    try:
        source, managed = _find_grounding_source(conn, run_id=clean_run_id, source_ref=clean_ref)
    except ValueError as exc:
        from app.services.workspace_material_binding import inherited_source_run

        # A workspace result can show a step's source; it opens through that
        # step's own run, receipt and material check.
        origin = (inherited_source_run(conn, clean_run_id, clean_ref, user_id=user_id)
                  if isinstance(exc, _WorkspaceSourceNotFound) else None)
        if not origin or origin[0] == clean_run_id:
            raise
        child_run_id, local_ref = origin
        resolved = resolve_general_run_knowledge_source(
            conn, run_id=child_run_id, source_ref=local_ref, user_id=user_id, role=role)
        return replace(resolved, source_ref=clean_ref)
    _require_receipt_seal(source)

    # An inherited entry is only openable if the run it came from is also
    # readable: the parent run's ACL must not widen the child's.
    origin_run_id = str(source.get("origin_run_id") or "").strip()
    if origin_run_id and origin_run_id != clean_run_id:
        try:
            _require_general_run_read_access(
                conn, run_id=origin_run_id, user_id=user_id, role=role
            )
        except ValueError:
            # Missing and forbidden collapse to one answer here: the caller must
            # not learn whether the origin run exists.
            raise ValueError(ERR_SOURCE_ACCESS_DENIED) from None

    from fastapi import HTTPException
    from app.services.workspace_material_binding import source_material

    try:
        bound_source = managed or source.get('sent_window') is not None or source.get('locator_kind') == LOCATOR_KIND_FILE_UNIT
        material = source_material(conn, origin_run_id or clean_run_id, source, user_id=user_id) if bound_source else None
        if managed and (material is None or origin_run_id != clean_run_id):
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
        if source.get('locator_kind') == LOCATOR_KIND_FILE_UNIT:
            if material is None:
                raise ValueError(ERR_SOURCE_UNAVAILABLE)
            content_length = material.path.stat().st_size
            return ResolvedKnowledgeSource(source_ref=clean_ref, document_id=material.file_id, document_name=material.name,
                original_name=material.name, content_type=mimetypes.guess_type(material.name)[0] or _DEFAULT_CONTENT_TYPE,
                preview_supported=PREVIEW_DOWNLOAD, file_path=material.path, content_length=content_length,
                etag=_etag(dict(file_sha256=material.file_sha256), source_ref=clean_ref, content_length=content_length),
                file_id=material.file_id, file_sha256=material.file_sha256, file_unit_ordinal=source['file_locator']['ordinal'],
                file_unit_excerpt=source['excerpt'])
        if source.get('sent_window') is not None and material is None:
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
    except HTTPException:
        raise ValueError(ERR_SOURCE_ACCESS_DENIED) from None
    except (ValueError, TypeError, KeyError, OSError):
        raise ValueError(ERR_SOURCE_UNAVAILABLE) from None

    resolved = resolve_live_knowledge_source_pointer(
        conn, source=source, source_ref=clean_ref, user_id=user_id, is_admin=is_admin
    )
    if material is not None and (resolved.file_id, resolved.file_sha256) != (material.file_id, material.file_sha256):
        raise ValueError(ERR_SOURCE_UNAVAILABLE)
    return resolved


def resolve_chat_message_knowledge_source(
    conn,
    session_id: str,
    message_id: str,
    source_ref: str,
    user_id: str,
    is_admin: bool,
) -> ResolvedKnowledgeSource:
    """Resolve `source_ref` of one normal chat message to a verified backing file.

    The caller **must** already have proven that `user_id` is the exact owner of
    `session_id` (`_require_session_owner`, not `_require_session_access`): this
    function performs no session authorization and would happily read any session
    id handed to it. It refuses everything else — a pointer is only honoured when
    the `(session_id, message_id)` pair names one row whose own schema-valid
    `artifact_json.knowledge_grounding` contains exactly one entry with this
    `source_ref`. No document id, chunk id or page from the request is accepted;
    the locator comes from the persisted receipt or the request fails.

    Raises `ValueError` carrying one of the `ERR_*` codes on any failure.
    """
    clean_session_id = str(session_id or "").strip()
    clean_message_id = str(message_id or "").strip()
    clean_ref = str(source_ref or "").strip()
    if not clean_session_id or not clean_message_id:
        raise ValueError(ERR_MESSAGE_NOT_FOUND)
    if not clean_ref or len(clean_ref) > _MAX_SOURCE_REF_CHARS:
        raise ValueError(ERR_SOURCE_NOT_FOUND)

    source = _find_chat_message_grounding_source(
        conn,
        session_id=clean_session_id,
        message_id=clean_message_id,
        source_ref=clean_ref,
    )
    _require_receipt_seal(source)
    return resolve_live_knowledge_source_pointer(
        conn, source=source, source_ref=clean_ref, user_id=user_id, is_admin=bool(is_admin)
    )


def resolve_live_knowledge_source_pointer(
    conn,
    *,
    source: dict[str, Any],
    source_ref: str,
    user_id: str,
    is_admin: bool,
) -> ResolvedKnowledgeSource:
    """Resolve one host-owned source pointer against current ACL and live state.

    Callers must supply a pointer produced by a trusted host retrieval or a
    separately verified persisted receipt. The helper never treats the pointer
    as authorization: it rechecks current document ACL, exact locator/lifecycle,
    evidence hash, active backing file, and local file availability.
    """
    document_id = str(source.get("document_id") or "").strip()
    if not document_id:
        raise ValueError(ERR_SOURCE_NOT_FOUND)
    if document_id not in set(
        resolve_readable_doc_ids(conn, user_id=user_id, is_admin=is_admin)
    ):
        raise ValueError(ERR_SOURCE_ACCESS_DENIED)

    doc_row = fetch_one(
        conn,
        """SELECT doc_id, doc_title, source_file_id, active_parse_run_id,
                  active_retrieval_projection_id,retrieval_tier,
                  lifecycle_identity,lifecycle_hash
             FROM kb_documents WHERE doc_id = %s""",
        (document_id,),
    )
    if not doc_row or str(doc_row.get("doc_id") or "") != document_id or not doc_row.get("source_file_id"):
        raise ValueError(ERR_SOURCE_UNAVAILABLE)

    _require_live_locator(
        conn, document_id=document_id, source=source, doc_row=doc_row
    )

    if source.get("parse_run_id"):
        file_row, file_path = resolve_parse_original(
            conn, document_id=document_id, parse_run_id=source["parse_run_id"]
        )
        if file_row["file_id"] != doc_row.get("source_file_id"):
            from app.services.object_access_policy import check_object_read_access
            if check_object_read_access(conn, table_name="files", id_column="file_id",
                                        id_value=file_row["file_id"], user_id=user_id,
                                        role="admin" if is_admin else "viewer"):
                raise ValueError(ERR_SOURCE_ACCESS_DENIED)
    else:
        file_row = _require_backing_file(conn, doc_row=doc_row)
        file_path = _require_local_file(file_row)

    original_name = _display_name(file_row, doc_row)
    content_type = (
        mimetypes.guess_type(str(file_row.get("original_name") or ""))[0]
        or mimetypes.guess_type(original_name)[0]
        or _DEFAULT_CONTENT_TYPE
    )
    content_length = file_path.stat().st_size

    return ResolvedKnowledgeSource(
        source_ref=source_ref,
        document_id=document_id,
        document_name=original_name,
        original_name=original_name,
        content_type=content_type,
        preview_supported=(
            PREVIEW_PDF if content_type == _PDF_CONTENT_TYPE else PREVIEW_DOWNLOAD
        ),
        etag=_etag(file_row, source_ref=source_ref, content_length=content_length),
        content_length=content_length,
        file_path=file_path,
        file_id=str(file_row.get("file_id") or "").strip() or None,
        file_sha256=str(file_row.get("file_sha256") or "").strip() or None,
        citation_pointer=dict(source),
    )


def _require_general_run_read_access(conn, *, run_id: str, user_id: str, role: str) -> None:
    acl_error = check_object_read_access(
        conn,
        table_name="general_runs",
        id_column="run_id",
        id_value=run_id,
        user_id=user_id,
        role=role,
        owner_column="user_id",
    )
    if acl_error == "not_found":
        raise ValueError(ERR_RUN_NOT_FOUND)
    if acl_error:
        raise ValueError(ERR_RUN_ACCESS_DENIED)


def _require_receipt_seal(source: dict[str, Any]) -> None:
    """Old receipts remain display-only; opening requires an intact server seal."""
    try:
        valid = verify_persisted_source_receipt_seal(source)
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise ValueError(ERR_SOURCE_UNAVAILABLE)


class _WorkspaceSourceNotFound(ValueError):
    """Not in a workspace-bound run's own grounding; its adapter may name the owning step run."""


def _find_grounding_source(conn, *, run_id: str, source_ref: str) -> tuple[dict[str, Any], bool]:
    """Return the one persisted grounding entry whose `source_ref` matches exactly.

    The selected entry must pass the frozen public schema. A malformed sibling
    cannot invalidate an independent source, and duplicate target IDs fail closed.
    """
    row = fetch_one(conn, "SELECT trace_json,skill_version_snapshot_json FROM general_runs WHERE run_id = %s", (run_id,))
    if not row:
        raise ValueError(ERR_RUN_NOT_FOUND)
    from app.services.workspace_material_binding import KEY

    snapshot = loads_json(row.get('skill_version_snapshot_json'), {}) or {}
    missing = _WorkspaceSourceNotFound if isinstance(snapshot, dict) and KEY in snapshot else ValueError
    payload = loads_json(row.get("trace_json"), None)
    if not isinstance(payload, dict):
        raise missing(ERR_SOURCE_NOT_FOUND)
    grounding = payload.get("knowledge_grounding")
    if not isinstance(grounding, dict) or not isinstance(grounding.get("sources"), list):
        raise missing(ERR_SOURCE_NOT_FOUND)
    matches = [
        entry
        for entry in grounding["sources"]
        if isinstance(entry, dict) and str(entry.get("source_ref") or "") == source_ref
    ]
    if len(matches) != 1 or validate_knowledge_grounding({**grounding, "sources": matches}) is None:
        # 0: not served by this run. >1: the pointer is ambiguous, and picking
        # one would mean the host chooses which document the answer cited.
        raise (missing if not matches else ValueError)(ERR_SOURCE_NOT_FOUND)
    return matches[0], KEY in snapshot


def _find_chat_message_grounding_source(
    conn, *, session_id: str, message_id: str, source_ref: str
) -> dict[str, Any]:
    """Return the one entry of *this* message's payload matching `source_ref`.

    The row is addressed by `message_id` **and** `session_id`, so a message id
    from another session resolves to nothing rather than to its own grounding —
    the owner check the API performed was for this session only. Only
    `artifact_json` is read: no other column of a chat message may influence
    whether a document can be served.
    """
    row = fetch_one(
        conn,
        "SELECT artifact_json FROM chat_messages WHERE message_id = %s AND session_id = %s",
        (message_id, session_id),
    )
    if not row:
        raise ValueError(ERR_MESSAGE_NOT_FOUND)
    grounding = extract_knowledge_grounding(row.get("artifact_json"))
    if grounding is None:
        # No grounding, unparseable artifact, or a payload that fails the frozen
        # schema — an answer that cannot display its sources cannot open them.
        raise ValueError(ERR_SOURCE_NOT_FOUND)
    matches = [
        entry
        for entry in grounding.get("sources") or ()
        if isinstance(entry, dict) and str(entry.get("source_ref") or "") == source_ref
    ]
    if len(matches) != 1:
        # 0: not cited by this message. >1: ambiguous, and choosing for the
        # reader would mean the host decides which document the answer cited.
        raise ValueError(ERR_SOURCE_NOT_FOUND)
    return matches[0]


def _pair_served(conn, document_id: str, doc_row: dict, parse_run_id: str, projection_id: str) -> bool:
    """The receipt's own version pair is the active one, or one that was active
    before a rebuild superseded it: answers keep opening what they cited."""
    from app.services.document_version_scope_service import was_live_projection
    return ((str(doc_row.get("active_parse_run_id") or "").strip() == parse_run_id
             and str(doc_row.get("active_retrieval_projection_id") or "").strip() == projection_id)
            or was_live_projection(conn, document_id, parse_run_id, projection_id))


def _require_live_locator(
    conn,
    *,
    document_id: str,
    source: dict[str, Any],
    doc_row: dict[str, Any],
) -> None:
    """Fail unless the served locator still exists under this exact document."""
    locator_kind = str(source.get("locator_kind") or "")
    chunk_id = str(source.get("chunk_id") or "").strip()
    parse_run_id = str(source.get("parse_run_id") or "").strip()
    projection_id = str(source.get("projection_id") or "").strip()
    retrieval_tier = str(source.get("retrieval_tier") or "").strip()
    lifecycle_identity = str(source.get("lifecycle_identity") or "").strip()
    lifecycle_hash = str(source.get("lifecycle_hash") or "").strip()
    evidence_text_hash = str(source.get("evidence_text_hash") or "").strip()
    page_no = source.get("page_no")
    page_no = None if isinstance(page_no, bool) or not isinstance(page_no, int) else page_no

    # Whole-file handles have no chunk/page, but still need a typed exact scope:
    # the HMAC proves what was persisted, while the scope proves which document
    # version was read.

    lifecycle_scope = retrieval_tier in {"approved_derived", "seed"}
    if lifecycle_scope:
        # Lifecycle evidence deliberately has no canonical pair. Tier, identity
        # and hash are one atomic scope; any missing/mixed/drifted value closes.
        if (
            parse_run_id
            or projection_id
            or not lifecycle_identity
            or not lifecycle_hash
        ):
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
        if (
            str(doc_row.get("retrieval_tier") or "").strip() != retrieval_tier
            or str(doc_row.get("lifecycle_identity") or "").strip()
            != lifecycle_identity
            or str(doc_row.get("lifecycle_hash") or "").strip() != lifecycle_hash
        ):
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
    else:
        # Persisted receipts created before projection-pair identity existed
        # remain displayable, but cannot open projected bytes. Never infer their
        # identity from whichever version happens to be active now.
        if retrieval_tier not in {"", "canonical"}:
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
        if (
            lifecycle_identity
            or lifecycle_hash
            or not parse_run_id
            or not projection_id
        ):
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
        if not _pair_served(conn, document_id, doc_row, parse_run_id, projection_id):
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
        if retrieval_tier == "canonical" and str(
            doc_row.get("retrieval_tier") or ""
        ).strip() != "canonical":
            raise ValueError(ERR_SOURCE_UNAVAILABLE)

    if locator_kind == LOCATOR_KIND_REFERENCE_FILE:
        return

    if locator_kind == LOCATOR_KIND_CHUNK:
        if not chunk_id:
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
        clauses = ["kb_chunk_id = %s", "doc_id = %s"]
        params: list[Any] = [chunk_id, document_id]
        if lifecycle_scope:
            clauses.extend(
                [
                    "retrieval_tier = %s",
                    "lifecycle_identity = %s",
                    "lifecycle_hash = %s",
                    "parse_run_id IS NULL",
                    "projection_id IS NULL",
                ]
            )
            params.extend([retrieval_tier, lifecycle_identity, lifecycle_hash])
        else:
            clauses.extend(["parse_run_id = %s", "projection_id = %s"])
            params.extend([parse_run_id, projection_id])
            if retrieval_tier == "canonical":
                clauses.append("retrieval_tier = %s")
                params.append("canonical")
        if page_no is not None:
            # The receipt pinned a page, so the chunk must still be on it.
            clauses.append("page_no = %s")
            params.append(page_no)
        if evidence_text_hash:
            clauses.append("evidence_text_hash = %s")
            params.append(evidence_text_hash)
        hit = fetch_one(
            conn,
            "SELECT evidence_text_hash FROM kb_chunks WHERE "
            + " AND ".join(clauses)
            + " LIMIT 1",
            tuple(params),
        )
        if not hit:
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
        return

    if locator_kind == LOCATOR_KIND_PAGE:
        if page_no is None:
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
        if lifecycle_scope:
            hash_clause = " AND evidence_text_hash = %s" if evidence_text_hash else ""
            params = [
                document_id,
                page_no,
                retrieval_tier,
                lifecycle_identity,
                lifecycle_hash,
            ]
            if evidence_text_hash:
                params.append(evidence_text_hash)
            hit = fetch_one(
                conn,
                """SELECT evidence_text_hash FROM kb_chunks
                    WHERE doc_id = %s AND page_no = %s
                      AND retrieval_tier = %s
                      AND lifecycle_identity = %s AND lifecycle_hash = %s
                      AND parse_run_id IS NULL AND projection_id IS NULL
                """ + hash_clause + " LIMIT 1",
                tuple(params),
            )
        else:
            tier_clause = (
                " AND retrieval_tier = %s"
                if retrieval_tier == "canonical"
                else ""
            )
            params = [document_id, page_no, parse_run_id, projection_id]
            if retrieval_tier == "canonical":
                params.append("canonical")
            hash_clause = " AND evidence_text_hash = %s" if evidence_text_hash else ""
            if evidence_text_hash:
                params.append(evidence_text_hash)
            hit = fetch_one(
                conn,
                """SELECT evidence_text_hash FROM kb_chunks
                    WHERE doc_id = %s AND page_no = %s
                      AND parse_run_id = %s AND projection_id = %s
                """ + tier_clause + hash_clause + " LIMIT 1",
                tuple(params),
            )
        if not hit:
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
        return

    raise ValueError(ERR_SOURCE_UNAVAILABLE)


def _require_backing_file(conn, *, doc_row: dict[str, Any]) -> dict[str, Any]:
    file_id = str(doc_row.get("source_file_id") or "").strip()
    if not file_id:
        raise ValueError(ERR_SOURCE_UNAVAILABLE)
    file_row = fetch_one(
        conn,
        "SELECT file_id, original_name, storage_backend, storage_key, stored_path, "
        "file_sha256, file_size_bytes, lifecycle_status FROM files WHERE file_id = %s",
        (file_id,),
    )
    if not file_row:
        raise ValueError(ERR_SOURCE_UNAVAILABLE)
    if str(file_row.get("lifecycle_status") or "") != "active":
        raise ValueError(ERR_SOURCE_UNAVAILABLE)
    return file_row


def resolve_parse_original(conn, *, document_id: str, parse_run_id: str):
    """Resolve the immutable original of an already authorized canonical pair."""
    run = fetch_one(conn, """SELECT source_file_id, source_file_sha256, document_ir_hash
        FROM document_parse_runs WHERE parse_run_id=%s AND source_document_id=%s
        AND parse_status='success'""", (parse_run_id, document_id))
    if not run or not run.get("document_ir_hash"):
        raise ValueError(ERR_SOURCE_UNAVAILABLE)
    row = _require_backing_file(conn, doc_row=run)
    expected = str(run.get("source_file_sha256") or "").removeprefix("sha256:")
    if not expected or str(row.get("file_sha256") or "").removeprefix("sha256:") != expected:
        raise ValueError(ERR_SOURCE_UNAVAILABLE)
    path = _require_local_file(row)
    try:
        with path.open("rb") as stream:
            digest = hashlib.sha256()
            for data in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(data)
        if digest.hexdigest() != expected:
            raise ValueError(ERR_SOURCE_UNAVAILABLE)
    except OSError as exc:
        raise ValueError(ERR_SOURCE_UNAVAILABLE) from exc
    return row, path


def _require_local_file(file_row: dict[str, Any]) -> Path:
    """Resolve through the central storage resolver; never build a path by hand."""
    try:
        path = require_local_path(file_row)
    except (FileNotFoundError, FileResolverError, StorageKeyError, ValueError) as exc:
        logger.warning("knowledge source backing file unresolvable", exc_info=exc)
        raise ValueError(ERR_SOURCE_UNAVAILABLE) from exc
    if not path.is_file():
        raise ValueError(ERR_SOURCE_UNAVAILABLE)
    return path


def _display_name(file_row: dict[str, Any], doc_row: dict[str, Any]) -> str:
    """A user-facing name that cannot carry a path.

    `storage_key`/`stored_path` are deliberately *not* used as fallbacks: their
    basenames are storage-layer names, and the document title is both safer and
    more meaningful to the reader.
    """
    original_name = Path(str(file_row.get("original_name") or "").strip()).name
    document_name = Path(str(doc_row.get("doc_title") or "").strip()).name
    if document_name and document_name not in {".", ".."}:
        # Keep the live KB title authoritative while retaining the backing
        # format when a title-only rename omitted the extension.
        if not Path(document_name).suffix and original_name not in {"", ".", ".."}:
            document_name += Path(original_name).suffix
        return document_name
    if original_name and original_name not in {".", ".."}:
        return original_name
    return "document"


def _etag(file_row: dict[str, Any], *, source_ref: str, content_length: int) -> str:
    """`"kb-<source_ref>-<12 hex>"`, matching the review preview etag convention.

    The fallback token hashes the file's identity and size rather than its path,
    so an etag can never carry storage layout either.
    """
    digest = str(file_row.get("file_sha256") or "").strip()
    if digest:
        token = digest[:12]
    else:
        file_id = str(file_row.get("file_id") or "").strip()
        token = hashlib.sha256(f"{file_id}:{content_length}".encode("utf-8")).hexdigest()[:12]
    return f'"{SOURCE_KIND_KB}-{source_ref}-{token}"'
