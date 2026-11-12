"""Model names are transport identities, never task eligibility rules."""
from tests.support import test_env  # noqa: F401
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
import os
import unittest
from unittest.mock import Mock, patch

from app.core.forbidden_models import ForbiddenModelError
from app.services import llm_registry_service as registry, patient_record_models as patient
from app.services.check_runner import llm as checker
from app.services.source_qa_service import validate_source_qa_target, resolve_source_qa_target
from tests.support.model_targets import exact_target

NAMES = ('qwen3.8-27b', 'qwen3.6-35b-a3b', 'Qwen3.6-35B-A3B-FP8', 'another-registered-model')


def row(name):
    return dict(model_id='default', model_name=name, model_alias='fixture',
                api_base='http://fixture/v1', capabilities=['chat', 'vision'])


class RoutedModelTargets(unittest.TestCase):
    def test_all_patient_tasks_and_checker_tasks_accept_exact_registered_target(self):
        for name in NAMES:
            with self.subTest(name=name), patch.dict(os.environ, {patient.COMPARISON_ENV:''}), \
                 patch.object(patient, 'ensure_patient_record_task_routes'), \
                 patch.object(checker, 'ensure_routes'), \
                 patch.object(patient, 'fetch_all', return_value=[{}]), \
                 patch.object(registry, 'resolve_provider_for_task', side_effect=AssertionError('fallback')):
                for task in patient.TASKS + checker.TASKS:
                    target = SimpleNamespace(model_name=name, api_base='http://fixture/v1', task_name=task, capability='chat')
                    with patch.object(registry, 'resolve_provider_for_exact_task_route', return_value=target):
                        resolve = patient.resolve_model if task in patient.TASKS else checker.resolve
                        self.assertIs(resolve(object(), task), target)

    def test_patient_metadata_must_match_this_resolved_target(self):
        for name in NAMES:
            meta = dict(llm_mode='remote_exact', model_name=name)
            patient.validate_meta(meta, expected_model=name)
            patient.validate_meta({**meta, 'resolved_model_name':name})
            with self.assertRaisesRegex(ValueError, 'MODEL_MISMATCH'):
                patient.validate_meta(meta, expected_model='different-model')
            with self.assertRaisesRegex(ValueError, 'MODEL_MISMATCH'):
                patient.validate_meta(meta)

    def test_default_chat_lookup_is_unique_enabled_chat_and_policy_checked(self):
        for name in NAMES:
            with patch.object(registry, 'fetch_all', return_value=[row(name)]) as read:
                self.assertEqual(registry.default_chat_model_for_missing_route(object())['model_name'], name)
                sql = read.call_args.args[1]
                for predicate in ('m.is_default_chat = true', "m.status='enabled'", "p.status='enabled'"):
                    self.assertIn(predicate, sql)
                self.assertNotIn('m.model_name=', sql)
        for rows, code in (([], 'NOT_REGISTERED'), ([row(NAMES[1])]*2, 'AMBIGUOUS'),
                           ([{**row(NAMES[1]), 'capabilities':['vision']}], 'NOT_REGISTERED')):
            with patch.object(registry, 'fetch_all', return_value=rows), self.assertRaisesRegex(ValueError, code):
                registry.default_chat_model_for_missing_route(object())
        for changed in ({'model_name':'MiniMax-M2.7'}, {'model_alias':'MiniMax-M2.7'}, {'api_base':'https://api.minimax.io/v1'}):
            with patch.object(registry, 'fetch_all', return_value=[{**row(NAMES[1]), **changed}]), self.assertRaises(ForbiddenModelError):
                registry.default_chat_model_for_missing_route(object())

    def test_missing_patient_and_checker_routes_seed_default_and_preserve_existing(self):
        for module, ensure in ((patient, patient.ensure_patient_record_task_routes), (checker, checker.ensure_routes)):
            for name in NAMES:
                with self.subTest(module=module.__name__, name=name), \
                     patch.object(module, 'fetch_one', return_value=None), \
                     patch.object(registry, 'fetch_all', return_value=[row(name)]), \
                     patch.object(registry, 'seed_task_route_if_missing') as seed:
                    ensure(object())
                    self.assertEqual(seed.call_count, len(module.TASKS))
                    self.assertTrue(all(call.kwargs['model_id']=='default' for call in seed.call_args_list))
            with patch.object(module, 'fetch_one', return_value={'model_id':'explicit'}), \
                 patch.object(registry, 'default_chat_model_for_missing_route', side_effect=AssertionError('default read')):
                self.assertEqual(ensure(object()), 'explicit')

    def test_visual_routes_seed_default_with_declared_vision_and_do_not_change_models(self):
        for ensure in (registry.ensure_document_visual_structure_task_route,
                       registry.ensure_document_visual_table_task_route, registry.ensure_document_visual_qa_task_route):
            for name in NAMES:
                with self.subTest(ensure=ensure.__name__, name=name), patch.object(registry, 'fetch_one', return_value=None), \
                     patch.object(registry, 'fetch_all', return_value=[row(name)]), \
                     patch.object(registry, 'get_config_version', return_value=1), \
                     patch.object(registry, 'seed_task_route_if_missing', return_value=True) as seed, \
                     patch.object(registry, 'execute', side_effect=AssertionError('model mutation')):
                    result=ensure(object())
                    self.assertEqual(result['model_name'], name)
                    self.assertEqual(seed.call_args.kwargs['capability'], 'vision')
            with patch.object(registry, 'fetch_one', return_value=None), \
                 patch.object(registry, 'fetch_all', return_value=[{**row(NAMES[1]), 'capabilities':['chat']}]), \
                 self.assertRaisesRegex(ValueError, 'VISION_REQUIRED'):
                ensure(object())
            with patch.object(registry, 'fetch_one', return_value={'model_id':'explicit'}), \
                 patch.object(registry, '_assert_registry_model_allowed'), \
                 patch.object(registry, 'get_config_version', return_value=1), \
                 patch.object(registry, 'fetch_all', side_effect=AssertionError('default read')):
                self.assertFalse(ensure(object())['changed'])

    def test_source_qa_accepts_registered_names_and_rejects_mismatch_fallback_or_forbidden(self):
        for name in NAMES:
            target=exact_target(model_name=name, qwen36_thinking_mode='disabled')
            validate_source_qa_target(target)
            target.model_name='different-model'
            with self.assertRaisesRegex(ValueError, 'route_mismatch'):validate_source_qa_target(target)
            target.model_name=name;target.exact_route=False
            with self.assertRaisesRegex(ValueError, 'route_mismatch'):validate_source_qa_target(target)
        for name in ('MiniMax-M2.7',):
            with self.assertRaises(ForbiddenModelError):
                validate_source_qa_target(exact_target(model_name=name, qwen36_thinking_mode='disabled'))

    def test_source_qa_resolver_uses_exact_route_and_cannot_fallback(self):
        from app.core.config import get_settings
        settings=replace(get_settings(), llm_enabled=True, llm_mock_mode=False)
        for name in NAMES:
            target=SimpleNamespace(model_name=name, api_base='http://fixture/v1', api_key='fixture')
            with patch('app.core.config.get_settings',return_value=settings), \
                 patch('app.services.source_qa_service.get_conn', return_value=Mock(__enter__=Mock(return_value=object()), __exit__=Mock(return_value=False))), \
                 patch.object(registry,'resolve_provider_for_exact_task_route', return_value=target) as exact, \
                 patch('app.services.system_settings_service.get_effective_qwen36_thinking_mode', return_value=('disabled','fixture')):
                result=resolve_source_qa_target(task_name='default_agent_turn_v1',source_context={})
                self.assertEqual(result.model_name, name)
                self.assertTrue(result.exact_route)
                exact.assert_called_once_with(unittest.mock.ANY,task_name='default_agent_turn_v1',capability='chat')

    def test_source_qa_legacy_registry_modes_still_resolve_exact_route(self):
        from app.core.config import get_settings
        for mode in ('false', 'shadow'):
            settings = replace(get_settings(), llm_enabled=True, llm_mock_mode=False, model_registry_enabled=mode)
            resolved = SimpleNamespace(model_name=NAMES[1], api_base='http://fixture/v1', api_key='fixture')
            with self.subTest(mode=mode), patch('app.core.config.get_settings', return_value=settings), \
                 patch('app.services.source_qa_service.get_conn', return_value=Mock(__enter__=Mock(return_value=object()), __exit__=Mock(return_value=False))), \
                 patch.object(registry, 'resolve_provider_for_exact_task_route', return_value=resolved) as exact, \
                 patch.object(registry, 'resolve_provider_for_task', side_effect=AssertionError('fallback')), \
                 patch('app.services.system_settings_service.get_effective_qwen36_thinking_mode', return_value=('disabled', 'fixture')):
                target = resolve_source_qa_target(task_name='default_agent_turn_v1', source_context={})
                validate_source_qa_target(target)
                self.assertIs(target.resolved, resolved)
                exact.assert_called_once()

    def test_source_qa_mock_or_disabled_transport_never_resolves_or_calls_provider(self):
        from app.core.config import get_settings
        for enabled, mock in ((True, True), (False, False)):
            settings = replace(get_settings(), llm_enabled=enabled, llm_mock_mode=mock)
            with self.subTest(enabled=enabled, mock=mock), patch('app.core.config.get_settings', return_value=settings), \
                 patch('app.services.source_qa_service.get_conn', side_effect=AssertionError('unexpected DB')), \
                 self.assertRaisesRegex(ValueError, 'MODEL_MOCK_REJECTED'):
                resolve_source_qa_target(task_name='default_agent_turn_v1', source_context={})

    def test_qwen36_suffixes_disable_thinking(self):
        from app.llm.request_options import apply_llm_request_options
        for name in NAMES[:3]:
            payload={}
            apply_llm_request_options(payload,model_name=name,qwen36_thinking_mode='disabled',
                                      reasoning_split=True,legacy_enable_thinking=True)
            self.assertIs(payload['enable_thinking'],False)
            if name != NAMES[0]:self.assertIs(payload['chat_template_kwargs']['enable_thinking'],False)

    def test_six_step_qa_uses_its_frozen_model_name(self):
        import asyncio
        from tests.unit.test_patient_record_p2m2 import Harness
        from app.services.patient_record_qa_service import QAService
        for name in NAMES[:3]:
            harness=Harness()
            async def model(*args, **kwargs):
                data, meta = await harness.model(*args, **kwargs)
                return data, {**meta, 'model_name':name, 'resolved_model_name':name}
            engine=QAService(dict(qa_run_id='run',user_id='u',version_id='v',parse_run_id='p',encounter_id='e',model_name=name),
                             harness.tool,model,harness.publish,harness.cancelled)
            result=asyncio.run(engine.run('记录了什么'))
            self.assertNotEqual(result['status'], 'failed')
            self.assertTrue(result['facts'])
            self.assertTrue(all(c['meta']['model_name']==name for c in result['budget']['calls']))

    def test_structured_call_checks_this_target_before_exporting_metadata(self):
        from app.core.config import get_settings
        from app.services.patient_record_identity import ModelCandidates
        settings=replace(get_settings(),llm_enabled=True,llm_mock_mode=False)
        for name in NAMES[:3]:
            target=SimpleNamespace(model_name=name,api_base='http://fixture/v1')
            client=Mock()
            client.call_structured_exact.return_value=({'candidates':[]},{'model_name':name,'llm_mode':'remote_exact'})
            with patch.object(patient,'get_settings',return_value=settings), \
                 patch.object(patient,'get_conn',return_value=Mock(__enter__=Mock(return_value=Mock()),__exit__=Mock(return_value=False))), \
                 patch.object(patient,'resolve_model',return_value=target), \
                 patch('app.services.patient_record_identity._authorize_transmission'), \
                 patch('app.llm.client.get_llm_client',return_value=client):
                _,meta=patient.call_model(patient.IDENTITY_TASK,{},ModelCandidates,'v',{})
                self.assertEqual(meta['resolved_model_name'],name)
                client.call_structured_exact.return_value=({'candidates':[]},{'model_name':'other','llm_mode':'remote_exact'})
                with self.assertRaisesRegex(ValueError,'MODEL_MISMATCH'):
                    patient.call_model(patient.IDENTITY_TASK,{},ModelCandidates,'v',{})

    def test_checker_rejects_response_model_mismatch(self):
        target=SimpleNamespace(model_name=NAMES[1])
        client=Mock()
        client.chat_tools_exact.return_value={'model_name':'other', 'tool_calls':[]}
        with patch.object(checker,'resolve',return_value=target), self.assertRaisesRegex(ValueError,'MODEL_MISMATCH'):
            checker.call_tool(object(),checker.CELLS_TASK,[],{},source_context={},client=client)


if __name__=='__main__':unittest.main()
