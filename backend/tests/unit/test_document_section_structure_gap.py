"""Offline regressions for the third real document-section run (#766)."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from unittest.mock import patch
from io import BytesIO
from openpyxl import load_workbook
from app.services import document_section_organize as org
from tests.unit import test_document_section_attempt_cap as fixture
from tests.unit.test_deep_agent_runtime import _tool_call


class SectionGapContracts(unittest.TestCase):
    def finish(self, *, gap=False, quote='可读条目', excerpt='可读条目', empty=False):
        units=[dict(kb_chunk_id='c',source_unit_id='u',page_no=1,text=excerpt,
                    section_path_json=[],gaps=['table_matrix_untrusted'] if gap else [])]
        item=org.split_units(units,dict(unmapped_units=['missing'] if gap else []))[0]
        if gap: item['gaps'].append('unmapped_original_units')
        rows=[] if empty else [dict(cells={'内容':'整理行'},status='已核对依据',review_reasons=[],
            basis=[dict(source_ref='s',document_id='d',page_no=1,quote=quote)])]
        floor=dict(findings=[dict(verdict='已核对依据',gap_reasons=[],review_reasons=[])] if rows else [],needs_manual=False)
        source=dict(source_ref='s',chunk_id='c',excerpt=excerpt,delivery_window=[0,len(excerpt)])
        table,floor=org.finish_section(dict(columns=['内容'],rows=rows),floor,item=item,sources=[source],
            reading_progress=[dict(primary=True,item_key=item['item_key'],complete=True)],
            no_entries_reason='仅标题' if empty else None,checked_ranges=item['primary'] if empty else None)
        return table,floor,item

    def test_gap_empty_declaration_is_partial_and_lists_exact_units(self):
        table,floor,item=self.finish(gap=True,empty=True)
        self.assertEqual(table['completion']['status'],'partial')
        self.assertEqual(table['completion']['reason'],'structure_gap')
        gaps=table['section']['gap_units']
        self.assertEqual({g['unit_id'] for g in gaps},{'u','missing'})
        self.assertTrue(floor['needs_manual'])
        self.assertEqual(org.section_outcome(table)[0],'pending')

    def test_untrusted_row_is_retained_manual_without_tainting_readable_row(self):
        table,floor,item=self.finish(gap=True)
        self.assertEqual(len(table['rows']),1)
        self.assertEqual(table['rows'][0]['status'],'需人工')
        self.assertIn('structure_gap',floor['findings'][0]['gap_reasons'])
        # An unmapped unit affects completion, not a supported readable row.
        item['primary'][0]['gaps']=[]
        safe,safe_floor,_=self.finish()
        safe,floor=org.finish_section(safe,safe_floor,item=item,
            sources=[dict(source_ref='s',chunk_id='c',excerpt='可读条目',delivery_window=[0,4])],
            reading_progress=[dict(primary=True,item_key=item['item_key'],complete=True)])
        self.assertEqual(safe['rows'][0]['status'],'已核对依据')
        self.assertEqual(safe['completion']['status'],'partial')
        merged=org.merge_results([item],[dict(item_index=0,result=dict(table=safe,evidence_floor=floor,child_run_id='child'))])
        self.assertEqual(merged['sections'][0]['gap_units'],safe['section']['gap_units'])
        from app.services.table_review_export_service import structured_workbook_bytes
        book=load_workbook(BytesIO(structured_workbook_bytes(merged)))
        self.assertIn('missing',str(book['逐段完成'].cell(2,6).value))

    def test_accepted_ellipsis_and_typography_have_original_offsets(self):
        text='前言\n药甲：H_{2}RA 推荐[75]。中间。剂量 20 mg。'
        table,floor,_=self.finish(quote='药甲:H₂RA 推荐。……剂量20 mg。',excerpt=text)
        self.assertEqual(table['completion']['status'],'complete')
        self.assertEqual(table['rows'][0]['source_spans'][0]['start'],text.index('药甲'))
        self.assertEqual(table['rows'][0]['source_spans'][-1]['end'],len(text))
        self.assertEqual(table['rows'][0]['status'],'已核对依据')

    def test_repeated_quote_stays_manual_and_not_guessed(self):
        table,floor,_=self.finish(quote='药甲',excerpt='药甲；药甲')
        self.assertEqual(table['completion']['reason'],'boundary_pending')
        self.assertEqual(table['rows'][0]['status'],'需人工')

    def test_multiple_deliveries_of_same_ref_do_not_guess_ownership(self):
        table,floor,item=self.finish()
        item['supplemental']=[{**item['primary'][0],'start':4,'end':8}]
        sources=[dict(source_ref='s',chunk_id='c',excerpt='可读条目',delivery_window=[start,start+4]) for start in (0,4)]
        table,floor=org.finish_section(table,floor,item=item,sources=sources,
            reading_progress=[dict(primary=True,item_key=item['item_key'],complete=True)])
        self.assertEqual(table['rows'][0]['source_spans'],[])
        self.assertEqual(table['completion']['reason'],'boundary_pending')

    def test_real_boundary_gap_does_not_downgrade_owned_rows(self):
        table,floor,item=self.finish()
        table,floor=org.finish_section(table,floor,item=item,
            sources=[dict(source_ref='s',chunk_id='c',excerpt='可读条目',delivery_window=[0,4])],
            reading_progress=[dict(primary=True,item_key=item['item_key'],complete=True),
                dict(primary=False,item_key=item['item_key'],complete=False,reason='boundary_pending')])
        self.assertEqual(table['completion']['reason'],'boundary_pending')
        self.assertEqual(table['rows'][0]['status'],'已核对依据')

    def test_original_offsets_never_promote_changed_dose_or_fuzzy_text(self):
        from app.services.table_finding_evidence import delivered_quote_offsets
        self.assertEqual(delivered_quote_offsets('推荐剂量21 mg','推荐剂量20 mg'),[])
        self.assertEqual(delivered_quote_offsets('推荐药甲每日一次','推荐药乙每日一次'),[])


class SectionGapPG(unittest.TestCase):
    setUpClass=classmethod(fixture.SectionAttemptPG.setUpClass.__func__)
    tearDownClass=classmethod(fixture.SectionAttemptPG.tearDownClass.__func__)
    connection=fixture.SectionAttemptPG.connection
    setUp=fixture.SectionAttemptPG.setUp
    guide=fixture.SectionAttemptPG.guide
    draft=fixture.SectionAttemptPG.draft
    assets=fixture.SectionAttemptPG.assets
    launch=fixture.SectionAttemptPG.launch
    execute=fixture.SectionAttemptPG.execute
    row=fixture.SectionAttemptPG.row

    def test_structure_gap_still_calls_model_and_keeps_each_submitted_row(self):
        with self.connection() as conn:
            version,parent,child,item,texts=self.launch(conn)
            item=copy.deepcopy(item);item['gaps']=['table_matrix_untrusted']
            item['primary'][1]['gaps']=['table_matrix_untrusted']
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                payload=json.loads(next(m['content'] for m in messages if m.get('tool_call_id')=='host-section'))
                self.assertIn('source_chunk_id',payload['results'][0])
                self.assertEqual(payload['results'][1]['gaps'],['table_matrix_untrusted'])
                rows=[self.row(messages)]
                bad=copy.deepcopy(rows[0]);bad['basis'][0]['source_ref']='fabricated';rows.append(bad)
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=0,
                    columns=fixture.fixture.COLUMNS,rows=rows,complete=True))])
            with patch.object(org,'bound_item',return_value=item):
                result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),1)
            table=result['output_object']
            self.assertEqual([r['status'] for r in table['rows']],['已核对依据','需人工'])
            self.assertEqual(table['completion']['status'],'partial')
            self.assertEqual(table['section']['gap_units'][0]['unit_id'],item['primary'][1]['unit_id'])

    def test_invalid_boundary_request_is_repairable_and_not_a_source_gap(self):
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                if len(calls)==1:
                    return dict(tool_calls=[_tool_call('read_skill_kb_section',dict(supplemental=True,continuation='invented'))])
                receipt=json.loads(messages[-1]['content'])
                self.assertEqual(receipt['error'],'section_cursor_unknown')
                self.assertIn('continuation',receipt['notice'])
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=0,
                    columns=fixture.fixture.COLUMNS,rows=[self.row(messages)],complete=True))])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),2)
            self.assertEqual(result['output_object']['completion']['status'],'complete')

    def test_visible_chunk_id_can_be_used_as_boundary_anchor(self):
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                if len(calls)==1:
                    payload=json.loads(next(m['content'] for m in messages if m.get('tool_call_id')=='host-section'))
                    return dict(tool_calls=[_tool_call('read_skill_kb_section',dict(supplemental=True,
                        source_chunk_id=payload['results'][0]['source_chunk_id']))])
                self.assertTrue(json.loads(messages[-1]['content'])['ok'])
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=0,
                    columns=fixture.fixture.COLUMNS,rows=[self.row(messages)],complete=True))])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),2)
            self.assertEqual(result['output_object']['completion']['status'],'complete')

    def test_missing_boundary_context_keeps_row_but_remains_partial(self):
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            calls=[]
            def model(messages,tools,**kw):
                calls.append(1)
                if len(calls)==1:
                    return dict(tool_calls=[_tool_call('read_skill_kb_section',dict(supplemental=True))])
                self.assertEqual(json.loads(messages[-1]['content'])['error'],'document_section_no_boundary_context')
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=0,
                    columns=fixture.fixture.COLUMNS,rows=[self.row(messages)],complete=True))])
            result=self.execute(conn,version,child,model)
            self.assertEqual(result['output_object']['completion']['reason'],'boundary_pending')
            self.assertEqual(result['output_object']['rows'][0]['status'],'已核对依据')

    def test_all_segments_dispatched_despite_partial_and_failed_and_resume_skips_success(self):
        from types import SimpleNamespace
        from app.services import workflow_v2_iteration_store as store
        from app.services.user_table_review import execute_items
        with self.connection() as conn:
            version,parent,child,item,_=self.launch(conn)
            # Keep the existing running attempt, and append new never-run items.
            ledger=store.items(conn,parent)[0]
            store.update_table(conn,ledger,status='pending')
            for i in range(1,5):
                obj={**copy.deepcopy(item),'item_key':str(i),'item_index':i}
                store.insert_table(conn,parent,i,obj,profile=org.PROFILE,iteration_node_id=org.ITERATION_ID)
            conn.commit()
            graph=org.definition(version['skill_id'],version['skill_version_id'])
            ctx=SimpleNamespace(conn_factory=self.connection,parent_run_id=parent,check_budget=lambda:None,
                document_section_definition=graph,llm_invoke_factory=None,cancel_probe=None,table_journal_drain=None)
            called=[]
            def callback(index,context):
                called.append(index)
                state={0:'partial',1:'failed',2:'partial'}.get(index,'complete')
                table=dict(columns=fixture.fixture.COLUMNS,rows=[],completion=dict(status=state,reason='structure_gap' if index==0 else 'model_attempt_cap' if index<3 else None))
                return None,dict(item_key=context.user_table_item['item_key'],table=table),[],None
            execute_items(ctx,callback,definition=graph,iteration_id=org.ITERATION_ID)
            self.assertEqual(sorted(called),list(range(5)))
            ledger=store.items(conn,parent)
            self.assertEqual([r['status'] for r in ledger],['pending','failed','pending','success','success'])
            called.clear()
            execute_items(ctx,callback,definition=graph,iteration_id=org.ITERATION_ID)
            self.assertEqual(sorted(called),[0,1,2])
            self.assertEqual([r['attempt'] for r in store.items(conn,parent)],[3,2,2,1,1])
