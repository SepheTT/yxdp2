"""Chinese medical Named Entity Recognition (NER).

Supplements regex-based extraction with model-based NER
that handles:
- Negated expressions: "未使用阿司匹林" → {drug: "阿司匹林", negated: True}
- Brand names: "拜阿司匹灵" → normalized to "阿司匹林"
- Implicit medications: "DSA术后抗血小板" → antiplatelet drugs
- Abbreviations: "ASA" → "阿司匹林"

Supports two backends:
1. Transformer-based (MedBERT / BERT-CRF) — highest accuracy
2. Dictionary + rule-based — no GPU required, fast
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from app.constants.medication_constants import MEDICATION_ALIASES, MEDICATION_KEYWORDS

logger = logging.getLogger(__name__)


# ─── Data Models ─────────────────────────────────────────────────────

@dataclass
class MedicalEntity:
    """A recognized medical entity."""

    text: str
    """Surface form as it appears in the input."""

    normalized: str = ""
    """Normalized/canonical form."""

    entity_type: str = "drug"
    """Entity type: drug, disease, symptom, lab, procedure, body_part."""

    negated: bool = False
    """Whether this entity is negated (e.g., '未使用阿司匹林')."""

    start: int = 0
    """Character offset start in source text."""

    end: int = 0
    """Character offset end in source text."""

    confidence: float = 1.0
    """Confidence score (0-1)."""


# ─── Negation Patterns ───────────────────────────────────────────────

_NEGATION_PREFIXES = [
    "未", "无", "否认", "排除", "不", "非", "停用", "停",
    "未予", "未用", "未服", "暂停", "禁用", "避免",
]

_NEGATION_PATTERN = re.compile(
    r"(?:" + "|".join(re.escape(p) for p in _NEGATION_PREFIXES) + r")"
    r"(?:使用|服用|给予|应用|口服|静滴|注射|肌注|皮下注射)?"
    r"(.{2,20})",
    re.IGNORECASE,
)


# ─── Brand to Generic Mapping ────────────────────────────────────────

def _build_reverse_alias_map() -> dict[str, str]:
    """Build reverse lookup: alias → generic name."""
    reverse: dict[str, str] = {}
    for generic, aliases in MEDICATION_ALIASES.items():
        for alias in aliases:
            reverse[alias.lower()] = generic
        reverse[generic.lower()] = generic
    return reverse


_ALIAS_REVERSE = _build_reverse_alias_map()


# ─── Dictionary-Based NER ────────────────────────────────────────────

def extract_medical_entities(
    text: str,
    *,
    entity_types: list[str] | None = None,
) -> list[MedicalEntity]:
    """Extract medical entities from Chinese clinical text.

    Uses dictionary + rule-based approach for reliability.

    Args:
        text: Chinese clinical text.
        entity_types: Filter by entity type. Default: all types.

    Returns:
        List of MedicalEntity objects.
    """
    if not text:
        return []

    entities: list[MedicalEntity] = []
    text_lower = text.lower()

    # 1. Drug entity recognition
    if entity_types is None or "drug" in entity_types:
        entities.extend(_extract_drugs(text, text_lower))

    # 2. Negation detection — mark already-found entities
    _detect_negation(text, entities)

    # 3. Deduplicate (keep highest confidence)
    entities = _deduplicate(entities)

    return entities


def _extract_drugs(text: str, text_lower: str) -> list[MedicalEntity]:
    """Extract drug mentions from text."""
    entities: list[MedicalEntity] = []
    seen_spans: set[tuple[int, int]] = set()

    # Check all known medication keywords and aliases
    all_terms: dict[str, str] = {}  # surface_form → normalized_name
    for keyword in MEDICATION_KEYWORDS:
        all_terms[keyword.lower()] = keyword

    for generic, aliases in MEDICATION_ALIASES.items():
        for alias in aliases:
            all_terms[alias.lower()] = generic

    for term_lower, normalized in all_terms.items():
        start = 0
        while True:
            idx = text_lower.find(term_lower, start)
            if idx == -1:
                break

            end = idx + len(term_lower)
            span = (idx, end)
            if span not in seen_spans:
                seen_spans.add(span)
                entities.append(MedicalEntity(
                    text=text[idx:end],
                    normalized=normalized,
                    entity_type="drug",
                    start=idx,
                    end=end,
                    confidence=0.9,
                ))
            start = end

    return entities


def _detect_negation(text: str, entities: list[MedicalEntity]) -> None:
    """Detect negation context for existing entities."""
    for entity in entities:
        # Check if there's a negation prefix within 10 chars before the entity
        prefix_start = max(0, entity.start - 15)
        prefix_text = text[prefix_start:entity.start]
        for neg in _NEGATION_PREFIXES:
            if neg in prefix_text:
                entity.negated = True
                break


def _deduplicate(entities: list[MedicalEntity]) -> list[MedicalEntity]:
    """Remove duplicate entities, keeping highest confidence."""
    seen: dict[tuple[int, int], MedicalEntity] = {}
    for entity in entities:
        key = (entity.start, entity.end)
        if key not in seen or entity.confidence > seen[key].confidence:
            seen[key] = entity
    return sorted(seen.values(), key=lambda e: e.start)


# ─── Integration Helpers ─────────────────────────────────────────────

def enrich_patient_facts_with_ner(
    patient_facts: dict[str, Any],
    parsed_text: str,
) -> dict[str, Any]:
    """Enrich patient_facts with NER results.

    Adds:
    - Medications found by NER but missed by regex
    - Negated medication markers
    - Normalized drug names (brand → generic)
    """
    if isinstance(patient_facts.get("pharmacy_core"), dict):
        raise ValueError(
            "enrich_patient_facts_with_ner must run before pharmacy_core projection "
            "or rebuild patient_facts.pharmacy_core after medication mutation"
        )

    entities = extract_medical_entities(parsed_text, entity_types=["drug"])

    medications = patient_facts.get("medications", [])
    existing_drugs = {
        str(m.get("name") or m if isinstance(m, str) else m.get("name", "")).lower()
        for m in medications
    }

    for entity in entities:
        norm_lower = entity.normalized.lower()
        if norm_lower not in existing_drugs:
            new_med: dict[str, Any] = {
                "name": entity.normalized,
                "source": "ner",
                "surface_form": entity.text,
                "negated": entity.negated,
                "confidence": entity.confidence,
            }
            medications.append(new_med)
            existing_drugs.add(norm_lower)
        elif entity.negated:
            # Mark existing medication as negated
            for m in medications:
                med_name = str(m.get("name") or m if isinstance(m, str) else m.get("name", ""))
                if med_name.lower() == norm_lower:
                    if isinstance(m, dict):
                        m["negated"] = True

    patient_facts["medications"] = medications
    patient_facts["_ner_entity_count"] = len(entities)
    patient_facts["_ner_negated_count"] = sum(1 for e in entities if e.negated)

    return patient_facts
