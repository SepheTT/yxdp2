"""Replay the workflow walk-through through HTTP and PostgreSQL."""
from tests.support import test_env  # noqa: F401

import json
import unittest
from unittest.mock import patch
from uuid import uuid4
from psycopg.types.json import Jsonb

from app.api.v1 import skills
from app.services import general_task_service as tasks
from app.services import general_authoring_session_service as sessions
from app.services import authoring_workspace_service as workspace
from app.services import skill_run_service as streaming
from app.services.skill_reference_scope_service import digest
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
REAL_ROUTE_CHECK = sessions._assert_route_stable
REAL_ROUTE_RESOLUTION = sessions._resolve_route


class ChainFollowupHTTP(FrozenWorkspacePG, unittest.TestCase):
    def create(self, text=ORIGINAL):
        self.http = self.client()
        response = self.http.post('/api/v1/general-authoring/forms/workspaces', json=dict(
            create_request_id=str(uuid4()), form=dict(name='三步串联', authoring_entry=dict(original_text=text))))
        self.assertEqual(response.status_code, 200, response.text)
        self.draft = response.json()['data']
        self.path = '/api/v1/general-authoring/forms/' + self.draft['form_draft_id']

    def action(self, name, payload=None, base=None, *, result=False):
        response = self.post_action(name, payload, base)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()['data']
        self.draft = data['draft']
        return data['result'] if result else self.draft['workspace']

    def post_action(self, name, payload=None, base=None):
        return self.http.post(self.path + '/workspace/actions', json=dict(
            action=name, request_id=str(uuid4()), expected_workspace_revision=self.draft['workspace']['workspace_revision'],
            payload=payload or {}, base=base))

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
        if kwargs['purpose'] == 'repeat':
            attempt = next(item for item in state['attempts'] if item['run_id'] == run_id)
            self.assertEqual(attempt['status'], 'success', response.text[:1000])
            self.assertEqual(attempt['version_id'], kwargs['base_version_id'])
        else:
            self.assertEqual((state['current'] or {}).get('run_id'), run_id, response.text[:1000])
        return state

    def test_model_failure_keeps_the_structured_answer_when_retrying_without_more_input(self):
        calls = self.stub_model(dict(clarification_question=QUESTION), RuntimeError('synthetic failure'),
                                RuntimeError('synthetic failure'), dict(steps=chain_steps(STEPS)))
        self.create()
        self.assertTrue(self.action('identify')['identification']['answer_separately'])
        failed = self.action('identify', {'answer': '取第二步写的摘要。'})
        self.assertEqual(failed['identification']['key'], 'model-failed')
        self.assertEqual(self.read()['identification'], failed['identification'])
        result = self.action('identify')
        self.assertEqual(result['adapter_key'], 'fixed-workflow')
        context = calls.call_args.kwargs['context']
        self.assertEqual(context['user_text'], ORIGINAL)
        expected = [dict(question=QUESTION, answer='取第二步写的摘要。')]
        self.assertEqual(context['clarification_answers'], expected)
        self.assertEqual(self.draft['form']['authoring_entry']['original_text'], ORIGINAL)
        with self.connection() as conn:
            stored = conn.execute("""SELECT assist_json #> '{workspace,chain_answers}' AS answers
                FROM authoring_form_drafts WHERE form_draft_id=%s""", (self.draft['form_draft_id'],)).fetchone()
        self.assertEqual(stored['answers'], expected)

    def test_saved_answers_keep_separate_reply_mode_without_the_old_question_flag(self):
        calls = self.stub_model(dict(clarification_question=QUESTION), RuntimeError('synthetic failure'),
                                RuntimeError('synthetic failure'), dict(steps=chain_steps(STEPS)))
        self.create()
        self.action('identify')
        self.action('identify', {'answer': ANSWER})
        with self.connection() as conn:
            conn.execute("""UPDATE authoring_form_drafts
                SET assist_json=assist_json #- '{workspace,identification,answer_separately}'
                WHERE form_draft_id=%s""", (self.draft['form_draft_id'],))
        self.assertTrue(self.read()['identification']['answer_separately'])
        self.update(form=dict(self.draft['form'], name='改个草稿名'))
        self.assertTrue(self.read()['identification']['answer_separately'])
        self.action('identify', {'answer': '保留摘要原句。'})
        self.assertEqual(calls.call_args.kwargs['context']['user_text'], ORIGINAL)
        self.assertEqual([item['answer'] for item in calls.call_args.kwargs['context']['clarification_answers']],
                         [ANSWER, '保留摘要原句。'])

    def test_editing_the_work_description_starts_a_new_identification(self):
        calls = self.stub_model(dict(clarification_question=QUESTION), RuntimeError('synthetic failure'),
                                RuntimeError('synthetic failure'), dict(steps=chain_steps(STEPS)))
        self.create()
        self.action('identify')
        self.action('identify', {'answer': ANSWER})
        text = '重新说明要执行的工作。'
        self.update(form=dict(self.draft['form'], authoring_entry=dict(original_text=text)))
        self.assertIsNone(self.read().get('identification'))
        self.action('identify')
        self.assertEqual(calls.call_args.kwargs['context']['user_text'], text)
        self.assertNotIn('clarification_answers', calls.call_args.kwargs['context'])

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

    def test_first_proposal_omission_survives_clarification(self):
        quote = '另外附一份清单。'
        self.stub_model(dict(steps=chain_steps(STEPS[:1]), clarification_question=QUESTION,
                             unassigned_quotes=[quote, '没有出处的原句。']),
                        dict(steps=chain_steps(STEPS)))
        self.create(ORIGINAL + quote)
        self.assertTrue(self.action('identify')['identification']['answer_separately'])
        self.action('identify', {'answer': ANSWER})
        self.assertEqual(self.read()['adapter_view'].get('unassigned_quotes'), [quote])
        self.assertEqual(self.confirm()['adapter_view']['requirements']['version'], 2)

    def test_route_unavailable_keeps_the_submitted_answer(self):
        calls = self.stub_model(dict(clarification_question=QUESTION), dict(steps=chain_steps(STEPS)))
        self.create()
        self.action('identify')
        with (patch.object(sessions, '_assert_route_stable', REAL_ROUTE_CHECK),
              patch.object(sessions, '_resolve_route', REAL_ROUTE_RESOLUTION)):
            response = self.post_action('identify', {'answer': ANSWER})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()['detail'], 'route_unavailable')
        self.assertEqual(calls.call_count, 1)
        self.read()
        self.assertEqual(self.action('identify')['adapter_key'], 'fixed-workflow')
        self.assertEqual(calls.call_args.kwargs['context'].get('clarification_answers'),
                         [dict(question=QUESTION, answer=ANSWER)])

    def test_reserved_trial_cannot_launch_with_a_different_confirmation(self):
        self.stub_model(dict(steps=chain_steps(STEPS)))
        self.create()
        self.action('identify')
        self.confirm()
        self.attach()
        root = self.draft['form_draft_id']
        request = dict(request_key=str(uuid4()), expected_workspace_revision=self.draft['workspace']['workspace_revision'],
                       purpose='initial')
        with self.connection() as conn:
            attempt = workspace.reserve_attempt(conn, root_id=root, user_id=self.user, is_admin=False, **request)
            _, ws, _ = workspace._owned(conn, root, self.user)
            changed = ws['adapter_draft']['requirements']
            changed['steps'][1]['text'] = ANSWER
            # Keep the reservation selected to exercise the confirmation check
            # independently of the existing workspace revision/selection checks.
            conn.execute("""UPDATE authoring_form_drafts SET assist_json=jsonb_set(
                assist_json, '{workspace,adapter_draft,requirements}', %s) WHERE form_draft_id=%s""",
                (Jsonb(changed), root))
        with patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('stale trial reached model')) as model:
            response = self.http.post(self.path + '/workspace/runs', json=request)
        self.assertEqual(response.status_code, 409, response.text[:400])
        self.assertIn('workspace_chain_confirmation_changed', response.text)
        model.assert_not_called()
        with self.connection() as conn:
            self.assertIsNone(conn.execute('SELECT run_id FROM general_runs WHERE run_id=%s',
                                          (attempt['run_id'],)).fetchone())

    def test_confirming_a_step_that_quotes_notification_text(self):
        steps = (STEPS[0], '摘录原文中含有“发送通知”的句子。')
        self.stub_model(dict(steps=chain_steps(steps)))
        self.create()
        proposal = self.action('identify')
        self.assertEqual(proposal['adapter_key'], 'fixed-workflow')
        self.assertEqual(self.confirm(steps)['adapter_view']['requirements']['steps'][1]['text'], steps[1])

    def test_model_reports_nested_workflow_as_a_nonblocking_confirmation_notice(self):
        reason = '目前不能嵌套调用别的流程。'
        steps = (STEPS[0], '嵌套调用别的流程。')
        self.stub_model(dict(steps=chain_steps(steps), unsupported_reason=reason))
        self.create()
        state = self.action('identify')
        self.assertEqual(state['adapter_key'], 'fixed-workflow')
        self.assertEqual(self.read()['adapter_view'].get('unsupported_reason'), reason)
        self.assertEqual(self.confirm(steps)['adapter_view']['requirements']['version'], 2)

    def test_repeat_uses_the_current_confirmed_version(self):
        self.stub_model(dict(steps=chain_steps(STEPS)))
        self.create()
        self.action('identify')
        self.confirm()
        self.attach()
        state = self.trial([], purpose='initial')
        base = state['current']
        response = self.http.post('/api/v1/general-authoring/forms/reopen', json=dict(
            skill_id=state['attempts'][0]['skill_id'], version_id=base['version_id'], create_request_id=str(uuid4())))
        self.assertEqual(response.status_code, 200, response.text[:400])
        self.assertEqual(response.json()['data']['form_draft_id'], self.draft['form_draft_id'])
        prompts = []
        self.trial(prompts, purpose='repeat', base_version_id=base['version_id'], base_run_id=base['run_id'])
        self.assertTrue(any(STEPS[1] in prompt for prompt in prompts))

    def test_legacy_v2_saved_trial_opens_and_reopens_read_only(self):
        self.stub_model(dict(steps=chain_steps(STEPS)))
        self.create()
        self.action('identify')
        self.confirm()
        self.attach()
        base = self.trial([], purpose='initial')['current']
        with self.connection() as conn:
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                   (base['version_id'],)).fetchone()
            meta = json.loads(version['authoring_meta_json'])
            source = meta['form_source']
            declared = source['workspace_material']
            declared['author_hash'] = digest(ORIGINAL)
            conn.execute("""UPDATE authoring_form_drafts SET generation_json=jsonb_set(
                generation_json, '{workspace_material}', %s) WHERE form_draft_id=%s""",
                (Jsonb(declared), source['form_draft_id']))
            conn.execute('UPDATE skill_versions SET logic_notes=%s, authoring_meta_json=%s WHERE skill_version_id=%s',
                         (ORIGINAL, json.dumps(meta), base['version_id']))
            run = conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',
                               (base['run_id'],)).fetchone()
            snapshot = json.loads(run['skill_version_snapshot_json'])
            snapshot[bindings.KEY] = declared
            conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
                         (json.dumps(snapshot), base['run_id']))
            conn.execute("""UPDATE authoring_form_drafts SET assist_json=jsonb_set(
                assist_json, '{workspace,review_target}', %s) WHERE form_draft_id=%s""",
                (Jsonb(dict(version_id=base['version_id'], run_id=base['run_id'], manual_items=[])),
                 self.draft['form_draft_id']))
        preview_path = '/api/v1/skill-editor/previews/' + base['run_id']
        response = self.http.get(preview_path)
        self.assertEqual(response.status_code, 200, response.text[:400])
        preview = response.json()
        self.assertTrue(preview['workspace_attempt']['legacy_source'])
        self.assertTrue(preview['workspace_result'])
        reopen_path = '/api/v1/general-authoring/forms/reopen'
        reopen = dict(skill_id=preview['skill_id'], version_id=base['version_id'], create_request_id=str(uuid4()))
        response = self.http.post(reopen_path, json=reopen)
        self.assertEqual(response.status_code, 200, response.text[:400])
        self.assertEqual(response.json()['data']['form_draft_id'], self.draft['form_draft_id'])
        reopened = response.json()['data']['workspace']
        self.assertEqual(reopened['attempts'][0]['status'], 'success')
        self.assertEqual(reopened['review_target']['status'], 'needs_update')
        other = self.client(user_id=self.other)
        self.assertEqual(other.get(preview_path).status_code, 404)
        self.assertEqual(other.post(reopen_path, json=reopen).status_code, 404)
        response = self.http.post(self.path + '/workspace/runs', json=dict(
            request_key=str(uuid4()), expected_workspace_revision=self.draft['workspace']['workspace_revision'],
            purpose='repeat', base_version_id=base['version_id'], base_run_id=base['run_id']))
        self.assertEqual(response.status_code, 409, response.text[:400])
        self.assertIn('workspace_source_changed', response.text)

        from app.services.authoring_review_loop import LEGACY_RECEIPT
        from app.services.authoring_workspace_identity import allowed_review

        admin = self.client(user_id=self.admin, role='admin')
        admin.app.include_router(skills.router, prefix='/api/v1')
        readiness = f"/api/v1/skills/{preview['skill_id']}/versions/{base['version_id']}/workspace-review-readiness"
        response = admin.get(readiness)
        self.assertEqual(response.status_code, 200, response.text[:400])
        target = response.json()['data']
        self.assertFalse(target['ready'])
        self.assertEqual(target['run_id'], base['run_id'])
        self.assertEqual(target['review_items'], [])
        self.assertEqual(target['message'], LEGACY_RECEIPT)
        self.assertEqual(target['legacy_notice'], LEGACY_RECEIPT)
        with self.connection() as conn:
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                   (base['version_id'],)).fetchone()
            self.assertEqual(allowed_review(conn, version, base['run_id']), (False, base['run_id']))
            source['workspace_material']['author_hash'] = digest('未核验的来源')
            conn.execute('UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s',
                         (json.dumps(meta), base['version_id']))
        self.assertEqual(admin.get(readiness).status_code, 404)

    def test_revision_impact_without_feedback_reports_no_change(self):
        self.stub_model(dict(steps=chain_steps(STEPS)))
        self.create()
        self.action('identify')
        self.confirm()
        self.attach()
        base = self.trial([], purpose='initial')['current']
        impact = self.action('revision_impact', base=base, result=True)
        self.assertEqual(impact['plan'], dict(message='要求没有变化，这次无需重跑。'))

    def test_clarified_handoff_is_frozen_and_reaches_the_real_execution_prompt(self):
        revised = (*STEPS[:2], STEPS[2] + ANSWER)
        quote = '另外附一份清单。'
        self.stub_model(dict(clarification_question=QUESTION),
                        dict(steps=chain_steps(revised), unassigned_quotes=[quote]))
        self.create(ORIGINAL + quote)
        self.action('identify')
        self.action('identify', {'answer': ANSWER})
        self.assertEqual(self.read()['adapter_view']['unassigned_quotes'], [quote])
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
        declared = bindings.declaration(version)
        self.assertEqual(declared['requirements'], state['shape'])
        self.assertEqual(set(declared), {'adapter', 'kind', 'requirements', 'author_hash'})
        self.assertNotIn(quote, json.dumps(declared, ensure_ascii=False))
        self.assertNotIn(QUESTION, json.dumps(declared, ensure_ascii=False))
        self.assertNotIn(ORIGINAL, json.dumps(declared, ensure_ascii=False))
        self.assertEqual(declared['author_hash'], digest(declared['requirements']))
        for step in revised:
            self.assertIn(step, version['logic_notes'])
        self.assertNotIn(ORIGINAL, version['logic_notes'])
        self.assertEqual(self.draft['form']['authoring_entry']['original_text'], ORIGINAL + quote)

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

        self.update(choices=[dict(mark_id=mark_id, choice='self', step=1,
                                  before=authored[0], self_text=replacement)], feedback_run_id=base['run_id'])
        impact = self.action('revision_impact', base=base, result=True)
        state = self.trial([], purpose='revision', base_version_id=base['version_id'], base_run_id=base['run_id'],
                           expected_impact_digest=impact['impact_digest'])
        self.assertEqual([step['text'] for step in state['shape']['steps']], [replacement, *authored[1:]])
        self.assertEqual(self.draft['form']['authoring_entry']['original_text'], ORIGINAL)
        with self.connection() as conn:
            before, after = [conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                            (item['version_id'],)).fetchone() for item in (base, state['current'])]
        self.assertNotEqual(bindings.declaration(before)['author_hash'], bindings.declaration(after)['author_hash'])
        self.assertIn(replacement, after['logic_notes'])

    def test_repeat_rejects_version_notes_reset_to_the_original_description(self):
        self.stub_model(dict(steps=chain_steps(STEPS)))
        self.create()
        self.action('identify')
        self.confirm()
        self.attach()
        base = self.trial([], purpose='initial')['current']
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET logic_notes=%s WHERE skill_version_id=%s',
                         (ORIGINAL, base['version_id']))
        with patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('source must be checked before execution')):
            response = self.http.post(self.path + '/workspace/runs', json=dict(
                request_key=str(uuid4()), expected_workspace_revision=self.draft['workspace']['workspace_revision'],
                purpose='repeat', base_version_id=base['version_id'], base_run_id=base['run_id']))
        self.assertEqual(response.status_code, 409, response.text[:400])
        self.assertIn('workspace_source_changed', response.text)

    def test_revision_can_address_the_same_sentence_in_different_steps(self):
        repeated = '用短句交付。'
        authored = (STEPS[0], repeated, repeated)
        self.stub_model(dict(steps=chain_steps(STEPS)))
        self.create()
        self.action('identify')
        self.confirm(authored)
        self.attach()
        state = self.trial([], purpose='initial')
        base = state['current']
        mark_ids = [str(uuid4()), str(uuid4())]
        self.update(feedback_run_id=base['run_id'], marks=[
            dict(mark_id=mark_id, run_id=base['run_id'], unit_id=None,
                 unit_digest=state['views'][base['run_id']]['result_digest'], text=note)
            for mark_id, note in zip(mark_ids, ('第三步用两句。', '第二步改成交付三句。'))])

        self.update(choices=[dict(mark_id=mark_ids[0], choice='self', step=3, before=repeated,
                                  self_text='用两句话交付。'),
                             dict(mark_id=mark_ids[1], choice='self', step=2, before=repeated,
                                  self_text='用三句话交付。')], feedback_run_id=base['run_id'])
        impact = self.action('revision_impact', base=base, result=True)
        prompts = []
        state = self.trial(prompts, purpose='revision', base_version_id=base['version_id'], base_run_id=base['run_id'],
                           expected_impact_digest=impact['impact_digest'])
        self.assertEqual([step['text'] for step in state['shape']['steps']],
                         [authored[0], '用三句话交付。', '用两句话交付。'])
        self.assertEqual(len(prompts), 2)
        self.assertIn('作者对第二步的要求：用三句话交付。', prompts[0])
        self.assertIn('作者对第三步的要求：用两句话交付。', prompts[1])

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

    def test_excess_step_text_is_visible_even_when_its_input_label_is_wrong(self):
        fifth = '末尾另附一份清单。'
        steps = chain_steps((*STEPS, '第四步写摘要。', fifth))
        steps[-1]['input'] = 'main_file'
        self.stub_model(dict(steps=steps))
        self.create()
        state = self.action('identify')
        self.assertIsNone(state.get('identification'))
        self.assertEqual(state['adapter_view']['unplaced_steps'], [fifth])

    def test_long_proposal_displays_all_excess_texts_for_merging(self):
        extra = [f'补上一项结果 {index}。' for index in range(6)]
        self.stub_model(dict(steps=chain_steps((*STEPS, '第四步写摘要。', *extra))))
        self.create()
        state = self.action('identify')
        self.assertIsNone(state.get('identification'))
        self.assertEqual(state['adapter_view']['unplaced_steps'], extra)

    def test_confirmation_checks_every_step_and_keeps_original_description_out_of_the_gate(self):
        self.stub_model(dict(steps=chain_steps(STEPS)))
        self.create(ORIGINAL + '。请调用已发布技能。')
        self.action('identify')
        permitted = (*STEPS[:2], '不要发送消息给负责人。写一条用于发送消息的文案。'
                                '如果没有出处，就在同一份结果中标明。')
        for index in range(len(permitted)):
            for invalid in ('  ', '甲' * 16001, '取\x00摘要'):
                with self.subTest(index=index, length=len(invalid)):
                    steps = confirmed_chain_steps(permitted, COLUMNS)
                    steps[index]['text'] = invalid
                    response = self.post_action('confirm_workflow_requirements', dict(steps=steps))
                    self.assertEqual(response.status_code, 422, response.text[:400])
        self.assertEqual(self.confirm(permitted)['adapter_view']['requirements']['version'], 2)
