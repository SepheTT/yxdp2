"""Export frozen medication facts/transcription; SELECT only, no app config import."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_OUTPUT = Path('~/.yxdp2/prp-phase3-gold/snapshots').expanduser()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def external_path(path):
    path = Path(path).expanduser().resolve()
    if path.is_relative_to(ROOT):
        raise ValueError('patient_data_must_be_outside_repo')
    return path


def decode(value):
    return json.loads(value) if isinstance(value, str) else value


def export_snapshot(conn, version_id):
    if conn.execute('SHOW default_transaction_read_only').fetchone()['default_transaction_read_only'] != 'on':
        raise ValueError('read_only_connection_required')
    # One repeatable-read snapshot: no pointer drift between these SELECTs.
    conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
    v = conn.execute('SELECT version_id,encounter_id,parse_run_id,file_sha256,current_fact_generation_id FROM encounter_versions WHERE version_id=%s', (version_id,)).fetchone()
    if not v:
        raise ValueError('version_missing')
    g = conn.execute('SELECT generation_id,version_id,parse_run_id,structure_id,status,ruleset,input_hash,snapshot_json FROM encounter_fact_generations WHERE generation_id=%s', (v['current_fact_generation_id'],)).fetchone()
    if not g or g['status'] != 'published' or (g['version_id'], g['parse_run_id']) != (v['version_id'], v['parse_run_id']):
        raise ValueError('published_frozen_generation_required')
    frozen = decode(g['snapshot_json'])
    facts = []
    for f in conn.execute("SELECT * FROM encounter_facts WHERE generation_id=%s AND dimension='medication_order' ORDER BY occurrence_id", (g['generation_id'],)):
        f = dict(f)
        f['payload'] = decode(f.pop('payload_json'))
        f['sources'] = []
        for s in conn.execute('SELECT * FROM encounter_fact_sources WHERE generation_id=%s AND occurrence_id=%s ORDER BY source_index', (g['generation_id'], f['occurrence_id'])):
            s = dict(s)
            f['sources'].append({**s, **decode(s.pop('payload_json'))})
        facts.append(f)
    rows, limitations = [], []
    for d in frozen['documents']:
        if '医嘱单' not in d['document_type']:
            continue
        for u in sorted((u for u in frozen['units'] if u['unit_id'] in d['unit_ids']), key=lambda u: (u['page_no'], u['order_index'], u['unit_id'])):
            if u['unit_type'] != 'table':
                continue
            native = (u.get('table_ref') or {}).get('raw_structure', {}).get('rows')
            # Same frozen native table used by the published fact generation.
            # OCR's alternate grid can omit bracket glyphs: retain it separately.
            grid = [[{'text': text or '', 'col_span': 1, 'row_span': 1} for text in r] for r in native] if native else u.get('table_rows', [])
            header_index = next((i for i, r in enumerate(grid) if any('医嘱内容' in cell.get('text', '') for cell in r)), None)
            if header_index is None:
                limitations.append({'code': 'unrecognised_order_table', 'page_no': u['page_no'], 'unit_id': u['unit_id']})
                # Every nonempty unrecognised row is retained, not guessed as a known template.
                start = 0
            else:
                start = header_index + 1
            for n, r in enumerate(grid[start:], start):
                cells = []
                malformed = False
                for cell in r:
                    cells.append(cell.get('text') or '')
                    span = cell.get('col_span', 1)
                    malformed |= span != 1 or cell.get('row_span', 1) != 1
                    cells.extend([''] * (span - 1))
                if not any(c.strip() for c in cells):
                    continue
                known = header_index is not None and len(cells) in (6, 7, 9, 10) and not malformed
                fields = {}
                columns = {}
                if known:
                    fields['start_time'] = ' '.join(cells[:2]).strip() or None
                    columns['start_time'] = [0, 1]
                    if '长期' in d['document_type']:
                        fields['stop_time'] = ' '.join(cells[5:7]).strip() or None
                        columns['stop_time'] = [5, 6]
                    else:
                        fields['recorded_execution_time'] = cells[4] or None
                        columns['recorded_execution_time'] = [4]
                rows.append(dict(document_id=d['document_id'], document_type=d['document_type'], page_no=u['page_no'], unit_id=u['unit_id'], table_id=u.get('content', {}).get('table_id', u['unit_id']), row_no=n, physical_row=n-start+1, order_index=u['order_index'], cells=cells, name_raw=cells[2] if known else ' | '.join(cells), fields=fields, field_columns=columns, source_role='order', order_type='long_term' if '长期' in d['document_type'] else 'temporary' if '临时' in d['document_type'] else 'unknown', structure_defect=bool(u.get('structure_defect') or not known), scan_origin=bool(u.get('table_scan_origin')), transcription_source='native' if native else 'selected_table_rows', alternate_table_rows=u.get('table_rows', []) if native else [], source_hash=hashlib.sha256(json.dumps(r, ensure_ascii=False, sort_keys=True).encode()).hexdigest()))
    return dict(schema_version=1, **v, generation_id=g['generation_id'], structure_id=g['structure_id'], ruleset=g['ruleset'], input_hash=g['input_hash'], snapshot_source='published_generation.snapshot_json', exported_at=datetime.now(timezone.utc).isoformat(), database='pharmacy_review', default_transaction_read_only='on', documents=frozen['documents'], failed_pages=frozen['failed_pages'], rows=rows, facts=facts, limitations=limitations)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--version', required=True)
    p.add_argument('--source-file', type=Path)
    p.add_argument('--output-dir', type=Path, default=DEFAULT_OUTPUT)
    args = p.parse_args()
    output = external_path(args.output_dir)
    # Unix socket/local postgres role, no .env or secret loading.
    with psycopg.connect(dbname='pharmacy_review', user='postgres', options='-c default_transaction_read_only=on', row_factory=dict_row) as conn:
        snapshot = export_snapshot(conn, args.version)
    if args.source_file and digest(args.source_file) != snapshot['file_sha256']:
        raise ValueError('source_file_hash_mismatch')
    output.mkdir(parents=True, exist_ok=True)
    path = output / f'patient_record_medication_{args.version}.json'
    payload = json.dumps(snapshot, ensure_ascii=False, indent=2)
    if path.exists() and decode(path.read_text()) != snapshot:
        raise ValueError('snapshot_exists_choose_new_output_directory')
    path.write_text(payload)
    path.with_suffix('.manifest.json').write_text(json.dumps({k: snapshot[k] for k in ('version_id', 'generation_id', 'parse_run_id', 'structure_id', 'file_sha256', 'input_hash', 'default_transaction_read_only')} | {'snapshot_sha256': digest(path)}, indent=2))
    print(json.dumps({'snapshot': str(path), 'rows': len(snapshot['rows']), 'facts': len(snapshot['facts']), 'sha256': digest(path)}))


if __name__ == '__main__':
    main()
