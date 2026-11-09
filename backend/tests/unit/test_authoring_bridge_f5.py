"""F5: independent sample views and ACL-checked, read-only name provenance."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from app.schemas.authoring_form import PreviewBridgeRequest, SaveBridgeRequest
from app.services import authoring_runtime_bridge as bridge
from app.services.authoring_form_service import AuthoringFormError
from backend.tests.unit.test_authoring_runtime_bridge import checkpoint, confirmation, FIX


class BridgeF5Tests(unittest.TestCase):
    def setUp(self):
        self.a, self.b, self.empty = (str(uuid4()) for _ in range(3))
        self.cp = checkpoint('medication')
        self.caps = FIX['capabilities']()
        self.c = confirmation(self.cp)
        self.c['target'].update(mode='exact_names', exact_names=['名称甲', '名称乙', '共有名称'],
            sample_version_ids=[self.a, self.b])
        self.names = {self.a: ['名称甲', '共有名称'], self.b: ['名称乙', '名称乙', '共有名称'], self.empty: ['另一个名称']}
        self.row = dict(revision=7, generation_json={})
        self.guards = ExitStack()
        self.addCleanup(self.guards.close)
        self.guards.enter_context(patch.object(bridge, '_owned_context', return_value=(self.row, self.cp, self.caps)))
        self.reader = self.guards.enter_context(patch.object(bridge, 'read_sample', side_effect=self.read))
        self.guards.enter_context(patch('app.core.database.fetch_one', side_effect=AssertionError('read-only F5 must not write')))

    def read(self, conn, *, version_id, source, user_id, is_admin, names=None):
        # The actual source-row enumerator applies the global literal filter.
        from app.services.patient_record_snapshots import enumerate_source_rows
        units, details = [], []
        for i, name in enumerate(self.names[version_id]):
            did, uid = 'detail-' + str(i), 'unit-' + str(i)
            details.append(dict(id=did, data_type='SYNTHETIC_ORDER', data_source='synthetic',
                visit_date='2026-01-01', source_order=i, data_json=dict(name=name), decode_status='decoded_object'))
            units.append(dict(unit_id=uid, full_text='合成原文' + str(i),
                source=dict(locator=dict(detail_id=did, manifest_sha256='manifest'))))
        snapshot = dict(manifest=dict(version_id=version_id, parse_run_id='synthetic', snapshot_sha256=version_id),
            units=units, payload=SimpleNamespace(data=details))
        directory = dict(items=[dict(document_id='structure:one', unit_ids=[u['unit_id'] for u in units])])
        loc = dict(path='logic_notes', start=0, end=1, text_hash='a' * 64)
        selection = dict(data_types=source['data_types'], name_field=source['name_field'], source_locator=loc)
        if names is not None:
            selection['exact_names'] = dict(values=names, aliases={}, confirmed=True, source_locator=loc)
        result = enumerate_source_rows(snapshot, directory, dict(selections=[selection]))
        result['sample'] = dict(version_id=version_id, encounter_id='encounter-' + version_id,
            label='样例甲' if version_id == self.a else '样例乙' if version_id == self.b else '空范围样例')
        return result

    def preview(self, vid=None):
        payload = dict(expected_revision=7, confirmation=deepcopy(self.c))
        if vid is not None:
            payload['sample_version_id'] = vid
        return bridge.preview(None, form_draft_id='draft', payload=payload, user_id='owner')

    def saved(self):
        receipts = bridge.validate_samples(None, self.c, self.caps, user_id='owner', is_admin=False)
        self.row['generation_json']['runtime_bridge'] = dict(revision=1, receipts={}, confirmation=deepcopy(self.c),
            checkpoint_hash=bridge.effective_checkpoint_hash(self.cp), samples=receipts)
        self.reader.reset_mock()

    def get(self):
        return bridge.get_bridge(None, form_draft_id='draft', user_id='owner')

    def test_cross_sample_view_keeps_global_confirmation_and_same_name_rows(self):
        before = deepcopy(self.c)
        result = self.preview(self.b)
        self.assertEqual((result['object_count'], result['check_count'], result['item_count']), (3, 2, 6))
        self.assertEqual(sorted(o['name'] for o in result['objects']), ['共有名称', '名称乙', '名称乙'])
        self.assertEqual(result['sample']['version_id'], self.b)
        self.assertEqual(self.c, before)
        self.assertEqual({call.kwargs['version_id'] for call in self.reader.call_args_list}, {self.a, self.b})

    def test_legal_zero_match_view_can_be_independent_of_confirmed_samples(self):
        result = self.preview(self.empty)
        self.assertEqual((result['object_count'], result['item_count'], result['objects']), (0, 0, []))
        self.assertEqual(result['sample']['version_id'], self.empty)
        self.assertEqual(self.c['target']['sample_version_ids'], [self.a, self.b])

    def test_confirmed_sample_without_selected_names_is_a_legal_zero_match(self):
        self.c['target']['exact_names'] = ['名称甲']
        result = self.preview(self.b)
        self.assertEqual((result['object_count'], result['item_count'], result['objects']), (0, 0, []))
        self.assertEqual(self.c['target']['sample_version_ids'], [self.a, self.b])

    def test_global_unknown_name_is_still_rejected_instead_of_becoming_a_zero_match(self):
        self.c['target']['exact_names'].append('未确认的名称')
        with self.assertRaises(AuthoringFormError) as error:
            self.preview(self.b)
        self.assertEqual(error.exception.code, 'bridge_name_not_in_sample')

    def test_all_confirmation_samples_and_the_view_sample_recheck_access(self):
        for denied in (self.a, self.b, self.empty):
            with self.subTest(denied=denied):
                def read(conn, **kwargs):
                    if kwargs['version_id'] == denied:
                        raise HTTPException(404, 'unavailable')
                    return self.read(conn, **kwargs)
                with patch.object(bridge, 'read_sample', side_effect=read), self.assertRaises(HTTPException):
                    self.preview(self.empty)

    def test_multiple_samples_need_explicit_view_but_single_sample_remains_compatible(self):
        with self.assertRaises(AuthoringFormError) as error:
            self.preview()
        self.assertEqual(error.exception.code, 'bridge_preview_sample_required')
        self.c['target'].update(sample_version_ids=[self.a], exact_names=['名称甲'])
        self.assertEqual(self.preview()['object_count'], 1)

    def test_all_mode_preview_ignores_retained_names_without_changing_confirmation(self):
        self.c['target'].update(mode='all', exact_names=['未启用的保留名称'])
        self.assertEqual(self.preview(self.b)['object_count'], 3)
        self.assertEqual(self.c['target']['exact_names'], ['未启用的保留名称'])

    def test_get_projects_every_selected_name_from_all_samples_without_duplicate_reads_or_writes(self):
        self.saved()
        before = deepcopy(self.row)
        result = self.get()
        self.assertTrue(result['confirmation_current'])
        self.assertEqual(result['selected_name_samples'], {'名称甲': [self.a], '名称乙': [self.b], '共有名称': [self.a, self.b]})
        self.assertEqual(len(self.reader.call_args_list), 2)
        self.assertEqual(self.row, before)
        self.assertNotIn('selected_name_samples', result['confirmation'])

    def test_get_omits_revoked_sample_provenance_but_retains_global_choices(self):
        self.saved()
        def read(conn, **kwargs):
            if kwargs['version_id'] == self.b:
                raise HTTPException(404, 'unavailable')
            return self.read(conn, **kwargs)
        with patch.object(bridge, 'read_sample', side_effect=read):
            result = self.get()
        self.assertFalse(result['confirmation_current'])
        self.assertTrue(result['sample_unavailable'])
        self.assertEqual(result['selected_name_samples'], {'名称甲': [self.a], '名称乙': [], '共有名称': [self.a]})
        self.assertEqual([s['version_id'] for s in result['samples']], [self.a])
        self.assertEqual(result['confirmation'], self.c)

    def test_retained_all_mode_names_have_provenance_but_do_not_become_a_filter(self):
        self.c['target']['mode'] = 'all'
        self.saved()
        self.assertEqual(self.get()['selected_name_samples']['名称乙'], [self.b])

    def test_only_verified_literal_names_in_selected_source_establish_provenance(self):
        source = self.caps['sources'][0]
        rows = dict(all_rows=[dict(data_type=typ, verified=verified, raw_fields=dict(name=name))
            for typ, verified, name in [('SYNTHETIC_ORDER', True, '名称甲'), ('SYNTHETIC_ORDER', False, '不可核对'),
                ('SYNTHETIC_RESULT', True, '其他类别'), ('SYNTHETIC_ORDER', True, ' 名称甲 '), ('SYNTHETIC_ORDER', True, ' ')]])
        self.assertEqual(bridge.sample_names(rows, source), {'名称甲', ' 名称甲 '})

    def test_preview_pointer_is_typed_and_provenance_is_not_writable(self):
        parsed = PreviewBridgeRequest.model_validate(dict(expected_revision=7, confirmation=self.c, sample_version_id=self.b))
        self.assertEqual(parsed.model_dump(mode='json')['sample_version_id'], self.b)
        for extra in (dict(sample_version_id='invalid'), dict(selected_name_samples={})):
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                PreviewBridgeRequest.model_validate(dict(expected_revision=7, confirmation=self.c, **extra))
        with self.assertRaises(ValidationError):
            SaveBridgeRequest.model_validate(dict(expected_revision=7, expected_bridge_revision=0, request_id=str(uuid4()),
                confirmation=self.c, selected_name_samples={'名称甲': [self.a]}))
        with self.assertRaises(ValidationError):
            PreviewBridgeRequest.model_validate(dict(expected_revision=7,
                confirmation={**self.c, 'selected_name_samples': {'名称甲': [self.a]}}))

    def test_member_http_schema_passes_view_pointer_and_returns_read_only_name_projection(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.general_authoring import router
        from app.schemas.auth import CurrentUser
        from app.services import authoring_form_service as forms
        self.saved()
        self.row['form_json'] = dict(authoring_questions=dict(schema_version='authoring_questions/v3'))
        app = FastAPI()
        app.include_router(router, prefix='/api/v1')
        app.dependency_overrides[get_db] = lambda: None
        app.dependency_overrides[get_current_user] = lambda: CurrentUser('owner', 'member', 'synthetic', 'synthetic', 'standard')
        path = '/api/v1/general-authoring/forms/' + str(uuid4()) + '/bridge'
        before = deepcopy(self.row)
        with patch.object(forms, '_owned', return_value=self.row), TestClient(app) as client:
            response = client.post(path + '/preview', json=dict(expected_revision=7, confirmation=self.c, sample_version_id=self.empty))
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['data']['object_count'], 0)
            response = client.get(path)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['data']['selected_name_samples']['共有名称'], [self.a, self.b])
            invalid = client.post(path + '/preview', json=dict(expected_revision=7, confirmation=self.c, sample_version_id='invalid'))
            self.assertEqual(invalid.status_code, 422, invalid.text)
        self.assertEqual(self.row, before)
