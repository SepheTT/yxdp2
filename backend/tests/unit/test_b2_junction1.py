"""Approved authoring inputs and immutable generation selection, zero model."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import packet_v2_contract as contract, patient_record_snapshots as sources
from app.services.authoring_form_service import AuthoringFormError
from tests.support.packet_v2 import CAPACITY


def approved_capacity():
    # A platform-admin approval in a TEST registry, not an experiment profile.
    # Deliberately different values catch accidental example/default copying.
    value = deepcopy(CAPACITY)
    value['source'] = 'junction1-synthetic-admin-approval/v1'
    value['packet_v2'].update(thinking_transport='top_level_enable_thinking',
        authoring_defaults=dict(temperature=0.1, top_p=0.9, thinking='disabled', thinking_budget=None,
            max_tokens=4096, output_reserve_tokens=4096, concurrency=1, total_token_limit=300000,
            stage_token_limit=240000, authorized_batch_token_limit=None, tokenizer=None,
            narrative_preparation=dict(thinking='disabled', thinking_budget=None, max_tokens=2048,
                output_reserve_tokens=2048, material_serialized_char_cap=20000)))
    return value


class JunctionInputs(unittest.TestCase):
    def target(self, capacity):
        return SimpleNamespace(model_name='junction1-synthetic-model', model_capacity=capacity)

    def read(self, capacity):
        with patch('app.services.llm_registry_service.resolve_provider_for_exact_task_route',return_value=self.target(capacity)) as resolve:
            result=contract.authoring_bridge_runtime(None,user_id='author',is_admin=False)
            self.assertEqual(resolve.call_args.kwargs,dict(task_name='patient_record_skill_run',capability='chat'))
            return result

    def test_approved_parameters_capacity_transport_and_counter_are_explicit(self):
        from app.services.packet_v2_capacity import freeze_capacity
        capacity=approved_capacity();result=self.read(capacity)
        self.assertEqual(result,contract.RuntimeConfig.model_validate(dict(capacity['packet_v2']['authoring_defaults'],model='junction1-synthetic-model')).model_dump())
        cap=freeze_capacity(self.target(capacity),result)
        self.assertEqual(cap['request_options']['enable_thinking'],False)
        self.assertNotIn('chat_template_kwargs',cap['request_options'])
        self.assertEqual(cap['tokenizer_identity'],'utf8-byte-upper/v1')
        self.assertNotIn('api_key',result);self.assertNotIn('api_base',result)
        self.assertNotIn('background_selection',result)  # Historical approvals stay unchanged.

    def test_missing_incomplete_unsupported_approval_fails_closed(self):
        cases=[None,{},deepcopy(CAPACITY)]
        for field in approved_capacity()['packet_v2']['authoring_defaults']:
            value=approved_capacity();value['packet_v2']['authoring_defaults'].pop(field);cases.append(value)
        for field in contract.NarrativeConfig.model_fields:
            value=approved_capacity();value['packet_v2']['authoring_defaults']['narrative_preparation'].pop(field);cases.append(value)
        value=approved_capacity();value['packet_v2']['thinking_transport']='unsupported';cases.append(value)
        value=approved_capacity();value['packet_v2']['authoring_defaults']['max_tokens']=999999;cases.append(value)
        value=approved_capacity();value['packet_v2']['authoring_defaults']['narrative_preparation']['max_tokens']=999999;cases.append(value)
        for index,value in enumerate(cases):
            with self.subTest(case=index):
                with self.assertRaises(AuthoringFormError) as caught:self.read(value)
                self.assertEqual(caught.exception.status_code,503)

    def test_inspected_source_projection_contains_only_free_text_directories(self):
        value=sources.authoring_bridge_sources(None,user_id='author',is_admin=False)
        free={d for e in value['entries'] if e['representation']=='free_text' for d in e['document_types']}
        other={d for e in value['entries'] if e['representation']!='free_text' for d in e['document_types']}
        self.assertEqual(set(value['narrative_scope']['document_types']),free)
        self.assertFalse(free & other)
        self.assertEqual(len(value['narrative_scope']['verified_free_text_data_types']),13)
        self.assertEqual({s['name_field'] for s in value['sources'] if s['target_supported']},{'drug_name','treatment_name','item_name'})
        self.assertTrue(any(not s['target_supported'] and s['name_field'] is None for s in value['sources']))
        with patch.dict(sources.SOURCE_TYPES,{'COURSE_RECORD':'changed'}),self.assertRaises(AuthoringFormError):
            sources.authoring_bridge_sources(None,user_id='author',is_admin=False)

    def test_new_type_or_changed_free_text_representation_is_not_inferred(self):
        version=dict(source_metadata_json=dict(directory_types_version='mda-source-types/v3'))
        detail=dict(data_type='COURSE_INFO',data_source='COURSE_RECORD',data_content='合成正文',data_json=dict(content='合成正文'))
        snapshot=dict(payload=SimpleNamespace(data=[detail]))
        sources.validate_bridge_source_scope(snapshot,version)
        for change in (dict(data_type='NEW_TYPE'),dict(data_source='NEW_SOURCE'),dict(data_json=dict(summary='合成正文'))):
            with self.subTest(change=change),self.assertRaisesRegex(ValueError,'range_unverified'):
                sources.validate_bridge_source_scope(dict(payload=SimpleNamespace(data=[dict(detail,**change)])),version)

    def test_same_revision_selects_exact_generation_and_immutable_confirmed_assets(self):
        from app.services import skill_reference_scope_service as refs
        from app.services.authoring_form_assembler import form_candidate_hash
        candidate=dict(resources=[dict(file_id='confirmed-A',role='reference')])
        source=dict(form_draft_id='form',source_revision=7,source_hash='old-raw',confirmed=True,
            candidate_hash=form_candidate_hash(candidate),runtime_bridge=dict(generation_key='two',checkpoint_id='cp',checkpoint_hash='cp-hash'))
        wanted=dict(generation_key='two',started=True,checkpoint_id='cp',checkpoint_hash='cp-hash',candidate=candidate,bridge_source=source)
        form=dict(form_json=dict(basis_file_ids=['pending-B']),generation_json=dict(generations=[dict(wanted,generation_key='one',candidate={}),wanted]))
        generation=refs._exact_bridge_generation(form,source)
        self.assertEqual(refs._generation_file_ids(generation),{'confirmed-A'})
        for change in (dict(generation_key='missing'),dict(checkpoint_hash='forged')):
            with self.assertRaisesRegex(ValueError,'reference_source_changed'):
                refs._exact_bridge_generation(form,dict(source,runtime_bridge={**source['runtime_bridge'],**change}))
