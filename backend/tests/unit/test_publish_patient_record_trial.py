"""S5 real-PG gate/ACL tests. Remote call rows are fixtures, never model calls."""
from tests.support import test_env  # noqa: F401
import json
import uuid
import unittest
from dataclasses import replace
from unittest.mock import patch
from app.core.config import get_settings
from app.core.database import fetch_one, dumps_json
from app.services import patient_record_publish_service as gate, skill_service as skills
from app.services.skill_normalizer.publish_readiness import resolve_publish_readiness
from tests.unit import test_skill_run_encounter_contract as s2


class TrialGatePG(unittest.TestCase):
    setUpClass = classmethod(s2.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(s2.EncounterInputPGContracts.tearDownClass.__func__)
    connection = s2.EncounterInputPGContracts.connection
    upload = s2.EncounterInputPGContracts.upload
    encounter = s2.EncounterInputPGContracts.encounter
    readable = s2.EncounterInputPGContracts.readable
    raw = s2.EncounterInputPGContracts.raw
    launch = s2.EncounterInputPGContracts.launch

    def client(self, user_id=None, role='member', profile='standard'):
        from app.api.v1 import skills as api
        client = s2.EncounterInputPGContracts.client(self, user_id, role, profile)
        client.app.include_router(api.router, prefix='/api/v1')
        return client

    def setUp(self):
        s2.EncounterInputPGContracts.setUp(self)
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.other,))
            conn.execute("UPDATE skills SET status='draft' WHERE skill_id=%s", (self.sid,))
            conn.execute("UPDATE skill_versions SET is_published=0,authoring_meta_json=%s,validation_result='pass' WHERE skill_version_id=%s",
                         (json.dumps({'evidence_required':True}),self.svid))
            self.version=fetch_one(conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(self.svid,))
            from app.services.skill_run_service import stream_skill_run
            import asyncio
            self.run_id=asyncio.run(stream_skill_run(conn,self.skill,self.version,user_id=self.owner,is_admin=False,
                inputs=self.raw(),run_purpose='studio_eval',lifecycle_enforcement='allow_non_active'))[0]

    def valid_report(self, conn, run_id=None):
        from app.services.patient_record_result_contract import validate_report
        run_id = run_id or self.run_id
        result = validate_report(conn, run_id, json.dumps({'encounter_ref':{'encounter_id':self.eid,'version_id':self.vid},
            'facts':[],'issues':[],'gaps':[]}))
        self.assertEqual(result['status'],'success')
        conn.execute("UPDATE general_runs SET status='success',output_object_json=%s,trace_json=%s WHERE run_id=%s",
            (dumps_json(result['output_object']),dumps_json({'patient_record_report':result['audit']}),run_id))
        return result

    def remote_fixture(self,conn,run_id=None):
        from app.services.patient_record_models import SKILL_RUN_TASK
        MODEL = 'qwen3.8-27b'
        run_id=run_id or self.run_id
        audit_id=uuid.uuid4().hex
        conn.execute('''INSERT INTO llm_call_audit(audit_call_id,logical_call_id,source_kind,source_id,run_id,
            task_name,capability,provider_id,provider_name,api_base_fingerprint,model_id,model_alias,model_name,
            config_version,status_code,request_hash) VALUES(%s,%s,'general_run',%s,%s,%s,'chat','fixture','fixture',
            'fixture','fixture','fixture',%s,1,200,'fixture')''', (audit_id,audit_id,run_id,run_id,SKILL_RUN_TASK,MODEL))

    def ready(self,conn):
        return resolve_publish_readiness(conn,self.sid,self.svid)

    def chain(self,conn):
        self.valid_report(conn);self.remote_fixture(conn)
        return gate.approve_encounter_trial(conn,skill_id=self.sid,version_id=self.svid,run_id=self.run_id,user_id=self.other)

    def test_no_trial_mock_wrong_version_failed_gate_and_no_approval_block(self):
        with self.connection() as conn:
            self.assertFalse(self.ready(conn).approved)
            conn.execute('UPDATE skill_versions SET last_dryrun_run_id=%s WHERE skill_version_id=%s',(self.run_id,self.svid))
            self.valid_report(conn)
            self.assertEqual(self.ready(conn).reason,'encounter_trial_real_model_required')
            self.remote_fixture(conn)
            self.assertEqual(self.ready(conn).reason,'encounter_trial_fact_check_required')
            other_version = uuid.uuid4().hex
            conn.execute("INSERT INTO skill_versions(skill_version_id,skill_id,version_label,created_at) VALUES(%s,%s,'other','fixture')",(other_version,self.sid))
            for sql,restore,reason in [
                (f"UPDATE general_runs SET skill_version_id='{other_version}' WHERE run_id=%s",self.svid,'encounter_trial_exact_version_required'),
                ("UPDATE general_runs SET status='failed' WHERE run_id=%s",'success','encounter_trial_report_gate_required'),
                ("UPDATE general_runs SET run_purpose='production_review' WHERE run_id=%s",'studio_eval','encounter_trial_exact_version_required')]:
                conn.execute(sql,(self.run_id,))
                self.assertEqual(self.ready(conn).reason,reason)
                column=sql.split('SET ')[1].split('=')[0]
                conn.execute(f'UPDATE general_runs SET {column}=%s WHERE run_id=%s',(restore,self.run_id))
            conn.execute("UPDATE general_runs SET output_object_json='invalid-json' WHERE run_id=%s",(self.run_id,))
            self.assertEqual(self.ready(conn).reason,'encounter_trial_report_gate_required')
            self.valid_report(conn)
            report = fetch_one(conn,'SELECT output_object_json FROM general_runs WHERE run_id=%s',(self.run_id,))['output_object_json']
            blocked = json.loads(report); blocked['record_evidence_status'] = 'blocked'
            conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',(dumps_json(blocked),self.run_id))
            self.assertEqual(self.ready(conn).reason,'encounter_trial_report_gate_required')
            self.valid_report(conn)
            conn.execute("UPDATE general_runs SET trace_json='{}',agent_trace_json='{}' WHERE run_id=%s",(self.run_id,))
            self.assertEqual(self.ready(conn).reason,'encounter_trial_report_gate_required')

    def test_member_and_model_approval_rejected_and_admin_audited_chain_can_publish(self):
        with self.connection() as conn:
            self.valid_report(conn);self.remote_fixture(conn)
        path=f'/api/v1/skills/{self.sid}/versions/{self.svid}/encounter-trial-approval'
        self.assertEqual(self.client().post(path,json={'run_id':self.run_id}).status_code,403)
        # A forged admin role in the HTTP fixture cannot override the live user role.
        self.assertEqual(self.client(self.owner,'admin').post(path,json={'run_id':self.run_id}).status_code,403)
        with self.connection() as conn:
            with self.assertRaises(PermissionError):
                gate.approve_encounter_trial(conn,skill_id=self.sid,version_id=self.svid,run_id=self.run_id,user_id=self.owner)
            conn.execute('UPDATE skill_versions SET last_dryrun_run_id=%s,dryrun_approved_at=now(),authoring_meta_json=%s WHERE skill_version_id=%s',
                (self.run_id,json.dumps({'evidence_required':True,gate.APPROVAL_KEY:{'approved_by':'model','approver_role':'admin'}}),self.svid))
            self.assertFalse(self.ready(conn).approved)
        response=self.client(self.other,'admin').post(path,json={'run_id':self.run_id})
        self.assertEqual(response.status_code,200,response.text)
        with self.connection() as conn:
            approval=response.json()['data']
            self.assertEqual(approval['scope'],gate.APPROVAL_SCOPE)
            self.assertTrue(self.ready(conn).approved)
            self.assertEqual(fetch_one(conn,'SELECT payload_json FROM nl_authoring_events WHERE event_id=%s',
                (approval['audit_event_id'],))['payload_json'],dumps_json(approval))
            # Replay/copying real metadata without its admin audit does not suffice.
            conn.execute('DELETE FROM nl_authoring_events WHERE event_id=%s',(approval['audit_event_id'],))
            self.assertEqual(self.ready(conn).reason,'encounter_trial_approval_audit_required')
            self.chain(conn)
            with patch.object(skills,'_run_external_interface_profile_publish_hook',return_value=None):
                skills.publish_version(conn,self.sid,self.svid,None,user_id=self.other,is_admin=True)
            self.assertTrue(self.ready(conn).approved)
            self.assertEqual(fetch_one(conn,'SELECT is_published FROM skill_versions WHERE skill_version_id=%s',(self.svid,))['is_published'],1)

    def test_content_report_or_record_drift_invalidates_approval(self):
        with self.connection() as conn:
            self.chain(conn)
            conn.execute("UPDATE skill_versions SET logic_notes='changed' WHERE skill_version_id=%s",(self.svid,))
            self.assertEqual(self.ready(conn).reason,'encounter_trial_version_changed')
            conn.execute('UPDATE skill_versions SET logic_notes=NULL WHERE skill_version_id=%s',(self.svid,))
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",(self.vid,))
            self.assertEqual(self.ready(conn).reason,'encounter_trial_active_record_required')
            conn.execute("UPDATE encounter_versions SET status='active' WHERE version_id=%s",(self.vid,))
            report=fetch_one(conn,'SELECT output_object_json FROM general_runs WHERE run_id=%s',(self.run_id,))['output_object_json']
            value=json.loads(report);value['gaps'].append({'code':'coverage_incomplete','fact_ids':[]})
            conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',(json.dumps(value),self.run_id))
            self.assertEqual(self.ready(conn).reason,'encounter_trial_approval_invalid')

    def test_optional_note_persists_in_approval_audit_and_readiness_without_changing_gate(self):
        with self.connection() as conn:
            self.valid_report(conn); self.remote_fixture(conn)
        path = f'/api/v1/skills/{self.sid}/versions/{self.svid}/encounter-trial-approval'
        with self.client(self.other, 'admin') as client:
            self.assertEqual(client.post(path, json={'run_id': self.run_id, 'note': '字' * 2001}).status_code, 422)
            response = client.post(path, json={'run_id': self.run_id, 'note': '  代核：逐项核对事实与原文出处。\n说明已记录  '})
            self.assertEqual(response.status_code, 200, response.text)
            approval = response.json()['data']
            self.assertEqual(approval['note'], '代核：逐项核对事实与原文出处。\n说明已记录')
            receipt = client.get(path.replace('encounter-trial-approval', 'encounter-trial-readiness')).json()['data']
            self.assertTrue(receipt['approved'])
            self.assertEqual(receipt['approval']['note'], approval['note'])
        with self.connection() as conn:
            self.assertTrue(self.ready(conn).approved)
            audit = fetch_one(conn, 'SELECT payload_json FROM nl_authoring_events WHERE event_id=%s', (approval['audit_event_id'],))
            self.assertEqual(json.loads(audit['payload_json']), approval)
            meta = json.loads(fetch_one(conn, 'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s', (self.svid,))['authoring_meta_json'])
            meta[gate.APPROVAL_KEY]['note'] = '改写备注但未写审计'
            conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s', (dumps_json(meta), self.svid))
            self.assertEqual(self.ready(conn).reason, 'encounter_trial_approval_audit_required')

    def test_listing_rollback_alert_and_verified_import_promotion_share_gate(self):
        with self.connection() as conn:
            listing=uuid.uuid4().hex
            conn.execute("INSERT INTO skill_market_listings(listing_id,skill_id,version_id,source_type,status,display_name,created_at,updated_at) VALUES(%s,%s,%s,'local','draft','fixture','fixture','fixture')",(listing,self.sid,self.svid))
            with self.assertRaisesRegex(ValueError,'encounter_trial_run_required'): skills.publish_listing(conn,listing)
            with self.assertRaisesRegex(ValueError,'encounter_trial_run_required'): skills.rollback_skill(conn,self.sid,'v1')
            from app.services.skill_normalizer.publish_gate import assert_child_completion_contract,validate_skill_publish
            with self.assertRaisesRegex(ValueError,'encounter_trial_run_required'):
                validate_skill_publish(conn,self.sid,self.svid,caller='alert_promote_to_published',user_id=self.other,is_admin=True)
            with self.assertRaisesRegex(ValueError,'encounter_trial_run_required'):
                assert_child_completion_contract(conn,self.version,caller='verified_package_activation')
            self.chain(conn)
            skills.publish_listing(conn,listing)
            self.assertEqual(fetch_one(conn,'SELECT status FROM skill_market_listings WHERE listing_id=%s',(listing,))['status'],'published')

    def test_non_encounter_keeps_general_skip(self):
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET input_schema_json='{}' WHERE skill_version_id=%s",(self.svid,))
            self.assertEqual(self.ready(conn).kind,'general_skip')
            self.assertTrue(self.ready(conn).approved)



    def test_package_provenance_cannot_bypass_local_trial_chain(self):
        from app.services.skill_package_service import create_skill_package
        from app.services.general_task_service import build_skill_version_snapshot
        with self.connection() as conn:
            package_id = create_skill_package(conn, owner_user_id=self.owner, source_type='local_upload')
            contract = skills._refresh_launch_contract_for_publish({'execution_profile': 'general_flexible'}, self.version)
            conn.execute('UPDATE skill_versions SET package_id=%s,source_type=%s,launch_contract_json=%s WHERE skill_version_id=%s',
                (package_id, 'local_upload', dumps_json(contract), self.svid))
            version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.svid,))
            conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
                (dumps_json(build_skill_version_snapshot(version)), self.run_id))
            with patch.object(skills, '_run_external_interface_profile_publish_hook', return_value=None):
                with self.assertRaisesRegex(ValueError, 'encounter_trial_run_required'):
                    skills.publish_version(conn, self.sid, self.svid, None, user_id=self.other, is_admin=True)
                self.assertEqual(fetch_one(conn, 'SELECT is_published FROM skill_versions WHERE skill_version_id=%s',
                    (self.svid,))['is_published'], 0)
                self.chain(conn)
                skills.publish_version(conn, self.sid, self.svid, None, user_id=self.other, is_admin=True)
            self.assertEqual(fetch_one(conn, 'SELECT is_published FROM skill_versions WHERE skill_version_id=%s',
                (self.svid,))['is_published'], 1)

    def publish_for_batch(self, *, admin_owner=True):
        """Exercise real publish/compile/ACL with synthetic host readiness only."""
        from app.services import general_workflow_v2_service as workflow
        from app.services import runtime_capability_catalog_service as catalog

        def ready(conn, version_id, version):
            conn.execute("UPDATE skill_versions SET runtime_status='ready' WHERE skill_version_id=%s", (version_id,))
            return 'ready', None

        self.stack.enter_context(patch.object(skills, '_run_deep_agent_preflight', side_effect=ready))
        self.stack.enter_context(patch.object(skills, '_run_external_interface_profile_publish_hook', return_value=None))
        self.stack.enter_context(patch.object(workflow, 'workflow_v2_enabled', return_value=True))
        # The write-side catalog reads settings directly, independently of the
        # executor's workflow_v2_enabled(). Keep its real acceptance gate, with approvals stale.
        self.stack.enter_context(patch.object(catalog, 'get_settings', return_value=replace(
            get_settings(), feature_general_engine=True, feature_general_workflow_v2=True,
            deep_agent_tool_runtime_enabled=True)))
        from tests.unit.test_patient_record_templates import before_acceptance
        self.stack.enter_context(before_acceptance())
        with self.connection() as conn:
            if admin_owner:
                conn.execute("UPDATE users SET role='admin' WHERE user_id=%s", (self.owner,))
            self.chain(conn)
            entries = {entry['id']: entry for entry in catalog.build_runtime_capability_catalog(
                conn, user_id=self.owner, include_resources=False)['entries']}
            for kind in ('start_input', 'iteration', 'skill', 'output'):
                self.assertTrue(entries['workflow.' + kind]['selectable'], kind)
            if admin_owner:
                self.assertTrue(entries['input.list<encounter>']['selectable'])
            else:
                self.assertNotIn('input.list<encounter>', entries)

    def test_publish_commits_single_before_generating_real_batch_and_retry_is_idempotent(self):
        from app.services import authoring_record_batch_service as batch
        self.publish_for_batch()
        real = batch.materialize_record_batch_after_publish

        def after_commit(conn, **kwargs):
            # A second connection must see the publication before compilation.
            with self.connection() as observer:
                row = fetch_one(observer, 'SELECT is_published,runtime_status FROM skill_versions WHERE skill_version_id=%s', (self.svid,))
                self.assertEqual(row['is_published'], 1)
                self.assertEqual(row['runtime_status'], 'ready')
            return real(conn, **kwargs)

        with patch.object(batch, 'materialize_record_batch_after_publish', side_effect=after_commit) as generate:
            response = self.client(role='admin').post(f'/api/v1/skills/{self.sid}/publish', json={'version_id': self.svid})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(generate.call_count, 1)
        data = response.json()['data']
        self.assertEqual(data['status'], 'published')
        entry = data['record_batch_entry']
        self.assertTrue(entry['editor_url'])
        path = f'/api/v1/skills/{self.sid}/versions/{self.svid}/record-batch-draft'
        for client in (self.client(role='admin'), self.client(self.other, 'admin')):
            again = client.post(path)
            self.assertEqual(again.status_code, 200)
            self.assertEqual(again.json()['data']['record_batch_entry'], entry)
        with self.connection() as conn:
            draft = fetch_one(conn, '''SELECT sv.*,s.owner_user_id FROM skill_versions sv
                JOIN skills s ON s.skill_id=sv.skill_id WHERE sv.skill_version_id=%s''', (entry['version_id'],))
            self.assertEqual(draft['owner_user_id'], self.owner)
            # plan v2 §3: the fixed record shell follows single publication.
            self.assertEqual(draft['is_published'], 1)
            definition = json.loads(draft['compiled_dsl_json'])
            pin = definition['frozen_dependencies']['skills']['check_record']
            self.assertEqual(pin['skill_version_id'], self.svid)
            self.assertTrue(pin['published_at_freeze'])
            self.assertEqual(fetch_one(conn, 'SELECT count(*) AS n FROM skills WHERE owner_user_id=%s', (self.owner,))['n'], 2)

    def test_generation_failure_rolls_back_only_draft_and_returns_retry_message(self):
        from app.services import authoring_record_batch_service as batch
        self.publish_for_batch()
        real = batch.materialize_record_batch_after_publish

        def fail_after_writes(conn, **kwargs):
            real(conn, **kwargs)
            raise ValueError('workflow_dependency_unresolved')

        with patch.object(batch, 'materialize_record_batch_after_publish', side_effect=fail_after_writes):
            response = self.client(role='admin').post(f'/api/v1/skills/{self.sid}/publish', json={'version_id': self.svid})
        self.assertEqual(response.status_code, 200)
        data = response.json()['data']
        self.assertEqual(data['status'], 'published')
        self.assertIsNone(data['record_batch_entry'])
        self.assertIn('批量草稿暂未生成', data['record_batch_message'])
        self.assertIn('依赖', data['record_batch_message'])
        self.assertIn('生成批量草稿', data['record_batch_message'])
        with self.connection() as conn:
            row = fetch_one(conn, 'SELECT is_published,authoring_meta_json FROM skill_versions WHERE skill_version_id=%s', (self.svid,))
            self.assertEqual(row['is_published'], 1)
            self.assertNotIn('record_batch_entry', json.loads(row['authoring_meta_json']))
            self.assertEqual(fetch_one(conn, 'SELECT count(*) AS n FROM skills WHERE owner_user_id=%s', (self.owner,))['n'], 1)
        retried = self.client(role='admin').post(f'/api/v1/skills/{self.sid}/versions/{self.svid}/record-batch-draft')
        self.assertEqual(retried.status_code, 200)
        self.assertTrue(retried.json()['data']['record_batch_entry']['editor_url'])

    def new_single_version(self):
        from app.services.local_skill_package_service import LocalPackageUpload, import_local_skill_package, get_skill_package
        with self.connection() as conn:
            imported = import_local_skill_package(conn, owner_user_id=self.owner, files=[LocalPackageUpload(
                filename='SKILL.md', content=b'---\nname: fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\n---\n\nRevised single.')])
            package = get_skill_package(conn, imported['package_id'], owner_user_id=self.owner, is_admin=True)
            return skills.create_skill_version(conn, self.sid, dict(
                version_label='v2', runtime_mode='deep_agent', runtime_adapter='deep_agent',
                execution_protocol='tool_runtime_v1', bundle_root_path=package['bundle_root_path'], package_id=imported['package_id'],
                input_schema=json.loads(self.version['input_schema_json']), logic_notes='Revised single',
                output_schema={'result_contract': {'kind': 'text'}}),
                caller_is_admin=True, caller_user_id=self.owner)

    def publish_next_single(self, version_id):
        # Clinical readiness has separate real-trial coverage above. Only that
        # boundary is synthetic; API, compiler, wrapper proof and PG are real.
        with patch.object(gate, 'assert_encounter_publish_ready'), \
             patch.object(gate, 'encounter_publish_readiness', return_value=None):
            response = self.client(role='admin').post(f'/api/v1/skills/{self.sid}/publish', json={'version_id': version_id})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']

    def test_publish_v2_revises_same_wrapper_and_preserves_history(self):
        self.publish_for_batch()
        first = self.publish_next_single(self.svid)['record_batch_entry']
        v2 = self.new_single_version()
        second = self.publish_next_single(v2)['record_batch_entry']
        self.assertEqual(first['skill_id'], second['skill_id'])
        self.assertNotEqual(first['version_id'], second['version_id'])
        from app.services import authoring_record_batch_service as batch
        with self.connection() as conn:
            versions = conn.execute('SELECT * FROM skill_versions WHERE skill_id=%s', (first['skill_id'],)).fetchall()
            self.assertEqual(len(versions), 2)
            published = [v for v in versions if v['is_published']]
            self.assertEqual([v['skill_version_id'] for v in published], [second['version_id']])
            self.assertEqual(batch.generated_record_batch_child(conn, published[0])['skill_version_id'], v2)
            old = next(v for v in versions if v['skill_version_id'] == first['version_id'])
            self.assertEqual(batch.generated_record_batch_child(conn, old)['skill_version_id'], self.svid)
            wrappers = batch.record_batch_wrapper_versions(conn, skill_id=self.sid)
            self.assertEqual(len(wrappers), 1)
            self.assertEqual(wrappers[0]['visibility_scope'], 'system')
        again = self.publish_next_single(v2)['record_batch_entry']
        self.assertEqual(again, second)

    def test_latest_author_edited_draft_is_preserved_with_warning(self):
        self.publish_for_batch()
        first = self.publish_next_single(self.svid)['record_batch_entry']
        v2 = self.new_single_version()
        with self.connection() as conn:
            baseline = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (first['version_id'],))
            graph = json.loads(baseline['compiled_dsl_json'])
            graph['nodes'][2]['config']['fields'][0]['key'] = 'author_reports'
            edited = skills.create_skill_version(conn, first['skill_id'], dict(
                version_label='author-edit', runtime_mode='workflow', workflow_definition=graph,
                input_schema=json.loads(baseline['input_schema_json']),
                output_schema=json.loads(baseline['output_schema_json'])),
                caller_is_admin=True, caller_user_id=self.owner)
        for published in (False, True):
            with self.subTest(published=published):
                with self.connection() as conn:
                    if published:
                        # Synthetic author's publish proof: check both an edited
                        # draft and an edited published head without model calls.
                        conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_id=%s', (first['skill_id'],))
                        conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s', (edited,))
                    before = conn.execute('SELECT * FROM skill_versions WHERE skill_id=%s ORDER BY skill_version_id', (first['skill_id'],)).fetchall()
                data = self.publish_next_single(v2)
                self.assertIn('已由作者修改', data['record_batch_message'])
                self.assertEqual(data['record_batch_entry']['version_id'], edited)
                with self.connection() as conn:
                    after = conn.execute('SELECT * FROM skill_versions WHERE skill_id=%s ORDER BY skill_version_id', (first['skill_id'],)).fetchall()
                    self.assertEqual(before, after)
                    self.assertEqual(fetch_one(conn, 'SELECT count(*) AS n FROM skills WHERE owner_user_id=%s', (self.owner,))['n'], 2)

    def test_v2_publish_failure_retries_same_revised_wrapper_draft(self):
        self.publish_for_batch()
        first = self.publish_next_single(self.svid)['record_batch_entry']
        v2 = self.new_single_version()
        real = skills.publish_version
        def reject_wrapper(conn, sid, vid, note, **kwargs):
            if kwargs.get('record_batch_follow_single_version_id'):
                raise ValueError('synthetic wrapper rejection')
            return real(conn, sid, vid, note, **kwargs)
        with patch.object(skills, 'publish_version', side_effect=reject_wrapper):
            failed = self.publish_next_single(v2)
        draft = failed['record_batch_entry']
        self.assertEqual(draft['skill_id'], first['skill_id'])
        self.assertIn('暂未发布', failed['record_batch_message'])
        retry = self.publish_next_single(v2)
        self.assertEqual(retry['record_batch_entry'], draft)
        with self.connection() as conn:
            self.assertEqual(fetch_one(conn, 'SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s', (draft['skill_id'],))['n'], 2)

    def test_duplicate_repair_archives_only_old_shell_and_is_idempotent(self):
        from app.services import authoring_record_batch_service as batch
        from scripts.ops.repair_duplicate_record_batch_wrappers import scan, repair
        self.publish_for_batch()
        first = self.publish_next_single(self.svid)['record_batch_entry']
        v2 = self.new_single_version()
        # Reproduce the old publisher's missing history lookup in the test DB.
        with patch.object(batch, 'record_batch_wrapper_versions', return_value=[]):
            second = self.publish_next_single(v2)['record_batch_entry']
        self.assertNotEqual(first['skill_id'], second['skill_id'])
        with self.connection() as conn:
            before = conn.execute('SELECT skill_version_id FROM skill_versions ORDER BY skill_version_id').fetchall()
            plan = scan(conn, self.sid)
            self.assertEqual(plan[0]['keep']['skill_id'], second['skill_id'])
            self.assertEqual([w['skill_id'] for w in plan[0]['archive']], [first['skill_id']])
            self.assertEqual(fetch_one(conn, 'SELECT status FROM skills WHERE skill_id=%s', (first['skill_id'],))['status'], 'published')
            with conn.transaction(force_rollback=True):
                graph = json.loads(fetch_one(conn, 'SELECT compiled_dsl_json FROM skill_versions WHERE skill_version_id=%s',
                    (first['version_id'],))['compiled_dsl_json'])
                graph['nodes'][2]['config']['fields'][0]['key'] = 'author_reports'
                conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s', (dumps_json(graph), first['version_id']))
                protected = scan(conn, self.sid)[0]
                self.assertEqual(protected['archive'], [])
                self.assertEqual(protected['skipped'][0]['reason'], 'author_edited_or_not_generated')
            self.assertEqual(repair(conn, self.sid), plan)
            old = fetch_one(conn, 'SELECT * FROM skills WHERE skill_id=%s', (first['skill_id'],))
            self.assertEqual(old['status'], 'archived')
            self.assertTrue(old['archived_at'])
            self.assertTrue(old['archived_reason'])
            self.assertEqual(old['replaced_by_skill_id'], second['skill_id'])
            self.assertEqual(scan(conn, self.sid), [])
            self.assertEqual(repair(conn, self.sid), [])
            self.assertEqual(before, conn.execute('SELECT skill_version_id FROM skill_versions ORDER BY skill_version_id').fetchall())

    def test_dangling_entry_from_an_older_version_creates_first_real_wrapper(self):
        self.publish_for_batch()
        path = f'/api/v1/skills/{self.sid}/versions/{self.svid}/record-batch-draft'
        with self.connection() as conn:
            skills.publish_version(conn, self.sid, self.svid, None, user_id=self.other, is_admin=True)
            # A later version created without authoring_meta inherits the previous version's entry.
            inherited = dict(skill_id='old-batch', version_id='old-batch-version', single_version_id='older-single')
            conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
                         (json.dumps({'record_batch_entry': inherited}), self.svid))
        response = self.client(role='admin').post(path)
        self.assertEqual(response.status_code, 200)
        entry = response.json()['data']['record_batch_entry']
        self.assertEqual(entry['single_version_id'], self.svid)
        self.assertNotEqual(entry['skill_id'], 'old-batch')

    def test_retry_supports_previously_published_versions_and_checks_acl_and_version(self):
        self.publish_for_batch()
        path = f'/api/v1/skills/{self.sid}/versions/{self.svid}/record-batch-draft'
        self.assertEqual(self.client(self.other).post(path).status_code, 403)
        self.assertEqual(self.client(role='viewer').post(path).status_code, 403)
        self.assertEqual(self.client(role='admin').post(path).status_code, 422)
        self.assertEqual(self.client(role='admin').post(path.replace(self.svid, 'missing')).status_code, 404)
        # Internal publication represents an older capability with no batch link.
        with self.connection() as conn:
            skills.publish_version(conn, self.sid, self.svid, None, user_id=self.other, is_admin=True)
            meta = json.loads(fetch_one(conn, 'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s', (self.svid,))['authoring_meta_json'])
            self.assertNotIn('record_batch_entry', meta)
        response = self.client(role='admin').post(path)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['data']['record_batch_entry'])
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET input_schema_json='{}' WHERE skill_version_id=%s", (self.svid,))
        self.assertEqual(self.client(role='admin').post(path).status_code, 422)

    def test_member_owned_before_acceptance_publishes_single_and_explains_batch_gate(self):
        self.publish_for_batch(admin_owner=False)
        response = self.client().post(f'/api/v1/skills/{self.sid}/publish', json={'version_id': self.svid})
        self.assertEqual(response.status_code, 200)
        data = response.json()['data']
        self.assertEqual(data['status'], 'published')
        expected = '病历批量输入尚在验收中，验收通过后可生成批量草稿'
        self.assertIsNone(data['record_batch_entry'])
        self.assertIn(expected, data['record_batch_message'])
        self.assertNotIn('workflow_input_unavailable', data['record_batch_message'])
        path = f'/api/v1/skills/{self.sid}/versions/{self.svid}/record-batch-draft'
        # An admin retry does not replace the member owner's catalog identity.
        for client in (self.client(), self.client(self.other, 'admin')):
            retried = client.post(path)
            self.assertEqual(retried.status_code, 200)
            self.assertIsNone(retried.json()['data']['record_batch_entry'])
            self.assertIn(expected, retried.json()['data']['record_batch_message'])
        with self.connection() as conn:
            row = fetch_one(conn, 'SELECT is_published,authoring_meta_json FROM skill_versions WHERE skill_version_id=%s', (self.svid,))
            self.assertEqual(row['is_published'], 1)
            self.assertNotIn('record_batch_entry', json.loads(row['authoring_meta_json']))
            self.assertEqual(fetch_one(conn, 'SELECT count(*) AS n FROM skills WHERE owner_user_id=%s', (self.owner,))['n'], 1)
