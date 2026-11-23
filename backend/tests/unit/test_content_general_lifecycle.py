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

    def formal_reference(self, title):
        from app.services.content_release_contract import canonical_json_bytes, sha256_uri
        metadata=self.knowledge(data=(title+self.target).encode(),title=title)
        metadata['doc_type']='guideline'
        asset,files,_=self.documents[-1]
        files[asset['payload_prefix']+'/asset.json']=canonical_json_bytes(metadata)
        asset['content_hash']=sha256_uri(canonical_json_bytes(metadata)+b'\n'+files[asset['payload_prefix']+'/original.txt'])
        self.payload['dependencies'][-1]['content_hash']=asset['content_hash']
        self.payload['bindings'][-1]['enabled']=True

    def ready_reference_documents(self, dep):
        # Simulate completed ingest/probe, never a model or an indexing worker.
        result=service.get_content_deployment(self.conn,dep)
        for item in result['items']:
            if item['family']=='uploaded_knowledge':
                self.conn.execute("UPDATE kb_documents SET index_status='success',is_searchable=true,availability_state='ready' WHERE doc_id=%s",(item['target_refs']['kb_doc_id'],))
                self.conn.execute("UPDATE content_deployment_items SET status='validated' WHERE import_id=%s AND asset_key=%s",(dep,item['asset_key']))
        self.conn.execute("UPDATE skill_asset_imports SET status='validation_required' WHERE import_id=%s",(dep,));self.conn.commit()
        return service.get_content_deployment(self.conn,dep)

    def reference_upgrade(self, *, legacy=False):
        self.payload=self.make_payload(deep=True)
        from app.services.general_authoring_service import _new_deep_agent_policy
        self.payload['version']['agent_policy']=_new_deep_agent_policy({'execution_protocol':'tool_runtime_v1','output_schema':{'result_contract':{'kind':'text'}}})
        self.payload['version']['input_schema']={'fields':[dict(key='input',type='text',required=True)]}
        self.payload['version']['output_schema']['result_contract']={'kind':'text'}
        self.bundle={'SKILL.md':b'# Public tool skill'}
        self.formal_reference('Reference A')
        dep=self.upload();self.assertEqual(self.preflight(dep)['status'],'preflight_passed')
        self.install(dep);result=self.ready_reference_documents(dep);single=self.single(result)
        result=self.validate(dep,single,self.proof(dep,single));self.assertEqual(result['status'],'ready_to_activate',result)
        old=service.activate_content_deployment(self.conn,dep);self.conn.commit();self.assertEqual(old['status'],'activated',old)
        before=self.single(old)['target_refs']
        if legacy:
            from app.services.skill_reference_scope_service import meta
            version=fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(before['skill_version_id'],))
            value=meta(version);value.pop('reference_basis');value.pop('published_reference_basis')
            self.conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',(dumps_json(value),before['skill_version_id']));self.conn.commit()
        self.base=dict(desired_state_hash=old['desired_state_hash'],receipt_id=old['receipt']['receipt_id'])
        from app.services.content_release_contract import sha256_uri
        self.backup=dict(status='verified',target_environment_key=self.target,backup_id='fixture-backup',manifest_hash=sha256_uri(b'backup'),
            current_release_id=old['release_id'],current_desired_state_hash=old['desired_state_hash'],current_receipt_id=old['receipt']['receipt_id'])
        self.payload['bindings'][0]['enabled']=False
        self.formal_reference('Reference B')
        dep=self.upload(self.archive(based_on=self.base));pre=self.preflight(dep,self.backup)
        self.assertEqual(pre['status'],'preflight_passed',pre)
        result=self.install(dep);self.assertEqual(result['status'],'indexing',result)
        return old,dep,self.ready_reference_documents(dep)

    def test_reference_upgrade_maps_target_ids_trials_B_keeps_A_until_publish(self):
        from app.services import skill_reference_scope_service as references
        old,dep,result=self.reference_upgrade()
        before=self.single(old)['target_refs'];single=self.single(result);refs=single['target_refs']
        self.assertEqual(before['skill_id'],refs['skill_id'])
        live=references.current(self.conn,refs['skill_id'])
        self.assertEqual([m['doc_id'] for m in live if m['enabled']],list(before['document_map'].values()))
        run=self.proof(dep,single)
        candidate=references.candidate(fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],)))
        docs=references.trial_doc_ids(self.conn,run_id=run,user_id='pr3-owner')
        self.assertEqual(docs,[m['doc_id'] for m in candidate['members'] if m['enabled']])
        self.assertTrue(all(d in refs['document_map'].values() for d in docs))
        # A successful run alone, and a mismatched reviewed range, both fail.
        failed=service.validate_content_deployment_asset(self.conn,dep,asset_key=single['asset_key'],proof_run_id=run,actor_user_id='pr3-owner')
        self.assertEqual(failed['error_code'],'general_saved_version_result_confirmation_required')
        failed=service.validate_content_deployment_asset(self.conn,dep,asset_key=single['asset_key'],proof_run_id=run,
            actor_user_id='pr3-owner',result_correct=True,reviewed_version_id=refs['skill_version_id'],reviewed_basis_hash='old-range')
        self.assertEqual(failed['error_code'],'general_saved_version_result_confirmation_required')
        result=self.validate(dep,single,run);self.assertEqual(result['status'],'ready_to_activate',result)
        self.assertEqual(references.current(self.conn,refs['skill_id']),live)
        result=service.activate_content_deployment(self.conn,dep);self.conn.commit();self.assertEqual(result['status'],'activated',result)
        self.assertEqual([m['doc_id'] for m in references.current(self.conn,refs['skill_id']) if m['enabled']],docs)

    def test_content_restore_anchor_recovers_legacy_A_without_writing_old_metadata(self):
        from app.services import skill_reference_scope_service as references
        from app.services.skill_service import publish_version
        old,dep,result=self.reference_upgrade(legacy=True)
        before=self.single(old)['target_refs'];single=self.single(result);refs=single['target_refs']
        run=self.proof(dep,single);self.validate(dep,single,run)
        version=fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],))
        row=service._load_deployment(self.conn,dep,lock=True)
        refs['publication']=dict(stage='published',before=service._published_versions(self.conn,refs['skill_id']),after=refs['skill_version_id'],
            deployment_id=dep,generation=row['job_generation'],after_reference_hash=references.candidate(version)['hash'])
        publish_version(self.conn,refs['skill_id'],refs['skill_version_id'],None,user_id='pr3-owner',is_admin=True)
        service._save_general_refs(self.conn,dep,single,refs,row['job_generation']);self.conn.commit()
        service._rollback_general_publications(self.conn,row);self.conn.commit()
        self.assertEqual(service._published_versions(self.conn,refs['skill_id'])[0]['skill_version_id'],before['skill_version_id'])
        self.assertEqual([m['doc_id'] for m in references.current(self.conn,refs['skill_id']) if m['enabled']],list(before['document_map'].values()))
        original=fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(before['skill_version_id'],))
        self.assertNotIn('published_reference_basis',references.meta(original))

    def test_imported_rule_package_requires_target_result_review_and_exact_basis_proof(self):
        from app.schemas.authoring_form import AuthoringFormInput, DecisionConfirmation
        from app.services import decision_rules_lifecycle as lifecycle
        from app.services.decision_rules import rules_hash
        from app.services.decision_runtime_service import DecisionSession
        from app.services.common_result_exit_service import submit_result
        from app.services.general_authoring_service import _new_deep_agent_policy
        from tests.unit.test_decision_rules import a_facts
        rule=json.loads((Path(__file__).resolve().parents[1]/'fixtures/decision_rules/a_drug_selection.json').read_text())
        form=AuthoringFormInput(decision=rule)
        form.decision_chapter_reviews={c['id']:c['content_hash'] for c in lifecycle.chapters(form)}
        form.decision_confirmation=DecisionConfirmation(rules_hash=rules_hash(rule),questions_hash=lifecycle.questions_hash([]),confirmed_by='source-author',confirmed_at='test')
        self.payload=self.make_payload(deep=True)
        spec=dict(output_schema={'result_contract':{'kind':'text'}},input_schema={'fields':[dict(key='input',type='text')]},bundle_files=[])
        lifecycle.compile_rules(form,spec)
        self.payload['version'].update(output_schema=spec['output_schema'],input_schema=spec['input_schema'],agent_policy=_new_deep_agent_policy({'execution_protocol':'tool_runtime_v1','output_schema':spec['output_schema']}))
        self.payload['version']['authoring_meta']['form_source']={'assembler_version':'test','decision_authoring':lifecycle.authoring_proof(form)}
        self.payload['version']['output_schema']['skill_meta']={'declared_patterns':[]}
        self.payload['version']['authoring_bundle']['authoring_meta']=deepcopy(self.payload['version']['authoring_meta'])
        self.bundle={'SKILL.md':b'# Public rules',lifecycle.RULE_PATH:spec['bundle_files'][0]['content'].encode()}
        from app.services.content_release_contract import canonical_json_bytes
        self.bundle['skill.pkg.json']=canonical_json_bytes({'output_schema':spec['output_schema']})
        dep=self.upload();self.assertEqual(self.preflight(dep)['status'],'preflight_passed')
        result=self.install(dep);self.assertEqual(result['status'],'validation_required',result.get('error_detail'))
        single=self.single(result);refs=single['target_refs']
        run=self.proof(dep,single)
        version=fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],))
        session=DecisionSession(version,run_id=run,original_text='Public input')
        facts=a_facts()
        for fact in facts.values():fact['sources']=[dict(source_ref='run_input')]
        session.submit(dict(inputs=facts))
        host=submit_result(dict(output='Public result'),version=version,original_input='Public input',run_id=run,decision_session=session)
        self.conn.execute('UPDATE general_runs SET output=%s,output_object_json=%s,agent_trace_json=%s,trace_json=%s WHERE run_id=%s',
            (host['output'],dumps_json(host['output_object']),dumps_json(host['trace']),dumps_json(host['trace']),run));self.conn.commit()
        self.assertFalse(lifecycle.publish_gate(self.conn,version)['ready'])
        result=self.validate(dep,single,run);self.assertEqual(result['status'],'ready_to_activate',result)
        self.assertTrue(lifecycle.publish_gate(self.conn,version)['ready'])
        result=service.activate_content_deployment(self.conn,dep);self.conn.commit();self.assertEqual(result['status'],'activated',result)

    def batch(self, result):
        return next(i for i in result['items'] if i['family']=='general_workflow_v2')

    def proof(self, dep, item, parent=None, workflow=False):
        refs=item['target_refs'];run_id=str(uuid.uuid4())
        version=fetch_one(self.conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(refs['skill_version_id'],))
        from app.services.skill_reference_scope_service import candidate, freeze
        options = {}
        basis = candidate(version)
        if basis is not None:
            docs, _ = freeze(self.conn, skill_id=refs['skill_id'], version=version, user_id='pr3-owner', is_admin=True,
                run_purpose='studio_eval', options=options, run_id=run_id)
            options['kb_scope'] = dict(doc_ids=docs, collection_ids=[])
        inputs=dict(input_text='Public input',input_files=[],options=options)
        stamp=service.capture_content_release_run_proof(self.conn,version,inputs)
        snapshot=dict(content_release_proof=stamp)
        if basis is not None:
            snapshot['reference_basis_hash'] = candidate(version)['hash']
        if workflow:
            from app.services.general_workflow_v2_service import build_workflow_v2_run_proof,workflow_v2_hashes
            definition=loads_json(version['compiled_dsl_json'],{})
            snapshot['workflow_v2_proof']=build_workflow_v2_run_proof(manifest=definition['frozen_dependencies'],
                hashes=workflow_v2_hashes(definition),run_purpose='studio_eval',external_write_test_mode='real',model_snapshot={'used':False})
        result=seal_submission(dict(output='Public result',trace={}),run_id=run_id,version=version,original_input='Public input')
        self.conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,
            inputs_json,skill_version_snapshot_json,output,agent_trace_json,options_json,run_purpose,created_at,ended_at,parent_run_id)
            VALUES(%s,%s,%s,'pr3-owner','Public input','success',%s,%s,%s,%s,%s,'studio_eval','fixture','fixture',%s)''',
            (run_id,refs['skill_id'],refs['skill_version_id'],dumps_json(inputs),dumps_json(snapshot),result['output'],dumps_json(result['trace']),dumps_json(options),parent))
        if workflow:
            self.proof(dep,self.single(service.get_content_deployment(self.conn,dep)),parent=run_id)
        self.conn.commit();return run_id

    def validate(self, dep, item, run_id):
        from app.services.skill_reference_scope_service import candidate
        version = fetch_one(self.conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (item['target_refs'].get('skill_version_id'),))
        basis = candidate(version or {})
        result=service.validate_content_deployment_asset(self.conn,dep,asset_key=item['asset_key'],proof_run_id=run_id,
            actor_user_id='pr3-owner', result_correct=True, reviewed_version_id=item['target_refs'].get('skill_version_id'), reviewed_basis_hash=(basis or {}).get('hash'))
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
        current = service.get_current_content_release(self.conn, self.target)
        self.assertEqual(current["status"], "confirmed")
        self.assertEqual(current["release"]["release_id"], result["release_id"])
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
        changing = service.get_current_content_release(self.conn, self.target)
        self.assertEqual(changing["status"], "changing")
        self.assertEqual(changing["last_confirmed_release"]["release_id"], old["release_id"])
        with patch('app.services.skill_service.publish_version',side_effect=ValueError('final publish failed')),patch('app.services.skill_service.rollback_skill',side_effect=ValueError('original gate blocked')):
            result=service.activate_content_deployment(self.conn,dep)
        self.assertEqual(result['status'],'restore_required');self.assertEqual(service._published_versions(self.conn,self.single(result)['target_refs']['skill_id'])[0]['skill_version_id'],self.single(result)['target_refs']['skill_version_id'])
        self.assertEqual(service.get_content_environment_state_receipt(self.conn, self.target), old["receipt"])
        summary = service.get_current_content_release(self.conn, self.target)
        self.assertEqual(summary["status"], "restore_required")
        self.assertNotIn("release", summary)
        self.assertEqual(summary["last_confirmed_release"]["release_id"], old["release_id"])
        path=service.prepare_content_restore_handoff(self.conn,dep);self.conn.commit()
        handoff=json.loads(path.read_text());self.assertEqual(handoff['to_receipt_id'],old['receipt']['receipt_id'])
        handoff['to_backup_id']='fake'
        with self.assertRaisesRegex(ContentReleaseError,'hash_mismatch'):
            service.reconcile_content_restore_evidence(self.conn,target_environment_key=self.target,handoff=handoff,backup_receipt=self.backup,restore_result={})

    def test_rollback_uses_exact_journal_version_even_with_duplicate_labels(self):
        old,dep,result=self.upgrade_prepared();before=self.single(old)['target_refs']
        current=self.single(result)['target_refs']
        label=service._published_versions(self.conn,current['skill_id'])[0]['version_label']
        self.conn.execute('UPDATE skill_versions SET version_label=%s WHERE skill_version_id=%s',(label,before['skill_version_id']));self.conn.commit()
        from app.services.skill_service import rollback_skill
        with patch('app.services.skill_service.rollback_skill',wraps=rollback_skill) as rollback:
            path=service.prepare_content_restore_handoff(self.conn,dep)
        self.conn.commit();self.assertEqual(rollback.call_args.args[2],before['skill_version_id']);self.assertTrue(path.exists())
        self.assertEqual(service._published_versions(self.conn,current['skill_id'])[0]['skill_version_id'],before['skill_version_id'])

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


    def test_current_release_confirms_restored_backup_after_live_smoke(self):
        old_id, old = self.baseline_release()
        backup = dict(self.backup, schema_version="yxdp2_content_backup_receipt/v1")
        backup["receipt_hash"] = service._evidence_hash(backup, "receipt_hash")
        handoff = {
            "schema_version": "yxdp2_content_restore_handoff/v1",
            "target_environment_key": self.target,
            "to_backup_id": backup["backup_id"],
            "to_release_id": old["release_id"],
            "to_desired_state_hash": old["desired_state_hash"],
            "to_receipt_id": old["receipt"]["receipt_id"],
            "backup_manifest_hash": backup["manifest_hash"],
        }
        handoff["handoff_hash"] = service._evidence_hash(handoff, "handoff_hash")
        restore_result = {
            "schema_version": "yxdp2_restore_result/v1", "status": "success",
            "target_environment_key": self.target, "backup_id": backup["backup_id"],
            "handoff_hash": handoff["handoff_hash"], "backup_manifest_hash": backup["manifest_hash"],
        }
        service._set_content_write_fence(self.conn, deployment_id=old_id, active=True)
        restored = service.reconcile_content_restore_evidence(
            self.conn, target_environment_key=self.target, handoff=handoff,
            backup_receipt=backup, restore_result=restore_result,
        )
        self.conn.commit()
        self.assertEqual(restored["receipt"]["receipt_kind"], "restored")
        self.assertFalse(service.get_content_write_fence(self.conn)["active"])
        summary = service.get_current_content_release(self.conn, self.target)
        self.assertEqual(summary["status"], "confirmed")
        self.assertEqual(summary["release"]["release_id"], old["release_id"])
        self.assertEqual(summary["release"]["restored_at"], restored["receipt"]["restored_at"])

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
