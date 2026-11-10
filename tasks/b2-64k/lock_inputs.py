"""Lock nine proposed measurement slots using verified snapshot metadata only."""
from collections import Counter
import json
from pathlib import Path

from readonly import configure, database


def main():
    configure()
    from app.services.patient_record_snapshots import load_snapshot, snapshot_directory
    records, versions = {}, {}
    with database() as conn:
        for code in ('MC01674', 'MC00761', 'MC03844', 'MC03463'):
            row = conn.execute('''SELECT * FROM encounter_versions WHERE
                source_metadata_json::jsonb->'source'->>'mc_code'=%s AND
                source_metadata_json::jsonb->>'directory_types_version'='mda-source-types/v3'
                ORDER BY created_at DESC LIMIT 1''', (code,)).fetchone()
            snapshot = load_snapshot(conn, row)
            directory = snapshot_directory(conn, row, snapshot)
            records[code] = dict(version_id=row['version_id'], file_sha256=row['file_sha256'],
                source_raw_sha256=row['source_metadata_json']['raw_sha256'],
                directory_complete=directory['document_structure']['status']=='complete',
                counts=dict(Counter(d['data_type'] for d in snapshot['payload'].data)))
        for prefix in ('91687798', 'b7cec65b'):
            row = conn.execute('''SELECT skill_id,skill_version_id,skill_config_json FROM skill_versions
                WHERE skill_version_id LIKE %s''', (prefix+'%',)).fetchone()
            config = json.loads(row.pop('skill_config_json'))
            versions[prefix] = dict(row, background_data_types=[s['data_types']
                for s in config['material_plan']['fact_preparation']['source_sets']])
    slots = []
    for kind, version, codes in (
            ('PPI', '91687798', ['MC01674', 'MC00761', 'MC03844']),
            ('LAB', 'b7cec65b', ['MC03463', 'MC01674', 'MC03844']),
            ('TREATMENT', None, ['MC01674', 'MC00761', 'MC03844'])):
        for code in codes:
            slots.append(dict(kind=kind, mc=code, skill_version_prefix=version,
                record_version_id=records[code]['version_id']))
    result = dict(default_transaction_read_only='on', records=records, skill_versions=versions,
        proposed_slots=slots, treatment_candidate='not_compiled_pending_R0_decision')
    Path(__file__).with_name('R0-input-lock.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print('Verified four snapshot identities; proposed nine slots; no patient text exported.')


if __name__ == '__main__':
    main()
