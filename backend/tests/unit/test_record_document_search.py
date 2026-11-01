"""Document-scoped model navigation; synthetic text, no model transport."""
from unittest.mock import patch
from fastapi import HTTPException
from app.services import patient_record_slim_tools as slim, patient_record_tools as old
from app.services import patient_record_runtime_source as source, patient_record_snapshots as snapshots
from app.services.patient_record_output_budget import OUTPUT_LIMITS, size
from app.services.tool_runtime import patient_record_tool_catalog as catalog
from tests.unit.test_patient_record_tool_catalog import CatalogFixture


class DocumentSearchTests(CatalogFixture):
    def setUp(self):
        super().setUp()
        raw = dict(info=dict(id='synthetic', instid='synthetic'), data=[
            dict(id='a', mcid='synthetic', data_type='TEXT', data_source='COURSE_RECORD', data_content='甲'*3990+'目标字'+'甲'*5+'目标字'),
            dict(id='b', mcid='synthetic', data_type='TEXT', data_source='SUMMARY', data_content='目标字')])
        payload = snapshots.normalize_payload(raw, '2026-01-01', '2026-01-01')
        self.version = dict(version_id='v', parse_run_id='p', file_sha256='a'*64,
                            source_kind='mda_medcase')
        self.units = snapshots.build_units(payload, self.version)
        self.directory = snapshots.build_directory(payload, self.version, self.units, 'sid')
        self.directory['document_structure'] = dict(status='complete')
        self.ctx.update(source_kind='mda_medcase', directory=self.directory)
        snap = dict(units=self.units, manifest=snapshots.build_manifest(payload, self.version, self.units))
        self.stack.enter_context(patch.object(source, 'snapshot_material', return_value=(snap, self.directory)))
        self.stack.enter_context(patch.object(snapshots, 'load_snapshot', return_value=snap))
        self.stack.enter_context(patch.object(snapshots, 'snapshot_directory', return_value=self.directory))
        self.stack.enter_context(patch.object(old, 'metadata', return_value={}))
        self.stack.enter_context(patch('app.services.patient_record_run_context.new_qa_context',
            return_value=(self.ctx, self.version, dict(parse_run_id='p', parse_status='success'))))

    def call(self, name='patient_record_search', **args):
        return catalog.execute_general_tool(None, 'run', name, args)

    def test_snapshot_positions_deduplicate_and_keep_boundary_intersections(self):
        result = self.call(keywords=['目标', '目标字', '标字'])
        self.assertEqual(result['match_count'], 3)
        self.assertEqual(len(result['items']), 2)
        first = result['items'][0]
        self.assertEqual(first['hit_count'], 2)
        self.assertEqual(first['ranges'], [dict(start=3990, end=3993), dict(start=3998, end=4001)])
        self.assertEqual([(x['unit_id'], x['start'], x['end']) for x in first['locators']],
            [(self.units[0]['unit_id'],3990,3993), (self.units[0]['unit_id'],3998,4000),
             (self.units[1]['unit_id'],0,1)])
        self.assertNotIn('locator', first)
        self.assertEqual(result['source_identity']['snapshot_sha256'], 'a'*64)
        self.assertNotIn('version_id', result['source_identity'])
        self.assertNotIn('parse_run_id', result['source_identity'])
        self.assertTrue(all('version_id' not in x for x in first['locators']))
        self.assertFalse(result['citation_eligible'])
        self.assertFalse(self.receipts)

    def test_filter_intersection_unknown_ids_and_paging_pin(self):
        first, second = self.directory['items']
        args = dict(keywords=['目标字'], page_size=1,
                    record_document_ids=[first['document_id'],second['document_id']])
        page = self.call(**args)
        self.assertEqual(page['total'], 2)
        tail = self.call(**args, cursor=page['next_cursor'])
        self.assertEqual((tail['total'], tail['match_count']), (2,3))
        self.assertNotEqual(page['items'][0]['unit_id'], tail['items'][0]['unit_id'])
        for change in (dict(document_types=['未识别']), dict(page_size=2), dict(keywords=['其他'])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.call(**{**args, **change}, cursor=page['next_cursor'])
        empty = self.call(keywords=['目标字'], document_types=['未识别'],
                          record_document_ids=[first['document_id']])
        self.assertEqual(empty['items'], [])
        self.assertEqual(empty['search_scope']['kind'], 'documents')
        self.assertIn('限定范围', empty['notice'])
        with self.assertRaises(HTTPException) as error:
            self.call(keywords=['目标字'], record_document_ids=['unknown'])
        self.assertEqual(error.exception.detail, 'PATIENT_RECORD_DOCUMENT_INVALID')

    def test_overview_summary_and_type_filter_stay_consistent_across_pages(self):
        self.directory['items'][1]['document_type'] = self.directory['items'][0]['document_type']
        args = dict(document_type=self.directory['items'][0]['document_type'], page_size=1)
        first = self.call('patient_record_overview', **args)
        second = self.call('patient_record_overview', **args, cursor=first['next_cursor'])
        self.assertEqual(first['document_type_counts'], {args['document_type']:2})
        self.assertEqual(first['document_type_counts'], second['document_type_counts'])
        self.assertEqual(first['total'], second['total'])
        with self.assertRaises(ValueError):
            self.call('patient_record_overview', document_type='unknown', page_size=1,
                      cursor=first['next_cursor'])

    def test_snapshot_search_reports_partial_when_structure_is_incomplete(self):
        self.directory['document_structure'] = dict(status='partial')
        result = self.call(keywords=['目标字'])
        self.assertEqual(result['status'], 'partial')
        self.assertIn('检索尚未完成', result['notice'])

    def test_pdf_filters_units_before_scanning(self):
        self.ctx.pop('source_kind'); self.version.pop('source_kind')
        self.ctx['directory']['items'] = [dict(document_id='a',document_type='甲',unit_ids=['u'],start_page=1,end_page=1),
                                         dict(document_id='b',document_type='乙',unit_ids=['v'],start_page=1,end_page=1)]
        page = dict(page=dict(quality_grade='native'), selected_source='text_layer', units=[
            dict(unit_id=uid, page_no=1, full_text='目标', source=dict(method='text_layer')) for uid in ('u','v')])
        with patch.object(old.processing, 'page_rows', return_value=[dict(page_no=1,status='success')]), \
             patch.object(old.access, 'page_content', return_value=page):
            result = self.call(keywords=['目标'], document_types=['甲'], record_document_ids=['a','b'])
        self.assertEqual([x['unit_id'] for x in result['items']], ['u'])
        self.assertEqual(result['match_count'], 1)
        self.assertFalse(self.receipts)

    def test_pdf_scope_completeness_excludes_failed_pages_outside_selected_document(self):
        self.ctx.pop('source_kind'); self.version.pop('source_kind')
        self.ctx['directory']['items'] = [dict(document_id='a',document_type='甲',unit_ids=['u'],start_page=1,end_page=1),
                                         dict(document_id='b',document_type='乙',unit_ids=['v'],start_page=2,end_page=2)]
        page = dict(page=dict(quality_grade='native'),selected_source='text_layer',units=[
            dict(unit_id='u',page_no=1,full_text='目标',source=dict(method='text_layer'))])
        with patch.object(old.processing,'page_rows',return_value=[dict(page_no=1,status='success'),dict(page_no=2,status='failed')]), \
             patch.object(old.access,'page_content',return_value=page) as read:
            result = self.call(keywords=['目标'],record_document_ids=['a'])
        self.assertEqual(result['status'],'complete')
        self.assertEqual(result['unsearched_pages'],[])
        read.assert_called_once()

    def test_material_overview_enumeration_accepts_filter_bound_cursor(self):
        from app.services.material_blocks.assembly import Preparation
        preparation = object.__new__(Preparation)
        preparation.call = lambda name,args:self.call(name,**args)
        preparation.projection_gaps = {}
        rows = list(preparation.rows('patient_record_overview',dict(page_size=1)))
        self.assertEqual(len(rows),2)

    def test_snapshot_many_hits_fit_model_budget_losslessly(self):
        token = OUTPUT_LIMITS.set({'patient_record_search':4000})
        self.addCleanup(OUTPUT_LIMITS.reset, token)
        result = self.call(keywords=['目标字'])
        self.assertEqual(len(result['items']), 2)
        self.assertLessEqual(size(result), 4000)


class SearchRunTests(CatalogFixture):
    def reader(self):
        from tests.unit.test_record_skill_input import RecordSkillInputTests
        fixture = RecordSkillInputTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture.make(findings_enabled=True)

    def test_scoped_search_cannot_settle_whole_record_not_found(self):
        from app.services.tool_runtime.registry import ToolDispatchResult
        reader = self.reader()
        payload = dict(ok=True, status='complete', items=[], has_more=False,
                       **{k:reader.context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')})
        with patch.object(reader.tool_set, 'dispatch', return_value=ToolDispatchResult(payload)):
            reader.dispatch('patient_record_search', dict(keywords=['合成条件'], document_types=['甲']))
            rejected = reader.record_finding(dict(label='合成条件',status='not_found'))
            self.assertFalse(rejected['ok'])
            reader.dispatch('patient_record_search', dict(keywords=['合成条件']))
        self.assertTrue(reader.record_finding(dict(label='合成条件',status='not_found'))['ok'])
        self.assertEqual(reader.search_scopes[0]['document_types'], ['甲'])

    def test_record_and_kb_budget_names_and_search_observation(self):
        reader = self.reader()
        budget = next(s for s in reader.steps if s['step']=='record_loop_budget')
        self.assertEqual(budget['record_search_response_chars'], 4000)
        self.assertIn('kb_search_content_chars', budget)
        self.assertNotIn('search_output_chars', budget)
        payload = dict(items=[dict(unit_id='u')], total=7, has_more=True)
        reader.returned('patient_record_search', payload, dict(keywords=['合成']))
        step = reader.steps[-1]
        self.assertEqual(step['logical_result_count'], 1)
        self.assertEqual(step['serialized_chars'], size(payload))
        payload['items'] = [dict(kind='json_fragment',item_index=0),
                            dict(kind='json_fragment',item_index=0),dict(kind='metadata_fragment')]
        reader.returned('patient_record_search',payload)
        self.assertEqual(reader.steps[-1]['logical_result_count'],1)


class OptionalReadTests(CatalogFixture):
    def test_both_unavailable_tools_return_nonfatal_uncitable_navigation(self):
        from app.services import patient_record_medication_tool as medication
        self.ctx['generation_id'] = None
        with patch.object(medication,'load_list',side_effect=AssertionError('no generation')):
            for name,args in (('patient_record_list_records',dict(category='diagnosis')),
                              ('patient_record_medication_list',{})):
                result = catalog.execute_general_tool(None,'run',name,args)
                self.assertEqual(result['status'],'classification_unavailable')
                self.assertFalse(result['citation_eligible'])
                self.assertEqual(result['items'],[])
                self.assertIsNone(result['total'])
                self.assertIn('未就绪，请读原文',result['notice'])
        self.assertFalse(self.receipts)
        self.check.assert_called()

    def test_existing_generation_authority_and_corruption_errors_stay_fatal(self):
        from app.services import patient_record_medication_tool as medication
        for error in ('medication_generation_scope_mismatch','medication_source_scope_mismatch',
                      'SNAPSHOT_ARTIFACT_CORRUPT'):
            with self.subTest(error=error), patch.object(medication,'material_list',side_effect=ValueError(error)):
                with self.assertRaisesRegex(ValueError,error):
                    catalog.execute_general_tool(None,'run','patient_record_medication_list',{})
        with patch.object(old.facts,'list_facts',side_effect=ValueError('PATIENT_RECORD_GENERATION_CHANGED')):
            with self.assertRaisesRegex(ValueError,'PATIENT_RECORD_GENERATION_CHANGED'):
                catalog.execute_general_tool(None,'run','patient_record_list_records',dict(category='diagnosis'))

    def test_unavailable_or_empty_envelope_cannot_close_enumeration(self):
        from tests.unit.test_record_skill_input import RecordSkillInputTests
        for name,args,block in (('patient_record_list_records',dict(category='diagnosis'),'record.diagnoses'),
                               ('patient_record_medication_list',{},'record.medications')):
            for payload in ({},dict(ok=True,items=[],has_more=False),
                            dict(ok=True,status='classification_unavailable',items=[],has_more=False),
                            dict(ok=True,status='unavailable',items=[],has_more=False)):
                with self.subTest(name=name,payload=payload):
                    fixture = RecordSkillInputTests(); fixture.setUp(); self.addCleanup(fixture.doCleanups)
                    reader = fixture.make()
                    reader.preparation.enumeration_complete.clear()
                    reader.delivery.expected_complete = False
                    reader.returned(name,payload,args)
                    self.assertFalse(reader.preparation.enumeration_complete.get(block))
                    self.assertFalse(reader.delivery.expected_complete)
