"""Versioned PPI content, independent of the retired table runtime.

Page numbers are navigation leads, never runtime evidence. No clinical verdict
is computed from this module; the host checks identity and delivery separately.
"""
from __future__ import annotations

from copy import deepcopy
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


def clopidogrel_medication_ids(prescription):
    """Reuse the same curated drug master as the applicability decision."""
    root = CONTENT_ROOT.parents[1] / 'skills_runtime/prescription_review_engine/data/clinical_dictionaries'
    master = json.loads((root / 'drug_master.json').read_text(encoding='utf-8'))['entries']
    aliases = [a for e in master if e.get('canonical_name') == '氯吡格雷'
               for a in e.get('aliases', []) + e.get('brand_names', [])]
    return {d['medication_id'] for d in prescription['medications']
            if any((bool(re.search(r'(?<![a-z0-9])' + re.escape(a.casefold()) + r'(?![a-z0-9])',
                                  str(d['fields'].get('raw_name', '')).casefold())) if a.isascii()
                    else a in re.sub(r'\s+', '', str(d['fields'].get('raw_name', '')))) for a in aliases)}


def host_not_applicable_checks(prescription):
    """Applicability, never a clinical approval. Unknown routes/ages stay open."""
    from app.services.terminology_vocabulary import load_seed, match_term, match_key
    decisions = {}
    for key, present in prescription_partner_presence(prescription).items():
        if not present:
            decisions[key] = {'reason': '本处方未开具相关药物（院外/其他处方用药未知）',
                'fact_refs': [deepcopy(d['cell_refs']['raw_name']) for d in prescription['medications']],
                'determination_source': 'host_prescription_drug_list'}
    # Consult the frozen S1 match first; legacy cells use the immutable S1 seed.
    # Exports may render the SAME route twice as label(label). Both entire
    # terms must resolve to the same concept; do not extract a route substring.
    routes, refs = [], []
    snapshot = load_seed()
    for d in prescription['medications']:
        if d['medication_id'] not in prescription['ppi_medication_ids']:
            continue
        raw = str(d['fields'].get('route', ''))
        term = d.get('supply_days', {}).get('terminology', {}).get('route', {})
        if term.get('raw_text') != raw or not term.get('recognized'):
            term = match_term(raw, 'route', snapshot)
            pair = re.fullmatch(r'([^()（）]+)[(（]([^()（）]+)[)）]', raw.strip())
            if pair:
                left, right = [match_term(p.strip(), 'route', snapshot) for p in pair.groups()]
                if left['recognized'] and right['recognized'] and left['concept_id'] == right['concept_id']:
                    term = dict(left, raw_text=raw, span=[0, len(raw)])
            if match_key(raw) in {'嚼服', '咀嚼服用'}:
                term = dict(match_term('口服', 'route', snapshot), raw_text=raw, span=[0, len(raw)])
        routes.append(term)
        if d['cell_refs'].get('route'):
            refs.append(deepcopy(d['cell_refs']['route']))
    if (routes and len(refs) == len(routes) and all(t.get('recognized') and not t.get('is_injection')
            and t.get('concept_id') not in {'route_other', 'injection', 'intravenous',
                'intraspinal', 'intraarticular', 'intrapleural', 'intraperitoneal'} for t in routes)):
        decisions['diluent_admin'] = {'reason': '本处方PPI均为非注射途径，无需溶媒检查',
            'fact_refs': refs, 'determination_source': 'host_ppi_route', 'route_terminology': routes}
    age = str(prescription.get('fields', {}).get('age', '')).strip()
    years = re.fullmatch(r'(\d{1,3}(?:\.\d+)?)\s*(?:周岁|岁|years?|yrs?)?', age, re.IGNORECASE)
    age_refs = [deepcopy(r) for r in prescription['cell_refs'].values() if r['field'] == 'age']
    if years and float(years[1]) >= 18 and age_refs:
        decisions['pediatric_special'] = {'reason': '年龄已满18岁，儿童检查不适用',
            'fact_refs': age_refs, 'determination_source': 'host_age'}
    return decisions
