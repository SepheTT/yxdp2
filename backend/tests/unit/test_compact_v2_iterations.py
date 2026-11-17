"""Real isolated-PG migration: wire/seal preservation and crash boundaries."""
from tests.support import test_env  # noqa: F401
import importlib.util
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg import sql
from app.core.database import dumps_json, loads_json
from app.services import packet_storage as codec
from app.services.check_items_contract import digest
from app.services.common_result_exit_service import seal_submission
from tests.support.test_env import DEFAULT_TEST_PG_DSN

spec = importlib.util.spec_from_file_location('compact_v2_iterations',
    Path(__file__).resolve().parents[3] / 'scripts/ops/compact_v2_iterations.py')
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def fixture(name='用药', run_id='r1', index=0):
    frozen = {'z': 1, 'a': {'名称': name}}
    identity = {'run_id': run_id, 'version_id': 'v1', 'page_index': index}
    resource = dict(item_key=digest(identity), parent_coverage_hash='coverage',
        identity=identity, request={'messages': [{'content': name * 1200}], 'request_id': f'req{index}'},
        frozen=frozen, preparation={'scope': {}, 'text': name * 1500}, windows={'windows': [{'text': name * 1500}]})
    resource['packet_hash'] = digest(resource)
    row = dict(parent_run_id=run_id, iteration_node_id='check_packets', item_index=index,
        profile=migration.PROFILE, status='success', attempt=2, item_key=resource['item_key'])
    response = {'text': name * 1500}
    checkpoint = dict(output='', output_object=dict(schema_version='packet_response/v2', response=response,
        request=resource['request'], delivery_hash=digest(resource['windows'])))
    seal_submission(checkpoint, run_id=run_id, version={'skill_version_id': 'v1'},
        original_input=dict(migration.packet_seal_input(dict(row, attempt=1), resource), round_index=0,
            request_id=resource['request']['request_id']))
    history = [dict(attempt=1, packet_responses=[dict(round=0, response=response,
        checkpoint=dict(submission=checkpoint, delivery=resource['windows']))])]
    result_submission = dict(output='', output_object=dict(items=[], delivery_hash=digest(resource['windows']),
        requests={'r': resource['request']}))
    seal_submission(result_submission, run_id=run_id, version={'skill_version_id': 'v1'},
        original_input=migration.packet_seal_input(row, resource))
    row.update(frozen_input_json=dumps_json(resource), attempts_json=dumps_json(history),
        result_json=dumps_json(dict(submission=result_submission, delivery=resource['windows'])))
    # Deliberately reorder frozen keys in persisted options, as legacy JSONB writes do.
    parent = dict(run_id=run_id, status='success', skill_version_id='v1', packet_shared_json=None,
        options_json=dumps_json({'_packet_execution': {'a': frozen['a'], 'z': 1}}), process_cleared_at=None)
    return parent, row


class CodecTests(unittest.TestCase):
    def test_three_objects_wire_digests_and_historical_seals(self):
        for name in ('用药', '医保/收费', '检查检验'):
            with self.subTest(name=name):
                parent, row = fixture(name)
                _, shared = migration.shared_for(parent, loads_json(row['frozen_input_json'], {}))
                compact, proof = migration.compact_row(row, parent, shared)
                self.assertEqual(codec.hydrate_row(None, compact, shared), row)
                self.assertEqual(proof['seals'], 2)
                self.assertLess(proof['after_bytes'], proof['before_bytes'])

    def test_result_and_checkpoint_tamper_rejected(self):
        for field in ('result_json', 'attempts_json'):
            with self.subTest(field=field):
                parent, row = fixture()
                value = loads_json(row[field], None)
                signed = value['submission'] if field == 'result_json' else value[0]['packet_responses'][0]['checkpoint']['submission']
                signed['output_object']['delivery_hash'] = 'tampered'
                row[field] = dumps_json(value)
                _, shared = migration.shared_for(parent, loads_json(row['frozen_input_json'], {}))
                with self.assertRaisesRegex(migration.Rejected, 'seal_invalid'):
                    migration.compact_row(row, parent, shared)

    def test_options_frozen_drift_rejected(self):
        parent, row = fixture()
        parent['options_json'] = dumps_json({'_packet_execution': {'z': 2, 'a': {'名称': '用药'}}})
        with self.assertRaises(ValueError):
            migration.shared_for(parent, loads_json(row['frozen_input_json'], {}))

    def test_input_tamper_cannot_hide_behind_unchanged_packet_hash(self):
        parent, row = fixture()
        resource = loads_json(row['frozen_input_json'], {})
        resource['request']['messages'][0]['content'] = '篡改'
        row['frozen_input_json'] = dumps_json(resource)
        _, shared = migration.shared_for(parent, resource)
        with self.assertRaises(ValueError): migration.compact_row(row, parent, shared)

    def test_shared_tamper_and_noncanonical_bytes_rejected(self):
        parent, row = fixture()
        _, shared = migration.shared_for(parent, loads_json(row['frozen_input_json'], {}))
        damaged = deepcopy(shared); damaged['windows'] = {'tampered': True}
        with self.assertRaises(ValueError): migration.compact_row(row, parent, damaged)
        row['attempts_json'] += ' '
        with self.assertRaisesRegex(migration.Rejected, 'roundtrip_bytes_drift'):
            migration.compact_row(row, parent, shared)


class MigrationPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(DEFAULT_TEST_PG_DSN, autocommit=True, row_factory=dict_row)
        cls.schema = 'retmig_' + uuid4().hex[:12]
        cls.conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(cls.schema)))
        cls.conn.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(cls.schema)))
        cls.conn.execute('''CREATE TABLE general_runs (run_id text PRIMARY KEY, parent_run_id text,
            status text, skill_version_id text, packet_shared_json text, options_json text, process_cleared_at text)''')
        cls.conn.execute('''CREATE TABLE workflow_v2_iteration_items (parent_run_id text, iteration_node_id text,
            item_index int, profile text, status text, attempt int, item_key text, child_run_id text,
            frozen_input_json text, attempts_json text, result_json text,
            PRIMARY KEY(parent_run_id,iteration_node_id,item_index))''')

    @classmethod
    def tearDownClass(cls):
        cls.conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
        cls.conn.close()

    def setUp(self):
        self.conn.execute('TRUNCATE workflow_v2_iteration_items,general_runs')

    def insert(self, run_id='r1', index=0, name='用药'):
        parent, row = fixture(name, run_id, index)
        self.conn.execute('''INSERT INTO general_runs(run_id,status,skill_version_id,packet_shared_json,options_json)
            VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            tuple(parent[k] for k in ('run_id','status','skill_version_id','packet_shared_json','options_json')))
        keys = list(row)
        self.conn.execute('INSERT INTO workflow_v2_iteration_items(' + ','.join(keys) + ') VALUES(' + ','.join(['%s'] * len(keys)) + ')', tuple(row[k] for k in keys))
        return self.conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND item_index=%s', (run_id,index)).fetchone()

    def snapshot(self):
        return (self.conn.execute('SELECT * FROM general_runs ORDER BY run_id').fetchall(),
            self.conn.execute('SELECT * FROM workflow_v2_iteration_items ORDER BY parent_run_id,item_index').fetchall())

    def test_dry_run_changes_nothing(self):
        self.insert(); before = self.snapshot()
        result = migration.migrate(self.conn)
        self.assertEqual(result['rows'], 1, result)
        self.assertEqual(self.snapshot(), before)

    def test_database_roundtrip_reentrant_and_owner_options_unchanged(self):
        for name in ('用药', '医保/收费', '检查检验'):
            with self.subTest(name=name):
                rid = uuid4().hex
                row = self.insert(rid, name=name)
                old_options = self.conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s', (rid,)).fetchone()['options_json']
                result = migration.process_parent(self.conn, rid, apply=True)
                self.assertEqual(result['rows'], 1, result)
                saved = self.conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s', (rid,)).fetchone()
                self.assertEqual(codec.hydrate_row(self.conn, saved), row)
                self.assertEqual(self.conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s', (rid,)).fetchone()['options_json'], old_options)
                repeated = migration.process_parent(self.conn, rid, apply=True)
                self.assertEqual(repeated['rows'], 0, repeated)
                self.assertEqual(repeated['already_compact'], 1)

    def test_second_page_invalid_rolls_back_first_page_and_shared(self):
        self.insert(index=0); self.insert(index=1)
        row = self.conn.execute('SELECT result_json FROM workflow_v2_iteration_items WHERE item_index=1').fetchone()
        value = loads_json(row['result_json'], {})
        value['submission']['trace']['result_submission']['seal'] = 'tampered'
        self.conn.execute('UPDATE workflow_v2_iteration_items SET result_json=%s WHERE item_index=1', (dumps_json(value),))
        before = self.snapshot()
        result = migration.migrate(self.conn, apply=True)
        self.assertEqual(result['rows'], 0, result)
        self.assertEqual(result['skipped'], {'seal_invalid': 1})
        self.assertEqual(self.snapshot(), before)

    def test_interrupt_rolls_back_current_parent_and_resume_skips_completed(self):
        self.insert('r1'); self.insert('r2', index=0); self.insert('r2', index=1)
        migration.process_parent(self.conn, 'r1', apply=True)
        before = self.snapshot()
        def interrupt(): raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            migration.process_parent(self.conn, 'r2', apply=True, before_commit=interrupt)
        self.assertEqual(self.snapshot(), before)
        result = migration.migrate(self.conn, apply=True, batch_size=1)
        self.assertEqual(result['rows'], 2, result)
        self.assertEqual(result['already_compact'], 1)

    def test_other_profile_pending_or_active_family_skips_whole_parent(self):
        for mode in ('pending', 'running', 'related_run'):
            with self.subTest(mode=mode):
                self.setUp(); self.insert()
                if mode == 'related_run':
                    self.conn.execute("INSERT INTO general_runs(run_id,parent_run_id,status) VALUES('child','r1','queued')")
                else:
                    self.conn.execute('''INSERT INTO workflow_v2_iteration_items(parent_run_id,iteration_node_id,item_index,profile,status)
                        VALUES('r1','scope',0,'object_scope/v1',%s)''', (mode,))
                before = self.snapshot()
                result = migration.migrate(self.conn, apply=True)
                self.assertEqual(result['rows'], 0, result)
                self.assertEqual(self.snapshot(), before)

    def test_disk_reserve_and_deadline_rollback(self):
        self.insert()
        before = self.snapshot()
        for free in (0, 10):
            with patch.object(migration.shutil, 'disk_usage', return_value=type('Disk', (), {'free': free})()):
                result = migration.migrate(self.conn, apply=True, min_free_bytes=1)
            self.assertEqual(result['skipped'], {'disk_reserve': 1})
        result = migration.migrate(self.conn, apply=True, transaction_seconds=1e-9)
        self.assertEqual(result['skipped'], {'transaction_deadline': 1})
        self.assertEqual(self.snapshot(), before)

    def test_post_commit_receipt_failure_is_uncertain_and_stops_sweep(self):
        self.insert('r1'); self.insert('r2')
        def emit(value):
            if value['kind'] == 'parent_committed': raise OSError('receipt unavailable')
        with self.assertRaises(migration.CommitOutcomeUnknown):
            migration.migrate(self.conn, apply=True, emit=emit)
        owners = self.conn.execute('SELECT run_id,packet_shared_json FROM general_runs ORDER BY run_id').fetchall()
        self.assertIsNotNone(owners[0]['packet_shared_json'])
        self.assertIsNone(owners[1]['packet_shared_json'])

    def test_missing_or_changed_backup_preimage_rolls_back_parent(self):
        first = self.insert(index=0); self.insert(index=1)
        before = self.snapshot()
        result = migration.migrate(self.conn, apply=True, expected_rows={('r1','check_packets',0):migration.hashes(first)})
        self.assertEqual(result['skipped'], {'backup_preimage_mismatch': 1})
        self.assertEqual(self.snapshot(), before)
        result = migration.migrate(self.conn, apply=True, expected_rows={('r1','check_packets',0):{}})
        self.assertEqual(result['skipped'], {'backup_preimage_mismatch': 1})
        self.assertEqual(self.snapshot(), before)


if __name__ == '__main__': unittest.main()
