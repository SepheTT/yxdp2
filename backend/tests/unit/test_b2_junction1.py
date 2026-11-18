"""Approved authoring inputs and immutable generation selection, zero model."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from pathlib import Path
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
    def descriptor(self, asset=None):
        if asset is None:
            return sources.authoring_bridge_sources(None, user_id='author', is_admin=False)
        with patch.object(Path, 'read_text', return_value=json.dumps(asset)):
            return sources.authoring_bridge_sources(None, user_id='author', is_admin=False)

    def test_named_single_type_keeps_every_existing_source_and_scope_unchanged(self):
        asset = json.loads((Path(sources.__file__).resolve().parents[1] / 'assets/record_source_description.json').read_text())
        current = self.descriptor()
        asset['source_labels'].pop('MEDICATION')
        previous = self.descriptor(asset)
        projected = {s['id']: s for s in current['sources']}
        raw_entries=projected.pop('raw_explicit_entries')
        self.assertTrue(raw_entries['target_supported'])
        self.assertFalse(raw_entries['background_supported'])
        self.assertEqual(raw_entries['name_field'],'entry_text')
        self.assertEqual([s for s in current['sources'] if s['id'] != 'MEDICATION'], previous['sources'])
        self.assertEqual({k: v for k, v in current.items() if k != 'sources'},
                         {k: v for k, v in previous.items() if k != 'sources'})
        self.assertEqual(projected['MEDICATION'], dict(projected['drug_name'],
            id='MEDICATION', label='用药医嘱（不含每日执行记录）', data_types=['MEDICATION']))
        self.assertEqual(projected['drug_name']['label'], '用药记录')
        self.assertEqual(projected['drug_name']['data_types'], ['MEDICATION', 'V_MEDICATION'])
        self.assertEqual(projected['item_name']['data_types'], ['LAB_ITEM'])
        self.assertEqual(projected['treatment_name']['data_types'], ['TREATMENT', 'V_TREATMENT'])
        self.assertEqual(projected['CASE_INFO']['data_types'], ['CASE_INFO'])
        self.assertEqual(len(current['sources']), 10)
        self.assertEqual(len(projected), 9)
        self.assertEqual(projected['pdf_order_rows']['source_kind'], 'pdf')
        self.assertEqual(projected['pdf_order_rows']['data_types'], ['PDF_TABLE_ROW'])
        self.assertEqual(projected['pdf_order_rows']['name_field'], 'order_text')
        self.assertFalse(projected['treatment_name']['target_supported'])
        self.assertEqual(projected['TREATMENT']['data_types'], ['TREATMENT'])
        self.assertTrue(projected['TREATMENT']['target_supported'])

    def test_single_type_projection_uses_only_non_medication_metadata(self):
        asset = dict(version='synthetic/v1', source_kind='synthetic', description_sha256='synthetic',
            directory_types_versions=['synthetic/v1'], row_unit='one_snapshot_detail',
            verified_free_text_data_types=[], unknown_type_policy='range_gap_no_inference',
            source_labels=dict(fee_title='合成收费记录', CHARGE='合成基础收费条目'),
            entries=[dict(data_type=t, data_sources=['LONGTERM_ORDER'], document_types=['医嘱单（长期）'],
                representation='structured_row', name_field='fee_title') for t in ('CHARGE', 'V_CHARGE')])
        projected = {s['id']: s for s in self.descriptor(asset)['sources']}
        self.assertEqual(projected['fee_title']['data_types'], ['CHARGE', 'V_CHARGE'])
        self.assertEqual(projected['CHARGE'], dict(projected['fee_title'],
            id='CHARGE', label='合成基础收费条目', data_types=['CHARGE']))
        self.assertTrue(projected['CHARGE']['target_supported'])
        asset['source_target_metadata'] = dict(fee_title=dict(target_supported=False),
            CHARGE=dict(target_fields=dict(charge_category=dict(label='合成类别',known_values=['甲类','乙类']))))
        scoped = {s['id']:s for s in self.descriptor(asset)['sources']}
        self.assertFalse(scoped['fee_title']['target_supported'])
        self.assertTrue(scoped['CHARGE']['target_supported'])
        self.assertEqual(scoped['CHARGE']['target_fields']['charge_category']['known_values'],['甲类','乙类'])

    def test_single_type_label_must_resolve_to_an_inspected_structured_row(self):
        asset = json.loads((Path(sources.__file__).resolve().parents[1] / 'assets/record_source_description.json').read_text())
        for typ in ('UNKNOWN_TYPE', 'COURSE_INFO'):
            with self.subTest(data_type=typ):
                changed = deepcopy(asset)
                changed['source_labels'][typ] = '未经核准的来源'
                with self.assertRaises(AuthoringFormError) as caught:
                    self.descriptor(changed)
                self.assertEqual(caught.exception.code, 'bridge_source_descriptor_changed')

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
        self.assertEqual(len(value['narrative_scope']['verified_free_text_data_types']),15)
        projected={s['id']:s for s in value['sources']}
        raw_entries=projected.pop('raw_explicit_entries')
        self.assertTrue(raw_entries['target_supported'])
        self.assertFalse(raw_entries['background_supported'])
        self.assertEqual(raw_entries['name_field'],'entry_text')
        self.assertEqual({s['name_field'] for s in projected.values() if s['target_supported']},{'drug_name','treatment_name','item_name','order_text','entry_text'})
        self.assertEqual({s['name_field'] for s in value['sources'] if s['target_supported']},{'drug_name','treatment_name','item_name','entry_text','order_text'})
        self.assertTrue(any(not s['target_supported'] and s['name_field'] is None for s in projected.values()))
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
