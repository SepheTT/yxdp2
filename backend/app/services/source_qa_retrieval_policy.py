"""New source-QA requests only: bounded ranking, admission and lookup policy."""
from __future__ import annotations
import math
import time

VERSION = "source-qa-retrieval/v1"
LEGACY_COMBINED_POLICY = "source-qa-common-reserves-probe-reuse/v1"
COMBINED_POLICY = "source-qa-qualified-reserves-probe-reuse/v2"
COMBINED_POLICIES = {LEGACY_COMBINED_POLICY, COMBINED_POLICY}


def select_ranking(candidates, ranked, *, limit, reason=None, query=None, common_reserves=False, audit=None, qualified_reserves=False):
    """Ranking is optional; identities/content always come from the verified pool.

    Incomplete cross-encoder output is discarded as one unit. Its score scale
    is never mixed with the gateway's frozen base relevance/fusion scores.
    """
    by_id = {c["candidate_id"]: c for c in candidates}
    if len(by_id) != len(candidates):
        raise ValueError("source_qa_ranking_identity_ambiguous")
    valid = []
    for item in ranked or []:
        key = item.get("candidate_id")
        if key not in by_id or key in [v["candidate_id"] for v in valid]:
            raise ValueError("source_qa_ranking_identity_invalid")
        # A scorer cannot replace evidence, even when its result is degraded.
        original = by_id[key]
        if any(item.get(k) != v for k, v in original.items() if k != "_rerank_score"):
            raise ValueError("source_qa_ranking_content_changed")
        valid.append(item)
    complete = len(valid) == (len(candidates) if common_reserves else min(limit, len(candidates))) and all(
        isinstance(v.get("_rerank_score"), (int, float))
        and not isinstance(v.get("_rerank_score"), bool)
        and math.isfinite(v["_rerank_score"]) for v in valid)
    if common_reserves:
        if query is None:
            raise ValueError("source_qa_common_reserves_query_required")
        # Validate the entire pool before the irreversible cutoff; never mix scores.
        from app.services.document_retrieval_gateway import rank_validated_candidates
        full = reason is None and complete and len(valid) == len(candidates)
        if full:
            view = [dict(c) for c in valid]
            basis = "complete_cross_encoder_common_reserves"
        else:
            reason = reason or "incomplete_or_unavailable"
            for c in candidates:
                score = c.get("retrieval_scores", {}).get("hybrid")
                if not isinstance(score, (int, float)) or isinstance(score, bool) or not math.isfinite(score):
                    raise ValueError("source_qa_base_ranking_missing")
            view = [{**c, "retrieval_score": c["retrieval_scores"]["hybrid"]} for c in candidates]
            basis = "gateway_base_common_reserves"
        if audit is not None:
            audit["raw_ranking"] = [{"candidate_id": c["candidate_id"], "score": c.get("_rerank_score")} for c in valid] if full else []
        selected = rank_validated_candidates(query, view, limit, exact_identity=True, selection_audit=audit, qualified_reserves=qualified_reserves)
        result = []
        for c in selected:
            item = dict(by_id[c["candidate_id"]])
            if full:
                item["_rerank_score"] = c["_rerank_score"]
            result.append(item)
        return result, reason, basis
    if reason is None and complete:
        return valid, None, "complete_cross_encoder"
    reason = reason or "incomplete_or_unavailable"
    # _normalize_hit retains the producer's score here, not at retrieval_score.
    for item in candidates:
        score = item.get("retrieval_scores", {}).get("hybrid")
        if not isinstance(score, (int, float)) or not math.isfinite(score):
            raise ValueError("source_qa_base_ranking_missing")
    if query is not None:
        # Reuse the Gateway's validated literal/structural reserves before the
        # bounded cutoff. Whole-table duplicates must not erase query facets.
        # The returned objects remain the original verified pool, not new evidence.
        from app.services.document_retrieval_gateway import rank_validated_candidates
        ranking_view = [{**c, "retrieval_score": c["retrieval_scores"]["hybrid"]} for c in candidates]
        ordered = rank_validated_candidates(query, ranking_view, limit)
        return [dict(by_id[c["candidate_id"]]) for c in ordered], reason, "gateway_validated_query_reserves"
    ordered = sorted(candidates, key=lambda c: (
        not bool(c.get("exact_clause_anchor")),
        -c["retrieval_scores"]["hybrid"], c["candidate_id"]))
    return [dict(c) for c in ordered[:limit]], reason, "gateway_base_relevance"


def object_key(unit):
    scope = unit.get("exact_evidence_scope") or {}
    identity = (unit.get("doc_id"), unit.get("parse_run_id") or scope.get("active_parse_run_id"),
                unit.get("projection_id") or scope.get("active_projection_id"))
    table = (unit.get("structural_ref") or {}).get("table_id")
    if table and all(identity) and unit.get("source_type") == "table_row":
        return (*identity, "table", table)
    return (*identity, "unit", unit.get("candidate_id") or unit.get("chunk_id"))


def admit_objects(candidates, documents, limit=5, *, rank_documents=False):
    """First ranked representative per same-version table; fair document slots."""
    groups = {d["source_document_id"]: [] for d in documents}
    seen = set()
    for c in candidates:
        if c.get("doc_id") not in groups:
            continue
        key = object_key(c)
        if key in seen:
            continue
        seen.add(key)
        groups[c["doc_id"]].append(c)
    if rank_documents:
        # Preserve accepted retrieval order for each document's first opportunity.
        # Identity order is not relevance; one table still occupies only one slot.
        first_rank = {}
        for index, c in enumerate(candidates):
            first_rank.setdefault(c.get("doc_id"), index)
        documents = sorted(documents, key=lambda d: first_rank.get(d["source_document_id"], len(candidates)))
    admitted = []
    for index in range(limit):
        for doc in documents:
            values = groups[doc["source_document_id"]]
            if index < len(values) and len(admitted) < limit:
                admitted.append(values[index])
    return admitted


def lookup_capacity(budget, deadline, *, supplemented, call_index):
    if supplemented or call_index >= 2:
        return False, "supplement_or_generation_limit"
    if time.monotonic() >= deadline:
        return False, "deadline_exhausted"
    if budget.action_count >= budget.max_actions:
        return False, "reading_actions_exhausted"
    if budget.remaining_bytes <= 0:
        return False, "reading_bytes_exhausted"
    return True, None


def query_key(query):
    return " ".join(str(query).casefold().split())
