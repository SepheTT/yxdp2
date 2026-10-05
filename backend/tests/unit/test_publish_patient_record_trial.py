"""S5 real-PG gate/ACL tests. Remote call rows are fixtures, never model calls."""
from tests.support import test_env  # noqa: F401
import json
import uuid
import unittest
from unittest.mock import patch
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
            self.run_id=self.launch(conn,True)
            conn.execute("UPDATE general_runs SET run_purpose='studio_eval' WHERE run_id=%s", (self.run_id,))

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
        from app.services.patient_record_models import MODEL, SKILL_RUN_TASK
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

    def test_restore_requires_valid_trial_and_seed_has_no_trial_proof(self):
        from app.services.skill_lifecycle_service import restore_skill
        from app.services.bootstrap import _ensure_sample_skill
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s",(self.svid,))
            conn.execute("UPDATE skills SET status='archived',archived_at='fixture' WHERE skill_id=%s",(self.sid,))
            with self.assertRaisesRegex(ValueError,'encounter_trial_run_required'):
                restore_skill(conn,self.sid)
            self.chain(conn)
            self.assertEqual(restore_skill(conn,self.sid)['status'],'published')
        with self.assertRaisesRegex(ValueError,'encounter_trial_run_required'):
            _ensure_sample_skill(None,now='fixture',skill_code='fixture',skill_name='fixture',
                skill_category='general',applicable_review_type='general',skill_scope='general',
                capability_type='general',execution_profile='general_flexible',clinical_intent='',logic_notes='',
                input_schema={'fields':[{'key':'record','type':'encounter','required':True}]},
                output_schema={},skill_config={},compiled_dsl={})

    def test_actual_verified_import_activation_requires_local_trial_chain(self):
        from app.services import skill_asset_import_service as imports
        from app.services.skill_package_service import create_skill_package
        from app.services.general_task_service import build_skill_version_snapshot
        with self.connection() as conn:
            package_id=create_skill_package(conn,owner_user_id=self.owner,source_type='fixture')
            contract=skills._refresh_launch_contract_for_publish({'execution_profile':'general_flexible'},self.version)
            conn.execute('UPDATE skill_versions SET package_id=%s,source_type=%s,launch_contract_json=%s WHERE skill_version_id=%s',
                (package_id,imports.SKILL_ASSET_IMPORT_SOURCE_CHANNEL,dumps_json(contract),self.svid))
            version=fetch_one(conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(self.svid,))
            conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
                (dumps_json(build_skill_version_snapshot(version)),self.run_id))
            receipt={'status':'installed','result_json':dumps_json({'skills':[{'skill_id':self.sid,'skill_version_id':self.svid}]})}
            with patch.object(imports,'_load_import_row',return_value=receipt), \
                 patch.object(imports,'_run_deep_agent_preflight',return_value=('ready',None)):
                with self.assertRaisesRegex(imports.SkillAssetImportError,'encounter_trial_run_required'):
                    imports.activate_verified_package_version(conn,import_id='fixture',skill_id=self.sid,version_id=self.svid)
                self.chain(conn)
                imports.activate_verified_package_version(conn,import_id='fixture',skill_id=self.sid,version_id=self.svid,activated_by=self.other)
            self.assertEqual(fetch_one(conn,'SELECT is_published FROM skill_versions WHERE skill_version_id=%s',(self.svid,))['is_published'],1)
