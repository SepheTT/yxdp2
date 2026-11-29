"""Enhanced Chat evidence boundaries using a temporary synthetic package only."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend.tests.unit import test_label_qa_source as fixture
from app.services import agent_controlled_excerpt_contract_service as contracts
from app.services import agent_controlled_excerpt_tool_service as tools
from app.services import document_source_quote_publication_service as publication


class AgentLabelQaTests(unittest.TestCase):
    setUp = fixture.LabelQaSourceTests.setUp
    close_packages = fixture.LabelQaSourceTests.close_packages

    def contract(self, question='甲药片和乙药注射液一起用吗', scope=None):
        with patch.object(contracts, 'composable_qfo_runtime_available', return_value=True), \
                patch.object(contracts, 'fetch_all', return_value=[]), \
                patch('app.services.library_access_service.resolve_readable_doc_ids', return_value=[]), \
                patch.object(contracts, 'get_settings', return_value=SimpleNamespace(
                    document_source_quote_retrieval_strategy='existing_kb',
                    document_source_quote_semantic_external_authorized=False)):
            return contracts.build_composable_qfo_contract(None, chat_session_id='s', actor_user_id='u',
                is_admin=False, kb_scope=scope or {}, user_request=question, include_supplemental_sources=True)

    def test_only_package_can_freeze_scope(self):
        contract = self.contract()
        self.assertIsNotNone(contract)
        context = contract['document_context']
        self.assertEqual(context['documents'], [])
        self.assertEqual(len(publication.controlled_scope_documents(context)), 2)
        self.assertEqual(tools._scope_contexts(context), [])

    def test_explicit_scope_does_not_enroll_package(self):
        self.assertIsNone(self.contract(scope={'doc_ids': ['d']}))
        self.assertIsNone(self.contract(scope={'collection_ids': ['c']}))

    def units(self, context):
        from app.services import supplemental_answer_source_service as sources
        units, trace = sources.read_sources(None, context=context, delivered_units=[])
        for n, unit in enumerate(units):
            unit['candidate_id'] = f'unit:{n}'
        return units, trace

    def test_registered_read_units_publish_without_pdf_identity(self):
        context = self.contract()['document_context']
        units, trace = self.units(context)
        self.assertEqual(trace['delivered_count'], 2)
        self.assertEqual(len(tools._public_units(units)), 2)
        with patch.object(tools, 'revalidate_selected_query_units', side_effect=AssertionError('KB reader')):
            checked = tools._revalidate_scoped_candidates(None, context=context,
                authorization_context=SimpleNamespace(actor_user_id='u'), selected_candidates=units)
        self.assertEqual(checked, units)
        result = publication.build_controlled_excerpt_result_from_units(context=context,
            selected_candidates=units, candidate_count=2, reading_trace=publication._new_reading_trace())
        self.assertEqual(result['publication']['status'], 'published')
        guarded = publication.revalidate_controlled_excerpt_sources_for_commit(None, result,
            context=context, authorization_context=SimpleNamespace(actor_user_id='u'))
        self.assertEqual(guarded, result)
        for source in result['publication']['sources']:
            self.assertIsNone(source['page_no'])
            self.assertNotIn('parse_run_id', source)
            self.assertEqual(source['source_metadata']['package_version'], 'test-v1')

    def test_source_mutation_and_actor_escape_rejected(self):
        context = self.contract()['document_context']
        units, _ = self.units(context)
        for field, value in [('text', '伪造'), ('page_no', 1), ('doc_title', '伪造标题')]:
            changed = deepcopy(units[0]); changed[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                publication._validate_full_unit(context, changed)
        with self.assertRaises(ValueError):
            tools._revalidate_scoped_candidates(None, context=context,
                authorization_context=SimpleNamespace(actor_user_id='other'), selected_candidates=units)

    def test_commit_and_history_reject_upgraded_package(self):
        from app.services import supplemental_answer_source_service as sources
        context = self.contract()['document_context']
        units, _ = self.units(context)
        result = publication.build_controlled_excerpt_result_from_units(context=context,
            selected_candidates=units, candidate_count=2, reading_trace=publication._new_reading_trace())
        manifest = self.out / 'manifest.json'
        data = json.loads(manifest.read_text()); data['package_version'] = 'test-v2'
        manifest.write_text(json.dumps(data))
        guarded = publication.revalidate_controlled_excerpt_sources_for_commit(None, result,
            context=context, authorization_context=SimpleNamespace(actor_user_id='u'))
        self.assertNotEqual(guarded['publication']['status'], 'published')
        with self.assertRaisesRegex(ValueError, 'package_changed'):
            sources.revalidate_excerpt(context, result['publication']['excerpts'][0], actor='u')

    def test_host_query_numbers_reads_and_rejects_undelivered_refs(self):
        from backend.tests.unit import test_agent_controlled_excerpt_native_service as native
        from app.services.agent_runtime_contracts import canonical_sha256
        base = native.NativeControlledExcerptFixedEvidenceTests()
        base.setUp()
        context = self.contract()['document_context']
        contract = {**base.contract, 'document_context': context, 'actor_user_id': 'u'}
        invocation = deepcopy(base.invocation)
        invocation['subject_user_id'] = 'u'
        invocation['frozen_target_json'].update(controlled_publication_contract=contract,
            controlled_publication_contract_hash=canonical_sha256(contract))
        with patch.object(tools, '_prior_results', return_value=[]), \
                patch.object(tools, 'get_settings', return_value=base._settings()), \
                patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',
                    side_effect=AssertionError('empty KB scope must not search all documents')):
            result = tools.execute_controlled_excerpt_tool(object(), invocation)
        self.assertEqual(result['phase'], 'query')
        self.assertEqual(len(result['units']), 2)
        refs = [unit['unit_ref'] for unit in result['units']]
        self.assertTrue(all(ref.startswith('unit:') for ref in refs))
        self.assertEqual(result['_host_state']['reading_budget']['consumed_bytes'], 0)
        self.assertEqual(result['_host_state']['supplemental_sources']['delivered_count'], 2)
        for chosen, published in [(refs, True), (['unit:forged'], False)]:
            select = {**invocation, 'invocation_id': 'select', 'args_json': {'action': 'select', 'unit_refs': chosen}}
            with patch.object(tools, '_prior_results', return_value=[result]), \
                    patch.object(tools, 'get_settings', return_value=base._settings()):
                selected = tools.execute_controlled_excerpt_tool(object(), select)
            self.assertEqual(selected['publication_result']['publication']['status'] == 'published', published)

    def test_isolated_reviewer_sees_match_boundary_and_package_identity(self):
        from app.services.document_source_limited_explanation_service import (
            build_explanation_candidate, build_isolated_review_context)
        context = self.contract()['document_context']
        units, _ = self.units(context)
        candidate = build_explanation_candidate(question='合成问题', segments=[{'text': '合成回答',
            'evidence_refs': [units[0]['candidate_id']]}], read_units=units)
        review = build_isolated_review_context(context=context, question='甲药片一起用吗',
            candidate=candidate, read_units=units, revision_index=0, include_read_workset=True,
            tool_contract_version=contracts.controlled_contract_policy(contracts.COMPOSABLE_DELIVERY_CONTRACT_VERSION)['tool_contract_version'])
        visible = review['evidence']['units']
        self.assertEqual(len(visible), 2)
        self.assertTrue(all(unit['source_metadata']['match_label'] for unit in visible))
        self.assertTrue(all(unit['page_no'] is None for unit in visible))
        from app.services.document_source_limited_explanation_service import build_limited_explanation_result
        response = dict(candidate_hash=review['candidate_hash'], evidence_hash=review['evidence_hash'],
            support_assessment='complete', answer_support='direct', task_completeness='complete',
            applicability_boundary='within_source_scope', segment_reviews=[dict(
                segment_id='segment-1', verdict='supported', evidence_refs=[units[0]['candidate_id']])])
        result = build_limited_explanation_result(context=context, candidate=candidate, review=response,
            selected_candidates=[units[0]], candidate_count=2, review_context=review,
            reading_trace=publication._new_reading_trace())
        guarded = publication.revalidate_controlled_excerpt_sources_for_commit(None, result,
            context=context, authorization_context=SimpleNamespace(actor_user_id='u'))
        self.assertEqual(guarded, result)

    def test_unavailable_packages_and_no_name_degrade(self):
        import os
        for changes, reason in [({'LABEL_LIBRARY_QA_ENABLED': '0'}, 'disabled'),
                ({'LABEL_LIBRARY_PACKAGE': ''}, 'package_not_installed')]:
            with patch.dict(os.environ, changes):
                self.assertIsNone(self.contract())
        self.assertIsNone(self.contract('丁药片怎么吃'))
        self.assertIsNone(self.contract('如何读资料'))
        (self.out / 'labels.sqlite').write_bytes((self.out / 'labels.sqlite').read_bytes() + b'changed')
        self.assertIsNone(self.contract())

    def test_history_requires_published_membership_and_current_actor(self):
        from app.services import supplemental_answer_source_service as sources
        context = self.contract()['document_context']
        units, _ = self.units(context)
        result = publication.build_controlled_excerpt_result_from_units(context=context,
            selected_candidates=units, candidate_count=2, reading_trace=publication._new_reading_trace())
        row = {'artifact_json': {'composable_evidence_publications': [result['publication']]},
            'frozen_target_json': {'composable_qfo_contract': {'document_context': context}}}
        with patch('app.core.database.fetch_one', return_value=row):
            detail = sources.load_published_source(None, session_id='s', message_id='m',
                source_ref=result['publication']['excerpts'][0]['source_ref'], actor='u')
            self.assertEqual(detail['text'], units[0]['text'])
            for ref, actor in [('forged', 'u'), (result['publication']['excerpts'][0]['source_ref'], 'other')]:
                with self.assertRaises(ValueError):
                    sources.load_published_source(None, session_id='s', message_id='m', source_ref=ref, actor=actor)

    def test_current_composable_query_only_package(self):
        from backend.tests.unit import test_agent_controlled_excerpt_native_service as native
        from app.services.agent_runtime_contracts import canonical_sha256
        base = native.NativeControlledExcerptFixedEvidenceTests(); base.setUp()
        contract = self.contract()
        invocation = {**base.invocation, 'subject_user_id': 'u', 'resource_id': 's', 'host_current_round': 1,
            'args_json': {'action': 'query', 'query_text': '甲药片和乙药注射液一起用吗'},
            'frozen_target_json': {'execution_request': '甲药片和乙药注射液一起用吗',
                'composable_qfo_enabled': True, 'composable_qfo_contract': contract,
                'composable_qfo_contract_hash': canonical_sha256(contract)}}
        with patch.object(tools, '_prior_results', return_value=[]), \
                patch.object(tools, 'get_settings', return_value=base._settings()):
            result = tools.execute_controlled_excerpt_tool(object(), invocation)
        self.assertEqual(result['phase'], 'query', result)
        self.assertEqual(len(result['units']), 2)
        self.assertIn('explain', result['allowed_actions'])
        self.assertTrue(all(u['source_metadata']['package_version'] == 'test-v1' for u in result['units']))

    def test_hospital_precedence_and_mixed_kb_validation(self):
        from backend.tests.unit import test_agent_controlled_excerpt_native_service as native
        from app.services import supplemental_answer_source_service as sources
        base = native.NativeControlledExcerptFixedEvidenceTests(); base.setUp()
        context = self.contract()['document_context']
        context['documents'] = [base.context]
        context = publication.bind_controlled_excerpt_publication(context)
        delivered = {**base.unit, 'doc_title': '甲药片', 'section_path': ['药物相互作用']}
        local = dict(title='甲药片', selection=dict(selection_reason='confirmed_delivered_product',
            candidates=[dict(doc_id=delivered['doc_id'], product=dict(generic_name='甲药片'))]))
        with patch('app.services.label_qa_source_service._hospital_sources', return_value=({'甲药片': [local]}, {})):
            units, trace = sources.read_sources(None, context=context, delivered_units=[delivered])
        self.assertEqual(len(units), 1)
        self.assertIn('hospital_confirmed_source_delivered', trace['reason_codes'])
        units[0]['candidate_id'] = 'unit:2'
        with patch.object(tools, 'revalidate_selected_query_units', return_value=[base.unit]) as kb:
            checked = tools._revalidate_scoped_candidates(None, context=context,
                authorization_context=SimpleNamespace(actor_user_id='u'), selected_candidates=[base.unit, units[0]])
        kb.assert_called_once()
        self.assertEqual(checked, [base.unit, units[0]])
        result = publication.build_controlled_excerpt_result_from_units(context=context,
            selected_candidates=checked, candidate_count=2, reading_trace=publication._new_reading_trace())
        self.assertEqual(len(result['publication']['sources']), 2)
        with patch('app.services.document_source_reading_service.revalidate_publication_excerpts') as kb:
            guarded = publication.revalidate_controlled_excerpt_sources_for_commit(None, result,
                context=context, authorization_context=SimpleNamespace(actor_user_id='u'))
        kb.assert_called_once()
        self.assertEqual(guarded, result)

    def test_confirmed_ocr_supplement_keeps_pre_registered_enhanced_source(self):
        from app.services import supplemental_answer_source_service as sources
        context = self.contract()['document_context']
        before, _ = sources.read_sources(None, context=context, delivered_units=[])
        original = next(u for u in before if u['source_metadata']['query_name'] == '甲药片')
        exact = dict(title='甲药本院说明书', ocr_excluded_sections={'药物相互作用': [2]},
            selection=dict(selection_reason='confirmed_delivered_product', candidates=[
                dict(doc_id='d', product=dict(generic_name='甲药片', approval_number='国药准字H00000001'))]))
        with patch('app.services.label_qa_source_service._hospital_sources',
                   return_value=({'甲药片': [exact]}, {})):
            units, trace = sources.read_sources(None, context=context, delivered_units=[{'doc_id': 'd'}])
        self.assertIn(original, units)
        self.assertIn('第 2 页', trace['ocr_notices'][0])
        result = publication.build_controlled_excerpt_result_from_units(context=context,
            selected_candidates=[dict(original, candidate_id='unit:1')], candidate_count=1,
            reading_trace=publication._new_reading_trace())
        checked = publication.revalidate_controlled_excerpt_sources_for_commit(None, result, context=context,
            authorization_context=SimpleNamespace(actor_user_id='u'))
        self.assertEqual(checked, result)

    def test_unconfirmed_hospital_keeps_enhanced_registered_source_identity(self):
        from app.services import supplemental_answer_source_service as sources
        context = self.contract()['document_context']
        baseline, _ = sources.read_sources(None, context=context, delivered_units=[])
        hospital = dict(doc_id='hospital-1', doc_title='甲药片本院资料', text='本院原文')
        row = dict(doc_id='hospital-1', doc_type='drug_label',
                   identity_card_draft_json={'product': {'generic_name': '甲药片'}})
        with patch('app.services.label_qa_source_service.fetch_all', return_value=[row]), \
                patch('app.services.material_blocks.label_catalog.qualifies', return_value='label_unconfirmed'):
            units, trace = sources.read_sources(None, context=context, delivered_units=[hospital])
        self.assertEqual(units, baseline)
        self.assertEqual(trace['hospital_pairings'], [])

    def test_supplemental_input_overflow_retains_existing_kb_workset(self):
        from backend.tests.unit import test_agent_controlled_excerpt_native_service as native
        from app.services.document_source_reading_service import ReadingBudget
        base = native.NativeControlledExcerptFixedEvidenceTests(); base.setUp()
        context = self.contract()['document_context']
        context['documents'] = [base.context]
        context = publication.bind_controlled_excerpt_publication(context)
        units, _ = self.units(context)
        kb = {**base.unit, 'candidate_id': 'unit:kb'}
        state = {'phase': 'query', 'read_units': [kb], 'browse_cursors': [],
            'open_descriptors': [], 'candidate_count': 1, 'model_input_bytes': 0,
            'reading_budget': {'consumed_bytes': 0, 'action_count': 0}}
        policy = contracts.controlled_contract_policy(base.contract['contract_version'])
        kwargs = dict(invocation=base.invocation, context=context, prior=[],
            budget=ReadingBudget(max_total_bytes=24000, max_actions=7), policy=policy,
            phase='query', status='ok', allowed_actions=['select', 'find', 'stop'],
            host_state=deepcopy(state), units=tools._public_units([kb], policy))
        baseline = tools._budgeted_result(object(), **kwargs)
        policy = {**policy, 'max_cumulative_model_input_bytes':
            baseline['_host_state']['terminal_input_budget']['cumulative_after_terminal']}
        kwargs.update(policy=policy, host_state={**state, 'read_units': [kb, *units], 'candidate_count': 3},
            units=tools._public_units([kb, *units], policy))
        result = tools._budgeted_result(object(), **kwargs)
        self.assertEqual([u['unit_ref'] for u in result['units']], ['unit:kb'])
        self.assertEqual(result['_host_state']['read_units'], [kb])
        self.assertIn('model_input_capacity_exceeded', result['_host_state']['supplemental_sources']['reason_codes'])

    def test_source_endpoint_checks_session_and_reports_changed_version(self):
        from app.api.v1 import chat
        from fastapi import HTTPException
        from unittest.mock import MagicMock
        with patch.object(chat, 'get_conn', return_value=MagicMock()), \
                patch.object(chat, '_require_session_owner') as access, \
                patch('app.services.supplemental_answer_source_service.load_published_source',
                    side_effect=ValueError('label_source_package_changed')):
            with self.assertRaises(HTTPException) as error:
                chat.api_get_supplemental_evidence_source('s', 'm', 'ref', current_user=SimpleNamespace(user_id='u'))
        access.assert_called_once()
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(error.exception.detail, 'label_source_package_changed')
