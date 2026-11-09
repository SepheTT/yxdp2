"""Focused regressions from the independent B1 code review; no model or database."""
from copy import deepcopy
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.schemas.authoring_questions import QuestionnaireState, RegisteredItem
from app.schemas.authoring_form import WritableAuthoringFormInput
from app.services import authoring_form_service as forms, authoring_questions as q
from app.services import authoring_question_groups as groups
from backend.tests.unit.test_authoring_questions import author_answer, DRAFT


def direct_state(version='authoring_questions/v2', template='G1.unit'):
    state = QuestionnaireState(schema_version=version, original_requirement='作者任务').model_dump()
    item = RegisteredItem(id='aspect-a', kind='aspect', label='作者方面').model_dump()
    state['items'] = [item]
    if version == 'authoring_questions/v3':
        state['core_answers']['C1'] = dict(key='C1', aspects=[dict(id=item['id'], label=item['label'])], advanced_question_ids=[])
    groups.set_scope(state, item, dict(state='selected', reason='', impact=''))
    question = next(r for r in q.manifest(DRAFT, state) if r['template_id'] == template)
    state['answers'][question['question_id']] = author_answer('作者明确的独立业务规则。')
    state['direct_dependencies'][question['question_id']] = dict(complete=True, decision_ids=[], bindings={})
    return state, question['question_id'], item


def confirm_direct(state, qid):
    projected = q.projection(DRAFT, state)
    question = next(r for r in projected['questions'] if r['question_id'] == qid)
    payload = dict(expected_revision=0, request_id=str(uuid4()), disposition=question['answer']['requested_disposition'],
                   **{k: question[k] for k in ('answer_hash', 'readback_hash', 'source_hash', 'target_before_hash')})
    forms._confirm_question_state(dict(revision=0), projected, state, qid, payload, user_id='synthetic-author')
    return deepcopy(state['confirmations'][-1])


class AuthoringReviewFixTests(unittest.TestCase):
    def test_F2_direct_confirmation_tracks_registration_declaration(self):
        for version in ('authoring_questions/v2', 'authoring_questions/v3'):
            for change in (dict(state='unresolved', reason='', impact=''),
                           dict(state='selected', reason='作者修订的理由', impact=''),
                           dict(state='selected', reason='', impact='作者修订的影响')):
                with self.subTest(version=version, change=change):
                    state, qid, item = direct_state(version)
                    receipt = confirm_direct(state, qid)
                    before = q.projection(DRAFT, state)
                    self.assertEqual(next(r for r in before['questions'] if r['question_id'] == qid)['status'], 'confirmed_author')
                    groups.set_scope(state, item, change)
                    after = q.projection(DRAFT, state)
                    self.assertEqual(next(r for r in after['questions'] if r['question_id'] == qid)['status'], 'stale')
                    self.assertNotIn(receipt['adopted_text'], str(after['sections']))
                    self.assertEqual(state['confirmations'][-1], receipt)
                    self.assertEqual(state['answers'][qid], receipt['answer'])

    def test_F5_upgrade_candidate_does_not_rewrite_compatible_registration_declaration(self):
        state, qid, item = direct_state()
        groups.set_scope(state, item, dict(state='selected', reason='作者明确的选用理由', impact='作者明确的影响范围'))
        receipt = confirm_direct(state, qid)
        marker = {k: state[k] for k in ('schema_version', 'original_requirement')}
        projected = q.projection(DRAFT, state)
        incoming = WritableAuthoringFormInput(name='作者任务', authoring_questions=marker, **projected['sections'])
        row = dict(form_draft_id=DRAFT, revision=0, state='editing',
                   form_json={**incoming.model_dump(), 'authoring_questions': state})
        with patch.object(forms, '_question_projection', return_value=(projected, {}, {})), \
             patch.object(forms, 'validate_file_references'), \
             patch.object(forms, '_question_write', side_effect=lambda conn, row, form, **kw: form):
            upgraded = forms.update_question_form(None, row, expected_revision=0, form=incoming,
                user_id='synthetic-author', is_admin=False, request_id=str(uuid4()), edits=[dict(action='upgrade_light')])
        current = upgraded['authoring_questions']
        self.assertEqual(current['registration_scopes'], state['registration_scopes'])
        self.assertEqual(current['confirmations'], state['confirmations'])
        self.assertEqual(next(r for r in q.projection(DRAFT, current)['questions'] if r['question_id'] == qid)['status'], 'confirmed_author')
        self.assertEqual(current['confirmations'][-1]['confirmation_id'], receipt['confirmation_id'])

    def test_F2_unbound_v2_history_cannot_claim_current_registration_approval(self):
        state, qid, _ = direct_state();confirm_direct(state, qid)
        state['confirmations'][-1].pop('member_scope_hash')
        projected = q.projection(DRAFT, state)
        self.assertEqual(next(r for r in projected['questions'] if r['question_id'] == qid)['status'], 'stale')
        self.assertNotIn(state['confirmations'][-1]['adopted_text'], str(projected['sections']))


if __name__ == '__main__':
    unittest.main()
