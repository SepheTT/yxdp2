"""Exercise Bridge wire parsing before strict host validation, with synthetic replies."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

from app.llm.client import LLMClient
from app.schemas.authoring_assist import MaterialSuggestionOutput, ReferenceSuggestionOutput
from app.services.authoring_target_scope import TargetScopeOutput
from app.services.authoring_target_scope_receipts import ClassificationOutput
from app.services.llm_registry_service import ResolvedProvider


class BridgeSuggestionResilienceTests(unittest.TestCase):
    def setUp(self):
        self.client = LLMClient.__new__(LLMClient)
        self.client.settings = SimpleNamespace(llm_temperature=0, llm_top_p=1, llm_max_tokens=8000)
        self.route = ResolvedProvider(provider_id='p', provider_name='Synthetic',
            api_base='http://127.0.0.1:9000/v1', api_key='synthetic-test-credential',
            api_base_fingerprint='f', model_id='m', model_alias='test', model_name='synthetic',
            capability='chat', task_name='general_capability_authoring_v1', config_version=1)
        self.enterContext(patch.dict('os.environ', {'LLM_EVALUATION_CAPTURE_DIR':''}))

    def exact(self, model, raw):
        self.client._remote_response = MagicMock(return_value=(raw, [], []))
        return self.client.call_structured_exact(task_name=self.route.task_name, resolved=self.route,
            output_model=model, context={'instruction': '合成建议测试'},
            source_context={'source_id': 'synthetic:test'}, max_attempts=1)

    def test_material_singleton_alias_and_malformed_prompt_siblings(self):
        for family in ('medication', 'billing', 'laboratory'):
            item = dict(kind='classification', definition_quote=dict(key='C2.range', quote='合成类',
                secret_field='hidden-value'), class_name='合成类', aspect_ids=family,
                source_id='source-'+family, guideline_id='ref-'+family)
            raw = dict(items=[item, dict(item, guideline_id=17)], gaps=[], secret_field='hidden-value')
            before = deepcopy(raw)
            with self.subTest(family=family), self.assertLogs('app.llm.client', 'WARNING') as logs:
                parsed, _ = self.exact(MaterialSuggestionOutput, raw)
                self.assertEqual(len(parsed['items']), 1)
                self.assertEqual(parsed['items'][0]['aspect_ids'], [family])
                self.assertEqual(parsed['items'][0]['source_ids'], ['source-'+family])
                self.assertEqual(parsed['items'][0]['guideline_ids'], ['ref-'+family])
                self.assertEqual(parsed['items'][0]['definition_quote'], dict(key='C2.range', quote='合成类'))
                self.assertEqual(raw, before)
                self.assertNotIn('hidden-value', '\n'.join(logs.output))
                self.assertNotIn('secret_field', '\n'.join(logs.output))
                with self.assertRaises(ValidationError):
                    MaterialSuggestionOutput.model_validate(raw)

    def test_target_normalizes_representations_but_preserves_constraints(self):
        raw = dict(status='suggested', source_id='orders', field_values={'route':'静脉'},
            author_quote='只查静脉', nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None,
            private_key='private-value')
        parsed, _ = self.exact(TargetScopeOutput, raw)
        self.assertEqual(parsed['field_values'], {'route':['静脉']})
        with self.assertRaises(ValidationError):
            self.exact(TargetScopeOutput, dict(raw, field_values={'route':17}))

    def test_target_requires_an_explicit_field_map_before_discarding_unknown_keys(self):
        raw = dict(status='suggested', source_id='orders', field_value={'route':'静脉'},
            author_quote='只查静脉', nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None)
        with self.assertRaises(ValidationError) as raised:
            self.exact(TargetScopeOutput, raw)
        self.assertTrue(any(error['loc']==('field_values',) for error in raised.exception.errors()))

    def test_target_class_alias_preserves_the_exact_scope_and_rejects_ambiguity(self):
        raw = dict(status='suggested', source_id='orders', field_values={}, author_quote='只查某类',
            nonmatching_policy='retain_unrecognized', nonmatching_author_quote=None)
        target = dict(class_name='某类', author_quote='只查某类')
        parsed, _ = self.exact(TargetScopeOutput, dict(raw,targetClass=target))
        self.assertEqual(parsed['target_class'],target)
        for change in (dict(target_class=None,targetClass=target),
                       dict(otherClassKey=target),
                       dict(otherClassKey=json.dumps(target))):
            with self.subTest(case=tuple(change)), self.assertRaises(ValidationError):
                self.exact(TargetScopeOutput,dict(raw,**change))

    def test_reference_bad_leaf_is_local_and_its_id_remains_available_for_coverage(self):
        raw = dict(reviewed_ids=['R00001','R00002'], aspects=[dict(aspect_id='a', possible=[],
            suggested=[dict(id='R00001', notes='说明', dependency='none'),
                       dict(id='R00002', dependency='bad-value')])])
        parsed, metadata = self.exact(ReferenceSuggestionOutput, raw)
        self.assertEqual(parsed['aspects'][0]['suggested'],
            [dict(id='R00001', reason='说明', dependency='none')])
        self.assertEqual(metadata['bridge_suggestion_dropped_reference_ids'], ['R00002'])

    def test_sample_preserves_valid_other_cells_for_existing_evidence_validation(self):
        raw = dict(items=[dict(identity_id='i', class_id='c', state='member', reason='因原文',
            basis=dict(source_id='s', quote='原文', secret_field='hidden-value')),
            'broken'], secret_field='hidden-value')
        parsed, _ = self.exact(ClassificationOutput, raw)
        self.assertEqual(parsed, dict(items=[dict(identity_id='i', class_id='c', state='member', reason='因原文',
            basis=[dict(source_id='s', quote='原文')])]))

    def test_sample_does_not_salvage_positive_decision_with_foreign_evidence(self):
        from app.services.packet_classification_preparation import process

        parsed, _ = self.exact(ClassificationOutput, dict(items=[
            dict(identity_id='i', class_id='c', state='member', reason='因原文',
                basis=[dict(source_id='foreign', quote='原文')]),
            dict(identity_id='j', class_id='c', state='member', reason='因原文',
                basis=dict(source_id='own', quote='合法原文'))]))
        result = process(dict(segment_id='sample', expected_cells=[['i','c'],['j','c']],
            identities=[dict(identity_id='i', identity={}),dict(identity_id='j', identity={})],
            request=dict(identity_sources={'i':[], 'j':['own']},
                source_map={'own':dict(text='合法原文')})),
            dict(finish_reason='stop', tool_calls=[], content=json.dumps(parsed)))
        self.assertEqual([cell['state'] for cell in result['cells']],['unknown','member'])
        self.assertEqual(result['rejected'][0]['code'],'classification_source_not_allowed')

    def test_full_structure_failure_uses_redacted_diagnostics(self):
        raw = dict(items='synthetic-private-value', gaps=[])
        with self.assertLogs('app.llm.client', 'WARNING') as logs, self.assertRaises(ValidationError):
            self.exact(MaterialSuggestionOutput, raw)
        self.assertIn('material_suggestion_structured_failure', '\n'.join(logs.output))
        self.assertNotIn('synthetic-private-value', '\n'.join(logs.output))


if __name__ == '__main__':
    unittest.main()
