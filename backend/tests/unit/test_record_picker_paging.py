"""Picker lists use persisted readiness and decode only visible run reports."""
from tests.support import test_env  # noqa: F401
import json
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
        args = dict(status='active', uploaded_by=None, limit=50, offset=0, q='',
                    encounter_time_from=None, encounter_time_to=None, ready_only=False,
                    skill_id=None, ran=None, ids_only=False, user=self.user, conn=None)
        args.update(changes)
        with patch('app.services.patient_record_visit_summary.for_versions', return_value={}):
            return records.list_encounters(**args)['data']

    def test_simple_list_pages_in_sql_and_escapes_server_search(self):
        with patch.object(records, 'fetch_one', return_value={'n': 214}), \
             patch.object(records, 'fetch_all', return_value=[{'encounter_id': 'e'}]) as fetch, \
             patch.object(records, '_encounter_view', return_value={'encounter_id': 'e', 'display_summary': 'identity', 'hospital': 'private hospital'}) as view:
            result = self.listing(q='  A%_  ', offset=50)
        self.assertEqual((result['total'], len(result['items'])), (214, 1))
        sql, params = fetch.call_args.args[1:]
        self.assertIn('LIMIT %s OFFSET %s', sql)
        self.assertIn('i.raw_value ILIKE %s', sql)
        self.assertNotIn('e.display_summary ILIKE', sql)
        self.assertNotIn('e.hospital ILIKE', sql)
        self.assertIn("identifier_type IN ('medical_record_no','inpatient_no','outpatient_no')", sql)
        self.assertEqual(params, ('u', 'u', '%A\\%\\_%', 50, 50))
        self.assertIsNone(result['items'][0]['display_summary'])
        self.assertIsNone(result['items'][0]['hospital'])
        view.assert_called_once_with(None, {'encounter_id': 'e'}, list_view=True)

    def test_workspace_lookup_scopes_identifier_without_changing_acl_or_paging(self):
        with patch.object(records, 'fetch_one', return_value={'n': 3}), \
             patch.object(records, 'fetch_all', return_value=[]) as fetch:
            self.assertEqual(self.listing(q=' A% ', number_type='medical_record_no', offset=50)['total'], 3)
        sql, params = fetch.call_args.args[1:]
        self.assertIn('i.identifier_type=%s', sql)
        self.assertIn('LIMIT %s OFFSET %s', sql)
        self.assertNotIn('inpatient_no', sql)
        self.assertEqual(params, ('u', 'u', '%A\\%%', 'medical_record_no', 50, 50))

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

    def test_detail_header_location_filters_imported_codes_by_source_only(self):
        imported_ref = {'source': 'mda_medcase', 'locator': {'json_pointer': '/info/instid'}}
        cases = [
            ('4211', '4211', [], ''),
            ('H-22', 'ABC2', [dict(field='hospital', value='ABC2', manual=False, source_ref=None)], 'ABC2'),
            ('H-22', 'ABC2', [dict(field='source', value='C-99', manual=True, source_ref=imported_ref)],
             'ABC2 / C-99'),
            ('H-22', 'H-22', [dict(field='hospital', value='H-22', manual=True, source_ref=None)], 'H-22'),
        ]
        for code, hospital, other, header in cases:
            with self.subTest(header=header):
                values = [dict(field='source', value=code, manual=False, source_ref=imported_ref), *other]
                row = dict(encounter_id='e', uploaded_by='u', hospital=hospital, source=code,
                           display_summary=None, encounter_time=None, created_at='now', revision=1)
                with patch.object(records.versioning, 'resolve', return_value='e'), \
                     patch.object(records, 'fetch_one', return_value=row), \
                     patch.object(records, 'fetch_all', return_value=[]), \
                     patch.object(records.versioning, 'versions', return_value=[]), \
                     patch.object(records.versioning, 'members', return_value=['e']), \
                     patch.object(records.versioning, 'confirmations', return_value=[
                         {'confirmed_values_json': json.dumps(values), 'version_status': 'active'}
                     ]):
                    detail = records._encounter_view(None, row)
                    self.assertEqual(detail['header_location'], header)
                    self.assertEqual(detail['source'], code)
                    merge_locations = records._encounter_location_values(None, 'e', 'u')
                    self.assertIn(code, merge_locations['source_values'])
                    self.assertNotIn('header_location', merge_locations)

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
        self.assertTrue(all(call.kwargs['list_view'] is True and
            (call.kwargs.get('visit_date_versions') is None) == changes.get('ids_only', False)
            for call in view.call_args_list))
        return result, fetch_runs, present

    def test_extended_decodes_only_visible_page_without_exposing_locations(self):
        result, latest, present = self.extended(offset=50)
        self.assertEqual((result['total'], result['returned_count'], present.call_count), (213, 50, 50))
        self.assertNotIn('location_options', result)
        self.assertTrue(all(row['hospital'] is None and row['source'] is None for row in result['items']))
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

    def test_skill_date_filter_matches_display_before_pages_and_ids(self):
        from datetime import date

        rows = [
            dict(encounter_id='q', encounter_time=None, default_visit_date='2026-02-01'),
            dict(encounter_id='in', encounter_time=None, default_visit_date='2026-02-23'),
            dict(encounter_id='out', encounter_time='2026年3月1日', default_visit_date='2026-02-23'),
            dict(encounter_id='confirmed', encounter_time='2026年2月23日', default_visit_date=None),
            dict(encounter_id='missing', encounter_time=None),
        ]
        for row in rows:
            row.update(default_run_ready=True, default_readable_version_id='v-' + row['encounter_id'])
        with patch.object(records, 'fetch_all', return_value=rows), \
             patch.object(records, '_encounter_view', side_effect=lambda _c, row, **kw: dict(row)), \
             patch.object(runs, 'latest_encounter_runs', return_value={}):
            filters = dict(skill_id='skill', encounter_time_from=date(2026,2,23), encounter_time_to=date(2026,2,23))
            page = self.listing(limit=1, offset=1, **filters)
            selection = self.listing(ids_only=True, **filters)
        self.assertEqual(page['total'], 2)
        self.assertEqual([row['encounter_id'] for row in page['items']], ['confirmed'])
        self.assertEqual([row['encounter_id'] for row in selection['items']], ['in', 'confirmed'])

    def test_picker_reads_dates_for_visible_page_only_without_date_filter(self):
        rows = [dict(encounter_id=e, default_run_ready=True, default_readable_version_id='v-' + e)
            for e in ['one', 'two', 'three']]

        def view(_conn, row, *, list_view, visit_date_versions):
            self.assertTrue(list_view)
            visit_date_versions[row['encounter_id']] = row['default_readable_version_id']
            return dict(row)

        with patch.object(records, 'fetch_all', return_value=rows), \
             patch.object(records, '_encounter_view', side_effect=view), \
             patch.object(runs, 'latest_encounter_runs', return_value={}), \
             patch('app.services.patient_record_snapshots.version_visit_date', return_value='2026-02-23') as project:
            result = self.listing(skill_id='skill', limit=1, offset=1)
        project.assert_called_once_with(None, 'v-two')
        self.assertEqual(result['total'], 3)
        self.assertEqual(result['items'][0]['default_visit_date'], '2026-02-23')

    def test_frozen_header_and_unique_structured_admission_are_date_sources(self):
        from types import SimpleNamespace
        from app.services import patient_record_snapshots as snapshots

        summary = dict(data_type='CASE_INFO', data_source='SUMMARY', data_json={'admission_date': '2026-02-24'})
        details = [
            dict(data_type='TEMPORARY_ORDER', data_source='TEMPORARY_ORDER', visit_date='2026-02-15',
                data_json={'admission_date': '2026-02-15'}),
            summary,
        ]
        for main, expected in [('2026-02-23', '2026-02-23'), (None, '2026-02-24')]:
            self.assertEqual(snapshots.snapshot_visit_date(SimpleNamespace(info=dict(visit_date=main), data=details)), expected)
        self.assertIsNone(snapshots.snapshot_visit_date(SimpleNamespace(info={}, data=details[:1])))
        conflict = {**summary, 'data_json': {'admission_date': '2026-02-25'}}
        self.assertIsNone(snapshots.snapshot_visit_date(SimpleNamespace(info={}, data=[*details, conflict])))

    def test_date_projection_keeps_exact_version_and_skips_missing_bindings(self):
        from app.services import patient_record_snapshots as snapshots

        version = dict(version_id='fixed', source_kind='mda_medcase', source_metadata_json={}, file_sha256='hash', parse_run_id='parse')
        run = dict(parse_run_id='parse', artifact_paths_json='{"manifest":{"sha256":"manifest"}}')
        with patch('app.services.patient_record_processing.bound_run', return_value=run), \
             patch.object(snapshots, 'presentation_structure', return_value={'structure_id': 'named'}), \
             patch.object(snapshots, 'fetch_all', return_value=[{'admission_date': '2026-02-23'}]) as fetch:
            self.assertEqual(snapshots.version_visit_date(None, version), '2026-02-23')
            self.assertEqual(fetch.call_args.args[-1], ('named', 'parse', 'fixed', 'hash', 'manifest'))
        with patch('app.services.patient_record_processing.bound_run', side_effect=ValueError('mismatch')), \
             patch.object(snapshots, 'fetch_all', side_effect=AssertionError('must not look up units')):
            self.assertIsNone(snapshots.version_visit_date(None, version))
            self.assertIsNone(snapshots.version_visit_date(None, {**version, 'source_kind': 'pdf'}))
            self.assertEqual(snapshots.version_visit_date(None, {**version, 'source_metadata_json': {'visit_date':'2026-02-24'}}), '2026-02-24')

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
