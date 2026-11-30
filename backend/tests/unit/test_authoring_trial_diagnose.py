"""A wrong trial result gets a named cause, the evidence behind it, and a change only when one can be taken as shown."""
from tests.support import test_env  # noqa: F401

import json
import unittest
from unittest.mock import patch

from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_assist_service as assist
from app.services import authoring_form_service as forms
from app.services import authoring_trial_diagnose_service as service

FORM = AuthoringFormInput(name='激素点评', purpose='点评住院病历里的糖皮质激素使用。',
                          checks='停药与撤药判定：长期或大剂量用药后，是否存在突然停药或减量过快。', output='结论：合理、部分合理、不合理。')
DRAFT = dict(form_json=FORM.model_dump(), revision=3, generation_json=dict(generations=[dict(apply_result=dict(
    skill_id='s', version_id='v1', document_batch_entry=dict(skill_id='s-doc', version_id='v1-doc')))]))
RUN = dict(run_id='run-1', skill_id='s', skill_version_id='v1', user_id='u', status='success', run_purpose='studio_eval',
           output='结论：不合理。泼尼松停用前未见减量方案。', output_object_json=None,
           author_result_json=json.dumps(dict(state='done', conclusion='不合理', values=dict(f1='泼尼松停用前未见减量方案')), ensure_ascii=False),
           agent_trace_json=json.dumps(dict(steps=[dict(step='read_record', range='长期医嘱单 第2页')]), ensure_ascii=False), trace_json=None)


class FakeClient:
    def __init__(self, output):
        self.output, self.contexts = output, []

    def call_structured_exact(self, **kwargs):
        self.contexts.append(kwargs['context'])
        return self.output, {}


class DiagnoseTests(unittest.TestCase):
    def setUp(self):
        for target, value in ((assist.sessions, dict(_assert_route_stable=object())),):
            for name, ret in value.items():
                patcher = patch.object(target, name, return_value=ret)
                patcher.start()
                self.addCleanup(patcher.stop)
        for name, ret in (('app.services.authoring_form_service._owned', DRAFT),
                          ('app.services.patient_record_run_access.bound_run_read_access', (False, None)),
                          # The shared read gate is proved on real runs in test_authoring_workspace_read_gate_pg.
                          ('app.services.skill_run_router_service.studio_run_read_error', None)):
            patcher = patch(name, return_value=ret)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_with(self, output, row=RUN, kind='not_a_problem', user='u'):
        client = FakeClient(output)
        with patch.object(service, 'fetch_one', return_value=row):
            result = service.diagnose(object(), form_draft_id='d', user_id=user, is_admin=False, run_id='run-1',
                                      feedback_kind=kind, feedback_text='疗程只有 4 天，短程可以直接停。', llm_client=client)
        return result, client

    def test_a_rule_gap_comes_with_a_change_that_fits_the_description(self):
        result, client = self.run_with(dict(cause='规则没写清', evidence='描述只写了长期或大剂量用药后不能突然停药。',
            edit=dict(section='检查项和判断规则', op='append', text='疗程不超过 7 天的短程用药可以直接停药。'), action='rerun'))
        self.assertEqual((result['cause'], result['action']), ('rule_gap', ''))
        self.assertEqual(result['edit'], dict(section='checks', op='append', find='', text='疗程不超过 7 天的短程用药可以直接停药。'))
        context = client.contexts[0]
        self.assertEqual(context['author_feedback']['kind'], '这条问题不成立')
        self.assertIn('长期医嘱单 第2页', json.dumps(context['run_digest'], ensure_ascii=False))
        self.assertEqual(context['result']['arranged']['conclusion'], '不合理')

    def test_a_change_that_does_not_fit_the_text_is_dropped_and_other_causes_name_a_next_step(self):
        result, _ = self.run_with(dict(cause='规则没写清', evidence='e', edit=dict(section='检查项和判断规则', op='replace',
                                                                              find='原文里没有', text='x')))
        self.assertEqual((result['cause'], result['edit']), ('rule_gap', None))
        result, _ = self.run_with(dict(cause='依据资料缺', evidence='e', action='select_basis',
                                       edit=dict(section='用途', op='append', text='x')))
        self.assertEqual((result['cause'], result['edit'], result['action']), ('missing_basis', None, 'select_basis'))
        result, _ = self.run_with(dict(cause='说不清', evidence='e', missing='没记录读了哪几页'))
        self.assertEqual((result['cause'], result['missing']), ('not_enough_evidence', '没记录读了哪几页'))

    def test_a_document_capability_s_trials_run_on_its_batch_entry(self):
        result, _ = self.run_with(dict(cause='偶发', evidence='e', action='rerun'), row=dict(RUN, skill_id='s-doc', skill_version_id='v1-doc'))
        self.assertEqual((result['cause'], result['action']), ('flaky', 'rerun'))

    def test_delivered_ranges_survive_trimming(self):
        steps = [dict(step=f'step_{n}') for n in range(30)] + [dict(step='material_model_delivery', record_ranges=['长期医嘱单 第2页'])]
        digest = service.run_digest(dict(agent_trace_json=json.dumps(dict(steps=steps), ensure_ascii=False), trace_json=None))
        self.assertIn('长期医嘱单 第2页', json.dumps(digest['delivered'], ensure_ascii=False))
        self.assertEqual((len(digest['steps']), digest['steps_omitted']), (20, 10))

    def test_what_the_run_was_handed_survives_the_model_budget(self):
        delivered = [dict(step='material_model_delivery', record_ranges=[dict(source_ref=f'文书{n}', start=0, end=900, quote='"字"' * 300)])
                     for n in range(8)]
        steps = [dict(step=f'step_{n}', note='x' * 500) for n in range(20)]
        digest = service.fit_digest(service.run_digest(dict(agent_trace_json=json.dumps(dict(steps=delivered + steps), ensure_ascii=False), trace_json=None)))
        self.assertLessEqual(len(json.dumps(digest, ensure_ascii=False)), service.DIGEST_LIMIT)
        self.assertEqual(len(digest['delivered']), 8)
        self.assertTrue(all(f'文书{n}' in digest['delivered'][n] for n in range(8)))
        self.assertGreater(digest.get('steps_omitted', 0), 0)

    def test_a_long_delivery_history_still_fits_and_says_how_much_was_left_out(self):
        delivered = [dict(step='material_model_delivery', record_ranges=[dict(source_ref=f'文书{n}', start=0, end=900, quote='"字"' * 300)])
                     for n in range(80)]
        digest = service.fit_digest(service.run_digest(dict(agent_trace_json=json.dumps(dict(steps=delivered), ensure_ascii=False), trace_json=None)))
        self.assertLessEqual(len(json.dumps(digest, ensure_ascii=False)), service.DIGEST_LIMIT)
        self.assertEqual(len(digest['delivered']) + digest['delivered_omitted'], 80)
        self.assertIn('文书0', digest['delivered'][0])

    def test_only_the_runner_s_trials_of_this_draft_with_a_known_feedback_kind(self):
        for row, user, kind, code in ((RUN, 'someone-else', 'not_a_problem', 'trial_run_not_found'),
                                      (dict(RUN, run_purpose='production_review'), 'u', 'not_a_problem', 'trial_run_not_found'),
                                      (dict(RUN, skill_version_id='v9'), 'u', 'not_a_problem', 'trial_run_not_from_draft'),
                                      (RUN, 'u', 'whatever', 'trial_feedback_invalid')):
            with self.subTest(code=code, user=user), self.assertRaises(forms.AuthoringFormError) as caught:
                self.run_with(dict(cause='偶发', evidence='e'), row=row, kind=kind, user=user)
            self.assertEqual(caught.exception.code, code)



class ExactRouteTests(unittest.TestCase):
    @patch('app.llm.client.load_prompt', return_value='prompt')
    def test_the_authoring_route_takes_a_diagnosis_under_its_own_tool(self, load_prompt):
        # The real call path, not a fake client: an output model the route does not know is refused there.
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from app.llm.client import LLMClient
        from app.schemas.authoring_assist import TrialDiagnosisOutput
        client = LLMClient.__new__(LLMClient)
        client.settings = SimpleNamespace(llm_max_tokens=2000, llm_deterministic_temperature=0.0, llm_deterministic_top_p=1.0, llm_deterministic_seed=1)
        client._remote_response = MagicMock(return_value=({'cause': '规则没写清', 'evidence': '描述没写疗程'}, [], []))
        resolved = SimpleNamespace(task_name='general_capability_authoring_v1', model_name='m', model_id='model-1',
                                   model_alias='m', provider_id='provider-1', config_version=3)
        out, _ = client.call_structured_exact(task_name='general_capability_authoring_v1', context={'instruction': 'x'},
                                              output_model=TrialDiagnosisOutput, resolved=resolved, deterministic=True)
        self.assertEqual(out['cause'], '规则没写清')
        self.assertEqual(client._remote_response.call_args.kwargs['structured_tool_name_override'], 'submit_trial_diagnosis_v1')
        self.assertIn(('tasks', 'authoring_trial_diagnosis_v1'), [c.args for c in load_prompt.call_args_list])

if __name__ == '__main__':
    unittest.main()
