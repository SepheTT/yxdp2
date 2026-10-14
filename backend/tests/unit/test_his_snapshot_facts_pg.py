"""Real isolated PG generations, publication fencing, frozen readonly medications."""
from tests.support import test_env  # noqa: F401
import json
from unittest.mock import patch
from tests.unit import test_his_snapshot_reading_pg as reading
from tests.support.his_facts import detail,CATALOG
from app.services import patient_record_facts_storage as store, patient_record_facts as facts
from app.services.patient_record_medication_service import load_medication_snapshot,medication_list_for_scope
from app.services.patient_record_medication_contract import MedicationScope


class HisFactsPGTests(reading.SnapshotReadingPGTests):
    def setUp(self):
        super().setUp()
        for p in (patch.object(store,'get_conn',self.connection),patch.object(store,'call_model',side_effect=AssertionError('model forbidden'))):
            p.start();self.addCleanup(p.stop)

    def create(self,*rows):
        source=self.seed(empty=True)
        with self.connection() as c:
            for row in rows:
                c.execute('INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,visit_date,data_content,data_json) VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb)',
                    (source+':'+row['id'],source,row['data_source'],row['data_type'],row['visit_date'],row['data_content'],json.dumps(row['data_json'])))
        result=self.read(source);self.freeze(result);self.confirm(result['version_id'])
        with self.connection() as c:
            c.execute("UPDATE encounter_versions SET source_metadata_json=jsonb_set(source_metadata_json,'{fact_mapping_version}','\"mda-medication-treatment/v1\"') WHERE version_id=%s",(result['version_id'],))
            c.execute("UPDATE encounter_versions SET source_metadata_json=jsonb_set(source_metadata_json,'{processing_mode}','\"readable_only\"') WHERE version_id=%s",(result['version_id'],))
            version=c.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(result['version_id'],)).fetchone()
            gid=store.schedule(c,version)
        return source,version,gid

    def drain(self,gid):
        for _ in range(5):
            store.process_step(gid)
            with self.connection() as c:r=c.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
            if r['status']!='pending':
                self.assertEqual(r['status'],'published',r['error_code']);return r
        self.fail('fact jobs did not finish')

    def scope(self,v,g):
        frozen=json.loads(g['snapshot_json'])
        return MedicationScope(**{k:v[k] for k in ('encounter_id','version_id','parse_run_id','file_sha256')},
            structure_id=g['structure_id'],generation_id=g['generation_id'],expected_page_count=None,source_kind='mda_medcase',
            manifest_ref=frozen['manifest_ref'],expected_detail_count=frozen['expected_detail_count'])

    def test_readable_only_scans_zero_model_publish_counts_order_sources_and_acl(self):
        _,v,gid=self.create(detail('z'),detail('a'),detail('v',typ='V_MEDICATION'),detail('n',typ='COURSE_INFO',source='COURSE_RECORD'))
        with patch.object(store,'call_model',side_effect=AssertionError('model forbidden')) as call:
            for _ in range(3):store.pending()
            g=self.drain(gid)
            for _ in range(3):store.pending()
            call.assert_not_called()
        with self.connection() as c:
            sources=c.execute('SELECT * FROM encounter_fact_sources WHERE generation_id=%s',(gid,)).fetchall()
            self.assertEqual(len(sources),2);self.assertTrue(all(s['page_no'] is None for s in sources))
            self.assertEqual(c.execute('SELECT count(*) AS n FROM document_parse_pages WHERE parse_run_id=%s',(v['parse_run_id'],)).fetchone()['n'],0)
        url='/api/v1/patient-records/versions/'+v['version_id']+'/facts'
        client=self.client();client._transport.raise_server_exceptions=True
        r=client.get(url+'/summary');self.assertEqual(r.status_code,200,r.text);summary=r.json()['data']
        self.assertEqual(len(summary['dimensions']),8);self.assertEqual(summary['dimensions']['medication_order']['count'],2)
        self.assertEqual(summary['medications']['coverage']['base_medication_count'],2)
        self.assertEqual(summary['processing_mode'],'readable_only')
        self.assertEqual(self.client().get(url).status_code,200)
        self.assertEqual(self.client(self.other).get(url).status_code,404)
        self.assertEqual(self.client(role='admin').get(url).status_code,200)
        self.assertEqual(self.client(profile='chat_first').get(url).status_code,403)
        self.assertEqual(self.client().get(url,params={'parse_run_id':'other'}).status_code,404)

    def test_readonly_repeatable_generation_and_old_frozen_input_retained(self):
        _,v,gid=self.create(detail('a'));old=self.drain(gid);scope=self.scope(v,old)
        with self.connection() as c:
            with self.assertRaises(ValueError):load_medication_snapshot(c,scope)
        def read():
            with self.connection() as c:
                c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY');c.execute('SET LOCAL default_transaction_read_only=on')
                return medication_list_for_scope(c,scope,CATALOG,computed_at='frozen')
        original=read()
        with patch.object(facts,'RULESET','patient_record_facts/hisb3-next'):
            with self.connection() as c:new=store.schedule(c,v)
            self.assertNotEqual(new,gid);self.drain(new)
        self.assertEqual(read(),original)
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()['current_fact_generation_id'],new)
            self.assertEqual(c.execute('SELECT snapshot_json FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()['snapshot_json'],old['snapshot_json'])

    def test_final_expired_lease_rolls_back_sources_and_current_pointer(self):
        _,v,gid=self.create(detail('a'));job=store.claim(gid)
        frozen=json.loads(job['snapshot_json']);w=facts.build_work(frozen)[0];result=facts.advance(w,{},v['version_id'],{},None)
        with patch.object(store,'time') as clock:
            ticks=iter([0,10**12]);clock.time.side_effect=lambda:next(ticks,10**12)
            self.assertFalse(store.publish(job,[(0,result)]))
        with self.connection() as c:
            self.assertIsNone(c.execute('SELECT current_fact_generation_id FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()['current_fact_generation_id'])
            self.assertEqual(c.execute('SELECT count(*) AS n FROM encounter_fact_sources WHERE generation_id=%s',(gid,)).fetchone()['n'],0)

    def test_source_corruption_rejected_without_overwriting_generation(self):
        _,v,gid=self.create(detail('a'));self.drain(gid)
        with self.connection() as c:c.execute("UPDATE document_content_units SET full_text=replace(full_text,'1 mg','9 mg') WHERE parse_run_id=%s",(v['parse_run_id'],))
        url='/api/v1/patient-records/versions/'+v['version_id']+'/facts'
        self.assertEqual(self.client().get(url).status_code,409);self.assertEqual(self.client().get(url+'/summary').status_code,409)

    def test_changed_processing_mode_and_tampered_work_rejected_before_model(self):
        _,v,gid=self.create(detail('a'),detail('n',typ='COURSE_INFO',source='COURSE_RECORD'))
        with self.connection() as c:
            row=c.execute("SELECT * FROM encounter_fact_work_items WHERE generation_id=%s AND input_json::jsonb->>'kind'='his_deferred'",(gid,)).fetchone()
            data=json.loads(row['input_json']);data['kind']='text'
            c.execute('UPDATE encounter_fact_work_items SET input_json=%s WHERE generation_id=%s AND work_index=%s',(facts.encode(data),gid,row['work_index']))
        with patch.object(store,'call_model',side_effect=AssertionError('model forbidden')) as call:
            store.process_step(gid);call.assert_not_called()
        with self.connection() as c:
            self.assertEqual(c.execute('SELECT error_code FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()['error_code'],'COVERAGE_INVALID')
            from app.services import patient_record_sourceqa_jobs as index
            self.assertIsNone(index.schedule_version(c,v['version_id']))

for name in dir(reading.SnapshotReadingPGTests):
    if name.startswith('test_'):setattr(HisFactsPGTests,name,None)
