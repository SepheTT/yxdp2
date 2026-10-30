"""Synthetic calculation gaps and real record-loop partial closeout; no model/DB."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import deep_agent_tool_runtime_service as runtime
from app.services import general_task_service as tasks
from app.services.material_blocks.skill_input import RecordSkillInput, CONTRACT
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.table_rows_tool import builder
from app.services.check_items_contract import COLUMNS
from tests.unit import test_record_skill_input as record_fixture
from tests.unit.test_patient_record_material_blocks import plan
from tests.unit.test_check_items_contract import version as items_version
from tests.unit.test_items_gate_submit_finalize import call


class CalculationGapTests(unittest.TestCase):
    def calculate(self, operation, values, units, output, *, delivered=True, text=None, reason=None):
        text = text or '；'.join(str(v) + ' ' + u for v, u in zip(values, units))
        reader = SimpleNamespace(conn=None, run_id='synthetic',
            delivery=SimpleNamespace(allows=lambda *a, **kw: delivered))
        args = dict(operation=operation, output_unit=output, inputs=[dict(
            source_ref='synthetic', subrange=dict(start=0, end=len(text)), value=v, unit=u)
            for v, u in zip(values, units)])
        ref = None if reason else dict(source_ref='synthetic', excerpt=text, start=0, end=len(text))
        with patch('app.services.patient_record_result_contract._record_ref', return_value=(ref, reason)):
            return RecordSkillInput.calculate(reader, args)

    def assert_gap(self, result, code, instruction):
        self.assertTrue(result['ok'])
        self.assertEqual(result['status'], 'missing')
        self.assertEqual(result['missing'], [code])
        self.assertIn(instruction, result['instruction'])
        self.assertIn('需人工', result['instruction'])
        self.assertIn('不要重复同一调用', result['instruction'])
        self.assertNotIn('result', result)

    def test_input_not_delivered(self):
        self.assert_gap(self.calculate('convert_mass', [1], ['g'], 'mg', delivered=False),
                        'input_not_delivered', '先读取对应原文')

    def test_value_or_unit_not_in_original(self):
        for text in ('只有1，没有单位', '只有g，没有数值'):
            with self.subTest(text=text):
                self.assert_gap(self.calculate('convert_mass', [1], ['g'], 'mg', text=text),
                                'input_value_or_unit_not_in_original', '修正数值、单位或范围')

    def test_unit_mismatch(self):
        self.assert_gap(self.calculate('convert_mass', [1], ['g'], 'kg'), 'unit_mismatch', '单位')

    def test_date_precision_requires_days(self):
        self.assert_gap(self.calculate('hours_between', ['2026-10-01', '2026-10-02'],
            ['datetime', 'datetime'], 'h'), 'date_precision_requires_days', '改用 days_between')

    def test_input_count(self):
        self.assert_gap(self.calculate('multiply', [1], ['g'], 'g*g'), 'input_count', '两个输入')

    def test_non_finite(self):
        self.assert_gap(self.calculate('multiply', ['1e308', '1e308'], ['g', 'g'], 'g*g'),
                        'non_finite', '有限数值')

    def test_other_existing_gap_codes_keep_their_semantics(self):
        self.assert_gap(self.calculate('convert_mass', [1], ['g'], 'mg', reason='invalid_subrange'),
                        'invalid_subrange', '核对原文')
        self.assert_gap(self.calculate('divide', [1, 0], ['g', 'g'], 'g/g'),
                        'float division by zero', '核对原文')

    def test_a_written_frequency_states_its_daily_count(self):
        for text, count in (('合成医嘱 20mg bid 口服', 2), ('20mg B.I.D.', 2), ('20mg q.d.', 1), ('20mg Q8H', 3),
                            ('20mg q12h', 2), ('20mg q6h', 4), ('20mg q24h', 1), ('20mg qn', 1), ('20mg TID。', 3),
                            ('20mg每日两次口服', 2), ('20mg 每日2次', 2), ('20mg一日3次', 3), ('20mg 2次/天', 2)):
            with self.subTest(text=text):
                result = self.calculate('multiply', ['20', count], ['mg', '次/日'], 'mg*次/日', text=text)
                self.assertEqual((result['status'], result['result']), ('computed', 20 * count))
        # The count must be the one the frequency states, and only a daily count is granted.
        for text, values, units in (('20mg bid', ['20', 3], ['mg', '次/日']), ('20mg qod', ['20', '0.5'], ['mg', '次/日']),
                                    ('20mg bid', ['20', 2], ['mg', '次']), ('20mg morbid', ['20', 2], ['mg', '次/日']),
                                    ('20mg 12次/日', ['20', 2], ['mg', '次/日'])):
            with self.subTest(text=text, values=values, units=units):
                self.assert_gap(self.calculate('multiply', values, units, '*'.join(units), text=text),
                                'input_value_or_unit_not_in_original', '修正数值、单位或范围')

    def test_successful_arithmetic_is_unchanged(self):
        result = self.calculate('convert_mass', [1], ['g'], 'mg')
        self.assertEqual(result['status'], 'computed')
        self.assertEqual(result['result'], 1000)
        self.assertEqual(result['missing'], [])
        self.assertNotIn('instruction', result)


class DateOnlyRecordCalculationTests(unittest.TestCase):
    """Synthetic date-only record: the acceptance runs' structural failure mode."""
    setUp = record_fixture.RecordSkillInputTests.setUp
    dispatch = record_fixture.RecordSkillInputTests.dispatch
    make = record_fixture.RecordSkillInputTests.make
    sent_tool = record_fixture.RecordSkillInputTests.sent_tool

    def deliver(self):
        text = '合成医嘱：开始2026-10-01，停止2026-10-05。'
        self.source.update(excerpt=text, end=len(text), unit_length=len(text), content_hash=record_fixture.digest(text))
        reader = self.make()
        _, message = self.sent_tool(reader, 'patient_record_read_original', {'page_no': 1})
        reader.input_sent([message])
        operand = dict(source_ref='record', subrange=dict(start=0, end=len(text)), unit='datetime')
        return reader, [dict(operand, value='2026-10-01'), dict(operand, value='2026-10-05')]

    def call(self, reader, args):
        # The model-facing path: schema validation, executor and trace redaction.
        payload = reader.tool_set.executors['calculate_record_values'](args).payload
        return payload, reader.tool_set.result_trace_preview('calculate_record_values', payload), \
            reader.tool_set.observability_args('calculate_record_values', args)

    def test_date_only_interval_is_computable_as_a_date_difference(self):
        reader, inputs = self.deliver()
        payload, _, _ = self.call(reader, dict(operation='days_between', output_unit='天', inputs=inputs))
        self.assertEqual(payload['status'], 'computed', payload)
        self.assertEqual(payload['result'], 4)
        self.assertEqual(payload['display'], '4 天')
        self.assertIn('不含首日', payload['text'])
        self.assertTrue(payload['record_refs'])
        message = dict(role='tool', content=json.dumps(payload, ensure_ascii=False))
        reader.returned('calculate_record_values', payload)
        reader.input_sent([message])
        self.assertIn(payload['fact_id'], reader.delivery.computations)

    def computed_report(self, fact):
        reader, inputs = self.deliver()
        payload, _, _ = self.call(reader, dict(operation='days_between', output_unit='天', inputs=inputs))
        reader.returned('calculate_record_values', payload)
        reader.input_sent([dict(role='tool', content=json.dumps(payload, ensure_ascii=False))])
        draft = record_fixture.RecordSkillInputTests.empty_report(self)
        draft['facts'] = [fact(payload)]
        draft['issues'] = [dict(problem='需核对', trigger='需核对', reasoning='需核对',
            recommendation='人工复核', fact_ids=[payload['fact_id']], basis_refs=[])]
        return payload, reader.finish(draft)

    def test_empty_record_refs_bind_to_the_actual_inputs(self):
        # The acceptance failure shape: an empty list names no source, so the
        # platform fills in the calculation's own delivered inputs.
        _, result = self.computed_report(lambda p: dict(fact_id=p['fact_id'], dimension='other', record_refs=[]))
        self.assertEqual(result['status'], 'success', result['audit'])
        self.assertEqual(result['output_object']['issues'][0]['record_evidence_status'], 'verified')
        self.assertNotIn('calculation_source_binding_mismatch',
                         [r['reason'] for r in result['audit']['rejections']])

    def test_wrong_record_refs_use_host_binding_with_warning(self):
        def shifted(p):
            r = p['record_refs'][0]
            return dict(fact_id=p['fact_id'], dimension='other', record_refs=[
                dict(source_ref=r['source_ref'], subrange=dict(start=r['start'], end=r['end'] - 1))])
        payload, result = self.computed_report(shifted)
        self.assertEqual(result['audit']['rejections'], [])
        self.assertIn('calculation_refs_from_host', result['audit']['warnings'])
        fact = result['output_object']['facts'][0]
        self.assertEqual(fact['record_evidence_status'], 'verified')
        self.assertEqual([(r['source_ref'], r['start'], r['end']) for r in fact['record_refs']],
                         [(r['source_ref'], r['start'], r['end']) for r in payload['record_refs']])
        self.assertEqual(len(result['output_object']['issues']), 1)

    def test_fact_id_alone_keeps_the_calculation(self):
        payload, result = self.computed_report(lambda p: dict(fact_id=p['fact_id']))
        self.assertEqual(result['audit']['rejections'], [])
        self.assertEqual(result['output_object']['facts'][0]['assertion'], payload['text'])
        self.assertEqual(result['output_object']['issues'][0]['record_evidence_status'], 'verified')

    def test_hours_on_dates_points_to_the_date_operation_and_reason_is_persisted(self):
        reader, inputs = self.deliver()
        payload, preview, args = self.call(reader, dict(operation='hours_between', output_unit='h', inputs=inputs))
        self.assertEqual(payload['missing'], ['date_precision_requires_days'])
        self.assertIn('days_between', payload['instruction'])
        self.assertEqual(preview['missing'], ['date_precision_requires_days'])
        self.assertEqual(args['operation'], 'hours_between')
        self.assertEqual(args['input_units'], ['datetime', 'datetime'])
        self.assertNotIn('2026-10-01', json.dumps([preview, args], ensure_ascii=False))

    def test_schema_declares_the_date_unit_and_operation(self):
        reader, _ = self.deliver()
        schema = next(s['function'] for s in reader.tool_set.schemas if s['function']['name'] == 'calculate_record_values')
        self.assertIn('days_between', schema['parameters']['properties']['operation']['enum'])
        unit = schema['parameters']['properties']['inputs']['items']['properties']['unit']
        self.assertIn('datetime', unit['description'])


class RecordRepeatTests(unittest.TestCase):
    setUp = record_fixture.RecordSkillInputTests.setUp
    dispatch = record_fixture.RecordSkillInputTests.dispatch
    empty_report = record_fixture.RecordSkillInputTests.empty_report

    def exercise(self, *, ledger=True, batched=False, failure=False, finalizer_fails=False, success=False, kb_absent=False,
                 call_sequence=None, duplicates=1, tool_rounds=None, complete_report=False, finalizer_tool_calls=False):
        self.medications = [dict(entry_id='o0', name='合成对象', source_role='order',
                                 classification='drug', sources=(
                                     [dict(page_no=1, unit_id='unit')] if complete_report else []))]
        version = items_version(3) if ledger else dict(skill_version_id='sv',
            # This synthetic loop supplies medication readers, not the full
            # record navigation required by today's default material plan.
            skill_config=dict(record_reading_contract=CONTRACT, material_plan=plan()))
        if complete_report:
            version['skill_config']['material_plan'] = plan()
        version['input_schema'] = record_fixture.INPUT
        requests, dispatched = [], []
        state = dict(submitted=False, repeats=0, closing=0)
        args = dict(operation='convert_mass', inputs=[dict(source_ref='record',
            subrange=dict(start=0, end=self.source['end']), value=1, unit='g')], output_unit='mg')

        def row(check, code='manual_required'):
            return dict(cells=dict(object_id='o0', check_id=check, conclusion_code=code,
                conclusion='需人工核对' if code == 'manual_required' else '未见可疑',
                reason='【需人工核对】原文数据不足' if code == 'manual_required' else '【未见可疑】合成判断',
                recommendation='补查原文'), basis=[])

        def model(messages, tools, **kwargs):
            requests.append((deepcopy(messages), deepcopy(tools)))
            names = {t['function']['name'] for t in tools}
            if names <= {'append_table_rows'}:
                state['closing'] += 1
                if finalizer_fails:
                    raise ValueError('synthetic closing failure')
                if finalizer_tool_calls:
                    return dict(tool_calls=[call('patient_record_read_original', dict(page_no=1), 'unexpected-closing')])
                if ledger and state['closing'] == 1:
                    return dict(tool_calls=[call('append_table_rows', dict(start_row=1, columns=COLUMNS,
                        rows=[row('c1', 'no_concern')]), 'closing')])
                return dict(content='{"complete":true}' if ledger else final_content())
            if ledger and not state['submitted']:
                state['submitted'] = True
                return dict(tool_calls=[call('append_table_rows', dict(start_row=0, columns=COLUMNS,
                    rows=[row('c0')]), 'first')])
            state['repeats'] += 1
            if tool_rounds is not None:
                if state['repeats'] > len(tool_rounds):
                    return dict(content=final_content())
                return dict(tool_calls=[call(name, values, f'script{state["repeats"]}-{n}')
                    for n, (name, values) in enumerate(tool_rounds[state['repeats'] - 1])])
            if call_sequence is not None and state['repeats'] > len(call_sequence):
                return dict(content=json.dumps(self.empty_report()))
            current_args = deepcopy(args)
            if call_sequence is not None:
                current_args['inputs'][0]['value'] = call_sequence[state['repeats'] - 1]
            calls = [call('calculate_record_values', current_args, f'calc{state["repeats"]}')]
            # Same semantic arguments despite JSON whitespace/key order changes.
            if state['repeats'] % 2 == 0:
                calls[0]['function']['arguments'] = json.dumps(dict(reversed(list(current_args.items()))), indent=2)
            calls.extend(call('calculate_record_values', current_args, f'dup{state["repeats"]}-{n}')
                         for n in range(1, duplicates))
            if batched:
                calls.append(call('search_skill_kb', dict(query=str(state['repeats'])), f'other{state["repeats"]}'))
            return dict(tool_calls=calls)

        def final_content():
            report = self.empty_report()
            if complete_report:
                from app.services.patient_record_result_contract import MEDICATION_CHECKS
                report['facts'] = [dict(fact_id='observed', dimension='medication',
                    record_refs=[dict(source_ref='record')])]
                report['ledger'] = [dict(entry_id='o0', dimensions={
                    key: dict(verdict='checked', reason='合成核对') for key in MEDICATION_CHECKS},
                    fact_ids=['observed'])]
            return json.dumps(report)

        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            cfg = SimpleNamespace(sandbox_image='test', sandbox_timeout_seconds=120,
                storage_root=root, sandbox_staged_dir=root, execution_budget_shadow_enabled=False)
            stack.enter_context(patch.object(runtime, 'get_settings', return_value=cfg))
            stack.enter_context(patch.object(runtime, 'stage_input_files', return_value=root))
            stack.enter_context(patch.object(runtime, 'cleanup_staged_dir'))
            stack.enter_context(patch.object(runtime, '_persist_artifacts', side_effect=lambda _, __, a: a))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.resolve_effective_backend', return_value='none'))
            stack.enter_context(patch('app.services.sandbox_build_service.get_active_packages_for_prompt',
                                      return_value={'python': [], 'npm': []}))
            stack.enter_context(patch('app.services.general_agent_runtime_service._get_artifacts_dir', return_value=root/'artifacts'))
            stack.enter_context(patch('app.services.patient_record_run_context.revalidate'))

            def build_tools(*, dispatch_ctx, **kwargs):
                dispatch_ctx.knowledge_receipt_registry = self.registry
                if kb_absent:
                    dispatch_ctx.warnings.append('tool_runtime_search_skill_kb_no_readable_docs')
                names = ['patient_record_medication_list', 'patient_record_list_records',
                         'patient_record_read_original', 'patient_record_search',
                         'read_skill_kb_section', 'search_skill_kb']
                tools = RuntimeToolSet(schemas=[dict(type='function', function=dict(name=n,
                    parameters=dict(type='object', properties={}))) for n in names],
                    executors={n:(lambda a, n=n: self.dispatch(n, a)) for n in names})
                if ledger:
                    tools.schemas.append(builder(dispatch_ctx.table_row_accumulator.item_contract).schema)
                    tools.executors['append_table_rows'] = lambda a: ToolDispatchResult(
                        dispatch_ctx.table_row_accumulator.append(a))
                return tools

            real_calculate = RecordSkillInput.calculate
            def calculate(reader, values):
                dispatched.append(deepcopy(values))
                if failure:
                    raise ValueError('synthetic calculation failure')
                if success:
                    return dict(ok=True, operation='convert_mass', status='computed', missing=[],
                                record_refs=[], formula='1 g * 1000 / 1', result=1000.0,
                                text='1 g * 1000 / 1 = 1000 mg', display='1000 mg')
                return real_calculate(reader, values)
            stack.enter_context(patch.object(runtime, '_build_tool_runtime_tool_set', side_effect=build_tools))
            stack.enter_context(patch.object(RecordSkillInput, 'calculate', calculate))
            stack.enter_context(patch.object(tasks, '_call_llm_with_tools', side_effect=model))
            ctx = replace(RunToolContext.from_run(run_id='run', user_id='owner', is_admin=True),
                          encounter_context=self.context)
            result = runtime.run_tool_runtime_agent(run_id='run', system_prompt='合成逐项检查',
                user_input='合成材料', bound_files=[], agent_policy={'max_steps':30},
                run_tool_context=ctx, version_meta=version)
        return result, requests, dispatched, state

    def assert_partial(self, result, requests, dispatched):
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(dispatched), 4)
        report = result['output_object']
        self.assertEqual(report['completion']['status'], 'not_completed')
        self.assertEqual(report['completion']['stop_reason'], 'tool_call_repeated')
        self.assertEqual(report['completion']['model_submitted_pairs'], 2)
        self.assertEqual(report['completion']['host_missing_pairs'], 1)
        self.assertEqual([i['conclusion_code'] for i in report['items']],
                         ['manual_required', 'manual_required', 'not_checked'])
        second = [json.loads(m['content']) for ms, _ in requests for m in ms
                  if m.get('tool_call_id') == 'calc2' and m['role'] == 'tool']
        self.assertTrue(second)
        self.assertIn('已返回相同结果，请改用其它依据或把该项标为需人工后继续', second[0]['notice'])
        self.assertEqual({t['function']['name'] for t in requests[-1][1]}, {'append_table_rows'})

    def test_record_ledger_drains_partial_rows_and_marks_missing(self):
        result, requests, dispatched, _ = self.exercise()
        self.assert_partial(result, requests, dispatched)

    def test_failed_call_also_warns_and_delivers_partial(self):
        result, requests, dispatched, _ = self.exercise(failure=True)
        self.assert_partial(result, requests, dispatched)

    def test_batched_repeat_stops_without_dispatching_remaining_calls(self):
        result, requests, dispatched, _ = self.exercise(batched=True)
        self.assert_partial(result, requests, dispatched)
        # No fifth auxiliary read after the batch was stopped.
        queries = [a['query'] for n, a in self.calls if n == 'search_skill_kb']
        self.assertTrue(queries)
        self.assertTrue(all(q in ('1', '2', '3', '4') for q in queries))

    def test_failed_finalizer_keeps_saved_row_and_host_marks_rest(self):
        result, _, dispatched, _ = self.exercise(finalizer_fails=True)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(dispatched), 4)
        self.assertEqual(result['output_object']['completion']['host_missing_pairs'], 2)
        self.assertEqual(result['output_object']['items'][0]['conclusion_code'], 'manual_required')

    def test_non_ledger_record_uses_existing_bounded_report_exit(self):
        result, requests, dispatched, _ = self.exercise(ledger=False)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(dispatched), 4)
        self.assertEqual(requests[-1][1], [])
        report = result['output_object']
        self.assertEqual(report['analysis_completion'], 'not_completed')
        self.assertTrue(report['ledger'])
        self.assertTrue(all(r['verdict'] == 'not_checked' for r in report['ledger']))

    def test_identical_repeat_of_a_successful_call_is_named_before_the_stop(self):
        # Acceptance 2026-10-21: a computed result was requested 4 more times
        # with no host signal until the repeat guard ended the run partial.
        result, requests, dispatched, _ = self.exercise(ledger=False, success=True)
        self.assertEqual(len(dispatched), 4)  # the guard itself is unchanged
        self.assertEqual(result['output_object']['analysis_completion'], 'not_completed')
        sent = {m['tool_call_id']: json.loads(m['content']) for m in requests[-1][0]
                if m.get('role') == 'tool' and str(m.get('tool_call_id', '')).startswith('calc')}
        self.assertEqual(sent['calc1']['status'], 'computed')
        self.assertNotIn('notice', sent['calc1'])
        for call_id in ('calc2', 'calc3', 'calc4'):
            self.assertEqual(sent[call_id]['status'], 'computed')
            self.assertIn('与本次运行此前的一次调用完全相同', sent[call_id]['notice'])
            self.assertIn('不要重复同一调用', sent[call_id]['notice'])

    def test_failed_repeat_keeps_its_own_notice_only(self):
        result, requests, dispatched, _ = self.exercise(ledger=False)
        sent = [json.loads(m['content']) for m in requests[-1][0]
                if m.get('role') == 'tool' and m.get('tool_call_id') == 'calc2']
        self.assertIn('已返回相同结果', sent[0]['notice'])
        self.assertNotIn('与本次运行此前的一次调用完全相同', sent[0]['notice'])

    def test_missing_skill_reference_material_is_stated_in_the_record_prompt(self):
        # Acceptance 2026-10-21: the skill names a guideline, its KB had no
        # readable document, and search_skill_kb was silently absent.
        notice = '本技能没有可读取的绑定参考资料'
        _, requests, _, _ = self.exercise(ledger=False, success=True, kb_absent=True)
        system = requests[0][0][0]['content']
        self.assertIn(notice, system)
        self.assertIn('写需人工', system)
        _, requests, _, _ = self.exercise(ledger=False, success=True)
        self.assertNotIn(notice, requests[0][0][0]['content'])
