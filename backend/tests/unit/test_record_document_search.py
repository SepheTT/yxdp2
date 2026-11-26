"""Document-scoped model navigation; synthetic text, no model transport."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID
from fastapi import HTTPException
from app.services import patient_record_slim_tools as slim, patient_record_tools as old
from app.services import patient_record_runtime_source as source, patient_record_snapshots as snapshots
from app.services.patient_record_output_budget import OUTPUT_LIMITS, REPEATED_RESULT_NOTICE, size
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

    def test_skill_hit_pages_extend_only_the_first_page_after_pagination(self):
        from app.services.material_blocks.skill_input import RecordSkillInput
        from app.services.tool_runtime.registry import ToolDispatchResult
        reader = RecordSkillInput.__new__(RecordSkillInput)
        reader.conn, reader.cancelled = None, lambda: False
        reader.context, reader.searched, reader.search_scopes = self.ctx, [], []
        reader.delivery = SimpleNamespace(facts_first=True)
        reader.sent_hashes = {'prior'}
        reader.tool_set = SimpleNamespace(dispatch=lambda name, args: ToolDispatchResult(
            dict(ok=True, **catalog.execute_general_tool(None, 'run', name, args))))
        numbered = [1, 1, 2, 7, *range(901, 1500, 2)]
        scanned = dict(items=[dict(page_no=page, unit_id=f'u{i}', snippet={'match': '甲' * 100})
                              for i, page in enumerate(numbered)], match_count=500,
                       unsearched_pages=[dict(page_no=4)])
        with patch.object(old.processing, 'page_rows', return_value=[]), \
             patch.object(old.access, 'scan_search', return_value=scanned):
            arguments = dict(keywords=['目标'], page_size=2)
            token = OUTPUT_LIMITS.set({'patient_record_search': 4000})
            try:
                before = catalog.execute_general_tool(None, 'run', 'patient_record_search', arguments)
            finally:
                OUTPUT_LIMITS.reset(token)
            first = reader.dispatch('patient_record_search', arguments).payload
            self.assertTrue(first['hit_pages'].startswith('已查范围内命中（500次，304个片段） '))
            self.assertIn('区间内有命中，共303页', first['hit_pages'])
            self.assertLessEqual(size(dict(hit_pages=first['hit_pages'])), 256)
            self.assertLessEqual(size(dict(first, notice=first['notice'] + REPEATED_RESULT_NOTICE)), 4000)
            for key in ('items', 'next_cursor', 'status', 'total', 'search_scope', 'match_count'):
                self.assertEqual(first[key], before[key], key)
            tail = reader.dispatch('patient_record_search', dict(arguments, cursor=before['next_cursor'])).payload
            self.assertNotIn('hit_pages', tail)
            self.assertEqual([i['page_no'] for i in tail['items']], [2, 7])
            scanned.update(items=scanned['items'][:1], match_count=1)
            self.assertNotIn('hit_pages', reader.dispatch('patient_record_search', arguments).payload)
            scanned.update(items=[], match_count=0)
            empty = reader.dispatch('patient_record_search', arguments).payload
            self.assertEqual(empty['total'], 0)
            self.assertNotIn('hit_pages', empty)

    def test_search_navigation_coarsens_109_hits_without_dropping_late_pages(self):
        # Shape of case 57, step 5: a long run of early hits and a sparse tail.
        pages = [*range(2, 207, 2), 248, 251, 259, 418, 419, 431]
        self.assertEqual(len(pages), 109)
        self.assert_search_navigation_covers_pages(pages)

    def test_search_navigation_coarsens_400_discrete_hits(self):
        self.assert_search_navigation_covers_pages(list(range(1, 1201, 3)))

    def assert_search_navigation_covers_pages(self, pages):
        import re

        from app.services.material_blocks.skill_input import _search_hit_pages

        hint = _search_hit_pages(len(pages), [dict(page_no=page) for page in pages], False, 256)
        self.assertIsNotNone(hint)
        self.assertLessEqual(size({'hit_pages': hint}), 256)
        ranges = [(int(start), int(end or start)) for start, end in re.findall(r'p(\d+)(?:–(\d+))?', hint)]
        self.assertTrue(all(any(start <= page <= end for start, end in ranges) for page in pages))
        self.assertIn(f'区间内有命中，共{len(pages)}页', hint)

    def test_search_navigation_uses_only_available_room_and_physical_pages(self):
        from app.services.material_blocks.skill_input import _search_hit_pages
        self.assertIsNone(_search_hit_pages(2, [dict(page_no=None), dict(page_no=None)], False, 256))
        self.assertIsNone(_search_hit_pages(2, [dict(page_no=1), dict(page_no=4)], False, 10))
        self.assertEqual(_search_hit_pages(3, [dict(page_no=4), dict(page_no=4)], False, 256),
                         '本次查询命中（3次，2个片段） p4')

    def test_repeated_partial_search_budgets_new_top_level_notice(self):
        self.assert_model_search_budget(hit_count=41, failed_pages=40, prefix_length=30)

    def test_repeated_decision_search_budgets_observation_id(self):
        self.assert_model_search_budget(hit_count=40, failed_pages=0, prefix_length=22, decision=True)

    def test_first_search_hint_reserves_room_for_repeated_observation_id_growth(self):
        # Fill the repeated envelope to its limit before the observation gains a digit.
        for first_observation, notice_padding in ((9, 171), (99, 170)):
            with self.subTest(first_observation=first_observation):
                self.assert_model_search_budget(hit_count=40, failed_pages=0, prefix_length=22, decision=True,
                                                first_observation=first_observation, notice_padding=notice_padding)

    def assert_model_search_budget(self, *, hit_count, failed_pages, prefix_length, decision=False,
                                   first_observation=1, notice_padding=0):
        from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks
        from app.services import patient_record_run_context as contexts
        from app.services.decision_runtime_service import DecisionSession, NAME
        from app.services.material_blocks.skill_input import CONTRACT
        from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from tests.unit.test_decision_runtime import reply, version_at
        from tests.unit.test_deep_agent_runtime import _FakeToolRuntimeSession
        from tests.unit.test_patient_record_material_blocks import INPUT, declaration, plan

        for number, key in enumerate(('general_run_id', 'qa_run_id', 'encounter_id', 'version_id', 'parse_run_id'), 1):
            self.ctx[key] = str(UUID(int=number))
        self.ctx['generation_id'] = None
        run_id = self.ctx['general_run_id']
        name = 'patient_record_search'
        hits = set(range(101, 101 + 2 * hit_count, 2))
        rows = [dict(page_no=page, status='failed' if page <= failed_pages else 'success')
                for page in range(1, max(hits) + 1)]

        def page_content(conn, version, run, page, **kwargs):
            text = '甲' * prefix_length + '目标' + '乙' * 35 if page in hits else '无'
            return dict(page=dict(status='success', quality_grade='high'), selected_source='text_layer',
                        units=[dict(unit_id=f'page-{page}-unit-1', page_no=page, full_text=text,
                                    source=dict(method='text_layer'))])

        originals, sent = [], {}

        def execute(tool, args):
            payload = dict(ok=True, **catalog.execute_general_tool(None, run_id, tool, args))
            if tool == name:
                if notice_padding:
                    payload['notice'] += '甲' * notice_padding
                originals.append(payload.copy())
            return ToolDispatchResult(payload)

        def build(*, dispatch_ctx, **kwargs):
            names = (name, 'patient_record_list_records')
            schemas = [catalog.deep_agent_schema(catalog.CATALOG[tool]) for tool in names]
            executors = {tool: (lambda args, tool=tool: execute(tool, args)) for tool in names}
            if decision:
                session = DecisionSession(version, run_id=run_id, dispatch=dispatch_ctx)
                session.collection.active = True
                for _ in range(first_observation - 1):
                    session.collection.project(name, dict(ok=True))
                dispatch_ctx.decision_session = session
                schemas.append(session.schema())
                executors[NAME] = lambda args: ToolDispatchResult(session.submit(args))
            return RuntimeToolSet(schemas=schemas, executors=executors, dispatch_context=dispatch_ctx)

        def model(messages, tools, **kwargs):
            for message in messages:
                if message['role'] == 'tool' and json.loads(message['content']).get('tool') == name:
                    sent[message['tool_call_id']] = message['content']
            if len(sent) < 2:
                return reply(name, dict(keywords=['目标']), str(len(sent)))
            report = dict(encounter_ref={key: self.ctx[key] for key in ('encounter_id', 'version_id')},
                          facts=[], issues=[], notes=[], ledger=[], gaps=[])
            return dict(content=json.dumps(report))

        with TemporaryDirectory() as temp:
            version = version_at(temp) if decision else {}
            version.update(input_schema=INPUT, skill_config_json={
                'record_reading_contract': CONTRACT, 'material_plan': plan([declaration('record.diagnoses')])})
            with patch.object(old.processing, 'page_rows', return_value=rows), \
                 patch.object(old.access, 'page_content', side_effect=page_content), \
                 patch.object(contexts, 'start_run_context', return_value=(self.ctx, {}, {})), \
                 patch.object(runtime, '_build_tool_runtime_tool_set', side_effect=build), \
                 patch.object(tasks, '_call_llm_with_tools', side_effect=model), \
                 patch('app.services.sandbox_backend_adapter.create_sandbox_session', return_value=_FakeToolRuntimeSession()), \
                 patch.object(runtime, 'get_settings', return_value=SimpleNamespace(
                     sandbox_image='test', sandbox_timeout_seconds=120, storage_root=temp,
                     sandbox_staged_dir=Path(temp), execution_budget_shadow_enabled=False)):
                runtime.run_tool_runtime_agent(run_id=run_id, system_prompt='测试搜索', user_input='查找目标',
                    bound_files=[], agent_policy=dict(max_steps=5), version_meta=version,
                    run_tool_context=RunToolContext.from_run(run_id=run_id, user_id='owner', encounter_context=self.ctx))
        self.assertEqual(len(originals), 2)
        self.assertEqual(len(sent), 2)
        self.assertEqual('notice' in originals[1], not failed_pages)
        self.assertTrue(originals[1]['has_more'])
        first, second = sent.values()
        for index, content in enumerate((first, second)):
            payload = json.loads(content)
            payload.pop('hit_pages', None)
            self.assertIn('report_instruction', payload)
            payload.pop('report_instruction')
            if decision:
                self.assertEqual(payload.pop('decision_observation_id'), f'decision_read_{first_observation + index}')
            expected = originals[index]
            if index:
                expected['notice'] = (str(expected.get('notice') or '') + REPEATED_RESULT_NOTICE).strip()
            self.assertEqual(payload, expected)
        self.assertLessEqual(len(first), 4000)
        self.assertLessEqual(len(second), 4000)
        if first_observation > 1:
            # The repeat recomputes the hint. Check the first hint against the later envelope too.
            first_payload, repeated_payload = map(json.loads, (first, second))
            first_payload.update(notice=repeated_payload['notice'],
                                 decision_observation_id=repeated_payload['decision_observation_id'])
            self.assertLessEqual(size(first_payload), 4000)

    def test_chat_search_next_page_then_read_source_keeps_original_contract(self):
        from app.services import patient_record_qa_evidence as evidence
        from app.services.patient_record_qa_contract import ToolInput
        pages = [dict(page_no=n, status='success') for n in (1, 2)]
        def page_content(conn, version, run, page, **kwargs):
            return dict(page=dict(status='success', quality_grade='高'), selected_source='text_layer',
                        units=[dict(unit_id=f'unit-{page}', page_no=page, full_text=f'合成目标 {page}',
                                    source=dict(method='text_layer'))])
        with patch.object(old.processing, 'page_rows', return_value=pages), \
             patch.object(old.access, 'page_content', side_effect=page_content):
            version, run = {}, dict(parse_run_id='p')
            search_input = dict(tool='patient_record_search', binding_revision=1, keywords=['合成目标'], page_size=1)
            first = old._patient_record_search(None, self.ctx, version, run, ToolInput(**search_input), 'c1')
            self.assertEqual(first['next_cursor'], 1)
            tail = old._patient_record_search(None, self.ctx, version, run,
                ToolInput(**search_input, cursor=first['next_cursor']), 'c2')
            self.assertIsNone(tail['next_cursor'])
            self.assertNotIn('hit_pages', first)
            self.assertNotIn('hit_pages', tail)
            evidence.mark_returned(None, self.ctx, 'c2', tail)
            src = tail['items'][0]['source']
            self.assertTrue(self.receipts[src['source_ref']]['returned'])
            result = old._patient_record_read_original(None, self.ctx, version, run,
                ToolInput(tool='patient_record_read_original', binding_revision=1, source_ref=src['source_ref']), 'c3')
            self.assertEqual(result['items'][0]['text'], '合成目标 2')
            self.assertEqual(result['items'][0]['source']['page_no'], 2)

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
