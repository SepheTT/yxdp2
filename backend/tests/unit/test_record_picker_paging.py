"""Picker lists use persisted readiness and decode only visible run reports."""
from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch

from app.api.v1 import patient_records as records
from app.schemas.auth import CurrentUser
from app.services import patient_record_facts_storage as facts
from app.services import patient_record_run_access as runs


class RecordPickerPagingTests(unittest.TestCase):
    def setUp(self):
        self.user = CurrentUser(user_id='u', role='member', display_name='user', auth_method='test')

    def listing(self, **changes):
        args = dict(status='active', uploaded_by=None, limit=50, offset=0, q='', location=None,
                    encounter_time_from=None, encounter_time_to=None, ready_only=False,
                    skill_id=None, ran=None, ids_only=False, user=self.user, conn=None)
        args.update(changes)
        return records.list_encounters(**args)['data']

    def test_simple_list_pages_in_sql_and_escapes_server_search(self):
        with patch.object(records, 'fetch_one', return_value={'n': 214}), \
             patch.object(records, 'fetch_all', return_value=[{'encounter_id': 'e'}]) as fetch, \
             patch.object(records, '_encounter_view', return_value={'encounter_id': 'e'}) as view:
            result = self.listing(q='  A%_  ', offset=50)
        self.assertEqual((result['total'], len(result['items'])), (214, 1))
        sql, params = fetch.call_args.args[1:]
        self.assertIn('LIMIT %s OFFSET %s', sql)
        self.assertIn('i.raw_value ILIKE %s', sql)
        self.assertEqual(params, ('u', 'u', '%A\\%\\_%', '%A\\%\\_%', '%A\\%\\_%', 50, 50))
        view.assert_called_once_with(None, {'encounter_id': 'e'}, list_view=True)

    def test_list_readiness_skips_runtime_snapshot_validation_but_detail_keeps_it(self):
        row = dict(encounter_id='e', uploaded_by='u', hospital='h', source=None,
                   display_summary='record', encounter_time=None, created_at='now', revision=1)
        version = dict(version_id='v', status='active', layer2_readable=True)
        with patch.object(records.versioning, 'resolve', return_value='e'), \
             patch.object(records, 'fetch_one', return_value=row), \
             patch.object(records, 'fetch_all', return_value=[]), \
             patch.object(records.versioning, 'versions', return_value=[version]), \
             patch.object(records.versioning, 'members', return_value=['e']), \
             patch.object(records, '_encounter_location_values', return_value=dict(hospital_values=[], source_values=[])), \
             patch.object(records.versioning, 'list_processing_view', return_value={'classification': {'run_ready': True}}) as lightweight, \
             patch.object(facts, 'run_ready', return_value=False) as full, \
             patch('app.services.patient_record_processing.bound_run', return_value={}), \
             patch('app.services.patient_record_snapshots.load_snapshot', side_effect=AssertionError('list read a snapshot')):
            self.assertTrue(records._encounter_view(None, row, list_view=True)['default_run_ready'])
            lightweight.assert_called_once_with(None, version)
            full.assert_not_called()
            self.assertFalse(records._encounter_view(None, row)['default_run_ready'])
            full.assert_called_once()

    def extended(self, **changes):
        views = [dict(encounter_id=str(i), default_run_ready=i != 1, default_readable_version_id='v'+str(i),
                      hospital='hospital', source='source', hospital_values=[], source_values=[]) for i in range(214)]
        def latest(_conn, ids, *, include_reports=True, **_kwargs):
            if not include_reports:
                return {eid: {'run_id': 'r'+eid} for eid in ids if int(eid) % 2 == 0}
            return {eid: {'run_id': 'r'+eid} for eid in ids}
        with patch.object(records, 'fetch_all', return_value=views), \
             patch.object(records, '_encounter_view', side_effect=lambda _c, row, **kw: dict(row)) as view, \
             patch.object(runs, 'latest_encounter_runs', side_effect=latest) as fetch_runs, \
             patch.object(records, '_present_encounter_run') as present:
            result = self.listing(skill_id='skill', ready_only=True, **changes)
        self.assertTrue(all(call.kwargs == {'list_view': True} for call in view.call_args_list))
        return result, fetch_runs, present

    def test_extended_decodes_only_visible_page_and_returns_options_without_extra_scan(self):
        result, latest, present = self.extended(offset=50)
        self.assertEqual((result['total'], result['returned_count'], present.call_count), (213, 50, 50))
        self.assertEqual(result['location_options'], ['hospital', 'source'])
        self.assertEqual(result['organizing_count'], 1)
        self.assertEqual(latest.call_count, 1)
        self.assertEqual(latest.call_args.args[1], [str(i) for i in range(51, 101)])

    def test_ran_filter_uses_existence_before_paging(self):
        result, latest, present = self.extended(ran='no', offset=50)
        self.assertEqual((result['total'], len(result['items']), present.call_count), (106, 50, 50))
        self.assertFalse(latest.call_args_list[0].kwargs['include_reports'])
        self.assertEqual(len(latest.call_args_list[0].args[1]), 214)
        self.assertEqual(len(latest.call_args_list[1].args[1]), 50)

    def test_ids_only_never_fetches_or_decodes_reports(self):
        result, latest, present = self.extended(ids_only=True, ran='yes')
        self.assertEqual((result['total'], result['returned_count']), (107, 107))
        self.assertEqual(set(result['items'][0]), {'encounter_id', 'version_id'})
        latest.assert_called_once()
        self.assertFalse(latest.call_args.kwargs['include_reports'])
        present.assert_not_called()

    def test_run_membership_sql_contains_no_report_projection_or_json_parsing(self):
        with patch('app.core.database.fetch_all', return_value=[]) as fetch:
            runs.latest_encounter_runs(None, ['e'], skill_id='s', user_id='u', include_reports=False)
        sql = fetch.call_args.args[1]
        for forbidden in ('output_object_json', 'options_json', 'skill_version_snapshot_json', '::json'):
            self.assertNotIn(forbidden, sql)
        self.assertIn("gr.run_purpose='production_review'", sql)
        self.assertIn('u.is_active', sql)

    def test_run_detail_projection_happens_after_materialized_latest_selection(self):
        with patch('app.core.database.fetch_all', return_value=[]) as fetch:
            runs.latest_encounter_runs(None, ['e'], skill_id='s', user_id='u')
        sql = fetch.call_args.args[1]
        self.assertIn('latest AS MATERIALIZED', sql)
        self.assertLess(sql.index('DISTINCT ON (family.root)'), sql.index('gr.output_object_json'))
        self.assertIn('FROM latest JOIN general_runs', sql)


if __name__ == '__main__':
    unittest.main()
