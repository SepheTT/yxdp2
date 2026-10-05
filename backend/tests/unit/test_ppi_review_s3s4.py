"""Synthetic S3 contracts and model/receipt seams; no service/network/model calls."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from app.services import general_workflow_v2_service as v2
from app.services import general_workflow_v2_executors as ex
from app.services import general_workflow_v2_runtime as runtime
from app.services import table_review_service as table
from app.services.ppi_review_workflow import fixed_definition, qualified_definition, clinical_item, RESULT_SCHEMA
from app.services.table_supply_days import compute_supply_days
from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
from tests.unit import test_ppi_review_s1s2 as fixture


class SupplyFixTests(unittest.TestCase):
    def test_nightly_morning_alternate_and_nonfixed(self):
        fields = dict(specification='20mg', quantity='28粒', dose='20mg')
        for frequency, days in [('qn','28'), ('qm','28'), ('qod','56')]:
            self.assertEqual(compute_supply_days(dict(fields, frequency=frequency))['days'], days)
        for frequency in ['st', 'prn']:
            self.assertEqual(compute_supply_days(dict(fields, frequency=frequency))['status'], 'gap')

    def test_single_use_container_and_multiple_containers(self):
        for unit in ['支','瓶']:
            for dose, days in [('30mg','1'), ('40mg','1'), ('60mg','0.5'), ('80mg','0.5'), ('81mg','0.3333333333333333333333333333')]:
                result = compute_supply_days(dict(specification='40mg', quantity='1'+unit, dose=dose, frequency='qd', route='静脉滴注'))
                self.assertEqual(result['days'], days)
                self.assertIn('ceil', result['formula'])
        self.assertEqual(compute_supply_days(dict(specification='40mg', quantity='1瓶', dose='30mg', frequency='qd', raw_name='注射用泮托拉唑'))['days'], '1')
        self.assertEqual(compute_supply_days(dict(specification='40mg', quantity='2支', dose='1支', frequency='qd', route='静滴'))['days'], '2')
        self.assertEqual(compute_supply_days(dict(specification='40mg', quantity='1瓶', dose='30mg', frequency='qd', route='口服'))['days'], '1.333333333333333333333333333')


class FixedGraphTests(unittest.TestCase):
    def test_exact_graph_passes_normal_schema_and_244_node_estimate(self):
        definition = fixed_definition(['synthetic-guideline'])
        self.assertTrue(qualified_definition(definition))
        status, issues, _ = v2.validate_general_workflow_v2_definition(workflow_definition=definition)
        self.assertEqual((status, issues), ('pass', []))
        self.assertEqual(v2.validate_restricted_json_schema(RESULT_SCHEMA), [])
        with patch.object(v2, 'MAX_NODE_EXECUTIONS', 243):
            self.assertEqual(v2.validate_general_workflow_v2_definition(workflow_definition=definition)[0], 'error')

    def test_structural_and_policy_mutations_cannot_claim_profile(self):
        for mutate in [lambda d:d.update(profile='ppi_table_review/v1'),
                       lambda d:d['nodes'][2]['config'].update(max_concurrency=2),
                       lambda d:d['nodes'][2]['config']['body']['nodes'][2]['error_policy'].update(max_attempts=2,mode='retry_then_stop'),
                       lambda d:d['nodes'][2]['config']['body']['nodes'][2]['config'].update(tools=['search_skill_kb']),
                       lambda d:d['nodes'][2]['config']['body']['nodes'][2]['config'].update(prompt_template='modified')]:
            definition = fixed_definition(['synthetic-guideline']); mutate(definition)
            self.assertEqual(v2.validate_general_workflow_v2_definition(workflow_definition=definition)[0], 'error')

    def test_table_60_normal_50_and_61_rejected(self):
        node = fixed_definition(['synthetic-guideline'])['nodes'][2]
        ctx = SimpleNamespace(table_definition=fixed_definition(['synthetic-guideline']), run_iteration_body=lambda **kw: kw['items'])
        resolver = ex.ValueResolver({'prepare': {'items': ex.RuntimeValue([{}]*60)}})
        self.assertEqual(len(ex.exec_iteration(ctx, node, resolver)), 60)
        resolver.outputs['prepare']['items'] = ex.RuntimeValue([{}]*61)
        with self.assertRaises(ex.NodeFailure): ex.exec_iteration(ctx, node, resolver)
        ctx.table_definition = None
        resolver.outputs['prepare']['items'] = ex.RuntimeValue([{}]*51)
        with self.assertRaises(ex.NodeFailure): ex.exec_iteration(ctx, node, resolver)

    def test_catalog_keys_trial_restricted_and_not_accepted(self):
        from app.core.config import get_settings
        from dataclasses import replace
        settings=replace(get_settings(),feature_general_engine=True,feature_general_workflow_v2=True)
        with patch('app.services.runtime_capability_catalog_service.get_settings',return_value=settings):
            catalog = build_runtime_capability_catalog(role='admin', include_resources=False)
            member = build_runtime_capability_catalog(role='member', include_resources=False)
        for identity in ['workflow.table_prepare','workflow.table_review_result','template.ppi_table_review']:
            entry = next(e for e in catalog['entries'] if e['id']==identity)
            self.assertEqual(entry['status'], 'trial')
        self.assertNotIn('template.ppi_table_review', {e['id'] for e in member['entries']})
        for identity in ['workflow.table_prepare', 'workflow.table_review_result']:
            entry = next(e for e in member['entries'] if e['id'] == identity)
            self.assertEqual(entry['visibility'], 'public')
            self.assertEqual(entry['status'], 'trial')
        self.assertTrue({'table_prepare', 'table_review_result'} <= {n['type'] for n in member['nodes']})

    def test_27b_route_requires_same_model_config_latest_health(self):
        target = SimpleNamespace(registry_mode='true', model_name='qwen3.6-27b', resolved=SimpleNamespace(provider_id='synthetic',model_id='synthetic',config_version=1))
        with patch.object(table,'fetch_one',return_value={'passed':True}) as query:
            table.require_27b_route(None,target)
            self.assertEqual(query.call_args.args[2], ('synthetic','synthetic',1))
        for result in [None, {'passed': False}]:
            with patch.object(table,'fetch_one',return_value=result), self.assertRaises(ex.NodeFailure): table.require_27b_route(None,target)
        target.model_name='qwen-32b'
        with self.assertRaises(ex.NodeFailure): table.require_27b_route(None,target)

    def test_local_exact_registry_route_no_fallback_or_writes(self):
        from app.core.config import get_settings
        from dataclasses import replace
        settings=replace(get_settings(),llm_enabled=True,llm_mock_mode=False,model_registry_enabled='true')
        resolved=SimpleNamespace(provider_id='synthetic',model_id='synthetic',config_version=1,
            model_name='qwen3.8-27b',api_base='http://127.0.0.1:59998',api_key='synthetic',api_base_fingerprint='synthetic')
        with patch('app.core.config.get_settings',return_value=settings), \
             patch('app.services.llm_registry_service.effective_model_registry_mode',return_value='true'), \
             patch('app.services.llm_registry_service.resolve_provider_for_exact_task_route',return_value=resolved) as route, \
             patch('app.services.system_settings_service.get_effective_qwen36_thinking_mode',return_value=('disabled','synthetic')), \
             patch.object(table,'fetch_one',return_value={'passed':True}):
            target,snapshot=table.resolve_model(None,'synthetic-run')
            self.assertEqual(route.call_args.kwargs,{'task_name':'ppi_table_review_v1','capability':'chat'})
            self.assertEqual(target.task_name,'ppi_table_review_v1')
            self.assertEqual(snapshot['model_id'],'synthetic')
            route.side_effect=ValueError('missing exact route')
            with self.assertRaises(ex.NodeFailure): table.resolve_model(None,'synthetic-run')

    def test_bounded_budget_above_600_no_sleep(self):
        self.assertEqual(table.budget(1), 1080)
        self.assertEqual(table.budget(60), 29400)
        for n in [0,61,True]:
            with self.assertRaises(ex.NodeFailure): table.budget(n)
        from datetime import datetime, timedelta, timezone
        now=datetime.now(timezone.utc)
        row={'status':'running','last_heartbeat_at':now.isoformat(), 'inputs_json':json.dumps({'_table_review':{
            'kind':'ppi_table_review/v1','item_count':60,'budget_seconds':29400,'started_at':(now-timedelta(seconds=700)).isoformat()}})}
        self.assertTrue(table.active_long_table(row, now))
        self.assertFalse(table.active_long_table(row, now+timedelta(seconds=30000)))
        state=SimpleNamespace(ctx=SimpleNamespace(deadline=1000),batch_check_active=True)
        with patch.object(runtime.time,'monotonic',return_value=1): self.assertEqual(runtime._node_timeout(state,'iteration'),999)


class BudgetPropagationTests(unittest.TestCase):
    def test_llm_and_iteration_keep_item_and_parent_deadlines(self):
        state = SimpleNamespace(ctx=SimpleNamespace(deadline=30000, table_item_deadline=580),
                                batch_check_active=True)
        with patch.object(runtime.time, 'monotonic', return_value=100):
            self.assertEqual(runtime._node_timeout(state, 'llm'), 360)
            self.assertEqual(runtime._node_timeout(state, 'iteration'), 29900)
            state.ctx.table_item_deadline = 300
            self.assertEqual(runtime._node_timeout(state, 'llm'), 200)
            state.ctx.deadline = 150
            self.assertEqual(runtime._node_timeout(state, 'llm'), 50)
            state.ctx.deadline = 30000
            state.batch_check_active = False
            self.assertEqual(runtime._node_timeout(state, 'iteration'), 600)

    def test_table_http_budget_and_attempts_pass_to_registry_generic_defaults_unchanged(self):
        ctx = SimpleNamespace(table_item={'item_key': 'synthetic', 'item_index': 0, 'attempt': 1})
        answer = {'choices': [{'message': {'content': 'synthetic answer'}}]}
        with patch('app.llm.registry_runtime.post_chat_completion_to_target', return_value=answer) as post, \
             patch.object(table, 'invoke_model', side_effect=lambda ctx, callback: callback()):
            invoke = runtime._make_llm_invoke(SimpleNamespace(), 'synthetic-run', table_ctx=ctx)
            self.assertEqual(invoke(system_prompt='system', user_message='prompt', max_tokens=16384), 'synthetic answer')
            self.assertEqual(post.call_args.kwargs['max_tokens'], 16384)
            self.assertEqual(post.call_args.kwargs['timeout'], 360)
            self.assertEqual(post.call_args.kwargs['max_attempts'], 1)
            generic = runtime._make_llm_invoke(SimpleNamespace(), 'synthetic-run')
            generic(system_prompt='system', user_message='prompt', max_tokens=2048)
            self.assertEqual(post.call_args.kwargs['max_tokens'], 2048)
            self.assertNotIn('timeout', post.call_args.kwargs)
            self.assertNotIn('max_attempts', post.call_args.kwargs)

    def test_old_ppi_definition_needs_new_version_and_proof(self):
        definition = fixed_definition(['synthetic-guideline'])
        legacy = deepcopy(definition)
        legacy['nodes'][2]['config']['body']['nodes'][2]['config']['generation']['max_tokens'] = 8192
        old, new = v2.workflow_v2_hashes(legacy), v2.workflow_v2_hashes(definition)
        self.assertNotEqual(old['execution_definition_hash'], new['execution_definition_hash'])
        self.assertNotEqual(old['draft_etag_hash'], new['draft_etag_hash'])
        self.assertEqual(old['input_schema_hash'], new['input_schema_hash'])
        self.assertEqual(old['dependency_manifest_hash'], new['dependency_manifest_hash'])
        self.assertFalse(qualified_definition(legacy))
        self.assertTrue(qualified_definition(definition))
        self.assertEqual(v2.validate_general_workflow_v2_definition(workflow_definition=legacy)[0], 'error')


class JudgementBindingTests(unittest.TestCase):
    def setUp(self):
        fixture.ReviewContractTests.setUp(self)
        self.ctx = SimpleNamespace(registry=self.registry,parent_run_id='synthetic-run',
            table_item={'item_key':self.prescription['item_key']}, table_deliveries=(),
            table_guideline_refs=frozenset({self.receipt.source_ref}),
            manifest={'knowledge_scopes':{'guidelines':{'resolved_doc_ids':['synthetic-guideline']}}})

    def judge(self, quote='合成指南已交付依据。'):
        checks=deepcopy(self.model['checks'])
        checks[0].update(verdict='不合理',basis=[{'source_ref':self.receipt.source_ref,'quote':quote}])
        payload={'item_key':self.prescription['item_key'],'checks_json':json.dumps(checks,ensure_ascii=False)}
        self.ctx.llm_invoke=lambda **kw:json.dumps({'result':payload,'used_source_refs':[self.receipt.source_ref]},ensure_ascii=False)
        asset=fixed_definition(['synthetic-guideline']); nodes=asset['nodes'][2]['config']['body']['nodes']
        safe=clinical_item(self.prescription)
        resolver=ex.ValueResolver({'guidelines':{'text':ex.RuntimeValue(self.delivery.text,refs=frozenset({self.receipt.source_ref}))}}, iteration_vars={'item':ex.RuntimeValue(safe)})
        result=ex.exec_llm(self.ctx,nodes[2],resolver)
        resolver.outputs['judge']=result.outputs
        return ex.exec_table_review_result(self.ctx,nodes[3],resolver).outputs['object'].value

    def test_receipt_catalog_actually_delivered_is_bound_no_tools_and_no_identity(self):
        result=self.judge()
        self.assertEqual(result['verdict'],'不合理')
        self.assertEqual(self.ctx.table_deliveries[0].item_key,self.prescription['item_key'])
        material=json.loads(clinical_item(self.prescription)['judgement'])
        self.assertNotIn('patient_id',material['fields'])
        self.assertNotIn('all_cells',material['medications'][0])

    def test_unserved_tail_and_cross_item_receipt_cannot_support_issue(self):
        # A catalog excerpt is also prompt delivery. Remove its tail in the host receipt.
        with patch.object(ex,'_source_catalog', return_value=[{'source_ref':self.receipt.source_ref,'document_name':'合成指南','page_no':7,'excerpt':self.delivery.text}]):
            result=self.judge('未交付尾段。')
        self.assertEqual(result['checks'][0]['verdict'],'需人工')
        self.assertIn('依据未核实',result['checks'][0]['reason'])
        self.ctx.table_guideline_refs=frozenset()
        result=self.judge()
        self.assertEqual(result['checks'][0]['verdict'],'需人工')

    def test_fabricated_envelope_ref_reaches_per_issue_downgrade(self):
        original = ex._parse_llm_output
        def claimed(*args, **kwargs):
            text, obj, refs, declared = original(*args, **kwargs)
            # Synthetic fabricated issue and envelope reference are not a receipt.
            checks = json.loads(obj['checks_json'])
            checks[0]['basis'] = [{'source_ref': 'fake-source', 'quote': '合成依据'}]
            obj['checks_json'] = json.dumps(checks, ensure_ascii=False)
            return text, obj, ['fake-source'], True
        with patch.object(ex, '_parse_llm_output', side_effect=claimed):
            result = self.judge()
        self.assertEqual(result['checks'][0]['verdict'], '需人工')
        self.assertIn('依据未核实', result['checks'][0]['reason'])

    def test_model_wrapper_has_single_attempt_usage_time_no_tools(self):
        target=SimpleNamespace()
        self.ctx.table_item={'parent_run_id':'synthetic-run','item_index':0,'attempt':1}
        self.ctx.table_cost={}
        with patch.object(table,'persist_cost'), patch.object(table, 'persist_model_response'), patch('app.llm.registry_runtime.post_chat_completion_to_target',return_value={'choices':[{'message':{'content':'synthetic'}}],'usage':{'prompt_tokens':10,'completion_tokens':2}}) as call:
            result=runtime._make_llm_invoke(target,'synthetic-run',table_ctx=self.ctx)(system_prompt='synthetic',user_message='synthetic')
            self.assertEqual(result,'synthetic')
            self.assertEqual(call.call_count,1)
            self.assertEqual(call.call_args.kwargs['max_attempts'],1)
            self.assertNotIn('tools',call.call_args.kwargs)
            self.assertEqual(self.ctx.table_cost['prompt_tokens'],10)
            self.assertEqual(self.ctx.table_cost['logical_calls'],1)
            self.assertFalse(self.ctx.table_cost['inflight'])
