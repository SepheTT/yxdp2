"""Legacy record report repair/state; deterministic transports, synthetic objects."""
from tests.support import test_env  # noqa: F401
import copy
import hashlib
import json
import unittest
import httpx
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from app.services.check_result_completion import derive
from tests.unit import test_s3_record_budget_report as s3
from tests.unit import test_record_skill_input as helpers


@contextmanager
def _review_http_wire(test, settings, normal_response, cancelled, cancel, *, window, before_review):
    """Shared final-HTTP observation; run/material/cancel ownership stays outside."""
    import httpx
    from app.llm import registry_runtime
    from app.services import general_task_service as tasks
    from app.services.consistency_review_service import PROMPT
    from app.services.tool_loop_budget import ToolLoopBudget, ACTIVE_TOOL_LOOP_BUDGET
    state = dict(cancelled=False, normal_wire=0, review_wire=0, review_callbacks=0,
                 wire_after_cancel=0, callbacks_after_cancel=0)
    wires, admissions, reservations, budget_ids, targets = [], [], [], set(), []
    real_call, real_admit = tasks._call_llm_with_tools, ToolLoopBudget.admit
    real_reserve = ToolLoopBudget.reserve_attempt
    target_url = 'http://127.0.0.1:1/v1/chat/completions'
    observation = dict(wire=wires, admissions=admissions, reservations=reservations,
                       state=state, targets=targets, phase='setup')

    def target_for_call(*, task_name, source_context=None, settings=None, **kwargs):
        target = registry_runtime.ChatCompletionTarget(settings=settings or config, task_name=task_name,
            source_context=copy.deepcopy(source_context or {}), model_name='unit-model',
            api_base='http://127.0.0.1:1/v1', api_key='', registry_mode='false')
        targets.append(target)
        return target

    def record_target(*, run_id, source_context, settings=None):
        target = registry_runtime.ChatCompletionTarget(settings=settings or config,
            task_name='patient_record_skill_run',
            source_context={**copy.deepcopy(source_context or {}), 'general_run_id': run_id, 'run_id': run_id},
            model_name='unit-model', api_base='http://127.0.0.1:1/v1', api_key='', registry_mode='true',
            qwen36_thinking_mode='disabled', qwen36_thinking_source='patient_record_required', exact_route=True)
        targets.append(target)
        return target

    def is_review(payload):
        return payload['messages'][0]['content'] == PROMPT

    def key(payload):
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

    def admit(budget, payload, **kwargs):
        observation['phase'] = 'admit'
        result = real_admit(budget, payload, **kwargs)
        admissions.append(key(payload))
        if is_review(payload) and window == 'before_first':
            cancel()
        return result

    def reserve(budget, payload, **kwargs):
        observation['phase'] = 'reserve'
        result = real_reserve(budget, payload, **kwargs)
        budget_ids.add(id(budget))
        reservations.append(dict(payload_sha256=key(payload), attempt=budget.attempts,
                                 budget_owner=id(budget)))
        return result

    def call(messages, tools, **kwargs):
        observation['phase'] = 'review_callback' if messages[0]['content'] == PROMPT else 'normal_callback'
        if messages[0]['content'] == PROMPT:
            before_review(json.loads(messages[-1]['content'])['saved_items'], state['review_callbacks'])
            state['review_callbacks'] += 1
            state['callbacks_after_cancel'] += int(cancelled())
        return real_call(messages, tools, **kwargs)

    def post(transport, request):
        observation['phase'] = 'http_request'
        test.assertEqual(str(request.url), target_url, 'unexpected HTTP destination')
        test.assertEqual(request.method, 'POST')
        payload = json.loads(request.content)
        budget = ACTIVE_TOOL_LOOP_BUDGET.get()
        test.assertIsNotNone(budget)
        test.assertIn(key(payload), admissions)
        test.assertEqual(reservations[-1]['payload_sha256'], key(payload))
        test.assertEqual(reservations[-1]['attempt'], budget.attempts)
        test.assertEqual(reservations[-1]['budget_owner'], id(budget))
        test.assertEqual(budget.attempts, len(wires) + 1)
        test.assertIn('timeout', request.extensions)
        for option in ('model', 'temperature', 'top_p', 'max_tokens'):
            test.assertIn(option, payload)
        state['wire_after_cancel'] += int(cancelled())
        wires.append(dict(kind='review' if is_review(payload) else 'normal',
                          attempt=budget.attempts, payload_sha256=key(payload),
                          budget_owner=id(budget),
                          serialized_body_sha256=hashlib.sha256(request.content).hexdigest()))
        if is_review(payload):
            observation['phase'] = 'review_response'
            state['review_wire'] += 1
            data = json.loads(payload['messages'][-1]['content'])
            if window in ('between_chunks', 'last_chunk', 'before_retry'):
                cancel()
            if window == 'before_retry' and state['review_wire'] == 1:
                raise httpx.ConnectError('synthetic first-attempt failure', request=request)
            message = dict(content=json.dumps(dict(items=[dict(key=i['key'], rule_conclusion=i['conclusion'])
                for i in data['saved_items']])))
            finish = 'stop'
        else:
            state['normal_wire'] += 1
            observation['phase'] = 'normal_response_' + str(state['normal_wire'])
            reply = normal_response(payload, state['normal_wire'])
            if isinstance(reply, httpx.Response):
                reply.request = request
                return reply
            message, finish = reply
        usage = dict(prompt_tokens=1000, completion_tokens=100)
        if payload.get('stream'):
            body = dict(choices=[dict(index=0, delta=message, finish_reason=finish)], usage=usage)
            return httpx.Response(200, request=request,
                content=('data: '+json.dumps(body)+'\n\ndata: [DONE]\n\n').encode())
        return httpx.Response(200, request=request,
            json=dict(choices=[dict(index=0, message=message, finish_reason=finish)], usage=usage))

    config = settings
    with ExitStack() as stack:
        stack.enter_context(patch.object(tasks, 'get_settings', return_value=config))
        stack.enter_context(patch.object(registry_runtime, 'resolve_chat_completion_target', side_effect=target_for_call))
        stack.enter_context(patch('app.services.patient_record_models.skill_run_target', side_effect=record_target))
        audit = stack.enter_context(patch.object(registry_runtime, 'record_chat_completion_attempt'))
        stack.enter_context(patch.object(httpx.HTTPTransport, 'handle_request', autospec=True, side_effect=post))
        stack.enter_context(patch.object(ToolLoopBudget, 'admit', autospec=True, side_effect=admit))
        stack.enter_context(patch.object(ToolLoopBudget, 'reserve_attempt', autospec=True, side_effect=reserve))
        stack.enter_context(patch.object(tasks, '_call_llm_with_tools', side_effect=call))
        try:
            yield observation, call
        except BaseException as exc:
            observation['error'] = dict(phase=observation['phase'], type=type(exc).__name__, message=str(exc))
            raise
        finally:
            try:
                state['cancelled'] = bool(cancelled())
            except Exception as exc:
                observation['cancel_observation_error'] = dict(type=type(exc).__name__, message=str(exc))
            observation.update(budget_owner_count=len(budget_ids), audit_calls=audit.call_count,
                audit_prompt_tokens=sum((c.kwargs.get('usage') or {}).get('prompt_tokens', 0)
                                        for c in audit.call_args_list),
                audit_usage=[copy.deepcopy(c.kwargs.get('usage')) for c in audit.call_args_list])


class RecordReportRepairStateTests(unittest.TestCase):
    setUp = helpers.RecordSkillInputTests.setUp
    make = helpers.RecordSkillInputTests.make
    dispatch = helpers.RecordSkillInputTests.dispatch
    add_rows = helpers.RecordSkillInputTests.add_rows
    empty_report = helpers.RecordSkillInputTests.empty_report
    runtime = s3.S3BudgetReportTests.runtime

    def valid_report(self):
        draft = self.empty_report()
        draft['facts'] = [dict(fact_id='f', dimension='other',
            record_refs=[dict(source_ref='record-procedure-0')])]
        return draft

    def issue(self, fact_id='f'):
        return dict(problem='合成对象需核对', trigger='合成范围', reasoning='按合成规则检查',
                    recommendation='人工查看', fact_ids=[fact_id], basis_refs=[])

    def repair_runtime(self, candidate, *, replacement=None):
        seen = []
        good = json.dumps(self.valid_report()) if replacement is None else replacement
        def model(messages, tools, **kwargs):
            seen.append((copy.deepcopy(messages), copy.deepcopy(tools), kwargs))
            if len(seen) == 1:
                return dict(tool_calls=[dict(id='read', type='function', function=dict(
                    name='patient_record_read_original', arguments='{"page_no":1}'))])
            return dict(content=candidate if len(seen) == 2 else good, finish_reason='stop')
        result = self.runtime(model)
        return result, seen

    def test_p2_normal_malformed_candidate_gets_real_repair_with_original_once(self):
        self.add_rows('procedure', 1)
        raw = '[报告 JSON 缺少结构'
        result, seen = self.repair_runtime(raw)
        self.assertEqual(len(seen), 3)
        messages, tools, options = seen[2]
        self.assertEqual(sum(m.get('content') == raw for m in messages), 1)
        self.assertEqual(tools, [])
        self.assertEqual(options.get('response_format'), {'type': 'json_object'})
        self.assertTrue(options.get('single_attempt'))
        diagnostic = json.loads(messages[-1]['content'])
        self.assertEqual(diagnostic['errors'][0]['path'], 'report')
        self.assertTrue(diagnostic['errors'][0]['reason'])
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
        self.assertNotIn('report_degradation', result['output_object'])

    def test_p3_local_issue_shape_failure_repairs_without_dropping_valid_facts(self):
        self.add_rows('procedure', 1)
        draft = self.valid_report()
        draft['issues'] = [dict(problem='合成对象格式错误')]
        raw = json.dumps(draft, ensure_ascii=False)
        reader = self.make()
        reader.input_sent([reader.message()])
        # The global validator keeps its existing local-rejection semantics.
        from app.services.material_blocks.skill_input import validate_report
        gate = validate_report(None, 'run', raw, self.registry, model_delivery=reader.delivery)
        self.assertEqual(gate['status'], 'success')
        result, seen = self.repair_runtime(raw)
        self.assertEqual(len(seen), 3)
        self.assertEqual(sum(m.get('content') == raw for m in seen[2][0]), 1)
        diagnostic = json.loads(seen[2][0][-1]['content'])
        self.assertIn(dict(path='issues[0]', reason='issue_shape_invalid'), diagnostic['errors'])
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
        self.assertFalse(result['output_object']['issues'])

    def test_s1_question_without_effective_delivery_is_incomplete_in_projection(self):
        reader = self.make()
        draft = self.empty_report()
        draft['notes'] = [dict(text='已经检查完毕，未发现问题。', fact_ids=[])]
        result = reader.finish(draft)
        self.assertNotEqual(result['output_object']['analysis_completion'], 'completed')
        self.assertTrue(result['output_object']['material_coverage']['interrupted'])
        self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')
        self.assertTrue(result['output_object']['gaps'])

    def test_sent_first_packet_zero_tool_valid_no_problem_report_still_completes(self):
        self.add_rows('procedure', 1)
        reader = self.make()
        # The declared diagnosis packet is empty: use the actual procedure packet.
        from tests.unit.test_patient_record_material_blocks import plan, declaration
        reader = self.make(plan([declaration('record.procedures')]))
        reader.input_sent([reader.message()])
        result = reader.finish(self.valid_report())
        self.assertFalse(result['output_object']['issues'])
        self.assertEqual(result['output_object']['analysis_completion'], 'completed')
        self.assertFalse(result['output_object']['material_coverage']['interrupted'])
        self.assertEqual(derive(result['output_object'], status='success')['state'], 'complete')

    def test_sent_original_with_empty_or_generic_summary_is_not_task_delivery(self):
        self.add_rows('diagnosis', 1)
        reader = self.make()
        reader.input_sent([reader.message()])
        for note in ([], [dict(text='已完成检查。', fact_ids=[])]):
            with self.subTest(note=bool(note)):
                draft = self.empty_report(); draft['notes'] = note
                result = reader.finish(draft)
                self.assertTrue(result['output_object']['material_coverage']['interrupted'])
                self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_intermediate_bad_candidate_not_saved_success_but_terminal_keeps_safe_facts(self):
        self.add_rows('procedure', 1)
        from tests.unit.test_patient_record_material_blocks import plan, declaration
        reader = self.make(plan([declaration('record.procedures')]), findings_enabled=True)
        reader.input_sent([reader.message()])
        source = self.sources['record-procedure-0']
        saved = reader.record_finding(dict(label='合成线索', status='supported',
            source_ref=source['source_ref'], quote=source['excerpt']))
        self.assertTrue(saved['ok'])
        candidate = reader.finish('invalid')
        self.assertEqual(candidate['status'], 'failed')
        self.assertTrue(candidate.get('repair_required'))
        terminal = reader.finish('invalid', bounded=True, stop_reason='cumulative_input_cap')
        self.assertEqual(terminal['status'], 'success')
        self.assertEqual(len(terminal['output_object']['facts']), 1)
        self.assertFalse(terminal['output_object']['issues'])
        self.assertTrue(terminal['output_object']['material_coverage']['interrupted'])
        self.assertIn('使用限额', terminal['output'])
        self.assertEqual(derive(terminal['output_object'], status='success')['state'], 'incomplete')

    def test_runtime_cancel_during_closing_wins_without_late_report(self):
        self.add_rows('procedure', 1)
        state = dict(cancelled=False); calls=[]
        def model(messages, tools, **kwargs):
            calls.append(copy.deepcopy(messages))
            if tools:
                return dict(tool_calls=[dict(id='read', type='function', function=dict(
                    name='patient_record_read_original', arguments='{"page_no":1}'))])
            state['cancelled'] = True
            return dict(content=json.dumps(self.valid_report()), finish_reason='stop')
        with patch('app.services.deep_agent_tool_runtime_service._general_run_cancel_requested',
                   side_effect=lambda *a:state['cancelled']):
            result = self.runtime(model, steps=1)
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(len(calls), 2)


    def test_resource_exhaustion_after_candidate_preserves_safe_peer_without_more_calls(self):
        from app.services.material_blocks.skill_input import RecordSkillInput
        real_finish = RecordSkillInput.finish
        for stop in ('cumulative_input_cap', 'time_cap', 'model_attempt_cap'):
            with self.subTest(stop=stop):
                self.add_rows('procedure', 1)
                draft = self.valid_report(); draft['issues'] = [dict(problem='格式不合格')]
                raw = json.dumps(draft); calls=[]
                def finish(reader, value, **kwargs):
                    result = real_finish(reader, value, **kwargs)
                    if value == raw and not kwargs.get('terminal'):
                        budget = reader.loop_budget
                        if stop == 'cumulative_input_cap': budget.max_total_input = budget.total_input
                        elif stop == 'time_cap': budget.started = budget.clock()-budget.max_seconds-1
                        else: budget.max_attempts = budget.attempts
                    return result
                def model(messages, tools, **kwargs):
                    calls.append(copy.deepcopy(messages))
                    if len(calls) == 1:
                        return dict(tool_calls=[dict(id='r', type='function', function=dict(
                            name='patient_record_read_original', arguments='{"page_no":1}'))])
                    return dict(content=raw, finish_reason='stop')
                with patch.object(RecordSkillInput, 'finish', autospec=True, side_effect=finish):
                    result = self.runtime(model)
                self.assertEqual(len(calls), 2)
                self.assertEqual(result['status'], 'success')
                report = result['output_object']
                self.assertEqual(len(report['facts']), 1)
                self.assertFalse(report['issues'])
                self.assertTrue(report['material_coverage']['interrupted'])
                self.assertEqual(report['material_coverage']['stop_reason'], stop)
                self.assertEqual(derive(report, status='success')['state'], 'incomplete')

    def test_format_repair_changed_malformed_output_stops_after_one_replacement(self):
        self.add_rows('procedure', 1)
        draft = self.valid_report()
        draft['issues'] = [self.issue(), dict(problem='格式不合格')]
        result, seen = self.repair_runtime(json.dumps(draft), replacement='另一份格式损坏稿')
        self.assertEqual(len(seen), 3)
        steps = result['trace']['steps']
        self.assertFalse(any(s.get('tool') == 'tool_loop_finalize' for s in steps))
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
        self.assertEqual([i['issue_id'] for i in result['output_object']['issues']], ['I1'])
        self.assertEqual(result['output_object']['report_degradation']['reason'], 'report_format_invalid')
        self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_mixed_format_and_source_rejections_keep_the_existing_request(self):
        self.add_rows('procedure', 1)
        draft = self.valid_report()
        draft['facts'][0]['record_refs'] = [dict(source_ref='fake-source')]
        draft['issues'] = [dict(problem='格式不合格')]
        result, seen = self.repair_runtime(json.dumps(draft))
        messages, tools, options = seen[2]
        self.assertTrue(tools)
        self.assertNotIn('response_format', options)
        diagnostic = json.loads(messages[-1]['content'])
        self.assertIn(dict(path='issues[0]', reason='issue_shape_invalid'), diagnostic['errors'])
        self.assertTrue(any(e['path'] == 'facts[0]' for e in diagnostic['errors']))
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')

    def test_unreadable_pending_does_not_block_format_repair(self):
        from app.services.material_blocks.skill_input import RecordSkillInput
        self.add_rows('procedure', 1)
        with patch.object(RecordSkillInput, 'findings_closeout_pending', return_value=(1, 0, None)):
            result, seen = self.repair_runtime('格式损坏稿')
        self.assertEqual(seen[2][1], [])
        self.assertEqual(seen[2][2].get('response_format'), {'type': 'json_object'})
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')

    def test_ledger_and_non_ledger_repair_templates_on_direct_delivery(self):
        from tests.unit.test_patient_record_material_blocks import plan, declaration
        self.add_rows('procedure', 1)
        for mode in ('medication_entries', 'not_applicable'):
            for malformed in (False, True):
                with self.subTest(mode=mode, malformed=malformed):
                    draft = self.valid_report()
                    draft['issues'] = [self.issue()]
                    if mode == 'not_applicable':
                        draft.pop('ledger')
                    good = json.dumps(draft)
                    seen = []
                    def model(messages, tools, **kwargs):
                        seen.append((copy.deepcopy(messages), bool(tools), kwargs))
                        return dict(content='## 报告\n- 检查发现' if malformed and len(seen) == 1 else good,
                                    finish_reason='stop')
                    blocks = [declaration('record.procedures')]
                    if mode == 'medication_entries':
                        blocks.append(declaration('record.medications'))
                    materials = plan(blocks, ledger_mode=mode)
                    with patch.object(s3, 'plan', return_value=materials):
                        result = self.runtime(model, medication_tool=mode == 'medication_entries')
                    self.assertEqual(len(seen), 2 if malformed else 1)
                    self.assertTrue(seen[0][1])
                    self.assertNotIn('response_format', seen[0][2])
                    if malformed:
                        messages, tools, options = seen[1]
                        self.assertFalse(tools)
                        self.assertEqual(options.get('response_format'), {'type': 'json_object'})
                        correction = json.loads(messages[-1]['content'])
                        shape = correction['report_shape']
                        self.assertEqual(set(shape), set(draft))
                        self.assertEqual(shape['encounter_ref'], draft['encounter_ref'])
                        self.assertTrue(all(v == [] for k, v in shape.items() if k != 'encounter_ref'))
                    self.assertFalse(result['output_object']['material_coverage']['interrupted'])
                    expected = 'complete' if mode == 'not_applicable' else 'coverage_unknown'
                    self.assertEqual(derive(result['output_object'], status=result['status'])['state'], expected)

    def test_repair_runs_local_source_and_literal_checks(self):
        self.add_rows('procedure', 2)
        draft = self.valid_report()
        draft['facts'][0]['assertion'] = '与送达原文不同'
        draft['facts'].append(dict(fact_id='forged', dimension='other', record_refs=[dict(source_ref='made-up')]))
        draft['issues'] = [self.issue(), self.issue('forged')]
        result, seen = self.repair_runtime('格式损坏稿', replacement=json.dumps(draft))
        self.assertEqual(len(seen), 3)
        self.assertEqual(seen[2][1], [])
        report = result['output_object']
        self.assertEqual([f['fact_id'] for f in report['facts']], ['f'])
        self.assertEqual(report['facts'][0]['model_text_status'], 'unverified')
        self.assertEqual(report['facts'][0]['assertion'], self.sources['record-procedure-0']['excerpt'])
        self.assertEqual([i['issue_id'] for i in report['issues']], ['I1'])
        self.assertIn('patient_record_model_text_unverified', result['warnings'])

    def test_repair_empty_shell_does_not_complete(self):
        self.add_rows('procedure', 1)
        result, seen = self.repair_runtime('格式损坏稿', replacement=json.dumps(self.empty_report()))
        self.assertEqual(len(seen), 3)
        self.assertEqual(seen[2][1], [])
        self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_valid_format_repair_still_runs_normal_review_and_challenge(self):
        from app.services import deep_agent_tool_runtime_service as runtime
        from app.services.consistency_review_service import PROMPT
        self.add_rows('procedure', 1)
        draft = self.valid_report()
        draft['issues'] = [self.issue()]
        rule = '合成对象不列为检查问题。'
        good = json.dumps(draft)
        seen = []
        real_run = runtime.run_tool_runtime_agent
        def run(**kwargs):
            kwargs['version_meta']['logic_notes'] = rule
            return real_run(**kwargs)
        def model(messages, tools, **kwargs):
            seen.append((copy.deepcopy(messages), bool(tools), kwargs))
            if len(seen) == 1:
                return dict(content='## 初稿', finish_reason='stop')
            if len(seen) == 2:
                return dict(content=good, finish_reason='stop')
            if len(seen) == 3:
                self.assertEqual(messages[0]['content'], PROMPT)
                saved = json.loads(messages[-1]['content'])['saved_items']
                self.assertEqual([item['key'] for item in saved], ['I1'])
                return dict(content=json.dumps(dict(items=[dict(key='I1', rule_conclusion='不列为问题',
                    deciding_rule=rule, why='检查规则明确排除')])), finish_reason='stop')
            revised = {**draft, 'issues': []}
            return dict(content=json.dumps(revised), finish_reason='stop')
        with patch.object(runtime, 'run_tool_runtime_agent', side_effect=run):
            result = self.runtime(model)
        self.assertEqual(len(seen), 4)
        self.assertEqual(seen[1][2].get('response_format'), {'type': 'json_object'})
        self.assertTrue(seen[3][1])
        self.assertNotIn('response_format', seen[3][2])
        self.assertEqual(seen[3][0][-2], dict(role='assistant', content=good))
        self.assertFalse(result['output_object']['issues'])
        self.assertEqual([s['contradictions'] for s in result['trace']['steps']
                          if s.get('tool') == 'consistency_review'], [1])

    def test_failed_format_repair_reviews_saved_issue_without_another_submission(self):
        from app.services import deep_agent_tool_runtime_service as runtime
        from app.services.consistency_review_service import PROMPT
        self.add_rows('procedure', 1)
        draft = self.valid_report()
        draft['issues'] = [self.issue(), dict(problem='格式不合格')]
        rule = '合成对象不列为检查问题。'
        calls = []
        real_run = runtime.run_tool_runtime_agent

        def run(**kwargs):
            kwargs['version_meta']['logic_notes'] = rule
            return real_run(**kwargs)

        def model(messages, tools, **kwargs):
            calls.append(messages[0]['content'] == PROMPT)
            if calls[-1]:
                return dict(content=json.dumps(dict(items=[dict(key='I1', rule_conclusion='不列为问题',
                    deciding_rule=rule, why='检查规则明确排除')])), finish_reason='stop')
            content = json.dumps(draft) if len(calls) == 1 else '## 再次提交损坏稿'
            return dict(content=content, finish_reason='stop')

        with patch.object(runtime, 'run_tool_runtime_agent', side_effect=run):
            result = self.runtime(model)
        self.assertEqual(calls, [False, False, True])
        self.assertFalse(any(s.get('tool') == 'consistency_review_challenge' for s in result['trace']['steps']))
        self.assertEqual([s['kept_after_challenge'] for s in result['trace']['steps']
                          if s.get('tool') == 'consistency_review'], [1])
        self.assertEqual(result['output_object']['report_degradation']['reason'], 'report_format_invalid')

    def test_readable_pending_keeps_existing_repair_round_allowance(self):
        from app.services.material_blocks.skill_input import RecordSkillInput
        self.add_rows('procedure', 1)
        seen=[]
        def model(messages, tools, **kwargs):
            seen.append(copy.deepcopy(messages))
            if len(seen) == 1:
                return dict(tool_calls=[dict(id='r', type='function', function=dict(
                    name='patient_record_read_original', arguments='{"page_no":1}'))])
            # Each rejected draft differs, so every repair round is still used.
            return dict(content=f'格式损坏稿{len(seen)}', finish_reason='stop')
        with patch.object(RecordSkillInput, 'findings_closeout_pending',
                return_value=(1, 1, {'page_no': 2, 'unit_id': 'unread'})):
            result = self.runtime(model, steps=2)
        self.assertEqual(len(seen), 7)  # existing round_idx < max_steps + 4
        self.assertEqual(sum(s.get('tool') == 'patient_record_report_repair'
            for s in result['trace']['steps']), 5)
        self.assertEqual(result['status'], 'success')
        self.assertTrue(result['output_object']['material_coverage']['interrupted'])
        self.assertEqual(result['output_object']['material_coverage']['stop_reason'], 'max_rounds')
        self.assertEqual(derive(result['output_object'], status='success')['state'], 'incomplete')

    def test_same_rejected_output_stops_repair_on_second_return(self):
        self.add_rows('procedure', 1)
        seen=[]
        bad = self.valid_report(); bad.pop('facts')
        def model(messages, tools, **kwargs):
            seen.append(copy.deepcopy(messages))
            if len(seen) == 1:
                return dict(tool_calls=[dict(id='r', type='function', function=dict(
                    name='patient_record_read_original', arguments='{"page_no":1}'))])
            # Same object each time; key order and spacing differ after the first.
            text = json.dumps(bad) if len(seen) == 2 else json.dumps(dict(reversed(list(bad.items()))), indent=1)
            return dict(content=text, finish_reason='stop')
        result = self.runtime(model, steps=2)
        self.assertEqual(len(seen), 3)
        steps = result['trace']['steps']
        self.assertEqual(sum(s.get('tool') == 'patient_record_report_repair' for s in steps), 1)
        stopped = [s for s in steps if s.get('tool') == 'patient_record_report_repair_stopped']
        self.assertEqual([s['reason'] for s in stopped], ['report_repeated_invalid'])
        self.assertEqual(result['status'], 'success')
        report = result['output_object']
        self.assertTrue(report['material_coverage']['interrupted'])
        self.assertEqual(report['material_coverage']['stop_reason'], 'report_repeated_invalid')
        self.assertEqual(report['report_degradation']['reason'], 'report_format_invalid')
        self.assertIn('原样交回', result['output'])
        self.assertEqual(derive(report, status='success')['state'], 'incomplete')

    def test_unknown_top_level_fields_pass_without_repair_round(self):
        self.add_rows('procedure', 1)
        draft = self.valid_report()
        draft.update(manual_required=False, not_checked=[], no_concern=[])
        result, seen = self.repair_runtime(json.dumps(draft))
        self.assertEqual(len(seen), 2)
        self.assertFalse(any(s.get('tool') == 'patient_record_report_repair' for s in result['trace']['steps']))
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
        audit = [s for s in result['trace']['steps'] if s.get('step') == 'patient_record_result_contract'][-1]
        self.assertEqual(sorted(audit['dropped_report_fields']), ['manual_required', 'no_concern', 'not_checked'])

    def test_cancel_between_rejected_candidate_and_repair_does_not_send_again(self):
        from app.services.material_blocks.skill_input import RecordSkillInput
        self.add_rows('procedure', 1)
        draft = self.valid_report(); draft['issues'] = [dict(problem='格式不合格')]
        raw = json.dumps(draft); state=dict(cancelled=False); calls=[]
        real_finish = RecordSkillInput.finish
        def finish(reader, value, **kwargs):
            result = real_finish(reader, value, **kwargs)
            if value == raw: state['cancelled'] = True
            return result
        def model(messages, tools, **kwargs):
            calls.append(copy.deepcopy(messages))
            if len(calls) == 1:
                return dict(tool_calls=[dict(id='r', type='function', function=dict(
                    name='patient_record_read_original', arguments='{"page_no":1}'))])
            return dict(content=raw, finish_reason='stop')
        with patch.object(RecordSkillInput, 'finish', autospec=True, side_effect=finish), patch(
                'app.services.deep_agent_tool_runtime_service._general_run_cancel_requested',
                side_effect=lambda *a:state['cancelled']):
            result = self.runtime(model)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(len(result['output_object']['facts']), 1)
        self.assertFalse(result['output_object']['issues'])
        self.assertTrue(result['output_object']['material_coverage']['interrupted'])

    def test_terminal_bad_or_empty_closing_preserves_p3_peer_and_manual_finding(self):
        from tests.unit.test_patient_record_material_blocks import plan, declaration
        self.add_rows('procedure', 1)
        for label in ('用药对象甲', '收费对象甲', '检验对象甲'):
            for failure in (None, 'TimeoutError', 'finalize_empty_output'):
                with self.subTest(label=label, failure=failure):
                    reader = self.make(plan([declaration('record.procedures')]), findings_enabled=True)
                    reader.input_sent([reader.message()])
                    source = self.sources['record-procedure-0']
                    saved = reader.record_finding(dict(label=label, status='supported',
                        source_ref=source['source_ref'], quote=source['excerpt']))
                    self.assertTrue(saved['ok'])
                    draft = self.valid_report()
                    draft['issues'] = [dict(problem='被拒格式项')]
                    intermediate = reader.finish(draft)
                    self.assertTrue(intermediate['repair_required'])
                    self.assertFalse(intermediate['output_object']['issues'])
                    terminal = reader.finish('坏稿' if failure is None else '', bounded=True,
                        terminal=True, stop_reason='max_rounds', failure_reason=failure)
                    report = terminal['output_object']
                    self.assertEqual(len(report['facts']), 2)
                    self.assertTrue(all(f['record_evidence_status'] == 'verified' for f in report['facts']))
                    self.assertEqual(sum(f.get('finding_label') == label for f in report['facts']), 1)
                    self.assertFalse(report['issues'])
                    self.assertEqual(report['report_degradation']['reason'], failure or 'report_format_invalid')
                    self.assertEqual(derive(report, status=terminal['status'])['state'], 'incomplete')

    def test_runtime_empty_or_failed_closing_stops_without_retry_and_names_failure(self):
        self.add_rows('procedure', 1)
        for failure in (None, TimeoutError):
            with self.subTest(failure=failure):
                calls = []
                def model(messages, tools, **kwargs):
                    calls.append((copy.deepcopy(messages), bool(tools)))
                    if tools:
                        return dict(tool_calls=[dict(id='r', type='function', function=dict(
                            name='patient_record_read_original', arguments='{"page_no":1}'))])
                    if failure:
                        raise failure('synthetic closing failure')
                    return dict(content='', finish_reason='stop')
                result = self.runtime(model, steps=1)
                self.assertEqual(len(calls), 2)
                closing = next(s for s in result['trace']['steps'] if s.get('tool') == 'tool_loop_finalize')
                expected = 'TimeoutError' if failure else 'finalize_empty_output'
                self.assertEqual(closing['failure'], expected)
                self.assertEqual(result['output_object']['report_degradation']['reason'], expected)
                self.assertFalse(result['output_object']['issues'])
                self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')


class RecordReportCancellationWireTests(unittest.TestCase):
    """Only HTTP is synthetic; request construction, admission and review are real."""
    setUp = helpers.RecordSkillInputTests.setUp
    dispatch = helpers.RecordSkillInputTests.dispatch
    add_rows = helpers.RecordSkillInputTests.add_rows
    empty_report = helpers.RecordSkillInputTests.empty_report
    runtime = s3.S3BudgetReportTests.runtime
    valid_report = RecordReportRepairStateTests.valid_report
    observations = []

    def test_json_object_rejection_or_truncation_does_not_retry_or_finalize(self):
        self.add_rows('procedure', 1)
        config = SimpleNamespace(llm_enabled=True, llm_mock_mode=False, llm_api_key='offline-stub',
            model_registry_enabled='false', llm_temperature=0, llm_top_p=1, llm_max_tokens=8192,
            llm_reasoning_split=True, llm_retry_attempts=2, llm_retry_backoff_seconds=0,
            llm_timeout_seconds=120)
        for failure in ('response_format_rejected', 'report_output_truncated', 'provider_error'):
            with self.subTest(failure=failure):
                def normal_response(payload, index):
                    if index == 1:
                        self.assertNotIn('response_format', payload)
                        return dict(content='## 初稿'), 'stop'
                    self.assertEqual(index, 2)
                    self.assertNotIn('tools', payload)
                    self.assertNotIn('tool_choice', payload)
                    self.assertEqual(payload.get('response_format'), {'type': 'json_object'})
                    if failure == 'response_format_rejected':
                        return httpx.Response(400, json=dict(error=dict(param='response_format',
                            code='unsupported_parameter')))
                    if failure == 'provider_error':
                        return httpx.Response(500)
                    return dict(content='{"facts": ['), 'length'
                with _review_http_wire(self, config, normal_response, lambda: False, lambda: None,
                        window=None, before_review=None) as (wire, call):
                    result = self.runtime(call)
                self.assertEqual(wire['state']['normal_wire'], 2)
                self.assertEqual(wire['audit_calls'], 2)
                self.assertFalse(any(s.get('tool') == 'tool_loop_finalize' for s in result['trace']['steps']))
                self.assertEqual(result['output_object']['report_degradation']['reason'], failure)
                self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_review_call_adds_stop_only_for_legacy_report(self):
        import ast
        from pathlib import Path
        from app.services import deep_agent_tool_runtime_service as runtime
        tree = ast.parse(Path(runtime.__file__).read_text())
        function = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_review_call')
        code = compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])),
                       runtime.__file__, 'exec')
        from contextlib import nullcontext
        for label in ('用药对象甲', '收费对象甲', '检验对象甲'):
            for record, items, decision in ((object(), None, False), (None, None, False),
                                             (object(), object(), False), (object(), None, True)):
                with self.subTest(label=label, record=record is not None, items=items is not None, decision=decision):
                    calls = []
                    env = dict(loop_budget=SimpleNamespace(activate=nullcontext), record_input=record,
                        items_contract=items, decision_rule_active=decision, host_conn=object(), run_id='run',
                        llm_source_context={'source_kind': 'general_run'}, review_kwargs={'model': label},
                        _general_run_cancel_requested=lambda conn, run_id: True,
                        _call_llm_with_tools=lambda *args, **kwargs: calls.append((args, kwargs)))
                    exec(code, env)
                    env['_review_call']([{'role': 'user', 'content': label}])
                    expected = dict(source_context={'source_kind': 'general_run'}, max_tokens=3000, model=label)
                    kwargs = calls[0][1]
                    if record is not None and items is None and not decision:
                        self.assertTrue(kwargs.pop('should_stop')())
                    self.assertEqual(kwargs, expected)

    def cancel_wire(self, path, window):
        from app.services import deep_agent_tool_runtime_service as runtime
        from app.services.material_blocks.skill_input import RecordSkillInput
        self.add_rows('procedure', 1)
        draft = self.valid_report()
        count = 13 if window == 'between_chunks' else 1
        draft['issues'] = [dict(issue_id=f'I{i+1}', problem='合成对象需核对', trigger='合成范围',
            reasoning='按合成规则检查', recommendation='人工查看', fact_ids=['f'], basis_refs=[])
            for i in range(count)]
        owner = dict(cancelled=False)
        normalized = []
        real_run, real_finish = runtime.run_tool_runtime_agent, RecordSkillInput.finish
        config = SimpleNamespace(llm_enabled=True, llm_mock_mode=False, llm_api_key='offline-stub',
            model_registry_enabled='false', llm_temperature=0, llm_top_p=1, llm_max_tokens=8192,
            llm_reasoning_split=True, llm_retry_attempts=1, llm_retry_backoff_seconds=0,
            llm_timeout_seconds=120)

        def finish(reader, value, **kwargs):
            result = real_finish(reader, value, **kwargs)
            if value == json.dumps(draft):
                report = result['output_object']
                self.assertEqual(len(report['issues']), count, result['audit'])
                self.assertFalse(any(r['reason'] == 'issue_shape_invalid' for r in result['audit']['rejections']))
                self.assertEqual(len(report['facts']), 1)
                self.assertEqual(report['facts'][0]['record_evidence_status'], 'verified')
                for ref in report['facts'][0]['record_refs']:
                    self.assertTrue(reader.delivery.allows(ref['source_ref'], start=ref['start'], end=ref['end']))
                normalized.append(dict(issues=len(report['issues']), verified_facts=1, delivered=True))
            return result

        def before_review(saved, callbacks):
            self.assertTrue(normalized, 'must validate a legal delivered report before review')
            self.assertEqual(len(saved), (12 if callbacks == 0 else 1) if window == 'between_chunks' else 1)

        def normal_response(payload, index):
            if index == 1:
                return dict(content='', tool_calls=[dict(index=0, id='read', type='function',
                    function=dict(name='patient_record_read_original', arguments='{"page_no":1}'))]), 'tool_calls'
            return dict(content=json.dumps(draft)), 'stop'

        def run(**kwargs):
            kwargs['version_meta']['logic_notes'] = '合成对象需核对，不能忽略。'
            return real_run(**kwargs)

        with ExitStack() as stack:
            stack.enter_context(patch.object(RecordSkillInput, 'finish', autospec=True, side_effect=finish))
            stack.enter_context(patch.object(runtime, 'run_tool_runtime_agent', side_effect=run))
            stack.enter_context(patch.object(runtime, '_general_run_cancel_requested',
                                       side_effect=lambda *args: owner['cancelled']))
            wire, call = stack.enter_context(_review_http_wire(self, config, normal_response,
                lambda: owner['cancelled'], lambda: owner.update(cancelled=True),
                window=window, before_review=before_review))
            result = self.runtime(call, steps=1 if path == 'settle' else 7)
        state, wires, targets = wire['state'], wire['wire'], wire['targets']
        observation = dict(path=path, window=window, **state, status=result['status'],
            facts=len(result.get('output_object', {}).get('facts', [])),
            issues=len(result.get('output_object', {}).get('issues', [])), wire=wires,
            reservations=wire['reservations'], budget_owner_count=wire['budget_owner_count'],
            audit_calls=wire['audit_calls'], audit_prompt_tokens=wire['audit_prompt_tokens'],
            normalized_reports=normalized,
            targets=[dict(task_name=t.task_name, source_context=t.source_context, exact_route=t.exact_route,
                          thinking_mode=t.qwen36_thinking_mode, thinking_source=t.qwen36_thinking_source)
                     for t in targets])
        self.observations.append(observation)
        self.last_runtime_result = result
        self.assertEqual(state['normal_wire'], 2)
        self.assertGreaterEqual(state['review_callbacks'], 1)
        self.assertEqual(len({id(t.source_context) for t in targets}), len(targets))
        self.assertEqual(state['review_wire'], 0 if window == 'before_first' else 1)
        self.assertEqual(state['wire_after_cancel'], 0)
        self.assertEqual(wire['budget_owner_count'], 1)
        self.assertEqual(wire['audit_calls'], len(wires))
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(len(result['output_object']['facts']), 1)
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
        self.assertTrue(result['output_object']['material_coverage']['interrupted'])
        self.assertEqual(result['output_object']['material_coverage']['stop_reason'], 'cancelled')
        return result


for _path in ('challenge', 'settle'):
    for _window in ('before_first', 'between_chunks', 'last_chunk', 'before_retry'):
        def _case(self, path=_path, window=_window):
            self.cancel_wire(path, window)
        setattr(RecordReportCancellationWireTests, f'test_{_path}_cancel_{_window}', _case)


if __name__ == '__main__':
    unittest.main()
