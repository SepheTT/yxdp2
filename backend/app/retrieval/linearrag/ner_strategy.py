"""NER strategy abstraction for LinearRAG generalisation.

Provides a Protocol-based strategy pattern so that domain-specific NER
(medical vs general) can be selected at build / query time without
changing downstream code.

Key design decisions (v6 spec):
- NerEntity uses the same field names as MedicalEntity (text/type/start/end)
  so all downstream code (router, builder, activation, normaliser) works
  with zero changes.
- MedicalNerStrategy is a pure delegation wrapper — it returns the original
  MedicalEntity objects unchanged.
- GeneralNerStrategy uses jieba (required) + spaCy (optional) + n-gram
  fallback.
"""
from __future__ import annotations

import re
import string
from typing import NamedTuple, Protocol, runtime_checkable

# ---------------------------------------------------------------------------
# Unified entity type (field-compatible with MedicalEntity)
# ---------------------------------------------------------------------------

class NerEntity(NamedTuple):
    """Unified entity representation. Same fields as MedicalEntity."""
    text: str
    type: str   # DRUG, DISEASE, PERSON, LOCATION, ORGANIZATION, CONCEPT, KEYWORD, ...
    start: int
    end: int


# ---------------------------------------------------------------------------
# Strategy protocol
# ---------------------------------------------------------------------------

@runtime_checkable
class NerStrategy(Protocol):
    """NER strategy protocol."""
    def extract_entities(self, text: str) -> list[NerEntity]:
        ...


# ---------------------------------------------------------------------------
# Domain normalisation
# ---------------------------------------------------------------------------

def _normalize_domain(raw: str | None) -> str:
    """Normalise graph_domain values for query-side routing.

    NULL / 'medical' / 'medical_v*' -> 'medical'
    'general' / 'general_v*' -> 'general'
    """
    if not raw:
        return "medical"
    raw = raw.lower().strip()
    if raw.startswith("medical"):
        return "medical"
    if raw.startswith("general"):
        return "general"
    return "medical"


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def get_ner_strategy(domain: str) -> NerStrategy:
    """Return the NER strategy for the given domain."""
    domain = _normalize_domain(domain)
    if domain == "medical":
        return MedicalNerStrategy()
    if domain == "general":
        return GeneralNerStrategy()
    raise ValueError(f"Unknown NER domain: {domain}")


# ---------------------------------------------------------------------------
# Medical strategy (pure delegation)
# ---------------------------------------------------------------------------

class MedicalNerStrategy:
    """Medical-domain NER — delegates to existing extract_entities().

    Returns the original MedicalEntity objects unchanged.
    """

    def extract_entities(self, text: str) -> list[NerEntity]:
        from .medical_ner import extract_entities as _medical_extract
        return _medical_extract(text)  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# General strategy
# ---------------------------------------------------------------------------

_GENERAL_STOPWORDS = frozenset({
    "的", "了", "在", "是", "和", "与", "或", "为", "中", "有",
    "对", "及", "等", "到", "由", "从", "被", "把", "让", "向",
    "不", "也", "都", "就", "而", "又", "所", "以", "这", "那",
    "上", "下", "个", "之", "其", "如", "于", "但", "可", "来",
})

# jieba POS tags we keep
_KEEP_POS = frozenset({"n", "nr", "ns", "nt", "nz", "vn", "an"})

_POS_TO_TYPE = {
    "nr": "PERSON",
    "ns": "LOCATION",
    "nt": "ORGANIZATION",
    "n": "CONCEPT",
    "nz": "CONCEPT",
    "vn": "CONCEPT",
    "an": "CONCEPT",
}

# spaCy entity type mapping
_SPACY_TYPE_MAP = {
    "PERSON": "PERSON",
    "ORG": "ORGANIZATION",
    "GPE": "LOCATION",
    "LOC": "LOCATION",
    "EVENT": "CONCEPT",
    "PRODUCT": "CONCEPT",
    "WORK_OF_ART": "CONCEPT",
}

_SPACY_TYPES = frozenset(_SPACY_TYPE_MAP.keys())

_MIN_TOKEN_LEN = 2
_MAX_TOKEN_LEN = 12


class GeneralNerStrategy:
    """General-domain NER: jieba + spaCy (optional) + n-gram fallback."""

    def __init__(self) -> None:
        try:
            import jieba
            import jieba.posseg
            self._jieba = jieba
            self._jieba_posseg = jieba.posseg
        except ImportError:
            raise ImportError(
                "GeneralNerStrategy requires jieba. "
                "Install with: pip install jieba>=0.42"
            )

        # spaCy is optional
        self._spacy_nlp = None
        try:
            import spacy
            self._spacy_nlp = spacy.load("zh_core_web_sm")
        except Exception:
            pass  # graceful degrade

    def extract_entities(self, text: str) -> list[NerEntity]:
        if not text or not text.strip():
            return []

        entities: list[NerEntity] = []

        # Layer 1: jieba segmentation + POS filtering
        entities.extend(self._jieba_extract(text))

        # Layer 2: spaCy NER (optional)
        entities.extend(self._spacy_extract(text))

        # Layer 3: n-gram fallback (only when Layer 1+2 < 3 entities)
        if len(entities) < 3:
            entities.extend(self._ngram_extract(text))

        # Deduplicate + resolve overlaps
        return self._resolve_overlaps(entities)

    def _jieba_extract(self, text: str) -> list[NerEntity]:
        results: list[NerEntity] = []
        offset = 0
        for word, pos in self._jieba_posseg.cut(text):
            start = text.find(word, offset)
            if start == -1:
                start = offset
            end = start + len(word)
            offset = end

            if pos not in _KEEP_POS:
                continue
            if not (_MIN_TOKEN_LEN <= len(word) <= _MAX_TOKEN_LEN):
                continue
            if word in _GENERAL_STOPWORDS:
                continue

            entity_type = _POS_TO_TYPE.get(pos, "CONCEPT")
            results.append(NerEntity(text=word, type=entity_type, start=start, end=end))

        return results

    def _spacy_extract(self, text: str) -> list[NerEntity]:
        if self._spacy_nlp is None:
            return []
        results: list[NerEntity] = []
        doc = self._spacy_nlp(text[:5000])  # limit to 5k chars
        for ent in doc.ents:
            if ent.label_ not in _SPACY_TYPES:
                continue
            if len(ent.text) < _MIN_TOKEN_LEN:
                continue
            if ent.text in _GENERAL_STOPWORDS:
                continue
            mapped_type = _SPACY_TYPE_MAP.get(ent.label_, "CONCEPT")
            results.append(NerEntity(
                text=ent.text,
                type=mapped_type,
                start=ent.start_char,
                end=ent.end_char,
            ))
        return results

    def _ngram_extract(self, text: str) -> list[NerEntity]:
        """N-gram fallback: extract frequently occurring 2-4 grams."""
        results: list[NerEntity] = []
        # Clean text
        clean = re.sub(r"[^\u4e00-\u9fff\w]", "", text)
        if len(clean) < 4:
            return results

        freq: dict[str, int] = {}
        for n in range(2, 5):
            for i in range(len(clean) - n + 1):
                gram = clean[i:i + n]
                if gram in _GENERAL_STOPWORDS:
                    continue
                if all(c in string.punctuation or c.isdigit() for c in gram):
                    continue
                freq[gram] = freq.get(gram, 0) + 1

        # Keep grams with freq >= 2
        for gram, count in sorted(freq.items(), key=lambda x: -x[1]):
            if count < 2:
                continue
            if len(results) >= 5:
                break
            # Find first occurrence
            idx = text.find(gram)
            if idx == -1:
                idx = 0
            results.append(NerEntity(
                text=gram, type="KEYWORD", start=idx, end=idx + len(gram),
            ))

        return results

    @staticmethod
    def _resolve_overlaps(entities: list[NerEntity]) -> list[NerEntity]:
        """Deduplicate and resolve overlapping spans.

        Rules:
        - Deduplicate by (lower(text), type)
        - When two spans overlap, keep the longer one
        """
        # Deduplicate by (lower_text, type)
        seen: set[tuple[str, str]] = set()
        unique: list[NerEntity] = []
        for e in entities:
            key = (e.text.lower(), e.type)
            if key not in seen:
                seen.add(key)
                unique.append(e)

        # Sort by start, then by length descending
        unique.sort(key=lambda e: (e.start, -(e.end - e.start)))

        # Remove overlapping spans (keep longer)
        result: list[NerEntity] = []
        last_end = -1
        for e in unique:
            if e.start >= last_end:
                result.append(e)
                last_end = e.end

        return result


# ---------------------------------------------------------------------------
# Entity quality filter (used by router for general domain gating)
# ---------------------------------------------------------------------------

def _is_meaningful(entity: NerEntity) -> bool:
    """Check if an entity is meaningful (for general-domain router gating)."""
    text = entity.text
    if len(text) < 2:
        return False
    if text.isdigit():
        return False
    if all(c in string.punctuation for c in text):
        return False
    if text in _GENERAL_STOPWORDS:
        return False
    return True
