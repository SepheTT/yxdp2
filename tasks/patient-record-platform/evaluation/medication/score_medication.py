"""Frozen §8.4 scoring: missing gold fields and extra tool fields are wrong.

No fuzzy name matching, rounding-to-pass, OCR-derived gold, or zero-denominator pass.
Detailed failures contain patient text: CLI refuses output inside the repository.
"""
import argparse
import copy
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / 'backend'))
from app.services.patient_record_medication_vocabulary import normalize_width
from app.services.patient_record_medication_contract import CATALOG_GAP_NOTE, GATING_ROLES
FIELDS = ('name', 'dose', 'unit', 'route', 'frequency', 'start_time', 'stop_time',
          'order_type', 'source_role', 'administration_note')


def normal(value):
    return re.sub(r'\s+', '', normalize_width(value)).lower()


def ratio(n, d):
    return {'numerator': n, 'denominator': d, 'rate': n / d if d else None}


def key(source):
    return source.get('page_no', source.get('page')), source['row_no']


def score(gold, projection, snapshot=None):
    if gold.get('schema_version', 1) >= 2:
        return score_complete(gold, projection, snapshot)
    if any(gold.get(k) != projection.get(k) for k in ('version_id', 'file_sha256')):
        raise ValueError('gold_projection_identity_mismatch')
    if snapshot and any(snapshot.get(k) != projection.get(k) for k in ('version_id', 'generation_id', 'parse_run_id', 'file_sha256')):
        raise ValueError('snapshot_projection_identity_mismatch')
    # Gold physical row numbers come from the image; system indices include
    # differing numbers of header rows. Align locators only, never label values.
    gold = copy.deepcopy(gold)
    if snapshot:
        physical = {(r['page_no'], r['physical_row']): r['row_no'] for r in snapshot['rows'] if 'physical_row' in r}
        alignment = {key(r): physical[(r['page'], r['physical_row'])] for r in gold['rows'] if (r['page'], r.get('physical_row')) in physical}
        for r in gold['rows']:
            old = key(r)
            r['row_no'] = alignment.get(old, r['row_no'])
            for member in r['members']:
                for refs in member.get('field_sources', {}).values():
                    for ref in refs:
                        ref['row_no'] = alignment.get(key(ref), ref['row_no'])
    report = {'metadata': {k: projection.get(k) for k in ('version_id', 'generation_id', 'parse_run_id', 'file_sha256', 'projection_version', 'catalog_ref')}, 'by_source': {}, 'failures': [], 'hard_gate_items': [], 'hard_gates': {}, 'review_status': gold.get('review_status', 'unknown')}
    sources = sorted({r.get('source_role', 'order') for r in gold['rows']})
    for role in sources:
        rows = [r for r in gold['rows'] if r.get('source_role', 'order') == role]
        scope = {key(r) for r in rows}
        items = [i for i in projection['items'] if i.get('source_role') == role and any(key(s) in scope for s in i['sources'])]
        indexed = defaultdict(list)
        field_indexed = defaultdict(list)
        # Classification and parsing are separate measurements. Values actually
        # returned in undetermined/excluded rows are not empty fields.
        for bucket in ('items', 'excluded_items', 'unresolved_items'):
            for i in projection[bucket]:
                if i.get('source_role') == role and key(i['sources'][0]) in scope:
                    field_indexed[key(i['sources'][0])].append(i)
        for i in items:
            indexed[key(i['sources'][0])].append(i)
        recall = precision = correct = field_total = filled = required = located = location_total = contamination = critical = 0
        matched_ids = set()
        groups = defaultdict(set)
        for r in rows:
            if r.get('group'):
                groups[r['group']].add(key(r))
        group_results = defaultdict(set)
        for i in items:
            if i.get('group_id'):
                group_results[i['group_id']].add(key(i['sources'][0]))
        for r in rows:
            candidates = indexed[key(r)]
            for m in r['members']:
                required += sum(m.get(f) is not None for f in FIELDS)
                i = next((x for x in candidates if x['item_id'] not in matched_ids and normal(x.get('name')) == normal(m['name'])), None)
                if i:
                    matched_ids.add(i['item_id'])
                    recall += 1
                    precision += 1
                else:
                    report['failures'].append({'source': role, 'page': r['page'], 'row_no': r['row_no'], 'code': 'drug_not_matched', 'name': m['name']})
                # Match by row for diagnostics only; wrong-name drug remains a recall miss.
                field_item = i or next((x for x in field_indexed[key(r)] if normal(x.get('name')) == normal(m['name'])), None)
                if field_item is None:
                    row_items = [x for x in field_indexed[key(r)] if x['item_id'] not in matched_ids]
                    # A unique physical row is a field diagnostic, independent
                    # of classification/name recall. Do not hide returned values.
                    field_item = row_items[0] if len(row_items) == 1 else None
                if field_item and not i:
                    matched_ids.add(field_item['item_id'])
                for f in FIELDS:
                    expected = m.get(f)
                    actual = field_item.get(f) if field_item else None
                    if expected is None and actual is None:
                        continue
                    field_total += 1
                    filled += int(expected is not None and actual is not None)
                    same = normal(expected) == normal(actual) and (expected is None) == (actual is None)
                    refs = field_item.get('field_sources', {}).get(f, []) if field_item else []
                    if actual is not None:
                        location_total += 1
                        locate = bool(refs) and all(s.get('page_no') is not None and s.get('row_no') is not None and s.get('version_id') == projection['version_id'] and s.get('parse_run_id') == projection['parse_run_id'] for s in refs)
                        located += int(locate)
                        same &= locate
                    expected_refs = m.get('field_sources', {}).get(f, [])
                    if actual is not None and expected_refs:
                        same &= {key(s) for s in refs} == {key(s) for s in expected_refs}
                    correct += int(same)
                    if not same:
                        report['failures'].append({'source': role, 'page': r['page'], 'row_no': r['row_no'], 'code': 'field_wrong_or_missing', 'field': f, 'expected': expected, 'actual': actual})
                        if field_item and actual is not None and not (f == 'name' and 'name_annotation_unverified' in field_item.get('issues', [])) and not any(c in field_item.get('issues', []) for c in ('conflicting_sources', 'group_scope_ambiguous', 'group_unclosed', 'unparsed_administration_suffix', 'dose_unit_noise', 'source_structure_defect')):
                            critical += 1
                            report['hard_gate_items'].append(dict(source=role, page=r['page'], row_no=r['row_no'],
                                name=m['name'], code='unflagged_critical_errors', field=f, expected=expected, actual=actual,
                                reason='关键字段有错误非空值且没有相关字段警告'))
                if i and i.get('group_id') and group_results[i['group_id']] != groups.get(r.get('group'), set()):
                    contamination += 1
                if i:
                    for f, refs in i.get('field_sources', {}).items():
                        for s in refs:
                            if s.get('inherited_from') and key(s) not in groups.get(r.get('group'), set()):
                                contamination += 1
        # Extra items also contribute their asserted fields as errors.
        for i in items:
            if i['item_id'] not in matched_ids:
                count = sum(i.get(f) is not None for f in FIELDS)
                field_total += count
                report['failures'].append({'source': role, 'code': 'extra_drug_item', 'item_id': i['item_id']})
        decisions = [d for d in projection['row_decisions'] if (d['page_no'], d['row_no']) in scope]
        decided = {(d['page_no'], d['row_no']) for d in decisions if d.get('item_ids')}
        dropped = len(scope - decided)
        report['hard_gate_items'].extend(dict(source=role, page=page, row_no=row, code='silent_dropping',
            reason='非空输入行没有条目决策') for page, row in sorted(scope - decided))
        row_class = sum(any(d['page_no'] == r['page'] and d['row_no'] == r['row_no'] and d['classification'] == r['classification'] for d in decisions) for r in rows)
        report['by_source'][role] = {'drug_recall': ratio(recall, sum(len(r['members']) for r in rows)), 'classification_precision': ratio(precision, len(items)), 'field_accuracy': ratio(correct, field_total), 'required_field_coverage': ratio(filled, required), 'field_source_location': ratio(located, location_total), 'row_classification': ratio(row_class, len(rows)), 'unresolved_rows': sum(d['classification'] == 'undetermined' for d in decisions), 'silent_dropping': dropped, 'group_cross_contamination': contamination, 'unflagged_critical_errors': critical}
    all_ids = {i['item_id'] for b in ('items', 'excluded_items', 'unresolved_items') for i in projection[b]}
    dangling = sum(any(x not in all_ids for x in d['item_ids']) for d in projection['row_decisions'])
    if snapshot:
        expected = {(r['document_id'], r['unit_id'], r['page_no'], r['row_no']) for r in snapshot['rows'] if r['name_raw'].strip() or any(str(c or '').strip() for c in r.get('cells', []))}
        seen = {tuple(d['row_key']) for d in projection['row_decisions']}
        dangling += len(expected - seen)
        report['hard_gate_items'].extend(dict(source='order', page=k[2], row_no=k[3], unit_id=k[1],
            code='silent_dropping', reason='非空冻结医嘱输入行没有决定') for k in sorted(expected-seen))
        # Every fact source must be retained, including outside acceptance pages.
        returned = {s.get('source_id') for b in ('items', 'excluded_items', 'unresolved_items') for i in projection[b] for s in i['sources'] if s.get('source_id')}
        absent = [s for f in snapshot['facts'] for s in f['sources'] if s.get('source_id') not in returned]
        dangling += len(absent)
        report['hard_gate_items'].extend(dict(source=s.get('document_type'), page=s.get('page_no'), row_no=s.get('row_no'),
            unit_id=s.get('unit_id'), code='silent_dropping', reason='冻结事实出处没有保留') for s in absent)
        if projection.get('schema_version', 1) >= 3:
            order_units = {r['unit_id'] for r in snapshot['rows']}
            ids = {i['item_id'] for b in ('items', 'excluded_items', 'unresolved_items') for i in projection[b]}
            for u in snapshot.get('units', []):
                if u['unit_id'] in order_units:
                    continue
                text = u.get('full_text') or ''
                spans = [d for d in projection.get('span_decisions', []) if d['unit_id'] == u['unit_id'] and
                         d.get('item_ids') and all(i in ids for i in d['item_ids'])]
                if any(not any(d['char_start'] <= n < d['char_end'] for d in spans) for n, c in enumerate(text) if not c.isspace()):
                    dangling += 1
                    report['hard_gate_items'].append(dict(source='input_span', page=u['page_no'], row_no=None,
                        unit_id=u['unit_id'], code='silent_dropping', reason='非空冻结转录范围没有有效条目决定'))
    report['hard_gates'] = {'silent_dropping': dangling + sum(m['silent_dropping'] for m in report['by_source'].values()), 'group_cross_contamination': sum(m['group_cross_contamination'] for m in report['by_source'].values()), 'unflagged_critical_errors': sum(m['unflagged_critical_errors'] for m in report['by_source'].values())}
    thresholds = {'drug_recall': .95, 'classification_precision': .98, 'field_accuracy': .98, 'required_field_coverage': .95, 'field_source_location': 1.0}
    report['numerical_target_met'] = all(m[f]['rate'] is not None and m[f]['rate'] >= t for m in report['by_source'].values() for f, t in thresholds.items()) and not any(report['hard_gates'].values())
    report['acceptance'] = 'READY' if report['numerical_target_met'] and report['review_status'] == 'approved' else 'NOT READY'
    return report


def score_complete(gold, projection, snapshot, *, _catalog_gate=False):
    """Independent page/region occurrence matching; never canonical/fuzzy matching.

    The unchanged schema-1 scorer still verifies every physical order row and
    inherited field locator. Other sources include extra returned drug mentions
    in their denominator. N/A and empty scopes never become 100% recall.
    """
    legacy = copy.deepcopy(gold); legacy['schema_version'] = 1
    report = score(legacy, projection, snapshot)
    report['metadata']['schema_version'] = projection.get('schema_version', 2)
    report.setdefault('hard_gate_items', [])
    report['by_source'].setdefault('order', {**{f: ratio(0, 0) for f in ('drug_recall', 'classification_precision', 'field_accuracy', 'field_source_location')},
        'silent_dropping': 0, 'group_cross_contamination': 0, 'unflagged_critical_errors': 0})
    report['by_source']['order']['status'] = 'partial'
    actual_all = [i for b in ('items', 'unresolved_items', 'excluded_items') for i in projection[b]]
    warnings = {
        'name': {'catalog_unmatched', 'name_annotation_unverified', 'assertion_unknown', 'fact_source_not_uniquely_resolved'},
        'dose': {'dose_unit_noise', 'conflicting_sources', 'ambiguous_multiple_doses', 'unparsed_dose'},
        'unit': {'dose_unit_noise', 'conflicting_sources', 'ambiguous_multiple_doses', 'unparsed_dose'},
        'route': {'conflicting_sources', 'ambiguous_route'},
        'frequency': {'conflicting_sources', 'ambiguous_frequency'},
        'encounter_scope': {'prior_or_unknown_scope', 'assertion_unknown'},
        'assertion': {'assertion_unknown'},
    }
    for role in ('administration_record', 'narrative_mention', 'discharge_medication'):
        if role in gold.get('na_sources', []):
            report['by_source'][role] = {'status': 'N/A', 'reason': 'original_all_page_screen_no_source',
                **{f: ratio(0, 0) for f in ('drug_recall', 'classification_precision', 'field_accuracy', 'field_source_location')}}
            continue
        expected = [(p, m) for p in gold.get('passages', []) if p['source_role'] == role for m in p['members']]
        # Consents were page-screened as negatives rather than enumerated as
        # positive medication gold. They do not enter current-treatment recall.
        items = [i for i in projection['items'] if i.get('source_role') == role and i.get('assertion') != 'consented']
        diagnostics = [i for i in actual_all if i.get('source_role') == role and i.get('name')]
        used = set(); matched = correct = total = filled = required = located = locate_total = critical = silent = 0
        fields = FIELDS + ('assertion', 'encounter_scope')
        if role == 'administration_record':
            fields += ('anaesthesia_region', 'event_time_raw')
        for passage, member in expected:
            page = passage['page']; region = member.get('anaesthesia_region')
            candidates = [i for i in diagnostics if i['item_id'] not in used and any(s.get('page_no') == page for s in i['sources'])
                and normal(i.get('name')) == normal(member['name'])
                and (not region or i.get('anaesthesia_region') == region)]
            i = candidates[0] if candidates else None
            if i:
                used.add(i['item_id']); matched += int(i in items)
            else:
                report['failures'].append({'source': role, 'page': page, 'region': passage['region'], 'code': 'drug_not_matched', 'name': member['name']})
                # A retained uncertain raw source is an explicit unresolved
                # record; an absent mention with only a page-read flag is not.
                retained = any(any(s.get('page_no') == page and normal(member['name']) in normal(s.get('excerpt')) for s in x['sources']) for x in actual_all)
                input_exists = any(u['page_no'] == page and normal(member['name']) in normal(u.get('full_text'))
                                   for u in snapshot.get('units', []))
                silent += int(not retained and input_exists)
                if not retained and not input_exists:
                    report['failures'].append(dict(source=role, page=page, name=member['name'],
                        code='gold_name_not_in_frozen_transcription', reason='召回失败仍计分，原图药名不在冻结输入中，不计输入静默丢项'))
                if not retained and input_exists:
                    report['hard_gate_items'].append(dict(source=role, page=page, region=passage['region'],
                        row_no=passage.get('row_no'), name=member['name'], code='silent_dropping',
                        reason='输入药名未有条目或保留的未判定原文决策'))
            for field in fields:
                value = member.get('event_time') if field == 'event_time_raw' else member.get(field)
                actual = i.get(field) if i else None
                required += int(value is not None)
                filled += int(value is not None and actual is not None)
                if value is None and actual is None:
                    continue
                total += 1
                same = normal(value) == normal(actual) and (value is None) == (actual is None)
                if actual is not None:
                    refs = i.get('field_sources', {}).get(field, [])
                    locate = bool(refs) and any(s.get('page_no') == page for s in refs) and all(s.get('page_no') and s.get('unit_id') and
                        all(s.get(k) == projection[k] for k in ('version_id', 'parse_run_id', 'generation_id')) for s in refs)
                    locate_total += 1; located += int(locate); same &= locate
                correct += int(same)
                if not same:
                    report['failures'].append({'source': role, 'page': page, 'region': passage['region'], 'code': 'field_wrong_or_missing', 'field': field, 'expected': value, 'actual': actual})
                    if i and actual is not None and field in ('name', 'dose', 'unit', 'route', 'frequency', 'assertion', 'encounter_scope'):
                        unwarned = not set(i['issues']).intersection(warnings.get(field, set()))
                        critical += int(unwarned)
                        if unwarned:
                            report['hard_gate_items'].append(dict(source=role, page=page, region=passage['region'],
                                row_no=i['sources'][0].get('row_no'), unit_id=i['sources'][0].get('unit_id'), name=member['name'],
                                code='unflagged_critical_errors', field=field, expected=value, actual=actual,
                                reason='关键字段有错误非空值且没有相关字段警告'))
        for i in items:
            if i['item_id'] in used:
                continue
            report['failures'].append({'source': role, 'code': 'extra_drug_item', 'item_id': i['item_id'], 'page': i['sources'][0]['page_no']})
            total += sum(i.get(f) is not None for f in fields)
            # Validate all delivered fields, including extras, not just matches.
            for f in fields:
                if i.get(f) is not None:
                    refs = i.get('field_sources', {}).get(f, [])
                    locate_total += 1
                    located += int(bool(refs) and all(s.get('page_no') and s.get('unit_id') and all(s.get(k) == projection[k] for k in ('version_id', 'parse_run_id', 'generation_id')) for s in refs))
        report['by_source'][role] = dict(status='partial', drug_recall=ratio(matched, len(expected)),
            classification_precision=ratio(matched, len(items)), field_accuracy=ratio(correct, total),
            required_field_coverage=ratio(filled, required), field_source_location=ratio(located, locate_total),
            silent_dropping=silent, group_cross_contamination=sum(bool(i.get('group_id')) for i in items), unflagged_critical_errors=critical)
    # Billing tests labels and partition isolation. It has NO recall threshold.
    bills = [i for i in projection['items'] if i.get('source_role') == 'billing']
    matched_ids = set(); labelled = 0
    for b in gold.get('billing', []):
        i = next((i for i in bills if i['item_id'] not in matched_ids and normal(i.get('name')) == normal(b['name'])
                  and any(s.get('page_no') == b['page'] for s in i['sources'])), None)
        if i:
            matched_ids.add(i['item_id']); labelled += 1
        else:
            report['failures'].append({'source': 'billing', 'page': b['page'], 'code': 'billed_item_label_not_matched', 'name': b['name']})
    dose_errors = sum(any(i.get(f) is not None for f in ('dose', 'unit', 'administration_time')) for i in bills)
    billing_units = {u['unit_id'] for u in snapshot.get('units', []) for d in snapshot.get('documents', [])
                     if d['document_type'] == '费用清单' and u['unit_id'] in d['unit_ids']}
    leakage = sum(i.get('source_role') == 'order' and any(s.get('unit_id') in billing_units for s in i['sources']) for i in actual_all)
    bill_locations = sum(bool(i['sources']) and all(s.get('page_no') and s.get('unit_id') and all(s.get(k) == projection[k] for k in ('version_id', 'parse_run_id', 'generation_id')) for s in i['sources']) for i in bills)
    report['by_source']['billing'] = dict(status='partial', drug_recall=ratio(0, 0), recall_threshold=None,
        billed_item_label_accuracy=ratio(labelled, len(gold.get('billing', []))), classification_precision=ratio(labelled, len(bills)),
        field_accuracy=ratio(len(bills)-dose_errors, len(bills)), field_source_location=ratio(bill_locations, len(bills)),
        billing_to_order_leakage=leakage, unflagged_critical_errors=dose_errors, silent_dropping=0, group_cross_contamination=leakage)
    # Scope field checks include order execution time and semantic labels, in
    # addition to the independently tested schema-1 field-source/group scorer.
    physical = {(r['page_no'], r.get('physical_row')): r['row_no'] for r in snapshot['rows']}
    for r in gold['rows']:
        for m in r['members']:
            row_no = physical.get((r['page'], r.get('physical_row')), r['row_no'])
            i = next((i for i in projection['items'] if i.get('source_role') == 'order' and normal(i.get('name')) == normal(m['name'])
                      and any(s.get('page_no') == r['page'] and s.get('row_no') == row_no for s in i['sources'])), None)
            if i is None:
                row_items = [x for x in actual_all if x.get('source_role') == 'order' and
                    x['sources'][0].get('page_no') == r['page'] and x['sources'][0].get('row_no') == row_no]
                i = row_items[0] if len(row_items) == 1 else None
            metric = report['by_source']['order']
            for field in ('assertion', 'encounter_scope', 'recorded_execution_time'):
                if field not in m:
                    continue  # unannotated legacy field is not an explicit null
                value, actual = m.get(field), i.get(field) if i else None
                if value is None and actual is None:
                    continue
                metric['field_accuracy']['denominator'] += 1
                same = normal(value) == normal(actual) and (value is None) == (actual is None)
                metric['field_accuracy']['numerator'] += int(same)
                if not same:
                    report['failures'].append({'source': 'order', 'page': r['page'], 'row_no': row_no, 'code': 'field_wrong_or_missing', 'field': field, 'expected': value, 'actual': actual})
                    if i and actual is not None and not set(i['issues']).intersection({'conflicting_sources', 'source_structure_defect'}):
                        metric['unflagged_critical_errors'] += 1
            metric['field_accuracy'] = ratio(metric['field_accuracy']['numerator'], metric['field_accuracy']['denominator'])
    # Incomplete conservative groups are recall/field failures, not cross-group
    # inheritance. Measure actual row membership and inherited sources instead.
    group_scope = defaultdict(set)
    for r in gold['rows']:
        if r.get('group'):
            group_scope[r['group']].add((r['page'], physical.get((r['page'], r.get('physical_row')), r['row_no'])))
    actual_groups = defaultdict(set)
    for i in actual_all:
        if i.get('source_role') == 'order' and i.get('group_id'):
            actual_groups[i['group_id']].add(key(i['sources'][0]))
    contamination = 0
    for g, members in actual_groups.items():
        permitted = [scope for scope in group_scope.values() if members <= scope]
        contamination += int(not permitted)
        for i in actual_all:
            if i.get('group_id') != g:
                continue
            contamination += sum(not any(key(s) in scope for scope in permitted) for refs in i.get('field_sources', {}).values() for s in refs if s.get('inherited_from'))
    report['by_source']['order']['group_cross_contamination'] = contamination
    order_dangling = report['hard_gates']['silent_dropping'] - report['by_source']['order']['silent_dropping']
    all_source_gates = {f: sum(m.get(f, 0) for m in report['by_source'].values()) + (order_dangling if f == 'silent_dropping' else 0)
        for f in ('silent_dropping', 'group_cross_contamination', 'unflagged_critical_errors')}
    gating_roles = ('order', 'discharge_medication')
    report['all_source_hard_gates'] = all_source_gates
    report['hard_gates'] = dict(silent_dropping=all_source_gates['silent_dropping'],
        group_cross_contamination=all_source_gates['group_cross_contamination'],
        unflagged_critical_errors=sum(report['by_source'][r].get('unflagged_critical_errors', 0) for r in gating_roles))
    thresholds = {'drug_recall': .95, 'field_accuracy': .98, 'classification_precision': .98, 'field_source_location': 1.0}
    for role, m in report['by_source'].items():
        m['gates_acceptance'] = role in gating_roles
        m['reference_only'] = role in ('administration_record', 'narrative_mention')
        m['reference_note'] = '仅供参考，可能不全' if m['reference_only'] else None
        if m['status'] == 'N/A':
            continue
        checks = {f: m[f]['rate'] is not None and m[f]['rate'] >= t for f, t in thresholds.items() if not (role == 'billing' and f == 'drug_recall')}
        if role == 'discharge_medication' and not any(p['source_role'] == role and p['members'] for p in gold['passages']):
            checks = {'no_false_discharge_items': m['classification_precision']['denominator'] == 0}
        m['threshold_checks'] = checks
        m['numerical_target_met'] = all(checks.values()) and not any(m.get(f, 0) for f in report['hard_gates'])
    for item in report['hard_gate_items']:
        item['gates_acceptance'] = item['code'] == 'silent_dropping' or item['source'] in gating_roles
        item['reference_only'] = item['source'] in ('administration_record', 'narrative_mention')
    report['numerical_target_met'] = all(report['by_source'][r].get('numerical_target_met', False) for r in gating_roles) and not any(report['hard_gates'].values())
    report['acceptance'] = 'READY' if report['numerical_target_met'] and report['review_status'] == 'approved' else 'NOT READY'
    if not _catalog_gate:
        # A second, explicitly separate denominator. Original scores/failures
        # above are never replaced, and a gap never becomes a recall hit.
        gate_gold, excluded = catalog_gap_gate_gold(gold, projection, snapshot)
        adjusted = score_complete(gate_gold, projection, snapshot, _catalog_gate=True) if excluded else report
        gate_metrics = {r: copy.deepcopy(adjusted['by_source'][r]) for r in GATING_ROLES}
        for role, metric in gate_metrics.items():
            metric['catalog_gap'] = sum(x['source_role'] == role for x in excluded)
            if (metric['catalog_gap'] and metric['drug_recall']['denominator'] == 0 and
                    report['by_source'][role]['drug_recall']['denominator'] == metric['catalog_gap']):
                # A wholly listed gap scope has no evaluable drugs: null recall,
                # never 100%. Only absence of extra confirmed drugs is checked.
                metric['threshold_checks'] = {'catalog_only_scope_listed_no_extra_drugs':
                    metric['classification_precision']['denominator'] == 0}
                metric['numerical_target_met'] = all(metric['threshold_checks'].values())
        raw_pass = all(m.get('numerical_target_met', False) for m in gate_metrics.values())
        # The exception cannot excuse silent dropping, pollution, or unflagged
        # wrong values, including values on an excluded catalog-gap item.
        passed = raw_pass and not any(report['hard_gates'].values())
        report['catalog_gap'] = projection.get('catalog_gap', 0)
        for role, metric in report['by_source'].items():
            metric['catalog_gap'] = sum(i.get('source_role') == role and i.get('catalog_gap') is True
                for i in projection['unresolved_items'])
        report['acceptance_gate'] = dict(verdict='PASS' if passed else 'FAIL',
            note='目录缺口排除但逐项列出；不计召回命中；原始指标保留', by_source=gate_metrics,
            excluded_catalog_gap_count=len(excluded), excluded_catalog_gap_items=excluded,
            hard_gates=copy.deepcopy(report['hard_gates']))
        report['acceptance'] = 'READY' if passed and report['review_status'] == 'approved' else 'NOT READY'
    return report


def catalog_gap_gate_gold(gold, projection, snapshot):
    """Exclude only listed unresolved occurrences, with exact name/location proof.

    A generic unknown span, missing transcription or extra catalog-gap row is
    not evidence that a particular gold occurrence is a catalog-only miss.
    Gold is copied in memory; frozen files are never edited.
    """
    candidates = [i for i in projection['unresolved_items'] if i.get('catalog_gap') is True and
        i.get('classification') == 'undetermined' and i.get('classification_reason') == 'catalog_gap' and
        i.get('catalog_gap_note') == CATALOG_GAP_NOTE and i.get('name') and i.get('sources') and
        i['item_id'] in projection.get('coverage', {}).get('catalog_gap_item_ids', []) and
        any(x.get('code') == 'catalog_gap' and x.get('detail') == CATALOG_GAP_NOTE and
            i['item_id'] in x.get('item_ids', []) for x in projection.get('limitations', []))]
    filtered = copy.deepcopy(gold)
    physical = {(r['page_no'], r.get('physical_row')): r['row_no'] for r in snapshot['rows']}
    excluded, used = [], set()
    for passage in filtered['rows'] + filtered.get('passages', []):
        role = passage.get('source_role', 'order')
        if role not in GATING_ROLES:
            continue
        remaining = []
        for member in passage['members']:
            row = physical.get((passage['page'], passage.get('physical_row')), passage.get('row_no'))
            i = next((i for i in candidates if i['item_id'] not in used and i['source_role'] == role and
                normal(i['name']) == normal(member['name']) and any(s['page_no'] == passage['page'] and
                    (role != 'order' or s.get('row_no') == row) for s in i['sources'])), None)
            if i:
                used.add(i['item_id'])
                excluded.append(dict(item_id=i['item_id'], source_role=role, page=passage['page'], row_no=row,
                    name=i['name'], name_raw=i['name_raw'], note=CATALOG_GAP_NOTE, sources=copy.deepcopy(i['sources'])))
            else:
                remaining.append(member)
        passage['members'] = remaining
    return filtered, excluded


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--snapshot', type=Path)
    p.add_argument('--gold', type=Path)
    p.add_argument('--acceptance-root', type=Path, help='External root containing s1,s4,s5/tool-acceptance/')
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--projection-output', type=Path)
    args = p.parse_args()
    for path in (args.output, args.projection_output):
        if path and path.expanduser().resolve().is_relative_to(ROOT):
            raise ValueError('patient_data_must_be_outside_repo')
    if args.acceptance_root:
        if args.snapshot or args.gold or args.projection_output:
            p.error('batch accepts --acceptance-root and --output only')
        base = args.acceptance_root.expanduser().resolve()
        if base.is_relative_to(ROOT):
            raise ValueError('patient_data_must_be_outside_repo')
        reports = {}
        for sample in ('s1', 's4', 's5'):
            directory = base / sample / 'tool-acceptance'
            reports[sample] = score_paths(directory / 'snapshot.json', directory / 'gold.json', directory / 'projection.json')
            (directory / 'score.json').write_text(json.dumps(reports[sample], ensure_ascii=False, indent=2))
        reports['s5']['holdout_note'] = '样例 5 已被看过一次，非严格保留'
        combined = {'by_sample': reports, 'acceptance': 'READY' if all(r['acceptance'] == 'READY' for r in reports.values()) else 'NOT READY'}
        args.output.expanduser().write_text(json.dumps(combined, ensure_ascii=False, indent=2))
        print(json.dumps({s: {'by_source': r['by_source'], 'hard_gates': r['hard_gates'],
            'acceptance_gate': r['acceptance_gate'], 'acceptance': r['acceptance']} for s, r in reports.items()}, ensure_ascii=False, indent=2))
        return
    if not args.snapshot or not args.gold:
        p.error('--snapshot and --gold are required outside batch mode')
    report = score_paths(args.snapshot.expanduser(), args.gold.expanduser(), args.projection_output)
    args.output.expanduser().write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != 'failures'}, ensure_ascii=False, indent=2))


def score_paths(snapshot_path, gold_path, projection_output=None):
    for path in (snapshot_path, gold_path, projection_output):
        if path and path.expanduser().resolve().is_relative_to(ROOT):
            raise ValueError('patient_data_must_be_outside_repo')
    sys.path.insert(0, str(ROOT / 'backend'))
    from app.services.patient_record_medication_projection import catalog_from_text, project_medications
    from app.services.patient_record_medication_service import compute_medication_list
    resource = ROOT / 'backend/app/retrieval/linearrag/resources'
    manifest = json.loads(snapshot_path.with_suffix('.manifest.json').read_text())
    if hashlib.sha256(snapshot_path.read_bytes()).hexdigest() != manifest['snapshot_sha256']:
        raise ValueError('snapshot_manifest_hash_mismatch')
    snapshot = json.loads(snapshot_path.read_text())
    freeze = json.loads(gold_path.with_name('gold.freeze.json').read_text())
    if hashlib.sha256(gold_path.read_bytes()).hexdigest() != freeze['gold_sha256']:
        raise ValueError('gold_freeze_hash_mismatch')
    gold = json.loads(gold_path.read_text())
    catalog = catalog_from_text((resource / 'drug_names.txt').read_text(), (resource / 'drug_aliases.txt').read_text())
    projection = (compute_medication_list if gold.get('schema_version', 1) >= 2 else project_medications)(snapshot, catalog)
    report = score(gold, projection, snapshot)
    report['metadata'].update(snapshot_sha256=manifest['snapshot_sha256'], gold_sha256=freeze['gold_sha256'],
        vocabulary_code_sha256=hashlib.sha256((ROOT / 'backend/app/services/patient_record_medication_vocabulary.py').read_bytes()).hexdigest(),
        projection_code_sha256=hashlib.sha256((ROOT / 'backend/app/services/patient_record_medication_projection.py').read_bytes()).hexdigest(),
        service_code_sha256=hashlib.sha256((ROOT / 'backend/app/services/patient_record_medication_service.py').read_bytes()).hexdigest(),
        contract_code_sha256=hashlib.sha256((ROOT / 'backend/app/services/patient_record_medication_contract.py').read_bytes()).hexdigest(),
        scoring_code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    if projection_output:
        projection_output.expanduser().write_text(json.dumps(projection, ensure_ascii=False, indent=2))
    return report


if __name__ == '__main__':
    main()
