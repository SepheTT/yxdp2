"""Synthetic PG acceptance for background supplements, immutable base and bounded calls."""
from tests.support import test_env  # noqa: F401
import json
import time
from unittest.mock import patch
from tests.unit import test_his_snapshot_facts_pg as legacy
from tests.support.his_facts import detail
from tests.unit.test_patient_record_facts import META, no_fact
from app.services import patient_record_facts_storage as store, patient_record_his_supplement as supplement
from app.services import patient_record_facts as facts
from app.services.patient_record_his_mapping import MAPPING_VERSION


class SupplementTests(legacy.HisFactsPGTests):
    def narrative(self):
        d=detail('n',typ='TEXT',source='ADMISSION_RECORD')
        d.update(data_content='年龄：45岁\n診断：合成肺炎\n体温：38℃\n检验：血红蛋白102g/L\n检查：胸片正常',data_json={})
        return d

    def create_base(self,*extra):
        _,v,gid=self.create(detail('m'),self.narrative(),*extra);self.drain(gid)
        with self.connection() as c:
            c.execute("UPDATE encounter_versions SET source_metadata_json=jsonb_set(source_metadata_json,'{fact_mapping_version}',%s::jsonb) WHERE version_id=%s",(json.dumps(MAPPING_VERSION),v['version_id']))
            v=c.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()
            gid=store.schedule(c,v)
            v=c.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()
        return v,gid

    def generation(self,gid):
        with self.connection() as c:return c.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()

    def pinned(self,v,gid):
        with self.connection() as c:return store.list_facts(c,v,store.parsing.bound_run(c,v),generation_id=gid,page_size=10000)

    def prepare(self,v):
        store.prepare_facts(v['version_id'])
        with self.connection() as c:return c.execute("SELECT generation_id FROM encounter_fact_generations WHERE version_id=%s AND state_json::jsonb->>'supplement_revision'=%s",(v['version_id'],supplement.REVISION)).fetchone()['generation_id']

    def model(self,task,context,*args):
        unit=context['units'][0];allowed=context['allowed_dimensions']
        fields={'patient_record_fact_admin_v1':('basic_info',{'name':'年龄','value':'45岁'}),
                'patient_record_fact_clinical_v1':('diagnosis',{'name':'合成肺炎'}),
                'patient_record_fact_observations_v1':('vital_sign',{'name':'体温','value':'38','unit':'℃'})}
        dim,data=fields[task]
        if dim not in allowed:return no_fact(context)
        return {'facts':[{'ref':unit['ref'],'dimension':dim,'fields':data}],
                'no_fact':[],'needs_review':[],'failed':[]},META

    def test_success_provenance_base_priority_dedupe_and_frozen_read(self):
        v,base=self.create_base();before=self.pinned(v,base);frozen=self.generation(base)
        self.assertIn(v['version_id'],{r['version_id'] for r in store.pending_narrative_versions()})
        new=self.prepare(v);self.assertEqual(new,self.prepare(v))
        with patch.object(store,'call_model',side_effect=self.model) as call:store.process_step(new)
        self.assertGreater(call.call_count,0)
        self.assertEqual(self.generation(new)['status'],'published')
        self.assertEqual(self.pinned(v,base),before)
        for key in ('snapshot_json','input_hash','coverage_json','failures_json'):
            self.assertEqual(self.generation(base)[key],frozen[key])
        after=self.pinned(v,new)['items'];added=[f for f in after if f.get('extraction_method')=='narrative_model']
        self.assertTrue(any(f['dimension']=='vital_sign' for f in added))
        for f in added:
            for s in f['sources']:
                self.assertEqual(s['extraction_method'],'narrative_model')
                self.assertEqual(s['version_id'],v['version_id'])
                with self.connection() as c:
                    text=c.execute('SELECT full_text FROM document_content_units WHERE unit_id=%s AND parse_run_id=%s',(s['unit_id'],v['parse_run_id'])).fetchone()['full_text']
                self.assertIn(s['excerpt'],text)
        base_items=[f for f in after if not f.get('extraction_method')]
        self.assertEqual(len(base_items),before['total'])
        self.assertNotIn(v['version_id'],{r['version_id'] for r in store.pending_narrative_versions()})
        with patch.object(store,'call_model',side_effect=AssertionError('duplicate')):store.process_step(new)
        self.assertEqual(new,self.prepare(v))
        with self.connection() as c:
            snapshot=json.loads(self.generation(new)['snapshot_json'])
            _,digest,_=store.manifest(c,v,pinned=snapshot)
            self.assertEqual(digest,self.generation(new)['input_hash'])

    def test_absent_dimensions_select_only_relevant_group_and_drop_unrequested(self):
        v,base=self.create_base();new=self.prepare(v)
        g=self.generation(new);snapshot=json.loads(g['snapshot_json'])
        snapshot['narrative_supplement']['dimensions']={'lab_result':'absent'}
        w=supplement.build_work(snapshot)[0]
        seen=[]
        def wrong(task,context,*args):
            seen.append((task,context['allowed_dimensions']))
            return {'facts':[{'ref':'u1','dimension':'diagnosis','fields':{'name':'合成肺炎'}}],
                    'no_fact':[],'needs_review':[],'failed':[]},META
        result=facts.advance(w,{},v['version_id'],{},wrong)
        self.assertTrue(seen)
        self.assertTrue(all(task=='patient_record_fact_observations_v1' and dims==['lab_result'] for task,dims in seen))
        self.assertFalse(any(f['dimension']=='diagnosis' for f in result['facts']))

    def test_gap_decision_complete_structured_dimensions_skip_model(self):
        v,base=self.create_base();g=self.generation(base);snap=json.loads(g['snapshot_json'])
        snap['details']=[{'id':s,'data_source':s} for s in ('SUMMARY','LABORATORY_REPORT','DISCHARGE_MEDICATION')]
        items=[{'dimension':d,'fields':{'name':n,'value':'1','result':'1'}} for d,n in
               [('diagnosis','a'),('procedure','a'),('exam_report','a'),('lab_result','a'),('vital_sign','体重'),('vital_sign','身高'),('basic_info','年龄'),('basic_info','性别'),('basic_info','药物过敏')]]
        items[0]['sources']=[{'locator':{'detail_id':'SUMMARY'}}]
        self.assertEqual(supplement.gaps(snap,items),{})
        items[0]['sources']=[{'locator':{'detail_id':'cover'}}]
        snap['details'].append({'id':'cover','data_source':'CASE_COVER'})
        self.assertEqual(set(supplement.gaps(snap,items)),{'diagnosis'})
        with patch.object(supplement,'gaps',return_value={}),patch.object(store,'call_model',side_effect=AssertionError('no gaps')):
            new=self.prepare(v);store.process_step(new)
        self.assertEqual(self.generation(new)['status'],'superseded')
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()['current_fact_generation_id'],base)

    def test_unverifiable_fact_rejected_verified_siblings_and_base_survive(self):
        v,base=self.create_base();new=self.prepare(v);old=self.pinned(v,base)
        def hallucinate(task,context,*args):
            return {'facts':[{'ref':'u1','dimension':'lab_result','fields':{'name':'不存在的检验','result':'9999'}}],
                    'no_fact':[],'needs_review':[],'failed':[]},META
        with patch.object(store,'call_model',side_effect=hallucinate):store.process_step(new)
        after=self.pinned(v,new)['items']
        self.assertFalse(any('9999' in str(f['fields']) for f in after))
        self.assertEqual(self.pinned(v,base),old)
        self.assertEqual(new,self.prepare(v))

    def test_budget_survives_failure_and_never_exceeds_version_limit(self):
        v,base=self.create_base()
        allowance=max(1,supplement.get_settings().llm_retry_attempts+1)
        with patch.object(supplement,'MAX_CALLS',allowance):new=self.prepare(v)
        with patch.object(store,'call_model',side_effect=self.model) as call:store.process_step(new)
        self.assertEqual(call.call_count,1)
        state=json.loads(self.generation(new)['state_json'])
        self.assertEqual(state['model_call_attempts'],1)
        self.assertEqual(state['reserved_transport_attempts'],allowance)
        with patch.object(store,'call_model',side_effect=AssertionError('budget reset')):store.process_step(new)
        self.assertEqual(new,self.prepare(v))

    def test_unused_transport_retry_reservations_return_only_after_audit_proof(self):
        v,base=self.create_base();allowance=max(1,supplement.get_settings().llm_retry_attempts+1)
        with patch.object(supplement,'MAX_CALLS',allowance+2):new=self.prepare(v)
        calls=[]
        def model(*args):calls.append(args[0]);return self.model(*args)
        with patch.object(supplement,'_audit_count',side_effect=lambda *args:len(calls)),patch.object(store,'call_model',side_effect=model):store.process_step(new)
        state=json.loads(self.generation(new)['state_json'])
        self.assertEqual(state['model_call_attempts'],3)
        self.assertEqual(state['reserved_transport_attempts'],3)
        self.assertEqual(state['audited_successful_transport_attempts'],3)

    def test_runtime_configuration_failure_stops_after_one_attempt(self):
        from app.llm.key_manager import EncryptionKeyMissing
        v,base=self.create_base();new=self.prepare(v);old=self.pinned(v,base)
        with patch.object(store,'call_model',side_effect=EncryptionKeyMissing('synthetic')) as call:store.process_step(new)
        self.assertEqual(call.call_count,1)
        g=self.generation(new);state=json.loads(g['state_json'])
        self.assertEqual(g['status'],'failed');self.assertEqual(state['model_call_attempts'],1)
        self.assertEqual(state['model_calls'],0);self.assertEqual(state['failure_type'],'EncryptionKeyMissing')
        self.assertEqual(self.pinned(v,base),old)

    def test_pdf_not_scheduled_and_timeout_stays_isolated(self):
        v,base=self.create_base()
        old=self.pinned(v,base)
        with self.connection() as c:c.execute("UPDATE encounter_versions SET source_kind='pdf' WHERE version_id=%s",(v['version_id'],))
        self.assertNotIn(v['version_id'],{r['version_id'] for r in store.pending_narrative_versions()})
        with self.connection() as c:c.execute("UPDATE encounter_versions SET source_kind='mda_medcase' WHERE version_id=%s",(v['version_id'],))
        with patch.object(supplement,'MAX_SECONDS',0):new=self.prepare(v)
        with patch.object(store,'call_model',side_effect=AssertionError('timeout')):store.process_step(new)
        self.assertEqual(self.generation(new)['status'],'published')
        self.assertEqual(json.loads(self.generation(new)['coverage_json'])['narrative_status'],'partial')
        self.assertEqual(json.loads(self.generation(new)['state_json'])['model_call_attempts'],0)
        self.assertEqual(self.pinned(v,base),old)

    def test_early_v2_frozen_marker_absence_remains_readable_and_supplementable(self):
        v,base=self.create_base();snapshot=json.loads(self.generation(base)['snapshot_json'])
        snapshot.pop('structured_fields_revision')
        with self.connection() as c:
            _,digest,verified=store.manifest(c,v,pinned=snapshot)
            self.assertNotIn('structured_fields_revision',verified)
            c.execute('UPDATE encounter_fact_generations SET snapshot_json=%s,input_hash=%s WHERE generation_id=%s',
                      (facts.encode(snapshot),digest,base))
        old=self.pinned(v,base);new=self.prepare(v)
        with patch.object(store,'call_model',side_effect=self.model):store.process_step(new)
        self.assertEqual(self.generation(new)['status'],'published')
        self.assertEqual(self.pinned(v,base),old)
        self.assertNotIn('structured_fields_revision',json.loads(self.generation(new)['snapshot_json']))

    def test_publication_rechecks_corrupted_model_source_against_actual_original(self):
        v,base=self.create_base();old=self.pinned(v,base);new=self.prepare(v);real=facts.advance
        def corrupted(*args,**kwargs):
            result=real(*args,**kwargs)
            for f in result['facts']:
                for s in f['sources']:s['excerpt']='虚构位置'
            return result
        with patch.object(store,'call_model',side_effect=self.model),patch.object(facts,'advance',side_effect=corrupted):store.process_step(new)
        self.assertEqual(self.generation(new)['status'],'failed')
        self.assertEqual(self.pinned(v,base),old)
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()['current_fact_generation_id'],base)

    def test_conflicting_literal_values_are_parallel_and_structured_value_is_retained(self):
        from tests.unit.test_his_structured_facts import row
        raw={'age':'44','gender':'男','weight':'60','height':'170'}
        v,base=self.create_base(row('SUMMARY','CASE_INFO',json.dumps(raw,ensure_ascii=False),raw,id='s'))
        new=self.prepare(v)
        with patch.object(store,'call_model',side_effect=self.model):store.process_step(new)
        items=self.pinned(v,new)['items'];ages=[f for f in items if f['dimension']=='basic_info' and f['fields'].get('name')=='年龄']
        self.assertTrue(any(f['fields']['value']=='44' and not f.get('extraction_method') for f in ages))
        self.assertTrue(any(f['fields']['value']=='45岁' and f.get('extraction_method')=='narrative_model' for f in ages))

    def due(self,gid):
        with self.connection() as c:
            c.execute("UPDATE encounter_fact_generations SET state_json=jsonb_set(state_json::jsonb,'{next_retry_at}','0')::text WHERE generation_id=%s",(gid,))

    def selected(self,v):
        return v['version_id'] in {r['version_id'] for r in store.pending_narrative_versions()}

    def test_environment_retry_backoff_cap_same_receipt_and_visible_reason(self):
        from app.llm.key_manager import EncryptionKeyMissing
        v,base=self.create_base();gid=self.prepare(v);old=self.pinned(v,base)
        with patch.object(store,'call_model',side_effect=EncryptionKeyMissing('synthetic')) as model:
            for attempt in range(1,supplement.MAX_ATTEMPTS+1):
                start=time.time();store.process_step(gid)
                g=self.generation(gid);state=json.loads(g['state_json'])
                self.assertEqual(g['attempts'],attempt)
                self.assertEqual(state['failure_class'],'environment')
                self.assertGreaterEqual(state['next_retry_at'],start+supplement.RETRY_SECONDS*attempt)
                self.assertFalse(self.selected(v))
                self.assertEqual(self.prepare(v),gid)
                self.assertEqual(self.generation(gid)['status'],'failed')
                self.due(gid)
                if attempt<supplement.MAX_ATTEMPTS:
                    self.assertTrue(self.selected(v));self.assertEqual(self.prepare(v),gid)
                    self.assertEqual(self.prepare(v),gid)
                else:
                    self.assertFalse(self.selected(v));self.assertEqual(self.prepare(v),gid)
                    self.assertTrue(state['retry_exhausted'])
                    self.assertEqual(g['error_code'],'HIS_SUPPLEMENT_RETRY_EXHAUSTED')
                    store.process_step(gid)
            self.assertEqual(model.call_count,supplement.MAX_ATTEMPTS)
        self.assertEqual(self.pinned(v,base),old)
        with self.connection() as c:
            self.assertEqual(c.execute("SELECT count(*) n FROM encounter_fact_generations WHERE version_id=%s AND state_json::jsonb->>'supplement_revision'=%s",(v['version_id'],supplement.REVISION)).fetchone()['n'],1)
        data=self.client().get('/api/v1/patient-records/versions/'+v['version_id']+'/facts/summary').json()['data']
        self.assertTrue(any(x['reason_code']=='HIS_SUPPLEMENT_RETRY_EXHAUSTED' for x in data['failures']))

    def test_legacy_environment_and_unknown_receipts_naturally_resume(self):
        v,base=self.create_base();gid=self.prepare(v)
        for kind in ('EncryptionKeyMissing',None):
            state=json.loads(self.generation(gid)['state_json'])
            for key in ('failure_class','next_retry_at'):state.pop(key,None)
            if kind:state['failure_type']=kind
            else:state.pop('failure_type',None)
            with self.connection() as c:
                c.execute("UPDATE encounter_fact_generations SET status='failed',attempts=1,error_code='FACT_STEP_FAILED',state_json=%s,updated_at=%s WHERE generation_id=%s",(facts.encode(state),'2026-01-01T00:00:00+00:00',gid))
            self.assertTrue(self.selected(v));self.assertEqual(self.prepare(v),gid)
            self.assertEqual(self.generation(gid)['status'],'pending')

    def test_content_failure_never_automatically_retries(self):
        v,base=self.create_base();gid=self.prepare(v)
        with patch.object(store,'call_model',side_effect=ValueError('MODEL_OUTPUT_MALFORMED')):store.process_step(gid)
        self.assertEqual(self.generation(gid)['status'],'failed')
        self.assertEqual(json.loads(self.generation(gid)['state_json'])['failure_class'],'content')
        self.due(gid);self.assertFalse(self.selected(v));self.assertEqual(self.prepare(v),gid)
        with patch.object(store,'call_model',side_effect=AssertionError('content retry')) as model:store.process_step(gid)
        model.assert_not_called()
        # Known old content code is also terminal without a new failure_class.
        with self.connection() as c:
            state=json.loads(self.generation(gid)['state_json']);state.pop('failure_class',None)
            c.execute("UPDATE encounter_fact_generations SET error_code='FIELD_NOT_IN_EXCERPT',state_json=%s WHERE generation_id=%s",(facts.encode(state),gid))
        self.assertFalse(self.selected(v))

    def test_environment_retry_preserves_successful_groups_and_budget(self):
        v,base=self.create_base();gid=self.prepare(v);old=self.pinned(v,base);seen=[]
        def interrupted(task,*args):
            seen.append(task)
            if task=='patient_record_fact_observations_v1':raise ConnectionError('synthetic')
            return self.model(task,*args)
        with patch.object(store,'call_model',side_effect=interrupted):store.process_step(gid)
        self.assertEqual(seen,['patient_record_fact_clinical_v1','patient_record_fact_observations_v1'])
        saved=json.loads(self.generation(gid)['state_json']);self.assertEqual(saved['failure_class'],'environment')
        with self.connection() as c:
            checkpoints=[json.loads(r['result_json']) for r in c.execute('SELECT result_json FROM encounter_fact_work_items WHERE generation_id=%s',(gid,))]
        self.assertIn('patient_record_fact_clinical_v1',checkpoints[0]['group_results'])
        self.due(gid);self.prepare(v);seen=[]
        self.assertIsNone(self.generation(gid)['error_code'])
        # Independently prove publication clears a stale column, even if a
        # pre-fix preparation left it behind.
        with self.connection() as c:
            c.execute("UPDATE encounter_fact_generations SET error_code='HIS_SUPPLEMENT_ENVIRONMENT_FAILED' WHERE generation_id=%s",(gid,))
        def recovered(task,*args):seen.append(task);return self.model(task,*args)
        with patch.object(store,'call_model',side_effect=recovered):store.process_step(gid)
        self.assertNotIn('patient_record_fact_clinical_v1',seen)
        self.assertEqual(self.generation(gid)['status'],'published')
        self.assertIsNone(self.generation(gid)['error_code'])
        state=json.loads(self.generation(gid)['state_json'])
        for key in ('failure_type','failure_class','failure_code','next_retry_at','retry_exhausted'):
            self.assertNotIn(key,state)
        self.assertEqual(state['model_call_attempts'],saved['model_call_attempts']+len(seen))
        self.assertGreater(state['reserved_transport_attempts'],saved['reserved_transport_attempts'])
        self.assertEqual(self.pinned(v,base),old)
        self.assertEqual(self.prepare(v),gid);self.assertFalse(self.selected(v))
        summary=self.client().get('/api/v1/patient-records/versions/'+v['version_id']+'/facts/summary').json()['data']
        self.assertIsNone(summary['facts']['error_code'])
        self.assertFalse(any(x['reason_code']=='HIS_SUPPLEMENT_ENVIRONMENT_FAILED' for x in summary['failures']))

    def test_publication_busy_version_requeues_without_attempt_or_repeated_calls(self):
        v,base=self.create_base();gid=self.prepare(v)
        with self.connection() as holder:
            holder.execute('SELECT version_id FROM encounter_versions WHERE version_id=%s FOR UPDATE',(v['version_id'],))
            with patch.object(store,'call_model',side_effect=self.model):store.process_step(gid)
        row=self.generation(gid)
        self.assertEqual(row['status'],'pending');self.assertEqual(row['attempts'],0)
        self.assertIsNone(row['lease_token'])
        with patch.object(store,'call_model',side_effect=AssertionError('completed work repeated')) as call:
            store.process_step(gid)
        call.assert_not_called();self.assertEqual(self.generation(gid)['status'],'published')

    def test_mid_group_call_and_time_budget_publish_verified_siblings_partial(self):
        for kind in ('calls','seconds'):
            with self.subTest(kind=kind):
                v,base=self.create_base();old=self.pinned(v,base)
                allowance=max(1,supplement.get_settings().llm_retry_attempts+1)
                with patch.object(supplement,'MAX_CALLS',allowance if kind=='calls' else 128):gid=self.prepare(v)
                expired=False
                real_monotonic=time.monotonic
                def clock():return real_monotonic()+(1000 if expired else 0)
                def model(*args):
                    nonlocal expired
                    result=self.model(*args)
                    if kind=='seconds':expired=True
                    return result
                with patch.object(supplement.time,'monotonic',side_effect=clock),patch.object(store,'call_model',side_effect=model) as call:
                    store.process_step(gid)
                self.assertEqual(call.call_count,1)
                row=self.generation(gid);cov=json.loads(row['coverage_json'])
                self.assertEqual(row['status'],'published');self.assertEqual(cov['narrative_status'],'partial')
                self.assertIsNone(row['error_code'])
                self.assertTrue(any(f.get('extraction_method')=='narrative_model' for f in self.pinned(v,gid)['items']))
                self.assertTrue(any(f['reason_code']=='HIS_SUPPLEMENT_BUDGET_EXHAUSTED' for f in json.loads(row['failures_json'])))
                with self.connection() as c:
                    results=[json.loads(r['result_json']) for r in c.execute('SELECT result_json FROM encounter_fact_work_items WHERE generation_id=%s',(gid,))]
                gaps=[o for r in results for o in r['outcomes'] if o.get('reason_code')=='HIS_SUPPLEMENT_BUDGET_EXHAUSTED']
                self.assertTrue(gaps);self.assertTrue(all(o['status']=='needs_review' for o in gaps))
                self.assertEqual(self.pinned(v,base),old)

    def test_model_configuration_codes_retry_but_authorization_and_policy_stop(self):
        for code in ('PATIENT_RECORD_MODEL_MISMATCH','PATIENT_RECORD_QWEN_AMBIGUOUS','MODEL_MOCK_REJECTED',
                     'MODEL_NOT_AUTHORIZED','FORBIDDEN_MODEL_CONFIGURATION'):
            with self.subTest(code=code):
                retry=code not in {'MODEL_NOT_AUTHORIZED','FORBIDDEN_MODEL_CONFIGURATION'}
                v,base=self.create_base();gid=self.prepare(v)
                with patch.object(store,'call_model',side_effect=ValueError(code)):store.process_step(gid)
                self.assertEqual(self.generation(gid)['status'],'failed')
                state=json.loads(self.generation(gid)['state_json'])
                self.assertEqual(state['failure_class'],'environment' if retry else 'content')
                # A pre-fix receipt already labelled these configuration codes
                # as content. The corrected classifier must recover it too.
                if retry:
                    state['failure_class']='content'
                    with self.connection() as c:
                        c.execute('UPDATE encounter_fact_generations SET state_json=%s,error_code=%s WHERE generation_id=%s',
                                  (facts.encode(state),code,gid))
                self.due(gid);self.assertEqual(self.selected(v),retry)
                self.prepare(v)
                self.assertEqual(self.generation(gid)['status'],'pending' if retry else 'failed')
                if retry:
                    with patch.object(store,'call_model',side_effect=self.model):store.process_step(gid)
                    self.assertEqual(self.generation(gid)['status'],'published')

    def test_scan_prefers_small_mapping_marker_and_supports_legacy_coverage(self):
        v,base=self.create_base()
        self.assertEqual(json.loads(self.generation(base)['state_json'])['mapping_version'],MAPPING_VERSION)
        # A SQL short-circuit trap proves coverage is not parsed on the fast path.
        with self.connection() as c:
            c.execute("UPDATE encounter_fact_generations SET coverage_json='not json' WHERE generation_id=%s",(base,))
        self.assertTrue(self.selected(v))
        with self.connection() as c:
            c.execute('UPDATE encounter_fact_generations SET state_json=%s,coverage_json=%s WHERE generation_id=%s',
                      ('{}',facts.encode({'mapping_version':MAPPING_VERSION}),base))
        self.assertTrue(self.selected(v))

    def test_cleanup_counts_only_and_apply_is_limited_to_published_supplements(self):
        import importlib.util
        from pathlib import Path
        from psycopg.rows import tuple_row
        spec=importlib.util.spec_from_file_location('his_cleanup',Path(__file__).resolve().parents[3]/'scripts/dev/clear_his_supplement_error_codes.py')
        script=importlib.util.module_from_spec(spec);spec.loader.exec_module(script)
        v,base=self.create_base();gid=self.prepare(v)
        for status,marker,error,expected in (('published',True,'old',1),('pending',True,'old',0),
                ('failed',True,'old',0),('superseded',True,'old',0),('published',False,'old',0),('published',True,None,0)):
            with self.subTest(status=status,marker=marker,error=error),self.connection() as c:
                state=facts.encode({'supplement_revision':supplement.REVISION} if marker else {})
                c.execute('UPDATE encounter_fact_generations SET status=%s,state_json=%s,error_code=%s WHERE generation_id=%s',
                          (status,state,error,gid))
                before=c.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
                with c.cursor(row_factory=tuple_row) as cursor:
                    self.assertEqual(script.cleanup(cursor),expected)
                self.assertEqual(c.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone(),before)
                with c.cursor(row_factory=tuple_row) as cursor:
                    self.assertEqual(script.cleanup(cursor,apply=True),expected)
                after=c.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
                self.assertEqual(after,{**before,'error_code':None} if expected else before)

    def test_killed_child_expired_lease_uses_backoff_and_cap(self):
        v,base=self.create_base();gid=self.prepare(v)
        for attempt in range(1,4):
            job=store.claim(gid);self.assertEqual(job['attempts'],attempt)
            with self.connection() as c:c.execute('UPDATE encounter_fact_generations SET lease_until=0 WHERE generation_id=%s',(gid,))
            self.assertIsNone(store.claim(gid));g=self.generation(gid)
            state=json.loads(g['state_json']);self.assertEqual(state['failure_class'],'environment')
            self.assertEqual(state['failure_code'],'FACT_WORKER_INTERRUPTED')
            self.assertFalse(self.selected(v));self.due(gid)
            if attempt<3:self.assertTrue(self.selected(v));self.prepare(v)
            else:self.assertFalse(self.selected(v));self.assertTrue(state['retry_exhausted'])

    def test_failure_classification_no_exception_text_and_policy_stops(self):
        from app.llm.key_manager import EncryptionKeyMissing
        from app.llm.provider_quota import ProviderQuotaExhausted
        for exc in (EncryptionKeyMissing('synthetic'),ConnectionError('synthetic'),TimeoutError('synthetic'),
                    ProviderQuotaExhausted('Arrearage',429),ValueError('PROVIDER_NOT_CONFIGURED')):
            self.assertEqual(supplement.failure_class(exc),'environment')
        for code in ('MODEL_OUTPUT_MALFORMED','MODEL_OUTPUT_TRUNCATED','FIELD_NOT_IN_EXCERPT',
                     'SOURCE_MEMBERSHIP_INVALID','FORBIDDEN_MODEL_CONFIGURATION'):
            self.assertEqual(supplement.failure_class(ValueError(code)),'content')



for name in dir(legacy.HisFactsPGTests):
    if name.startswith('test_') and name not in SupplementTests.__dict__:setattr(SupplementTests,name,None)
