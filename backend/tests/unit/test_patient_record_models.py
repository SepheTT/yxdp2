from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch, Mock
from app.services import patient_record_models as m


class PatientModelTests(unittest.TestCase):
    def target(self):
        return {'model_id':'qwen-test','model_name':m.MODEL,'model_alias':'qwen-test','capabilities':'["chat"]','api_base':'http://127.0.0.1:9999/v1'}

    def test_all_three_routes_written_idempotently_without_default(self):
        from app.services import llm_registry_service as registry
        with patch.object(m,'fetch_all',return_value=[self.target()]), patch.object(m,'fetch_one',return_value=None), patch.object(registry,'upsert_task_route') as upsert:
            m.ensure_patient_record_task_routes(object())
            self.assertEqual({c.kwargs['task_name'] for c in upsert.call_args_list},set(m.TASKS))
            self.assertTrue(all(c.kwargs['model_id']=='qwen-test' for c in upsert.call_args_list))
        with patch.object(m,'fetch_all',return_value=[self.target()]), patch.object(m,'fetch_one',return_value={'model_id':'qwen-test','capability':'chat'}), patch.object(registry,'upsert_task_route') as upsert:
            m.ensure_patient_record_task_routes(object()); upsert.assert_not_called()

    def test_exact_resolver_rejects_wrong_target_and_never_uses_default(self):
        from app.services import llm_registry_service as registry
        with patch.object(m,'ensure_patient_record_task_routes'), patch.object(registry,'resolve_provider_for_exact_task_route',return_value=Mock(model_name='other',api_base='http://local')):
            with self.assertRaisesRegex(ValueError,'MODEL_MISMATCH'): m.resolve_model(object(),m.IDENTITY_TASK)

    def test_skill_run_exact_route_fails_closed_and_never_seeds_at_runtime(self):
        from app.services import llm_registry_service as registry
        target=Mock(model_name=m.MODEL,api_base='http://local',task_name=m.SKILL_RUN_TASK,capability='chat')
        with patch.object(m,'ensure_patient_record_task_routes',side_effect=AssertionError('runtime seed')), \
             patch.object(registry,'resolve_provider_for_task',side_effect=AssertionError('fallback')), \
             patch.object(registry,'resolve_provider_for_exact_task_route',return_value=target) as exact:
            for rows,code in [([], 'ROUTE_MISSING'),([{},{}], 'ROUTE_AMBIGUOUS')]:
                with patch.object(m,'fetch_all',return_value=rows),self.assertRaisesRegex(ValueError,code):
                    m.resolve_model(object(),m.SKILL_RUN_TASK)
            with patch.object(m,'fetch_all',return_value=[{}]):
                self.assertIs(m.resolve_model(object(),m.SKILL_RUN_TASK),target)
                self.assertEqual(exact.call_args.kwargs,{'task_name':m.SKILL_RUN_TASK,'capability':'chat'})
                target.model_name='deepseek-v4-flash'
                with self.assertRaisesRegex(ValueError,'MODEL_MISMATCH'):m.resolve_skill_run_model(object())
                target.model_name=m.MODEL;target.task_name='general_task'
                with self.assertRaisesRegex(ValueError,'MODEL_MISMATCH'):m.resolve_skill_run_model(object())

    def test_forbidden_endpoint_rejected(self):
        from app.core.forbidden_models import ForbiddenModelError
        target=self.target(); target['api_base']='https://api.minimax.io/v1'
        with patch.object(m,'fetch_all',return_value=[target]),patch.object(m,'fetch_one',return_value=None):
            with self.assertRaises(ForbiddenModelError): m.ensure_patient_record_task_routes(object())

    def test_skill_run_target_cannot_use_mock_or_disabled_transport(self):
        from types import SimpleNamespace
        for mock, enabled in [(True, True), (False, False)]:
            with self.assertRaisesRegex(ValueError, 'MODEL_MOCK_REJECTED'):
                m.skill_run_target(run_id='run', source_context={}, settings=SimpleNamespace(
                    llm_mock_mode=mock, llm_enabled=enabled))

    def test_qwen38_thinking_transport_is_off_for_every_task(self):
        from app.services.system_settings_service import get_effective_qwen36_thinking_mode
        from app.llm.request_options import apply_llm_request_options
        for task in m.TASKS:
            mode,source=get_effective_qwen36_thinking_mode(task_name=task)
            self.assertEqual((mode,source),('disabled','patient_record_required'))
            payload={'model':m.MODEL}
            apply_llm_request_options(payload,model_name=m.MODEL,qwen36_thinking_mode=mode,
                                      reasoning_split=True,legacy_enable_thinking=True)
            self.assertIs(payload['enable_thinking'],False)

    def test_startup_and_identity_use_patient_exact_path(self):
        from pathlib import Path
        root=Path(__file__).resolve().parents[2]/'app'
        self.assertIn('ensure_patient_record_task_routes(conn)',(root/'main.py').read_text())
        from app.services.patient_record_identity import model_candidates,ModelCandidates
        with patch.object(m,'call_model',return_value=({'candidates':[]},{'llm_mode':'remote_exact'})) as call:
            model_candidates({'page_no':1,'text':'no identity'},'v',{})
        self.assertEqual(call.call_args.args[0],m.IDENTITY_TASK)
        self.assertIs(call.call_args.args[2],ModelCandidates)


class TransportDecodeTests(unittest.TestCase):
    def test_client_decodes_stringified_list_fields_only(self):
        # Real qwen3.8-27b tool arguments sometimes carry nested lists as JSON text.
        from app.llm.client import _decode_stringified_containers
        from app.services.patient_record_fact_schema import Extraction, BasicInfo
        raw={'facts':'\n[{"ref":"u1","dimension":"diagnosis","fields":{"name":"肺炎"}}]\n',
             'no_fact':'[]','needs_review':[],'failed':'[]'}
        data=Extraction.model_validate(_decode_stringified_containers(raw,Extraction)).model_dump()
        self.assertEqual(data['facts'][0]['ref'],'u1'); self.assertEqual(data['no_fact'],[])
        # A plain string field that happens to look like JSON is never reinterpreted.
        self.assertEqual(_decode_stringified_containers({'name':'[1]','value':'{a}'},BasicInfo),{'name':'[1]','value':'{a}'})


class BackgroundPriorityTests(unittest.TestCase):
    def test_priority_only_when_configured_and_only_for_patient_record_tasks(self):
        from app.llm.request_options import apply_background_priority
        self.assertNotIn('priority',apply_background_priority({},task_name=m.FACT_EXTRACT_TASK,priority=None))
        self.assertEqual(apply_background_priority({},task_name=m.FACT_EXTRACT_TASK,priority=10)['priority'],10)
        self.assertNotIn('priority',apply_background_priority({},task_name='chat_answer',priority=10))
