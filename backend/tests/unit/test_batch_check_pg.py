"""S1/S2 only: synthetic records in a random schema of the guarded *_test DB."""
from tests.support import test_env  # noqa: F401
import json
import tempfile
import uuid
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi import HTTPException
from psycopg import Rollback
from tests.unit.test_patient_record_material_blocks import plan, declaration
from app.services import general_task_service as tasks, patient_record_run_context as contexts
from app.services import encounter_skill_run_launch as launch
from app.services import general_workflow_v2_service as v2, general_workflow_v2_executors as executors
from app.services.encounter_batch_workflow import compile_fixed_batch, fixed_batch_definition
from app.services.patient_record_publish_service import version_fingerprint
from tests.unit import test_skill_run_encounter_contract as fixture
from tests.unit import test_skill_run_patient_record_result as saving


class BatchLaunchPG(unittest.TestCase):
    setUpClass = classmethod(fixture.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(fixture.EncounterInputPGContracts.tearDownClass.__func__)
    connection = fixture.EncounterInputPGContracts.connection
    client = fixture.EncounterInputPGContracts.client
    upload = fixture.EncounterInputPGContracts.upload
    encounter = fixture.EncounterInputPGContracts.encounter
    readable = fixture.EncounterInputPGContracts.readable
    raw = fixture.EncounterInputPGContracts.raw
    launch = fixture.EncounterInputPGContracts.launch
    draft = saving.PatientReportSavingPG.draft
    safe = saving.PatientReportSavingPG.safe

    def setUp(self):
        fixture.EncounterInputPGContracts.setUp(self)
        self.parent = str(uuid.uuid4())
        with self.connection() as conn:
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,user_id,input_text,status,created_at)
                VALUES(%s,%s,%s,'','running',%s)""", (self.parent, self.sid, self.owner, datetime.now(timezone.utc).isoformat()))
        # Material plan is frozen without doing material preparation at launch.
        self.version['skill_config_json'] = json.dumps({'material_plan': plan([declaration('record.original_pages', {'pages': [1]})])})
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET skill_config_json=%s WHERE skill_version_id=%s',
                         (self.version['skill_config_json'], self.svid))
        self.fingerprint = version_fingerprint(self.version)

    def create(self, conn, raw=None, user=None):
        return launch.create_child(conn, skill_id=self.sid, version_id=self.svid,
            inputs=self.raw() if raw is None else raw, user_id=user or self.owner,
            parent_run_id=self.parent, content_hash=self.fingerprint)['run_id']

    def test_single_and_two_children_share_inputs_and_material_freeze_with_independent_bindings(self):
        with self.connection() as conn:
            single = self.launch(conn, False)
            children = [self.create(conn), self.create(conn)]
        rows, bindings = [], []
        with self.connection() as other_connection:
            for rid in [single, *children]:
                row = other_connection.execute('SELECT * FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
                binding = other_connection.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s', (rid,)).fetchone()
                rows.append(row); bindings.append(json.loads(binding['context_json']))
                self.assertEqual(json.loads(row['inputs_json'])['general_input'], self.raw())
                self.assertEqual(json.loads(row['skill_version_snapshot_json'])['_material_plan_snapshot']['plan'],
                    json.loads(self.version['skill_config_json'])['material_plan'])
            self.assertEqual(len({b['general_run_id'] for b in bindings}), 3)
            self.assertEqual(rows[0]['input_text'], rows[1]['input_text'])
            self.assertEqual(rows[1]['parent_run_id'], self.parent)
            self.assertEqual(rows[2]['status'], 'queued')
            self.assertEqual([{k: v for k, v in b.items() if k != 'general_run_id'} for b in bindings],
                             [{k: v for k, v in bindings[0].items() if k != 'general_run_id'}] * 3)
        self.assertEqual(self.submit.submit.call_count, 1, 'only the single run is dispatched')

    def test_binding_failure_rolls_back_child_even_if_caller_commits(self):
        with self.connection() as conn:
            before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
            bound_before = conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n']
            real = contexts.bind_run
            def failing(*args, **kwargs):
                real(*args, **kwargs)
                raise RuntimeError('binding failed')
            with patch.object(contexts, 'bind_run', side_effect=failing):
                with self.assertRaises(RuntimeError): self.create(conn)
            conn.commit()
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], before)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n'], bound_before)

    def test_unauthorized_item_never_launches_runtime(self):
        with self.connection() as conn, patch.object(tasks, '_execute_deep_agent') as runtime:
            bound_before = conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n']
            with self.assertRaises(HTTPException): self.create(conn, user=self.other)
            conn.commit()
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_run_bindings').fetchone()['n'], bound_before)
            runtime.assert_not_called()
        self.submit.submit.assert_not_called()

    def test_forged_admin_flag_at_v2_step_does_not_authorize_record(self):
        from unittest.mock import MagicMock
        node = fixed_batch_definition(self.version)['nodes'][1]['config']['body']['nodes'][0]
        ctx = MagicMock(user_id=self.other, is_admin=True, parent_run_id=self.parent,
            conn_factory=self.connection, safe_mode=False,
            manifest={'skills': {'check_record': {'skill_id': self.sid,
                'skill_version_id': self.svid, 'content_hash': self.fingerprint}}})
        resolver = MagicMock()
        resolver.resolve.side_effect = [executors.RuntimeValue(self.raw()['record']),
                                        executors.RuntimeValue(self.raw()['focus'])]
        with patch.object(tasks, '_execute_deep_agent') as runtime:
            with self.assertRaises(executors.NodeFailure): executors.exec_skill(ctx, node, resolver)
            runtime.assert_not_called()

    def test_execute_uses_saved_input_and_never_resets_a_terminal_child(self):
        with self.connection() as conn:
            rid = self.create(conn)
            before = conn.execute('SELECT inputs_json,skill_version_snapshot_json FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
            report = {'analysis_completion': 'not_completed', 'issues': []}
            result = {'status': 'success', 'output': 'saved partial report', 'output_object': report,
                      'patient_record_report_active': True, 'artifacts': [], 'trace': {'steps': []}}
            with patch.object(tasks, '_execute_deep_agent', return_value=result) as runtime:
                actual = launch.execute_child(conn, rid)
                self.assertEqual(actual['status'], 'success')
                self.assertEqual(runtime.call_args.args[0], rid)
                self.assertEqual(runtime.call_args.args[2], json.loads(before['inputs_json'])['input_text'])
                self.assertEqual(runtime.call_args.kwargs['run_user_id'], self.owner)
                with self.assertRaisesRegex(ValueError, 'not_queued'): launch.execute_child(conn, rid)
                self.assertEqual(runtime.call_count, 1)
            after = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
            self.assertEqual(after['inputs_json'], before['inputs_json'])
            self.assertEqual(after['skill_version_snapshot_json'], before['skill_version_snapshot_json'])
            saved = json.loads(after['output_object_json'])
            self.assertEqual(saved, actual['output_object'])
            self.assertEqual(saved['evidence_floor']['schema_version'], 'evidence_floor/v1')
            self.assertEqual(saved['evidence_floor']['findings'], [])
            self.assertEqual({k: v for k, v in saved.items() if k != 'evidence_floor'}, report)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (rid,)).fetchone()['status'], 'success')

    def test_new_publish_clears_old_flag_but_queued_child_keeps_exact_version(self):
        with self.connection() as conn:
            rid = self.create(conn)
            conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.svid,))
            conn.commit()
            # This models publish_skill_version clearing the previous active
            # flag. A new child cannot start from an unpublished selection.
            with self.assertRaises(ValueError): self.create(conn)
            with patch.object(tasks, '_execute_deep_agent', return_value={
                    'status': 'success', 'output': 'old pinned result', 'artifacts': []}) as runtime:
                launch.execute_child(conn, rid)
                self.assertEqual(runtime.call_args.args[1]['skill_version_id'], self.svid)
            self.assertEqual(conn.execute('SELECT skill_version_id FROM general_runs WHERE run_id=%s', (rid,)).fetchone()['skill_version_id'], self.svid)

    def test_live_revocation_and_frozen_content_changes_fail_before_runtime(self):
        for mutation in ('actor', 'role', 'permission', 'void', 'parse', 'skill', 'plan', 'bundle'):
            with self.subTest(mutation=mutation), self.connection() as conn:
                rid = self.create(conn)
                with conn.transaction() as tx:
                    if mutation == 'actor': conn.execute('UPDATE users SET is_active=false WHERE user_id=%s', (self.owner,))
                    elif mutation == 'role': conn.execute("UPDATE users SET access_profile='chat_first' WHERE user_id=%s", (self.owner,))
                    elif mutation == 'permission': conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, self.eid))
                    elif mutation == 'void': conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s", (self.vid,))
                    elif mutation == 'parse': conn.execute('UPDATE encounter_versions SET revision=revision+1 WHERE version_id=%s', (self.vid,))
                    elif mutation == 'skill': conn.execute("UPDATE skill_versions SET logic_notes='changed' WHERE skill_version_id=%s", (self.svid,))
                    elif mutation == 'plan': conn.execute("UPDATE skill_versions SET skill_config_json='{}' WHERE skill_version_id=%s", (self.svid,))
                    else: conn.execute("UPDATE skill_versions SET bundle_root_path='/tmp/planc-missing-bundle' WHERE skill_version_id=%s", (self.svid,))
                    with patch.object(tasks, '_execute_deep_agent') as runtime:
                        with self.assertRaises((ValueError, HTTPException)): launch.execute_child(conn, rid)
                        runtime.assert_not_called()
                    raise Rollback(tx)

    def test_changed_bundle_bytes_and_material_plan_between_check_and_insert_are_rejected(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory(prefix='planc-test-bundle-') as root, self.connection() as conn:
            asset = Path(root) / 'SKILL.md'
            asset.write_text('original')
            self.version['bundle_root_path'] = root
            conn.execute('UPDATE skill_versions SET bundle_root_path=%s WHERE skill_version_id=%s', (root, self.svid))
            conn.commit()
            self.fingerprint = version_fingerprint(self.version)
            rid = self.create(conn)
            asset.write_text('changed')
            with patch.object(tasks, '_execute_deep_agent') as runtime:
                with self.assertRaisesRegex(ValueError, 'version_drift'): launch.execute_child(conn, rid)
                runtime.assert_not_called()
            asset.write_text('original')
            from app.services.patient_record_skill_input import parse_input as original_parse
            def change_after_parse(*args, **kwargs):
                parsed = original_parse(*args, **kwargs)
                conn.execute("UPDATE skill_versions SET skill_config_json='{}' WHERE skill_version_id=%s", (self.svid,))
                return parsed
            before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
            with conn.transaction() as tx:
                with patch('app.services.patient_record_skill_input.parse_input', side_effect=change_after_parse):
                    with self.assertRaisesRegex(ValueError, 'version_drift'): self.create(conn)
                raise Rollback(tx)
            def unpublish_after_parse(*args, **kwargs):
                parsed = original_parse(*args, **kwargs)
                conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.svid,))
                return parsed
            with patch('app.services.patient_record_skill_input.parse_input', side_effect=unpublish_after_parse):
                with self.assertRaisesRegex(ValueError, 'workflow_skill_version_drift'): self.create(conn)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], before)

    def test_compiler_pins_old_published_version_and_rejects_wrong_or_ineligible_child(self):
        with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'):
            status, issues, definition = compile_fixed_batch(conn, parent_skill=self.skill,
                child_skill_id=self.sid, child_version_id=self.svid, user_id=self.owner)
            self.assertEqual((status, issues), ('pass', []))
            frozen = definition['frozen_dependencies']['skills']['check_record']
            self.assertEqual(frozen['content_hash'], self.fingerprint)
            newer = str(uuid.uuid4())
            conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,runtime_mode,
                runtime_adapter,execution_protocol,runtime_status,is_published,input_schema_json,created_at)
                VALUES(%s,%s,'v2','deep_agent','deep_agent','tool_runtime_v1','ready',1,%s,'z-newer')""",
                (newer, self.sid, self.version['input_schema_json']))
            resolved = v2.DbDependencyResolver(conn, user_id=self.owner, is_admin=False).resolve_skill(
                node_id='check_record', skill_id=self.sid, skill_version_id=self.svid)
            self.assertEqual(resolved['skill_version_id'], self.svid)
            v2._assert_frozen_manifest_still_runnable(conn, definition=definition,
                manifest=definition['frozen_dependencies'], user_id=self.owner, is_admin=False)
            with conn.transaction() as tx:
                conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s', (self.svid,))
                v2._assert_frozen_manifest_still_runnable(conn, definition=definition,
                    manifest=definition['frozen_dependencies'], user_id=self.owner, is_admin=False)
                raise Rollback(tx)
            with self.assertRaises(ValueError):
                launch.eligible_child(conn, skill_id=self.sid, version_id='wrong', user_id=self.owner)
            for field, value in (('is_published', 0), ('runtime_mode', 'workflow'), ('runtime_status', 'pending')):
                conn.execute(f'UPDATE skill_versions SET {field}=%s WHERE skill_version_id=%s', (value, self.svid))
                with self.assertRaises(ValueError):
                    launch.eligible_child(conn, skill_id=self.sid, version_id=self.svid, user_id=self.owner)
                conn.execute(f'UPDATE skill_versions SET {field}=%s WHERE skill_version_id=%s', (self.version[field], self.svid))

    def test_v2_executes_typed_input_through_shared_launch_and_saves_child_report(self):
        from app.services.general_workflow_v2_runtime import execute_general_workflow_v2
        observed = []
        def runtime(run_id, version, text, *args, **kwargs):
            context, _, _ = contexts.start_run_context(kwargs['conn'], run_id)
            inputs = kwargs['conn'].execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            observed.append((text, json.loads(inputs['inputs_json'])['general_input'], context['version_id']))
            _, registry, report = self.draft(kwargs['conn'], run_id)
            result = self.safe(kwargs['conn'], run_id, report, registry)
            kwargs['conn'].commit()
            return result
        with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'):
            _, _, definition = compile_fixed_batch(conn, parent_skill=self.skill, child_skill_id=self.sid,
                child_version_id=self.svid, user_id=self.owner)
            conn.commit()
            with patch.object(tasks, '_execute_deep_agent', side_effect=runtime), patch.object(tasks, 'get_conn', self.connection):
                single = self.launch(conn, False)
                single_text = conn.execute('SELECT input_text FROM general_runs WHERE run_id=%s', (single,)).fetchone()['input_text']
                tasks._run_task(single, {'input_text': single_text}, self.version)
                result = execute_general_workflow_v2(conn, parent_skill_id=self.sid, parent_run_id=self.parent,
                    workflow_definition=definition, input_text='', workflow_inputs={'encounters': [self.raw()['record']],
                    'focus': self.raw()['focus']}, user_id=self.owner, is_admin=False, safe_mode=False,
                    runtime_file_ids=[], version_is_published=True, run_purpose='production_review',
                    conn_factory=self.connection)
            self.assertEqual(result['status'], 'success')
            index = result['output_object']['reports'][0]
            self.assertEqual(index['status'], 'success')
            self.assertEqual(set(index), {'child_run_id', 'status'})
            self.assertNotIn('knowledge_grounding', result)
        with self.connection() as conn:
            child_run = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (index['child_run_id'],)).fetchone()
            self.assertEqual(child_run['parent_run_id'], self.parent)
            self.assertEqual(child_run['status'], 'success')
            report = json.loads(child_run['output_object_json'])
            self.assertEqual(report['encounter_ref'], self.raw()['record'])
            self.assertTrue(report['facts'])
        self.assertEqual(observed[0], observed[1])

    def test_child_a_receipt_cannot_be_used_by_child_b(self):
        from app.services import patient_record_result_contract as gate
        with self.connection() as conn:
            a, b = self.create(conn), self.create(conn)
            _, registry, draft = self.draft(conn, a)
            result = gate.validate_report(conn, b, json.dumps(draft), registry)
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['audit']['record_evidence_status'], 'blocked')

    def test_fixed_wrapper_uses_existing_studio_proof_publish_gate(self):
        from app.services.general_workflow_v2_runtime import execute_general_workflow_v2
        wrapper_id, wrapper_version = str(uuid.uuid4()), str(uuid.uuid4())
        with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'):
            conn.execute("""INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,
                applicable_review_type,execution_profile,skill_scope,status,owner_user_id,visibility_scope,created_at,updated_at)
                VALUES(%s,'wrapper',%s,'general','general','general_flexible','general','draft',%s,'system','fixture','fixture')""",
                (wrapper_id, wrapper_id, self.owner))
            parent_skill = conn.execute('SELECT * FROM skills WHERE skill_id=%s', (wrapper_id,)).fetchone()
            status, issues, definition = compile_fixed_batch(conn, parent_skill=parent_skill,
                child_skill_id=self.sid, child_version_id=self.svid, user_id=self.owner)
            self.assertEqual((status, issues), ('pass', []))
            schema = v2.project_workflow_v2_io_schema(definition)
            conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,
                runtime_mode,is_published,compiled_dsl_json,input_schema_json,output_schema_json,created_at)
                VALUES(%s,%s,'v1','workflow',0,%s,%s,%s,'fixture')""",
                (wrapper_version, wrapper_id, json.dumps(definition), json.dumps(schema['input_schema']), json.dumps(schema['output_schema'])))
            conn.execute("""UPDATE general_runs SET skill_id=%s,skill_version_id=%s,run_purpose='studio_eval',
                skill_version_snapshot_json='{}' WHERE run_id=%s""", (wrapper_id, wrapper_version, self.parent))
            conn.commit()
            with self.assertRaises(ValueError):
                v2.assert_workflow_v2_publish_proof(conn, skill_id=wrapper_id, version_id=wrapper_version,
                    workflow_definition=definition, owner_user_id=self.owner)
            conn.commit()
            with patch.object(tasks, '_execute_deep_agent', return_value={
                    'status': 'success', 'output': 'fixture', 'artifacts': []}):
                result = execute_general_workflow_v2(conn, parent_skill_id=wrapper_id, parent_run_id=self.parent,
                    skill_version_id=wrapper_version, workflow_definition=definition, input_text='',
                    workflow_inputs={'encounters': [self.raw()['record']], 'focus': self.raw()['focus']},
                    user_id=self.owner, is_admin=False, safe_mode=False, runtime_file_ids=[],
                    version_is_published=False, run_purpose='studio_eval', conn_factory=self.connection)
            self.assertEqual(result['status'], 'success')
            # Persist the scheduler's terminal status, as the existing general
            # run owner does; the proof itself was written by the V2 runtime.
            conn.execute("UPDATE general_runs SET status='success',ended_at='fixture' WHERE run_id=%s", (self.parent,))
            conn.commit()
            # Fixed batch flows are trialled and published by administrators only,
            # so a member owner's own run is not a publish proof.
            with self.assertRaises(ValueError):
                v2.assert_workflow_v2_publish_proof(conn, skill_id=wrapper_id, version_id=wrapper_version,
                    workflow_definition=definition, owner_user_id=self.owner)
            conn.rollback()
            conn.execute("""INSERT INTO users SELECT (jsonb_populate_record(NULL::users, to_jsonb(u) ||
                jsonb_build_object('user_id','fixture-batch-admin','username','fixture-batch-admin','role','admin'))).*
                FROM users u WHERE user_id=%s""", (self.owner,))
            conn.execute("UPDATE general_runs SET user_id='fixture-batch-admin' WHERE run_id=%s", (self.parent,))
            conn.commit()
            v2.assert_workflow_v2_publish_proof(conn, skill_id=wrapper_id, version_id=wrapper_version,
                workflow_definition=definition, owner_user_id=self.owner)
