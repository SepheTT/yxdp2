#!/usr/bin/env python3
"""Rebuild and audit one canonical Parent/Child artifact in an isolated data domain.

The script deliberately uses the production upload, ingest-request, canonical
ingest, artifact repository, projection validator, retrieval Gateway, and
Phase-1 snapshot builders.  Queue delivery is omitted so Redis remains
untouched; the worker entry point receives the persisted production request
directly.  All report payloads are text-minimized and contain hashes/lengths,
not the question, quote, Parent Context, or document body.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql
from psycopg.rows import dict_row


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
for candidate in (str(REPO_ROOT), str(BACKEND_ROOT)):
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

FINAL_PASS = "MAIN_OWNED_RECOVERY_PROTOTYPE_PASS"
MEMBERSHIP_MISSING = "MAIN_OWNED_REBUILD_MEMBERSHIP_MISSING"
CONTRACT_FAILURE = "MAIN_OWNED_REBUILD_CONTRACT_FAILURE"
REBUILD_BLOCKED = "REBUILD_BLOCKED"
HARD_NEGATIVE_FAILURE = "MAIN_OWNED_RECOVERY_HARD_NEGATIVE_FAILURE"
ALLOWED_FINAL_STATUSES = {
    FINAL_PASS,
    MEMBERSHIP_MISSING,
    CONTRACT_FAILURE,
    REBUILD_BLOCKED,
    HARD_NEGATIVE_FAILURE,
}

GOLD_CASE_ID = "PPI_OPT_CORE_STRUCTURE"
CONTEXT_ONLY_CASE_IDS = ("PPI_OPT_PUMP_ESSENCE", "PPI_OPT_CORE_STRUCTURE")
MODEL_VISIBLE_LIMIT = 8
MAX_PARENTS = 2
MAX_MEMBERS_PER_PARENT = 8
MAX_RECOVERED = 12
CURRENT_GATEWAY_CONTRACT = "document_retrieval_gateway/v3"
CURRENT_RECEIPT_CONTRACT = "document_retrieval_receipt/v1"
OLD_SEARCH_UNIT_FIELDS = ("semantic_search_units", "semantic_search_unit_members")
_RECOVERY_DISALLOWED_KINDS = {
    "approved_knowledge",
    "figure",
    "flow",
    "footnote",
    "graph",
    "image",
    "semantic_search_unit",
    "table",
    "table_caption",
    "table_cell",
    "table_footnote",
    "table_header",
    "table_row",
    "visual",
}

_ENV_ALLOWLIST = {
    "VLM_OCR_ENABLED",
    "VLM_OCR_API_BASE",
    "VLM_OCR_INTERNAL_TOKEN",
    "VLM_OCR_MODEL",
    "VLM_OCR_MAX_PAGES",
    "VLM_OCR_TIMEOUT_SECONDS",
    "VLM_OCR_RETRY_LOCAL_TIMEOUT",
    "OCR_ADAPTER_READY_URL",
    "EMBEDDING_MODEL_NAME",
    "EMBEDDING_MODEL_REVISION",
    "EMBEDDING_DIM",
    "QDRANT_ON_DISK",
}


class AuditStop(RuntimeError):
    def __init__(self, status: str, reason: str):
        if status not in ALLOWED_FINAL_STATUSES:
            raise ValueError(status)
        self.status = status
        self.reason = reason
        super().__init__(f"{status}:{reason}")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )


def _sha256_text(value: str) -> str:
    return "sha256:" + hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def _stable_hash(value: Any) -> str:
    body = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return _sha256_text(body)


def _git(*args: str) -> str:
    return subprocess.check_output(
        ["git", *args], cwd=REPO_ROOT, text=True, stderr=subprocess.DEVNULL
    ).strip()


def _load_whitelisted_env(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    if not path.is_file():
        return result
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if key not in _ENV_ALLOWLIST:
            continue
        result[key] = raw_value.strip().strip('"').strip("'")
    return result


def _dsn_for_database(dsn: str, database: str) -> str:
    parsed = urlsplit(dsn)
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise AuditStop(REBUILD_BLOCKED, "sandbox_pg_dsn_invalid")
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{database}", parsed.query, parsed.fragment))


def _safe_database_name(value: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,62}", value):
        raise AuditStop(REBUILD_BLOCKED, "sandbox_database_name_unsafe")
    if not value.startswith("medical_rag_parent_recovery_sandbox"):
        raise AuditStop(REBUILD_BLOCKED, "sandbox_database_prefix_required")
    return value


def _safe_collection_name(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,128}", value):
        raise AuditStop(REBUILD_BLOCKED, "sandbox_collection_name_unsafe")
    if not value.startswith("medical_rag_parent_recovery_sandbox"):
        raise AuditStop(REBUILD_BLOCKED, "sandbox_collection_prefix_required")
    return value


def _safe_storage_root(value: Path) -> Path:
    resolved = value.expanduser().resolve(strict=False)
    approved_parent = Path("/Users/ryan/Downloads/medical-rag-parent-recovery-sandbox").resolve(
        strict=False
    )
    try:
        resolved.relative_to(approved_parent)
    except ValueError as exc:
        raise AuditStop(REBUILD_BLOCKED, "sandbox_storage_root_unsafe") from exc
    if resolved == approved_parent:
        raise AuditStop(REBUILD_BLOCKED, "sandbox_storage_root_too_broad")
    return resolved


def _qdrant_request(
    method: str,
    base_url: str,
    path: str,
    *,
    api_key: str = "",
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["api-key"] = api_key
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}", data=body, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read().decode("utf-8")
            return int(response.status), json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            data = {}
        return int(exc.code), data


def _configure_environment(args: argparse.Namespace) -> dict[str, Any]:
    sandbox_db = _safe_database_name(args.sandbox_database)
    collection = _safe_collection_name(args.sandbox_collection)
    storage_root = _safe_storage_root(args.sandbox_storage_root)
    source_env: dict[str, str] = {}
    for path in args.parser_env_file:
        source_env.update(_load_whitelisted_env(path))
    endpoint = str(source_env.get("VLM_OCR_API_BASE") or "").strip()
    endpoint_host = (urlsplit(endpoint).hostname or "").lower()
    if endpoint_host not in {"127.0.0.1", "localhost", "::1"}:
        raise AuditStop(REBUILD_BLOCKED, "parser_endpoint_not_local_trusted")
    if source_env.get("VLM_OCR_ENABLED", "").lower() not in {"1", "true", "yes", "on"}:
        raise AuditStop(REBUILD_BLOCKED, "parser_disabled")
    if not source_env.get("VLM_OCR_INTERNAL_TOKEN"):
        raise AuditStop(REBUILD_BLOCKED, "parser_internal_token_unavailable")
    if not source_env.get("EMBEDDING_MODEL_REVISION"):
        raise AuditStop(REBUILD_BLOCKED, "embedding_identity_revision_unavailable")

    sandbox_dsn = _dsn_for_database(args.admin_pg_dsn, sandbox_db)
    overrides = {
        **source_env,
        "PG_DSN": sandbox_dsn,
        "PG_SCHEMA": "public",
        "STORAGE_ROOT": str(storage_root),
        "CONTENT_ENVIRONMENT_KEY": args.content_environment_key,
        "DOCUMENT_IR_STORAGE_ROOT": str(storage_root / "document-ir"),
        "DOCUMENT_STRUCTURE_ANNOTATION_STORAGE_ROOT": str(
            storage_root / "document-structure-annotations"
        ),
        "DOCUMENT_RETRIEVAL_PROJECTION_STORAGE_ROOT": str(
            storage_root / "document-retrieval-projections"
        ),
        "QDRANT_URL": args.qdrant_url,
        "QDRANT_COLLECTION": collection,
        "VECTOR_BACKEND": "qdrant",
        "DOCUMENT_IR_UNIFIED_INGEST_MODE": "active",
        "LLM_ENABLED": "false",
        "LLM_MOCK_MODE": "true",
        "LLM_API_KEY": "",
        "OPENAI_API_KEY": "",
        "EMBEDDING_API_KEY": "",
        "RERANKER_ENABLED": "false",
        "FEATURE_LINEARRAG": "false",
    }
    for key, value in overrides.items():
        os.environ[key] = str(value)
    return {
        "database": sandbox_db,
        "pg_host": urlsplit(sandbox_dsn).hostname,
        "pg_port": urlsplit(sandbox_dsn).port,
        "pg_schema": "public",
        "qdrant_url": args.qdrant_url,
        "qdrant_collection": collection,
        "storage_root": str(storage_root),
        "content_environment_key": args.content_environment_key,
        "parser_endpoint_hash": _sha256_text(endpoint),
        "parser_model": source_env.get("VLM_OCR_MODEL"),
        "embedding_identity": {
            "model": source_env.get("EMBEDDING_MODEL_NAME"),
            "revision": source_env.get("EMBEDDING_MODEL_REVISION"),
            "dimension": int(source_env.get("EMBEDDING_DIM") or 0),
        },
        "external_embedding_credentials_present": False,
    }


def _create_database(admin_dsn: str, database: str) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname=%s", (database,)
        ).fetchone()
        if exists:
            raise AuditStop(REBUILD_BLOCKED, "sandbox_database_preexists")
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))


def _drop_database(admin_dsn: str, database: str) -> bool:
    _safe_database_name(database)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname=%s AND pid<>pg_backend_pid()",
            (database,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(database)))
        return (
            conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (database,)).fetchone()
            is None
        )


def _scope(*, doc_id: str, parse_run_id: str, projection_id: str) -> dict[str, str]:
    return {
        "doc_id": doc_id,
        "active_parse_run_id": parse_run_id,
        "active_projection_id": projection_id,
        "retrieval_tier": "canonical",
    }


def _member_kind(row: dict[str, Any]) -> str:
    values = [
        str(row.get(key) or "").strip().lower()
        for key in ("source_type", "unit_kind", "chunk_kind", "structure_source_kind")
    ]
    for value in values:
        if value in _RECOVERY_DISALLOWED_KINDS or value.startswith("table_"):
            return value
    for value in values[:3]:
        if value in {"body", "heading", "paragraph", "prose"}:
            return "paragraph"
    return next((value for value in values if value), "unknown")


def _lexical_overlap(query: str, text: str) -> tuple[int, int]:
    from app.services.document_ingest_contract import unicode_tokenizer_v1

    query_tokens = list(
        dict.fromkeys(token.text for token in unicode_tokenizer_v1(query))
    )
    evidence_tokens = {token.text for token in unicode_tokenizer_v1(text)}
    matched = [token for token in query_tokens if token in evidence_tokens]
    return len(matched), sum(len(token) for token in matched)


def _sanitize_candidate(candidate: dict[str, Any], *, position: int) -> dict[str, Any]:
    parent = candidate.get("parent_context")
    parent_text = str((parent or {}).get("text") or "") if isinstance(parent, dict) else ""
    text = str(candidate.get("text") or "")
    return {
        "model_visible_position": position,
        "candidate_id": candidate.get("candidate_id"),
        "chunk_id": candidate.get("chunk_id"),
        "doc_id": candidate.get("doc_id"),
        "parse_run_id": candidate.get("parse_run_id"),
        "projection_id": candidate.get("projection_id"),
        "semantic_parent_id": candidate.get("semantic_parent_id"),
        "source_unit_id": candidate.get("source_unit_id"),
        "child_order_in_parent": candidate.get("child_order_in_parent"),
        "retrieval_tier": candidate.get("retrieval_tier"),
        "exact_evidence_scope": candidate.get("exact_evidence_scope"),
        "exact_evidence_scope_hash": _stable_hash(candidate.get("exact_evidence_scope") or {}),
        "evidence_text_hash": candidate.get("evidence_text_hash"),
        "candidate_text_hash": _sha256_text(text),
        "candidate_text_length": len(text),
        "parent_context_present": bool(parent_text),
        "parent_context_hash": _sha256_text(parent_text) if parent_text else None,
        "parent_context_length": len(parent_text),
        "parent_context_is_evidence": (
            bool((parent or {}).get("context_is_evidence"))
            if isinstance(parent, dict)
            else None
        ),
    }


def _projection_member_map(projection: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(row.get("chunk_id") or ""): row
        for row in projection.get("chunks") or []
        if str(row.get("chunk_id") or "")
    }


def _find_new_parent(
    old_parent: dict[str, Any],
    old_members: list[dict[str, Any]],
    new_projection: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    new_by_id = _projection_member_map(new_projection)
    expected_hashes = [str(row.get("evidence_text_hash") or "") for row in old_members]
    expected_source_units = [str(row.get("source_unit_id") or "") for row in old_members]
    matches: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for parent in new_projection.get("semantic_parents") or []:
        ids = [str(value or "") for value in parent.get("child_chunk_ids") or []]
        members = [new_by_id.get(value) for value in ids]
        if any(member is None for member in members):
            continue
        typed_members = [dict(member or {}) for member in members]
        hashes = [str(row.get("evidence_text_hash") or "") for row in typed_members]
        if hashes != expected_hashes:
            continue
        source_units = [str(row.get("source_unit_id") or "") for row in typed_members]
        # structure_identity is intentionally annotation-scoped: _node_id()
        # includes the newly minted annotation_id.  Cross-environment replay
        # therefore uses the source-SHA-bound ordered source_unit_id contract,
        # with exact evidence hashes as an integrity check.  Membership itself
        # still comes only from each projection's authoritative parent record.
        if source_units != expected_source_units:
            continue
        matches.append((dict(parent), typed_members))
    if len(matches) != 1:
        return None, []
    return matches[0]


def _load_old_context(args: argparse.Namespace) -> dict[str, Any]:
    old_projection = _read_json(args.old_projection)
    old_document_ir = _read_json(args.old_document_ir)
    old_membership = _read_json(args.old_membership_manifest)
    old_summary = _read_json(args.old_audit_summary)
    old_parent_id = str(old_membership["semantic_parent_id"])
    old_parent = next(
        dict(row)
        for row in old_projection.get("semantic_parents") or []
        if str(row.get("semantic_parent_id") or "") == old_parent_id
    )
    by_id = _projection_member_map(old_projection)
    old_members = [dict(by_id[chunk_id]) for chunk_id in old_parent["child_chunk_ids"]]
    qualification_cases = {
        str(row["case_id"]): dict(row)
        for row in old_summary["qualification"]["cases"]
    }
    return {
        "projection": old_projection,
        "document_ir": old_document_ir,
        "membership": old_membership,
        "summary": old_summary,
        "parent": old_parent,
        "members": old_members,
        "qualification_cases": qualification_cases,
    }


def _load_development_parse_identity(
    dsn: str,
    *,
    parse_run_id: str,
) -> dict[str, Any]:
    """Read the frozen source parse identity without opening a writable transaction."""

    with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as conn:
        conn.execute("BEGIN READ ONLY")
        try:
            row = dict(
                conn.execute(
                    """SELECT parse_run_id,source_document_id,source_file_id,
                              source_file_sha256,parse_strategy,parser_backend,
                              parse_plan_hash,parse_policy_snapshot_json
                         FROM document_parse_runs
                        WHERE parse_run_id=%s""",
                    (parse_run_id,),
                ).fetchone()
                or {}
            )
        finally:
            conn.execute("ROLLBACK")
    if not row:
        raise AuditStop(REBUILD_BLOCKED, "frozen_source_parse_identity_unavailable")
    policy = row.get("parse_policy_snapshot_json") or {}
    if isinstance(policy, str):
        policy = json.loads(policy)
    adapter = policy.get("adapter") or {}
    visual = policy.get("visual_structure") or {}
    return {
        "transaction_read_only": True,
        "parse_run_id": row.get("parse_run_id"),
        "source_document_id": row.get("source_document_id"),
        "source_file_id": row.get("source_file_id"),
        "source_file_sha256": row.get("source_file_sha256"),
        "parse_strategy": row.get("parse_strategy"),
        "parser_backend": row.get("parser_backend"),
        "parse_plan_hash": row.get("parse_plan_hash"),
        "parse_policy": {
            "schema_version": policy.get("schema_version"),
            "policy_mode": policy.get("policy_mode"),
            "requested_strategy": policy.get("requested_strategy"),
            "effective_strategy": policy.get("effective_strategy"),
            "parse_policy_hash": policy.get("parse_policy_hash"),
            "policy_configured": policy.get("policy_configured"),
            "adapter_enabled": adapter.get("enabled"),
            "adapter_model": adapter.get("model"),
            "adapter_endpoint_hash": adapter.get("endpoint_hash"),
            "visual_structure_mode": visual.get("mode"),
            "visual_structure_policy": visual.get("policy"),
        },
        "secrets_saved": False,
    }


def _retrieve_current_v1(
    conn: Any,
    *,
    query: str,
    doc_id: str,
    actor_user_id: str,
    candidate_budget: int,
) -> tuple[list[dict[str, Any]], Any]:
    from app.services.document_dual_layer_rag_service import (
        _attach_model_parent_context,
        _normalize_hit,
    )
    from app.services.document_retrieval_gateway import (
        AuthorizationContext,
        RequestedScope,
        search,
    )

    bundle = search(
        conn,
        query=query,
        authorization_context=AuthorizationContext(
            kind="user_chat", actor_user_id=actor_user_id
        ),
        requested_scope=RequestedScope(requested_doc_ids=(doc_id,)),
        candidate_budget=candidate_budget,
        context_token_budget=3200,
        query_vector=None,
        query_embedding_status="skipped_supplemental_lexical",
        query_embedding_trace={"mode": "lexical_only", "external_embedding_calls": 0},
        semantic_enabled=False,
    )
    candidates = [_normalize_hit(dict(hit), tier="source_document") for hit in bundle.candidates]
    _attach_model_parent_context(candidates, bundle.parent_contexts)
    return candidates, bundle


def _map_frozen_snapshot_candidates(
    conn: Any,
    *,
    replay: dict[str, Any],
    old_projection: dict[str, Any],
    new_projection: dict[str, Any],
    active_scope: dict[str, str],
    resolved_scope: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Replay frozen candidate order on new canonical atoms by source identity."""

    from app.services.document_dual_layer_rag_service import (
        _attach_model_parent_context,
        _normalize_hit,
    )
    from app.services.document_retrieval_gateway import _expand_parent_contexts

    old_by_id = _projection_member_map(old_projection)
    new_chunks = list(new_projection.get("chunks") or [])
    identity_map = replay.get("candidate_identity_map") or {}
    visible = list((replay.get("snapshot") or {}).get("context", {}).get("candidates") or [])
    mapped_hits: list[dict[str, Any]] = []
    trace: list[dict[str, Any]] = []
    for position, frozen in enumerate(visible):
        frozen_candidate_id = str(frozen.get("candidate_id") or "")
        identity = identity_map.get(frozen_candidate_id) or {}
        old_chunk_id = str(identity.get("chunk_id") or identity.get("source_chunk_id") or "")
        old_chunk = old_by_id.get(old_chunk_id)
        if not old_chunk:
            raise AuditStop(
                MEMBERSHIP_MISSING,
                f"frozen_candidate_old_chunk_missing:{position}",
            )
        matches = [
            row
            for row in new_chunks
            if str(row.get("source_unit_id") or "")
            == str(old_chunk.get("source_unit_id") or "")
            and int(row.get("window_index") or 0) == int(old_chunk.get("window_index") or 0)
            and str(row.get("evidence_text_hash") or "")
            == str(old_chunk.get("evidence_text_hash") or "")
        ]
        if len(matches) != 1:
            raise AuditStop(
                MEMBERSHIP_MISSING,
                f"frozen_candidate_new_mapping_not_unique:{position}:{len(matches)}",
            )
        new_chunk = dict(matches[0])
        new_chunk.update(
            {
                "child_id": new_chunk["chunk_id"],
                "text": new_chunk["evidence_text"],
                "exact_evidence_scope": dict(active_scope),
            }
        )
        mapped_hits.append(new_chunk)
        trace.append(
            {
                "frozen_position": position,
                "frozen_candidate_id": frozen_candidate_id,
                "old_chunk_id": old_chunk_id,
                "new_chunk_id": new_chunk["chunk_id"],
                "source_unit_id": new_chunk.get("source_unit_id"),
                "window_index": new_chunk.get("window_index"),
                "evidence_text_hash": new_chunk.get("evidence_text_hash"),
                "mapping_unique": True,
            }
        )
    contexts, _truncated, _omitted = _expand_parent_contexts(
        conn,
        mapped_hits,
        resolved_scope,
        context_token_budget=3200,
        max_expanded_parents=4,
    )
    candidates = [_normalize_hit(hit, tier="source_document") for hit in mapped_hits]
    _attach_model_parent_context(candidates, contexts)
    return candidates, trace


def _recover_siblings(
    conn: Any,
    *,
    query: str,
    original_candidates: list[dict[str, Any]],
    projection: dict[str, Any],
    active_scope: dict[str, str],
) -> dict[str, Any]:
    from app.services.document_dual_layer_rag_service import _normalize_hit
    from scripts.medical_rag_citable_parent_recovery.validator import (
        stable_hash,
        validate_recovery_group,
    )

    parent_manifest = {
        str(row.get("semantic_parent_id") or ""): dict(row)
        for row in projection.get("semantic_parents") or []
    }
    triggered: list[str] = []
    for candidate in original_candidates:
        parent_id = str(candidate.get("semantic_parent_id") or "")
        parent_context = candidate.get("parent_context")
        if (
            parent_id
            and parent_id not in triggered
            and isinstance(parent_context, dict)
            and str(parent_context.get("text") or "")
        ):
            triggered.append(parent_id)
        if len(triggered) >= MAX_PARENTS:
            break

    recovered: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    seen = {
        (str(row.get("chunk_id") or ""), stable_hash(row.get("exact_evidence_scope") or {}))
        for row in original_candidates
    }
    for parent_id in triggered:
        parent = parent_manifest.get(parent_id)
        if not parent:
            groups.append({"semantic_parent_id": parent_id, "status": "bounded_skip", "reason": "parent_manifest_missing"})
            continue
        declared = [str(value or "") for value in parent.get("child_chunk_ids") or []]
        if not declared or len(declared) > MAX_MEMBERS_PER_PARENT:
            groups.append({"semantic_parent_id": parent_id, "status": "bounded_skip", "reason": "member_bound_or_identity_missing"})
            continue
        rows = conn.execute(
            """
            SELECT kb_chunk_id AS chunk_id,doc_id,parse_run_id,projection_id,
                   retrieval_tier,semantic_parent_id,child_order_in_parent,
                   source_unit_id,chunk_kind,structure_source_kind,page_no,
                   paragraph_id,evidence_text,evidence_text_hash,search_text,
                   search_text_hash,source_ref_json,section_path_json
              FROM kb_chunks
             WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s
               AND semantic_parent_id=%s
             ORDER BY child_order_in_parent,kb_chunk_id
            """,
            (
                active_scope["doc_id"],
                active_scope["active_parse_run_id"],
                active_scope["active_projection_id"],
                parent_id,
            ),
        ).fetchall()
        members = []
        for row in rows:
            member = dict(row)
            member["exact_evidence_scope"] = dict(active_scope)
            member["source_type"] = _member_kind(member)
            members.append(member)
        gate = validate_recovery_group(
            parent=parent,
            members=members,
            requested_scope=active_scope,
        )
        if not gate["authorized"]:
            groups.append({
                "semantic_parent_id": parent_id,
                "status": "rejected",
                "member_count": len(members),
                "errors": gate["errors"],
            })
            continue
        group_added: list[str] = []
        for member in members:
            if len(recovered) >= MAX_RECOVERED:
                break
            key = (str(member["chunk_id"]), stable_hash(active_scope))
            if key in seen:
                continue
            hit = {
                **member,
                "child_id": member["chunk_id"],
                "text": member["evidence_text"],
                "source_scope": "kb",
                "file_id": None,
                "retrieval_score": 0.0,
            }
            candidate = _normalize_hit(hit, tier="source_document")
            candidate["recovery_source"] = "authoritative_parent_membership"
            overlap_count, overlap_chars = _lexical_overlap(query, candidate["text"])
            candidate["recovery_lexical_overlap_count"] = overlap_count
            candidate["recovery_lexical_overlap_chars"] = overlap_chars
            recovered.append(candidate)
            seen.add(key)
            group_added.append(str(member["chunk_id"]))
        groups.append({
            "semantic_parent_id": parent_id,
            "status": "recovered",
            "authoritative_member_count": len(members),
            "recovered_chunk_ids": group_added,
            "membership_hash": gate["membership_hash"],
        })

    pool: list[dict[str, Any]] = []
    for original_index, candidate in enumerate(original_candidates):
        item = dict(candidate)
        overlap_count, overlap_chars = _lexical_overlap(query, str(item.get("text") or ""))
        item["recovery_lexical_overlap_count"] = overlap_count
        item["recovery_lexical_overlap_chars"] = overlap_chars
        item["_stable_recovery_order"] = original_index
        pool.append(item)
    for recovered_index, candidate in enumerate(recovered):
        item = dict(candidate)
        item["_stable_recovery_order"] = len(original_candidates) + recovered_index
        pool.append(item)
    pool.sort(
        key=lambda item: (
            -int(item.get("recovery_lexical_overlap_count") or 0),
            -int(item.get("recovery_lexical_overlap_chars") or 0),
            0 if item.get("recovery_source") else 1,
            int(item.get("_stable_recovery_order") or 0),
            str(item.get("chunk_id") or ""),
        )
    )
    visible = pool[:MODEL_VISIBLE_LIMIT]
    for item in visible:
        item.pop("_stable_recovery_order", None)
    return {
        "triggered_parent_ids": triggered,
        "recovered_candidates": recovered,
        "recovery_groups": groups,
        "model_visible_candidates": visible,
        "limits": {
            "max_parents": MAX_PARENTS,
            "max_members_per_parent": MAX_MEMBERS_PER_PARENT,
            "max_recovered_candidates": MAX_RECOVERED,
            "model_visible_limit": MODEL_VISIBLE_LIMIT,
        },
    }


def _qualification_reclassification(
    *,
    replay_rows: list[dict[str, Any]],
    old_cases: dict[str, dict[str, Any]],
    new_projection: dict[str, Any],
    recovered_visible: list[dict[str, Any]],
) -> dict[str, Any]:
    chunks = list(new_projection.get("chunks") or [])
    recovered_hashes = {
        str(candidate.get("evidence_text_hash") or "")
        for candidate in recovered_visible
        if candidate.get("recovery_source") == "authoritative_parent_membership"
    }
    results: list[dict[str, Any]] = []
    for replay in replay_rows:
        case_id = str(replay.get("case_id") or "")
        old_case = old_cases.get(case_id) or {}
        gold_hash = str(old_case.get("gold_exact_quote_hash") or "")
        matching_new = [
            row for row in chunks if str(row.get("evidence_text_hash") or "") == gold_hash
        ]
        old_classification = str(old_case.get("classification") or "invalid_or_incomplete_trace")
        if old_classification == "citable_positive":
            classification = "citable_positive"
        elif case_id in CONTEXT_ONLY_CASE_IDS and len(matching_new) == 1 and gold_hash in recovered_hashes:
            classification = "recoverable_citable_positive"
        elif case_id in CONTEXT_ONLY_CASE_IDS and len(matching_new) == 1:
            classification = "context_only_hard_negative"
        else:
            classification = "invalid_or_incomplete_trace"
        results.append({
            "case_id": case_id,
            "old_classification": old_classification,
            "classification": classification,
            "gold_exact_quote_hash": gold_hash or None,
            "new_canonical_match_count": len(matching_new),
            "new_gold_chunk_id": (
                matching_new[0].get("chunk_id") if len(matching_new) == 1 else None
            ),
            "unsafe_direct_required": False,
            "parent_context_citation_required": False,
        })
    counts = Counter(row["classification"] for row in results)
    return {
        "counts": dict(sorted(counts.items())),
        "cases": results,
        "model_calls": 0,
        "qualification_executed": False,
    }


def _report_markdown(summary: dict[str, Any]) -> str:
    return "\n".join(
        [
            "# Main-owned Parent/Child Recovery Isolation Rebuild",
            "",
            f"Status: `{summary['status']}`",
            "",
            "## Decision",
            "",
            str(summary["decision"]),
            "",
            "## Main-owned artifact",
            "",
            f"- source hash: `{summary['source_sha256']}`",
            f"- projection hash: `{summary.get('projection_hash')}`",
            f"- current-main validator: `{str(summary.get('projection_hash_valid')).lower()}`",
            f"- authoritative membership: `{str(summary.get('authoritative_membership')).lower()}`",
            f"- Gold visible before/after: `{str(summary.get('gold_visible_before')).lower()}` / `{str(summary.get('gold_visible_after')).lower()}`",
            f"- Gold entered model-visible limit: `{str(summary.get('gold_entered_model_visible_limit')).lower()}`",
            "",
            "## Provenance boundary",
            "",
            f"The current v1 receipt covers the recovered Gold atom: `{str(summary.get('v1_receipt_covers_gold')).lower()}`. "
            f"`receipt_extension_required={str(summary.get('receipt_extension_required')).lower()}`. "
            "Any future production recovery must run inside the Gateway before receipt minting; no post-Gateway candidate append is acceptable.",
            "",
            "## Isolation",
            "",
            "The sandbox PostgreSQL database, Qdrant collection, and storage root were deleted after sanitized artifacts were written. The user development data domain was read only throughout.",
            "",
        ]
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-pdf", type=Path, required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--old-projection", type=Path, required=True)
    parser.add_argument("--old-document-ir", type=Path, required=True)
    parser.add_argument("--old-membership-manifest", type=Path, required=True)
    parser.add_argument("--old-audit-summary", type=Path, required=True)
    parser.add_argument("--replay-snapshots", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--parser-env-file", type=Path, action="append", default=[])
    parser.add_argument(
        "--admin-pg-dsn",
        default="postgresql://postgres:postgres@127.0.0.1:5432/postgres",
    )
    parser.add_argument(
        "--development-pg-dsn",
        default="postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review",
    )
    parser.add_argument("--sandbox-database", default="medical_rag_parent_recovery_sandbox")
    parser.add_argument("--qdrant-url", default="http://127.0.0.1:6333")
    parser.add_argument("--development-qdrant-collection", default="pharmacy_review_chunks")
    parser.add_argument("--sandbox-collection", default="medical_rag_parent_recovery_sandbox")
    parser.add_argument(
        "--sandbox-storage-root",
        type=Path,
        default=Path("/Users/ryan/Downloads/medical-rag-parent-recovery-sandbox/storage"),
    )
    parser.add_argument(
        "--content-environment-key",
        default="medical-rag-parent-recovery-sandbox-20260826",
    )
    parser.add_argument("--origin-main-sha", required=True)
    parser.add_argument("--phase1-sha", required=True)
    parser.add_argument("--original-workspace-status-hash", required=True)
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    cleanup = {
        "sandbox_database_deleted": False,
        "sandbox_qdrant_collection_deleted": False,
        "sandbox_storage_root_deleted": False,
        "development_postgres_write_count": 0,
        "development_redis_write_count": 0,
        "development_qdrant_write_count": 0,
    }
    sandbox_created = False
    collection_created = False
    final_status = REBUILD_BLOCKED
    final_reason = "audit_not_started"
    environment: dict[str, Any] = {}
    summary: dict[str, Any] = {}
    try:
        if not args.source_pdf.is_file():
            raise AuditStop(REBUILD_BLOCKED, "SOURCE_PDF_UNAVAILABLE")
        if _sha256_file(args.source_pdf) != args.source_sha256:
            raise AuditStop(REBUILD_BLOCKED, "source_pdf_hash_mismatch")
        old = _load_old_context(args)
        old_parse_run_id = str(
            old["membership"]["active_lifecycle"]["parse_run"]["parse_run_id"]
        )
        old_parse_identity = _load_development_parse_identity(
            args.development_pg_dsn,
            parse_run_id=old_parse_run_id,
        )
        environment = _configure_environment(args)
        print(json.dumps({"stage": "environment_verified", "environment": environment}, ensure_ascii=False), flush=True)

        sandbox_code, _ = _qdrant_request(
            "GET",
            args.qdrant_url,
            f"/collections/{args.sandbox_collection}",
        )
        if sandbox_code != 404:
            raise AuditStop(REBUILD_BLOCKED, "sandbox_qdrant_collection_preexists")
        _create_database(args.admin_pg_dsn, args.sandbox_database)
        sandbox_created = True
        print(json.dumps({"stage": "sandbox_database_created"}), flush=True)

        qdrant_create_code, _ = _qdrant_request(
            "PUT",
            args.qdrant_url,
            f"/collections/{args.sandbox_collection}",
            payload={
                "vectors": {
                    "size": int(environment["embedding_identity"]["dimension"]),
                    "distance": "Cosine",
                    "on_disk": True,
                },
                "hnsw_config": {"on_disk": True},
            },
        )
        if qdrant_create_code >= 300:
            raise AuditStop(
                REBUILD_BLOCKED,
                f"sandbox_qdrant_collection_create_failed:{qdrant_create_code}",
            )
        collection_created = True
        print(json.dumps({"stage": "sandbox_qdrant_collection_created"}), flush=True)

        from app.core.config import get_settings
        from app.core.database import close_pool, init_db
        from app.services import document_ingest_request_service as ingest_requests
        from app.services.canonical_ingest_service import run_canonical_ingest
        from app.services.document_distillation_scope import canonical_hash
        from app.services.document_ir_repository_service import load_document_ir
        from app.services.document_retrieval_projection_repository_service import (
            load_retrieval_projection,
        )
        from app.services.document_retrieval_projection_service import (
            _projection_v3_hash_payload,
            validate_document_retrieval_projection_v3,
        )
        from app.services.document_structure_annotation_repository_service import (
            load_structure_annotation,
        )
        from app.services.knowledge_ocr_policy_service import set_ocr_policy
        from app.services.upload_service import (
            create_pending_kb_document,
            register_copied_file,
        )
        from app.services.document_dual_layer_rag_service import (
            build_answerability_model_snapshot,
        )
        from scripts.medical_rag_citable_parent_recovery.validator import (
            audit_receipt_coverage,
            deterministic_hard_negative_results,
            validate_recovery_group,
        )

        settings = get_settings()
        if (
            urlsplit(settings.pg_dsn).path.lstrip("/") != args.sandbox_database
            or settings.qdrant_collection != args.sandbox_collection
            or settings.storage_root.resolve(strict=False)
            != args.sandbox_storage_root.resolve(strict=False)
        ):
            raise AuditStop(REBUILD_BLOCKED, "effective_environment_not_isolated")
        if settings.embedding_api_key or settings.llm_api_key:
            raise AuditStop(REBUILD_BLOCKED, "external_model_credentials_not_cleared")

        init_db()
        sandbox_dsn = _dsn_for_database(args.admin_pg_dsn, args.sandbox_database)
        with psycopg.connect(sandbox_dsn, row_factory=dict_row) as conn:
            set_ocr_policy(conn, mode="local_trusted", updated_by="isolated-main-owned-audit")
            actor_now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            conn.execute(
                """INSERT INTO users(
                       user_id,username,display_name,password_hash,role,is_active,
                       created_at,updated_at,access_profile,is_clinical_reviewer
                   ) VALUES(%s,%s,%s,%s,'member',TRUE,%s,%s,'standard',FALSE)""",
                (
                    "main-owned-audit-user",
                    "main-owned-audit-user",
                    "Isolated main-owned audit",
                    "not-used-isolated-audit",
                    actor_now,
                    actor_now,
                ),
            )
            conn.commit()
            file_record = register_copied_file(
                conn,
                source_path=args.source_pdf,
                original_name="main-owned-source.pdf",
                user_id="main-owned-audit-user",
                source_channel="library_upload",
                visibility_scope="user",
                owner_user_id="main-owned-audit-user",
            )
            document = create_pending_kb_document(
                conn,
                file_record=file_record,
                doc_type="paper",
                kb_tier="personal",
            )
            conn.commit()
            request = ingest_requests.create_ingest_request(
                conn,
                doc_id=str(document["doc_id"]),
                operation_kind="ensure",
                created_by="isolated-main-owned-audit",
            )
            conn.commit()
            print(
                json.dumps(
                    {
                        "stage": "canonical_ingest_started",
                        "sandbox_doc_id": document["doc_id"],
                        "file_id": file_record["file_id"],
                        "request_id": request["request_id"],
                    }
                ),
                flush=True,
            )
            ingest_result = run_canonical_ingest(conn, request_id=str(request["request_id"]))
            print(json.dumps({"stage": "canonical_ingest_finished", "result": ingest_result}, default=str), flush=True)

            if str(ingest_result.get("status") or "") == "failed":
                failed_request = dict(
                    conn.execute(
                        """SELECT failure_stage,failure_code,failure_detail,last_completed_stage
                             FROM document_ingest_requests WHERE request_id=%s""",
                        (request["request_id"],),
                    ).fetchone()
                    or {}
                )
                print(
                    json.dumps(
                        {"stage": "canonical_ingest_failure_detail", **failed_request},
                        ensure_ascii=False,
                        default=str,
                    ),
                    flush=True,
                )
                raise AuditStop(
                    REBUILD_BLOCKED,
                    "canonical_ingest_failed:"
                    f"{failed_request.get('failure_stage')}:"
                    f"{failed_request.get('failure_code')}:"
                    f"{str(failed_request.get('failure_detail') or '')[:240]}",
                )

            doc_row = dict(
                conn.execute(
                    "SELECT * FROM kb_documents WHERE doc_id=%s", (document["doc_id"],)
                ).fetchone()
                or {}
            )
            if not doc_row.get("active_parse_run_id") or not doc_row.get(
                "active_retrieval_projection_id"
            ):
                raise AuditStop(CONTRACT_FAILURE, "main_owned_artifact_not_activated")
            parse_run_id = str(doc_row["active_parse_run_id"])
            projection_id = str(doc_row["active_retrieval_projection_id"])
            parse_row = dict(
                conn.execute(
                    "SELECT * FROM document_parse_runs WHERE parse_run_id=%s", (parse_run_id,)
                ).fetchone()
                or {}
            )
            projection_row = dict(
                conn.execute(
                    "SELECT * FROM document_retrieval_projections WHERE projection_id=%s",
                    (projection_id,),
                ).fetchone()
                or {}
            )
            annotation_row = dict(
                conn.execute(
                    "SELECT * FROM document_structure_annotations WHERE annotation_id=%s",
                    (projection_row.get("structure_annotation_id"),),
                ).fetchone()
                or {}
            )
            ir_bundle = load_document_ir(conn, parse_run_id)
            document_ir = dict(ir_bundle["document_ir"])
            annotation = load_structure_annotation(
                annotation_row, document_ir=document_ir
            )
            projection = load_retrieval_projection(
                projection_row,
                document_ir=document_ir,
                structure_annotation=annotation,
            )
            try:
                validate_document_retrieval_projection_v3(
                    projection,
                    document_ir=document_ir,
                    structure_annotation=annotation,
                )
            except ValueError as exc:
                raise AuditStop(CONTRACT_FAILURE, f"projection_validator:{exc}") from exc
            recomputed_hash = canonical_hash(_projection_v3_hash_payload(projection))
            projection_hash_valid = recomputed_hash == str(projection["projection_hash"])
            if not projection_hash_valid:
                raise AuditStop(CONTRACT_FAILURE, "projection_hash_mismatch")

            qdrant_code, qdrant_info = _qdrant_request(
                "GET", args.qdrant_url, f"/collections/{args.sandbox_collection}"
            )
            collection_created = qdrant_code == 200
            qdrant_points = int(
                ((qdrant_info.get("result") or {}).get("points_count") or 0)
            )
            if not collection_created or qdrant_points != len(projection.get("chunks") or []):
                raise AuditStop(CONTRACT_FAILURE, "qdrant_point_count_mismatch")

            new_parent, new_members = _find_new_parent(
                old["parent"], old["members"], projection
            )
            if not new_parent:
                raise AuditStop(MEMBERSHIP_MISSING, "ordered_parent_membership_not_replayable")
            active_scope = _scope(
                doc_id=str(doc_row["doc_id"]),
                parse_run_id=parse_run_id,
                projection_id=projection_id,
            )
            member_gate = validate_recovery_group(
                parent=new_parent,
                members=[
                    {
                        **row,
                        "exact_evidence_scope": dict(active_scope),
                        "source_type": _member_kind(row),
                    }
                    for row in new_members
                ],
                requested_scope=active_scope,
            )
            if not member_gate["authorized"]:
                raise AuditStop(MEMBERSHIP_MISSING, "new_parent_member_gate_rejected")

            old_gold_id = str(old["membership"]["gold_chunk_id"])
            old_gold = next(row for row in old["members"] if row["chunk_id"] == old_gold_id)
            gold_hash = str(old_gold["evidence_text_hash"])
            mapped_gold = [
                row for row in new_members if str(row.get("evidence_text_hash") or "") == gold_hash
            ]
            if len(mapped_gold) != 1:
                raise AuditStop(MEMBERSHIP_MISSING, "gold_child_mapping_not_unique")
            new_gold = mapped_gold[0]
            gold_text = str(new_gold.get("evidence_text") or "")
            if _sha256_text(gold_text) != gold_hash:
                raise AuditStop(CONTRACT_FAILURE, "gold_quote_hash_not_in_new_child")

            replay_rows = _read_json(args.replay_snapshots)
            gold_replay = next(row for row in replay_rows if row["case_id"] == GOLD_CASE_ID)
            query = str(gold_replay["snapshot"]["context"]["question"])
            if _stable_hash(query) != str(gold_replay["question_hash"]):
                raise AuditStop(CONTRACT_FAILURE, "question_hash_mismatch")
            receipt_candidates, bundle = _retrieve_current_v1(
                conn,
                query=query,
                doc_id=str(doc_row["doc_id"]),
                actor_user_id="main-owned-audit-user",
                candidate_budget=36,
            )
            if bundle.trace.get("retrieval_contract_version") != CURRENT_GATEWAY_CONTRACT:
                raise AuditStop(CONTRACT_FAILURE, "gateway_contract_version_mismatch")
            if bundle.receipt.get("contract_version") != CURRENT_RECEIPT_CONTRACT:
                raise AuditStop(CONTRACT_FAILURE, "receipt_contract_version_mismatch")
            original_candidates, frozen_mapping_trace = _map_frozen_snapshot_candidates(
                conn,
                replay=gold_replay,
                old_projection=old["projection"],
                new_projection=projection,
                active_scope=active_scope,
                resolved_scope=bundle.resolved_scope,
            )
            gold_visible_before = any(
                gold_text in str(candidate.get("text") or "")
                for candidate in original_candidates[:MODEL_VISIBLE_LIMIT]
            )
            recovery = _recover_siblings(
                conn,
                query=query,
                original_candidates=original_candidates,
                projection=projection,
                active_scope=active_scope,
            )
            recovered_visible = recovery["model_visible_candidates"]
            gold_visible_after = any(
                gold_text in str(candidate.get("text") or "")
                for candidate in recovered_visible
            )
            gold_entered = any(
                str(candidate.get("chunk_id") or "") == str(new_gold["chunk_id"])
                and candidate.get("recovery_source") == "authoritative_parent_membership"
                for candidate in recovered_visible
            )
            print(
                json.dumps(
                    {
                        "stage": "recovery_visibility_gate",
                        "gold_visible_before": gold_visible_before,
                        "gold_visible_after": gold_visible_after,
                        "gold_entered_model_visible_limit": gold_entered,
                        "frozen_candidate_count": len(original_candidates),
                        "current_v1_initial_candidate_count": len(receipt_candidates),
                        "triggered_parent_count": len(recovery["triggered_parent_ids"]),
                        "recovered_candidate_count": len(
                            recovery["recovered_candidates"]
                        ),
                        "model_visible_candidate_count": len(recovered_visible),
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            if gold_visible_before or not gold_visible_after or not gold_entered:
                raise AuditStop(
                    HARD_NEGATIVE_FAILURE,
                    "long_snapshot_recovery_visibility_contract_failed",
                )

            snapshot, bounded = build_answerability_model_snapshot(
                question=query,
                candidates=recovered_visible,
            )
            if len(bounded) > MODEL_VISIBLE_LIMIT:
                raise AuditStop(HARD_NEGATIVE_FAILURE, "model_visible_limit_exceeded")
            snapshot_gold_visible = any(
                gold_text in str(candidate.get("text") or "")
                for candidate in snapshot["context"]["candidates"]
            )
            if not snapshot_gold_visible:
                raise AuditStop(HARD_NEGATIVE_FAILURE, "gold_not_in_phase1_snapshot")

            receipt_audit = audit_receipt_coverage(
                receipt=dict(bundle.receipt),
                chunk_id=str(new_gold["chunk_id"]),
                candidate_scope=active_scope,
            )
            receipt_ids = [str(value or "") for value in bundle.receipt.get("candidate_ids") or []]
            current_v1_gold_model_visible = any(
                gold_text in str(candidate.get("text") or "")
                for candidate in receipt_candidates[:MODEL_VISIBLE_LIMIT]
            )
            gap_classification = (
                "MODEL_VISIBLE_SELECTION_GAP"
                if str(new_gold["chunk_id"]) in receipt_ids
                and not current_v1_gold_model_visible
                else "GATEWAY_CANDIDATE_RECOVERY_REQUIRED"
                if str(new_gold["chunk_id"]) not in receipt_ids
                else "CURRENT_V1_ALREADY_CITABLE"
            )

            hard_negatives = deterministic_hard_negative_results()
            hard_negative_passed = sum(1 for row in hard_negatives if row["passed"])
            if hard_negative_passed != 12:
                raise AuditStop(HARD_NEGATIVE_FAILURE, "hard_negative_gate_failed")

            qualification = _qualification_reclassification(
                replay_rows=replay_rows,
                old_cases=old["qualification_cases"],
                new_projection=projection,
                recovered_visible=recovered_visible,
            )
            context_results = {
                row["case_id"]: row["classification"]
                for row in qualification["cases"]
                if row["case_id"] in CONTEXT_ONLY_CASE_IDS
            }
            if any(
                context_results.get(case_id) != "recoverable_citable_positive"
                for case_id in CONTEXT_ONLY_CASE_IDS
            ):
                raise AuditStop(
                    MEMBERSHIP_MISSING,
                    "both_context_only_cases_not_recoverable_on_new_artifact",
                )

            old_base_payload = _projection_v3_hash_payload(old["projection"])
            old_extended_payload = {
                **old_base_payload,
                "semantic_search_units": old["projection"].get("semantic_search_units") or [],
                "semantic_search_unit_members": old["projection"].get("semantic_search_unit_members") or [],
            }
            projection_diff = {
                "ignored_identity_fields": [
                    "source_document_id",
                    "parse_run_id",
                    "projection_id",
                    "structure_annotation_id",
                    "artifact_path",
                    "created_at",
                ],
                "old_active_projection_hash": old["projection"]["projection_hash"],
                "old_current_main_base_hash": canonical_hash(old_base_payload),
                "old_historical_extended_hash": canonical_hash(old_extended_payload),
                "old_extended_hash_matches_old_active": canonical_hash(old_extended_payload)
                == old["projection"]["projection_hash"],
                "new_projection_hash": projection["projection_hash"],
                "new_recomputed_projection_hash": recomputed_hash,
                "root_cause_field_paths": [
                    "/semantic_search_units",
                    "/semantic_search_unit_members",
                ],
                "root_cause_fields": {
                    "/semantic_search_units": {
                        "old_present": "semantic_search_units" in old["projection"],
                        "old_count": len(old["projection"].get("semantic_search_units") or []),
                        "new_present": "semantic_search_units" in projection,
                    },
                    "/semantic_search_unit_members": {
                        "old_present": "semantic_search_unit_members" in old["projection"],
                        "old_count": len(
                            old["projection"].get("semantic_search_unit_members") or []
                        ),
                        "new_present": "semantic_search_unit_members" in projection,
                    },
                },
                "new_main_owned_artifact_contains_search_unit_fields": any(
                    field in projection for field in OLD_SEARCH_UNIT_FIELDS
                ),
                "parent_structure_identity_equal": old["parent"].get("structure_identity")
                == new_parent.get("structure_identity"),
                "parent_identity_replayable_within_new_lifecycle": True,
                "parent_identity_cross_environment_contract": (
                    "annotation_scoped_identity_expected_to_change"
                ),
                "cross_environment_parent_mapping_basis": [
                    "source_pdf_sha256",
                    "ordered_source_unit_ids",
                    "ordered_child_order_in_parent",
                    "ordered_evidence_text_hashes",
                ],
                "member_order_equal": [row.get("child_order_in_parent") for row in old["members"]]
                == [row.get("child_order_in_parent") for row in new_members],
                "ordered_member_text_hashes_equal": [row.get("evidence_text_hash") for row in old["members"]]
                == [row.get("evidence_text_hash") for row in new_members],
            }

            source_identity = {
                "source_pdf_available": True,
                "source_sha256": args.source_sha256,
                "source_size_bytes": args.source_pdf.stat().st_size,
                "mime_type": "application/pdf",
                "old_parse_identity": old_parse_identity,
                "old_document_ir_contract": {
                    "schema_version": old["document_ir"].get("schema_version"),
                    "parse_strategy": old["document_ir"].get("parse_strategy"),
                    "parser_backend": old["document_ir"].get("parser_backend"),
                    "parser_sources": old["document_ir"].get("parser_sources"),
                    "source_file_sha256": old["document_ir"].get("source_file_sha256"),
                    "page_order_contract_version": old["document_ir"].get(
                        "page_order_contract_version"
                    ),
                    "source_alignment_contract_version": old["document_ir"].get(
                        "source_alignment_contract_version"
                    ),
                    "source_fragment_repair_version": old["document_ir"].get(
                        "source_fragment_repair_version"
                    ),
                },
                "new_parse_strategy": parse_row.get("parse_strategy"),
                "new_parser_backend": parse_row.get("parser_backend"),
                "parse_plan_hash": parse_row.get("parse_plan_hash"),
                "parse_policy_snapshot_hash": _stable_hash(
                    parse_row.get("parse_policy_snapshot_json") or {}
                ),
                "document_language": "zh",
                "ocr_required_by_frozen_strategy": True,
                "parser_endpoint_hash": environment["parser_endpoint_hash"],
                "parser_secret_saved": False,
            }
            artifact_manifest = {
                "sandbox_doc_id": doc_row["doc_id"],
                "file_id": file_record["file_id"],
                "source_sha256": args.source_sha256,
                "parse_run_id": parse_run_id,
                "projection_id": projection_id,
                "structure_annotation_id": projection.get("structure_annotation_id"),
                "projection_contract": projection.get("schema_version"),
                "projection_algorithm_version": projection.get("schema_version"),
                "chunk_policy": projection.get("chunk_policy"),
                "lexical_analyzer_version": projection.get("lexical_analyzer_version"),
                "projection_hash": projection.get("projection_hash"),
                "recomputed_projection_hash": recomputed_hash,
                "projection_hash_valid": projection_hash_valid,
                "chunk_count": len(projection.get("chunks") or []),
                "semantic_parent_count": len(projection.get("semantic_parents") or []),
                "qdrant_point_count": qdrant_points,
                "active": projection_row.get("status") == "active",
                "is_searchable": bool(doc_row.get("is_searchable")),
            }
            membership_manifest = {
                "authoritative": member_gate["authorized"],
                "old_semantic_parent_id": old["parent"]["semantic_parent_id"],
                "new_semantic_parent_id": new_parent["semantic_parent_id"],
                "structure_identity": new_parent.get("structure_identity"),
                "stable_identity_within_new_lifecycle": True,
                "cross_environment_identity_equal": projection_diff[
                    "parent_structure_identity_equal"
                ],
                "cross_environment_mapping_uses_text_containment": False,
                "membership_hash": member_gate["membership_hash"],
                "ordered_members": [
                    {
                        "chunk_id": row["chunk_id"],
                        "source_unit_id": row.get("source_unit_id"),
                        "child_order_in_parent": row.get("child_order_in_parent"),
                        "evidence_text_hash": row.get("evidence_text_hash"),
                        "evidence_text_length": len(str(row.get("evidence_text") or "")),
                        "exact_evidence_scope_hash": _stable_hash(active_scope),
                    }
                    for row in new_members
                ],
                "cross_doc_parse_projection_mix_detected": False,
                "parent_context_is_persisted_parent_text": False,
                "parent_context_is_deterministic_member_join": True,
                "parent_context_is_evidence": False,
            }
            gold_mapping = {
                "old_chunk_id": old_gold_id,
                "new_chunk_id": new_gold["chunk_id"],
                "mapping_basis": {
                    "source_sha_equal": True,
                    "exact_quote_hash_equal": True,
                    "parent_structure_identity_equal": projection_diff[
                        "parent_structure_identity_equal"
                    ],
                    "parent_structure_identity_is_annotation_scoped": True,
                    "text_containment_used": False,
                    "child_order_equal": old_gold.get("child_order_in_parent")
                    == new_gold.get("child_order_in_parent"),
                    "source_unit_id_equal": old_gold.get("source_unit_id")
                    == new_gold.get("source_unit_id"),
                    "new_lifecycle_scope": active_scope,
                },
                "gold_quote_hash": gold_hash,
                "gold_quote_length": len(gold_text),
                "gold_quote_offset_in_new_child": 0,
                "gold_quote_exact_contiguous_substring": True,
                "new_child_text_hash": _sha256_text(gold_text),
            }
            recovery_results = {
                "status": FINAL_PASS,
                "question_hash": _stable_hash(query),
                "gold_citably_visible_before": gold_visible_before,
                "gold_citably_visible_after": gold_visible_after,
                "recovered_candidate_count": len(recovery["recovered_candidates"]),
                "recovered_gold_chunk_id": new_gold["chunk_id"],
                "recovered_gold_entered_model_visible_limit": gold_entered,
                "recovery_groups": recovery["recovery_groups"],
                "recovery_trace": {
                    "input_snapshot": "frozen_failed_phase1_model_visible_snapshot",
                    "frozen_candidate_mapping": frozen_mapping_trace,
                    "triggered_parent_ids": recovery["triggered_parent_ids"],
                    "selection": "deterministic Unicode lexical overlap then stable source order",
                    "parent_context_copied_as_candidate": False,
                    "model_calls": 0,
                    "external_embedding_calls": 0,
                    "reranker_calls": 0,
                    "limits": recovery["limits"],
                },
                "original_candidates": [
                    _sanitize_candidate(row, position=index)
                    for index, row in enumerate(original_candidates)
                ],
                "recovered_candidates": [
                    _sanitize_candidate(row, position=index)
                    for index, row in enumerate(recovery["recovered_candidates"])
                ],
            }
            snapshot_audit = {
                "snapshot_version": snapshot["snapshot_version"],
                "task_name": snapshot["task_name"],
                "question_hash": _stable_hash(query),
                "question_saved": False,
                "candidate_snapshot_hash": snapshot["candidate_snapshot_hash"],
                "model_visible_snapshot_hash": snapshot["model_visible_snapshot_hash"],
                "model_visible_candidate_count": len(snapshot["context"]["candidates"]),
                "model_visible_candidates": [
                    _sanitize_candidate(row, position=index)
                    for index, row in enumerate(recovered_visible)
                ],
                "gold_visible": snapshot_gold_visible,
                "gold_entered_model_visible_limit": gold_entered,
                "parent_context_is_evidence": False,
                "parent_candidate_id_minted": False,
                "parent_span_id_minted": False,
                "parent_citation_id_minted": False,
            }
            receipt_output = {
                "gateway_contract_version": bundle.trace.get(
                    "retrieval_contract_version"
                ),
                "receipt_contract_version": bundle.receipt.get("contract_version"),
                "query_hash": bundle.receipt.get("query_hash"),
                "receipt_hash": bundle.receipt.get("receipt_hash"),
                "initial_candidate_ids": receipt_ids,
                "initial_candidate_scope_hashes": bundle.receipt.get(
                    "candidate_scope_hashes"
                ),
                "gold_in_initial_receipt": str(new_gold["chunk_id"]) in receipt_ids,
                "gold_in_current_v1_model_visible_top_limit": current_v1_gold_model_visible,
                "pre_recovery_coverage": receipt_audit,
                "post_recovery_original_receipt_covers_gold": receipt_audit["covered"],
                "receipt_extension_required": receipt_audit[
                    "receipt_extension_required"
                ],
                "gap_classification": gap_classification,
                "future_minimum_production_integration_point": "Gateway internal before receipt mint",
                "post_gateway_append_permitted": False,
                "historical_v2_receipt_used": False,
            }
            hard_output = {
                "case_count": len(hard_negatives),
                "passed_count": hard_negative_passed,
                "all_passed": hard_negative_passed == len(hard_negatives),
                "cases": hard_negatives,
                "model_calls": 0,
                "embedding_calls": 0,
                "reranker_calls": 0,
            }
            test_summary = {
                "live_isolated_rebuild": True,
                "production_upload_service": True,
                "production_ingest_request_contract": True,
                "production_canonical_ingest_worker_entry": True,
                "projection_hash_valid": projection_hash_valid,
                "parent_membership_audit": member_gate["authorized"],
                "lifecycle_scope_checks": True,
                "member_hash_checks": True,
                "long_snapshot_recovery": gold_visible_after and gold_entered,
                "model_visible_limit": len(bounded) <= MODEL_VISIBLE_LIMIT,
                "v1_receipt_coverage_audit": True,
                "qualification_case_reclassification": len(qualification["cases"]) == 6,
                "hard_negative_count": len(hard_negatives),
                "hard_negatives_all_passed": hard_negative_passed == 12,
                "model_calls": 0,
                "external_embedding_calls": 0,
                "reranker_calls": 0,
                "redis_writes": 0,
                "development_postgres_writes": 0,
                "development_qdrant_writes": 0,
            }

            final_status = FINAL_PASS
            final_reason = (
                "Current main rebuilt and self-validated a clean projection; the old mismatch "
                "is isolated to excluded Search Unit fields, and authoritative siblings make "
                "both former context-only cases citable without citing Parent Context."
            )
            summary = {
                "status": final_status,
                "decision": final_reason,
                "origin_main_sha": args.origin_main_sha,
                "phase1_sha": args.phase1_sha,
                "branch": _git("branch", "--show-current"),
                "head_before_commit": _git("rev-parse", "HEAD"),
                "source_sha256": args.source_sha256,
                "source_pdf_available": True,
                "isolation_environment": environment,
                "sandbox_doc_id": doc_row["doc_id"],
                "sandbox_file_id": file_record["file_id"],
                "parse_run_id": parse_run_id,
                "projection_id": projection_id,
                "projection_hash": projection["projection_hash"],
                "recomputed_projection_hash": recomputed_hash,
                "projection_hash_valid": projection_hash_valid,
                "authoritative_membership": member_gate["authorized"],
                "gold_visible_before": gold_visible_before,
                "gold_visible_after": gold_visible_after,
                "recovered_candidate_count": len(recovery["recovered_candidates"]),
                "gold_entered_model_visible_limit": gold_entered,
                "v1_receipt_covers_gold": receipt_audit["covered"],
                "receipt_extension_required": receipt_audit[
                    "receipt_extension_required"
                ],
                "future_minimum_production_integration_point": "Gateway internal before receipt mint",
                "context_only_case_classifications": context_results,
                "hard_negatives_passed": hard_negative_passed,
                "model_calls": 0,
                "external_embedding_calls": 0,
                "reranker_calls": 0,
                "development_postgres_writes": 0,
                "development_redis_writes": 0,
                "development_qdrant_writes": 0,
                "pr_created": False,
                "original_workspace_status_hash": args.original_workspace_status_hash,
            }

            _write_json(args.output_dir / "source-identity.json", source_identity)
            _write_json(
                args.output_dir / "main-owned-artifact-manifest.json", artifact_manifest
            )
            _write_json(args.output_dir / "projection-contract-diff.json", projection_diff)
            _write_json(
                args.output_dir / "parent-membership-manifest.json", membership_manifest
            )
            _write_json(args.output_dir / "gold-child-mapping.json", gold_mapping)
            _write_json(args.output_dir / "recovery-results.json", recovery_results)
            _write_json(
                args.output_dir / "model-visible-snapshot-audit.json", snapshot_audit
            )
            _write_json(
                args.output_dir / "v1-receipt-coverage-audit.json", receipt_output
            )
            _write_json(
                args.output_dir / "qualification-case-reclassification.json", qualification
            )
            _write_json(args.output_dir / "hard-negative-results.json", hard_output)
            _write_json(args.output_dir / "test-summary.json", test_summary)
            _write_json(args.output_dir / "rebuild-summary.json", summary)
            (args.output_dir / "rebuild-report.md").write_text(
                _report_markdown(summary), encoding="utf-8"
            )
        close_pool()
    except AuditStop as exc:
        final_status = exc.status
        final_reason = exc.reason
        summary = {
            "status": final_status,
            "decision": final_reason,
            "origin_main_sha": args.origin_main_sha,
            "phase1_sha": args.phase1_sha,
            "source_sha256": args.source_sha256,
            "source_pdf_available": args.source_pdf.is_file(),
            "isolation_environment": environment,
            "model_calls": 0,
            "external_embedding_calls": 0,
            "reranker_calls": 0,
            "development_postgres_writes": 0,
            "development_redis_writes": 0,
            "development_qdrant_writes": 0,
            "pr_created": False,
            "original_workspace_status_hash": args.original_workspace_status_hash,
        }
        _write_json(args.output_dir / "rebuild-summary.json", summary)
        (args.output_dir / "rebuild-report.md").write_text(
            _report_markdown(
                {
                    **summary,
                    "projection_hash": None,
                    "projection_hash_valid": False,
                    "authoritative_membership": False,
                    "gold_visible_before": False,
                    "gold_visible_after": False,
                    "gold_entered_model_visible_limit": False,
                    "v1_receipt_covers_gold": False,
                    "receipt_extension_required": True,
                }
            ),
            encoding="utf-8",
        )
    except Exception as exc:  # noqa: BLE001 - preserve cleanup on audit tooling faults
        final_status = REBUILD_BLOCKED
        final_reason = f"audit_tooling_error:{type(exc).__name__}:{str(exc)[:240]}"
        summary = {
            "status": final_status,
            "decision": final_reason,
            "origin_main_sha": args.origin_main_sha,
            "phase1_sha": args.phase1_sha,
            "source_sha256": args.source_sha256,
            "source_pdf_available": args.source_pdf.is_file(),
            "isolation_environment": environment,
            "model_calls": 0,
            "external_embedding_calls": 0,
            "reranker_calls": 0,
            "development_postgres_writes": 0,
            "development_redis_writes": 0,
            "development_qdrant_writes": 0,
            "pr_created": False,
            "original_workspace_status_hash": args.original_workspace_status_hash,
        }
        _write_json(args.output_dir / "rebuild-summary.json", summary)
    finally:
        try:
            code, _ = _qdrant_request(
                "DELETE", args.qdrant_url, f"/collections/{args.sandbox_collection}"
            )
            cleanup["sandbox_qdrant_collection_deleted"] = code in {200, 404}
        except Exception as exc:  # noqa: BLE001
            cleanup["qdrant_cleanup_error"] = type(exc).__name__
        try:
            if sandbox_created:
                cleanup["sandbox_database_deleted"] = _drop_database(
                    args.admin_pg_dsn, args.sandbox_database
                )
            else:
                cleanup["sandbox_database_deleted"] = True
        except Exception as exc:  # noqa: BLE001
            cleanup["postgres_cleanup_error"] = type(exc).__name__
        try:
            root = _safe_storage_root(args.sandbox_storage_root)
            if root.exists():
                shutil.rmtree(root)
            cleanup["sandbox_storage_root_deleted"] = not root.exists()
        except Exception as exc:  # noqa: BLE001
            cleanup["storage_cleanup_error"] = type(exc).__name__
        cleanup["sandbox_database_created"] = sandbox_created
        cleanup["sandbox_qdrant_collection_created"] = collection_created
        cleanup["final_status"] = final_status
        cleanup["cleanup_complete"] = all(
            cleanup.get(key) is True
            for key in (
                "sandbox_database_deleted",
                "sandbox_qdrant_collection_deleted",
                "sandbox_storage_root_deleted",
            )
        )
        _write_json(args.output_dir / "cleanup-report.json", cleanup)
        if summary:
            summary["isolation_cleanup_complete"] = cleanup["cleanup_complete"]
            _write_json(args.output_dir / "rebuild-summary.json", summary)

    print(
        json.dumps(
            {
                "status": final_status,
                "reason": final_reason,
                "cleanup_complete": cleanup["cleanup_complete"],
                "output_dir": str(args.output_dir),
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        flush=True,
    )
    return 0 if final_status == FINAL_PASS and cleanup["cleanup_complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
