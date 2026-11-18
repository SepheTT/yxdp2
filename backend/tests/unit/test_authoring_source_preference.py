"""Source preference binds advice and adoption; persistence/model calls are mocked."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.schemas.authoring_form import SaveBridgeRequest, SuggestBridgeTargetsRequest
from app.services import authoring_runtime_bridge as bridge, authoring_target_scope as scope
from app.services.authoring_form_service import AuthoringFormError
from tests.unit.test_authoring_target_scope import TargetScope, inputs, material, model_output


class SourcePreference(unittest.TestCase):
    enumerate = TargetScope.enumerate

    def setUp(self):
        self.cp, self.caps, self.c, self.proposal = inputs()
        self.source = bridge.source_map(self.caps)['TREATMENT']
        self.material, self.directory = material()
        other = deepcopy(self.source)
        other.update(id='synthetic_other_records', label='合成另一类记录')
        self.caps['sources'].append(other)
        self.proposal = scope.proposal(self.cp, self.caps, model_output(self.proposal))
        self.c['capabilities_hash'] = bridge.capabilities_hash(self.caps)
        self.c['target']['scope_proposal_hash'] = self.proposal['proposal_hash']
        self.other = other['id']
        self.row = dict(revision=7, form_json=dict(name='合成'), generation_json=dict(runtime_bridge=dict(
            revision=0, receipts={}, target_suggestion=deepcopy(self.proposal))))
        self.stack = self.enterContext(ExitStack())
        self.stack.enter_context(patch.object(bridge, '_owned_context', side_effect=lambda *a, **k: (self.row, self.cp, self.caps)))
        self.reader = self.stack.enter_context(patch.object(bridge, 'read_sample', side_effect=lambda *a, **k: self.enumerate(k.get('selection'))))
        self.persist = self.stack.enter_context(patch('app.core.database.fetch_one', side_effect=self.write))
        self.call = self.stack.enter_context(patch('app.services.authoring_assist_service._call', side_effect=AssertionError('implicit model call')))
        self.stack.enter_context(patch.object(bridge, '_validate_references', return_value=[]))

    def write(self, conn, sql, params):
        self.row['generation_json'] = deepcopy(params[0].obj)
        return self.row

    def payload(self, source_id=None):
        value = dict(expected_revision=7, expected_bridge_revision=bridge._state(self.row)['revision'], request_id=str(uuid4()))
        if source_id is not None:
            value['source_id'] = source_id
        return value

    def test_optional_source_schema_preserves_unpreferred_request_bytes(self):
        payload = self.payload()
        self.assertEqual(SuggestBridgeTargetsRequest.model_validate(payload).model_dump(mode='json'), payload)
        self.assertEqual(SuggestBridgeTargetsRequest.model_validate(dict(payload, source_id=self.other)).source_id, self.other)
        save = dict(payload, confirmation=self.c)
        self.assertEqual(SaveBridgeRequest.model_validate(save).model_dump(mode='json'), save)
        self.assertIn('source_id', SaveBridgeRequest.model_validate(dict(save, source_id=None)).model_dump(mode='json'))

    def test_different_preference_does_not_reuse_cached_advice_and_limits_model_sources(self):
        output = model_output(self.proposal)
        output['source_id'] = self.other
        self.call.side_effect = None
        self.call.return_value = (output, None)
        payload = self.payload(self.other)
        first = bridge.suggest_bridge_targets(None, form_draft_id='form', payload=payload, user_id='u')
        second = bridge.suggest_bridge_targets(None, form_draft_id='form', payload=payload, user_id='u')
        self.assertEqual(first['target_scope_proposal']['source_id'], self.other)
        self.assertEqual(first['target_scope_proposal'], second['target_scope_proposal'])
        self.assertEqual(self.call.call_count, 1)
        self.assertEqual([s['id'] for s in self.call.call_args.args[2]['allowed_sources']], [self.other])
        self.assertFalse(first['confirmation'] and first['confirmation']['target']['mode'] == 'author_scope')
        with self.assertRaises(AuthoringFormError) as raised:
            bridge.suggest_bridge_targets(None, form_draft_id='form', payload=dict(payload, source_id='TREATMENT'), user_id='u')
        self.assertEqual(raised.exception.code, 'bridge_request_conflict')

    def test_invalid_or_non_target_source_never_calls_model_or_persists(self):
        forbidden = next(s['id'] for s in self.caps['sources'] if not s.get('target_supported', True))
        for source_id in ('missing-source', forbidden):
            with self.subTest(source_id=source_id), self.assertRaises(AuthoringFormError) as raised:
                bridge.suggest_bridge_targets(None, form_draft_id='form', payload=self.payload(source_id), user_id='u')
            self.assertEqual(raised.exception.code, 'bridge_source_changed')
        self.call.assert_not_called()
        self.persist.assert_not_called()

    def test_model_cannot_escape_source_preference(self):
        self.call.side_effect = None
        self.call.return_value = (model_output(self.proposal), None)
        with self.assertRaises(AuthoringFormError) as raised:
            bridge.suggest_bridge_targets(None, form_draft_id='form', payload=self.payload(self.other), user_id='u')
        self.assertEqual(raised.exception.code, 'bridge_target_suggestion_failed')
        self.persist.assert_not_called()

    def test_saved_source_change_clears_adoption_receipts_samples_and_survives_refresh(self):
        state = bridge._state(self.row)
        state.update(confirmation=deepcopy(self.c), confirmation_hash='a'*64,
            checkpoint_hash=bridge.effective_checkpoint_hash(self.cp), samples=[dict(version_id='old')],
            last_author_scope_samples=dict(source_id='TREATMENT', samples=[]),
            target_scope_receipts={'old': {'hash': 'a'*64}})
        choice = deepcopy(self.c)
        choice['target'] = dict(source_id=self.other, mode=None, exact_names=[], sample_version_ids=[])
        payload = dict(self.payload(), confirmation=choice)
        bridge.save_bridge(None, form_draft_id='form', payload=payload, user_id='u')
        saved = bridge._state(self.row)
        self.assertEqual(saved['target_source_preference'], self.other)
        self.assertNotIn('target_suggestion', saved)
        self.assertFalse(saved.get('target_scope_receipts'))
        self.assertFalse(saved.get('last_author_scope_samples'))
        self.assertEqual(saved['samples'], [])
        before_refresh = deepcopy(self.row)
        self.persist.reset_mock()
        refreshed = bridge.get_bridge(None, form_draft_id='form', user_id='u')
        self.assertEqual(refreshed['target_source_preference'], self.other)
        self.assertNotIn('target_scope_proposal', refreshed)
        self.assertEqual(refreshed['confirmation']['target']['mode'], None)
        self.assertNotIn('scope_proposal_hash', refreshed['confirmation']['target'])
        self.assertEqual(refreshed['samples'], [])
        self.assertEqual(self.row, before_refresh)
        self.persist.assert_not_called()
        self.call.assert_not_called()

    def test_read_query_cannot_resurrect_proposal_for_a_different_source(self):
        result = bridge.get_bridge(None, form_draft_id='form', user_id='u', source_id=self.other)
        self.assertNotIn('target_scope_proposal', result)
        self.assertEqual(result['suggestions']['target']['source_id'], self.other)
        self.persist.assert_not_called()
        self.call.assert_not_called()

    def test_explicit_cache_hit_freezes_receipt_without_changing_author_consent(self):
        state = bridge._state(self.row)
        samples = bridge.validate_samples(None, self.c, self.caps, user_id='u', is_admin=False,
            checkpoint=self.cp, target_suggestion=self.proposal, state=state)
        state.update(confirmation=deepcopy(self.c), checkpoint_hash=bridge.effective_checkpoint_hash(self.cp),
            confirmation_hash=bridge.digest(bridge.effective_confirmation(self.c, self.cp)), samples=samples,
            target_scope_receipts={'kept': {'hash': 'a'*64}})
        before = deepcopy(state)
        payload = self.payload('TREATMENT')
        expected = bridge.digest(dict(action='target_suggestion', payload=payload,
            binding=scope.binding(self.cp, self.caps)))
        with patch.object(bridge, '_change_target_source', side_effect=AssertionError('cached advice is not a source change')):
            bridge.suggest_bridge_targets(None, form_draft_id='form', payload=payload, user_id='u')
        saved = bridge._state(self.row)
        self.assertEqual(saved.get('target_receipts', {}).get(payload['request_id']), expected,
            'first explicit cache hit must persist the request payload hash')
        preserved = deepcopy(saved)
        preserved.pop('target_receipts')
        self.assertEqual(preserved, before)
        self.persist.assert_called_once()
        self.call.assert_not_called()

    def test_explicit_cache_hit_same_request_cannot_change_source(self):
        payload = self.payload('TREATMENT')
        bridge.suggest_bridge_targets(None, form_draft_id='form', payload=payload, user_id='u')
        self.assertIn(payload['request_id'], bridge._state(self.row).get('target_receipts', {}),
            'cache-hit receipt must exist before checking a changed payload')
        with self.assertRaises(AuthoringFormError) as raised:
            bridge.suggest_bridge_targets(None, form_draft_id='form',
                payload=dict(payload, source_id=self.other), user_id='u')
        self.assertEqual(raised.exception.code, 'bridge_request_conflict')
        self.persist.assert_called_once()
        self.call.assert_not_called()

    def test_explicit_cache_hit_replay_preserves_receipt_and_calls_no_model(self):
        payload = self.payload('TREATMENT')
        first = bridge.suggest_bridge_targets(None, form_draft_id='form', payload=payload, user_id='u')
        self.assertIn(payload['request_id'], bridge._state(self.row).get('target_receipts', {}),
            'cache-hit receipt must be frozen before replay')
        before = bridge.json.dumps(self.row['generation_json'], sort_keys=True, separators=(',', ':'))
        self.persist.reset_mock()
        second = bridge.suggest_bridge_targets(None, form_draft_id='form', payload=payload, user_id='u')
        self.assertEqual(bridge.json.dumps(self.row['generation_json'], sort_keys=True, separators=(',', ':')), before)
        self.assertEqual(first, second)
        self.persist.assert_not_called()
        self.call.assert_not_called()

    def test_unpreferred_cache_hit_preserves_old_state_and_response_bytes(self):
        before = bridge.json.dumps(self.row['generation_json'], sort_keys=True, separators=(',', ':'))
        expected = bridge.json.dumps(bridge.get_bridge(None, form_draft_id='form', user_id='u'),
            sort_keys=True, separators=(',', ':'))
        actual = bridge.suggest_bridge_targets(None, form_draft_id='form', payload=self.payload(), user_id='u')
        self.assertEqual(bridge.json.dumps(self.row['generation_json'], sort_keys=True, separators=(',', ':')), before)
        self.assertEqual(bridge.json.dumps(actual, sort_keys=True, separators=(',', ':')), expected)
        self.persist.assert_not_called()
        self.call.assert_not_called()

    def test_http_preference_is_author_choice_but_server_proposal_fields_are_not_writable(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.general_authoring import router
        from app.schemas.auth import CurrentUser
        from app.services import authoring_form_service as forms
        self.row['form_json']['authoring_questions'] = dict(schema_version='authoring_questions/v3')
        self.call.side_effect = None
        self.call.return_value = (dict(model_output(self.proposal), source_id=self.other), None)
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_db] = lambda: None
        app.dependency_overrides[get_current_user] = lambda: CurrentUser('u','member','synthetic','synthetic','standard')
        path = '/api/v1/general-authoring/forms/'+str(uuid4())+'/bridge/target-suggestions'
        with patch.object(forms, '_owned', return_value=self.row), TestClient(app) as client:
            response = client.post(path, json=self.payload(self.other))
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['data']['target_scope_proposal']['source_id'], self.other)
            forged = client.post(path, json=dict(self.payload(self.other), allowed_sources=[]))
            self.assertEqual(forged.status_code, 422, forged.text)
        self.assertEqual(self.call.call_count, 1)
