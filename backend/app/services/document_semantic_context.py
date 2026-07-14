from __future__ import annotations

import hashlib
import re
from typing import Any

from app.retrieval.linearrag.medical_ner import extract_entities


HARD_ENTITY_TYPES = {"DRUG", "DISEASE", "PROCEDURE"}
HIGH_SPECIFICITY_RE = re.compile(
    r"[\u4e00-\u9fff]{2,10}(?:病|癌|瘤|综合征|梗死|栓塞|出血|透析|造影|手术)"
)


def hard_context_diagnostics(text: str) -> dict[str, Any]:
    entities = [entity for entity in extract_entities(text) if entity.type in HARD_ENTITY_TYPES]
    covered = [(entity.start, entity.end) for entity in entities]
    unresolved: list[str] = []
    for match in HIGH_SPECIFICITY_RE.finditer(text):
        if not any(start <= match.start() and end >= match.end() for start, end in covered):
            unresolved.append("sha256:" + hashlib.sha256(match.group().encode()).hexdigest())
    return {
        "entities": entities,
        "unresolved_hard_entity_spans": sorted(set(unresolved)),
    }


def hard_context_allows(query: str, candidate: str) -> tuple[bool, dict[str, Any]]:
    diagnostics = hard_context_diagnostics(query)
    if diagnostics["unresolved_hard_entity_spans"]:
        return False, diagnostics
    normalized_candidate = candidate.lower()
    missing = [
        entity
        for entity in diagnostics["entities"]
        if entity.text.lower() not in normalized_candidate
    ]
    return not missing, {
        **diagnostics,
        "missing_hard_entity_hashes": [
            "sha256:" + hashlib.sha256(entity.text.encode()).hexdigest()
            for entity in missing
        ],
    }
