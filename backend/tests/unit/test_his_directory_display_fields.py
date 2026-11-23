"""Synthetic frozen-generation compatibility and strict directory integrity."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from unittest.mock import patch

from tests.unit import test_his_snapshot_facts_pg as fpg
from tests.support.his_facts import detail, CATALOG
from app.services import patient_record_snapshots as his
from app.services import patient_record_sourceqa_index as index
from app.services import patient_record_processing as processing
from app.services.patient_record_medication_service import medication_list_for_scope


class FrozenDirectoryTests(fpg.HisFactsPGTests):
    def read_medications(self, version, generation):
        with self.connection() as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            conn.execute('SET LOCAL default_transaction_read_only=on')
            return medication_list_for_scope(conn, self.scope(version, generation), CATALOG, computed_at='frozen')

    def save_frozen(self, generation, frozen):
        with self.connection() as conn:
            conn.execute('UPDATE encounter_fact_generations SET snapshot_json=%s WHERE generation_id=%s',
                         (json.dumps(frozen), generation['generation_id']))

    def test_old_frozen_without_display_reads_current_medications(self):
        _, version, gid = self.create(detail('a'))
        generation = self.drain(gid)
        frozen = json.loads(generation['snapshot_json'])
        for doc in frozen['documents']:
            doc.pop('detail_labels', None)
        self.save_frozen(generation, frozen)
        result = self.read_medications(version, generation)
        with self.connection() as conn:
            self.assertTrue(all('detail_labels' not in doc for doc in his.snapshot_directory(conn, version)['items']))
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['coverage']['base_medication_count'], 1)

    def test_frozen_display_is_ignored_without_mutating_generation(self):
        _, version, gid = self.create(detail('a'))
        generation = self.drain(gid)
        expected = self.read_medications(version, generation)
        frozen = json.loads(generation['snapshot_json'])
        for doc in frozen['documents']:
            doc['detail_labels'] = {did: {'title': '旧显示标题', 'date': None} for did in doc['detail_ids']}
        self.save_frozen(generation, frozen)
        self.assertEqual(self.read_medications(version, generation), expected)
        with self.connection() as conn:
            saved = conn.execute('SELECT snapshot_json FROM encounter_fact_generations WHERE generation_id=%s', (gid,)).fetchone()
        self.assertEqual(json.loads(saved['snapshot_json']), frozen)

    def test_frozen_integrity_fields_still_rejected(self):
        _, version, gid = self.create(detail('a'), detail('b', source='TEMPORARY_ORDER'))
        generation = self.drain(gid)
        original = json.loads(generation['snapshot_json'])
        mutations = {
            'unit_text': lambda f: f['units'][0].update(full_text='tampered'),
            'detail_text': lambda f: f['details'][0].update(data_content='tampered'),
            'detail_json': lambda f: f['details'][0].update(data_json={}),
            'unit_boundary': lambda f: f['documents'][0].update(end_unit_id='other'),
            'detail_membership': lambda f: f['documents'][0].update(detail_ids=[]),
            'unit_membership': lambda f: f['documents'][0].update(unit_ids=[]),
            'document_identity': lambda f: f['documents'][0].update(document_id='other:0'),
            'document_order': lambda f: f['documents'].reverse(),
            'document_missing': lambda f: f['documents'].pop(),
            'unknown_field': lambda f: f['documents'][0].update(unverified_field=True),
            'manifest_content': lambda f: f['source_manifest'].update(tampered=True),
            'manifest_locator': lambda f: f['units'][0]['source']['locator'].update(manifest_sha256='0'*64),
            'snapshot_locator': lambda f: f['units'][0]['source']['locator'].update(snapshot_sha256='0'*64),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                frozen = copy.deepcopy(original)
                frozen['documents'][0]['detail_labels'] = {}
                mutate(frozen)
                self.save_frozen(generation, frozen)
                with self.assertRaisesRegex(ValueError, 'medication_source_scope_mismatch'):
                    self.read_medications(version, generation)
        self.save_frozen(generation, original)
        self.assertEqual(self.read_medications(version, generation)['total'], 2)

    def test_directory_reading_search_display_and_runtime_freezes(self):
        _, version, gid = self.create(detail('a'))
        generation = self.drain(gid)
        self.assertTrue(all('detail_labels' not in d for d in json.loads(generation['snapshot_json'])['documents']))
        base = '/api/v1/patient-records/versions/' + version['version_id']
        client = self.client()
        doc = client.get(base + '/documents').json()['data']['items'][0]
        did = doc['detail_ids'][0]
        self.assertEqual(doc['detail_labels'][did]['title'], '甲药 · 1 mg')
        self.assertEqual(doc['detail_labels'][did]['date'], '2026-01-01')
        for suffix in ('/documents/' + doc['document_id'], '/snapshot/details/' + did,
                       '/units/' + doc['unit_ids'][0] + '/content'):
            response = client.get(base + suffix)
            self.assertEqual(response.status_code, 200)
            projected = response.json()['data']['document']
            self.assertEqual(projected['document_id'], doc['document_id'])
            self.assertEqual(projected['detail_ids'], doc['detail_ids'])
            self.assertNotIn('detail_labels', projected)
        response = client.get(base + '/search', params={'q': '甲药'})
        self.assertEqual(response.status_code, 200)
        hit = response.json()['data']['items'][0]
        self.assertEqual(hit['detail_title'], '甲药 · 1 mg')
        self.assertEqual(hit['detail_date'], '2026-01-01')
        from app.services import patient_record_structure_storage as structures
        with self.connection() as conn:
            run = processing.bound_run(conn, version)
            canonical = structures.directory(conn, version, run)
            frozen = index.load_directory(conn, version, run)
        self.assertTrue(all('detail_labels' not in d for d in canonical['items']))
        self.assertEqual(frozen, canonical)

    def test_live_manifest_corruption_still_rejected(self):
        from pathlib import Path
        _, version, gid = self.create(detail('a'))
        generation = self.drain(gid)
        with self.connection() as conn:
            paths = json.loads(processing.bound_run(conn, version)['artifact_paths_json'])
        path = Path(paths['manifest']['path'])
        original = path.read_bytes()
        try:
            path.write_text('{}')
            with self.assertRaisesRegex(ValueError, 'SNAPSHOT_ARTIFACT_CORRUPT'):
                self.read_medications(version, generation)
        finally:
            path.write_bytes(original)


# Reuse the isolated fixture only, without rerunning its parent's unrelated tests.
for name in dir(fpg.HisFactsPGTests):
    if name.startswith('test_') and name not in FrozenDirectoryTests.__dict__:
        setattr(FrozenDirectoryTests, name, None)


class DirectoryProjectionTests(unittest.TestCase):
    def test_his_projection_ignores_only_known_display_fields(self):
        context = dict(source_kind='mda_medcase', version_id='v', version_revision=1,
                       document_id='d', parse_run_id='p', page_manifest='m', file_sha256='s',
                       directory={'items': [dict(source_kind='mda_medcase', document_id='s:0',
                                                unit_ids=['u'], detail_ids=['a'], end_unit_id='u')]})
        expected = index.projection(context)
        labelled = copy.deepcopy(context)
        labelled['directory']['items'][0]['detail_labels'] = {'a': {'title': '短标题'}}
        self.assertEqual(index.projection(labelled), expected)
        for field, value in (('end_unit_id', 'other'), ('detail_ids', []), ('unit_ids', []),
                             ('document_id', 'other:0'), ('unknown_field', True)):
            with self.subTest(field=field):
                changed = copy.deepcopy(labelled)
                changed['directory']['items'][0][field] = value
                self.assertNotEqual(index.projection(changed), expected)
