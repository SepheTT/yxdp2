"""Selected upload-name compatibility on A; external storage is an offline substitute."""
import copy
import unittest
from unittest.mock import patch

from app.services.agent_composable_delivery_service import freeze_delivery_requirement
from app.services import agent_controlled_excerpt_contract_service as contracts
from app.services import document_composable_chat_service as fixed
from app.services.agent_runtime_contracts import canonical_sha256


def document(identity, title):
    return dict(source_document_id=identity, document_id=identity, document_title=title,
                context_type='document_source_qa', source_owner_type='library_document',
                library_file_id='f-'+identity, source_file_id='f-'+identity,
                source_file_sha256='sha256:file-'+identity, parse_run_id='parse',
                document_ir_hash='sha256:ir', retrieval_projection_id='projection')


class SelectedCopyTitleTests(unittest.TestCase):
    def resolve(self, title, filename, selected=('d',)):
        return freeze_delivery_requirement('依据《'+title+'》说明', [document('d', filename)],
                                           selected_document_ids=selected)

    def test_original_q1(self):
        question='依据《儿童流感诊疗及预防指南》说明：流感潜伏期通常多久、平均多久？出现症状之前是否已经可能排毒？'
        docs=[document('d','儿童流感诊疗及预防指南(1).pdf')]
        before=copy.deepcopy(docs)
        r=freeze_delivery_requirement(question,docs,selected_document_ids=['d'])
        self.assertEqual(['d'],r['target_document_ids']); self.assertFalse(r['needs_clarification'])
        self.assertEqual(before,docs)
        self.assertEqual('selected-upload-copy-title/v1',r['title_resolution_policy'])
        self.assertEqual('composable-delivery-requirement/v1',r['schema_version'])

    def test_counter_extensions_nfkc_and_exact(self):
        for suffix in ['.pdf','(1).pdf','(999).DOC','（２）.ＤＯＣＸ','(8).md']:
            with self.subTest(suffix=suffix):
                r=self.resolve('借用制度','借用制度'+suffix)
                self.assertEqual(['d'],r['target_document_ids']); self.assertFalse(r['needs_clarification'])

    def test_rejected_counters_meaningful_parentheses_and_extensions(self):
        for suffix in ['(0).pdf','(01).pdf','(2020).pdf','(1000).pdf','(第二版).pdf',
                       '(第1卷).pdf','(儿童).pdf','(1).txt','(1) .pdf','(1)(2).pdf']:
            with self.subTest(suffix=suffix):self.assertTrue(self.resolve('制度','制度'+suffix)['needs_clarification'])
        for stem in ['制度卷','制度册','制度版','制度vol','制度volume','制度version']:
            with self.subTest(stem=stem):self.assertTrue(self.resolve(stem,stem+'(2).pdf')['needs_clarification'])

    def test_strip_only_last_counter_and_preserve_year(self):
        for title,filename in [('制度(2020)','制度(2020)(1).pdf'),('制度(1)','制度(1)(2).pdf')]:
            with self.subTest(title=title):self.assertFalse(self.resolve(title,filename)['needs_clarification'])
        self.assertTrue(self.resolve('制度(2021)','制度(2020)(1).pdf')['needs_clarification'])

    def test_none_and_empty_are_distinct_no_global_alias(self):
        for selection in [None,[],['other']]:
            with self.subTest(selection=selection):
                r=self.resolve('制度','制度(1).pdf',selection)
                self.assertEqual([],r['target_document_ids']);self.assertTrue(r['needs_clarification'])
        self.assertNotIn('title_resolution_policy',self.resolve('制度','制度.pdf',None))
        self.assertFalse(self.resolve('制度','制度.pdf',None)['needs_clarification'])
        self.assertTrue(self.resolve('制度','制度.pdf',[])['needs_clarification'])

    def test_unquoted_never_uses_copy_alias(self):
        docs=[document('d','制度(1).pdf')]
        for selected in [None,['d']]:
            r=freeze_delivery_requirement('根据制度说明',docs,selected_document_ids=selected)
            self.assertNotIn('d',r['target_document_ids'])
        r=freeze_delivery_requirement('根据制度(1)说明',docs,selected_document_ids=['d'])
        self.assertEqual(['d'],r['target_document_ids'])

    def test_exact_alias_and_multiple_copy_identity_collisions(self):
        for titles in [('制度.pdf','制度(1).pdf'),('制度(1).pdf','制度(2).pdf')]:
            docs=[document(str(i),t) for i,t in enumerate(titles)]
            r=freeze_delivery_requirement('根据《制度》',docs,selected_document_ids=['0','1'])
            self.assertTrue(r['needs_clarification'])
        # Duplicate representation of one authorized identity is not two documents.
        docs=[document('d','制度.pdf'),document('d','制度(1).pdf')]
        r=freeze_delivery_requirement('根据《制度》',docs,selected_document_ids=['d'])
        self.assertEqual(['d'],r['target_document_ids']);self.assertFalse(r['needs_clarification'])

    def test_mixed_titles_missing_title_and_scope_conflict(self):
        docs=[document('a','甲制度(1).pdf'),document('b','乙制度.pdf')]
        for question in ['比较《甲制度》和《乙制度》','比较《甲制度》和乙制度']:
            r=freeze_delivery_requirement(question,docs,selected_document_ids=['a','b'])
            self.assertEqual(['a','b'],r['target_document_ids']);self.assertFalse(r['needs_clarification'])
        for q in ['根据《乙制度》','比较《甲制度》和《乙制度》']:
            r=freeze_delivery_requirement(q,docs,selected_document_ids=['a'])
            self.assertTrue(r['needs_clarification']);self.assertNotIn('b',r['target_document_ids'])

    def test_history_alias_does_not_cross_topic_change(self):
        docs=[document('a','甲制度(1).pdf'),document('b','乙制度.pdf')]
        history=[{'role':'user','content':'根据《甲制度》说明'}]
        r=freeze_delivery_requirement('该资料如何规定',docs,history,selected_document_ids=['a','b'])
        self.assertEqual(['a'],r['target_document_ids'])
        history.append({'role':'user','content':'写会议通知'})
        self.assertTrue(freeze_delivery_requirement('该资料如何规定',docs,history,selected_document_ids=['a','b'])['needs_clarification'])


class BuilderAndFrozenTests(unittest.TestCase):
    def build(self, scope=None, *, readable=('d','other'), invalid=(), pinned=None, history=(), host=False):
        docs={'d':document('d','借用制度(1).pdf'),'other':document('other','其他制度.pdf')}
        def fetch(conn, query, params):
            if 'FROM kb_documents' not in query:return list(history)
            # Substitute database rows, but assert the real builder applies all filters.
            self.assertIn('d.is_searchable IS TRUE',query)
            self.assertIn("f.lifecycle_status='active'",query)
            if len(params)>1:
                self.assertIn('f.folder_id=ANY(%s)',query)
            return [{'doc_id':d,'file_id':'f-'+d} for d in params[0]
                    if d in docs and (len(params)==1 or 'allowed-collection' in params[1])]
        def resolve(conn, *, file_ids, **kw):
            self.assertEqual('u',kw['user_id']);self.assertFalse(kw['is_admin'])
            self.assertEqual(set(readable), kw['readable_doc_ids'])
            return {file_id: copy.deepcopy(docs[file_id[2:]]) for file_id in file_ids
                    if file_id[2:] not in invalid}
        with patch.object(contracts,'composable_qfo_runtime_available',return_value=True), \
             patch('app.services.agent_composable_delivery_service.label_title_aliases',return_value=({},set())), \
             patch('app.services.library_access_service.resolve_readable_doc_ids',return_value=list(readable)), \
             patch.object(contracts,'fetch_all',side_effect=fetch), \
             patch.object(contracts,'resolve_library_document_chat_contexts',side_effect=resolve), \
             patch('app.services.document_distillation_lifecycle_service.validate_pinned_source_context'), \
             patch.object(fixed,'require_available'):
            if host:
                from app.services import agent_runtime_phase6_host_service as host_service
                row=dict(run_id='r',attempt_id='a',chat_session_id='s',subject_user_id='u',department_id='dept',
                         current_user_message='根据《借用制度》说明',model_name='offline',
                         dispatch_context_json={'kb_scope':scope,'runtime_file_ids':['f-d']})
                with patch.object(host_service,'fetch_one',side_effect=lambda conn,sql,params: None if 'SELECT frozen_target_json FROM agent_host_runs' in sql else row), \
                     patch.object(contracts,'load_controlled_publication_contract',return_value=None), \
                     patch.object(fixed,'load_document_binding',return_value=None), \
                     patch.object(host_service,'create_host_run',side_effect=lambda conn,**kw: kw):
                    # Only the final persistence boundary is replaced. The real caller
                    # builds, binds and hashes the actual title contract.
                    return host_service.create_default_host_run_from_binding(object(),runtime_run_id='r',attempt_id='a')
            return contracts.build_composable_qfo_contract(object(),chat_session_id='s',actor_user_id='u',
                is_admin=False,kb_scope=scope,pinned_document_context=pinned,
                user_request='根据《借用制度》说明')

    def requirement(self,c):return c['document_context']['delivery_requirement']

    def test_explicit_scope_and_mixed_invalid_follow_original_builder(self):
        for ids in [['d'],['d','invalid'],['d','other']]:
            c=self.build({'doc_ids':ids},invalid=('other',))
            self.assertEqual(['d'],self.requirement(c)['target_document_ids'])
            self.assertFalse(self.requirement(c)['needs_clarification'])
        self.assertIsNone(self.build({'doc_ids':['invalid']}))
        self.assertIsNone(self.build({'doc_ids':['d']},readable=[]))
        self.assertIsNone(self.build({'doc_ids':['d']},invalid=['d']))
        c=self.build({'doc_ids':['other']})
        self.assertTrue(self.requirement(c)['needs_clarification'])

    def test_empty_none_and_collection_only_do_not_qualify_alias(self):
        for scope in [None,{}, {'doc_ids':[]}, {'collection_ids':['allowed-collection']}]:
            c=self.build(scope)
            self.assertTrue(self.requirement(c)['needs_clarification'])
            self.assertNotIn('title_resolution_policy',self.requirement(c))
        self.assertIsNone(self.build({'doc_ids':['d'],'collection_ids':['wrong']}))
        self.assertFalse(self.requirement(self.build({'doc_ids':['d'],'collection_ids':['allowed-collection']}))['needs_clarification'])

    def test_pinned_scope_overrides_requested_docs_and_revalidates_acl(self):
        pinned=fixed.bind_document_context(document('d','借用制度(1).pdf'))
        c=self.build({'doc_ids':['other'],'collection_ids':['wrong']},pinned=pinned)
        self.assertEqual(['d'],self.requirement(c)['target_document_ids'])
        from app.services.document_structure_contract import FIGURE_TEXT_POLICY
        self.assertEqual([{**pinned,'figure_text_policy':FIGURE_TEXT_POLICY}],c['document_context']['documents'])
        with self.assertRaisesRegex(ValueError,'FORBIDDEN'):
            self.build(pinned=pinned,readable=['other'])
        bad=copy.deepcopy(pinned);bad['parse_run_id']='other'
        with self.assertRaisesRegex(ValueError,'scope_invalid'):self.build(pinned=bad)

    def test_new_and_legacy_frozen_load_without_recomputing_and_tamper_rejected(self):
        new=self.build({'doc_ids':['d']})
        legacy=self.build(None)  # A behavior and marker-free frozen requirement
        for original in [new,legacy]:
            frozen={'composable_qfo_contract':original,'composable_qfo_contract_hash':canonical_sha256(original)}
            with patch.object(contracts,'fetch_one',return_value={'frozen_target_json':frozen}), \
                 patch('app.services.agent_composable_delivery_service.freeze_delivery_requirement',side_effect=AssertionError('must not re-resolve')):
                loaded=contracts.load_composable_qfo_contract_for_run(object(),run_id='r',chat_session_id='s',actor_user_id='u')
                self.assertEqual(original,loaded)
                self.assertIsNone(contracts.load_composable_qfo_contract_for_run(object(),run_id='r',chat_session_id='wrong',actor_user_id='u'))
                frozen['composable_qfo_contract']=copy.deepcopy(original)
                frozen['composable_qfo_contract']['document_context']['delivery_requirement']['target_document_ids']=['forged']
                self.assertIsNone(contracts.load_composable_qfo_contract_for_run(object(),run_id='r',chat_session_id='s',actor_user_id='u'))

    def test_real_host_freeze_uses_resolved_scope_not_file_display_names(self):
        result=self.build({'doc_ids':['d']},host=True)
        frozen=result['frozen_target']
        contract=frozen['composable_qfo_contract']
        self.assertEqual(['d'],self.requirement(contract)['target_document_ids'])
        self.assertEqual(canonical_sha256(contract),frozen['composable_qfo_contract_hash'])
        self.assertEqual(contract,contracts._validate_contract(contract,frozen['composable_qfo_contract_hash']))
        from app.services import agent_controlled_excerpt_tool_service as tools
        invocation={'subject_user_id':'u','resource_id':'s','frozen_target_json':frozen}
        _,context,policy=tools._contract(invocation)
        self.assertTrue(policy['delivery_obligation'])
        self.assertEqual(['d'],[d['source_document_id'] for d in tools._scope_contexts(context)])
        tampered=copy.deepcopy(invocation)
        tampered['frozen_target_json']['composable_qfo_contract']['document_context']['delivery_requirement']['title_resolution_policy']='forged'
        with self.assertRaisesRegex(ValueError,'contract_invalid'):tools._contract(tampered)
        broad=self.build({'collection_ids':['allowed-collection']},host=True)
        self.assertTrue(self.requirement(broad['frozen_target']['composable_qfo_contract'])['needs_clarification'])


# Run A's unchanged R2 cases again with the new explicit-scope argument.
from backend.tests.unit import test_composable_review_fix_scope as a_regressions


class ExplicitScopeR2Tests(a_regressions.ExactTitleScopeTests):
    def setUp(self):
        def scoped(question, documents, history=None):
            return freeze_delivery_requirement(question, documents, history,
                selected_document_ids=[d['source_document_id'] for d in documents])
        binding=patch.object(a_regressions,'freeze_delivery_requirement',side_effect=scoped)
        binding.start()
        self.addCleanup(binding.stop)
