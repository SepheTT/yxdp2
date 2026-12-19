"""S3 catalogue input: large records start, stay honest and fetch on demand.

Synthetic records only (no patient data). Real assembly, delivery observers
and report gates; read/model transports are offline fakes.
"""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import patient_record_result_contract as gate
from app.services.check_items_contract import render as render_check_items
from app.services.material_blocks import skill_input
from app.services.material_blocks.run_budget import CAL3_ESTIMATE, LEGACY_ESTIMATE, estimate_tokens
from app.services.material_blocks.skill_input import RecordSkillInput, CONTRACT, skill_report_prompt
from app.services.patient_record_output_budget import size
from app.services.patient_record_qa_evidence import digest
from app.services.runtime_limits import apply_budget, derive_budget
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
from app.services.tool_runtime.bound_document_input import BoundDocumentInput
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from tests.unit import test_record_skill_input as helpers
from tests.unit.test_patient_record_material_blocks import INPUT, plan, declaration
from tests.unit.test_patient_record_result_contract import fixture

MED_PLAN = lambda: plan([declaration('record.medications'), declaration('record.basics'), declaration('record.diagnoses')])
SCOPE = lambda context: dict(general_run_id=context['general_run_id'], encounter_id=context['encounter_id'],
                             version_id=context['version_id'], parse_run_id=context['parse_run_id'])


class RecordCatalogueModeTests(unittest.TestCase):
    add_rows = helpers.RecordSkillInputTests.add_rows
    empty_report = helpers.RecordSkillInputTests.empty_report
    sent_tool = helpers.RecordSkillInputTests.sent_tool

    def setUp(self):
        helpers.RecordSkillInputTests.setUp(self)
        self.medications = []
        self.window = None  # read_original returns only this prefix with a continuation

    def add_medications(self, count, remark_chars, *, whole_unit=False):
        for n in range(count):
            text = f'合成医嘱{n}：每日一次。' + '备' * remark_chars
            ref = f'record-med-{n}'
            self.sources[ref] = dict(self.source, source_ref=ref, page_no=1000 + n, unit_id=f'med{n}',
                excerpt=text, start=0, end=len(text), unit_length=len(text), content_hash=digest(text))
            span = dict(char_start=0, char_end=len(text)) if whole_unit else dict(char_start=2, char_end=12)
            self.medications.append(dict(entry_id=f'e{n}', name=f'合成药{n}', classification='drug',
                source_role='order', sources=[dict(page_no=1000 + n, unit_id=f'med{n}', **span)]))

    def dispatch(self, name, args):
        if name == 'patient_record_medication_list':
            self.calls.append((name, copy.deepcopy(args)))
            cursor, size = args.get('cursor', 0), args.get('page_size', 50)
            page = self.medications[cursor:cursor + size]
            end = cursor + len(page)
            total = len(self.medications)
            return ToolDispatchResult(dict(ok=True, **SCOPE(self.context), items=copy.deepcopy(page), total=total,
                partitions=dict(order=dict(count=total, drug_count=total, undetermined_count=0)),
                undetermined=dict(count=0), status='complete', has_more=end < total,
                next_cursor=end if end < total else None))
        result = helpers.RecordSkillInputTests.dispatch(self, name, args)
        if name == 'patient_record_read_original' and self.window:
            payload = result.payload
            for item in payload['items']:
                item['text'] = item['text'][:self.window]
                item['source'].update(end=self.window, excerpt=item['text'])
            payload.update(has_more=True, continuation='synthetic-continuation')
        return result

    def make(self, material_plan=None, max_input=48000, *, budget=None, findings_enabled=False, user_input='check'):
        names = ('patient_record_medication_list', 'patient_record_list_records', 'patient_record_read_original', 'search_skill_kb')
        tool_set = RuntimeToolSet(schemas=[dict(type='function', function=dict(name=n,
            parameters=dict(type='object', properties={}))) for n in names],
            executors={n: (lambda args, n=n: self.dispatch(n, args)) for n in names})
        version = dict(input_schema=INPUT, material_inputs={}, skill_config_json={
            'record_reading_contract': CONTRACT, 'material_plan': material_plan or MED_PLAN()})
        budget = budget or ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=max_input))
        self.prompt = 'system' + skill_report_prompt(self.context, findings_enabled=findings_enabled)
        return RecordSkillInput(conn=None, run_id='run', context=self.context, version=version,
            tool_set=tool_set, registry=self.registry, loop_budget=budget, prompt=self.prompt, user_input=user_input,
            findings_enabled=findings_enabled)

    def first_request(self, reader):
        return [dict(role='system', content=reader.system_prompt(self.prompt)), dict(role='user', content='check'), reader.message()]

    def mode_step(self, reader):
        return next(s for s in reader.steps if s['step'] == 'record_input_mode')

    def frozen_budget(self, estimate_policy=CAL3_ESTIMATE, *, output=16384):
        budget = ToolLoopBudget(SimpleNamespace(llm_temperature=0.2, llm_top_p=0.8,
            llm_max_tokens=output or 8192, llm_reasoning_split=True))
        frozen = derive_budget(dict(S=111616, O=output, capacity_source='fixture'), route='record', checks=[])
        apply_budget(budget, dict(frozen, estimate_policy=estimate_policy, model_name='fixture'))
        return budget

    def test_fast_gate_uses_recovery_room_only_with_calibration_findings_and_frozen_capacity(self):
        choose = RecordSkillInput._choose_input_mode
        eligible = self.frozen_budget()
        old_threshold = eligible.max_input // 2
        fast_threshold = int(0.85 * eligible.max_input) - 12000
        unfrozen = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=48000))
        unfrozen.estimate_policy = CAL3_ESTIMATE
        cases = (
            ('equal', eligible, True, fast_threshold, 'fast', fast_threshold),
            ('above', self.frozen_budget(), True, fast_threshold + 1, 'summary', fast_threshold),
            ('legacy', self.frozen_budget(LEGACY_ESTIMATE), True, old_threshold + 1, 'summary', old_threshold),
            ('unfrozen', unfrozen, True, 24001, 'summary', 24000),
            ('no_output', self.frozen_budget(output=None), True, old_threshold + 1, 'summary', old_threshold),
            ('findings_off', self.frozen_budget(), False, old_threshold + 1, 'summary', old_threshold),
        )
        for name, budget, findings, estimate, mode, threshold in cases:
            with self.subTest(name=name):
                def choose_at_boundary(reader, *args):
                    with patch.object(budget, 'estimate_tokens', side_effect=[estimate, 60000, 55000]):
                        choose(reader, *args)

                # CAL3 normally gets its model name from frozen limits. Stub
                # payload assembly for the synthetic no-snapshot combination.
                with patch.object(budget, 'payload', return_value={}), \
                        patch.object(RecordSkillInput, '_choose_input_mode', choose_at_boundary):
                    step = self.mode_step(self.make(budget=budget, findings_enabled=findings))
                self.assertEqual(step['input_mode'], mode)
                self.assertEqual(step['fast_threshold_tokens'], threshold)
                self.assertEqual(step['threshold_tokens'], budget.max_input // 2)
                if mode == 'summary':
                    self.assertEqual(step['estimated_tokens']['catalogue'], 60000)

    def test_fast_input_with_unsent_heavy_return_hits_transport_cap_and_can_close(self):
        budget = self.frozen_budget()
        user_input = '材料输入' * 22000
        reader = self.make(budget=budget, findings_enabled=True, user_input=user_input)
        self.assertEqual(reader.input_mode, 'fast')
        tools = reader.tool_set.schemas
        kwargs = dict(max_tokens=budget.max_output)
        messages = [dict(role='system', content=reader.system_prompt(self.prompt)),
                    dict(role='user', content=user_input), reader.message()]
        first = budget.payload(messages, tools, kwargs)
        self.assertGreater(budget.estimate_tokens(first), budget.max_input // 2)
        charged = budget.reserve_attempt(first)
        budget.input_sent(messages)

        # A new result cannot be reclaimed before the model sees it.
        heavy = dict(role='tool', tool_call_id='heavy', content=json.dumps(
            dict(tool='search_skill_kb', ok=True, content='合成结果' * 20000), ensure_ascii=False))
        unsent = copy.deepcopy(heavy)
        messages.extend([dict(role='assistant', tool_calls=[dict(id='heavy', type='function',
            function=dict(name='search_skill_kb', arguments='{}'))]), heavy])
        self.assertEqual(budget.stop_reason(messages, tools, kwargs), 'input_cap')
        self.assertEqual(messages[-1], unsent)
        oversized = budget.payload(messages, tools, kwargs)
        self.assertGreater(budget.estimate_tokens(oversized) + oversized['max_tokens'], 128000)
        with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'input_cap'):
            budget.reserve_attempt(oversized, retry_reserved=charged)
        self.assertEqual((budget.attempts, budget.total_input), (1, charged))

        closing_requests = []
        def close(sent, schemas, **options):
            self.assertEqual(schemas, [])
            payload = budget.payload(sent, schemas, options)
            self.assertLessEqual(budget.estimate_tokens(payload) + payload['max_tokens'], 128000)
            closing_requests.append(sent)
            return dict(tool_calls=[{}]) if len(closing_requests) == 1 else dict(content='{}')

        closing = budget.finalize(messages, call_model=close, kwargs=kwargs, reason='input_cap')
        self.assertEqual(closing['output'], '{}')
        self.assertEqual(len(closing_requests), 2)
        self.assertTrue(closing['audit']['tool_call_retry'])
        self.assertEqual(closing['audit']['retry_history_mode'], 'text_only')

    def test_document_navigation_preserves_gaps_and_physical_his_entry_points(self):
        rows = [dict(type='甲', start_page=2, end_page=4), dict(type='甲', start_page=5, end_page=5),
                dict(type='甲', start_page=9, end_page=9), dict(type=None, start_page=8, end_page=8),
                dict(type='乙', start_page=None, end_page=None, source_kind='mda_medcase',
                     record_document_id='frozen-doc')]
        self.assertEqual(skill_input.project_document_navigation(rows), '甲 p2–5、p9；未识别 p8；乙 frozen-doc')
        rows += [dict(type=f'类型{n}', start_page=n, end_page=n) for n in range(10, 400)]
        short = skill_input.project_document_navigation(rows)
        self.assertLessEqual(size(dict(document_navigation=short)), 1024)
        self.assertRegex(short, r'省略\d+项，完整目录用patient_record_overview翻页$')
        self.assertIsNone(skill_input.project_document_navigation(rows, 10))

    def test_document_navigation_uses_first_message_headroom_after_material_selection(self):
        self.add_medications(30, 20)
        items = [dict(type=f'类别{n}', start_page=n, end_page=n) for n in range(1, 200)]
        with patch.object(skill_input.Preparation, 'record_overview', return_value=dict(total=len(items), items=items)):
            with patch.object(skill_input, 'project_document_navigation', return_value=None):
                probe = self.make()
                messages = [dict(role='system', content=self.prompt), dict(role='user', content='check'), probe.message()]
                cutoff = 2 * (estimate_tokens(probe.loop_budget.payload(messages, probe.tool_set.schemas, {})) + 130)
                old = self.make(max_input=cutoff)
            new = self.make(max_input=cutoff)
        previous, current = [json.loads(reader.message()['content']) for reader in (old, new)]
        self.assertEqual(old.input_mode, new.input_mode)
        navigation = current['record_overview'].pop('document_navigation')
        self.assertIn('省略', navigation)
        self.assertEqual(previous, current)
        self.assertIn('record.medications', {m['block_id'] for m in current['prepared_materials']})

    def test_t1_260_orders_and_200k_remarks_enter_catalogue_mode_before_any_model_call(self):
        self.add_medications(260, 760)
        self.assertGreaterEqual(sum(len(s['excerpt']) for s in self.sources.values()), 200000)
        self.add_rows('diagnosis', 3)
        reader = self.make()
        self.assertEqual(reader.input_mode, 'catalogue')
        self.assertFalse([a for n, a in self.calls if n == 'patient_record_read_original' and str(a.get('unit_id', '')).startswith('med')])
        payload = json.loads(reader.message()['content'])
        blocks = [m['block_id'] for m in payload['prepared_materials']]
        self.assertNotIn('record.medications', blocks)
        self.assertIn('record.diagnoses', blocks)
        self.assertNotIn('record_index_continuations', payload)
        medications = payload['material_summary']['medications']
        self.assertEqual((medications['total'], medications['ledger_entries']), (260, 260))
        self.assertEqual(medications['partitions']['order']['count'], 260)
        self.assertIn('patient_record_medication_list', payload['instruction'])
        self.assertNotIn('不超过三次', payload['instruction'])
        system = reader.system_prompt(self.prompt)
        self.assertNotIn('不超过三次', system)
        messages = self.first_request(reader)
        budget = reader.loop_budget
        self.assertLessEqual(estimate_tokens(budget.payload(messages, reader.tool_set.schemas, {})), budget.max_input // 2)
        self.assertIsNone(budget.stop_reason(messages, reader.tool_set.schemas, {}))
        self.assertEqual(len(reader.delivery.expected), 260)
        step = self.mode_step(reader)
        self.assertEqual((step['input_mode'], step['threshold_tokens'], step['large_ledger']), ('catalogue', budget.max_input // 2, True))
        self.assertIn('catalogue', step['estimated_tokens'])
        reader.input_sent(messages)
        result = reader.finish(json.dumps(self.empty_report()))
        report = result['output_object']
        self.assertEqual(len(report['ledger']), 260)
        self.assertTrue(all(r['verdict'] == 'not_checked' and r['reason'] == '病历原文未交付，需补查' for r in report['ledger']))
        self.assertNotEqual(report['analysis_completion'], 'completed')
        meds = [o for o in report['material_coverage']['objects'] if o['block_id'] == 'record.medications']
        self.assertEqual(len(meds), 260)
        self.assertTrue(all(o['delivery_status'] == 'not_delivered' for o in meds))
        block = next(b for b in report['material_coverage']['blocks'] if b['block_id'] == 'record.medications')
        self.assertTrue(block['withheld'])

    def test_t1_estimate_switch_withholds_only_medications_and_keeps_their_gaps(self):
        self.add_medications(20, 10000, whole_unit=True)
        self.medications[0]['source_locations_pending'] = 3
        self.add_rows('diagnosis', 3)
        reader = self.make()
        step = self.mode_step(reader)
        self.assertFalse(step['large_ledger'])
        self.assertEqual(reader.input_mode, 'catalogue')
        self.assertGreater(step['estimated_tokens']['fast'], step['threshold_tokens'])
        self.assertLessEqual(step['estimated_tokens']['catalogue'], step['threshold_tokens'])
        self.assertEqual(step['withheld_blocks'], ['record.medications'])
        self.assertIn('record.diagnoses', [m['block_id'] for m in reader.materials])
        reader.input_sent(self.first_request(reader))
        report = reader.finish(json.dumps(self.empty_report()))['output_object']
        self.assertTrue(any('用药清单' in g.get('detail', '') and 'source_locations_pending' in g.get('detail', '')
                            for g in report['gaps']))
        self.assertEqual(report['ledger_status'], 'partial')

    def test_t1_summary_fallback_when_catalogue_input_still_exceeds_half(self):
        self.add_medications(30, 10)
        self.add_rows('diagnosis', 209)
        reader = self.make(max_input=20000)
        step = self.mode_step(reader)
        self.assertEqual(reader.input_mode, 'summary')
        self.assertEqual(reader.materials, [])
        self.assertIn('record.diagnoses', step['withheld_blocks'])
        payload = json.loads(reader.message()['content'])
        self.assertEqual(payload['prepared_materials'], [])
        self.assertTrue(payload['record_index']['has_more'])
        self.assertNotIn('record_index_continuations', payload)
        self.assertIn('patient_record_list_records', payload['instruction'])
        self.assertIsNone(reader.loop_budget.stop_reason(self.first_request(reader), reader.tool_set.schemas, {}))

    def test_t2_30_orders_keep_the_fast_path_unchanged(self):
        self.add_medications(30, 40)
        self.add_rows('diagnosis', 3)
        reader = self.make()
        self.assertEqual(reader.input_mode, 'fast')
        with patch.object(skill_input, 'CATALOGUE_INPUT_RATIO', 10 ** 6):
            self.calls = []
            unchanged = self.make()
        self.assertEqual(reader.message()['content'], unchanged.message()['content'])
        self.assertEqual(reader.system_prompt(self.prompt), self.prompt)
        payload = json.loads(reader.message()['content'])
        self.assertNotIn('material_summary', payload)
        meds = next(m for m in payload['prepared_materials'] if m['block_id'] == 'record.medications')
        self.assertEqual(len(meds['items']), 30)
        self.assertTrue(all(i['fact_id'].startswith('m_') and i['record_refs'] for i in meds['items']))
        self.assertEqual(self.mode_step(reader)['withheld_blocks'], [])

    def test_t3_on_demand_medication_original_is_citable_by_the_ledger(self):
        self.add_medications(260, 760)
        reader = self.make()
        self.assertEqual(reader.input_mode, 'catalogue')
        messages = self.first_request(reader)
        reader.input_sent(messages)
        self.window = 200  # a partial window that still covers the order's own row offsets
        _, listing = self.sent_tool(reader, 'patient_record_medication_list', dict(cursor=0, page_size=100))
        _, original = self.sent_tool(reader, 'patient_record_read_original', dict(page_no=1000, unit_id='med0'))
        reader.input_sent([*messages, listing, original])
        report = self.empty_report()
        report['facts'] = [dict(fact_id='f-med0', dimension='medication', record_refs=[dict(source_ref='record-med-0')]),
                           dict(fact_id='f-med1', dimension='medication', record_refs=[dict(source_ref='record-med-1')])]
        report['ledger'] = [dict(entry_id='e0', verdict='no_concern', reason='合成核对', fact_ids=['f-med0'], basis_refs=[]),
                            dict(entry_id='e1', verdict='no_concern', reason='合成核对', fact_ids=['f-med1'], basis_refs=[]),
                            dict(entry_id='e150', verdict='no_concern', reason='合成核对', fact_ids=['f-med0'], basis_refs=[])]
        result = reader.finish(json.dumps(report))
        self.assertEqual(result['status'], 'success')
        saved = result['output_object']
        rows = {r['entry_id']: r for r in saved['ledger']}
        self.assertEqual(rows['e0']['verdict'], 'no_concern')
        self.assertEqual(rows['e0']['record_evidence_status'], 'verified')
        verified = {f['fact_id'] for f in saved['facts'] if f['record_evidence_status'] == 'verified'}
        self.assertEqual(verified, {'f-med0'})
        coverage = {o['entry_id']: o for o in saved['material_coverage']['objects'] if o.get('entry_id')}
        self.assertEqual(coverage['e0']['delivery_status'], 'delivered')
        self.assertEqual(coverage['e1']['delivery_status'], 'not_delivered')
        self.assertEqual(rows['e1']['verdict'], 'not_checked')
        self.assertEqual(rows['e150']['verdict'], 'not_checked')  # its listing page was never fetched
        self.assertEqual(len(saved['ledger']), 260)

    def test_t3_fast_path_objects_use_only_their_first_two_row_ranges(self):
        reader = self.make(plan([declaration('record.diagnoses')]))
        loc = dict(page_no=1, unit_id='unit', start=0, end=5)
        _, message = self.sent_tool(reader, 'patient_record_read_original', {'page_no': 1})
        reader.input_sent([message])
        unread = dict(page_no=99, unit_id='other', start=0, end=5)
        self.assertTrue(reader._object_delivered(dict(record_refs=[], locations=[loc, loc, unread])))
        self.assertFalse(reader._object_delivered(dict(record_refs=[], locations=[loc, unread])))


class BoundDirectoryModeTests(unittest.TestCase):
    def setUp(self):
        self.context, self.source, self.registry, _ = fixture()
        self.context['directory'] = dict(items=[])

    def make(self, count, name_chars):
        rows = [dict(entry_id=f'm{i}', name=f'合成药{i}' + '甲' * name_chars, source_role='order',
                     classification='drug', sources=[]) for i in range(count)]

        def dispatch(name, args):
            payload = dict(ok=True, source_kind='record', **SCOPE(self.context))
            if name == 'patient_record_medication_list':
                cursor = args.get('cursor', 0)
                end = min(cursor + args.get('page_size', 50), count)
                payload.update(items=copy.deepcopy(rows[cursor:end]), next_cursor=end if end < count else None,
                    has_more=end < count, total=count, status='complete',
                    partitions=dict(order=dict(count=count, drug_count=count, undetermined_count=0)))
            else:
                payload.update(items=[dict(title=f'合成文书{args.get("cursor", 0)}')], total=3,
                    complete=True, next_cursor=None, citation_eligible=False)
            return ToolDispatchResult(payload)
        names = ('patient_record_medication_list', 'read_skill_kb_section', 'patient_record_search')
        tool_set = RuntimeToolSet(schemas=[dict(type='function', function=dict(name=n,
            parameters=dict(type='object', properties={}))) for n in names],
            executors={n: (lambda a, n=n: dispatch(n, a)) for n in names})
        version = dict(input_schema=INPUT, skill_config_json={'record_reading_contract': 'bound_document_v1'})
        return BoundDocumentInput(conn=None, run_id='run', context=self.context, version=version,
            registry=self.registry, tool_set=tool_set, loop_budget=ToolLoopBudget(SimpleNamespace()),
            prompt='核对', user_input='合成')

    def test_t4_oversized_navigation_enters_directory_mode_instead_of_raising(self):
        reader = self.make(600, 200)
        self.assertEqual(reader.input_mode, 'catalogue')
        payloads = [json.loads(m['content']) for m in reader.messages()]
        self.assertFalse([p for p in payloads if any(i.get('entry_id') for i in p.get('items', []))])
        summary = next(p['material_summary'] for p in payloads if 'material_summary' in p)
        self.assertEqual((summary['medications']['total'], summary['medications']['ledger_entries']), (600, 600))
        self.assertIn('patient_record_medication_list', next(p['instruction'] for p in payloads if 'material_summary' in p))
        self.assertTrue(any(p.get('items') and 'title' in p['items'][0] for p in payloads))  # directory page 1 kept
        self.assertEqual(len(reader.delivery.expected), 600)
        self.assertTrue(reader.delivery.expected_complete)
        budget = reader.loop_budget
        base = [dict(role='system', content='核对'), dict(role='user', content='合成')]
        self.assertLessEqual(estimate_tokens(budget.payload(base + reader.messages(), reader.tool_set.schemas, {})),
                             budget.max_input // 2)
        step = next(s for s in reader.steps if s['step'] == 'bound_document_prefetch')
        self.assertEqual(step['input_mode'], 'catalogue')
        budget.input_sent(reader.messages())
        self.assertEqual(reader.delivery.navigation_sent, set())
        payload = reader.dispatch('patient_record_medication_list', dict(cursor=0, page_size=100)).payload
        reader.returned('patient_record_medication_list', payload)
        budget.input_sent([dict(role='tool', content=json.dumps(payload, ensure_ascii=False))])
        self.assertEqual(reader.delivery.navigation_sent, {f'm{i}' for i in range(100)})

    def test_t4_small_bound_record_keeps_full_navigation(self):
        reader = self.make(8, 0)
        self.assertEqual(reader.input_mode, 'fast')
        reader.loop_budget.input_sent(reader.messages())
        self.assertEqual(reader.delivery.navigation_sent, set(reader.delivery.expected))

    def test_bound_document_keeps_its_original_search_description_and_output(self):
        reader = self.make(8, 0)
        schema = next(s['function'] for s in reader.tool_set.schemas if s['function']['name'] == 'patient_record_search')
        self.assertIn('has_more=true', schema['description'])
        self.assertNotIn('hit_pages', schema['description'])
        self.assertNotIn('document_navigation', reader.message()['content'])
        args = dict(keywords=['合成'], page_size=1)
        expected = reader.tool_set.dispatch('patient_record_search', args).payload
        self.assertEqual(reader.dispatch('patient_record_search', args).payload, expected)


class OutOfScopeCountOnlyTests(unittest.TestCase):
    def scoped_report(self):
        checks = ['c1', 'c2', 'c3']
        decisions, items = [], []

        def row(oid, name, check, code, origin):
            return dict(object_id=oid, check_id=check, object_name=name, check_label='检查' + check,
                conclusion_code=code, conclusion='范围外' if code == 'out_of_scope' else '合成问题',
                reason='【范围外】合成范围' if code == 'out_of_scope' else '合成理由', recommendation='请药师核对',
                basis=[], origin=origin)
        for n in range(47):
            oid = f'o{n}'
            rows = [row(oid, f'合成对象{n}', c, 'out_of_scope', 'host_scope') for c in checks]
            decisions.append(dict(object_id=oid, decision='out_of_scope', scope_quote='只查合成范围',
                reason='合成范围外', check_ids=checks, items=rows))
            items.extend(rows)
        decisions.append(dict(object_id='in', decision='in_scope'))
        items.append(row('in', '合成范围内对象', 'c1', 'issue', 'model'))
        completion = dict(status='partial', addressed_pairs=len(items), expected_pairs=len(items), resolved_pairs=len(items),
            host_missing_pairs=0, scope_checked_pairs=141, assessed_pairs=1)
        return dict(completion=completion, items=items, coverage_snapshot={},
            object_scope=dict(decisions=decisions, excluded_objects=47))

    def test_t5_47_out_of_scope_objects_render_as_one_count_line(self):
        report = self.scoped_report()
        text = render_check_items(report)
        self.assertEqual(text.count('范围外对象 47 个'), 1)
        lines = [line for line in text.split('\n') if '合成对象' in line]
        self.assertEqual(len(lines), 1)
        self.assertIn('范围外对象 47 个', lines[0])
        self.assertEqual(lines[0].split('：', 1)[1].split('、'), [f'合成对象{n}' for n in range(47)])
        self.assertNotIn('· 范围外', text)
        self.assertNotIn('用户范围条款', text)
        self.assertIn('合成范围内对象 · 检查c1', text)
        self.assertEqual(sum(i['origin'] == 'host_scope' for i in report['items']), 141)  # coverage rows stay

    def test_t5_not_applicable_ledger_rows_render_as_one_count_line(self):
        ledger = [dict(entry_id=f'n{i}', name=f'合成溶媒{i}', verdict='not_applicable', reason='合成溶媒不适用')
                  for i in range(47)] + [dict(entry_id='k', name='合成药', verdict='no_concern', reason='合成核对')]
        report = dict(record_evidence_status='verified', facts=[], issues=[], unreferenced_issue_count=0,
            gaps=[], ledger_status='complete', ledger=ledger)
        text = gate.render_report(report)
        # Display policy: not-applicable and no-concern rows are counted on one line, never listed.
        lines = [line for line in text.split('\n\n') if '不适用' in line]
        self.assertEqual(lines, ['不适用 47 项 · 未见可疑 1 项'])
        self.assertNotIn('合成溶媒', text)
        self.assertNotIn('合成药：', text)
        self.assertEqual(len(report['ledger']), 48)  # the ledger itself keeps every row


if __name__ == '__main__':
    unittest.main()
