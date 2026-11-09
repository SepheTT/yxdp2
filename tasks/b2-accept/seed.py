#!/usr/bin/env python3
"""Read exact HIS source rows in a read-only transaction, then use real APIs."""
from __future__ import annotations

import collections
import json
import time
import uuid

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from common import PRIVATE, api, config, digest, login, save, source_conn

SAMPLES = ('MC01674', 'MC03463')


def extract():
    inventory = []
    with source_conn() as conn:
        conn.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
        assert conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on'
        for sample in SAMPLES:
            infos = conn.execute('SELECT to_jsonb(i) AS row FROM mda_medcase_info i WHERE mc_code=%s', (sample,)).fetchall()
            assert len(infos) == 1
            info = infos[0]['row']
            rows = [r['row'] for r in conn.execute('SELECT to_jsonb(d) AS row FROM mda_medcase_data d WHERE mcid=%s ORDER BY id', (info['id'],)).fetchall()]
            payload = {'info': info, 'data': rows}
            save(PRIVATE / (sample + '-source.json'), payload)
            types = dict(collections.Counter(row['data_type'] for row in rows))
            inventory.append({'sample': sample, 'source_id': info['id'], 'rows': len(rows), 'types': types, 'sha256': digest(payload)})
        conn.rollback()
    save(PRIVATE / 'seed-inventory.json', inventory)
    return inventory


def insert_sources(inventory):
    with psycopg.connect(config()['PG_DSN'], row_factory=dict_row) as dest:
        assert dest.execute('SELECT current_database() AS db').fetchone()['db'] == 'yxdp2_b2_accept'
        for item in inventory:
            payload = json.loads((PRIVATE / (item['sample'] + '-source.json')).read_text())
            for table, rows in [('mda_medcase_info', [payload['info']]), ('mda_medcase_data', payload['data'])]:
                columns = {r['column_name'] for r in dest.execute('SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s', ('public', table))}
                for row in rows:
                    row = {k: v for k, v in row.items() if k in columns and k != 'embedding'}
                    keys = list(row)
                    values = [Jsonb(v) if k == 'data_json' else v for k, v in row.items()]
                    dest.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({}) ON CONFLICT (id) DO NOTHING').format(sql.Identifier(table), sql.SQL(',').join(map(sql.Identifier, keys)), sql.SQL(',').join(sql.Placeholder() for _ in keys)), values)


def main():
    inventory = extract()
    insert_sources(inventory)
    accounts = json.loads((PRIVATE / 'accounts.json').read_text())
    admin = login('admin')
    existing = api('GET', '/users?q=b2_accept_member', token=admin)['items']
    if existing:
        member = existing[0]
    else:
        member = api('POST', '/users', token=admin, body={**accounts['member'], 'role': 'member', 'display_name': 'B2 隔离验收成员'})
    accounts['member']['user_id'] = member['user_id']
    accounts['admin']['user_id'] = 'admin'
    save(PRIVATE / 'accounts.json', accounts)
    token = login('member')
    assert api('GET', '/auth/me', token=token)['role'] == 'member'
    receipts = []
    for item in inventory:
        # Idempotency-Key is mandatory; no retry may create another version.
        imported = api('POST', '/patient-records/his-records/read', token=token, body={'source_record_id': item['source_id']}, idempotency_key='b2-e1-' + item['sample'])
        version_id = imported['version_id']
        for _ in range(120):
            operation = api('GET', '/patient-records/snapshot-imports/' + imported['operation_id'], token=token)
            if operation['status'] == 'succeeded':
                break
            assert operation['status'] != 'failed', 'Snapshot failed; inspect private DB'
            time.sleep(1)
        else:
            raise RuntimeError('Snapshot parse timeout')
        identity = api('GET', '/patient-records/versions/' + version_id + '/identity-candidates', token=token)
        version = imported['version']
        if not version.get('encounter_id'):
            values = []
            used = set()
            for candidate in identity['candidates']:
                field = candidate['field']
                if field in used:
                    continue
                used.add(field)
                values.append({k: candidate[k] for k in ('field', 'value', 'candidate_id')})
            assert any(v['field'] in ('medical_record_no', 'inpatient_no', 'outpatient_no', 'national_id', 'manual_no') for v in values)
            version = api('POST', '/patient-records/versions/' + version_id + '/identity-confirmation', token=token, body={'revision': identity['revision'], 'action': 'new', 'values': values})
        detail = api('GET', '/patient-records/versions/' + version_id, token=token)
        receipt = {'sample': item['sample'], 'source_id': item['source_id'], 'source_sha256': item['sha256'], 'source_rows': item['rows'], 'operation_id': imported['operation_id'], 'version_id': version_id, 'encounter_id': version['encounter_id'], 'member_user_id': member['user_id'], 'snapshot_status': operation['status'], 'identity_confirmed': True, 'member_read_ok': bool(detail)}
        receipts.append(receipt)
        save(PRIVATE / 'seed-receipts.json', receipts)
    print(json.dumps([{'sample': x['sample'], 'rows': x['source_rows'], 'snapshot': x['snapshot_status'], 'member_read_ok': x['member_read_ok']} for x in receipts], ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        import traceback
        save(PRIVATE / 'seed-error.json', {'exception_type': type(exc).__name__, 'frames': [{'file': f.filename, 'line': f.lineno, 'name': f.name} for f in traceback.extract_tb(exc.__traceback__)]})
        print('FAILED: ' + type(exc).__name__ + '; inspect private seed-error.json frame locations')
        raise SystemExit(1)
