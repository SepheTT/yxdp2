from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.services.runtime_limits import (
    QWEN_CAPACITY, capacity_limits, validate_capacity, derive_budget, apply_budget,
    admit_target_payload, completion_summary, text_coverage, workflow_seconds,
)
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
from app.services.material_blocks.run_budget import estimate_tokens


class RuntimeLimitsTests(unittest.TestCase):
    def test_cal3_counts_the_complete_tool_request_and_survives_object_derivation(self):
        from hashlib import sha256
        from math import ceil
        from app.llm.request_options import tool_chat_payload
        from app.services.material_blocks import run_budget

        from tests.unit.test_packet_v2_capacity import approved

        template = 'frozen fixture template'
        capacity = approved(effective=100000, output=16384)
        capacity['packet_v2']['chat_template_identity'] = template
        resolved = SimpleNamespace(task_name='patient_record_skill_run', model_name='qwen3.6-35b-a3b',
            model_id=run_budget._CAL3_MODEL_ID, api_base_fingerprint=run_budget._CAL3_ENDPOINT,
            config_version=279, model_capacity=capacity)
        target = SimpleNamespace(model_name=resolved.model_name, resolved=resolved,
            qwen36_thinking_mode='disabled')
        settings = SimpleNamespace(llm_temperature=.2, llm_top_p=.9, llm_max_tokens=16500,
            llm_reasoning_split=True)
        loop = ToolLoopBudget(settings)
        frozen = derive_budget(capacity_limits(target), route='record', checks=[])
        digest = sha256(template.encode()).hexdigest()
        with patch.object(run_budget, '_CAL3_TEMPLATE_SHA', digest):
            frozen.update(model_name=resolved.model_name, model_id=resolved.model_id,
                config_version=resolved.config_version, estimate_policy=run_budget.target_estimate_policy(target))
            self.assertEqual(frozen['estimate_policy'], run_budget.CAL3_ESTIMATE)
            apply_budget(loop, frozen, objects=3)
            for key in ('model_name', 'model_id', 'config_version', 'estimate_policy'):
                self.assertEqual(loop.frozen_limits[key], frozen[key])
            messages = [dict(role='user', content='漢𠀀あ한 １２ 42 😀\n')]
            tools = [dict(type='function', function=dict(name='look_up', description='資料1'))]
            actual = tool_chat_payload(messages, tools, model_name=resolved.model_name,
                thinking_mode='disabled', settings=settings)
            actual['max_tokens'] = loop.max_output
            self.assertEqual(loop.payload(messages, tools, {}), actual)
            chars = len(json.dumps(actual, ensure_ascii=False))
            digits = sum(c in '0123456789' for c in json.dumps(actual, ensure_ascii=False))
            h = 6
            expected = ceil(.768178 * h + .281042 * (chars - h - digits) + 1.363917 * digits) + 562
            with loop.activate():
                loop.max_input = expected
                info = admit_target_payload(target, actual)['input_estimate']
                self.assertEqual((info['H'], info['O'], info['D'], info['estimated_prompt_tokens']),
                                 (h, chars - h - digits, digits, expected))
                loop.max_input -= 1
                with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'input_cap'):
                    admit_target_payload(target, actual)
                loop.max_input = frozen['S']
                override = {**actual, 'chat_template_kwargs': {'enable_thinking': False, 'extra': True}}
                with self.assertRaises(ToolLoopBudgetExceeded) as caught:
                    admit_target_payload(target, override)
                self.assertEqual(caught.exception.reason, 'estimate_policy_drift')
                self.assertEqual(loop.estimate_policy, run_budget.CAL3_ESTIMATE)
            for field, value in (('model_name', 'different'), ('config_version', 280),
                    ('api_base_fingerprint', 'new'), ('model_id', 'new'),
                    ('model_capacity', {'packet_v2': {'chat_template_identity': 'new'}})):
                other = SimpleNamespace(**{**vars(resolved), field: value})
                self.assertEqual(run_budget.target_estimate_policy(other, thinking_mode='disabled'),
                    run_budget.LEGACY_ESTIMATE)

    def test_template_drift_after_material_budget_freeze_stops_before_transport(self):
        from contextlib import nullcontext
        from dataclasses import replace
        from hashlib import sha256
        from app.core.config import get_settings
        from app.llm.request_options import tool_chat_payload
        from app.services.general_task_service import _call_llm_with_tools
        from app.services.material_blocks import run_budget
        from tests.unit.test_packet_v2_capacity import approved

        template = 'frozen fixture template'
        capacity = approved(effective=100000, output=16384)
        capacity['packet_v2']['chat_template_identity'] = template
        resolved = SimpleNamespace(task_name='patient_record_skill_run', model_name='qwen3.6-35b-a3b',
            model_id=run_budget._CAL3_MODEL_ID, api_base_fingerprint=run_budget._CAL3_ENDPOINT,
            config_version=279, model_capacity=capacity)
        target = SimpleNamespace(model_name=resolved.model_name, resolved=resolved,
            qwen36_thinking_mode='disabled', qwen36_thinking_source='patient_record_required')
        settings = replace(get_settings(), llm_enabled=True, llm_mock_mode=False)
        messages = [dict(role='user', content='核查记录 0123')]
        payload = tool_chat_payload(messages, [], model_name=target.model_name,
                                    thinking_mode='disabled', settings=settings)
        with patch.object(run_budget, '_CAL3_TEMPLATE_SHA', sha256(template.encode()).hexdigest()):
            frozen = derive_budget(capacity_limits(target), route='record', checks=[])
            frozen.update(estimate_policy=run_budget.target_estimate_policy(target))
            self.assertEqual(frozen['estimate_policy'], run_budget.CAL3_ESTIMATE)
            material = run_budget.RunBudget(estimate_policy=frozen['estimate_policy'], clock=lambda: 0)
            material.reserve(payload, outer=True)
            loop = ToolLoopBudget(settings, clock=lambda: 0)
            apply_budget(loop, frozen)
            loop.reserve_attempt(payload)
            snapshot = deepcopy(material.snapshot())
            state = deepcopy((loop.frozen_limits, loop.last_request, loop.attempts, loop.total_input))
            capacity['packet_v2']['chat_template_identity'] = 'changed template'

            owners = (
                ('both', loop.activate(), run_budget.budget_scope(material), frozen),
                ('material', nullcontext(), run_budget.budget_scope(material), None),
                ('snapshot', nullcontext(), nullcontext(), frozen),
            )
            for owner, loop_scope, material_scope, snapshot_limits in owners:
                with self.subTest(owner=owner), loop_scope, material_scope, (
                    patch('app.services.general_task_service.get_settings', return_value=settings)
                ), patch('app.services.patient_record_models.skill_run_target', return_value=target), (
                    patch('app.services.runtime_limits.target_run_limits', return_value=snapshot_limits)
                ), patch('app.services.general_task_service.guarded_post') as send:
                    with self.assertRaisesRegex(ToolLoopBudgetExceeded, '重新发起') as caught:
                        _call_llm_with_tools(messages, [], patient_record_run_id='fixture')
                    self.assertEqual(caught.exception.reason, 'estimate_policy_drift')
                    send.assert_not_called()
                    self.assertEqual(material.snapshot(), snapshot)
                    self.assertEqual(loop.estimate_policy, run_budget.CAL3_ESTIMATE)
                    self.assertEqual((loop.frozen_limits, loop.last_request, loop.attempts, loop.total_input), state)

    def test_unbounded_object_count_and_concurrency_are_clamped_by_budget(self):
        for n, q in ((0, 1), (61, 1), (84, 70), (10**400, 1), (10**400, 10**400)):
            with self.subTest(objects=n, concurrency=q):
                frozen=derive_budget(dict(S=100000,O=16384,capacity_source='fixture'),
                    route='record',checks=[],objects=n,concurrency=q)
                self.assertLessEqual(frozen['T'],432600)
                self.assertLessEqual(frozen['C'],300*derive_budget(dict(S=100000,O=16384,capacity_source='fixture'),route='record',checks=[])['C'])
                self.assertGreaterEqual(frozen['T'],1500)
                self.assertEqual(frozen['object_count'],n)

    def test_numbered_prose_never_declares_completion(self):
        from app.services.runtime_limits import declared_checks, expose_text_completion
        for field in ('logic_notes','clinical_intent'):
            version={field:'1. 搜索资料\n2、整理答复'}
            checks=declared_checks(version)
            self.assertEqual(checks,[])
            frozen=derive_budget(dict(S=100000,O=16384,capacity_source='fixture'),route='general',checks=checks)
            result=dict(output='这是普通答复',trace={})
            expose_text_completion(result,frozen)
            self.assertEqual(result['output'],'这是普通答复')
            self.assertNotIn('completion',result)
            self.assertNotIn('text_completion',result['trace'])
            self.assertEqual(frozen['C'],360000)

    def test_real_successful_long_loop_usage_has_no_new_cumulative_stop(self):
        # Read-only llm_call_audit, 8158113c-7f56-41a4-941c-a5f82ed282fd:
        # 40 attempts, all usage present, 1,160,286 prompt tokens, max 53,773.
        usage=(2068,4287,6445,6565,9123,11117,11237,13805,14025,15904,
            16124,18260,18480,21017,21237,23505,23725,25946,26166,28985,
            29205,31832,32052,34188,34408,36987,37112,39902,40027,42571,
            42696,44638,44763,47190,47315,49523,49648,52155,52280,53773)
        self.assertEqual(sum(usage),1160286)
        old=ToolLoopBudget(SimpleNamespace(),clock=lambda:0)
        new=ToolLoopBudget(SimpleNamespace(),clock=lambda:0)
        frozen=derive_budget(dict(S=100000,O=16384,capacity_source='fixture'),route='general',checks=[])
        apply_budget(new,frozen)
        self.assertIsNone(new.max_total_input)
        for tokens in usage:
            with patch('app.services.tool_loop_budget.estimate_tokens',return_value=tokens):
                for loop in (old,new):
                    self.assertIsNone(loop.stop_reason([],[],{}))
                    loop.reserve_attempt({})
        self.assertEqual(new.total_input,old.total_input)
        from app.services.runtime_limits import freeze_pool, reserve_pool
        with patch('app.core.database.execute') as execute:
            freeze_pool(None,'ordinary-loop',frozen)
            execute.assert_not_called()
        # A general child must not acquire a new cap from a workflow parent.
        with new.activate(), patch('app.core.database.get_conn') as get_conn:
            self.assertIsNone(reserve_pool(SimpleNamespace(source_context=dict(general_run_id='child')),{}))
            get_conn.assert_not_called()

    def test_explicit_cumulative_loop_still_uses_derived_limit(self):
        loop=ToolLoopBudget(SimpleNamespace())
        loop.max_total_input=360000
        frozen=derive_budget(dict(S=100000,O=None,capacity_source='fixture'),route='general',checks=[dict(check_id=str(i),label=str(i)) for i in range(10)])
        apply_budget(loop,frozen)
        self.assertEqual(loop.max_total_input,frozen['C'])

    def test_schema_ceiling_does_not_enlarge_legacy_material_budget(self):
        from app.services.material_blocks.run_budget import RunBudget, LIMITS
        declared=dict(max_prompt_tokens=2000000,max_total_prompt_tokens=12000000,
            max_run_seconds=432600,stop_supplement_seconds=432480)
        legacy=RunBudget(declared)
        for key in declared:
            self.assertEqual(legacy.limits[key],LIMITS[key])

    def test_missing_unknown_and_known_capacity(self):
        for target in (SimpleNamespace(), SimpleNamespace(resolved=None),
                       SimpleNamespace(model_capacity=None)):
            self.assertEqual(capacity_limits(target)['S'], 60000)
        known = capacity_limits(SimpleNamespace(resolved=SimpleNamespace(model_capacity=QWEN_CAPACITY)))
        self.assertEqual((known['S'], known['O']), (100000, 16384))
        self.assertLess(known['S'], 113242)
        self.assertLess(known['S'], QWEN_CAPACITY['accepted_input_tokens'])

    def test_unknown_new_pi_freeze_keeps_sixty_thousand_input_guard(self):
        target=SimpleNamespace(source_context=dict(_runtime_capacity=dict(S=60000,O=None,capacity_source='unknown')))
        payload=dict(messages=[dict(role='user',content='x'*120000)])
        with self.assertRaises(ToolLoopBudgetExceeded) as caught:
            admit_target_payload(target,payload)
        self.assertEqual(caught.exception.reason,'input_cap')

    def test_capacity_validation(self):
        for mutation in ({}, {**QWEN_CAPACITY,'effective_input_tokens':191240},
                         {**QWEN_CAPACITY,'output_tokens':0},
                         {**QWEN_CAPACITY,'output_tokens':True}):
            with self.assertRaises(ValueError): validate_capacity(mutation)

    def test_complete_request_input_below_equal_above(self):
        target = SimpleNamespace(model_capacity=QWEN_CAPACITY)
        payload = dict(messages=[dict(role='user',content='synthetic')], max_tokens=4000)
        measured = estimate_tokens(payload)
        loop = ToolLoopBudget(SimpleNamespace())
        for ceiling, allowed in ((measured+1, True),(measured, True),(measured-1, False)):
            loop.max_input = ceiling
            with loop.activate():
                if allowed: admit_target_payload(target, deepcopy(payload))
                else:
                    with self.assertRaises(ToolLoopBudgetExceeded) as caught:
                        admit_target_payload(target, deepcopy(payload))
                    self.assertEqual(caught.exception.reason, 'input_cap')

    def test_output_below_equal_above_model_capacity(self):
        target = SimpleNamespace(model_capacity=QWEN_CAPACITY)
        for requested, expected in ((16383,16383),(16384,16384),(16385,16384)):
            payload = dict(messages=[],max_tokens=requested)
            admit_target_payload(target,payload)
            self.assertEqual(payload['max_tokens'],expected)

    def test_cumulative_boundary_is_independent_of_single_capacity(self):
        loop = ToolLoopBudget(SimpleNamespace())
        payload = dict(messages=[])
        size = estimate_tokens(payload)
        loop.max_input = size
        loop.max_total_input = 2*size
        loop.reserve_attempt(payload)
        # Ordinary calls leave S for closing; the final call may spend it.
        with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'cumulative_input_cap'):
            loop.reserve_attempt(payload)
        loop.finalizing = True
        loop.reserve_attempt(payload)
        with self.assertRaises(ToolLoopBudgetExceeded) as caught: loop.reserve_attempt(payload)
        self.assertEqual(caught.exception.reason,'cumulative_input_cap')

    def test_check_object_scale_bounds_and_concurrency(self):
        cap = capacity_limits(SimpleNamespace(model_capacity=QWEN_CAPACITY))
        checks = [dict(check_id=str(i),label=str(i)) for i in range(28)]
        one = derive_budget(cap,route='record',checks=checks)
        four = derive_budget(cap,route='record',checks=checks,objects=4,concurrency=3)
        self.assertEqual(four['T'],2*one['item_seconds']+600)
        self.assertEqual(one['S'],four['S'])
        self.assertGreater(four['C'],one['C'])
        many = derive_budget(cap,route='record',checks=checks*100,objects=60)
        self.assertEqual(many['item_seconds'],7200)
        self.assertEqual(many['C'],60*derive_budget(cap,route='record',checks=checks*100)['C'])
        bigger_model = derive_budget({**cap,'S':180000},route='record',checks=checks)
        self.assertEqual(bigger_model['C'],one['C'])

    def test_packet_record_freezes_actual_objects_once_and_preserves_token_policy(self):
        from app.services.runtime_limits import freeze_packet_record_time_budget
        checks = [dict(check_id=f'c{i}',label=f'check {i}') for i in range(4)]
        base = derive_budget(dict(S=180000,O=16384,capacity_source='fixture'),
            route='record',checks=checks)
        base.update(packet_v2=True,concurrency=4,C=1000000,C_base=1000000,
            packet_capacity=dict(input_budget=180000),model_name='synthetic')
        snapshot = dict(_runtime_limits=base,preserved=dict(exact=True))
        row = dict(skill_version_snapshot_json=json.dumps(snapshot),options_json='{}')
        with patch('app.core.database.fetch_one',return_value=row), \
             patch('app.services.runtime_limits.execute') as save:
            frozen = freeze_packet_record_time_budget(MagicMock(),'run',objects=25)
        self.assertEqual((base['object_count'],base['T']), (1,1500))
        self.assertEqual((frozen['object_count'],frozen['T']), (25,6900))
        self.assertEqual(frozen['T_source'],'record_object_formula')
        for key in set(base)-{'object_count','T','item_seconds'}:
            self.assertEqual(frozen[key],base[key],key)
        sql, params = save.call_args.args[1:]
        self.assertIn('UPDATE general_runs SET skill_version_snapshot_json',sql)
        saved = json.loads(params[0])
        self.assertEqual(saved,dict(snapshot,_runtime_limits=frozen))
        # A smaller recovery enumeration or changed current policy cannot
        # rederive an already frozen run or grant it another time window.
        row['skill_version_snapshot_json'] = params[0]
        with patch('app.core.database.fetch_one',return_value=row), \
             patch('app.services.runtime_limits.execute') as save, \
             patch('app.services.runtime_limits.derive_budget',side_effect=AssertionError('refreeze')):
            self.assertEqual(freeze_packet_record_time_budget(None,'run',objects=1),frozen)
        save.assert_not_called()
        for objects in (None,1,25):
            loop = ToolLoopBudget(SimpleNamespace(),clock=lambda:0)
            apply_budget(loop,frozen,objects=objects)
            self.assertEqual((loop.max_seconds,loop.max_total_input),(6300,1000000))
            self.assertEqual(loop.frozen_limits['T'],frozen['T'])

    def test_packet_record_time_uses_frozen_concurrency_and_existing_ceiling(self):
        from app.services.runtime_limits import freeze_packet_record_time_budget
        checks = [dict(check_id=f'c{i}',label=f'check {i}') for i in range(4)]
        for objects, concurrency, expected in ((25,1,23100),(25,2,12300),(25,4,6900),
                                               (0,4,1500),(1000000,1,432600)):
            with self.subTest(objects=objects,concurrency=concurrency):
                base = derive_budget(dict(S=180000,O=16384,capacity_source='fixture'),
                    route='record',checks=checks)
                base.update(packet_v2=True,concurrency=concurrency)
                row = dict(skill_version_snapshot_json=json.dumps(dict(_runtime_limits=base)),options_json='{}')
                with patch('app.core.database.fetch_one',return_value=row), \
                     patch('app.services.runtime_limits.execute'):
                    frozen = freeze_packet_record_time_budget(None,'run',objects=objects)
                self.assertEqual(frozen['T'],expected)
                self.assertLessEqual(frozen['T'],432600)
                self.assertEqual(frozen['C'],base['C'])

    def test_packet_time_freeze_leaves_non_v2_and_formal_runs_unchanged(self):
        from app.services.runtime_limits import freeze_packet_record_time_budget
        base = derive_budget(dict(S=100000,O=16384,capacity_source='fixture'),route='record',checks=[])
        for packet, options in ((False,{}),(True,dict(_packet_parent_started_at='2026-01-01T00:00:00+00:00'))):
            frozen = {**base,**(dict(packet_v2=True,T_source='record_object_formula') if packet else {})}
            row = dict(skill_version_snapshot_json=json.dumps(dict(_runtime_limits=frozen)),options_json=json.dumps(options))
            with patch('app.core.database.fetch_one',return_value=row), \
                 patch('app.services.runtime_limits.execute') as save, \
                 patch('app.services.runtime_limits.derive_budget',side_effect=AssertionError('unexpected rescale')):
                self.assertEqual(freeze_packet_record_time_budget(None,'run',objects=25),frozen)
            save.assert_not_called()
        # An anchored v2 run without a formal denominator must finish freezing.
        frozen={**base,'packet_v2':True}
        options=dict(_packet_parent_started_at='2026-01-01T00:00:00+00:00')
        row=dict(skill_version_snapshot_json=json.dumps(dict(_runtime_limits=frozen)),options_json=json.dumps(options))
        with patch('app.core.database.fetch_one',return_value=row), \
             patch('app.services.runtime_limits.execute') as save:
            completed=freeze_packet_record_time_budget(None,'run',objects=25)
        self.assertEqual((completed['object_count'],completed['T'],completed['T_source']),
            (25,23100,'record_object_formula'))
        self.assertEqual(completed['C'],base['C'])
        self.assertEqual(json.loads(row['options_json']),options)
        save.assert_called_once()
        loop = ToolLoopBudget(SimpleNamespace(),clock=lambda:0)
        apply_budget(loop,base)
        self.assertEqual(loop.max_seconds,900)
        apply_budget(loop,base,objects=25)
        self.assertEqual((loop.max_seconds,loop.frozen_limits['T']),(22500,23100))

    def test_packet_preparation_and_judgement_share_the_original_clock_and_parent_deadline(self):
        from app.services.packet_capacity import PacketBudget
        now = [0]
        frozen = derive_budget(dict(S=180000,O=16384,capacity_source='fixture'),
            route='record',checks=[dict(check_id=f'c{i}',label=f'check {i}') for i in range(4)],
            objects=25,concurrency=4)
        frozen.update(packet_v2=True,T_source='record_object_formula')
        loop = ToolLoopBudget(SimpleNamespace(),clock=lambda:now[0])
        apply_budget(loop,frozen)
        narrative = PacketBudget(loop)
        now[0] = 1200  # Source/narrative preparation, beyond the old 900s cap.
        self.assertEqual(narrative.remaining(),5100)
        judgement = PacketBudget(narrative)
        self.assertEqual((judgement.started,judgement.remaining()),(0,5100))
        now[0] = 6300
        with self.assertRaises(ToolLoopBudgetExceeded) as stopped:
            judgement.admit(dict(messages=[]))
        self.assertEqual(stopped.exception.reason,'time_cap')
        from datetime import datetime, timedelta, timezone
        frozen['parent_deadline_at'] = (datetime.now(timezone.utc)+timedelta(seconds=30)).isoformat()
        apply_budget(loop,frozen)
        self.assertLessEqual(loop.max_seconds,30)

    def test_old_freeze_remains_and_record_input_follows_model(self):
        for capacity in (None,QWEN_CAPACITY,{**QWEN_CAPACITY,'effective_input_tokens':120000}):
            loop = ToolLoopBudget(SimpleNamespace())
            old = (loop.max_input,loop.max_seconds,loop.max_total_input)
            self.assertFalse(apply_budget(loop,None))
            self.assertEqual((loop.max_input,loop.max_seconds,loop.max_total_input),old)
            frozen=derive_budget(capacity_limits(SimpleNamespace(model_capacity=capacity)),route='record',checks=[])
            apply_budget(loop,frozen,objects=4)
            self.assertEqual(loop.max_input,60000 if capacity is None else capacity['effective_input_tokens'])
            self.assertGreaterEqual(loop.max_seconds,frozen['item_seconds'])

    def test_workflow_uses_critical_path_not_sum_of_parallel_nodes(self):
        node=lambda key,kind:dict(id=key,type=kind,config={})
        graph=dict(nodes=[node('start','start'),node('a','skill'),node('b','skill'),node('end','output')],
            edges=[dict(source='start',target='a'),dict(source='start',target='b'),
                   dict(source='a',target='end'),dict(source='b',target='end')])
        skills=dict(a=dict(item_seconds=1000),b=dict(item_seconds=2000))
        self.assertEqual(workflow_seconds(graph,skills,dict(start=30,output=30)),2060)

    def test_text_omission_does_not_claim_clinical_completion(self):
        checks=[dict(check_id='a',label='剂量'),dict(check_id='b',label='相互作用')]
        for reason in ('input_cap','cumulative_input_cap','time_cap'):
            c=text_coverage(checks,'1. 剂量：已交付原文，待人工核对',stop_reason=reason)
            self.assertEqual((c['expected'],c['submitted'],c['resolved'],c['missing']),(2,1,0,1))
            self.assertEqual([r['status'] for r in c['items']],['manual_required','not_checked'])
            self.assertNotIn(reason,c['items'][1]['reason'])

    def test_parent_deadline_is_shared_with_child_loop(self):
        from datetime import datetime, timedelta, timezone
        frozen=derive_budget(dict(S=100000,O=16384,capacity_source='fixture'),route='record',
            checks=[dict(check_id=str(i),label=str(i)) for i in range(28)])
        frozen['parent_deadline_at']=(datetime.now(timezone.utc)+timedelta(seconds=40)).isoformat()
        loop=ToolLoopBudget(SimpleNamespace())
        apply_budget(loop,frozen)
        self.assertLessEqual(loop.max_seconds,40)
        self.assertLessEqual(loop.reserve_seconds,loop.max_seconds)

    def test_pi_new_capacity_and_old_contract_are_independent(self):
        from app.services.agent_runtime_phase6_host_service import composable_parent_runtime_contract, _composable_parent_limits
        old=composable_parent_runtime_contract()
        new=composable_parent_runtime_contract(capacity_limits(SimpleNamespace(model_capacity=QWEN_CAPACITY)))
        self.assertEqual(_composable_parent_limits(dict(composable_parent_runtime_contract=old)),old)
        self.assertEqual(_composable_parent_limits(dict(composable_parent_runtime_contract=new)),new)
        self.assertEqual(old['max_single_model_input_bytes'],192000)
        self.assertEqual(new['model_capacity']['S'],100000)

    def test_three_stops_preserve_qualified_item_and_export_denominator(self):
        # Exercise the production accumulator/floor, not a forged output.
        from tests.unit.test_check_items_contract import CheckItemsTests
        from app.services.check_items_contract import COLUMNS
        from app.services.table_review_export_service import check_items_workbook_bytes
        from openpyxl import load_workbook
        for reason in ('input_cap','cumulative_input_cap','time_cap'):
            fixture=CheckItemsTests();fixture.setUp()
            try:
                self.assertTrue(fixture.acc.append(dict(start_row=0,columns=COLUMNS,rows=[fixture.row()]))['ok'])
                report=fixture.finish(reason=reason)['output_object']
                self.assertEqual(report['completion']['expected_pairs'],6)
                self.assertEqual(report['completion']['model_submitted_pairs'],1)
                self.assertEqual(report['completion']['host_missing_pairs'],5)
                self.assertEqual(report['items'][0]['completion_state'],'done')
                self.assertTrue(all(i['completion_state']=='not_checked' for i in report['items'][1:]))
                self.assertIn('已给出结论 1/6 项',completion_summary(report))
                book=load_workbook(BytesIO(check_items_workbook_bytes(report)))
                self.assertIn('未完成',book.worksheets[0]['A1'].value)
                self.assertIn('已给出结论 1/6 项',str(list(book.worksheets[0].values)))
            finally: fixture.doCleanups()

    def test_pi_whole_workflow_uses_the_same_graph_budget_and_existing_grant(self):
        from app.services.runtime_limits import workflow_tool_budget,freeze_workflow_limits
        node=lambda key,kind:dict(id=key,type=kind)
        graph=dict(nodes=[node('start','start'),node('judge','skill'),node('end','output')],
            edges=[dict(source='start',target='judge'),dict(source='judge',target='end')])
        base=derive_budget(dict(S=60000,O=None,capacity_source='unknown'),route='general',checks=[])
        with patch('app.core.database.fetch_one',return_value=dict(skill_version_id='v',input_schema_json='{}')), \
             patch('app.services.runtime_limits.freeze_version',return_value=base):
            workflow=freeze_workflow_limits(None,graph,dict(skills=dict(judge=dict(skill_version_id='v'))))
        child=workflow_tool_budget(base,workflow)
        self.assertEqual(child['workflow'],workflow)
        self.assertEqual(child['T'],workflow['T'])
        self.assertGreater(child['item_seconds'],base['item_seconds'])
        self.assertEqual(child['C'],workflow['C'])
        long=workflow_tool_budget(base,{**workflow,'T':20000})
        self.assertEqual(long['item_seconds'],7200)
        self.assertEqual((long['item_seconds']+120)*1000,7320000)

    def test_workflow_cost_counts_iterations_and_parallel_work(self):
        from app.services.runtime_limits import workflow_cumulative,parent_seconds
        skill=dict(id='judge',type='skill')
        graph=dict(nodes=[dict(id='iterate',type='iteration',config=dict(max_items=50,body=dict(nodes=[skill])))])
        self.assertEqual(workflow_cumulative(graph,dict(judge=dict(C=360000))),50*360000)
        # A 300-record batch pool covers every record's own cap; later records are not starved.
        big=dict(nodes=[dict(id='iterate',type='iteration',config=dict(max_items=300,body=dict(nodes=[skill])))])
        self.assertEqual(workflow_cumulative(big,dict(judge=dict(C=1080000))),300*1080000)
        self.assertEqual(parent_seconds(900,{}),900)
        self.assertEqual(parent_seconds(900,dict(_runtime_limits=dict(parent_deadline_at='2000-01-01T00:00:00+00:00'))),0)

    def test_table_ledger_success_does_not_hide_missing_checks(self):
        from app.services.runtime_limits import table_completion
        checks=[dict(check_id='a',label='甲检查'),dict(check_id='b',label='乙检查')]
        projection=dict(items=[dict(item_index=0,execution_status='success',
            result=dict(findings=[dict(check_label='甲检查',verdict='合理',gap_reasons=[])])),
            dict(item_index=1,execution_status='failed',error_code='cumulative_input_cap')])
        marker=dict(kind='user_table_review/v1',runtime_limits=dict(node=dict(checks=checks)))
        completion=table_completion(projection,marker)
        self.assertEqual((completion['expected'],completion['submitted'],completion['resolved'],completion['missing']),(4,1,1,3))
        self.assertEqual([r['status'] for r in completion['items']],['done','not_checked','not_checked','not_checked'])
        self.assertIn('已给出结论 1/4 项',completion['notice'])
        self.assertIn('本次检查已达到使用限额',completion['notice'])

    def test_manual_items_count_as_delivered_and_show_the_platform_reason(self):
        from app.services.runtime_limits import table_completion, completion_summary
        def item(check, code, gaps=(), review=()):
            return dict(object_id='o', check_id=check, check_label=check, conclusion_code=code,
                gap_reasons=list(gaps), review_reasons=list(review), reason='【未见可疑】模型原话')
        report = dict(items=[item('疗程', 'no_concern'),
            item('联用', 'manual_required', ['reference_tool_basis_missing'], ['本项缺少所需参考资料工具回执的引用']),
            item('人群', 'manual_required', ['manual_required'])])
        projection = dict(items=[dict(item_index=i, result=dict(check_items_report=report)) for i in range(2)])
        completion = table_completion(projection, dict(kind='user_table_review/v1'))
        self.assertEqual((completion['status'], completion['resolved'], completion['submitted']), ('complete', 2, 6))
        self.assertEqual(completion['notice'], '已给出结论 6/6 项（已核对 2，需人工 4）。需人工：'
            '联用 2 项——本项缺少所需参考资料工具回执的引用；人群 2 项——需要人工核对，原因见该项')
        self.assertNotIn('模型原话', completion_summary(report))

    def test_text_completion_preserves_the_evidence_floor_and_omissions(self):
        from app.services.runtime_limits import expose_text_completion
        result=dict(output='甲检查：待人工核对',output_object=dict(schema_version='evidence_floor/v1',findings=[]))
        floor=deepcopy(result['output_object'])
        output=expose_text_completion(result,dict(checks=[dict(check_id='a',label='甲检查'),dict(check_id='b',label='乙检查')]),reason='time_cap')
        self.assertEqual(output['output_object'],floor)
        self.assertEqual(output['completion']['missing'],1)
        self.assertIn('声明 2 项，交付 1 项',output['output'])
        self.assertIn('乙检查：本次检查时间已用完',output['output'])



class CapacityMigrationTests(unittest.TestCase):
    def test_old_schema_seed_idempotence_and_no_reader_lock_pileup(self):
        import uuid
        from sqlalchemy import event, text
        from app.core.database import get_conn
        from app.core import database_pg as db
        identity='limits-'+uuid.uuid4().hex
        engine=db.get_engine()
        with get_conn() as conn:
            previous_defaults=[r['model_id'] for r in conn.execute('SELECT model_id FROM llm_model_registry WHERE is_default_chat=true').fetchall()]
            conn.execute('UPDATE llm_model_registry SET is_default_chat=false WHERE is_default_chat=true')
            conn.execute('ALTER TABLE llm_model_registry DROP COLUMN model_capacity')
            conn.execute("INSERT INTO llm_provider(provider_id,provider_name,display_name,api_base,api_key_cipher,api_key_kid) VALUES(%s,%s,%s,'http://127.0.0.1:9','offline','offline')",(identity,identity,identity))
            conn.execute("INSERT INTO llm_model_registry(model_id,provider_id,model_alias,model_name,display_name,status,is_default_chat) VALUES(%s,%s,%s,'qwen3.8-27b','offline','enabled',true)",(identity,identity,identity))
            conn.execute("INSERT INTO llm_provider(provider_id,provider_name,display_name,api_base,api_key_cipher,api_key_kid) VALUES(%s,%s,%s,'http://127.0.0.1:9','offline','offline')",(identity+'-other',identity+'-other',identity+'-other'))
            conn.execute("INSERT INTO llm_model_registry(model_id,provider_id,model_alias,model_name,display_name,status) VALUES(%s,%s,%s,'qwen3.8-27b','offline','enabled')",(identity+'-other',identity+'-other',identity+'-other'))
            conn.commit()
        try:
            db.init_pg_tables()
            with get_conn() as conn:
                cap=conn.execute('SELECT model_capacity FROM llm_model_registry WHERE model_id=%s',(identity,)).fetchone()['model_capacity']
                conn.rollback()
                self.assertEqual(cap['effective_input_tokens'],100000)
                self.assertIsNone(conn.execute('SELECT model_capacity FROM llm_model_registry WHERE model_id=%s',(identity+'-other',)).fetchone()['model_capacity'])
                # A custom administrative capacity must not be overwritten.
                conn.execute("UPDATE llm_model_registry SET model_capacity=jsonb_set(model_capacity,'{effective_input_tokens}','90000') WHERE model_id=%s",(identity,))
                conn.commit()
            issued=[]
            def capture(conn,cursor,statement,params,context,many):
                if 'ALTER TABLE llm_model_registry' in statement: issued.append(statement)
            event.listen(engine,'before_cursor_execute',capture)
            try:
                with get_conn() as reader:
                    reader.execute('SELECT model_id FROM llm_model_registry')
                    db.init_pg_tables()
                    reader.rollback()
                self.assertEqual(issued,[])
            finally: event.remove(engine,'before_cursor_execute',capture)
            with get_conn() as conn:
                cap=conn.execute('SELECT model_capacity FROM llm_model_registry WHERE model_id=%s',(identity,)).fetchone()['model_capacity']
                self.assertEqual(cap['effective_input_tokens'],90000)
        finally:
            with get_conn() as conn:
                conn.execute('DELETE FROM llm_model_registry WHERE model_id IN (%s,%s)',(identity,identity+'-other'))
                conn.execute('DELETE FROM llm_provider WHERE provider_id IN (%s,%s)',(identity,identity+'-other'))
                for model_id in previous_defaults:
                    conn.execute('UPDATE llm_model_registry SET is_default_chat=true WHERE model_id=%s',(model_id,))
                conn.commit()


class SharedInputPoolTests(unittest.TestCase):
    def test_record_batch_pool_is_the_sum_of_its_children_caps(self):
        # 11-01 100-record acceptance: a 12M ceiling ran dry at record 56 and the
        # remaining records stopped at their first model call.
        import uuid, json
        from app.core.database import get_conn
        from app.services.runtime_limits import children_cumulative
        identity='limits-children-'+uuid.uuid4().hex
        caps=[360000,1080000,None]
        with get_conn() as conn:
            conn.execute("INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,status,created_at,updated_at) VALUES(%s,'offline',%s,'general','general','draft','test','test')",(identity,identity))
            conn.execute("INSERT INTO general_runs(run_id,skill_id,input_text,status,created_at) VALUES(%s,%s,'','running','test')",(identity,identity))
            for i,cap in enumerate(caps):
                snapshot=json.dumps({'_runtime_limits':{'C':cap}} if cap else {})
                conn.execute("INSERT INTO general_runs(run_id,skill_id,input_text,status,created_at,parent_run_id,skill_version_snapshot_json) VALUES(%s,%s,'','queued','test',%s,%s)",(f'{identity}-{i}',identity,identity,snapshot))
            try:
                self.assertEqual(children_cumulative(conn,identity),360000+1080000+360000)
                self.assertEqual(children_cumulative(conn,identity+'-none'),0)
            finally:
                conn.rollback()

    def test_concurrent_children_share_atomic_cumulative_limit_and_usage(self):
        import uuid
        from concurrent.futures import ThreadPoolExecutor
        from app.core.database import get_conn, loads_json
        from app.services.runtime_limits import freeze_pool, reserve_pool, record_pool_usage
        identity='limits-pool-'+uuid.uuid4().hex
        payload=dict(messages=[dict(role='user',content='offline')])
        size=estimate_tokens(payload)
        with get_conn() as conn:
            conn.execute("INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,status,created_at,updated_at) VALUES(%s,'offline',%s,'general','general','draft','test','test')",(identity,identity))
            for name,parent in ((identity,None),(identity+'-a',identity),(identity+'-b',identity)):
                conn.execute("INSERT INTO general_runs(run_id,skill_id,input_text,status,created_at,parent_run_id) VALUES(%s,%s,'','running','test',%s)",(name,identity,parent))
            freeze_pool(conn,identity,dict(C=size*2,S=60000,O=None,T=1000))
            freeze_pool(conn,identity,dict(C=size*99))  # no replacement on resume
            conn.commit()
        try:
            def attempt(n):
                target=SimpleNamespace(source_context=dict(general_run_id=identity+('-a' if n%2 else '-b')))
                try:
                    reservation=reserve_pool(target,payload)
                    record_pool_usage(reservation,dict(prompt_tokens=size-10,
                        prompt_tokens_details=dict(cached_tokens=0)))
                    return 'admitted'
                except ToolLoopBudgetExceeded as exc:
                    return exc.reason
            with ThreadPoolExecutor(max_workers=3) as executor:
                results=list(executor.map(attempt,range(3)))
            self.assertEqual(results.count('admitted'),2)
            self.assertEqual(results.count('cumulative_input_cap'),1)
            with get_conn() as conn:
                row=conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(identity,)).fetchone()
            pool=loads_json(row['options_json'],{})['_runtime_input_pool']
            self.assertEqual(pool['estimated'],size*2)
            self.assertEqual(pool['actual'],(size-10)*2)
            self.assertEqual((pool['attempts'],pool['actual_attempts']),(2,2))
            self.assertEqual(pool['limits']['C'],size*2)
        finally:
            with get_conn() as conn:
                conn.execute('DELETE FROM general_runs WHERE skill_id=%s',(identity,))
                conn.execute('DELETE FROM skills WHERE skill_id=%s',(identity,))
                conn.commit()
