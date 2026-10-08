"""Offline regressions for the middle-machine failures; no remote model calls."""
import ast
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import uuid

from langgraph.graph import StateGraph, START, END
from app.graph.state import GraphState
from app.retrieval import pg_fts, pg_qdrant_stack
from app.services import source_qa_contract as contract, source_qa_service as qa
from app.services import llm_registry_service as registry
from app.core.database import get_conn

ROOT = Path(__file__).resolve().parents[3]


class RetrievalDDLTests(unittest.TestCase):
    def test_no_schema_call_in_any_retrieval_runtime_function(self):
        # Inspect every function, not only the originally reported index path.
        paths = [Path(module.__file__) for module in (pg_fts, pg_qdrant_stack)]
        paths.append(ROOT / 'backend/scripts/check_kb_index_health.py')
        for path in paths:
            tree = ast.parse(path.read_text())
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name != 'ensure_pg_schema':
                    calls = [n.func.id for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
                    self.assertNotIn('ensure_pg_schema', calls, node.name)

    def test_original_read_lock_then_case_index_can_complete(self):
        key = 'middle-' + uuid.uuid4().hex
        with get_conn() as reader:
            reader.execute('SELECT 1 FROM retrieval_chunks LIMIT 1')
            with patch.object(pg_fts, 'ensure_pg_schema', side_effect=AssertionError('runtime DDL')), \
                 patch.object(pg_qdrant_stack, 'upsert_semantic_chunks', return_value=1):
                # Separate writer; timeout makes the original Python wait bounded.
                original = pg_fts._connect
                def writer():
                    conn = original()
                    conn.execute("SET lock_timeout='500ms'")
                    return conn
                with patch.object(pg_fts, '_connect', side_effect=writer):
                    self.assertEqual(pg_qdrant_stack.index_case_chunks(run_id=key,
                        chunks=[{'chunk_id': key, 'text': '离线处方检索回归'}]), 1)
                self.assertEqual(reader.execute('SELECT count(*) AS n FROM retrieval_chunks WHERE run_id=%s', (key,)).fetchone()['n'], 1)
                self.assertGreater(pg_fts.count_retrieval_chunks(source_scope='case'), 0)
            reader.rollback()
        pg_fts.delete_retrieval_chunks_by_run(key, source_scope='case')


class GraphConfigTests(unittest.TestCase):
    def test_real_stategraph_keeps_config_through_two_nodes(self):
        seen = []
        graph = StateGraph(GraphState)
        def capture(state):
            seen.append(state['llm_config_version'])
            return {'status': 'running'}
        graph.add_node('first', capture); graph.add_node('second', capture)
        graph.add_edge(START, 'first'); graph.add_edge('first', 'second'); graph.add_edge('second', END)
        result = graph.compile().invoke({'run_id': 'offline', 'llm_config_version': 42})
        self.assertEqual(seen, [42, 42]); self.assertEqual(result['llm_config_version'], 42)

    def test_workflow_inputs_and_writes_are_declared(self):
        for name in ('app/graph/workflow.py', 'app/services/review_service.py'):
            tree = ast.parse((ROOT / 'backend' / name).read_text())
            keys = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'GraphState':
                    keys.update(k.arg for k in node.keywords)
                if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == 'state' and isinstance(node.ctx, ast.Store) and isinstance(node.slice, ast.Constant):
                    keys.add(node.slice.value)
            self.assertFalse(keys - GraphState.__annotations__.keys())


class RouteSeedTests(unittest.TestCase):
    def test_missing_route_uses_enabled_default_and_versions_only_insert(self):
        with patch.object(registry, 'fetch_all', return_value=[]), patch.object(registry, 'fetch_one', side_effect=[None,
                {'model_id': 'default', 'capabilities': ['chat']}, {'model_id': 'default'}]) as fetch, \
             patch.object(registry, '_require_active_model') as validate, \
             patch.object(registry, '_bump_config_version', return_value=12) as bump, \
             patch.object(registry, '_after_config_write') as invalidate:
            self.assertTrue(registry.ensure_general_authoring_task_route(MagicMock())['changed'])
            self.assertIn('ON CONFLICT (task_name) DO NOTHING', fetch.call_args.args[1])
            validate.assert_called_once(); bump.assert_called_once(); invalidate.assert_called_once()

    def test_existing_route_is_preserved(self):
        with patch.object(registry, 'fetch_one', return_value={'model_id': 'custom'}) as fetch, \
             patch.object(registry, '_assert_registry_model_allowed') as validate, \
             patch.object(registry, '_bump_config_version') as bump:
            self.assertEqual(registry.ensure_general_authoring_task_route(MagicMock()), {'changed': False, 'model_id': 'custom'})
            fetch.assert_called_once(); validate.assert_called_once(); bump.assert_not_called()

    def test_missing_default_and_forbidden_target_fail_closed(self):
        with patch.object(registry, 'fetch_all', return_value=[]), patch.object(registry, 'fetch_one', side_effect=[None, None]):
            with self.assertRaises(registry.ProviderNotConfigured): registry.ensure_general_authoring_task_route(MagicMock())
        from app.core.forbidden_models import ForbiddenModelError
        with patch.object(registry, 'fetch_all', return_value=[]), patch.object(registry, 'fetch_one', side_effect=[None, {'model_id': 'bad', 'capabilities': ['chat']}]), \
             patch.object(registry, '_require_active_model', side_effect=ForbiddenModelError('model_forbidden')):
            with self.assertRaises(ForbiddenModelError): registry.ensure_general_authoring_task_route(MagicMock())


class RouteSeedPGTests(unittest.TestCase):
    def test_real_registry_missing_seed_preserve_and_no_qualification_fabrication(self):
        # Dedicated transaction in TEST_PG_DSN; restore all rows by rollback.
        with get_conn() as conn:
            conn.execute("DELETE FROM llm_task_routing WHERE task_name=%s", (registry.GENERAL_CAPABILITY_AUTHORING_ROUTE,))
            conn.execute("UPDATE llm_model_registry SET is_default_chat=false")
            key = uuid.uuid4().hex
            provider, model = 'middle-provider-' + key, 'middle-model-' + key
            conn.execute("""INSERT INTO llm_provider(provider_id,provider_name,display_name,provider_type,api_base,
                api_key_cipher,api_key_kid,status) VALUES(%s,%s,'Offline','openai_compatible','https://unused.invalid',
                'offline-not-a-key','offline','enabled')""", (provider, provider))
            conn.execute("""INSERT INTO llm_model_registry(model_id,provider_id,model_alias,model_name,display_name,
                capabilities,status,is_default_chat) VALUES(%s,%s,%s,'qwen3.8-27b','Offline','["chat"]','enabled',true)""", (model, provider, model))
            before = conn.execute('SELECT count(*) FROM llm_capability_health').fetchone()['count']
            self.assertTrue(registry.ensure_general_authoring_task_route(conn)['changed'])
            row = conn.execute('SELECT * FROM llm_task_routing WHERE task_name=%s', (registry.GENERAL_CAPABILITY_AUTHORING_ROUTE,)).fetchone()
            self.assertEqual(row['model_id'], model); self.assertTrue(row['is_bootstrap'])
            self.assertFalse(registry.ensure_general_authoring_task_route(conn)['changed'])
            self.assertEqual(conn.execute('SELECT * FROM llm_task_routing WHERE task_name=%s', (registry.GENERAL_CAPABILITY_AUTHORING_ROUTE,)).fetchone(), row)
            self.assertEqual(conn.execute('SELECT count(*) FROM llm_capability_health').fetchone()['count'], before)
            conn.rollback()


class AnswerContractTests(unittest.TestCase):
    def parse(self, body, sources=None, **kwargs):
        value = {'kind': 'answer', 'body': body, 'completeness': 'answered', **kwargs.pop('fields', {})}
        return contract.parse_answer(json.dumps(value), sources or {}, transport_complete=True, **kwargs)

    def test_self_contained_requires_explicit_policy_and_never_cites(self):
        self.assertEqual(self.parse('5', allow_self_contained=True, fields={'basis':'self_contained'})['source_ids'], [])
        with self.assertRaises(ValueError): self.parse('5', fields={'basis':'self_contained'})
        with self.assertRaises(ValueError): self.parse('5[S1]', {'S1':{}}, allow_self_contained=True, fields={'basis':'self_contained'})
        with self.assertRaises(ValueError): self.parse('奥美拉唑适用于该患者。', allow_self_contained=True)
        self.assertEqual(self.parse('资料中的结论[S1]', {'S1':{}})['source_ids'], ['S1'])

    def test_page_citation_checks_exact_delivered_page_before_normalization(self):
        result = self.parse('结论[S1, P16][S9, P4]', {'S1':{'page_no':16}, 'S9':{'page_no':4}}, normalize_citation_ranges=True)
        self.assertEqual(result['body'], '结论[S1][S9]'); self.assertEqual(result['source_ids'], ['S1','S9'])
        self.assertEqual(len(result['citation_normalizations']), 2)
        for sources in ({'S1':{'page_no':15}}, {'S1':{}}, {}, {'S1':{'page_no':True}}):
            with self.assertRaises(ValueError): self.parse('结论[S1, P16]', sources, normalize_citation_ranges=True)
        with self.assertRaises(ValueError): self.parse('结论[S1, P16]', {'S1':{'page_no':16}})

    def test_policy_frozen_and_medical_rule_explicit(self):
        frozen = contract.freeze(question='2+3等于几',actor='u',session_id='s',context={},history=[],scope={})
        contract.validate_frozen(frozen)
        system = contract.generation_system(contract.VERSION, self_contained_policy=frozen['self_contained_policy'])
        self.assertIn('所有医学/药学结论', system); self.assertIn('没有资料不代表问题无需资料', system)
        legacy = dict(frozen); legacy.pop('self_contained_policy'); legacy.pop('hash'); legacy['hash']=contract.digest(legacy)
        contract.validate_frozen(legacy)
        with self.assertRaises(ValueError): qa.parse_with_name_fallback(json.dumps({'kind':'answer','body':'5','completeness':'answered','basis':'self_contained'}), {}, legacy, None)

    def test_actual_loop_arithmetic_and_followup_without_documents(self):
        previous = []
        for question, body in [('2+3等于几','5'),('再乘2','10')]:
            frozen = contract.freeze(question=question,actor='u',session_id='s',context={},history=previous,scope={})
            finished = MagicMock()
            async def stream(*args, **kwargs):
                payload = json.loads(kwargs['messages'][1]['content'])
                self.assertEqual(payload['history_for_understanding_only'], previous)
                self.assertEqual(payload['sources'], [])
                yield SimpleNamespace(type='text', data=json.dumps({'kind':'answer','body':body,'completeness':'answered','basis':'self_contained'}))
                yield SimpleNamespace(type='terminal_receipt',data={'stop_reason':'stop'})
            target = SimpleNamespace(model_name='qwen3.8-27b',qwen36_thinking_mode='off',api_base='https://unused.invalid',task_name='default_agent_turn_v1',resolved=None)
            with patch.object(qa,'get_conn',return_value=MagicMock()), patch.object(qa,'revalidate'), \
                 patch.object(qa,'retrieve') as retrieve, patch('app.llm.chat_stream.stream_chat_completion_to_target',side_effect=stream):
                result = asyncio.run(qa.execute_source_qa(frozen,turn_id='t',token='x',runtime_run_id='r',checkpoint_fn=MagicMock(),finish_fn=finished,resolve_target=lambda **kw:target))
                self.assertEqual(result, {'completed':True}); retrieve.assert_not_called()
                self.assertEqual(finished.call_args.args[2]['body'], body)
                self.assertEqual(finished.call_args.args[2]['source_ids'], [])
            previous.extend([{'role':'user','content':question},{'role':'assistant','content':body}])

    def test_actual_loop_unsourced_medical_answer_is_never_published(self):
        frozen = contract.freeze(question='奥美拉唑的适应证是什么',actor='u',session_id='s',context={},history=[],scope={})
        finished = MagicMock()
        async def stream(*args, **kwargs):
            yield SimpleNamespace(type='text', data=json.dumps({'kind':'answer','body':'治疗胃病。','completeness':'answered'}))
            yield SimpleNamespace(type='terminal_receipt',data={'stop_reason':'stop'})
        target = SimpleNamespace(model_name='qwen3.8-27b',qwen36_thinking_mode='off',api_base='https://unused.invalid',task_name='default_agent_turn_v1',resolved=None)
        with patch.object(qa,'get_conn',return_value=MagicMock()), patch.object(qa,'revalidate'), \
             patch('app.llm.chat_stream.stream_chat_completion_to_target',side_effect=stream) as outbound:
            result = asyncio.run(qa.execute_source_qa(frozen,turn_id='t',token='x',runtime_run_id='r',checkpoint_fn=MagicMock(),finish_fn=finished,resolve_target=lambda **kw:target))
        self.assertFalse(result['completed']); self.assertIsNone(finished.call_args.args[2])
        self.assertIn('answer_requires_source',finished.call_args.kwargs['error'])
        self.assertEqual(outbound.call_count,2)

    def test_page_form_published_by_real_generation_loop_without_retry(self):
        frozen = contract.freeze(question='原文结论',actor='u',session_id='s',context={'documents':[{'source_document_id':'d'}]},history=[],scope={})
        finished = MagicMock()
        async def stream(*args, **kwargs):
            yield SimpleNamespace(type='text', data=json.dumps({'kind':'answer','body':'原文结论[S1, P16]。','completeness':'answered'}))
            yield SimpleNamespace(type='terminal_receipt',data={'stop_reason':'stop'})
        target = SimpleNamespace(model_name='qwen3.8-27b',qwen36_thinking_mode='off',api_base='https://unused.invalid',task_name='default_agent_turn_v1',resolved=None)
        def admit(frozen,sources,units):sources.update({'S1':{'page_no':16,'text':'原文结论'}})
        with patch.object(qa,'get_conn',return_value=MagicMock()), patch.object(qa,'revalidate'), \
             patch.object(qa,'retrieve',return_value=([],{'reads':[]})), patch.object(qa,'admit_units',side_effect=admit), \
             patch.object(qa,'model_sources',return_value=[]), \
             patch('app.llm.chat_stream.stream_chat_completion_to_target',side_effect=stream) as outbound:
            result = asyncio.run(qa.execute_source_qa(frozen,turn_id='t',token='x',runtime_run_id='r',checkpoint_fn=MagicMock(),finish_fn=finished,resolve_target=lambda **kw:target))
        self.assertTrue(result['completed']); self.assertEqual(outbound.call_count,1)
        self.assertEqual(finished.call_args.args[2]['body'],'原文结论[S1]。')
        self.assertEqual(finished.call_args.args[2]['source_ids'],['S1'])


if __name__ == '__main__': unittest.main()
