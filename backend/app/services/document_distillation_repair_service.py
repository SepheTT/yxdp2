from __future__ import annotations

import hashlib
import json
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

REQUIRED_REPAIR_REF_FIELDS = {"doc_id", "doc_title", "source_chunk_id", "quote_text", "quote_hash", "owner_type", "owner_id", "paragraph_id", "source_type"}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_json(value).encode()).hexdigest()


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
        "repair_type": str(proposal.get("repair_type") or ""),
        "target_item_id": proposal.get("target_item_id"),
        "target_stable_item_key": proposal.get("target_stable_item_key"),
        "target_structure_node_ids": sorted(str(v) for v in proposal.get("target_structure_node_ids") or []),
        "claim_text": str(proposal.get("claim_text") or ""),
        "item_type": str(proposal.get("item_type") or "recommendation"),
        "subject": proposal.get("subject") or {},
        "source_refs": refs,
    }


def create_repair_revision(conn: Any, *, case_id: str, proposal: dict[str, Any], user_id: str) -> dict[str, Any]:
    case = fetch_one(conn, "SELECT * FROM document_distillation_remediation_cases WHERE case_id=%s FOR UPDATE", (case_id,))
    if not case:
        raise ValueError("remediation_case_not_found")
    version_id = case.get("version_id")
    if version_id:
        version = fetch_one(conn, "SELECT * FROM distilled_document_versions WHERE version_id=%s FOR UPDATE", (version_id,))
        if not version or version.get("lifecycle_status") != "current" or version.get("run_id") != case.get("run_id") or version.get("collection_id") != case.get("collection_id"):
            raise ValueError("repair_version_not_current")
    proposal = dict(proposal)
    case_item_ids = json.loads(case.get("item_ids_json") or "[]")
    target_item_id = str(proposal.get("target_item_id") or (case_item_ids[0] if len(case_item_ids) == 1 else ""))
    target = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id=%s AND collection_id=%s", (target_item_id, case["collection_id"])) if target_item_id else None
    if target:
        proposal["target_item_id"] = target_item_id
        proposal["target_stable_item_key"] = target.get("stable_item_key")
        proposal.setdefault("claim_text", target.get("claim_text"))
        proposal.setdefault("item_type", target.get("item_type"))
        proposal.setdefault("subject", json.loads(target.get("subject_json") or "{}"))
        proposal.setdefault("source_refs", json.loads(target.get("source_refs_json") or "[]"))
    if not target and case.get("case_type") == "missing_knowledge":
        refs = proposal.get("source_refs") or []
        if not refs:
            raise ValueError("repair_source_refs_incomplete")
        collection = fetch_one(conn, "SELECT source_summary_json FROM knowledge_item_collections WHERE collection_id=%s", (case["collection_id"],)) or {}
        summary = json.loads(collection.get("source_summary_json") or "{}")
        anchor = refs[0]
        proposal["repair_type"] = "omission"
        proposal["target_stable_item_key"] = "repair_stable_" + hashlib.sha256(
            "|".join((str(summary.get("source_authority") or "document_distillation"), str(anchor.get("doc_id") or ""), str(anchor.get("source_chunk_id") or ""), str(anchor.get("owner_id") or ""), str(proposal.get("item_type") or "recommendation"))).encode()
        ).hexdigest()[:32]
    semantic = _semantic_proposal(case_id, proposal)
    if not semantic["claim_text"] or not semantic["target_stable_item_key"]:
        raise ValueError("repair_proposal_incomplete")
    refs = semantic["source_refs"]
    if not refs or not all(isinstance(ref, dict) and REQUIRED_REPAIR_REF_FIELDS.issubset(ref) and source_ref_complete(ref) for ref in refs):
        raise ValueError("repair_source_refs_incomplete")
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
    revision = fetch_one(conn, "SELECT * FROM document_distillation_repair_revisions WHERE repair_revision_id=%s FOR UPDATE", (revision_id,))
    if not revision or revision["status"] not in {"approved", "staged"}:
        raise ValueError("repair_revision_not_approved")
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
    row = fetch_one(conn, "SELECT * FROM document_distillation_repair_revisions WHERE repair_revision_id=%s FOR UPDATE", (revision_id,))
    return bool(row and row["status"] == "staged" and row["replacement_item_id"] == item["item_id"] and row["collection_id"] == item["collection_id"] and row["target_stable_item_key"] == item["stable_item_key"])


def activate_repair_revision(
    conn: Any,
    revision_id: str,
    *,
    user_id: str,
    expected_proposal_hash: str = "",
    expected_item_hash: str = "",
    expected_source_refs_hash: str = "",
) -> dict[str, Any]:
    revision = fetch_one(conn, "SELECT * FROM document_distillation_repair_revisions WHERE repair_revision_id=%s FOR UPDATE", (revision_id,))
    if not revision:
        raise ValueError("repair_revision_not_found")
    if revision["status"] == "activated":
        return {"repair_revision_id": revision_id, "status": "activated", "idempotent": True}
    if revision["status"] != "staged":
        raise ValueError("repair_revision_not_staged")
    _require_current_bound_version(conn, revision)
    recomputed_proposal_hash = _hash(json.loads(revision["proposal_json"]))
    if recomputed_proposal_hash != revision["proposal_hash"] or (expected_proposal_hash and expected_proposal_hash != revision["proposal_hash"]):
        raise ValueError("repair_proposal_hash_mismatch")
    collection_id, replacement_id = revision["collection_id"], revision["replacement_item_id"]
    collection = fetch_one(conn, "SELECT * FROM knowledge_item_collections WHERE collection_id=%s FOR UPDATE", (collection_id,))
    replacement = fetch_one(conn, "SELECT * FROM knowledge_items WHERE item_id=%s FOR UPDATE", (replacement_id,))
    old = fetch_one(conn, "SELECT * FROM knowledge_items WHERE collection_id=%s AND stable_item_key=%s AND review_status='approved' AND stale=false FOR UPDATE", (collection_id, revision["target_stable_item_key"]))
    if not replacement or replacement["review_status"] != "approved" or not replacement["stale"]:
        raise ValueError("repair_replacement_not_approved")
    source_refs = json.loads(replacement.get("source_refs_json") or "[]")
    recomputed_source_refs_hash = _hash(source_refs)
    recomputed_item_hash = compute_item_hash(replacement)
    if recomputed_source_refs_hash != replacement.get("source_refs_hash") or (expected_source_refs_hash and expected_source_refs_hash != replacement.get("source_refs_hash")):
        raise ValueError("repair_source_refs_hash_mismatch")
    if recomputed_item_hash != replacement.get("item_hash") or (expected_item_hash and expected_item_hash != replacement.get("item_hash")):
        raise ValueError("repair_item_hash_mismatch")
    if not source_refs or not all(isinstance(ref, dict) and REQUIRED_REPAIR_REF_FIELDS.issubset(ref) and source_ref_complete(ref) for ref in source_refs):
        raise ValueError("repair_quote_hash_mismatch")
    capsule_ids = json.loads(replacement.get("evidence_capsule_ids_json") or "[]")
    approved_capsules = fetch_all(conn, "SELECT capsule_id,review_status FROM evidence_capsules WHERE capsule_id=ANY(%s)", (capsule_ids,)) if capsule_ids else []
    if len(approved_capsules) != len(capsule_ids) or any(row.get("review_status") != "approved" for row in approved_capsules):
        raise ValueError("repair_capsules_not_approved")
    if old and old["item_id"] == replacement_id:
        old = None
    if revision["repair_type"] == "omission" and old:
        raise ValueError("repair_omission_stable_key_collision")
    if revision["repair_type"] != "omission" and revision.get("target_item_id") and old and old["item_id"] != revision["target_item_id"]:
        raise ValueError("repair_target_item_mismatch")
    now = utc_now_iso()
    if old:
        flags = json.loads(old.get("quality_flags_json") or "{}")
        flags["remediation_superseded_by"] = replacement_id
        execute(conn, "UPDATE knowledge_items SET stale=true,quality_flags_json=%s,updated_at=%s WHERE item_id=%s", (_json(flags), now, old["item_id"]))
    execute(conn, "UPDATE knowledge_items SET stale=false,updated_at=%s WHERE item_id=%s", (now, replacement_id))
    items = fetch_all(conn, "SELECT * FROM knowledge_items WHERE collection_id=%s", (collection_id,))
    capsules = fetch_all(conn, "SELECT * FROM evidence_capsules WHERE collection_id=%s", (collection_id,))
    source_summary = json.loads(collection.get("source_summary_json") or "{}")
    content_hash = compute_knowledge_staging_collection_hash_v3a1b1(source_summary, capsules, items)
    execute(conn, "UPDATE knowledge_item_collections SET content_hash=%s,updated_at=%s WHERE collection_id=%s", (content_hash, now, collection_id))
    if revision.get("version_id"):
        execute(conn, "UPDATE distilled_document_versions SET collection_content_hash=%s,updated_at=%s WHERE version_id=%s", (content_hash, now, revision["version_id"]))
    execute(conn, "UPDATE document_distillation_repair_revisions SET status='activated',activated_at=%s,updated_at=%s WHERE repair_revision_id=%s", (now, now, revision_id))
    execute(conn, "UPDATE document_distillation_remediation_cases SET status='resolved',resolved_by=%s,updated_at=%s WHERE case_id=%s", (user_id, now, revision["case_id"]))
    return {"repair_revision_id": revision_id, "status": "activated", "replacement_item_id": replacement_id, "superseded_item_id": old and old["item_id"], "content_hash": content_hash}


def _require_current_bound_version(conn: Any, revision: dict[str, Any]) -> None:
    version_id = revision.get("version_id")
    if not version_id:  # Legacy pre-Phase-B revisions remain readable.
        return
    version = fetch_one(conn, "SELECT * FROM distilled_document_versions WHERE version_id=%s FOR UPDATE", (version_id,))
    if not version or version.get("lifecycle_status") != "current":
        raise ValueError("repair_version_not_current")
    if version.get("run_id") != revision.get("run_id") or version.get("collection_id") != revision.get("collection_id"):
        raise ValueError("repair_version_binding_mismatch")


def list_repair_revisions(conn: Any, run_id: str) -> list[dict[str, Any]]:
    return fetch_all(conn, """SELECT r.repair_revision_id,r.case_id,r.run_id,r.collection_id,r.repair_type,
      r.target_item_id,r.target_stable_item_key,r.proposal_hash,r.source_manifest_id_before,r.source_manifest_id_after,
      r.replacement_item_id,r.status,r.created_by,r.reviewed_by,r.created_at,r.updated_at,r.activated_at,
      i.review_status AS replacement_review_status,i.item_hash AS replacement_item_hash,
      i.source_refs_hash AS replacement_source_refs_hash
      FROM document_distillation_repair_revisions r
      LEFT JOIN knowledge_items i ON i.item_id=r.replacement_item_id
      WHERE r.run_id=%s ORDER BY r.created_at DESC""", (run_id,))
