"""Record derivatives: v1 hashes, actual PG activation/savepoints and replay."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.core.database import fetch_one, fetch_all, loads_json, dumps_json
from app.services import authoring_record_batch_service as records
from app.services import content_deployment_service as deployment
from app.services.general_skill_release_codec import general_skill_content_hash
from tests.unit.test_general_skill_release_codec import fixture
from tests.unit import test_content_general_install as install
from tests.unit import test_content_general_lifecycle as lifecycle
from tests.unit import test_content_release_general_export as export


class RecordDerivedCodecTests(unittest.TestCase):
    def test_old_v1_hash_and_backlink_independence(self):
        old = fixture()
        new = deepcopy(old)
        new['version']['authoring_meta']['record_batch_entry'] = dict(skill_id='host', version_id='host-v')
        self.assertEqual(old['content_hash'], general_skill_content_hash(new))
        new['version']['authoring_meta']['record_batch_entry'] = dict(skill_id='other')
        new['version']['authoring_meta']['encounter_trial_approval'] = dict(audit_event_id='source-only')
        self.assertEqual(old['content_hash'], general_skill_content_hash(new))
        new['version']['logic_notes'] += 'Changed content'
        self.assertNotEqual(old['content_hash'], general_skill_content_hash(new))


class RecordDerivedExportTests(export.GeneralExportTests):
    def test_record_backlink_excluded_with_explicit_provenance(self):
        before = self.export()[0]
        meta = loads_json(self.version['authoring_meta_json'], {})
        meta['record_batch_entry'] = dict(skill_id='source-wrapper', version_id='source-wrapper-v', single_version_id='source-version')
        self.version['authoring_meta_json'] = dumps_json(meta)
        after = self.export()
        self.assertEqual(len(after), 1)
        asset = after[0]
        self.assertEqual(asset.manifest['content_hash'], before.manifest['content_hash'])
        prefix = asset.manifest['payload_prefix']
        payload = json.loads(asset.files[prefix + '/asset.json'])
        self.assertNotIn('record_batch_entry', payload['version']['authoring_meta'])
        self.assertNotIn('source-wrapper', json.dumps(payload))
        provenance = json.loads(asset.files[prefix + '/source-provenance.json'])
        self.assertEqual(provenance['derived_assets']['record_batch_entry']['classification'], 'platform_derived')


class RecordDerivedDeploymentTests(unittest.TestCase):
    setUpClass = classmethod(install.GeneralInstallPGTests.setUpClass.__func__)
    setUp = install.GeneralInstallPGTests.setUp
    release_fence = install.GeneralInstallPGTests.release_fence
    make_payload = install.GeneralInstallPGTests.make_payload
    archive = install.GeneralInstallPGTests.archive
    upload = install.GeneralInstallPGTests.upload
    preflight = install.GeneralInstallPGTests.preflight
    install = install.GeneralInstallPGTests.install
    single = lifecycle.GeneralLifecyclePGTests.single
    proof = lifecycle.GeneralLifecyclePGTests.proof
    def validate(self, dep, item, run_id):
        # These receipts isolate wrapper derivation. Real target trial approval
        # and the publish gate are exercised by test_content_deployment_record_approval.
        with patch('app.services.patient_record_publish_service.approve_encounter_trial'):
            return lifecycle.GeneralLifecyclePGTests.validate(self, dep, item, run_id)

    def ready(self):
        from app.services.skill_service import create_skill_version
        def record_version(conn, sid, version, **kwargs):
            version['input_schema'] = {'fields': [dict(key='record', type='encounter', required=True)]}
            version['authoring_meta']['evidence_required'] = True
            version['agent_policy'] = {'max_steps': 12, 'sandbox_image': 'skill-runtime:latest'}
            version['output_schema']['result_contract'] = {'kind': 'text'}
            return create_skill_version(conn, sid, version, **kwargs)
        with patch.object(install, 'create_skill_version', side_effect=record_version):
            self.payload = self.make_payload(deep=True)
        self.bundle = {'SKILL.md': b'---\nname: fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\n---\n\nOriginal content.'}
        dep = self.upload()  # old v1 package: no derived declaration/backlink
        pre = self.preflight(dep)
        self.assertEqual(pre['status'], 'preflight_passed', pre)
        result = self.install(dep)
        self.assertEqual(result['status'], 'validation_required', (result.get('error_code'), result.get('error_detail')))
        single = self.single(result)
        result = self.validate(dep, single, self.proof(dep, single))
        self.assertEqual(result['status'], 'ready_to_activate', result)
        return dep, single

    def activate(self, dep):
        # Synthetic receipt satisfies the separately tested clinical single gate;
        # wrapper compile, proof exception, publish, hash checks and SQL are real.
        with patch('app.services.patient_record_publish_service.assert_encounter_publish_ready'), \
             patch('app.services.patient_record_publish_service.encounter_publish_readiness', return_value=None):
            result = deployment.activate_content_deployment(self.conn, dep)
        self.conn.commit()
        self.assertEqual(result['status'], 'activated', (result.get('error_code'), result.get('error_detail')))
        return result

    def test_old_package_activation_publishes_selectable_wrapper_and_replay(self):
        dep, single = self.ready()
        result = self.activate(dep)
        proof = result['receipt']['record_batch_derivations'][0]
        self.assertEqual(proof['status'], 'published', proof)
        entry = proof['entry']
        refs = single['target_refs']
        from app.services.batch_check_service import available_wrapper
        # Ordinary member sees the imported system single and derived system shell.
        self.conn.execute("INSERT INTO users(user_id,username,password_hash,role,is_active,created_at,updated_at) VALUES('crwrap-member','crwrap-member','synthetic','member',TRUE,'fixture','fixture') ON CONFLICT DO NOTHING")
        wrapper = available_wrapper(self.conn, skill_id=refs['skill_id'], version_id=refs['skill_version_id'], user_id='crwrap-member')
        self.assertEqual(wrapper['skill_version_id'], entry['version_id'])
        scope = 'SELECT visibility_scope,department_id FROM skills WHERE skill_id=%s'
        self.assertEqual(fetch_one(self.conn, scope, (entry['skill_id'],)), fetch_one(self.conn, scope, (refs['skill_id'],)))
        from types import SimpleNamespace
        from app.services.batch_check_service import create_batch
        from app.core.database import get_conn
        from tests.unit.test_patient_record_p2m1_pg import PatientRecordM1PGTests
        from tests.unit.test_patient_record_api import _pdf
        record_fixture = PatientRecordM1PGTests()
        self.addCleanup(record_fixture.doCleanups)
        record_fixture.owner, record_fixture.other = 'crwrap-member', 'pr3-owner'
        record_fixture.connection, record_fixture.pdf = get_conn, _pdf()
        self.conn.commit()
        resources = [dict(zip(('encounter_id', 'version_id'), record_fixture.readable(for_run=True))) for _ in range(2)]
        encounters = [SimpleNamespace(model_dump=lambda resource=resource: dict(resource)) for resource in resources]
        def queued(conn, payload, **kwargs):
            # The create owner now commits the stored payload before dispatch;
            # preserve that contract while isolating this wrapper-selection test.
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,
                created_at,input_files_json,options_json) VALUES('synthetic-queued',%s,%s,%s,'','queued','fixture','[]','{}')""",
                (payload['skill_id'], kwargs['skill_version_id'], kwargs['user_id']))
            return {'run_id': 'synthetic-queued', 'status': 'queued'}
        with patch('app.services.general_task_service._create_general_task_internal', side_effect=queued) as launch, \
                patch('app.services.general_task_service._EXECUTOR') as executor:
            create_batch(self.conn, SimpleNamespace(skill_id=refs['skill_id'], skill_version_id=refs['skill_version_id'],
                trial=False, focus='', encounters=encounters, general_input={}), user_id='crwrap-member')
        executor.submit.assert_called_once()
        self.assertEqual(len(launch.call_args.args[1]['general_input']['encounters']), 2)
        self.assertEqual(launch.call_args.kwargs['skill_version_id'], entry['version_id'])
        deployment._check_general_target(self.conn, single, refs, published=True)
        before = fetch_all(self.conn, "SELECT skill_version_id FROM skill_versions WHERE runtime_mode='workflow'")
        with patch('app.services.skill_service.publish_version', side_effect=AssertionError('must reuse')):
            again = records.reconcile_record_batch_after_publish(self.conn, skill_id=refs['skill_id'], version_id=refs['skill_version_id'])
            replay = deployment.activate_content_deployment(self.conn, dep)
        self.assertEqual(again['entry']['version_id'], entry['version_id'])
        self.assertEqual(replay['receipt']['receipt_id'], result['receipt']['receipt_id'])
        self.assertEqual(before, fetch_all(self.conn, "SELECT skill_version_id FROM skill_versions WHERE runtime_mode='workflow'"))
        # Missing registration must still reuse the exact manually published graph.
        meta = loads_json(fetch_one(self.conn, 'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s', (refs['skill_version_id'],))['authoring_meta_json'], {})
        meta.pop('record_batch_entry')
        self.conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s', (dumps_json(meta), refs['skill_version_id']))
        again = records.reconcile_record_batch_after_publish(self.conn, skill_id=refs['skill_id'], version_id=refs['skill_version_id'])
        self.assertEqual(again['entry']['version_id'], entry['version_id'])

    def test_generation_sql_failure_rolls_back_only_derivative(self):
        dep, single = self.ready()
        def fail(conn, **kwargs):
            conn.execute('SELECT 1/0')
        with patch.object(records, 'materialize_record_batch_after_publish', side_effect=fail):
            result = self.activate(dep)
        proof = result['receipt']['record_batch_derivations'][0]
        self.assertEqual(proof['reason'], 'generation_failed')
        self.assertIn('生成批量草稿', proof['message'])
        self.assertTrue(fetch_one(self.conn, 'SELECT is_published FROM skill_versions WHERE skill_version_id=%s', (single['target_refs']['skill_version_id'],))['is_published'])

    def test_managed_upgrade_without_backlink_revises_local_system_wrapper(self):
        from app.services.content_release_contract import sha256_uri
        dep, single = self.ready()
        old = self.activate(dep)
        first = old['receipt']['record_batch_derivations'][0]['entry']
        self.payload['version']['logic_notes'] += '\nUpdated source instructions.'
        self.assertNotIn('record_batch_entry', self.payload['version']['authoring_meta'])
        base = dict(desired_state_hash=old['desired_state_hash'], receipt_id=old['receipt']['receipt_id'])
        backup = dict(status='verified', target_environment_key=self.target, backup_id='fixture-backup',
            manifest_hash=sha256_uri(b'backup'), current_release_id=old['release_id'],
            current_desired_state_hash=old['desired_state_hash'], current_receipt_id=old['receipt']['receipt_id'])
        dep = self.upload(self.archive(based_on=base))
        self.assertEqual(self.preflight(dep, backup)['status'], 'preflight_passed')
        result = self.install(dep)
        self.assertEqual(result['status'], 'validation_required', result)
        upgraded = self.single(result)
        refs = upgraded['target_refs']
        self.assertEqual(refs['skill_id'], single['target_refs']['skill_id'])
        self.assertNotIn('record_batch_entry', loads_json(fetch_one(self.conn,
            'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
            (refs['skill_version_id'],))['authoring_meta_json'], {}))
        self.assertEqual(self.validate(dep, upgraded, self.proof(dep, upgraded))['status'], 'ready_to_activate')
        result = self.activate(dep)
        second = result['receipt']['record_batch_derivations'][0]['entry']
        self.assertEqual(first['skill_id'], second['skill_id'])
        self.assertNotEqual(first['version_id'], second['version_id'])
        self.assertEqual(second['single_version_id'], refs['skill_version_id'])
        self.assertEqual(len(records.record_batch_wrapper_versions(self.conn, skill_id=refs['skill_id'])), 1)
        self.assertEqual(fetch_one(self.conn, 'SELECT visibility_scope FROM skills WHERE skill_id=%s',
            (second['skill_id'],))['visibility_scope'], 'system')
        deployment._check_general_target(self.conn, upgraded, refs, published=True)

    def test_wrapper_publish_gate_failure_keeps_single_and_draft_retry(self):
        dep, single = self.ready()
        from app.services.skill_service import publish_version
        def publish(conn, sid, vid, note, **kwargs):
            if kwargs.get('record_batch_follow_single_version_id'):
                raise ValueError('synthetic wrapper rejection')
            return publish_version(conn, sid, vid, note, **kwargs)
        with patch('app.services.skill_service.publish_version', side_effect=publish):
            result = self.activate(dep)
        proof = result['receipt']['record_batch_derivations'][0]
        self.assertEqual(proof['reason'], 'publish_failed', proof)
        from scripts.ops.repair_content_record_batch_wrappers import scan
        self.assertEqual([r['version_id'] for r in scan(self.conn, single['target_refs']['skill_id'])], [single['target_refs']['skill_version_id']])
        draft = proof['entry']
        self.assertFalse(fetch_one(self.conn, 'SELECT is_published FROM skill_versions WHERE skill_version_id=%s', (draft['version_id'],))['is_published'])
        refs = single['target_refs']
        # A draft left personal by older code is re-aligned on retry.
        self.conn.execute("UPDATE skills SET visibility_scope='user' WHERE skill_id=%s", (draft['skill_id'],))
        retry = records.reconcile_record_batch_after_publish(self.conn, skill_id=refs['skill_id'], version_id=refs['skill_version_id'])
        self.assertEqual(retry['status'], 'published', retry)
        self.assertEqual(retry['entry']['version_id'], draft['version_id'])
        self.assertEqual(scan(self.conn, refs['skill_id']), [])
        scope = 'SELECT visibility_scope,department_id FROM skills WHERE skill_id=%s'
        self.assertEqual(fetch_one(self.conn, scope, (draft['skill_id'],)), fetch_one(self.conn, scope, (refs['skill_id'],)))
