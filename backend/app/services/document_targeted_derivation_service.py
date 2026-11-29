from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from app.core.database import fetch_all, fetch_one, utc_now_iso
from app.core.config import get_settings
from app.core.forbidden_models import is_forbidden_model
from app.services import document_distillation_scope as scope_engine
from app.services.document_distillation_lifecycle_service import (
    get_document,
    resolve_current_source_run,
)
from app.services.document_distillation_pipeline import (
    DOCUMENT_DISTILLATION_EXTRACT_TASK,
    SCOPE_ARTIFACT_MODE,
    DocumentDistillationError,
    bind_document_governance,
    bind_model_authorization,
    confirm_distillation_scope,
    create_run_manifest,
    load_manifest,
    reauthorize_failed_targeted_units,
    require_exact_task_route,
    resolve_attempt_targets,
    run_lock,
    write_state,
)
from app.services.document_structural_receipt_service import issue_structural_receipt
from app.services.document_ocr_quality import EXCLUDED_PAGES, PARTIAL_CODE


ROOT = Path(__file__).resolve().parents[3]
WORKBENCH_ROOT = ROOT / "storage" / "document-distillation-workbench"
TARGETED_NON_TERMINAL = {
    "prepared",
    "running",
    "review_pending",
    "partially_failed",
    "source_stale",
}
# Statuses that mean a worker still owns this document's targeted pipeline, so a
# second target must not be created yet. Deliberately *not* the whole
# non-terminal set: a `review_pending` target is waiting for a person, and
# holding the document hostage until that review finishes is what stopped users
# from queueing the next objective. `TARGETED_NON_TERMINAL` stays the status
# write allowlist and must keep `review_pending` in it.
#
# `source_stale` is deliberately absent too. It belongs to an *old* source; the
# whole point of a new source version is that the user can target it, so letting
# a stale run hold the serial slot would block the document permanently. It
# stays visible with its disposal hint, it just does not occupy execution.
TARGETED_EXECUTION_BLOCKING = {
    "prepared",
    "running",
    "partially_failed",
}
TARGETED_TERMINAL = {"published", "discarded", "cancelled"}
TRUSTED_TABLE_STATUS = {"structured"}


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _run_dir(run_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", str(run_id or "")) or run_id in {".", ".."}:
        raise ValueError("document_run_id_invalid")
    root = WORKBENCH_ROOT.resolve()
    candidate = (root / run_id).resolve()
    candidate.relative_to(root)
    return candidate


def _source_artifacts(
    source_run_id: str,
    *,
    conn: Any | None = None,
    parse_run_id: str | None = None,
    source_document_id: str | None = None,
) -> tuple[Path, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Load the source-side artifacts a targeted derivation reads.

    D13: a rebuilt document is loaded from the canonical repository by
    `parse_run_id`, hash-verified against the DB pointer. The legacy
    `WORKBENCH_ROOT/<source_run_id>` layout is only read for documents that have
    not been rebuilt yet, and Gate E removes that branch once the allowlist is
    done. Nothing here re-parses or builds a second Document IR.
    """
    canonical_run = str(parse_run_id or "").strip()
    if conn is not None and canonical_run:
        from app.services.document_ir_repository_service import (
            DocumentIrRepositoryError,
            load_document_ir,
        )
        from app.services.document_distillation_ir_service import build_scope_source_packet
        from app.services.document_ocr_quality import filter_ir_for_ocr_quality, unreliable_pages

        try:
            bundle = load_document_ir(conn, canonical_run)
        except DocumentIrRepositoryError as exc:
            if source_document_id:
                raise ValueError("source_reparse_required") from exc
            bundle = None
        if bundle is not None:
            if source_document_id and bundle.get("source_document_id") != source_document_id:
                raise ValueError("targeted_source_stale")
            generation_dir = Path(
                str((bundle.get("artifact_paths") or {}).get("generation_dir") or "")
            )
            manifest = bundle.get("manifest") or {}
            if excluded := unreliable_pages(bundle.get("ocr_quality")):
                ir = filter_ir_for_ocr_quality(bundle["document_ir"], excluded)
                packet, structure = scope_engine.build_structure_artifacts(build_scope_source_packet(ir))
                return generation_dir, {**manifest, EXCLUDED_PAGES: excluded}, packet, structure
            return (
                generation_dir,
                manifest,
                bundle.get("structural_packet") or {},
                bundle.get("structure_map") or {},
            )

    source_dir = _run_dir(source_run_id)
    required = {
        "manifest": source_dir / "source_manifest.json",
        "packet": source_dir / "structural_packet.json",
        "structure": source_dir / "structure_map.json",
        "ir": source_dir / "document_ir.json",
    }
    if any(not path.is_file() for path in required.values()):
        raise ValueError("source_reparse_required")
    manifest = json.loads(required["manifest"].read_text(encoding="utf-8"))
    packet = json.loads(required["packet"].read_text(encoding="utf-8"))
    structure = json.loads(required["structure"].read_text(encoding="utf-8"))
    ir = json.loads(required["ir"].read_text(encoding="utf-8"))
    if str(ir.get("ir_hash") or "") != str(manifest.get("document_ir_hash") or ""):
        raise ValueError("source_reparse_required")
    return source_dir, manifest, packet, structure


def _document_ir_path_for_manifest(source_dir: Path) -> str:
    """Record where the source IR was read from.

    The canonical repository may be rooted outside the repo (an operator can
    point `DOCUMENT_IR_STORAGE_ROOT` at a mounted volume), so the repo-relative
    form is best-effort and falls back to the absolute path.
    """
    ir_path = source_dir / "document_ir.json"
    try:
        return str(ir_path.relative_to(ROOT))
    except ValueError:
        return str(ir_path)


def _node_table_ids(packet: dict[str, Any], structure: dict[str, Any]) -> dict[str, set[str]]:
    block_by_id = {
        str(block.get("block_id") or ""): block
        for block in packet.get("blocks") or []
        if str(block.get("block_id") or "")
    }
    output: dict[str, set[str]] = {}
    for node in structure.get("nodes") or []:
        node_id = str(node.get("structure_node_id") or "")
        table_ids = {
            str(((block_by_id.get(str(block_id)) or {}).get("source_ref") or {}).get("table_id") or "")
            for block_id in node.get("structural_block_ids") or []
        }
        output[node_id] = {value for value in table_ids if value}
    return output


def _table_statuses(conn: Any, parse_run_id: str) -> dict[str, str]:
    rows = fetch_all(
        conn,
        "SELECT table_id,structure_status,matrix_status FROM document_tables WHERE parse_run_id=%s",
        (parse_run_id,),
    )
    statuses: dict[str, str] = {}
    for row in rows:
        table_id = str(row.get("table_id") or "")
        if not table_id:
            continue
        # Rows returned by older unit fakes do not have the additive column;
        # preserve their pre-v3 behavior. A real legacy DB row has the key with
        # NULL and therefore remains untrusted until a matrix-safe rebuild.
        if "matrix_status" not in row:
            statuses[table_id] = str(row.get("structure_status") or "")
        elif str(row.get("structure_status") or "") == "structured" and str(row.get("matrix_status") or "") == "matrix_safe":
            statuses[table_id] = "structured"
        else:
            statuses[table_id] = str(row.get("matrix_status") or "untrusted")
    return statuses


def _hit_source_identity(hit: dict[str, Any]) -> tuple[str, str]:
    paragraph_id = str(hit.get("paragraph_id") or "")
    block_match = re.match(r"block:([^:]+):window:", paragraph_id)
    if block_match:
        return "block", block_match.group(1)
    table_match = re.match(r"table:([^:]+):row:([^:]+)", paragraph_id)
    if table_match:
        return "table", table_match.group(1)
    return "", ""


def _objective_queries(objective: str) -> list[str]:
    pieces = [
        value.strip()
        for value in re.split(r"[，,、；;。.\n]+|以及|并且|和(?=[^和]{2,})", objective)
        if value.strip()
    ]
    bounded = list(dict.fromkeys([objective, *pieces]))
    return bounded[:6]


def _active_structural_scope(
    conn: Any,
    *,
    source_document_id: str,
    parse_run_id: str,
) -> dict[str, str] | None:
    """Load the one immutable active v3 identity needed for replayable coverage."""
    row = fetch_one(
        conn,
        """SELECT d.doc_id AS source_document_id,
                  d.active_parse_run_id AS parse_run_id,
                  d.active_retrieval_projection_id AS projection_id,
                  p.document_ir_hash,
                  p.structure_annotation_id,
                  a.annotation_hash
             FROM kb_documents d
             JOIN document_retrieval_projections p
               ON p.projection_id=d.active_retrieval_projection_id
              AND p.source_document_id=d.doc_id
              AND p.parse_run_id=d.active_parse_run_id
             JOIN document_structure_annotations a
               ON a.annotation_id=p.structure_annotation_id
              AND a.source_document_id=d.doc_id
              AND a.parse_run_id=d.active_parse_run_id
            WHERE d.doc_id=%s
              AND d.active_parse_run_id=%s""",
        (source_document_id, parse_run_id),
    )
    if not row:
        return None
    scope = {
        "source_document_id": str(row.get("source_document_id") or "").strip(),
        "parse_run_id": str(row.get("parse_run_id") or "").strip(),
        "document_ir_hash": str(row.get("document_ir_hash") or "").strip(),
        "structure_annotation_id": str(
            row.get("structure_annotation_id") or ""
        ).strip(),
        "annotation_hash": str(row.get("annotation_hash") or "").strip(),
        "projection_id": str(row.get("projection_id") or "").strip(),
    }
    return scope if all(scope.values()) else None


def preview_targeted_scope(
    conn: Any,
    *,
    document_id: str,
    objective_text: str,
    actor_user_id: str,
) -> dict[str, Any]:
    objective = str(objective_text or "").strip()
    if not objective:
        raise ValueError("targeted_objective_required")
    actor = str(actor_user_id or "").strip()
    if not actor:
        raise ValueError("document_retrieval_authorization_required")
    from app.services.document_retrieval_gateway import (
        AuthorizationContext,
        RequestedScope,
        search as search_documents,
    )

    authorization_context = AuthorizationContext(
        kind="user_chat",
        actor_user_id=actor,
    )
    source = resolve_current_source_run(conn, document_id)
    _source_dir, source_manifest, packet, structure = _source_artifacts(
        source["source_run_id"], conn=conn, parse_run_id=source.get("parse_run_id"),
        source_document_id=source.get("source_document_id"),
    )
    if source_manifest.get(EXCLUDED_PAGES, []) != source.get(EXCLUDED_PAGES, []):
        raise ValueError("targeted_source_stale")
    exhaustive_requested = bool(
        re.search(r"(?:全篇|全文|全部|所有章节|全量)", objective)
    )
    hits_by_chunk: dict[str, dict[str, Any]] = {}
    retrieval_runs: list[dict[str, Any]] = []
    for query in ([] if exhaustive_requested else _objective_queries(objective)):
        canonical_doc_id = str(source.get("source_document_id") or "").strip()
        source_run_id = str(source.get("source_run_id") or "").strip()
        bundle = search_documents(
            conn,
            query=query,
            authorization_context=authorization_context,
            requested_scope=RequestedScope(
                requested_doc_ids=(canonical_doc_id,) if canonical_doc_id else (),
                document_source_run_ids=(source_run_id,) if not canonical_doc_id and source_run_id else (),
            ),
            candidate_budget=12,
            context_token_budget=0,
        )
        projection_id = source.get("retrieval_projection_id")
        query_hits = [
            hit for hit in bundle.candidates
            if not projection_id or (
                (hit.get("parse_run_id") or hit.get("run_id")) == source["parse_run_id"]
                and hit.get("projection_id") == projection_id
            )
        ]
        retrieval_meta = {
            "retrieval_mode": "document_retrieval_gateway",
            "retrieval_contract_version": bundle.trace.get("retrieval_contract_version"),
            "authorization_scope_hash": bundle.trace.get("authorization_scope_hash"),
            "semantic_ready": any(
                float(hit.get("_semantic_score") or 0.0) > 0 for hit in query_hits
            ),
        }
        retrieval_runs.append({"query": query, **retrieval_meta})
        for hit in query_hits:
            key = str(hit.get("chunk_id") or hit.get("paragraph_id") or "")
            if not key:
                continue
            existing = hits_by_chunk.get(key)
            if existing is None or float(hit.get("score") or 0) > float(existing.get("score") or 0):
                hits_by_chunk[key] = hit
    structure_nodes = [
        node for node in (structure.get("nodes") or []) if isinstance(node, dict)
    ]
    structural_coverage_receipt: dict[str, Any] | None = None
    structural_limitations: list[str] = []
    excluded = source_manifest.get(EXCLUDED_PAGES, [])
    if excluded:
        structural_limitations.append(PARTIAL_CODE)
    if exhaustive_requested:
        enumerated_ids = [
            str(node.get("structure_node_id") or "").strip()
            for node in structure_nodes
        ]
        exact_scope = _active_structural_scope(
            conn,
            source_document_id=str(source.get("source_document_id") or ""),
            parse_run_id=str(source.get("parse_run_id") or ""),
        )
        if not excluded and exact_scope and enumerated_ids and all(enumerated_ids):
            unit_hashes = {
                str(node["structure_node_id"]): _hash(node)
                for node in structure_nodes
            }
            structural_coverage_receipt = issue_structural_receipt(
                kind="section",
                exact_document_scope=exact_scope,
                anchor_identity={
                    "kind": "whole_document_structure_directory",
                    "objective_hash": _hash(objective),
                },
                predicate={"mode": "all_structure_nodes"},
                expected_unit_ids=enumerated_ids,
                returned_unit_ids=enumerated_ids,
                unit_hashes=unit_hashes,
                traversal_ledger=[
                    {
                        "structure_node_id": node_id,
                        "unit_hash": unit_hashes[node_id],
                        "state": "enumerated",
                    }
                    for node_id in enumerated_ids
                ],
            )
        elif not excluded:
            structural_limitations.append(
                "structural_scope_identity_unavailable"
                if exact_scope is None
                else "structure_directory_unavailable"
            )
        retrieval_runs.append(
            {
                "query": objective,
                "retrieval_mode": "document_ir_exact_structural_scan",
                "coverage_receipt": structural_coverage_receipt,
                "limitations": list(structural_limitations),
            }
        )
    hits = list(hits_by_chunk.values())
    hit_blocks: set[str] = set()
    hit_tables: set[str] = set()
    preview_by_identity: dict[tuple[str, str], str] = {}
    for hit in hits:
        kind, identity = _hit_source_identity(hit)
        if not identity:
            continue
        (hit_blocks if kind == "block" else hit_tables).add(identity)
        preview_by_identity[(kind, identity)] = str(hit.get("text") or "")[:280]

    block_by_id = {
        str(block.get("block_id") or ""): block
        for block in packet.get("blocks") or []
        if str(block.get("block_id") or "")
    }
    node_tables = _node_table_ids(packet, structure)
    statuses = _table_statuses(conn, source["parse_run_id"])
    selectable_node_ids = [
        str(node.get("structure_node_id") or "")
        for node in structure.get("nodes") or []
        if node.get("eligible_for_distillation")
        and all(
            statuses.get(table_id) in TRUSTED_TABLE_STATUS
            for table_id in node_tables.get(str(node.get("structure_node_id") or "")) or set()
        )
    ]
    unit_count_by_node: dict[str, int] = {}
    if selectable_node_ids:
        estimate_contract = scope_engine.build_scope_contract(
            structure,
            {
                "mode": "selected",
                "objective_text": objective,
                "selected_structure_node_ids": selectable_node_ids,
            },
            confirmed_by="scope_preview",
            confirmed_at="preview",
        )
        for unit in scope_engine.build_structure_units(
            source_manifest,
            packet,
            structure,
            estimate_contract,
        ):
            node_id = str(unit.get("structure_node_id") or "")
            unit_count_by_node[node_id] = unit_count_by_node.get(node_id, 0) + 1
    suggestions: list[dict[str, Any]] = []
    full_directory: list[dict[str, Any]] = []
    for node in structure_nodes:
        node_id = str(node.get("structure_node_id") or "")
        parent_ids = {
            str((block_by_id.get(str(block_id)) or {}).get("parent_page_block_id") or "")
            for block_id in node.get("structural_block_ids") or []
        }
        table_ids = node_tables.get(node_id) or set()
        matched = bool(
            exhaustive_requested
            or parent_ids.intersection(hit_blocks)
            or table_ids.intersection(hit_tables)
        )
        untrusted = sorted(
            table_id for table_id in table_ids if statuses.get(table_id) not in TRUSTED_TABLE_STATUS
        )
        eligible = bool(node.get("eligible_for_distillation"))
        preview = ""
        for identity in sorted(parent_ids.intersection(hit_blocks)):
            preview = preview_by_identity.get(("block", identity), "")
            if preview:
                break
        if not preview:
            for identity in sorted(table_ids.intersection(hit_tables)):
                preview = preview_by_identity.get(("table", identity), "")
                if preview:
                    break
        record = {
            "structure_node_id": node_id,
            "label": str(node.get("label") or "未命名范围"),
            "role": str(node.get("role") or "other"),
            "page_numbers": list(node.get("page_numbers") or []),
            "matched": matched,
            "preview": preview,
            "table_ids": sorted(table_ids),
            "eligible": eligible,
            "estimated_unit_count": unit_count_by_node.get(node_id, 0),
            "blocked": bool(untrusted) or not eligible,
            "blocking_reason": (
                "table_structure_untrusted"
                if untrusted
                else "scope_not_eligible"
                if not eligible
                else ""
            ),
            "untrusted_table_ids": untrusted,
        }
        full_directory.append(record)
        if matched:
            suggestions.append(record)
    current = fetch_one(
        conn,
        "SELECT version_id FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current'",
        (document_id,),
    )
    suggested_unit_count = sum(
        int(row.get("estimated_unit_count") or 0)
        for row in suggestions
        if not row["blocked"]
    )
    blocked_suggestions = [
        row["structure_node_id"] for row in suggestions if row["blocked"]
    ]
    if exhaustive_requested and blocked_suggestions:
        structural_limitations.append("targeted_scope_contains_blocked_nodes")
    return {
        **source,
        "objective_text": objective,
        "objective_hash": _hash(objective),
        "expected_current_version_id": str((current or {}).get("version_id") or "") or None,
        "suggestions": suggestions,
        "full_directory": full_directory,
        "suggested_structure_node_ids": [
            row["structure_node_id"] for row in suggestions if not row["blocked"]
        ],
        "retrieval": {
            "query_count": len(retrieval_runs),
            "queries": retrieval_runs,
            "unique_hit_count": len(hits),
            "coverage_receipt": structural_coverage_receipt,
            "limitations": list(dict.fromkeys(structural_limitations)),
            "blocked_structure_node_ids": blocked_suggestions,
        },
        "scope_resolution_status": (
            "complete"
            if exhaustive_requested
            and structural_coverage_receipt
            and structural_coverage_receipt.get("complete")
            and not blocked_suggestions
            else "partial"
            if suggestions
            else "needs_clarification"
        ),
        "estimated_unit_count": suggested_unit_count,
        "maximum_model_calls": 2 * suggested_unit_count,
    }


def _active_targeted_draft(
    document_id: str,
    *,
    conn: Any | None = None,
    statuses: set[str] | None = None,
) -> dict[str, Any] | None:
    blocking = statuses if statuses is not None else TARGETED_NON_TERMINAL
    if not WORKBENCH_ROOT.exists():
        return None
    registered_run_ids = (
        {
            str(row.get("run_id") or "")
            for row in fetch_all(
                conn,
                "SELECT run_id FROM distilled_document_versions WHERE document_id=%s",
                (document_id,),
            )
            if str(row.get("run_id") or "")
        }
        if conn is not None
        else set()
    )
    for candidate in WORKBENCH_ROOT.iterdir():
        path = candidate / "source_manifest.json"
        if not candidate.is_dir() or not path.is_file():
            continue
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        governance = manifest.get("document_governance") if isinstance(manifest.get("document_governance"), dict) else {}
        status = str(manifest.get("targeted_status") or "")
        if (
            manifest.get("run_kind") == "targeted_derivation"
            and str(governance.get("document_id") or manifest.get("document_id") or "") == document_id
            and str(manifest.get("run_id") or candidate.name) not in registered_run_ids
            and status in blocking
        ):
            return manifest
    return None


def active_targeted_execution_draft(
    document_id: str,
    *,
    conn: Any | None = None,
) -> dict[str, Any] | None:
    """The one execution/recovery target that blocks creating another one."""
    return _active_targeted_draft(
        document_id,
        conn=conn,
        statuses=TARGETED_EXECUTION_BLOCKING,
    )


def reviewable_targeted_run(document_id: str, run_id: str) -> dict[str, Any]:
    """Read one named target's manifest and prove it is this document's to publish.

    Addressed by ``document_id`` + ``run_id`` on purpose. Now that two targets
    can sit in review at once, "the active draft happens to be this run" is no
    longer an identity check — a directory scan would answer with whichever
    draft it reached first, and the other pending target would either be
    publishable by accident or refused forever.
    """
    manifest = load_manifest(_run_dir(run_id))
    governance = manifest.get("document_governance")
    governance = governance if isinstance(governance, dict) else {}
    if (
        manifest.get("run_kind") != "targeted_derivation"
        or str(governance.get("document_id") or manifest.get("document_id") or "")
        != str(document_id)
    ):
        raise ValueError("distilled_run_document_mismatch")
    if str(manifest.get("targeted_status") or "") != "review_pending":
        raise ValueError("targeted_draft_conflict")
    return manifest


def _read_current_version_id(conn: Any, document_id: str) -> str | None:
    """The current version, read for *lineage only*.

    Creating or retrying a target is baselined on the source anchor, never on the
    document's current 整理结果: asserting the latter is what made publishing one
    target expire every other pending target. The value is still recorded as the
    creation-time parent so a merge can explain where a target came from.
    """
    current = fetch_one(
        conn,
        "SELECT version_id FROM distilled_document_versions WHERE document_id=%s AND lifecycle_status='current'",
        (document_id,),
    )
    return str((current or {}).get("version_id") or "") or None


def create_targeted_derivation(
    conn: Any,
    *,
    document_id: str,
    objective_text: str,
    objective_hash: str,
    source_run_id: str = "",
    source_document_id: str | None = None,
    parse_run_id: str,
    document_ir_hash: str,
    selected_structure_node_ids: list[str],
    model_transmission_authorized: bool,
    created_by: str,
) -> dict[str, Any]:
    objective = str(objective_text or "").strip()
    if not objective or _hash(objective) != str(objective_hash or ""):
        raise ValueError("targeted_objective_hash_mismatch")
    selected = list(dict.fromkeys(str(value or "").strip() for value in selected_structure_node_ids))
    if not selected or any(not value for value in selected):
        raise ValueError("targeted_scope_empty")
    if not model_transmission_authorized:
        raise ValueError("model_transmission_not_authorized")

    document = get_document(conn, document_id, lock=True)
    source = resolve_current_source_run(conn, document_id, lock=False)
    if (
        str(source.get("source_run_id") or "") != str(source_run_id or "")
        or str(source.get("source_document_id") or "")
        != str(source_document_id or "")
        or source["parse_run_id"] != parse_run_id
        or source["document_ir_hash"] != document_ir_hash
    ):
        raise ValueError("targeted_source_stale")
    # Lineage only — never a CAS. See `_read_current_version_id`.
    parent_version_id = _read_current_version_id(conn, document_id)
    active = _active_targeted_draft(
        document_id,
        conn=conn,
        statuses=TARGETED_EXECUTION_BLOCKING,
    )
    if active:
        raise ValueError("targeted_draft_already_active")
    exact_route = require_exact_task_route(
        conn,
        task_name=DOCUMENT_DISTILLATION_EXTRACT_TASK,
    )
    exact_model_identity = " ".join(
        str(exact_route.get(key) or "")
        for key in ("model_id", "model_alias", "model_name")
    ).lower()
    if is_forbidden_model(exact_model_identity):
        raise ValueError("targeted_model_forbidden")

    source_dir, source_manifest, packet, structure = _source_artifacts(
        source_run_id, conn=conn, parse_run_id=parse_run_id, source_document_id=source_document_id
    )
    if source_manifest.get(EXCLUDED_PAGES, []) != source.get(EXCLUDED_PAGES, []):
        raise ValueError("targeted_source_stale")
    node_ids = {
        str(node.get("structure_node_id") or "") for node in structure.get("nodes") or []
    }
    if not set(selected).issubset(node_ids):
        raise ValueError("targeted_scope_stale")
    statuses = _table_statuses(conn, parse_run_id)
    node_tables = _node_table_ids(packet, structure)
    if any(
        statuses.get(table_id) not in TRUSTED_TABLE_STATUS
        for node_id in selected
        for table_id in node_tables.get(node_id) or set()
    ):
        raise ValueError("table_structure_untrusted")

    file_row = fetch_one(conn, "SELECT * FROM files WHERE file_id=%s", (source["source_file_id"],))
    if not file_row:
        raise ValueError("source_file_not_found")
    run_id = "targeted_" + uuid.uuid4().hex
    run_dir = _run_dir(run_id)
    try:
        manifest = create_run_manifest(
            run_dir,
            file_row=file_row,
            source_title=str(source_manifest.get("source_title") or document["title"]),
            source_doc_type=str(source_manifest.get("source_doc_type") or "other"),
            source_authority=str(source_manifest.get("source_authority") or document.get("source_authority") or "unknown"),
            source_clearance=str(source_manifest.get("source_clearance") or "local_only"),
            phi_attestation=False,
            parse_strategy=str(source_manifest.get("parse_strategy") or "fast"),
            ocr_transmission_authorized=bool(source_manifest.get("ocr_transmission_authorized")),
            model_transmission_authorized=True,
            model_id="",
            reviewer_model_id="",
            review_mode="human_only",
            created_by=created_by,
            run_kind="targeted_derivation",
        )
        bind_document_governance(
            run_dir,
            document_id=document_id,
            logical_source_key=str(document.get("logical_source_key") or ""),
            parent_version_id=parent_version_id,
        )
        _atomic_write_json(run_dir / "structural_packet.json", packet)
        _atomic_write_json(run_dir / "structure_map.json", structure)
        manifest = load_manifest(run_dir)
        manifest.update(
            {
                "targeted_status": "prepared",
                "source_run_id": source_run_id or None,
                "source_document_id": source_document_id or None,
                "source_parse_run_id": parse_run_id,
                "source_document_ir_hash": document_ir_hash,
                "parse_run_id": parse_run_id,
                "document_ir_hash": document_ir_hash,
                "document_ir_path": _document_ir_path_for_manifest(source_dir),
                **({EXCLUDED_PAGES: source_manifest[EXCLUDED_PAGES]} if source_manifest.get(EXCLUDED_PAGES) else {}),
                "objective_text": objective,
                "objective_hash": objective_hash,
                # Creation-time lineage, recorded so a later merge can explain
                # provenance. It is not a publish baseline and nothing compares
                # against it.
                "created_against_version_id": parent_version_id,
                "prompt_path": "backend/app/llm/prompts/tasks/document_distillation_extract.md",
                "prompt_hash": str(source_manifest.get("prompt_hash") or ""),
                "artifact_mode": SCOPE_ARTIFACT_MODE,
                # Frozen per run. Changing the environment later cannot alter
                # an already prepared derivation's extraction semantics.
                "extraction_engine": get_settings().grounded_extraction_engine,
            }
        )
        _atomic_write_json(run_dir / "source_manifest.json", manifest)
        snapshots = bind_model_authorization(run_dir)
        resolved = snapshots.get("distiller") or {}
        if (
            str(resolved.get("model_id") or "")
            != str(exact_route.get("model_id") or "")
            or str(resolved.get("provider_id") or "")
            != str(exact_route.get("provider_id") or "")
        ):
            raise DocumentDistillationError("targeted_model_route_drift")
        model_identity = " ".join(
            str(resolved.get(key) or "") for key in ("model_id", "model_alias", "model_name")
        ).lower()
        if is_forbidden_model(model_identity):
            raise ValueError("targeted_model_forbidden")
        manifest = load_manifest(run_dir)
        manifest["registry_snapshot"] = snapshots
        _atomic_write_json(run_dir / "source_manifest.json", manifest)
        _atomic_write_json(
            run_dir / "preflight.json",
            {
                "run_id": run_id,
                "source_run_id": source_run_id or None,
                "source_document_id": source_document_id or None,
                "parse_run_id": parse_run_id,
                "document_ir_hash": document_ir_hash,
                "objective_hash": objective_hash,
                "scope_confirmation_required": True,
                "document_source_retrieval": {
                    "chunk_count": source.get("source_chunk_count"),
                    "retrieval_mode": "canonical_kb"
                    if source.get("source_document_id")
                    else "document_source",
                },
                "created_at": utc_now_iso(),
            },
        )
        confirmed = confirm_distillation_scope(
            run_dir,
            {
                "mode": "selected",
                "objective_text": objective,
                "selected_structure_node_ids": selected,
                "selected_knowledge_types": [],
                "desired_outlets": ["source_rag_only"],
            },
            confirmed_by=created_by,
        )
        manifest = load_manifest(run_dir)
        manifest["targeted_status"] = "prepared"
        _atomic_write_json(run_dir / "source_manifest.json", manifest)
        write_state(
            run_dir,
            stage="preflight_passed",
            status="ready",
            progress_percent=0,
            total_units=int(confirmed["unit_count"]),
        )
        return {
            "run_id": run_id,
            "document_id": document_id,
            "source_run_id": source_run_id or None,
            "source_document_id": source_document_id or None,
            "parse_run_id": parse_run_id,
            "document_ir_hash": document_ir_hash,
            "objective_hash": objective_hash,
            "targeted_status": "prepared",
            "unit_count": int(confirmed["unit_count"]),
            "maximum_model_calls": int(confirmed["unit_count"]) * 2,
            "resolved_model": resolved,
        }
    except Exception:
        if run_dir.exists():
            shutil.rmtree(run_dir, ignore_errors=True)
        raise


def reauthorize_targeted_derivation(
    conn: Any,
    *,
    document_id: str,
    run_id: str,
    reauthorized_by: str,
) -> dict[str, Any]:
    """Rebind only a partially failed draft to the current exact model route.

    Retry is baselined on the source anchor and the model authorization alone.
    The old `expected_current_version_id` equality check meant another target's
    publish permanently locked this one out of retrying.
    """
    document = get_document(conn, document_id, lock=True)
    source = resolve_current_source_run(conn, document_id, lock=False)
    run_dir = _run_dir(run_id)
    with run_lock(run_dir):
        manifest = load_manifest(run_dir)
        governance = manifest.get("document_governance") or {}
        if (
            manifest.get("run_kind") != "targeted_derivation"
            or str(governance.get("document_id") or manifest.get("document_id") or "")
            != str(document["document_id"])
        ):
            raise ValueError("distilled_run_document_mismatch")
        if manifest.get("targeted_status") != "partially_failed":
            raise ValueError("targeted_reauthorization_not_allowed")
        if not manifest.get("model_transmission_authorized"):
            raise ValueError("model_transmission_not_authorized")
        if any(
            str(source.get(source_key) or "") != str(manifest.get(manifest_key) or "")
            for source_key, manifest_key in (
                ("source_document_id", "source_document_id"),
                ("source_run_id", "source_run_id"),
                ("parse_run_id", "source_parse_run_id"),
                ("document_ir_hash", "source_document_ir_hash"),
            )
        ):
            raise ValueError("targeted_source_stale")

    result = reauthorize_failed_targeted_units(
        run_dir,
        reauthorized_by=reauthorized_by,
    )
    return {"document_id": str(document["document_id"]), **result}


def set_targeted_status(
    run_id: str,
    status: str,
    *,
    expected_document_id: str | None = None,
) -> dict[str, Any]:
    if status not in TARGETED_NON_TERMINAL | TARGETED_TERMINAL:
        raise ValueError("targeted_status_invalid")
    run_dir = _run_dir(run_id)
    with run_lock(run_dir):
        manifest = load_manifest(run_dir)
        if manifest.get("run_kind") != "targeted_derivation":
            raise ValueError("targeted_run_required")
        document_id = str(
            (manifest.get("document_governance") or {}).get("document_id")
            or manifest.get("document_id")
            or ""
        )
        if expected_document_id is not None and document_id != expected_document_id:
            raise ValueError("distilled_run_document_mismatch")
        manifest["targeted_status"] = status
        manifest["targeted_status_updated_at"] = utc_now_iso()
        _atomic_write_json(run_dir / "source_manifest.json", manifest)
    return {
        "run_id": run_id,
        "targeted_status": status,
        "document_id": document_id,
    }
