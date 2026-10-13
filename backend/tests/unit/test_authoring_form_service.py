"""Offline input/ACL contracts. No generation or model calls."""
from tests.support import test_env  # noqa: F401

import unittest
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError

from app.schemas.authoring_form import AuthoringFormInput, CreateAuthoringFormRequest, UpdateAuthoringFormRequest
from app.services import authoring_form_service as forms


class AuthoringFormInputTests(unittest.TestCase):
    def test_empty_and_partial_fields_are_saveable(self):
        empty = AuthoringFormInput().model_dump()
        self.assertEqual(empty['name'], '未命名能力')
        for key in ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes'):
            self.assertEqual(empty[key], '')
        self.assertEqual(AuthoringFormInput(purpose='用途').input, '')

    def test_all_seven_fields_preserve_whitespace_crlf_and_code(self):
        raw = '  中文\r\n\r\n```py\n print(1)\n```\n  '
        data = {key: raw for key in ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes')}
        self.assertEqual(AuthoringFormInput(**data).model_dump() | {'name': '未命名能力', 'assets': [], 'basis_file_ids': []},
                         data | {'name': '未命名能力', 'assets': [], 'asset_operations': [], 'basis_file_ids': [], 'mode': 'ability', 'processing': 'material', 'record_variant': 'general_record_check'})

    def test_six_roles_preserved_and_do_not_become_data_source(self):
        roles = ('input_sample', 'output_sample', 'template', 'reference', 'script', 'readme')
        form = AuthoringFormInput(assets=[{'file_id': str(i), 'role': role} for i, role in enumerate(roles)])
        self.assertEqual([a.role for a in form.assets], list(roles))
        for role in ('data_source', 'sample', 'unknown'):
            with self.assertRaises(ValidationError):
                AuthoringFormInput(assets=[{'file_id': 'f', 'role': role}])

    def test_duplicate_refs_rejected_but_asset_can_also_be_basis(self):
        with self.assertRaises(ValidationError):
            AuthoringFormInput(assets=[{'file_id': 'f', 'role': 'reference'}, {'file_id': 'f', 'role': 'input_sample'}])
        with self.assertRaises(ValidationError):
            AuthoringFormInput(basis_file_ids=['f', 'f'])
        AuthoringFormInput(assets=[{'file_id': 'f', 'role': 'reference'}], basis_file_ids=['f'])

    def test_strict_types_nulls_and_host_fields_rejected(self):
        for key in ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes'):
            for bad in (None, 12, False):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValidationError):
                    AuthoringFormInput(**{key: bad})
        for field in ('owner_user_id', 'state', 'revision', 'generation_json', 'schema_version', 'model_id'):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                CreateAuthoringFormRequest.model_validate({'create_request_id': str(uuid4()), field: 'forged'})
            with self.assertRaises(ValidationError):
                AuthoringFormInput.model_validate({field: 'forged'})

    def test_revision_and_request_id_validated(self):
        for bad in (-1, True, '1'):
            with self.assertRaises(ValidationError):
                UpdateAuthoringFormRequest(expected_revision=bad, form={})
        with self.assertRaises(ValidationError):
            CreateAuthoringFormRequest(create_request_id='not-a-uuid')

    def test_utf8_quota_rejects_without_truncation(self):
        raw = '中' * 262144
        self.assertEqual(AuthoringFormInput(purpose=raw).purpose, raw)
        with self.assertRaisesRegex(ValidationError, 'form_text_too_large'):
            AuthoringFormInput(purpose=raw, input=raw)
        with self.assertRaises(ValidationError):
            AuthoringFormInput(purpose='x' * 262145)
        with self.assertRaises(ValidationError):
            AuthoringFormInput(purpose='\ud800')
        with self.assertRaises(ValidationError):
            AuthoringFormInput(purpose='before\x00after')

    def test_only_file_ids_and_roles_allowed(self):
        for bad in ({'file_id': '', 'role': 'script'}, {'file_id': 'bad\x00id', 'role': 'script'},
                    {'file_id': 'x', 'role': 'script', 'stored_path': '/secret'}):
            with self.assertRaises(ValidationError):
                AuthoringFormInput(assets=[bad])


class AuthoringFormReferenceTests(unittest.TestCase):
    @patch.object(forms, 'get_file_or_raise')
    def test_save_accepts_unready_formal_basis_and_binary_assets(self, resolve):
        resolve.return_value = {'lifecycle_status': 'active', 'doc_type': 'guideline', 'source_channel': 'library_upload',
                                'index_status': 'pending', 'is_searchable': False, 'storage_status': 'missing'}
        form = AuthoringFormInput(assets=[{'file_id': 'f', 'role': 'template'}], basis_file_ids=['f'])
        forms.validate_file_references(object(), form, user_id='owner', is_admin=False)
        self.assertEqual(resolve.call_count, 1)
        self.assertEqual(resolve.call_args.kwargs, {'file_id': 'f', 'user_id': 'owner', 'is_admin': False})

    @patch.object(forms, 'get_file_or_raise', side_effect=ValueError('FILE_NOT_FOUND'))
    def test_inaccessible_and_unknown_same_reason(self, resolve):
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_file_not_accessible'):
            forms.validate_file_references(object(), AuthoringFormInput(basis_file_ids=['f']), user_id='u', is_admin=False)

    @patch.object(forms, 'get_file_or_raise')
    def test_archived_deleted_rejected(self, resolve):
        for lifecycle in ('archived', 'deleted'):
            resolve.return_value = {'lifecycle_status': lifecycle}
            with self.assertRaisesRegex(forms.AuthoringFormError, 'form_file_not_accessible'):
                forms.validate_file_references(object(), AuthoringFormInput(assets=[{'file_id': 'f', 'role': 'input_sample'}]),
                                               user_id='u', is_admin=True)

    @patch.object(forms, 'get_file_or_raise')
    def test_reference_asset_is_not_a_kb_binding(self, resolve):
        resolve.return_value = {'lifecycle_status': 'active', 'doc_type': 'other', 'source_channel': 'library_upload'}
        forms.validate_file_references(object(), AuthoringFormInput(assets=[{'file_id': 'f', 'role': 'reference'}]),
                                       user_id='u', is_admin=False)
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_basis_not_reference'):
            forms.validate_file_references(object(), AuthoringFormInput(basis_file_ids=['f']), user_id='u', is_admin=False)

    def test_no_assets_requires_no_resolver(self):
        with patch.object(forms, 'get_file_or_raise', side_effect=AssertionError('unexpected call')):
            forms.validate_file_references(None, AuthoringFormInput(), user_id='u', is_admin=False)


class AuthoringFormSummaryModeTests(unittest.TestCase):
    def test_summary_exposes_mode_without_section_text_or_files(self):
        from datetime import datetime, timezone
        for mode in ('workflow', 'ability', None):
            with self.subTest(mode=mode):
                row = dict(form_draft_id='draft', schema_version='authoring_form_v1', revision=1,
                           state='editing', created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
                           form_json={'mode': mode, 'name': '填写原稿', 'purpose': '不在列表返回的原文', 'basis_file_ids': ['private-file']})
                result = forms._project(row, detail=False)
                self.assertEqual(result['mode'], mode or 'ability')
                self.assertNotIn('form', result)
                self.assertNotIn('basis_file_ids', result)
                self.assertNotIn('不在列表返回的原文', str(result))
