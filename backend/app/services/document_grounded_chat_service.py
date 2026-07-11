from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.services.knowledge_item_service import build_approved_source_grounding_candidates, source_grounding_query_units


EXCLUDED_SOURCE_ROLES = {"bibliography", "author", "metadata", "publication_metadata", "reference"}
CASE_TYPES = {
    "missing_knowledge",
    "knowledge_claim_incorrect",
    "citation_mismatch",
    "source_structure_error",
    "answer_synthesis_error",
    "outside_document",
}


def _loads(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return fallback
    try:
        return json.loads(str(value))
    except (TypeError, ValueError):
        return fallback


def _compact_quote(value: Any, limit: int = 360) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def search_run_structural_blocks(run_dir: Path, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
    packet_path = run_dir / "structural_packet.json"
    scope_path = run_dir / "scope_contract.json"
    if not packet_path.is_file() or not scope_path.is_file():
        return []
    packet = json.loads(packet_path.read_text(encoding="utf-8"))
    scope = json.loads(scope_path.read_text(encoding="utf-8"))
    selected = set(scope.get("selected_structure_node_ids") or [])
    structure_path = run_dir / "structure_map.json"
    structure = json.loads(structure_path.read_text(encoding="utf-8")) if structure_path.is_file() else {}
    allowed_blocks: set[str] = set()
    for node in structure.get("nodes") or []:
        if selected and node.get("structure_node_id") not in selected:
            continue
        allowed_blocks.update(str(value) for value in node.get("structural_block_ids") or [])
    query_units = source_grounding_query_units(query)
    if not query_units:
        return []
    scored: list[tuple[int, str, dict[str, Any]]] = []
    for block in packet.get("blocks") or []:
        block_id = str(block.get("block_id") or "")
        role = str(block.get("source_role") or "").lower()
        if not block_id or (allowed_blocks and block_id not in allowed_blocks) or role in EXCLUDED_SOURCE_ROLES:
            continue
        text = str(block.get("text") or "")
        matched_units = query_units.intersection(source_grounding_query_units(text))
        overlap = len(matched_units)
        minimum_overlap = max(2, (2 * len(query_units) + 2) // 3)
        if overlap < minimum_overlap:
            continue
        scored.append(
            (
                overlap,
                block_id,
                {
                    "block_id": block_id,
                    "source_role": role,
                    "page_no": block.get("page_no"),
                    "locator": block.get("locator"),
                    "raw_text_hash": block.get("raw_text_hash"),
                    "quote_text": text[:1200],
                    "score": overlap,
                    "match_strength": {
                        "matched_unit_count": overlap,
                        "query_unit_count": len(query_units),
                        "coverage": round(overlap / len(query_units), 3),
                    },
                },
            )
        )
    scored.sort(key=lambda value: (-value[0], value[1]))
    return [value[2] for value in scored[: max(0, int(limit))]]


def build_document_grounded_answer(conn: Any, context: dict[str, Any], question: str, run_dir: Path) -> dict[str, Any]:
    collection_id = str(context.get("collection_id") or "")
    approved = build_approved_source_grounding_candidates(conn, collection_id, query=question, limit=5)
    raw_matches = search_run_structural_blocks(run_dir, question, limit=5)
    if approved:
        lines = ["根据这份文档中已经审核批准的知识："]
        citations: list[dict[str, Any]] = []
        for index, item in enumerate(approved, start=1):
            lines.append(f"{index}. {item.get('claim_text')} [{index}]")
            first_ref = next((ref for ref in item.get("source_refs") or [] if ref.get("quote_text")), {})
            if first_ref:
                page = first_ref.get("page_no") or "-"
                lines.append(f"   原文（第 {page} 页）：“{_compact_quote(first_ref.get('quote_text'))}”")
            citations.append(
                {
                    "item_id": item.get("item_id"),
                    "claim_text": item.get("claim_text"),
                    "review_status": item.get("review_status"),
                    "source_refs": item.get("source_refs") or [],
                }
            )
        lines.append("\n以上内容仅表示该文档的已审知识，不替代患者个体化临床判断。")
        return {
            "answer_status": "covered_by_approved_knowledge",
            "answer_markdown": "\n".join(lines),
            "knowledge_citations": citations,
            "raw_block_matches": [],
            "limitations": [],
        }
    if raw_matches:
        excerpts = [
            f"- 第 {match.get('page_no') or '-'} 页：{_compact_quote(match.get('quote_text'), 180)}"
            for match in raw_matches[:1]
        ]
        return {
            "answer_status": "possible_distillation_gap",
            "answer_markdown": "已审核知识中没有找到足以回答该问题的内容，但原文存在可能相关段落。这可能是蒸馏遗漏，需要审核人员确认；以下原文仅用于定位，不作为正式答案。\n\n" + "\n".join(excerpts),
            "knowledge_citations": [],
            "raw_block_matches": raw_matches,
            "limitations": ["gap_detection_is_heuristic", "raw_source_not_approved_knowledge"],
        }
    return {
        "answer_status": "not_found_in_document",
        "answer_markdown": "在这份文档的已审核知识和当前原文范围中都没有找到足够证据回答该问题。",
        "knowledge_citations": [],
        "raw_block_matches": [],
        "limitations": ["document_scope_only"],
    }


def create_remediation_case(
    conn: Any,
    *,
    context: dict[str, Any],
    session_id: str,
    message_id: str,
    case_type: str,
    note: str,
    reported_by: str,
) -> dict[str, Any]:
    if case_type not in CASE_TYPES:
        raise ValueError("remediation_case_type_invalid")
    message = fetch_one(
        conn,
        "SELECT content, artifact_json FROM chat_messages WHERE message_id = %s AND session_id = %s AND role = 'assistant'",
        (message_id, session_id),
    )
    if not message:
        raise ValueError("document_chat_message_not_found")
    artifact = _loads(message.get("artifact_json"), {})
    answer = artifact.get("document_grounded_answer") if isinstance(artifact, dict) else {}
    if not isinstance(answer, dict):
        answer = {}
    case_id = str(uuid.uuid4())
    now = utc_now_iso()
    item_ids = [str(value.get("item_id")) for value in answer.get("knowledge_citations") or [] if value.get("item_id")]
    source_hashes = [
        str(ref.get("quote_hash"))
        for value in answer.get("knowledge_citations") or []
        for ref in value.get("source_refs") or []
        if ref.get("quote_hash")
    ]
    block_ids = [str(value.get("block_id")) for value in answer.get("raw_block_matches") or [] if value.get("block_id")]
    question_row = fetch_one(
        conn,
        "SELECT content FROM chat_messages WHERE session_id = %s AND role = 'user' AND seq < (SELECT seq FROM chat_messages WHERE message_id = %s) ORDER BY seq DESC LIMIT 1",
        (session_id, message_id),
    ) or {}
    question_hash = "sha256:" + hashlib.sha256(str(question_row.get("content") or "").encode("utf-8")).hexdigest()
    execute(
        conn,
        """
        INSERT INTO document_distillation_remediation_cases(
          case_id, run_id, collection_id, chat_session_id, chat_message_id,
          case_type, status, question_hash, answer_status, item_ids_json,
          source_ref_hashes_json, structural_block_ids_json, context_json,
          note, reported_by, created_at, updated_at
        ) VALUES (%s,%s,%s,%s,%s,%s,'reported',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (
            case_id,
            context.get("run_id"),
            context.get("collection_id"),
            session_id,
            message_id,
            case_type,
            question_hash,
            answer.get("answer_status"),
            json.dumps(item_ids),
            json.dumps(source_hashes),
            json.dumps(block_ids),
            json.dumps({"scope_hash": context.get("scope_hash"), "source_manifest_id": context.get("source_manifest_id")}),
            note,
            reported_by,
            now,
            now,
        ),
    )
    return {"case_id": case_id, "case_type": case_type, "status": "reported", "created_at": now}


def list_remediation_cases(conn: Any, run_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        "SELECT * FROM document_distillation_remediation_cases WHERE run_id = %s ORDER BY created_at DESC",
        (run_id,),
    )


def update_remediation_case(conn: Any, case_id: str, *, status: str, note: str, user_id: str) -> dict[str, Any]:
    if status not in {"triaged", "deferred_for_repair", "dismissed", "blocked"}:
        raise ValueError("remediation_status_invalid")
    now = utc_now_iso()
    execute(
        conn,
        "UPDATE document_distillation_remediation_cases SET status = %s, resolved_by = %s, disposition_note = %s, updated_at = %s WHERE case_id = %s",
        (status, user_id, note, now, case_id),
    )
    row = fetch_one(conn, "SELECT * FROM document_distillation_remediation_cases WHERE case_id = %s", (case_id,))
    if not row:
        raise ValueError("remediation_case_not_found")
    return row
