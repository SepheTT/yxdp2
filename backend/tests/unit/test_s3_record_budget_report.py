"""Real S1 trace topology with synthetic text; no patient data/provider calls."""
from tests.support import test_env  # noqa: F401
import copy
import json
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services import patient_record_result_contract as gate
from app.services.common_result_exit_service import submit_result
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.patient_record_output_budget import OUTPUT_LIMITS, paginate, size
from app.services.material_blocks.runtime import select_materials
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from tests.unit import test_record_skill_input as helpers
from tests.unit.test_patient_record_material_blocks import INPUT, plan, declaration


class S3BudgetReportTests(unittest.TestCase):
    setUp = helpers.RecordSkillInputTests.setUp
    add_rows = helpers.RecordSkillInputTests.add_rows
    dispatch = helpers.RecordSkillInputTests.dispatch
    make = helpers.RecordSkillInputTests.make
    empty_report = helpers.RecordSkillInputTests.empty_report
    sent_tool = helpers.RecordSkillInputTests.sent_tool

    def test_format_wrappers_accept_unique_object_with_warning(self):
        self.add_rows('diagnosis', 1)
        reader = self.make()
        reader.input_sent([reader.message()])
        draft = self.empty_report()
        draft['facts'] = [{k:reader.materials[0]['items'][0][k] for k in ('fact_id','dimension','record_refs')}]
        raw = json.dumps(draft)
        for wrapped in ('```json\n'+raw+'\n```', '检查结果如下：\n'+raw+'\n请药师审核。', '<think>分析 {不是报告}</think>\n'+raw):
            with self.subTest(wrapped=wrapped[:20]):
                result = reader.finish(wrapped)
                self.assertEqual(result['status'], 'success', result['audit'])
                self.assertNotIn('report_degradation', result['output_object'])
                self.assertTrue(result['warnings'])
                self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
        legacy = gate.validate_report(None, 'run', '```json\n'+raw+'\n```', self.registry)
        self.assertEqual(legacy['status'], 'failed')

    def test_empty_truncated_duplicate_and_ambiguous_output_degrades_without_claims(self):
        self.add_rows('procedure', 22)
        reader = self.make(plan([declaration('record.procedures')]))
        reader.input_sent([reader.message()])
        raw = json.dumps(self.empty_report())
        variants = ['', raw[:-5], raw + '\n' + raw, '{"facts":[],"facts":[],"issues":[]}']
        coverage = None
        for value in variants:
            with self.subTest(value=value[:40]):
                result = reader.finish(value, bounded=True)
                self.assertEqual(result['status'], 'success')
                self.assertTrue(result['audit']['rejections'])
                self.assertTrue(result['audit']['degraded_to_manual'])
                report = result['output_object']
                self.assertFalse(report['facts'])
                self.assertFalse(report['issues'])
                self.assertEqual(report['analysis_completion'], 'not_completed')
                self.assertIn('报告格式不合格', result['output'])
                self.assertEqual(report['material_coverage']['expected_count'], 22)
                coverage = coverage or report['material_coverage']
                self.assertEqual(report['material_coverage'], coverage)
                sealed = submit_result(result, version={}, original_input={}, run_id='run')
                self.assertEqual(sealed['status'], 'success')
                self.assertEqual(sealed['verification_status'], 'needs_manual')
        raw_audits = [s for s in reader.steps if s['step'] == 'patient_record_final_model_output']
        self.assertTrue(any(s['empty_output'] for s in raw_audits))
        self.assertTrue(any(s['raw_output'] == raw[:-5] for s in raw_audits))

    def test_wrapped_fake_unread_and_foreign_identity_still_rejected(self):
        self.add_rows('diagnosis', 1)
        reader = self.make()
        for ref in ('fake-source', 'record-diagnosis-0'):
            draft = self.empty_report()
            draft['facts'] = [dict(fact_id='f', dimension='diagnosis', record_refs=[dict(source_ref=ref)])]
            checked = reader.finish('说明\n'+json.dumps(draft))
            self.assertEqual(checked['status'], 'success')
            self.assertFalse(checked['output_object']['facts'])
            self.assertTrue(checked['audit']['rejections'])
            self.assertNotIn('report_degradation', checked['output_object'])
        draft = self.empty_report()
        draft['encounter_ref']['encounter_id'] = 'foreign'
        self.assertEqual(reader.finish(json.dumps(draft))['status'], 'failed')

    def test_search_has_stable_continuation_and_smaller_default_under_real_catalog(self):
        reader = self.make()
        from app.services.tool_runtime.patient_record_tool_catalog import CATALOG, deep_agent_schema
        reader.tool_set.schemas.append(deep_agent_schema(CATALOG['patient_record_search']))
        reader._install_tools()
        seen = []
        def search(args):
            seen.append(args)
            metadata = {k:self.context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')}
            items = [dict(page_no=i+1, unit_id=f'u{i}', snippet='合成匹配原文'*50) for i in range(100)]
            return ToolDispatchResult(dict(ok=True, **paginate('patient_record_search', items, metadata,
                args.get('cursor',0), args['page_size'])))
        reader.tool_set.executors['patient_record_search'] = search
        cursor = 0; delivered = []
        while True:
            result = reader.dispatch('patient_record_search', dict(keywords=['手术'], page_size=100, cursor=cursor)).payload
            self.assertLessEqual(size(result), 4000)
            self.assertLessEqual(len(result['items']), 20)
            delivered.extend(result['items'])
            if not result['has_more']: break
            cursor = result['next_cursor']
        self.assertEqual(len(delivered), 100)
        self.assertTrue(all(a['page_size'] == 20 for a in seen))
        reader.dispatch('patient_record_search', dict(keywords=['手术']))
        self.assertEqual(seen[-1]['page_size'], 20)
        self.assertEqual(OUTPUT_LIMITS.get(), {})

    def test_default_material_selection_reserves_supplement_input(self):
        reader = self.make()
        material = copy.deepcopy(reader.materials[0])
        material['items'] = [dict(fact_id=f'f{i}', record_refs=[dict(source_ref=f's{i}')]) for i in range(50)]
        material['originals'] = [dict(text='离线合成原文'*400, source=dict(source_ref=f's{i}', start=0,end=2400)) for i in range(50)]
        material['coverage'] = dict(expected_count=50, delivered_count=50, pending_count=0)
        selected = select_materials([material], 'system', 'check', reader.tool_set.schemas, reader.budget, reserve_tokens=12000)
        from app.services.material_blocks.runtime import first_messages
        tokens = estimate_tokens(dict(messages=first_messages('system','check',selected), tools=reader.tool_set.schemas))
        self.assertLessEqual(tokens, 36000)
        self.assertGreater(selected[0]['coverage']['pending_count'], 0)

    def test_s1_six_block_large_input_search_read_page_budget_replay(self):
        shape = json.loads((Path(__file__).parents[1]/'fixtures/s3_record_trial/budget_trace_shape.json').read_text())
        reader = self.make()
        template = reader.materials[0]
        packets = []
        for b, block in enumerate(shape['blocks']):
            packet = copy.deepcopy(template)
            packet.update(block_id=block['block_id'], coverage=copy.deepcopy(block['coverage']), items=[], originals=[])
            for n in range(block['coverage']['expected_count']):
                identity = f'b{b}-{n}'
                obj = dict(block_id=block['block_id'],object_id=identity,locations=[dict(page_no=b*100+n+1,unit_id=identity,start=0,end=1200)])
                if block['block_id']=='record.medications':
                    obj['entry_id'] = identity
                    reader.delivery.expected[identity] = dict(entry_id=identity,name=f'合成药{n}',source_role='order')
                reader.preparation.enumerated_objects[(block['block_id'],identity)] = obj
                if n >= block['coverage']['delivered_count']: continue
                source = dict(self.source,source_ref=identity,page_no=b*100+n+1,unit_id=identity,start=0,end=1200,unit_length=1200)
                item = dict(fact_id=identity,dimension='other',record_refs=[dict(source_ref=identity,subrange=dict(start=0,end=1200))])
                if 'entry_id' in obj: item.update(entry_id=identity,name=f'合成药{n}',source_role='order')
                packet['items'].append(item)
                packet['originals'].append(dict(text=('合成病历原文，不用于临床判断。'*100)[:1200],source=source))
            packets.append(packet)
        # Replay the six real block counts; only the synthetic text changes.
        legacy_materials = select_materials(packets,'system','check',reader.tool_set.schemas,reader.budget)
        legacy_messages = [dict(role='system',content='system'),dict(role='user',content='check'),
            dict(role='user',content=json.dumps(dict(prepared_materials=legacy_materials),ensure_ascii=False)),
            dict(role='tool',tool_call_id='old-search',content=json.dumps(dict(items=[dict(snippet='匹配导航'*100) for _ in range(15)]),ensure_ascii=False)),
            dict(role='tool',tool_call_id='old-read',content=json.dumps(dict(items=[dict(text='合成读页原文。'*700)]),ensure_ascii=False))]
        self.assertEqual(reader.loop_budget.stop_reason(legacy_messages,reader.tool_set.schemas,{}),'input_cap')
        reader.materials = select_materials(packets,'system','check',reader.tool_set.schemas,reader.budget,reserve_tokens=12000)
        messages = [dict(role='system',content='system'),dict(role='user',content='check'),reader.message()]
        budget = reader.loop_budget
        budget.max_attempts = 8  # The replayed trace is a per-entry ledger run: its calibrated cap applies.
        requests = []
        for n in range(7):
            self.assertIsNone(budget.stop_reason(messages,reader.tool_set.schemas,{}))
            budget.reserve_attempt(budget.payload(messages,reader.tool_set.schemas,{}))
            budget.input_sent(messages)
            requests.append(estimate_tokens(budget.payload(messages,reader.tool_set.schemas,{})))
            if n == 0:
                payload = dict(ok=True,**paginate('patient_record_search',
                    [dict(page_no=17,unit_id=f'u{i}',snippet='合成搜索窗口。'*35) for i in range(100)],{},0,100))
                name = 'patient_record_search'
            else:
                name = 'patient_record_read_original'
                payload = dict(ok=True,items=[dict(text='合成补读原文。'*650,source=dict(self.source,source_ref=f'page{n}',end=5200))],
                    has_more=True,continuation=f'page{n}')
            reader.returned(name,payload)
            messages.extend([dict(role='assistant',content=None,tool_calls=[dict(id=f'c{n}',type='function',function=dict(name=name,arguments='{}'))]),
                dict(role='tool',tool_call_id=f'c{n}',content=json.dumps(payload,ensure_ascii=False))])
        self.assertEqual(budget.stop_reason(messages,reader.tool_set.schemas,{}),'model_attempt_cap')
        final = budget.finalize(messages,call_model=lambda m,t,**kw:dict(content=json.dumps(self.empty_report())),kwargs={},reason='model_attempt_cap')
        self.assertNotIn('failure',final['audit'])
        result = reader.finish(final['output'],bounded=True)
        self.assertEqual(result['output_object']['material_coverage']['expected_count'],194)
        coverage = result['output_object']['material_coverage']
        self.assertEqual(len(coverage['objects']),194)
        self.assertEqual(coverage['delivered_count'] + coverage['pending_count'],194)
        self.assertEqual(coverage['required_expected_count'],
            sum(obj['required_delivery'] for obj in coverage['objects']))
        self.assertGreater(result['output_object']['material_coverage']['pending_count'],0)
        self.assertTrue(any(s['step']=='record_context_compaction' for s in reader.steps))
        self.assertLessEqual(max(requests),48000)
        self.replay_metrics = dict(normal_rounds=len(requests),input_tokens_by_round=requests,
            legacy_input_tokens=estimate_tokens(reader.loop_budget.payload(legacy_messages,reader.tool_set.schemas,{})),
            finalization=final['audit'],coverage={k:result['output_object']['material_coverage'][k]
                for k in ('expected_count','delivered_count','pending_count')},
            compactions=[s for s in reader.steps if s['step']=='record_context_compaction'])
        # The omitted-object navigation tool must itself paginate successfully.
        reader.index_snapshot = copy.deepcopy(list(reader.preparation.enumerated_objects.values()))
        self.assertTrue(reader.objects(dict(cursor=0,page_size=20))['has_more'])

    def runtime(self, model, *, steps=7, medication_tool=False):
        from app.services import deep_agent_tool_runtime_service as runtime, general_task_service as tasks
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from tests.unit.test_deep_agent_runtime import _FakeToolRuntimeSession
        names = ('patient_record_list_records','patient_record_read_original','patient_record_search')
        if medication_tool:
            names += ('patient_record_medication_list',)
        tool_set = RuntimeToolSet(schemas=[dict(type='function', function=dict(name=n,
            parameters=dict(type='object', properties={}))) for n in names],
            executors={n:(lambda a,n=n:self.dispatch(n,a)) for n in names})
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp); input_dir = root/'input'; input_dir.mkdir()
            cfg = SimpleNamespace(sandbox_image='test', sandbox_timeout_seconds=120,
                storage_root=str(root), sandbox_staged_dir=root, execution_budget_shadow_enabled=False)
            stack.enter_context(patch.object(runtime,'get_settings',return_value=cfg))
            stack.enter_context(patch.object(runtime,'stage_input_files',return_value=input_dir))
            stack.enter_context(patch.object(runtime,'cleanup_staged_dir'))
            stack.enter_context(patch.object(runtime,'_persist_artifacts',side_effect=lambda _,__,a:a))
            stack.enter_context(patch.object(runtime,'_build_tool_runtime_tool_set',return_value=tool_set))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.create_sandbox_session',return_value=_FakeToolRuntimeSession()))
            stack.enter_context(patch.object(tasks,'_call_llm_with_tools',side_effect=model))
            stack.enter_context(patch('app.llm.registry_runtime.post_chat_completion_to_target',side_effect=AssertionError('real model forbidden')))
            ctx = replace(RunToolContext.from_run(run_id='run',user_id='owner',is_admin=True),encounter_context=self.context)
            return runtime.run_tool_runtime_agent(run_id='run',system_prompt='检查病历',user_input='check',bound_files=[],
                agent_policy={'max_steps':steps},run_tool_context=ctx,
                version_meta=dict(skill_version_id='new',runtime_mode='deep_agent',runtime_adapter='deep_agent',
                    execution_protocol='tool_runtime_v1',input_schema=INPUT,
                    skill_config_json={'record_reading_contract':'skill_loop_v1','material_plan':plan([declaration('record.procedures')])}))

    def test_real_trace_topology_completes_several_supplements_then_finalizes(self):
        shape = json.loads((Path(__file__).parents[1]/'fixtures/s3_record_trial/budget_trace_shape.json').read_text())
        self.assertEqual(shape['coverage'], dict(expected_count=194,delivered_count=62,pending_count=132))
        self.assertEqual(shape['finalize']['input_tokens_before'], 47716)
        self.add_rows('procedure',22)
        original_dispatch = self.dispatch
        def large_dispatch(name,args):
            if name == 'patient_record_search':
                self.calls.append((name,args))
                return ToolDispatchResult(dict(ok=True, **{k:self.context[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
                    **paginate(name,[dict(page_no=17,unit_id=f'u{i}',snippet='合成手术搜索匹配'*40) for i in range(100)],
                        {},args.get('cursor',0),args['page_size'])))
            return original_dispatch(name,args)
        self.dispatch = large_dispatch
        seen = []
        # Calibrate a synthetic default-data message to the observed S1 budget
        # topology. All locators/text below remain offline fixture data.
        def model(messages,tools,**kw):
            seen.append(copy.deepcopy(messages))
            self.assertLessEqual(estimate_tokens(dict(messages=messages,tools=tools)),48000)
            if not tools:
                return dict(content='```json\n'+json.dumps(self.empty_report())+'\n```',finish_reason='stop')
            n = len(seen)
            if n == 1:
                material = json.loads(messages[2]['content'])['prepared_materials'][0]
                # Confirm the true package goes through the existing delivery observer.
                self.assertEqual(material['coverage']['expected_count'],22)
                name,args = shape['tool_calls'][0]['name'],shape['tool_calls'][0]['args']
            else:
                name = 'patient_record_read_original'
                args = dict(page_no=n,unit_id=f'unit{n-1}')
            return dict(content='',tool_calls=[dict(id=f'call-{n}',type='function',function=dict(name=name,arguments=json.dumps(args)))])
        result = self.runtime(model)
        self.assertEqual(result['status'],'success',result.get('error'))
        self.assertEqual(len(seen),8)  # Seven normal tool rounds plus reserved report.
        self.assertGreaterEqual(sum(n=='patient_record_read_original' for n,_ in self.calls),6)
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(result['output_object']['material_coverage']['expected_count'],22)
        self.assertTrue(any(s.get('tool')=='tool_loop_finalize' for s in result['trace']['steps']))

    def test_actual_runtime_terminal_formats_and_output_failure_never_blank(self):
        self.add_rows('procedure',22)
        report = json.dumps(self.empty_report())
        for content,finish_reason,degraded in [('```json\n'+report+'\n```','stop',False),
                ('报告如下：'+report+'\n结束','stop',False), ('','stop',True),(report[:-8],'length',True)]:
            with self.subTest(content=content[:20],finish_reason=finish_reason):
                seen = []
                def model(messages,tools,**kwargs):
                    seen.append((tools,kwargs))
                    if tools:
                        return dict(tool_calls=[dict(id='read',type='function',function=dict(name='patient_record_read_original',arguments='{"page_no":17}'))])
                    return dict(content=content,finish_reason=finish_reason)
                result = self.runtime(model,steps=1)
                self.assertEqual(result['status'],'success',result.get('error'))
                self.assertEqual(result['verification_status'],'needs_manual')
                self.assertTrue(result['output'])
                self.assertEqual('report_degradation' in result['output_object'],degraded)
                trace = [s for s in result['trace']['steps'] if s.get('step')=='patient_record_final_model_output']
                self.assertEqual(trace[-1]['raw_output'],content)
                self.assertEqual(trace[-1]['finish_reason'],finish_reason)
                self.assertGreaterEqual(seen[-1][1]['max_tokens'],8192)

    def test_compaction_only_after_actual_delivery_and_references_remain_verified(self):
        self.add_rows('diagnosis',1)
        reader = self.make()
        text = '离线合成完整诊断原文。'*3000
        source = self.sources['record-diagnosis-0']
        from app.services.patient_record_qa_evidence import digest
        source.update(excerpt=text,end=len(text),unit_length=len(text),content_hash=digest(text))
        original = reader.materials[0]['originals'][0]
        original['text'] = text; original['source'].update(end=len(text),excerpt=text)
        messages = [reader.message()]
        before = copy.deepcopy(messages)
        reader.compact_history(messages,[],{},force=True)
        self.assertEqual(messages,before)
        reader.input_sent(messages)
        reader.compact_history(messages,[],{},force=True)
        self.assertLess(len(messages[0]['content']),len(before[0]['content']))
        reader.input_sent(messages)
        self.assertEqual(sum(s['step']=='material_model_delivery' for s in reader.steps),1)
        draft = self.empty_report()
        draft['facts'] = [dict(fact_id='f',dimension='diagnosis',record_refs=[dict(source_ref=source['source_ref'])])]
        checked = reader.finish(draft)
        self.assertEqual(checked['status'],'success',checked['audit'])
        self.assertEqual(checked['output_object']['facts'][0]['assertion'],text)

    def test_normal_report_truncation_retries_once_without_tools(self):
        self.add_rows('procedure',22)
        raw = json.dumps(self.empty_report())
        seen = []
        def model(messages,tools,**kw):
            seen.append(bool(tools))
            return dict(content=raw[:-4] if tools else raw,finish_reason='length' if tools else 'stop')
        result = self.runtime(model)
        self.assertEqual(seen,[True,False])
        self.assertEqual(result['status'],'success')
        self.assertNotIn('report_degradation',result['output_object'])
        trace = [s for s in result['trace']['steps'] if s.get('step')=='patient_record_final_model_output']
        self.assertEqual([s['finish_reason'] for s in trace],['length','stop'])
        self.assertTrue(any(s.get('reason')=='report_output_truncated' for s in result['trace']['steps']))

    def test_raw_provider_content_captured_before_think_sanitization_and_trace_bounded(self):
        from app.services import general_task_service as tasks
        reader = self.make()
        raw = '<think>仅推理</think>'+json.dumps(self.empty_report())
        with reader.loop_budget.activate():
            response = tasks._parse_non_stream_tool_response(dict(choices=[dict(finish_reason='stop',
                message=dict(content=raw))]),strip_think=True)
        self.assertEqual(response['raw_content'],raw)
        reader.observe_output(response,max_tokens=8192)
        self.assertEqual(reader.steps[-1]['raw_output'],raw)
        reader.observe_output(dict(content='x'*20000))
        self.assertEqual(len(reader.steps[-1]['raw_output']),12000)
        self.assertTrue(reader.steps[-1]['trace_truncated'])
        self.assertEqual(reader.steps[-1]['raw_output_chars'],20000)
