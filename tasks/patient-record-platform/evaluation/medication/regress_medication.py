"""Old-version row-by-row diagnostic, deliberately not a gold/pass-fail test."""
import argparse
import hashlib
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]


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
    args = p.parse_args()
    output = args.output_dir.expanduser().resolve()
    if output.is_relative_to(ROOT):
        raise ValueError('patient_data_must_be_outside_repo')
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(ROOT / 'backend'))
    from app.services.patient_record_medication_projection import catalog_from_text, project_medications
    resources = ROOT / 'backend/app/retrieval/linearrag/resources'
    snapshot_path = args.snapshot.expanduser()
    manifest = json.loads(snapshot_path.with_suffix('.manifest.json').read_text())
    if hashlib.sha256(snapshot_path.read_bytes()).hexdigest() != manifest['snapshot_sha256']:
        raise ValueError('snapshot_manifest_hash_mismatch')
    snapshot = json.loads(snapshot_path.read_text())
    projection = project_medications(snapshot, catalog_from_text((resources / 'drug_names.txt').read_text(), (resources / 'drug_aliases.txt').read_text()))
    report = diagnose(snapshot, projection)
    (output / 'projection.json').write_text(json.dumps(projection, ensure_ascii=False, indent=2))
    (output / 'regression.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    lines = ['# 旧版医嘱逐行诊断', '无原页金标准；本报告只展示处理结果，不作通过声明。', json.dumps(report['summary'], ensure_ascii=False), '']
    for r in report['rows']:
        lines.append(f"## p{r['page']} 原行{r['physical_row']} / row_no={r['row_no']}\n\n{r['raw_text']} → {r['classification']} / {r['reason']}\n\n{json.dumps(r['members'], ensure_ascii=False)}")
    (output / 'regression.md').write_text('\n\n'.join(lines))
    print(json.dumps(report['summary'], ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
