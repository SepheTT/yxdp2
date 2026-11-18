"""Manual recovery uses the existing sealed proposals and strict owners."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.schemas.authoring_form import SuggestBridgeMaterialsRequest, SuggestBridgeTargetsRequest
from app.services import authoring_material_preparation as material
from app.services import authoring_runtime_bridge as bridge
from app.services import authoring_target_scope as target
from app.services.authoring_form_service import AuthoringFormError
from tests.unit.test_authoring_material_preparation import fixture
from tests.unit.test_authoring_target_scope import inputs


class ManualBridgeSuggestionsTests(TestCase):
    def test_manual_target_uses_the_same_seal_and_rejects_unknown_values(self):
        cp, caps, confirmation, saved = inputs('laboratory')
        row = dict(revision=3, generation_json={})
        source, field_values = saved['source_id'], saved['field_values']
        payload = dict(expected_revision=3, expected_bridge_revision=0, request_id=str(uuid4()),
            manual_scope=dict(source_id=source, author_quote=saved['author_quote'], field_values=field_values))
        parsed = SuggestBridgeTargetsRequest.model_validate(payload).model_dump(mode='json')
        with patch.object(bridge, '_owned_context', return_value=(row, cp, caps)), \
             patch.object(bridge, 'get_bridge', return_value={}), \
             patch.object(target, 'make_suggestion') as model, \
             patch('app.core.database.fetch_one', return_value={'form_draft_id': 'form'}) as persist:
            bridge.suggest_bridge_targets(None, form_draft_id='form', payload=parsed, user_id='author')
            model.assert_not_called()
            state = persist.call_args.args[2][0].obj['runtime_bridge']
            self.assertNotIn('confirmation', state)
            self.assertEqual(target.resolve(cp, caps, confirmation['target'], state['target_suggestion']), saved)
            persist.reset_mock()
            invalid = deepcopy(parsed)
            invalid['manual_scope']['field_values'][next(iter(field_values))] = ['foreign']
            with self.assertRaises(AuthoringFormError):
                bridge.suggest_bridge_targets(None, form_draft_id='form', payload=invalid, user_id='author')
            persist.assert_not_called()

    def test_manual_material_item_can_replace_an_existing_target_without_a_model(self):
        cp, caps, confirmation, _, raw, catalogue, saved = fixture()
        row = dict(revision=3, generation_json={'runtime_bridge': {
            'revision': 1, 'material_suggestion': saved}})
        request = dict(expected_revision=3, expected_bridge_revision=1, request_id=str(uuid4()),
            confirmation=confirmation, manual_item=raw['items'][0])
        parsed = SuggestBridgeMaterialsRequest.model_validate(request).model_dump(mode='json')
        with patch.object(bridge, '_owned_context', return_value=(row, cp, caps)), \
             patch.object(bridge, '_resolve_reference_scope'), \
             patch.object(bridge, '_material_catalog', return_value=catalogue), \
             patch.object(bridge, 'get_bridge', return_value={}), \
             patch.object(material, 'make_suggestions') as model, \
             patch.object(bridge, '_persist_material_state') as persist:
            data = bridge.suggest_bridge_materials(None, form_draft_id='form', payload=parsed, user_id='author')
            model.assert_not_called()
            state = persist.call_args.args[2]
            proposal = data['material_proposal']
            choice = dict(proposal_hash=proposal['proposal_hash'], selected_ids=[proposal['items'][0]['id']])
            self.assertNotIn('confirmation', state)
            self.assertEqual(material.resolve(state['material_suggestion'], catalogue, choice), saved['items'])
            persist.reset_mock()
            invalid = deepcopy(parsed)
            invalid['request_id'] = str(uuid4())
            invalid['manual_item']['guideline_ids'] = ['unbound']
            with self.assertRaises(AuthoringFormError):
                bridge.suggest_bridge_materials(None, form_draft_id='form', payload=invalid, user_id='author')
            persist.assert_not_called()
