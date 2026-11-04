"""Offline replay of #764's discarded fourth response and empty closeout."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from app.services import document_section_organize as org
from app.services import workflow_v2_iteration_store as store
from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
from tests.unit import test_organize_section_cost_columns as fixture
from tests.unit.test_deep_agent_runtime import _tool_call


class SectionAttemptPG(unittest.TestCase):
    setUpClass=classmethod(fixture.SectionCostPG.setUpClass.__func__)
    tearDownClass=classmethod(fixture.SectionCostPG.tearDownClass.__func__)
    connection=fixture.SectionCostPG.connection
    setUp=fixture.SectionCostPG.setUp
    guide=fixture.SectionCostPG.guide
    draft=fixture.SectionCostPG.draft
    assets=fixture.SectionCostPG.assets
    launch=fixture.SectionCostPG.launch
    execute=fixture.SectionCostPG.execute

    def row(self,messages):
        hit=json.loads(next(m['content'] for m in messages if m.get('tool_call_id')=='host-section'))['results'][0]
        return dict(cells=dict.fromkeys(fixture.COLUMNS,'原文未说明'),
            basis=[dict(source_ref=hit['source_ref'],quote=hit['content'],page_no=1)])

    def test_fourth_paid_response_submits_and_completes_with_audit_scope(self):
        with self.connection() as conn:
            version,parent,child,item,texts=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                source=kw['source_context']
                self.assertEqual((source['run_id'],source['source_id'],source['general_run_id']),(parent,child,child))
                self.assertEqual((source['segment_index'],source['batch_id']),(0,item['item_key']))
                schema=next(t['function'] for t in tools if t['function']['name']=='read_skill_kb_section')
                self.assertEqual(schema['parameters']['required'],['supplemental'])
                self.assertNotIn('page_no',schema['parameters']['properties'])
                args=dict(start_row=len(calls)-1,columns=fixture.COLUMNS,rows=[self.row(messages)],complete=len(calls)==4)
                return dict(tool_calls=[_tool_call('append_table_rows',args)],finish_reason='tool_calls',
                    usage=dict(prompt_tokens=123,completion_tokens=45))
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),4)
            self.assertEqual(len(result['output_object']['rows']),4)
            self.assertEqual(org.section_outcome(result['output_object']),('success',None,None))
            trace=[s for s in result['trace']['steps'] if s.get('tool')=='section_model_call']
            self.assertEqual(len(trace),4)
            self.assertEqual(trace[-1]['results'][0]['saved_rows'],4)
            self.assertEqual((trace[-1]['finish_reason'],trace[-1]['prompt_tokens']),('tool_calls',123))
            conn.execute('UPDATE general_runs SET status=%s,trace_json=%s WHERE run_id=%s',
                ('success',json.dumps({'agent_trace':result['trace']}),child));conn.commit()
            from types import SimpleNamespace
            ctx=SimpleNamespace(user_table_started_at=0,user_table_child={})
            org.capture_diagnostics(ctx,conn,child)
            row=store.items(conn,parent)[0]
            saved=store.update_table(conn,row,status='success',result={'child_run':ctx.user_table_child})
            self.assertEqual(saved['child_run_id'],child)
            self.assertEqual(json.loads(saved['attempts_json'])[-1]['trace'][3]['results'][0]['saved_rows'],4)

    def test_empty_declaration_finishes_same_round_and_missing_range_is_precise(self):
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                if len(calls)==2:
                    receipt=json.loads(messages[-1]['content'])
                    self.assertEqual(receipt['error'],'checked_ranges_incomplete')
                    self.assertEqual(receipt['issues'][0]['field'],'checked_ranges')
                args=dict(start_row=0,columns=fixture.COLUMNS,rows=[],no_entries_reason='本段为标题',
                    checked_ranges=[] if len(calls)==1 else [dict(range_index=i) for i in range(len(item['primary']))])
                return dict(tool_calls=[_tool_call('append_table_rows',args)])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),2)
            self.assertEqual(result['output_object']['completion']['status'],'no_entries_declared')

    def test_empty_closeout_after_saved_rows_needs_no_no_entry_reason(self):
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                args=dict(start_row=0 if len(calls)==1 else 1,columns=fixture.COLUMNS,
                    rows=[self.row(messages)] if len(calls)==1 else [],complete=len(calls)==2)
                return dict(tool_calls=[_tool_call('append_table_rows',args)])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),2)
            self.assertEqual(org.section_outcome(result['output_object']),('success',None,None))

    def test_single_rejection_repaired_in_two_calls(self):
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                if len(calls)==2:
                    receipt=json.loads(messages[-1]['content'])
                    self.assertEqual(receipt['error'],'no_entries_reason_required')
                    self.assertEqual(receipt['issues'][0]['field'],'no_entries_reason')
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=0,columns=fixture.COLUMNS,
                    rows=[] if len(calls)==1 else [self.row(messages)],complete=True))])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),2)
            self.assertEqual(org.section_outcome(result['output_object']),('success',None,None))

    def test_transport_attempts_still_bounded_but_final_tool_is_executed(self):
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                budget=ACTIVE_TOOL_LOOP_BUDGET.get()
                for _ in range(2): budget.reserve_attempt(budget.payload(messages,tools,kw))
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=len(calls)-1,
                    columns=fixture.COLUMNS,rows=[self.row(messages)],complete=len(calls)==2))])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),2)
            self.assertEqual(len(result['output_object']['rows']),2)
            self.assertEqual(org.section_outcome(result['output_object']),('success',None,None))
            self.assertEqual([s['http_attempts'] for s in result['trace']['steps'] if s.get('tool')=='section_model_call'],[2,2])

    def test_truncation_is_observed_and_never_success(self):
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(*a,**kw):
                calls.append(1)
                return dict(content='{"columns":',tool_calls=[],finish_reason='length',usage=dict(completion_tokens=8192))
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),2)  # Retry only while a new submission could make progress.
            self.assertEqual(result['output_object']['completion']['reason'],'output_truncated')
            step=next(s for s in result['trace']['steps'] if s.get('tool')=='section_model_call')
            self.assertEqual((step['finish_reason'],step['completion_tokens']),('length',8192))

    def test_sixth_submission_with_new_rows_is_not_cut_off_at_four_or_five(self):
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=len(calls)-1,
                    columns=fixture.COLUMNS,rows=[self.row(messages)],complete=len(calls)==6))])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),6)
            self.assertEqual(len(result['output_object']['rows']),6)
            self.assertEqual(org.section_outcome(result['output_object']),('success',None,None))

    def test_repeated_accepted_batch_does_not_fake_progress(self):
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=0,
                    columns=fixture.COLUMNS,rows=[self.row(messages)]))])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),3)
            self.assertEqual(len(result['output_object']['rows']),1)
            self.assertEqual(result['output_object']['completion']['reason'],'submission_no_progress')
            hit=next(h for step in result['trace']['steps'] for h in step.get('limit_hits',[]) if h['code']=='retry_cap')
            self.assertEqual((hit['effective_value'],hit['used']),(2,2))

    def test_truncated_tool_arguments_can_be_corrected_in_two_calls(self):
        from app.services.tool_call_protocol import ToolCallProtocolError
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                if len(calls)==1:
                    raise ToolCallProtocolError('tool_call_incomplete_finish_reason','truncated',
                        finish_reason='length',usage=dict(prompt_tokens=200,completion_tokens=8192))
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=0,columns=fixture.COLUMNS,
                    rows=[self.row(messages)],complete=True))])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),2)
            self.assertEqual(org.section_outcome(result['output_object']),('success',None,None))
            steps=[s for s in result['trace']['steps'] if s.get('tool')=='section_model_call']
            self.assertEqual(len(steps),2)
            self.assertEqual((steps[0]['finish_reason'],steps[0]['completion_tokens']),('length',8192))

    def test_unbound_boundary_anchor_is_parameter_error_and_retains_rows(self):
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                if len(calls)==1:
                    return dict(tool_calls=[_tool_call('read_skill_kb_section',dict(supplemental=True,source_chunk_id='unbound'))])
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=0,columns=fixture.COLUMNS,
                    rows=[self.row(messages)],complete=True))])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),2)
            self.assertEqual(len(result['output_object']['rows']),1)
            self.assertEqual(result['output_object']['completion']['status'],'complete')
            self.assertIsNone(result['output_object']['completion']['reason'])
            trace=next(s for s in result['trace']['steps'] if s.get('tool')=='section_model_call')
            self.assertEqual(trace['results'][0]['error'],'section_anchor_not_bound')
