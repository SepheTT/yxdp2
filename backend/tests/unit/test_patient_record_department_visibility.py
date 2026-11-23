"""Current uploader department grants reads, never record management (isolated PG)."""
from tests.support import test_env  # noqa: F401

import uuid
import unittest
import sqlite3
import json
import psycopg
from unittest.mock import patch

from fastapi import HTTPException
from tests.unit import test_patient_record_attached_runs as attached
from app.services import patient_record_run_context as contexts
from app.services import patient_record_run_access as reports
from app.services import skill_run_router_service as routes
from app.services.object_access_policy import build_object_read_where


class OwnerDepartmentPolicyTests(unittest.TestCase):
    def test_owner_current_department_sql_and_no_global_shortcut(self):
        with sqlite3.connect(':memory:') as conn:
            conn.executescript('CREATE TABLE users(user_id TEXT, department TEXT); '
                               'CREATE TABLE records(record_id TEXT, uploaded_by TEXT);')
            conn.executemany('INSERT INTO users VALUES (?,?)',
                             [('owner', 'a'), ('peer', 'a'), ('foreign', 'b'), ('none', None), ('system', None)])
            conn.executemany('INSERT INTO records VALUES (?,?)',
                             [('a', 'owner'), ('b', 'foreign'), ('n', 'none'), ('s', 'system')])
            for actor, role, department, expected in (
                ('owner', 'member', 'a', ['a']), ('peer', 'viewer', 'a', ['a']),
                ('foreign', 'member', 'b', ['b']), ('none', 'member', None, ['n']),
                ('none', 'member', '', ['n']), ('admin', 'admin', None, ['a', 'b', 'n', 's']),
            ):
                with self.subTest(actor=actor, department=department):
                    sql, params = build_object_read_where(user_id=actor, role=role, department=department,
                        table_alias='r', owner_column='uploaded_by', department_from_owner=True)
                    actual = conn.execute('SELECT record_id FROM records r WHERE ' + sql.replace('%s', '?') +
                                          ' ORDER BY record_id', params).fetchall()
                    self.assertEqual([row[0] for row in actual], expected)
            conn.execute("UPDATE users SET department='b' WHERE user_id='owner'")
            sql, params = build_object_read_where(user_id='peer', role='member', department='a',
                table_alias='r', owner_column='uploaded_by', department_from_owner=True)
            self.assertEqual(conn.execute('SELECT record_id FROM records r WHERE ' + sql.replace('%s', '?'), params).fetchall(), [])


class DepartmentVisibilityPGTests(unittest.TestCase):
    setUpClass = classmethod(attached.AttachedRunReadsPG.setUpClass.__func__)
    tearDownClass = classmethod(attached.AttachedRunReadsPG.tearDownClass.__func__)
    connection = attached.AttachedRunReadsPG.connection
    upload = attached.AttachedRunReadsPG.upload
    encounter = attached.AttachedRunReadsPG.encounter
    readable = attached.AttachedRunReadsPG.readable
    raw = attached.AttachedRunReadsPG.raw
    launch = attached.AttachedRunReadsPG.launch
    client = attached.AttachedRunReadsPG.client

    def setUp(self):
        attached.AttachedRunReadsPG.setUp(self)
        self.department = 'dept-' + uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute('UPDATE users SET department=%s WHERE user_id=ANY(%s)',
                         (self.department, [self.owner, self.other]))

    def test_same_department_reads_lists_all_versions_and_original(self):
        old = self.upload().json()['data']['version_id']
        with self.connection() as conn:
            conn.execute("UPDATE encounter_versions SET encounter_id=%s,upload_sequence=2,status='voided' WHERE version_id=%s",
                         (self.eid, old))
        reader = self.client(self.other)
        for path in (f'encounters/{self.eid}', f'versions/{self.vid}',
                     f'versions/{self.vid}/original', f'versions/{old}',
                     f'versions/{old}/original', f'versions/{self.vid}/documents'):
            with self.subTest(path=path):
                response = reader.get('/api/v1/patient-records/' + path)
                self.assertEqual(response.status_code, 200, response.text[:300])
        listing = reader.get(f'/api/v1/patient-records/encounters/{self.eid}/versions').json()['data']
        self.assertEqual({v['version_id'] for v in listing['items']}, {self.vid, old})
        for kind, key, value in (('encounters', 'encounter_id', self.eid), ('versions', 'version_id', self.vid)):
            response = reader.get('/api/v1/patient-records/' + kind).json()['data']
            self.assertIn(value, [row[key] for row in response['items']])
            item = next(row for row in response['items'] if row[key] == value)
            self.assertTrue(item['uploader_name'])

    def test_other_department_and_unassigned_only_see_own_records(self):
        for department in ('different-department', None, ''):
            with self.subTest(department=department), self.connection() as conn:
                conn.execute('UPDATE users SET department=%s WHERE user_id=%s', (department, self.other))
                conn.commit()
                client = self.client(self.other)
                for path in (f'encounters/{self.eid}', f'versions/{self.vid}', f'versions/{self.vid}/original'):
                    self.assertEqual(client.get('/api/v1/patient-records/' + path).status_code, 404)
                for kind, key, value in (('encounters', 'encounter_id', self.eid), ('versions', 'version_id', self.vid)):
                    data = client.get('/api/v1/patient-records/' + kind).json()['data']
                    self.assertNotIn(value, [row[key] for row in data['items']])
                own = self.upload(client).json()['data']['version_id']
                self.assertEqual(client.get(f'/api/v1/patient-records/versions/{own}').status_code, 200)
                with self.assertRaises(HTTPException):
                    self.launch(conn, False, user=self.other)

    def test_member_can_run_own_binding_but_loses_read_after_department_change(self):
        for stream in (False, True):
            with self.subTest(stream=stream), self.connection() as conn:
                run_id = self.launch(conn, stream, user=self.other)
                binding = conn.execute('SELECT * FROM encounter_run_bindings WHERE run_id=%s', (run_id,)).fetchone()
                self.assertEqual(binding['version_id'], self.vid)
                run = conn.execute('SELECT user_id FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                self.assertEqual(run['user_id'], self.other)
                contexts.authorized_version(conn, self.eid, self.vid, contexts.load_user(conn, self.other))
                conn.execute('UPDATE users SET department=NULL WHERE user_id=%s', (self.other,))
                with self.assertRaises(HTTPException):
                    contexts.authorized_version(conn, self.eid, self.vid, contexts.load_user(conn, self.other))
                conn.execute('UPDATE users SET department=%s WHERE user_id=%s', (self.department, self.other))

    def test_shared_member_cannot_manage_or_enumerate_identity_targets(self):
        client = self.client(self.other)
        actions = [
            ('post', f'versions/{self.vid}/void', {'revision': 1}),
            ('post', f'versions/{self.vid}/restore', {'revision': 1}),
            ('post', f'encounters/{self.eid}/void', {'revision': 1}),
            ('get', f'encounters/{self.eid}/merge-candidates', None),
            ('post', f'encounters/{self.eid}/merge', {'target_encounter_id': self.eid,
                'source_revision': 1, 'target_revision': 1, 'reason': 'test'}),
            ('post', f'versions/{self.vid}/identity-matches', {'revision': 1, 'values': [{'field': 'manual_no', 'value': 'synthetic'}], 'action': 'new'}),
            ('post', f'versions/{self.vid}/identity-confirmation', {'revision': 1, 'values': [{'field': 'manual_no', 'value': 'synthetic'}], 'action': 'new'}),
            ('post', f'versions/{self.vid}/retry', {'page_numbers': [1]}),
            ('post', f'versions/{self.vid}/facts/resume', {}),
            ('post', f'versions/{self.vid}/facts/organize-narrative', {}),
        ]
        for method, path, body in actions:
            with self.subTest(path=path):
                kwargs = {'json': body} if body is not None else {}
                response = getattr(client, method)('/api/v1/patient-records/' + path, **kwargs)
                self.assertIn(response.status_code, (403, 404), response.text[:400])
        with self.connection() as conn:
            row = conn.execute('SELECT status,revision FROM encounter_versions WHERE version_id=%s', (self.vid,)).fetchone()
            self.assertEqual(row, {'status': 'active', 'revision': 1})

    def test_report_single_list_counts_and_admin_follow_current_department(self):
        for actor, role, expected in ((self.other, 'member', True), (self.other, 'viewer', True), (self.admin, 'admin', True)):
            with self.subTest(role=role), self.connection() as conn:
                user = contexts.load_user(conn, actor)
                # Persisted role is authoritative for report ACL.
                conn.execute('UPDATE users SET role=%s WHERE user_id=%s', (role, actor))
                self.assertEqual(reports.bound_run_read_access(conn, self.run_id, actor), (True, None))
                where, params = reports.bound_run_read_where(user_id=actor, conn=conn)
                row = conn.execute('SELECT count(*) AS n FROM general_runs gr WHERE gr.run_id=%s AND ' + where,
                                   (self.run_id, *params)).fetchone()
                self.assertEqual(row['n'], 1)
                conn.commit()
                response = self.client(actor, role).get(f'/api/v1/patient-records/encounters/{self.eid}/runs')
                self.assertEqual(response.status_code, 200, response.text[:300])
                self.assertEqual(response.json()['data']['total'], 2)
        with self.connection() as conn:
            conn.execute("UPDATE users SET department=NULL,role='member' WHERE user_id=%s", (self.other,))
            self.assertEqual(reports.bound_run_read_access(conn, self.run_id, self.other), (True, 'access_denied'))
            where, params = reports.bound_run_read_where(user_id=self.other, conn=conn)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs gr WHERE gr.run_id=%s AND ' + where,
                                         (self.run_id, *params)).fetchone()['n'], 0)
            self.assertEqual(reports.bound_run_read_access(conn, self.run_id, self.admin), (True, None))

    def test_shared_read_does_not_grant_others_technical_events(self):
        with self.connection() as conn:
            base = dict(run_id=self.run_id, runner_scope='general', skill_id=self.sid)
            self.assertFalse(routes.check_run_technical_access(conn, base_row=base, user_id=self.other, role='member'))
            self.assertFalse(routes.check_run_technical_access(conn, base_row=base, user_id=self.owner, role='member'))
            self.assertTrue(routes.check_run_technical_access(conn, base_row=base, user_id=self.admin, role='admin'))

    def test_viewer_can_read_but_cannot_start_and_admin_can_still_manage(self):
        viewer = self.client(self.other, 'viewer')
        self.assertEqual(viewer.get(f'/api/v1/patient-records/versions/{self.vid}').status_code, 200)
        self.assertEqual(viewer.post(f'/api/v1/patient-records/versions/{self.vid}/void', json={'revision': 1}).status_code, 403)
        response = viewer.post('/api/v1/skill-runs', json={'skill_id': self.sid, 'general_input': self.raw()})
        self.assertEqual(response.status_code, 403, response.text[:300])
        admin = self.client(self.admin, 'admin')
        response = admin.post(f'/api/v1/patient-records/versions/{self.vid}/void', json={'revision': 1})
        self.assertEqual(response.status_code, 200, response.text[:300])

    def test_private_supplements_filter_report_lists_counts_latest_and_conclusions(self):
        from tests.unit.test_patient_record_supplements import SupplementPG
        file_id, _ = SupplementPG.file(self, text='synthetic private material')
        with self.connection() as conn:
            conn.execute('UPDATE general_runs SET inputs_json=%s,output_object_json=%s WHERE run_id=%s',
                (json.dumps({'supplementary_files': [{'file_id': file_id, 'role': 'reference'}]}),
                 json.dumps({'overall_verdict': 'private-supplement-conclusion'}), self.partial))
            self.assertIsNotNone(reports.bound_run_read_access(conn, self.partial, self.other)[1])
            where, params = reports.bound_run_read_where(user_id=self.other, conn=conn)
            ids = conn.execute('SELECT gr.run_id FROM general_runs gr WHERE ' + where, params).fetchall()
            self.assertNotIn(self.partial, [row['run_id'] for row in ids])
            self.assertIn(self.run_id, [row['run_id'] for row in ids])
            latest = reports.latest_encounter_runs(conn, [self.eid], skill_id=self.sid, user_id=self.other)
            self.assertEqual(latest[self.eid]['run_id'], self.run_id)
            listed = routes.list_skill_runs(conn, user_id=self.other, role='member', department=self.department,
                is_department_head=False, skill_id=self.sid)
            self.assertNotIn(self.partial, [r['run_id'] for r in listed['items']])
            self.assertNotIn('private-supplement-conclusion', listed['conclusions'])
        response = self.client(self.other).get(f'/api/v1/patient-records/encounters/{self.eid}/runs')
        self.assertEqual(response.status_code, 200, response.text[:300])
        self.assertEqual(response.json()['data']['total'], 1)
        self.assertNotIn('private-supplement-conclusion', response.text)

    def test_shared_reader_cannot_read_drafts_or_events(self):
        from app.services.material_blocks import drafts
        with self.connection() as conn:
            drafts.save(conn, self.run_id, 1, 'synthetic internal draft')
            with self.assertRaises(HTTPException) as rejected:
                drafts.read(conn, self.run_id, self.other)
            self.assertEqual(rejected.exception.status_code, 403)
            self.assertEqual(len(drafts.read(conn, self.run_id, self.owner)), 1)
        client = self.client(self.other)
        self.assertEqual(client.get(f'/api/v1/skill-runs/{self.run_id}').status_code, 200)
        self.assertEqual(client.get(f'/api/v1/skill-runs/{self.run_id}/events').status_code, 403)
        legacy = client.get(f'/api/v1/general-tasks/{self.run_id}')
        self.assertEqual(legacy.status_code, 200)
        self.assertNotIn('events', legacy.json()['data'])
        self.assertNotIn('trace', legacy.json()['data'])
        self.assertEqual(client.get(f'/api/v1/general-tasks/{self.run_id}/events').status_code, 403)
        self.assertEqual(client.get(f'/api/v1/patient-records/runs/{self.run_id}/drafts').status_code, 403)

    def test_no_attachment_path_does_not_check_each_report(self):
        with self.connection() as conn, patch('app.services.material_blocks.supplements.check_report_access') as check:
            reports.bound_run_read_where(user_id=self.other, conn=conn)
            check.assert_not_called()

    def test_department_read_does_not_bypass_skill_run_permission(self):
        from app.services import general_task_service as tasks
        with self.connection() as conn:
            before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
            with patch.object(tasks, 'resolve_runtime_policy', return_value={'can_run': False, 'reason': 'skill_access_denied'}):
                with self.assertRaisesRegex(ValueError, 'skill_access_denied'):
                    tasks.create_general_task(conn, {'skill_id': self.sid, 'general_input': self.raw()}, user_id=self.other)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], before)

    def test_allowlist_rejects_new_report_created_after_permission_scan(self):
        with self.connection() as reader:
            where, params = reports.bound_run_read_where(user_id=self.other, conn=reader)
            with self.connection() as writer:
                new_run = self.launch(writer, False, user=self.admin)
                writer.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',
                    (json.dumps({'issues': [{'basis_refs': [{'channel': 'supplement_reference', 'file_id': 'private'}]}]}), new_run))
            rows = reader.execute('SELECT gr.run_id FROM general_runs gr WHERE ' + where, params).fetchall()
            self.assertNotIn(new_run, [row['run_id'] for row in rows])

    def test_shared_record_count_plan_keeps_large_report_fields_out(self):
        with self.connection() as conn:
            where, params = routes._run_list_where(conn, user_id=self.other, role='member', department=self.department,
                completion='incomplete')
            plan = conn.execute('EXPLAIN (FORMAT JSON, VERBOSE) SELECT count(*) ' + routes.RUN_LIST_FROM + where,
                                params).fetchone()
            serialized = json.dumps(plan)
            for field in ('::jsonb', 'jsonb_array_elements', 'output_object_json', 'trace_json',
                          'agent_trace_json', 'skill_version_snapshot_json'):
                self.assertNotIn(field, serialized)

    def test_candidate_lock_prevents_unchecked_output_becoming_visible(self):
        from tests.unit.test_patient_record_supplements import SupplementPG
        file_id, _ = SupplementPG.file(self, text='synthetic private attachment')
        with self.connection() as setup:
            setup.execute('UPDATE general_runs SET inputs_json=%s,output_object_json=NULL WHERE run_id=%s',
                (json.dumps({'supplementary_files': [{'file_id': file_id, 'role': 'reference'}]}), self.partial))
        with self.connection() as reader, self.connection() as writer:
            where, params = reports.bound_run_read_where(user_id=self.other, conn=reader)
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                with writer.transaction():
                    writer.execute("SET LOCAL lock_timeout='100ms'")
                    writer.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',
                        (json.dumps({'overall_verdict': 'private-result'}), self.partial))
            row = reader.execute('SELECT gr.output_object_json FROM general_runs gr WHERE gr.run_id=%s AND ' + where,
                                 (self.partial, *params)).fetchone()
            self.assertIsNone(row['output_object_json'])
        with self.connection() as writer:
            writer.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',
                (json.dumps({'overall_verdict': 'private-result'}), self.partial))
        with self.connection() as reader:
            where, params = reports.bound_run_read_where(user_id=self.other, conn=reader)
            self.assertIsNone(reader.execute('SELECT gr.run_id FROM general_runs gr WHERE gr.run_id=%s AND ' + where,
                                            (self.partial, *params)).fetchone())
