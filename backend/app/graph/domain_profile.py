"""Domain profile for cross-disease evidence filtering.

Each review_type maps to a DomainProfile that declares which clinical
domains are expected (disease_tags, required_topics, medication_classes)
and which are explicitly out-of-scope (forbidden_topics).  Retrieval
hits that match forbidden_topics are penalised so that cross-domain
literature does not pollute the evidence set.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class DomainProfile:
    primary_domain: str
    disease_tags: list[str] = field(default_factory=list)
    required_topics: list[str] = field(default_factory=list)
    forbidden_topics: list[str] = field(default_factory=list)
    medication_classes: list[str] = field(default_factory=list)
    evidence_intents: list[str] = field(default_factory=list)
    confidence: float = 0.8

    # ── query helpers ────────────────────────────────────────────

    def is_in_domain(self, text: str) -> bool | None:
        """Return True (in-domain), False (cross-domain), or None (unknown)."""
        if not text:
            return None
        lower = text.lower()
        if self.forbidden_topics and any(t.lower() in lower for t in self.forbidden_topics):
            return False
        if self.disease_tags and any(t.lower() in lower for t in self.disease_tags):
            return True
        return None

    def domain_relevance_score(self, text: str) -> float:
        """Heuristic relevance score: positive = in-domain, negative = cross-domain."""
        if not text:
            return 0.0
        lower = text.lower()
        score = 0.0
        for tag in self.disease_tags:
            if tag.lower() in lower:
                score += 1.0
        for topic in self.required_topics:
            if topic.lower() in lower:
                score += 0.5
        for topic in self.forbidden_topics:
            if topic.lower() in lower:
                score -= 2.0
        return score

    def is_weak_filter(self) -> bool:
        return self.confidence < 0.6

    def to_dict(self) -> dict[str, Any]:
        return {
            "primary_domain": self.primary_domain,
            "disease_tags": self.disease_tags,
            "required_topics": self.required_topics,
            "forbidden_topics": self.forbidden_topics,
            "medication_classes": self.medication_classes,
            "evidence_intents": self.evidence_intents,
            "confidence": self.confidence,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DomainProfile:
        return cls(
            primary_domain=str(data.get("primary_domain") or ""),
            disease_tags=list(data.get("disease_tags") or []),
            required_topics=list(data.get("required_topics") or []),
            forbidden_topics=list(data.get("forbidden_topics") or []),
            medication_classes=list(data.get("medication_classes") or []),
            evidence_intents=list(data.get("evidence_intents") or []),
            confidence=float(data.get("confidence", 0.8)),
        )


# ── Registry: default profiles per review_type ─────────────────

DOMAIN_PROFILE_REGISTRY: dict[str, dict[str, Any]] = {
    "stroke_medication_review": {
        "primary_domain": "stroke",
        "disease_tags": ["缺血性卒中", "脑梗死", "脑卒中", "TIA", "短暂性脑缺血"],
        "required_topics": ["脑卒中", "缺血性卒中", "脑血管", "抗血小板", "抗凝"],
        "forbidden_topics": [
            "偏头痛", "丛集性头痛", "紧张型头痛", "migraine",
            "癫痫", "帕金森", "阿尔茨海默", "多发性硬化",
        ],
        "medication_classes": ["抗血小板", "抗凝", "他汀", "降压"],
        "evidence_intents": ["抗血小板", "抗凝", "调脂", "溶栓"],
        "confidence": 0.85,
    },
    "pneumonia_medication_review": {
        "primary_domain": "pneumonia",
        "disease_tags": ["肺炎", "社区获得性肺炎", "CAP", "HAP", "医院获得性肺炎"],
        "required_topics": ["肺炎", "社区获得性肺炎", "抗感染", "抗菌药"],
        "forbidden_topics": [
            "泌尿道感染", "皮肤软组织感染", "腹腔感染", "骨关节感染", "心内膜炎",
        ],
        "medication_classes": ["抗菌药", "抗生素", "头孢", "青霉素", "喹诺酮"],
        "evidence_intents": ["抗感染", "经验性治疗", "降阶梯", "疗程"],
        "confidence": 0.80,
    },
    "ppi_medication_review": {
        "primary_domain": "ppi",
        "disease_tags": ["质子泵抑制剂", "PPI", "胃食管反流", "消化性溃疡"],
        "required_topics": ["质子泵抑制剂", "PPI", "抑酸", "胃食管反流"],
        "forbidden_topics": [],
        "medication_classes": ["PPI", "H2受体拮抗剂"],
        "evidence_intents": ["抑酸", "预防应激性溃疡", "疗程"],
        "confidence": 0.75,
    },
    "antibiotic_medication_review": {
        "primary_domain": "antibiotic",
        "disease_tags": ["抗菌药", "抗生素", "抗感染"],
        "required_topics": ["抗菌药", "抗生素", "抗感染", "耐药"],
        "forbidden_topics": [],
        "medication_classes": ["抗菌药", "抗生素"],
        "evidence_intents": ["抗感染", "药敏", "降阶梯"],
        "confidence": 0.70,
    },
}


def build_domain_profile(
    review_type: str,
    dsl_profile: dict[str, Any] | None = None,
) -> DomainProfile:
    """Build a DomainProfile by merging registry defaults with optional DSL overrides."""
    base = dict(DOMAIN_PROFILE_REGISTRY.get(review_type, {
        "primary_domain": review_type,
        "confidence": 0.5,
    }))

    if dsl_profile and isinstance(dsl_profile, dict):
        for key in ("disease_tags", "required_topics", "forbidden_topics",
                     "medication_classes", "evidence_intents"):
            extra = dsl_profile.get(key)
            if isinstance(extra, list) and extra:
                existing = set(base.get(key, []))
                merged = list(base.get(key, []))
                for item in extra:
                    if item not in existing:
                        merged.append(item)
                        existing.add(item)
                base[key] = merged
        if "confidence" in dsl_profile:
            base["confidence"] = float(dsl_profile["confidence"])
        if "primary_domain" in dsl_profile:
            base["primary_domain"] = str(dsl_profile["primary_domain"])

    return DomainProfile.from_dict(base)
