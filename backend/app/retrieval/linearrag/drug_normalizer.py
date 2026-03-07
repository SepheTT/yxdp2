"""DRUG entity canonicalization for LinearRAG.

Maps drug aliases (brand names, English INN, salt forms) to their
Chinese generic name (canonical form).

Usage:
    normalize_drug_name("aspirin")       -> "阿司匹林"
    normalize_drug_name("拜阿司匹灵")     -> "阿司匹林"
    normalize_drug_name("阿司匹林")       -> "阿司匹林"  (identity)
    normalize_drug_name("unknown_drug")  -> None
"""
from __future__ import annotations

import importlib.resources
from typing import Optional

_RESOURCES_PKG = "app.retrieval.linearrag.resources"


def _load_alias_map() -> dict[str, str]:
    """Load alias->canonical mappings from drug_aliases.txt.

    Also adds identity mappings for canonical names that appear as targets
    (so normalize_drug_name("阿司匹林") -> "阿司匹林").
    """
    try:
        ref = importlib.resources.files(_RESOURCES_PKG).joinpath("drug_aliases.txt")
        text = ref.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError, TypeError):
        return {}

    alias_map: dict[str, str] = {}
    canonicals: set[str] = set()

    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "|" not in line:
            continue
        parts = line.split("|", 1)
        alias = parts[0].strip()
        canonical = parts[1].strip()
        if alias and canonical:
            alias_map[alias.lower()] = canonical
            canonicals.add(canonical)

    # Identity mappings: canonical -> canonical
    for c in canonicals:
        alias_map.setdefault(c.lower(), c)

    return alias_map


# Module-level singleton, loaded once.
_ALIAS_MAP: dict[str, str] = _load_alias_map()


def normalize_drug_name(text: str) -> Optional[str]:
    """Normalize a drug name to its Chinese generic canonical form.

    Returns the canonical name if found, None otherwise.
    Case-insensitive lookup.
    """
    if not text:
        return None
    return _ALIAS_MAP.get(text.lower().strip())


def normalize_query_drug_terms(
    entities: list,
) -> list[str]:
    """Given a list of MedicalEntity, return canonical drug names for DRUG entities.

    Non-DRUG entities are ignored. Entities that can't be normalized are
    returned as-is (lowercased). Deduplication preserves order.
    """
    seen: set[str] = set()
    result: list[str] = []
    for ent in entities:
        if getattr(ent, "type", None) != "DRUG":
            continue
        canonical = normalize_drug_name(ent.text)
        term = canonical if canonical else ent.text.lower()
        if term not in seen:
            seen.add(term)
            result.append(term)
    return result


def query_has_drug_alias(query: str) -> bool:
    """Check if the query text contains any known drug alias or canonical name.

    Used by the router to detect DRUG references that NER might miss
    (e.g. brand names like 诺欣妥, 格华止 that aren't in the NER dictionary).
    """
    if not query:
        return False
    q_lower = query.lower()
    for alias in _ALIAS_MAP:
        if alias in q_lower:
            return True
    return False


def extract_drug_aliases_from_query(query: str) -> list[str]:
    """Scan query text for known drug aliases and return their canonical names.

    Unlike normalize_query_drug_terms (which works on NER-extracted entities),
    this scans raw query text — catching alias-only drug names that NER misses.
    Returns deduplicated canonical names in discovery order.
    """
    if not query:
        return []
    q_lower = query.lower()
    seen: set[str] = set()
    result: list[str] = []
    for alias, canonical in _ALIAS_MAP.items():
        if alias in q_lower and canonical not in seen:
            seen.add(canonical)
            result.append(canonical)
    return result


def get_canonical_for_entity(entity_text: str, entity_type: str) -> Optional[str]:
    """Get canonical name for a trigraph entity.

    Only DRUG entities get canonicalization. Returns None for non-DRUG types.
    """
    if entity_type != "DRUG":
        return None
    return normalize_drug_name(entity_text)
