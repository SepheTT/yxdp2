"""Calculation workspace and packet execution over a synthetic bound MDA source."""
from tests.support import test_env  # noqa: F401

import asyncio
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.core.config import get_settings
from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import authoring_light as light, authoring_workspace_actions as actions
from app.services import authoring_workspace_calculation as calculation, authoring_workspace_checking as checking
from app.services import authoring_workspace_service as workspace, general_task_service as tasks
from app.services import general_authoring_service as apply_owner
from app.services import packet_v2_contract as packet
from tests.support.authoring_bridge import answers
from tests.support.packet_v2 import CAPACITY, ROUTE, version
from tests.unit import test_packet_fixed_calculation_pg as fixtures


class CalculationWorkspacePG(unittest.TestCase):
    setUpClass = classmethod(fixtures.FixedPacketPG.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.FixedPacketPG.tearDownClass.__func__)
    setUp = fixtures.FixedPacketPG.setUp
    connection = fixtures.FixedPacketPG.connection
    client = fixtures.FixedPacketPG.client
    upload = fixtures.FixedPacketPG.upload
    encounter = fixtures.FixedPacketPG.encounter
    readable = fixtures.FixedPacketPG.readable
    install_original = fixtures.FixedPacketPG.install_original
    create_version = fixtures.FixedPacketPG.create_version
    seed = fixtures.FixedPacketPG.seed
    read = fixtures.FixedPacketPG.read
    freeze = fixtures.FixedPacketPG.freeze
    confirm = fixtures.FixedPacketPG.confirm
    set_rows = fixtures.FixedPacketPG.set_rows
    model = fixtures.FixedPacketPG.model
    configure_calculation = fixtures.FixedPacketPG.configure_calculation

    def test_author_confirms_literal_choices_and_runs_frozen_segment_version(self):
        self.configure_calculation(dose='0.5 mg')
        actor = dict(user_id=self.owner, is_admin=True)
        self.enterContext(patch.object(workspace, 'get_settings', return_value=replace(
            get_settings(), feature_authoring_workspace_writes=True)))
        config = packet.RuntimeConfig.model_validate(version()['skill_config']['packet_runtime']).model_dump()
        defaults = {key: config.get(key) for key in packet.GenerationDefaults.model_fields}
        defaults['narrative_preparation'] = {
            key: config['narrative_preparation'].get(key) for key in packet.NarrativeConfig.model_fields}
        route = SimpleNamespace(**ROUTE, model_capacity={**CAPACITY, 'packet_v2':{
            **CAPACITY['packet_v2'], 'authoring_defaults':defaults}})
        self.enterContext(patch('app.services.llm_registry_service.resolve_provider_for_exact_task_route', return_value=route))
        self.enterContext(patch('app.services.llm_registry_service.resolve_provider_for_model_name', return_value=route))
        # The synthetic registry has no stored platform-default runtime route.
        self.enterContext(patch.object(apply_owner, '_runtime_model_ready', return_value=True))

        quotes = dict(scope='纳入合成品种。', time='从开始当天算到结束当天。',
                      group='同品种同剂型的连续记录合并后逐段检查。', dose='用原文单位和频次算每日剂量。')
        original = '\n'.join(quotes.values())
        form = AuthoringFormInput(name='合成时段检查', processing='encounter',
            authoring_entry=AuthoringEntry(original_text=original, route='encounter'))
        requirements = answers('medication')
        requirements['C8'].update(mode='combined', rule=quotes['group'])

        async def run():
            with self.connection() as conn:
                draft = workspace.create_workspace(conn, create_request_id=str(uuid4()),
                    adapter_key=checking.KEY, form=form, **actor)
                root = draft['form_draft_id']

                def action(draft, name, payload):
                    return actions.execute_action(conn, root_id=root, action=name, request_id=str(uuid4()),
                        expected_workspace_revision=draft['workspace']['workspace_revision'],
                        base=None, payload=payload, **actor)

                def save_requirements(draft):
                    return action(draft, 'save_requirements', dict(answers=list(requirements.values()),
                        confirmed=list(light.ORDER), calculation_quotes=quotes, independent=False,
                        display_accepted=True))['draft']

                requirements['C4'].update(facts='原医嘱、病程记录和检验结果都要使用。')
                draft = save_requirements(draft)
                config = draft['workspace']['adapter_view']
                self.assertIs(config.get('ready'), False, config)
                self.assertTrue(config['calculation']['sources'])
                aspects = next(q['answer']['aspects'] for group in config['groups'] for q in group['questions']
                               if q['answer']['key'] == 'C1')
                caps = checking.bridge.load_capabilities(conn, **actor)
                source = next(s['id'] for s in checking.bridge.source_map(caps).values()
                              if calculation.eligible(s) and s['data_types'] == ['MEDICATION'])
                options = dict(source_id=source, sample_version_id=self.vid,
                    include=[dict(name='合成品种', group='合成品种', form='合成剂型')],
                    unmatched='exclude', start='same_day', temporary='execution', include_end=True,
                    use_discharge=False, gap_days=0, same_day='count_each', day_count_aspects=[aspects[1]['id']],
                    daily_dose=dict(aspect=aspects[0]['id'], unit='mg', frequencies={'QD':'1'}))
                with patch.object(tasks, '_call_llm_with_tools',
                                  side_effect=AssertionError('calculation preview must stay model-free')):
                    self.assertIn('病程记录和检验结果', config['calculation']['background_gaps'][0]['text'])
                    label_categories = dict(ok='no_concern', issue='issue', manual='manual_required')
                    for name, payload in [('preview_calculation', {}), ('confirm_material',
                            dict(preview_hash='0'*64, label_categories=label_categories))]:
                        with self.assertRaisesRegex(checking.AuthoringFormError, 'workspace_calculation_background_unavailable'):
                            action(draft, name, dict(choices=options, **payload))
                        conn.rollback()
                    requirements['C4'].update(facts=calculation.SUPPORTED_FACTS, overview='unused', limit='')
                    draft = save_requirements(draft)
                    config = draft['workspace']['adapter_view']
                    self.assertFalse(config['calculation']['background_gaps'])
                    aspects = next(q['answer']['aspects'] for group in config['groups'] for q in group['questions']
                                   if q['answer']['key'] == 'C1')
                    options['daily_dose']['aspect'] = aspects[0]['id']
                    options['day_count_aspects'] = [aspects[1]['id']]
                    malformed = {**options, 'daily_dose': {**options['daily_dose'],
                        'frequencies': 'QD=1\n\nQD=2\nBID 2'}}
                    with patch.object(calculation, 'material_preview', side_effect=AssertionError('invalid rows reached trial')):
                        with self.assertRaisesRegex(checking.AuthoringFormError, 'workspace_calculation_frequency_invalid') as caught:
                            action(draft, 'preview_calculation', dict(choices=malformed))
                    self.assertIn('第 3 行与第 1 行', caught.exception.detail['message'])
                    self.assertIn('第 4 行', caught.exception.detail['message'])
                    literal = {**options, 'include':[dict(name='合成', mode='eq', group='合成', form='合成剂型')]}
                    zero = action(draft, 'preview_calculation', dict(choices=literal))['result']
                    self.assertEqual(zero['objects'], [])
                    self.assertEqual(zero['empty_scope']['counts']['exclude'], 2)
                    self.assertEqual(zero['empty_scope']['examples'], [
                        dict(name='合成品种', route='A', decision='exclude', matched=[])])
                    self.assertEqual(zero['empty_scope']['rules'][0]['conditions'][0]['op'], 'eq')
                    self.assertNotIn('rs_', json.dumps(zero, ensure_ascii=False))
                    trial = action(draft, 'preview_calculation', dict(choices=options))
                    self.assertEqual(trial['draft']['workspace']['workspace_revision'],
                                     draft['workspace']['workspace_revision'])
                    self.assertEqual(trial['draft']['workspace']['attempts'], [])
                    selected, = trial['result']['objects']
                    self.assertEqual(selected['member_count'], 2)
                    self.assertEqual(len(selected['member_urls']), 2)
                    self.assertNotIn('rs_', json.dumps(selected))
                    self.assertEqual(trial['result']['scope_counts'], dict(include=2, exclude=0, pending=0))
                    # The same native binding used as a comparison adds a second
                    # receipt even when it happens to contain the same rows.
                    comparison = dict(adapter_key=checking.KEY, material_id=self.eid, material_revision=self.vid)
                    compared = action(draft, 'preview_calculation',
                                      dict(choices=options, comparison_material=comparison))['result']
                    self.assertNotEqual(trial['result']['hash'], compared['hash'])
                    self.assertEqual(compared['comparison']['objects'], trial['result']['objects'])
                    self.assertTrue(compared['comparison_material']['source_revision'])
                    with self.assertRaisesRegex(checking.AuthoringFormError, 'workspace_calculation_preview_changed'):
                        action(draft, 'confirm_material', dict(choices=options,
                            preview_hash=compared['hash'], label_categories=label_categories))
                    conn.rollback()
                    with self.assertRaisesRegex(checking.AuthoringFormError, 'workspace_material_changed'):
                        action(draft, 'confirm_material', dict(choices=options, comparison_material={
                            **compared['comparison_material'], 'source_revision':str(uuid4())},
                            preview_hash=compared['hash'], label_categories=label_categories))
                    conn.rollback()
                    with self.assertRaisesRegex(checking.AuthoringFormError, 'workspace_calculation_preview_changed'):
                        action(draft, 'confirm_material', dict(choices={**options, 'include_end':False},
                            preview_hash=trial['result']['hash'], label_categories=label_categories))
                    draft = action(draft, 'confirm_material', dict(choices=options,
                        comparison_material=compared['comparison_material'], preview_hash=compared['hash'],
                        label_categories=label_categories))['draft']
                self.assertTrue(draft['workspace']['adapter_view']['ready'])
                response, run_id = await workspace.start_attempt(conn, root_id=root,
                    actor=SimpleNamespace(**actor, role='admin'), request_key=str(uuid4()), purpose='initial',
                    expected_workspace_revision=draft['workspace']['workspace_revision'])
                self.assertEqual(response.headers['X-Run-Id'], run_id)
                async for _ in response.body_iterator:
                    pass
                row = conn.execute('SELECT output_object_json,error_text FROM general_runs WHERE run_id=%s',
                                   (run_id,)).fetchone()
                self.assertIsNone(row['error_text'])
                report = json.loads(row['output_object_json'])
                self.assertEqual(report['completion']['expected_pairs'], 2)
                self.assertEqual(report['completion']['model_pairs'], 2, {
                    'completion': report['completion'],
                    'gaps': [item.get('gap_reasons') for item in report['items']],
                    'provider_requests': len(self.requests),
                })
                self.assertEqual(report['calculation_segments']['objects'][0]['members'], selected['members'])
                self.assertEqual(report['calculation_segments']['objects'][0]['member_urls'], selected['member_urls'])

        def provider(*args, **kwargs):
            result = self.model(*args, **kwargs)
            response = json.loads(result['content'])
            for item in response['items']:
                item['label'] = '符合本项要求'
            return {**result, 'content': json.dumps(response, ensure_ascii=False)}

        with patch.object(tasks, '_call_llm_with_tools', side_effect=provider):
            asyncio.run(run())
