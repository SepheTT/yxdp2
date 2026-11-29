from copy import deepcopy
import unittest
from unittest.mock import patch

from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import authoring_light as light, authoring_workspace_checking as checking
from app.services import authoring_workspace_actions as actions, authoring_workspace_service as workspace
from app.services.authoring_form_describe_service import draft_form_from_text
from app.services.authoring_form_service import AuthoringFormError
from app.services.skill_result_view_service import workspace_packet_view
from backend.tests.unit.test_authoring_runtime_bridge import FIX, confirmation


class CheckingWorkspaceTests(unittest.TestCase):
    def test_reference_only_daily_rows_do_not_require_preparation(self):
        quote = '每天展开的记录只作参考，不单独作答，也不能据此认定已给药。'
        original = '每条原始记录独立出结果。' + quote
        guessed = dict(kind='daily_timeline', quote=quote)
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=original))
        output = dict(processing='encounter', multi_step=False, name='逐项检查',
                      sections={}, check_suggestions=[], preparations=[guessed],
                      task_intent=dict(kind='checking', source_quotes=['每条原始记录独立出结果。']))
        with patch('app.services.general_authoring_session_service._assert_route_stable'), \
                patch('app.services.authoring_form_describe_service.LLMClient') as client:
            client.return_value.call_structured_exact.return_value = (output, {})
            suggestion = draft_form_from_text(object(), text=original, user_id='author', workspace=True)
        self.assertEqual(suggestion['preparations'], [])
        saved, state = checking.identify(form, suggestion)
        state['adapter_draft']['preparations'] = [guessed]  # Draft saved by the previous implementation.
        view = checking.project_workspace(object(), {'form_json': saved.model_dump()},
                                          state, user_id='author', is_admin=False)
        self.assertIsNone(view['unsupported'])
        self.assertEqual(len(view['groups']), 4)

    def test_calculation_and_grouping_are_saved_without_invoking_the_model(self):
        original = '  先算出逐日时间线。\r\n对每条用药（按品种×剂型×暴露时段聚合）给出判定。  '
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=original))
        with patch('app.services.general_authoring_session_service._assert_route_stable',
                   side_effect=AssertionError('no model route')):
            suggestion = draft_form_from_text(object(), text=original, user_id='author', workspace=True)
        saved, state = checking.identify(form, suggestion)
        self.assertEqual(saved.authoring_entry.original_text, original)
        self.assertEqual(checking.preparation_notice(state['adapter_draft']['preparations']), checking.PREPARATION_MESSAGE)
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_preparation_unsupported'):
            checking.prepare_initial(object(), state, saved, None, user_id='author', is_admin=False)

    def test_confirmation_does_not_fill_unanswered_modes_or_result_terms(self):
        original = '逐条核对合成记录。'
        form = AuthoringFormInput(authoring_entry=AuthoringEntry(original_text=original))
        draft = {}
        answers = deepcopy(light.DEFAULTS)
        answers['C1']['aspects'] = [dict(id='aspect', label='合成记录')]
        answers['C2'].update(range='合成记录', unit='逐条')
        answers['C3']['standards'] = [dict(aspect_id='aspect', mode='own', method='核对原始记录')]
        payload = dict(answers=list(answers.values()), confirmed=['C1', 'C2', 'C3'], independent=True,
                       display_accepted=True)
        checking._save_requirements(object(), dict(form_json=form.model_dump()), draft, payload,
                                    user_id='author', is_admin=False)
        self.assertNotIn('checkpoint', draft)
        self.assertTrue(all(draft['errors'][key] for key in ('C4', 'C5', 'C6', 'C7', 'C8', 'C9', 'C10')))
        self.assertEqual([answer['mode'] for answer in draft['answers'] if answer['key'] in ('C5', 'C6', 'C7', 'C8')],
                         ['', '', '', ''])

    def test_confirmed_requirements_compile_including_previously_saved_checkpoint(self):
        for domain in ('medication', 'laboratory', 'billing'):
            with self.subTest(domain=domain):
                form = AuthoringFormInput(name=domain, processing='encounter',
                    authoring_entry=AuthoringEntry(original_text='逐条核对合成记录。', route='encounter'))
                draft = {}
                payload = dict(answers=list(FIX['answers'](domain).values()), confirmed=list(light.ORDER),
                               independent=True, display_accepted=True)
                checking._save_requirements(object(), dict(form_json=form.model_dump()), draft, payload,
                                            user_id='author', is_admin=False)
                checkpoint = draft['checkpoint']
                caps = FIX['capabilities']()
                choice = confirmation(checkpoint, domain)
                compiled = checking.bridge.compile_bridge(checkpoint, choice, caps, name=domain)
                checks = compiled['candidate']['skill_spec']['judgement_policy']['checks']
                self.assertTrue(checks)
                for policy in checks.values():
                    self.assertEqual(policy['general_policy_topic_refs'], [*light.TOPICS, 'remaining_details'])

                saved = deepcopy(draft)
                partial = dict(version=light.GENERAL_VERSION, notice=light.GENERAL_NOTICE)
                saved['checkpoint']['general_policy_binding'] = partial
                with patch.object(checking.bridge, 'load_capabilities', return_value=caps):
                    old_view = checking.BridgeDraft(object(), {}, saved, user_id='author', is_admin=False)
                    new_view = checking.BridgeDraft(object(), {}, draft, user_id='author', is_admin=False)
                self.assertEqual(old_view.checkpoint, checkpoint)
                self.assertEqual(saved['checkpoint']['general_policy_binding'], partial)
                self.assertIs(new_view.checkpoint, checkpoint)

    def test_adapters_compare_stable_keys_without_reading_rejected_answer(self):
        items = [
            dict(object_id='one', object_name='记录甲', check_id='aspect', check_label='方面甲', conclusion='需核对',
                 conclusion_code='manual_required', adoption_status='rejected',
                 reason='UNSENT', raw_answer=dict(reason='UNSENT'), rejected_citations=[dict(code='citation_not_sent')],
                 basis=[]),
            dict(object_id='two', object_name='记录乙', check_id='aspect', check_label='方面甲', conclusion='已核对',
                 conclusion_code='no_concern', reason='只计数', basis=[dict(quote='核准原句')]),
        ]
        report = dict(schema_version='check_items/v1', items=items, completion=dict(expected_pairs=2))
        preview = dict(workspace_result=workspace_packet_view(dict(output_object=report)))
        units = checking.project_preview('one', preview)
        self.assertEqual(len(units), 2)
        self.assertNotIn('UNSENT', str(units))
        self.assertNotIn('只计数', str(units))
        self.assertEqual(len(units[1]['source_ids']), 1)
        self.assertEqual(checking.compare_results(units, checking.project_preview('two', preview)),
                         [dict(key='items', rows=[])])

    def test_unbound_and_write_switch_fail_closed_before_processing_actions(self):
        self.assertTrue(actions._action_available({'adapter_key': None}, None, 'identify'))
        self.assertFalse(actions._action_available({'adapter_key': None}, None, 'save_requirements'))
        self.assertFalse(actions._action_available({'adapter_key': 'unknown'}, None, 'identify'))
        with patch.object(workspace, 'get_settings') as settings, patch.object(workspace, '_owned') as owned:
            settings.return_value.feature_authoring_workspace_writes = False
            with self.assertRaisesRegex(AuthoringFormError, 'workspace_writes_disabled'):
                actions.execute_action(object(), root_id='root', action='identify', request_id='request',
                    expected_workspace_revision=0, base=None, payload={}, user_id='author', is_admin=False)
            owned.assert_not_called()
