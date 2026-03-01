"""Chinese medical NER for LinearRAG Tri-Graph construction.

Supports spaCy (optional, lazy-loaded) with rule-based fallback.
Entity types: DRUG / DISEASE / SYMPTOM / LAB / PROCEDURE
"""
from __future__ import annotations

import re
from typing import NamedTuple

_spacy_nlp = None
_spacy_loaded = False


class MedicalEntity(NamedTuple):
    text: str
    type: str  # DRUG / DISEASE / SYMPTOM / LAB / PROCEDURE
    start: int
    end: int


def extract_entities(text: str) -> list[MedicalEntity]:
    """Unified NER entry point. Prefers spaCy, falls back to rules silently."""
    if not text or not text.strip():
        return []

    global _spacy_nlp, _spacy_loaded
    if not _spacy_loaded:
        _spacy_loaded = True
        try:
            import spacy
            _spacy_nlp = spacy.load("zh_core_web_sm")
        except Exception:
            _spacy_nlp = None

    entities: list[MedicalEntity] = []
    if _spacy_nlp is not None:
        try:
            entities = _spacy_ner(text)
        except Exception:
            entities = []

    # Always supplement with rule-based NER (catches patterns spaCy might miss)
    rule_entities = _rule_based_ner(text)
    seen = {(e.text.lower(), e.type) for e in entities}
    for ent in rule_entities:
        key = (ent.text.lower(), ent.type)
        if key not in seen:
            entities.append(ent)
            seen.add(key)

    return entities


def _spacy_ner(text: str) -> list[MedicalEntity]:
    """Extract entities using spaCy NLP pipeline."""
    doc = _spacy_nlp(text)  # type: ignore[misc]
    entities: list[MedicalEntity] = []
    for ent in doc.ents:
        ent_type = _map_spacy_label(ent.label_)
        if ent_type:
            entities.append(MedicalEntity(text=ent.text, type=ent_type, start=ent.start_char, end=ent.end_char))
    return entities


def _map_spacy_label(label: str) -> str | None:
    """Map spaCy NER labels to our medical entity types."""
    mapping = {
        "DRUG": "DRUG",
        "DISEASE": "DISEASE",
        "SYMPTOM": "SYMPTOM",
        "LAB": "LAB",
        "PROCEDURE": "PROCEDURE",
        "ORG": None,
        "PERSON": None,
        "GPE": None,
        "LOC": None,
    }
    return mapping.get(label)


# ─── Rule-based NER patterns ─────────────────────────────────────────

# Chinese drug suffixes
_DRUG_SUFFIX_RE = re.compile(
    r"[\u4e00-\u9fff]{2,8}(?:片|胶囊|注射液|滴丸|颗粒|口服液|缓释片|肠溶片|分散片|软胶囊|滴眼液|喷雾剂|乳膏|凝胶)"
)
# English drug name suffixes
_DRUG_EN_RE = re.compile(
    r"\b[A-Za-z]{3,}(?:in|ol|ne|ab|mab|nib|tid|zole|pril|artan|statin|dipine)\b",
    re.IGNORECASE,
)
# Chinese disease suffixes
_DISEASE_RE = re.compile(
    r"[\u4e00-\u9fff]{2,10}(?:病|症|炎|癌|瘤|综合征|衰竭|梗死|栓塞|出血|感染)"
)
# Lab test patterns
_LAB_RE = re.compile(
    r"\b(?:ALT|AST|Cr|eGFR|WBC|RBC|PLT|HbA1c|HGB|BUN|CRP|PCT|INR|PT|APTT|FBG|TC|TG|LDL-C|HDL-C|UA|K\+?|Na\+?|Ca2?\+?|Mg2?\+?)\b",
    re.IGNORECASE,
)
# Chinese lab terms
_LAB_CN_RE = re.compile(
    r"(?:血肌酐|肌酐清除率|转氨酶|血小板|白细胞|红细胞|血红蛋白|肾小球滤过率|凝血酶原时间|国际标准化比值)"
)
# Procedure patterns
_PROCEDURE_RE = re.compile(
    r"[\u4e00-\u9fff]{2,8}(?:手术|置换术|植入术|造影|穿刺|透析|介入治疗|支架术)"
)
_PROCEDURE_EN_RE = re.compile(
    r"\b(?:PCI|CABG|CT|MRI|ECG|EEG)\b",
    re.IGNORECASE,
)


def _rule_based_ner(text: str) -> list[MedicalEntity]:
    """Rule-based medical NER using regex patterns."""
    entities: list[MedicalEntity] = []
    seen: set[tuple[str, str]] = set()

    patterns: list[tuple[re.Pattern[str], str]] = [
        (_DRUG_SUFFIX_RE, "DRUG"),
        (_DRUG_EN_RE, "DRUG"),
        (_DISEASE_RE, "DISEASE"),
        (_LAB_RE, "LAB"),
        (_LAB_CN_RE, "LAB"),
        (_PROCEDURE_RE, "PROCEDURE"),
        (_PROCEDURE_EN_RE, "PROCEDURE"),
    ]

    for pattern, ent_type in patterns:
        for match in pattern.finditer(text):
            key = (match.group().lower(), ent_type)
            if key not in seen:
                seen.add(key)
                entities.append(MedicalEntity(
                    text=match.group(),
                    type=ent_type,
                    start=match.start(),
                    end=match.end(),
                ))

    return entities
