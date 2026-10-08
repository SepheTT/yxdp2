"""Generic finite checks: repeat guard, actionable repair, retained originals."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import deep_agent_tool_runtime_service as runtime
from app.services import general_task_service as tasks
from app.services.check_items_contract import COLUMNS
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from app.services.tool_runtime.table_rows_tool import builder
from tests.unit import test_table_check_items as table_fixture
from tests.unit.test_items_gate_submit_finalize import call


class ClosingContractTests(unittest.TestCase):
    setUp = table_fixture.TableItems.setUp
    claim = table_fixture.TableItems.claim
    row = table_fixture.TableItems.row
    finish = table_fixture.TableItems.finish

    def close(self, model, **kwargs):
        self.acc.submission_closing = True
        return self.budget.finalize([self.message], call_model=model, kwargs={},
            reason='input_cap', submission_tools=[builder(self.acc.item_contract).schema],
            submit_tool=self.acc.append, preserve_submission_arguments=True, **kwargs)

    def test_envelope_feedback_repairs_once_and_preserves_evidence_floor(self):
        seen = []
        def model(messages, tools, **kwargs):
            seen.append(deepcopy(messages))
            if len(seen) == 2:
                receipt = json.loads(next(m['content'] for m in reversed(messages) if m['role'] == 'tool'))
                self.assertEqual(receipt['error'], 'check_items_envelope_invalid')
                self.assertEqual({i['field'] for i in receipt['issues']}, {'columns', 'start_row'})
                self.assertEqual(receipt['expected_columns'], COLUMNS)
                self.assertIn('仅剩一次', messages[-1]['content'])
            args = dict(start_row=0, columns=COLUMNS, rows=[self.row(), self.row('c1', basis=[]), self.row('c2')])
            if len(seen) == 1: args.update(columns=['错列'], start_row='0')
            return dict(tool_calls=[call('append_table_rows', args, str(len(seen)))])
        closed = self.close(model)
        self.assertEqual(closed['audit']['rounds'], 2)
        self.assertTrue(closed['audit']['correction_offered'])
        report = self.finish('input_cap')['output_object']
        self.assertEqual(report['completion']['model_submitted_pairs'], 3)
        self.assertEqual(report['items'][1]['conclusion_code'], 'manual_required')
        self.assertEqual(report['completion']['host_missing_pairs'], 0)

    def test_two_rejections_then_host_marks_missing_without_a_third_call(self):
        count = 0
        def model(*a, **kw):
            nonlocal count
            count += 1
            return dict(tool_calls=[call('append_table_rows', dict(start_row=0, columns=['错列'], rows=[]), str(count))])
        closed = self.close(model)
        self.assertEqual(count, 2)
        self.assertEqual(closed['audit']['submitted_batches'], 0)
        report = self.finish('input_cap')['output_object']
        self.assertEqual(report['completion']['host_missing_pairs'], 3)
        self.assertTrue(all(i['conclusion_code'] == 'not_checked' and i['reason'] for i in report['items']))

    def test_short_original_compaction_never_grows_and_latest_stays_visible(self):
        payload = dict(ok=True, results=[dict(source_ref='short', content='合成原文')])
        messages = [dict(role='tool', tool_call_id='r', content=json.dumps(payload, ensure_ascii=False))]
        self.acc.input_sent(messages)
        self.acc.submission_closing = True
        before = deepcopy(messages)
        self.acc.compact_history(messages, [], {}, force=True)
        self.assertEqual(messages, before)

    def test_duplicate_reads_fit_and_model_copies_retained_original_in_closing(self):
        self.budget.max_input = 7500
        text = '合成规范逐字原文。' * 100
        payload = dict(ok=True, results=[dict(source_ref='r', content=text)])
        history = [self.message]
        for i in range(16):
            history.extend([dict(role='assistant', content=None, tool_calls=[call('search_skill_kb', {'query':str(i)}, str(i))]),
                dict(role='tool', tool_call_id=str(i), content=json.dumps(payload, ensure_ascii=False))])
        self.budget.input_sent(history)
        before = estimate_tokens(self.budget.payload(history, [], {}))
        self.assertGreater(before, self.budget.max_input)
        seen = []
        def model(messages, tools, **kwargs):
            seen.append(deepcopy(messages))
            self.assertLessEqual(estimate_tokens(self.budget.payload(messages, tools, kwargs)), self.budget.max_input)
            texts = [json.loads(m['content']).get('results', [{}])[0].get('content', '')
                for m in messages if m['role'] == 'tool']
            self.assertTrue(any(t.startswith(text[:30]) for t in texts))
            if len(seen) > 1: return dict(content='{"complete":true}')
            return dict(tool_calls=[call('append_table_rows', dict(start_row=0, columns=COLUMNS,
                rows=[self.row(),self.row('c1'),self.row('c2')]))])
        self.acc.submission_closing = True
        result = self.budget.finalize(history, call_model=model, kwargs={}, reason='input_cap',
            submission_tools=[builder(self.acc.item_contract).schema], submit_tool=self.acc.append)
        self.assertEqual(result['audit']['submitted_batches'], 1, result)
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.budget.max_input, 7500)


class RepeatRuntimeTests(unittest.TestCase):
    def exercise(self, *, submit=True, change_query=False):
        seen, reads = [], []
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            cfg = SimpleNamespace(sandbox_image='test', sandbox_timeout_seconds=120,
                storage_root=root, sandbox_staged_dir=root)
            for name, value in [('get_settings', cfg), ('stage_input_files', root)]:
                stack.enter_context(patch.object(runtime, name, return_value=value))
            stack.enter_context(patch.object(runtime, 'cleanup_staged_dir'))
            stack.enter_context(patch('app.services.common_result_exit_service.submission_input', return_value={'input':'合成对象：10mg'}))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.resolve_effective_backend', return_value='none'))
            stack.enter_context(patch('app.services.sandbox_build_service.get_active_packages_for_prompt', return_value={'python':[], 'npm':[]}))
            stack.enter_context(patch('app.services.general_agent_runtime_service._get_artifacts_dir', return_value=root/'artifacts'))
            def build_tools(*, dispatch_ctx, **kwargs):
                def read(args):
                    reads.append(deepcopy(args))
                    return ToolDispatchResult(dict(ok=True, results=[dict(content='合成规范原文。')]))
                schema = builder(dispatch_ctx.table_row_accumulator.item_contract).schema
                return RuntimeToolSet(schemas=[dict(type='function', function=dict(name='search_skill_kb',
                    parameters=dict(type='object', properties=dict(query=dict(type='string'))))), schema],
                    executors={'search_skill_kb':read, 'append_table_rows':lambda args:
                        ToolDispatchResult(dispatch_ctx.table_row_accumulator.append(args))})
            stack.enter_context(patch.object(runtime, '_build_tool_runtime_tool_set', side_effect=build_tools))
            def model(messages, tools, **kwargs):
                seen.append((deepcopy(messages), deepcopy(tools)))
                names = {t['function']['name'] for t in tools}
                if names == {'append_table_rows'}:
                    self.assertEqual(len(reads), 4)
                    if not submit: return dict(content='{"complete":true}')
                    original = json.loads(messages[2]['content'])['table_originals'][0]
                    snapshot = json.loads(messages[2]['content'])['coverage_snapshot']
                    row = dict(cells=dict(object_id=snapshot['object_ids'][0], check_id='c0', conclusion_code='no_concern',
                        conclusion='未见可疑',reason='【未见可疑】核对实际对象',recommendation=''),
                        basis=[dict(source_ref=original['source']['source_ref'], quote=original['text'])])
                    return dict(tool_calls=[call('append_table_rows', dict(start_row=0, columns=COLUMNS, rows=[row]), str(len(seen)))]) if len(seen)==6 else dict(content='{"complete":true}')
                if change_query and len(seen) == 5: return dict(content='{"complete":true}')
                return dict(tool_calls=[call('search_skill_kb', {'query':str(len(seen)) if change_query else '合成核对'}, str(len(seen)))])
            stack.enter_context(patch.object(tasks, '_call_llm_with_tools', side_effect=model))
            result = runtime.run_tool_runtime_agent(run_id='synthetic', system_prompt='逐项核对', user_input='合成对象：10mg',
                bound_files=[], agent_policy={'max_steps':20}, version_meta=table_fixture.version())
        return result, seen, reads

    def test_repeat_guard_drains_checked_item_and_host_fills_rest(self):
        result, seen, reads = self.exercise()
        report = result['output_object']
        self.assertEqual(report['completion']['stop_reason'], 'tool_call_repeated')
        self.assertEqual(report['completion']['model_submitted_pairs'], 1)
        self.assertEqual(report['completion']['host_missing_pairs'], 2)
        self.assertEqual(report['items'][0]['conclusion_code'], 'no_concern')
        self.assertEqual(len(reads), 4)  # rejected fifth read is never dispatched
        self.assertEqual(len(seen), 7)
        steps = result['trace']['steps']
        self.assertEqual([s['repeat_count'] for s in steps if s.get('tool')=='tool_call_repeat_warning'], [2,3])
        for request in (seen[2], seen[3]):
            self.assertTrue(any('相同工具和参数已检索过' in str(m.get('content')) for m in request[0]))
        self.assertEqual(next(s for s in steps if s.get('tool')=='tool_loop_finalize')['rounds'], 2)

    def test_no_submissions_remain_not_checked(self):
        result, _, reads = self.exercise(submit=False)
        self.assertEqual(len(reads), 4)
        self.assertEqual(result['output_object']['completion']['host_missing_pairs'], 3)

    def test_different_queries_do_not_trigger_repeat_warning_or_guard(self):
        result, _, reads = self.exercise(change_query=True)
        self.assertEqual(len(reads), 4)
        self.assertFalse(any(s.get('tool', '').startswith('tool_call_repeat') for s in result['trace']['steps']))
