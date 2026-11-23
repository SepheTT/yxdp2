"""M5-A API contracts against real PostgreSQL; processing uses local fixtures only."""
from tests.support import test_env  # noqa: F401
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tests.unit import test_patient_record_facts_storage as fixtures

ROOT = '/api/v1/patient-records'


class M5ATests(fixtures.FactStorageTests):
    def confirm_version(self, vid, *, target=None, client=None, **fields):
        values = dict(hospital='测试医院', medical_record_no='00123', admission_count='2',
                      admission_date='2026-09-01', **{})
        values.update(fields)
        body = {'revision': 1, 'action': 'append' if target else 'new',
                'values': [{'field': k, 'value': v} for k, v in values.items() if v is not None],
                'modification_basis': '核对原件'}
        if target:
            body.update(encounter_id=target, encounter_revision=self.detail(target)['revision'])
        response = (client or self.client()).post(ROOT+f'/versions/{vid}/identity-confirmation', json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']['encounter_id']

    def new_encounter(self, *, client=None, **fields):
        vid = self.upload(client).json()['data']['version_id']
        return self.confirm_version(vid, client=client, **fields), vid

    def detail(self, eid):
        response = self.client().get(ROOT+f'/encounters/{eid}')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']

    def merge(self, source, target, *, client=None, **overrides):
        body = dict(target_encounter_id=target, source_revision=self.detail(source)['revision'],
                    target_revision=self.detail(target)['revision'], reason='同次住院，核对原件确认')
        body.update(overrides)
        return (client or self.client()).post(ROOT+f'/encounters/{source}/merge', json=body)

    def test_appended_confirmation_locations_remain_in_detail_but_are_hidden_in_browse(self):
        encounter, _ = self.new_encounter(hospital=None, source=None)
        version = self.upload().json()['data']['version_id']
        self.confirm_version(version, target=encounter, hospital='济南市儿童医院', source='门诊转入')
        detail = self.detail(encounter)
        listed = self.client().get(ROOT+'/encounters').json()['data']['items'][0]
        self.assertEqual(detail['hospital_values'], ['济南市儿童医院'])
        self.assertEqual(detail['source_values'], ['门诊转入'])
        self.assertEqual(detail['hospital'], '济南市儿童医院')
        self.assertEqual(detail['source'], '门诊转入')
        self.assertEqual(listed['encounter_id'], encounter)
        self.assertEqual(listed['hospital_values'], [])
        self.assertEqual(listed['source_values'], [])
        self.assertIsNone(listed['hospital'])
        self.assertIsNone(listed['source'])

    def test_merged_confirmation_hospital_appears_in_target_and_candidate(self):
        target, _ = self.new_encounter(hospital=None, source=None)
        source, _ = self.new_encounter(hospital='济南市儿童医院', source='门诊转入')
        self.assertEqual(self.merge(source, target).status_code, 200)
        self.assertEqual(self.detail(target)['hospital_values'], ['济南市儿童医院'])
        self.assertEqual(self.detail(target)['source_values'], ['门诊转入'])
        self.assertEqual(self.detail(source)['hospital_values'], ['济南市儿童医院'])
        another, _ = self.new_encounter(hospital='济南市儿童医院', source='门诊转入')
        candidates = self.client().get(ROOT+f'/encounters/{another}/merge-candidates').json()['data']['items']
        merged = next(item for item in candidates if item['encounter_id'] == target)
        self.assertEqual(merged['hospital_values'], ['济南市儿童医院'])
        self.assertEqual(merged['source_values'], ['门诊转入'])

    def test_voided_version_hospital_is_excluded_from_aggregate(self):
        encounter, _ = self.new_encounter(hospital=None, source=None)
        version = self.upload().json()['data']['version_id']
        self.confirm_version(version, target=encounter, hospital='应排除医院', source='应排除来源')
        self.assertEqual(self.client().post(ROOT+f'/versions/{version}/void',
            json={'revision': 2}).status_code, 200)
        detail = self.detail(encounter)
        self.assertEqual(detail['hospital_values'], [])
        self.assertEqual(detail['source_values'], [])
        self.assertIsNone(detail['hospital'])
        self.assertIsNone(detail['source'])

    def test_default_readable_processing_failure_void_restore_and_explicit_resolution(self):
        old, run, gid = self.create_facts()
        eid = self.confirm_version(old)
        self.drain_facts(gid)
        new = self.upload().json()['data']['version_id']
        self.confirm_version(new, target=eid)
        for state in ('queued', 'running', 'failed'):
            with self.connection() as conn:
                conn.execute('UPDATE document_parse_runs SET parse_status=%s WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)', (state, new))
            data = self.detail(eid)
            self.assertEqual(data['latest_active_version_id'], new)
            self.assertEqual(data['latest_uploaded_version_id'], new)
            self.assertEqual(data['default_readable_version_id'], old)
        url = ROOT+f'/encounters/{eid}/read-version'
        self.assertEqual(self.client().get(url).json()['data']['version_id'], old)
        self.assertEqual(self.client().get(url, params={'version_id': new}).json()['data']['version_id'], new)
        other, unrelated = self.new_encounter()
        self.assertEqual(self.client().get(url, params={'version_id': unrelated}).status_code, 404)
        items = self.client().get(ROOT+f'/encounters/{eid}/versions').json()['data']['items']
        self.assertEqual([v['version_id'] for v in items if v['is_default']], [old])
        for item in items:
            self.assertIn('recognition', item['processing'])
            self.assertIn('directory', item['processing'])
            self.assertIn('classification', item['processing'])
            self.assertNotIn('generation_id', json.dumps(item))
            self.assertNotIn('batch_id', json.dumps(item))
        response = self.client().post(ROOT+f'/versions/{new}/void', json={'revision': 2})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.detail(eid)['default_readable_version_id'], old)
        self.assertEqual(self.detail(eid)['latest_uploaded_version_id'], new)

    def test_new_readable_becomes_default_without_classification_and_no_default_errors(self):
        eid, old = self.new_encounter()
        url = ROOT+f'/encounters/{eid}/read-version'
        self.assertEqual(self.client().get(url).status_code, 409)
        new, run, sid = self.create()
        self.confirm_version(new, target=eid)
        # Native transcription is complete while the directory/facts are still pending.
        self.assertEqual(self.detail(eid)['default_readable_version_id'], new)
        self.assertEqual(self.client().post(ROOT+f'/versions/{new}/void', json={'revision': 2}).status_code, 200)
        self.assertIsNone(self.detail(eid)['default_readable_version_id'])
        self.assertEqual(self.client().get(url).status_code, 409)
        self.assertEqual(self.client().post(ROOT+f'/versions/{new}/restore', json={'revision': 3}).status_code, 200)
        self.assertEqual(self.detail(eid)['default_readable_version_id'], new)

    def test_candidates_identity_conflicts_namespaces_and_void(self):
        source, _ = self.new_encounter()
        good, _ = self.new_encounter()
        count_conflict, _ = self.new_encounter(admission_count='3')
        date_conflict, _ = self.new_encounter(admission_date='2026-08-01')
        wrong_hospital, _ = self.new_encounter(hospital='其他医院')
        same_name, _ = self.new_encounter(medical_record_no='other', name='同名')
        voided, v = self.new_encounter()
        self.client().post(ROOT+f'/versions/{v}/void', json={'revision': 2})
        response = self.client().get(ROOT+f'/encounters/{source}/merge-candidates')
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()['data']
        self.assertEqual({v['encounter_id'] for v in data['items']}, {good})
        self.assertEqual({v['encounter_id'] for v in data['hints']}, {count_conflict, date_conflict})
        for bad in (count_conflict, date_conflict, wrong_hospital, same_name, voided):
            self.assertEqual(self.merge(source, bad).status_code, 409)

    def test_missing_hospital_candidate_and_merge_use_same_rule(self):
        source, _ = self.new_encounter()
        target, _ = self.new_encounter(hospital=None, source=None)
        conflict, _ = self.new_encounter(hospital=None, admission_count='3')
        different, _ = self.new_encounter(hospital='其他医院')
        foreign, _ = self.new_encounter(client=self.client(self.other), hospital=None)
        response = self.client().get(ROOT+f'/encounters/{source}/merge-candidates')
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()['data']
        candidates = {item['encounter_id']: item for item in data['items']}
        hints = {item['encounter_id']: item for item in data['hints']}
        self.assertIn(target, candidates)
        self.assertIn('hospital_unconfirmed', candidates[target]['warnings'])
        self.assertIn(conflict, hints)
        self.assertNotIn(different, candidates | hints)
        self.assertNotIn(foreign, candidates | hints)
        self.assertEqual(self.merge(source, conflict).status_code, 409)
        self.assertEqual(self.merge(source, different).status_code, 409)
        result = self.merge(source, target)
        self.assertEqual(result.status_code, 200, result.text)
        with self.connection() as conn:
            row = conn.execute('SELECT confirmation_basis_json FROM encounter_merges WHERE source_encounter_id=%s',
                               (source,)).fetchone()
            self.assertIn('hospital_unconfirmed', json.loads(row['confirmation_basis_json'])['warnings'])

    def test_both_hospitals_unconfirmed_can_merge(self):
        source, _ = self.new_encounter(hospital=None, source=None)
        target, _ = self.new_encounter(hospital=None, source=None)
        items = self.client().get(ROOT+f'/encounters/{source}/merge-candidates').json()['data']['items']
        self.assertEqual([item['encounter_id'] for item in items], [target])
        self.assertIn('hospital_unconfirmed', items[0]['warnings'])
        self.assertEqual(self.merge(source, target).status_code, 200)

    def test_admission_date_merge_candidates_and_transaction_agree(self):
        source, _ = self.new_encounter(medical_record_no='124010052', admission_count=None,
                                       admission_date='2024-01-02')
        target, _ = self.new_encounter(medical_record_no='124010052', admission_count=None,
                                       admission_date='2024-01-02', hospital=None)
        one_count, _ = self.new_encounter(medical_record_no='124010052', admission_count='2',
                                          admission_date='2024-01-02')
        date_conflict, _ = self.new_encounter(medical_record_no='124010052', admission_count=None,
                                              admission_date='2024-01-03')
        no_date, _ = self.new_encounter(medical_record_no='124010052', admission_count=None,
                                        admission_date=None)
        foreign, _ = self.new_encounter(client=self.client(self.other), medical_record_no='124010052',
                                        admission_count=None, admission_date='2024-01-02')
        data = self.client().get(ROOT+f'/encounters/{source}/merge-candidates').json()['data']
        items = {item['encounter_id']: item for item in data['items']}
        hints = {item['encounter_id']: item for item in data['hints']}
        self.assertEqual(set(items), {target, one_count})
        self.assertEqual(set(hints), {date_conflict, no_date})
        self.assertNotIn(foreign, items | hints)
        for candidate in items.values():
            self.assertEqual(candidate['evidence'][0]['matched_by'], 'medical_record_no+admission_date')
            self.assertIn('admission_count_missing', candidate['warnings'])
        self.assertEqual(self.merge(source, date_conflict).status_code, 409)
        self.assertEqual(self.merge(source, no_date).status_code, 409)
        counted_source, _ = self.new_encounter(medical_record_no='124010052', admission_count='2',
                                               admission_date='2024-01-02')
        count_conflict, _ = self.new_encounter(medical_record_no='124010052', admission_count='3',
                                               admission_date='2024-01-02')
        counted = self.client().get(ROOT+f'/encounters/{counted_source}/merge-candidates').json()['data']
        self.assertIn(count_conflict, {item['encounter_id'] for item in counted['hints']})
        self.assertEqual(self.merge(counted_source, count_conflict).status_code, 409)
        response = self.merge(source, target)
        self.assertEqual(response.status_code, 200, response.text)
        with self.connection() as conn:
            row = conn.execute('SELECT confirmation_basis_json FROM encounter_merges WHERE source_encounter_id=%s',
                               (source,)).fetchone()
            basis = json.loads(row['confirmation_basis_json'])
            self.assertIn('admission_count_missing', basis['warnings'])

    def publish_nonempty(self, gid):
        from unittest.mock import patch
        from app.services import patient_record_facts_storage as store
        from tests.unit.test_patient_record_facts import META
        def recorded(task, context, *args):
            candidates = [{'ref': u['ref'], 'dimension': 'basic_info',
                           'fields': {'name': 'document', 'value': 'text'}}
                          for u in context['units'] for _ in range(2)]
            return {'facts': candidates, 'no_fact': [], 'needs_review': [], 'failed': []}, META
        with patch.object(store, 'call_model', side_effect=recorded):
            self.assertEqual(self.drain_facts(gid)['status'], 'published')
        with self.connection() as conn:
            self.assertGreater(conn.execute('SELECT count(*) AS n FROM encounter_facts WHERE generation_id=%s', (gid,)).fetchone()['n'], 0)

    def test_merge_preserves_rows_sources_artifacts_and_old_links(self):
        old, run, gid = self.create_facts(); self.publish_nonempty(gid)
        source = self.confirm_version(old)
        target, new = self.new_encounter()
        paths = [f'/versions/{old}/original', f'/versions/{old}/pages/1/content',
                 f'/versions/{old}/documents', f'/versions/{old}/facts', f'/versions/{old}/search?q=Independent']
        before = [self.client().get(ROOT+p).content for p in paths]
        with self.connection() as conn:
            tables = ('encounter_versions', 'encounter_identifiers', 'encounter_identity_confirmations',
                      'encounter_fact_generations', 'encounter_fact_work_items', 'encounter_facts', 'encounter_fact_sources')
            rows = {t: conn.execute(f'SELECT * FROM {t} ORDER BY 1,2').fetchall() for t in tables}
        response = self.merge(source, target)
        self.assertEqual(response.status_code, 200, response.text)
        resolved = self.detail(source)
        self.assertEqual(resolved['resolved_encounter_id'], target)
        self.assertTrue(resolved['redirect_required'])
        items = self.client().get(ROOT+f'/encounters/{target}/versions').json()['data']['items']
        self.assertEqual({v['version_id'] for v in items}, {old, new})
        self.assertEqual(self.detail(target)['default_readable_version_id'], old)
        self.assertEqual([self.client().get(ROOT+p).content for p in paths], before)
        with self.connection() as conn:
            for t in tables:
                self.assertEqual(conn.execute(f'SELECT * FROM {t} ORDER BY 1,2').fetchall(), rows[t], t)
            audit = conn.execute('SELECT * FROM encounter_merges WHERE source_encounter_id=%s', (source,)).fetchone()
            self.assertEqual(audit['confirmed_by'], self.owner)
            self.assertEqual(audit['source_revision'], 2)
            self.assertEqual(audit['target_revision'], 2)
            self.assertTrue(json.loads(audit['confirmation_basis_json']))
        self.assertEqual(self.client().get(ROOT+'/encounters').json()['data']['total'], 1)

    def test_merge_owner_admin_revisions_cycles_chain_and_permissions(self):
        source, _ = self.new_encounter()
        target, _ = self.new_encounter()
        other_client = self.client(self.other)
        foreign, _ = self.new_encounter(client=other_client)
        body = dict(target_encounter_id=foreign, source_revision=2, target_revision=2, reason='核对')
        response = self.client('admin', 'admin').post(ROOT+f'/encounters/{source}/merge', json=body)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.merge(source, target, source_revision=1).status_code, 409)
        for suffix in ('merge-candidates', 'read-version'):
            path = ROOT+f'/encounters/{source}/{suffix}'
            self.assertEqual(other_client.get(path).status_code, 404)
            self.assertEqual(self.client(profile='chat_first').get(path).status_code, 403)
        body['target_encounter_id'] = target
        for client, code in ((other_client,404),(self.client(profile='chat_first'),403),(self.client(role='viewer'),403)):
            self.assertEqual(client.post(ROOT+f'/encounters/{source}/merge', json=body).status_code, code)
        self.assertEqual(self.merge(source, source).status_code, 409)
        self.assertEqual(self.merge(source, target).status_code, 200)
        self.assertEqual(self.merge(target, source).status_code, 409)
        third, _ = self.new_encounter()
        self.assertEqual(self.merge(target, third).status_code, 200)
        self.assertEqual(self.detail(source)['resolved_encounter_id'], third)
        self.assertEqual(self.merge(third, source).status_code, 409)
        self.assertEqual(self.client().get(ROOT+f'/encounters/{third}/versions').json()['data']['total'], 3)

    def test_concurrent_merge_one_winner_and_transaction_rollback(self):
        source, _ = self.new_encounter(); target, _ = self.new_encounter()
        body = dict(target_encounter_id=target, source_revision=2, target_revision=2, reason='核对')
        def submit(_):
            return self.client().post(ROOT+f'/encounters/{source}/merge', json=body).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(submit, range(2)))
        self.assertEqual(sorted(codes), [200,409])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_merges WHERE source_encounter_id=%s', (source,)).fetchone()['n'], 1)

    def test_merged_whole_void_restore_preserves_progress_and_hash(self):
        old, run, gid = self.create_facts(); self.drain_facts(gid)
        source = self.confirm_version(old); target, new = self.new_encounter()
        self.assertEqual(self.merge(source,target).status_code, 200)
        before = self.client().get(ROOT+f'/versions/{old}/progress').json()['data']
        digest = self.client().get(ROOT+f'/versions/{old}').json()['data']['file_sha256']
        r = self.client().post(ROOT+f'/encounters/{target}/void', json={'revision': self.detail(target)['revision']})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client().get(ROOT+'/encounters').json()['data']['total'],0)
        self.assertEqual(self.client().post(ROOT+f'/versions/{old}/restore', json={'revision':3}).status_code,200)
        after = self.client().get(ROOT+f'/versions/{old}/progress').json()['data']
        self.assertEqual(after,before)
        self.assertEqual(self.client().get(ROOT+f'/versions/{old}').json()['data']['file_sha256'],digest)
        self.assertEqual(self.detail(target)['default_readable_version_id'],old)
        self.assertEqual(self.client().get(ROOT+'/encounters').json()['data']['total'],1)

    def test_missing_history_content_errors_without_fallback(self):
        old, run, gid = self.create_facts(); self.drain_facts(gid)
        eid = self.confirm_version(old)
        new, _, _ = self.create_facts(); self.confirm_version(new, target=eid)
        with self.connection() as conn:
            path = conn.execute('SELECT artifact_path FROM document_parse_pages WHERE parse_run_id=%s AND page_no=1',(run,)).fetchone()['artifact_path']
        Path(path).unlink()
        r = self.client().get(ROOT+f'/versions/{old}/pages/1/content')
        self.assertEqual(r.status_code,409,r.text)
        self.assertIn('MISSING',r.text)
        self.assertEqual(self.client(self.other).get(ROOT+f'/versions/{old}/pages/1/content').status_code,404)

    def test_voided_fact_artifacts_protected_from_kb_operations(self):
        from app.services import document_rag_reset_service as reset
        from app.services.library_file_service import soft_delete_file
        from app.services.kb_service import reparse_kb_document
        from tests.unit.test_document_rag_reset_service import _manifest
        v, run, gid = self.create_facts(); self.publish_nonempty(gid)
        self.confirm_version(v)
        self.assertEqual(self.client().post(ROOT+f'/versions/{v}/void', json={'revision':2}).status_code,200)
        with self.connection() as conn:
            version = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v,)).fetchone()
            generation = conn.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
            pages = conn.execute('SELECT * FROM document_parse_pages WHERE parse_run_id=%s ORDER BY page_no',(run,)).fetchall()
            original = conn.execute('SELECT stored_path FROM files WHERE file_id=%s',(version['file_id'],)).fetchone()['stored_path']
            from app.core.config import get_settings
            recording = Path(get_settings().storage_root)/'patient_record_facts'/gid/'calls.jsonl'
            recording.parent.mkdir(parents=True, exist_ok=True)
            recording.write_text('{"fixture":"retained recorded model output"}\n')
            files = {path: Path(path).read_bytes() for path in [original,str(recording)]+[r['artifact_path'] for r in pages]}
            with self.assertRaises(ValueError):
                soft_delete_file(conn,file_id=version['file_id'],user_id=self.owner,is_admin=True)
            with self.assertRaises(ValueError):
                reparse_kb_document(conn,version['document_id'])
            # Real DB rows feed the reset planner; no physical reset adapter exists.
            manifest = _manifest(dependency_records={
                'files.encounter_versions': [version],
                'patient_record_facts.version': [generation],
                'artifact_paths.patient_record_pages': pages,
                'artifact_paths.patient_record_fact_calls': [{'path':str(recording)}],
            })
            self.assertTrue(manifest['ready'], manifest['blockers'])
            for value in manifest['dependencies'].values():
                self.assertEqual(value['disposition'],'preserve')
            self.assertEqual(conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(v,)).fetchone(),version)
            self.assertEqual(conn.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone(),generation)
            self.assertEqual(conn.execute('SELECT * FROM document_parse_pages WHERE parse_run_id=%s ORDER BY page_no',(run,)).fetchall(),pages)
            self.assertEqual({p:Path(p).read_bytes() for p in files},files)

    def test_success_page_with_lost_artifact_pointer_fails_explicitly(self):
        v, run, sid = self.create()
        with self.connection() as conn:
            conn.execute('UPDATE document_parse_pages SET artifact_path=NULL WHERE parse_run_id=%s AND page_no=1',(run,))
        r=self.client().get(ROOT+f'/versions/{v}/pages/1/content')
        self.assertEqual(r.status_code,409,r.text)

    def test_identity_append_candidates_resolve_merged_alias(self):
        source, _ = self.new_encounter()
        target, _ = self.new_encounter()
        self.assertEqual(self.merge(source,target).status_code,200)
        vid=self.upload().json()['data']['version_id']
        response=self.client().post(ROOT+f'/versions/{vid}/identity-matches',json={
            'revision':1,'action':'new','values':[
                {'field':'hospital','value':'测试医院'},
                {'field':'medical_record_no','value':'00123'},
                {'field':'admission_count','value':'2'}]})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual([r['encounter_id'] for r in response.json()['data']['items']],[target])
        self.assertEqual(response.json()['data']['items'][0]['revision'],self.detail(target)['revision'])
        self.confirm_version(vid,target=target)
        self.assertEqual(self.client().get(ROOT+f'/encounters/{target}/versions').json()['data']['total'],3)

    def test_merge_rollback_after_insert_and_inpatient_namespace_rule(self):
        from unittest.mock import patch
        from app.api.v1 import patient_records as api
        # Same source is sufficient; names are not identity evidence.
        source, _ = self.new_encounter(hospital=None,source='本地导入',medical_record_no=None,
                                       admission_count=None,inpatient_no='999',name='同名')
        target, _ = self.new_encounter(hospital='医院乙',source='本地导入',medical_record_no=None,
                                       admission_count=None,inpatient_no='999',name='同名')
        original_execute=api.execute
        def fail_after_insert(conn, sql, params=()):
            if sql.startswith('UPDATE encounters SET revision=revision+1 WHERE encounter_id=ANY'):
                raise RuntimeError('injected transaction failure')
            return original_execute(conn,sql,params)
        with patch.object(api,'execute',side_effect=fail_after_insert):
            self.assertEqual(self.merge(source,target).status_code,500)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM encounter_merges WHERE source_encounter_id=%s',(source,)).fetchone()['n'],0)
        self.assertEqual(self.detail(source)['revision'],2)
        self.assertEqual(self.detail(target)['revision'],2)
        self.assertEqual(self.merge(source,target,target_revision=1).status_code,409)
        self.assertEqual(self.merge(source,target).status_code,200)

    def test_merge_checks_all_confirmed_numbers(self):
        source, _ = self.new_encounter()
        vid = self.upload().json()['data']['version_id']
        response = self.client().post(ROOT+f'/versions/{vid}/identity-confirmation',json={
            'revision':1,'action':'new','modification_basis':'同次住院有两个病案号',
            'values':[{'field':'hospital','value':'测试医院'},
                      {'field':'medical_record_no','value':'00123'},
                      {'field':'medical_record_no','value':'00999'},
                      {'field':'admission_count','value':'2'}]})
        self.assertEqual(response.status_code,200,response.text)
        target = response.json()['data']['encounter_id']
        self.assertEqual(self.merge(source,target).status_code,200)


# Reuse only fixture helpers, not inherited tests.
for _name in dir(fixtures.FactStorageTests):
    if _name.startswith('test_') and _name not in M5ATests.__dict__:
        setattr(M5ATests, _name, None)
