"""Run-board keyword filtering against private PostgreSQL fixtures; no models."""
from tests.support import test_env  # noqa: F401
import json
import os
from pathlib import Path
import time
import unittest
import uuid

from app.services import skill_run_router_service as router
from tests.unit import test_skill_run_controls_pg as fixture


class RunsBoardSearchPG(unittest.TestCase):
    setUpClass = classmethod(fixture.RunControlsPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.RunControlsPG.tearDownClass.__func__)
    connection = fixture.RunControlsPG.connection
    setUp = fixture.RunControlsPG.setUp
    set_actor = fixture.RunControlsPG.set_actor

    def file(self, name, *, owner=None, record=False):
        fid = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("""INSERT INTO files(file_id,original_name,storage_key,file_sha256,file_size_bytes,
                uploaded_by,source_channel,created_at) VALUES(%s,%s,%s,%s,1,%s,%s,'fixture')""",
                (fid, name, 'synthetic/' + fid, 'a' * 64, owner or self.owner,
                 'patient_record_upload' if record else 'upload'))
        return fid

    def insert_run(self, *, files=None, owner=None, parent=None, created='2026-11-01T00:00:00Z'):
        rid = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,
                input_text,input_files_json,status,created_at,visibility_scope,run_purpose,parent_run_id)
                VALUES(%s,%s,%s,%s,'not a searchable filename',%s,'success',%s,'user','production_review',%s)""",
                (rid, self.sid, self.vid, owner or self.owner,
                 json.dumps(files) if files is not None else None, created, parent))
        return rid

    def outsider(self):
        """A member of another department: same-department records are readable since #1433."""
        uid = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,department,created_at,updated_at) "
                         "VALUES(%s,%s,'test-only','member','synthetic-other-dept','fixture','fixture')", (uid, uid))
        return uid

    def record(self, name='合成上传病历.pdf', *, owner=None, encounter=None, sequence=1):
        owner = owner or self.owner
        fid = self.file(name, owner=owner, record=True)
        eid, vid, did = encounter or uuid.uuid4().hex, uuid.uuid4().hex, uuid.uuid4().hex
        with self.connection() as conn:
            if not encounter:
                conn.execute("INSERT INTO encounters(encounter_id,uploaded_by,created_at) VALUES(%s,%s,'fixture')", (eid, owner))
            conn.execute("INSERT INTO documents(document_id,owner_kind,created_by,created_at) VALUES(%s,'encounter',%s,'fixture')", (did, owner))
            conn.execute("""INSERT INTO encounter_versions(version_id,encounter_id,document_id,file_id,
                file_sha256,uploaded_by,upload_sequence,idempotency_key,created_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'fixture')""",
                (vid, eid, did, fid, 'a' * 64, owner, sequence, uuid.uuid4().hex))
        return eid, vid

    def bind(self, rid, record):
        with self.connection() as conn:
            conn.execute("""INSERT INTO encounter_run_bindings(run_id,encounter_id,version_id,context_json,created_at)
                VALUES(%s,%s,%s,'{}','fixture')""", (rid, *record))

    def identifier(self, record, value, kind='medical_record_no'):
        with self.connection() as conn:
            conn.execute("""INSERT INTO encounter_identifiers(identifier_id,encounter_id,identifier_type,
                raw_value,normalized_value,source,source_version_id,confirmed_by,confirmed_at)
                VALUES(%s,%s,%s,%s,%s,'manual',%s,%s,'fixture')""",
                (uuid.uuid4().hex, record[0], kind, value, value.upper(), record[1], self.owner))

    def search(self, keyword=None, **params):
        response = self.client.get('/api/v1/skill-runs', params={
            'skill_id': self.sid, **({'keyword': keyword} if keyword is not None else {}), **params})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']

    def test_uploaded_file_search_filters_before_count_and_pagination_without_duplicates(self):
        fid = self.file('合成 上传A_100%.xlsx')
        older = self.insert_run(files=[fid, fid], created='2026-11-01T00:00:00Z')
        newer = self.insert_run(files=[fid], created='2026-11-02T00:00:00Z')
        self.insert_run(files=[fid], owner=self.other)
        self.insert_run(files={'not': 'an array'})
        for page, expected in [(1, newer), (2, older)]:
            result = self.search('上传A_100%', page=page, page_size=1)
            self.assertEqual(result['total'], 2)
            self.assertEqual([r['run_id'] for r in result['items']], [expected])
        self.assertEqual(self.search('not a searchable filename')['total'], 0)
        self.assertEqual(self.search('合成能力')['total'], 4)

    def test_record_filename_and_confirmed_numbers_use_exact_bound_version(self):
        record = self.record()
        rid = self.insert_run()
        self.bind(rid, record)
        for kind, value in [('medical_record_no', 'SYN-CASE-001'), ('inpatient_no', 'SYN-IN-002'),
                            ('outpatient_no', 'SYN-OUT-003'), ('manual_no', 'SYN-MAN-004')]:
            self.identifier(record, value, kind)
            self.assertEqual([r['run_id'] for r in self.search(value)['items']], [rid])
        for keyword in ['上传病历', record[0]]:
            self.assertEqual([r['run_id'] for r in self.search(keyword)['items']], [rid])
        newer = self.record('合成新版本.pdf', encounter=record[0], sequence=2)
        self.identifier(newer, 'SYN-NEW-VERSION')
        self.assertEqual(self.search('新版本')['total'], 0)
        self.assertEqual(self.search('SYN-NEW-VERSION')['total'], 0)

    def test_record_search_cannot_bypass_binding_acl_even_with_shared_run(self):
        hidden = self.record('合成不应可见.pdf', owner=self.outsider())
        rid = self.insert_run(owner=self.owner)
        self.bind(rid, hidden)
        self.identifier(hidden, 'SYN-HIDDEN')
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET visibility_scope='shared' WHERE run_id=%s", (rid,))
        for keyword in ['不应可见', 'SYN-HIDDEN', hidden[0], rid]:
            self.assertEqual(self.search(keyword)['total'], 0)
        self.set_actor(self.admin, 'admin')
        self.assertEqual(self.search('SYN-HIDDEN')['total'], 1)

    def test_record_batch_parent_matches_readable_direct_child_only(self):
        parent = self.insert_run()
        visible = self.record('合成批量病历.pdf')
        child = self.insert_run(parent=parent)
        self.bind(child, visible)
        self.identifier(visible, 'SYN-BATCH-001')
        hidden = self.record('合成批量隐私.pdf', owner=self.outsider())
        self.bind(self.insert_run(parent=parent), hidden)
        self.identifier(hidden, 'SYN-BATCH-HIDDEN')
        for keyword in ['批量病历', 'SYN-BATCH-001']:
            result = self.search(keyword)
            self.assertEqual(result['total'], 1)
            self.assertEqual([r['run_id'] for r in result['items']], [parent])
        self.assertEqual(self.search('批量隐私')['total'], 0)
        self.assertEqual(self.search('SYN-BATCH-HIDDEN')['total'], 0)

    def test_keyword_count_and_page_explain_avoid_large_result_json(self):
        record = self.record()
        self.identifier(record, 'SYN-PLAN')
        self.bind(self.insert_run(), record)
        # Enough candidates to expose an identifier-table scan repeated per run.
        for index in range(40):
            other = self.record(f'合成性能对照-{index}.pdf')
            self.bind(self.insert_run(), other)
            self.identifier(other, f'SYN-CONTROL-{index}')
        with self.connection() as conn:
            for table in ('general_runs', 'encounter_run_bindings', 'encounter_identifiers', 'encounter_versions', 'files'):
                conn.execute('ANALYZE ' + table)
            where, params = router._run_list_where(conn, user_id=self.owner, role='member',
                department='synthetic-dept', skill_id=self.sid, keyword='SYN-PLAN')
            plans = {}
            for name, select in [('count', 'SELECT COUNT(1)'),
                                 ('page', 'SELECT srv.run_id')]:
                suffix = '' if name == 'count' else ' ORDER BY srv.created_at DESC LIMIT 10 OFFSET 0'
                plans[name] = conn.execute('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' + select + ' ' +
                    router.RUN_LIST_FROM + where + suffix, params).fetchone()['QUERY PLAN']
            serialized = json.dumps(plans)
            for forbidden in ('output_object_json', 'trace_json', 'agent_trace_json',
                              'skill_version_snapshot_json', 'inputs_json', 'context_json'):
                self.assertNotIn(forbidden, serialized)
            for table in ('files', 'encounter_run_bindings', 'encounter_identifiers'):
                self.assertIn(table, serialized)
            def nodes(node):
                yield node
                for child in node.get('Plans', []):
                    yield from nodes(child)
            for plan in plans.values():
                identifier_scans = [n for n in nodes(plan[0]['Plan']) if n.get('Relation Name') == 'encounter_identifiers']
                self.assertTrue(identifier_scans)
                self.assertTrue(all(n['Actual Loops'] <= 1 for n in identifier_scans), identifier_scans)
            timings = {}
            for keyword in (None, 'SYN-PLAN', '合成性能对照', 'SYN-NO-MATCH'):
                started = time.perf_counter()
                result = self.search(keyword)
                timings[str(keyword)] = dict(total=result['total'], elapsed_ms=round((time.perf_counter()-started)*1000, 3))
            if directory := os.environ.get('RUNSBOARD_EVIDENCE_DIR'):
                Path(directory, 'keyword-explain.json').write_text(json.dumps(plans, ensure_ascii=False, indent=2))
                Path(directory, 'list-timings.json').write_text(json.dumps(timings, ensure_ascii=False, indent=2))
