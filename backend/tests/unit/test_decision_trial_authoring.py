"""PR4b real isolated PG, sealed host decisions and HTTP CAS; no models."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from psycopg.types.json import Jsonb
from tests.unit import test_decision_rules_lifecycle_pg as harness
from tests.unit.test_decision_rules import a_facts, b_facts
from app.services import authoring_assist_store as store
from app.services import decision_trial_authoring_service as service
from app.services import decision_rules_lifecycle as lifecycle
from app.services import authoring_form_service as forms
from app.services.decision_runtime_service import DecisionSession
from app.services.common_result_exit_service import submit_result
from app.core.database import utc_now_iso


class DecisionTrialAuthoringTests(unittest.TestCase):
    setUpClass = harness.DecisionLifecyclePGTests.__dict__['setUpClass']
    tearDownClass = harness.DecisionLifecyclePGTests.__dict__['tearDownClass']
    connection = harness.DecisionLifecyclePGTests.connection
    create = harness.DecisionLifecyclePGTests.create
    prepare = harness.DecisionLifecyclePGTests.prepare
    generate = harness.DecisionLifecyclePGTests.generate
    row = harness.DecisionLifecyclePGTests.row
    fixture = harness.DecisionLifecyclePGTests.fixture
    save = harness.DecisionLifecyclePGTests.save
    confirm = harness.DecisionLifecyclePGTests.confirm

    def setUp(self):
        harness.DecisionLifecyclePGTests.setUp(self)
        self.enterContext(patch('app.services.patient_record_run_access.bound_run_read_access',return_value=(True,None)))
        self.draft=self.confirm(self.save(self.create()))
        self.result=self.generate(self.draft,self.prepare(self.draft))
        self.version=self.row(self.result)
        self.context=dict(form_draft_id=self.draft['form_draft_id'],user_id=self.user,
                          expected_revision=self.draft['revision'],version_id=self.result['version_id'])
        self.rid,self.host=self.trial(self.version)

    def trial(self, version, facts=None, label='合成材料', valid_sources=True):
        rid=str(uuid4())
        session=DecisionSession(version,run_id=rid,original_text='试跑材料')
        facts=deepcopy(facts or a_facts())
        for fact in facts.values():fact['sources']=[dict(source_ref='run_input' if valid_sources else 'unverified-source')]
        session.submit(dict(inputs=facts))
        host=submit_result(dict(output='补充说明'),version=version,original_input='试跑材料',run_id=rid,decision_session=session)
        with self.connection() as conn:
            # Mirror the host launch boundary: a candidate trial must record the
            # exact reference scope even when its reference membership is empty.
            from app.services.skill_reference_scope_service import freeze
            options = {}
            docs, _ = freeze(conn, skill_id=version['skill_id'], version=version, user_id=self.user,
                is_admin=True, run_purpose='studio_eval', options=options, run_id=rid)
            options['kb_scope'] = dict(doc_ids=docs, collection_ids=[])
            conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,inputs_json,status,
              run_purpose,created_at,trace_json,output,output_object_json,options_json) VALUES(%s,%s,%s,%s,'试跑材料',%s,'success','studio_eval',%s,%s,%s,%s,%s)''',
              (rid,version['skill_id'],version['skill_version_id'],self.user,Jsonb({'input_text':'input: 试跑材料','input_files':[],'options':{}}),utc_now_iso(),Jsonb(host['trace']),host['output'],Jsonb(host['output_object']),Jsonb(options)))
        with self.connection() as conn:
            draft=forms._owned(conn,self.draft['form_draft_id'],self.user)
            rounds=deepcopy((draft.get('assist_json') or {}).get('trial_rounds',[]))
            rounds.append(dict(version_id=version['skill_version_id'],runs=[dict(run_id=rid,label=label,input={'inputs':{'input':'试跑材料'},'input_files':[]},verdict=None)]))
            store.save_trial_rounds(conn,form_draft_id=self.draft['form_draft_id'],user_id=self.user,rounds=rounds)
        return rid,host

    def freeze(self, rid, snapshot):
        with self.connection() as conn:
            conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',
                (Jsonb(dict(general_input=snapshot['inputs'], input_files=[],
                    options={service.SNAPSHOT_KEY:snapshot})), rid))

    def test_pr6_complete_input_identity_and_file_revision_not_rendered_text(self):
        from app.services.decision_request_export import digest
        inputs={'input':'same rendered text','cost':0,'flag':False,'object':{'b':2,'a':1}}
        file=dict(file_sha256='a'*64,active_parse_run_id='parse-1')
        with self.connection() as conn, patch('app.services.tool_runtime.search_skill_kb_tool._resolve_bound_doc_ids',return_value=[]), patch('app.services.library_file_service.get_file_or_raise',return_value=file):
            def snapshot(values=inputs):
                return service.conditions_snapshot(conn,version=self.version,inputs=values,input_files=['file'],user_id=self.user)
            a=snapshot()
            b=snapshot(dict(object={'a':1,'b':2},flag=False,cost=0,input='same rendered text'))
            self.assertEqual(digest(a),digest(b))
            for key,value in [('cost',1),('flag',0),('input','另一适应证')]:
                self.assertNotEqual(digest(a),digest(snapshot(dict(inputs,**{key:value}))))
            file['file_sha256']='b'*64
            self.assertNotEqual(digest(a),digest(snapshot()))
            file.update(file_sha256='a'*64,active_parse_run_id='parse-2')
            self.assertNotEqual(digest(a),digest(snapshot()))
            from app.services.document_version_scope_service import DocumentVersionScope
            reference=dict(doc_id='doc',file_sha256='c'*64,active_parse_run_id='p1',active_retrieval_projection_id='projection1')
            with patch('app.services.tool_runtime.search_skill_kb_tool._resolve_bound_doc_ids',return_value=['doc']), patch('app.services.document_version_scope_service.resolve_document_version_scope',return_value=DocumentVersionScope()), patch.object(service,'fetch_all',return_value=[reference]):
                original=digest(snapshot())
                reference['active_parse_run_id']='p2'
                self.assertNotEqual(original,digest(snapshot()))
            changed_version=dict(self.version,logic_notes='修改版本内容')
            other=service.conditions_snapshot(conn,version=changed_version,inputs=inputs,input_files=['file'],user_id=self.user)
            self.assertNotEqual(digest(a),digest(other))
            self.freeze(self.rid,a)
            with patch.object(service,'conditions_snapshot',return_value=b):
                found=service.trial_conditions(conn,**self.context,inputs=inputs,input_files=['file'])
                self.assertEqual(found['matches'][0]['run_id'],self.rid)
            with patch.object(service,'conditions_snapshot',return_value=b):
                frozen=service.freeze_trial_conditions(conn,version=self.version,inputs=inputs,input_files=['file'],
                    user_id=self.user,authoring_trial=dict(form_draft_id=self.draft['form_draft_id'],expected_revision=self.draft['revision'],identity=digest(b)))
                self.assertEqual(frozen,b)
                with self.assertRaisesRegex(forms.AuthoringFormError,'条件已有变化'):
                    service.freeze_trial_conditions(conn,version=self.version,inputs=inputs,input_files=[],user_id=self.user,
                        authoring_trial=dict(form_draft_id=self.draft['form_draft_id'],expected_revision=self.draft['revision'],identity='0'*64))

    def test_pr6_preview_launch_overwrites_client_snapshot_and_only_starts_one_run(self):
        import asyncio
        from unittest.mock import AsyncMock
        from app.api.v1 import skill_test
        from app.schemas.auth import CurrentUser
        from app.services.decision_request_export import digest
        snapshot=dict(schema='authoring_trial_conditions/v1',inputs={'input':'完整输入','flag':False,'cost':0})
        options=dict(authoring_trial=dict(form_draft_id=self.draft['form_draft_id'],expected_revision=self.draft['revision'],identity=digest(snapshot)),
                     **{service.SNAPSHOT_KEY:dict(forged=True)})
        req=skill_test.SavedVersionPreviewRequest(inputs=snapshot['inputs'],runtime_options=options)
        async def stream():
            yield 'offline'
        with self.connection() as conn, patch.object(skill_test,'fetch_one',side_effect=[dict(skill_id=self.version['skill_id'],owner_user_id=self.user),self.version]), \
             patch.object(service,'conditions_snapshot',return_value=snapshot), \
             patch('app.services.skill_run_service.validate_inputs',return_value=[]), \
             patch('app.services.skill_run_service.stream_skill_run',new_callable=AsyncMock,return_value=('new-run',stream())) as start:
            loop=asyncio.new_event_loop()
            try:
                loop.run_until_complete(skill_test.api_preview_saved_version(self.version['skill_id'],self.version['skill_version_id'],req,conn=conn,
                    current_user=CurrentUser(self.user,'member','fixture','fixture','standard')))
            finally:
                loop.close()
            start.assert_awaited_once()
            self.assertEqual(start.call_args.kwargs['runtime_options'][service.SNAPSHOT_KEY],snapshot)
            self.assertEqual(start.call_args.kwargs['run_purpose'],'studio_eval')
            self.assertNotIn('authoring_trial',start.call_args.kwargs['runtime_options'])

    def test_pr6_independent_trials_compare_facts_then_scores_ignoring_sources(self):
        snapshot=dict(schema='authoring_trial_conditions/v1',inputs={'input':'完整材料'},files=[])
        self.freeze(self.rid,snapshot)
        second,_=self.trial(self.version)
        self.freeze(second,snapshot)
        with self.connection() as conn:
            got=service.compare_trials(conn,**self.context,run_id=second)
            self.assertEqual(got['status'],'compared');self.assertEqual(got['facts'],[])
            self.assertEqual(got['scores'],[]);self.assertFalse(got['conclusion_changed'])
            # A random source identifier never participates in semantic comparison.
            host=deepcopy(self.host['output_object']['decision'])
            before=deepcopy(host)
            host['accepted_facts'][next(iter(host['accepted_facts']))]['sources']=[dict(source_ref='random-number')]
            with patch.object(service,'_decision',side_effect=[before,host]):
                self.assertEqual(service.compare_trials(conn,**self.context,run_id=second)['facts'],[])
            before['accepted_facts']['events']=dict(status='value',value=[dict(status='value',sources=[dict(source_ref='a')],value={'child':dict(status='value',value=False,sources=[dict(source_ref='a')])})])
            host['accepted_facts']['events']=deepcopy(before['accepted_facts']['events'])
            host['accepted_facts']['events']['value'][0]['sources']=[dict(source_ref='b')]
            host['accepted_facts']['events']['value'][0]['value']['child']['sources']=[dict(source_ref='b')]
            with patch.object(service,'_decision',side_effect=[before,host]):
                self.assertEqual(service.compare_trials(conn,**self.context,run_id=second)['facts'],[])
            key=next(iter(host['accepted_facts']))
            host['accepted_facts'][key]['status']='incomplete'
            score=next(iter(host['calculations']))
            host['calculations'][score]=123
            with patch.object(service,'_decision',side_effect=[before,host]):
                got=service.compare_trials(conn,**self.context,run_id=second)
                self.assertEqual(got['facts'][0]['id'],key);self.assertEqual(got['scores'][0]['after'],123)
            audited=dict(snapshot,model_registry_revision=1)
            self.freeze(self.rid,audited);self.freeze(second,audited)
            with patch.object(service,'fetch_all',return_value=[]):
                self.assertEqual(service.compare_trials(conn,**self.context,run_id=second)['status'],'unknown')
            audit=dict(config_version=1,model_id='synthetic-model',generation_params_json={'temperature':0.1})
            with patch.object(service,'fetch_all',side_effect=[[audit],[dict(audit,generation_params_json={'temperature':0.2})]]):
                self.assertEqual(service.compare_trials(conn,**self.context,run_id=second)['status'],'different')
            alternate=dict(audit,generation_params_json=dict(audit['generation_params_json'],finish_reason='tool_calls',audit_metadata={'random_id':'not-a-condition'}))
            with patch.object(service,'fetch_all',side_effect=[[audit],[alternate]]):
                self.assertEqual(service.compare_trials(conn,**self.context,run_id=second)['status'],'compared')
            with patch.object(service,'fetch_all',return_value=[audit]):
                self.assertEqual(service.compare_trials(conn,**self.context,run_id=second)['status'],'compared')
            self.freeze(self.rid,snapshot);self.freeze(second,snapshot)
            conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s",(second,))
            self.assertEqual(service.compare_trials(conn,**self.context,run_id=second)['status'],'running')
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s",(second,))
            self.assertEqual(service.compare_trials(conn,**self.context,run_id=second)['status'],'unavailable')
            conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',(Jsonb({}),second))
            self.assertEqual(service.compare_trials(conn,**self.context,run_id=second)['message'],'无法确认同条件')

    def save_example(self, conclusion=None, **kwargs):
        with self.connection() as conn:
            return service.save_example(conn,**self.context,run_id=self.rid,label='对照材料',
                conclusion=conclusion or self.host['output_object']['decision']['conclusion']['label'],**kwargs)

    def changed(self, change):
        rules=self.fixture();change(rules)
        self.draft=self.confirm(self.save(self.draft,decision=rules))
        self.result=self.generate(self.draft,self.prepare(self.draft));self.version=self.row(self.result)
        self.context.update(expected_revision=self.draft['revision'],version_id=self.result['version_id'])

    def test_completion_and_feedback_are_separate_and_gate_requires_current_trial(self):
        with self.connection() as conn:
            self.assertFalse(lifecycle.publish_gate(conn,self.version)['ready'])
            feedback=service.review_trial(conn,**self.context,run_id=self.rid,action='feedback',rule_id='total',kind='source',text='原文分数不是这个')
            item=feedback['assist']['trial_rounds'][-1]['runs'][0]
            self.assertIsNone(item['verdict']);self.assertEqual(item['annotations'][0]['kind'],'source')
            self.assertFalse(lifecycle.publish_gate(conn,self.version)['ready'])
            done=service.review_trial(conn,**self.context,run_id=self.rid,action='complete')
            item=done['assist']['trial_rounds'][-1]['runs'][0]
            self.assertEqual(item['rules_hash'],self.draft['decision_hash']);self.assertTrue(item['reviewed_at'])
            self.assertTrue(lifecycle.publish_gate(conn,self.version)['ready'])
            # The legacy round append cannot erase stored per-item feedback.
            store.save_trial_rounds(conn,form_draft_id=self.draft['form_draft_id'],user_id=self.user,rounds=done['assist']['trial_rounds'])
            got=forms._owned(conn,self.draft['form_draft_id'],self.user)['assist_json']
            self.assertEqual(got['trial_rounds'][-1]['runs'][0]['annotations'],item['annotations'])
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s",(self.rid,))
            self.assertFalse(lifecycle.publish_gate(conn,self.version)['ready'])

    def test_save_snapshot_uses_host_input_and_acceptance_resolves_score_only_gate(self):
        example=self.save_example()
        frozen=example['expected']['decision_facts']
        self.assertEqual(frozen['inputs'],self.host['output_object']['decision']['accepted_facts'])
        self.assertEqual(example['expected']['trial_input'],{'inputs':{'input':'试跑材料'},'input_files':[]})
        self.changed(lambda r:setattr(r.calculations[0].rows[0],'value',29))
        with self.connection() as conn:
            comparison=service.recompute_examples(conn,**self.context)['examples'][0]['comparison']
            self.assertEqual(comparison['status'],'recomputed');self.assertTrue(comparison['changed'])
            self.assertFalse(comparison['conclusion_changed']);self.assertTrue(comparison['calculations_changed'])
            self.assertEqual(comparison['rule_id'],'efficacy_score')
            self.assertIn(example['example_id'],lifecycle.publish_gate(conn,self.version)['mismatched_example_ids'])
            accepted=service.accept_example(conn,**self.context,example_id=example['example_id'],expected_rules_hash=self.draft['decision_hash'])
            self.assertEqual(accepted['expected']['decision_facts'],frozen)
            self.assertEqual(accepted['expected']['calculations']['efficacy_score'],29)
            self.assertFalse(service.recompute_examples(conn,**self.context)['examples'][0]['comparison']['changed'])
        new_rid,_=self.trial(self.version)
        with self.connection() as conn:
            service.review_trial(conn,**self.context,run_id=new_rid,action='complete')
            self.assertTrue(lifecycle.publish_gate(conn,self.version)['ready'])

    def test_changed_input_meaning_requires_trial_and_cannot_accept(self):
        e=self.save_example()
        self.changed(lambda r:setattr(r.inputs[0],'instruction','从新版材料中查找新的疗效指标'))
        with self.connection() as conn:
            result=service.recompute_examples(conn,**self.context)['examples'][0]['comparison']
            self.assertEqual(result['status'],'needs_trial')
            self.assertIsNone(service.trial_data(conn,**self.context)['trial'])
            with self.assertRaises(forms.AuthoringFormError):
                service.accept_example(conn,**self.context,example_id=e['example_id'],expected_rules_hash=self.draft['decision_hash'])
            self.assertFalse(lifecycle.publish_gate(conn,self.version)['ready'])
        new_rid,_=self.trial(self.version)
        with self.connection() as conn:
            saved=service.save_example(conn,**self.context,run_id=new_rid,label='对照材料',conclusion='强推荐')
            self.assertEqual(saved['example_id'],e['example_id'])
            self.assertEqual(service.recompute_examples(conn,**self.context)['examples'][0]['comparison']['status'],'recomputed')

    def test_author_conclusion_and_optional_scores_are_used_for_comparison(self):
        self.save_example(conclusion='不推荐',calculations={'total':90})
        with self.connection() as conn:
            c=service.recompute_examples(conn,**self.context)['examples'][0]['comparison']
            self.assertTrue(c['conclusion_changed']);self.assertTrue(c['calculations_changed'])
            self.assertEqual(c['previous_conclusion'],'不推荐')

    def test_latest_accepted_facts_and_conflicts_owner_version_revision(self):
        with self.connection() as conn:
            got=service.trial_data(conn,**self.context)['trial']
            self.assertEqual(got['facts'],self.host['output_object']['decision']['accepted_facts'])
            for extra in [dict(expected_revision=0),dict(version_id=str(uuid4())),dict(user_id='not-owner')]:
                with self.assertRaises(forms.AuthoringFormError):service.recompute_examples(conn,**dict(self.context,**extra))
                conn.rollback()
            conn.execute("UPDATE general_runs SET output_object_json='{}'::jsonb WHERE run_id=%s",(self.rid,))
            with self.assertRaises(forms.AuthoringFormError):service.review_trial(conn,**self.context,run_id=self.rid,action='complete')

    def test_http_all_mutations_require_revision_and_version_and_own_run(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user,get_db
        from app.api.v1.general_authoring import router
        from app.schemas.auth import CurrentUser
        app=FastAPI();app.include_router(router,prefix='/api/v1')
        app.dependency_overrides[get_current_user]=lambda:CurrentUser(self.user,'admin','test','test','standard')
        def connect():
            with self.connection() as conn:yield conn
        app.dependency_overrides[get_db]=connect;client=TestClient(app)
        base='/api/v1/general-authoring/forms/'+self.draft['form_draft_id']+'/decision'
        ctx={k:self.context[k] for k in ('expected_revision','version_id')}
        path=base+'/trials/'+self.rid+'/review'
        self.assertEqual(client.post(path,json=dict(action='complete')).status_code,422)
        self.assertEqual(client.post(path,json=dict(ctx,expected_revision=0,action='complete')).status_code,409)
        self.assertEqual(client.post(path,json=dict(ctx,action='complete')).status_code,200)
        saved=client.post(base+'/trials/'+self.rid+'/example',json=dict(ctx,label='材料',conclusion='强推荐'))
        self.assertEqual(saved.status_code,200,saved.text)
        self.assertEqual(client.post(base+'/trial-data',json=ctx).status_code,200)
        e=client.post(base+'/examples/recompute',json=ctx).json()['data']['examples'][0]
        accepted=client.post(base+'/examples/'+e['example_id']+'/accept',json=dict(ctx,expected_rules_hash=self.draft['decision_hash']))
        self.assertEqual(accepted.status_code,200,accepted.text)

    def test_confirmed_deductions_provisional_score_does_not_create_final_grade(self):
        from app.services.decision_result_presentation import confirmed_score_summary
        from app.services.decision_rules import execute
        r=lifecycle.data(self.fixture('b_record_quality'))
        facts=b_facts(copies=3,late_notes=1);facts['copies']['value'].append({'status':'incomplete'});facts['consent']={'status':'incomplete'}
        facts['surgery']={'status':'value','value':True}
        result=execute(r,facts)
        self.assertEqual(result['conclusion']['id'],'manual')
        summary=confirmed_score_summary(r,result)
        self.assertIsNotNone(summary)
        self.assertEqual(summary['provisional_score'],92)
        self.assertEqual(summary['confirmed_deductions'],8)
        self.assertIsNone(result['calculations']['score'])

    def test_new_calculated_score_is_a_change_until_author_accepts_it(self):
        e=self.save_example()
        def change(r):
            total=next(n for n in r.calculations if n.id=='total')
            r.calculations.append(total.model_copy(update={'id':'extra_score','label':'补充分数'}))
        self.changed(change)
        with self.connection() as conn:
            c=service.recompute_examples(conn,**self.context)['examples'][0]['comparison']
            self.assertTrue(c['changed']);self.assertTrue(c['calculations_changed'])
            service.accept_example(conn,**self.context,example_id=e['example_id'],expected_rules_hash=self.draft['decision_hash'])
            self.assertFalse(service.recompute_examples(conn,**self.context)['examples'][0]['comparison']['changed'])

    def test_revoked_access_or_tampered_snapshot_cannot_be_recomputed_or_accepted(self):
        e=self.save_example()
        with self.connection() as conn, patch('app.services.patient_record_run_access.bound_run_read_access',return_value=(False,'denied')):
            projected=service.recompute_examples(conn,**self.context)['examples'][0]
            self.assertEqual(projected['comparison']['status'],'needs_trial')
            self.assertNotIn('decision_facts',projected['expected'])
        with self.connection() as conn:
            expected=deepcopy(e['expected']);expected['decision_facts']['inputs']['efficacy']['value']='low'
            conn.execute('UPDATE authoring_examples SET expected_json=%s WHERE example_id=%s',(Jsonb(expected),e['example_id']))
            self.assertEqual(service.recompute_examples(conn,**self.context)['examples'][0]['comparison']['status'],'needs_trial')
            with self.assertRaises(forms.AuthoringFormError):
                service.accept_example(conn,**self.context,example_id=e['example_id'],expected_rules_hash=self.draft['decision_hash'])

    def test_bad_source_can_be_reported_but_cannot_be_confirmed_for_publish(self):
        rid,host=self.trial(self.version,valid_sources=False)
        self.assertFalse(host['output_object']['decision']['sources_verified'])
        with self.connection() as conn:
            saved=service.review_trial(conn,**self.context,run_id=rid,action='feedback',rule_id='total',kind='source')
            self.assertEqual(saved['assist']['trial_rounds'][-1]['runs'][0]['annotations'][0]['kind'],'source')
            with self.assertRaises(forms.AuthoringFormError):
                service.review_trial(conn,**self.context,run_id=rid,action='complete')
            self.assertFalse(lifecycle.publish_gate(conn,self.version)['ready'])
