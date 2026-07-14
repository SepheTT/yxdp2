from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.services.chat_service import create_session
from app.services.document_distillation_lifecycle_service import current_version, get_document, resolve_chat_context
from app.services.document_distillation_pipeline import (
    bind_model_authorization,
    bind_document_governance,
    candidate_item_hash,
    create_run_manifest,
    human_decision_progress,
    load_manifest,
    load_multi_unit_artifacts,
    load_structure_artifacts,
    prepare_preflight,
)
from app.services.knowledge_item_service import source_grounding_query_units


def _loads(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return fallback


def _case_document(conn: Any, document_id: str, case_id: str, *, lock: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    suffix = " FOR UPDATE" if lock else ""
    case = fetch_one(
        conn,
        f"""SELECT c.* FROM document_distillation_remediation_cases c
             JOIN distilled_document_versions v ON v.version_id=c.version_id
             WHERE c.case_id=%s AND v.document_id=%s{suffix}""",
        (case_id, document_id),
    )
    if not case:
        raise ValueError("remediation_case_not_found")
    version = fetch_one(
        conn,
        f"SELECT * FROM distilled_document_versions WHERE version_id=%s{suffix}",
        (case.get("version_id"),),
    )
    if not version:
        raise ValueError("distilled_version_not_found")
    return case, version


def _question_for_case(conn: Any, case: dict[str, Any]) -> str:
    assistant = fetch_one(
        conn,
        "SELECT seq FROM chat_messages WHERE session_id=%s AND message_id=%s AND role='assistant'",
        (case["chat_session_id"], case["chat_message_id"]),
    ) or {}
    row = fetch_one(
        conn,
        "SELECT content FROM chat_messages WHERE session_id=%s AND role='user' AND seq<%s ORDER BY seq DESC LIMIT 1",
        (case["chat_session_id"], int(assistant.get("seq") or 0)),
    ) or {}
    return str(row.get("content") or "")


def list_related_candidates(
    conn: Any,
    *,
    document_id: str,
    case_id: str,
    run_dir: Path,
    query: str = "",
) -> dict[str, Any]:
    case, version = _case_document(conn, document_id, case_id)
    if str(case.get("run_id") or "") != run_dir.name or str(version.get("run_id") or "") != run_dir.name:
        raise ValueError("remediation_case_run_mismatch")
    manifest = load_manifest(run_dir)
    artifacts = load_multi_unit_artifacts(run_dir)
    progress = human_decision_progress(run_dir)
    decisions = {
        str(value.get("item_id") or ""): str(value.get("action") or "")
        for value in progress.get("decisions") or []
        if isinstance(value, dict)
    }
    approved_ids: set[str] = set()
    for row in fetch_all(
        conn,
        "SELECT normalized_payload_json FROM knowledge_items WHERE collection_id=%s AND review_status='approved' AND stale=false",
        (case.get("collection_id"),),
    ):
        payload = _loads(row.get("normalized_payload_json"), {})
        meta = payload.get("_workbench") if isinstance(payload, dict) else {}
        if isinstance(meta, dict) and meta.get("workbench_item_id"):
            approved_ids.add(str(meta["workbench_item_id"]))

    question = query.strip() or _question_for_case(conn, case)
    query_units = source_grounding_query_units(question)
    items: list[dict[str, Any]] = []
    for candidate in artifacts.get("knowledge_items") or []:
        if not isinstance(candidate, dict):
            continue
        item_id = str(candidate.get("item_id") or "")
        statement = str(candidate.get("claim_text") or "")
        subject = candidate.get("subject") if isinstance(candidate.get("subject"), dict) else {}
        candidate_units = source_grounding_query_units(statement + " " + json.dumps(subject, ensure_ascii=False))
        matched = sorted(query_units & candidate_units)
        if query_units and not matched:
            continue
        action = decisions.get(item_id) or "unreviewed"
        if item_id in approved_ids:
            bucket = "approved"
        elif action in {"revise", "reject", "accept"}:
            bucket = action
        else:
            bucket = "unreviewed"
        refs = [value for value in candidate.get("source_refs") or [] if isinstance(value, dict)]
        items.append(
            {
                "candidate_item_id": item_id,
                "statement_text": statement,
                "item_type": str(candidate.get("item_type") or "other"),
                "review_bucket": bucket,
                "page_numbers": sorted({int(ref["page_no"]) for ref in refs if isinstance(ref.get("page_no"), int)}),
                "evidence_count": len(refs),
                "candidate_hash": candidate_item_hash(candidate),
                "matched_terms": matched,
                "match_score": len(matched),
                "can_create_omission": bucket in {"revise", "reject", "unreviewed"},
            }
        )
    items.sort(key=lambda value: (int(value["match_score"]), value["review_bucket"] == "approved", value["candidate_item_id"]), reverse=True)
    return {
        "document_id": document_id,
        "case_id": case_id,
        "run_id": run_dir.name,
        "query_present": bool(question),
        "items": items[:50],
        "buckets": {
            key: len([value for value in items if value["review_bucket"] == key])
            for key in ("approved", "accept", "revise", "reject", "unreviewed")
        },
        "source_id": str(manifest.get("source_id") or ""),
    }


def create_related_redistillation_run(
    conn: Any,
    *,
    document_id: str,
    case_id: str,
    parent_run_dir: Path,
    new_run_dir: Path,
    mode: str,
    selected_structure_node_ids: list[str],
    created_by: str,
) -> dict[str, Any]:
    if mode not in {"related", "full"}:
        raise ValueError("redistill_mode_invalid")
    case, version = _case_document(conn, document_id, case_id, lock=True)
    document = get_document(conn, document_id, lock=True)
    if str(case.get("run_id") or "") != parent_run_dir.name or str(version.get("run_id") or "") != parent_run_dir.name:
        raise ValueError("remediation_case_run_mismatch")
    if version.get("lifecycle_status") != "current":
        raise ValueError("repair_version_not_current")
    if case.get("triage_action") != "redistill" or case.get("status") != "triaged":
        raise ValueError("remediation_case_not_redistill")
    manifest = load_manifest(parent_run_dir)
    file_row = fetch_one(conn, "SELECT * FROM files WHERE file_id=%s", (manifest.get("source_file_id"),))
    if not file_row:
        raise ValueError("source_file_not_found")
    if new_run_dir.exists():
        raise ValueError("redistill_run_exists")

    suggested: list[str] = []
    if mode == "related":
        _packet, structure = load_structure_artifacts(parent_run_dir)
        eligible_nodes = {
            str(node.get("structure_node_id") or ""): node
            for node in structure.get("nodes") or []
            if isinstance(node, dict) and node.get("eligible_for_distillation") is True
        }
        if selected_structure_node_ids:
            if any(node_id not in eligible_nodes for node_id in selected_structure_node_ids):
                raise ValueError("scope_structure_node_unknown")
            suggested = sorted(set(selected_structure_node_ids))
        else:
            block_ids = {str(value) for value in _loads(case.get("structural_block_ids_json"), []) if str(value)}
            item_ids = [str(value) for value in _loads(case.get("item_ids_json"), []) if str(value)]
            if item_ids:
                rows = fetch_all(
                    conn,
                    "SELECT source_refs_json FROM knowledge_items WHERE collection_id=%s AND item_id=ANY(%s)",
                    (case.get("collection_id"), item_ids),
                )
                for row in rows:
                    for ref in _loads(row.get("source_refs_json"), []):
                        if isinstance(ref, dict) and ref.get("source_chunk_id"):
                            block_ids.add(str(ref["source_chunk_id"]))
            for node_id, node in eligible_nodes.items():
                if block_ids & {str(value) for value in node.get("structural_block_ids") or []}:
                    suggested.append(node_id)
            suggested = sorted(set(suggested))
        if not suggested:
            raise ValueError("redistill_related_scope_required")

    create_run_manifest(
        new_run_dir,
        file_row=file_row,
        source_title=str(manifest.get("source_title") or document.get("title") or ""),
        source_doc_type=str(manifest.get("source_doc_type") or "other"),
        source_authority=str(manifest.get("source_authority") or document.get("source_authority") or "unknown"),
        source_clearance=str(manifest.get("source_clearance") or "local_only"),
        phi_attestation=False,
        parse_strategy=str(manifest.get("parse_strategy") or "fast"),
        ocr_transmission_authorized=bool(manifest.get("ocr_transmission_authorized")),
        model_transmission_authorized=bool(manifest.get("model_transmission_authorized")),
        model_id=str(manifest.get("model_id") or ""),
        reviewer_model_id=str(manifest.get("reviewer_model_id") or ""),
        review_mode=str(manifest.get("review_mode") or "human_only"),
        created_by=created_by,
    )
    bind_document_governance(
        new_run_dir,
        document_id=document_id,
        logical_source_key=str(document.get("logical_source_key") or ""),
        parent_version_id=str(version["version_id"]),
        remediation_case_id=case_id,
    )
    bind_model_authorization(new_run_dir)
    preflight = prepare_preflight(new_run_dir)
    return {
        "document_id": document_id,
        "case_id": case_id,
        "run_id": new_run_dir.name,
        "mode": mode,
        "suggested_structure_node_ids": suggested,
        "stage": "scope_pending",
        "next_action": "confirm_scope",
        "preflight": preflight,
    }


def create_retest_session(
    conn: Any,
    *,
    document_id: str,
    case_id: str,
    user_id: str,
    model_name: str | None = None,
) -> dict[str, Any]:
    case, _old_version = _case_document(conn, document_id, case_id, lock=True)
    version = current_version(conn, document_id)
    context = resolve_chat_context(conn, document_id)
    context["remediation_case_id"] = case_id
    session = create_session(
        conn,
        user_id=user_id,
        title=f"复测：{context['document_title']}",
        model_name=model_name,
        document_context=context,
    )
    question = _question_for_case(conn, case)
    existing_context = _loads(case.get("context_json"), {})
    if not isinstance(existing_context, dict):
        existing_context = {}
    existing_context.update(
        {
            "retest_session_id": session["session_id"],
            "retest_version_id": version["version_id"],
            "retest_collection_content_hash": version.get("collection_content_hash"),
        }
    )
    execute(
        conn,
        "UPDATE document_distillation_remediation_cases SET context_json=%s,updated_at=%s WHERE case_id=%s",
        (json.dumps(existing_context, ensure_ascii=False, sort_keys=True), utc_now_iso(), case_id),
    )
    return {**session, "case_id": case_id, "question_text": question}
