import unittest
from app.services.source_qa_contract import freeze, validate_frozen, parse_answer, resolve_mode, VERSION


class SourceQaContractTests(unittest.TestCase):
    def test_new_default_and_old_mode(self):
        self.assertEqual(resolve_mode({}, None, enabled=True), "enhanced")
        new = {"source_qa_preferences": {"default": VERSION}}
        self.assertEqual(resolve_mode(new, None, enabled=True), "source_qa")
        self.assertEqual(resolve_mode(new, None, enabled=False), "enhanced")
        self.assertEqual(resolve_mode(new, "enhanced", enabled=True), "enhanced")
        self.assertEqual(resolve_mode(new, None, enabled=True, has_task=True), "enhanced")
        for mode, enabled, task in [("source_qa", False, False), ("source_qa", True, True), ("write", True, False)]:
            with self.assertRaises(ValueError):
                resolve_mode(new, mode, enabled=enabled, has_task=task)

    def test_frozen_authority(self):
        f = freeze(question="q", actor="u", session_id="s", context={}, history=[], scope={})
        validate_frozen(f)
        self.assertEqual(f["semantic_review"], "not_performed")
        f["allowed_effect"] = "write"
        with self.assertRaises(ValueError): validate_frozen(f)

    def test_outer_wrapping_only(self):
        raw = '{"kind":"answer","body":"原文事实[S1]","completeness":"answered"}'
        for value in [raw, "```json\n" + raw, "```json\n" + raw + "\n```"]:
            self.assertEqual(parse_answer(value, {"S1": {}}, transport_complete=True)["source_ids"], ["S1"])
        for value in [raw[:-1], raw + raw, raw + "说明", '[1]', '{"kind":"answer","kind":"answer"}', '{"x":NaN}']:
            with self.assertRaises(ValueError): parse_answer(value, {}, transport_complete=True)
        with self.assertRaises(ValueError): parse_answer(raw, {"S1": {}}, transport_complete=False)
        with self.assertRaises(ValueError): parse_answer(raw, {"S2": {}}, transport_complete=True)

    def test_insufficient_does_not_require_fake_reference(self):
        result = parse_answer('{"kind":"answer","body":"本次没有提供人数，无法计算。","completeness":"insufficient"}', {}, transport_complete=True)
        self.assertEqual(result["source_ids"], [])
        self.assertNotIn("supported", result)

    def test_lookup_cannot_authorize_code_or_url(self):
        for query in ["https://example.com", "SELECT * FROM patients"]:
            import json
            with self.assertRaises(ValueError):
                parse_answer(json.dumps({"kind":"lookup","query":query}), {}, transport_complete=True)


if __name__ == "__main__": unittest.main()

class SourceQaIntegrationBoundaries(unittest.TestCase):
    def test_table_choice_is_not_code_or_unknown_source(self):
        import json
        value={"kind":"table","source":"S1","column":"类别","equals":"设备","output_column":"名称"}
        parse_answer(json.dumps(value), {"S1":{"source_type":"table_row"}}, transport_complete=True)
        for source in [{}, {"S1":{"source_type":"paragraph"}}]:
            with self.assertRaises(ValueError): parse_answer(json.dumps(value), source, transport_complete=True)
        value['sql']='select anything'
        with self.assertRaises(ValueError): parse_answer(json.dumps(value), {"S1":{"source_type":"table_row"}}, transport_complete=True)

    def test_checkpoint_audit_after_cancel_does_not_authorize_effects(self):
        from unittest.mock import patch, MagicMock
        from app.services import source_qa_service as q
        f=freeze(question='q',actor='u',session_id='s',context={},history=[],scope={})
        row={'state':'running','dispatch_context_json':{'source_qa':f,'source_qa_execution':{'token':'t','cancelled':True,'deadline_epoch':0}}}
        conn=MagicMock();cm=MagicMock();cm.__enter__.return_value=conn
        with patch.object(q,'get_conn',return_value=cm),patch.object(q,'fetch_one',return_value=row),patch.object(q,'execute') as execute:
            with self.assertRaises(ValueError):q.checkpoint('id','t',calls=1)
            self.assertFalse(any(str(c.args[1]).startswith('UPDATE') for c in execute.call_args_list))
            q.checkpoint('id','t',audit_only=True,attempts=[{'raw':'partial','terminal':{}}])
            self.assertTrue(row['dispatch_context_json']['source_qa_execution']['cancelled'])
            self.assertEqual(len(row['dispatch_context_json']['source_qa_execution']['attempts']),1)
            with self.assertRaises(ValueError):q.checkpoint('id','other',audit_only=True,attempts=[])

    def test_already_claimed_turn_cannot_generate_again(self):
        from unittest.mock import patch, MagicMock
        import asyncio
        from app.services import source_qa_service as q
        cm=MagicMock();cm.__enter__.return_value=MagicMock()
        row={'state':'running','dispatch_context_json':{'source_qa':{}}}
        with patch.object(q,'get_conn',return_value=cm),patch.object(q,'fetch_one',return_value=row),patch.object(q,'retrieve') as retrieve:
            self.assertEqual(asyncio.run(q.run_source_qa_job({},'id')),{'claimed':False})
            retrieve.assert_not_called()

class SourceQaIssuanceTests(unittest.TestCase):
    def test_empty_reader_handles_do_not_collapse_members_or_versions(self):
        from app.services.source_qa_service import admit_units
        f={'hash':'h'};sources={}
        def unit(chunk,version='p'):
            return {'candidate_id':'','doc_id':'d','parse_run_id':version,'projection_id':version,
                'chunk_id':chunk,'source_unit_id':chunk,'evidence_text_hash':'hash',
                'source_identity':{'chunk':chunk,'version':version},'text':'same words'}
        admit_units(f,sources,[unit('one'),unit('two')]);self.assertEqual(len(sources),2)
        admit_units(f,sources,[unit('one')]);self.assertEqual(len(sources),2)
        admit_units(f,sources,[unit('one','other')]);self.assertEqual(len(sources),3)
        self.assertEqual(len({u['candidate_id'] for u in sources.values()}),3)
        self.assertTrue(all(u['candidate_id'].startswith('unit:') for u in sources.values()))

class SourceQaScopeProjectionTests(unittest.TestCase):
    def test_accept_uses_existing_scope_member_policy_projection(self):
        from unittest.mock import patch
        from app.services import source_qa_service as q
        context={'documents':[{'source_document_id':'d'}]}
        member={'source_document_id':'d','medical_evidence_contract':{'schema_version':'verified-test-policy'}}
        with patch('app.services.agent_controlled_excerpt_contract_service.build_composable_qfo_contract',return_value={'document_context':context}), patch('app.services.document_source_quote_publication_service.controlled_scope_documents',return_value=[member]) as project, patch.object(q,'fetch_all',return_value=[]):
            f=q.accept_context(None,session={'session_id':'s'},actor='u',is_admin=False,question='q',scope={})
        project.assert_called_once()
        self.assertEqual(f['context']['documents'][0]['medical_evidence_contract'],member['medical_evidence_contract'])
        validate_frozen(f)

class SourceQaSelectedScopeTests(unittest.TestCase):
    def test_explicit_set_with_count_and_modifier(self):
        from app.services.agent_composable_delivery_service import freeze_delivery_requirement as resolve
        docs=[{'source_document_id':'a','document_title':'甲手册.pdf'},{'source_document_id':'b','document_title':'乙制度.pdf'}]
        for text in ['分别依据所选两份资料说明各自规定。','根据所选的两份文档比较规定。','依据所选资料回答。']:
            value=resolve(text,docs,selected_document_ids=['a','b'],selected_source_classes=True)
            self.assertFalse(value['needs_clarification'],text)
            self.assertEqual(set(value['target_document_ids']),{'a','b'})
        self.assertTrue(resolve('依据所选三份资料回答。',docs,selected_document_ids=['a','b'],selected_source_classes=True)['needs_clarification'])
        self.assertTrue(resolve('依据所选两份资料和《不存在的版本》回答。',docs,selected_document_ids=['a','b'],selected_source_classes=True)['needs_clarification'])
        self.assertTrue(resolve('依据所选两份资料回答。',docs,selected_document_ids=[],selected_source_classes=True)['needs_clarification'])
        self.assertTrue(resolve('依据所选两份资料回答。',docs,selected_document_ids=['a','b'])['needs_clarification'])

class SourceQaExactPagesTests(unittest.TestCase):
    def test_exact_location_does_not_prepare_query_embedding(self):
        from unittest.mock import MagicMock, patch
        import time
        from app.services import source_qa_service as q
        from app.services.document_source_reading_service import ReadingBudget
        frozen={'question':'依据所选资料第2页至第3页回答','actor_user_id':'u','chat_session_id':'s','context':{'documents':[{'source_document_id':'d'}]}}
        cm=MagicMock();cm.__enter__.return_value=MagicMock()
        with patch.object(q,'get_conn',return_value=cm),patch('app.services.document_retrieval_gateway._deadline_connection',side_effect=lambda c,b:c),patch('app.services.document_source_reading_service.read_exact_source_pages',return_value={'citeable_units':[],'status':'partial_page_members'}) as read,patch('app.services.agent_controlled_excerpt_tool_service._controlled_retrieval_kwargs',side_effect=AssertionError('must not prepare embedding')) as prepare:
            _,trace=q.retrieve(frozen,frozen['question'],ReadingBudget(),time.monotonic()+20,lambda:None)
        prepare.assert_not_called();read.assert_called_once();self.assertEqual(read.call_args.kwargs['pages'],[2,3])
        self.assertEqual(trace['retrieval']['status'],'exact_location_no_embedding')

class SourceQaHistoryTests(unittest.TestCase):
    def test_history_metadata_does_not_bypass_live_source_acl(self):
        from app.services.chat_message_adapter import core_to_ui_messages
        import json
        row={'message_id':'m','role':'assistant','message_type':'text','content':'未独立语义核验：事实[S1]','artifact_json':json.dumps({'source_qa':{'version':VERSION,'turn_id':'t','semantic_review':'not_performed','sources':{'S1':{'title':'title','page':1,'text':'private original excerpt'}}}})}
        view=core_to_ui_messages([row])[0]
        self.assertEqual(view['content'],row['content'])
        self.assertEqual(view['sourceQa']['sources'],{'S1':{'title':'title','page':1,'locator':None}})
        self.assertNotIn('private original excerpt',json.dumps(view))
