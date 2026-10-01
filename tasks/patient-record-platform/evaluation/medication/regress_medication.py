"""Old-version row-by-row diagnostic, deliberately not a gold/pass-fail test."""
import argparse
import hashlib
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'backend'))
from app.services.patient_record_medication_vocabulary import normalize_width

ROOT = Path(__file__).resolve().parents[4]


def compare_rows(baseline, projection):
    """Clinical values and provenance changes, ignoring version-derived IDs."""
    old = {tuple(d['row_key']): d for d in baseline['row_decisions']}
    new = {tuple(d['row_key']): d for d in projection['row_decisions']}
    def entries(result):
        return {i['item_id']: i for b in ('items', 'excluded_items', 'unresolved_items') for i in result[b]}
    oi, ni = entries(baseline), entries(projection)
    fields = ('name', 'name_raw', 'canonical_name', 'dose', 'unit', 'route', 'frequency', 'start_time', 'stop_time',
              'order_type', 'source_role', 'assertion', 'encounter_scope', 'administration_note', 'recorded_execution_time',
              'classification', 'classification_reason', 'issues', 'quality', 'name_for_matching', 'name_notes')
    rows, unexplained = [], 0
    for k in sorted(set(old) | set(new)):
        before = [oi[x] for x in old.get(k, {}).get('item_ids', [])]
        after = [ni[x] for x in new.get(k, {}).get('item_ids', [])]
        changes = []
        for n in range(max(len(before), len(after))):
            a = before[n] if n < len(before) else {}; b = after[n] if n < len(after) else {}
            for f in fields:
                if a.get(f) == b.get(f):
                    continue
                if f in ('route', 'frequency'):
                    reason = 'explicit_bracket_usage' if b.get('field_quality', {}).get(f) == 'explicit_inheritance' else 'route_vocabulary' if f == 'route' else 'relative_timing_vocabulary'
                elif f == 'name_for_matching' and normalize_width(a.get(f)) == b.get(f):
                    reason = 'glyph_width_normalization'
                elif f == 'classification_reason' and b.get(f) == 'catalog_gap':
                    reason = 'listed_catalog_gap_remains_undetermined'
                elif f in ('classification', 'classification_reason', 'canonical_name', 'name_for_matching', 'name_notes'):
                    reason = 'terminal_name_notes_or_local_dosage_form_grammar'
                elif f in ('issues', 'quality'):
                    reason = 'parsing_and_opaque_name_annotation_warnings'
                else:
                    reason = 'UNEXPLAINED'
                    unexplained += 1
                changes.append(dict(member_index=n, field=f, before=a.get(f), after=b.get(f), reason=reason))
        provenance = []
        for n, (a, b) in enumerate(zip(before, after)):
            for f in ('assertion', 'encounter_scope'):
                if a.get('field_sources', {}).get(f) != b.get('field_sources', {}).get(f):
                    provenance.append(dict(member_index=n, field=f, reason='encounter_order_sheet_default'))
        rows.append(dict(row_key=list(k), before=old.get(k, {}).get('classification'), after=new.get(k, {}).get('classification'),
            before_reason=old.get(k, {}).get('reason'), after_reason=new.get(k, {}).get('reason'), changes=changes,
            provenance_changes=provenance, before_members=before, after_members=after))
    return dict(rows=rows, classification_changes=sum(r['before'] != r['after'] for r in rows),
        decision_reason_changes=sum(r['before_reason'] != r['after_reason'] for r in rows), unexplained_changes=unexplained)


def diagnose(snapshot, projection):
    indexed = {i['item_id']: i for b in ('items', 'excluded_items', 'unresolved_items') for i in projection[b]}
    decisions = {tuple(d['row_key']): d for d in projection['row_decisions']}
    rows = []
    for row in snapshot['rows']:
        d = decisions[(row['document_id'], row['unit_id'], row['page_no'], row['row_no'])]
        entries = [indexed[x] for x in d['item_ids']]
        rows.append({'page': row['page_no'], 'row_no': row['row_no'], 'physical_row': row['physical_row'],
            'raw_text': row['name_raw'], 'thick_line': any(c in row['name_raw'] for c in '┓┛'),
            'preoperative_tail': '术前' in row['name_raw'], 'classification': d['classification'], 'reason': d['reason'],
            'members': [{k: i.get(k) for k in ('name', 'dose', 'unit', 'route', 'frequency', 'administration_note', 'group_id', 'group_member_index', 'field_sources', 'issues')} for i in entries]})
    thick_facts = [f for f in snapshot['facts'] if any(c in f['payload']['fields'].get('name', '') for c in '┓┛')]
    return {'version_id': snapshot['version_id'], 'generation_id': snapshot['generation_id'], 'parse_run_id': snapshot['parse_run_id'],
        'diagnostic_only': True, 'gold_standard': None, 'summary': {
            'nonempty_rows': len(rows), 'thick_line_rows': sum(r['thick_line'] for r in rows), 'thick_line_fact_records': len(thick_facts),
            'classification': dict(Counter(r['classification'] for r in rows)),
            'thick_classification': dict(Counter(r['classification'] for r in rows if r['thick_line'])),
            'groups': len({m['group_id'] for r in rows for m in r['members'] if m['group_id']}),
            'thick_issue_counts': dict(Counter(c for r in rows if r['thick_line'] for m in r['members'] for c in m['issues'])),
            'preoperative_tails': sum(r['preoperative_tail'] for r in rows),
            'preoperative_30min': sum('术前30min' in r['raw_text'] for r in rows),
            'unmatched_thick_fact_records': sum(not any(s.get('page_no') == r['page'] and s.get('row_no') == r['row_no'] for r in rows for s in f['sources']) for f in thick_facts)},
        'rows': rows}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--snapshot', type=Path, required=True)
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--baseline-projection', type=Path, help='External committed-prototype projection for row comparison')
    args = p.parse_args()
    output = args.output_dir.expanduser().resolve()
    if output.is_relative_to(ROOT):
        raise ValueError('patient_data_must_be_outside_repo')
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(ROOT / 'backend'))
    from app.services.patient_record_medication_projection import catalog_from_text, project_complete_medications
    resources = ROOT / 'backend/app/retrieval/linearrag/resources'
    snapshot_path = args.snapshot.expanduser()
    manifest = json.loads(snapshot_path.with_suffix('.manifest.json').read_text())
    if hashlib.sha256(snapshot_path.read_bytes()).hexdigest() != manifest['snapshot_sha256']:
        raise ValueError('snapshot_manifest_hash_mismatch')
    snapshot = json.loads(snapshot_path.read_text())
    projection = project_complete_medications(snapshot, catalog_from_text((resources / 'drug_names.txt').read_text(), (resources / 'drug_aliases.txt').read_text()))
    report = diagnose(snapshot, projection)
    if args.baseline_projection:
        baseline_path = args.baseline_projection.expanduser().resolve()
        if baseline_path.is_relative_to(ROOT):
            raise ValueError('patient_data_must_be_outside_repo')
        baseline = json.loads(baseline_path.read_text())
        if any(baseline.get(k) != projection.get(k) for k in ('version_id', 'parse_run_id', 'generation_id', 'file_sha256')):
            raise ValueError('baseline_scope_mismatch')
        report['baseline_comparison'] = dict(baseline_sha256=hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
            **compare_rows(baseline, projection))
    (output / 'projection.json').write_text(json.dumps(projection, ensure_ascii=False, indent=2))
    (output / 'regression.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    lines = ['# 旧版医嘱逐行诊断', '无原页金标准；本报告只展示处理结果，不作通过声明。', json.dumps(report['summary'], ensure_ascii=False), '']
    if 'baseline_comparison' in report:
        lines.append(json.dumps({k: v for k, v in report['baseline_comparison'].items() if k != 'rows'}, ensure_ascii=False))
    for r in report['rows']:
        lines.append(f"## p{r['page']} 原行{r['physical_row']} / row_no={r['row_no']}\n\n{r['raw_text']} → {r['classification']} / {r['reason']}\n\n{json.dumps(r['members'], ensure_ascii=False)}")
    for r in report.get('baseline_comparison', {}).get('rows', []):
        lines.append(f"### 前后对比 {r['row_key']}\n\n{json.dumps(r['changes'], ensure_ascii=False)}\n\n字段结构依据：{json.dumps(r['provenance_changes'], ensure_ascii=False)}")
    (output / 'regression.md').write_text('\n\n'.join(lines))
    print(json.dumps(report['summary'], ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
