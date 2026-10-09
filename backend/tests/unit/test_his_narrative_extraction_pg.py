"""Full default and same-version upgrade, using synthetic records and model substitutes."""
from tests.support import test_env  # noqa: F401
import json
from unittest.mock import patch
from tests.unit import test_his_snapshot_facts_pg as legacy
from tests.support.his_facts import detail
from tests.unit.test_patient_record_facts import META, no_fact
from app.services import patient_record_facts_storage as store, patient_record_models as models
from app.services import patient_record_sourceqa_jobs as indexes


class NarrativeExtractionPGTests(legacy.HisFactsPGTests):
    def narrative(self):
        row=detail('n',typ='TEXT',source='ADMISSION_RECORD')
        row.update(data_content='年龄：45岁\n诊断：肺炎',data_json={})
        return row

    def model(self, task, context, *args):
        unit=context['units'][0]
        dim_fields={'patient_record_fact_admin_v1':('basic_info',{'name':'年龄','value':'45岁'}),
                    'patient_record_fact_clinical_v1':('diagnosis',{'name':'肺炎'})}
        if task not in dim_fields: return no_fact(context)
        dim,fields=dim_fields[task]
        return dict(facts=[dict(ref=unit['ref'],dimension=dim,fields=fields)],
                    no_fact=[],needs_review=[],failed=[]),META

    def endpoint(self, v):
        return '/api/v1/patient-records/versions/'+v['version_id']+'/facts/organize-narrative'

    def test_new_import_full_generates_narrative_and_structured_stays_zero_call(self):
        source=self.seed(empty=True)
        with self.connection() as c:
            for row in (detail('m'),detail('t',typ='TREATMENT'),self.narrative()):
                c.execute('INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content,data_json) VALUES(%s,%s,%s,%s,%s,%s::jsonb)',
                    (source+row['id'],source,row['data_source'],row['data_type'],row['data_content'],json.dumps(row['data_json'])))
        result=self.read(source);v=self.freeze(result);self.confirm(v['version_id'])
        self.assertEqual(v['source_metadata_json']['processing_mode'],'full')
        with self.connection() as c:
            gid=store.schedule(c,v)
            works=c.execute('SELECT input_json FROM encounter_fact_work_items WHERE generation_id=%s',(gid,)).fetchall()
            kinds=[json.loads(w['input_json'])['kind'] for w in works]
            self.assertIn('text',kinds);self.assertNotIn('his_deferred',kinds)
            self.assertEqual(indexes.schedule_version(c,v['version_id']),v['version_id'])
        with patch.object(store,'call_model',side_effect=self.model) as call:
            self.drain(gid)
            self.assertEqual({a.args[0] for a in call.call_args_list},{x[0] for x in models.FACT_GROUPS})
            self.assertTrue(all('年龄' in a.args[1]['units'][0]['text'] for a in call.call_args_list))
        result=self.client().get(self.endpoint(v).replace('organize-narrative','summary')).json()['data']
        self.assertEqual(result['narrative_status'],'complete')
        self.assertEqual(result['dimensions']['basic_info']['count'],1)
        self.assertEqual(result['dimensions']['diagnosis']['count'],1)
        self.assertEqual(result['dimensions']['medication_order']['count'],1)
        self.assertEqual(models.MODEL,'qwen3.8-27b')

    def frozen_rows(self, v, gid):
        with self.connection() as c:
            return [c.execute(sql, (arg,)).fetchall() for sql,arg in (
                ('SELECT * FROM files WHERE file_id=%s',v['file_id']),
                ('SELECT * FROM document_content_units WHERE parse_run_id=%s ORDER BY unit_id',v['parse_run_id']),
                ('SELECT * FROM patient_record_structures WHERE version_id=%s ORDER BY structure_id',v['version_id']),
                ('SELECT snapshot_json,coverage_json,failures_json,input_hash FROM encounter_fact_generations WHERE generation_id=%s',gid),
                ('SELECT * FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index',gid),
                ('SELECT * FROM encounter_facts WHERE generation_id=%s ORDER BY occurrence_id',gid),
                ('SELECT * FROM encounter_fact_sources WHERE generation_id=%s ORDER BY source_id',gid))]

    def test_upgrade_same_version_atomic_publish_idempotence_acl_and_frozen_old_generation(self):
        _,v,gid=self.create(detail('m'),self.narrative());self.drain(gid)
        old=self.frozen_rows(v,gid);url=self.endpoint(v)
        for client,code in ((self.client(self.other),404),(self.client(role='viewer'),403),(self.client(profile='chat_first'),403)):
            self.assertEqual(client.post(url).status_code,code)
        r=self.client().post(url);self.assertEqual(r.status_code,200,r.text);new=r.json()['data']['generation_id']
        self.assertNotEqual(new,gid)
        self.assertEqual(self.client().post(url).json()['data']['generation_id'],new)
        with self.connection() as c:
            live=c.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()
            self.assertEqual(live['current_fact_generation_id'],gid)
            self.assertEqual(c.execute('SELECT count(*) AS n FROM encounter_versions WHERE uploaded_by=%s',(self.owner,)).fetchone()['n'],1)
        summary=self.client().get(url.replace('organize-narrative','summary')).json()['data']
        self.assertTrue(summary['has_published']);self.assertEqual(summary['narrative_status'],'running')
        self.assertFalse(summary['can_organize_narrative'])
        self.assertEqual(self.frozen_rows(v,gid),old)
        with patch.object(store,'call_model',side_effect=self.model):self.drain(new)
        self.assertEqual(self.frozen_rows(v,gid),old)
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()['current_fact_generation_id'],new)
            self.assertEqual(c.execute('SELECT count(*) AS n FROM encounter_fact_generations WHERE version_id=%s',(v['version_id'],)).fetchone()['n'],2)

    def test_upgrade_failure_retry_retains_previous_current_and_reuses_full_generation(self):
        _,v,gid=self.create(detail('m'),self.narrative());self.drain(gid);old=self.frozen_rows(v,gid)
        url=self.endpoint(v);new=self.client().post(url).json()['data']['generation_id']
        with patch.object(store,'call_model',side_effect=ValueError('PATIENT_RECORD_QWEN_NOT_REGISTERED')):
            for _ in range(3):store.process_step(new)
        summary=self.client().get(url.replace('organize-narrative','summary')).json()['data']
        self.assertEqual(summary['facts']['status'],'failed');self.assertTrue(summary['can_organize_narrative'])
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()['current_fact_generation_id'],gid)
        self.assertEqual(self.client().post(url).json()['data']['generation_id'],new)
        with patch.object(store,'call_model',side_effect=self.model):self.drain(new)
        self.assertEqual(self.frozen_rows(v,gid),old)

    def test_partial_published_upgrade_retries_in_new_generation_without_rewriting_results(self):
        _,v,gid=self.create(detail('m'),self.narrative());self.drain(gid)
        url=self.endpoint(v);partial=self.client().post(url).json()['data']['generation_id']
        def incomplete(task,context,*args):
            return dict(facts=[],no_fact=[],needs_review=[],failed=[u['ref'] for u in context['units']]),META
        with patch.object(store,'call_model',side_effect=incomplete):self.drain(partial)
        frozen=self.frozen_rows(v,partial)
        summary=self.client().get(url.replace('organize-narrative','summary')).json()['data']
        self.assertEqual(summary['narrative_status'],'partial');self.assertTrue(summary['can_organize_narrative'])
        retry=self.client().post(url).json()['data']['generation_id'];self.assertNotEqual(retry,partial)
        self.assertEqual(self.client().post(url).json()['data']['generation_id'],retry)
        self.assertEqual(self.frozen_rows(v,partial),frozen)
        with patch.object(store,'call_model',side_effect=self.model):self.drain(retry)
        self.assertEqual(self.frozen_rows(v,partial),frozen)

    def test_corruption_and_void_do_not_upgrade_or_enqueue(self):
        _,v,gid=self.create(detail('m'));self.drain(gid)
        url=self.endpoint(v)
        with self.connection() as c:c.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s",(v['version_id'],))
        self.assertEqual(self.client().post(url).status_code,409)
        with self.connection() as c:
            c.execute("UPDATE encounter_versions SET status='active' WHERE version_id=%s",(v['version_id'],))
            c.execute("UPDATE document_content_units SET full_text=replace(full_text,'1 mg','9 mg') WHERE parse_run_id=%s",(v['parse_run_id'],))
        self.assertEqual(self.client().post(url).status_code,409)
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT source_metadata_json FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()['source_metadata_json']['processing_mode'],'readable_only')
            self.assertEqual(c.execute('SELECT count(*) AS n FROM encounter_fact_generations WHERE version_id=%s',(v['version_id'],)).fetchone()['n'],1)


for name in dir(legacy.HisFactsPGTests):
    if name.startswith('test_'):setattr(NarrativeExtractionPGTests,name,None)
