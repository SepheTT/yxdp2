"""Versioned PPI content, independent of the retired table runtime.

Page numbers are navigation leads, never runtime evidence. No clinical verdict
is computed from this module; the host checks identity and delivery separately.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

CONTENT_ROOT = Path(__file__).resolve().parents[1] / "data" / "ppi_review"


def load_content() -> dict:
    return json.loads((CONTENT_ROOT / "content.v1.json").read_text(encoding="utf-8"))


def identify_drug(name: str, vocabulary: dict | None = None) -> dict:
    vocabulary = vocabulary or load_content()["vocabulary"]
    text = str(name).strip().casefold()
    compact = re.sub(r"\s+", "", text)
    matches = []
    for category, aliases in vocabulary["classes"].items():
        for alias, canonical in aliases.items():
            token = alias.casefold()
            # English aliases must be whole words, including inside dosage forms.
            if token.isascii():
                hit = re.search(r"(?<![a-z])" + re.escape(token) + r"(?![a-z])", text)
            else:
                hit = token in compact
            if hit:
                matches.append((len(token), category, canonical, alias))
    if not matches:
        return {"class": "other", "canonical_name": "", "matched_alias": "",
                "vocabulary_version": vocabulary["version"]}
    _, category, canonical, alias = max(matches)
    # A compound label with independent agents is ambiguous, not two drug lines.
    longest = alias.casefold()
    remaining = compact.replace(longest, "")
    ambiguous = any(c != canonical and a.casefold() in remaining
                    for _, _, c, a in matches)
    return {"class": "ambiguous" if ambiguous else category,
            "canonical_name": canonical, "matched_alias": alias,
            "vocabulary_version": vocabulary["version"]}
