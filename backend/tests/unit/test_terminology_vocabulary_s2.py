"""S2 synthetic two-hospital PostgreSQL and host material regressions."""
from tests.support import test_env  # noqa: F401
import json
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from fastapi import HTTPException
from openpyxl import load_workbook
from psycopg import errors
from app.core import database_pg as db
from app.services import terminology_store as store, table_review_service as table
from app.services.terminology_vocabulary import VocabularySnapshot, _freeze, _plain, load_seed, match_term
from app.services.table_prescription_material import prepare_table_prescriptions
from app.services.table_supply_days import compute_supply_days
from tests.unit import test_patient_record_api as fixture
from tests.unit.test_ppi_review_s1s2 import workbook, MAPPING


class TerminologyStoragePG(unittest.TestCase):
    setUpClass = classmethod(fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixture.PatientRecordApiTests.connection
    client = fixture.PatientRecordApiTests.client
    upload = fixture.PatientRecordApiTests.upload
    encounter = fixture.PatientRecordApiTests.encounter

    def setUp(self):
        self.owner, self.other = 'admin-' + uuid.uuid4().hex, 'reviewer-' + uuid.uuid4().hex
        with self.connection() as conn:
            for user, role, clinical in [(self.owner, 'admin', False), (self.other, 'member', True)]:
                conn.execute("""INSERT INTO users(user_id,username,password_hash,role,is_clinical_reviewer,created_at,updated_at)
                  VALUES (%s,%s,'synthetic',%s,%s,'synthetic','synthetic')""", (user, user, role, clinical))
            self.public = store.import_public_seed(conn)
            self.a = self.scope(conn, '合成甲医院-')
            self.b = self.scope(conn, '合成乙医院-')

    def scope(self, conn, name):
        return store.create_hospital_scope(conn, hospital_name=name + uuid.uuid4().hex,
                     approval_basis='合成人工核对名称', user_id=self.owner)

    def draft(self, scope, cid='bid', word='院频', **extra):
        return {'base_public_release_id': scope['draft_json']['base_public_release_id'],
                'aliases': [dict(text=word, dimension='frequency', concept_id=cid, reason='合成人工批准用法', **extra)]}

    def save(self, conn, scope, draft):
        return store.save_draft(conn, scope['scope_id'], expected_revision=scope['revision'], draft=draft, user_id=self.other)

    def release(self, conn, scope, cid='bid', word='院频', **extra):
        scope = self.save(conn, scope, self.draft(scope, cid, word, **extra))
        return store.publish(conn, scope['scope_id'], expected_revision=scope['revision'], user_id=self.owner)

    def confirmation(self, version, name, *, basis='合成人工确认依据', manual=True):
        cid = uuid.uuid4().hex
        values = [] if name is None else [dict(field='hospital', value=name, manual=manual,
                     source_ref=None if manual else {'field': 'hospital', 'value': name, 'candidate_id': 'synthetic'})]
        with self.connection() as conn:
            conn.execute("""INSERT INTO encounter_identity_confirmations
              (confirmation_id,version_id,candidates_json,confirmed_values_json,modification_basis,
               config_version,match_result_json,confirmed_by,confirmed_at)
              VALUES (%s,%s,'[]',%s,%s,'synthetic','{}',%s,'synthetic')""",
              (cid, version, json.dumps(values), basis, self.owner))
        return cid

    def version(self):
        response = self.upload()
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']['version_id']

    def count(self, conn, scope):
        return conn.execute('SELECT count(*) AS n FROM terminology_releases WHERE scope_id=%s', (scope['scope_id'],)).fetchone()['n']

    def test_seed_import_startup_idempotent_leading_zero_hash(self):
        with self.connection() as conn:
            before = store.get_scope(conn, 'public')
            n = self.count(conn, before)
            for _ in range(3): self.assertEqual(store.import_public_seed(conn).ref, self.public.ref)
            self.assertEqual(store.get_scope(conn, 'public'), before)
            self.assertEqual(self.count(conn, before), n)
            self.assertEqual(store.content_hash(_plain(self.public.payload)), self.public.content_hash)
            self.assertEqual(match_term('bid', 'frequency', self.public)['standard_mappings'][0]['code'], '01')
        with self.engine.begin() as conn:
            db._ensure_terminology_storage(conn)
            db._ensure_terminology_storage(conn)
        with self.connection() as conn: self.assertEqual(store.get_scope(conn, 'public'), before)

    def test_two_hospitals_isolation_unknown_public(self):
        with self.connection() as conn:
            a, b = self.release(conn, self.a), self.release(conn, self.b, 'tid')
            self.assertEqual(match_term('院频', 'frequency', a)['concept_id'], 'bid')
            self.assertEqual(match_term('院频', 'frequency', b)['concept_id'], 'tid')
            unknown = store.select_for_version(conn)['snapshot']
            self.assertEqual(unknown.ref, self.public.ref)
            self.assertEqual(match_term('院频', 'frequency', unknown)['status'], 'unknown')
            self.release(conn, store.get_scope(conn, self.a['scope_id']), 'qd')
            self.assertEqual(store.load_release(conn, b.release_id).ref, b.ref)
            self.assertEqual(store.get_scope(conn, self.b['scope_id'])['active_release_id'], b.release_id)
            self.assertEqual(store.current_public(conn).ref, self.public.ref)

    def test_unpublished_draft_not_visible(self):
        with self.connection() as conn:
            self.save(conn, self.a, self.draft(self.a))
            self.assertIsNone(store.get_scope(conn, self.a['scope_id'])['active_release_id'])
        version = self.version()
        self.confirmation(version, self.a['hospital_name_raw'])
        with self.connection() as conn:
            selected = store.select_for_version(conn, version)
            self.assertEqual(selected['snapshot'].ref, self.public.ref)
            self.assertEqual(selected['identity']['selection_reason'], 'hospital_unregistered_or_unpublished')

    def test_stale_draft_and_publish_409_no_overwrite(self):
        with self.connection() as conn:
            saved = self.save(conn, self.a, self.draft(self.a))
            with self.assertRaises(HTTPException) as raised: self.save(conn, self.a, self.draft(self.a, 'tid'))
            self.assertEqual(raised.exception.status_code, 409)
            self.assertEqual(store.get_scope(conn, self.a['scope_id']), saved)
            with self.assertRaises(HTTPException) as raised:
                store.publish(conn, self.a['scope_id'], expected_revision=1, user_id=self.owner)
            self.assertEqual(raised.exception.status_code, 409)
            self.assertEqual(self.count(conn, self.a), 0)

    def test_concurrent_edit_one_revision_wins(self):
        barrier = threading.Barrier(2)
        def attempt(cid):
            with self.connection() as conn:
                barrier.wait(timeout=5)
                try: return self.save(conn, self.a, self.draft(self.a, cid))['revision']
                except HTTPException as e: return e.status_code
        with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(attempt, ['bid', 'tid']))
        self.assertEqual(sorted(results), [2, 409])

    def test_concurrent_publish_same_draft_one_release_and_retry(self):
        with self.connection() as conn: scope = self.save(conn, self.a, self.draft(self.a))
        barrier = threading.Barrier(2)
        def attempt(_):
            with self.connection() as conn:
                barrier.wait(timeout=5)
                return store.publish(conn, scope['scope_id'], expected_revision=scope['revision'], user_id=self.owner).ref
        with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(attempt, range(2)))
        self.assertEqual(results[0], results[1])
        with self.connection() as conn:
            self.assertEqual(self.count(conn, scope), 1)
            self.assertEqual(store.get_scope(conn, scope['scope_id'])['active_release_id'], results[0]['release_id'])
            saved = self.save(conn, scope, self.draft(scope))
            again = store.publish(conn, saved['scope_id'], expected_revision=saved['revision'], user_id=self.owner)
            self.assertEqual(again.ref, results[0])
            self.assertEqual(self.count(conn, scope), 1)

    def test_failure_after_insert_rolls_back_release_and_pointer(self):
        with self.connection() as conn:
            scope = self.save(conn, self.a, self.draft(self.a))
            conn.execute("""CREATE FUNCTION synthetic_pointer_failure() RETURNS trigger LANGUAGE plpgsql AS $$
              BEGIN RAISE EXCEPTION 'synthetic pointer failure'; END $$""")
            conn.execute("""CREATE TRIGGER synthetic_pointer_failure BEFORE UPDATE OF active_release_id
              ON terminology_scopes FOR EACH ROW EXECUTE FUNCTION synthetic_pointer_failure()""")
            try:
                with self.assertRaises(errors.RaiseException):
                    store.publish(conn, scope['scope_id'], expected_revision=scope['revision'], user_id=self.owner)
                self.assertEqual(self.count(conn, scope), 0)
                self.assertIsNone(store.get_scope(conn, scope['scope_id'])['active_release_id'])
            finally:
                conn.execute('DROP TRIGGER synthetic_pointer_failure ON terminology_scopes')
                conn.execute('DROP FUNCTION synthetic_pointer_failure()')

    def test_database_immutable_and_pointer_scope_constraints(self):
        with self.connection() as conn:
            a = self.release(conn, self.a)
            for sql, params in [
                ("UPDATE terminology_releases SET published_by='overwrite' WHERE release_id=%s", (a.release_id,)),
                ('DELETE FROM terminology_releases WHERE release_id=%s', (a.release_id,)),
                ('TRUNCATE terminology_releases CASCADE', ())]:
                with self.assertRaises(errors.ObjectNotInPrerequisiteState):
                    with conn.transaction(): conn.execute(sql, params)
            with self.assertRaises(errors.ForeignKeyViolation):
                with conn.transaction():
                    conn.execute('UPDATE terminology_scopes SET active_release_id=%s WHERE scope_id=%s', (a.release_id, self.b['scope_id']))
            self.assertEqual(store.load_release(conn, a.release_id).ref, a.ref)

    def test_standard_grammar_conflict_invalid_target_protection(self):
        with self.connection() as conn:
            for word in ['bid', '2次/天', 'q5h', 'q24h', '必要时', '术中']:
                with self.subTest(word=word), self.assertRaisesRegex(ValueError, 'standard_meaning_protected'):
                    self.save(conn, self.a, self.draft(self.a, 'qd', word, override_public=True))
            for d in [dict(self.draft(self.a), concepts=[]), self.draft(self.a, 'not-a-concept'),
                      dict(self.draft(self.a), aliases=[dict(text='院频', dimension='route', concept_id='bid', reason='test')])]:
                with self.assertRaises(ValueError): self.save(conn, self.a, d)
            conflict = self.draft(self.a)
            conflict['aliases'].append(dict(conflict['aliases'][0], concept_id='tid'))
            with self.assertRaisesRegex(ValueError, 'alias_conflict'): self.save(conn, self.a, conflict)
            self.assertEqual(store.get_scope(conn, self.a['scope_id'])['revision'], 1)

    def test_hospital_broader_route_stays_noncomputable_for_container(self):
        with self.connection() as conn:
            scope = self.a
            draft = dict(scope['draft_json'], aliases=[dict(text='院内静脉上位', dimension='route',
                concept_id='intravenous', reason='合成来源只能证明上位途径')])
            scope = self.save(conn, scope, draft)
            release = store.publish(conn, scope['scope_id'], expected_revision=scope['revision'], user_id=self.owner)
            match = match_term('院内静脉上位', 'route', release)
            self.assertEqual(match['status'], 'broader_only')
            self.assertFalse(match['recognized'])
            result = compute_supply_days(dict(specification='40mg', quantity='1瓶', dose='30mg',
                frequency='qd', route='院内静脉上位'), snapshot=release)
            self.assertEqual(result['status'], 'gap')

    def test_ivgtt_cannot_be_reinterpreted_as_injection(self):
        with self.connection() as conn:
            draft = dict(self.a['draft_json'], aliases=[dict(text='ivgtt', dimension='route',
                concept_id='iv_injection', reason='合成错误改义', override_public=True)])
            with self.assertRaisesRegex(ValueError, 'standard_meaning_protected'):
                self.save(conn, self.a, draft)

    def test_local_override_requires_explicit_human_decision(self):
        with self.connection() as conn:
            draft = dict(self.draft(self.a), aliases=[dict(text='iv', dimension='route', concept_id='iv_drip', reason='合成院内静滴约定')])
            with self.assertRaisesRegex(ValueError, 'override_confirmation_required'): self.save(conn, self.a, draft)
            draft['aliases'][0]['override_public'] = True
            scope = self.save(conn, self.a, draft)
            release = store.publish(conn, scope['scope_id'], expected_revision=scope['revision'], user_id=self.owner)
            self.assertEqual(match_term('iv', 'route', release)['concept_id'], 'iv_drip')
            self.assertEqual(match_term('iv', 'route', self.public)['status'], 'ambiguous')

    def test_alias_stop_only_changes_new_release(self):
        with self.connection() as conn:
            old = self.release(conn, self.a)
            new = self.release(conn, store.get_scope(conn, self.a['scope_id']), active=False)
            self.assertEqual(match_term('院频', 'frequency', new)['status'], 'unknown')
            self.assertEqual(match_term('院频', 'frequency', store.load_release(conn, old.release_id))['concept_id'], 'bid')

    def test_public_upgrade_requires_explicit_hospital_rebase(self):
        with self.connection() as conn:
            old = self.release(conn, self.a)
            payload = _plain(load_seed().payload)
            payload['seed_version'] = 'synthetic-public-v2'
            payload['aliases'].append(dict(text='合成新版公共', dimension='frequency', concept_id='qd', status='matched', source_refs=['approved_plan']))
            synthetic = VocabularySnapshot(_freeze(payload), store.content_hash(payload))
            with patch.object(store, 'load_seed', return_value=synthetic): public_v2 = store.import_public_seed(conn)
            self.assertEqual(store.current_public(conn).ref, self.public.ref)
            conn.execute("UPDATE terminology_scopes SET active_release_id=%s WHERE scope_id='public'", (public_v2.release_id,))
            self.assertEqual(match_term('合成新版公共', 'frequency', store.current_public(conn))['concept_id'], 'qd')
            self.assertEqual(match_term('合成新版公共', 'frequency', store.load_release(conn, old.release_id))['status'], 'unknown')
            scope = store.get_scope(conn, self.a['scope_id'])
            draft = self.draft(scope); draft['base_public_release_id'] = public_v2.release_id
            scope = self.save(conn, scope, draft)
            new = store.publish(conn, scope['scope_id'], expected_revision=scope['revision'], user_id=self.owner)
            self.assertEqual(match_term('合成新版公共', 'frequency', new)['concept_id'], 'qd')
            self.assertEqual(new.base_public_release_id, public_v2.release_id)
            conn.execute("UPDATE terminology_scopes SET active_release_id=%s WHERE scope_id='public'", (self.public.release_id,))

    def test_per_upload_identity_beats_stale_encounter_hospital(self):
        with self.connection() as conn: a, b = self.release(conn, self.a), self.release(conn, self.b, 'tid')
        va, vb = self.version(), self.version()
        eid = self.encounter([va, vb])
        with self.connection() as conn:
            conn.execute('UPDATE encounters SET hospital=%s WHERE encounter_id=%s', (self.a['hospital_name_raw'], eid))
        self.confirmation(va, self.a['hospital_name_raw'])
        cb = self.confirmation(vb, self.b['hospital_name_raw'], manual=False)
        with self.connection() as conn:
            self.assertEqual(store.select_for_version(conn, va)['snapshot'].ref, a.ref)
            selected = store.select_for_version(conn, vb)
            self.assertEqual(selected['snapshot'].ref, b.ref)
            self.assertEqual(selected['identity']['identity_confirmation_ids'], [cb])

    def test_empty_unknown_conflicting_manual_without_basis_public(self):
        with self.connection() as conn: self.release(conn, self.a)
        for name, basis in [(None, 'basis'), ('未登记合成医院', 'basis'), (self.a['hospital_name_raw'], '')]:
            version = self.version(); self.confirmation(version, name, basis=basis)
            with self.connection() as conn:
                self.assertEqual(store.select_for_version(conn, version)['snapshot'].ref, self.public.ref)
        version = self.version()
        self.confirmation(version, self.a['hospital_name_raw']); self.confirmation(version, self.b['hospital_name_raw'])
        with self.connection() as conn:
            self.assertEqual(store.select_for_version(conn, version)['snapshot'].ref, self.public.ref)
            self.assertEqual(store.select_for_version(conn, 'missing-version')['snapshot'].ref, self.public.ref)

    def test_malformed_and_unsubstantiated_confirmation_uses_public(self):
        with self.connection() as conn: self.release(conn, self.a)
        for value in ['invalid json', '{}', json.dumps([dict(field='hospital',
                value=self.a['hospital_name_raw'], manual=False, source_ref={'field': 'source'})])]:
            version = self.version()
            cid = self.confirmation(version, self.a['hospital_name_raw'])
            with self.connection() as conn:
                conn.execute('UPDATE encounter_identity_confirmations SET confirmed_values_json=%s WHERE confirmation_id=%s', (value, cid))
                self.assertEqual(store.select_for_version(conn, version)['snapshot'].ref, self.public.ref)

    def test_human_permissions_admin_mapping_publish_clinical_edit(self):
        with self.connection() as conn:
            for role, clinical in [('viewer', True), ('member', False)]:
                user = uuid.uuid4().hex
                conn.execute("""INSERT INTO users(user_id,username,password_hash,role,is_clinical_reviewer,created_at,updated_at)
                    VALUES (%s,%s,'synthetic',%s,%s,'synthetic','synthetic')""", (user, user, role, clinical))
                with self.assertRaises(HTTPException):
                    store.save_draft(conn, self.a['scope_id'], expected_revision=1, draft=self.draft(self.a), user_id=user)
            for actor in [self.other, 'model-suggestion', None]:
                with self.assertRaises(HTTPException):
                    store.create_hospital_scope(conn, hospital_name='unapproved', approval_basis='test', user_id=actor)
                with self.assertRaises(HTTPException):
                    store.publish(conn, self.a['scope_id'], expected_revision=1, user_id=actor)
            for name, basis in [('', 'basis'), ('合成医院', '')]:
                with self.assertRaises(ValueError):
                    store.create_hospital_scope(conn, hospital_name=name, approval_basis=basis, user_id=self.owner)
            self.save(conn, self.a, self.draft(self.a))

    def test_missing_wrong_hash_scope_version_ref_fail_closed(self):
        with self.connection() as conn:
            a = self.release(conn, self.a)
            for ref in [dict(a.ref, content_hash='wrong'), dict(a.ref, release_id='missing'),
                        dict(a.ref, scope_id=self.b['scope_id']), dict(a.ref, matcher_version='future'), {}]:
                with self.assertRaises(ValueError): store.resolve_snapshot(conn, ref)
            self.assertEqual(store.resolve_snapshot(conn, load_seed().ref).ref, load_seed().ref)
            with self.assertRaises(TypeError): a.payload['aliases'][0]['text'] = 'mutate'

    def test_host_supply_material_rebuild_new_release_without_restart(self):
        with self.connection() as conn: old = self.release(conn, self.a)
        version = self.version(); self.confirmation(version, self.a['hospital_name_raw'])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'synthetic.xlsx'; workbook(path, (1,))
            wb = load_workbook(path); wb.active['I2'] = '院频'; wb.save(path); wb.close()
            opts = dict(file_id='synthetic', sheet='synthetic', header_rows=[1], data_start_row=2, column_mapping=MAPPING)
            material = prepare_table_prescriptions(path, terminology_snapshot=old, **opts)
            self.assertEqual(material['prescriptions'][0]['medications'][0]['supply_days']['days'], '7')
            marker = {'terminology_ref': old.ref}
            with self.connection() as conn: new = self.release(conn, store.get_scope(conn, self.a['scope_id']), 'qd')
            with self.connection() as conn:
                selected = store.select_for_version(conn, version)['snapshot']
                self.assertEqual(selected.ref, new.ref)
                rebuilt = prepare_table_prescriptions(path, terminology_ref=old.ref,
                    terminology_snapshot=store.resolve_snapshot(conn, old.ref), **opts)
                self.assertEqual(table.digest(rebuilt), table.digest(material)); self.assertEqual(rebuilt, material)
                latest = prepare_table_prescriptions(path, terminology_snapshot=selected, **opts)
                self.assertEqual(latest['prescriptions'][0]['medications'][0]['supply_days']['days'], '14')
                inputs = {'file': 'synthetic', 'mapping': json.dumps({k: v for k, v in opts.items() if k != 'file_id'})}
                with patch('app.services.general_task_service._resolve_runtime_files', return_value=[{'stored_path': str(path)}]):
                    self.assertEqual(table.read_material(conn, inputs, self.owner, marker), material)
                    public = table.read_material(conn, inputs, self.owner)
                self.assertEqual(public['terminology_ref']['scope_id'], 'public')
                self.assertEqual(public['prescriptions'][0]['medications'][0]['supply_days']['status'], 'gap')
            with self.assertRaises(ValueError): prepare_table_prescriptions(path, terminology_ref=new.ref, terminology_snapshot=old, **opts)
            with self.assertRaises(ValueError): prepare_table_prescriptions(path, terminology_ref=old.ref, **opts)
            self.assertEqual(compute_supply_days(dict(specification='20mg', quantity='14', dose='20mg', frequency='院频', route='口服'), snapshot=old)['days'], '7')
