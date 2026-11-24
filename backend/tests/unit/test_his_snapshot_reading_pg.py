"""Real isolated PG writes/reads. No clinical fixtures or model calls."""
from tests.support import test_env  # noqa: F401
import json
import uuid
from pathlib import Path
from unittest.mock import patch
from tests.support.his_snapshot import SnapshotPGBase
from app.core.database import fetch_one
from app.services import patient_record_snapshots as s
from app.services import patient_record_structure_storage as structures
from app.services.patient_record_processing import file_hash


class SnapshotReadingPGTests(SnapshotPGBase):
    def read(self,source):
        r=self.client().post('/api/v1/patient-records/his-records/read',json={'source_record_id':source},headers={'Idempotency-Key':uuid.uuid4().hex})
        self.assertEqual(r.status_code,200,r.text);return r.json()['data']

    def freeze(self,result):
        with self.connection() as conn:
            job=s.claim(conn,result['operation_id']);conn.commit()
            version=fetch_one(conn,'SELECT v.*,f.stored_path,f.storage_backend,f.storage_key FROM encounter_versions v JOIN files f ON f.file_id=v.file_id WHERE v.version_id=%s',(result['version_id'],))
            p=s.read_original(version);conn.commit()
            with patch.object(structures,'call_model',side_effect=AssertionError('model forbidden')):
                self.assertTrue(s.process_snapshot(conn,job,version,p));conn.commit()
            return version

    def confirm(self,v):
        base='/api/v1/patient-records/versions/'+v
        c=next(c for c in self.client().get(base+'/identity-candidates').json()['data']['candidates'] if c['field']=='medical_record_no')
        r=self.client().post(base+'/identity-confirmation',json={'revision':1,'action':'new','values':[{'field':c['field'],'value':c['value'],'candidate_id':c['candidate_id']}]})
        self.assertEqual(r.status_code,200,r.text);return r.json()['data']['encounter_id']

    def test_his_picker_projects_only_source_bound_unique_visit_fields(self):
        source = self.seed()
        matched = {'department': '合成科室', 'diagnosis': '合成摘要诊断'}
        conflict = {'department': '不同科室', 'diagnosis': '不同摘要诊断'}
        with self.connection() as conn:
            for raw, text in ((matched, matched), (conflict, matched)):
                conn.execute("""INSERT INTO mda_medcase_data
                    (id,mcid,data_source,data_type,data_content,data_json)
                    VALUES(%s,%s,'SUMMARY','CASE_INFO',%s,%s::jsonb)""",
                    (uuid.uuid4().hex, source, json.dumps(text, ensure_ascii=False), json.dumps(raw)))
        response = self.client().post('/api/v1/patient-records/his-records/query',
                                      json={'mc_code': '00012345', 'limit': 50, 'offset': 0})
        self.assertEqual(response.status_code, 200)
        row = next(r for r in response.json()['data']['items'] if r['source_record_id'] == source)
        self.assertEqual(row['department'], '合成科室')
        self.assertEqual(row['diagnosis'], '合成摘要诊断')
        self.assertNotIn('primary_diagnosis', row)
        with self.connection() as conn:
            conn.execute("""INSERT INTO mda_medcase_data
                (id,mcid,data_source,data_type,data_content,data_json)
                VALUES(%s,%s,'SUMMARY','CASE_INFO',%s,%s::jsonb)""",
                (uuid.uuid4().hex, source, json.dumps(conflict, ensure_ascii=False), json.dumps(conflict)))
        response = self.client().post('/api/v1/patient-records/his-records/query',
                                      json={'mc_code': '00012345', 'limit': 50, 'offset': 0})
        self.assertEqual(response.status_code, 200)
        row = next(r for r in response.json()['data']['items'] if r['source_record_id'] == source)
        self.assertNotIn('department', row)
        self.assertNotIn('diagnosis', row)

    def test_his_picker_primary_diagnosis_requires_unambiguous_original_and_writer(self):
        confirmed, ambiguous = self.seed(), self.seed()
        covers = ((confirmed, '主要诊断：合成诊断 A12.3 无'),
                  (ambiguous, '主要诊断：疾病编码'), (ambiguous, '可能诊断：不可展示'))
        with self.connection() as conn:
            for source, body in covers:
                conn.execute("""INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content,data_json)
                    VALUES(%s,%s,'CASE_COVER','CASE_INFO',%s,'{}'::jsonb)""", (uuid.uuid4().hex, source, body))
        path = '/api/v1/patient-records/his-records/query'
        query = {'mc_code': '00012345', 'limit': 50, 'offset': 0}
        response = self.client().post(path, json=query)
        self.assertEqual(response.status_code, 200)
        rows = {row['source_record_id']: row for row in response.json()['data']['items']}
        self.assertEqual(rows[confirmed]['primary_diagnosis'], '合成诊断')
        self.assertNotIn('primary_diagnosis', rows[ambiguous])
        for role, profile in (('viewer', 'standard'), ('member', 'chat_first')):
            with self.subTest(role=role, profile=profile):
                denied = self.client(role=role, profile=profile).post(path, json=query)
                self.assertEqual(denied.status_code, 403)
                self.assertNotIn('合成诊断', denied.text)

    def test_ready_only_after_directory_complete_before_and_after_identity(self):
        source=self.seed();r=self.read(source);eid=self.confirm(r['version_id'])
        base='/api/v1/patient-records/versions/'+r['version_id']
        self.assertFalse(self.client().get(base).json()['data']['is_readable'])
        v=self.freeze(r)
        self.assertTrue(self.client().get(base+'/progress').json()['data']['is_readable'])
        enc=self.client().get('/api/v1/patient-records/encounters/'+eid).json()['data']
        self.assertEqual(enc['default_readable_version_id'],v['version_id'])
        with self.connection() as conn:
            conn.execute('DELETE FROM patient_record_structures WHERE version_id=%s',(v['version_id'],))
        self.assertFalse(self.client().get(base).json()['data']['is_readable'])
        result=self.client().get(base+'/search',params={'q':'原文'}).json()['data']
        self.assertEqual(result['completeness']['status'],'partial')
        with self.connection() as conn:
            structures.schedule(conn,v)
        self.assertTrue(self.client().get(base).json()['data']['is_readable'])

    def test_superseded_directory_is_redispatched_and_rebuilt_on_same_id(self):
        source=self.seed(); result=self.read(source); version=self.freeze(result)
        with self.connection() as conn:
            before=structures.current_row(conn,version['version_id'],version['parse_run_id'])
            # An unrelated ruleset must not hide the superseded current directory.
            conn.execute("""INSERT INTO patient_record_structures
                (structure_id,version_id,parse_run_id,input_hash,status,state_json,created_at,updated_at)
                VALUES(%s,%s,%s,'other-input','complete',%s,'fixture','fixture')""",
                (uuid.uuid4().hex,version['version_id'],version['parse_run_id'],json.dumps({'ruleset':'mda-directory/old'})))
            conn.execute("""UPDATE patient_record_structures SET status='superseded',attempts=3,
                lease_token='old-worker',lease_until=9999999999,error_code='old-error'
                WHERE structure_id=%s""",(before['structure_id'],))
        with patch.object(structures,'get_conn',self.connection), \
             patch.object(structures,'call_model',side_effect=AssertionError('snapshot directory never calls model')):
            self.assertIn(version['version_id'],[r['version_id'] for r in structures.pending_versions()])
            structures.prepare_structure(version['version_id'])
            self.assertNotIn(version['version_id'],[r['version_id'] for r in structures.pending_versions()])
            with self.connection() as conn:
                after=structures.current_row(conn,version['version_id'],version['parse_run_id'])
                self.assertEqual(after['structure_id'],before['structure_id'])
                self.assertEqual((after['status'],after['attempts'],after['lease_until']),('complete',0,0))
                self.assertIsNone(after['lease_token']); self.assertIsNone(after['error_code'])
                self.assertEqual(after['result_json'],before['result_json'])
                self.assertEqual(structures.schedule(conn,version),before['structure_id'])
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM patient_record_structures WHERE version_id=%s AND input_hash<>\'other-input\'',
                                             (version['version_id'],)).fetchone()['n'],1)
                self.assertTrue(s.snapshot_directory(conn,version)['items'])
                self.assertEqual(conn.execute("SELECT status FROM patient_record_structures WHERE version_id=%s AND input_hash='other-input'",
                                              (version['version_id'],)).fetchone()['status'],'superseded')

    def test_directory_replacement_and_retirement_commit_or_rollback_together(self):
        version=self.freeze(self.read(self.seed()))
        with self.connection() as conn:
            old=structures.current_row(conn,version['version_id'],version['parse_run_id'])
        retire=structures.supersede_others
        def fail(conn,*args):
            retire(conn,*args)
            # An independent transaction still sees only the old completed publication.
            with self.connection() as reader:
                rows=reader.execute("SELECT structure_id FROM patient_record_structures WHERE version_id=%s AND status='complete'",
                                    (version['version_id'],)).fetchall()
                self.assertEqual(rows,[{'structure_id':old['structure_id']}])
            raise RuntimeError('injected retirement failure')
        with patch.object(s,'directory_ruleset',return_value='mda-directory/test-next'):
            with patch.object(structures,'supersede_others',side_effect=fail),self.assertRaises(RuntimeError):
                with self.connection() as conn: structures.schedule(conn,version)
            with self.connection() as conn:
                rows=conn.execute('SELECT structure_id,status FROM patient_record_structures WHERE version_id=%s',
                                  (version['version_id'],)).fetchall()
                self.assertEqual(rows,[{'structure_id':old['structure_id'],'status':'complete'}])
                new=structures.schedule(conn,version)
                self.assertNotEqual(new,old['structure_id'])
                self.assertTrue(s.snapshot_directory(conn,version)['items'])
            with self.connection() as conn:
                rows=conn.execute('SELECT structure_id,status FROM patient_record_structures WHERE version_id=%s',
                                  (version['version_id'],)).fetchall()
                self.assertEqual({r['structure_id']:r['status'] for r in rows},
                                 {old['structure_id']:'superseded',new:'complete'})

    def test_200_details_pagination_exact_original_unknown_empty_and_acl(self):
        source=self.seed(empty=True)
        with self.connection() as conn:
            for i in range(200):
                conn.execute("INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,visit_date,data_content,data_json) VALUES(%s,%s,%s,'TEXT','2026-01-01',%s,%s::jsonb)",
                    (f'{i:04d}',source,'COURSE_RECORD' if i<2 else 'UNKNOWN' if i==4 else 'LONGTERM_ORDER',
                     '' if i==3 else '前😀\n目标'+('长\n'*4500+'末目标' if i==100 else ''),'"bad"' if i==4 else '{}'))
        r=self.read(source);v=self.freeze(r);base='/api/v1/patient-records/versions/'+v['version_id']
        directory=self.client().get(base+'/documents').json()['data']
        self.assertEqual(directory['coverage']['detail_count'],200)
        self.assertEqual(sum(len(n['detail_ids']) for n in directory['items']),200)
        self.assertEqual(len([n for n in directory['items'] if n['source_code']=='COURSE_RECORD']),2)
        hits=[]
        for page in range(1,12):
            result=self.client().get(base+'/search',params={'q':'目标','page':page}).json()['data']
            self.assertEqual(result['completeness']['status'],'complete');hits+=result['items']
            if page*20>=result['total']:break
        self.assertEqual(len(hits),200) # one empty detail, long detail has two hits
        self.assertTrue({'0000','0100','0199'}<={h['locator']['detail_id'] for h in hits})
        for h in hits:
            self.assertEqual(h['locator']['version_id'],v['version_id']);self.assertIsNone(h['page_no'])
            self.assertNotIn('source_ref',h)
        hit=next(h for h in hits if h['locator']['detail_id']=='0100' and h['locator']['segment_index']>0)
        detail=self.client().get(base+'/snapshot/details/0100').json()['data']
        text=detail['data_content'];loc=hit['locator'];a=loc['detail_start']+hit['match_start'];b=loc['detail_start']+hit['match_end']
        self.assertEqual(text[a:b],'目标')
        self.assertNotIn('raw', detail)
        self.assertNotIn('data_json', detail)
        admin = self.client('admin',role='admin')
        self.assertEqual(admin.get(base+'/snapshot/details/0100').json()['data']['raw']['data_content'],text)
        doc_path = base + '/documents/' + hit['locator']['record_document_id']
        self.assertEqual(self.client().get(doc_path).status_code, 200)
        self.assertEqual(self.client(self.other).get(doc_path).status_code, 404)
        for payload in (detail, self.client().get(doc_path).json()['data']):
            for item in payload['units']:
                self.assertFalse({'raw_metadata','data_json'} & item['content'].keys())
        unit=self.client().get(base+'/units/'+hit['unit_id']+'/content').json()['data']
        self.assertEqual(unit['units'][0]['source']['locator'],loc)
        self.assertFalse({'raw_metadata','data_json'} & unit['units'][0]['content'].keys())
        with patch.object(s, 'detail_label', side_effect=AssertionError('ordinary reads do not regenerate directory labels')):
            self.assertEqual(self.client().get(base+'/snapshot/details/0100').status_code,200)
            self.assertEqual(self.client().get(doc_path).status_code,200)
        empty=self.client().get(base+'/snapshot/details/0003').json()['data'];self.assertEqual(empty['status'],'empty')
        unknown=self.client().get(base+'/snapshot/details/0004').json()['data'];self.assertEqual(unknown['document']['document_type'],'未识别')
        for suffix in ('/documents','/snapshot/details/0100','/units/'+hit['unit_id']+'/content','/search?q=目标'):
            self.assertEqual(self.client(self.other).get(base+suffix).status_code,404)
            self.assertEqual(self.client('admin',role='admin').get(base+suffix).status_code,200)
            self.assertEqual(self.client(profile='chat_first').get(base+suffix).status_code,403)
        self.assertEqual(self.client().get(base+'/search',params={'q':''}).status_code,422)
        self.assertEqual(self.client().get(base+'/snapshot/details/absent').status_code,404)
        self.assertEqual(self.client().get(base+'/documents',params={'parse_run_id':'another'}).status_code,404)
        self.assertEqual(self.client().get(base+'/pages/1.png').status_code,422)
        self.assertEqual(self.client().get(base+'/pages/1/crop.png',params={'unit_id':hit['unit_id']}).status_code,422)

    def test_browse_summary_uses_exact_frozen_details_and_safe_identity(self):
        source = self.seed(empty=True)
        with self.connection() as conn:
            conn.execute("""INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,visit_date,data_content,data_json)
                VALUES('demo-summary',%s,'SUMMARY','CASE_INFO','2026-01-01',%s,%s::jsonb),
                      ('demo-cover',%s,'CASE_COVER','BASIC_INFO','2026-01-01',%s,'{}'::jsonb)""",
                (source, '{"admission_date":"2026-01-01","department":"合成科室","diagnosis":"摘要文字"}',
                 '{"admission_date":"2026-01-01","department":"合成科室","diagnosis":"摘要文字"}',
                 source, '# 手术及操作名称\n护理操作\n手术名称：（未行手术）'))
        v = self.freeze(self.read(source))
        eid = self.confirm(v['version_id'])
        path = '/api/v1/patient-records/encounters'
        payload = self.client().get(path).json()['data']
        row = next(item for item in payload['items'] if item['encounter_id'] == eid)
        self.assertIsNone(row['display_summary'])
        self.assertIsNone(row['hospital'])
        legacy_request = self.client().get(path, params={'safe_browse': False}).json()['data']
        legacy = next(item for item in legacy_request['items'] if item['encounter_id'] == eid)
        self.assertEqual(legacy['visit_summary'], row['visit_summary'])
        self.assertIsNone(legacy['display_summary'])
        self.assertEqual(row['visit_summary']['diagnosis']['label'], '摘要诊断')
        self.assertEqual(row['visit_summary']['department']['value'], '合成科室')
        for field, expected in (('diagnosis', '摘要文字'), ('surgery', '（未行手术）')):
            location = row['visit_summary'][field]
            detail = self.client().get('/api/v1/patient-records/versions/'+v['version_id']+'/snapshot/details/'+location['detail_id']).json()['data']
            self.assertEqual(location['value'], expected)
            self.assertEqual(detail['data_content'][location['start']:location['end']], expected)

    def test_detail_header_checks_initial_source_after_only_version_is_voided(self):
        for instid, hospital, corrected_source in (
            ('4211', 'ABC2', None),
            ('H-22', 'ABC2', None),
            ('H-22', 'H-22', None),
            ('H-22', 'ABC2', 'C-99'),
        ):
            with self.subTest(instid=instid, hospital=hospital, corrected_source=corrected_source):
                source = self.seed()
                with self.connection() as conn:
                    conn.execute('UPDATE mda_medcase_info SET instid=%s WHERE id=%s', (instid, source))
                version = self.read(source)
                client = self.client()
                base = '/api/v1/patient-records/versions/' + version['version_id']
                candidates = client.get(base + '/identity-candidates').json()['data']['candidates']
                number = next(c for c in candidates if c['field'] == 'medical_record_no')
                origin = next(c for c in candidates if c['field'] == 'source')
                values = [
                    {'field': 'medical_record_no', 'value': number['value'], 'candidate_id': number['candidate_id']},
                    {'field': 'source', 'value': corrected_source or instid, 'candidate_id': origin['candidate_id']},
                    {'field': 'hospital', 'value': hospital},
                ]
                confirmed = client.post(base + '/identity-confirmation', json={
                    'revision': 1, 'action': 'new', 'values': values, 'modification_basis': '合成核对依据',
                })
                self.assertEqual(confirmed.status_code, 200)
                data = confirmed.json()['data']
                path = '/api/v1/patient-records/encounters/' + data['encounter_id']
                expected = f'{hospital} / {corrected_source}' if corrected_source else hospital
                self.assertEqual(client.get(path).json()['data']['header_location'], expected)
                voided = client.post(base + '/void', json={'revision': data['revision']})
                self.assertEqual(voided.status_code, 200)
                detail = client.get(path).json()['data']
                self.assertTrue(detail['voided'])
                self.assertEqual(detail['source'], corrected_source or instid)
                self.assertEqual(detail['source_values'], [])
                self.assertEqual(detail['hospital_values'], [])
                self.assertEqual(detail['header_location'], expected)

    def test_corrupt_missing_unit_and_original_or_directory_hash_fail_closed(self):
        r=self.read(self.seed());v=self.freeze(r);base='/api/v1/patient-records/versions/'+v['version_id']
        with self.connection() as conn:
            u=conn.execute('SELECT * FROM document_content_units WHERE parse_run_id=%s',(v['parse_run_id'],)).fetchone()
            conn.execute("UPDATE document_content_units SET full_text='错错错错' WHERE parse_run_id=%s",(v['parse_run_id'],))
        self.assertEqual(self.client().get(base+'/search',params={'q':'错'}).status_code,409)
        self.assertEqual(self.client().get(base+'/documents').status_code,409)
        with self.connection() as conn:conn.execute('UPDATE document_content_units SET full_text=%s WHERE parse_run_id=%s',(u['full_text'],v['parse_run_id']))
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM patient_record_structures WHERE version_id=%s',(v['version_id'],)).fetchone()
        path=Path(row['artifact_path']);saved=path.read_bytes();path.write_text('{}')
        self.assertEqual(self.client().get(base+'/snapshot/details/'+s.read_original(v).data[0]['id']).status_code,409)
        path.write_bytes(saved)
        original=Path(v['stored_path']);saved=original.read_bytes();original.write_text('{}')
        self.assertEqual(self.client().get(base+'/documents').status_code,409);original.write_bytes(saved)
        with self.connection() as conn:conn.execute('DELETE FROM document_content_units WHERE parse_run_id=%s',(v['parse_run_id'],))
        self.assertEqual(self.client().get(base+'/search',params={'q':'原文'}).status_code,409)
        with self.connection() as conn:self.assertFalse(s.snapshot_readiness(conn,v))

    def test_new_source_read_does_not_move_old_document_detail_or_voided_history(self):
        source=self.seed();a=self.read(source);v=self.freeze(a);base='/api/v1/patient-records/versions/'+v['version_id']
        doc=self.client().get(base+'/documents').json()['data']['items'][0]
        did=s.read_original(v).data[0]['id']
        with self.connection() as conn:conn.execute("UPDATE mda_medcase_data SET data_content='新版' WHERE mcid=%s",(source,))
        b=self.read(source);self.freeze(b);self.assertNotEqual(a['version_id'],b['version_id'])
        self.assertEqual(self.client().get(base+'/snapshot/details/'+did).json()['data']['data_content'],'原文\n😀')
        self.assertEqual(self.client().get(base+'/documents/'+doc['document_id']).json()['data']['units'][0]['full_text'],'原文\n😀')
        new='/api/v1/patient-records/versions/'+b['version_id']
        self.assertEqual(self.client().get(new+'/documents/'+doc['document_id']).status_code,404)
        self.assertEqual(self.client().post(base+'/void',json={'revision':1}).status_code,200)
        self.assertTrue(self.client().get(base+'/snapshot/details/'+did).json()['data']['voided'])

    def test_empty_source_keeps_original_not_readable_and_expired_final_lease_rolls_back(self):
        r=self.read(self.seed(empty=True));v=self.freeze(r);base='/api/v1/patient-records/versions/'+v['version_id']
        self.assertEqual(self.client().get(base+'/original').status_code,403)
        self.assertEqual(self.client('admin',role='admin').get(base+'/original').status_code,200)
        self.assertEqual(self.client().get(base+'/progress').json()['data']['stage'],'empty')
        self.assertFalse(self.client().get(base).json()['data']['is_readable'])
        self.assertEqual(self.client().get(base+'/search',params={'q':'anything'}).json()['data']['completeness']['status'],'empty')
        eid = self.confirm(v['version_id'])
        with patch.object(s, 'load_snapshot', side_effect=AssertionError('lists must not load the snapshot')), \
             patch.object(s, 'read_original', side_effect=AssertionError('lists must not read the original')):
            versions = self.client().get('/api/v1/patient-records/versions').json()['data']['items']
            recognition = next(item for item in versions if item['version_id'] == v['version_id'])['processing']['recognition']
            self.assertEqual(recognition['total_details'], 0)
            self.assertTrue(recognition['empty_source'])
            encounters = self.client().get('/api/v1/patient-records/encounters').json()['data']['items']
            encounter = next(item for item in encounters if item['encounter_id'] == eid)
            self.assertTrue(encounter['default_empty_source'])
            self.assertFalse(encounter['default_run_ready'])
        r=self.read(self.seed());real=s.publish_directory
        def expire(conn,version,snapshot):
            real(conn,version,snapshot)
            conn.execute('UPDATE patient_record_snapshot_imports SET lease_until=0 WHERE operation_id=%s',(r['operation_id'],))
        with patch.object(s,'publish_directory',side_effect=expire):
            with self.assertRaises(ValueError): self.freeze(r)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM patient_record_structures WHERE version_id=%s',(r['version_id'],)).fetchone()['n'],0)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM document_content_units WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)',(r['version_id'],)).fetchone()['n'],0)

    def test_readable_snapshot_runtime_does_not_check_pdf_pages(self):
        from app.schemas.auth import CurrentUser
        from app.services import patient_record_processing as parsing
        from app.services.patient_record_run_context import authorized_version
        r=self.read(self.seed());v=self.freeze(r);eid=self.confirm(v['version_id'])
        user=CurrentUser(self.owner,'member','synthetic','synthetic','standard')
        with self.connection() as conn, patch.object(parsing,'page_rows',side_effect=AssertionError('snapshot must not check PDF pages')):
            version,run=authorized_version(conn,eid,v['version_id'],user)
            self.assertEqual(version['version_id'],v['version_id'])

    def test_legacy_batch1_order_backfilled_by_dispatch_without_models_or_retranscription(self):
        source=self.seed(empty=True)
        with self.connection() as conn:
            for i,code in enumerate(('LONGTERM_ORDER','COURSE_RECORD','LONGTERM_ORDER')):
                conn.execute("INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content) VALUES(%s,%s,%s,'TEXT',%s)",(str(i),source,code,'原文'+str(i)))
        r=self.read(source);build=s.build_units
        # This fixture models an unmarked historical import, not a new v3 import.
        with self.connection() as conn:
            conn.execute("UPDATE encounter_versions SET source_metadata_json=source_metadata_json-'directory_types_version' WHERE version_id=%s", (r['version_id'],))
        def legacy(p,v):
            units=sorted(build(p,v),key=lambda u:u['content']['source_order'])
            for i,u in enumerate(units):u['order_index']=i
            return units
        with patch.object(s,'build_units',side_effect=legacy):v=self.freeze(r)
        with self.connection() as conn:
            before=conn.execute('SELECT * FROM document_content_units WHERE parse_run_id=%s ORDER BY order_index',(v['parse_run_id'],)).fetchall()
            conn.execute('DELETE FROM patient_record_structures WHERE version_id=%s',(v['version_id'],))
        with patch.object(structures,'call_model',side_effect=AssertionError('model forbidden')), patch.object(structures,'get_conn',self.connection):
            for row in structures.pending_versions(): structures.prepare_structure(row['version_id'])
        with self.connection() as conn:
            after=conn.execute('SELECT * FROM document_content_units WHERE parse_run_id=%s ORDER BY order_index',(v['parse_run_id'],)).fetchall()
            self.assertEqual(before,after)
            self.assertTrue(s.snapshot_readiness(conn,v))
            self.assertEqual(s.snapshot_directory(conn,v)['coverage']['detail_count'],3)

    def test_detail_path_encoding_is_navigation_only_not_a_storage_path(self):
        from urllib.parse import quote
        source=self.seed(empty=True);did='合成/明细?%'
        with self.connection() as conn:conn.execute("INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content) VALUES(%s,%s,'UNKNOWN','TEXT','原文')",(did,source))
        v=self.freeze(self.read(source));base='/api/v1/patient-records/versions/'+v['version_id']
        r=self.client().get(base+'/snapshot/details/'+quote(did,safe=''))
        self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['data']['detail_id'],did)
        self.assertEqual(self.client().get(base+'/snapshot/details/'+quote('../../not-an-asset',safe='')).status_code,404)

    def test_cited_unit_slice_matches_frozen_hash_without_loading_the_snapshot(self):
        import hashlib

        version = self.freeze(self.read(self.seed(body='前😀目标片段后')))
        with self.connection() as conn:
            row = conn.execute('SELECT unit_id FROM document_content_units WHERE parse_run_id=%s',
                (version['parse_run_id'],)).fetchone()
        path = '/api/v1/patient-records/versions/{}/units/{}/content'.format(version['version_id'], row['unit_id'])
        params = dict(parse_run_id=version['parse_run_id'], excerpt_start=2, excerpt_end=6,
            excerpt_sha256=hashlib.sha256('目标片段'.encode()).hexdigest())
        client = self.client()
        with patch.object(s, 'load_snapshot', side_effect=AssertionError('whole snapshot read')):
            reply = client.get(path, params=params)
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(reply.json()['data']['text'], '目标片段')
            self.assertEqual(client.get(path, params={**params, 'excerpt_sha256': '0'*64}).status_code, 409)
            self.assertEqual(client.get(path, params={**params, 'excerpt_end': 99}).status_code, 409)
            self.assertEqual(client.get(path, params={**params, 'parse_run_id': 'other-parse'}).status_code, 404)
            self.assertEqual(client.get(path, params={k:v for k,v in params.items() if k != 'excerpt_sha256'}).status_code, 422)
            self.assertEqual(self.client(self.other).get(path, params=params).status_code, 404)
