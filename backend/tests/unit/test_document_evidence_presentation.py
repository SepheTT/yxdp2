import copy
import unittest
from app.services import document_evidence_presentation_service as presentation
from app.services import document_source_limited_explanation_service as explanation
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services.agent_runtime_contracts import canonical_sha256


class EvidencePresentationTests(unittest.TestCase):
    def fixture(self):
        from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions
        f = DeliveryStateTransitions().fixture()
        f.contract['document_context'][presentation.CONTEXT_KEY] = presentation.VERSION
        f.invocation['frozen_target_json']['composable_qfo_contract_hash'] = canonical_sha256(f.contract)
        f.first['source_identity']['section_path_json'] = ['Treatment', 'Follow-up: recurrence may require maintenance']
        f.prior[0]['_host_state_hash'] = canonical_sha256(f.prior[0]['_host_state'])
        return f

    def test_frozen_version_and_whole_section_path_reach_generator_and_review(self):
        f = self.fixture()
        _, _, policy = tool._contract(f.invocation)
        visible = tool._public_units([f.first], policy)
        draft = f.step({'action': 'explain', 'explanation_segments': [
            {'text': f.first['text'], 'evidence_refs': ['unit:first']}]})
        review = draft['reviewer_context']
        request = explanation.project_isolated_review_model_request(review)
        self.assertIn('Follow-up: recurrence may require maintenance', str(request))
        self.assertEqual(f.first['text'], visible[0]['text'])
        self.assertEqual(visible[0]['section_context'], review['evidence']['units'][0]['section_context'])
        self.assertEqual('organization_only_not_citable', visible[0]['section_context']['role'])
        self.assertNotIn('section_context', tool._public_units([f.first], f.policy)[0])
        changed = copy.deepcopy(review)
        changed['evidence']['units'][0]['section_context']['path'][1] = 'Only recurrent cases may continue'
        with self.assertRaises(ValueError):
            explanation.project_isolated_review_model_request(changed)

    def test_actual_bad_navigation_refs_and_string_array_still_rejected(self):
        for refs in [
            ['unit:cd17ec4d89f8b75da38598df305f5215e3d9512c695fb8c168802a76f0fd91d8'],
            ['unit:3d31f04498e8a9fa5ddaac76e82a96b81f9cd657c80b2b73bce79d3ed1c5c585'],
            ['sha256:' + 'a' * 64], ['unit:other-run'], 'unit:first',
        ]:
            f = self.fixture()
            result = f.step({'action': 'explain', 'explanation_segments': [
                {'text': f.first['text'], 'evidence_refs': refs}]})
            self.assertNotIn('candidate', result)
            self.assertNotEqual('published', (result.get('publication_result') or {}).get('publication', {}).get('status'))
            if isinstance(refs, list):
                self.assertIn('protocol_error', result)
            else:
                self.assertEqual('limited_explanation_candidate_invalid', result['publication_result']['retrieval_meta']['failure_kind'])

    def test_only_exact_redundancy_removed_and_losslessly_restored(self):
        availability = [{'doc_id': str(i), 'instruction': 'A frozen exclusion is not source-wide absence.',
                         'excluded_pages': [7], 'projection_id': 'v1'} for i in range(3)]
        original = {'source_availability': availability,
                    'source_coverage': {'sources': [{**a, 'read_unit_count': i} for i, a in enumerate(availability)]},
                    'units': [{'unit_ref': 'unit:' + str(i), 'text': 'Whole source with condition and exception.',
                               'recognition_policy': 'Exact table rule', 'section_context': {'path': ['A', 'B']}} for i in range(2)],
                    'read_refs': [{'read_ref': 'sha256:unread', 'read_required': True}],
                    'allowed_actions': ['read', 'explain'], 'protocol_error': {'code': 'recoverable'}}
        projected = presentation.generator_view(original)
        self.assertNotIn('source_availability', projected)
        restored = copy.deepcopy(projected)
        for source in restored['source_coverage']['sources']:
            source['instruction'] = restored['source_coverage']['shared_source_instruction']
            del source['instruction_ref']
        del restored['source_coverage']['shared_source_instruction']
        projection = restored.pop('source_availability_projection')
        restored['source_availability'] = [{k: s[k] for k in keys} for s, keys in
            zip(restored['source_coverage']['sources'], projection['keys'])]
        for unit in restored['units']:
            unit['recognition_policy'] = restored['table_recognition_policy']
            del unit['recognition_policy_ref']
        for key in ('table_recognition_policy', presentation.CONTEXT_KEY, 'section_context_policy', 'evidence_reference_policy'):
            del restored[key]
        self.assertEqual(original, restored)
        self.assertEqual(projected, presentation.generator_view(projected))
        divergent = copy.deepcopy(original)
        divergent['source_availability'][0]['excluded_pages'] = [8]
        self.assertEqual(divergent['source_availability'], presentation.generator_view(divergent)['source_availability'])

    def test_scope_metadata_neither_requires_all_units_nor_authorizes_extra_claims(self):
        # Mechanical contract test, not evidence of a model's semantic judgment.
        f = self.fixture()
        review = f.step({'action': 'explain', 'explanation_segments': [
            {'text': f.first['text'], 'evidence_refs': ['unit:first']}]})['reviewer_context']
        self.assertIn('conditions that materially qualify', review['evidence']['section_context_policy'])
        self.assertIn('not treat separate follow-up situations as exhaustive', review['evidence']['section_context_policy'])
        self.assertEqual(['unit:first'], review['candidate']['cited_unit_refs'])
        with self.assertRaises(ValueError):
            presentation.enabled({presentation.CONTEXT_KEY: 'future-unknown'})

class VerifiedTextPresentationTests(EvidencePresentationTests):
    def v2_fixture(self):
        f = super().fixture()
        f.contract['document_context'][presentation.CONTEXT_KEY] = presentation.CURRENT_VERSION
        f.invocation['frozen_target_json']['composable_qfo_contract_hash'] = canonical_sha256(f.contract)
        return f

    def test_unread_path_is_host_only_and_actual_text_and_refs_survive(self):
        f = self.v2_fixture()
        _, _, policy = tool._contract(f.invocation)
        visible = tool._public_units([f.first], policy)
        self.assertNotIn('section_context', visible[0])
        self.assertEqual(f.first['text'], visible[0]['text'])
        draft = f.step({'action':'explain','explanation_segments':[
            {'text':f.first['text'],'evidence_refs':['unit:first']}]})
        review = draft['reviewer_context']
        wire = explanation.project_isolated_review_model_request(review)
        self.assertNotIn('Follow-up: recurrence may require maintenance', str(wire))
        self.assertIn('Follow-up: recurrence may require maintenance', str(review['evidence']))
        self.assertEqual(['unit:first'], review['candidate']['cited_unit_refs'])
        self.assertIn('ORIGINAL', str(wire))
        self.assertIn('segment\'s evidence_refs', str(wire))
        changed = copy.deepcopy(review)
        changed['evidence_model_view']['units'][0]['section_context'] = {'path':['extra clinical fact']}
        with self.assertRaises(ValueError): explanation.project_isolated_review_model_request(changed)

    def test_formally_read_heading_and_table_context_are_not_blindly_removed(self):
        heading = {'unit_ref':'unit:heading','text':'Only adults: take twice daily before meals.',
                   'source_type':'heading','section_context':{'path':['Unread parent claim']}}
        table = {'unit_ref':'unit:row','text':'Complete row','source_type':'table_row',
                 'structural_ref':{'table_context_binding':{'context_scope':'table','relation_status':'verified',
                 'display':{'caption':'Only children','headers':['dose'],'cells':['2 mg'],'footnotes':['with food']}}}}
        views=[explanation.model_evidence_unit_view(u) for u in [heading,table]]
        projected=presentation.generator_view({'units':views},presentation.CURRENT_VERSION)
        self.assertEqual(heading['text'],projected['units'][0]['text'])
        self.assertEqual(table['structural_ref']['table_context_binding']['display'],projected['units'][1]['table_semantics']['display'])
        self.assertNotIn('Unread parent claim',str(projected))


class GeneratorProjectionVersionTests(unittest.TestCase):
    def test_v2_and_v3_have_identical_python_full_payload_except_version(self):
        original = {'source_coverage': {'sources': [{'doc_id': 'one', 'instruction': 'Retain conditions.'}]},
                    'units': [{'unit_ref': 'unit:first', 'text': 'Full text with exception.',
                               'document_version': {'parse_run_id': 'p', 'projection_id': 'v'},
                               'section_context': {'path': ['Host organization']},
                               'evidence_recognition': {'scope': {'content_hash': 'bound'}, 'issue_codes': []}}],
                    'read_refs': [{'read_ref': 'read:first', 'read_required': True}],
                    'allowed_actions': ['read', 'explain'], 'budget': {'remaining': 1}}
        before = copy.deepcopy(original)
        v2 = presentation.generator_view(original, presentation.VERIFIED_TEXT_VERSION)
        v3 = presentation.generator_view(original, presentation.CURRENT_VERSION)
        self.assertEqual('document-evidence-presentation/v3', presentation.CURRENT_VERSION)
        for version in (presentation.VERSION, presentation.VERIFIED_TEXT_VERSION, presentation.CURRENT_VERSION):
            self.assertTrue(presentation.enabled({presentation.CONTEXT_KEY: version}))
        v2.pop(presentation.CONTEXT_KEY); v3.pop(presentation.CONTEXT_KEY)
        self.assertEqual(v2, v3)
        self.assertEqual(original, before)
        self.assertEqual(original['source_coverage'], v3['source_coverage'])
        self.assertEqual(original['units'][0]['evidence_recognition'], v3['units'][0]['evidence_recognition'])

    def test_v2_and_v3_keep_same_review_policy_and_authority_validation(self):
        for version in (presentation.VERIFIED_TEXT_VERSION, presentation.CURRENT_VERSION):
            f = VerifiedTextPresentationTests().v2_fixture()
            f.contract['document_context'][presentation.CONTEXT_KEY] = version
            f.invocation['frozen_target_json']['composable_qfo_contract_hash'] = canonical_sha256(f.contract)
            draft = f.step({'action': 'explain', 'explanation_segments': [
                {'text': f.first['text'], 'evidence_refs': ['unit:first']}]})
            review = draft['reviewer_context']
            wire = explanation.project_isolated_review_model_request(review)
            self.assertIn(presentation.SEGMENT_REVIEW_POLICY, wire['messages'][0]['content'])
            self.assertEqual(version, review['evidence'][presentation.CONTEXT_KEY])
            changed = copy.deepcopy(review)
            changed['evidence']['units'][0]['text'] += 'unverified'
            with self.assertRaises(ValueError):
                explanation.project_isolated_review_model_request(changed)
