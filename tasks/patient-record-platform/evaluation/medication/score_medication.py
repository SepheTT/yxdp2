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
FIELDS = ('name', 'dose', 'unit', 'route', 'frequency', 'start_time', 'stop_time',
          'order_type', 'source_role', 'administration_note')


def normal(value):
    return re.sub(r'\s+', '', str(value or '')).lower()


def ratio(n, d):
    return {'numerator': n, 'denominator': d, 'rate': n / d if d else None}


def key(source):
    return source.get('page_no', source.get('page')), source['row_no']


def score(gold, projection, snapshot=None):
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
    report = {'metadata': {k: projection.get(k) for k in ('version_id', 'generation_id', 'parse_run_id', 'file_sha256', 'projection_version', 'catalog_ref')}, 'by_source': {}, 'failures': [], 'hard_gates': {}, 'review_status': gold.get('review_status', 'unknown')}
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
                    field_item = next((x for x in candidates if x['item_id'] not in matched_ids), None)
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
                        if field_item and actual is not None and not any(c in field_item.get('issues', []) for c in ('conflicting_sources', 'group_scope_ambiguous', 'group_unclosed', 'unparsed_administration_suffix', 'dose_unit_noise', 'source_structure_defect')):
                            critical += 1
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
        row_class = sum(any(d['page_no'] == r['page'] and d['row_no'] == r['row_no'] and d['classification'] == r['classification'] for d in decisions) for r in rows)
        report['by_source'][role] = {'drug_recall': ratio(recall, sum(len(r['members']) for r in rows)), 'classification_precision': ratio(precision, len(items)), 'field_accuracy': ratio(correct, field_total), 'required_field_coverage': ratio(filled, required), 'field_source_location': ratio(located, location_total), 'row_classification': ratio(row_class, len(rows)), 'unresolved_rows': sum(d['classification'] == 'undetermined' for d in decisions), 'silent_dropping': dropped, 'group_cross_contamination': contamination, 'unflagged_critical_errors': critical}
    all_ids = {i['item_id'] for b in ('items', 'excluded_items', 'unresolved_items') for i in projection[b]}
    dangling = sum(any(x not in all_ids for x in d['item_ids']) for d in projection['row_decisions'])
    if snapshot:
        expected = {(r['document_id'], r['unit_id'], r['page_no'], r['row_no']) for r in snapshot['rows'] if r['name_raw'].strip() or any(str(c or '').strip() for c in r.get('cells', []))}
        seen = {tuple(d['row_key']) for d in projection['row_decisions']}
        dangling += len(expected - seen)
        # Every fact source must be retained, including outside acceptance pages.
        returned = {s.get('source_id') for b in ('items', 'excluded_items', 'unresolved_items') for i in projection[b] for s in i['sources'] if s.get('source_id')}
        dangling += sum(s.get('source_id') not in returned for f in snapshot['facts'] for s in f['sources'])
    report['hard_gates'] = {'silent_dropping': dangling + sum(m['silent_dropping'] for m in report['by_source'].values()), 'group_cross_contamination': sum(m['group_cross_contamination'] for m in report['by_source'].values()), 'unflagged_critical_errors': sum(m['unflagged_critical_errors'] for m in report['by_source'].values())}
    thresholds = {'drug_recall': .95, 'classification_precision': .98, 'field_accuracy': .98, 'required_field_coverage': .95, 'field_source_location': 1.0}
    report['numerical_target_met'] = all(m[f]['rate'] is not None and m[f]['rate'] >= t for m in report['by_source'].values() for f, t in thresholds.items()) and not any(report['hard_gates'].values())
    report['acceptance'] = 'READY' if report['numerical_target_met'] and report['review_status'] == 'approved' else 'NOT READY'
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--snapshot', type=Path, required=True)
    p.add_argument('--gold', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--projection-output', type=Path)
    args = p.parse_args()
    for path in (args.output, args.projection_output):
        if path and path.expanduser().resolve().is_relative_to(ROOT):
            raise ValueError('patient_data_must_be_outside_repo')
    sys.path.insert(0, str(ROOT / 'backend'))
    from app.services.patient_record_medication_projection import catalog_from_text, project_medications
    resource = ROOT / 'backend/app/retrieval/linearrag/resources'
    snapshot_path = args.snapshot.expanduser()
    manifest = json.loads(snapshot_path.with_suffix('.manifest.json').read_text())
    if hashlib.sha256(snapshot_path.read_bytes()).hexdigest() != manifest['snapshot_sha256']:
        raise ValueError('snapshot_manifest_hash_mismatch')
    snapshot = json.loads(snapshot_path.read_text())
    gold_path = args.gold.expanduser()
    freeze = json.loads(gold_path.with_name('gold.freeze.json').read_text())
    if hashlib.sha256(gold_path.read_bytes()).hexdigest() != freeze['gold_sha256']:
        raise ValueError('gold_freeze_hash_mismatch')
    projection = project_medications(snapshot, catalog_from_text((resource / 'drug_names.txt').read_text(), (resource / 'drug_aliases.txt').read_text()))
    report = score(json.loads(gold_path.read_text()), projection, snapshot)
    report['metadata'].update(snapshot_sha256=manifest['snapshot_sha256'], gold_sha256=freeze['gold_sha256'],
        projection_code_sha256=hashlib.sha256((ROOT / 'backend/app/services/patient_record_medication_projection.py').read_bytes()).hexdigest(),
        scoring_code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    args.output.expanduser().write_text(json.dumps(report, ensure_ascii=False, indent=2))
    if args.projection_output:
        args.projection_output.expanduser().write_text(json.dumps(projection, ensure_ascii=False, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != 'failures'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
