import copy
import json
from pathlib import Path
import time
import unittest
from unittest.mock import MagicMock, patch

from app.services import source_qa_service as qa, source_qa_contract as contract
from app.services.document_source_reading_service import ReadingBudget
from app.services.source_qa_retrieval_policy import admit_objects
from app.services.document_dual_layer_rag_service import retrieve_dual_layer_candidates
from backend.tests.unit.test_document_grounded_dual_layer_rag import _bundle, AUTH

def candidate(i, doc, table=None):
    return dict(candidate_id=i, chunk_id=i, doc_id=doc, parse_run_id='p',
        projection_id='v', source_type='table_row' if table else 'paragraph',
        structural_ref={'table_id':table} if table else {}, text='设备借用条款',
        retrieval_scores={'hybrid':1})

class EvidenceBoundaryTests(unittest.TestCase):
    def freeze(self):
        return contract.freeze(question='设备手册是否记载该型号？',actor='u',session_id='s',
            context={'documents':[{'source_document_id':d} for d in ['low','high','mid']]},history=[],scope={})

    def test_new_marker_bound_old_marker_missing_unchanged(self):
        f=self.freeze();self.assertEqual(f['evidence_policy'],contract.EVIDENCE_POLICY)
        contract.validate_frozen(f)
        old=copy.deepcopy(f);old.pop('evidence_policy');old.pop('hash');old['hash']=contract.digest(old)
        before=copy.deepcopy(old);contract.validate_frozen(old);self.assertEqual(old,before)
        for p in ['future',True,{},'']:
            bad=copy.deepcopy(f);bad['evidence_policy']=p;bad.pop('hash');bad['hash']=contract.digest(bad)
            with self.assertRaises((ValueError,TypeError)):contract.validate_frozen(bad)
        f['evidence_policy']=None
        with self.assertRaises(ValueError):contract.validate_frozen(f)

    def test_source_admission_uses_ranked_document_order_not_id_order(self):
        pool=[candidate('a','high','t'),candidate('b','high','t'),candidate('c','mid'),candidate('d','low'),candidate('e','high','other')]
        docs=self.freeze()['context']['documents']
        before=copy.deepcopy(pool)
        got=admit_objects(pool,docs,rank_documents=True)
        self.assertEqual([x['candidate_id'] for x in got],['a','c','d','e'])
        self.assertEqual(pool,before)
        # No source outside the existing frozen scope can acquire an admission.
        self.assertEqual(admit_objects([candidate('z','unauthorized')],docs,rank_documents=True),[])
        self.assertEqual([x['candidate_id'] for x in admit_objects(pool,docs)],['d','a','c','e'])

    def test_actual_retrieve_preserves_rank_through_reader_and_legacy_path(self):
        pool=[candidate('a','high'),candidate('b','mid'),candidate('c','low')]
        for new, expected in [(True,['high','mid']),(False,['low','high'])]:
            f=self.freeze()
            f["retrieval_policy"] = "source-qa-retrieval/v2"  # Preserve this legacy boundary regression.
            if not new:f.pop('evidence_policy',None)
            read_docs=[]
            def read(**kw):
                read_docs.append(kw['context']['source_document_id'])
                kw['budget'].action_count+=1;kw['budget'].consumed_bytes+=11
                return {'citeable_units':kw['candidates'],'status':'ok'}
            with patch.object(qa,'get_conn',return_value=MagicMock()), \
                 patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs',return_value=({},{})), \
                 patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',return_value=(pool,{'retrieval_status':'complete'})) as gateway, \
                 patch('app.services.document_source_reading_service.revalidate_query_candidates_before_model',side_effect=lambda conn,**kw:kw['candidates']), \
                 patch('app.services.document_source_reading_service.prepare_small_document_query_read',return_value=None), \
                 patch('app.services.document_source_reading_service.prepare_query_read',side_effect=read):
                budget=ReadingBudget(max_actions=2)
                units,trace=qa.retrieve(f,f['question'],budget,time.monotonic()+30,lambda:None)
            self.assertEqual(read_docs,expected)
            self.assertEqual([u['doc_id'] for u in units],expected)
            self.assertEqual((budget.action_count,budget.consumed_bytes),(2,22))
            self.assertEqual(gateway.call_args.kwargs.get('prioritize_query_terms',False),new)
            self.assertEqual(gateway.call_args.kwargs.get('preserve_query_reserves',False),new)

    def test_gateway_producer_receives_literal_priority_without_new_scope(self):
        rows=[dict(chunk_id='one',doc_id='d',retrieval_tier='canonical',text='设备借用',retrieval_score=1)]
        for enabled in [False,True]:
            with patch('app.services.document_dual_layer_rag_service.search_documents',return_value=_bundle(rows)) as search:
                retrieve_dual_layer_candidates(None,query='设备借用',scope={'ordinary_kb_doc_ids':['d']},authorization_context=AUTH,
                    rerank_fn=lambda q,docs,**kw:docs,prioritize_query_terms=enabled)
            self.assertEqual(search.call_args.kwargs.get('prioritize_query_terms',False),enabled)
            self.assertEqual(search.call_args.kwargs['requested_scope'].requested_doc_ids,('d',))

    def test_actual_worker_dispatches_the_frozen_boundary(self):
        from backend.tests.unit.test_source_qa_progress import ProgressTests
        original=qa.generation_system
        with patch.object(qa,'generation_system',wraps=original) as dispatched:
            ProgressTests().execute_worker([json.dumps({'kind':'answer','body':'没有取得具体步骤。','completeness':'insufficient'})])
        self.assertEqual(dispatched.call_args.args[2], contract.EVIDENCE_POLICY)

    def test_historical_real_frozen_prompt_is_byte_identical(self):
        p=Path(__file__).parent/'private.json'
        if not p.exists():self.skipTest('private historical evidence remains outside source repository')
        state=json.loads(p.read_text())['turns'][-1]['dispatch_context_json']
        f=state['source_qa'];contract.validate_frozen(f)
        self.assertEqual(contract.generation_system(f['version'],f.get('operation_notice_policy'),f.get('evidence_policy')),
            state['source_qa_execution']['attempts'][0]['messages'][0]['content'])

    def test_generation_new_boundary_old_prompt_and_business_parser_unchanged(self):
        # This asserts dispatch instructions, not semantic success of a model.
        old=contract.generation_system(contract.VERSION,contract.OPERATION_NOTICE_POLICY)
        new=contract.generation_system(contract.VERSION,contract.OPERATION_NOTICE_POLICY,'source-qa-evidence-boundary/v1')
        self.assertIn('操作方法',new);self.assertIn('不能推出',new)
        self.assertTrue(new.startswith(old));self.assertNotIn('奥司他韦',new)
        with self.assertRaises(ValueError):contract.generation_system(contract.VERSION,None,'future')
        raw=json.dumps({'kind':'answer','body':'设备可外借[S1]','completeness':'answered'})
        self.assertEqual(contract.parse_answer(raw,{'S1':{}},transport_complete=True)['source_ids'],['S1'])
        with self.assertRaises(ValueError):contract.parse_answer(raw,{},transport_complete=True)
        with self.assertRaises(ValueError):contract.parse_answer(raw,{'S1':{}},transport_complete=False)

if __name__=='__main__':unittest.main()

class QueryReserveTests(unittest.TestCase):
    freeze = EvidenceBoundaryTests.freeze
    def test_fallback_preserves_verified_pool_and_actual_score(self):
        from app.services.source_qa_retrieval_policy import select_ranking
        pool=[candidate('row1','high','table1'),candidate('row2','high','table1'),candidate('target','mid','table2')]
        pool[0].update(text='设备A：电压220V',doc_title='设备A手册');pool[0]['retrieval_scores']['hybrid']=10
        pool[1].update(text='设备A：电流10A',doc_title='设备A手册');pool[1]['retrieval_scores']['hybrid']=9
        pool[2].update(text='设备B：电压110V',doc_title='设备B手册');pool[2]['retrieval_scores']['hybrid']=1
        old=copy.deepcopy(pool)
        out,reason,basis=select_ranking(pool,[],limit=2,query='设备B电压是多少？',reason='unavailable')
        self.assertIn('target',[v['candidate_id'] for v in out]);self.assertEqual(pool,old)
        self.assertEqual(basis,'gateway_validated_query_reserves')
        for c in out:self.assertEqual(c,next(v for v in pool if v['candidate_id']==c['candidate_id']))
        self.assertEqual([c['candidate_id'] for c in select_ranking(pool,[],limit=2)[0]],['row1','row2'])
        scored=[{**pool[0],'_rerank_score':3},{**pool[1],'_rerank_score':2}]
        self.assertEqual(select_ranking(pool,scored,limit=2,query='设备B电压是多少？')[0],scored)
        scored[0]['text']='changed'
        with self.assertRaises(ValueError):select_ranking(pool,scored,limit=2,query='设备B电压是多少？')
        with patch('app.services.document_retrieval_gateway.rank_validated_candidates',side_effect=lambda q,c,n:c[:n]) as selector:
            select_ranking(pool,[],limit=2,query='x')
            self.assertEqual([x['retrieval_score'] for x in selector.call_args.args[1]],[10,9,1])

    def test_v1_frozen_contract_and_instructions_preserved(self):
        f=self.freeze();f['evidence_policy']='source-qa-evidence-boundary/v1';f.pop('hash');f['hash']=contract.digest(f)
        before=copy.deepcopy(f);contract.validate_frozen(f);self.assertEqual(before,f)
        self.assertEqual(contract.generation_system(f['version'],f.get('operation_notice_policy'),f['evidence_policy']),
            contract.generation_system(f['version'],f.get('operation_notice_policy'),contract.EVIDENCE_POLICY))

    def test_fact_row_no_eager_expansion_enumeration_and_v1_unchanged(self):
        pool=[candidate('a','high','table')]
        cases=[(contract.EVIDENCE_POLICY,'设备手册是否记载该型号？',False),
               (contract.EVIDENCE_POLICY,'哪些设备可用于室内？',True),
               ('source-qa-evidence-boundary/v1','设备手册是否记载该型号？',True)]
        for policy,question,expected in cases:
            f=self.freeze();f.update(question=question,evidence_policy=policy)
            def read(**kw):
                kw['budget'].action_count+=1
                return {'citeable_units':[],'status':'ok'}
            with patch.object(qa,'get_conn',return_value=MagicMock()), \
                 patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs',return_value=({},{})), \
                 patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',return_value=(pool,{'retrieval_status':'complete'})), \
                 patch('app.services.document_source_reading_service.revalidate_query_candidates_before_model',side_effect=lambda conn,**kw:kw['candidates']), \
                 patch('app.services.document_source_reading_service.prepare_small_document_query_read',return_value=None), \
                 patch('app.services.document_source_reading_service.prepare_query_read',side_effect=read), \
                 patch.object(qa,'prepare_tables',return_value=([],[],[])) as tables:
                qa.retrieve(f,question,ReadingBudget(max_actions=3),time.monotonic()+30,lambda:None)
                self.assertEqual(tables.called,expected)
