from tests.support import test_env  # noqa: F401
import uuid
from unittest.mock import patch
from tests.support.his_snapshot import SnapshotPGBase
from app.services import patient_record_snapshots as service
from app.core.database import fetch_one


class SnapshotImportTests(SnapshotPGBase):
    def read(self,source,key=None,client=None):
        return (client or self.client()).post('/api/v1/patient-records/his-records/read',json={'source_record_id':source},headers={'Idempotency-Key':key or uuid.uuid4().hex})

    def freeze(self,result):
        with self.connection() as conn:
            job=service.claim(conn,result['operation_id']);conn.commit()
            version=fetch_one(conn,'SELECT v.*,f.stored_path,f.storage_backend,f.storage_key FROM encounter_versions v JOIN files f ON f.file_id=v.file_id WHERE v.version_id=%s',(result['version_id'],))
            payload=service.read_original(version);conn.commit()
            self.assertTrue(service.process_snapshot(conn,job,version,payload));conn.commit()
            return version

    def test_list_minimum_fields_filters_privacy_writer_acl(self):
        source=self.seed()
        response=self.client().post('/api/v1/patient-records/his-records/query',json={'mc_code':'00012345','visit_date':'2026-01-01'})
        self.assertEqual(response.status_code,200,response.text)
        row=next(r for r in response.json()['data']['items'] if r['source_record_id']==source)
        self.assertEqual(set(row),{'source_record_id','mc_code','visit_type','visit_date','detail_count','last_read_at','last_version_id','last_encounter_id','read_state'})
        self.assertIsNone(row['last_version_id'])
        self.assertIsNone(row['last_encounter_id'])
        self.assertEqual(row['detail_count'],1)
        for client in (self.client(role='viewer'),self.client(profile='chat_first')):
            self.assertEqual(client.post('/api/v1/patient-records/his-records/query',json={}).status_code,403)
            self.assertEqual(self.read(source,client=client).status_code,403)
        self.assertEqual(self.client().post('/api/v1/patient-records/his-records/query',json={'mc_code':'absent'}).json()['data']['total'],0)

    def listed(self, source, client=None):
        response=(client or self.client()).post('/api/v1/patient-records/his-records/query',json={})
        self.assertEqual(response.status_code,200,response.text)
        return next(row for row in response.json()['data']['items'] if row['source_record_id']==source)

    def test_list_latest_active_read_only_for_current_owner_including_admin(self):
        source=self.seed()
        first=self.read(source).json()['data']['version_id']
        self.assertEqual(self.listed(source)['last_version_id'],first)
        self.assertIsNone(self.listed(source)['last_encounter_id'])
        self.assertIsNone(self.listed(source,self.client(self.other))['last_version_id'])
        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_data SET data_content='new snapshot' WHERE mcid=%s",(source,))
        latest=self.read(source).json()['data']['version_id']
        other=self.read(source,client=self.client(self.other)).json()['data']['version_id']
        self.assertNotEqual(first,latest)
        self.assertEqual(self.listed(source)['last_version_id'],latest)
        self.assertEqual(self.listed(source,self.client(self.other))['last_version_id'],other)
        self.assertIsNone(self.listed(source,self.client('admin',role='admin'))['last_version_id'])
        # Confirm the version using the existing identity flow, without a model.
        base='/api/v1/patient-records/versions/'+latest
        candidate=next(c for c in self.client().get(base+'/identity-candidates').json()['data']['candidates'] if c['field']=='medical_record_no')
        confirmed=self.client().post(base+'/identity-confirmation',json={'revision':1,'action':'new','values':[{'field':candidate['field'],'value':candidate['value'],'candidate_id':candidate['candidate_id']}]})
        self.assertEqual(confirmed.status_code,200,confirmed.text)
        self.assertEqual(self.listed(source)['last_encounter_id'],confirmed.json()['data']['encounter_id'])
        # Same source ID under a different institution must not retain a link.
        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_info SET instid='different' WHERE id=%s",(source,))
        self.assertIsNone(self.listed(source)['last_version_id'])
        self.assertIsNone(self.listed(source)['last_encounter_id'])

    def test_import_exists_without_disclosing_other_owner_or_unconfirmed_link(self):
        source = self.seed()
        result = self.read(source).json()['data']
        self.freeze(result)
        hidden = self.listed(source, self.client(self.other))
        self.assertEqual(hidden['read_state'], 'restricted')
        self.assertIsNone(hidden['last_version_id'])
        self.assertIsNone(hidden['last_encounter_id'])
        self.assertIsNone(hidden['last_read_at'])
        admin = self.listed(source, self.client('admin', role='admin'))
        self.assertEqual(admin['read_state'], 'readable')
        self.assertEqual(admin['last_version_id'], result['version_id'])

    def test_list_voided_read_falls_back_to_active_then_removes_pointer(self):
        source=self.seed()
        first=self.read(source).json()['data']['version_id']
        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_data SET data_content='changed' WHERE mcid=%s",(source,))
        latest=self.read(source).json()['data']['version_id']
        before=self.listed(source)
        self.assertEqual(before['last_version_id'],latest)
        for version, expected in ((latest,first),(first,None)):
            response=self.client().post('/api/v1/patient-records/versions/'+version+'/void',json={'revision':1})
            self.assertEqual(response.status_code,200,response.text)
            row=self.listed(source)
            self.assertEqual(row['last_version_id'],expected)
            self.assertIsNone(row['last_encounter_id'])
            self.assertEqual(row['last_read_at'],before['last_read_at'])
        # Existing read semantics may reuse a voided version; the query must still exclude it.
        self.assertEqual(self.read(source).json()['data']['version_id'],latest)
        self.assertIsNone(self.listed(source)['last_version_id'])

    def test_reuse_changed_rows_owner_isolation_and_original_freeze(self):
        source=self.seed();key=uuid.uuid4().hex
        a=self.read(source,key);self.assertEqual(a.status_code,200,a.text);a=a.json()['data']
        self.assertEqual(self.read(source,key).json()['data']['version_id'],a['version_id'])
        self.assertEqual(self.read(source).json()['data']['version_id'],a['version_id'])
        with self.connection() as conn:
            conn.execute("UPDATE mda_medcase_data SET data_content='changed' WHERE mcid=%s",(source,))
        self.assertEqual(self.read(source,key).status_code,409)
        b=self.read(source).json()['data'];self.assertNotEqual(b['version_id'],a['version_id'])
        other=self.read(source,client=self.client(self.other)).json()['data']
        self.assertNotEqual(other['version_id'],b['version_id'])
        base='/api/v1/patient-records/versions/'+a['version_id']
        self.assertEqual(self.client().get(base+'/original').status_code,403)
        original=self.client('admin',role='admin').get(base+'/original')
        self.assertEqual(original.headers['content-type'],'application/json')
        self.assertEqual(original.json()['data'][0]['data_content'],'原文\n😀')
        self.assertEqual(original.headers['cache-control'],'private, no-store')
        self.assertEqual(self.client(self.other).get(base).status_code,404)
        self.assertEqual(self.client('admin',role='admin').get(base).status_code,200)
        self.assertIsNone(self.client().get(base).json()['data']['page_count'])
        self.assertEqual(self.client().get(base+'/pages/1.png').status_code,422)
        self.assertEqual(self.client().get(base+'/pages').status_code,422)
        self.assertEqual(self.client().post(base+'/retry',json={'page_numbers':[1]}).status_code,422)
        self.assertEqual(self.client().get(base+'/search',params={'q':'原文'}).json()['data']['completeness']['status'],'not_ready')

    def test_import_preserves_snapshot_storage_identity_and_original_bytes(self):
        from app.core.storage import require_local_path
        from app.services.patient_record_processing import file_hash
        source = self.seed('synthetic storage regression')
        response = self.read(source)
        self.assertEqual(response.status_code, 200, response.status_code)
        result = response.json()['data']
        with self.connection() as conn:
            version = fetch_one(conn, """SELECT v.*,f.stored_path,f.storage_backend,f.storage_key,
                f.owner_user_id,f.visibility_scope,f.source_channel FROM encounter_versions v
                JOIN files f ON f.file_id=v.file_id WHERE v.version_id=%s""", (result['version_id'],))
            self.assertEqual(version['storage_key'],
                             'patient_record_snapshots/' + result['version_id'] + '/original.json')
            self.assertEqual(version['visibility_scope'], 'user')
            self.assertEqual(version['owner_user_id'], self.owner)
            self.assertEqual(version['source_channel'], 'patient_record_snapshot')
            self.assertEqual(file_hash(require_local_path(version)), version['file_sha256'])
            version['stored_path'] = '/obsolete/storage/original.json'
            payload = service.read_original(version)
            self.assertEqual(service.digest(payload.model_dump()), version['source_metadata_json']['normalized_sha256'])
        self.freeze(result)

    def test_transcription_manifest_identity_confirmation_readable(self):
        source=self.seed('x'*9000+'\n😀');result=self.read(source).json()['data'];version=self.freeze(result)
        base='/api/v1/patient-records/versions/'+result['version_id']
        progress=self.client().get(base+'/progress').json()['data']
        self.assertEqual(progress['processed_details'],1);self.assertEqual(progress['unit_count'],3)
        self.assertTrue(progress['is_readable']);self.assertEqual(progress['total_pages'],0)
        identity=self.client().get(base+'/identity-candidates').json()['data']
        candidate=next(c for c in identity['candidates'] if c['field']=='medical_record_no')
        self.assertIsNone(candidate['page_no'])
        self.assertEqual(self.client().get(base+'/identity-source/'+candidate['candidate_id']).json()['data']['value'],'00012345')
        confirmed=self.client().post(base+'/identity-confirmation',json={'revision':1,'action':'new','values':[{'field':candidate['field'],'value':candidate['value'],'candidate_id':candidate['candidate_id']}]})
        self.assertEqual(confirmed.status_code,200,confirmed.text)
        encounter=self.client().get('/api/v1/patient-records/encounters/'+confirmed.json()['data']['encounter_id']).json()['data']
        self.assertEqual(encounter['default_readable_version_id'],version['version_id'])
        self.assertEqual(encounter['latest_active_version_id'],version['version_id'])
        with self.connection() as conn:
            units=conn.execute('SELECT * FROM document_content_units WHERE parse_run_id=%s ORDER BY order_index',(version['parse_run_id'],)).fetchall()
            self.assertEqual(''.join(u['full_text'] for u in units),'x'*9000+'\n😀')
            self.assertTrue(all(u['page_no'] is None for u in units))
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM document_parse_pages WHERE parse_run_id=%s',(version['parse_run_id'],)).fetchone()['n'],0)

    def test_failure_audited_retry_empty_void_not_restored(self):
        missing=self.read('absent')
        self.assertEqual(missing.status_code,404)
        with self.connection() as conn:
            self.assertEqual(conn.execute("SELECT status,error_code FROM patient_record_snapshot_imports WHERE actor_id=%s ORDER BY started_at DESC LIMIT 1",(self.owner,)).fetchone(),{'status':'failed','error_code':'HIS_SOURCE_NOT_FOUND'})
        source=self.seed(empty=True);result=self.read(source).json()['data'];self.freeze(result)
        base='/api/v1/patient-records/versions/'+result['version_id']
        self.assertEqual(self.client().get(base+'/progress').json()['data']['total_details'],0)
        self.assertEqual(self.client().post(base+'/void',json={'revision':1}).status_code,200)
        reused=self.read(source).json()['data'];self.assertEqual(reused['version_id'],result['version_id'])
        self.assertTrue(reused['version']['voided'])

    def test_expired_leases_fenced_three_attempts_and_manual_retry(self):
        source=self.seed();result=self.read(source).json()['data']
        with self.connection() as conn:
            job=service.claim(conn,result['operation_id']);conn.commit()
            version=fetch_one(conn,'SELECT v.*,f.stored_path,f.storage_backend,f.storage_key FROM encounter_versions v JOIN files f ON f.file_id=v.file_id WHERE v.version_id=%s',(result['version_id'],))
            payload=service.read_original(version)
            conn.execute('UPDATE patient_record_snapshot_imports SET lease_until=0 WHERE operation_id=%s',(result['operation_id'],));conn.commit()
            service.pending_snapshots(conn);conn.commit()
            self.assertFalse(service.process_snapshot(conn,job,version,payload));conn.commit()
            for _ in range(2):
                self.assertIsNotNone(service.claim(conn,result['operation_id']))
                conn.execute('UPDATE patient_record_snapshot_imports SET lease_until=0 WHERE operation_id=%s',(result['operation_id'],))
                service.pending_snapshots(conn);conn.commit()
            op=service.operation_view(conn,result['operation_id'],self.owner)
            self.assertEqual(op['status'],'failed');self.assertEqual(op['attempts'],3)
        response=self.client().post('/api/v1/patient-records/snapshot-imports/'+result['operation_id']+'/retry')
        self.assertEqual(response.status_code,200,response.text)
        self.freeze(result)

    def test_private_library_supplement_reset_and_pdf_upload(self):
        source=self.seed();result=self.read(source).json()['data']
        from app.services.library_file_service import get_file_or_raise,list_library_files
        from app.services.material_blocks.supplements import readable_file
        from app.schemas.auth import CurrentUser
        with self.connection() as conn:
            version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(result['version_id'],)).fetchone()
            with self.assertRaises(ValueError):get_file_or_raise(conn,file_id=version['file_id'],user_id=self.owner,is_admin=True)
            with self.assertRaises(Exception):readable_file(conn,version['file_id'],CurrentUser(self.owner,'member','test','test','standard'))
            self.assertEqual(list_library_files(conn,user_id=self.owner,is_admin=True)['total'],0)
        self.assertEqual(self.upload(payload=b'{}').status_code,422)
        self.assertEqual(self.upload().status_code,200)

    def test_source_is_read_in_one_repeatable_read_read_only_transaction(self):
        source=self.seed()
        original=service.fetch_all; observed=[]
        def rows(conn,query,params=()):
            if query.startswith('SELECT to_jsonb(d) AS row FROM mda_medcase_data'):
                observed.append((conn.execute('SHOW transaction_isolation').fetchone()['transaction_isolation'],
                                 conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only']))
            return original(conn,query,params)
        with patch.object(service,'fetch_all',side_effect=rows):self.assertEqual(self.read(source).status_code,200)
        self.assertEqual(observed,[('repeatable read','on')])


    def test_parallel_reads_make_only_one_owner_version(self):
        from concurrent.futures import ThreadPoolExecutor
        source=self.seed()
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda _:self.read(source),range(2)))
        self.assertTrue(all(r.status_code==200 for r in responses),[r.status_code for r in responses])
        self.assertEqual(len({r.json()['data']['version_id'] for r in responses}),1)
        with self.connection() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM encounter_versions WHERE uploaded_by=%s AND source_kind='mda_medcase'",(self.owner,)).fetchone()['n'],1)

    def test_repeatable_read_freezes_detail_change_between_selects(self):
        source=self.seed('before');original=service.fetch_one
        def header(conn,query,params=()):
            result=original(conn,query,params)
            if query=='SELECT to_jsonb(i) AS row FROM mda_medcase_info i WHERE id=%s':
                with self.connection() as colleague:
                    colleague.execute("UPDATE mda_medcase_data SET data_content='after' WHERE mcid=%s",(source,))
            return result
        with patch.object(service,'fetch_one',side_effect=header):
            response=self.read(source)
        self.assertEqual(response.status_code,200,response.text)
        version=response.json()['data']['version_id']
        original=self.client('admin',role='admin').get('/api/v1/patient-records/versions/'+version+'/original').json()
        self.assertEqual(original['data'][0]['data_content'],'before')

    def test_source_channel_pair_and_not_ready_binding(self):
        from fastapi import HTTPException
        from app.schemas.auth import CurrentUser
        from app.services.patient_record_run_context import authorized_version
        source=self.seed();result=self.read(source).json()['data']
        base='/api/v1/patient-records/versions/'+result['version_id']
        identity=self.client().get(base+'/identity-candidates').json()['data']
        candidate=next(c for c in identity['candidates'] if c['field']=='medical_record_no')
        confirmed=self.client().post(base+'/identity-confirmation',json={'revision':1,'action':'new','values':[{'field':candidate['field'],'value':candidate['value'],'candidate_id':candidate['candidate_id']}]})
        self.assertEqual(confirmed.status_code,200,confirmed.text)
        with self.connection() as conn:
            with self.assertRaises(HTTPException):
                authorized_version(conn,confirmed.json()['data']['encounter_id'],result['version_id'],CurrentUser(self.owner,'member','test','test','standard'))
        self.freeze(result)
        with self.connection() as conn:
            version,_=authorized_version(conn,confirmed.json()['data']['encounter_id'],result['version_id'],CurrentUser(self.owner,'member','test','test','standard'))
            self.assertEqual(version['source_kind'],'mda_medcase')
            conn.execute("UPDATE files SET source_channel='external_facade' WHERE file_id=(SELECT file_id FROM encounter_versions WHERE version_id=%s)",(result['version_id'],))
        self.assertEqual(self.client().get(base).status_code,404)
        self.assertNotIn(result['version_id'],[r['version_id'] for r in self.client().get('/api/v1/patient-records/versions').json()['data']['items']])

    def test_directory_version_upgrade_new_key_creates_version_but_idempotent_retry_stays_original(self):
        source = self.seed('synthetic document upgrade')
        key = uuid.uuid4().hex
        first = self.read(source,key).json()['data']
        with self.connection() as conn:
            conn.execute("UPDATE encounter_versions SET source_metadata_json=jsonb_set(source_metadata_json,'{directory_types_version}','\"mda-source-types/v2\"') WHERE version_id=%s", (first['version_id'],))
        upgraded = self.read(source).json()['data']
        self.assertNotEqual(upgraded['version_id'], first['version_id'])
        self.assertEqual(self.read(source,key).json()['data']['version_id'], first['version_id'])
        self.assertEqual(self.read(source).json()['data']['version_id'], upgraded['version_id'])
        with self.connection() as conn:
            rows = conn.execute('SELECT version_id,source_metadata_json FROM encounter_versions WHERE version_id IN (%s,%s)',
                                (first['version_id'],upgraded['version_id'])).fetchall()
        markers = {r['version_id']:r['source_metadata_json']['directory_types_version'] for r in rows}
        self.assertEqual(markers[first['version_id']], 'mda-source-types/v2')
        self.assertEqual(markers[upgraded['version_id']], 'mda-source-types/v3')
