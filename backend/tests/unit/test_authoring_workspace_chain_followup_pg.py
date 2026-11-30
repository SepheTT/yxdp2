"""Replay the workflow walk-through through HTTP and PostgreSQL."""
from tests.support import test_env  # noqa: F401

import json
import unittest
from unittest.mock import patch
from uuid import uuid4
from psycopg.types.json import Jsonb

from app.services import general_task_service as tasks
from app.services import skill_run_service as streaming
from app.services import workspace_material_binding as bindings
from tests.unit.authoring_workspace_contract_pg import FrozenWorkspacePG, chain_steps, confirmed_chain_steps


ORIGINAL = '先从一份说明书 PDF 里整理出用法用量和禁忌，再据此写一段给患者的用药提醒，最后把提醒改写成三条要点'
STEPS = (
    '从主资料提取用法用量和禁忌，写成两栏。',
    '根据第一步整理的两栏内容写两段用药提醒。',
    '将第二步的用药提醒改写为三条要点。',
)
QUESTION = '第三步要拿第二步交出的哪段内容？'
ANSWER = '只取第二段摘要。'
SOURCE = '第一条可核对原文。'
FIRST_SUMMARY = '第一段提醒。'
SECOND_SUMMARY = '第二段摘要。'
FINAL = '第三步已整理为要点。'
COLUMNS = ['用法用量', '禁忌']


class ChainFollowupHTTP(FrozenWorkspacePG, unittest.TestCase):
    def create(self, text=ORIGINAL):
        self.http = self.client()
        response = self.http.post('/api/v1/general-authoring/forms/workspaces', json=dict(
            create_request_id=str(uuid4()), form=dict(name='三步串联', authoring_entry=dict(original_text=text))))
        self.assertEqual(response.status_code, 200, response.text)
        self.draft = response.json()['data']
        self.path = '/api/v1/general-authoring/forms/' + self.draft['form_draft_id']

    def action(self, name, payload=None, base=None, *, result=False):
        response = self.http.post(self.path + '/workspace/actions', json=dict(
            action=name, request_id=str(uuid4()), expected_workspace_revision=self.draft['workspace']['workspace_revision'],
            payload=payload or {}, base=base))
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()['data']
        self.draft = data['draft']
        return data['result'] if result else self.draft['workspace']

    def stub_model(self, *chains):
        def respond(**kwargs):
            chain = next(outcomes)
            if isinstance(chain, Exception):
                raise chain
            return kwargs['output_model'].model_validate(dict(
                name='三步串联', processing='material', multi_step=True,
                task_intent=dict(kind='writing', source_quotes=[]), step_chain=chain)).model_dump(), {}

        outcomes = iter(chains)
        model = self.enterContext(patch('app.services.authoring_form_describe_service.LLMClient')).return_value
        model.call_structured_exact.side_effect = respond
        return model.call_structured_exact

    def read(self):
        response = self.http.get(self.path)
        self.assertEqual(response.status_code, 200, response.text)
        self.draft = response.json()['data']
        return self.draft['workspace']

    def confirm(self, texts=STEPS):
        return self.action('confirm_workflow_requirements', dict(steps=confirmed_chain_steps(texts, COLUMNS)))

    def attach(self):
        material = dict(file_id=self.asset('chain-input.txt', SOURCE.encode()))
        found = self.action('inspect_workflow_material', material, result=True)
        self.action('confirm_workflow_material', dict(material, slot='primary', selection_digest=found['selection_digest']))

    def update(self, **payload):
        response = self.http.put(self.path + '/workspace', json=dict(
            expected_workspace_revision=self.draft['workspace']['workspace_revision'], **payload))
        self.assertEqual(response.status_code, 200, response.text)
        self.draft = response.json()['data']
        return self.draft['workspace']

    def trial(self, prompts, **kwargs):
        def model(messages, tools, **_):
            prompt = json.dumps(messages, ensure_ascii=False)
            prompts.append(prompt)
            if any(tool['function']['name'] == 'submit_file_result' for tool in tools):
                delivered = next(json.loads(message['content']) for message in messages if message['role'] == 'tool')
                window = next(item for item in delivered['windows'] if SOURCE in item['text'])
                rows = [dict(cells={f'field_{index}': SOURCE for index in (1, 2)}, citations=[
                    {key: window[key] for key in ('source_ref', 'start', 'end')} | dict(quote=window['text'])])]
                args = json.dumps(dict(rows=rows), ensure_ascii=False)
                return dict(content='', tool_calls=[dict(id='submit', type='function', function=dict(
                    name='submit_file_result', arguments=args))])
            if '作者对第四步的要求' in prompt:
                paragraphs = [dict(text='已追加清单。', basis=FINAL)]
            elif '作者对第三步的要求' in prompt:
                paragraphs = [dict(text=FINAL, basis=SECOND_SUMMARY)]
            else:
                paragraphs = [dict(text=text, basis=SOURCE) for text in (FIRST_SUMMARY, SECOND_SUMMARY)]
            return dict(content=json.dumps(dict(paragraphs=paragraphs), ensure_ascii=False), tool_calls=[])

        with (patch.object(tasks, '_call_llm_with_tools', side_effect=model),
              patch.object(streaming, 'get_conn', self.connection), patch.object(tasks, 'get_conn', self.connection),
              patch('app.services.general_workflow_v2_runtime._default_conn_factory', self.connection),
              patch('app.core.database.get_conn', self.connection)):
            response = self.http.post(self.path + '/workspace/runs', json=dict(
                request_key=str(uuid4()), expected_workspace_revision=self.draft['workspace']['workspace_revision'], **kwargs))
        self.assertEqual(response.status_code, 200, response.text)
        run_id = response.headers['x-run-id']
        state = self.read()
        self.assertEqual((state['current'] or {}).get('run_id'), run_id, response.text[:1000])
        return state

    def test_model_failure_keeps_the_question_and_every_structured_answer(self):
        calls = self.stub_model(dict(clarification_question=QUESTION), RuntimeError('synthetic failure'),
                                dict(steps=chain_steps(STEPS)))
        self.create()
        self.assertTrue(self.action('identify')['identification']['answer_separately'])
        failed = self.action('identify', {'answer': '取第二步写的摘要。'})
        self.assertEqual(failed['identification']['question'], QUESTION)
        self.assertTrue(self.read()['identification']['answer_separately'])
        result = self.action('identify', {'answer': ANSWER})
        self.assertEqual(result['adapter_key'], 'fixed-workflow')
        context = calls.call_args.kwargs['context']
        self.assertEqual(context['user_text'], ORIGINAL)
        expected = [dict(question=QUESTION, answer=answer) for answer in ('取第二步写的摘要。', ANSWER)]
        self.assertEqual(context['clarification_answers'], expected)
        self.assertEqual(self.draft['form']['authoring_entry']['original_text'], ORIGINAL)
        with self.connection() as conn:
            stored = conn.execute("""SELECT assist_json #> '{workspace,chain_answers}' AS answers
                FROM authoring_form_drafts WHERE form_draft_id=%s""", (self.draft['form_draft_id'],)).fetchone()
        self.assertEqual(stored['answers'], expected)

    def test_unassigned_original_quote_opens_confirmation_without_a_followup_loop(self):
        quote = '另外附一份清单。'
        calls = self.stub_model(dict(steps=chain_steps(STEPS), unassigned_quotes=[quote, '模型编造的原句。']))
        self.create(ORIGINAL + '。' + quote)
        state = self.action('identify')
        self.assertIsNone(state.get('identification'))
        self.assertEqual(self.read()['adapter_view']['unassigned_quotes'], [quote])
        confirmed = self.confirm()
        self.assertEqual(len(confirmed['adapter_view']['requirements']['steps']), 3)
        self.assertEqual(calls.call_count, 1)

    def test_clarified_handoff_is_frozen_and_reaches_the_real_execution_prompt(self):
        revised = (*STEPS[:2], STEPS[2] + ANSWER)
        self.stub_model(dict(clarification_question=QUESTION), dict(steps=chain_steps(revised)))
        self.create()
        self.action('identify')
        self.action('identify', {'answer': ANSWER})
        self.confirm(revised)
        self.attach()
        prompts = []
        state = self.trial(prompts, purpose='initial')
        self.assertEqual(len(prompts), 3)
        self.assertIn('作者对第三步的要求：' + revised[2], prompts[2])
        self.assertIn(SECOND_SUMMARY, prompts[2])
        self.assertEqual([step['text'] for step in state['shape']['steps']], list(revised))
        with self.connection() as conn:
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                   (state['current']['version_id'],)).fetchone()
            declared = bindings.declaration(version)['requirements']
        self.assertEqual(declared, state['shape'])

    def test_new_deliverable_is_visible_and_can_be_added_to_the_confirmed_step(self):
        quote = '另外附上一行核对清单。'
        self.stub_model(dict(clarification_question=QUESTION),
                        dict(steps=chain_steps(STEPS), unassigned_quotes=[quote]))
        self.create()
        self.action('identify')
        result = self.action('identify', {'answer': ANSWER + quote})
        self.assertIsNone(result.get('identification'))
        self.assertEqual(self.read()['adapter_view']['unassigned_quotes'], [quote])
        confirmed = self.confirm((*STEPS[:2], STEPS[2] + ANSWER + quote))
        self.assertIn(quote, confirmed['adapter_view']['requirements']['steps'][2]['text'])
        self.assertEqual(self.draft['form']['authoring_entry']['original_text'], ORIGINAL)

    def test_author_rewritten_and_appended_steps_remain_editable_in_revision(self):
        authored = ('从主资料提取用法用量和禁忌，列成二栏。', *STEPS[1:], '把第三步要点附到清单末尾。')
        self.stub_model(dict(steps=chain_steps(STEPS)))
        self.create()
        self.action('identify')
        self.confirm(authored)
        self.attach()
        prompts = []
        state = self.trial(prompts, purpose='initial')
        base = state['current']
        unit = state['views'][base['run_id']]['units'][0]
        mark_id = str(uuid4())
        self.update(feedback_run_id=base['run_id'],
                    marks=[dict(mark_id=mark_id, run_id=base['run_id'], unit_id=unit['unit_id'],
                                unit_digest=unit['unit_digest'], text='第一步写成三栏。')])
        replacement = authored[0].replace('二栏', '三栏')

        def diagnose(**kwargs):
            context = kwargs['context']
            anchor = next(item for item in context['author_sentences'] if '列成二栏' in item['text'])
            self.assertIn(authored[3], context['author_text'])
            return dict(suggestions=[dict(mark_id='M1', disposition='edit', sentence_id=anchor['sentence_id'],
                                         replacement=anchor['text'].replace('二栏', '三栏'), reason_source='author', evidence='作者要求')]), {}

        with patch('app.services.authoring_assist_service.LLMClient.call_structured_exact', side_effect=diagnose) as suggest:
            response = self.http.post(self.path + '/trial-diagnose', json=dict(
                expected_workspace_revision=self.draft['workspace']['workspace_revision'], run_id=base['run_id'],
                mark_ids=[mark_id]))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(suggest.call_count, 1)
        self.draft = response.json()['data']
        self.update(choices=[dict(mark_id=mark_id, choice='apply')], feedback_run_id=base['run_id'])
        impact = self.action('revision_impact', base=base, result=True)
        state = self.trial([], purpose='revision', base_version_id=base['version_id'], base_run_id=base['run_id'],
                           expected_impact_digest=impact['impact_digest'])
        self.assertEqual([step['text'] for step in state['shape']['steps']], [replacement, *authored[1:]])
        self.assertEqual(self.draft['form']['authoring_entry']['original_text'], ORIGINAL)

    def test_realrun_description_opens_confirmation_in_one_identification(self):
        calls = self.stub_model(dict(steps=chain_steps(STEPS)))
        self.create()
        proposal = self.action('identify')
        self.assertEqual([step['text'] for step in proposal['adapter_view']['steps']], list(STEPS))
        self.confirm()
        self.assertEqual(calls.call_args.kwargs['context']['user_text'], ORIGINAL)
        self.assertEqual(calls.call_count, 1)

    def test_old_description_with_an_appended_answer_opens_the_same_confirmation(self):
        text = ORIGINAL + '\n\n' + ANSWER
        steps = (*STEPS[:2], STEPS[2] + ANSWER)
        calls = self.stub_model(dict(steps=chain_steps(steps)))
        self.create(text)
        self.assertEqual(self.read()['adapter_key'], None)
        self.action('identify')
        with self.connection() as conn:
            conn.execute("""UPDATE authoring_form_drafts SET assist_json = jsonb_set(
                assist_json, '{workspace,adapter_draft}', %s)
                WHERE form_draft_id=%s""", (Jsonb(dict(kind='step_chain', manual_steps=True,
                    confirmation_note='此前留下的确认提示。', steps=[dict(text=item) for item in steps])),
                    self.draft['form_draft_id']))
        loaded = self.read()['adapter_view']
        self.assertEqual([step['text'] for step in loaded['steps']], list(steps))
        self.assertEqual(loaded['confirmation_note'], '此前留下的确认提示。')
        self.assertEqual(self.confirm(steps)['adapter_view']['requirements']['version'], 2)
        self.assertEqual(calls.call_args.kwargs['context']['user_text'], text)
        self.assertEqual(self.draft['form']['authoring_entry']['original_text'], text)

    def test_one_unsuccessful_clarification_opens_an_editable_two_step_form(self):
        self.stub_model(dict(clarification_question=QUESTION), dict(steps=chain_steps(STEPS[:1])))
        self.create()
        self.action('identify')
        state = self.action('identify', {'answer': ANSWER})
        self.assertIsNone(state.get('identification'))
        self.assertEqual(state['adapter_view']['steps'], [dict(text=STEPS[0]), dict(text='')])
        self.assertEqual(self.confirm(STEPS[:2])['adapter_view']['requirements']['version'], 2)

    def test_excess_proposed_steps_are_visible_for_merging(self):
        fourth, fifth = '第四步写摘要。', '第五步整理一份清单。'
        self.stub_model(dict(steps=chain_steps((*STEPS, fourth, fifth))))
        self.create()
        proposal = self.action('identify')['adapter_view']
        self.assertEqual([step['text'] for step in proposal['steps']], [*STEPS, fourth])
        self.assertEqual(proposal['unplaced_steps'], [fifth])
        confirmed = self.confirm((*STEPS, fourth + fifth))['adapter_view']
        self.assertNotIn('unplaced_steps', confirmed)
        self.assertIn(fifth, confirmed['requirements']['steps'][-1]['text'])

    def test_unsupported_proposal_cannot_be_answered_as_a_clarification(self):
        reason = '这里暂时不能写回外部系统。'
        self.stub_model(dict(clarification_question=QUESTION),
                        dict(steps=chain_steps(STEPS), unsupported_reason=reason))
        self.create()
        self.action('identify')
        state = self.action('identify', {'answer': ANSWER})
        self.assertFalse(state['identification'].get('answer_separately'))
        self.assertEqual(state['identification']['question'], reason)
        response = self.http.post(self.path + '/workspace/actions', json=dict(
            action='identify', request_id=str(uuid4()),
            expected_workspace_revision=self.draft['workspace']['workspace_revision'],
            payload={'answer': '请继续。'}))
        self.assertEqual(response.status_code, 409, response.text)
