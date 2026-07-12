from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.llm.embedding import embed_texts_with_status
from app.retrieval.linearrag.medical_ner import extract_entities
from app.services.document_grounded_chat_service import (
    DIRECT_SOURCE_ROLES,
    EXCLUDED_SOURCE_ROLES,
    _compact_quote,
    _mask_repeated_margins,
    _page_margin_lines,
    _source_grounding_windows,
    search_run_structural_blocks,
)
from app.services.knowledge_item_service import build_approved_source_grounding_candidates


HARD_ENTITY_TYPES = {"DRUG", "DISEASE", "PROCEDURE"}
HIGH_SPECIFICITY_RE = re.compile(r"[\u4e00-\u9fff]{2,10}(?:病|癌|瘤|综合征|梗死|栓塞|出血|透析|造影|手术)")
APPROVED_SEMANTIC_FLOOR = 0.70
RAW_SEMANTIC_FLOOR = 0.76
MODEL_ID = "bge-m3"
MODEL_DIMENSION = 1024


@dataclass(frozen=True)
class SemanticEntry:
    stable_id: str
    text: str
    vector: list[float]
    payload: dict[str, Any]


@dataclass(frozen=True)
class SemanticSpikeIndex:
    approved: tuple[SemanticEntry, ...]
    raw: tuple[SemanticEntry, ...]
    model_id: str
    dimension: int
    corpus_fingerprint: str


def _cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right)) / max(
        1e-12, math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    )


def _fingerprint(rows: list[tuple[str, str]]) -> str:
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _approved_text(item: dict[str, Any]) -> str:
    subject = item.get("subject") or {}
    bounded = json.dumps(subject, ensure_ascii=False, sort_keys=True)[:500] if isinstance(subject, dict) else ""
    return " ".join((str(item.get("item_type") or ""), str(item.get("claim_text") or ""), bounded)).strip()


def _raw_rows(run_dir: Path) -> list[tuple[str, str, dict[str, Any]]]:
    packet = json.loads((run_dir / "structural_packet.json").read_text(encoding="utf-8"))
    scope = json.loads((run_dir / "scope_contract.json").read_text(encoding="utf-8"))
    structure = json.loads((run_dir / "structure_map.json").read_text(encoding="utf-8"))
    selected = set(scope.get("selected_structure_node_ids") or [])
    allowed: set[str] = set()
    for node in structure.get("nodes") or []:
        if selected and node.get("structure_node_id") not in selected:
            continue
        allowed.update(str(value) for value in node.get("structural_block_ids") or [])
    blocks = list(packet.get("blocks") or [])
    page_lines, repeated = _page_margin_lines(blocks)
    rows: list[tuple[str, str, dict[str, Any]]] = []
    for block in blocks:
        block_id = str(block.get("block_id") or "")
        role = str(block.get("source_role") or "").lower()
        if not block_id or (allowed and block_id not in allowed) or role in EXCLUDED_SOURCE_ROLES:
            continue
        clean, masked = _mask_repeated_margins(block, page_lines, repeated)
        for index, window in enumerate(_source_grounding_windows(clean)):
            if window:
                rows.append((f"{block_id}:w{index}", window, {**block, "source_role": role, "masked_margin_roles": masked, "matched_excerpt": window}))
    return rows


def build_local_semantic_index(conn: Any, collection_id: str, run_dir: Path, *, batch_size: int = 16) -> SemanticSpikeIndex:
    approved_items = build_approved_source_grounding_candidates(conn, collection_id, query="", limit=1000)
    approved_rows = [(str(item["item_id"]), _approved_text(item), item) for item in approved_items]
    raw_rows = _raw_rows(run_dir)
    combined = [("approved", *row) for row in approved_rows] + [("raw", *row) for row in raw_rows]
    vectors: list[list[float]] = []
    for offset in range(0, len(combined), batch_size):
        batch = combined[offset : offset + batch_size]
        values, status = embed_texts_with_status([row[2] for row in batch], model=MODEL_ID, timeout=60)
        if status != "remote_ok" or len(values) != len(batch) or any(len(value) != MODEL_DIMENSION for value in values):
            raise RuntimeError(f"semantic_embedding_preflight_failed:{status}")
        vectors.extend(values)
    approved_entries: list[SemanticEntry] = []
    raw_entries: list[SemanticEntry] = []
    for row, vector in zip(combined, vectors):
        entry = SemanticEntry(stable_id=row[1], text=row[2], vector=vector, payload=row[3])
        (approved_entries if row[0] == "approved" else raw_entries).append(entry)
    return SemanticSpikeIndex(
        approved=tuple(approved_entries), raw=tuple(raw_entries), model_id=MODEL_ID, dimension=MODEL_DIMENSION,
        corpus_fingerprint=_fingerprint([(row[0] + ":" + row[1], hashlib.sha256(row[2].encode()).hexdigest()) for row in combined]),
    )


def hard_context_diagnostics(text: str) -> dict[str, Any]:
    entities = [entity for entity in extract_entities(text) if entity.type in HARD_ENTITY_TYPES]
    covered = [(entity.start, entity.end) for entity in entities]
    unresolved: list[str] = []
    for match in HIGH_SPECIFICITY_RE.finditer(text):
        if not any(start <= match.start() and end >= match.end() for start, end in covered):
            unresolved.append("sha256:" + hashlib.sha256(match.group().encode()).hexdigest())
    return {"entities": entities, "unresolved_hard_entity_spans": sorted(set(unresolved))}


def _context_allows(query: str, candidate: str) -> tuple[bool, dict[str, Any]]:
    diagnostics = hard_context_diagnostics(query)
    if diagnostics["unresolved_hard_entity_spans"]:
        return False, diagnostics
    normalized_candidate = candidate.lower()
    missing = [entity for entity in diagnostics["entities"] if entity.text.lower() not in normalized_candidate]
    return not missing, {**diagnostics, "missing_hard_entity_hashes": ["sha256:" + hashlib.sha256(e.text.encode()).hexdigest() for e in missing]}


def _query_vector(question: str) -> list[float]:
    values, status = embed_texts_with_status([question], model=MODEL_ID, timeout=30)
    if status != "remote_ok" or len(values) != 1 or len(values[0]) != MODEL_DIMENSION:
        raise RuntimeError(f"semantic_query_embedding_failed:{status}")
    return values[0]


def build_hybrid_spike_answer(conn: Any, context: dict[str, Any], question: str, run_dir: Path, index: SemanticSpikeIndex) -> dict[str, Any]:
    collection_id = str(context.get("collection_id") or "")
    lexical_approved = build_approved_source_grounding_candidates(conn, collection_id, query=question, limit=5)
    if lexical_approved:
        return _approved_answer(lexical_approved, "lexical")
    query_vector = _query_vector(question)
    approved_scored = sorted(((_cosine(query_vector, entry.vector), entry) for entry in index.approved), key=lambda row: (-row[0], row[1].stable_id))
    semantic_approved = [entry.payload for score, entry in approved_scored if score >= APPROVED_SEMANTIC_FLOOR and _context_allows(question, entry.text)[0]][:5]
    if semantic_approved:
        return _approved_answer(semantic_approved, "hybrid_semantic")
    lexical_raw = search_run_structural_blocks(run_dir, question, limit=5)
    if lexical_raw:
        return _raw_answer(lexical_raw, "lexical")
    raw_scored = sorted(((_cosine(query_vector, entry.vector), entry) for entry in index.raw), key=lambda row: (-row[0], row[1].stable_id))
    semantic_raw: list[dict[str, Any]] = []
    for score, entry in raw_scored:
        allowed, diagnostics = _context_allows(question, entry.text)
        if score < RAW_SEMANTIC_FLOOR or not allowed:
            continue
        payload = entry.payload
        semantic_raw.append({
            "block_id": payload.get("block_id"), "source_role": payload.get("source_role"), "page_no": payload.get("page_no"),
            "locator": payload.get("locator"), "raw_text_hash": payload.get("raw_text_hash"), "quote_text": str(payload.get("text") or "")[:1200],
            "matched_excerpt": payload.get("matched_excerpt"), "score": round(score, 6),
            "locator_quality": "direct" if payload.get("source_role") in DIRECT_SOURCE_ROLES else "topic_only",
            "match_strength": {"semantic_score": round(score, 6), "context_gate": "passed", "unresolved_hard_entity_count": len(diagnostics["unresolved_hard_entity_spans"])},
        })
        if len(semantic_raw) >= 5:
            break
    if semantic_raw:
        return _raw_answer(semantic_raw, "hybrid_semantic")
    diagnostics = hard_context_diagnostics(question)
    return {"answer_status": "not_found_in_document", "answer_markdown": "当前版本未检索到足够依据。这不代表文档一定没有相关内容。",
            "knowledge_citations": [], "raw_block_matches": [], "absence_proven": False,
            "answer_interpretation": "no_match_not_document_absence", "retrieval_mode": "hybrid_semantic_spike",
            "internal_reason": "context_entity_unresolved" if diagnostics["unresolved_hard_entity_spans"] else "no_candidate",
            "unresolved_hard_entity_spans": diagnostics["unresolved_hard_entity_spans"]}


def _approved_answer(items: list[dict[str, Any]], retrieval: str) -> dict[str, Any]:
    return {"answer_status": "covered_by_approved_knowledge", "answer_markdown": "\n".join(str(item.get("claim_text") or "") for item in items),
            "knowledge_citations": [{"item_id": item.get("item_id"), "claim_text": item.get("claim_text"), "review_status": item.get("review_status"), "source_refs": item.get("source_refs") or []} for item in items],
            "raw_block_matches": [], "retrieval_mode": retrieval, "can_emit_hard_finding": False}


def _raw_answer(matches: list[dict[str, Any]], retrieval: str) -> dict[str, Any]:
    first = matches[0]
    return {"answer_status": "possible_distillation_gap", "answer_markdown": "原文存在可能相关段落，需要审核人员确认：" + _compact_quote(first.get("matched_excerpt"), 180),
            "knowledge_citations": [], "raw_block_matches": matches, "retrieval_mode": retrieval,
            "limitations": ["raw_source_not_approved_knowledge"], "can_emit_hard_finding": False}
