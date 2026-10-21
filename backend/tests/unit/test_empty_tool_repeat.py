"""Replay only label arguments from the four verified runs; no patient data or live tools."""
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
from app.services.material_blocks.skill_input import CONTRACT
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.table_rows_tool import builder
from tests.unit import test_record_skill_input as record_fixture
from tests.unit.test_items_gate_submit_finalize import call
from tests.unit.test_patient_record_material_blocks import plan, declaration
from tests.unit.test_table_check_items import version as table_version

EMPTY = dict(ok=True, reason_codes=['no_drug_label'], package_version='sample3-20261015', result_count=0)
# Exact model-call order and arguments, excluding trace-only duplicate events.
RECORDED_ARGS = {'f15da0a8': [{'name': '艾司奥美拉唑'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'}],
 '7afcc80b': [{'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠注射液'},
              {'name': '艾司奥美拉唑钠'}],
 'b1eee1ce': [{'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'},
              {'name': '艾司奥美拉唑钠'},
              {'name': '艾司奥美拉唑镁肠溶片'}],
 '13e5a7bd': [{'name': '雷贝拉唑钠肠溶片'},
              {'name': '雷贝拉唑钠肠溶片', 'spec': '10mg*28'},
              {'name': '雷贝拉唑钠肠溶片', 'spec': '10mg*28/舒可意'},
              {'name': '舒可意'},
              {'name': '雷贝拉唑钠肠溶片', 'route': '口服'},
              {'name': '雷贝拉唑钠肠溶片', 'spec': '10mg*28片/盒'},
              {'name': '雷贝拉唑钠肠溶片', 'spec': '10mg*28/舒可意', 'route': '口服'},
              {'name': '雷贝拉唑钠肠溶片', 'spec': '10mg*28/舒可意', 'route': '口服', 'approval_number': '国药准字H20051974'},
              {'name': '雷贝拉唑钠肠溶片', 'spec': '10mg*28/舒可意', 'route': '口服', 'approval_number': '国药准字H20051974'}]}


class EmptyRepeatRuntimeTests(unittest.TestCase):
    setUp = record_fixture.RecordSkillInputTests.setUp
    dispatch = record_fixture.RecordSkillInputTests.dispatch
    empty_report = record_fixture.RecordSkillInputTests.empty_report

    def exercise(self, args, *, table=False, payloads=None, tool='read_drug_label', review=False):
        requests, dispatched = [], []
        record = table is False
        version = table_version() if table else dict(skill_version_id='sv',
            input_schema=record_fixture.INPUT, skill_config=dict(record_reading_contract=CONTRACT,
                material_plan=plan([declaration('record.basics')])))
        if table is None:
            version = dict(skill_version_id='sv')
        if review:
            version['logic_notes'] = '按已引用原文复核。'
        state = dict(index=0)
        def model(messages, tools, **kwargs):
            requests.append(deepcopy(messages))
            names = {t['function']['name'] for t in tools}
            if names <= {'append_table_rows'} or state['index'] == len(args):
                return dict(content='{"complete":true}' if table else json.dumps(self.empty_report()))
            index = state['index']
            state['index'] += 1
            return dict(tool_calls=[call(tool, args[index], f'empty{index}')])

        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            cfg = SimpleNamespace(sandbox_image='test', sandbox_timeout_seconds=120,
                storage_root=root, sandbox_staged_dir=root, execution_budget_shadow_enabled=False)
            stack.enter_context(patch.object(runtime, 'get_settings', return_value=cfg))
            stack.enter_context(patch.object(runtime, 'stage_input_files', return_value=root))
            stack.enter_context(patch.object(runtime, 'cleanup_staged_dir'))
            stack.enter_context(patch.object(runtime, '_persist_artifacts', side_effect=lambda _, __, a: a))
            stack.enter_context(patch('app.services.common_result_exit_service.submission_input', return_value={'input':'合成对象'}))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.resolve_effective_backend', return_value='none'))
            stack.enter_context(patch('app.services.sandbox_build_service.get_active_packages_for_prompt',
                                      return_value={'python': [], 'npm': []}))
            stack.enter_context(patch('app.services.general_agent_runtime_service._get_artifacts_dir', return_value=root/'artifacts'))
            stack.enter_context(patch('app.services.patient_record_run_context.revalidate'))
            def build_tools(*, dispatch_ctx, **kwargs):
                if record:
                    dispatch_ctx.knowledge_receipt_registry = self.registry
                def read(values):
                    dispatched.append(deepcopy(values))
                    return ToolDispatchResult(deepcopy(payloads[len(dispatched)-1] if payloads else EMPTY))
                names = [tool] if table else [tool, 'patient_record_medication_list',
                    'patient_record_list_records', 'patient_record_read_original']
                tool_set = RuntimeToolSet(schemas=[dict(type='function', function=dict(name=n,
                    parameters=dict(type='object', properties={}))) for n in names],
                    executors={n:(read if n==tool else lambda a, n=n:self.dispatch(n,a)) for n in names})
                if table:
                    acc = dispatch_ctx.table_row_accumulator
                    tool_set.schemas.append(builder(acc.item_contract).schema)
                    tool_set.executors['append_table_rows'] = lambda a: ToolDispatchResult(acc.append(a))
                return tool_set
            stack.enter_context(patch.object(runtime, '_build_tool_runtime_tool_set', side_effect=build_tools))
            stack.enter_context(patch.object(tasks, '_call_llm_with_tools', side_effect=model))
            if review:
                stack.enter_context(patch('app.services.patient_record_result_contract.review_conclusions',
                    return_value=[dict(key='item', conclusion='问题提示', quotes=[])]))
            ctx = RunToolContext.from_run(run_id='run', user_id='owner', is_admin=True)
            if record:
                ctx = replace(ctx, encounter_context=self.context)
            result = runtime.run_tool_runtime_agent(run_id='run', system_prompt='合成检查', user_input='合成对象',
                bound_files=[], agent_policy={'max_steps':40}, run_tool_context=ctx, version_meta=version)
        return result, requests, dispatched, state['index']

    def recorded(self, rid):
        return [dict(a, sections=['适应症', '用法用量']) for a in RECORDED_ARGS[rid]]

    def test_verified_rotations_stop_at_third_empty_repeat_without_dispatch(self):
        for rid in ('f15da0a8', '7afcc80b', 'b1eee1ce'):
            for table in (False, True):
                with self.subTest(run=rid, table=table):
                    args = self.recorded(rid)
                    expected_index = next(i for i in range(len(args)) if i+1-len(
                        {json.dumps(a, sort_keys=True) for a in args[:i+1]}) == 3)
                    result, requests, dispatched, count = self.exercise(args, table=table)
                    self.assertEqual(result['status'], 'success')
                    self.assertEqual(count, expected_index+1)
                    unique = list({json.dumps(a, sort_keys=True): a for a in args[:count]}.values())
                    self.assertEqual(dispatched, unique)
                    [stop] = [s for s in result['trace']['steps'] if s.get('tool')=='tool_call_repeat_stop']
                    self.assertEqual((stop['repeat_count'],stop['disposition']), (3,'submit_only_finalize'))
                    finalized = next(s for s in result['trace']['steps'] if s.get('tool')=='tool_loop_finalize')
                    self.assertEqual(finalized['reason'], 'tool_call_repeated')
                    sent = {m['tool_call_id']: json.loads(m['content']) for ms in requests for m in ms
                            if m.get('role')=='tool' and str(m.get('tool_call_id','')).startswith('empty')}
                    for i in range(count):
                        if args[i] in args[:i]:
                            self.assertTrue(sent[f'empty{i}']['ok'])
                            self.assertEqual(sent[f'empty{i}']['result_count'], 0)
                            self.assertIn('本次运行已用相同参数查过，结果为空',sent[f'empty{i}']['notice'])

    def test_verified_alias_exploration_does_not_stop(self):
        args = self.recorded('13e5a7bd')
        result, _, dispatched, count = self.exercise(args)
        self.assertEqual(count, 9)
        self.assertEqual(len(dispatched), 8)
        self.assertFalse(any(s.get('tool')=='tool_call_repeat_stop' for s in result['trace']['steps']))

    def test_results_structure_not_tool_name_drives_empty_detection(self):
        args = [dict(query=n) for n in ('a','b','a','b','a')]
        payloads = [dict(ok=True,results=[],reason_codes=['not_found'])] * 2
        result, _, dispatched, count = self.exercise(args, tool='search_skill_kb', payloads=payloads)
        self.assertEqual((len(dispatched),count),(2,5))
        self.assertTrue(any(s.get('tool')=='tool_call_repeat_stop' for s in result['trace']['steps']))

    def test_empty_list_without_reason_codes_and_failure_are_not_cached(self):
        args = [dict(name=n) for n in ('a','b','a','b','a')]
        for payload in (dict(ok=True,results=[]),dict(ok=False,result_count=0),dict(ok=True,status='missing',result_count=0)):
            with self.subTest(payload=payload):
                result, _, dispatched, _ = self.exercise(args, payloads=[payload]*5)
                self.assertEqual(len(dispatched),5)
                self.assertFalse(any(s.get('tool')=='tool_call_repeat_stop' for s in result['trace']['steps']))

    def test_observed_new_package_version_does_not_reuse_old_empty_signature(self):
        args = [dict(name=n) for n in ('a','b','a','b','a')]
        result, _, dispatched, _ = self.exercise(args, payloads=[EMPTY,
            dict(EMPTY,package_version='new'),dict(EMPTY,package_version='new')])
        self.assertEqual(dispatched,args[:3])
        self.assertFalse(any(s.get('tool')=='tool_call_repeat_stop' for s in result['trace']['steps']))

    def test_nonempty_delivery_from_new_package_also_invalidates_old_empty(self):
        args = [dict(name=n) for n in ('a','b','a')]
        _, _, dispatched, _ = self.exercise(args, payloads=[EMPTY,
            dict(ok=True, package_version='new', results=[dict(content='已找到原文')]),
            dict(EMPTY, package_version='new')])
        self.assertEqual(dispatched, args)

    def test_other_modes_only_warn_and_keep_dispatching(self):
        args = [dict(name=n) for n in ('a','b','a','b','a')]
        result, requests, dispatched, _ = self.exercise(args, table=None)
        self.assertEqual(dispatched,args)
        self.assertFalse(any(s.get('tool')=='tool_call_repeat_stop' for s in result['trace']['steps']))
        sent = [json.loads(m['content']) for ms in requests for m in ms
                if m.get('role')=='tool' and m.get('tool_call_id')=='empty4']
        self.assertIn('本次运行已用相同参数查过，结果为空', sent[-1]['notice'])

    def test_record_runtime_collects_incomplete_review_warning(self):
        result, _, _, _ = self.exercise([dict(name='a')], review=True)
        step = next(s for s in result['trace']['steps'] if s.get('tool')=='consistency_review')
        self.assertEqual(step['status'], 'partial')
        self.assertIn('consistency_review_incomplete', result['warnings'])
