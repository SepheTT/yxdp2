from __future__ import annotations

import importlib.resources
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable

import jieba


_RESOURCES_PKG = "app.retrieval.linearrag.resources"
_MAX_PRIORITY_TERMS = 16
_MAX_TERM_CHARS = 64
_MAX_CANDIDATE_SCAN_CHARS = 2_000
_MAX_MATCHED_DRUG_GROUPS = 8

_DOSAGE_FORM_SUFFIXES = tuple(
    sorted(
        {
            "干混悬剂",
            "口服混悬液",
            "口服混悬剂",
            "缓释胶囊",
            "肠溶胶囊",
            "软胶囊",
            "分散片",
            "咀嚼片",
            "缓释片",
            "肠溶片",
            "口崩片",
            "注射液",
            "口服液",
            "混悬剂",
            "滴眼液",
            "吸入剂",
            "喷雾剂",
            "颗粒剂",
            "胶囊剂",
            "片剂",
            "胶囊",
            "颗粒",
            "滴丸",
            "乳膏",
            "凝胶",
            "制剂",
            "片",
        },
        key=len,
        reverse=True,
    )
)

QUERY_INTENT_TERMS = (
    "用法用量",
    "推荐疗程",
    "单次剂量",
    "儿童",
    "婴儿",
    "剂量",
    "用量",
    "体重",
    "给药",
    "治疗",
    "预防",
    "疗程",
    "次数",
    "年龄",
)

DOSAGE_INTENT_RE = re.compile(
    r"(?:用法用量|剂量|用量|mg\s*/\s*kg|\bdosage\b|\bdose\b)",
    re.IGNORECASE,
)
DOSAGE_SIGNAL_RE = re.compile(
    r"(?:\b\d+(?:\.\d+)?\s*(?:mg|g|ml|mL)\b|mg\s*/\s*(?:kg|次)|"
    r"剂量|用量|体重.{0,12}(?:kg|公斤)|(?:<|≤|≥|>)\s*\d+(?:\.\d+)?\s*kg)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class QueryPriorityProfile:
    entity_terms: tuple[str, ...]
    intent_terms: tuple[str, ...]


@dataclass(frozen=True)
class QueryConstraintAugmentation:
    effective_query: str
    source_status: str
    appended_constraint_count: int
    appended_intent_count: int


_HARD_CONSTRAINT_RE = re.compile(
    r"(?:[<>≤≥]=?\s*)?\d+(?:\.\d+)?(?:\s*(?:[-~～至]\s*)\d+(?:\.\d+)?)?\s*"
    r"(?:mg\s*/\s*kg|mg|kg|公斤|千克|g|ml|毫升|岁|月龄|个月|月|天|日|周|次|年|版本|版)",
    re.IGNORECASE,
)


def _constraint_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or "")).lower()
    normalized = normalized.replace("公斤", "kg").replace("千克", "kg")
    normalized = normalized.replace("毫升", "ml").replace("月龄", "个月")
    normalized = normalized.replace("≤", "<=").replace("≥", ">=")
    return re.sub(r"\s+", "", normalized)


def augment_query_with_source_constraints(query: str, source_message: Any) -> QueryConstraintAugmentation:
    """Append only user-authored hard literals and requested dimensions.

    The helper deliberately does not infer clinical entities. It preserves
    numeric/unit boundaries and the existing generic intent vocabulary so the
    canonical lexical and semantic query cannot silently broaden the question.
    """

    base = " ".join(str(query or "").strip().split())
    if not isinstance(source_message, str) or not source_message.strip():
        return QueryConstraintAugmentation(base, "source_message_unavailable", 0, 0)

    source = unicodedata.normalize("NFKC", source_message.strip())
    covered = _constraint_key(base)
    appended_constraints: list[str] = []
    seen_constraint_keys: set[str] = set()
    for match in _HARD_CONSTRAINT_RE.finditer(source):
        literal = " ".join(match.group(0).strip().split())
        key = _constraint_key(literal)
        if not key or key in seen_constraint_keys or key in covered:
            continue
        seen_constraint_keys.add(key)
        appended_constraints.append(literal)
        if len(appended_constraints) >= 12:
            break

    normalized_base = _clean_term(base)
    appended_intents = [
        term
        for term in QUERY_INTENT_TERMS
        if term in source and term not in normalized_base
    ][:_MAX_PRIORITY_TERMS]
    additions = [*appended_constraints, *appended_intents]
    effective = " ".join(part for part in (base, *additions) if part).strip()
    return QueryConstraintAugmentation(
        effective,
        "available",
        len(appended_constraints),
        len(appended_intents),
    )


def _clean_term(value: str) -> str:
    return " ".join(str(value or "").strip().lower().split())[:_MAX_TERM_CHARS]


def _base_drug_name(value: str) -> str:
    current = _clean_term(value)
    for suffix in _DOSAGE_FORM_SUFFIXES:
        if current.endswith(suffix) and len(current) - len(suffix) >= 3:
            return current[: -len(suffix)]
    return current


def _resource_lines(filename: str) -> list[str]:
    try:
        ref = importlib.resources.files(_RESOURCES_PKG).joinpath(filename)
        text = ref.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError, TypeError):
        return []
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


@lru_cache(maxsize=1)
def _drug_query_index() -> tuple[tuple[str, tuple[str, ...]], ...]:
    expansions: dict[str, set[str]] = {}

    def register(surface: str, *related: str) -> None:
        cleaned = _clean_term(surface)
        if len(cleaned) < 3:
            return
        values = {cleaned, _base_drug_name(cleaned)}
        for item in related:
            normalized = _clean_term(item)
            if normalized:
                values.update({normalized, _base_drug_name(normalized)})
        values = {item for item in values if len(item) >= 3}
        for query_term in values:
            expansions.setdefault(query_term, set()).update(values)

    for name in _resource_lines("drug_names.txt"):
        register(name)
    for line in _resource_lines("drug_aliases.txt"):
        if "|" not in line:
            continue
        alias, canonical = (part.strip() for part in line.split("|", 1))
        register(alias, canonical)
        register(canonical, alias)

    return tuple(
        (term, tuple(sorted(values, key=lambda item: (-len(item), item))))
        for term, values in sorted(expansions.items(), key=lambda item: (-len(item[0]), item[0]))
    )


def query_priority_profile(query: str) -> QueryPriorityProfile:
    normalized = _clean_term(query)
    matched_groups: list[tuple[str, ...]] = []
    occupied_terms: list[str] = []
    for query_term, expansions in _drug_query_index():
        if query_term not in normalized:
            continue
        if any(query_term in longer for longer in occupied_terms):
            continue
        occupied_terms.append(query_term)
        matched_groups.append(expansions)
        if len(matched_groups) >= _MAX_MATCHED_DRUG_GROUPS:
            break

    entity_terms: list[str] = []
    seen_entities: set[str] = set()
    for group in matched_groups:
        for term in group:
            if term in seen_entities:
                continue
            seen_entities.add(term)
            entity_terms.append(term)
            if len(entity_terms) >= _MAX_PRIORITY_TERMS:
                break
        if len(entity_terms) >= _MAX_PRIORITY_TERMS:
            break

    segmented = {
        _clean_term(word)
        for word in jieba.cut(normalized, HMM=False)
        if len(_clean_term(word)) >= 2
    }
    intent_terms = tuple(
        term
        for term in QUERY_INTENT_TERMS
        if term in normalized or term in segmented
    )[:_MAX_PRIORITY_TERMS]
    return QueryPriorityProfile(tuple(entity_terms), intent_terms)


def _candidate_text(candidate: dict[str, Any]) -> str:
    parts = (
        candidate.get("doc_title"),
        candidate.get("text"),
        candidate.get("search_text"),
    )
    return "\n".join(str(part or "") for part in parts)[:_MAX_CANDIDATE_SCAN_CHARS].lower()


def candidate_priority_metrics(
    profile: QueryPriorityProfile,
    candidate: dict[str, Any],
) -> tuple[int, int, int]:
    text = _candidate_text(candidate)
    entity_lengths = [len(term) for term in profile.entity_terms if term and term in text]
    entity_match = 1 if entity_lengths else 0
    entity_chars = max(entity_lengths, default=0)
    intent_matches = sum(1 for term in profile.intent_terms if term and term in text)
    return entity_match, entity_chars, intent_matches


def prioritize_candidates(
    query: str,
    candidates: Iterable[dict[str, Any]],
    top_k: int,
    *,
    score_keys: tuple[str, ...] = ("_rerank_score", "retrieval_score"),
    prefer_score_key: str | None = None,
) -> list[dict[str, Any]]:
    items = [dict(item) for item in candidates]
    limit = max(0, int(top_k))
    if not items or limit <= 0:
        return []
    profile = query_priority_profile(query)
    if not profile.entity_terms:
        return items[:limit]

    decorated: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    for index, item in enumerate(items):
        entity_match, entity_chars, intent_matches = candidate_priority_metrics(profile, item)
        score = 0.0
        for key in score_keys:
            raw = item.get(key)
            if raw is not None:
                try:
                    score = float(raw)
                except (TypeError, ValueError):
                    score = 0.0
                break
        item["_query_entity_match"] = bool(entity_match)
        item["_query_entity_match_chars"] = entity_chars
        item["_query_intent_match_count"] = intent_matches
        decorated.append(
            (
                (
                    -entity_match,
                    -entity_chars,
                    -intent_matches,
                    0 if not prefer_score_key or prefer_score_key in item else 1,
                    -score,
                    index,
                    str(item.get("chunk_id") or item.get("candidate_id") or ""),
                ),
                item,
            )
        )
    decorated.sort(key=lambda pair: pair[0])
    return [item for _key, item in decorated[:limit]]


def dosage_evidence_sufficient(query: str, results: Iterable[dict[str, Any]]) -> bool | None:
    if not DOSAGE_INTENT_RE.search(str(query or "")):
        return None
    profile = query_priority_profile(query)
    for result in results:
        if not isinstance(result, dict):
            continue
        parent = result.get("parent_context")
        parent_text = parent.get("text") if isinstance(parent, dict) else ""
        text = "\n".join(
            str(value or "")
            for value in (result.get("content"), parent_text)
        )[:_MAX_CANDIDATE_SCAN_CHARS].lower()
        if profile.entity_terms and not any(term in text for term in profile.entity_terms):
            continue
        if DOSAGE_SIGNAL_RE.search(text):
            return True
    return False


__all__ = [
    "DOSAGE_INTENT_RE",
    "DOSAGE_SIGNAL_RE",
    "QueryPriorityProfile",
    "candidate_priority_metrics",
    "dosage_evidence_sufficient",
    "prioritize_candidates",
    "query_priority_profile",
]
