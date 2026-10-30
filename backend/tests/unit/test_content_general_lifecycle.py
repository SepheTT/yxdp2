"""PR4 public fixtures: host proofs and formal publication in isolated PostgreSQL.

Synthetic sealed runs exercise orchestration, not real-model migration accuracy.
"""
from tests.support import test_env  # noqa: F401
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import unittest
import uuid
from unittest.mock import patch, MagicMock

from app.core.database import fetch_one, fetch_all, dumps_json, loads_json
from app.services import content_deployment_service as service
from app.services.content_release_contract import ContentReleaseError
from app.services.common_result_exit_service import seal_submission
from tests.unit import test_content_general_install as install_fixtures


class GeneralLifecyclePGTests(unittest.TestCase):
    setUpClass = classmethod(install_fixtures.GeneralInstallPGTests.setUpClass.__func__)

    def start(self, batch=False):
        self.batch_required = batch
        self.payload = self.make_payload()
        self.source_skill = 'source-' + uuid.uuid4().hex
        self.payload['version']['input_schema'] = {'fields':[dict(key='input',type='text',label='Input',required=True)]}
        self.payload['version']['output_schema']['result_contract'] = {'kind':'text'}
        dep=self.upload();pre=self.preflight(dep);self.assertEqual(pre['status'],'preflight_passed',pre['blockers'])
        result=self.install(dep);self.assertEqual(result['status'],'validation_required',result)
        return dep, result

    def single(self, result):
        return next(i for i in result['items'] if i['family']=='general_skill')

    def batch(self, result):
        return next(i for i in result['items'] if i['family']=='general_workflow_v2')

    def proof(self, dep, item, parent=None, workflow=False):
        refs=item['target_refs'];run_id=str(uuid.uuid4())
        version=fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],))
        inputs=dict(input_text='Public input',input_files=[],options={})
        stamp=service.capture_content_release_run_proof(self.conn,version,inputs)
        snapshot=dict(content_release_proof=stamp)
        if workflow:
            from app.services.general_workflow_v2_service import build_workflow_v2_run_proof,workflow_v2_hashes
            definition=loads_json(version['compiled_dsl_json'],{})
            snapshot['workflow_v2_proof']=build_workflow_v2_run_proof(manifest=definition['frozen_dependencies'],
                hashes=workflow_v2_hashes(definition),run_purpose='studio_eval',external_write_test_mode='real',model_snapshot={'used':False})
        result=seal_submission(dict(output='Public result',trace={}),run_id=run_id,version=version,original_input='Public input')
        self.conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,
            inputs_json,skill_version_snapshot_json,output,agent_trace_json,run_purpose,created_at,ended_at,parent_run_id)
            VALUES(%s,%s,%s,'pr3-owner','Public input','success',%s,%s,%s,%s,'studio_eval','fixture','fixture',%s)''',
            (run_id,refs['skill_id'],refs['skill_version_id'],dumps_json(inputs),dumps_json(snapshot),result['output'],dumps_json(result['trace']),parent))
        if workflow:
            self.proof(dep,self.single(service.get_content_deployment(self.conn,dep)),parent=run_id)
        self.conn.commit();return run_id

    def validate(self, dep, item, run_id):
        result=service.validate_content_deployment_asset(self.conn,dep,asset_key=item['asset_key'],proof_run_id=run_id)
        self.conn.commit();return result

    def prepared(self):
        dep,result=self.start(batch=True);single=self.single(result)
        result=self.validate(dep,single,self.proof(dep,single));self.assertEqual(result['status'],'validation_required',result)
        result=service.prepare_general_batch(self.conn,dep)
        self.assertEqual(result['status'],'validation_required',result)
        self.assertIn('skill_version_id',self.batch(result)['target_refs'],result)
        return dep,result

    def ready(self):
        dep,result=self.prepared();batch=self.batch(result)
        result=self.validate(dep,batch,self.proof(dep,batch,workflow=True))
        self.assertEqual(result['status'],'ready_to_activate',result)
        return dep,result

    def test_single_formal_publish_receipt_and_replay(self):
        dep,result=self.start();single=self.single(result)
        result=self.validate(dep,single,self.proof(dep,single));self.assertEqual(result['status'],'ready_to_activate',result)
        result=service.activate_content_deployment(self.conn,dep);self.conn.commit()
        self.assertEqual(result['status'],'activated',result);self.assertEqual(result['receipt']['receipt_kind'],'activated')
        again=service.activate_content_deployment(self.conn,dep)
        self.assertEqual(again['receipt']['receipt_id'],result['receipt']['receipt_id'])
        self.assertFalse(service.get_content_write_fence(self.conn)['active'])

    def test_single_real_mock_stream_persists_launch_and_submission(self):
        dep,result=self.start();item=self.single(result);refs=item['target_refs']
        skill=fetch_one(self.conn,'SELECT * FROM skills WHERE skill_id=%s',(refs['skill_id'],))
        version=fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],))
        from app.services.skill_run_service import stream_skill_run
        async def consume():
            run_id,stream=await stream_skill_run(self.conn,skill,version,user_id='pr3-owner',is_admin=True,
                inputs={'input':'Public input'},run_purpose='studio_eval',lifecycle_enforcement='allow_non_active')
            async for _ in stream:pass
            return run_id
        run_id=asyncio.run(consume())
        row=fetch_one(self.conn,'SELECT * FROM general_runs WHERE run_id=%s',(run_id,))
        self.assertEqual(row['status'],'success',row)
        result=self.validate(dep,item,run_id);self.assertEqual(result['status'],'ready_to_activate',result)

    def test_single_publish_then_exact_nested_freeze_batch_publish(self):
        dep,result=self.ready();s=self.single(result);b=self.batch(result)
        definition=loads_json(fetch_one(self.conn,'SELECT compiled_dsl_json FROM skill_versions WHERE skill_version_id=%s',(b['target_refs']['skill_version_id'],))['compiled_dsl_json'],{})
        judge=definition['frozen_dependencies']['skills']['judge']
        self.assertEqual(judge['skill_version_id'],s['target_refs']['skill_version_id'])
        result=service.activate_content_deployment(self.conn,dep);self.conn.commit()
        self.assertEqual(result['status'],'activated',result)
        snapshot=loads_json(fetch_one(self.conn,'SELECT activation_snapshot_json FROM skill_asset_imports WHERE import_id=%s',(dep,))['activation_snapshot_json'],{})
        self.assertEqual(len(snapshot['publications']),2)
        # Published no-bundle content workflows close install staging. Also replay
        # the historical row shape through real fingerprint/dependency owners.
        from app.services.skill_runtime_policy import resolve_runtime_policy
        from app.services.capability_library_service import list_capability_library
        from app.services.skill_run_service import resolve_public_run_target
        version_id = b['target_refs']['skill_version_id']; skill_id = b['target_refs']['skill_id']
        version = fetch_one(self.conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (version_id,))
        self.assertEqual(version['bundle_status'], 'ready')
        self.assertIsNone(version['bundle_root_path']); self.assertTrue(version['snapshot_digest'])
        self.conn.execute("UPDATE skill_versions SET bundle_status='staging' WHERE skill_version_id=%s", (version_id,))
        subject = {'user_id':'pr3-owner','role':'admin'}
        decision = resolve_runtime_policy(self.conn, skill_id, user_id='pr3-owner', is_admin=True)
        self.assertTrue(decision['can_run']); self.assertEqual(decision['version_id'], version_id)
        cards = list_capability_library(self.conn, subject=subject, page_size=100)['items']
        # plan v2 A: a registered platform shell stays runnable but is not a card.
        self.assertNotIn(skill_id, [row['skill_id'] for row in cards])
        self.assertIn(s['target_refs']['skill_id'], [row['skill_id'] for row in cards])
        self.assertTrue(resolve_public_run_target(self.conn, skill_id, user_id='pr3-owner', is_admin=True)['can_run'])
        self.conn.execute("UPDATE skill_versions SET logic_notes='synthetic business drift' WHERE skill_version_id=%s", (version_id,))
        self.assertFalse(resolve_runtime_policy(self.conn, skill_id, user_id='pr3-owner', is_admin=True)['can_run'])


    def test_prepare_requires_validated_single_not_arbitrary_version(self):
        dep,result=self.start(batch=True)
        with self.assertRaisesRegex(ContentReleaseError,'single_validated_proof_required'):service.prepare_general_batch(self.conn,dep)
        self.assertFalse(service._published_versions(self.conn,self.single(result)['target_refs']['skill_id']))

    def test_batch_cannot_validate_before_prepare(self):
        dep,result=self.start(batch=True);result=self.validate(dep,self.batch(result),'source-run')
        self.assertEqual(result['error_code'],'general_batch_prepare_required')

    def test_prepare_replay_does_not_create_or_publish_twice(self):
        dep,result=self.prepared();before=self.batch(result)['target_refs']
        with patch('app.services.skill_service.publish_version',side_effect=AssertionError('repeat publish')):
            again=service.prepare_general_batch(self.conn,dep)
        self.assertEqual(self.batch(again)['target_refs'],before)

    def test_wrong_run_owner_version_status_or_purpose_rejected(self):
        for field,value in [('user_id','other'),('skill_version_id',None),('status','failed'),('run_purpose','production_review'),('ended_at',None)]:
            dep,result=self.start();item=self.single(result);run=self.proof(dep,item)
            self.conn.execute(f'UPDATE general_runs SET {field}=%s WHERE run_id=%s',(value,run));self.conn.commit()
            self.assertEqual(self.validate(dep,item,run)['error_code'],'general_saved_version_proof_mismatch')
            self.release_fence()

    def test_missing_run_missing_submission_fake_success_rejected(self):
        for bad in ('missing-run','missing-submission','tamper-output'):
            dep,result=self.start();item=self.single(result);run=self.proof(dep,item)
            if bad=='missing-run':run='not-found'
            elif bad=='missing-submission':self.conn.execute("UPDATE general_runs SET agent_trace_json='{}' WHERE run_id=%s",(run,))
            else:self.conn.execute("UPDATE general_runs SET output='fake success' WHERE run_id=%s",(run,))
            self.conn.commit();self.assertEqual(self.validate(dep,item,run)['status'],'validation_failed');self.release_fence()

    def test_source_proof_or_wrong_content_hash_rejected(self):
        for key,value in [('deployment_id','source'),('content_hash','source-hash')]:
            dep,result=self.start();item=self.single(result);run=self.proof(dep,item)
            row=fetch_one(self.conn,'SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(run,))
            snapshot=loads_json(row['skill_version_snapshot_json'],{});snapshot['content_release_proof'][key]=value
            self.conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',(dumps_json(snapshot),run));self.conn.commit()
            self.assertEqual(self.validate(dep,item,run)['error_code'],'general_saved_version_proof_content_mismatch');self.release_fence()

    def test_material_input_drift_rejected(self):
        dep,result=self.start();item=self.single(result);run=self.proof(dep,item)
        self.conn.execute("UPDATE general_runs SET inputs_json='{}' WHERE run_id=%s",(run,));self.conn.commit()
        self.assertEqual(self.validate(dep,item,run)['error_code'],'general_saved_version_proof_material_mismatch')

    def test_content_drift_after_proof_rejected(self):
        dep,result=self.start();item=self.single(result);run=self.proof(dep,item)
        self.conn.execute("UPDATE skill_versions SET logic_notes='changed' WHERE skill_version_id=%s",(item['target_refs']['skill_version_id'],));self.conn.commit()
        self.assertEqual(self.validate(dep,item,run)['error_code'],'general_skill_target_content_drift')

    def test_active_run_blocks_early_publication(self):
        dep,result=self.start(batch=True);single=self.single(result);run=self.proof(dep,single);self.validate(dep,single,run)
        self.conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s",(run,));self.conn.commit()
        with self.assertRaisesRegex(ContentReleaseError,'active_run'):service.prepare_general_batch(self.conn,dep)
        self.assertFalse(service._published_versions(self.conn,single['target_refs']['skill_id']))

    def test_publish_failure_rolls_back_keeps_fence_and_proof(self):
        dep,result=self.start(batch=True);single=self.single(result);self.validate(dep,single,self.proof(dep,single))
        from app.services.skill_service import publish_version
        def fail(*args,**kwargs):publish_version(*args,**kwargs);raise ValueError('transaction failure')
        with patch('app.services.skill_service.publish_version',side_effect=fail):failed=service.prepare_general_batch(self.conn,dep)
        self.assertEqual(failed['error_code'],'publish_failed',failed)
        self.assertFalse(service._published_versions(self.conn,single['target_refs']['skill_id']))
        self.assertTrue(service.get_content_write_fence(self.conn)['active'])
        self.assertEqual(self.single(failed)['status'],'validated')

    def test_publish_restriction_is_original_gate(self):
        dep,result=self.start(batch=True);single=self.single(result);self.validate(dep,single,self.proof(dep,single))
        with patch('app.services.skill_normalizer.publish_gate.validate_skill_publish',side_effect=ValueError('publish_restricted')):
            failed=service.prepare_general_batch(self.conn,dep)
        self.assertEqual(failed['error_code'],'publish_failed');self.assertIn('publish_restricted',failed['error_detail'])

    def test_batch_create_failure_partial_publish_resume(self):
        dep,result=self.start(batch=True);single=self.single(result);self.validate(dep,single,self.proof(dep,single))
        with patch('app.services.authoring_table_batch_service._materialize_content_release_batch',side_effect=ValueError('batch failure')):
            failed=service.prepare_general_batch(self.conn,dep)
        self.assertEqual(failed['error_code'],'batch_prepare_failed');self.assertEqual(self.single(failed)['target_refs']['publication']['stage'],'published')
        self.assertNotIn('activate',failed['allowed_actions']);self.assertTrue(service.get_content_write_fence(self.conn)['active'])
        with patch('app.services.skill_service.publish_version',side_effect=AssertionError('repeat publish')):
            result=service.prepare_general_batch(self.conn,dep)
        self.assertIn('skill_version_id',self.batch(result)['target_refs'],result)

    def test_pending_without_durable_publish_cannot_blind_retry(self):
        dep,result=self.start(batch=True);single=self.single(result);self.validate(dep,single,self.proof(dep,single))
        refs=single['target_refs'];refs['publication']=dict(stage='publish_pending',before=[],after=refs['skill_version_id'],
            deployment_id=dep,generation=result['job_generation'])
        service._save_general_refs(self.conn,dep,single,refs,result['job_generation']);self.conn.commit()
        with self.assertRaisesRegex(ContentReleaseError,'pending_reconciliation_required'):service.prepare_general_batch(self.conn,dep)

    def test_commit_after_publish_lost_response_reconciles(self):
        dep,result=self.start(batch=True);single=self.single(result);self.validate(dep,single,self.proof(dep,single))
        from app.services.skill_service import publish_version
        def lost(*args,**kwargs):publish_version(*args,**kwargs);self.conn.commit();raise RuntimeError('lost response')
        with patch('app.services.skill_service.publish_version',side_effect=lost):failed=service.prepare_general_batch(self.conn,dep)
        self.assertEqual(self.single(failed)['target_refs']['publication']['stage'],'published',failed)
        with patch('app.services.skill_service.publish_version',side_effect=AssertionError('repeat publish')):
            result=service.prepare_general_batch(self.conn,dep)
        self.assertIn('skill_version_id',self.batch(result)['target_refs'],result)

    def test_batch_failed_proof_keeps_partial_publish_without_receipt(self):
        dep,result=self.prepared();batch=self.batch(result);run=self.proof(dep,batch,workflow=True)
        self.conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s",(run,));self.conn.commit()
        result=self.validate(dep,batch,run);self.assertEqual(result['status'],'validation_failed')
        self.assertIsNone(result['receipt']);self.assertTrue(service.get_content_write_fence(self.conn)['active'])

    def test_batch_step_test_or_dependency_proof_hash_rejected(self):
        for field,value in [('test_scope','target_node'),('dependency_manifest_hash','stale')]:
            dep,result=self.prepared();batch=self.batch(result);run=self.proof(dep,batch,workflow=True)
            snapshot=loads_json(fetch_one(self.conn,'SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(run,))['skill_version_snapshot_json'],{})
            snapshot['workflow_v2_proof'][field]=value
            self.conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',(dumps_json(snapshot),run));self.conn.commit()
            self.assertEqual(self.validate(dep,batch,run)['error_code'],'workflow_v2_studio_eval_proof_hash_mismatch');self.release_fence()

    def test_wrong_child_version_rejected(self):
        dep,result=self.prepared();batch=self.batch(result);run=self.proof(dep,batch,workflow=True)
        self.conn.execute('UPDATE general_runs SET skill_version_id=NULL WHERE parent_run_id=%s',(run,));self.conn.commit()
        self.assertEqual(self.validate(dep,batch,run)['error_code'],'general_batch_child_proof_mismatch')

    def test_final_activation_failure_requires_restore_without_false_receipt(self):
        dep,result=self.ready()
        with patch('app.services.skill_service.publish_version',side_effect=ValueError('batch publish failed')):
            failed=service.activate_content_deployment(self.conn,dep)
        self.assertEqual(failed['status'],'restore_required',failed);self.assertIsNone(failed['receipt'])
        self.assertTrue(service.get_content_write_fence(self.conn)['active'])
        self.assertTrue(service._published_versions(self.conn,self.single(result)['target_refs']['skill_id']))

    def test_post_publish_dependency_drift_blocks_activation(self):
        dep,result=self.ready();single=self.single(result)
        self.conn.execute("UPDATE skill_versions SET logic_notes='drift' WHERE skill_version_id=%s",(single['target_refs']['skill_version_id'],));self.conn.commit()
        result=service.activate_content_deployment(self.conn,dep)
        self.assertEqual(result['status'],'restore_required');self.assertIsNone(result['receipt'])

    def test_new_baseline_restore_does_not_fabricate_receipt(self):
        dep,result=self.prepared()
        with self.assertRaisesRegex(ContentReleaseError,'backup_receipt_missing'):service.prepare_content_restore_handoff(self.conn,dep)
        self.conn.commit();result=service.get_content_deployment(self.conn,dep)
        self.assertIsNone(result['receipt']);self.assertTrue(service.get_content_write_fence(self.conn)['active'])


    def baseline_release(self):
        dep,result=self.ready();result=service.activate_content_deployment(self.conn,dep);self.conn.commit()
        self.assertEqual(result['status'],'activated',result)
        self.base=dict(desired_state_hash=result['desired_state_hash'],receipt_id=result['receipt']['receipt_id'])
        from app.services.content_release_contract import sha256_uri
        self.backup=dict(status='verified',target_environment_key=self.target,backup_id='fixture-backup',manifest_hash=sha256_uri(b'backup'),
            current_release_id=result['release_id'],current_desired_state_hash=result['desired_state_hash'],current_receipt_id=result['receipt']['receipt_id'])
        return dep,result

    def upgrade_prepared(self):
        _,old=self.baseline_release()
        self.payload['version']['logic_notes'] += '\nUpdated source instructions.'
        dep=self.upload(self.archive(based_on=self.base));pre=self.preflight(dep,self.backup);self.assertEqual(pre['status'],'preflight_passed',pre)
        result=self.install(dep);single=self.single(result);self.assertEqual(result['status'],'validation_required',result)
        self.validate(dep,single,self.proof(dep,single))
        result=service.prepare_general_batch(self.conn,dep);self.assertEqual(result['status'],'validation_required',result)
        self.assertIn('skill_version_id',self.batch(result)['target_refs'],result)
        return old,dep,result

    def test_managed_upgrade_reuses_skills_preserves_old_versions(self):
        old,dep,result=self.upgrade_prepared()
        for family in ('general_skill','general_workflow_v2'):
            before=next(i for i in old['items'] if i['family']==family)['target_refs']
            after=next(i for i in result['items'] if i['family']==family)['target_refs']
            self.assertEqual(after['skill_id'],before['skill_id']);self.assertNotEqual(after['skill_version_id'],before['skill_version_id'])
            self.assertTrue(fetch_one(self.conn,'SELECT 1 FROM skill_versions WHERE skill_version_id=%s',(before['skill_version_id'],)))
        batch=self.batch(result);result=self.validate(dep,batch,self.proof(dep,batch,workflow=True))
        result=service.activate_content_deployment(self.conn,dep);self.conn.commit();self.assertEqual(result['status'],'activated',result)

    def test_upgrade_failure_uses_formal_exact_rollback(self):
        old,dep,result=self.upgrade_prepared();batch=self.batch(result)
        self.validate(dep,batch,self.proof(dep,batch,workflow=True))
        from app.services.skill_service import rollback_skill
        with patch('app.services.skill_service.publish_version',side_effect=ValueError('final publish failed')),patch('app.services.skill_service.rollback_skill',wraps=rollback_skill) as rollback:
            result=service.activate_content_deployment(self.conn,dep)
        self.assertEqual(result['status'],'restore_required',result);self.assertEqual(rollback.call_count,1)
        previous=self.single(old)['target_refs']
        self.assertEqual(service._published_versions(self.conn,previous['skill_id'])[0]['skill_version_id'],previous['skill_version_id'])
        self.assertIsNone(result['receipt']);self.assertTrue(service.get_content_write_fence(self.conn)['active'])

    def test_rollback_gate_rejection_retains_actual_publish_and_handoff(self):
        old,dep,result=self.upgrade_prepared();batch=self.batch(result);self.validate(dep,batch,self.proof(dep,batch,workflow=True))
        with patch('app.services.skill_service.publish_version',side_effect=ValueError('final publish failed')),patch('app.services.skill_service.rollback_skill',side_effect=ValueError('original gate blocked')):
            result=service.activate_content_deployment(self.conn,dep)
        self.assertEqual(result['status'],'restore_required');self.assertEqual(service._published_versions(self.conn,self.single(result)['target_refs']['skill_id'])[0]['skill_version_id'],self.single(result)['target_refs']['skill_version_id'])
        path=service.prepare_content_restore_handoff(self.conn,dep);self.conn.commit()
        handoff=json.loads(path.read_text());self.assertEqual(handoff['to_receipt_id'],old['receipt']['receipt_id'])
        handoff['to_backup_id']='fake'
        with self.assertRaisesRegex(ContentReleaseError,'hash_mismatch'):
            service.reconcile_content_restore_evidence(self.conn,target_environment_key=self.target,handoff=handoff,backup_receipt=self.backup,restore_result={})

    def test_rollback_ambiguous_label_does_not_choose_version(self):
        old,dep,result=self.upgrade_prepared();before=self.single(old)['target_refs']
        current=self.single(result)['target_refs']
        label=service._published_versions(self.conn,current['skill_id'])[0]['version_label']
        self.conn.execute('UPDATE skill_versions SET version_label=%s WHERE skill_version_id=%s',(label,before['skill_version_id']));self.conn.commit()
        with patch('app.services.skill_service.rollback_skill',side_effect=AssertionError('ambiguous rollback')) as rollback:
            path=service.prepare_content_restore_handoff(self.conn,dep)
        self.conn.commit();rollback.assert_not_called();self.assertTrue(path.exists())

    def test_final_active_run_blocks_without_rollback(self):
        dep,result=self.ready();run=self.proof(dep,self.single(result))
        self.conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s",(run,));self.conn.commit()
        with patch('app.services.skill_service.rollback_skill',side_effect=AssertionError('active rollback')):
            with self.assertRaisesRegex(ContentReleaseError,'active_run'):service.activate_content_deployment(self.conn,dep)
        self.conn.rollback();self.assertEqual(service.get_content_deployment(self.conn,dep)['status'],'ready_to_activate')

    def test_batch_missing_child_submission_or_wrong_nested_judge(self):
        dep,result=self.prepared();batch=self.batch(result);run=self.proof(dep,batch,workflow=True)
        self.conn.execute("UPDATE general_runs SET agent_trace_json='{}' WHERE parent_run_id=%s",(run,));self.conn.commit()
        self.assertEqual(self.validate(dep,batch,run)['error_code'],'general_batch_child_submission_invalid')
        refs=batch['target_refs'];v=fetch_one(self.conn,'SELECT compiled_dsl_json FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],))
        definition=loads_json(v['compiled_dsl_json'],{});definition['frozen_dependencies']['skills']['judge']['skill_version_id']='source'
        self.conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s',(dumps_json(definition),refs['skill_version_id']));self.conn.commit()
        with self.assertRaisesRegex(ContentReleaseError,'frozen_judge_mismatch'):service._check_general_batch_target(self.conn,batch,refs)

    def test_material_file_bytes_drift_rejected(self):
        path=self.root/'input.txt';path.write_text('Public material');fid=uuid.uuid4().hex
        self.conn.execute("""INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,file_size_bytes,source_channel,created_at)
            VALUES(%s,'input.txt',%s,%s,'fixture',15,'library','fixture')""",(fid,str(path),fid));self.conn.commit()
        inputs=dict(input_text='input',input_files=[fid],options={})
        first=service._general_material_fingerprint(self.conn,inputs);path.write_text('Modified material')
        self.assertNotEqual(first,service._general_material_fingerprint(self.conn,inputs))

    def test_old_generation_cannot_save_new_stage(self):
        dep,result=self.prepared();single=self.single(result)
        with self.assertRaisesRegex(ContentReleaseError,'owner_lost'):
            service._save_general_refs(self.conn,dep,single,single['target_refs'],result['job_generation']-1)
        self.conn.rollback();self.assertEqual(self.single(service.get_content_deployment(self.conn,dep))['target_refs'],single['target_refs'])

    def test_single_replay_same_hash_reuses_batch_version(self):
        _,old=self.baseline_release()
        dep=self.upload(self.archive(based_on=self.base));self.assertEqual(self.preflight(dep,self.backup)['status'],'preflight_passed')
        result=self.install(dep);self.assertEqual(result['status'],'validation_required',result)
        single=self.single(result)
        old_proof=self.single(old)['proof_refs']['run_id']
        self.validate(dep,single,old_proof)
        with patch('app.services.skill_service.create_skill_version',side_effect=AssertionError('same hash new version')):
            result=service.prepare_general_batch(self.conn,dep)
        self.assertEqual(self.batch(result)['target_refs']['skill_version_id'],self.batch(old)['target_refs']['skill_version_id'])

    def test_activation_commit_lost_response_smoke_retry_receipt_once(self):
        dep,result=self.ready();original=service.retry_content_deployment_smoke
        calls=0
        def lost(*args):
            nonlocal calls
            calls+=1
            if calls==1:raise RuntimeError('lost response after activation commit')
            return original(*args)
        with patch.object(service,'retry_content_deployment_smoke',side_effect=lost):result=service.activate_content_deployment(self.conn,dep)
        self.conn.commit();self.assertEqual(result['status'],'activated',result);self.assertEqual(calls,2)
        again=service.retry_content_deployment_smoke(self.conn,dep);self.assertEqual(again['receipt']['receipt_id'],result['receipt']['receipt_id'])

    def test_degraded_smoke_keeps_fence_and_retry_completes(self):
        dep,result=self.ready()
        with patch.object(service,'_post_activation_smoke',return_value={'status':'failed','checks':[]}):result=service.activate_content_deployment(self.conn,dep)
        self.conn.commit();self.assertEqual(result['status'],'activated_degraded');self.assertIsNone(result['receipt'])
        self.assertTrue(service.get_content_write_fence(self.conn)['active'])
        result=service.retry_content_deployment_smoke(self.conn,dep);self.conn.commit();self.assertEqual(result['status'],'activated',result)

    def test_real_mock_full_table_preview_child_identity(self):
        dep,result=self.prepared();batch=self.batch(result);refs=batch['target_refs']
        path=self.root/'public.csv';path.write_text('组,值\nx,1\nx,2\ny,3\n',encoding='utf-8');fid=uuid.uuid4().hex
        from app.services.content_release_contract import sha256_file
        self.conn.execute("""INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,file_size_bytes,source_channel,owner_user_id,visibility_scope,created_at)
            VALUES(%s,'public.csv',%s,%s,%s,%s,'library','pr3-owner','user','fixture')""",(fid,str(path),fid,sha256_file(path),path.stat().st_size));self.conn.commit()
        mapping=dict(sheet='CSV',header_rows=[1],data_start_row=2,column_mapping={'组':'A','值':'B'},group_key_field='组',mapping_version='user-table-coordinates/v1')
        from app.services.table_review_entry_service import preview
        prepared=preview(self.conn,file_id=fid,mapping=mapping,user_id='pr3-owner',generic=True);self.assertTrue(prepared['ready'])
        from app.services.skill_run_service import stream_skill_run
        skill=fetch_one(self.conn,'SELECT * FROM skills WHERE skill_id=%s',(refs['skill_id'],))
        version=fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],))
        async def consume():
            run_id,stream=await stream_skill_run(self.conn,skill,version,user_id='pr3-owner',is_admin=True,
                inputs={'file':fid,'mapping':json.dumps(mapping)},input_files=[fid],runtime_options={'table_material_hash':prepared['material_hash']},
                run_purpose='studio_eval',lifecycle_enforcement='allow_non_active')
            async for _ in stream:pass
            return run_id
        # Only model text is synthetic. Compiler, coordinator, table prep, child
        # dispatch, host submission and persisted full-workflow proof are real.
        with patch('app.services.general_task_service._execute_default',return_value={'output':'总体结论：需人工\n逐项理由：合成资料需人工核实','status':'success','trace':{}}):
            run=asyncio.run(consume())
        parent=fetch_one(self.conn,'SELECT * FROM general_runs WHERE run_id=%s',(run,));self.assertEqual(parent['status'],'success',parent['error_text'])
        children=fetch_all(self.conn,'SELECT * FROM general_runs WHERE parent_run_id=%s',(run,));self.assertEqual(len(children),2)
        self.assertTrue(all(c['skill_version_id']==self.single(result)['target_refs']['skill_version_id'] for c in children))
        result=self.validate(dep,batch,run);self.assertEqual(result['status'],'ready_to_activate',result)


    def test_reused_knowledge_remains_intact_when_final_publish_fails(self):
        self.batch_required=True
        self.payload['version']['input_schema']={'fields':[dict(key='input',type='text',label='Input',required=True)]}
        self.payload['version']['output_schema']['result_contract']={'kind':'text'}
        metadata=self.knowledge();file,doc=self.existing_document(metadata)
        before=fetch_one(self.conn,'SELECT * FROM kb_documents WHERE doc_id=%s',(doc['doc_id'],))
        dep=self.upload();self.assertEqual(self.preflight(dep)['status'],'preflight_passed');self.install(dep)
        with patch('app.services.document_retrieval_gateway.search',return_value=type('Bundle',(),dict(candidates=[{'doc_id':doc['doc_id']}],trace={'retrieval_status':'complete'},receipt={}))()):
            result=service.reconcile_content_deployment(self.conn,dep,generation=1)
        self.assertEqual(result['status'],'validation_required',result)
        item=self.single(result);self.validate(dep,item,self.proof(dep,item))
        result=service.prepare_general_batch(self.conn,dep);self.assertEqual(result['status'],'validation_required',result)
        batch=self.batch(result);self.validate(dep,batch,self.proof(dep,batch,workflow=True))
        with patch('app.services.skill_service.publish_version',side_effect=ValueError('failed final activation')):failed=service.activate_content_deployment(self.conn,dep)
        self.assertEqual(failed['status'],'restore_required');self.assertEqual(before,fetch_one(self.conn,'SELECT * FROM kb_documents WHERE doc_id=%s',(doc['doc_id'],)))
        self.assertTrue(Path(file['stored_path']).exists());self.assertTrue(service.get_content_write_fence(self.conn)['active'])

    def test_restore_matching_evidence_still_requires_live_smoke(self):
        old,dep,result=self.upgrade_prepared()
        with patch('app.services.skill_service.rollback_skill',side_effect=ValueError('gate blocked')):
            path=service.prepare_content_restore_handoff(self.conn,dep)
        self.conn.commit();handoff=json.loads(path.read_text())
        backup=dict(self.backup,schema_version='yxdp2_content_backup_receipt/v1')
        backup['receipt_hash']=service._evidence_hash(backup,'receipt_hash')
        restored=dict(schema_version='yxdp2_restore_result/v1',status='success',backup_id=backup['backup_id'],
            target_environment_key=self.target,handoff_hash=handoff['handoff_hash'],backup_manifest_hash=backup['manifest_hash'])
        restored['restore_result_hash']=service._evidence_hash(restored,'restore_result_hash')
        with self.assertRaisesRegex(ContentReleaseError,'restored_state_smoke_failed'):
            service.reconcile_content_restore_evidence(self.conn,target_environment_key=self.target,handoff=handoff,backup_receipt=backup,restore_result=restored)
        self.assertTrue(service.get_content_write_fence(self.conn)['active'])


    def test_reconcile_failure_after_single_publish_keeps_fence_and_stage(self):
        dep,result=self.prepared();single=self.single(result)
        self.assertTrue(service._mark_content_install_failed(self.conn,dep,ContentReleaseError('content_kb_probe_failed'),
            expected_generation=result['job_generation'],expected_statuses=frozenset({'validation_required'})))
        self.conn.commit();failed=service.get_content_deployment(self.conn,dep)
        self.assertEqual(failed['status'],'validation_failed');self.assertNotIn('install',failed['allowed_actions'])
        self.assertTrue(service.get_content_write_fence(self.conn)['active'])
        self.assertEqual(self.single(failed)['target_refs']['publication'],single['target_refs']['publication'])


# Reuse only fixture builders, without rediscovering the PR3 tests in this group.
for name,value in install_fixtures.GeneralInstallPGTests.__dict__.items():
    if not name.startswith('test_') and name not in {'setUpClass','__module__','__doc__'} and callable(value):
        setattr(GeneralLifecyclePGTests,name,value)


class GeneralLifecycleUnitTests(unittest.TestCase):
    def test_new_capability_and_admin_action(self):
        from app.services.general_skill_release_codec import GENERAL_SKILL_CAPABILITY
        self.assertIn(GENERAL_SKILL_CAPABILITY,service.CONTENT_RELEASE_SCHEMA_CAPABILITIES)
        from app.api.v1.skill_assets import router
        self.assertTrue(any(r.path.endswith('/prepare-batch') for r in router.routes))

    def test_material_prepare_exact_allowlist(self):
        from app.main import _content_maintenance_mutation_allowed as allowed
        for path in ('inspect','preview'):self.assertTrue(allowed('/api/v1/skill-runs/table-review/'+path))
        for path in ('start','cancel','anything'):self.assertFalse(allowed('/api/v1/skill-runs/table-review/'+path))

    def test_non_release_launch_remains_unmodified(self):
        conn=MagicMock();self.assertIsNone(service.capture_content_release_run_proof(conn,{},{}));conn.execute.assert_not_called()

    def test_deep_runtime_not_ready_rejected(self):
        with patch.object(service,'_general_target_payload',return_value={}),patch('app.services.general_skill_release_codec.general_skill_content_hash',return_value='hash'),patch.object(service,'fetch_one',return_value=dict(is_published=1,runtime_mode='deep_agent',runtime_status='failed')):
            with self.assertRaisesRegex(ContentReleaseError,'not_ready'):service._check_general_target(None,dict(content_hash='hash'),dict(content_projection_hash='hash',skill_version_id='version'),published=True)

    def test_false_restore_evidence_rejected(self):
        with self.assertRaisesRegex(ContentReleaseError,'restore_'):
            service.reconcile_content_restore_evidence(None,target_environment_key=service.get_settings().content_environment_key,
                handoff={'schema_version':'yxdp2_content_restore_handoff/v1'},backup_receipt={},restore_result={})
