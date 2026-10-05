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


def prescription_partner_presence(prescription: dict) -> dict:
    """Drug-list applicability only; curated aliases are not clinical rules.

    Reuse the existing class/master assets without invoking the retired runtime.
    Uncatalogued partners still need model DDI review: absence from a curated
    watchlist is not proof of no interaction.
    """
    root = CONTENT_ROOT.parents[1] / 'skills_runtime/prescription_review_engine/data/clinical_dictionaries'
    classes = json.loads((root / 'drug_classes.json').read_text(encoding='utf-8'))['classes']
    master = json.loads((root / 'drug_master.json').read_text(encoding='utf-8'))['entries']

    def matches(alias, name):
        alias, name = alias.casefold(), name.casefold()
        if alias.isascii():
            return bool(re.search(r'(?<![a-z0-9])' + re.escape(alias) + r'(?![a-z0-9])', name))
        return alias in re.sub(r'\s+', '', name)

    names = [str(d['fields'].get('raw_name', '')) for d in prescription['medications']]
    present = set()
    clopidogrel = False
    for name in names:
        for category, payload in classes.items():
            aliases = list(payload.get('canonical_aliases', {})) + payload.get('aliases', [])
            if any(matches(a, name) for a in aliases):
                present.add(category)
        for entry in master:
            if any(matches(a, name) for a in entry.get('aliases', []) + entry.get('brand_names', [])):
                present.update(entry.get('class_ids', [entry.get('class_id')]))
                if entry.get('canonical_name') == '氯吡格雷':
                    clopidogrel = True
    return {'duplicate': len(prescription['ppi_medication_ids']) > 1 or bool(present & {'H2RA', 'P-CAB'}),
            'ddi_clopidogrel': clopidogrel,
            'ddi_other': any(d['medication_id'] not in prescription['ppi_medication_ids']
                             for d in prescription['medications']),
            'gastroprotection': bool(present & {'NSAID', 'antiplatelet', 'anticoagulant', 'glucocorticoid'})}
