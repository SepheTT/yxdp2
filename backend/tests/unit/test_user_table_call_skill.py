"""Table host integration: isolated PG, mock child/model, synthetic sources only."""
from tests.support import test_env  # noqa: F401
import json
import threading
import time
import uuid
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from openpyxl import Workbook
from app.services import user_table_review as table
from app.services.general_workflow_v2_executors import NodeFailure, RuntimeValue, exec_skill, exec_table_review_result
from app.services.general_workflow_v2_service import validate_general_workflow_v2_definition, workflow_v2_hashes
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.table_review_entry_service import inspect_table
from app.services.trace_view_service import build_general_run_trace_payload
from tests.unit import test_user_table_review as fixture
from tests.support.workflow_v2_graphs import workflow_v2_harness, run


REVIEWER = {'skill_id': 'child', 'skill_version_id': 'version', 'input_key': 'input'}


class CallSkillContracts(TestCase):
    def test_published_child_pin_input_contract_and_manifest(self):
        class Resolver:
            def resolve_skill(self, *, node_id, skill_id, skill_version_id=None):
                return dict(skill_id=skill_id,skill_version_id=skill_version_id,input_schema={'fields':[{'key':'input','type':'text','required':True}]},runtime_mode='default')
        graph=table.definition('用户要求',reviewer=REVIEWER)
        status,issues,frozen=validate_general_workflow_v2_definition(workflow_definition=graph,dependency_resolver=Resolver(),freeze_dependencies=True)
        self.assertEqual(status,'pass',issues)
        self.assertEqual(frozen['frozen_dependencies']['skills']['judge']['skill_version_id'],'version')
        graph['nodes'][2]['config']['body']['nodes'][1]['config']['input_mapping']={'wrong':{'scope':'node','node_id':'render','output_key':'text','path':[]}}
        self.assertNotEqual(validate_general_workflow_v2_definition(workflow_definition=graph,dependency_resolver=Resolver(),freeze_dependencies=True)[0],'pass')

    def test_default_reviewer_can_search_repeatedly_with_mock_model(self):
        from app.services import general_task_service as tasks
        registry=HostReceiptRegistry(run_id='child',request_id='child',scope='skill_kb')
        queries=[]
        def search(args,**kw):
            queries.append(args['query'])
            receipt=registry.mint(document_id='doc',document_name='标准',usage='citation',runtime_owner='general_prompt',
                chunk_id=str(len(queries)),page_no=1,parse_run_id='parse',projection_id='projection',excerpt='真实原文',origin_run_id='child')
            registry.record_access(channel='search_skill_kb',status='success')
            return json.dumps({'results':[{'source_ref':receipt.source_ref,'content':'真实原文'}]})
        def model(messages,tools,**kw):
            if len(queries)<3:
                return {'content':'继续查资料','tool_calls':[{'id':str(len(queries)),'type':'function','function':{'name':'search_skill_kb','arguments':json.dumps({'query':'query'+str(len(queries))})}}]}
            return {'content':'总体结论：不合理\n依据原文：真实原文 [[source:'+registry.receipts[0].source_ref+']]','tool_calls':[]}
        with patch.object(tasks,'_call_llm_with_tools',side_effect=model) as mock_model,patch('app.services.general_run_event_service.append_general_run_event'):
            result=tasks._execute_default({'runtime_mode':'default','logic_notes':'由用户定义业务方法'},'一份对象',
                tools=[{'type':'function','function':{'name':'search_skill_kb','parameters':{'type':'object','properties':{'query':{'type':'string'}}}}}],
                tool_executors={'search_skill_kb':search},receipt_registry=registry)
        self.assertEqual(mock_model.call_count,4);self.assertEqual(len(queries),3)
        self.assertEqual(len(result['trace']['tool_calls']),3);self.assertEqual(len(result['knowledge_grounding']['sources']),1)

    def test_compile_and_strict_admission(self):
        graph = table.definition('保留用户要求', reviewer=REVIEWER)
        self.assertEqual(graph['nodes'][2]['config']['max_concurrency'], 6)
        self.assertTrue(table.qualified_definition(graph))
        self.assertEqual(validate_general_workflow_v2_definition(workflow_definition=graph)[0], 'pass')
        for concurrency in range(1, 9):
            graph['nodes'][2]['config']['max_concurrency'] = concurrency
            self.assertTrue(table.qualified_definition(graph))
        for kind in ('output', 'refs', 'extra', 'scope', 'concurrency', 'mode'):
            bad = deepcopy(graph); body = bad['nodes'][2]['config']['body']
            if kind == 'output': body['output_ref']['node_id'] = 'judge'
            if kind == 'refs': body['nodes'][1]['config']['input_mapping']['input']['path'] = ['rows']
            if kind == 'extra': body['nodes'].append(deepcopy(body['nodes'][0]))
            if kind == 'scope': body['nodes'][2]['config']['prescription_ref']['scope'] = 'node'
            if kind == 'concurrency': bad['nodes'][2]['config']['max_concurrency'] = 9
            if kind == 'mode': body['nodes'][2]['config']['review_mode'] = 'arbitrary'
            self.assertFalse(table.qualified_definition(bad), kind)
            self.assertNotEqual(validate_general_workflow_v2_definition(workflow_definition=bad)[0], 'pass', kind)

    def test_custom_conclusion_and_whole_output_preserved(self):
        obj = {'item_key': 'one', 'gaps': []}
        source = dict(source_ref='s', excerpt='工具原文', document_id='doc', document_name='标准', page_no=1)
        child = dict(run_id='child-run', status='success', source_refs=[source], rejected_citations=[])
        text = '# 审核结论：违规\n1. 理由一\n2. 理由二\n来源：《标准》第1页\n原文：工具原文'
        fmt = dict(conclusion_label='审核结论', verdict_map={'合规':'合理','违规':'不合理','待复核':'需人工'})
        result = table.extract_child_result(obj, text, child, fmt)
        self.assertEqual(result['verdict'], '不合理')
        self.assertEqual(result['child_output'], text)
        self.assertEqual(result['findings'][0]['reason'], text)
        self.assertEqual(result['findings'][0]['basis'][0]['quote'], '工具原文')
        for text in ('没有结论', '总体结论：合理\n总体结论：不合理', '总体结论：不合理的可能性待排除'):
            self.assertEqual(table.extract_child_result(obj,text,child,table.DEFAULT_RESULT_FORMAT)['verdict'],'需人工')

    def test_real_output_without_object_facts_cannot_borrow_unrelated_receipts(self):
        replay = json.loads((Path(__file__).parents[1] / 'support/table_call_skill_real_replay.json').read_text())
        child = dict(run_id=replay['sources'][0]['origin_run_id'], status='success',
                     source_refs=replay['sources'], rejected_citations=[])
        result = table.extract_child_result({'item_key': 'one'}, replay['text'], child, table.DEFAULT_RESULT_FORMAT)
        self.assertEqual(result['verdict'], '需人工')
        self.assertEqual(len(result['findings']), 8)
        self.assertEqual(result['findings'][1]['verdict'], '需人工')
        self.assertEqual(result['findings'][0]['verdict'], '合理')
        self.assertEqual(result['findings'][1]['basis'], [])
        self.assertEqual(result['child_output'], replay['text'])

    def test_each_finding_uses_own_citation_and_fake_quote_downgrades(self):
        sources = [dict(source_ref='s1', excerpt='原文一', document_id='d1', document_name='标准一.pdf', page_no=1),
                   dict(source_ref='s2', excerpt='原文二', document_id='d2', document_name='标准二.pdf', page_no=2)]
        child = dict(run_id='child', status='success', source_refs=sources, rejected_citations=[])
        text = '总体结论：不合理\n1. 项目甲：不合理\n依据：《标准一》第1页\n原文：原文一\n2. 项目乙：合理\n依据：《标准二》第2页\n原文：原文二'
        result = table.extract_child_result({'item_key':'one'}, text, child, table.DEFAULT_RESULT_FORMAT)
        self.assertEqual([f['verdict'] for f in result['findings']], ['不合理','合理'])
        self.assertEqual([[b['source_ref'] for b in f['basis']] for f in result['findings']], [['s1'],['s2']])
        for bad in (text.replace('标准一','伪造标准'), text.replace('原文：原文一','原文：伪造原文'), text.replace('第1页','第99页')):
            result = table.extract_child_result({'item_key':'one'}, bad, child, table.DEFAULT_RESULT_FORMAT)
            self.assertEqual(result['verdict'], '需人工')
            self.assertEqual(result['findings'][0]['verdict'], '需人工')
            self.assertEqual(result['findings'][1]['verdict'], '合理')

    def test_group_render_keeps_all_rows_fields_repeats_and_empty(self):
        text=table.render_object(dict(item_key='one', group_key='rx', rows=[
            {'row':4,'fields':{'诊断':'病情','药品':'A','数量':'','年龄':'30'}},
            {'row':6,'fields':{'诊断':'病情','药品':'B','数量':'2','年龄':'30'}}]))
        self.assertIn('原表第 4 行',text); self.assertIn('原表第 6 行',text)
        self.assertEqual(text.count('年龄：30'),2); self.assertIn('数量：\n',text)

    def test_merged_title_multilevel_and_duplicate_leaves(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'synthetic.xlsx'; wb=Workbook(); ws=wb.active
            ws.append(['审核工作表']); ws.merge_cells('A1:E1')
            ws.append(['单号','项目信息',None,'核对信息',None]); ws.merge_cells('A2:A3'); ws.merge_cells('B2:C2'); ws.merge_cells('D2:E2')
            ws.append([None,'名称','金额','名称','金额']); ws.append(['x','a',1,'b',2]); wb.save(path); wb.close()
            view=inspect_table(path,generic=True)
            self.assertEqual(view['mapping']['header_rows'],[2,3]); self.assertEqual(view['mapping']['data_start_row'],4)
            self.assertEqual(view['mapping']['column_mapping'],{'单号':'A','项目信息 / 名称':'B','项目信息 / 金额':'C','核对信息 / 名称':'D','核对信息 / 金额':'E'})
            self.assertNotIn('审核工作表',view['fields'])


class CallSkillPG(TestCase):
    setUpClass = classmethod(fixture.GenericTablePG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.GenericTablePG.tearDownClass.__func__)
    connection = fixture.GenericTablePG.connection
    setUp = fixture.GenericTablePG.setUp

    def test_actual_finalized_child_contract_reaches_table_node(self):
        from app.services import general_task_service as tasks
        from dataclasses import replace
        actual_sync = tasks.run_skill_sync
        returned = []
        node_objects = {}
        actual_node = exec_skill

        def child(conn, **kw):
            result = actual_sync(conn, **kw)
            returned.append(result)
            return result

        def skill_node(*args, **kwargs):
            result = actual_node(*args, **kwargs)
            node_objects[result.trace['child_run_id']] = result.outputs['object'].value
            return result

        def builder(conn, skill_id, *, receipt_registry, **kw):
            def search(args, **kwargs):
                receipt = receipt_registry.mint(document_id='doc', document_name='合成标准',
                    usage='citation', runtime_owner='general_prompt', chunk_id='chunk', page_no=1,
                    parse_run_id='parse', projection_id='projection', excerpt='价格应为三元。',
                    origin_run_id=receipt_registry.run_id, channel='search_skill_kb')
                receipt_registry.record_access(channel='search_skill_kb', status='success')
                return json.dumps({'results':[{'content':receipt.excerpt + '资料' * 30000,
                                              'source_ref':receipt.source_ref}]})
            schema = {'type':'function','function':{'name':'search_skill_kb',
                'parameters':{'type':'object','properties':{'query':{'type':'string'}}}}}
            return [schema], {'search_skill_kb':search}, []

        def model(messages, tools, **kw):
            if tools:
                return {'tool_calls':[{'id':'search','type':'function','function':{
                    'name':'search_skill_kb','arguments':'{"query":"价格"}'}}]}
            self.assertIn('只输出最终答复', messages[-1]['content'])
            return {'content':'总体结论：不合理\n1. 价格：不合理\n来源：《合成标准》第1页\n原文：价格应为三元。'}

        self.fake_child = child
        from app.services.general_workflow_v2_executors import NODE_EXECUTORS
        settings = replace(tasks.get_settings(), skill_tool_loop_max_input_tokens=9000)
        with patch.object(tasks, '_build_skill_runtime_tools', side_effect=builder), \
             patch.object(tasks, 'get_settings', return_value=settings), \
             patch.object(tasks, '_DEFAULT_MAX_TOOL_ROUNDS', 3), \
             patch.object(tasks, '_call_llm_with_tools', side_effect=model), \
             patch.dict(NODE_EXECUTORS, {'skill':skill_node}), \
             patch('app.services.general_run_event_service.append_general_run_event'):
            result, calls = self.coordinator(self.graph())
        self.assertIsNone(result['error'], result)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(node_objects), 2)
        for child in returned:
            obj = node_objects[child['run_id']]
            self.assertIn('tool_loop_input_cap_reached', child['warnings'])
            self.assertEqual(obj, child['output_object'])
            self.assertFalse(child['trace']['evidence_floor']['needs_manual'])
            self.assertTrue(child['trace']['knowledge_grounding_audit']['served_sources'])
            with self.connection() as conn:
                row = conn.execute('SELECT output,output_object_json FROM general_runs WHERE run_id=%s',
                                   (child['run_id'],)).fetchone()
            self.assertEqual(row['output'], child['output'])
            self.assertEqual(json.loads(row['output_object_json']), obj)
        for item in result['output_object']['reports']:
            self.assertEqual(item['result']['extracted_conclusion'], ['不合理'])
            self.assertEqual(item['result']['verdict'], '不合理')
            self.assertEqual(item['result']['findings'][0]['gap_reasons'], [])
            self.assertTrue(item['child_run']['source_refs'])

    def graph(self, concurrency=3):
        return table.definition('用户说明', reviewer={'skill_id':self.sid,'skill_version_id':self.sid},max_concurrency=concurrency)

    def fake_child(self, conn, **kw):
        child_id=kw['run_id_override']; text=kw['input_text']
        registry=HostReceiptRegistry(run_id=child_id,request_id=child_id,scope='skill_kb')
        receipt=registry.mint(document_id='doc',document_name='合成标准',usage='citation',runtime_owner='general_prompt',
            locator_kind='chunk',chunk_id='chunk',page_no=1,parse_run_id='parse',projection_id='projection',
            excerpt='价格应为三元。',origin_run_id=child_id,channel='search_skill_kb')
        output='总体结论：不合理\n逐项理由：价格不符\n来源：《合成标准》第1页\n原文：价格应为三元。'
        trace=build_general_run_trace_payload(runtime_mode='default',
            agent_trace={'tool_calls':[{'tool':'search_skill_kb','args':{'query':'价格'}},{'tool':'search_skill_kb','args':{'query':'例外'}}],
                         'knowledge_grounding_audit':{'rejected_citations':[]}},
            knowledge_grounding={'status':'used','scope':'skill_kb','sources':[receipt.to_public()]})
        if getattr(self, 'served_only', False):
            trace['agent_trace']['knowledge_grounding_audit']['served_sources'] = [receipt.to_public()]
            trace['knowledge_grounding']['sources'] = []
            trace['knowledge_grounding']['status'] = 'not_used'
        if getattr(self, 'real_replay', False):
            replay = json.loads((Path(__file__).parents[1] / 'support/table_call_skill_real_replay.json').read_text())
            from app.services.knowledge_source_projection_service import seal_persisted_source_receipt
            trace['knowledge_grounding']['sources'] = [seal_persisted_source_receipt({**source, 'origin_run_id':child_id}) for source in replay['sources']]
            output = replay['text']
        if getattr(self,'fake_source',False):
            trace['knowledge_grounding']['sources'][0]['excerpt']='伪造内容'
        if getattr(self,'fake_foreign',False):
            from app.services.knowledge_source_projection_service import seal_persisted_source_receipt
            trace['knowledge_grounding']['sources'][0]=seal_persisted_source_receipt({**receipt.to_public(),'origin_run_id':'foreign-run'})
        if getattr(self,'fake_visible',False): output+='\n来源：《伪造指南》第9页'
        if getattr(self,'fake_marker',False): trace['agent_trace']['knowledge_grounding_audit']['rejected_citations']=[{'source_ref':'fake','reason':'source_ref_unknown'}]
        status='failed' if getattr(self,'fail_first',False) and '第 2 行' in text else 'success'
        conn.execute("INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,parent_run_id,output,trace_json,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'fixture')",
                     (child_id,self.sid,self.sid,self.user,text,status,self.run_id,output,json.dumps(trace))); conn.commit()
        return {'run_id':child_id,'status':status,'output':output}

    def coordinator(self, graph):
        manifest={'skills':{'judge':{'skill_id':self.sid,'skill_version_id':self.sid,'runtime_mode':'default'}}}
        with workflow_v2_harness(model_snapshot={'used':False}) as h, \
             patch('app.services.general_workflow_v2_service.prepare_workflow_v2_run',return_value=(graph,manifest,workflow_v2_hashes(graph))), \
             patch('app.services.general_workflow_service._accessible_frozen_child',return_value={'skill_id':self.sid,'skill_version_id':self.sid,'runtime_mode':'default'}), \
             patch('app.services.general_task_service.run_skill_sync',side_effect=self.fake_child) as child, \
             patch('app.services.general_task_service._call_llm_raw',side_effect=AssertionError('parent must not judge')):
            result=run(h,graph,parent_skill_id=self.sid,parent_run_id=self.run_id,user_id=self.user,
                       workflow_inputs=self.inputs,conn_factory=self.connection,runtime_file_ids=['file'],
                       runtime_files=[{'file_id':'file','stored_path':str(self.path)}])
        return result,child.call_args_list

    def test_coordinator_calls_each_child_and_retains_child_tools_sources(self):
        result,calls=self.coordinator(self.graph())
        self.assertIsNone(result['error'],result); self.assertEqual(len(calls),2)
        items=result['output_object']['reports']; self.assertEqual([i['result']['verdict'] for i in items],['不合理','不合理'])
        self.assertEqual(len({i['child_run']['run_id'] for i in items}),2)
        self.assertEqual(len(items[0]['tool_calls']),2)
        self.assertEqual(items[0]['child_run']['skill_version_id'],self.sid)
        for call in calls:
            self.assertEqual(call.kwargs['parent_run_id'],self.run_id)
            self.assertIn('原表第 ',call.kwargs['input_text'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM general_runs WHERE parent_run_id=%s',(self.run_id,)).fetchone()['count'],2)

    def test_real_output_with_unrelated_input_through_coordinator_is_manual(self):
        self.real_replay=True
        result,_=self.coordinator(self.graph())
        self.assertIsNone(result['error'],result)
        for item in result['output_object']['reports']:
            self.assertEqual(item['result']['verdict'],'需人工')
            self.assertEqual(len(item['result']['findings']),8)
            self.assertEqual(item['result']['findings'][1]['basis'], [])
            self.assertFalse(item['child_run']['rejected_citations'])

    def test_record_evidence_persists_through_coordinator_without_borrowing_kb_sources(self):
        original = self.fake_child
        def record_child(conn, **kw):
            child = original(conn, **kw)
            output = '总体结论：不合理\n1. 对象核对：不合理\n理由：原始输入有问题\n' + kw['input_text']
            conn.execute('UPDATE general_runs SET output=%s WHERE run_id=%s', (output, child['run_id']))
            conn.commit()
            return {**child, 'output': output}
        self.fake_child = record_child
        result, _ = self.coordinator(self.graph())
        self.assertIsNone(result['error'], result)
        for item in result['output_object']['reports']:
            self.assertEqual(item['result']['verdict'], '不合理')
            basis = item['result']['findings'][0]['basis']
            self.assertTrue(basis)
            self.assertTrue(all(b['kind'] == 'record' for b in basis))
        with self.connection() as conn:
            rows = conn.execute('SELECT result_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s', (self.run_id,)).fetchall()
        self.assertTrue(all(json.loads(r['result_json'])['result']['findings'][0]['basis'] for r in rows))

    def test_served_unadopted_receipt_is_evidence_but_foreign_and_unsealed_are_not(self):
        self.served_only=True
        result,_=self.coordinator(self.graph())
        self.assertIsNone(result['error'],result)
        self.assertTrue(all(i['result']['verdict']=='不合理' for i in result['output_object']['reports']))
        for tamper in ('origin_run_id','excerpt'):
            with self.connection() as conn:
                conn.execute('DELETE FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(self.run_id,))
            original=self.fake_child
            def corrupted(conn,**kwargs):
                child=original(conn,**kwargs)
                row=conn.execute('SELECT trace_json FROM general_runs WHERE run_id=%s',(child['run_id'],)).fetchone()
                trace=json.loads(row['trace_json'])
                trace['agent_trace']['knowledge_grounding_audit']['served_sources'][0][tamper]='forged'
                conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s',(json.dumps(trace),child['run_id']));conn.commit()
                return child
            self.fake_child=corrupted
            result,_=self.coordinator(self.graph())
            self.assertIsNone(result['error'],result)
            self.assertTrue(all(i['result']['verdict']=='需人工' for i in result['output_object']['reports']),tamper)
            self.fake_child=original

    def test_fifty_mock_child_runs_finish_with_failure_and_keep_readable_reason(self):
        self.path.write_text('组,值\n'+''.join(f'obj{i},{i}\n' for i in range(50)))
        original=self.fake_child
        def child(conn,**kwargs):
            if '原表第 3 行：' in kwargs['input_text']:
                raise RuntimeError('synthetic unexpected reviewer exception')
            return original(conn,**kwargs)
        self.fake_child=child
        self.fail_first=True
        result,calls=self.coordinator(self.graph())
        self.assertIsNone(result['error'],result)
        items=result['output_object']['reports']
        self.assertEqual(len(calls),50)
        self.assertEqual(len(items),50)
        self.assertEqual([i['status'] for i in items[:3]],['failed','failed','success'])
        self.assertTrue(all(i['status']=='success' for i in items[2:]))
        self.assertTrue(all(i['safe_reason'] for i in items[:2]))
        with self.connection() as conn:
            statuses=conn.execute('SELECT status,safe_reason FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(self.run_id,)).fetchall()
        self.assertTrue(all(r['status'] in ('success','failed') for r in statuses))
        self.assertTrue(all(r['safe_reason'] for r in statuses if r['status']=='failed'))

    def test_failure_isolated_parent_finishes_and_resume_keeps_success(self):
        self.fail_first=True
        result,calls=self.coordinator(self.graph())
        self.assertIsNone(result['error'],result)
        self.assertEqual(result['output_object']['batch_status'],'completed_with_failures')
        self.assertEqual([i['status'] for i in result['output_object']['reports']],['failed','success'])
        self.fail_first=False
        with self.connection() as conn: conn.execute("UPDATE general_runs SET status='success' WHERE run_id=%s",(self.run_id,))
        with self.connection() as conn, patch('app.services.table_review_service.execution_access',return_value=(True,None)),patch('app.services.general_task_service._EXECUTOR.submit') as submit:
            self.assertEqual(table.continue_table(conn,self.run_id,user_id=self.user)['status'],'queued')
            options=submit.call_args.args[2]['options']; self.assertTrue(options['_user_table_resume'])
        self.ctx.user_table_definition=self.graph(); self.ctx.manifest={'skills':{'judge':{'skill_id':self.sid,'skill_version_id':self.sid,'runtime_mode':'default'}}}
        self.ctx.runtime_options=options
        table.prepare(self.ctx,self.inputs)
        count=[]
        def callback(index,ctx):
            count.append(index);return index,dict(item_key=ctx.user_table_item['item_key'],verdict='合理',findings=[]),frozenset(),{}
        resumed=table.execute_items(self.ctx,callback)
        self.assertEqual(count,[0]); self.assertEqual([i['status'] for i in resumed],['success','success'])
        with self.connection() as conn:
            rows=conn.execute('SELECT attempt FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index',(self.run_id,)).fetchall()
            self.assertEqual([r['attempt'] for r in rows],[2,1])

    def test_unsealed_foreign_and_visible_fake_citations_downgrade(self):
        for mode in ('fake_source','fake_foreign','fake_visible','fake_marker'):
            setattr(self,mode,True)
            result,_=self.coordinator(self.graph())
            self.assertIsNone(result['error'],result)
            self.assertTrue(all(i['result']['verdict']=='需人工' for i in result['output_object']['reports']),mode)
            setattr(self,mode,False)
            with self.connection() as conn:
                conn.execute('DELETE FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(self.run_id,))
        child=dict(run_id='a',status='success',source_refs=[],rejected_citations=[])
        self.assertEqual(table.extract_child_result({'item_key':'b'},'总体结论：不合理',child,table.DEFAULT_RESULT_FORMAT)['verdict'],'需人工')

    def test_parallelism_two_three_four_and_failure_does_not_stop_dispatch(self):
        for concurrency in (2,3,4):
            self.path.write_text('订单,项目,价格\nx,a,1\ny,b,2\nz,c,3\nw,d,4\nu,e,5\nv,f,6\n')
            self.ctx.user_table_definition=self.graph(concurrency)
            prepared=table.prepare(self.ctx,self.inputs)
            active=0; peak=0; lock=threading.Lock(); barrier=threading.Barrier(concurrency)
            def callback(index,ctx):
                nonlocal active,peak
                with lock: active+=1; peak=max(peak,active)
                if index<concurrency: barrier.wait(timeout=3)
                time.sleep(.02)
                with lock: active-=1
                if index==0: raise RuntimeError('synthetic child failure')
                return index,{'item_key':ctx.user_table_item['item_key'],'verdict':'合理','findings':[]},frozenset(),{}
            values=table.execute_items(self.ctx,callback)
            self.assertEqual(peak,concurrency); self.assertEqual(len(values),6)
            self.assertEqual(values[0]['status'],'failed'); self.assertTrue(all(v['status']=='success' for v in values[1:]))
            with self.connection() as conn:conn.execute('DELETE FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(self.run_id,))

    def test_fifty_objects_initialization_failure_is_saved_and_dispatch_continues(self):
        self.path.write_text('组,值\n' + ''.join(f'obj{i},{i}\n' for i in range(50)))
        self.ctx.user_table_definition = self.graph(3)
        table.prepare(self.ctx, self.inputs)
        from psycopg_pool import PoolTimeout
        original = self.connection
        from contextlib import contextmanager
        failed = False
        @contextmanager
        def transient_connection():
            nonlocal failed
            if threading.current_thread().name.startswith('ThreadPoolExecutor') and not failed:
                failed = True
                raise PoolTimeout("couldn't get a connection after 5.00 sec")
            with original() as conn:
                yield conn
        self.ctx.conn_factory = transient_connection
        def callback(index, ctx):
            if index == 25:
                raise RuntimeError('synthetic unexpected object failure')
            return index, dict(item_key=ctx.user_table_item['item_key'], verdict='合理', findings=[]), frozenset(), {}
        with original() as control:
            values = table.execute_items(self.ctx, callback, control_conn=control)
        self.assertEqual(len(values), 50)
        self.assertEqual(sum(v['status']=='failed' for v in values), 2)
        with original() as conn:
            rows = conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index', (self.run_id,)).fetchall()
        self.assertTrue(all(r['status'] in ('success','failed') for r in rows))
        self.assertTrue(all(r['safe_reason'] for r in rows if r['status']=='failed'))
        self.assertTrue(all(r['attempt']==1 for r in rows))
        self.assertIn('RuntimeError', rows[25]['safe_reason'])
        self.ctx.conn_factory = original
        called=[]
        def retry(index, ctx):
            called.append(index)
            return index, dict(item_key=ctx.user_table_item['item_key'], verdict='合理', findings=[]), frozenset(), {}
        values = table.execute_items(self.ctx, retry)
        self.assertEqual(len(called),2)
        self.assertTrue(all(v['status']=='success' for v in values))

    def test_control_heartbeat_does_not_borrow_pool_connection(self):
        self.ctx.user_table_definition = self.graph(3)
        table.prepare(self.ctx,self.inputs)
        original=self.connection
        from contextlib import contextmanager
        from psycopg_pool import PoolTimeout
        coordinator_borrows=0
        @contextmanager
        def no_coordinator_borrow():
            nonlocal coordinator_borrows
            if threading.current_thread() is threading.main_thread():
                coordinator_borrows+=1
                if coordinator_borrows>1:
                    raise PoolTimeout('coordinator cannot acquire another connection')
            with original() as conn: yield conn
        def callback(index,ctx):
            return index,dict(item_key=ctx.user_table_item['item_key'],verdict='合理',findings=[]),frozenset(),{}
        with original() as control:
            self.ctx.conn_factory=no_coordinator_borrow
            values=table.execute_items(self.ctx,callback,control_conn=control)
        self.assertTrue(all(v['status']=='success' for v in values))

    def test_heartbeat_keeps_long_table_live_and_expires_at_budget(self):
        from datetime import datetime,timedelta,timezone
        from app.services.table_review_service import active_long_table
        self.ctx.user_table_definition=self.graph()
        table.prepare(self.ctx,self.inputs)
        def callback(index,ctx):
            return index,{'item_key':ctx.user_table_item['item_key'],'verdict':'合理','findings':[]},frozenset(),{}
        table.execute_items(self.ctx,callback)
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(self.run_id,)).fetchone()
        self.assertIsNotNone(row['last_heartbeat_at'])
        self.assertTrue(active_long_table(row))
        self.assertFalse(active_long_table(row,datetime.now(timezone.utc)+timedelta(days=1)))

    def test_child_timeout_isolated_and_other_object_trace_survives(self):
        import app.services.general_workflow_v2_runtime as runtime
        real_timeout=runtime._node_timeout
        original=self.fake_child
        release = threading.Event()
        settled = threading.Event()
        entered = threading.Event()
        def slow(conn,**kw):
            if '第 2 行' in kw['input_text']:
                entered.set()
                release.wait()
                try:
                    return original(conn,**kw)
                finally:
                    settled.set()
            return original(conn,**kw)
        def timeout(state,kind,node_id=None):
            item = state.ctx.user_table_item
            if kind == 'skill' and item is not None and item['item_index'] == 0:
                # The worker is blocked, so it cannot win the completion race.
                # Only this object's slot expires; the peer uses its real budget.
                self.assertTrue(entered.wait(10), 'blocked child never entered')
                return -1
            return real_timeout(state,kind,node_id)
        self.fake_child=slow
        try:
            with patch.object(runtime,'_node_timeout',side_effect=timeout):
                result,_=self.coordinator(self.graph())
        finally:
            release.set()
            if entered.is_set():
                self.assertTrue(settled.wait(10), 'late child did not settle before teardown')
        self.assertIsNone(result['error'],result)
        items=result['output_object']['reports']; self.assertEqual(items[0]['status'],'failed'); self.assertEqual(items[1]['status'],'success')
        self.assertEqual(items[0]['error_code'],'workflow_node_timeout')
        self.assertEqual(len(items[1]['tool_calls']), 2)
        self.assertTrue(items[1]['child_run']['source_refs'])
