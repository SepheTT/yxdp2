"""Query router for LinearRAG activation.

Decides whether a query should use LinearRAG (graph-based retrieval)
or fall back to standard hybrid search.

Trigger conditions (ALL must be met):
  1. Query contains at least one pharma-domain relation keyword
  2. Query contains at least one DRUG or DISEASE entity

This prevents generic queries ("为什么", "关系") from activating the graph path.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.retrieval.linearrag.drug_normalizer import query_has_drug_alias
from app.retrieval.linearrag.medical_ner import MedicalEntity

# Pharma-domain relation keywords that indicate a graph-worthy query.
# These are specific enough to avoid false positives on generic questions.
_RELATION_KEYWORDS: tuple[str, ...] = (
    "禁忌",
    "相互作用",
    "适应证",
    "适应症",
    "联合用药",
    "配伍",
    "剂量调整",
    "肝功能",
    "肾功能",
    "不良反应",
    "药代动力学",
    "药物相互作用",
    "禁忌证",
    "禁忌症",
    "用药禁忌",
    "减量",
    "增量",
    "合用",
    "联用",
    "肝肾功能",
    "药物不良反应",
    "副作用",
)

_RELATION_RE = re.compile("|".join(re.escape(k) for k in _RELATION_KEYWORDS))


@dataclass(frozen=True)
class RouterDecision:
    """Result of query routing decision."""
    use_linearrag: bool
    reason: str
    matched_keywords: list[str]
    has_drug: bool
    has_disease: bool
    domain: str = "medical"


def should_use_linearrag(
    query: str,
    query_entities: list[MedicalEntity],
    *,
    domain: str = "medical",
    has_trigraph_data: bool = False,
) -> RouterDecision:
    """Decide whether the query should use LinearRAG graph retrieval.

    Args:
        domain: 'medical' uses existing keyword+entity gate;
                'general' uses multi-layer gating (entity count + query length).
        has_trigraph_data: whether any doc in the set has a non-empty trigraph
                          (only used for general domain).

    Returns a RouterDecision with explanation for auditability.
    """
    if not query or not query.strip():
        return RouterDecision(
            use_linearrag=False,
            reason="empty_query",
            matched_keywords=[],
            has_drug=False,
            has_disease=False,
            domain=domain,
        )

    if domain == "medical":
        return _medical_route(query, query_entities)

    # ── General domain: multi-layer gating ──
    return _general_route(query, query_entities, has_trigraph_data=has_trigraph_data)


def _medical_route(query: str, query_entities: list[MedicalEntity]) -> RouterDecision:
    """Original medical-domain routing logic (unchanged)."""
    # Check for relation keywords
    matched = list({m.group() for m in _RELATION_RE.finditer(query)})

    # Check for DRUG or DISEASE entities (NER + alias-map fallback)
    has_drug = any(e.type == "DRUG" for e in query_entities)
    has_disease = any(e.type == "DISEASE" for e in query_entities)
    if not has_drug:
        has_drug = query_has_drug_alias(query)
    has_entity = has_drug or has_disease

    if not matched:
        return RouterDecision(
            use_linearrag=False,
            reason="no_relation_keyword",
            matched_keywords=[],
            has_drug=has_drug,
            has_disease=has_disease,
            domain="medical",
        )

    if not has_entity:
        return RouterDecision(
            use_linearrag=False,
            reason="no_drug_or_disease_entity",
            matched_keywords=matched,
            has_drug=False,
            has_disease=False,
            domain="medical",
        )

    return RouterDecision(
        use_linearrag=True,
        reason="relation_keyword_with_entity",
        matched_keywords=matched,
        has_drug=has_drug,
        has_disease=has_disease,
        domain="medical",
    )


def _general_route(
    query: str,
    query_entities: list,
    *,
    has_trigraph_data: bool,
) -> RouterDecision:
    """General-domain routing: multi-layer quality gating."""
    from app.retrieval.linearrag.ner_strategy import _is_meaningful

    _base = dict(matched_keywords=[], has_drug=False, has_disease=False, domain="general")

    if not has_trigraph_data:
        return RouterDecision(use_linearrag=False, reason="no_trigraph_data", **_base)

    meaningful = [e for e in query_entities if _is_meaningful(e)]
    if len(meaningful) < 2:
        return RouterDecision(use_linearrag=False, reason="insufficient_entities", **_base)

    if len(query.strip()) < 6:
        return RouterDecision(use_linearrag=False, reason="query_too_short", **_base)

    return RouterDecision(use_linearrag=True, reason="general_qualified", **_base)
