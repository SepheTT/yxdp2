"""Classification paused: no model fact work, HIS rule mapping still publishes, originals stay runnable."""
from tests.support import test_env  # noqa: F401
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch
from tests.unit import test_patient_record_facts_storage as pdf_tests
from tests.unit import test_his_snapshot_facts_pg as his_tests
from tests.support.his_facts import detail
from app.services import patient_record_facts_storage as store


def paused():
    return patch.object(store, 'facts_enabled', return_value=False)


class PausedPdfFactsTests(pdf_tests.FactStorageTests):
    def generations(self, v):
        with self.connection() as conn:
            return conn.execute('SELECT * FROM encounter_fact_generations WHERE version_id=%s', (v,)).fetchall()

    def classification(self, v):
        from app.services.patient_record_versions import processing_view
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s', (v,)).fetchone()
            c = processing_view(conn, row)['classification']
        return c['status'], c['has_published'], c['run_ready']

    def test_paused_pdf_creates_no_work_progress_paused_and_directory_makes_run_ready(self):
        with paused(), patch.object(store, 'call_model', side_effect=AssertionError('model forbidden')):
            v, run, sid = self.create()
            self.assertEqual(self.drain(sid)['status'], 'complete')
            self.assertEqual(self.generations(v), [])
            self.assertNotIn(v, {r['version_id'] for r in store.pending_versions()})
            store.prepare_facts(v)
            self.assertEqual(self.generations(v), [])
            with self.connection() as conn:
                version = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s', (v,)).fetchone()
                self.assertIsNone(store.schedule(conn, version))
            facts = self.client().get(f'/api/v1/patient-records/versions/{v}/progress').json()['data']['facts']
            self.assertEqual((facts['status'], facts['label']), ('paused', '整理分类信息（已暂停）'))
            self.assertEqual(self.classification(v), ('paused', False, True))
        # Switch on: the same record is not runnable until facts publish (main behaviour).
        self.assertEqual(self.classification(v), ('not_started', False, False))

    def test_paused_existing_generation_is_not_dispatched_claimed_or_resumed(self):
        v, run, gid = self.create_facts()
        with paused(), patch.object(store, 'call_model', side_effect=AssertionError('model forbidden')):
            self.assertNotIn(gid, {r['generation_id'] for r in store.pending()})
            store.process_step(gid)
            with self.connection() as conn:
                row = conn.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s', (gid,)).fetchone()
            self.assertEqual((row['status'], row['attempts'], row['lease_token']), ('pending', 0, None))
            response = self.client().post(f'/api/v1/patient-records/versions/{v}/facts/resume')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['data'], {'resumed': False, 'paused': True})
            summary = self.client().get(f'/api/v1/patient-records/versions/{v}/facts/summary').json()['data']
            self.assertEqual(summary['facts']['status'], 'paused')
        # Switch back on: the untouched generation completes exactly as before.
        self.assertEqual(self.drain_facts(gid)['status'], 'published')

    def test_published_facts_stay_readable_and_runnable_when_paused(self):
        v, run, gid = self.create_facts()
        self.assertEqual(self.drain_facts(gid)['status'], 'published')
        with paused():
            summary = self.client().get(f'/api/v1/patient-records/versions/{v}/facts/summary').json()['data']
            self.assertTrue(summary['has_published'])
            self.assertEqual(summary['facts']['status'], 'published')
            self.assertEqual(self.client().get(f'/api/v1/patient-records/versions/{v}/facts').status_code, 200)

    def test_paused_dispatch_skips_narrative_scan(self):
        scans = []
        async def record(ctx, scan, **kwargs):
            scans.append(scan)
        with patch.object(store.jobs, 'enqueue_scan', AsyncMock(side_effect=record)):
            with paused():
                asyncio.run(store.dispatch({}))
            self.assertEqual(scans, [store.pending_versions, store.pending])
            scans.clear()
            asyncio.run(store.dispatch({}))
            self.assertEqual(scans, [store.pending_versions, store.pending_narrative_versions, store.pending])


class PausedHisFactsTests(his_tests.HisFactsPGTests):
    def v2(self, *rows):
        source = self.seed(empty=True)
        with self.connection() as c:
            for row in rows:
                c.execute('INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,visit_date,data_content,data_json) VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb)',
                    (source + ':' + row['id'], source, row['data_source'], row['data_type'], row['visit_date'], row['data_content'], json.dumps(row['data_json'])))
        result = self.read(source); self.freeze(result); self.confirm(result['version_id'])
        with self.connection() as c:
            return c.execute('SELECT * FROM encounter_versions WHERE version_id=%s', (result['version_id'],)).fetchone()

    def test_paused_his_rule_mapping_publishes_without_narrative_supplement(self):
        narrative = detail('n', typ='TEXT', source='ADMISSION_RECORD')
        narrative.update(data_content='诊断：合成肺炎', data_json={})
        with paused():
            v = self.v2(detail('m'), narrative)
            vid = v['version_id']
            self.assertIn(vid, {r['version_id'] for r in store.pending_versions()})
            store.prepare_facts(vid)
            with self.connection() as c:
                prep = c.execute("""SELECT generation_id FROM encounter_fact_generations WHERE version_id=%s
                    AND state_json::jsonb->>'his_mapping_preparation'='true'""", (vid,)).fetchone()['generation_id']
            self.assertIn(prep, {r['generation_id'] for r in store.pending()})
            store.process_step(prep)
            with self.connection() as c:
                g = c.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s', (prep,)).fetchone()
                self.assertEqual(g['status'], 'published', g['error_code'])
                self.assertEqual(c.execute('SELECT count(*) n FROM encounter_fact_work_items WHERE generation_id=%s', (prep,)).fetchone()['n'], 0)
            # A second round finds no mapping work and must not queue a narrative supplement.
            store.prepare_facts(vid)
            with self.connection() as c:
                self.assertIsNone(c.execute("""SELECT 1 FROM encounter_fact_generations WHERE version_id=%s
                    AND state_json::jsonb ? 'supplement_revision'""", (vid,)).fetchone())
            base = '/api/v1/patient-records/versions/' + vid + '/facts'
            summary = self.client().get(base + '/summary').json()['data']
            self.assertTrue(summary['has_published'])
            self.assertFalse(summary['can_organize_narrative'])
            response = self.client().post(base + '/organize-narrative')
            self.assertEqual(response.status_code, 409)
            self.assertIn('PATIENT_RECORD_FACTS_PAUSED', response.text)
            with self.connection() as c:
                version = c.execute('SELECT * FROM encounter_versions WHERE version_id=%s', (vid,)).fetchone()
                self.assertTrue(store.run_ready(c, version, store.parsing.bound_run(c, version)))

    def test_paused_his_model_mapping_is_not_scheduled_but_directory_is_runnable(self):
        with paused():
            _, v, gid = self.create(detail('m'))
            self.assertIsNone(gid)
            with self.connection() as c:
                self.assertEqual(c.execute('SELECT count(*) n FROM encounter_fact_generations WHERE version_id=%s',
                                           (v['version_id'],)).fetchone()['n'], 0)
                version = c.execute('SELECT * FROM encounter_versions WHERE version_id=%s', (v['version_id'],)).fetchone()
                self.assertTrue(store.run_ready(c, version, store.parsing.bound_run(c, version)))
            encounter = self.client().get('/api/v1/patient-records/encounters/' + version['encounter_id'])
            self.assertEqual(encounter.status_code, 200, encounter.text)
            self.assertTrue(encounter.json()['data']['default_run_ready'])
        with self.connection() as c:
            self.assertFalse(store.run_ready(c, version, store.parsing.bound_run(c, version)))
        self.assertFalse(self.client().get('/api/v1/patient-records/encounters/' + version['encounter_id']).json()['data']['default_run_ready'])


def load_tests(loader, tests, pattern):
    # Only this module's paused cases; the inherited suites run in their own modules.
    suite = unittest.TestSuite()
    for case in (PausedPdfFactsTests, PausedHisFactsTests):
        for name in loader.getTestCaseNames(case):
            if name in case.__dict__:
                suite.addTest(case(name))
    return suite
