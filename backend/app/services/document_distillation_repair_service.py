from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from app.core.database import execute, fetch_all, fetch_one
from app.services.knowledge_item_service import (
    _upsert_capsule,
    _upsert_item,
    _stable_id,
    compute_item_hash,
    compute_knowledge_staging_collection_hash_v3a1b1,
    source_ref_complete,
    utc_now_iso,
)
from app.services.document_grounded_chat_service import (
    DIRECT_SOURCE_ROLES,
    _mask_repeated_margins,
    _page_margin_lines,
    search_run_structural_blocks,
)
from app.services.document_distillation_lifecycle_service import projected_kb_doc_id, set_projected_version_searchable
from app.services.document_distillation_pipeline import (
    candidate_item_hash,
    human_decision_progress,
    load_manifest,
    load_multi_unit_artifacts,
)
from app.skills_runtime.structured_asset_provenance import quote_hash

REQUIRED_REPAIR_REF_FIELDS = {"doc_id", "doc_title", "source_chunk_id", "quote_text", "quote_hash", "owner_type", "owner_id", "paragraph_id", "source_type"}
REPAIR_TYPES = {"claim_correction", "citation_replacement", "omission", "retraction"}
NONTERMINAL_REPAIR_STATUSES = {"draft", "awaiting_review", "approved", "staged"}
MAX_REPAIR_QUOTE_CHARS = 6000
OMISSION_CATEGORY_TO_ITEM_TYPE = {
    "recommendation": "recommendation",
    "dose": "dose",
    "administration": "admin",
    "conditional_indication": "conditional_indication",
    "definition": "definition",
    "policy_constraint": "policy_constraint",
    "evidence_summary": "evidence_summary",
    "other": "other",
}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_json(value).encode()).hexdigest()


def _loads(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return fallback


def _object(value: Any) -> dict[str, Any]:
    parsed = _loads(value, {})
    return dict(parsed) if isinstance(parsed, dict) else {}


def _case_triage_token(case: dict[str, Any]) -> str:
    return _hash({
        "case_id": str(case.get("case_id") or ""),
        "triage_action": str(case.get("triage_action") or ""),
        "status": str(case.get("status") or ""),
        "updated_at": str(case.get("updated_at") or ""),
    })


def _require_repairable_case(
    conn: Any,
    *,
    case_id: str,
    expected_triage_token: str = "",
    lock: bool = True,
) -> dict[str, Any]:
    case = fetch_one(
        conn,
        f"SELECT * FROM document_distillation_remediation_cases WHERE case_id=%s{' FOR UPDATE' if lock else ''}",
        (case_id,),
    )
    if not case:
        raise ValueError("remediation_case_not_found")
    if case.get("triage_action") != "knowledge_repair" or case.get("status") != "deferred_for_repair":
        raise ValueError("remediation_case_no_longer_repairable")
    current_token = _case_triage_token(case)
    if expected_triage_token and expected_triage_token != current_token:
        raise ValueError("remediation_case_no_longer_repairable")
    return case


def _lock_revision_after_case(conn: Any, revision_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    identity = fetch_one(
        conn,
        "SELECT case_id FROM document_distillation_repair_revisions WHERE repair_revision_id=%s",
        (revision_id,),
    )
    if not identity:
        raise ValueError("repair_revision_not_found")
    case = _require_repairable_case(conn, case_id=str(identity["case_id"]))
    revision = fetch_one(
        conn,
        "SELECT * FROM document_distillation_repair_revisions WHERE repair_revision_id=%s FOR UPDATE",
        (revision_id,),
    )
    if not revision:
        raise ValueError("repair_revision_not_found")
    proposal = _loads(revision.get("proposal_json"), {})
    _require_repairable_case(
        conn,
        case_id=str(revision["case_id"]),
        expected_triage_token=str(proposal.get("case_triage_token") or ""),
        lock=False,
    )
    return case, revision


def _semantic_proposal(case_id: str, proposal: dict[str, Any]) -> dict[str, Any]:
    refs = sorted(
        (dict(ref) for ref in proposal.get("source_refs") or [] if isinstance(ref, dict)),
        key=lambda ref: _json({
            "doc_id": ref.get("doc_id"), "source_chunk_id": ref.get("source_chunk_id"),
            "paragraph_id": ref.get("paragraph_id"), "quote_hash": ref.get("quote_hash"),
        }),
    )
    return {
        "case_id": case_id,
        "case_triage_token": str(proposal.get("case_triage_token") or ""),
        "repair_type": str(proposal.get("repair_type") or ""),
        "target_item_id": proposal.get("target_item_id"),
        "target_stable_item_key": proposal.get("target_stable_item_key"),
        "target_item_hash": proposal.get("target_item_hash"),
        "target_source_refs_hash": proposal.get("target_source_refs_hash"),
        "target_structure_node_ids": sorted(str(v) for v in proposal.get("target_structure_node_ids") or []),
        "claim_text": str(proposal.get("claim_text") or ""),
        "item_type": str(proposal.get("item_type") or "recommendation"),
        "subject": proposal.get("subject") or {},
        "source_refs": refs,
        "evidence_selection_provenance": proposal.get("evidence_selection_provenance") or [],
        "repair_note": str(proposal.get("repair_note") or ""),
    }


def _structural_artifacts(run_dir: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    paths = (
        run_dir / "structural_packet.json",
        run_dir / "structure_map.json",
        run_dir / "scope_contract.json",
    )
    if not all(path.is_file() for path in paths):
        raise ValueError("repair_structure_artifacts_missing")
    return tuple(json.loads(path.read_text(encoding="utf-8")) for path in paths)  # type: ignore[return-value]


def _eligible_structural_blocks(run_dir: Path) -> tuple[dict[str, dict[str, Any]], set[str]]:
    packet, structure, scope = _structural_artifacts(run_dir)
    selected_nodes = {str(value) for value in scope.get("selected_structure_node_ids") or []}
    allowed_ids: set[str] = set()
    for node in structure.get("nodes") or []:
        if selected_nodes and str(node.get("structure_node_id") or "") not in selected_nodes:
            continue
        if node.get("status") == "needs_structure_review":
            continue
        allowed_ids.update(str(value) for value in node.get("structural_block_ids") or [])
    blocks = {
        str(block.get("block_id") or ""): block
        for block in packet.get("blocks") or []
        if isinstance(block, dict) and str(block.get("block_id") or "")
    }
    return blocks, allowed_ids


def _canonical_structural_ref(run_dir: Path, block_id: str, *, owner_id: str) -> dict[str, Any]:
    blocks, allowed_ids = _eligible_structural_blocks(run_dir)
    block = blocks.get(block_id)
    if not block or (allowed_ids and block_id not in allowed_ids):
        raise ValueError("repair_evidence_block_unavailable")
    role = str(block.get("source_role") or "").lower()
    if role not in DIRECT_SOURCE_ROLES:
        raise ValueError("repair_evidence_role_forbidden")
    if role == "table_candidate":
        raise ValueError("repair_table_cell_provenance_required")
    raw_text = str(block.get("text") or "")
    stored_hash = str(block.get("raw_text_hash") or block.get("block_hash") or "")
    raw_hash = "sha256:" + hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    if stored_hash and raw_hash != stored_hash:
        raise ValueError("repair_evidence_block_hash_mismatch")
    page_lines, repeated = _page_margin_lines(list(blocks.values()))
    source_text, masked = _mask_repeated_margins(block, page_lines, repeated)
    source_text = source_text.strip()
    if masked:
        raise ValueError("repair_evidence_page_margin_contaminated")
    if not source_text or len(source_text) > MAX_REPAIR_QUOTE_CHARS:
        raise ValueError("repair_evidence_block_unsafe")
    return {
        "doc_id": str(block.get("source_doc_id") or ""),
        "doc_title": str(block.get("source_title") or ""),
        "source_chunk_id": block_id,
        "page_no": block.get("page_no"),
        "section": str(block.get("locator") or f"page:{block.get('page_no') or ''}"),
        "paragraph_id": str(block.get("paragraph_id") or block_id),
        "source_type": "document_distillation_repair_v1",
        "source_role": role,
        "retrieval_score": 1.0,
        "owner_type": "recommendation",
        "owner_id": owner_id,
        "quote_text": source_text,
        "quote_hash": quote_hash(source_text),
    }


def resolve_repair_evidence_selections(
    conn: Any,
    *,
    case: dict[str, Any],
    run_dir: Path,
    selections: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    refs: list[dict[str, Any]] = []
    provenance: list[dict[str, Any]] = []
    for selection in selections:
        if not isinstance(selection, dict):
            raise ValueError("repair_evidence_selection_invalid")
        kind = str(selection.get("kind") or "")
        if kind == "approved_ref":
            item_id = str(selection.get("item_id") or "")
            ref_index = selection.get("ref_index")
            if not item_id or not isinstance(ref_index, int) or ref_index < 0:
                raise ValueError("repair_evidence_selection_invalid")
            item = fetch_one(
                conn,
                "SELECT source_refs_json FROM knowledge_items WHERE item_id=%s AND collection_id=%s AND review_status='approved' AND stale=false",
                (item_id, case.get("collection_id")),
            )
            item_refs = _loads(item.get("source_refs_json"), []) if item else []
            if ref_index >= len(item_refs) or not isinstance(item_refs[ref_index], dict):
                raise ValueError("repair_evidence_approved_ref_unavailable")
            ref = dict(item_refs[ref_index])
            if not REQUIRED_REPAIR_REF_FIELDS.issubset(ref) or not source_ref_complete(ref):
                raise ValueError("repair_source_refs_incomplete")
            refs.append(ref)
            provenance.append({"kind": kind, "item_id": item_id, "ref_index": ref_index})
            continue
        if kind == "structural_block":
            block_id = str(selection.get("structural_block_id") or "")
            if not block_id:
                raise ValueError("repair_evidence_selection_invalid")
            refs.append(_canonical_structural_ref(run_dir, block_id, owner_id=str(case["case_id"])))
            provenance.append({"kind": kind, "structural_block_id": block_id})
            continue
        if kind == "candidate_ref":
            candidate_item_id = str(selection.get("candidate_item_id") or "")
            expected_candidate_hash = str(selection.get("expected_candidate_hash") or "")
            if not candidate_item_id or not expected_candidate_hash:
                raise ValueError("repair_evidence_selection_invalid")
            if str(case.get("run_id") or "") != run_dir.name:
                raise ValueError("remediation_case_run_mismatch")
            manifest = load_manifest(run_dir)
            artifacts = load_multi_unit_artifacts(run_dir)
            candidate = next(
                (
                    value
                    for value in artifacts.get("knowledge_items") or []
                    if isinstance(value, dict) and str(value.get("item_id") or "") == candidate_item_id
                ),
                None,
            )
            if not candidate or candidate_item_hash(candidate) != expected_candidate_hash:
                raise ValueError("repair_candidate_hash_mismatch")
            decisions = {
                str(value.get("item_id") or ""): str(value.get("action") or "")
                for value in human_decision_progress(run_dir).get("decisions") or []
                if isinstance(value, dict)
            }
            if decisions.get(candidate_item_id) == "accept":
                raise ValueError("repair_candidate_already_accepted")
            approved_rows = fetch_all(
                conn,
                "SELECT normalized_payload_json FROM knowledge_items WHERE collection_id=%s AND review_status='approved' AND stale=false",
                (case.get("collection_id"),),
            )
            for row in approved_rows:
                payload = _loads(row.get("normalized_payload_json"), {})
                meta = payload.get("_workbench") if isinstance(payload, dict) else {}
                if isinstance(meta, dict) and str(meta.get("workbench_item_id") or "") == candidate_item_id:
                    raise ValueError("repair_candidate_already_approved")
            blocks, allowed_ids = _eligible_structural_blocks(run_dir)
            candidate_refs = candidate.get("source_refs") if isinstance(candidate.get("source_refs"), list) else []
            if not candidate_refs:
                raise ValueError("repair_source_refs_incomplete")
            for ref_index, value in enumerate(candidate_refs):
                if not isinstance(value, dict):
                    raise ValueError("repair_source_refs_incomplete")
                ref = dict(value)
                block_id = str(ref.get("source_chunk_id") or "")
                role = str(ref.get("source_role") or "").lower()
                if block_id not in blocks or (allowed_ids and block_id not in allowed_ids):
                    raise ValueError("repair_evidence_block_unavailable")
                if role not in DIRECT_SOURCE_ROLES:
                    raise ValueError("repair_evidence_role_forbidden")
                if role == "table_candidate" and not all(
                    isinstance(ref.get(key), int) for key in ("raw_start_offset", "raw_end_offset")
                ):
                    raise ValueError("repair_table_cell_provenance_required")
                if str(ref.get("doc_id") or "") != str(manifest.get("source_id") or ""):
                    raise ValueError("repair_candidate_document_mismatch")
                if quote_hash(str(ref.get("quote_text") or "")) != str(ref.get("quote_hash") or ""):
                    raise ValueError("repair_quote_hash_mismatch")
                if not REQUIRED_REPAIR_REF_FIELDS.issubset(ref) or not source_ref_complete(ref):
                    raise ValueError("repair_source_refs_incomplete")
                refs.append(ref)
                provenance.append(
                    {
                        "kind": kind,
                        "candidate_item_id": candidate_item_id,
                        "expected_candidate_hash": expected_candidate_hash,
                        "ref_index": ref_index,
                    }
                )
            continue
        raise ValueError("repair_evidence_selection_invalid")
    identities: set[str] = set()
    unique_refs: list[dict[str, Any]] = []
    unique_provenance: list[dict[str, Any]] = []
    for ref, source in zip(refs, provenance):
        identity = _hash({
            "doc_id": ref.get("doc_id"),
            "source_chunk_id": ref.get("source_chunk_id"),
            "paragraph_id": ref.get("paragraph_id"),
            "quote_hash": ref.get("quote_hash"),
        })
        if identity in identities:
            continue
        identities.add(identity)
        unique_refs.append(ref)
        unique_provenance.append(source)
    return unique_refs, unique_provenance


def load_remediation_repair_context(
    conn: Any,
    *,
    case_id: str,
    run_dir: Path,
    query: str = "",
) -> dict[str, Any]:
    case = fetch_one(conn, "SELECT * FROM document_distillation_remediation_cases WHERE case_id=%s", (case_id,))
    if not case:
        raise ValueError("remediation_case_not_found")
    version: dict[str, Any] = {}
    projection: dict[str, Any] = {}
    document: dict[str, Any] = {}
    if case.get("version_id"):
        version = fetch_one(conn, "SELECT * FROM distilled_document_versions WHERE version_id=%s", (case["version_id"],)) or {}
        if version.get("document_id"):
            document = fetch_one(conn, "SELECT title FROM distilled_documents WHERE document_id=%s", (version["document_id"],)) or {}
            projection = fetch_one(
                conn,
                "SELECT index_status,is_searchable,last_index_error_text FROM kb_documents WHERE doc_id=%s",
                (projected_kb_doc_id(str(case["version_id"])),),
            ) or {}
    message = fetch_one(
        conn,
        "SELECT content,seq FROM chat_messages WHERE message_id=%s AND session_id=%s AND role='assistant'",
        (case["chat_message_id"], case["chat_session_id"]),
    ) or {}
    question = fetch_one(
        conn,
        "SELECT content FROM chat_messages WHERE session_id=%s AND role='user' AND seq<%s ORDER BY seq DESC LIMIT 1",
        (case["chat_session_id"], int(message.get("seq") or 0)),
    ) or {}
    item_ids = [str(value) for value in _loads(case.get("item_ids_json"), []) if str(value)]
    targets: list[dict[str, Any]] = []
    for item_id in item_ids:
        item = fetch_one(
            conn,
            "SELECT item_id,item_type,subject_json,claim_text,source_refs_json,review_status,stale FROM knowledge_items WHERE item_id=%s AND collection_id=%s",
            (item_id, case.get("collection_id")),
        )
        if not item or item.get("review_status") != "approved" or item.get("stale"):
            continue
        refs = []
        for index, ref in enumerate(_loads(item.get("source_refs_json"), [])):
            if not isinstance(ref, dict):
                continue
            refs.append({
                "ref_index": index,
                "source_text": str(ref.get("quote_text") or ""),
                "page_no": ref.get("page_no"),
                "locator": ref.get("section"),
                "source_role": ref.get("source_role"),
                "quote_hash": ref.get("quote_hash"),
            })
        targets.append({
            "item_id": item_id,
            "item_type": item.get("item_type"),
            "statement_text": item.get("claim_text"),
            "subject": _loads(item.get("subject_json"), {}),
            "source_refs": refs,
        })
    structural_candidates: list[dict[str, Any]] = []
    if query.strip():
        blocks, allowed_ids = _eligible_structural_blocks(run_dir)
        for match in search_run_structural_blocks(run_dir, query.strip(), limit=12):
            block_id = str(match.get("block_id") or "")
            block = blocks.get(block_id)
            role = str((block or {}).get("source_role") or "").lower()
            if not block or (allowed_ids and block_id not in allowed_ids) or role not in DIRECT_SOURCE_ROLES or role == "table_candidate":
                continue
            page_lines, repeated = _page_margin_lines(list(blocks.values()))
            source_text, masked = _mask_repeated_margins(block, page_lines, repeated)
            if masked or not source_text.strip() or len(source_text.strip()) > MAX_REPAIR_QUOTE_CHARS:
                continue
            structural_candidates.append({
                "structural_block_id": block_id,
                "source_text": source_text.strip(),
                "page_no": block.get("page_no"),
                "locator": block.get("locator"),
                "source_role": role,
            })
    revisions: list[dict[str, Any]] = []
    for revision in fetch_all(
        conn,
        "SELECT * FROM document_distillation_repair_revisions WHERE case_id=%s ORDER BY created_at DESC",
        (case_id,),
    ):
        proposal = _loads(revision.get("proposal_json"), {})
        revisions.append({
            "repair_revision_id": revision["repair_revision_id"],
            "repair_type": revision["repair_type"],
            "target_item_id": revision.get("target_item_id"),
            "status": revision["status"],
            "created_by": revision["created_by"],
            "reviewed_by": revision.get("reviewed_by"),
            "statement_text": str(proposal.get("claim_text") or ""),
            "repair_note": str(proposal.get("repair_note") or ""),
            "evidence_sources": [
                {
                    "source_text": str(ref.get("quote_text") or ""),
                    "page_no": ref.get("page_no"),
                    "locator": ref.get("section"),
                    "source_role": ref.get("source_role"),
                }
                for ref in proposal.get("source_refs") or []
                if isinstance(ref, dict)
            ],
        })
    return {
        "case": {
            "case_id": case["case_id"],
            "case_type": case["case_type"],
            "triage_action": case.get("triage_action"),
            "status": case["status"],
            "note": case.get("note") or "",
            "version_id": case.get("version_id"),
            "document_id": version.get("document_id"),
            "document_title": document.get("title"),
            "version_number": version.get("version_number"),
            "projection_status": projection.get("index_status") or "not_published",
            "projection_searchable": bool(projection.get("is_searchable")),
        },
        "question_text": str(question.get("content") or ""),
        "answer_text": str(message.get("content") or ""),
        "target_items": targets,
        "structural_candidates": structural_candidates,
        "repair_revisions": revisions,
    }


def create_typed_repair_revision(
    conn: Any,
    *,
    case_id: str,
    payload: dict[str, Any],
    run_dir: Path,
    user_id: str,
) -> dict[str, Any]:
    case = _require_repairable_case(conn, case_id=case_id)
    repair_type = str(payload.get("repair_type") or "")
    if repair_type not in REPAIR_TYPES:
        raise ValueError("repair_type_invalid")
    target_item_id = str(payload.get("target_item_id") or "")
    if repair_type == "omission" and target_item_id:
        raise ValueError("repair_omission_target_forbidden")
    if repair_type != "omission" and not target_item_id:
        raise ValueError("repair_target_item_required")
    case_item_ids = {str(value) for value in _loads(case.get("item_ids_json"), []) if str(value)}
    if repair_type != "omission" and target_item_id not in case_item_ids:
        raise ValueError("repair_target_item_not_in_answer")
    knowledge_category = str(payload.get("knowledge_category") or "").strip()
    topic = str(payload.get("topic") or "").strip()
    if repair_type != "omission" and (knowledge_category or topic):
        raise ValueError("repair_knowledge_category_forbidden")
    if repair_type == "omission":
        knowledge_category = knowledge_category or "recommendation"
        if knowledge_category not in OMISSION_CATEGORY_TO_ITEM_TYPE:
            raise ValueError("repair_knowledge_category_invalid")
    selections = payload.get("evidence_selections") or []
    if repair_type == "retraction":
        if selections:
            raise ValueError("repair_retraction_evidence_forbidden")
        refs, provenance = [], []
    else:
        if not isinstance(selections, list) or not selections:
            raise ValueError("repair_evidence_selection_required")
        refs, provenance = resolve_repair_evidence_selections(
            conn,
            case=case,
            run_dir=run_dir,
            selections=selections,
        )
    proposal = {
        "repair_type": repair_type,
        "target_item_id": target_item_id or None,
        "claim_text": str(payload.get("claim_text") or "").strip(),
        "item_type": OMISSION_CATEGORY_TO_ITEM_TYPE.get(knowledge_category) if repair_type == "omission" else None,
        "subject": {"topic": topic} if repair_type == "omission" and topic else {},
        "source_refs": refs,
        "evidence_selection_provenance": provenance,
        "repair_note": str(payload.get("note") or "").strip(),
    }
    return create_repair_revision(conn, case_id=case_id, proposal=proposal, user_id=user_id)


def create_repair_revision(conn: Any, *, case_id: str, proposal: dict[str, Any], user_id: str) -> dict[str, Any]:
    case = _require_repairable_case(conn, case_id=case_id)
    version_id = case.get("version_id")
    if version_id:
        version = fetch_one(conn, "SELECT * FROM distilled_document_versions WHERE version_id=%s FOR UPDATE", (version_id,))
        if not version or version.get("lifecycle_status") != "current" or version.get("run_id") != case.get("run_id") or version.get("collection_id") != case.get("collection_id"):
            raise ValueError("repair_version_not_current")
    proposal = dict(proposal)
    repair_type = str(proposal.get("repair_type") or "")
    if repair_type not in REPAIR_TYPES:
        raise ValueError("repair_type_invalid")
    target_item_id = str(proposal.get("target_item_id") or "")
    if repair_type == "omission" and target_item_id:
        raise ValueError("repair_omission_target_forbidden")
    if repair_type != "omission" and not target_item_id:
        raise ValueError("repair_target_item_required")
    case_item_ids = {str(value) for value in _loads(case.get("item_ids_json"), []) if str(value)}
    if repair_type != "omission" and target_item_id not in case_item_ids:
        raise ValueError("repair_target_item_not_in_answer")
    target = fetch_one(
        conn,
        "SELECT * FROM knowledge_items WHERE item_id=%s AND collection_id=%s AND review_status='approved' AND stale=false FOR UPDATE",
        (target_item_id, case["collection_id"]),
    ) if target_item_id else None
    if repair_type != "omission" and not target:
        raise ValueError("repair_target_item_unavailable")
    if target:
        proposal["target_item_id"] = target_item_id
        proposal["target_stable_item_key"] = target.get("stable_item_key")
        proposal["target_item_hash"] = target.get("item_hash")
        proposal["target_source_refs_hash"] = target.get("source_refs_hash")
        proposal["item_type"] = target.get("item_type")
        proposal["subject"] = _loads(target.get("subject_json"), {})
        if repair_type in {"citation_replacement", "retraction"}:
            proposal["claim_text"] = target.get("claim_text")
        elif not str(proposal.get("claim_text") or "").strip():
            raise ValueError("repair_claim_text_required")
        if repair_type == "retraction":
            proposal["source_refs"] = []
        elif repair_type == "claim_correction" and not proposal.get("source_refs"):
            proposal["source_refs"] = _loads(target.get("source_refs_json"), [])
    if repair_type == "citation_replacement" and target:
        proposal["claim_text"] = target.get("claim_text")
        proposal["item_type"] = target.get("item_type")
        proposal["subject"] = _loads(target.get("subject_json"), {})
    if repair_type == "omission":
        refs = proposal.get("source_refs") or []
        if not refs:
            raise ValueError("repair_source_refs_incomplete")
        collection = fetch_one(conn, "SELECT source_summary_json FROM knowledge_item_collections WHERE collection_id=%s", (case["collection_id"],)) or {}
        summary = json.loads(collection.get("source_summary_json") or "{}")
        proposal["target_stable_item_key"] = "repair_stable_" + hashlib.sha256(
            _json({
                "source_authority": str(summary.get("source_authority") or "document_distillation"),
                "source_refs": [
                    {
                        "doc_id": ref.get("doc_id"),
                        "source_chunk_id": ref.get("source_chunk_id"),
                        "paragraph_id": ref.get("paragraph_id"),
                        "quote_hash": ref.get("quote_hash"),
                    }
                    for ref in refs if isinstance(ref, dict)
                ],
                "item_type": str(proposal.get("item_type") or "recommendation"),
                "subject": proposal.get("subject") or {},
                "claim_text": str(proposal.get("claim_text") or ""),
            }).encode()
        ).hexdigest()[:32]
    proposal["case_triage_token"] = _case_triage_token(case)
    semantic = _semantic_proposal(case_id, proposal)
    if not semantic["claim_text"] or not semantic["target_stable_item_key"]:
        raise ValueError("repair_proposal_incomplete")
    refs = semantic["source_refs"]
    if repair_type != "retraction" and (not refs or not all(isinstance(ref, dict) and REQUIRED_REPAIR_REF_FIELDS.issubset(ref) and source_ref_complete(ref) for ref in refs)):
        raise ValueError("repair_source_refs_incomplete")
    if repair_type == "retraction" and refs:
        raise ValueError("repair_retraction_source_refs_forbidden")
    proposal_hash = _hash(semantic)
    revision_id = "repair_rev_" + hashlib.sha256(f"{case_id}|{proposal_hash}".encode()).hexdigest()[:32]
    now = utc_now_iso()
    execute(
        conn,
        """INSERT INTO document_distillation_repair_revisions(
          repair_revision_id,case_id,run_id,collection_id,version_id,repair_type,target_item_id,target_stable_item_key,
          target_structure_node_ids_json,proposal_hash,source_manifest_id_before,status,proposal_json,created_by,created_at,updated_at
        ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'awaiting_review',%s,%s,%s,%s)
        ON CONFLICT(repair_revision_id) DO NOTHING""",
        (revision_id, case_id, case["run_id"], case["collection_id"], version_id, semantic["repair_type"], semantic["target_item_id"],
         semantic["target_stable_item_key"], _json(semantic["target_structure_node_ids"]), proposal_hash,
         (json.loads(case.get("context_json") or "{}")).get("source_manifest_id"), _json(semantic), user_id, now, now),
    )
    return fetch_one(conn, "SELECT * FROM document_distillation_repair_revisions WHERE repair_revision_id=%s", (revision_id,)) or {}


def decide_repair_revision(conn: Any, revision_id: str, *, decision: str, user_id: str, note: str = "") -> dict[str, Any]:
    if decision not in {"approved", "rejected"}:
        raise ValueError("repair_decision_invalid")
    if decision == "approved":
        _case, row = _lock_revision_after_case(conn, revision_id)
    else:
        row = fetch_one(conn, "SELECT * FROM document_distillation_repair_revisions WHERE repair_revision_id=%s FOR UPDATE", (revision_id,))
        if not row:
            raise ValueError("repair_revision_not_found")
    if decision == "approved" and row.get("created_by") == user_id:
        raise ValueError("repair_reviewer_not_independent")
    if row["status"] not in {"awaiting_review", decision}:
        raise ValueError("repair_revision_state_conflict")
    now = utc_now_iso()
    execute(conn, "UPDATE document_distillation_repair_revisions SET status=%s,decision_json=%s,reviewed_by=%s,updated_at=%s WHERE repair_revision_id=%s",
            (decision, _json({"decision": decision, "note": note}), user_id, now, revision_id))
    return fetch_one(conn, "SELECT * FROM document_distillation_repair_revisions WHERE repair_revision_id=%s", (revision_id,)) or {}


def stage_repair_revision(conn: Any, revision_id: str, *, user_id: str) -> dict[str, Any]:
    _case, revision = _lock_revision_after_case(conn, revision_id)
    if revision["status"] not in {"approved", "staged"}:
        raise ValueError("repair_revision_not_approved")
    if revision.get("repair_type") == "retraction":
        raise ValueError("repair_retraction_does_not_stage")
    _require_current_bound_version(conn, revision)
    if revision["status"] == "staged" and revision.get("replacement_item_id"):
        item = fetch_one(conn, "SELECT evidence_capsule_ids_json FROM knowledge_items WHERE item_id=%s", (revision["replacement_item_id"],)) or {}
        return {
            "repair_revision_id": revision_id,
            "replacement_item_id": revision["replacement_item_id"],
            "capsule_ids": json.loads(item.get("evidence_capsule_ids_json") or "[]"),
            "status": "staged",
            "idempotent": True,
        }
    proposal = json.loads(revision["proposal_json"])
    collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id=%s FOR UPDATE", (revision["collection_id"],))
    if not collection:
        raise ValueError("knowledge_collection_missing")
    source_summary = json.loads(collection.get("source_summary_json") or "{}")
    manifest_id = str(source_summary.get("source_manifest_id") or revision.get("source_manifest_id_before") or "")
    stable_key = revision["target_stable_item_key"]
    item_id = "workbench_item_" + hashlib.sha256(f"{manifest_id}|{stable_key}|{revision_id}".encode()).hexdigest()[:32]
    now = utc_now_iso()
    refs = proposal["source_refs"]
    capsule_ids: list[str] = []
    for index, ref in enumerate(refs):
        capsule_id = _stable_id("capsule", revision["collection_id"], item_id, str(index), str(ref["quote_hash"]))
        capsule_ids.append(capsule_id)
        _upsert_capsule(conn, {
            "capsule_id": capsule_id, "collection_id": revision["collection_id"], "source_doc_id": ref["doc_id"],
            "source_doc_type": "guideline", "source_title": ref["doc_title"], "page_no": ref.get("page_no"),
            "section": ref.get("section"), "source_chunk_id": ref["source_chunk_id"], "quote_text": ref["quote_text"],
            "quote_hash": ref["quote_hash"], "owner_type": ref["owner_type"], "owner_id": ref["owner_id"],
            "paragraph_id": ref["paragraph_id"], "source_type": ref["source_type"], "retrieval_score": ref.get("retrieval_score"),
            "evidence_grade": None, "detected_topics_json": "[]", "extraction_status": "ok", "review_status": "pending",
            "quality_flags_json": _json({"repair_revision_id": revision_id}), "created_at": now, "updated_at": now,
        })
    item = {
        "item_id": item_id, "collection_id": revision["collection_id"], "source_doc_id": refs[0]["doc_id"],
        "source_authority": source_summary.get("source_authority") or "document_distillation", "source_manifest_id": manifest_id,
        "source_record_id": revision_id, "stable_item_key": stable_key, "identity_quality": "source_record_id",
        "domain": "pharmacy", "knowledge_scope": "document_distillation", "source_doc_type": "guideline",
        "evidence_capsule_ids_json": _json(capsule_ids), "item_type": proposal["item_type"], "subject_json": _json(proposal["subject"]),
        "claim_text": proposal["claim_text"], "normalized_payload_json": _json({"repair_revision_id": revision_id}),
        "applicability_json": "{}", "condition_expression_json": "{}", "required_facts_json": "[]", "evidence_grade": None,
        "alert_level": None, "source_refs_json": _json(refs), "source_refs_hash": _hash(refs), "max_execution_class": "support_only",
        "usage_tags_json": "[]", "runtime_projection_json": "{}", "capability_match_json": "{}", "intended_consumers_json": "[]",
        "review_status": "pending", "quality_flags_json": _json({"repair_revision_id": revision_id, "remediation_stale_reason": f"remediation_pending_activation:{revision_id}"}),
        "normalization_status": "partial", "stale": True, "created_at": now, "updated_at": now,
    }
    item["item_hash"] = compute_item_hash(item)
    _upsert_item(conn, item)
    execute(conn, "UPDATE document_distillation_repair_revisions SET status='staged',replacement_item_id=%s,source_manifest_id_after=%s,updated_at=%s WHERE repair_revision_id=%s",
            (item_id, manifest_id, now, revision_id))
    return {"repair_revision_id": revision_id, "replacement_item_id": item_id, "capsule_ids": capsule_ids, "status": "staged"}


def repair_review_authorized(conn: Any, item: dict[str, Any]) -> bool:
    flags = json.loads(item.get("quality_flags_json") or "{}")
    if not isinstance(flags, dict):
        return False
    revision_id = str(flags.get("repair_revision_id") or "")
    if not revision_id:
        return False
    identity = fetch_one(conn, "SELECT case_id FROM document_distillation_repair_revisions WHERE repair_revision_id=%s", (revision_id,))
    if not identity:
        return False
    try:
        case = _require_repairable_case(conn, case_id=str(identity["case_id"]))
    except ValueError:
        return False
    row = fetch_one(conn, "SELECT * FROM document_distillation_repair_revisions WHERE repair_revision_id=%s FOR UPDATE", (revision_id,))
    proposal = _loads(row.get("proposal_json"), {}) if row else {}
    return bool(
        row
        and proposal.get("case_triage_token") == _case_triage_token(case)
        and row["status"] == "staged"
        and row["replacement_item_id"] == item["item_id"]
        and row["collection_id"] == item["collection_id"]
        and row["target_stable_item_key"] == item["stable_item_key"]
    )


def activate_repair_revision(
    conn: Any,
    revision_id: str,
    *,
    user_id: str,
    expected_proposal_hash: str = "",
    expected_item_hash: str = "",
    expected_source_refs_hash: str = "",
) -> dict[str, Any]:
    initial = fetch_one(conn, "SELECT status FROM document_distillation_repair_revisions WHERE repair_revision_id=%s", (revision_id,))
    if not initial:
        raise ValueError("repair_revision_not_found")
    if initial["status"] == "activated":
        return {"repair_revision_id": revision_id, "status": "activated", "idempotent": True}
    _case, revision = _lock_revision_after_case(conn, revision_id)
    expected_status = "approved" if revision.get("repair_type") == "retraction" else "staged"
    if revision["status"] != expected_status:
        raise ValueError("repair_revision_not_staged")
    version = _require_current_bound_version(conn, revision)
    proposal = _loads(revision.get("proposal_json"), {})
    recomputed_proposal_hash = _hash(proposal)
    if recomputed_proposal_hash != revision["proposal_hash"] or (expected_proposal_hash and expected_proposal_hash != revision["proposal_hash"]):
        raise ValueError("repair_proposal_hash_mismatch")
    collection_id = revision["collection_id"]
    collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id=%s FOR UPDATE", (collection_id,))
    if not collection:
        raise ValueError("knowledge_collection_missing")
    projection_existed = bool(version and set_projected_version_searchable(conn, str(version["version_id"]), False))
    now = utc_now_iso()
    replacement_id: str | None = None
    old: dict[str, Any] | None = None
    if revision["repair_type"] == "retraction":
        old = fetch_one(
            conn,
            "SELECT * FROM knowledge_items WHERE item_id=%s AND collection_id=%s AND review_status='approved' AND stale=false FOR UPDATE",
            (revision.get("target_item_id"), collection_id),
        )
        if not old:
            raise ValueError("repair_target_item_unavailable")
        if old.get("item_hash") != proposal.get("target_item_hash") or old.get("source_refs_hash") != proposal.get("target_source_refs_hash"):
            raise ValueError("repair_target_item_drift")
        flags = _object(old.get("quality_flags_json"))
        flags["remediation_retracted_by"] = revision_id
        execute(conn, "UPDATE knowledge_items SET stale=true,quality_flags_json=%s,updated_at=%s WHERE item_id=%s", (_json(flags), now, old["item_id"]))
    else:
        replacement_id = str(revision.get("replacement_item_id") or "")
        replacement = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id=%s FOR UPDATE", (replacement_id,))
        if not replacement or replacement["review_status"] != "approved" or not replacement["stale"]:
            raise ValueError("repair_replacement_not_approved")
        source_refs = _loads(replacement.get("source_refs_json"), [])
        recomputed_source_refs_hash = _hash(source_refs)
        recomputed_item_hash = compute_item_hash(replacement)
        if recomputed_source_refs_hash != replacement.get("source_refs_hash") or (expected_source_refs_hash and expected_source_refs_hash != replacement.get("source_refs_hash")):
            raise ValueError("repair_source_refs_hash_mismatch")
        if recomputed_item_hash != replacement.get("item_hash") or (expected_item_hash and expected_item_hash != replacement.get("item_hash")):
            raise ValueError("repair_item_hash_mismatch")
        if not source_refs or not all(isinstance(ref, dict) and REQUIRED_REPAIR_REF_FIELDS.issubset(ref) and source_ref_complete(ref) for ref in source_refs):
            raise ValueError("repair_quote_hash_mismatch")
        capsule_ids = _loads(replacement.get("evidence_capsule_ids_json"), [])
        approved_capsules = fetch_all(conn, "SELECT capsule_id,review_status FROM evidence_capsules WHERE capsule_id=ANY(%s)", (capsule_ids,)) if capsule_ids else []
        if len(approved_capsules) != len(capsule_ids) or any(row.get("review_status") != "approved" for row in approved_capsules):
            raise ValueError("repair_capsules_not_approved")
        old = fetch_one(conn, "SELECT * FROM knowledge_items WHERE collection_id=%s AND stable_item_key=%s AND review_status='approved' AND stale=false FOR UPDATE", (collection_id, revision["target_stable_item_key"]))
        if old and old["item_id"] == replacement_id:
            old = None
        if revision["repair_type"] == "omission" and old:
            raise ValueError("repair_omission_stable_key_collision")
        if revision["repair_type"] != "omission":
            if not old or old["item_id"] != revision.get("target_item_id"):
                raise ValueError("repair_target_item_mismatch")
            if old.get("item_hash") != proposal.get("target_item_hash") or old.get("source_refs_hash") != proposal.get("target_source_refs_hash"):
                raise ValueError("repair_target_item_drift")
        if old:
            flags = _object(old.get("quality_flags_json"))
            flags["remediation_superseded_by"] = replacement_id
            execute(conn, "UPDATE knowledge_items SET stale=true,quality_flags_json=%s,updated_at=%s WHERE item_id=%s", (_json(flags), now, old["item_id"]))
        execute(conn, "UPDATE knowledge_items SET stale=false,updated_at=%s WHERE item_id=%s", (now, replacement_id))
    items = fetch_all(conn, "SELECT * FROM knowledge_items WHERE collection_id=%s", (collection_id,))
    capsules = fetch_all(conn, "SELECT * FROM evidence_capsules WHERE collection_id=%s", (collection_id,))
    source_summary = json.loads(collection.get("source_summary_json") or "{}")
    content_hash = compute_knowledge_staging_collection_hash_v3a1b1(source_summary, capsules, items)
    execute(conn, "UPDATE knowledge_item_collections SET content_hash=%s,updated_at=%s WHERE collection_id=%s", (content_hash, now, collection_id))
    if version:
        execute(conn, "UPDATE distilled_document_versions SET collection_content_hash=%s,updated_at=%s WHERE version_id=%s", (content_hash, now, revision["version_id"]))
    execute(conn, "UPDATE document_distillation_repair_revisions SET status='activated',activated_at=%s,updated_at=%s WHERE repair_revision_id=%s", (now, now, revision_id))
    return {
        "repair_revision_id": revision_id,
        "status": "activated",
        "replacement_item_id": replacement_id,
        "superseded_item_id": old and old["item_id"],
        "content_hash": content_hash,
        "version_id": revision.get("version_id"),
        "document_id": version and version.get("document_id"),
        "projection_previously_published": projection_existed,
    }


def triage_remediation_case(
    conn: Any,
    *,
    case_id: str,
    triage_action: str,
    note: str,
    user_id: str,
) -> dict[str, Any]:
    status_by_action = {
        "knowledge_repair": "deferred_for_repair",
        "retrieval_followup": "triaged",
        "redistill": "triaged",
        "no_action": "dismissed",
    }
    if triage_action not in status_by_action:
        raise ValueError("remediation_triage_action_invalid")
    case = fetch_one(conn, "SELECT * FROM document_distillation_remediation_cases WHERE case_id=%s FOR UPDATE", (case_id,))
    if not case:
        raise ValueError("remediation_case_not_found")
    if case.get("status") in {"dismissed", "resolved"}:
        if case.get("triage_action") == triage_action:
            return case
        raise ValueError("remediation_case_no_longer_repairable")
    now = utc_now_iso()
    execute(
        conn,
        """UPDATE document_distillation_remediation_cases
           SET triage_action=%s,status=%s,resolved_by=%s,disposition_note=%s,updated_at=%s
           WHERE case_id=%s""",
        (triage_action, status_by_action[triage_action], user_id, note, now, case_id),
    )
    return fetch_one(conn, "SELECT * FROM document_distillation_remediation_cases WHERE case_id=%s", (case_id,)) or {}


def approve_and_activate_repair_revision(
    conn: Any,
    revision_id: str,
    *,
    user_id: str,
    note: str = "",
) -> dict[str, Any]:
    existing = fetch_one(conn, "SELECT * FROM document_distillation_repair_revisions WHERE repair_revision_id=%s", (revision_id,))
    if not existing:
        raise ValueError("repair_revision_not_found")
    if existing.get("status") == "activated":
        return activate_repair_revision(conn, revision_id, user_id=user_id)
    if existing.get("status") == "awaiting_review":
        approved = decide_repair_revision(conn, revision_id, decision="approved", user_id=user_id, note=note)
    elif existing.get("status") in {"approved", "staged"}:
        approved = existing
    else:
        raise ValueError("repair_revision_state_conflict")
    if approved.get("repair_type") == "retraction":
        return activate_repair_revision(
            conn,
            revision_id,
            user_id=user_id,
            expected_proposal_hash=str(approved.get("proposal_hash") or ""),
        )
    staged = stage_repair_revision(conn, revision_id, user_id=user_id)
    replacement = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id=%s", (staged.get("replacement_item_id"),))
    if not replacement:
        raise ValueError("repair_replacement_missing")
    from app.services.knowledge_item_service import apply_knowledge_item_review_decisions

    review = apply_knowledge_item_review_decisions(
        conn,
        {
            "collection_id": approved["collection_id"],
            "source_manifest_id": replacement.get("source_manifest_id"),
            "reviewer_user_id": user_id,
            "decisions": [{
                "item_id": replacement["item_id"],
                "decision": "approved",
                "review_note": note,
                "expected_item_hash": replacement.get("item_hash"),
                "expected_source_refs_hash": replacement.get("source_refs_hash"),
            }],
        },
        dry_run=False,
    )
    if int(review.get("applied_count") or 0) != 1 or int(review.get("blocked_count") or 0):
        raise ValueError("repair_knowledge_review_blocked")
    return activate_repair_revision(
        conn,
        revision_id,
        user_id=user_id,
        expected_proposal_hash=str(approved.get("proposal_hash") or ""),
        expected_item_hash=str(replacement.get("item_hash") or ""),
        expected_source_refs_hash=str(replacement.get("source_refs_hash") or ""),
    )


def resolve_remediation_case_after_repairs(
    conn: Any,
    *,
    case_id: str,
    run_id: str,
    user_id: str,
) -> dict[str, Any]:
    case = _require_repairable_case(conn, case_id=case_id)
    if str(case.get("run_id") or "") != run_id:
        raise ValueError("remediation_case_run_mismatch")
    revisions = fetch_all(
        conn,
        "SELECT status FROM document_distillation_repair_revisions WHERE case_id=%s FOR UPDATE",
        (case_id,),
    )
    statuses = [str(row.get("status") or "") for row in revisions]
    if any(status in NONTERMINAL_REPAIR_STATUSES for status in statuses):
        raise ValueError("remediation_case_has_unfinished_repairs")
    if "activated" not in statuses:
        raise ValueError("remediation_case_has_no_activated_repair")
    version_id = case.get("version_id")
    if version_id:
        version = fetch_one(conn, "SELECT * FROM distilled_document_versions WHERE version_id=%s FOR UPDATE", (version_id,))
        if not version or version.get("lifecycle_status") != "current":
            raise ValueError("repair_version_not_current")
        if version.get("run_id") != case.get("run_id") or version.get("collection_id") != case.get("collection_id"):
            raise ValueError("repair_version_binding_mismatch")
    now = utc_now_iso()
    execute(
        conn,
        "UPDATE document_distillation_remediation_cases SET status='resolved',resolved_by=%s,updated_at=%s WHERE case_id=%s",
        (user_id, now, case_id),
    )
    return fetch_one(conn, "SELECT * FROM document_distillation_remediation_cases WHERE case_id=%s", (case_id,)) or {}


def refresh_existing_skill_projection_after_repair(conn: Any, activation: dict[str, Any]) -> dict[str, Any]:
    if not activation.get("projection_previously_published"):
        return {"projection_status": "not_published", "projection_searchable": False}
    document_id = str(activation.get("document_id") or "")
    version_id = str(activation.get("version_id") or "")
    if not document_id or not version_id:
        return {"projection_status": "failed", "projection_searchable": False, "error_code": "projection_binding_missing"}
    from app.services.document_distillation_skill_projection_service import project_current_version_to_skill_kb

    try:
        result = project_current_version_to_skill_kb(
            conn,
            document_id=document_id,
            version_id=version_id,
            apply=True,
        )
    except Exception as exc:  # noqa: BLE001 - knowledge is already committed; keep projection fail closed.
        set_projected_version_searchable(conn, version_id, False)
        return {
            "projection_status": "failed",
            "projection_searchable": False,
            "error_code": str(exc) or "projection_refresh_failed",
        }
    return {
        "projection_status": result.get("status"),
        "projection_searchable": result.get("status") == "searchable",
        "retrieval_mode": result.get("retrieval_mode"),
        "semantic_ready": bool(result.get("semantic_ready")),
        "error_code": result.get("error_code"),
    }


def _require_current_bound_version(conn: Any, revision: dict[str, Any]) -> dict[str, Any] | None:
    version_id = revision.get("version_id")
    if not version_id:  # Legacy pre-Phase-B revisions remain readable.
        return None
    version = fetch_one(conn, "SELECT * FROM distilled_document_versions WHERE version_id=%s FOR UPDATE", (version_id,))
    if not version or version.get("lifecycle_status") != "current":
        raise ValueError("repair_version_not_current")
    if version.get("run_id") != revision.get("run_id") or version.get("collection_id") != revision.get("collection_id"):
        raise ValueError("repair_version_binding_mismatch")
    return version


def list_repair_revisions(conn: Any, run_id: str) -> list[dict[str, Any]]:
    return fetch_all(conn, """SELECT r.repair_revision_id,r.case_id,r.run_id,r.collection_id,r.repair_type,
      r.target_item_id,r.target_stable_item_key,r.proposal_hash,r.source_manifest_id_before,r.source_manifest_id_after,
      r.replacement_item_id,r.status,r.created_by,r.reviewed_by,r.created_at,r.updated_at,r.activated_at,
      i.review_status AS replacement_review_status,i.item_hash AS replacement_item_hash,
      i.source_refs_hash AS replacement_source_refs_hash
      FROM document_distillation_repair_revisions r
      LEFT JOIN knowledge_items i ON i.item_id=r.replacement_item_id
      WHERE r.run_id=%s ORDER BY r.created_at DESC""", (run_id,))
