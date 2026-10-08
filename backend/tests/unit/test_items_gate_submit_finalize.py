"""Shared read gate and bounded submission-only closing; no provider calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_runtime.table_rows_tool import SCHEMA
from tests.unit import test_check_items_contract as items


def call(name, args, id='submit'):
    return dict(id=id, type='function', function=dict(name=name, arguments=json.dumps(args, ensure_ascii=False)))


class SubmissionClosingTests(unittest.TestCase):
    def setUp(self):
        self.budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=3000))
        self.acc = TableRowAccumulator()
        self.acc.bind_budget(self.budget, [])
        self.acc.submission_closing = True
        self.source = dict(source_ref='s1', document_id='doc', document_name='合成资料', page_no=1,
                           excerpt='合成逐字原文。' * 1500)
        self.messages = [dict(role='assistant', content=None, tool_calls=[call('read_skill_kb_section', {}, 'read')]),
                         dict(role='tool', tool_call_id='read', content=json.dumps(dict(ok=True, results=[dict(
                             source_ref='s1', page_no=1, content=self.source['excerpt'])]), ensure_ascii=False))]
        self.budget.input_sent(self.messages)
        self.args = dict(start_row=0, columns=['内容'], rows=[dict(cells={'内容':'合成'},
                            basis=[dict(source_ref='s1', quote='合成逐字原文。')])])
        self.seen = []

    def close(self, model, reason='input_cap'):
        def submit(args):
            result = self.acc.append(args)
            self.acc.returned('append_table_rows', result)
            return result
        with patch('app.services.structured_table_result_service.delivered_sources', return_value=[self.source]):
            return self.budget.finalize(self.messages, call_model=model, kwargs={}, reason=reason,
                                       submission_tools=[SCHEMA], submit_tool=submit)

    def model(self, messages, tools, **kwargs):
        self.seen.append(deepcopy(messages))
        self.assertEqual([t['function']['name'] for t in tools], ['append_table_rows'])
        if len(self.seen) == 1:
            payload = json.loads(messages[1]['content'])
            self.assertTrue(payload['results'][0]['content'].startswith('合成逐字原文。'))
            self.assertNotIn('previously_delivered_original', payload['results'][0])
            return dict(tool_calls=[call('append_table_rows', deepcopy(self.args))])
        return dict(content='{"complete":true}')

    def test_input_overflow_compacts_sent_unsubmitted_original_and_saves_rows(self):
        self.assertGreater(len(self.messages[1]['content']), 10000)
        result = self.close(self.model)
        self.assertEqual(result['audit']['rounds'], 2)
        self.assertEqual(result['audit']['submitted_batches'], 1)
        table, _ = self.acc.finish(result['output'], reason='input_cap')
        self.assertEqual(table['rows'][0]['status'], '已核对依据')
        self.assertEqual(self.source['excerpt'], '合成逐字原文。' * 1500)
        self.assertEqual(table['completion']['status'], 'partial')

    def test_time_and_round_limits_use_same_reserved_submission_path(self):
        for reason in ('time_cap','max_rounds','max_steps'):
            with self.subTest(reason=reason):
                self.setUp()
                result = self.close(self.model, reason)
                self.assertEqual(result['audit']['submitted_batches'], 1)
                self.assertEqual(result['audit']['reason'], reason)

    def test_repair_rejected_envelope_in_second_and_last_round(self):
        def model(messages, tools, **kwargs):
            self.seen.append(deepcopy(messages))
            args = deepcopy(self.args)
            if len(self.seen) == 1: args['start_row'] = 9
            return dict(tool_calls=[call('append_table_rows', args, str(len(self.seen)))])
        result = self.close(model)
        self.assertEqual(result['audit']['rounds'], 2)
        self.assertEqual(result['audit']['submitted_batches'], 1)
        self.assertEqual(len(self.acc.table['rows']), 1)
        self.assertFalse(self.budget.finalizing)

    def test_forbidden_read_does_not_dispatch_and_can_submit_second_round(self):
        def model(messages, tools, **kwargs):
            self.seen.append(deepcopy(messages))
            if len(self.seen) == 1:
                return dict(tool_calls=[call('read_skill_kb_section', {})])
            self.assertIn('submit_only_finalize', messages[-1]['content'])
            return dict(tool_calls=[call('append_table_rows', self.args)])
        result = self.close(model)
        self.assertEqual(result['audit']['submitted_batches'], 1)
        self.assertEqual(len(self.seen), 2)

    def test_forged_quote_and_ref_still_need_manual_after_receipt_compaction(self):
        for bad in ('quote','ref'):
            with self.subTest(bad=bad):
                self.setUp()
                self.args['rows'][0]['basis'][0]['quote' if bad == 'quote' else 'source_ref'] = '伪造'
                result = self.close(self.model)
                table, _ = self.acc.finish(result['output'], reason='input_cap')
                self.assertEqual(table['rows'][0]['status'], '需人工')
                self.assertEqual(table['rows'][0]['basis'], [])

    def test_reserved_time_and_cumulative_budget_remain_hard_caps(self):
        for mode in ('time','total','attempt'):
            with self.subTest(mode=mode):
                self.setUp()
                if mode == 'time': self.budget.started -= self.budget.max_seconds + 1
                elif mode == 'total': self.budget.max_total_input = 1
                else: self.budget.max_attempts = 1; self.budget.attempts = 1
                model = unittest.mock.Mock(side_effect=AssertionError('must not call'))
                result = self.close(model)
                self.assertEqual(result['status'], 'failed')
                model.assert_not_called()

    def test_unsent_original_is_not_replaced_with_prior_delivery_receipt(self):
        self.acc.sent_hashes.clear()
        def model(messages, tools, **kwargs):
            payload = json.loads(messages[1]['content'])
            self.assertNotIn('previously_delivered_original', payload['results'][0])
            self.assertTrue(payload['results'][0]['content'].startswith('合成逐字原文。'))
            return dict(content='{"complete":true}')
        self.close(model)

    def test_source_identity_failure_is_not_swallowed(self):
        with self.assertRaises(items.ItemIdentityError):
            self.close(lambda *a, **kw: (_ for _ in ()).throw(items.ItemIdentityError('changed')))


class ItemGateClosingTests(unittest.TestCase):
    setUp = items.CheckItemsTests.setUp
    make = items.CheckItemsTests.make
    window = items.CheckItemsTests.window
    claim = items.CheckItemsTests.claim
    row = items.CheckItemsTests.row
    append = items.CheckItemsTests.append
    finish = items.CheckItemsTests.finish

    def test_parallel_reads_share_table_gate_and_empty_reason_does_not_fill_items(self):
        for name in ('patient_record_read_original','patient_record_medication_list','read_skill_kb_section'):
            self.acc.reads_since_submit = 0
            for i in range(8):
                block = self.acc.before_read(name, {})
                if i < 2:
                    self.assertIsNone(block)
                    self.acc.returned(name, dict(ok=True, items=[]))
                else: self.assertEqual(block['error'], 'table_submit_required')
            bad = self.append([], no_entries_reason='')
            self.assertFalse(bad['ok'])
            self.assertIsNotNone(self.acc.before_read(name, {}))
            receipt = self.append([], no_entries_reason='已读对象不足以判断，暂无法提交')
            self.acc.returned('append_table_rows', receipt)
            self.assertIsNone(self.acc.before_read(name, {}))
            self.assertEqual(len(self.acc.item_rows), 0)
            self.assertEqual(self.finish()['output_object']['completion']['host_missing_pairs'], 6)

    def test_rejected_or_replayed_items_do_not_reopen_read_gate(self):
        args = dict(start_row=0, columns=items.COLUMNS, rows=[self.row()])
        self.acc.returned('append_table_rows', self.acc.append(deepcopy(args)))
        self.acc.reads_since_submit = 2
        self.acc.returned('append_table_rows', self.acc.append(deepcopy(args)))
        self.assertIsNotNone(self.acc.before_read('patient_record_read_original', {}))
        bad = self.row(); bad['cells']['object_id'] = 'invented'
        self.acc.returned('append_table_rows', self.append([bad]))
        self.assertIsNotNone(self.acc.before_read('read_skill_kb_section', {}))

    def test_item_submission_after_delivered_original_compaction_and_forgery(self):
        self.budget.bind_delivery(self.delivery)
        self.acc.bind_budget(self.budget, [])
        self.acc.submission_closing = True
        ref = self.window('object', '合成长原文。' * 2000, source_kind='record')
        self.registry.delivery_windows[ref]['sent_ranges'] = []
        self.registry.delivery_windows[ref]['actually_sent'] = False
        source = self.registry.delivery_windows[ref]['source']
        payload = dict(ok=True, items=[dict(text='合成长原文。' * 2000, source=source)])
        self.delivery.returned('read_skill_kb_section', payload)
        messages = [dict(role='tool', tool_call_id='read', content=json.dumps(payload, ensure_ascii=False))]
        self.budget.input_sent(messages)
        self.budget.max_input = 5000
        calls = []
        def model(messages, tools, **kwargs):
            calls.append(deepcopy(messages))
            if len(calls) > 1: return dict(content='{"complete":true}')
            self.assertNotIn('text', json.loads(messages[0]['content'])['items'][0])
            good = self.row(code='not_applicable', basis=[dict(source_ref=ref, quote='合成长原文。')])
            bad = self.row(o='o1', code='not_applicable', basis=[dict(source_ref=ref, quote='未实际交付的原文')])
            return dict(tool_calls=[call('append_table_rows', dict(start_row=0, columns=items.COLUMNS, rows=[good,bad]))])
        result = self.budget.finalize(messages, call_model=model, kwargs={}, reason='input_cap',
            submission_tools=[SCHEMA], submit_tool=self.acc.append)
        report = self.finish('input_cap')['output_object']
        self.assertEqual(result['audit']['submitted_batches'], 1)
        self.assertEqual(report['completion']['model_submitted_pairs'], 2)
        self.assertEqual(report['completion']['host_missing_pairs'], 4)
        self.assertEqual(report['items'][0]['conclusion_code'], 'not_applicable')
        self.assertEqual(self.acc.item_rows['o1','c0']['conclusion_code'], 'manual_required')
        self.assertEqual(self.registry.delivery_windows[ref]['text'], '合成长原文。' * 2000)


class ItemClosingRuntimePG(unittest.TestCase):
    _base = items.CheckItemsRuntimePG
    setUpClass = classmethod(_base.setUpClass.__func__)
    tearDownClass = classmethod(_base.tearDownClass.__func__)
    connection = _base.connection
    client = _base.client
    upload = _base.upload
    encounter = _base.encounter
    readable = _base.readable
    setUp = _base.setUp
    raw = _base.raw
    launch = _base.launch
    install_original = _base.install_original

    def exercise(self, reason):
        from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks
        from app.services.patient_record_run_context import start_run_context
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.tool_runtime.registry import ToolDispatchResult
        from app.services.common_result_exit_service import verify_submission
        from app.services.material_blocks.run_budget import estimate_tokens
        self.version['skill_config_json'] = json.dumps({'record_reading_contract':items.MARKER})
        self.version['output_schema_json'] = json.dumps(items.version(1)['output_schema'])
        with self.connection() as conn:
            self.install_original(conn)
            run = self.launch(conn, False)
            conn.execute("UPDATE general_runs SET status='running',started_at=NOW() WHERE run_id=%s", (run,))
            context, _, _ = start_run_context(conn, run)
            original_inputs = json.loads(conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(run,)).fetchone()['inputs_json'])
            real_build = runtime._build_tool_runtime_tool_set
            def build(**kwargs):
                tools = real_build(**kwargs)
                tools.executors['patient_record_medication_list'] = lambda args: ToolDispatchResult(dict(ok=True,
                    **{k:context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
                    items=[dict(entry_id='o0',name='合成对象',source_role='order',sources=[])],total=1,next_cursor=None,status='complete'))
                return tools
            budgets, seen = [], []
            def budget_factory(settings, *, started):
                b = ToolLoopBudget(settings, started=started)
                budgets.append(b)
                return b
            original_stop = ToolLoopBudget.stop_reason
            def stop(b, messages, tools, kwargs):
                # Trigger only once protocol pairs are closed; the serialized
                # input cap is lower than full originals but above short receipts.
                if seen and not b.finalizing:
                    pending = {c['id'] for m in messages for c in m.get('tool_calls', [])}
                    returned = {m.get('tool_call_id') for m in messages if m.get('role') == 'tool'}
                    if pending and pending <= returned:
                        if reason == 'input_cap':
                            b.max_input = estimate_tokens(b.payload(messages, tools, kwargs)) - 1
                        return reason
                return original_stop(b, messages, tools, kwargs)
            def model(messages, tools, **kwargs):
                seen.append(deepcopy(messages))
                if len(seen) == 1:
                    return dict(tool_calls=[call('read_skill_kb_section', dict(source_kind='record',page_no=1),f'r{i}') for i in range(8)])
                self.assertEqual({s['function']['name'] for s in tools}, {'append_table_rows'})
                if len(seen) > 2: return dict(content='{"complete":true}')
                results = [json.loads(m['content']) for m in messages if m.get('role') == 'tool']
                self.assertEqual(sum(p.get('error') == 'table_submit_required' for p in results), 2)
                self.assertEqual(sum(p.get('error') == 'read_batch_limit' for p in results), 4)
                source = next(p['items'][0] for p in results if p.get('ok'))
                return dict(tool_calls=[call('append_table_rows', dict(start_row=0,columns=items.COLUMNS,rows=[dict(
                    cells=dict(object_id='o0',check_id='c0',conclusion_code='not_applicable',conclusion='不适用',reason='【不适用】合成范围排除',recommendation=''),
                    basis=[dict(source_ref=source['source']['source_ref'],quote=source['text'][:30])])]))])
            with patch.object(runtime,'_build_tool_runtime_tool_set',side_effect=build), \
                 patch('app.services.tool_loop_budget.ToolLoopBudget', side_effect=budget_factory), \
                 patch.object(ToolLoopBudget,'stop_reason',stop), \
                 patch.object(tasks,'_call_llm_with_tools',side_effect=model):
                result = runtime.run_tool_runtime_agent(run_id=run,system_prompt='合成逐项检查',user_input='合成',
                    evidence_input=original_inputs,bound_files=[],agent_policy={'max_steps':30},version_meta=self.version,
                    host_conn=conn,run_tool_context=RunToolContext.from_run(run_id=run,user_id=self.owner,encounter_context=context))
            self.assertEqual(result['status'], 'success', result.get('error'))
            report = result['output_object']
            self.assertEqual(report['completion']['model_submitted_pairs'], 1)
            self.assertEqual(report['items'][0]['conclusion_code'], 'not_applicable')
            self.assertEqual(report['completion']['stop_reason'], reason)
            self.assertEqual(len(seen), 3)
            self.assertTrue(verify_submission(result,run_id=run,version_id=self.version['skill_version_id'],original_input=original_inputs,check_input=True))
            self.assertTrue(any(s.get('phase') == 'submit_only_finalize' for s in result['trace']['steps']))

    def test_parallel_eight_reads_then_input_cap_submits_in_runtime(self): self.exercise('input_cap')
    def test_parallel_eight_reads_then_round_limit_submits_in_runtime(self): self.exercise('max_rounds')


class TableClosingRuntimePG(unittest.TestCase):
    from tests.unit.test_table_output_truncation import TableOutputTruncationPG as _base
    setUpClass = classmethod(_base.setUpClass.__func__)
    tearDownClass = classmethod(_base.tearDownClass.__func__)
    connection = _base.connection
    setUp = _base.setUp
    guide = _base.guide
    draft = _base.draft
    assets = _base.assets

    def test_parallel_table_reads_then_only_submit_round_uses_original_validator(self):
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from app.services import deep_agent_tool_runtime_service as runtime
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from tests.unit.test_document_organize_route import TITLE
        with self.connection() as conn, TemporaryDirectory() as tmp:
            fid, did, version = self.draft(conn)
            text = '合成表格原文，剂量1mg。' * 150
            run, _ = self.assets(conn, fid, did, version, texts=[text], page_start=1)
            seen = []
            def model(messages, tools, **kwargs):
                seen.append(deepcopy(messages))
                if len(seen) == 1:
                    return dict(tool_calls=[call('read_skill_kb_section',dict(document_name=TITLE,page_no=1,max_chars=len(text)),f'r{i}') for i in range(8)])
                self.assertEqual({s['function']['name'] for s in tools}, {'append_table_rows'})
                if len(seen) > 2: return dict(content='{"complete":true}')
                results = [json.loads(m['content']) for m in messages if m.get('role') == 'tool']
                self.assertEqual(sum(p.get('error') == 'table_submit_required' for p in results), 2)
                self.assertEqual(sum(p.get('error') == 'read_batch_limit' for p in results), 4)
                src = next(p['results'][0] for p in results if p.get('ok'))
                return dict(tool_calls=[call('append_table_rows',dict(start_row=0,columns=['内容'],rows=[
                    dict(cells={'内容':'合成剂量'},basis=[dict(source_ref=src['source_ref'],quote=text[:20])]),
                    dict(cells={'内容':'伪造剂量'},basis=[dict(source_ref=src['source_ref'],quote='伪造999mg')])]))])
            cfg = replace(self.settings, storage_root=Path(tmp), sandbox_staged_dir=Path(tmp))
            with patch.object(runtime,'get_settings',return_value=cfg), \
                 patch.object(runtime,'stage_input_files',return_value=Path(tmp)), patch.object(runtime,'cleanup_staged_dir'), \
                 patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'), \
                 patch('app.services.sandbox_backend_adapter.create_sandbox_session',side_effect=AssertionError('no sandbox')), \
                 patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}), \
                 patch('app.services.general_task_service._call_llm_with_tools',side_effect=model), \
                 patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=Path(tmp)/'artifacts'):
                result = runtime.run_tool_runtime_agent(run_id=run,system_prompt=version['system_prompt'],user_input='合成整理',
                    bound_files=[],agent_policy={'max_steps':8},version_meta=version,host_conn=conn,
                    run_tool_context=RunToolContext.from_run(run_id=run,user_id=self.user,is_admin=True))
            self.assertEqual(result['status'], 'success',result.get('error'))
            self.assertEqual([r['status'] for r in result['output_object']['rows']], ['已核对依据','需人工'])
            self.assertEqual(result['output_object']['completion']['reason'], 'max_steps')
            self.assertEqual(len(seen), 3)
