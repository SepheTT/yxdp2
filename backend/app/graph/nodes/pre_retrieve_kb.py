"""Pre-retrieve KB evidence before skill reasoning.

Fetches relevant guideline chunks from bound KB documents so that
the LLM in skill_reasoning can reference actual guideline text
when generating findings.

Phase 2: Rule-aware retrieval — queries are derived from each rule's
checkpoint/condition/action rather than a fixed per-review-type string.
"""
from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.graph.state import GraphState
from app.retrieval.pg_qdrant_stack import choose_retrieval_path, search_kb_hybrid, stack_enabled
from app.retrieval.reranker import rerank as cross_encoder_rerank
from app.services.kb_service import list_bound_doc_ids_for_skills, list_retrieval_chunks_for_skills
from app.services.library_access_service import resolve_readable_doc_ids
from app.tools.search_chunks import search_chunks

# Fallback queries when rules are not available
_REVIEW_TYPE_QUERIES: dict[str, str] = {
    "stroke_medication_review": "脑卒中 缺血性卒中 抗血小板 抗凝 他汀 降脂 溶栓 抗栓 指南推荐",
    "pneumonia_medication_review": "肺炎 社区获得性肺炎 抗感染 抗菌药 经验性治疗 指南推荐",
    "ppi_medication_review": "质子泵抑制剂 PPI 抑酸 胃食管反流 消化性溃疡 指南推荐",
    "antibiotic_medication_review": "抗菌药 抗生素 耐药 药敏 抗感染 降阶梯 指南推荐",
}


def _build_rule_queries(rules: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Build per-rule search queries from rule content.

    Returns a list of dicts with 'rule_id', 'query', and 'priority'.
    """
    rule_queries: list[dict[str, str]] = []
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        rule_id = rule.get("id", "")
        checkpoint = rule.get("checkpoint", "")
        condition = rule.get("condition", "")
        action = rule.get("action", "")
        severity = rule.get("severity", "medium")

        # Build query from checkpoint + condition + key action terms
        # Prioritize high-severity rules
        query_parts = []
        if checkpoint:
            query_parts.append(checkpoint)
        if condition:
            query_parts.append(condition)
        # Extract key terms from action (first 80 chars to stay focused)
        if action:
            query_parts.append(action[:80])

        query = " ".join(query_parts)
        if query.strip():
            rule_queries.append({
                "rule_id": rule_id,
                "query": query.strip(),
                "priority": "high" if severity == "high" else "normal",
            })
    return rule_queries


def _dedupe_chunks(chunks: list[dict[str, Any]], *, key: str = "chunk_id") -> list[dict[str, Any]]:
    """Deduplicate chunks by chunk_id, preserving order."""
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for c in chunks:
        cid = str(c.get(key) or c.get("text", "")[:60])
        if cid not in seen:
            seen.add(cid)
            result.append(c)
    return result


def pre_retrieve_kb(state: GraphState, conn: Any) -> GraphState:
    """Pre-retrieve KB guideline evidence for gated rules only.

    Phase 3 (pipeline overhaul): Retrieval is now BEFORE reasoning.
    1. Uses gated_rules (post-gating) instead of all rules
    2. Uses each rule's retrieval_query_template for focused queries
    3. Stores per-rule evidence in state["per_rule_evidence"]
    4. Also maintains backward-compat state["kb_evidence_context"]
    """
    skill_ids = state.get("skill_ids_used", [])
    review_types = state.get("review_types", [])
    gated_rules: list[dict[str, Any]] = state.get("gated_rules") or []
    retrieval_path = choose_retrieval_path()
    user_id = state.get("user_id", "system")

    if not review_types or not skill_ids:
        state["kb_evidence_context"] = {}
        state["per_rule_evidence"] = {}
        return state

    # PR5: resolve user-readable doc set for visibility gating
    # Prefer pre-computed set from runtime_options (injected by review_service)
    accessible = state.get("runtime_options", {}).get("_accessible_kb_doc_ids")
    if accessible is not None:
        readable_set = set(accessible)
    else:
        readable_set = set(resolve_readable_doc_ids(conn, user_id=user_id))

    # Resolve KB doc scope once — intersect with readable set
    kb_doc_ids: list[str] = []
    kb_source_chunks: list[dict] = []

    if retrieval_path == "pg_qdrant":
        bound = list_bound_doc_ids_for_skills(
            conn, skill_ids, include_all_bound=False, require_searchable=True,
        )
        kb_doc_ids = [d for d in bound if d in readable_set]
        if not kb_doc_ids:
            bound = list_bound_doc_ids_for_skills(
                conn, skill_ids, include_all_bound=True, require_searchable=True,
            )
            kb_doc_ids = [d for d in bound if d in readable_set]
    elif retrieval_path != "blocked":
        kb_source_chunks = list_retrieval_chunks_for_skills(conn, skill_ids, query="", limit=800)
        if not kb_source_chunks:
            kb_source_chunks = list_retrieval_chunks_for_skills(
                conn, skill_ids, query="", limit=800, include_all_bound=True,
            )

    def _search(query: str, top_k: int = 30) -> list[dict]:
        if retrieval_path == "pg_qdrant" and kb_doc_ids:
            return search_kb_hybrid(
                query=query,
                doc_ids=kb_doc_ids,
                top_k=top_k,
                conn=conn,
            )
        elif retrieval_path != "blocked" and kb_source_chunks:
            return search_chunks(query=query, chunks=kb_source_chunks, filters=None, top_k=top_k)
        return []

    def _rerank(query: str, hits: list[dict], top_k: int = 15) -> list[dict]:
        if not hits:
            return []
        return cross_encoder_rerank(
            query=query, documents=hits, top_k=top_k,
            text_key="text", score_key="_rerank_score",
        )

    # --- Per-rule retrieval using retrieval_query_template ---
    per_rule_evidence: dict[str, list[dict[str, Any]]] = {}
    all_rule_chunks: list[dict[str, Any]] = []

    for rule in gated_rules:
        rule_id = rule.get("id", "")
        query = rule.get("retrieval_query_template", "")

        if not query:
            # Fallback: build query from checkpoint + condition
            checkpoint = rule.get("checkpoint", "")
            condition = rule.get("condition", "")
            query = f"{checkpoint} {condition[:80]} 指南 推荐"

        if not query.strip():
            per_rule_evidence[rule_id] = []
            continue

        is_high = rule.get("severity") == "high"
        top_k = 5 if is_high else 3  # Fewer but more focused

        hits = _search(query, top_k=top_k + 10)
        if hits:
            hits = _rerank(query, hits, top_k=top_k)

        rule_chunks = [
            {
                "text": str(h.get("text") or "")[:500],
                "doc_title": h.get("doc_title"),
                "page_no": h.get("page_no"),
                "chunk_id": h.get("chunk_id"),
            }
            for h in hits[:top_k]
        ]
        per_rule_evidence[rule_id] = rule_chunks
        all_rule_chunks.extend(rule_chunks)

    # Store per-rule evidence for direct use by skill_reasoning
    state["per_rule_evidence"] = per_rule_evidence

    # Backward-compat: also store in kb_evidence_context
    kb_context: dict[str, Any] = {}
    for review_type in review_types:
        rt_rules = [r for r in gated_rules if r.get("review_type") == review_type]
        rt_per_rule = {r.get("id", ""): per_rule_evidence.get(r.get("id", ""), []) for r in rt_rules}
        merged = _dedupe_chunks(all_rule_chunks)
        kb_context[review_type] = {
            "chunks": merged[:40],
            "per_rule": rt_per_rule,
        }
    state["kb_evidence_context"] = kb_context
    return state
