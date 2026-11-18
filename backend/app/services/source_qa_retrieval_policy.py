"""New source-QA requests only: bounded ranking, admission and lookup policy."""
from __future__ import annotations
import math
import re
import time

LEGACY_VERSION = "source-qa-retrieval/v1"
PREVIOUS_VERSION = "source-qa-retrieval/v2"
VERSION = "source-qa-retrieval/v3"
RELEVANCE_VERSIONS = {PREVIOUS_VERSION, VERSION}
SUPPORTED_VERSIONS = {LEGACY_VERSION, *RELEVANCE_VERSIONS}
LEGACY_COMBINED_POLICY = "source-qa-common-reserves-probe-reuse/v1"
COMBINED_POLICY = "source-qa-qualified-reserves-probe-reuse/v2"
COMBINED_POLICIES = {LEGACY_COMBINED_POLICY, COMBINED_POLICY}
CROSS_DOCUMENT_READ_POLICY = "source-qa-cross-document-read/v1"


def select_ranking(candidates, ranked, *, limit, reason=None, query=None, common_reserves=False, audit=None, qualified_reserves=False, policy_version=LEGACY_VERSION):
    selected, skipped, basis = _select_ranking(candidates, ranked, limit=limit, reason=reason,
        query=query, common_reserves=common_reserves, audit=audit,
        qualified_reserves=qualified_reserves, policy_version=policy_version)
    from app.services.document_retrieval_gateway import named_topic_reserves
    anchors = named_topic_reserves(candidates)
    if anchors:
        # A document+chapter locator gets two bounded opportunities, never
        # fabricated scores or evidence. The normal reader still verifies it.
        by_id = {c['candidate_id']: c for c in ranked or []}
        if skipped is None:
            anchors = [by_id.get(c['candidate_id'],
                {k:v for k,v in c.items() if k != '_rerank_score'}) for c in anchors]
        else:
            anchors = [{k:v for k,v in c.items() if k != '_rerank_score'} for c in anchors]
        ids = {c['candidate_id'] for c in anchors}
        selected = [*anchors, *(c for c in selected if c['candidate_id'] not in ids)][:limit]
        if audit is not None:
            audit['final_ids'] = [c['candidate_id'] for c in selected]
            audit.setdefault('reserves', []).extend({'candidate_id':c['candidate_id'], 'reason':'named_document_topic'} for c in anchors)
    return selected, skipped, basis


def _select_ranking(candidates, ranked, *, limit, reason=None, query=None, common_reserves=False, audit=None, qualified_reserves=False, policy_version=LEGACY_VERSION):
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
    if policy_version == VERSION and (reason is not None or not complete):
        # A lexical hint or document quota must not replace the validated base
        # relevance order when the scorer is unavailable. Partial scores are
        # discarded together; no cross-scorer numeric comparison is meaningful.
        for candidate in candidates:
            score = candidate.get("retrieval_scores", {}).get("hybrid")
            if not isinstance(score, (int, float)) or isinstance(score, bool) or not math.isfinite(score):
                raise ValueError("source_qa_base_ranking_missing")
        ordered = sorted(candidates, key=lambda c: (
            not bool(c.get("exact_clause_anchor")), -c["retrieval_scores"]["hybrid"]))
        selected, seen = [], set()
        for candidate in ordered:
            key = object_key(candidate)
            if key not in seen and len(selected) < limit:
                seen.add(key)
                selected.append({k: v for k, v in candidate.items() if k != "_rerank_score"})
        if audit is not None:
            audit.update(final_ids=[c["candidate_id"] for c in selected], reserves=[])
        return selected, reason or "incomplete_or_unavailable", "gateway_base_relevance_v3"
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
        if full and policy_version in RELEVANCE_VERSIONS:
            # The shared reserve selector still supplies diagnostic reasons, but
            # source-QA's complete cross-encoder order decides its bounded pool.
            # Otherwise twelve reserves can exclude even rerank rank one before
            # the five-object reading gate gets a chance to see it.
            ordered = [c for _, c in sorted(enumerate(valid),
                key=lambda pair: (-pair[1]["_rerank_score"], pair[0]))]
            seen_objects = set()
            selected = []
            for candidate in ordered:
                key = object_key(candidate)
                if key in seen_objects:
                    continue
                seen_objects.add(key)
                selected.append(candidate)
                if len(selected) >= limit:
                    break
            if audit is not None:
                audit["gateway_final_ids"] = audit.get("final_ids", [])
                audit["final_ids"] = [c["candidate_id"] for c in selected]
                if qualified_reserves and any(r["reason"] == "named_source" for r in audit.get("reserves", [])):
                    audit["gateway_named_source"] = True
                audit["reserves"] = [r for r in audit.get("reserves", [])
                    if r["candidate_id"] in audit["final_ids"]]
                audit["source_qa_priority_ids"] = [c["candidate_id"] for c in selected[:3]]
            basis = "complete_cross_encoder_common_reserves_relevance"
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


def admit_objects(candidates, documents, limit=5, *, rank_documents=False,
                  ranking_basis=None, selection_audit=None, cross_document_read=False):
    from app.services.document_retrieval_gateway import named_topic_reserves
    anchors = named_topic_reserves([c for c in candidates
        if c.get('doc_id') in {d['source_document_id'] for d in documents}], min(2, limit))
    ids = {c['candidate_id'] for c in anchors}
    return [*anchors, *_admit_objects([c for c in candidates if c['candidate_id'] not in ids],
        documents, limit-len(anchors), rank_documents=rank_documents,
        ranking_basis=ranking_basis, selection_audit=selection_audit,
        cross_document_read=cross_document_read and not anchors)]


def _admit_objects(candidates, documents, limit=5, *, rank_documents=False,
                  ranking_basis=None, selection_audit=None, cross_document_read=False):
    """Admit distinct objects according to the frozen ranking basis."""
    if ranking_basis == "gateway_base_relevance_v3":
        valid_docs = {d["source_document_id"] for d in documents}
        admitted, seen = [], set()
        for candidate in candidates:
            key = object_key(candidate)
            if candidate.get("doc_id") in valid_docs and key not in seen and len(admitted) < limit:
                seen.add(key)
                admitted.append(candidate)
        return admitted
    if ranking_basis in {"complete_cross_encoder_common_reserves_relevance", "complete_cross_encoder"}:
        valid_docs = {d["source_document_id"] for d in documents}
        ordered = [c for _, c in sorted(
            ((index, c) for index, c in enumerate(candidates) if c.get("doc_id") in valid_docs),
            key=lambda pair: (-pair[1]["_rerank_score"], pair[0]))]
        unique = []
        seen = set()
        for candidate in ordered:
            key = object_key(candidate)
            if key not in seen:
                seen.add(key)
                unique.append(candidate)
        admitted = unique[:min(3, limit)]
        reserve_ids = {r["candidate_id"] for r in (selection_audit or {}).get("reserves", [])}
        raw_ranks = {r["candidate_id"]: index for index, r in enumerate(
            (selection_audit or {}).get("raw_ranking", []), 1)}
        remaining = unique[len(admitted):]
        while remaining and len(admitted) < limit:
            best = remaining[0]
            # Reserve and cross-document fairness can choose among near-ties
            # only. The 0.02 window is on the scorer's normalized [0,1] scale;
            # outside that scale, keep pure ranking rather than infer closeness.
            near = [c for c in remaining if 0 <= c["_rerank_score"] <= 1
                    and 0 <= best["_rerank_score"] <= 1
                    and best["_rerank_score"] - c["_rerank_score"] <= .02
                    and raw_ranks.get(c["candidate_id"], limit + 13) <= 12]
            read_docs = {a["doc_id"] for a in admitted}
            alternative = next((c for c in near if c["candidate_id"] in reserve_ids
                and c["doc_id"] not in read_docs), None)
            if alternative is None:
                alternative = next((c for c in near if c["doc_id"] not in read_docs), None)
            chosen = alternative or next((c for c in near if c["candidate_id"] in reserve_ids), best)
            admitted.append(chosen)
            remaining.remove(chosen)
        audit = selection_audit or {}
        if (cross_document_read and ranking_basis == "complete_cross_encoder_common_reserves_relevance"
                and limit > 3 and len(admitted) == limit and len({c["doc_id"] for c in admitted}) == 1
                and not audit.get("gateway_named_source")):
            # The last slot can take another document's qualified structure
            # when the Gateway independently placed it ahead of that slot.
            gateway_order = audit.get("gateway_final_ids", [])[:limit]
            last = admitted[-1]
            if last["candidate_id"] in gateway_order:
                gateway_order = gateway_order[:gateway_order.index(last["candidate_id"])]
            structural_ids = {r["candidate_id"] for r in audit.get("reserves", [])
                              if r["reason"] == "structural_query_signal"}
            alternatives = {c["candidate_id"]: c for c in remaining
                            if c["doc_id"] != last["doc_id"] and c["candidate_id"] in structural_ids}
            admitted[-1] = next((alternatives[key] for key in gateway_order if key in alternatives), last)
        return admitted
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


def needs_previous_question(question: str) -> bool:
    """Use history for an explicit anaphoric follow-up, never for a fresh query."""
    current = str(question or "").strip()
    if re.search(r"(?<!其)它们|(?<!其)它|其(?!他|它|实|中|余|后|次|间)|(?<!应)该|(?<!因)此|这些|那些|上述|前面|刚才|这个|那个|这类|那类|这一|那一", current) or current.startswith("以上") or (len(current) <= 24 and current.startswith(("这", "那"))):
        return True
    return bool(len(current) <= 12 and re.search(r"呢[？?]?\s*$", current)
        and not re.search(r"什么|多少|为何|为什么|怎么|如何|哪些|是否|多长", current))


def retrieval_query(question: str, history: list[dict], policy_version: str | None) -> str:
    """Keep legacy frozen concatenation; new turns add history only for ellipsis."""
    if history and (policy_version not in RELEVANCE_VERSIONS or needs_previous_question(question)):
        previous = next((h["content"] for h in reversed(history) if h["role"] == "user"), "")
        return previous + "\n" + question
    return question
