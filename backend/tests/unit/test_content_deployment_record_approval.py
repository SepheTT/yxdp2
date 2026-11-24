"""Public synthetic target proofs; real approval, publication and rollback services.

Only the record context is fixed here. Record binding/access is covered by the
record gate suites; no model, remote host or clinical data is used.
"""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
import uuid
import zipfile
from unittest.mock import patch

from app.core.database import fetch_one, loads_json, dumps_json
from app.services import content_deployment_service as service
from app.services import patient_record_publish_service as gate, skill_service
from app.services.content_release_contract import build_manifest, build_checksums, canonical_json_bytes, sha256_uri
from app.services.content_release_service import _write_deterministic_zip
from app.services.common_result_exit_service import seal_submission
from tests.unit import test_content_general_install as install
from tests.unit import test_content_general_lifecycle as lifecycle


class RecordDeploymentApprovalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.support.pg_temp_schema import set_up_temp_pg_schema
        set_up_temp_pg_schema(cls, prefix='cr_record_approval')
        install.GeneralInstallPGTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        from tests.support.pg_temp_schema import tear_down_temp_pg_schema
        tear_down_temp_pg_schema(cls)

    setUp = install.GeneralInstallPGTests.setUp
    release_fence = install.GeneralInstallPGTests.release_fence
    make_payload = install.GeneralInstallPGTests.make_payload
    archive = install.GeneralInstallPGTests.archive
    upload = install.GeneralInstallPGTests.upload
    preflight = install.GeneralInstallPGTests.preflight
    install = install.GeneralInstallPGTests.install
    start = lifecycle.GeneralLifecyclePGTests.start
    single = lifecycle.GeneralLifecyclePGTests.single
    batch = lifecycle.GeneralLifecyclePGTests.batch
    validate = lifecycle.GeneralLifecyclePGTests.validate
    prepared = lifecycle.GeneralLifecyclePGTests.prepared
    ready = lifecycle.GeneralLifecyclePGTests.ready
    baseline_release = lifecycle.GeneralLifecyclePGTests.baseline_release
    upgrade_prepared = lifecycle.GeneralLifecyclePGTests.upgrade_prepared

    def proof(self, dep, item, parent=None, workflow=False):
        if workflow:
            judge = next(candidate for candidate in service.get_content_deployment(self.conn, dep)['items']
                         if candidate['target_refs'].get('skill_version_id') == item['target_refs']['judge_refs']['skill_version_id'])
            with patch.object(self, 'single', return_value=judge):
                return lifecycle.GeneralLifecyclePGTests.proof(self, dep, item, parent=parent, workflow=True)
        return lifecycle.GeneralLifecyclePGTests.proof(self, dep, item, parent=parent)

    def mixed_deployment(self):
        # A -> B records a real previous publication with a different baseline.
        _, dep, result = self.upgrade_prepared()
        batch = self.batch(result)
        self.validate(dep, batch, self.proof(dep, batch, workflow=True))
        old = service.activate_content_deployment(self.conn, dep)
        self.conn.commit()
        self.assertEqual(old['status'], 'activated', old)
        baseline = dict(desired_state_hash=old['desired_state_hash'], receipt_id=old['receipt']['receipt_id'])
        backup = dict(status='verified', target_environment_key=self.target, backup_id='fixture-backup',
            manifest_hash=sha256_uri(b'backup'), current_release_id=old['release_id'],
            current_desired_state_hash=old['desired_state_hash'], current_receipt_id=old['receipt']['receipt_id'])
        table_path = self.archive(based_on=baseline)
        with zipfile.ZipFile(table_path) as archive:
            files = {name: archive.read(name) for name in archive.namelist() if name not in {'manifest.json', 'CHECKSUMS.json'}}
        manifest = deepcopy(self.manifest)
        self.batch_required = False
        self.source_skill = 'record-source-' + uuid.uuid4().hex
        from app.services.skill_service import create_skill_version
        def record_version(conn, sid, version, **kwargs):
            version['input_schema'] = {'fields': [dict(key='record', type='encounter', required=True),
                                                dict(key='focus_scope', type='text')]}
            version['authoring_meta']['evidence_required'] = True
            version['agent_policy'] = {'max_steps': 12, 'sandbox_image': 'skill-runtime:latest'}
            version['output_schema']['result_contract'] = {'kind': 'text'}
            return create_skill_version(conn, sid, version, **kwargs)
        with patch.object(install, 'create_skill_version', side_effect=record_version):
            self.payload = self.make_payload(deep=True)
        self.bundle = {'SKILL.md': b'---\nname: fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\n---\n\nOriginal content.'}
        record_path = self.archive()
        record_asset = deepcopy(self.asset)
        record_asset['payload_prefix'] = 'payload/record'
        with zipfile.ZipFile(record_path) as archive:
            for name in archive.namelist():
                if name.startswith('payload/general/'):
                    files[name.replace('payload/general/', 'payload/record/', 1)] = archive.read(name)
        entries = [dict(path=key, size_bytes=len(data), sha256=sha256_uri(data)) for key, data in sorted(files.items())]
        manifest = build_manifest(release_id=str(uuid.uuid4()), source_environment_key=manifest['source_environment_key'],
            target_environment_key=self.target, created_at='2026-10-30',
            target_git_commit_sha=service.current_build_git_commit(), target_schema_capabilities=manifest['target_requirements']['schema_capabilities'],
            assets=manifest['assets'] + [record_asset], files=entries, based_on=baseline)
        files.update({'manifest.json': canonical_json_bytes(manifest),
                      'CHECKSUMS.json': canonical_json_bytes(build_checksums(entries))})
        path = self.root / 'mixed.zip'
        _write_deterministic_zip(path, files)
        dep = self.upload(path)
        self.assertEqual(self.preflight(dep, backup)['status'], 'preflight_passed')
        result = self.install(dep)
        self.assertEqual(result['status'], 'validation_required', result)
        record = next(item for item in result['items'] if item['asset_key'] == record_asset['asset_key'])
        table = next(item for item in result['items'] if item['family'] == 'general_skill' and item != record)
        self.validate(dep, table, self.proof(dep, table))
        result = service.prepare_general_batch(self.conn, dep)
        self.assertEqual(result['status'], 'validation_required', result)
        batch = self.batch(result)
        self.validate(dep, batch, self.proof(dep, batch, workflow=True))
        return old, dep, record, table

    def record_proof(self, dep, item, *, audit=True):
        run_id = self.proof(dep, item)
        refs = item['target_refs']
        version = fetch_one(self.conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (refs['skill_version_id'],))
        run = fetch_one(self.conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
        snapshot = loads_json(run['skill_version_snapshot_json'], {})
        snapshot.update(skill_id=refs['skill_id'], skill_version_id=refs['skill_version_id'],
                        encounter_trial_content_hash=gate.version_fingerprint(version))
        context = dict(encounter_id='public-encounter', version_id='public-record-version')
        context_patch = patch('app.services.patient_record_run_context.start_run_context', return_value=(context, {}, {}))
        context_patch.start()
        self.addCleanup(context_patch.stop)
        report = dict(encounter_ref=context, facts=[], issues=[], gaps=[], record_evidence_status='not_found',
                      clinical_review_status='pending_pharmacist_review')
        trace = dict(patient_record_report=dict(step='patient_record_result_contract', status='success', record_evidence_status='not_found'))
        sealed = seal_submission(dict(output='Public record result', output_object=report, trace=trace),
                                 run_id=run_id, version=version, original_input='Public input')
        self.conn.execute('''UPDATE general_runs SET skill_version_snapshot_json=%s,output=%s,output_object_json=%s,
            trace_json=%s,agent_trace_json=%s WHERE run_id=%s''',
            (dumps_json(snapshot), sealed['output'], dumps_json(report), dumps_json(trace), dumps_json(sealed['trace']), run_id))
        if audit:
            from tests.unit.test_publish_patient_record_trial import TrialGatePG
            TrialGatePG.remote_fixture(self, self.conn, run_id)
        self.conn.commit()
        return run_id

    def test_archived_record_trial_validates_and_unchanged_table_pair_activates(self):
        old, dep, record, table = self.mixed_deployment()
        run = self.record_proof(dep, record)
        self.conn.execute('UPDATE general_runs SET archived_at=now() WHERE run_id=%s', (run,))
        self.conn.execute("""INSERT INTO users(user_id,username,password_hash,role,is_active,created_at,updated_at)
            VALUES('cr-reviewer','cr-reviewer','fixture','admin',TRUE,'fixture','fixture') ON CONFLICT DO NOTHING""")
        result = service.validate_content_deployment_asset(self.conn, dep, asset_key=record['asset_key'],
            proof_run_id=run, actor_user_id='cr-reviewer', result_correct=True,
            reviewed_version_id=record['target_refs']['skill_version_id'], reviewed_basis_hash=loads_json(fetch_one(self.conn,
                'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',(record['target_refs']['skill_version_id'],))['authoring_meta_json'],{})['reference_basis']['hash'])
        self.conn.commit()
        self.assertEqual(result['status'], 'ready_to_activate', result)
        result = service.activate_content_deployment(self.conn, dep)
        self.conn.commit()
        self.assertEqual(result['status'], 'activated', result)
        version = fetch_one(self.conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (record['target_refs']['skill_version_id'],))
        self.assertEqual(version['last_dryrun_run_id'], run)
        approval = loads_json(version['authoring_meta_json'], {})[gate.APPROVAL_KEY]
        self.assertEqual(approval['approved_by'], 'cr-reviewer')
        self.assertEqual(approval['run_id'], run)
        self.assertIsNone(gate.encounter_publish_readiness(self.conn, version['skill_id'], version['skill_version_id'], version))
        reused = next(item for item in result['items'] if item['asset_key'] == table['asset_key'])
        self.assertNotIn('publication', reused['target_refs'])
        journal = loads_json(fetch_one(self.conn, 'SELECT result_json FROM skill_asset_imports WHERE import_id=%s', (dep,))['result_json'], {})
        self.assertEqual(journal.get('general_publications', []), [])
        for family in ('general_skill', 'general_workflow_v2'):
            before = next(item for item in old['items'] if item['family'] == family)['target_refs']
            self.assertEqual(service._published_versions(self.conn, before['skill_id'])[0]['skill_version_id'], before['skill_version_id'])
        self.assertFalse(service.get_content_write_fence(self.conn)['active'])

    def test_activation_failure_does_not_rollback_unchanged_prior_publication(self):
        old, dep, record, table = self.mixed_deployment()
        self.validate(dep, record, self.record_proof(dep, record))
        with patch('app.services.skill_service.publish_version', side_effect=ValueError('encounter_trial_fact_check_required')), \
             patch('app.services.skill_service.rollback_skill', wraps=skill_service.rollback_skill) as rollback:
            failed = service.activate_content_deployment(self.conn, dep)
        rollback.assert_not_called()
        self.assertEqual(failed['status'], 'restore_required')
        self.assertEqual(failed['error_detail'], 'encounter_trial_fact_check_required')
        journal = loads_json(fetch_one(self.conn, 'SELECT result_json FROM skill_asset_imports WHERE import_id=%s', (dep,))['result_json'], {})
        self.assertEqual(journal['general_rollback'], [])
        self.assertEqual(journal.get('general_publications', []), [])
        before = self.single(old)['target_refs']
        self.assertEqual(service._published_versions(self.conn, before['skill_id'])[0]['skill_version_id'], before['skill_version_id'])

    def test_success_status_without_record_gate_proof_cannot_be_approved(self):
        _, dep, record, _ = self.mixed_deployment()
        result = self.validate(dep, record, self.record_proof(dep, record, audit=False))
        self.assertEqual(result['status'], 'validation_failed', result)
        self.assertEqual(result['error_detail'], 'encounter_trial_real_model_required')
        version = fetch_one(self.conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (record['target_refs']['skill_version_id'],))
        self.assertIsNone(version['last_dryrun_run_id'])
        self.assertNotIn(gate.APPROVAL_KEY, loads_json(version['authoring_meta_json'], {}))

    def test_validation_approval_requires_live_admin_role(self):
        _, dep, record, _ = self.mixed_deployment()
        run = self.record_proof(dep, record)
        self.conn.execute("""INSERT INTO users(user_id,username,password_hash,role,is_active,created_at,updated_at)
            VALUES('cr-member','cr-member','fixture','member',TRUE,'fixture','fixture') ON CONFLICT DO NOTHING""")
        result = service.validate_content_deployment_asset(self.conn, dep, asset_key=record['asset_key'],
            proof_run_id=run, actor_user_id='cr-member', result_correct=True,
            reviewed_version_id=record['target_refs']['skill_version_id'], reviewed_basis_hash=loads_json(fetch_one(self.conn,
                'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',(record['target_refs']['skill_version_id'],))['authoring_meta_json'],{})['reference_basis']['hash'])
        self.assertEqual(result['status'], 'validation_failed', result)
        self.assertEqual(result['error_detail'], 'encounter_trial_admin_approval_required')
        version = fetch_one(self.conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (record['target_refs']['skill_version_id'],))
        self.assertIsNone(version['last_dryrun_run_id'])
        self.assertNotIn(gate.APPROVAL_KEY, loads_json(version['authoring_meta_json'], {}))
