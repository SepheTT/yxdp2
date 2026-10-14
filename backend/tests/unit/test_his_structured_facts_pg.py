"""v2 atomic persisted facts, provenance and no model jobs in an isolated schema."""
from tests.support import test_env  # noqa: F401
import json
from unittest.mock import patch
from tests.unit import test_his_snapshot_reading_pg as reading
from tests.support.his_facts import detail
from tests.unit.test_his_structured_facts import row
from app.services import patient_record_facts_storage as store

class StructuredFactsPGTests(reading.SnapshotReadingPGTests):
    def test_new_projection_dedup_missing_summary_acl_and_original_integrity(self):
        source=self.seed(empty=True)
        rows=[detail('a',source='TEMPORARY_ORDER'),detail('b',source='TEMPORARY_ORDER'),detail('long1'),detail('long2'),
              row('CASE_COVER','BASIC_INFO','主要诊断：合成诊断 D12.3\n药物过敏：-\n手术及操作名称\n2026-01-02 合成手术 2级 择期 合成人员 I/甲 全麻 合成人员',id='cover'),
              row('SUMMARY','CASE_INFO','{"weight": 22, "height": null}',dict(weight=22,height=None),id='summary'),
              row('LABORATORY_REPORT','LAB_ITEM','## 检验项目: 合成检验\n- 检验结果: 3 mg/L',dict(item_name='合成检验',item_value='3',item_unit='mg/L'),id='lab')]
        with self.connection() as c:
            for r in rows:
                c.execute('INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content,data_json) VALUES(%s,%s,%s,%s,%s,%s::jsonb)',(source[:20]+':'+r['id'],source,r['data_source'],r['data_type'],r['data_content'],json.dumps(r['data_json'])))
        result=self.read(source);v=self.freeze(result);self.confirm(v['version_id'])
        self.assertEqual(v['source_metadata_json']['fact_mapping_version'],'mda-structured-facts/v2')
        with patch.object(store,'call_model',side_effect=AssertionError('LLM forbidden')) as call:
            with self.connection() as c:
                version=c.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v['version_id'],)).fetchone()
                gid=store.schedule(c,version)
                self.assertEqual(store.schedule(c,version),gid)
                self.assertEqual(c.execute('SELECT count(*) n FROM encounter_fact_work_items WHERE generation_id=%s',(gid,)).fetchone()['n'],0)
                generation=c.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
                self.assertEqual(generation['status'],'published')
            call.assert_not_called()
        base='/api/v1/patient-records/versions/'+v['version_id']+'/facts'
        summary=self.client().get(base+'/summary').json()['data']
        self.assertEqual(summary['dimensions']['medication_order']['count'],3)
        self.assertEqual(summary['dimensions']['diagnosis']['count'],1)
        self.assertEqual(summary['dimensions']['procedure']['count'],1)
        self.assertEqual(summary['dimensions']['vital_sign']['count'],2)
        self.assertEqual(summary['dimensions']['lab_result']['count'],1)
        self.assertEqual(summary['coverage']['uncovered'],0)
        self.assertEqual(summary['coverage']['model_calls'],0)
        medications=self.client().get(base,params={'dimension':'medication_order'}).json()['data']['items']
        dedup=next(f for f in medications if f.get('duplicate_detail_ids'))
        self.assertEqual(len(dedup['sources']),2)
        self.assertEqual({s['locator']['detail_id'] for s in dedup['sources']},{source[:20]+':a',source[:20]+':b'})
        self.assertTrue(all('start_time_clock' in f['missing_fields'] for f in medications))
        # The compact v2 input remains readable by the existing pinned-source
        # adapter; this does not execute a capability, model or agent loop.
        from app.services.patient_record_medication_contract import MedicationScope
        from app.services.patient_record_medication_service import load_medication_snapshot
        frozen=json.loads(generation['snapshot_json'])
        scope=MedicationScope(**{k:version[k] for k in ('encounter_id','version_id','parse_run_id','file_sha256')},
            structure_id=generation['structure_id'],generation_id=gid,expected_page_count=None,source_kind='mda_medcase',
            manifest_ref=frozen['manifest_ref'],expected_detail_count=frozen['expected_detail_count'])
        with self.connection() as c:
            c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            c.execute('SET default_transaction_read_only=on')
            read=load_medication_snapshot(c,scope)
            self.assertEqual(len(read['details']),len(rows))
            self.assertEqual(len(read['facts']),3)
        self.assertEqual(self.client(self.other).get(base).status_code,404)
        with self.connection() as c:c.execute("UPDATE document_content_units SET full_text=replace(full_text,'1 mg','9 mg') WHERE parse_run_id=%s",(v['parse_run_id'],))
        self.assertEqual(self.client().get(base+'/summary').status_code,409)
        self.assertEqual(self.client().get(base).status_code,409)

for name in dir(reading.SnapshotReadingPGTests):
    if name.startswith('test_'):setattr(StructuredFactsPGTests,name,None)
