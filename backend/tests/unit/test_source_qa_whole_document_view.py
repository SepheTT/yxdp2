"""Whole-read losslessness, citation authority, capacity and durable decision regressions."""
import copy
import json
import time
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import source_qa_contract as contract, source_qa_service as qa
from app.services import document_source_reading_service as reading
from app.services import source_qa_model_view as view
from backend.tests.unit.test_document_source_reading_service import _candidate, _context, _query_meta, _resolver, _row
from backend.tests.unit.test_source_qa_supplement_input_capacity import unit


def frozen(history=()):
    return contract.freeze(question='各项分别是什么？', actor='u', session_id='s',
        context={'documents': [{'source_document_id': 'doc-1'}],
                 'delivery_requirement': {'target_document_ids': ['doc-1']}}, history=list(history), scope={})


def table_unit(i, *, whole=True):
    result = unit(i, f'表题：剂量\n目标表格行：人群：成人；剂量：{i}mg\n整表限制：仅成人')
    result.update(doc_id='doc-1', source_type='table_row', _whole_document_view=whole)
    ref = {'unit_kind': 'table_row', 'table_id': 'table-1', 'row_id': f'r{i}',
        'structure_hydration_status': 'exact', 'table_context_binding': {
            'context_scope': 'target_row', 'relation_status': 'matrix_inheritance_not_semantically_validated',
            'display': {'captions': ['剂量'], 'target_row': {'row_id': f'r{i}',
                'cells': [{'label':'人群','value':'成人'}, {'label':'剂量','value':f'{i}mg'}],
                'relationship':'matrix_inheritance_not_semantically_validated'},
                'context_rows': [], 'linked_footnotes':['a 逐次评估'], 'whole_table_footnotes':['仅成人']}}}
    result['structural_ref'] = ref
    result['source_identity']['structural_ref'] = copy.deepcopy(ref)
    result['evidence_text_hash'] = reading._text_hash(result['text'])
    result['projection_evidence_text'] = f'成人 {i}mg'
    result['projection_evidence_text_hash'] = reading._text_hash(result['projection_evidence_text'])
    return result


class WholeTableViewTests(unittest.TestCase):
    def test_table_content_can_be_reconstructed_without_duplicate_rendered_text(self):
        f = frozen(); sources = {}
        first, second = table_unit(1), table_unit(2)
        binding = second['structural_ref']['table_context_binding']
        binding.update(context_scope='bounded_position_region', relation_status='position_only')
        binding['display']['context_rows'] = [{**copy.deepcopy(first['structural_ref']['table_context_binding']['display']['target_row']), 'relationship':'position_only'}]
        first['_whole_document_context'] = [dict(chunk_id='note', source_type='table_footnote', chunk_order=2, text='仅成人'),
            dict(chunk_id='unlinked', source_type='table_footnote', chunk_order=3, text='b 未关联的表注仍保留')]
        qa.admit_units(f, sources, [first, second])
        saved = copy.deepcopy((f, sources))
        messages, size = qa.generation_messages(f, sources, [], None, True)
        payload = json.loads(messages[1]['content']); table = payload['tables'][0]
        shown = payload['sources']
        self.assertEqual(len(payload['tables']), 1)
        self.assertEqual(table['captions'], ['剂量'])
        self.assertEqual(table['notes'], ['a 逐次评估', '仅成人'])
        for i, row in enumerate(shown, 1):
            self.assertNotIn('text', row)
            self.assertNotIn('table_semantics', row)
            reconstructed = [{'label':table['columns'][c-1], 'value':v} for c,v in row['row']['cells']]
            self.assertEqual(reconstructed, [dict(label='人群',value='成人'), dict(label='剂量',value=f'{i}mg')])
        self.assertEqual(table['relations'][shown[0]['relation']-1]['relation_status'], 'matrix_inheritance_not_semantically_validated')
        self.assertEqual(table['relations'][shown[1]['relation']-1]['relation_status'], 'position_only')
        self.assertEqual(shown[1]['context_rows'], [{'citation':'S1','relationship':'position_only'}])
        self.assertEqual(payload['whole_document_context'][0]['entry'], 2)
        self.assertIn('b 未关联的表注仍保留', messages[1]['content'])
        self.assertEqual(size, len(json.dumps(messages,ensure_ascii=False).encode()))
        self.assertEqual(saved, (f,sources))

    def test_empty_cell_display_keeps_host_raw_text_fallback(self):
        f=frozen(); sources={}; original=table_unit(1)
        original['structural_ref']['table_context_binding']['display']['target_row']['cells']=[]
        qa.admit_units(f,sources,[original])
        shown=json.loads(qa.generation_messages(f,sources,[],None,True)[0][1]['content'])['sources'][0]
        self.assertEqual(shown['text'],original['text'])

    def test_raw_and_composite_hashes_and_citation_ids_are_identical_between_views(self):
        f = frozen(); sources = {}; qa.admit_units(f,sources,[table_unit(1),table_unit(2)])
        saved = copy.deepcopy(sources)
        legacy = {**f, 'whole_document_policy':contract.LEGACY_WHOLE_DOCUMENT_POLICY, 'model_view_policy':view.VERSION_V3}
        old = json.loads(qa.generation_messages(legacy,sources,[],None,True)[0][1]['content'])
        new = json.loads(qa.generation_messages(f,sources,[],None,True)[0][1]['content'])
        self.assertEqual([s['citation'] for s in old['sources']], [s['citation'] for s in new['sources']])
        for authority in sources.values():
            self.assertEqual(authority['evidence_text_hash'], reading._text_hash(authority['text']))
            self.assertEqual(authority['projection_evidence_text_hash'], reading._text_hash(authority['projection_evidence_text']))
        answer = qa.parse_answer(json.dumps(dict(kind='answer',body='结果 [S1-S2]',completeness='answered')),
            sources,transport_complete=True,normalize_citation_ranges=True)
        self.assertEqual(answer['source_ids'], ['S1','S2'])
        self.assertEqual(saved,sources)

    def test_top_k_and_old_v3_view_are_byte_identical(self):
        f=frozen(); sources={}; qa.admit_units(f,sources,[table_unit(1,whole=False)])
        old={**f,'whole_document_policy':contract.LEGACY_WHOLE_DOCUMENT_POLICY,'model_view_policy':view.VERSION_V3}
        self.assertEqual(qa.generation_messages(f,sources,[],None,True), qa.generation_messages(old,sources,[],None,True))
        for policy in [None, contract.LEGACY_WHOLE_DOCUMENT_POLICY]:
            legacy={**f,'whole_document_policy':policy,'model_view_policy':view.VERSION_V3}
            if policy is None:
                legacy.pop('whole_document_max_bytes'); legacy.pop('whole_document_max_input_bytes')
            legacy.pop('whole_document_scope_policy', None)
            legacy['hash']=contract.digest({k:v for k,v in legacy.items() if k!='hash'})
            saved=copy.deepcopy(legacy); contract.validate_frozen(legacy)
            self.assertEqual(saved,legacy)

    def test_whole_read_keeps_canonical_order_even_with_interleaved_section_parents(self):
        f=frozen(); sources={}
        units=[unit(i,str(i)) for i in range(1,4)]
        for i,u in enumerate(units):
            u.update(_whole_document_view=True, semantic_parent_id='a' if i!=1 else 'b',child_order_in_parent=i)
            u['source_identity']['section_path_json']=['章节']
        qa.admit_units(f,sources,units)
        shown=json.loads(qa.generation_messages(f,sources,[],None,True)[0][1]['content'])['sources']
        self.assertEqual([s['citation'] for s in shown],['S1','S2','S3'])


class SourceAccountingTests(unittest.TestCase):
    def read(self, rows, decision, **options):
        found=_candidate(); budget=reading.ReadingBudget(max_total_bytes=1000)
        result=reading.prepare_small_document_query_read(object(),question='q',candidates=[found],
            retrieval_meta=_query_meta('q',[found]),context=_context(),authorization_context=SimpleNamespace(session_id='session-1'),
            budget=budget,resolve_fn=_resolver,fetch_fn=lambda *_:copy.deepcopy(rows),
            max_units=600,max_bytes=1000,decision=decision,**options)
        return result,budget

    def test_source_bytes_admit_expanded_text_and_preserve_authority(self):
        row=_row(text='原文',chunk_order=0); original=reading._candidate_from_row
        def expanded(**kw):
            u=original(**kw); u.update(text='渲染表头'*300)
            return u
        with patch.object(reading,'_candidate_from_row',side_effect=expanded):
            decision={}; result,budget=self.read([row],decision,source_accounting=True)
            self.assertEqual(budget.consumed_bytes,len('原文'.encode()))
            self.assertGreater(decision['expanded_bytes'],1000)
            self.assertTrue(result['citeable_units'][0]['_whole_document_view'])
            legacy={}; self.assertIsNone(self.read([row],legacy)[0])
            self.assertEqual(legacy['rejection_reason'],'expanded_read_bytes_exceeded')

    def test_unsupported_context_and_capacity_rejection_are_recorded_without_charge(self):
        rows=[_row(text='正文',chunk_order=0),_row(chunk_id='note',text='表注',source_unit_type='table_footnote',chunk_order=1)]
        decision={}; result,budget=self.read(rows,decision,source_accounting=True)
        self.assertEqual(decision['unsupported_unit_count'],1)
        self.assertEqual(result['citeable_units'][0]['_whole_document_context'][0]['text'],'表注')
        self.assertEqual(budget.consumed_bytes,len('正文表注'.encode()))
        for options,reason in [({'source_accounting':True,'fits':lambda _:False},'model_input_exceeded'),
                               ({'source_accounting':True},'source_bytes_exceeded')]:
            decision={}
            oversized=[_row(text='长'*500,chunk_order=0)] if reason=='source_bytes_exceeded' else rows
            result,budget=self.read(oversized,decision,**options)
            self.assertIsNone(result); self.assertEqual((budget.action_count,budget.consumed_bytes),(0,0))
            self.assertEqual(decision['rejection_reason'],reason)


class CapacityAndTraceTests(unittest.TestCase):
    def test_history_is_removed_before_rejecting_whole_document_and_frozen_hash_is_untouched(self):
        f=frozen([dict(role='user',content='历史'*8000)]); saved=copy.deepcopy(f)
        sources={}; qa.admit_units(f,sources,[unit(1,'原文')])
        empty_size=qa.generation_messages({**f,'history':[]},sources,[],None,True)[1]
        f['max_input_bytes']=100
        f['whole_document_max_input_bytes']=empty_size+qa.WHOLE_DOCUMENT_INPUT_RESERVE+1
        saved=copy.deepcopy(f); decision={}
        self.assertTrue(qa.whole_document_fits(f,list(sources.values()),1,decision=decision))
        self.assertTrue(decision['history_trimmed'])
        self.assertGreater(decision['model_input_bytes_before_history_trim'],decision['model_input_bytes'])
        decision.update(fallback_path='whole_document')
        traces=[{'whole_document':[decision]}]
        shown=json.loads(qa.generation_messages(f,sources,traces,None,True)[0][1]['content'])
        self.assertEqual(shown['history_for_understanding_only'],[])
        self.assertEqual(f,saved)
        too_large={**f,'whole_document_max_input_bytes':empty_size+qa.WHOLE_DOCUMENT_INPUT_RESERVE-1}
        decision={}; self.assertFalse(qa.whole_document_fits(too_large,list(sources.values()),1,decision=decision))
        self.assertTrue(decision['history_trimmed'])

    def retrieve(self, *, reject=False, no_candidates=False, legacy=False):
        f=frozen(); f.pop('table_group_policy')
        f['context']['documents']=[_context()]
        if legacy:
            f.update(whole_document_policy=contract.LEGACY_WHOLE_DOCUMENT_POLICY,model_view_policy=view.VERSION_V3)
        found={**_candidate(),'candidate_id':'found','doc_id':'doc-1','parse_run_id':'p','projection_id':'v',
               'source_type':'paragraph','retrieval_scores':{'hybrid':1}}
        f.pop('whole_document_scope_policy', None)  # Historical individual-read receipts.
        row=_row(text='正文',chunk_order=0)
        real=reading.prepare_small_document_query_read
        def small(conn,**kw):
            kw['retrieval_meta']=_query_meta(kw['question'],kw['candidates'])
            return real(conn,**kw,resolve_fn=_resolver,fetch_fn=lambda *_:[copy.deepcopy(row)])
        budget=reading.ReadingBudget(max_total_bytes=120000)
        with ExitStack() as stack:
            for name,value in [('get_conn',MagicMock())]:
                stack.enter_context(patch.object(qa,name,return_value=value))
            stack.enter_context(patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs',return_value=({},{})))
            stack.enter_context(patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',return_value=([] if no_candidates else [found],{'retrieval_status':'complete'})))
            stack.enter_context(patch.object(reading,'revalidate_query_candidates_before_model',side_effect=lambda conn,**kw:kw['candidates']))
            stack.enter_context(patch.object(reading,'prepare_small_document_query_read',side_effect=small))
            stack.enter_context(patch.object(reading,'read_bound_parent_siblings',return_value={'citeable_units':[],'unread_siblings':[]}))
            stack.enter_context(patch.object(reading,'prepare_query_read',return_value={'citeable_units':[{**unit(9,'回退正文'),'doc_id':'doc-1'}],'status':'ok'}))
            if reject:
                stack.enter_context(patch.object(qa,'whole_document_fits',side_effect=lambda *a,**kw:False))
            units,trace=qa.retrieve(f,'q',budget,time.monotonic()+30,lambda:None)
        return f,units,trace,budget

    def test_success_rejection_and_not_attempted_are_traceable(self):
        for options,attempted,reason,path in [({},True,None,'whole_document'),
            ({'reject':True},True,'model_input_exceeded','target_sections_existing_query_read'),
            ({'no_candidates':True},False,'not_attempted:no_admitted_candidate','existing_query_read')]:
            f,units,trace,budget=self.retrieve(**options); decision=trace['whole_document'][0]
            self.assertEqual((decision['attempted'],decision['rejection_reason'],decision['fallback_path']),(attempted,reason,path))
            self.assertEqual(decision['delivered_unit_count'],len(units))
            sources={}; qa.admit_units(f,sources,units)
            qa.record_whole_document_input(f,sources,[trace])
            actual=qa.generation_messages(f,sources,[trace],None,True)[1]
            self.assertEqual(decision['actual_model_input_bytes'],actual)
            json.dumps(trace)
            f['hash']=contract.digest({k:v for k,v in f.items() if k!='hash'})
            turn={'state':'running','dispatch_context_json':{'source_qa':f,
                'source_qa_execution':{'token':'t','deadline_epoch':time.time()+60}}}
            with patch.object(qa,'get_conn',return_value=MagicMock()), patch.object(qa,'fetch_one',return_value=turn), patch.object(qa,'execute') as write:
                qa.checkpoint('turn','t',traces=[trace])
            saved=json.loads(write.call_args.args[2][0])['source_qa_execution']['traces'][0]['whole_document'][0]
            self.assertEqual(saved['rejection_reason'],reason)
            self.assertEqual(saved['actual_model_input_bytes'],actual)
            if options.get('reject'):
                self.assertEqual(budget.consumed_bytes,0)

    def test_receipt_overflow_reverts_full_read_charge_and_records_fallback(self):
        with patch.object(qa,'whole_document_fits',side_effect=[True,False]):
            _,units,trace,budget=self.retrieve()
        self.assertEqual(trace['whole_document'][0]['rejection_reason'],'model_input_exceeded')
        self.assertEqual(units[0]['text'],'回退正文')
        self.assertEqual(budget.consumed_bytes,0)

    def test_legacy_request_keeps_old_trace_and_read_behavior(self):
        _,_,trace,_=self.retrieve(legacy=True)
        self.assertNotIn('whole_document',trace)
