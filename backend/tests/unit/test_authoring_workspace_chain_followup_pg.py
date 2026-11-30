"""Replay the workflow walk-through through HTTP and PostgreSQL."""
from tests.support import test_env  # noqa: F401

import unittest
from unittest.mock import patch
from uuid import uuid4

from tests.unit.authoring_workspace_contract_pg import FrozenWorkspacePG


ORIGINAL = '先从一份说明书 PDF 里整理出用法用量和禁忌，再据此写一段给患者的用药提醒，最后把提醒改写成三条要点'
QUOTES = ['先从一份说明书 PDF 里整理出用法用量和禁忌，', '再据此写一段给患者的用药提醒，', '最后把提醒改写成三条要点']
ANSWER = '第三步拿第二步写好的那一整段用药提醒，改写成三条要点。'


class ChainFollowupHTTP(FrozenWorkspacePG, unittest.TestCase):
    def create(self, text=ORIGINAL):
        self.http = self.client()
        response = self.http.post('/api/v1/general-authoring/forms/workspaces', json=dict(
            create_request_id=str(uuid4()), form=dict(name='三步串联', authoring_entry=dict(original_text=text))))
        self.assertEqual(response.status_code, 200, response.text)
        self.draft = response.json()['data']
        self.path = '/api/v1/general-authoring/forms/' + self.draft['form_draft_id']

    def action(self, name, payload=None):
        response = self.http.post(self.path + '/workspace/actions', json=dict(
            action=name, request_id=str(uuid4()), expected_workspace_revision=self.draft['workspace']['workspace_revision'],
            payload=payload or {}))
        self.assertEqual(response.status_code, 200, response.text)
        self.draft = response.json()['data']['draft']
        return self.draft['workspace']

    def stub_model(self, *chains):
        def respond(**kwargs):
            chain = next(outcomes)
            return kwargs['output_model'].model_validate(dict(
                name='三步串联', processing='material', multi_step=True,
                task_intent=dict(kind='writing', source_quotes=[QUOTES[-1]]),
                step_chain=chain)).model_dump(), {}

        outcomes = iter(chains)
        model = self.enterContext(patch('app.services.authoring_form_describe_service.LLMClient')).return_value
        model.call_structured_exact.side_effect = respond
        return model.call_structured_exact

    def test_walkthrough_answer_identifies_three_steps_without_changing_the_description(self):
        steps = [dict(quote=q) for q in QUOTES]
        calls = self.stub_model(dict(steps=steps), dict(steps=[*steps[:2], {**steps[2],
            'handoff_answer': {'answer_index': 0, 'quote': '第二步写好的那一整段用药提醒'}}]))
        self.create()
        asked = self.action('identify')['identification']
        self.assertIn('第三步要拿第二步', asked['question'])
        result = self.action('identify', {'answer': ANSWER})
        self.assertEqual(result['adapter_key'], 'fixed-workflow', result.get('identification'))
        self.assertEqual([step['text'] for step in result['adapter_view']['steps']], QUOTES)
        self.assertEqual(self.draft['form']['authoring_entry']['original_text'], ORIGINAL)
        context = calls.call_args.kwargs['context']
        self.assertEqual(context['user_text'], ORIGINAL)
        self.assertEqual(context['clarification_answers'], [{'question': asked['question'], 'answer': ANSWER}])
        reloaded = self.http.get(self.path).json()['data']
        self.assertEqual(reloaded['workspace']['adapter_view']['steps'], result['adapter_view']['steps'])
        with self.connection() as conn:
            answers = conn.execute("""SELECT assist_json #> '{workspace,chain_answers}' AS answers
                FROM authoring_form_drafts WHERE form_draft_id=%s""", (self.draft['form_draft_id'],)).fetchone()['answers']
            self.assertEqual([(entry['question'], entry['answer']) for entry in answers], [(asked['question'], ANSWER)])

    def test_two_repeated_questions_open_editable_step_confirmation(self):
        chain = dict(steps=[dict(quote=q) for q in QUOTES])
        self.stub_model(chain, chain, chain)
        self.create()
        asked = self.action('identify')['identification']
        self.assertEqual(self.action('identify', {'answer': ANSWER})['identification']['question'], asked['question'])
        view = self.action('identify', {'answer': ANSWER})['adapter_view']
        self.assertTrue(view['manual_steps'])
        self.assertIn('第三步要拿第二步', view['confirmation_note'])
        steps = [dict(source='private', text=q) for q in (*QUOTES[:2], ANSWER)]
        steps[0]['columns'] = ['用法用量', '禁忌']
        confirmed = self.action('confirm_workflow_requirements', {'steps': steps})
        self.assertEqual(confirmed['adapter_view']['requirements']['steps'][2]['text'], ANSWER)
        self.assertEqual(self.draft['form']['authoring_entry']['original_text'], ORIGINAL)

    def test_one_pass_can_recognize_a_named_output_without_rewriting_the_steps(self):
        steps = [dict(quote=q) for q in QUOTES]
        steps[2]['previous_result_quote'] = '提醒'
        self.stub_model(dict(steps=steps))
        self.create()
        result = self.action('identify')
        self.assertEqual([step['text'] for step in result['adapter_view']['steps']], QUOTES)

    def test_explicit_numbered_handoffs_need_no_clarification(self):
        quotes = ['第一步：从主资料整理两栏要点。', '第二步：拿第一步交出的两栏要点写一段提醒。',
                  '第三步：拿第二步写好的整段提醒，改写成三条要点。']
        self.stub_model(dict(steps=[dict(quote=quote) for quote in quotes]))
        self.create('\n'.join(quotes))
        result = self.action('identify')
        self.assertEqual(result['adapter_key'], 'fixed-workflow', result.get('identification'))
        self.assertEqual([step['text'] for step in result['adapter_view']['steps']], quotes)

    def test_answer_cannot_hide_an_uncovered_original_requirement(self):
        steps = [dict(quote=q) for q in QUOTES]
        self.stub_model(dict(steps=steps))
        self.create(ORIGINAL + '。另外生成一张清单。')
        result = self.action('identify')['identification']
        self.assertIn('另外生成一张清单', result['question'])

    def test_model_cannot_claim_a_handoff_quote_absent_from_the_answer(self):
        steps = [dict(quote=q) for q in QUOTES]
        bad_citation = {**steps[2], 'handoff_answer': dict(answer_index=0, quote='没有写过的结果')}
        self.stub_model(dict(steps=steps), dict(steps=[*steps[:2], bad_citation]))
        self.create()
        asked = self.action('identify')['identification']
        result = self.action('identify', {'answer': ANSWER})['identification']
        self.assertEqual(result['question'], asked['question'])

    def test_explicit_new_deliverable_is_assigned_or_called_out(self):
        quote = '另外附上一行核对清单。'
        steps = [dict(quote=q) for q in QUOTES]
        resolved = [*steps[:2], {**steps[2], 'previous_result_quote': '提醒'}]
        for target in (2, None):
            with self.subTest(step=target):
                self.stub_model(dict(steps=steps), dict(steps=resolved, additional_deliverables=[
                    dict(answer_index=0, quote=quote, step_index=target)]))
                self.create()
                self.action('identify')
                result = self.action('identify', {'answer': ANSWER + quote})
                if target is not None:
                    self.assertEqual(result['adapter_view']['steps'][2]['text'], QUOTES[2] + '\n' + quote)
                else:
                    self.assertIn(quote, result['identification']['question'])
