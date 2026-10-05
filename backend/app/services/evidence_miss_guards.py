"""Advisory PPI delivery coverage and within-run comparisons; never verdict gates.

Only receipt-bound, item-local delivery text is input to coverage. This module
does not retrieve, mint evidence, change conclusions, or call models.
"""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata


@lru_cache(maxsize=1)
def basis_map():
    return json.loads((Path(__file__).resolve().parents[1] /
        'data/ppi_review/key_basis.v1.json').read_text(encoding='utf-8'))


def normalized(value):
    return re.sub(r'[\s\W_]+', '', unicodedata.normalize('NFKC', str(value)).casefold())


def certain_diagnoses(prescription, content_version='v6'):
    from app.services.ppi_review_content import load_content, content_at_least
    if content_at_least(content_version, 7):
        from app.services.ppi_review_content import clinical_policy_facts
        return sorted({normalized(d) for d in clinical_policy_facts(prescription, content_version)['disease_diagnoses']})
    syntax = load_content(content_version)['institution_policy']['diagnosis_syntax']
    parts = re.split(syntax['separators'], str(prescription.get('fields', {}).get('diagnoses', '')))
    return sorted({normalized(d) for d in parts if d.strip() and
        not any(m in d for m in syntax['uncertainty_markers']) and
        not re.match(r'^\s*(?:无|否认|未见|排除)', d)})


def required_basis(prescription, content_version='v6'):
    from app.services.ppi_review_content import prescription_drug_classes, clinical_policy_facts
    if not prescription.get('ppi_medication_ids'):
        return []
    diagnoses = certain_diagnoses(prescription, content_version)
    classes = prescription_drug_classes(prescription)
    facts = clinical_policy_facts(prescription, content_version)
    acute_long = bool(facts['duration_policy']['matched_diagnoses']['acute']) and any(
        s['supply_status'] == 'computed' and Decimal(s['supply_days']) > 7
        for s in facts['duration_policy']['ppi_supplies'])
    triggers = {'ppi': True, 'gastritis': any('胃炎' in d and '急性' not in d or
        '功能性消化不良' in d for d in diagnoses), 'acute_long': acute_long,
        'antithrombotic': bool(classes & {'antiplatelet', 'anticoagulant'}),
        'nsaid': 'NSAID' in classes,
        'renal': any(any(t in d for t in ('慢性肾功能不全', '慢性肾脏病')) for d in diagnoses),
        'srmd': any(normalized(t) in d for t in basis_map()['srmd_terms'] for d in diagnoses)}
    # Chronic renal impairment must also see the SRMD list that it can be
    # confused with; this is a reading reminder, not a preventive indication.
    triggers['srmd'] |= triggers['renal']
    return [e for e in basis_map()['entries'] if triggers[e['trigger']]]


def passage_matches(entry, passages):
    """Loose fragment matching within one delivered page, across split units.

    Doc + page + a recognizable title/first clause identify the basis; chunk
    IDs, table punctuation and whitespace do not. No title-only/doc-only hits.
    """
    texts = []
    for p in passages:
        if str(p.get('document_id') or p.get('doc_id') or '') != entry['document_id']:
            continue
        if str(p.get('page_no')) not in {str(n) for n in entry['pages']}:
            continue
        texts.append(normalized(p.get('text') or p.get('excerpt') or p.get('content') or ''))
    # Each alternative is a conjunction, not a regex prescribing exact prose.
    joined = ''.join(texts)
    return bool(joined) and any(all(normalized(t) in joined for t in tokens)
        for tokens in entry['fragment_alternatives'])


def coverage(prescription, passages, content_version='v6'):
    entries = required_basis(prescription, content_version)
    rows = [dict(basis_id=e['id'], category=e['category'], document_id=e['document_id'],
        pages=e['pages'], delivered=passage_matches(e, passages)) for e in entries]
    return dict(map_version=basis_map()['version'], content_version=content_version, status='checked',
        expected_count=len(rows), delivered_count=sum(r['delivered'] for r in rows),
        rows=rows, key_basis_missing=[r['basis_id'] for r in rows if not r['delivered']])


def delivery_coverage(prescription, deliveries, registry, run_id, content_version='v6'):
    passages = []
    for d in deliveries:
        receipt = registry.get(d.source_ref)
        if (d.item_key == prescription['item_key'] and d.run_id == run_id and
            d.registry_id == registry.registry_id and receipt and receipt.origin_run_id == run_id):
            passages.append(dict(document_id=receipt.document_id, page_no=receipt.page_no, text=d.text))
    return coverage(prescription, passages, content_version)


def annotate_result(result, prescription, deliveries, registry, run_id, content_version='v6'):
    # Advisory failure cannot fail a review or erase a clinical conclusion.
    try:
        table = delivery_coverage(prescription, deliveries, registry, run_id, content_version)
    except Exception:
        table = dict(status='unavailable', map_version='ppi-key-basis/v1', rows=[],
            key_basis_missing=[], warning='key_basis_check_unavailable')
    result['key_basis_coverage'] = table
    result['key_basis_missing'] = table['key_basis_missing']
    return result


def consistency_key(prescription, content_version='v6'):
    from app.services.ppi_review_content import prescription_drug_classes, identify_drug
    diagnoses = certain_diagnoses(prescription, content_version)
    if not diagnoses or not prescription.get('ppi_medication_ids'):
        return None  # empty/uncertain diagnosis is not a clinical situation
    drugs = []
    for d in prescription.get('medications', []):
        if d['medication_id'] not in prescription['ppi_medication_ids']:
            continue
        identity = d.get('drug_identity') or identify_drug(d['fields'].get('raw_name', ''))
        name = identity.get('canonical_name') or normalized(d['fields'].get('raw_name', ''))
        drugs.append(name)
    if not drugs:
        return None
    categories = prescription_drug_classes(prescription) & set(basis_map()['partner_classes'])
    return tuple(diagnoses), tuple(sorted(set(drugs))), tuple(sorted(categories))


def consistency(records):
    """records = [(frozen prescription, canonical result)]. No PHI in output."""
    groups = defaultdict(list)
    for p, r in records:
        if not r or r.get('execution_status') == 'skipped_no_ppi':
            continue
        key = consistency_key(p, r.get('key_basis_coverage', {}).get('content_version', 'v6'))
        if key is not None:
            groups[key].append((p, r))
    alerts = []
    for members in groups.values():
        if len(members) < 2:
            continue
        dimensions = sorted({c['check_key'] for _, r in members for c in r.get('checks', [])})
        differing = []
        for dimension in ['overall'] + dimensions:
            signatures = {tuple(sorted({str(c.get('verdict')) for c in r.get('checks', [])
                if c['check_key'] == dimension})) if dimension != 'overall' else (r.get('verdict'),)
                for _, r in members}
            if len(signatures) > 1:
                differing.append(dimension)
        if differing:
            alerts.append(dict(item_keys=[p['item_key'] for p, _ in members],
                serials=[p.get('fields', {}).get('serial') for p, _ in members], dimensions=differing))
    return alerts


def run_annotations(records):
    try:
        alerts = consistency(records)
        status = 'checked'
    except Exception:
        alerts, status = [], 'unavailable'
    by_item = defaultdict(list)
    for alert in alerts:
        for key in alert['item_keys']:
            by_item[key].append(alert)
    covered = [r['key_basis_coverage'] for _, r in records if r and 'key_basis_coverage' in r]
    expected = sum(t.get('expected_count', 0) for t in covered)
    delivered = sum(t.get('delivered_count', 0) for t in covered)
    return dict(consistency_status=status, inconsistency_groups=alerts,
        basis_expected_count=expected, basis_delivered_count=delivered,
        basis_coverage_rate=delivered / expected if expected else None,
        basis_checked_items=sum(t.get('status') == 'checked' for t in covered),
        basis_unassessed_items=sum(bool(p.get('ppi_medication_ids')) and
            (not r or r.get('key_basis_coverage', {}).get('status') != 'checked') for p, r in records),
        basis_missing_items=sum(bool(t.get('key_basis_missing')) for t in covered)), dict(by_item)


def annotate_projection(rows, values):
    try:
        records = [(json.loads(r['frozen_input_json']) if isinstance(r['frozen_input_json'], str)
            else r['frozen_input_json'], (json.loads(r['result_json']) if isinstance(r.get('result_json'), str)
            else r.get('result_json') or {}).get('result')) for r in rows if r['profile'] == 'ppi_table_review/v1']
        summary, by_item = run_annotations(records)
    except Exception:
        summary, by_item = dict(consistency_status='unavailable', warning='run_advisory_unavailable'), {}
    result = deepcopy(values)
    for item in result:
        item['same_situation_inconsistency'] = by_item.get(item['item_key'], [])
    return result, summary
