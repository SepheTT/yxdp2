"""B1 APIs -> approved registry -> saved version -> real packet runtime -> history.

All storage is in a private schema/temp roots/private Redis. Only LLM responses
are substituted; source, compiler, ACL, admission, budgets and reports are real.
New authoring uses whole base-source scopes, not the retired name-subset input;
legacy exact-name enumeration and frozen recovery remain in the bridge/F5 tests.
"""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user,get_db
from app.api.v1 import general_authoring,skills,skill_test,patient_records
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.services import authoring_runtime_bridge as bridge, general_task_service as tasks, skill_run_service as streams
from app.services import per_check_packet_service as packets, workflow_v2_iteration_store as store
from app.services import structured_table_result_service as tables, packet_layered_evidence as evidence
from app.services import skill_reference_scope_service as refs
from app.services.check_items_contract import validate_saved
from app.services.packet_v2_contract import RuntimeConfig,AnswerContract,JudgementPolicy
from app.services.packet_fact_preparation import FactPreparation
from backend.tests.unit import test_authoring_form_pg as base
from backend.tests.unit.test_authoring_runtime_bridge_pg import BridgePGTests
from backend.tests.unit import test_his_snapshot_reading_pg as his
from tests.support.his_snapshot import SnapshotPGBase
from backend.tests.unit.test_b2_junction1 import approved_capacity


class Junction1PG(unittest.TestCase):
    setUpClass=classmethod(base.AuthoringFormPGTests.setUpClass.__func__)
    tearDownClass=classmethod(base.AuthoringFormPGTests.tearDownClass.__func__)
    connection=base.AuthoringFormPGTests.connection
    path=BridgePGTests.path
    create=BridgePGTests.create
    row=BridgePGTests.row
    confirm=BridgePGTests.confirm
    complete=BridgePGTests.complete
    edit=BridgePGTests.edit
    populated=BridgePGTests.populated
    confirmed=BridgePGTests.confirmed
    confirm_payload=BridgePGTests.confirm_payload
    save=BridgePGTests.save
    prepare=BridgePGTests.prepare
    seed=SnapshotPGBase.seed
    read=his.SnapshotReadingPGTests.read
    freeze_record=his.SnapshotReadingPGTests.freeze
    confirm_record=his.SnapshotReadingPGTests.confirm

    def setUp(self):
        import app
        self.assertEqual(Path(app.__file__).resolve(),Path(__file__).resolve().parents[2]/'app/__init__.py')
        base.AuthoringFormPGTests.setUp(self)
        self.guards.close();self.guards=ExitStack();self.addCleanup(self.guards.close)
        self.guards.enter_context(patch.dict(os.environ,dict(FEATURE_GENERAL_ENGINE='true',FEATURE_GENERAL_WORKFLOW_V2='true',
            DEEP_AGENT_TOOL_RUNTIME_ENABLED='true',DEEP_AGENT_ENABLED='true',FEATURE_SKILL_STUDIO='true')))
        get_settings.cache_clear();self.addCleanup(get_settings.cache_clear)
        for module in ('app.core.database','app.services.general_task_service','app.services.skill_run_service',
                'app.services.per_check_packet_service'):
            self.guards.enter_context(patch(module+'.get_conn',self.connection))
        self.guards.enter_context(patch('app.llm.registry_runtime.post_chat_completion_to_target',side_effect=AssertionError('real model forbidden')))
        for target in ('app.llm.client.LLMClient.call_structured','app.llm.client.LLMClient.call_structured_exact',
                'app.services.general_authoring_session_service.organize_checks','app.services.general_authoring_session_service.run_turn'):
            self.guards.enter_context(patch(target,side_effect=AssertionError('authoring model forbidden')))
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s",(self.owner,))
            # Real registry write owner, in this test schema only. Never read or
            # copy a provider key, model route or budget from the business DB.
            from app.services import llm_registry_service as registry
            provider=registry.create_provider(conn,provider_name='junction-'+uuid4().hex,display_name='synthetic',
                api_base='http://127.0.0.1:9/v1',api_key='synthetic-unused')
            self.capacity=approved_capacity()
            model=registry.create_model(conn,provider_id=provider['provider_id'],model_alias='junction-'+uuid4().hex,
                model_name='junction1-synthetic-'+uuid4().hex,display_name='synthetic',capabilities=['chat','reasoning'],
                is_default_chat=True,model_capacity=self.capacity)
            self.model_id=model['model_id']
            self.provider_id=provider['provider_id']
            registry.upsert_task_route(conn,task_name='patient_record_skill_run',model_id=self.model_id)
        self.http=self.enterContext(self.client())
        self.seen=[];self.extract_calls=[];self.judge_calls=[];self.expected=None

    def client(self,user=None,role='admin'):
        app=FastAPI()
        for router in (general_authoring.router,skills.router,skill_test.router,patient_records.router):app.include_router(router,prefix='/api/v1')
        app.dependency_overrides[get_current_user]=lambda:CurrentUser(user or self.owner,role,'test','test','standard')
        def connect():
            with self.connection() as conn:
                yield conn
                conn.commit()
        app.dependency_overrides[get_db]=connect
        return TestClient(app,raise_server_exceptions=True)

    def scope_answers(self,domain):
        from backend.tests.unit.test_authoring_runtime_bridge import FIX
        answers=FIX['answers'](domain)
        answers['C2']['range']=('本次住院中每条基础用药医嘱，不含按天展开的记录。'
            if domain=='medication' else '病历中每条检验项目原始记录。')
        return answers

    def drafted(self,domain='medication'):
        from app.services import authoring_light as light
        d=self.create();form=deepcopy(d['form'])
        form['processing']='encounter' if domain=='medication' else 'material'
        d=self.edit(d,[dict(action='light_material',text='record' if domain=='medication' else 'report')]+
            [dict(action='core_answer',core_answer=a) for a in self.scope_answers(domain).values()],form=form)
        self.assertEqual(d['processing'],'encounter' if domain=='medication' else 'material')
        for key in light.ORDER:d=self.confirm(d,key)
        return self.complete(d)[0]

    def choices(self,d,domain='medication'):
        from app.services import authoring_target_scope as target_owner
        r=self.http.get(self.path(d)+'/bridge');self.assertEqual(r.status_code,200,r.text)
        data=r.json()['data']
        source_id='MEDICATION' if domain=='medication' else 'item_name'
        name='合成甲' if domain=='medication' else '合成检验甲'
        candidates=self.http.get(self.path(d)+'/bridge/candidates',params=dict(source_id=source_id,version_id=self.vid))
        self.assertEqual(candidates.status_code,200,candidates.text)
        self.assertIn(dict(name=name,count=2),candidates.json()['data']['items'])
        def advice(conn,checkpoint,capabilities,**kwargs):
            return target_owner.proposal(checkpoint,capabilities,dict(status='suggested',source_id=source_id,
                field_values={},author_quote=bridge.core_answers(checkpoint)['C2']['range'],unsupported_conditions=[],
                nonmatching_policy='retain_unrecognized',nonmatching_author_quote=None))
        with patch.object(target_owner,'make_suggestion',side_effect=advice):
            suggested=self.http.post(self.path(d)+'/bridge/target-suggestions',json=dict(expected_revision=d['revision'],
                expected_bridge_revision=data['bridge_revision'],request_id=str(uuid4())))
        self.assertEqual(suggested.status_code,200,suggested.text)
        data=suggested.json()['data'];c=data['suggestions']
        from app.services.authoring_runtime_bridge import stable_id
        # Course-note columns are the author's addition when standards are their own rules.
        c['columns']=c['columns'] or [dict(id=stable_id('column',a['id']),title=a['label']+'相关记载',
            purpose='整理与'+a['label']+'有关的记载、时间和更正。',aspect_ids=[a['id']]) for a in data['aspects']]
        self.assertEqual((c['target']['mode'],c['target']['source_id']),('author_scope',source_id))
        c['target']['sample_version_ids']=[self.vid]
        c.update(
            # Keep J1's original four-category scope when optional subsets are added.
            background_source_ids=['CASE_INFO', 'item_name', 'drug_name', 'treatment_name'],
            background_mode='all',  # J1/J2 retain their approved whole-background acceptance scope.
            label_categories=dict(ok='no_concern',issue='issue',manual='manual_required'),object_unit='source_row')
        return dict(expected_revision=d['revision'],expected_bridge_revision=data['bridge_revision'],request_id=str(uuid4()),confirmation=c)

    def generate(self,d,p):
        r=self.http.post(self.path(d)+'/generate',json={k:v for k,v in dict(expected_revision=d['revision'],
            prepared_hash=p['prepared_hash'],checks_review_hash=p['checks_review_hash']).items()})
        self.assertEqual(r.status_code,200,r.text)
        return r.json()['data']

    def document(self,title):
        from backend.tests.unit.test_authoring_form_compile_pg import FormCompilePGTests
        self.user=self.owner
        fid=FormCompilePGTests.asset(self,title+'.md',(title+'合成原文').encode())
        doc_id=str(uuid4())
        with self.connection() as conn:
            conn.execute('''INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,
                owner_user_id,index_status,is_searchable,created_at,upload_status,parse_status)
                VALUES(%s,%s,%s,'guideline','library_upload',%s,'pending',false,'test','success','pending')''',
                (doc_id,fid,title,self.owner))
        return fid,doc_id

    def source(self):
        source=self.seed(empty=True)
        # Whole base sources contain two targets. Expanded medication and the
        # separate treatment source remain background, without name filtering.
        values=[('MEDICATION','LONGTERM_ORDER',dict(drug_name='合成甲',route='A'),'目标用药原行 A。'),
            ('MEDICATION','TEMPORARY_ORDER',dict(drug_name='合成甲',route='B'),'目标用药原行 B。'),
            ('V_MEDICATION','LONGTERM_ORDER',dict(drug_name='合成乙',route='A'),'按天展开用药背景。'),
            ('LAB_ITEM','LABORATORY_REPORT',dict(item_name='合成检验甲',result='3',unit='u'),'目标检验原行甲。'),
            ('LAB_ITEM','LABORATORY_REPORT',dict(item_name='合成检验甲',result='4',unit='u'),'目标检验原行甲第二条。'),
            ('TREATMENT','LONGTERM_ORDER',dict(treatment_name='合成治疗背景',treatment_type='治疗类'),'合成治疗背景。'),
            ('CASE_INFO','SUMMARY',dict(summary='结构摘要不可丢失。'),'结构摘要不可丢失。'),
            ('COURSE_INFO','COURSE_RECORD',dict(content='记录明确未发现甲。随后更正：存在乙。'),'记录明确未发现甲。随后更正：存在乙。')]
        with self.connection() as conn:
            for typ,code,fields,text in values:
                conn.execute('''INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content,data_json,visit_date)
                    VALUES(%s,%s,%s,%s,%s,%s::jsonb,'2026-01-01')''',(uuid4().hex,source,code,typ,text,json.dumps(fields,ensure_ascii=False)))
        record=self.freeze_record(self.read(source));self.vid=record['version_id'];self.eid=self.confirm_record(self.vid)

    def assert_frozen(self,value,stage,*,technical=True):
        for key,want in self.expected.items():
            if not technical and key == 'runtime_config':
                self.assertNotIn(key, value, stage)
                continue
            if not technical and key == 'route_identity':
                want = {k: v for k, v in want.items() if k != 'api_base_fingerprint'}
            if key=='runtime_config' and stage=='preparation_request':
                want=deepcopy(want)
                for field in ('thinking','thinking_budget','max_tokens','output_reserve_tokens'):
                    if want['narrative_preparation'].get(field) is not None:want[field]=want['narrative_preparation'][field]
            self.assertEqual(value.get(key),want,(stage,key))
        self.seen.append(stage)

    def model(self,messages,tools,**kwargs):
        from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
        budget=ACTIVE_TOOL_LOOP_BUDGET.get();budget.reserve_attempt(budget.payload(messages,tools,kwargs));budget.input_sent(messages)
        stage=kwargs.get('source_context',{}).get('stage')
        frozen=kwargs['packet_v2_snapshot'];self.assert_frozen(frozen,'preparation_request' if stage==store.NARRATIVE_PROFILE else 'request')
        self.assertEqual(frozen['capacity_contract'],self.stage_capacity if stage==store.NARRATIVE_PROFILE else self.capacity_snapshot)
        body=json.loads(messages[1]['content'])
        if stage==store.NARRATIVE_PROFILE:
            self.extract_calls.append(deepcopy(body))
            from tests.unit.test_packet_narrative import proposal
            facts=[proposal(m['text'],ref=m['ref'],columns=m.get('column_ids',[c['id'] for c in body['columns']])) for m in body['materials']]
            from app.services.packet_narrative_preparation import SCHEMA
            result=dict(schema_version=SCHEMA,facts=facts)
            if 'segment_id' in body:
                result['segment_id']=body['segment_id']
            else:
                # Fresh versions bind the one segment on the host; the model
                # no longer receives or echoes its identifier.
                self.assertEqual(frozen.get('narrative_request_contract'),'host-segment/v1')
        else:
            pairs=[(t['object_id'],c['check_id']) for t in body['targets'] for c in t['checks']]
            self.judge_calls.append(deepcopy(pairs))
            from app.services.packet_v2_background import publics
            self.assertEqual(sum(m['kind']=='background_row' for m,_ in publics(body)),5)
            # First answer leaves 3 missing; one follow-up answers 2 and leaves
            # one genuine execution gap, separate from an active manual label.
            chosen=pairs[:1] if len(self.judge_calls)==1 else pairs[:2]
            items=[]
            for index,(oid,cid) in enumerate(chosen):
                material=next(m for m in body['target_materials'] if oid in m['object_ids'])
                label='资料不足' if len(self.judge_calls)==1 else '符合本项要求'
                # The follow-up writes explicit nulls for the empty optional
                # fields, as the real model did on 11-10, and (reason-first
                # output, 11-16) can omit the trailing recommendation entirely;
                # both must still be adopted.
                empty=(dict(recommendation='') if len(self.judge_calls)==1
                       else dict(recommendation=None,scenario=None) if index==0 else {})
                items.append(dict(object_id=oid,check_id=cid,label=label,reason='合成回答',**empty,
                    basis=[dict(ref=material['ref'],role='object_original',quote=material['text'])]))
            result=dict(items=items)
        return dict(content=json.dumps(result,ensure_ascii=False),finish_reason='stop',usage=dict(prompt_tokens=30,completion_tokens=30))

    def test_two_authored_versions_reach_real_preview_and_partial_report_readback(self):
        self.source()
        receipts=[]
        for domain in ('medication','laboratory'):
            self.seen=[];self.extract_calls=[];self.judge_calls=[]
            d=self.drafted(domain);choice=self.choices(d,domain);saved=self.save(d,choice)
            preview=self.http.post(self.path(d)+'/bridge/preview',json=dict(expected_revision=d['revision'],confirmation=saved['confirmation']))
            self.assertEqual(preview.status_code,200,preview.text)
            self.assertEqual(preview.json()['data']['object_count'],2)
            p=self.prepare(d);result=self.generate(d,p);spec=p['candidate']['skill_spec']
            selection=spec['output_schema']['result_contract']['source_rows']['selections'][0]
            self.assertEqual(selection['data_types'],['MEDICATION'] if domain=='medication' else ['LAB_ITEM'])
            self.assertNotIn('exact_names',selection)
            self.assertFalse(selection.get('field_value_sets'))
            self.expected=dict(packet_spec=deepcopy(spec['packet_execution']),runtime_config=RuntimeConfig.model_validate(spec['packet_runtime']).model_dump(),
                answer_contract=AnswerContract.model_validate(spec['answer_contract']).model_dump(),
                judgement_policy=JudgementPolicy.model_validate(spec['judgement_policy']).model_dump(),
                fact_preparation=FactPreparation.model_validate(spec['material_plan']['fact_preparation']).model_dump(),
                output_contract='packet-answer/v2',answer_scope_policy='unique-label/v1')
            listed=self.http.get('/api/v1/skills/'+result['skill_id']+'/versions')
            self.assertEqual(listed.status_code,200,listed.text)
            version=next(v for v in listed.json()['data'] if v['skill_version_id']==result['version_id'])
            self.assertFalse(version['is_published'])
            for field in ('packet_runtime','answer_contract','judgement_policy','packet_execution','material_plan','local_rules'):
                self.assertEqual(version['skill_config'][field],spec[field],field)
            edited=self.edit(d,[dict(action='supplement',topic='T2',text='尚未采用的候选写法。')])
            self.assertEqual(edited['authoring_checkpoint']['checkpoint_id'],d['authoring_checkpoint']['checkpoint_id'])
            bind=tables.TableRowAccumulator.bind_items;qualify=evidence.qualify
            def observe_bind(acc,record_input,version_id):
                snapshot=record_input.version['_packet_snapshot']
                for key in ('route_identity','content_hash','skill_version_id'):
                    self.expected.setdefault(key,deepcopy(snapshot[key]))
                self.assertEqual(snapshot['route_identity']['model_id'],self.model_id)
                self.assertEqual(snapshot['route_identity']['provider_id'],self.provider_id)
                self.capacity_snapshot=deepcopy(snapshot['capacity_contract'])
                self.stage_capacity=deepcopy(snapshot['extract_profile']['capacity_contract'])
                self.assert_frozen(snapshot,'admission')
                value=bind(acc,record_input,version_id);self.assert_frozen(acc.item_snapshot['packet_v2'],'bind');return value
            def observe_qualify(acc,*a,**kw):
                self.assert_frozen(acc.item_snapshot['packet_v2'],'adoption');return qualify(acc,*a,**kw)
            with patch.object(tasks,'_call_llm_with_tools',side_effect=self.model),patch.object(tables.TableRowAccumulator,'bind_items',observe_bind),patch.object(evidence,'qualify',observe_qualify):
                run=self.http.post(result['runtime_bridge']['trial']['endpoint'],json=dict(inputs=dict(encounter=dict(encounter_id=self.eid,version_id=self.vid))))
            self.assertEqual(run.status_code,200,run.text)
            run_id=run.headers['X-Run-Id']
            with self.connection() as conn:
                parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
                report=json.loads(parent['output_object_json'] or '{}')
                self.assertIn('items',report,parent['error_text'])
                ledger=store.packet_items(conn,run_id)
            if dest:=os.environ.get('B2_JUNCTION1_EVIDENCE'):
                from app.services.per_check_packet_contract import digest
                Path(dest,domain+'-diagnostic.json').write_text(json.dumps(dict(
                    parent={k:parent[k] for k in ('run_id','skill_id','skill_version_id','status','error_stage','error_text')},
                    completion=report.get('completion'),extracts=self.extract_calls,
                    packets=[dict(item_key=row['item_key'],status=row['status'],
                        frozen_input_sha256=digest(json.loads(row['frozen_input_json'])),
                        result_sha256=digest(json.loads(row['result_json']))) for row in ledger]),
                    ensure_ascii=False,indent=2)+'\n')
            self.assertEqual([len(pairs) for pairs in self.judge_calls],[4,3])
            self.assertNotIn(self.judge_calls[0][0],self.judge_calls[1])
            self.assertEqual(len(self.extract_calls),1)
            self.assertEqual([m['text'] for m in self.extract_calls[0]['materials']],['记录明确未发现甲。随后更正：存在乙。'])
            validate_saved(report)
            completion=report['completion']
            self.assertEqual({k:completion[k] for k in ('status','expected_pairs','resolved_pairs','model_pairs','host_pairs','uncompleted_pairs','clinical_manual_pairs')},
                dict(status='partial',expected_pairs=4,resolved_pairs=3,model_pairs=3,host_pairs=0,uncompleted_pairs=1,clinical_manual_pairs=1))
            self.assertEqual(completion['expected_pairs'],completion['model_pairs']+completion['host_pairs']+completion['uncompleted_pairs'])
            enumeration=report['preparation_coverage']['source_enumeration']
            self.assertEqual(sum(c['total'] for c in enumeration['counts'].values()),8)
            self.assertEqual(sum(c['included'] for c in enumeration['counts'].values()),2)
            background=report['preparation_coverage']['source_sets']
            self.assertEqual(sum(len(s['members']) for s in background.values()),7)
            self.assertTrue(all(s['enumeration_complete'] for s in background.values()))
            self.assert_frozen(json.loads(parent['options_json'])['_packet_execution'],'persisted_admission')
            self.assert_frozen(report['coverage_snapshot']['packet_v2'],'persisted_report')
            detail=self.http.get('/api/v1/skill-editor/previews/'+run_id)
            from app.services.skill_result_view_service import result_reader_view
            self.assertEqual(detail.status_code, 200, detail.text)
            self.assertEqual(detail.json()['output_object'], result_reader_view(report, role='admin' if detail.json()['technical_access'] else 'member'))
            historical = detail.json()['output_object']['coverage_snapshot']['packet_v2']
            technical = detail.json()['technical_access']
            if not technical:
                self.assertNotIn('api_base_fingerprint', json.dumps(historical))
            self.assert_frozen(historical,'history',technical=technical)
            self.assertTrue({'admission','bind','request','adoption','persisted_admission','persisted_report','history'}<=set(self.seen))
            self.assertEqual(len(ledger),1)
            request=json.loads(ledger[0]['frozen_input_json'])['request']
            self.assertTrue(any('结构摘要不可丢失' in m['text'] for m in request['manifest']['host_map'].values()))
            reopened=self.http.get(self.path(edited)+'/bridge')
            self.assertEqual(reopened.status_code,200,reopened.text)
            generation=next(g for g in reopened.json()['data']['generations'] if g['apply_result']['version_id']==result['version_id'])
            self.assertIn(run_id,generation['preview_run_ids'])
            receipts.append(dict(domain=domain,form_id=d['form_draft_id'],version_id=result['version_id'],run_id=run_id,
                completion=completion,model_calls=0,response_substitutions=dict(narrative=len(self.extract_calls),judgment=[len(x) for x in self.judge_calls]),
                frozen_fields=self.expected,consumers=sorted(set(self.seen)),history_equal=True,author_json_edits=0))
            if dest:=os.environ.get('B2_JUNCTION1_EVIDENCE'):
                Path(dest).mkdir(parents=True,exist_ok=True)
                Path(dest,domain+'-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        if dest:=os.environ.get('B2_JUNCTION1_EVIDENCE'):
            Path(dest,'junction1-receipt.json').write_text(json.dumps(dict(schema=self.schema,receipts=receipts),ensure_ascii=False,indent=2)+'\n')

    def test_missing_or_changed_approval_blocks_generation_and_trial_without_model(self):
        self.source();d=self.drafted();self.save(d,self.choices(d));p=self.prepare(d);result=self.generate(d,p)
        for capacity in (None,{**self.capacity,'packet_v2':{k:v for k,v in self.capacity['packet_v2'].items() if k!='authoring_defaults'}}):
            with self.subTest(capacity_present=capacity is not None),self.connection() as conn:
                conn.execute('UPDATE llm_model_registry SET model_capacity=%s::jsonb WHERE model_id=%s',(json.dumps(capacity),self.model_id))
                conn.commit()
                self.prepare(d,status=503)
                with patch.object(tasks,'_call_llm_with_tools',side_effect=AssertionError('unapproved model forbidden')):
                    trial=self.http.post(result['runtime_bridge']['trial']['endpoint'],json=dict(inputs=dict(encounter=dict(encounter_id=self.eid,version_id=self.vid))))
                self.assertIn(trial.status_code,(409,422),trial.text)
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE skill_id=%s',(result['skill_id'],)).fetchone()['n'],0)
        value=deepcopy(self.capacity);value['packet_v2']['authoring_defaults']['temperature']=0.2
        with self.connection() as conn:conn.execute('UPDATE llm_model_registry SET model_capacity=%s::jsonb WHERE model_id=%s',(json.dumps(value),self.model_id))
        with patch.object(tasks,'_call_llm_with_tools',side_effect=AssertionError('changed approval forbidden')):
            trial=self.http.post(result['runtime_bridge']['trial']['endpoint'],json=dict(inputs=dict(encounter=dict(encounter_id=self.eid,version_id=self.vid))))
        self.assertIn(trial.status_code,(409,422),trial.text)

    def test_saved_generation_ignores_pending_form_but_rechecks_reference_acl_identity_and_bytes(self):
        self.source()
        fid,doc=self.document('依据A');other,_=self.document('候选B')
        answers=self.scope_answers('medication');answers['C3']['standards'][0].update(mode='reference',file_ids=[fid])
        d=self.complete(self.confirmed(basis=[fid],answers=answers))[0]
        # Use the same confirmed base-source authoring prerequisite, then keep
        # this test's reference-only background choice and all reference gates.
        payload=self.choices(d);payload['confirmation']['background_source_ids']=[]
        saved=self.save(d,payload);first=self.generate(d,self.prepare(d))
        # Two generations share the form revision. The second must use its own
        # frozen selection, even if an earlier generation has a bad basis.
        payload.update(expected_bridge_revision=saved['bridge_revision'],request_id=str(uuid4()));payload['confirmation']['columns']=[]
        self.save(d,payload);second=self.generate(d,self.prepare(d))
        with self.connection() as conn:
            versions=[conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(r['version_id'],)).fetchone() for r in (first,second)]
            self.assertNotEqual(refs.candidate(versions[0])['source']['runtime_bridge']['generation_key'],refs.candidate(versions[1])['source']['runtime_bridge']['generation_key'])
            self.assertEqual({m['file_id'] for m in refs.candidate(versions[1])['members']},{fid})
            form=conn.execute('SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s',(d['form_draft_id'],)).fetchone()
            self.assertEqual(len({g['source_revision'] for g in form['generation_json']['generations']}),1)
            # Re-attach after a lost receipt, with an adversarial earlier
            # generation. This detects revision-based selection at the real
            # attach boundary, rather than only testing a helper's lookup.
            from psycopg.types.json import Jsonb
            data=deepcopy(form['generation_json']);data['generations'][0]['reference_basis']=refs.build_candidate(conn,
                skill_id=first['skill_id'],file_ids=[other],source=dict(kind='synthetic-old-generation'),user_id=self.owner,is_admin=True)
            conn.execute('UPDATE authoring_form_drafts SET generation_json=%s WHERE form_draft_id=%s',(Jsonb(data),d['form_draft_id']))
            meta=refs.meta(versions[1]);source=meta['form_source'];meta.pop('reference_basis')
            conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',(json.dumps(meta),second['version_id']))
            refs.attach_candidate(conn,skill_id=second['skill_id'],version_id=second['version_id'],source=source,user_id=self.owner,is_admin=True)
            reattached=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(second['version_id'],)).fetchone()
            self.assertEqual({m['file_id'] for m in refs.candidate(reattached)['members']},{fid})
            # An edited, unadopted asset choice is not a new generated version.
            conn.execute('UPDATE authoring_form_drafts SET form_json=%s,revision=revision+1 WHERE form_draft_id=%s',
                (Jsonb(dict(form['form_json'],basis_file_ids=[other],notes='未采用的编辑')),d['form_draft_id']))
        def freeze(version,is_admin=True):
            with self.connection() as conn:
                refs.freeze(conn,skill_id=version['skill_id'],version=dict(version),user_id=self.owner,is_admin=is_admin,
                    run_purpose='studio_eval',options={},run_id='synthetic-'+uuid4().hex)
        for version in versions:freeze(version)
        with self.connection() as conn:
            conn.execute("UPDATE files SET visibility_scope='user',owner_user_id=%s WHERE file_id=%s",(self.other,fid))
        with self.connection() as conn:
            value=dict(versions[1]);refs.freeze(conn,skill_id=value['skill_id'],version=value,user_id=self.owner,is_admin=False,
                run_purpose='studio_eval',options={},run_id='revoked-reference')
            self.assertTrue(value['_unavailable_references'])
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s',(self.owner,fid))
            conn.execute("UPDATE files SET file_sha256='changed' WHERE file_id=%s",(fid,))
        with self.assertRaisesRegex(ValueError,'reference_document_changed'):freeze(versions[1])
        import hashlib
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM files WHERE file_id=%s',(fid,)).fetchone()
            path=Path(row['stored_path']);original=path.read_bytes()
            conn.execute('UPDATE files SET file_sha256=%s WHERE file_id=%s',(hashlib.sha256(original).hexdigest(),fid))
        path.write_bytes(b'changed bytes')
        with self.assertRaisesRegex(ValueError,'reference_file_content_changed'):freeze(versions[1])
