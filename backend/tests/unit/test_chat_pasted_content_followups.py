"""Permission-bounded title aliases and actionable length refusals."""
import unittest
from unittest.mock import patch
from app.services.agent_composable_delivery_service import freeze_delivery_requirement
from app.services.chat_content_work_context_service import resolve_content_source, ContentWorkContextError

class PastedContentFollowupTests(unittest.TestCase):
    def doc(self, doc_id, title):
        return {'source_document_id': doc_id, 'document_title': title}

    def test_unique_short_title_normalizes_wrappers_extension_spacing_and_width(self):
        docs=[self.doc('a', '部门规章－处方 管理办法．ＰＤＦ')]
        for title in ['处方管理办法', '处方 管理办法.pdf', '部门规章-处方管理办法', '类别-处方管理办法']:
            result=freeze_delivery_requirement('依据《'+title+'》比较',docs)
            self.assertFalse(result['needs_clarification'])
            self.assertEqual(['a'],result['target_document_ids'])

    def test_multiple_matches_offer_candidates_without_binding(self):
        docs=[self.doc('a','部门规章-处方管理办法.pdf'),self.doc('b','科室-处方管理办法.docx')]
        result=freeze_delivery_requirement('依据《处方管理办法》回答',docs)
        self.assertTrue(result['needs_clarification'])
        self.assertEqual([],result['target_document_ids'])
        self.assertEqual(['a','b'],[d['document_id'] for d in result['title_candidates']])

    def test_bare_exact_title_wins_over_prefixed_short_title(self):
        # An exactly named document is the user's choice; category-prefix
        # matching is only a fallback when no exact title exists.
        docs=[self.doc('a','处方管理办法.pdf'),self.doc('b','部门-处方管理办法.pdf')]
        result=freeze_delivery_requirement('依据《处方管理办法》回答',docs)
        self.assertFalse(result['needs_clarification'])
        self.assertEqual(['a'],result['target_document_ids'])
        self.assertFalse(result.get('title_candidates'))

    def test_zero_match_preserves_clarification(self):
        result=freeze_delivery_requirement('依据《不存在的办法》回答',[self.doc('a','甲.pdf')])
        self.assertTrue(result['needs_clarification'])
        self.assertEqual([],result['target_document_ids'])
        self.assertFalse(result.get('title_candidates'))

    def test_explicit_readable_scope_excludes_other_users_candidate(self):
        docs=[self.doc('a','部门-处方管理办法.pdf'),self.doc('private','私有-处方管理办法.pdf')]
        result=freeze_delivery_requirement('依据《处方管理办法》回答',docs,selected_document_ids=['a'])
        self.assertEqual(['a'],result['target_document_ids'])
        self.assertFalse(result['needs_clarification'])
        self.assertNotIn('private',str(result))

    def test_versions_remain_ambiguous_until_named(self):
        docs=[self.doc('old','部门-处方管理办法(2012版).pdf'),self.doc('new','部门-处方管理办法(2019版).pdf')]
        result=freeze_delivery_requirement('依据《处方管理办法》回答',docs)
        self.assertTrue(result['needs_clarification'])
        self.assertEqual([],result['target_document_ids'])
        exact=freeze_delivery_requirement('依据《处方管理办法(2019版)》回答',docs)
        self.assertEqual(['new'],exact['target_document_ids'])
        missing=freeze_delivery_requirement('依据《处方管理办法(2020版)》回答',docs)
        self.assertTrue(missing['needs_clarification'])

    def test_request_cap_remains_24000_and_never_truncates(self):
        for length in [24000,24001]:
            original='x'*(length-4)+'尾部标记'
            kwargs=dict(context={'original_request':original},content_source={'kind':'request'},input_text='execute',session_id='s',user_id='u',role='member',launch_contract=None)
            if length==24000:
                result=resolve_content_source(object(),**kwargs)
                self.assertEqual(original,result['input_text'])
            else:
                with self.assertRaises(ContentWorkContextError) as caught:
                    resolve_content_source(object(),**kwargs)
                self.assertEqual('content_source_too_large',caught.exception.code)
                for phrase in ['24000','拆分','上传','文件']:
                    self.assertIn(phrase,str(caught.exception))

    def test_combined_source_cap_has_same_actionable_message(self):
        context={'schema_version':1,'previous_answer':{'message_id':'m','source_text':'x'*24000,'source_text_sha256':'hash','source_citations':[]}}
        with self.assertRaises(ContentWorkContextError) as caught:
            resolve_content_source(object(),context=context,content_source={'kind':'previous_answer'},input_text='edit',session_id='s',user_id='u',role='member',launch_contract=None)
        for phrase in ['24000','拆分','上传','文件']:
            self.assertIn(phrase,str(caught.exception))

    def test_model_capacity_refusal_happens_before_stream_and_does_not_mutate_input(self):
        import copy
        from app.services.agent_model_gateway_service import _admit_chat_input, AgentModelGatewayError
        from app.services.tool_loop_budget import ToolLoopBudgetExceeded
        request={'context':{'messages':[{'role':'user','content':'x'*24001+'TAIL'}]},'options':{}}
        before=copy.deepcopy(request)
        with patch('app.llm.chat_stream._build_payload',return_value=({'messages':request['context']['messages']},{})), patch('app.services.runtime_limits.admit_target_payload',side_effect=ToolLoopBudgetExceeded('input_cap')):
            with self.assertRaises(AgentModelGatewayError) as caught:
                _admit_chat_input(request,object())
        self.assertEqual('agent_chat_input_too_large',caught.exception.code)
        self.assertEqual(413,caught.exception.status_code)
        self.assertEqual(before,request)

    def test_readable_scope_is_resolved_before_short_title_matching(self):
        from types import SimpleNamespace
        from backend.tests.unit.test_document_source_quote_publication_service import _base_context
        from app.services import agent_controlled_excerpt_contract_service as contracts
        doc={**_base_context(),'document_title':'部门-处方管理办法.pdf'}
        def rows(conn, query, params):
            if 'SELECT role,content' in query:
                return []
            self.assertEqual(['doc-1'],params[0], 'private document must never enter the title inventory')
            return [{'doc_id':'doc-1','file_id':'file-1'}]
        with patch.object(contracts,'composable_qfo_runtime_available',return_value=True), patch('app.services.agent_composable_delivery_service.label_title_aliases',return_value=({},set())), patch('app.services.library_access_service.resolve_readable_doc_ids',return_value=['doc-1']) as acl, patch.object(contracts,'fetch_all',side_effect=rows), patch.object(contracts,'resolve_library_document_chat_contexts',return_value={'file-1': doc}), patch.object(contracts,'get_settings',return_value=SimpleNamespace(document_source_quote_retrieval_strategy='lexical_only',document_source_quote_semantic_external_authorized=False)):
            result=contracts.build_composable_qfo_contract(object(),chat_session_id='s',actor_user_id='reader-a',is_admin=False,kb_scope={'doc_ids':['doc-1','other-user-doc']},user_request='依据《处方管理办法》回答')
        acl.assert_called_once_with(unittest.mock.ANY,user_id='reader-a',is_admin=False)
        requirement=result['document_context']['delivery_requirement']
        self.assertFalse(requirement['needs_clarification'])
        self.assertEqual(['doc-1'],requirement['target_document_ids'])
        self.assertNotIn('other-user-doc',str(result))

    def test_ambiguity_notice_lists_authorized_titles_and_ids_without_source_claims(self):
        from backend.tests.unit.test_document_source_quote_publication_service import _bound_context
        from app.services.document_source_quote_publication_service import fixed_controlled_excerpt_result
        docs=[self.doc('a','部门-处方管理办法.pdf'),self.doc('b','科室-处方管理办法.pdf')]
        context=_bound_context()
        context['delivery_requirement']=freeze_delivery_requirement('依据《处方管理办法》回答',docs)
        result=fixed_controlled_excerpt_result(context,status='clarification_required',retrieval_status='complete',failure_kind='agent_controlled_document_reference_ambiguous')
        text=result['publication']['body_markdown']
        for doc in docs:
            self.assertIn(doc['document_title'],text)
            self.assertIn(doc['source_document_id'],text)
        self.assertEqual([],result['publication']['sources'])

class PastedContentFrontendFollowupTests(unittest.TestCase):
    def test_length_notice_and_persisted_failure_view(self):
        import os,shutil,subprocess
        from pathlib import Path
        root=Path(__file__).resolve().parents[3]
        node=shutil.which('node')
        self.assertIsNotNone(node,'Node is required; this regression must not skip')
        for script in ['src/lib/chat-review-failure.test.ts','src/lib/assistantTurnView.test.ts']:
            result=subprocess.run([node,'node_modules/tsx/dist/cli.mjs',script],cwd=root/'frontend',capture_output=True,text=True)
            self.assertEqual(0,result.returncode,result.stdout+result.stderr)
