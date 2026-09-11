"""Fixed regression cases; not provider or real database evidence."""
import copy
import unittest
from unittest.mock import patch

from app.services import agent_controlled_excerpt_tool_service as tool
from app.services import document_source_reading_service as reading
from app.services.document_table_page_safety_service import build_table_page_safety_receipt
from backend.tests.unit.test_document_composable_chat import context


class CloseoutTests(unittest.TestCase):
    def test_duplicate_select_reuses_prior_result_without_second_publication(self):
        from backend.tests.unit.test_agent_composable_qfo_integration import AgentComposableQfoIntegrationTests
        fixture = AgentComposableQfoIntegrationTests(); fixture.setUp()
        publication = {'status':'published', 'mode':'controlled_full_unit_excerpt',
            'publication_hash':'original-hash', 'document':{'projection_id':'one'},
            'excerpts':[{'text':'完整原文','unit_ref':'old','source_ref':'old-source'}],
            'sources':[{'source_ref':'old-source','locator':'one'}]}
        new = copy.deepcopy(publication)
        new.update(publication_hash='new-hash')
        new['excerpts'][0].update(unit_ref='new',source_ref='new-source')
        new['sources'][0]['source_ref'] = 'new-source'
        terminal = {'terminal':True, 'phase':'select', 'publication_result':{'publication':new}}
        previous = {'result_json':{'local_completion':True, 'publication_result':{'publication':publication}}}
        with patch.object(tool, '_execute_controlled_excerpt_tool', return_value=terminal) as execute, patch(
            'app.services.chat_content_work_context_service._current_evidence_rows', return_value=({},[previous])):
            result = tool.execute_controlled_excerpt_tool(object(), fixture.invocation)
            execute.assert_called_once()  # Normal Select validation is not skipped.
        self.assertEqual(result['status'], 'already_adopted')
        self.assertEqual(result['evidence_result_ref'], 'evidence_result_1')
        self.assertEqual(result['reused_publication_hash'], 'original-hash')
        self.assertNotIn('publication_result', result)
        self.assertTrue(result['local_completion'])
        self.assertFalse(result['terminal'])  # Parent lifecycle is still native.
        self.assertEqual(publication['publication_hash'], 'original-hash')

    def test_parent_completion_resolves_reuse_to_its_committed_publication(self):
        from app.services.agent_runtime_contracts import canonical_sha256
        policy = {'tool_contract_version':'test', 'completion_loop':True}
        def row(result):
            return {'status':'succeeded','effect_committed':True,'result_json':{
                'contract_version':'test','phase':'select','local_completion':True,
                '_host_state':{},'_host_state_hash':canonical_sha256({}),**result}}
        published = row({'publication_result':{'publication':{'status':'published','publication_hash':'p'}}})
        reused = row({'status':'already_adopted','reused_publication_hash':'p'})
        invocation = {'_test_prior_tool_rows':[published,reused]}
        self.assertEqual('published',tool._completed_composable_qfo_status(object(),invocation,policy))
        invocation['_test_prior_tool_rows'] = [reused]
        with self.assertRaisesRegex(tool.AgentControlledExcerptToolError,'history_invalid'):
            tool._completed_composable_qfo_status(object(),invocation,policy)

    def test_pinned_projection_exclusions_are_identity_checked_navigation(self):
        receipt = build_table_page_safety_receipt(excluded_page_numbers=[3], checked_page_numbers=[2,3],
            checked_cell_count=9, minimum_similarity=.6, threshold=.9)
        row = {'stats_json': {'table_page_safety':receipt, 'table_page_safety_hash':receipt['receipt_hash']}}
        with patch.object(reading, '_resolve_bound_canonical_scope') as auth, patch('app.core.database.fetch_one', return_value=row) as fetch:
            result = reading.read_bound_projection_availability(object(), context=context(), authorization_context='auth')
            auth.assert_called_once()
            self.assertEqual(fetch.call_args.args[2], ('doc1', 'parse1', 'proj1'))
            self.assertEqual(result['excluded_page_numbers'], [3])
            self.assertEqual(result['evidence_role'], 'availability_only')
            self.assertNotIn('units', result)
            row['stats_json']['table_page_safety_hash'] = 'tampered'
            with self.assertRaisesRegex(reading.DocumentSourceReadingError, 'availability_invalid'):
                reading.read_bound_projection_availability(object(), context=context(), authorization_context='auth')
        with patch.object(reading, '_resolve_bound_canonical_scope', side_effect=reading.DocumentSourceReadingError('reading_permission_denied')), patch('app.core.database.fetch_one') as fetch:
            with self.assertRaisesRegex(reading.DocumentSourceReadingError, 'permission_denied'):
                reading.read_bound_projection_availability(object(), context=context(), authorization_context='auth')
            fetch.assert_not_called()
        with patch.object(reading, '_resolve_bound_canonical_scope'), patch('app.core.database.fetch_one', return_value=None):
            with self.assertRaisesRegex(reading.DocumentSourceReadingError, 'availability_unknown'):
                reading.read_bound_projection_availability(object(), context=context(), authorization_context='auth')

    def test_availability_survives_continuation(self):
        facts = [{'excluded_page_numbers':[3], 'projection_id':'p'}]
        state = tool._base_continuable_state([{'_host_state':{'source_availability':facts}}],
            phase='find', budget=reading.ReadingBudget(), model_input_bytes=7)
        self.assertEqual(state['source_availability'], facts)

    def test_exact_excerpt_reuse_does_not_collapse_versions_context_order_or_explanations(self):
        original = {'status':'published', 'mode':'controlled_full_unit_excerpt', 'schema_version':'v1',
            'template_version':'literal-v1', 'document':{'document_id':'doc', 'parse_run_id':'p','projection_id':'proj'},
            'excerpts':[{'text':'不建议停药', 'source_unit_id':'u1', 'content_hash':'h1', 'unit_ref':'a', 'source_ref':'sa'},
                        {'text':'仅限成人', 'source_unit_id':'u2', 'content_hash':'h2', 'unit_ref':'b', 'source_ref':'sb'}],
            'sources':[{'source_ref':'sa','locator':'1','structural_ref':{'context_scope':'target_row'}},
                       {'source_ref':'sb','locator':'2'}]}
        identity = tool._excerpt_adoption_identity(original)
        self.assertIsNotNone(identity)
        changed = copy.deepcopy(original)
        changed['excerpts'][0]['unit_ref'] = 'new-invocation'
        changed['excerpts'][0]['source_ref'] = 'new-source-ref'
        changed['sources'][0]['source_ref'] = 'new-source-ref'
        self.assertEqual(identity, tool._excerpt_adoption_identity(changed))
        for key in ('parse_run_id','projection_id','document_id'):
            changed = copy.deepcopy(original); changed['document'][key] = 'other'
            self.assertNotEqual(identity, tool._excerpt_adoption_identity(changed))
        for mutate in (
            lambda p: p['excerpts'][0].update(text='建议停药'),
            lambda p: p['excerpts'].reverse(),
            lambda p: p['sources'][0]['structural_ref'].update(context_scope='other'),
            lambda p: p.update(template_version='new'),
        ):
            changed = copy.deepcopy(original); mutate(changed)
            self.assertNotEqual(identity, tool._excerpt_adoption_identity(changed))
        changed = copy.deepcopy(original); changed['mode'] = 'limited_explanation'
        self.assertIsNone(tool._excerpt_adoption_identity(changed))
