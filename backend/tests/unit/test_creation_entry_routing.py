"""Read-only creation availability uses the real Bridge approval owner; no model."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
from types import SimpleNamespace
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1.general_authoring import router, bridge_availability_endpoint
from app.schemas.auth import CurrentUser
from app.services.authoring_form_service import AuthoringFormError
from backend.tests.unit.test_b2_junction1 import approved_capacity


class CreationAvailabilityTests(unittest.TestCase):
    def setUp(self):
        import app
        self.assertEqual(Path(app.__file__).resolve(), Path(__file__).resolve().parents[2] / 'app/__init__.py')
        self.guards = ExitStack()
        self.addCleanup(self.guards.close)
        self.conn = MagicMock()
        self.user = CurrentUser(user_id='synthetic-author', display_name='合成作者', role='member', auth_method='test')
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_db] = lambda: self.conn
        app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = self.guards.enter_context(TestClient(app))
        for method in ('call_structured', 'call_structured_exact'):
            self.guards.enter_context(patch('app.llm.client.LLMClient.' + method,
                side_effect=AssertionError('availability must never call a model')))

    def request(self, capacity):
        target = SimpleNamespace(model_name='synthetic-model', model_capacity=capacity,
                                 api_base='secret-provider-url', api_key='secret-credential')
        with patch('app.services.llm_registry_service.resolve_provider_for_exact_task_route', return_value=target) as resolve:
            response = self.client.get('/api/v1/general-authoring/forms/bridge-availability')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(resolve.call_args.kwargs, dict(task_name='patient_record_skill_run', capability='chat'))
        self.assertFalse(self.conn.mock_calls, 'approval query must not write a draft or run')
        for secret in ('secret-provider-url', 'secret-credential', 'max_tokens', 'synthetic-model'):
            self.assertNotIn(secret, response.text)
        return response.json()['data']

    def test_approved_member_and_admin_use_exact_existing_approval(self):
        for role in ('member', 'admin'):
            with self.subTest(role=role):
                self.user.role = role
                self.assertEqual(self.request(approved_capacity()), {'available': True})

    def test_missing_and_incomplete_approval_return_unavailable_without_mutation(self):
        cases = [None, {}, {'packet_v2': None}]
        for field in approved_capacity()['packet_v2']['authoring_defaults']:
            capacity = deepcopy(approved_capacity())
            capacity['packet_v2']['authoring_defaults'].pop(field)
            cases.append(capacity)
        for capacity in cases:
            with self.subTest(capacity=capacity):
                self.assertEqual(self.request(capacity),
                    {'available': False, 'reason': 'bridge_runtime_approval_required'})

    def test_existing_bridge_gate_still_rejects_missing_approval(self):
        from app.services.packet_v2_contract import authoring_bridge_runtime
        with patch('app.services.llm_registry_service.resolve_provider_for_exact_task_route',
                   return_value=SimpleNamespace(model_name='synthetic-model', model_capacity={})), \
                self.assertRaises(AuthoringFormError) as caught:
            authoring_bridge_runtime(self.conn, user_id=self.user.user_id, is_admin=False)
        self.assertEqual(caught.exception.code, 'bridge_runtime_approval_required')
        self.assertEqual(caught.exception.status_code, 503)

    def test_unrelated_errors_are_not_misreported_as_unapproved(self):
        with patch('app.services.packet_v2_contract.authoring_bridge_runtime',
                   side_effect=AuthoringFormError('other-error', 409)):
            response = self.client.get('/api/v1/general-authoring/forms/bridge-availability')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['detail'], 'other-error')

    def test_no_client_approval_override_and_public_response_has_no_defaults(self):
        with patch('app.services.packet_v2_contract.authoring_bridge_runtime',
                   return_value={'model': 'synthetic', 'private': 'must-not-leak'}) as owner:
            response = self.client.get('/api/v1/general-authoring/forms/bridge-availability?available=false')
        self.assertEqual(response.json()['data'], {'available': True})
        owner.assert_called_once_with(self.conn, user_id=self.user.user_id, is_admin=False)
        self.assertEqual(self.client.post('/api/v1/general-authoring/forms/bridge-availability',
                                         json={'available': True}).status_code, 405)

    def test_forbidden_model_exception_is_never_converted_to_availability(self):
        from app.core.forbidden_models import ForbiddenModelError
        with patch('app.services.packet_v2_contract.authoring_bridge_runtime',
                   side_effect=ForbiddenModelError('synthetic ban test')), \
                self.assertRaises(ForbiddenModelError):
            bridge_availability_endpoint(conn=self.conn, current_user=self.user)
