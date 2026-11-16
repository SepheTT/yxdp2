"""Display never reads snapshot contents; lifecycle commits before its response."""
from tests.support import test_env  # noqa: F401
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.services import patient_record_snapshots as snapshots
from app.services import patient_record_versions as versions
from app.services import patient_record_processing as parsing
from app.services import patient_record_facts_storage as facts
from app.api.v1 import patient_records as api
from app.schemas.auth import CurrentUser
from tests.support.his_snapshot import SnapshotPGBase
from tests.unit import test_his_snapshot_import_pg as snapshot_fixtures


class HugeRecordVersionViewTests(unittest.TestCase):
    def test_directory_keeps_legacy_order_empty_details_and_category_groups(self):
        details=[dict(id=did,data_source=code,data_content=text,visit_date='2026-01-01') for did,code,text in
                 [('a','LONGTERM_ORDER','a'),('b','COURSE_RECORD','b'),
                  ('c','LONGTERM_ORDER','c'),('empty','LONGTERM_ORDER','')]]
        units=[dict(unit_id=uid,order_index=i,page_no=None,source=dict(locator=dict(detail_id=did)))
               for i,(uid,did) in enumerate([('a1','a'),('a2','a'),('b1','b'),('c1','c')])]
        result=snapshots.build_directory(SimpleNamespace(data=details),{},units,'s')
        self.assertEqual([n['detail_ids'] for n in result['items']], [['a'],['b'],['c','empty']])
        self.assertEqual([n['unit_ids'] for n in result['items']], [['a1','a2'],['b1'],['c1']])
        self.assertEqual(result['coverage']['empty_count'],1)
        # Empty non-category nodes still retain their null bounds.
        details[-1]['data_source']='COURSE_RECORD'
        result=snapshots.build_directory(SimpleNamespace(data=details),{},units,'s')
        self.assertEqual(result['items'][-1]['unit_ids'],[])
        self.assertIsNone(result['items'][-1]['start_unit_id'])
        self.assertEqual(result['items'][-1]['document_id'],'s:3')

    def test_large_directory_scans_units_a_bounded_number_of_times(self):
        class BoundedUnits(list):
            scans = 0
            def __iter__(self):
                self.scans += 1
                if self.scans > 12:
                    raise AssertionError('per-detail full-unit scan')
                return super().__iter__()
        details = [dict(id=str(i), data_source='LONGTERM_ORDER', data_content='x', visit_date=None)
                   for i in range(40000)]
        units = BoundedUnits(dict(unit_id='u'+str(i), order_index=i, page_no=None,
                                 source=dict(locator=dict(detail_id=str(i)))) for i in range(40000))
        result = snapshots.build_directory(SimpleNamespace(data=details), {}, units, 's')
        self.assertEqual(result['coverage']['detail_count'], 40000)
        self.assertEqual(result['coverage']['covered'], 40000)
        self.assertEqual(result['items'][0]['unit_ids'], ['u'+str(i) for i in range(40000)])

    def test_display_uses_persisted_counts_without_snapshot_or_files(self):
        row = dict(source_kind='mda_medcase', parse_run_id='p', version_id='v',
                   document_id='d', file_id='f', file_sha256='h')
        run = dict(parse_run_id='p', parse_strategy=snapshots.STRATEGY, parse_status='success',
                   artifact_paths_json='{"manifest":{"sha256":"m"}}', updated_at='now')
        values = [dict(version_id='v', file_sha256='h', source_metadata_json=dict(
                      source=dict(source_read_completed_at='now'))),
                  dict(operation_id='o', status='succeeded', error_code=None),
                  dict(coverage=dict(detail_count=128754, covered=128754, empty_count=0))]
        with patch.object(parsing, 'bound_run', return_value=run), \
             patch.object(snapshots, 'fetch_one', side_effect=values), \
             patch.object(snapshots, 'load_snapshot', side_effect=AssertionError('full snapshot')) as load, \
             patch.object(snapshots, 'read_original', side_effect=AssertionError('original')), \
             patch.object(snapshots.Path, 'read_text', side_effect=AssertionError('artifact')), \
             patch.object(facts, 'progress', return_value={'status':'not_started'}):
            view = versions.processing_view(None, row)
        load.assert_not_called()
        self.assertEqual(view['recognition']['total_details'], 128754)
        self.assertEqual(view['recognition']['unit_count'], 128754)
        self.assertTrue(view['recognition']['is_readable'])

    def test_lifecycle_commits_then_returns_without_processing(self):
        row = dict(version_id='v', encounter_id='e', uploaded_by='u', document_id='d',
                   file_sha256='h', revision=1, status='active', upload_sequence=1, created_at='now')
        conn = Mock()
        calls = []
        conn.commit.side_effect = lambda: calls.append('commit')
        with patch.object(api, '_manage_version', return_value=row), \
             patch.object(api, '_manage_encounter', return_value={'uploaded_by':'u'}), \
             patch.object(api, 'execute'), \
             patch.object(api, '_refresh_pointers', side_effect=lambda *a: calls.append('pointers')), \
             patch.object(api, '_record_event', side_effect=lambda *a, **k: calls.append('event')), \
             patch.object(versions, 'processing_view', side_effect=AssertionError('processing')):
            response = api._set_version_status(conn, 'v', api.RevisionBody(revision=1),
                                               CurrentUser('u','admin','test','test'), 'void')
        self.assertEqual(calls, ['pointers','event','commit'])
        self.assertEqual(response['data']['status'], 'voided')
        self.assertEqual(response['data']['revision'], 2)

    def test_lifecycle_event_failure_never_commits(self):
        row=dict(version_id='v',encounter_id=None,revision=1,status='active')
        conn=Mock()
        with patch.object(api,'_manage_version',return_value=row), patch.object(api,'execute'), \
             patch.object(api,'_record_event',side_effect=RuntimeError('event failure')):
            with self.assertRaises(RuntimeError):
                api._set_version_status(conn,'v',api.RevisionBody(revision=1),CurrentUser('u','admin','test','test'),'void')
        conn.commit.assert_not_called()


class SnapshotDisplayRouteTests(SnapshotPGBase):
    read=snapshot_fixtures.SnapshotImportTests.read
    freeze=snapshot_fixtures.SnapshotImportTests.freeze

    def test_list_detail_progress_and_lifecycle_never_load_snapshot(self):
        result=self.read(self.seed()).json()['data']
        version=self.freeze(result)
        root='/api/v1/patient-records'
        base=root+'/versions/'+version['version_id']
        candidate=next(c for c in self.client().get(base+'/identity-candidates').json()['data']['candidates']
                       if c['field']=='medical_record_no')
        confirmed=self.client().post(base+'/identity-confirmation',json={'revision':1,'action':'new',
            'values':[dict(field=candidate['field'],value=candidate['value'],candidate_id=candidate['candidate_id'])]})
        self.assertEqual(confirmed.status_code,200,confirmed.text)
        eid=confirmed.json()['data']['encounter_id']
        with patch.object(snapshots,'load_snapshot',side_effect=AssertionError('display loads snapshot')) as load, \
             patch.object(snapshots,'read_original',side_effect=AssertionError('display reads original')):
            for path in (base,base+'/progress',root+'/versions',root+'/encounters',
                         root+'/encounters/'+eid,root+'/encounters/'+eid+'/versions'):
                response=self.client().get(path)
                self.assertEqual(response.status_code,200,response.text)
            for action,revision in (('void',2),('restore',3)):
                response=self.client().post(base+'/'+action,json={'revision':revision})
                self.assertEqual(response.status_code,200,response.text)
            encounter=self.client().get(root+'/encounters/'+eid).json()['data']
        load.assert_not_called()
        self.assertEqual(encounter['default_readable_version_id'],version['version_id'])
        with self.connection() as conn:
            events=conn.execute('SELECT action FROM encounter_lifecycle_events WHERE target_version_id=%s ORDER BY created_at',
                                (version['version_id'],)).fetchall()
        self.assertEqual([e['action'] for e in events],['void','restore'])


if __name__ == '__main__':
    unittest.main()
