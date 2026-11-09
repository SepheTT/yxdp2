"""The generation API returns exact host codes, never arbitrary validation text."""
from tests.support import test_env  # noqa: F401
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db, CurrentUser
from app.api.v1 import general_authoring as api
from app.services.general_authoring_session_service import AuthoringError


class GenerateErrorVisibilityTests(TestCase):
    def test_only_allowlisted_gate_codes_reach_member_and_admin(self):
        for role in ('member', 'admin'):
            for detail, expected in (
                ('material_block_unavailable:record.original_pages; patient prose /private/source.txt',
                 {'code':'candidate_invalid','blocking':['material_block_unavailable:record.original_pages']}),
                ('material_block_unavailable:record.original_pages /private/source.txt', 'candidate_invalid'),
                ('material_block_unavailable:patient_name; secret=value', 'candidate_invalid'),
                ('patient prose /private/source.txt', 'candidate_invalid'),
            ):
                with self.subTest(role=role, detail=detail):
                    app=FastAPI();app.include_router(api.router, prefix='/api/v1')
                    app.dependency_overrides[get_current_user]=lambda:CurrentUser('synthetic',role,'test','test','standard')
                    app.dependency_overrides[get_db]=lambda:object()
                    with patch.object(api.forms, '_owned', return_value={}), \
                         patch.object(api.forms, 'reject_question_form'), \
                         patch.object(api.form_compile, 'generate_form', side_effect=AuthoringError('candidate_invalid',detail)), \
                         patch.object(api, 'get_settings', return_value=SimpleNamespace(feature_skill_studio=True)):
                        with TestClient(app) as client:
                            response=client.post(f'/api/v1/general-authoring/forms/{uuid4()}/generate', json=dict(
                                expected_revision=1,prepared_hash='a'*64,checks_review_hash='b'*64,review_mode='organized'))
                    self.assertEqual(response.status_code,422,response.text)
                    self.assertEqual(response.json()['detail'],expected)
