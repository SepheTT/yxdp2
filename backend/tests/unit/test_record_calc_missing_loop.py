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
        ref = None if reason else dict(source_ref='synthetic', excerpt=text)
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
            ['datetime', 'datetime'], 'h'), 'date_precision_requires_days', '原文日期判断')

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

    def test_successful_arithmetic_is_unchanged(self):
        result = self.calculate('convert_mass', [1], ['g'], 'mg')
        self.assertEqual(result['status'], 'computed')
        self.assertEqual(result['result'], 1000)
        self.assertEqual(result['missing'], [])
        self.assertNotIn('instruction', result)


class RecordRepeatTests(unittest.TestCase):
    setUp = record_fixture.RecordSkillInputTests.setUp
    dispatch = record_fixture.RecordSkillInputTests.dispatch
    empty_report = record_fixture.RecordSkillInputTests.empty_report

    def exercise(self, *, ledger=True, batched=False, failure=False, finalizer_fails=False):
        self.medications = [dict(entry_id='o0', name='合成对象', source_role='order',
                                 classification='drug', sources=[])]
        version = items_version(3) if ledger else dict(skill_version_id='sv',
            skill_config=dict(record_reading_contract=CONTRACT))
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
                if ledger and state['closing'] == 1:
                    return dict(tool_calls=[call('append_table_rows', dict(start_row=1, columns=COLUMNS,
                        rows=[row('c1', 'no_concern')]), 'closing')])
                return dict(content='{"complete":true}' if ledger else json.dumps(self.empty_report()))
            if ledger and not state['submitted']:
                state['submitted'] = True
                return dict(tool_calls=[call('append_table_rows', dict(start_row=0, columns=COLUMNS,
                    rows=[row('c0')]), 'first')])
            state['repeats'] += 1
            calls = [call('calculate_record_values', args, f'calc{state["repeats"]}')]
            # Same semantic arguments despite JSON whitespace/key order changes.
            if state['repeats'] % 2 == 0:
                calls[0]['function']['arguments'] = json.dumps(dict(reversed(list(args.items()))), indent=2)
            if batched:
                calls.append(call('search_skill_kb', dict(query=str(state['repeats'])), f'other{state["repeats"]}'))
            return dict(tool_calls=calls)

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
                names = ['patient_record_medication_list', 'patient_record_list_records',
                         'patient_record_read_original', 'read_skill_kb_section', 'search_skill_kb']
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
