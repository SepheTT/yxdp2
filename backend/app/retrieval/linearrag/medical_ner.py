"""Chinese medical NER for LinearRAG Tri-Graph construction.

Priority: dictionary (longest-match) -> regex -> spaCy (optional supplement).
Entity types: DRUG / DISEASE / SYMPTOM / LAB / PROCEDURE / BODY_PART
"""
from __future__ import annotations

import importlib.resources
import re
from typing import NamedTuple

_spacy_nlp = None
_spacy_loaded = False


class MedicalEntity(NamedTuple):
    text: str
    type: str  # DRUG / DISEASE / SYMPTOM / LAB / PROCEDURE / BODY_PART
    start: int
    end: int


# ─── Dictionary loader ───────────────────────────────────────────────

_RESOURCES_PKG = "app.retrieval.linearrag.resources"


def _load_dictionary(filename: str) -> list[str]:
    """Load dictionary entries from a packaged resource file, one per line, skip comments."""
    manual_entries, auto_entries = _load_dictionary_sections(filename)
    return manual_entries + auto_entries


def _load_dictionary_sections(filename: str) -> tuple[list[str], list[str]]:
    """Load manual and auto-merged dictionary sections separately."""
    try:
        ref = importlib.resources.files(_RESOURCES_PKG).joinpath(filename)
        text = ref.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError, TypeError):
        return [], []
    manual_entries: list[str] = []
    auto_entries: list[str] = []
    in_auto_block = False
    for line in text.splitlines():
        line = line.strip()
        if line == "# auto-merged from medical_dict by scripts/apply_medical_dictionary.py":
            in_auto_block = True
            continue
        if line == "# end auto-merged from medical_dict":
            in_auto_block = False
            continue
        if line and not line.startswith("#"):
            if in_auto_block:
                auto_entries.append(line)
            else:
                manual_entries.append(line)
    return manual_entries, auto_entries


# Pre-compiled dictionary regex patterns (built once at module load).
# Sorted by length descending for longest-match semantics via regex alternation.

def _build_dict_pattern(entries: list[str]) -> re.Pattern[str] | None:
    """Build a regex pattern from dictionary entries, longest-first."""
    if not entries:
        return None
    sorted_entries = sorted(set(entries), key=len, reverse=True)
    escaped = [re.escape(e) for e in sorted_entries]
    return re.compile("|".join(escaped))


class _DictionaryMatcher:
    """Trie-based longest matcher for large packaged dictionaries."""

    _END = ""

    def __init__(self, entries: list[str]) -> None:
        root: dict[str, dict] = {}
        for entry in sorted(set(entries), key=len, reverse=True):
            if not entry:
                continue
            node = root
            for char in entry:
                node = node.setdefault(char, {})
            node[self._END] = {}
        self._root = root

    def finditer(self, text: str):
        if not self._root:
            return
        text_len = len(text)
        for start in range(text_len):
            node = self._root
            longest_end: int | None = None
            for idx in range(start, text_len):
                node = node.get(text[idx])
                if node is None:
                    break
                if self._END in node:
                    longest_end = idx + 1
            if longest_end is not None:
                yield start, longest_end, text[start:longest_end]


_DRUG_MANUAL_DICT_ENTRIES, _DRUG_AUTO_DICT_ENTRIES = _load_dictionary_sections("drug_names.txt")
_DISEASE_MANUAL_DICT_ENTRIES, _DISEASE_AUTO_DICT_ENTRIES = _load_dictionary_sections("disease_names.txt")
_SYMPTOM_MANUAL_DICT_ENTRIES, _SYMPTOM_AUTO_DICT_ENTRIES = _load_dictionary_sections("symptom_names.txt")
_PROCEDURE_MANUAL_DICT_ENTRIES, _PROCEDURE_AUTO_DICT_ENTRIES = _load_dictionary_sections("procedure_names.txt")
_BODY_PART_MANUAL_DICT_ENTRIES, _BODY_PART_AUTO_DICT_ENTRIES = _load_dictionary_sections("body_part_names.txt")
_DRUG_DICT_ENTRIES = _DRUG_MANUAL_DICT_ENTRIES + _DRUG_AUTO_DICT_ENTRIES
_DISEASE_DICT_ENTRIES = _DISEASE_MANUAL_DICT_ENTRIES + _DISEASE_AUTO_DICT_ENTRIES
_SYMPTOM_DICT_ENTRIES = _SYMPTOM_MANUAL_DICT_ENTRIES + _SYMPTOM_AUTO_DICT_ENTRIES
_PROCEDURE_DICT_ENTRIES = _PROCEDURE_MANUAL_DICT_ENTRIES + _PROCEDURE_AUTO_DICT_ENTRIES
_BODY_PART_DICT_ENTRIES = _BODY_PART_MANUAL_DICT_ENTRIES + _BODY_PART_AUTO_DICT_ENTRIES
_DRUG_DICT_RE = _build_dict_pattern(_DRUG_DICT_ENTRIES)
_DISEASE_DICT_RE = _build_dict_pattern(_DISEASE_DICT_ENTRIES)
_DRUG_MANUAL_DICT_MATCHER = _DictionaryMatcher(_DRUG_MANUAL_DICT_ENTRIES)
_DRUG_AUTO_DICT_MATCHER = _DictionaryMatcher(_DRUG_AUTO_DICT_ENTRIES)
_DISEASE_MANUAL_DICT_MATCHER = _DictionaryMatcher(_DISEASE_MANUAL_DICT_ENTRIES)
_DISEASE_AUTO_DICT_MATCHER = _DictionaryMatcher(_DISEASE_AUTO_DICT_ENTRIES)
_SYMPTOM_MANUAL_DICT_MATCHER = _DictionaryMatcher(_SYMPTOM_MANUAL_DICT_ENTRIES)
_SYMPTOM_AUTO_DICT_MATCHER = _DictionaryMatcher(_SYMPTOM_AUTO_DICT_ENTRIES)
_PROCEDURE_MANUAL_DICT_MATCHER = _DictionaryMatcher(_PROCEDURE_MANUAL_DICT_ENTRIES)
_PROCEDURE_AUTO_DICT_MATCHER = _DictionaryMatcher(_PROCEDURE_AUTO_DICT_ENTRIES)
_BODY_PART_MANUAL_DICT_MATCHER = _DictionaryMatcher(_BODY_PART_MANUAL_DICT_ENTRIES)
_BODY_PART_AUTO_DICT_MATCHER = _DictionaryMatcher(_BODY_PART_AUTO_DICT_ENTRIES)


# ─── Rule-based NER patterns (regex fallback) ────────────────────────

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


# ─── Public API ───────────────────────────────────────────────────────

def extract_entities(text: str, *, include_spacy: bool = True) -> list[MedicalEntity]:
    """Unified NER entry point.

    Priority order:
      1. Dictionary scan (longest-match, highest priority)
      2. Regex rules (catches suffix-based patterns the dictionary misses)
      3. spaCy (optional supplement, lazy-loaded)

    Dedup: (lower(text), type) uniqueness. Stable sort by (start, -length).
    """
    if not text or not text.strip():
        return []

    # Track occupied spans to avoid overlapping matches across layers.
    # Each layer only adds entities whose spans don't overlap prior ones.
    occupied: list[tuple[int, int]] = []
    seen: set[tuple[str, str]] = set()
    entities: list[MedicalEntity] = []

    def _add(ent: MedicalEntity) -> bool:
        """Add entity if key is new and span doesn't overlap. Returns True if added."""
        key = (ent.text.lower(), ent.type)
        if key in seen:
            return False
        if _overlaps(ent.start, ent.end, occupied):
            return False
        seen.add(key)
        entities.append(ent)
        occupied.append((ent.start, ent.end))
        return True

    # Layer 1: Dictionary scan
    _dictionary_ner(text, _add)

    # Layer 2: Regex rules
    _rule_based_ner(text, _add)

    # Layer 3: spaCy (optional)
    if include_spacy:
        _optional_spacy_ner(text, _add)

    # Stable sort: by start position, then longer entity first
    entities.sort(key=lambda e: (e.start, -(e.end - e.start)))
    return entities


# ─── Layer 1: Dictionary NER ─────────────────────────────────────────

def _dictionary_ner(text: str, add_fn) -> None:
    """Scan text against dictionary entries using trie longest-match."""
    candidates: list[tuple[int, int, int, str, str]] = []
    for priority, matcher, ent_type in [
        (0, _DRUG_MANUAL_DICT_MATCHER, "DRUG"),
        (1, _DRUG_AUTO_DICT_MATCHER, "DRUG"),
        (2, _PROCEDURE_MANUAL_DICT_MATCHER, "PROCEDURE"),
        (3, _PROCEDURE_AUTO_DICT_MATCHER, "PROCEDURE"),
        (4, _DISEASE_MANUAL_DICT_MATCHER, "DISEASE"),
        (5, _DISEASE_AUTO_DICT_MATCHER, "DISEASE"),
        (6, _SYMPTOM_MANUAL_DICT_MATCHER, "SYMPTOM"),
        (7, _SYMPTOM_AUTO_DICT_MATCHER, "SYMPTOM"),
        (8, _BODY_PART_MANUAL_DICT_MATCHER, "BODY_PART"),
        (9, _BODY_PART_AUTO_DICT_MATCHER, "BODY_PART"),
    ]:
        for start, end, surface in matcher.finditer(text):
            candidates.append((start, end, priority, ent_type, surface))

    candidates.sort(key=lambda item: (item[0], item[2], -(item[1] - item[0])))
    dict_occupied: list[tuple[int, int]] = []
    for start, end, _priority, ent_type, surface in candidates:
        if _overlaps(start, end, dict_occupied):
            continue
        dict_occupied.append((start, end))
        add_fn(MedicalEntity(
            text=surface,
            type=ent_type,
            start=start,
            end=end,
        ))


# ─── Layer 2: Rule-based NER ─────────────────────────────────────────

def _rule_based_ner(text: str, add_fn=None) -> list[MedicalEntity]:
    """Rule-based medical NER using regex patterns.

    When called with add_fn, adds to shared dedup set (layered mode).
    When called without add_fn, returns standalone entity list (backward compat).
    """
    standalone = add_fn is None
    if standalone:
        seen: set[tuple[str, str]] = set()
        result: list[MedicalEntity] = []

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
            ent = MedicalEntity(
                text=match.group(),
                type=ent_type,
                start=match.start(),
                end=match.end(),
            )
            if standalone:
                key = (ent.text.lower(), ent.type)
                if key not in seen:
                    seen.add(key)
                    result.append(ent)
            else:
                add_fn(ent)

    if standalone:
        return result
    return []


# ─── Layer 3: spaCy (optional) ───────────────────────────────────────

def _optional_spacy_ner(text: str, add_fn) -> None:
    """Extract entities using spaCy NLP pipeline (optional, lazy-loaded)."""
    global _spacy_nlp, _spacy_loaded
    if not _spacy_loaded:
        _spacy_loaded = True
        try:
            import spacy
            _spacy_nlp = spacy.load("zh_core_web_sm")
        except Exception:
            _spacy_nlp = None

    if _spacy_nlp is None:
        return

    try:
        doc = _spacy_nlp(text)
    except Exception:
        return

    _SPACY_LABEL_MAP = {
        "DRUG": "DRUG",
        "DISEASE": "DISEASE",
        "SYMPTOM": "SYMPTOM",
        "LAB": "LAB",
        "PROCEDURE": "PROCEDURE",
    }

    for ent in doc.ents:
        ent_type = _SPACY_LABEL_MAP.get(ent.label_)
        if ent_type:
            add_fn(MedicalEntity(
                text=ent.text,
                type=ent_type,
                start=ent.start_char,
                end=ent.end_char,
            ))


# ─── Helpers ──────────────────────────────────────────────────────────

def _overlaps(start: int, end: int, spans: list[tuple[int, int]]) -> bool:
    """Check if [start, end) overlaps any span in the list."""
    for s, e in spans:
        if start < e and end > s:
            return True
    return False
