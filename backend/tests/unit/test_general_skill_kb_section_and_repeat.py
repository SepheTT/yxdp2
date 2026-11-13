"""Ordinary published skills: bound section reads and retained loop results."""
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import deep_agent_tool_runtime_service as runtime
from app.services import general_task_service as tasks
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB, project_marker_citations
from app.services.tool_runtime import read_skill_kb_section_tool as reader
from app.services.tool_runtime.kb_citation_audit import audit_kb_citations
from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
from app.services.tool_runtime.run_tool_context import RunToolContext
from tests.unit.test_skill_tool_loop_budget import tool_call
from tests.unit.test_tool_runtime_host_search_kb import _canonical, _dispatch_ctx


@dataclass
class Exact:
    doc_id: str = 'bound'
    active_parse_run_id: str = 'parse'
    active_projection_id: str = 'projection'


class OrdinarySectionTests(unittest.TestCase):
    def setUp(self):
        self.registry = HostReceiptRegistry(request_id='run', run_id='run', scope=SCOPE_SKILL_KB)
        self.dispatch = _dispatch_ctx({'skill_id':'skill', 'tool_runtime_tools_json':_canonical()})
        self.dispatch.knowledge_receipt_registry = self.registry
        self.ctx = RunToolContext(run_id='run', user_id='user', is_admin=False)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch('app.services.document_section_organize.bound_item', return_value=None))
        self.stack.enter_context(patch('app.services.library_access_service.resolve_readable_doc_ids_for_skill',
            return_value=['bound']))
        self.scope = self.stack.enter_context(patch.object(reader, 'resolve_retrieval_scope',
            return_value=SimpleNamespace(canonical_scopes=[Exact()])))
        def fetch(conn, sql, params):
            if 'FROM retrieval_chunks' in sql:
                self.assertEqual(params[1], ['bound'])
                return dict(chunk_id='chunk', doc_id='bound', source_ref_json={}, page_no=1) if params[0] == 'chunk' else None
            return {'doc_title': '绑定资料'}
        self.stack.enter_context(patch.object(reader, 'fetch_one', side_effect=fetch))
        self.stack.enter_context(patch.object(reader, 'ordered_children', return_value=[dict(
            kb_chunk_id='chunk', page_no=1, section_path_json=['评分'], source_unit_id='unit',
            source_ref_json={'table_id':'table'}, ir_order=0, chars=5000)]))
        self.open = self.stack.enter_context(patch.object(reader, 'open_canonical_children',
            return_value=[dict(doc_id='bound', chunk_id='chunk', page_no=1, text='甲'*4500+'续读原文',
                parse_run_id='parse', projection_id='projection')]))
        with patch.object(runtime, 'build_search_skill_kb_runtime_tool', return_value=None):
            tools = runtime._build_tool_runtime_tool_set(run_ctx=self.ctx, dispatch_ctx=self.dispatch)
        self.execute = lambda args: tools.dispatch(reader.NAME, args)

    def test_late_continuation_and_long_original_are_citable(self):
        first = self.execute({'source_chunk_id':'chunk', 'max_chars':4500}).payload
        second = self.execute({'continuation':first['continuation']}).payload
        self.assertTrue(first['ok'], first)
        self.assertTrue(second['complete'], second)
        refs = [p['results'][0]['source_ref'] for p in (first, second)]
        self.assertNotEqual(*refs)
        self.assertEqual(len(self.registry.get(refs[0]).excerpt), 4500)
        self.assertEqual(self.registry.get(refs[1]).excerpt, '续读原文')
        text, grounding, _ = project_marker_citations(self.registry, '结论[[source:'+refs[1]+']]')
        self.assertEqual(text, '结论')
        self.assertEqual(grounding['sources'][0]['document_id'], 'bound')
        for quote in ('甲'*4400, '续读原文'):
            outcome = audit_kb_citations('依据：《绑定资料》第1页 原文：“'+quote+'”',
                self.dispatch.kb_search_audit, registry=self.registry)
            self.assertEqual(outcome.warnings, [], outcome)
        outcome = audit_kb_citations('依据：《绑定资料》第1页 原文：“未交付原文”',
            self.dispatch.kb_search_audit, registry=self.registry)
        self.assertTrue(outcome.warnings)
        requested = self.scope.call_args.args[2]
        self.assertEqual(requested.requested_doc_ids, ('bound',))
        self.assertFalse(requested.all_readable)

    def test_foreign_chunk_and_document_name_cannot_be_opened(self):
        for args in ({'source_chunk_id':'foreign'}, {'document_name':'公共库资料'}):
            result = self.execute(args).payload
            self.assertFalse(result['ok'], result)
        self.open.assert_not_called()
        self.assertFalse(self.registry.receipts)

    def test_optional_evidence_ledger_accepts_section_originals(self):
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
        self.dispatch.evidence_ledger = EvidenceTokenLedger(run_id='run')
        payload = self.execute({'source_chunk_id':'chunk'}).payload
        item = payload['results'][0]
        token = self.dispatch.evidence_ledger.resolve(item['evidence_token_id'])
        self.assertEqual(token.tool_name, reader.NAME)
        self.assertEqual(token.quote_text, item['content'])
        self.assertEqual(token.source_chunk_id, 'chunk')

    def test_empty_binding_does_not_fall_back_to_public_library(self):
        with patch('app.services.library_access_service.resolve_readable_doc_ids_for_skill', return_value=[]):
            self.scope.return_value = SimpleNamespace(canonical_scopes=[])
            result = self.execute({'document_name':'绑定资料'}).payload
        self.assertFalse(result['ok'])
        self.assertEqual(self.scope.call_args.args[2].requested_doc_ids, ())
        self.assertFalse(self.scope.call_args.args[2].all_readable)
        self.open.assert_not_called()


class OrdinaryRepeatTests(unittest.TestCase):
    def exercise(self, *, max_steps=20, change_query=False):
        seen, reads = [], []
        with TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            cfg = SimpleNamespace(sandbox_image='test', sandbox_timeout_seconds=120,
                storage_root=root, sandbox_staged_dir=root)
            for name, value in [('get_settings', cfg), ('stage_input_files', root)]:
                stack.enter_context(patch.object(runtime, name, return_value=value))
            stack.enter_context(patch.object(runtime, 'cleanup_staged_dir'))
            stack.enter_context(patch('app.services.common_result_exit_service.submission_input', return_value={'input':'合成输入'}))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.resolve_effective_backend', return_value='none'))
            stack.enter_context(patch('app.services.sandbox_build_service.get_active_packages_for_prompt', return_value={'python':[], 'npm':[]}))
            stack.enter_context(patch('app.services.general_agent_runtime_service._get_artifacts_dir', return_value=root/'artifacts'))
            def build_tools(*, dispatch_ctx, **kwargs):
                def read(args):
                    reads.append(deepcopy(args))
                    dispatch_ctx.kb_read_progress['bound'] = dict(document_name='绑定资料', complete=False,
                        notice='未读完：第2页内仍有未交付原文')
                    return ToolDispatchResult(dict(ok=True, results=[dict(content='已交付原文')]))
                names = ('search_skill_kb', 'read_skill_kb_section')
                return RuntimeToolSet(schemas=[dict(type='function', function=dict(name=n,
                    parameters=dict(type='object', properties=dict(query=dict(type='string'))))) for n in names],
                    executors={n:read for n in names})
            stack.enter_context(patch.object(runtime, '_build_tool_runtime_tool_set', side_effect=build_tools))
            def model(messages, tools, **kwargs):
                seen.append((deepcopy(messages), deepcopy(tools)))
                if not tools or change_query and len(seen) >= 5:
                    return dict(content='基于已交付原文完成部分答复；绑定资料第2页尚未读到，相关项需人工。')
                return dict(tool_calls=[tool_call(args={'query':str(len(seen)) if change_query else '评分'})])
            stack.enter_context(patch.object(tasks, '_call_llm_with_tools', side_effect=model))
            result = runtime.run_tool_runtime_agent(run_id='synthetic', system_prompt='按原文评分', user_input='合成输入',
                bound_files=[], agent_policy={'max_steps':max_steps}, version_meta={
                    'skill_id':'ordinary', 'output_schema':{'result_contract':{'kind':'text'}}})
        return result, seen, reads

    def test_fifth_identical_call_finalizes_with_retained_originals_and_gaps(self):
        result, seen, reads = self.exercise()
        self.assertEqual(result['status'], 'success', result)
        self.assertEqual(len(reads), 4)
        self.assertEqual(len(seen), 6)
        self.assertEqual(seen[-1][1], [])
        self.assertTrue(any('已交付原文' in str(m.get('content')) for m in seen[-1][0] if m['role']=='tool'))
        self.assertTrue(any('绑定资料：未读完' in str(m.get('content')) for m in seen[-1][0]))
        self.assertIn('tool_loop_tool_call_repeated_reached', result['warnings'])
        self.assertIn('绑定资料：未读完：第2页内仍有未交付原文', result['warnings'])
        self.assertIn('第2页尚未读到', result['output'])
        steps = result['trace']['steps']
        self.assertEqual([s['repeat_count'] for s in steps if s.get('tool')=='tool_call_repeat_warning'], [2,3])
        self.assertEqual(next(s for s in steps if s.get('tool')=='tool_loop_finalize')['reason'], 'tool_call_repeated')
        for messages, _ in seen[2:4]:
            self.assertTrue(any('[宿主重复检索提醒]' in str(m.get('content'))
                and 'read_skill_kb_section' in str(m.get('content')) for m in messages))

    def test_max_steps_uses_the_same_toolless_finalization(self):
        result, seen, reads = self.exercise(max_steps=1)
        self.assertEqual(len(reads), 1)
        self.assertEqual(seen[-1][1], [])
        self.assertIn('tool_loop_max_steps_reached', result['warnings'])

    def test_distinct_queries_do_not_trigger_repeat_stop(self):
        result, _, reads = self.exercise(change_query=True)
        self.assertEqual(len(reads), 4)
        self.assertFalse(any(s.get('tool', '').startswith('tool_call_repeat') for s in result['trace']['steps']))
