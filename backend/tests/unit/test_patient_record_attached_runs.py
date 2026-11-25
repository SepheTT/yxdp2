"""S4: HTTP reads against an isolated PG schema; no model calls."""
from tests.support import test_env  # noqa: F401
import json
import uuid
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from app.core.config import get_settings
from tests.unit import test_skill_run_encounter_contract as s2
from app.api.v1 import skill_runs, general_tasks
from app.services import skill_run_router_service as routes


class AttachedRunReadsPG(unittest.TestCase):
    setUpClass = classmethod(s2.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(s2.EncounterInputPGContracts.tearDownClass.__func__)
    connection = s2.EncounterInputPGContracts.connection
    upload = s2.EncounterInputPGContracts.upload
    encounter = s2.EncounterInputPGContracts.encounter
    readable = s2.EncounterInputPGContracts.readable
    raw = s2.EncounterInputPGContracts.raw
    launch = s2.EncounterInputPGContracts.launch

    def client(self, user_id=None, role='member', profile='standard'):
        client = s2.EncounterInputPGContracts.client(self, user_id, role, profile)
        client.app.include_router(skill_runs.router, prefix='/api/v1')
        client.app.include_router(general_tasks.router, prefix='/api/v1')
        return client

    def setUp(self):
        s2.EncounterInputPGContracts.setUp(self)
        settings = replace(get_settings(), feature_general_engine=True)
        self.stack.enter_context(patch.object(skill_runs, 'get_settings', return_value=settings))
        self.stack.enter_context(patch.object(general_tasks, 'get_settings', return_value=settings))
        self.stack.enter_context(patch.object(routes, '_ensure_general_engine_enabled'))
        self.admin = 'admin-' + uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at) VALUES(%s,%s,'test-only','admin','fixture','fixture')", (self.admin, self.admin))
            self.run_id = self.launch(conn, False, user=self.admin)
            self.partial = self.launch(conn, False, user=self.admin)
            conn.execute("UPDATE general_runs SET status='failed',created_at='2026-10-01T00:00:00' WHERE run_id=%s", (self.run_id,))
            report = {'record_evidence_status': 'partial', 'basis_status': 'unverified', 'clinical_review_status': 'pending_pharmacist_review'}
            conn.execute("UPDATE general_runs SET status='success',output_object_json=%s,created_at='2026-10-01T00:00:01' WHERE run_id=%s", (json.dumps(report), self.partial))
            self.ordinary = str(uuid.uuid4())
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,run_purpose,created_at)
                VALUES(%s,%s,%s,%s,'fixture','success','production_review','fixture')""", (self.ordinary,self.sid,self.svid,self.other))

    def paths(self, run_id):
        return [f'/skill-runs/{run_id}', f'/skill-runs/{run_id}/events', f'/skill-runs/{run_id}/progress',
                f'/general-tasks/{run_id}', f'/general-tasks/{run_id}/events',
                *[f'/{prefix}/{run_id}/knowledge-sources/forged/{suffix}'
                  for prefix in ('skill-runs', 'general-tasks') for suffix in ('meta','download')]]

    def test_owner_sees_admin_runs_failed_partial_and_pagination(self):
        client = self.client()
        path = f'/api/v1/patient-records/encounters/{self.eid}/runs'
        first = client.get(path + '?limit=1').json()['data']
        self.assertEqual(first['total'], 2)
        self.assertEqual(first['items'][0]['run_id'], self.partial)
        self.assertEqual(first['items'][0]['report_status'], 'partial')
        self.assertEqual(first['items'][0]['clinical_review_status'], 'pending_pharmacist_review')
        second = client.get(path + '?limit=1&offset=1').json()['data']
        self.assertEqual(second['items'][0]['status'], 'failed')
        self.assertEqual(second['items'][0]['skill_version_id'], self.svid)
        self.assertEqual(second['items'][0]['version_id'], self.vid)
        self.assertEqual(client.get(path + '?limit=101').status_code, 422)
        with self.connection() as conn:
            conn.execute('UPDATE skills SET owner_user_id=%s WHERE skill_id=%s', (self.other,self.sid))
        for run_id in (self.run_id, self.partial):
            for path in self.paths(run_id)[:5]:
                expected = 403 if path.endswith('/events') else 200
                with self.subTest(path=path): self.assertEqual(client.get('/api/v1' + path).status_code, expected)

    def test_skill_run_list_projects_only_page_subjects(self):
        with self.connection() as conn:
            conn.execute("UPDATE encounters SET display_summary='合成患者姓名' WHERE encounter_id=%s", (self.eid,))
            conn.execute("""INSERT INTO encounter_identifiers(
                identifier_id,encounter_id,identifier_type,raw_value,normalized_value,source,source_version_id,confirmed_by,confirmed_at)
                VALUES(%s,%s,'medical_record_no','001234-2','001234-2','manual',%s,%s,'2026-11-21')""",
                (uuid.uuid4().hex, self.eid, self.vid, self.owner))
            batch, files, text = (uuid.uuid4().hex for _ in range(3))
            file_ids = [uuid.uuid4().hex for _ in range(2)]
            for file_id, name in zip(file_ids, ['收费明细.xlsx', '规则说明.pdf']):
                conn.execute("""INSERT INTO files(file_id,original_name,storage_key,file_sha256,file_size_bytes,created_at)
                    VALUES(%s,%s,%s,'fixture',100,'fixture')""", (file_id, name, f'fixture/{file_id}'))
            for index, run_id in enumerate((batch, files, text)):
                conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,
                    input_text,input_files_json,status,run_purpose,created_at)
                    VALUES(%s,%s,%s,%s,'合成患者姓名',%s,'success','production_review',%s)""",
                    (run_id, self.sid, self.svid, self.owner,
                     json.dumps(file_ids) if run_id == files else None, f'2026-10-02T00:00:0{index}'))
            for position in range(2):
                conn.execute("""INSERT INTO workflow_v2_iteration_items(parent_run_id,iteration_node_id,
                    item_index,encounter_id,version_id,status,created_at,updated_at)
                    VALUES(%s,'check_records',%s,%s,%s,'pending','fixture','fixture')""",
                    (batch, position, self.eid, self.vid))
            with patch.object(routes, '_run_list_subjects', wraps=routes._run_list_subjects) as project:
                first = routes.list_skill_runs(conn, skill_id=self.sid, page_size=3,
                    user_id=self.owner, role='member', department=None, is_department_head=False)
                project.assert_called_once_with(conn, [text, files, batch])
                self.assertEqual([row['display_subtitle'] for row in first['items']],
                    ['文本输入', '收费明细.xlsx 等 2 个文件', '批量 · 2 份病历'])
            second = routes.list_skill_runs(conn, skill_id=self.sid, page=2, page_size=3,
                user_id=self.owner, role='member', department=None, is_department_head=False)
            self.assertEqual([row['display_subtitle'] for row in second['items']],
                ['病案号 001234-2', '病案号 001234-2'])
            self.assertEqual(first['total'], 5)
            self.assertNotIn('合成患者姓名', json.dumps(first['items'] + second['items'], ensure_ascii=False))

    def test_versions_and_member_run_list_project_the_exact_recorded_version(self):
        from app.api.v1.skills import get_skill_versions
        from app.schemas.auth import CurrentUser
        from app.services.skill_snapshot_service import _version_snapshot_dir

        historical, unnumbered, unknown = (uuid.uuid4().hex for _ in range(3))
        created_at = '2026-11-01'
        published_at = '2026-11-05T13:25:00Z'
        versions = [
            (historical, '2026-10-30', 'historical release', 'fixture', '2026-11-03T13:25:00Z'),
            (unnumbered, created_at, None, 'fixture', published_at),
            (unknown, '2026-11-02', None, None, None),
        ]
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET created_at='2026-11-10' WHERE skill_version_id=%s", (self.svid,))
            for version_id, date, note, path, publication in versions:
                conn.execute("""INSERT INTO skill_versions(skill_version_id,skill_id,version_label,release_note,
                    snapshot_path,created_at) VALUES(%s,%s,'fixture',%s,%s,%s)""",
                    (version_id, self.sid, note, path, date))
                if publication:
                    directory = _version_snapshot_dir(self.sid, version_id)
                    directory.mkdir(parents=True)
                    (directory / 'manifest.json').write_text(json.dumps({
                        'skill_id': self.sid, 'version_id': version_id, 'published_at': publication,
                    }))
                conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,
                    status,run_purpose,created_at) VALUES(%s,%s,%s,%s,'fixture','success','production_review',%s)""",
                    (version_id, self.sid, version_id, self.other, date))

            author = CurrentUser(user_id=self.owner, role='member', display_name='合成作者', auth_method='test')
            member = CurrentUser(user_id=self.other, role='member', display_name='合成成员', auth_method='test')
            authored = get_skill_versions(self.sid, conn=conn, current_user=author)['data']
            self.assertEqual({item['skill_version_id']: item['published_version_number'] for item in authored},
                             {historical: 1, self.svid: 2, unnumbered: None, unknown: None})
            visible = get_skill_versions(self.sid, conn=conn, current_user=member)['data']
            self.assertEqual([(item['skill_version_id'], item['published_version_number']) for item in visible],
                             [(self.svid, 2)])
            self.assertNotIn('current_release_rolled_back', visible[0])
            for date, caller, decision, version_id, is_rollback in (
                ('2026-11-11', 'rollback_skill', 'allowed', self.svid, True),
                ('2026-11-12', 'rollback_skill', 'denied', historical, True),
                ('2026-11-13', 'skills_publish', 'allowed', self.svid, False),
            ):
                conn.execute("""INSERT INTO publish_attempt_audit(attempt_id,skill_id,skill_version_id,caller,decision,ts)
                    VALUES(%s,%s,%s,%s,%s,%s)""", (uuid.uuid4().hex, self.sid, version_id, caller, decision, date))
                current = get_skill_versions(self.sid, conn=conn, current_user=member)['data'][0]
                self.assertEqual(current.get('current_release_rolled_back', False), is_rollback)

            listed = routes.list_skill_runs(conn, skill_id=self.sid, user_id=self.other, role='member',
                                            department=None, is_department_head=False)
            rows = {item['run_id']: item for item in listed['items']}
            for run_id, number, date, publication in [
                (historical, 1, '2026-10-30', '2026-11-03T13:25:00Z'),
                (unnumbered, None, created_at, published_at),
                (unknown, None, '2026-11-02', None),
                (self.ordinary, 2, '2026-11-10', None),
            ]:
                with self.subTest(run=run_id):
                    self.assertEqual(rows[run_id]['capability_version_number'], number)
                    self.assertEqual(rows[run_id]['capability_version_created_at'], date)
                    self.assertEqual(rows[run_id]['capability_version_published_at'], publication)

    def test_run_list_snapshot_matches_unrestricted_acl_candidate_scans(self):
        from app.services import patient_record_run_access as access

        actual_acl = access.bound_run_read_where

        def all_candidates(**kwargs):
            kwargs.pop('candidate_filter', None)
            return actual_acl(**kwargs)

        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET archived_at=now() WHERE run_id=%s", (self.run_id,))
            conn.execute("UPDATE general_runs SET output_object_json=%s WHERE run_id=%s",
                         (json.dumps({'overall_verdict': '发现问题，另有2项未完成'}), self.partial))
            for user, role, extra in [
                (self.owner, 'member', {}),
                (self.other, 'member', {'keyword': '合成'}),
                (self.admin, 'admin', {'archived': True}),
                (self.admin, 'admin', {'conclusion': 'category:issue'}),
            ]:
                with self.subTest(role=role, options=extra):
                    params = dict(user_id=user, role=role, department=None,
                                  is_department_head=False, skill_id=self.sid, **extra)
                    with patch.object(access, 'bound_run_read_where', side_effect=all_candidates):
                        baseline = routes.list_skill_runs(conn, **params)
                    self.assertEqual(routes.list_skill_runs(conn, **params), baseline)
                    if extra.get('conclusion'):
                        self.assertEqual([row['run_id'] for row in baseline['items']], [self.partial])
                        self.assertIn('category:issue', baseline['conclusions'])

    def test_single_pass_author_conclusion_matches_original_json_projection(self):
        original = """CASE WHEN gr.author_result_json::json->>'state' = 'done'
            THEN COALESCE(gr.author_result_json::json->>'conclusion', '完成')
            WHEN gr.author_result_json::json->>'state' = 'not_checked' THEN '没查成'
            ELSE '待人工判断' END"""
        fixtures = [
            '{"state":"done","conclusion":"合成结论"}', '{"state":"done","conclusion":null}',
            '{"state":"done","conclusion":{"a": 5}}', '{"state":"done","conclusion":[1, 2]}',
            '{"state":"done","conclusion":true}', '{"state":"done","conclusion":""}',
            '{"state":"not_checked","conclusion":"无关"}', '{"state":"manual_required"}',
            '{"state":"done","conclusion":"早","conclusion":"晚"}',
            '{"state":"done","state":"not_checked","conclusion":"无关"}',
            ' \n \t {"state":"done","conclusion":"含空白"}', 'null', '["done"]', '100', '"text"',
        ]
        with self.connection() as conn:
            rows = conn.execute(
                f"""SELECT {original} AS original, ({routes.RUN_CONCLUSION_SQL}) AS current
                   FROM unnest(%s::text[]) AS data(body)
                   CROSS JOIN LATERAL
                   (SELECT body AS author_result_json, 'synthetic-test'::text AS run_id,
                           NULL::text AS output_object_json) gr""",
                (fixtures,)).fetchall()
        self.assertEqual(len(rows), len(fixtures))
        self.assertEqual([row['current'] for row in rows], [row['original'] for row in rows])

    def test_another_user_forged_ids_void_and_revocation_never_fall_back_to_run_owner(self):
        client = self.client(self.other)
        self.assertEqual(client.get(f'/api/v1/patient-records/encounters/{self.eid}/runs').status_code, 404)
        for run_id in (self.run_id, 'forged-run'):
            for path in self.paths(run_id):
                with self.subTest(path=path): self.assertIn(client.get('/api/v1' + path).status_code, (403,404))
        # Even a broadly shared run remains private to the record's readers.
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET visibility_scope='shared',department_id='fixture' WHERE run_id=%s", (self.run_id,))
            conn.execute("UPDATE users SET department='fixture' WHERE user_id=%s", (self.other,))
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s", (self.vid,))
        for actor, role in ((self.owner,'member'),(self.admin,'admin')):
            client = self.client(actor, role)
            for path in self.paths(self.run_id)[:5]:
                expected = 403 if path.endswith('/events') and role != 'admin' else 200
                with self.subTest(actor=actor,path=path): self.assertEqual(client.get('/api/v1' + path).status_code, expected)
            for path in self.paths(self.run_id)[5:]:
                self.assertEqual(client.get('/api/v1' + path).status_code, 404)  # forged source stays absent
            detail = client.get(f'/api/v1/skill-runs/{self.run_id}').json()['data']
            self.assertEqual(detail['record_version_status'], 'voided')
            self.assertNotIn('record_version_status', detail['analysis_result'])
            for query in ('', f'?version_id={self.vid}'):
                listing = client.get(f'/api/v1/patient-records/encounters/{self.eid}/runs' + query).json()['data']
                self.assertEqual(listing['total'], 2)
                self.assertTrue(all(r['record_version_status'] == 'voided' for r in listing['items']))
        # Voiding never authorizes another user, even when the run is shared.
        for path in self.paths(self.run_id):
            self.assertIn(self.client(self.other).get('/api/v1' + path).status_code, (403,404))
        with self.connection() as conn:
            conn.execute("UPDATE encounter_versions SET status='active' WHERE version_id=%s", (self.vid,))
            conn.execute("UPDATE users SET access_profile='chat_first' WHERE user_id=%s", (self.admin,))
        for path in self.paths(self.run_id):
            self.assertIn(self.client(self.admin,'admin').get('/api/v1' + path).status_code, (403,404))
        with self.connection() as conn:
            conn.execute("UPDATE users SET access_profile='standard',role='member' WHERE user_id=%s", (self.admin,))
        # A demoted administrator who started this run is no longer a record reader.
        for path in self.paths(self.run_id):
            self.assertIn(self.client(self.admin,'member').get('/api/v1' + path).status_code, (403,404))
        with self.connection() as conn:
            conn.execute("UPDATE users SET is_active=FALSE WHERE user_id=%s", (self.owner,))
        for path in self.paths(self.run_id):
            self.assertIn(self.client().get('/api/v1' + path).status_code, (403,404))
        self.assertEqual(self.client().get(f'/api/v1/patient-records/encounters/{self.eid}/runs').json()['data']['total'], 0)

    def test_global_list_and_non_record_permissions(self):
        owner = self.client()
        other = self.client(self.other)
        owner_runs = owner.get('/api/v1/skill-runs').json()['data']['items']
        self.assertTrue({self.run_id,self.partial}.issubset({r['run_id'] for r in owner_runs}))
        self.assertNotIn(self.ordinary, {r['run_id'] for r in owner_runs})
        other_runs = other.get('/api/v1/skill-runs').json()['data']['items']
        self.assertIn(self.ordinary, {r['run_id'] for r in other_runs})
        self.assertFalse({self.run_id,self.partial} & {r['run_id'] for r in other_runs})
        self.assertEqual(other.get(f'/api/v1/skill-runs/{self.ordinary}').status_code, 200)
        self.assertEqual(owner.get(f'/api/v1/skill-runs/{self.ordinary}').status_code, 403)
        self.assertEqual(other.get(f'/api/v1/skill-runs/{self.ordinary}/events').status_code, 403)  # existing technical gate
        self.assertEqual(other.get('/api/v1/skill-runs?limit_code=invalid').status_code, 403)
        self.assertEqual(other.get('/api/v1/skill-runs?archived=true').status_code, 403)
        self.assertEqual(other.patch(f'/api/v1/skill-runs/{self.ordinary}/archive', json={'archived': True}).status_code, 403)

    def test_sources_and_artifact_download_check_current_record_acl_and_scope(self):
        from app.services.run_artifact_service import resolve_accessible_artifact_path
        from app.api.v1 import chat as chat_api
        artifact = Path(get_settings().storage_root) / 'artifacts' / self.run_id / 'fixture.txt'
        artifact.parent.mkdir(parents=True)
        artifact.write_text('offline fixture')
        self.addCleanup(lambda: artifact.unlink(missing_ok=True))
        with self.connection() as conn:
            self.assertEqual(resolve_accessible_artifact_path(conn,run_id=self.run_id,artifact_path='fixture.txt',user_id=self.owner,role='member'), artifact.resolve())
            with self.assertRaisesRegex(ValueError,'ARTIFACT_ACCESS_DENIED'):
                resolve_accessible_artifact_path(conn,run_id=self.run_id,artifact_path='fixture.txt',user_id=self.other,role='member')
            with self.assertRaisesRegex(ValueError,'INVALID_ARTIFACT_PATH'):
                resolve_accessible_artifact_path(conn,run_id=self.run_id,artifact_path='../foreign.txt',user_id=self.owner,role='member')
        # An authorized record reader still cannot open a source absent from this run.
        for path in self.paths(self.run_id)[5:]:
            self.assertEqual(self.client().get('/api/v1' + path).status_code, 404)
        with patch.object(chat_api, 'get_conn', self.connection):
            for actor, role, expected in ((self.owner,'member',200),(self.admin,'admin',200),(self.other,'member',404)):
                client = self.client(actor,role)
                client.app.add_api_route('/api/v1/chat/artifacts/{run_id}/{filename:path}', chat_api.download_artifact)
                for suffix in ('','?download=1'):
                    response = client.get(f'/api/v1/chat/artifacts/{self.run_id}/fixture.txt{suffix}')
                    self.assertEqual(response.status_code, expected)
                    if expected == 200: self.assertEqual(response.content, b'offline fixture')
                self.assertEqual(client.get('/api/v1/chat/artifacts/forged-run/fixture.txt').status_code,404)
            with self.connection() as conn:
                conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s", (self.vid,))
            for actor,role,expected in ((self.owner,'member',200),(self.admin,'admin',200),(self.other,'member',404)):
                client = self.client(actor,role)
                client.app.add_api_route('/api/v1/chat/artifacts/{run_id}/{filename:path}', chat_api.download_artifact)
                for suffix in ('','?download=1'):
                    self.assertEqual(client.get(f'/api/v1/chat/artifacts/{self.run_id}/fixture.txt{suffix}').status_code,expected)

    def test_live_source_permissions_still_apply_to_record_readers_on_both_route_families(self):
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, project_receipt_refs_with_usage
        doc, file_id = str(uuid.uuid4()), str(uuid.uuid4())
        file_path = Path(get_settings().storage_root) / f's4-{file_id}.pdf'
        file_path.write_bytes(self.pdf)
        self.addCleanup(lambda: file_path.unlink(missing_ok=True))
        registry = HostReceiptRegistry(request_id=self.run_id, run_id=self.run_id, scope='skill_kb')
        source = registry.mint(document_id=doc, document_name='fixture', locator_kind='reference_file',
            exact_evidence_scope={'retrieval_tier':'seed','doc_id':doc,'lifecycle_identity':'s4-seed','lifecycle_hash':'s4-hash'},
            runtime_owner='tool_runtime', origin_run_id=self.run_id, usage='citation')
        grounding = project_receipt_refs_with_usage(registry, [source.source_ref], usage='citation')
        with self.connection() as conn:
            conn.execute("INSERT INTO documents(document_id,owner_kind,created_at) VALUES(%s,'knowledge','fixture')",(doc,))
            conn.execute("""INSERT INTO files(file_id,original_name,stored_path,storage_key,file_sha256,file_size_bytes,uploaded_by,created_at)
                VALUES(%s,'fixture.pdf',%s,%s,%s,%s,%s,'fixture')""",(file_id,str(file_path),file_path.name,'f'*64,len(self.pdf),self.admin))
            conn.execute("""INSERT INTO kb_documents(doc_id,doc_title,doc_type,source_file_id,upload_status,parse_status,index_status,
                created_at,owner_user_id,kb_tier,is_searchable,lifecycle_identity,lifecycle_hash,retrieval_tier)
                VALUES(%s,'fixture','guideline',%s,'success','success','success','fixture',%s,'personal',TRUE,'s4-seed','s4-hash','seed')""",(doc,file_id,self.admin))
            conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s',
                (json.dumps({'knowledge_grounding': grounding}), self.run_id))
        source_paths = [p.replace('forged',source.source_ref) for p in self.paths(self.run_id)[5:]]
        for path in source_paths:
            with self.subTest(path=path):
                self.assertEqual(self.client().get('/api/v1' + path).status_code, 403)  # admin's private KB
                self.assertEqual(self.client(self.admin,'admin').get('/api/v1' + path).status_code, 200)
        with self.connection() as conn:
            conn.execute("UPDATE kb_documents SET kb_tier='system' WHERE doc_id=%s", (doc,))
        for path in source_paths:
            self.assertEqual(self.client().get('/api/v1' + path).status_code, 200)
            self.assertEqual(self.client(self.other).get('/api/v1' + path).status_code, 403)
        with self.connection() as conn:
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s", (self.vid,))
        for path in source_paths:
            for actor,role in ((self.owner,'member'),(self.admin,'admin')):
                self.assertEqual(self.client(actor,role).get('/api/v1' + path).status_code,200)
            self.assertEqual(self.client(self.other).get('/api/v1' + path).status_code,403)
        with self.connection() as conn:
            conn.execute("UPDATE encounter_versions SET status='active' WHERE version_id=%s", (self.vid,))
        # A valid-looking source inherited from another user's run cannot widen that origin's ACL.
        from app.services.knowledge_source_projection_service import seal_persisted_source_receipt
        foreign = seal_persisted_source_receipt({**grounding['sources'][0], 'origin_run_id': self.ordinary})
        with self.connection() as conn:
            conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s',
                (json.dumps({'knowledge_grounding': {**grounding,'sources':[foreign]}}), self.run_id))
        for path in source_paths:
            self.assertEqual(self.client().get('/api/v1' + path).status_code, 403)
        with self.connection() as conn:
            conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s',
                (json.dumps({'knowledge_grounding': grounding}), self.run_id))
        # Revoke the live file: a receipt is no substitute for live source authorization.
        with self.connection() as conn:
            conn.execute("UPDATE files SET lifecycle_status='deleted' WHERE file_id=%s", (file_id,))
        for path in source_paths:
            self.assertIn(self.client().get('/api/v1' + path).status_code, (403,404))

    def test_runnable_skill_filter_uses_real_public_target_and_declared_version(self):
        from app.api.v1.skills import router
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET bundle_root_path='fixture-bundle' WHERE skill_version_id=%s", (self.svid,))
        client = self.client()
        client.app.include_router(router, prefix='/api/v1')
        items = client.get('/api/v1/skills?encounter_input=true&active_published=true').json()['data']
        selected = [item for item in items if item['skill_id'] == self.sid]
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]['runnable_version_id'], self.svid)
        # A private ability visible to another actor remains unusable without ownership/install.
        with self.connection() as conn:
            conn.execute("UPDATE skills SET visibility_scope='user' WHERE skill_id=%s", (self.sid,))
        other = self.client(self.other)
        other.app.include_router(router, prefix='/api/v1')
        self.assertNotIn(self.sid, {item['skill_id'] for item in other.get('/api/v1/skills?encounter_input=true').json()['data']})
        viewer = self.client(self.owner,'viewer')
        viewer.app.include_router(router, prefix='/api/v1')
        self.assertEqual(viewer.get('/api/v1/skills?encounter_input=true').json()['data'], [])
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET runtime_status='pending' WHERE skill_version_id=%s", (self.svid,))
        items = client.get('/api/v1/skills?encounter_input=true').json()['data']
        self.assertNotIn(self.sid, {item['skill_id'] for item in items})
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET runtime_status='ready',launch_contract_json=%s WHERE skill_version_id=%s",
                         (json.dumps({'runner_scope':'case','input_mode':'case_pdf'}), self.svid))
        items = client.get('/api/v1/skills?encounter_input=true').json()['data']
        self.assertNotIn(self.sid, {item['skill_id'] for item in items})
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET launch_contract_json=NULL,input_schema_json='{}' WHERE skill_version_id=%s",(self.svid,))
        items = client.get('/api/v1/skills?encounter_input=true').json()['data']
        self.assertNotIn(self.sid, {item['skill_id'] for item in items})


    def test_record_input_block_keeps_skill_listed_with_plain_reason(self):
        from app.api.v1.skills import router
        from app.services import patient_record_run_context as contexts
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET bundle_root_path='fixture-bundle' WHERE skill_version_id=%s", (self.svid,))
        client = self.client()
        client.app.include_router(router, prefix='/api/v1')
        block = {'code': contexts.SOURCE_UNSUPPORTED, 'message': '所选病历是上传的 PDF 病历。'}
        with patch.object(contexts, 'version_prerequisite', return_value=block):
            items = client.get('/api/v1/skills?encounter_input=true&active_published=true&record_version_ids=any').json()['data']
        selected = [item for item in items if item['skill_id'] == self.sid]
        self.assertEqual(len(selected), 1)
        self.assertIs(selected[0]['run_available'], False)
        self.assertEqual(selected[0]['run_block_message'], block['message'])

if __name__ == '__main__': unittest.main()
