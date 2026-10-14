"""Saved workflow analysis through real isolated PG/Redis and mocked exact calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from uuid import uuid4
from app.schemas.authoring_form import parse_form, BeginAuthoringFormAnalysisRequest, AnalyzeAuthoringFormTargetRequest
from app.services import authoring_form_service as forms
from tests.unit import test_authoring_form_analysis_pg as analysis_fixture
from tests.unit.test_workflow_cards import draft as cards_draft
from tests.unit.test_authoring_analysis import response
from tests.unit import test_workflow_cards_pg as children


class WorkflowFormAnalysisPGTests(unittest.TestCase):
    setUpClass = classmethod(analysis_fixture.FormAnalysisPGTests.setUpClass.__func__)
    tearDownClass = classmethod(analysis_fixture.FormAnalysisPGTests.tearDownClass.__func__)
    connection = analysis_fixture.FormAnalysisPGTests.connection
    setUp = analysis_fixture.FormAnalysisPGTests.setUp
    actor = analysis_fixture.FormAnalysisPGTests.actor
    path = analysis_fixture.FormAnalysisPGTests.path
    begin = analysis_fixture.FormAnalysisPGTests.begin
    run_target = analysis_fixture.FormAnalysisPGTests.run_target
    saved = analysis_fixture.FormAnalysisPGTests.saved
    prepare = analysis_fixture.FormAnalysisPGTests.prepare
    generate = analysis_fixture.FormAnalysisPGTests.generate

    def create(self, value=None, **text):
        form = parse_form(dict(mode='workflow', name='合成流程', purpose='整理材料并输出报告',
            input='提供材料', output='最终报告', cards=value or cards_draft(), **text))
        with self.connection() as conn:
            return forms.create_form(conn, create_request_id=str(uuid4()), form=form, user_id=self.user)

    def start(self, draft, **kw):
        return self.begin(draft, mode='workflow', **kw)

    def update(self, draft, form):
        with self.connection() as conn:
            return forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                form=parse_form(form), user_id=self.user)

    def note(self, step='a', field='description', quote='步骤原文', **kw):
        return dict(section='steps', step_id=step, field_key=field, quote=quote, kind='must_fix', category='other',
            problem='请核对步骤交接', advice='请说明这一步做什么', **kw)

    def test_saved_mode_scope_contract_and_no_business_writes(self):
        draft = self.create(); before = self.saved(draft)
        state = self.start(draft)
        self.assertEqual(state['mode'], 'workflow')
        self.assertEqual(state['scope'], ['purpose', 'input', 'checks', 'output', 'basis', 'notes', 'step:a', 'step:b'])
        self.assertEqual(before, self.saved(draft))
        self.provider.chat_tools_exact.assert_not_called()
        self.model.call_structured_exact.assert_not_called()
        dep = state['targets'][0]['envelope']['dependencies']
        self.assertEqual(dep['contract']['processing_kind'], 'workflow')
        self.assertEqual(dep['contract']['fields'][0], dict(key='question', label='材料', type='text', required=True))
        self.assertEqual(dep['sample']['status'], 'not_selected')
        self.assertIsNone(dep['mapping']); self.assertEqual(dep['values_status'], 'not_checked')
        self.assertEqual(self.client.get(self.path(draft, state)).json()['data'], state)
        self.assertEqual(self.start(draft), state)

    def test_request_mode_and_unknown_card_are_rejected(self):
        draft = self.create()
        wrong = self.client.post(self.path(draft), json=dict(expected_revision=0, request_id='wrong', mode='ability'))
        self.assertEqual((wrong.status_code, wrong.json()['detail']), (422, 'form_analysis_mode_mismatch'))
        state = self.start(draft)
        self.assertEqual(self.run_target(draft, state, 'step:absent').status_code, 409)
        self.assertEqual(self.run_target(draft, state, 'step:a:inputs').status_code, 422)
        self.provider.chat_tools_exact.assert_not_called()

    def test_max_twenty_cards_are_supported_and_card_fields_share_target(self):
        value = cards_draft(); value['steps'] = [dict(value['steps'][0], step_id='s'+str(i)) for i in range(20)]
        draft = self.create(value); state = self.start(draft)
        self.assertEqual(len(state['targets']), 26)
        BeginAuthoringFormAnalysisRequest(expected_revision=0, request_id='all', targets=state['scope'], mode='workflow')
        AnalyzeAuthoringFormTargetRequest(target_id='step:s19', attempt_id='x')
        saved = self.engine.store.get_analysis(user_id=self.user, form_id=draft['form_draft_id'], analysis_id=state['analysis_id'], now=self.engine.clock())
        target = saved['frozen_snapshot']['targets'][-1]
        self.assertEqual([f['field_key'] for f in target['fields']], ['description', 'handoff_text'])
        self.assertEqual({f['step_id'] for f in target['fields']}, {'s19'})

    def test_card_utf16_and_cross_card_original_navigation_suggestion_only(self):
        value = cards_draft(); value['steps'][0]['description'] = '前言😀\r\n步骤原文'
        draft = self.create(value); state = self.start(draft, targets=['step:a'])
        self.provider.chat_tools_exact.return_value = response({'annotations': [self.note(related_locations=[dict(
            section='steps', step_id='b', field_key='description', quote='步骤原文')])]})
        result = self.run_target(draft, state, 'step:a').json()['data']; note = result['targets'][0]['envelope']['projection']['annotations'][0]
        self.assertEqual((note['step_id'], note['field_key'], note['kind'], note['source']), ('a', 'description', 'suggestion', 'model'))
        self.assertEqual((note['anchor']['start_utf16'], note['anchor']['end_utf16']), (6, 10))
        self.assertEqual(note['related_locations'][0]['step_id'], 'b')
        self.assertIsNone(note['rule_evidence']); self.assertEqual(self.saved(draft)['form_json'], draft['form'])
        self.assertEqual(self.run_target(draft, state, 'step:a').json()['data'], result)
        self.assertEqual(self.provider.chat_tools_exact.call_count, 1)

    def test_foreign_card_column_and_wiring_primary_locations_are_dropped(self):
        draft = self.create(); state = self.start(draft, targets=['step:a'])
        self.provider.chat_tools_exact.return_value = response({'annotations': [self.note(), self.note(step='b'),
            self.note(field='inputs'), dict(section='output', field_key='output', quote='最终报告', kind='suggestion', category='other', problem='越栏', advice='核对')]})
        result = self.run_target(draft, state, 'step:a').json()['data']
        notes = result['targets'][0]['envelope']['projection']['annotations']
        self.assertEqual([(a['step_id'], a['field_key']) for a in notes], [('a', 'description')])
        self.assertEqual(result['targets'][0]['status'], 'completed')

    def test_bad_related_quote_fails_card_then_manual_retry(self):
        draft = self.create(); state = self.start(draft, targets=['step:a'])
        self.provider.chat_tools_exact.return_value = response({'annotations': [self.note(related_locations=[dict(
            section='steps', step_id='b', field_key='handoff_text', quote='伪造引文')])]})
        result = self.run_target(draft, state, 'step:a').json()['data']
        self.assertEqual(result['targets'][0]['status'], 'failed')
        self.assertEqual(result['targets'][0]['reason_code'], 'analysis_envelope_quote_mismatch')
        self.assertEqual(result['targets'][0]['envelope']['projection']['annotations'], [])
        self.provider.chat_tools_exact.return_value = response()
        self.assertEqual(self.run_target(draft, state, 'step:a', 'retry').json()['data']['status'], 'completed')

    def test_context_json_is_never_a_related_original(self):
        draft = self.create(); state = self.start(draft, targets=['step:a'])
        self.provider.chat_tools_exact.return_value = response({'annotations': [self.note(related_locations=[dict(
            section='input', field_key='workflow_configuration', quote='skill_ref')])]})
        result = self.run_target(draft, state, 'step:a').json()['data']
        self.assertEqual(result['targets'][0]['status'], 'completed')
        self.assertEqual(result['targets'][0]['envelope']['projection']['annotations'][0]['related_locations'], [])

    def test_required_information_cannot_escape_card(self):
        draft = self.create(); state = self.start(draft, targets=['step:a'])
        self.provider.chat_tools_exact.return_value = response({'required_information': [dict(section='steps', step_id='b',
            field_key='description', quote='步骤原文', label='交接依据')]})
        result = self.run_target(draft, state, 'step:a').json()['data']
        self.assertEqual(result['targets'][0]['status'], 'failed')
        self.assertEqual(result['targets'][0]['reason_code'], 'analysis_envelope_quote_mismatch')

    def test_empty_card_skips_model_and_partial_card_analyzes_only_real_text(self):
        value = cards_draft(); value['steps'][0].update(description='', handoff_text=''); value['steps'][1]['description'] = ''
        draft = self.create(value); state = self.start(draft, targets=['step:a', 'step:b'])
        self.assertEqual(state['targets'][0]['status'], 'completed')
        self.assertFalse(state['targets'][0]['model_analyzed'])
        self.provider.chat_tools_exact.return_value = response({'annotations': [self.note(step='b', field='handoff_text', quote='交接原文')]})
        result = self.run_target(draft, state, 'step:b').json()['data']
        self.assertEqual(result['status'], 'completed'); self.assertEqual(self.provider.chat_tools_exact.call_count, 1)

    def test_card_edits_order_pins_and_wiring_stale_whole_analysis(self):
        changes = [lambda f: f['cards']['steps'][0].update(description='新说明'),
            lambda f: f['cards']['steps'].reverse(), lambda f: f['cards']['steps'][0].update(skill_ref=None),
            lambda f: f['cards']['steps'][0].update(inputs={})]
        for change in changes:
            draft = self.create(); state = self.start(draft); value = deepcopy(draft['form']); change(value); self.update(draft, value)
            self.assertEqual(self.client.get(self.path(draft, state)).json()['data']['status'], 'stale')
            self.assertEqual(self.run_target(draft, state, 'step:a').status_code, 409)

    def test_owner_acl_cancel_and_late_card_reply(self):
        draft = self.create(); state = self.start(draft, targets=['step:a'])
        self.actor('other', 'admin'); self.assertEqual(self.run_target(draft, state, 'step:a').status_code, 404); self.actor(self.user)
        def late(**kw):
            self.assertEqual(self.client.post(self.path(draft, state, '/cancel')).status_code, 200)
            self.assertFalse(kw['should_continue']())
            return response({'annotations': [self.note()]})
        self.provider.chat_tools_exact.side_effect = late
        result = self.run_target(draft, state, 'step:a').json()['data']
        self.assertEqual(result['status'], 'cancelled'); self.assertEqual(result['targets'][0]['envelope']['projection']['annotations'], [])

    def test_analysis_suggestions_do_not_change_prepare_generate(self):
        children.CardsPG.setUp(self)
        draft = self.create(); state = self.start(draft, targets=['step:a'])
        self.provider.chat_tools_exact.return_value = response({'annotations': [self.note()]})
        self.run_target(draft, state, 'step:a')
        prepared = self.prepare(draft); self.assertEqual(prepared['issues'], [])
        result = self.generate(draft, prepared)
        self.assertEqual(result['editor_kind'], 'workflow_v2')
        self.assertEqual(self.saved(draft)['form_json'], draft['form'])
