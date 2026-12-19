"""Synthetic, offline Source QA trial safety and shared-loop regressions."""
from tests.support.model_targets import exact_target
import asyncio
import copy
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import httpx

from app.services import patient_record_sourceqa_service as trial
from app.services import patient_record_sourceqa_index as index
from app.services import patient_record_sourceqa_reading as reading
from app.services import source_qa_service as qa
from app.services.document_source_reading_service import ReadingBudget
from app.services.source_qa_contract import freeze,parse_answer,generation_system


def unit(text='血氧饱和度 98%', **kw):
    return dict(source_scope='patient_record',doc_id='d',parse_run_id='p',run_id='p',projection_id='projection',
        version_id='v',chunk_id='c',source_unit_id='u',candidate_id='c',text=text,
        source_identity={'doc_id':'d'},exact_evidence_scope={'doc_id':'d'},
        evidence_text_hash='hash',source_type='paragraph',structural_ref=None,
        paragraph_id='u',page_no=1,representation='full_text',doc_title='fixture',**kw)


def answer(text,completeness='answered'):
    return {'kind':'answer','body':text,'completeness':completeness}


class Safety(unittest.TestCase):
    def test_literal_source_and_answer_preserved(self):
        result=trial.publication(answer('血氧饱和度为98%[S1]'),{'S1':unit()})
        self.assertEqual(result['status'],'complete');self.assertEqual(result['source_ids'],['S1'])





    def test_sourceqa_parser_unknown_citation_and_incomplete_transport(self):
        for raw,complete in [(answer('事实[S9]'),True),(answer('事实[S1]'),False)]:
            with self.assertRaises(ValueError):parse_answer(json.dumps(raw),{'S1':unit()},transport_complete=complete)

    def test_scan_provenance_in_public_result(self):
        source=unit(scan_origin=True,recognition='ocr',page_handwriting_signal=True)
        c=dict(qa_run_id='qa',version_id='v')
        with patch('app.services.patient_record_qa_evidence.register',return_value={'tool_call_id':'qa','source_ref':'ref'}) as register, \
             patch('app.services.patient_record_qa_evidence.mark_returned'):
            result=trial.public_result(None,c,answer('血氧98%[S1]'),{'S1':source})
        self.assertIn('扫描识别',result['citations'][0]['notice'])
        self.assertIn('疑似手写',result['citations'][0]['notice'])
        self.assertEqual(register.call_args.kwargs['text'],source['text'])
        self.assertTrue(register.call_args.kwargs['scan_origin'])

    def test_citation_changed_since_read_is_rejected(self):
        with patch.object(reading,'live',return_value=({}, {}, {})), \
             patch.object(index,'hydrate',return_value=[unit(text='changed')]):
            with self.assertRaisesRegex(ValueError,'CITATION_CHANGED'):
                reading.revalidate(None,{}, {'S1':unit()})

    def test_text_table_does_not_claim_verified_columns(self):
        source=unit(text='时间 血氧\n11:00 98',reading_status='text_table_no_verified_columns')
        view=qa.model_sources({'S1':source},'source-qa/v2')[0]
        self.assertEqual(view['text'],source['text']);self.assertEqual(view['citation'],'S1')
        with self.assertRaisesRegex(ValueError,'requires_read_row'):
            parse_answer(json.dumps(dict(kind='table',source='S1',column='时间',equals='11:00',output_column='血氧')),
                         {'S1':source},transport_complete=True)






class Fix3Deadline(unittest.TestCase):
    def test_patient_override_and_shared_knowledge_budget(self):
        from app.services.source_qa_contract import freeze
        context=dict(user_id='u',session_id='s',document_id='d',parse_run_id='p',
                     version_id='v',version_revision=1,page_manifest='m',file_sha256='sha')
        settings=SimpleNamespace(reranker_reuse_probe_enabled=False,source_qa_cpu_probe_reuse_enabled=False)
        with patch('app.core.config.get_settings',return_value=settings):
            with patch.dict(os.environ,{},clear=False):
                os.environ.pop('PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS',None)
                default=reading.freeze_context(context,'q',[])
            with patch.dict(os.environ,{'PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS':'300'}):
                extended=reading.freeze_context(context,'q',[])
                kb=freeze(question='q',actor='u',session_id='s',context={'documents':[]},history=[],scope={})
        self.assertEqual(default['deadline_seconds'],360)
        self.assertEqual(extended['deadline_seconds'],300)
        self.assertEqual(kb['deadline_seconds'],360)
        for key in ('max_calls','max_supplements','max_corrections','max_read_bytes','max_input_bytes'):
            self.assertEqual(default[key],extended[key])
        for value in ('361','59','nope'):
            with self.subTest(value=value),patch.dict(os.environ,{'PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS':value}),patch('app.core.config.get_settings',return_value=settings):
                with self.assertRaises(ValueError):reading.freeze_context(context,'q',[])


class Indexing(unittest.TestCase):
    def test_identity_changes_with_page_or_version_not_session(self):
        c=dict(version_id='v',version_revision=1,document_id='d',parse_run_id='p',page_manifest='m',file_sha256='sha')
        self.assertEqual(index.projection(c),index.projection({**c,'session_id':'other'}))
        for k in c:self.assertNotEqual(index.projection(c),index.projection({**c,k:'changed'}))

    def test_cross_version_hit_rejected_before_read(self):
        c=dict(version_id='v',version_revision=1,document_id='d',parse_run_id='p',page_manifest='m',file_sha256='sha')
        good=unit();good['projection_id']=index.projection(c)
        with patch.object(index,'page_units',return_value=[good]):
            self.assertEqual(index.hydrate(None,c,{}, {},[good])[0]['text'],good['text'])
            for key in ['doc_id','run_id','source_scope','projection_id','evidence_text_hash']:
                with self.subTest(key=key),self.assertRaises(ValueError):
                    index.hydrate(None,c,{}, {},[{**good,key:'other'}])

    def test_index_not_ready_after_partial_vector_write(self):
        v={'status':'active'};c={'version_id':'v'}
        with patch.object(index.access,'version',return_value=v),patch.object(index,'index_context',return_value=(c,{'parse_run_id':'p'})), \
             patch.object(index,'authorize_retrieval_transmission'), \
             patch.object(index.processing,'page_rows',return_value=[{'status':'success','artifact_path':'a','page_no':1}]), \
             patch.object(index,'page_units',return_value=[unit()]), \
             patch('app.retrieval.pg_fts.upsert_retrieval_chunks',return_value=1), \
             patch('app.retrieval.vector_qdrant.upsert_semantic_chunks',return_value=0),patch.object(index,'execute') as write:
            with self.assertRaisesRegex(ValueError,'VECTOR_INCOMPLETE'):index.build_index(None,'v',object())
            write.assert_not_called()

    def test_placeholder_vectors_never_indexed_for_trial(self):
        from app.retrieval import vector_qdrant as vector
        with patch('app.retrieval.vector_qdrant.embed_texts_with_diagnostics',return_value=([[.1]],'placeholder',{})), \
             patch.object(vector,'_qdrant_request') as remote:
            with self.assertRaisesRegex(ValueError,'EMBEDDING_NOT_AUTHORIZED'):
                vector._upsert_qdrant_points('http://invalid','isolated',[unit()],raise_on_error=True)
            remote.assert_not_called()

    def test_patient_record_vectors_after_upstream_403(self):
        from app.llm import embedding
        from app.retrieval import vector_qdrant as vector

        chunks = [unit("片段甲"), {**unit("片段乙"), "chunk_id": "c2"}]
        settings = SimpleNamespace(
            embedding_model_name="fixture-model", embedding_api_key="fixture-key",
            embedding_api_base="https://embedding.invalid/v1", embedding_dim=3,
            embedding_timeout_seconds=2.0,
        )
        request = httpx.Request("POST", "https://embedding.invalid/v1/embeddings")
        rejected = httpx.Response(403, request=request, json={"error": {"type": "upstream_error"}})
        expected = [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
        single_replies = [
            httpx.Response(200, request=request, json={"data": [{"index": 0, "embedding": values}]})
            for values in expected
        ]
        for recovered, replies in ((True, [rejected, *single_replies]), (False, [rejected, rejected])):
            with self.subTest(recovered=recovered), \
                    patch.object(embedding, "get_settings", return_value=settings), \
                    patch.object(embedding.httpx, "post", side_effect=replies) as post, \
                    patch.object(vector, "_get_embed_dim", return_value=3), \
                    patch.object(vector, "_qdrant_request", return_value=(200, {})) as write:
                if recovered:
                    self.assertEqual(
                        vector._upsert_qdrant_points("http://invalid", "isolated", chunks, raise_on_error=True),
                        2,
                    )
                    write.assert_called_once()
                    method, _url, payload = write.call_args.args
                    self.assertEqual(method, "PUT")
                    self.assertEqual(
                        [(p["payload"]["chunk_id"], p["vector"]) for p in payload["points"]],
                        [("c", expected[0]), ("c2", expected[1])],
                    )
                else:
                    with self.assertRaisesRegex(ValueError, "EMBEDDING_NOT_AUTHORIZED"):
                        vector._upsert_qdrant_points("http://invalid", "isolated", chunks, raise_on_error=True)
                    write.assert_not_called()
                self.assertEqual(post.call_count, len(replies))

    def test_missing_endpoint_allowlist_blocks(self):
        with patch.dict(os.environ,{'PATIENT_RECORD_SOURCEQA_RETRIEVAL_ENDPOINTS':''}), \
             patch('app.core.config.get_settings',return_value=SimpleNamespace(embedding_model_name='test-embedding',embedding_api_base='http://embedding',qdrant_url='http://vectors')), \
             patch('app.services.reranker_settings_service.resolve_reranker_settings',return_value=SimpleNamespace(reranker_enabled=False)):
            with self.assertRaisesRegex(ValueError,'ENDPOINT_NOT_AUTHORIZED'):index.authorize_retrieval_transmission(None)

    def test_reader_preserves_anchors_neighbor_and_budget(self):
        a=unit();b={**unit('否认胸痛'),'chunk_id':'b','source_unit_id':'b'}
        with patch.object(reading,'live',return_value=({'directory':{'items':[]}}, {}, {})), \
             patch.object(index,'hydrate',return_value=[a]),patch.object(index,'page_units',return_value=[b,a]):
            budget=ReadingBudget(max_total_bytes=len(a['text'].encode()),max_actions=3)
            rows,trace=reading.read(None,{},[a],budget,lambda:None)
            self.assertEqual(rows,[a]);self.assertFalse(trace['complete']);self.assertEqual(budget.action_count,1)


class Routing(unittest.TestCase):
    def test_switch_default_and_unknown(self):
        with patch.dict(os.environ,{},clear=True):self.assertEqual(trial.engine_choice(),'six_step')
        with patch.dict(os.environ,{'PATIENT_RECORD_QA_ENGINE':'source_qa'}):self.assertEqual(trial.engine_choice(),'source_qa')
        with patch.dict(os.environ,{'PATIENT_RECORD_QA_ENGINE':'bad'}):
            with self.assertRaises(ValueError):trial.engine_choice()

    def test_exact_model_resolution_never_updates_global_routes(self):
        row=dict(model_name='qwen3.8-27b',model_alias='qwen',api_base='http://model',capabilities=['chat'])
        resolved=exact_target(model_name='qwen3.8-27b',api_base='http://model',api_key='fixture')
        with patch.object(trial,'get_conn',return_value=MagicMock()),patch.object(trial,'fetch_all',return_value=[row]), \
             patch('app.core.config.get_settings',return_value=SimpleNamespace(llm_mock_mode=False,llm_enabled=True)), \
             patch('app.services.llm_registry_service.resolve_provider_for_exact_task_route',return_value=resolved), \
             patch('app.services.llm_registry_service.get_config_version',return_value=1), \
             patch('app.services.llm_registry_service.upsert_task_route',side_effect=AssertionError('route mutation')), \
             patch.dict(os.environ,{'PATIENT_RECORD_QA_COMPARISON_MODEL':'deepseek-v4-flash'}):
            target=trial.model_target(task_name='default_agent_turn_v1',source_context={},
                policy={'model':{'configured':True,'endpoint':'http://model','mode':'local_trusted'}})
        self.assertEqual(target.model_name,'qwen3.8-27b');self.assertEqual(target.qwen36_thinking_mode,'disabled')
        self.assertTrue(target.exact_route);self.assertEqual(target.task_name,'default_agent_turn_v1')

    def test_missing_exact_route_cannot_fallback(self):
        with patch.object(trial, 'get_conn', return_value=MagicMock()), \
             patch('app.core.config.get_settings', return_value=SimpleNamespace(llm_mock_mode=False,llm_enabled=True)), \
             patch('app.services.llm_registry_service.resolve_provider_for_exact_task_route', side_effect=ValueError('route_missing')), \
             patch('app.llm.registry_runtime.resolve_chat_completion_target', side_effect=AssertionError('fallback')):
            with self.assertRaisesRegex(ValueError, 'route_missing'):
                trial.model_target(task_name='default_agent_turn_v1',source_context={},policy={})

    def test_unexpected_generation_task_fails(self):
        for task in ['document_model_general_answer']:
            with self.assertRaisesRegex(ValueError,'TASK_UNKNOWN'):
                trial.model_target(task_name=task,source_context={},policy={})


class SharedLoop(unittest.IsolatedAsyncioTestCase):
    async def test_kb_and_patient_same_prompt_citations_and_call_count(self):
        frozen=freeze(question='血氧是多少',actor='u',session_id='s',context={'documents':[{'source_document_id':'d'}]},history=[],scope={})
        target=exact_target(model_name='qwen3.8-27b',qwen36_thinking_mode='off',api_base='http://model',task_name='default_agent_turn_v1',resolved=None)
        outputs=[]
        async def stream(*a,**kw):
            outputs.append(kw['messages'])
            yield SimpleNamespace(type='text',data=json.dumps(answer('血氧98%[S1]'),ensure_ascii=False))
            yield SimpleNamespace(type='terminal_receipt',data={'stop_reason':'stop'})
        for patient in [False,True]:
            checkpoint=MagicMock();finish=MagicMock();resolver=MagicMock(return_value=target)
            with patch.object(qa,'get_conn',return_value=MagicMock()),patch.object(qa,'retrieve',return_value=([unit()],{})), \
                 patch.object(qa,'revalidate'),patch('app.llm.chat_stream.stream_chat_completion_to_target',stream), \
                 patch('app.services.source_qa_service.resolve_source_qa_target',resolver):
                result=await qa.execute_source_qa(frozen,turn_id='t',token='token',runtime_run_id='r',
                    checkpoint_fn=checkpoint,finish_fn=finish,**({'resolve_target':resolver} if patient else {}))
            self.assertTrue(result['completed']);self.assertEqual(resolver.call_count,1)
            self.assertEqual(finish.call_args.args[2]['source_ids'],['S1'])
            calls=[c.kwargs['calls'] for c in checkpoint.call_args_list if 'calls' in c.kwargs]
            self.assertEqual(calls,[1])
        self.assertEqual(outputs[0],outputs[1])
        self.assertEqual(outputs[0][0]['content'],generation_system(frozen['version'],frozen['operation_notice_policy'],frozen['evidence_policy'],frozen['answer_fidelity_policy'],frozen.get('recognition_policy'),frozen.get('self_contained_policy'),frozen.get('section_context_policy')))

    async def test_switch_dispatch_only_frozen_engine(self):
        from app.services import patient_record_qa_store as store
        from unittest.mock import AsyncMock
        accepted=({'engine':'source_qa'}, {}, {})
        with patch.object(trial,'execute_run',new_callable=AsyncMock) as run:
            with patch.dict(os.environ,{'PATIENT_RECORD_QA_ENGINE':'six_step'}):
                await store.execute_run('s','u','r',accepted)
        run.assert_awaited_once_with('s','u','r',accepted)


class Scoring(unittest.TestCase):
    def test_body_scoring_not_whole_cited_table_and_legacy_unchanged(self):
        path=Path(__file__).resolve().parents[3]/'tasks/patient-record-platform/evaluation/phase2/prescore.py'
        spec=importlib.util.spec_from_file_location('trial_prescore',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        result={'engine':'source_qa','answer_body':'血氧98%[S1]\n另一项99%[S2]',
            'citations':[{'citation':'S1','excerpt':'血氧98% 其他无关事实999','page_no':1}]}
        facts=module.answer_facts(result)
        self.assertEqual(len(facts),1);self.assertNotIn('999',module.answer_blob(facts[0]))
        legacy={'facts':[{'text':'事实','excerpts':['原文']} ]}
        self.assertEqual(module.answer_facts(legacy),legacy['facts'])
        self.assertIn('原文',module.answer_blob(legacy['facts'][0]))


if __name__=='__main__':unittest.main()


class Pipeline(unittest.TestCase):
    def test_real_patient_dual_layer_admission_read_and_source_projection(self):
        import time
        from contextlib import ExitStack
        from app.services import document_dual_layer_rag_service as dual
        c=dict(user_id='u',session_id='s',qa_run_id='q',binding_id='b',encounter_id='e',version_id='v',
            revision=1,version_revision=1,document_id='d',parse_run_id='p',page_manifest='m',file_sha256='sha',directory={'items':[]})
        source=unit();source['projection_id']=index.projection(c)
        frozen=reading.freeze_context(c,'血氧是多少',[])
        def rerank(query,rows,**kw):return [{**r,'_rerank_score':.9} for r in rows]
        with ExitStack() as stack:
            stack.enter_context(patch.object(reading,'get_conn',return_value=MagicMock()))
            stack.enter_context(patch.object(index,'authorize',return_value=(c,{},{})))
            stack.enter_context(patch.object(index,'require_index'))
            stack.enter_context(patch.object(index,'authorize_retrieval_transmission'))
            stack.enter_context(patch.object(index,'page_units',return_value=[source]))
            stack.enter_context(patch('app.retrieval.pg_fts.search_retrieval_chunks_fts',return_value=[source]))
            stack.enter_context(patch('app.retrieval.vector_qdrant.search_semantic_remote',return_value=[source]))
            stack.enter_context(patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs',return_value=({'query_vector':[1.],'semantic_enabled':True},{'strategy':'existing_kb'})))
            original=dual.retrieve_dual_layer_candidates
            stack.enter_context(patch.object(dual,'retrieve_dual_layer_candidates',side_effect=lambda *a,**kw:original(*a,rerank_fn=rerank,**kw)))
            units,trace=reading.retrieve(frozen,'血氧是多少',ReadingBudget(),time.monotonic()+10,lambda:None)
        self.assertEqual(len(units),1)
        self.assertEqual(trace['retrieval']['retrieval_status'],'complete')
        sources={};qa.admit_units(frozen,sources,units)
        self.assertEqual(qa.model_sources(sources,frozen['version'])[0]['text'],source['text'])

    def test_six_step_default_reaches_existing_engine(self):
        from app.services import patient_record_qa_store as store
        from unittest.mock import AsyncMock
        class StopExisting(Exception):pass
        context={'version_id':'v','model_name':'qwen3.8-27b'}
        with patch('app.services.patient_record_models.resolve_model', return_value=exact_target(model_name='qwen3.8-27b')), patch.object(store,'QAService',side_effect=StopExisting) as old,patch.object(trial,'execute_run',new_callable=AsyncMock) as new:
            with self.assertRaises(StopExisting):asyncio.run(store.execute_run('s','u','r',(context,{},{})))
        old.assert_called_once();new.assert_not_called()


class DurableAdapter(unittest.IsolatedAsyncioTestCase):
    async def test_general_adapter_exception_persists_terminal_without_chat(self):
        from app.services import patient_record_run_context as contexts
        c=dict(general_run_id='run',user_id='u',qa_run_id='q',version_id='v')
        durable={};writes=[]
        def write(conn,sql,params):
            writes.append(sql)
            durable['state']=json.loads(params[0])
        with patch.object(trial,'get_conn',return_value=MagicMock()), \
             patch.object(contexts,'new_qa_context',return_value=(c,{'upload_sequence':1,'created_at':'fixture'},{})), \
             patch.object(contexts,'revalidate'), \
             patch.object(trial,'execute',side_effect=write), \
             patch('app.services.patient_record_qa_store.execute',side_effect=write), \
             patch.object(trial,'fetch_one',side_effect=lambda *a:{'state_json':json.dumps(durable['state'])}), \
             patch.object(trial,'execute_run',side_effect=ValueError('replay failure')):
            result=await trial.execute_general_run('run','问题')
        self.assertEqual(result['status'],'failed');self.assertEqual(durable['state']['status'],'failed')
        self.assertEqual(result['citations'],[]);self.assertEqual(result['answer_body'],'')
        self.assertFalse(any('chat_messages' in sql for sql in writes))

    async def test_general_adapter_keeps_enhanced_partial_handwriting_and_no_chat_writes(self):
        from contextlib import ExitStack
        from app.services import patient_record_run_context as contexts
        from app.services import patient_record_qa_evidence as evidence
        c=dict(general_run_id='run',user_id='u',qa_run_id='q',encounter_id='e',version_id='v',
               version_revision=1,document_id='d',parse_run_id='p',page_manifest='m',file_sha256='sha')
        durable={};receipts={};writes=[]
        def write(conn,sql,params):
            writes.append(sql)
            if 'UPDATE patient_record_qa_runs' in sql:durable['state']=json.loads(params[0])
        def receipt_write(conn,sql,params):
            if 'INSERT' in sql:receipts[params[0]]=json.loads(params[2])
            else:
                qa_id,refs,call_id,user_id=params
                for ref in [refs] if isinstance(refs,str) else refs:
                    row=receipts.get(ref)
                    if row and row['qa_run_id']==qa_id and row['tool_call_id']==call_id and row['returned_to']==user_id:
                        row['returned']=True
        enhanced_fields=dict(semantic_review='not_performed',publication_outcome='partial',
            publication_issues=['未经独立核验'],answer_segments=[{'text':'部分结果，需核对'}])
        async def replay(frozen,**kwargs):
            self.assertEqual(frozen['patient_record_context']['general_run_id'],'run')
            self.assertNotIn('session_id',frozen['patient_record_context'])
            kwargs['checkpoint_fn']('q','q',sources={'S1':unit(scan_origin=True,recognition='ocr',
                page_handwriting_signal=True,handwriting_notice='疑似手写，请人工核对')},enhanced=enhanced_fields)
            kwargs['finish_fn']('q','q',answer('血氧98%[S1]',completeness='partial'))
            self.assertTrue(all(not r['returned'] for r in receipts.values()))  # outer delivery is still pending
        with ExitStack() as stack:
            stack.enter_context(patch.object(trial,'get_conn',return_value=MagicMock()))
            stack.enter_context(patch.object(contexts,'new_qa_context',return_value=(c,{'upload_sequence':1,'created_at':'fixture'},{})))
            outer_gate=stack.enter_context(patch.object(contexts,'revalidate',return_value=(c,{},{})))
            stack.enter_context(patch.object(trial,'fetch_one',side_effect=lambda *a:
                {'cancel_requested':False,'state_json':json.dumps(durable['state'])}))
            stack.enter_context(patch.object(trial,'execute',side_effect=write))
            stack.enter_context(patch('app.services.patient_record_qa_store.execute',side_effect=write))
            stack.enter_context(patch.object(evidence,'execute',side_effect=receipt_write))
            stack.enter_context(patch.object(reading,'live',return_value=(c,{},{})))
            stack.enter_context(patch.object(reading,'revalidate'))
            stack.enter_context(patch.object(reading,'warm_reranker'))
            result=await trial.execute_general_run('run','血氧是多少',execute_source_qa_fn=replay)
        self.assertEqual(result['status'],'partial');self.assertEqual(result['general_run_id'],'run')
        for k,v in enhanced_fields.items():self.assertEqual(result[k],v)
        self.assertIn('疑似手写',result['citations'][0]['notice'])
        self.assertIn('扫描识别',result['citations'][0]['notice'])
        self.assertTrue(result['citations'][0]['returned'])
        outer_gate.assert_called_once();self.assertTrue(outer_gate.call_args.kwargs['lock'])
        self.assertEqual(durable['state']['status'],'partial')
        self.assertFalse(any('chat_messages' in sql for sql in writes))

    async def test_general_authorization_is_exact_patient_scope_without_session(self):
        from app.services.document_retrieval_gateway import RequestedScope
        from app.services import patient_record_run_context as contexts
        c=dict(general_run_id='run',user_id='u',qa_run_id='q',encounter_id='e',version_id='v',document_id='d')
        auth=reading.auth_for({'patient_record_context':c})
        self.assertEqual(auth.kind,'patient_record');self.assertIsNone(auth.session_id)
        self.assertEqual(auth.persisted_run_id,'run')
        with patch.object(contexts,'revalidate',return_value=(c,{'status':'active'},{})) as gate:
            index.authorize(None,auth,RequestedScope(requested_doc_ids=('d',)))
            for scope in (RequestedScope(requested_doc_ids=('foreign',)),
                          RequestedScope(requested_doc_ids=('d','foreign')),
                          RequestedScope(requested_doc_ids=('d',),all_readable=True)):
                with self.assertRaises(ValueError):index.authorize(None,auth,scope)
            self.assertEqual(gate.call_count,1)

    async def test_publishes_body_and_registered_citations_atomically(self):
        from contextlib import ExitStack
        c=dict(engine='source_qa',user_id='u',session_id='s',qa_run_id='q',binding_id='b',encounter_id='e',version_id='v',
            revision=1,version_revision=1,document_id='d',parse_run_id='p',page_manifest='m',file_sha256='sha')
        state=dict(status='running',question='血氧是多少',recent=[],upload_sequence=1,uploaded_at='fixture',message_id='message')
        target=exact_target(model_name='qwen3.8-27b',qwen36_thinking_mode='disabled',qwen36_thinking_source=trial.CONFIG_SOURCE,api_base='http://model',task_name='default_agent_turn_v1',resolved=object(),source_context={'source_kind':'patient_record','source_id':'v'})
        async def stream(*a,**kw):
            payload=json.loads(kw['messages'][1]['content'])
            if 'candidates' in payload:
                value={}
            elif 'evidence_hash' in payload:
                value=dict(candidate_hash=payload['candidate']['candidate_hash'],evidence_hash=payload['evidence_hash'],
                    support_assessment='complete',answer_support='direct',task_completeness='complete',applicability_boundary='within_source_scope',
                    segment_reviews=[dict(segment_id='segment-1',verdict='supported',evidence_refs=['S1'])])
            else:value=answer('血氧98%[S1]')
            yield SimpleNamespace(type='text',data=json.dumps(value))
            yield SimpleNamespace(type='terminal_receipt',data={'stop_reason':'stop'})
        with ExitStack() as stack:
            stack.enter_context(patch.object(reading,'warm_reranker'))
            stack.enter_context(patch.object(trial,'get_conn',return_value=MagicMock()))
            stack.enter_context(patch.object(qa,'get_conn',return_value=MagicMock()))
            stack.enter_context(patch.object(trial,'fetch_one',return_value={'cancel_requested':False,'state_json':'{"status":"running"}'}))
            stack.enter_context(patch.object(trial,'execute'))
            stack.enter_context(patch.object(reading,'live',return_value=(c,{},{})))
            final_check=stack.enter_context(patch.object(reading,'revalidate'))
            stack.enter_context(patch.object(qa,'revalidate'))
            stack.enter_context(patch.object(qa,'retrieve',return_value=([unit()],{})))
            model_resolver=stack.enter_context(patch.object(trial,'model_target',return_value=target))
            stack.enter_context(patch.object(index.processing,'processing_policy',return_value={'model':{'configured':True,'endpoint':'http://model','mode':'local_trusted'}}))
            stack.enter_context(patch('app.llm.chat_stream.stream_chat_completion_to_target',stream))
            structured=stack.enter_context(patch('app.llm.client.get_llm_client'))
            structured.return_value.call_structured.return_value=({}, {'llm_mode':'remote'})
            writes=stack.enter_context(patch('app.services.patient_record_qa_store.execute'))
            receipts=stack.enter_context(patch('app.services.patient_record_qa_evidence.execute'))
            await trial.execute_run('s',object(),'q',(c,state,{}))
        model_resolver.assert_called_once()
        final_check.assert_called_once()
        self.assertTrue(final_check.call_args.kwargs['lock'])
        self.assertEqual(state['result']['answer_body'],'血氧98%[S1]')
        self.assertEqual(state['result']['citations'][0]['excerpt'],'血氧饱和度 98%')
        self.assertTrue(state['result']['citations'][0]['returned'])
        self.assertEqual(state['result']['calls'],3)
        self.assertEqual(state['result']['semantic_review'],'passed')
        self.assertEqual(state['result']['answerability_runtime_mode'],'legacy')
        self.assertEqual({s['role'] for s in state['result']['steps']},{'generation','answerability','semantic_review'})
        self.assertTrue(all(s['thinking']=='disabled' and s['elapsed_seconds']>=0 for s in state['result']['steps']))
        self.assertTrue(all(s['status']=='completed' and s['model']=='qwen3.8-27b'
                            and s['thinking_source']==trial.CONFIG_SOURCE for s in state['result']['steps']))
        self.assertIn('UPDATE chat_messages',writes.call_args.args[1])
        self.assertEqual(writes.call_args.args[2][0],state['result']['answer_body'])
        self.assertEqual(receipts.call_count,2)  # insert receipt then mark returned
