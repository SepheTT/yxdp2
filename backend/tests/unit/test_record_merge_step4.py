"""Draft-only migration, read-only transport, and pinned-batch PG regression."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
import uuid
from unittest.mock import patch, MagicMock

from scripts import record_merge_step4 as migration
from tests.unit import test_batch_check_s3s4_pg as fixture
from app.services import batch_check_service as batch, encounter_skill_run_launch as launch
from app.services import general_task_service as tasks, general_workflow_v2_service as v2


def assets():
    child = {'skill_id': 'child', 'skill_version_id': 'new', 'is_published': 1,
             'runtime_status': 'ready', 'runtime_mode': 'deep_agent', 'execution_protocol': 'tool_runtime_v1',
             'input_schema_json': json.dumps({'fields': [{'key': 'record', 'type': 'encounter', 'required': True}]}),
             'output_schema_json': json.dumps({'result_contract': {'schema_version': 'check_items/v1'}}),
             'skill_config_json': json.dumps({'record_reading_contract': 'bound_document_items_v1'})}
    from app.services.encounter_batch_workflow import fixed_batch_definition
    definition = fixed_batch_definition({**child, 'skill_version_id': 'old'})
    definition['frozen_dependencies'] = {'skills': {'check_record': {'skill_id': 'child',
        'skill_version_id': 'old', 'content_hash': 'old-hash', 'published_at_freeze': True}}}
    wrapper = {'skill_id': 'wrapper', 'skill_version_id': 'wrapper-old', 'is_published': 1,
        'runtime_mode': 'workflow', 'execution_protocol': 'tool_runtime_v1',
        'input_schema_json': json.dumps({'fields': [{'key': 'encounters', 'type': 'list<encounter>'}]}),
        'skill_config_json': json.dumps({'material_plan': {'limits': {'max_run_seconds': 300}}}),
        'agent_policy_json': json.dumps({'budget': 7}), 'output_schema_json': '{}',
        'authoring_meta_json': json.dumps({'encounter_trial_approval': {'old': True}}),
        'authoring_bundle_json': json.dumps({'other': {'preserve': True}, 'authoring_meta': {'approval': True}}),
        'compiled_dsl_json': json.dumps(definition), 'default_agent_auto_select_enabled': True}
    return wrapper, child


class DraftPreparation(unittest.TestCase):
    def prepare(self, w, c):
        return migration.prepare_draft(w, c, from_child='old', node_id='check_record', label='step4')

    def test_nested_pin_only_new_draft_no_input_mutation_or_approval_inheritance(self):
        w, c = assets(); before = deepcopy((w, c))
        prepared = self.prepare(w, c); payload = prepared['payload']
        self.assertEqual((w, c), before)
        definition = payload['workflow_definition']
        self.assertNotIn('frozen_dependencies', definition)
        new = definition['nodes'][1]['config']['body']['nodes'][0]['config']
        self.assertEqual(new['skill_version_id'], 'new')
        original = json.loads(w['compiled_dsl_json']); original.pop('frozen_dependencies')
        original['nodes'][1]['config']['body']['nodes'][0]['config']['skill_version_id'] = 'new'
        self.assertEqual(definition, original)
        self.assertEqual(payload['skill_config'], json.loads(w['skill_config_json']))
        self.assertEqual(payload['agent_policy'], {'budget': 7})
        self.assertEqual(payload['authoring_meta'], {})
        self.assertEqual(payload['authoring_bundle'], {'other': {'preserve': True}})
        self.assertNotIn('default_agent_auto_select_enabled', payload)
        self.assertNotIn('last_dryrun_run_id', payload)
        self.assertEqual(prepared['endpoint'], '/api/v1/skills/wrapper/versions')

    def test_mismatched_old_pin_or_manifest_refused(self):
        for kind in ('node', 'manifest'):
            w, c = assets(); d = json.loads(w['compiled_dsl_json'])
            if kind == 'node': d['nodes'][1]['config']['body']['nodes'][0]['config']['skill_version_id'] = 'drift'
            else: d['frozen_dependencies']['skills']['check_record']['skill_version_id'] = 'drift'
            w['compiled_dsl_json'] = json.dumps(d)
            with self.assertRaisesRegex(ValueError, 'old_child_'): self.prepare(w, c)

    def test_missing_or_duplicate_node_refused(self):
        for duplicate in (False, True):
            w, c = assets(); d = json.loads(w['compiled_dsl_json']); nodes = d['nodes'][1]['config']['body']['nodes']
            if duplicate: nodes.append(deepcopy(nodes[0]))
            else: nodes.clear()
            w['compiled_dsl_json'] = json.dumps(d)
            with self.assertRaisesRegex(ValueError, 'exact_unique'): self.prepare(w, c)

    def test_unpublished_target_and_wrapper_refused(self):
        for target in ('wrapper', 'child'):
            w, c = assets(); (w if target == 'wrapper' else c)['is_published'] = 0
            with self.assertRaisesRegex(ValueError, 'published_'): self.prepare(w, c)

    def test_wrong_skill_old_contract_or_changed_inputs_refused(self):
        for change in ('skill_id', 'contract', 'inputs'):
            w, c = assets()
            if change == 'skill_id': c['skill_id'] = 'other'
            elif change == 'contract': c['skill_config_json'] = '{}'
            else: c['input_schema_json'] = json.dumps({'fields': [{'key': 'new_record', 'type': 'encounter'}]})
            with self.assertRaises(ValueError): self.prepare(w, c)

    def test_other_child_pin_and_all_mappings_preserved(self):
        w, c = assets(); d = json.loads(w['compiled_dsl_json'])
        d['nodes'].append({'type': 'skill', 'id': 'other', 'config': {'skill_id': 'other', 'skill_version_id': 'other-old'}})
        w['compiled_dsl_json'] = json.dumps(d)
        self.assertEqual(self.prepare(w, c)['payload']['workflow_definition']['nodes'][-1], d['nodes'][-1])

    def test_frozen_all_old_ids_required_new_runs_allowed(self):
        before = {'run': {'skill_version_id': 'old', 'freeze_hash': 'same'}}
        self.assertEqual(migration.verify_frozen(before, {**before, 'new': {}})['changed_runs'], 0)
        for after in ({}, {'run': {'skill_version_id': 'new', 'freeze_hash': 'same'}},
                      {'run': {'skill_version_id': 'old', 'freeze_hash': 'changed'}}):
            with self.assertRaisesRegex(ValueError, 'frozen_run_changed'): migration.verify_frozen(before, after)

    def test_readonly_from_connection_start_and_first_statement(self):
        conn = MagicMock(); conn.__enter__.return_value = conn
        conn.execute.return_value.fetchone.return_value = {'default_transaction_read_only': 'on'}
        with patch.object(migration.psycopg, 'connect', return_value=conn) as connect:
            with migration.readonly('postgresql://postgres@127.0.0.1/example_test'): pass
        self.assertEqual(connect.call_args.kwargs['options'], '-c default_transaction_read_only=on')
        self.assertEqual(conn.execute.call_args_list[0].args, ('SET default_transaction_read_only=on',))
        self.assertIn('READ ONLY', conn.execute.call_args_list[2].args[0])
        conn.rollback.assert_called_once()

    def test_non_loopback_refused_before_connection(self):
        with patch.object(migration.psycopg, 'connect') as connect:
            with self.assertRaisesRegex(ValueError, 'loopback'): 
                with migration.readonly('postgresql://postgres@example.org/db'): pass
        connect.assert_not_called()


class PublishedPointerPG(unittest.TestCase):
    # Reuse fixture setup without inheriting/re-running its test methods.
    setUpClass = classmethod(fixture.BatchLedgerPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.BatchLedgerPG.tearDownClass.__func__)
    connection = fixture.BatchLedgerPG.connection
    client = fixture.BatchLedgerPG.client
    upload = fixture.BatchLedgerPG.upload
    encounter = fixture.BatchLedgerPG.encounter
    readable = fixture.BatchLedgerPG.readable
    raw = fixture.BatchLedgerPG.raw
    setUp = fixture.BatchLedgerPG.setUp
    freeze = fixture.BatchLedgerPG.freeze
    rows = fixture.BatchLedgerPG.rows
    saved_report = fixture.BatchLedgerPG.saved_report

    def test_new_published_pointers_resume_old_batch_and_retry_old_child(self):
        from app.services import general_workflow_v2_runtime as runtime
        self.freeze(count=2)
        old_items = self.rows()
        with self.connection() as conn:
            before = migration.frozen_runs(conn, self.sid)
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (old_items[0]['child_run_id'],))
            conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id IN (%s,%s)', (self.svid, self.wrapper_id))
            # New published pointers coexist with immutable historical versions.
            for original in (self.svid, self.wrapper_id):
                conn.execute('''INSERT INTO skill_versions(skill_version_id,skill_id,version_label,is_published,
                    runtime_mode,execution_protocol,runtime_status,input_schema_json,created_at)
                    SELECT %s,skill_id,'new-published',1,runtime_mode,execution_protocol,runtime_status,
                    input_schema_json,'later' FROM skill_versions WHERE skill_version_id=%s''', (str(uuid.uuid4()), original))
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.parent,))
            conn.commit()
            # Resume creates retry children from old host freeze, not new defaults.
            batch.continue_batch(conn, self.parent, user_id=self.owner)
            self.assertEqual(migration.verify_frozen(before, migration.frozen_runs(conn, self.sid))['changed_runs'], 0)
        fn, run_id, payload, version = self.submit.submit.call_args.args
        self.assertEqual(version['skill_version_id'], self.wrapper_id)
        with patch.object(tasks, 'get_conn', self.connection), patch.object(runtime, 'get_conn', self.connection), \
                patch.object(v2, 'require_workflow_v2_enabled'), \
                patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as model:
            fn(run_id, payload, version)
        self.assertEqual(model.call_count, 2)
        self.assertEqual({call.args[1]['skill_version_id'] for call in model.call_args_list}, {self.svid})
        with self.connection() as conn:
            current = migration.frozen_runs(conn, self.sid)
            for rid in before:
                self.assertEqual(current[rid]['skill_version_id'], before[rid]['skill_version_id'])
                self.assertEqual(current[rid]['parent_run_id'], before[rid]['parent_run_id'])
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (self.parent,)).fetchone()['status'], 'success')
