"""Versioned PPI content, independent of the retired table runtime.

Page numbers are navigation leads, never runtime evidence. Versioned institution
policy constrains indication assessments; final negatives still require the
host's separate identity, delivery and evidence checks.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
import json
import re
from pathlib import Path

CONTENT_ROOT = Path(__file__).resolve().parents[1] / "data" / "ppi_review"


CONTENT_VERSIONS = tuple(f"v{n}" for n in range(1, 11))


def content_at_least(version, minimum: int) -> bool:
    """Gate only known content versions; unknown/ordinary workflows stay out."""
    return isinstance(version, str) and version in CONTENT_VERSIONS and int(version[1:]) >= minimum


def load_content(version="v1") -> dict:
    if version not in CONTENT_VERSIONS:
        raise ValueError("ppi_content_version_invalid")
    return json.loads((CONTENT_ROOT / f"content.{version}.json").read_text(encoding="utf-8"))


def apply_content_matcher(material, *, content_version, snapshot):
    """v9-only derivation before ledger freeze, using the selected frozen vocab.

    The source cells/identity and vocabulary ref are retained. No DB reads or
    active-pointer resolution occur here. Legacy content returns unchanged.
    """
    version = load_content(content_version).get('terminology_matcher_version')
    if version is None:
        return material
    from app.services.table_supply_days import compute_supply_days
    from app.services.table_prescription_material import structure_preview
    if material.get('terminology_ref') != snapshot.ref:
        raise ValueError('terminology_ref_unavailable')
    result = deepcopy(material)
    result['matcher_version'] = version
    for prescription in result['prescriptions']:
        prescription['matcher_version'] = version
        for drug in prescription['medications']:
            drug['supply_days'] = compute_supply_days(drug['fields'], drug['cell_refs'],
                                                     snapshot=snapshot, matcher_version=version)
    result['structure_preview'] = structure_preview(result)
    return result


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


def prescription_drug_classes(prescription: dict) -> set:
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
    for name in names:
        for category, payload in classes.items():
            aliases = list(payload.get('canonical_aliases', {})) + payload.get('aliases', [])
            if any(matches(a, name) for a in aliases):
                present.add(category)
        for entry in master:
            if any(matches(a, name) for a in entry.get('aliases', []) + entry.get('brand_names', [])):
                present.update(entry.get('class_ids', [entry.get('class_id')]))
    return present


def prescription_partner_presence(prescription: dict) -> dict:
    present = prescription_drug_classes(prescription)
    return {'duplicate': len(prescription['ppi_medication_ids']) > 1 or bool(present & {'H2RA', 'P-CAB'}),
            'ddi_clopidogrel': bool(clopidogrel_medication_ids(prescription)),
            'ddi_other': any(d['medication_id'] not in prescription['ppi_medication_ids']
                             for d in prescription['medications']),
            'gastroprotection': bool(present & {'NSAID', 'antiplatelet', 'anticoagulant', 'glucocorticoid'})}


def clinical_policy_facts(prescription, content_version):
    """Frozen institution terms classify facts, never supply runtime evidence."""
    policy = load_content(content_version).get('institution_policy')
    if not policy:
        return None
    syntax = policy['diagnosis_syntax']
    raw = str(prescription.get('fields', {}).get('diagnoses', ''))
    diagnoses = [d.strip() for d in re.split(syntax['separators'], raw) if d.strip()]
    excluded, eligible, symptoms, uncertainties = [], [], [], []
    for diagnosis in diagnoses:
        markers = [m for m in syntax['uncertainty_markers'] if m in diagnosis]
        if content_at_least(content_version, 7):
            # Normalize uncertainty before negation: "不能排除" is affirmative
            # under the new institution policy, not an explicit denial.
            normalized = diagnosis
            for marker in sorted(markers, key=len, reverse=True):
                normalized = normalized.replace(marker, '')
            normalized = re.sub(r'[（(]\s*[）)]', '', normalized).strip()
            if re.match(r'^(?:无(?!症状|痛)|否认|未见|排除|未患|未诊断)', normalized):
                excluded.append({'text': diagnosis, 'certainty': 'negated', 'markers': ['negative_prefix']})
                continue
            if not normalized:
                # Missing disease identity cannot be manufactured from a modifier.
                eligible.append(diagnosis)
                continue
            if markers:
                uncertainties.append({'text': diagnosis, 'normalized': normalized, 'markers': markers,
                                      'treated_as': 'confirmed'})
            symptom = normalized.removesuffix('症状')
            if symptom in syntax['symptom_terms']:
                symptoms.append(normalized)
            else:
                eligible.append(normalized)
        elif content_version == 'v6' and re.match(r'^(?:无|否认|未见|排除)(?:慢性|急性|萎缩性|非萎缩性|胃炎)', diagnosis):
            excluded.append({'text': diagnosis, 'certainty': 'negated', 'markers': ['negative_prefix']})
        elif markers:
            excluded.append({'text': diagnosis, 'certainty': 'uncertain', 'markers': markers})
        else:
            eligible.append(diagnosis)
    classes = prescription_drug_classes(prescription)
    pci = any(re.search(pattern, d, re.IGNORECASE)
              for d in eligible for pattern in syntax['pci_patterns'])
    duration = duration_policy_facts(prescription, eligible + symptoms, classes, pci, policy)
    other = [d for d in eligible if not any(re.search(p, d, re.I) for p in syntax['pci_patterns'])]
    # Unrecognized possible indications stay with the model; known unrelated
    # comorbidities cannot override the institution's indication constraint.
    unrelated = policy['duration_classification']['non_indication_comorbidities']
    classified = duration['matched_diagnoses']['acute'] + duration['matched_diagnoses']['chronic']
    possible_other = [d for d in other if d in classified or not any(t in d for t in unrelated)]
    triggered = []
    if pci and 'antiplatelet' not in classes:
        triggered.append('pci_without_antiplatelet')
    if excluded and not content_at_least(content_version, 7):
        triggered.append('uncertain_diagnosis_excluded')
    if symptoms and not possible_other:
        triggered.append('symptom_without_disease_indication')
    required = bool(triggered) and not possible_other and not (
        pci and 'antiplatelet' in classes)
    if duration['required_verdict']:
        triggered.append('duration_limit_exceeded')
    facts = {'policy_version': policy['version'], 'source': deepcopy(policy['source']),
            'eligible_diagnoses': eligible, 'excluded_diagnoses': excluded,
            'pci_postoperative': pci, 'antiplatelet_present': 'antiplatelet' in classes,
            'anticoagulant_present': 'anticoagulant' in classes,
            'other_possible_indications': possible_other,
            'triggered_rules': triggered, 'required_verdict': '不合理' if required else None,
            'duration_policy': duration}
    if content_at_least(content_version, 4):
        facts['certain_diagnoses'] = facts.pop('eligible_diagnoses')
        facts['diagnosis_semantics'] = '确定诊断≠PPI适应证，须对照治疗及预防适应证清单。'
        risks = gastroprotection_policy_facts(prescription, eligible, policy)
        facts['gastroprotection_risk'] = risks
        if content_at_least(content_version, 5):
            courses = duration['guideline_courses']
            matched = duration['matched_diagnoses']['chronic']
            def course_covers(diagnosis):
                return any(bool(re.search(r'(?<![a-z])' + re.escape(t) + r'(?![a-z])', diagnosis, re.I))
                           if t.isascii() else t in diagnosis for c in courses for t in c['terms'])
            duration['supply_upper_assessable'] = duration['classification'] == 'acute' or bool(
                courses and all(course_covers(d) for d in matched))
        renal = any(any(t in d for t in ('慢性肾功能不全', '慢性肾脏病')) for d in eligible)
        if renal:
            facts['triggered_rules'].append('chronic_renal_not_sup')
        # Positive prophylaxis is an alternative indication. Unclassified
        # diagnoses and unassessed prevention stay model-owned.
        renal_replacement = any(any(t in d for t in ('透析', '肾脏替代', '急性肾衰', '急性肾功能衰竭')) for d in eligible)
        no_alternative = bool(diagnoses) and not possible_other and not renal_replacement and not (pci and 'antiplatelet' in classes)
        prevention_closed = not classes & {'NSAID', 'antiplatelet', 'anticoagulant', 'glucocorticoid'} or risks['required_verdict'] == '不合理'
        facts['required_verdict'] = '不合理' if no_alternative and prevention_closed and (required or renal or risks['required_verdict'] == '不合理') else None
        if content_at_least(content_version, 6):
            facts['gastritis'] = gastritis_policy_facts(prescription, eligible, policy, risks)
            facts['diagnosis_semantics'] += '确定慢性胃炎/未分型胃炎按版本冻结机构口径推定症状；儿童仍需胃镜糜烂证据。'
    if content_at_least(content_version, 7):
        facts.update(raw_diagnoses=diagnoses, disease_diagnoses=list(eligible), symptom_diagnoses=symptoms,
                     uncertainty_as_confirmed=uncertainties,
                     diagnosis_semantics='不确定诊断按确诊；症状不等于疾病或功能性消化不良诊断。' + facts['diagnosis_semantics'])
    if content_at_least(content_version, 8):
        facts['dose_policy'] = reflux_dose_policy_facts(prescription, eligible, policy)
    if content_at_least(content_version, 10):
        facts['gastroprotection_risk']['antithrombotic_present'] = bool(classes & {'antiplatelet', 'anticoagulant'})
        facts['lprd'] = lprd_policy_facts(prescription, eligible, policy)
    return facts


def lprd_policy_facts(prescription, diagnoses, policy):
    """Institution LPRD scope; the original consensus must still be delivered."""
    from app.services.table_supply_days import computed_daily_dose_mg
    rule = policy['lprd_policy']
    matched = [d for d in diagnoses if any(
        bool(re.search(r'(?<![a-z0-9])' + re.escape(t) + r'(?![a-z0-9])', d, re.I))
        if t.isascii() else t in d for t in rule['diagnosis_terms'])]
    facts = {'version': rule['version'], 'source': deepcopy(rule['source']),
             'matched_diagnoses': matched, 'required_verdict': '合理' if matched else None,
             'ppi_daily_doses': [], 'dose_verdict': None, 'frequency_verdict': None}
    if not matched:
        return facts
    table = json.loads((CONTENT_ROOT / rule['table_asset']).read_text(encoding='utf-8'))
    entries = {e['canonical_name']: e for e in table['entries']}
    groups = {}
    for drug in prescription['medications']:
        if drug['medication_id'] not in prescription['ppi_medication_ids']:
            continue
        name = drug['drug_identity'].get('canonical_name')
        entry = entries.get(name)
        supply = drug.get('supply_days', {})
        route = supply.get('terminology', {}).get('route', {})
        if not entry or route.get('status') != 'matched' or route.get('concept_id') != 'oral':
            return facts
        daily = computed_daily_dose_mg(drug['fields'], supply)
        if daily is None:
            return facts
        frequency = Decimal(supply['frequency_projection']['doses_per_day'])
        # Cross-day supply averages are arithmetic, not an empiric daily
        # treatment schedule. Do not approve weekly/intermittent regimens.
        if frequency < 1:
            return facts
        single = daily / frequency
        group = groups.setdefault(name, {'entry': entry, 'total': Decimal(0),
            'frequency': Decimal(0), 'single_in_range': True, 'medication_ids': []})
        group['total'] += daily
        group['frequency'] += frequency
        group['single_in_range'] &= single <= entry['standard_mg_per_day']
        group['medication_ids'].append(drug['medication_id'])
    for name, group in groups.items():
        entry = group['entry']
        facts['ppi_daily_doses'].append({
            'canonical_name': name, 'medication_ids': group['medication_ids'],
            'daily_mg': format(group['total'].normalize(), 'f'),
            'doses_per_day': format(group['frequency'].normalize(), 'f'),
            'standard_mg': entry['standard_mg_per_day'],
            'dose_in_range': group['single_in_range'] and group['total'] <= 2 * entry['standard_mg_per_day'],
            'frequency_in_range': 0 < group['frequency'] <= 2,
            'policy_basis': {**deepcopy(entry['source']),
                **{k: table[k] for k in ('version', 'document_id', 'document_name', 'page_no', 'table')},
                'footnote': deepcopy(table['footnote'])}})
    if facts['ppi_daily_doses']:
        if all(d['dose_in_range'] for d in facts['ppi_daily_doses']):
            facts['dose_verdict'] = '合理'
        if all(d['frequency_in_range'] for d in facts['ppi_daily_doses']):
            facts['frequency_verdict'] = '合理'
    return facts


def reflux_dose_policy_facts(prescription, diagnoses, policy):
    """Only the frozen table's oral range is host-owned, by daily drug total."""
    from app.services.table_supply_days import computed_daily_dose_mg
    rule = policy['reflux_dose_policy']
    table = json.loads((CONTENT_ROOT / rule['table_asset']).read_text(encoding='utf-8'))
    matched = [d for d in diagnoses if any(
        bool(re.search(r'(?<![a-z])' + re.escape(t) + r'(?![a-z])', d, re.I))
        if t.isascii() else t in d for t in rule['diagnosis_terms'])]
    facts = {'version': rule['version'], 'source': deepcopy(rule['source']),
             'matched_diagnoses': matched, 'ppi_daily_doses': [], 'required_verdict': None}
    if not matched:
        return facts
    entries = {e['canonical_name']: e for e in table['entries']}
    groups = {}
    for drug in prescription['medications']:
        if drug['medication_id'] not in prescription['ppi_medication_ids']:
            continue
        name = drug['drug_identity'].get('canonical_name')
        entry = entries.get(name)
        supply = drug.get('supply_days', {})
        route = supply.get('terminology', {}).get('route', {})
        # Table 3-1 explicitly covers oral agents, not injectable doses.
        if not entry or route.get('concept_id') != 'oral' or route.get('status') != 'matched':
            return facts
        daily = computed_daily_dose_mg(drug['fields'], supply)
        if daily is None:
            return facts
        group = groups.setdefault(name, {'entry': entry, 'total': Decimal(0), 'medication_ids': []})
        group['total'] += daily
        group['medication_ids'].append(drug['medication_id'])
    for name, group in groups.items():
        entry, total = group['entry'], group['total']
        standard = entry['standard_mg_per_day']
        facts['ppi_daily_doses'].append({
            'canonical_name': name, 'medication_ids': group['medication_ids'],
            'daily_mg': format(total.normalize(), 'f'),
            'low_maintenance_mg_per_day': entry['low_maintenance_mg_per_day'],
            'standard_mg_per_day': standard,
            'in_range': entry['low_maintenance_mg_per_day'] <= total <= standard,
            'initial_treatment_note': rule['initial_treatment_note'].format(standard_mg_per_day=standard)
                if total < standard else '',
            # Frozen rule provenance, never an invented run delivery/source_ref.
            'policy_basis': {**deepcopy(entry['source']),
                **{k: table[k] for k in ('version', 'document_id', 'document_name', 'page_no', 'table')},
                'footnote': deepcopy(table['footnote'])}})
    if facts['ppi_daily_doses'] and all(d['in_range'] for d in facts['ppi_daily_doses']):
        facts['required_verdict'] = '合理'
    return facts


def gastritis_policy_facts(prescription, diagnoses, policy, risks):
    atrophic = [d for d in diagnoses if '胃炎' in d and '萎缩' in d and '非萎缩' not in d and '急性' not in d]
    chronic = [d for d in diagnoses if '胃炎' in d and '急性' not in d and d not in atrophic]
    unspecified = [d for d in chronic if '慢性' not in d]
    age = re.fullmatch(r'(\d{1,3}(?:\.\d+)?)\s*(?:周岁|岁|years?|yrs?)?',
                      str(prescription['fields'].get('age', '')).strip(), re.I)
    pediatric = age is not None and Decimal(age[1]) < 18
    # Other possibly indicated diagnoses stay model-owned. Known unrelated
    # comorbidities cannot make isolated atrophic gastritis a PPI indication.
    unrelated = policy['duration_classification']['non_indication_comorbidities']
    other = [d for d in diagnoses if d not in chronic + atrophic and not any(t in d for t in unrelated)]
    prevention = risks['required_verdict'] == '合理' or risks['required_verdict'] is None and bool(
        prescription_drug_classes(prescription) & {'NSAID', 'antiplatelet', 'anticoagulant', 'glucocorticoid'})
    ids = sorted({m['drug_identity'].get('canonical_name') for m in prescription['medications']
                  if m['medication_id'] in prescription['ppi_medication_ids'] and m['drug_identity'].get('canonical_name')})
    # Even an uncertain diagnosis needs the clause delivered to assess/exclude it;
    # only certain diagnoses may activate the institution verdict above.
    raw_diagnoses = str(prescription['fields'].get('diagnoses', ''))
    return {'delivery_required': '胃炎' in raw_diagnoses or '消化不良' in raw_diagnoses,
            'chronic_diagnoses': chronic, 'atrophic_diagnoses': atrophic,
            'unspecified_diagnoses': unspecified, 'pediatric': pediatric, 'age_known': age is not None,
            'ppi_names': ids, 'other_possible_indications': other,
            'required_verdict': ('合理' if chronic and age and not pediatric else
                                 '需人工' if (chronic and not other and not prevention) or
                                 (atrophic and not other and not prevention) else None)}


def gastroprotection_policy_facts(prescription, diagnoses, policy):
    """Recorded risk factors only, under the explicit institution table policy."""
    model = policy['risk_model']
    classes = prescription_drug_classes(prescription)
    drugs = prescription['medications']
    age = re.fullmatch(r'(\d{1,3}(?:\.\d+)?)\s*(?:周岁|岁|years?|yrs?)?',
                      str(prescription['fields'].get('age', '')).strip(), re.I)
    factors = []
    if age and Decimal(age[1]) >= model['age_threshold_years']:
        factors.append('age_ge_65')
    def positive(term, diagnosis):
        pattern = r'(?<![a-z])' + re.escape(term) + r'(?![a-z])' if term.isascii() else re.escape(term)
        return bool(re.search(pattern, diagnosis, re.I)) and not any(m in diagnosis for m in model['negative_markers'])
    if any(positive(t, d) for t in model['ulcer_bleeding_terms'] for d in diagnoses):
        factors.append('recorded_ulcer_or_gi_bleeding')
    if 'glucocorticoid' in classes:
        factors.append('concomitant_glucocorticoid')
    nsaid = 'NSAID' in classes
    oral_anticoagulant = any(any(positive(t, str(d['fields'].get('raw_name', ''))) for t in model['oral_anticoagulant_terms']) for d in drugs)
    nsaid_factors = factors + (['concomitant_anticoagulant'] if 'anticoagulant' in classes else []) + (['concomitant_antiplatelet'] if 'antiplatelet' in classes else [])
    # Count distinct canonical agents, not aliases or duplicate dosage rows.
    antithrombotics = set()
    root = CONTENT_ROOT.parents[1] / 'skills_runtime/prescription_review_engine/data/clinical_dictionaries'
    master = json.loads((root / 'drug_master.json').read_text())['entries']
    for d in drugs:
        one = {'medications': [d]}
        if prescription_drug_classes(one) & {'antiplatelet', 'anticoagulant'}:
            name = str(d['fields'].get('raw_name', ''))
            aliases = [(len(t), e['canonical_name']) for e in master
                       for t in [e['canonical_name']] + e.get('aliases', []) + e.get('brand_names', []) if positive(t, name)]
            identity = identify_drug(name)
            antithrombotics.add(max(aliases)[1] if aliases else identity['canonical_name'] or name.casefold())
    anticoagulant_factors = factors + (['multiple_antithrombotic_agents'] if len(antithrombotics) >= 2 else []) + (['concomitant_nsaid'] if nsaid else [])
    if any(positive(t, d) for t in model['antithrombotic_additional_terms'] for d in diagnoses):
        anticoagulant_factors.append('recorded_consensus_gi_risk')
    nsaid_drugs = [d for d in drugs if 'NSAID' in prescription_drug_classes({'medications': [d]})]
    ordinary = nsaid and not any(positive(t, str(d['fields'].get('raw_name', ''))) for t in model['cox2_terms'] for d in nsaid_drugs)
    short = bool(nsaid_drugs) and all(d['supply_days']['status'] == 'computed' and Decimal(d['supply_days']['days']) <= model['short_course_max_days'] for d in nsaid_drugs)
    nsaid_verdict = ('合理' if nsaid_factors else '不合理' if age and ordinary and short else None) if nsaid else None
    anticoagulant_verdict = ('合理' if anticoagulant_factors else '不合理' if age else None) if oral_anticoagulant else None
    # Other antiplatelet-only / parenteral prevention contexts are not covered
    # by these new institution decisions.
    open_context = (('antiplatelet' in classes or 'anticoagulant' in classes) and not (nsaid or oral_anticoagulant)) or ('glucocorticoid' in classes and not (nsaid or oral_anticoagulant))
    verdicts = [v for present, v in ((nsaid, nsaid_verdict), (oral_anticoagulant, anticoagulant_verdict)) if present]
    verdict = '合理' if '合理' in verdicts else '不合理' if verdicts and all(v == '不合理' for v in verdicts) and not open_context else None
    return {'version': model['version'], 'facts_scope': model['facts_scope'], 'age_known': bool(age),
            'nsaid_present': nsaid, 'oral_anticoagulant_present': oral_anticoagulant,
            'nsaid_risk_factors': sorted(set(nsaid_factors)), 'anticoagulant_risk_factors': sorted(set(anticoagulant_factors)),
            'ordinary_nsaid': bool(ordinary), 'short_course_nsaid': short,
            'nsaid_verdict': nsaid_verdict, 'anticoagulant_verdict': anticoagulant_verdict,
            'required_verdict': verdict, 'age_boundary_source': model['age_boundary_source']}


def duration_policy_facts(prescription, eligible, classes, pci, policy):
    """Compare each host-computed PPI supply with the applicable course, exactly.

    No unrelated chronic illness establishes a chronic PPI course. Unbounded
    maintenance or an unrecognized chronic course remains model-owned.
    """
    terms = policy['duration_classification']
    def matches(term, diagnosis):
        return bool(re.search(r'(?<![a-z])' + re.escape(term) + r'(?![a-z])', diagnosis, re.I)) if term.isascii() else term in diagnosis
    matched = {kind: [d for d in eligible if any(matches(t, d) for t in terms[kind + '_terms'])]
               for kind in ('acute', 'chronic')}
    if policy.get('gastritis_policy'):
        for diagnosis in eligible:
            if '胃炎' in diagnosis and '急性' not in diagnosis and diagnosis not in matched['chronic']:
                matched['chronic'].append(diagnosis)
    preventive = bool(classes & {'antiplatelet', 'anticoagulant'}) and (pci or any(
        '长期' in d and ('抗血小板' in d or '抗凝' in d) for d in eligible))
    if preventive:
        matched['chronic'].append('host_confirmed_antithrombotic_context')
    classification = ('mixed' if all(matched.values()) else 'chronic' if matched['chronic']
                      else 'acute' if matched['acute'] else 'unknown')
    courses = []
    for entry in policy['guideline_courses']:
        if not any(matches(t, d) for t in entry['terms'] for d in eligible):
            continue
        course = deepcopy(entry)
        if any(t in d for t in entry.get('exception_terms', []) for d in eligible):
            course['max_days'] = entry['exception_max_days']
            course['exception_applied'] = True
        courses.append(course)
    emergency = bool(re.search(terms['emergency_pattern'], str(prescription.get('fields', {}).get('department', ''))))
    limit = terms['emergency_limit_days'] if emergency else terms['outpatient_limit_days']
    chronic = classification in {'chronic', 'mixed'}
    # GERD may be maintenance and ulcer guidance has explicit extensions.
    # Those decisions require the delivered passage and clinical interpretation.
    bounded = courses and not preventive and all(any(matches(t, d) for c in courses for t in c['terms'])
        for d in matched['chronic']) and not any('维持' in d or 'Barrett' in d or '巴雷特' in d for d in eligible)
    upper = max(c['max_days'] for c in courses) if chronic and bounded and all(
        c['max_days'] is not None for c in courses) else None
    supplies = []
    for drug in prescription['medications']:
        if drug['medication_id'] not in prescription['ppi_medication_ids']:
            continue
        supply = drug['supply_days']
        exceeded = supply['status'] == 'computed' and ((classification == 'acute' and Decimal(supply['days']) > limit)
            or (upper is not None and Decimal(supply['days']) > upper))
        supplies.append({'medication_id': drug['medication_id'], 'supply_days': supply['days'],
            'supply_status': supply['status'], 'input_refs': deepcopy(supply['input_refs']),
            'limit_exceeded': bool(exceeded)})
    return {'classification_version': terms['version'], 'classification': classification,
            'effective_classification': 'chronic' if chronic else classification,
            'matched_diagnoses': matched, 'emergency': emergency,
            'emergency_source_refs': [r['ref_id'] for r in prescription.get('cell_refs', {}).values()
                                      if r['field'] == 'department'] if emergency else [],
            'outpatient_limit_days': limit, 'guideline_courses': courses,
            'guideline_upper_days': upper, 'ppi_supplies': supplies,
            'required_verdict': '不合理' if any(s['limit_exceeded'] for s in supplies) else None,
            'physician_reason_column': terms['physician_reason_column']}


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


def host_not_applicable_checks(prescription, *, content_version='v1'):
    """Applicability, never a clinical approval. Unknown routes/ages stay open."""
    from app.services.terminology_vocabulary import load_seed, match_term, match_key
    decisions = {}
    if content_at_least(content_version, 5) and not prescription_partner_presence(prescription)['gastroprotection']:
        decisions['conditional_indication'] = {
            'reason': '本处方无抗栓/NSAIDs/激素等需预防的联用药；院外/其他处方用药未知。',
            'fact_refs': [deepcopy(d['cell_refs']['raw_name']) for d in prescription['medications']],
            'determination_source': 'host_prescription_drug_list'}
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
        if not content_at_least(content_version, 9) and (term.get('raw_text') != raw or not term.get('recognized')):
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
