from __future__ import annotations

import importlib.resources
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable

import jieba

from app.services.document_ingest_contract import analyze_search_text


_RESOURCES_PKG = "app.retrieval.linearrag.resources"
_MAX_PRIORITY_TERMS = 16
_MAX_TERM_CHARS = 64
_MAX_CANDIDATE_SCAN_CHARS = 2_000
_MAX_MATCHED_DRUG_GROUPS = 8
_MAX_RESIDUAL_RELATION_FACETS = 8

_QUERY_UNIT_TERMS = frozenset({
    "kg",
    "mg",
    "g",
    "ml",
    "l",
    "mcg",
    "ug",
    "μg",
    "岁",
    "月龄",
    "个月",
    "天",
    "日",
    "周",
    "次",
    "年版",
    "版本",
})
_ASCII_QUERY_TERM_RE = re.compile(r"[a-z][a-z0-9]*", re.IGNORECASE)
_CJK_QUERY_TERM_RE = re.compile(r"^[\u3400-\u9fff]+$")
_RESIDUAL_RELATION_BOUNDARY_CHARS = frozenset("的了呢吗嘛啊呀吧请问什么哪些")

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

_QUERY_DIMENSION_TERMS = tuple(
    sorted(
        {
            *QUERY_INTENT_TERMS,
            "初步诊断阈值",
            "诊断阈值",
            "阈值",
            "剂型",
            "规格",
            "作用机制",
            "证据不确定性",
            "不确定性",
            "最终建议",
            "共识建议",
            "相互作用",
            "事实完整性",
            "特殊人群",
            "每日次数",
            "页码",
            "来源",
        },
        key=lambda value: (-len(value), value),
    )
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
    exact_entity_terms: tuple[str, ...] = ()
    entity_blocker_terms: tuple[str, ...] = ()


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
_BOUND_NUMERIC_UNIT_RE = re.compile(
    r"(?<![\d.])(?P<value>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>mg\s*/\s*kg|kg|公斤|千克|mg|g|ml|毫升|岁|月龄|个月|天|日|周|次)"
    r"(?![a-z0-9.])",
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
    # Preserve the full answer contract, not only the older dosage-intent
    # vocabulary.  A model rewrite such as "...联用 CYP2C19 推荐" otherwise
    # drops user-authored dimensions like "证据不确定性" and "最终建议" before
    # retrieval, even though the original message is still authoritative.
    appended_intents: list[str] = []
    for term in _QUERY_DIMENSION_TERMS:
        if term not in source or term in normalized_base:
            continue
        if any(term in broader for broader in appended_intents):
            continue
        appended_intents.append(term)
        if len(appended_intents) >= _MAX_PRIORITY_TERMS:
            break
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


@lru_cache(maxsize=1)
def _default_drug_span_terms() -> tuple[str, ...]:
    """Cleaned registered drug terms, computed once instead of once per query."""

    return tuple(
        term
        for term in (_clean_term(raw) for raw, _expansions in _drug_query_index())
        if term
    )


def _longest_non_overlapping_drug_spans(
    normalized_text: str,
    *,
    candidate_terms: Iterable[str] | None = None,
    limit: int | None = None,
) -> list[tuple[int, int, str]]:
    """Return leftmost-longest registered drug spans without nested matches."""

    text = unicodedata.normalize("NFKC", str(normalized_text or "")).casefold()
    if not text:
        return []
    terms = (
        tuple(term for term in (_clean_term(raw) for raw in candidate_terms) if term)
        if candidate_terms is not None
        else _default_drug_span_terms()
    )
    matches: list[tuple[int, int, str]] = []
    for term in terms:
        start = text.find(term)
        while start >= 0:
            matches.append((start, start + len(term), term))
            start = text.find(term, start + 1)
    matches.sort(key=lambda item: (item[0], -(item[1] - item[0]), item[2]))

    selected: list[tuple[int, int, str]] = []
    occupied_until = -1
    maximum = None if limit is None else max(0, int(limit))
    for match in matches:
        if match[0] < occupied_until:
            continue
        selected.append(match)
        occupied_until = match[1]
        if maximum is not None and len(selected) >= maximum:
            break
    return selected


def _literal_query_drug_terms(normalized_query: str) -> list[str]:
    """Return only longest complete drug surfaces literally present in the query."""

    return [
        term
        for _start, _end, term in _longest_non_overlapping_drug_spans(
            normalized_query,
            limit=_MAX_MATCHED_DRUG_GROUPS,
        )
    ]


def _mask_spans(value: str, spans: Iterable[tuple[int, int]]) -> str:
    characters = list(value)
    for start, end in spans:
        for index in range(max(0, start), min(len(characters), end)):
            characters[index] = " "
    return "".join(characters)


def select_lexical_residual_relation_facets(
    query: str,
    *,
    limit: int = _MAX_RESIDUAL_RELATION_FACETS,
) -> list[str]:
    """Mechanically retain unknown relation text after frozen query facts.

    These literals are ranking hints only. Registered entity spans, known
    dimensions, and bound numeric units are removed before the existing search
    analyzer is applied. No medical relation or synonym is inferred.
    """

    maximum = min(_MAX_RESIDUAL_RELATION_FACETS, max(0, int(limit)))
    if maximum <= 0:
        return []
    normalized = unicodedata.normalize("NFKC", str(query or "")).casefold()
    if not normalized:
        return []

    entity_facets = tuple(select_lexical_entity_facets(normalized))
    anchor_facets = tuple(select_lexical_anchor_facets(normalized))
    dimension_facets = tuple(select_lexical_dimension_facets(normalized))
    classified_facets = tuple(dict.fromkeys(
        (*entity_facets, *anchor_facets, *dimension_facets)
    ))

    spans: list[tuple[int, int]] = []
    for facet in classified_facets:
        start = normalized.find(facet)
        while start >= 0:
            spans.append((start, start + len(facet)))
            start = normalized.find(facet, start + len(facet))
    spans.extend(
        (match.start(), match.end())
        for match in _BOUND_NUMERIC_UNIT_RE.finditer(normalized)
    )

    analyzed = analyze_search_text(_mask_spans(normalized, spans)).split()
    output: list[str] = []
    for term in analyzed:
        value = unicodedata.normalize("NFKC", str(term or "")).casefold().strip()
        if not value or value in classified_facets or value in output:
            continue
        if len(value) == 2 and _CJK_QUERY_TERM_RE.fullmatch(value):
            if any(char in _RESIDUAL_RELATION_BOUNDARY_CHARS for char in value):
                continue
        elif (
            len(value) >= 3
            and _ASCII_QUERY_TERM_RE.fullmatch(value)
            and value not in _QUERY_UNIT_TERMS
            and not any(char.isdigit() for char in value)
        ):
            pass
        else:
            continue
        output.append(value)
        if len(output) >= maximum:
            break
    return output


def _index_terms_for_literals(values: Iterable[str]) -> list[str]:
    """Project literal priority spans onto terms emitted by the frozen analyzer."""

    output: list[str] = []
    for value in values:
        output.extend(
            term
            for term in analyze_search_text(value).split()
            if _ASCII_QUERY_TERM_RE.fullmatch(term)
            or (len(term) == 2 and _CJK_QUERY_TERM_RE.fullmatch(term))
        )
    return output


def _non_overlapping_cjk_facets(value: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    if len(normalized) <= 2 or not _CJK_QUERY_TERM_RE.fullmatch(normalized):
        return [normalized] if normalized else []
    facets = [normalized[index : index + 2] for index in range(0, len(normalized) - 1, 2)]
    if len(normalized) % 2:
        facets.append(normalized[-2:])
    return list(dict.fromkeys(facets))


def select_lexical_entity_facets(
    query: str,
    *,
    limit: int = 16,
) -> list[str]:
    """Return literal drug and non-unit abbreviation query entities."""

    maximum = max(0, int(limit))
    if maximum <= 0:
        return []
    normalized_query = unicodedata.normalize("NFKC", str(query or "")).casefold()
    analyzed = [term for term in analyze_search_text(query).split() if term]
    output: list[str] = []

    def append(values: Iterable[str]) -> None:
        for raw in values:
            value = unicodedata.normalize("NFKC", str(raw or "")).casefold().strip()
            if not value or value in output or value not in normalized_query:
                continue
            output.append(value)
            if len(output) >= maximum:
                return

    append(_literal_query_drug_terms(normalized_query))
    append(
        term
        for term in analyzed
        if (
            len(term) >= 2
            and _ASCII_QUERY_TERM_RE.fullmatch(term)
            and term not in _QUERY_UNIT_TERMS
            and not any(char.isdigit() for char in term)
        )
    )
    return output[:maximum]


def select_lexical_anchor_facets(
    query: str,
    *,
    limit: int = 16,
) -> list[str]:
    """Return literal entity, abbreviation, and numeric/unit query anchors."""

    maximum = max(0, int(limit))
    if maximum <= 0:
        return []
    normalized_query = unicodedata.normalize("NFKC", str(query or "")).casefold()
    analyzed = [term for term in analyze_search_text(query).split() if term]
    output = select_lexical_entity_facets(normalized_query, limit=maximum)
    bound_numeric_units = [
        _constraint_key(match.group(0))
        for match in _BOUND_NUMERIC_UNIT_RE.finditer(normalized_query)
    ]
    bound_atoms = {
        atom
        for facet in bound_numeric_units
        for atom in re.findall(r"\d+(?:\.\d+)?|mg|kg|ml|g|公斤|千克|毫升|岁|月龄|个月|天|日|周|次", facet)
    }

    def append(values: Iterable[str]) -> None:
        for raw in values:
            value = unicodedata.normalize("NFKC", str(raw or "")).casefold().strip()
            if not value or value in output or value not in normalized_query:
                continue
            output.append(value)
            if len(output) >= maximum:
                return

    if len(output) >= maximum:
        return output
    for facet in bound_numeric_units:
        if facet and facet not in output:
            output.append(facet)
            if len(output) >= maximum:
                return output
    append(
        term
        for term in analyzed
        if (
            any(char.isdigit() for char in term)
            or (len(term) >= 2 and term in _QUERY_UNIT_TERMS)
        )
        and term not in bound_atoms
    )
    return output[:maximum]


def select_lexical_dimension_facets(
    query: str,
    *,
    limit: int = 16,
) -> list[str]:
    """Return compact literal answer-dimension facets from the user query."""

    maximum = max(0, int(limit))
    if maximum <= 0:
        return []
    normalized_query = unicodedata.normalize("NFKC", str(query or "")).casefold()
    matched_dimensions: list[str] = []
    for dimension in _QUERY_DIMENSION_TERMS:
        if dimension not in normalized_query:
            continue
        if any(dimension in broader for broader in matched_dimensions):
            continue
        matched_dimensions.append(dimension)

    output: list[str] = []
    for dimension in matched_dimensions:
        for facet in _non_overlapping_cjk_facets(dimension):
            if facet in output:
                continue
            output.append(facet)
            if len(output) >= maximum:
                return output
    return output


def select_lexical_query_facets(
    query: str,
    *,
    limit: int = 16,
) -> list[str]:
    """Select literal high-value facets for one bounded lexical ranking pass.

    Facets are scoring hints only. They are copied from the query, never alias-
    expanded, and do not alter scope or evidence identity.
    """

    maximum = max(0, int(limit))
    if maximum <= 0:
        return []
    normalized_query = unicodedata.normalize("NFKC", str(query or "")).casefold()
    output = select_lexical_anchor_facets(normalized_query, limit=maximum)

    def append(values: Iterable[str]) -> None:
        for raw in values:
            value = unicodedata.normalize("NFKC", str(raw or "")).casefold().strip()
            if not value or value in output or value not in normalized_query:
                continue
            output.append(value)
            if len(output) >= maximum:
                return

    append(select_lexical_dimension_facets(normalized_query, limit=maximum))
    append(select_lexical_residual_relation_facets(normalized_query, limit=maximum))
    return output[:maximum]


def _evenly_sample(values: list[str], limit: int) -> list[str]:
    if limit <= 0 or not values:
        return []
    if len(values) <= limit:
        return list(values)
    if limit == 1:
        return [values[len(values) // 2]]
    indices = [
        round(index * (len(values) - 1) / (limit - 1))
        for index in range(limit)
    ]
    return [values[index] for index in dict.fromkeys(indices)]


def select_lexical_query_terms(query: str, *, limit: int = 24) -> list[str]:
    """Select bounded query terms without changing the v1 index analyzer.

    Hard literals and user-authored dimensions are retained before the bounded
    CJK fallback. Drug names are included only when the exact recognized surface
    occurs in the query; aliases and new entities are never inferred here.
    """

    maximum = max(0, int(limit))
    if maximum <= 0:
        return []
    normalized_query = unicodedata.normalize("NFKC", str(query or "")).casefold()
    analyzed = [term for term in analyze_search_text(query).split() if term]
    if not analyzed:
        return []

    output: list[str] = []
    seen: set[str] = set()

    def append(values: Iterable[str]) -> None:
        for raw in values:
            value = unicodedata.normalize("NFKC", str(raw or "")).casefold().strip()
            if not value or value in seen:
                continue
            seen.add(value)
            output.append(value)
            if len(output) >= maximum:
                return

    numeric_and_units = [
        term
        for term in analyzed
        if any(char.isdigit() for char in term) or term in _QUERY_UNIT_TERMS
    ]
    append(numeric_and_units)
    if len(output) >= maximum:
        return output

    abbreviations = [
        term
        for term in analyzed
        if len(term) >= 2 and _ASCII_QUERY_TERM_RE.fullmatch(term)
    ]
    append(abbreviations)
    if len(output) >= maximum:
        return output

    append(
        _index_terms_for_literals(_literal_query_drug_terms(normalized_query))
    )
    if len(output) >= maximum:
        return output

    append(
        _index_terms_for_literals(
            term
            for term in _QUERY_DIMENSION_TERMS
            if term in normalized_query
        )
    )
    if len(output) >= maximum:
        return output

    bigrams = list(
        dict.fromkeys(
            term
            for term in analyzed
            if len(term) == 2 and _CJK_QUERY_TERM_RE.fullmatch(term)
        )
    )
    append(_evenly_sample(bigrams, maximum - len(output)))
    if len(output) >= maximum:
        return output

    unigrams = list(
        dict.fromkeys(
            term
            for term in analyzed
            if len(term) == 1 and _CJK_QUERY_TERM_RE.fullmatch(term)
        )
    )
    append(_evenly_sample(unigrams, maximum - len(output)))
    return output


def query_priority_profile(query: str) -> QueryPriorityProfile:
    normalized = _clean_term(query)
    index = dict(_drug_query_index())
    literal_terms = _literal_query_drug_terms(normalized)
    matched_groups = [index[term] for term in literal_terms if term in index]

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
    intent_terms = tuple(dict.fromkeys([
        *(
            term
            for term in QUERY_INTENT_TERMS
            if term in normalized or term in segmented
        ),
        *select_lexical_residual_relation_facets(normalized),
    ]))[:_MAX_PRIORITY_TERMS]
    exact_entity_terms = tuple(dict.fromkeys(
        term
        for group in matched_groups
        for term in group
    ))
    entity_blocker_terms = tuple(
        term
        for term, _expansions in _drug_query_index()
        if term in exact_entity_terms
        or any(literal and literal in term for literal in literal_terms)
    )
    return QueryPriorityProfile(
        tuple(entity_terms),
        intent_terms,
        exact_entity_terms,
        entity_blocker_terms,
    )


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
    exact_terms = set(profile.exact_entity_terms or profile.entity_terms)
    entity_lengths = [
        len(term)
        for _start, _end, term in _longest_non_overlapping_drug_spans(
            text,
            candidate_terms=profile.entity_blocker_terms or profile.entity_terms,
        )
        if term in exact_terms
    ]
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
        candidate_text = _candidate_text(item)
        substring_entity_match = int(
            any(term and term in candidate_text for term in profile.entity_terms)
        )
        priority_tier = (
            3
            if entity_match and intent_matches
            else 2
            if entity_match
            else 1
            if substring_entity_match
            else 0
        )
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
        item["_query_entity_substring_match"] = bool(substring_entity_match)
        item["_query_entity_match_chars"] = entity_chars
        item["_query_intent_match_count"] = intent_matches
        decorated.append(
            (
                (
                    -priority_tier,
                    -intent_matches if entity_match else 0,
                    -entity_chars,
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
    "select_lexical_anchor_facets",
    "select_lexical_dimension_facets",
    "select_lexical_entity_facets",
    "select_lexical_query_facets",
    "select_lexical_query_terms",
    "select_lexical_residual_relation_facets",
]
