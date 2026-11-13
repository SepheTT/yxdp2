import unittest
"""Offline route acceptance: actual finalizers/executors, host-minted receipts."""
from tests.support import test_env  # noqa: F401
import json
from pathlib import Path
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from app.services.evidence_floor_service import (
    audit_evidence_floor, audit_structured_floor, original_records, delivered_sources, validate_evidence_config,
    persisted_deliveries,
    business_verdict,
)
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services import general_task_service as tasks
from app.services.general_workflow_v2_executors import (
    ExecutionContext, ValueResolver, RuntimeValue, exec_llm,
)
from tests.support.workflow_v2_graphs import (
    definition, start, llm_node, output, edge, ref, workflow_v2_harness, run,
)

INPUT = {'rows': [{'row': 2, 'fields': {'剂量': '80mg', '药名': '某种药物'}}]}
REQUIRE = {'skill_config': {'evidence_requirements': [{'item': '剂量', 'require': 'source_text'}]}}
SOURCE = '建议每日用量不超过40mg。'

def registry(run_id='floor-run', owner='general_prompt'):
    r = HostReceiptRegistry(request_id=run_id, scope='skill_kb', run_id=run_id)
    r.mint(document_id='doc', document_name='通用标准', usage='citation', runtime_owner=owner,
           chunk_id='chunk', page_no=3, parse_run_id='parse', projection_id='projection',
           excerpt=SOURCE, origin_run_id=run_id)
    r.record_access(channel='search_skill_kb', status='success')
    return r

CASES = [
    ('source', '1. 剂量：不合理\n依据：《通用标准》第3页\n原文：' + SOURCE, {}, False),
    ('record', '1. 剂量：不合理，原剂量80mg。', {}, False),
    ('none', '1. 剂量：不合理。', {}, True),
    ('fake_title', '1. 剂量：不合理，原剂量80mg。\n依据：《杜撰资料》第3页', {}, True),
    ('fake_quote', '1. 剂量：不合理\n依据：《通用标准》第3页\n原文：建议每日用量80mg。', {}, True),
    ('strict', '1. 剂量：不合理，原剂量80mg。', REQUIRE, True),
    ('strict_source', '1. 剂量：不合理\n依据：《通用标准》第3页\n原文：' + SOURCE, REQUIRE, False),
]

class SharedFloorTests(TestCase):
    def test_real_statistics_output_is_unchanged(self):
        fixture = json.loads((Path(__file__).parents[1] / 'fixtures/r3_acceptance/statistics_original.json').read_text())
        result = audit_evidence_floor(fixture['original_output'], records=original_records(fixture['input_text']))
        self.assertFalse(result['needs_manual'])
        self.assertEqual(result['output'], fixture['original_output'])
        self.assertEqual(len(result['findings']), 8)

    def test_table_missing_basis_marks_first_cell_and_keeps_reasons_in_manual_review(self):
        text = ('| 科室 | 结论 | 来源 |\n|---|---|---|\n'
                '| 消化内科 | 不合理 | 缺失 |\n'
                '| 呼吸内科 | 不合理 | 原剂量80mg |\n'
                '| 其他 | 待核对 | 无 |\n\n表后说明')
        result = audit_evidence_floor(text, records=INPUT)
        self.assertTrue(result['needs_manual'])
        self.assertEqual([bool(f['gap_reasons']) for f in result['findings']], [True, False])
        self.assertEqual(result['output'], text.replace('| 消化内科 |', '| 【需人工】消化内科 |'))
        self.assertNotIn('原因：', result['output'])
        self.assertEqual(result['manual_review']['title'], '需人工核实')
        self.assertEqual(len(result['manual_review']['items']), 1)
        self.assertIn('消化内科', result['manual_review']['items'][0]['label'])
        self.assertTrue(result['manual_review']['items'][0]['reasons'])
        self.assertEqual(result['manual_review']['items'][0]['reasons'], result['findings'][0]['review_reasons'])

    def test_tallies_do_not_change_business_verdict(self):
        for text in ('需人工：0', '不合理：8', '结论：不合理\n需人工：0'):
            with self.subTest(text=text):
                self.assertNotEqual(business_verdict(text), '需人工')
        self.assertFalse(audit_evidence_floor('需人工：0')['needs_manual'])
        self.assertTrue(audit_evidence_floor('剂量不合理：40 mg')['needs_manual'])
        result = audit_evidence_floor('总体结论：不合理\n1. 剂量：不合理，原剂量80mg。\n需人工：0', records=INPUT)
        self.assertFalse(result['needs_manual'])
        self.assertNotIn('item_manual', [g for f in result['findings'] for g in f['gap_reasons']])

    def test_numbered_heading_and_multiple_missing_table_rows(self):
        table = '| 科室 | 不合理 | 需人工 |\n|---|---|---|\n| 甲 | 不合理 | 无 |\n| 乙 | 不合理 | 无 |'
        text = '1. 检查结果\n' + table + '\n\n后文'
        result = audit_evidence_floor(text)
        self.assertEqual(len(result['findings']), 2)
        self.assertTrue(result['needs_manual'])
        self.assertEqual(result['output'], text.replace('| 甲 |', '| 【需人工】甲 |').replace('| 乙 |', '| 【需人工】乙 |'))
        self.assertNotIn('原因：', result['output'])
        self.assertEqual(len(result['manual_review']['items']), 2)
        self.assertEqual([i['reasons'] for i in result['manual_review']['items']],
                         [f['review_reasons'] for f in result['findings']])

    def test_manual_report_paragraphs_keep_prose_with_local_markers(self):
        text = '## 有效性\n1. 疗效：不合理。\n\n## 安全性\n2. 安全性：不合理。\n\n报告结束'
        result = audit_evidence_floor(text)
        self.assertEqual(result['output'], text.replace('1. 疗效', '【需人工】1. 疗效').replace('2. 安全性', '【需人工】2. 安全性'))
        self.assertNotIn('原因：', result['output'])
        self.assertTrue(result['needs_manual'])
        self.assertEqual(len(result['manual_review']['items']), 2)
        self.assertTrue(all(i['reasons'] for i in result['manual_review']['items']))

    def test_matrix(self):
        for name, text, version, manual in CASES:
            with self.subTest(name=name):
                result = audit_evidence_floor(text, version=version, records=INPUT,
                    sources=delivered_sources(registry()), run_id='floor-run')
                self.assertEqual(result['needs_manual'], manual)
                self.assertEqual(len(result['findings']), 1)
                self.assertEqual(bool(result['manual_review']['items']), manual)
                self.assertEqual(result['output'], ('【需人工】' if manual else '') + text)
                self.assertNotIn('原因：', result['output'])
                self.assertEqual([i['reasons'] for i in result['manual_review']['items']],
                                 [f['review_reasons'] for f in result['findings'] if f['gap_reasons']])

    def test_unnumbered_original_text_claim_marks_whole_scoped_answer(self):
        text = '提取结果\n原文：并不存在的原文。'
        result = audit_evidence_floor(text, records=INPUT)
        self.assertTrue(result['needs_manual'])
        self.assertEqual(result['output'], '【需人工】' + text)
        self.assertNotIn('原因：', result['output'])
        self.assertEqual(len(result['findings']), 1)
        self.assertTrue(result['findings'][0]['review_reasons'])
        self.assertEqual(result['manual_review']['items'][0]['reasons'], result['findings'][0]['review_reasons'])

    def test_tally_lines_are_not_judgements(self):
        # A summary that only counts earlier results has nothing to cite and must not be marked manual.
        result = audit_evidence_floor('【科室汇总】\n合理数量：1\n不合理数量：0\n不合理 3 张\n需人工数量：0')
        self.assertFalse(result['needs_manual'])
        self.assertNotIn('【需人工】', result['output'])
        # A value with a unit is still a judgement that needs a basis.
        self.assertTrue(audit_evidence_floor('剂量不合理：40 mg')['needs_manual'])

    def test_findings_do_not_borrow_sibling_citations(self):
        text = '1. 剂量：不合理。\n2. 用法：不合理。\n依据：《通用标准》第3页\n原文：' + SOURCE
        result = audit_evidence_floor(text, sources=delivered_sources(registry()))
        self.assertEqual([f['verdict'] for f in result['findings']], ['需人工', '已核对依据'])

    def test_distinct_sentences_and_neutral_heading(self):
        result = audit_evidence_floor('剂量不合理；用法不合理\n依据：《通用标准》第3页\n原文：' + SOURCE,
            sources=delivered_sources(registry()))
        self.assertEqual([bool(f['gap_reasons']) for f in result['findings']], [True, False])
        result = audit_evidence_floor('1. 剂量：不合理\n2. 用法：待核对\n依据：《通用标准》第3页', sources=delivered_sources(registry()))
        self.assertTrue(result['needs_manual'])
        self.assertFalse(result['findings'][0]['basis'])

    def test_custom_format_positive_and_negative(self):
        version = {'skill_config': {'conclusion_terms': ['违规'], 'conclusion_format': {'label':'结论','values':['合规','违规']}}}
        for term in ('违规','合规'):
            self.assertTrue(audit_evidence_floor('结论：'+term, version=version)['needs_manual'])

    def test_plain_qa_unchanged(self):
        text = '整理如下：\n某种药物的剂量为80mg。'
        result = audit_evidence_floor(text, records=INPUT)
        self.assertEqual(result['output'], text); self.assertEqual(result['findings'], [])

    def test_returned_source_not_automatically_adopted_and_foreign_ref_rejected(self):
        foreign = registry('foreign').receipts[0].source_ref
        for text in ('剂量不合理', '剂量不合理 [[source:'+foreign+']]'):
            self.assertTrue(audit_evidence_floor(text, sources=delivered_sources(registry()))['needs_manual'])

    def test_wrong_page_and_outside_delivery(self):
        for text in ('剂量不合理\n依据：《通用标准》第99页', '剂量不合理\n原文：未返回的原文片段'):
            result = audit_evidence_floor(text, sources=delivered_sources(registry()))
            self.assertIn('citation_rejected', result['findings'][0]['gap_reasons'])

    def test_config_cannot_disable_defaults_or_accept_bad_requirement(self):
        self.assertTrue(audit_evidence_floor('不合理', version={'skill_config':{'conclusion_terms':[]}})['needs_manual'])
        for bad in ([{'item':'剂量','require':'anything'}], [{'item':'','require':'record'}], [{'item':'剂量','require':'record'}]*2):
            with self.assertRaises(ValueError): validate_evidence_config({'evidence_requirements':bad})

    def test_object_findings_isolated(self):
        obj={'checks':[{'item':'剂量','verdict':'不合理','reason':'缺少核实'},
                       {'item':'用法','verdict':'不合理','reason':'依据：《通用标准》第3页\n原文：'+SOURCE}]}
        safe,audit=audit_structured_floor(obj,sources=delivered_sources(registry()))
        self.assertEqual(len(audit['findings']),2)
        self.assertIn('需人工',safe['checks'][0]['verdict'])
        self.assertEqual(safe['checks'][1]['verdict'],'不合理')
        self.assertEqual(obj['checks'][0]['verdict'],'不合理')

    def test_nested_input_json_and_numeric_fields(self):
        records = original_records('对象：'+json.dumps(INPUT,ensure_ascii=False))
        self.assertEqual(records['rows'][0]['row'],2)
        result=audit_evidence_floor('年龄不合理，年龄80',records=original_records({'年龄':80}))
        self.assertFalse(result['needs_manual'])
        self.assertTrue(audit_evidence_floor('年龄不合理，80',records=original_records({'年龄':80}))['needs_manual'])

    def test_persisted_child_requires_seal_run_and_exact_excerpt(self):
        r=registry(); s=r.receipts[0].to_public()
        child={'run_id':'floor-run','trace':{'knowledge_grounding_audit':{'served_sources':[s]}}}
        self.assertEqual(persisted_deliveries(child),[s])
        child['run_id']='other'; self.assertEqual(persisted_deliveries(child),[])
        child['run_id']='floor-run'; s['excerpt']+=' fabricated'; self.assertEqual(persisted_deliveries(child),[])

class NativeDefaultTests(TestCase):
    def test_native_no_tool_matrix(self):
        for name,text,version,manual in CASES:
            with self.subTest(name=name),patch.object(tasks,'_call_llm_raw',return_value=text):
                result=tasks._execute_default(version,json.dumps(INPUT,ensure_ascii=False),receipt_registry=registry())
                self.assertEqual(result['trace']['evidence_floor']['needs_manual'],manual)
                self.assertEqual(result['output_object']['schema_version'],'evidence_floor/v1')
                self.assertTrue(result['evidence_floor_active'])

    def test_native_tool_loop_matrix(self):
        for name,text,version,manual in CASES:
            with self.subTest(name=name),patch.object(tasks,'_call_llm_with_tools',return_value={'content':text,'tool_calls':[]}):
                result=tasks._execute_default(version,json.dumps(INPUT,ensure_ascii=False),
                    tools=[{'function':{'name':'search_skill_kb'}}],tool_executors={},receipt_registry=registry())
                self.assertEqual(result['trace']['evidence_floor']['needs_manual'],manual)

    def test_sample_data_cannot_be_record_basis(self):
        with patch.object(tasks,'_call_llm_raw',return_value='剂量不合理，原剂量80mg'):
            result=tasks._execute_default({},'仅有请求',sample_data_context=json.dumps(INPUT,ensure_ascii=False))
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])

class WorkflowTests(TestCase):
    def test_real_llm_executor_matrix(self):
        for name,text,version,manual in CASES:
            with self.subTest(name=name):
                r=registry(owner='workflow')
                ctx=ExecutionContext(parent_skill_id='skill',parent_run_id='floor-run',user_id='user',is_admin=False,
                    run_purpose='studio_eval',safe_mode=True,lifecycle_enforcement='allow_non_active',registry=r,
                    manifest={},runtime_file_ids=[],runtime_files=[],workflow_inputs=INPUT,input_text='',runtime_options={},
                    evidence_version=version,llm_invoke=lambda **kwargs:text)
                resolver=ValueResolver(outputs={'start':{'question':RuntimeValue('真实输入',refs=frozenset([r.receipts[0].source_ref]))}})
                result=exec_llm(ctx,llm_node('llm'),resolver)
                self.assertEqual(result.trace['evidence_floor']['needs_manual'],manual)

    def test_generated_upstream_text_is_not_original_record(self):
        r=registry(owner='workflow')
        ctx=ExecutionContext(parent_skill_id='skill',parent_run_id='floor-run',user_id='user',is_admin=False,
            run_purpose='studio_eval',safe_mode=True,lifecycle_enforcement='allow_non_active',registry=r,manifest={},
            runtime_file_ids=[],runtime_files=[],workflow_inputs={},input_text='检查对象',runtime_options={},
            llm_invoke=lambda **kwargs:'剂量不合理，原剂量80mg')
        resolver=ValueResolver(outputs={'start':{'question':RuntimeValue(json.dumps(INPUT,ensure_ascii=False))}})
        self.assertTrue(exec_llm(ctx,llm_node('llm'),resolver).trace['evidence_floor']['needs_manual'])

    def test_coordinator_returns_and_checkpoints_audit(self):
        graph=definition([start(),llm_node('llm'),output(value=ref('llm','text'))],
                         [edge('a','start','llm'),edge('b','llm','out')])
        with workflow_v2_harness() as record,patch.object(tasks,'_call_llm_raw',return_value='剂量不合理'):
            result=run(record, graph)
        self.assertTrue(result['evidence_floor_active'])
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertTrue(any(n.get('evidence_floor') for n in result['workflow_trace']['nodes']))

class DeepRuntimeTests(TestCase):
    def test_actual_tool_runtime_matrix(self):
        self.run_matrix(max_steps=4)

    def test_finalized_tool_runtime_matrix(self):
        self.run_matrix(max_steps=1)

    def run_matrix(self, *, max_steps):
        from contextlib import ExitStack
        from dataclasses import replace
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import MagicMock
        from app.core.config import get_settings
        from app.services import deep_agent_tool_runtime_service as deep
        from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult
        for name,text,version,manual in CASES:
            with self.subTest(name=name), TemporaryDirectory() as temp, ExitStack() as stack:
                root=Path(temp); (root/'input').mkdir()
                settings=replace(get_settings(),sandbox_staged_dir=root,storage_root=str(root))
                stack.enter_context(patch.object(deep,'get_settings',return_value=settings))
                stack.enter_context(patch.object(deep,'stage_input_files',return_value=root/'input'))
                stack.enter_context(patch.object(deep,'cleanup_staged_dir'))
                stack.enter_context(patch.object(deep,'_general_run_cancel_requested',return_value=False))
                sandbox=stack.enter_context(patch('app.services.sandbox_backend_adapter.create_sandbox_session',side_effect=AssertionError('no sandbox')))
                def builder(*args,**kwargs):
                    def build(rctx,dctx):
                        def search(arguments):
                            hit={'doc_id':'doc','doc_title':'通用标准','source_chunk_id':'chunk','page_no':3,
                                 'parse_run_id':'parse','projection_id':'projection','text':SOURCE}
                            source_ref=kwargs['receipt_minter'](hit)
                            payload={'results':[{'doc_title':'通用标准','page_no':3,'content':SOURCE,'source_ref':source_ref}]}
                            dctx.kb_search_audit.append({'status':'success','results':payload['results']})
                            return ToolDispatchResult(payload)
                        return search
                    return ToolBuilder(schema={'type':'function','function':{'name':'search_skill_kb','parameters':{'type':'object','properties':{'query':{'type':'string'}}}}},build_executor=build)
                stack.enter_context(patch.object(deep,'build_search_skill_kb_runtime_tool',side_effect=builder))
                model=stack.enter_context(patch.object(tasks,'_call_llm_with_tools',side_effect=[
                    {'content':'','tool_calls':[{'id':'search','type':'function','function':{'name':'search_skill_kb','arguments':'{"query":"规则"}'}}]},
                    {'content':text,'tool_calls':[]},  # Repeating it after the one repair preserves the floor.
                    {'content':text,'tool_calls':[]}]))
                result=deep.run_tool_runtime_agent(run_id='floor-run',system_prompt='检查',user_input=json.dumps(INPUT,ensure_ascii=False),
                    bound_files=[],agent_policy={'max_steps':max_steps},host_conn=MagicMock(),
                    version_meta={'skill_id':'floor-skill','bundle_root_path':'/bundle','skill_config':version.get('skill_config',{}),
                        'tool_runtime_tools_json':{'schema_version':'tool_runtime_tools_v1','enabled_tools':['search_skill_kb']}})
                corrections=sum(s.get('tool')=='text_answer_source_correction' for s in result['trace']['steps'])
                self.assertLessEqual(corrections,1)
                self.assertEqual(model.call_count,2+corrections)
                self.assertEqual(result['trace']['evidence_floor']['needs_manual'],manual)
                self.assertEqual(result['output_object']['schema_version'],'evidence_floor/v1')
                self.assertTrue(result['trace']['knowledge_grounding_audit']['served_sources'])
                if max_steps == 1:
                    self.assertIn('tool_loop_max_steps_reached', result['warnings'])
                    self.assertEqual(model.call_args.args[1], [])
                sandbox.assert_not_called()

class WorkflowSkillTests(TestCase):
    def test_actual_skill_executor_matrix(self):
        from tests.support.workflow_v2_graphs import node
        from tests.unit.test_general_workflow_v2_runtime import _child_skill
        for name,text,version,manual in CASES:
            with self.subTest(name=name):
                r=registry('child-1',owner='general_prompt')
                child={'run_id':'child-1','status':'success','output':text,'artifacts':[],
                       'trace':{'knowledge_grounding_audit':{'served_sources':[s.to_public() for s in r.receipts]}}}
                graph=definition([start(),node('skill','skill',{'skill_id':'sk-child','input_mapping':{}}),output(value=ref('skill','text'))],
                    [edge('a','start','skill'),edge('b','skill','out')],
                    frozen={'skills':{'skill':{'skill_id':'sk-child','skill_version_id':'sv-child'}}})
                with workflow_v2_harness() as harness,_child_skill(child):
                    result=run(harness,graph,evidence_version=version,workflow_inputs={'question':json.dumps(INPUT,ensure_ascii=False)},input_text=json.dumps(INPUT,ensure_ascii=False))
                self.assertEqual(result['trace']['evidence_floor']['needs_manual'],manual)

    def test_child_original_object_basis_survives_wrapper_but_cannot_weaken_requirement(self):
        from app.services.evidence_floor_service import apply_evidence_floor
        from tests.support.workflow_v2_graphs import node
        from tests.unit.test_general_workflow_v2_runtime import _child_skill
        for parent,child_version,manual in (({}, {}, False),(REQUIRE, {}, True),({}, REQUIRE, True)):
            with self.subTest(parent=parent,child=child_version):
                child=apply_evidence_floor({'run_id':'child-1','status':'success','output':'剂量不合理，原剂量80mg',
                    'warnings':[],'artifacts':[],'trace':{}},version=child_version,original_input=INPUT,run_id='child-1')
                graph=definition([start(),node('skill','skill',{'skill_id':'sk-child','input_mapping':{}}),output(value=ref('skill','text'))],
                    [edge('a','start','skill'),edge('b','skill','out')],
                    frozen={'skills':{'skill':{'skill_id':'sk-child','skill_version_id':'sv-child'}}})
                with workflow_v2_harness() as harness,_child_skill(child):
                    result=run(harness,graph,evidence_version=parent,workflow_inputs={'question':'检查上传对象'})
                self.assertEqual(result['trace']['evidence_floor']['needs_manual'],manual)

    def test_skill_node_structured_object_cannot_bypass_floor(self):
        from tests.support.workflow_v2_graphs import node
        from tests.unit.test_general_workflow_v2_runtime import _child_skill
        child={'run_id':'child-1','status':'success','output':'完成整理','artifacts':[],
            'output_object':{'findings':[{'item':'剂量','verdict':'不合理','reason':'缺少依据'}]},'trace':{}}
        graph=definition([start(),node('skill','skill',{'skill_id':'sk-child','input_mapping':{}}),output(value=ref('skill','object'))],
            [edge('a','start','skill'),edge('b','skill','out')],
            frozen={'skills':{'skill':{'skill_id':'sk-child','skill_version_id':'sv-child'}}})
        with workflow_v2_harness() as harness,_child_skill(child):
            result=run(harness,graph,workflow_inputs={'question':'输入'})
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])

class AuthoringConfigTests(TestCase):
    def test_schema_diff_and_apply_preserve_requirements(self):
        from tests.unit.test_general_authoring_session import _skill_snapshot
        from app.services.general_authoring_session_service import validate_skill_candidate, build_diff, normalize_snapshot
        from app.services.general_authoring_service import _draft_skill_config
        baseline=_skill_snapshot(); draft=deepcopy(baseline)
        draft['skill_spec']['evidence_requirements']=REQUIRE['skill_config']['evidence_requirements']
        self.assertEqual(validate_skill_candidate(draft),[])
        self.assertTrue(build_diff(baseline,draft)['entry_count'])
        self.assertEqual(normalize_snapshot(draft)['skill_spec']['evidence_requirements'],REQUIRE['skill_config']['evidence_requirements'])
        self.assertEqual(_draft_skill_config(draft)['evidence_requirements'],REQUIRE['skill_config']['evidence_requirements'])

    def test_workflow_requirements_survive_manual_candidate_diff_and_version_payload(self):
        from tests.unit.test_general_authoring_workflow_v2 import _apply_candidate
        from app.services.general_authoring_session_service import _strict_v2_candidate, build_diff, normalize_snapshot
        from app.services.general_authoring_service import _v2_version_payload
        baseline=_apply_candidate(); candidate=deepcopy(baseline)
        candidate['workflow_spec']['evidence_requirements']=REQUIRE['skill_config']['evidence_requirements']
        candidate['resources']=[]
        normalized=_strict_v2_candidate({'workflow_format':'general_workflow_v2','resources':[]},candidate)
        requirements=REQUIRE['skill_config']['evidence_requirements']
        self.assertEqual(normalize_snapshot(normalized)['workflow_spec']['evidence_requirements'],requirements)
        self.assertIn('workflow_spec.evidence_requirements',[e['path'] for e in build_diff(baseline,normalized)['entries']])
        graph=candidate['workflow_spec']['workflow_definition']
        normalized.update(draft_id='floor-draft',request_id='floor-request')
        self.assertEqual(_v2_version_payload(normalized,label='test',frozen=graph)['skill_config']['evidence_requirements'],requirements)

    def test_direct_table_requirement_rejects_record_only(self):
        from app.services.user_table_review import validate_result
        r=registry()
        obj={**INPUT,'item_key':'one','gaps':[]}
        payload={'result_json':json.dumps({'findings':[{'verdict':'不合理','reason':'剂量80mg','basis':[]}]})}
        normal=validate_result(obj,payload,registry=r,run_id='floor-run',deliveries=[])
        strict=validate_result(obj,payload,registry=r,run_id='floor-run',deliveries=[],evidence_version=REQUIRE)
        self.assertEqual(normal['verdict'],'不合理')
        self.assertEqual(strict['verdict'],'需人工')
        self.assertIn('source_text_required',strict['findings'][0]['gap_reasons'])

    def test_wrapper_and_child_item_requirements_keep_stricter_one(self):
        from app.services.evidence_floor_service import merge_evidence_versions
        record={'skill_config':{'evidence_requirements':[{'item':'剂量','require':'record'}]}}
        for parent,child in ((REQUIRE,record),(record,REQUIRE)):
            self.assertEqual(merge_evidence_versions(parent,child)['skill_config']['evidence_requirements'],REQUIRE['skill_config']['evidence_requirements'])

    def test_direct_table_record_result_node_has_no_fake_source_ref(self):
        from app.services.user_table_review import result_node
        obj={**INPUT,'item_key':'one','gaps':[]}
        payload={'result_json':json.dumps({'findings':[{'verdict':'不合理','reason':'剂量80mg','basis':[]}]})}
        ctx=SimpleNamespace(user_table_item=obj,registry=registry(),parent_run_id='floor-run',user_table_deliveries=[],evidence_version={})
        resolver=ValueResolver(outputs={'input':{'object':RuntimeValue(obj)},'judge':{'result':RuntimeValue(payload)}})
        node={'config':{'prescription_ref':ref('input','object'),'result_ref':ref('judge','result')}}
        result=result_node(ctx,node,resolver)
        self.assertEqual(result.outputs['object'].value['verdict'],'不合理')
        self.assertEqual(result.outputs['object'].refs,frozenset())

    def test_table_child_source_only_cannot_accept_record(self):
        from app.services.user_table_review import extract_child_result, DEFAULT_RESULT_FORMAT
        obj={**INPUT,'item_key':'one'}
        child={'run_id':'child-1','status':'success','source_refs':[],'rejected_citations':[],'evidence_version':REQUIRE}
        result=extract_child_result(obj,'总体结论：不合理\n1. 剂量：不合理，原剂量80mg',child,DEFAULT_RESULT_FORMAT)
        self.assertEqual(result['verdict'],'需人工')
        self.assertIn('source_text_required',result['findings'][0]['gap_reasons'])

class AdditionalBoundaryTests(TestCase):
    def test_serialized_json_is_checked_per_finding_in_default_runtime(self):
        obj={'findings':[{'item':'剂量','verdict':'不合理','reason':'没有依据'},
                         {'item':'用法','verdict':'不合理','reason':'依据：《通用标准》第3页\n原文：'+SOURCE}]}
        with patch.object(tasks,'_call_llm_raw',return_value=json.dumps(obj,ensure_ascii=False)):
            result=tasks._execute_default({},json.dumps(INPUT),receipt_registry=registry())
        safe=json.loads(result['output'])
        self.assertIn('需人工',safe['findings'][0]['verdict'])
        self.assertEqual(safe['findings'][1]['verdict'],'不合理')
        self.assertEqual(len(result['trace']['evidence_floor']['findings']),2)

    def test_omitted_check_heading_does_not_bypass_source_only_for_matching_column(self):
        result=audit_evidence_floor('不合理，原值80mg',version=REQUIRE,records=INPUT)
        self.assertIn('source_text_required',result['findings'][0]['gap_reasons'])

    def test_actual_uploaded_tool_text_is_record_evidence(self):
        responses=[{'content':'','tool_calls':[{'id':'read','function':{'name':'read_uploaded_file','arguments':'{"file_id":"input"}'}}]},
                   {'content':'剂量不合理，原剂量80mg','tool_calls':[]}]
        with patch.object(tasks,'_call_llm_with_tools',side_effect=responses):
            result=tasks._execute_default({},'请检查上传对象',tools=[{'function':{'name':'read_uploaded_file'}}],
                tool_executors={'read_uploaded_file':lambda args,**kw:json.dumps({'file_id':'input','content':'剂量：80mg'})})
        self.assertFalse(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(result['trace']['evidence_floor']['findings'][0]['basis'][0]['kind'],'record')

    def test_invalid_llm_envelope_reference_downgrades_judgement(self):
        r=registry(owner='workflow')
        ctx=ExecutionContext(parent_skill_id='skill',parent_run_id='floor-run',user_id='user',is_admin=False,
            run_purpose='studio_eval',safe_mode=True,lifecycle_enforcement='allow_non_active',registry=r,manifest={},
            runtime_file_ids=[],runtime_files=[],workflow_inputs=INPUT,input_text='',runtime_options={},
            llm_invoke=lambda **kwargs:json.dumps({'text':'剂量不合理，原剂量80mg','used_source_refs':['foreign-ref']}))
        resolver=ValueResolver(outputs={'start':{'question':RuntimeValue('输入',refs=frozenset([r.receipts[0].source_ref]))}})
        result=exec_llm(ctx,llm_node('llm'),resolver)
        self.assertIn('citation_rejected',result.trace['evidence_floor']['findings'][0]['gap_reasons'])
        self.assertTrue(result.trace['evidence_floor']['needs_manual'])

class PersistedVersionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.unit.test_patient_record_api import PatientRecordApiTests
        PatientRecordApiTests.setUpClass.__func__(cls)
    @classmethod
    def tearDownClass(cls):
        from tests.unit.test_patient_record_api import PatientRecordApiTests
        PatientRecordApiTests.tearDownClass.__func__(cls)
    def connection(self):
        from tests.unit.test_patient_record_api import PatientRecordApiTests
        return PatientRecordApiTests.connection(self)
    def test_created_version_and_run_audit_survive_detail_read(self):
        import uuid
        from app.services.general_authoring_service import _apply_deep_agent_skill
        from app.services.general_task_service import run_skill_sync
        from app.services.skill_run_router_service import _normalize_general_run_detail
        from tests.unit.test_general_authoring_session import _skill_snapshot
        from dataclasses import replace
        from app.core.config import get_settings
        user=uuid.uuid4().hex
        draft=_skill_snapshot(); draft['draft_id']=uuid.uuid4().hex; draft['request_id']=uuid.uuid4().hex
        draft['skill_spec']['evidence_requirements']=REQUIRE['skill_config']['evidence_requirements']
        draft['skill_spec']['output_schema']['result_contract']={'kind':'text','description':'逐条检查'}
        draft['skill_spec'].update(runtime_mode='deep_agent',execution_protocol='tool_runtime_v1',system_prompt='逐项检查',prompt_template=None)
        settings=replace(get_settings(),feature_general_engine=True,deep_agent_tool_runtime_enabled=True)
        self.enterContext(patch('app.services.runtime_capability_catalog_service.get_settings',return_value=settings))
        self.enterContext(patch('app.core.config.get_settings',return_value=settings))
        with self.connection() as conn:
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at) VALUES(%s,%s,'test','admin','test','test')",(user,user))
            with patch('app.services.skill_service._run_deep_agent_preflight',return_value=('ready',None)):
                created=_apply_deep_agent_skill(conn,draft=draft,user_id=user,is_admin=True)
            # Offline preflight fixture: production preflight writes this readiness field.
            conn.execute("UPDATE skill_versions SET runtime_status='ready' WHERE skill_version_id=%s",(created['version_id'],))
            conn.commit()
            version=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(created['version_id'],)).fetchone()
            self.assertEqual(json.loads(version['skill_config_json'])['evidence_requirements'],REQUIRE['skill_config']['evidence_requirements'])
            settings=replace(get_settings(),feature_general_engine=True,deep_agent_tool_runtime_enabled=True)
            from app.services.evidence_floor_service import apply_evidence_floor
            def offline_execute(*args,**kwargs):
                return apply_evidence_floor({'output':'1. 剂量：不合理，原剂量80mg','warnings':[],
                    'trace':{},'artifacts':[]},version=dict(version),original_input=INPUT)
            with patch.object(tasks,'get_settings',return_value=settings),patch.object(tasks,'_execute_deep_agent',side_effect=offline_execute):
                result=run_skill_sync(conn,skill_id=created['skill_id'],version=dict(version),
                    input_text=json.dumps(INPUT,ensure_ascii=False),user_id=user,is_admin=True,lifecycle_enforcement='allow_non_active',run_purpose='studio_eval')
            row=conn.execute('SELECT output,output_object_json,trace_json FROM general_runs WHERE run_id=%s',(result['run_id'],)).fetchone()
            self.assertIn('需人工',row['output'])
            trace=json.loads(row['trace_json'])
            self.assertIn('source_text_required',trace['agent_trace']['evidence_floor']['findings'][0]['gap_reasons'])
            self.assertEqual(json.loads(row['output_object_json'])['schema_version'],'evidence_floor/v1')
            self.assertEqual(result['output_object'], json.loads(row['output_object_json']))
            self.assertEqual(result['trace']['evidence_floor'], trace['agent_trace']['evidence_floor'])
            # get_task's production view intentionally excludes Studio runs; use its
            # real trace/detail projection on the persisted payload without claiming production ACL verification.
            from app.services.trace_view_service import parse_general_run_trace_view
            agent,_,_,_,_=parse_general_run_trace_view(dict(row))
            detail=_normalize_general_run_detail({'run_id':result['run_id'],'status':'success','output':row['output'],
                'trace':agent,'output_object':json.loads(row['output_object_json'])},None)
            self.assertTrue(detail['analysis_result']['evidence_floor']['needs_manual'])


class SummaryLineTests(unittest.TestCase):
    """Real case 2026-10-08: '总体结论：不合理' was itself checked for a citation."""

    def test_summary_supported_by_verified_item(self):
        from app.services.evidence_floor_service import audit_evidence_floor
        records = {'rows': [{'row': 1, 'fields': {'原文': '奥美拉唑肠溶胶囊 泮托拉唑钠肠溶片'}}]}
        text = '总体结论：不合理\n\n2. 重复用药：不合理\n理由：同时开具奥美拉唑肠溶胶囊与泮托拉唑钠肠溶片。\n'
        audit = audit_evidence_floor(text, records=records)
        summary = audit['findings'][0]
        self.assertEqual(summary['require'], 'derived')
        self.assertEqual(summary['gap_reasons'], [])
        self.assertTrue(audit['output'].startswith('总体结论：不合理'))

    def test_summary_without_any_verified_item_needs_manual(self):
        from app.services.evidence_floor_service import audit_evidence_floor
        text = '总体结论：不合理\n\n1. 剂量：不合理\n理由：剂量过大。\n'
        audit = audit_evidence_floor(text, records={'rows': []})
        self.assertEqual(audit['findings'][0]['gap_reasons'], ['summary_unsupported'])
        self.assertTrue(audit['output'].startswith('【需人工】总体结论：不合理'))
        self.assertTrue(audit['manual_review']['items'])
        self.assertIn('【需人工】1. 剂量', audit['output'])
        self.assertNotIn('原因：', audit['output'])
        self.assertEqual([i['reasons'] for i in audit['manual_review']['items']],
                         [f['review_reasons'] for f in audit['findings']])
