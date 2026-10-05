"""Confirm -> validate -> commit, with real catalog projections and fake generation."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import replace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from app.core.config import get_settings
from app.services import general_authoring_session_service as sessions
from app.services import runtime_capability_catalog_service as catalogs
from app.services.skill_brief import make_brief, choice_errors
from tests.unit.test_general_authoring_session import _store, _seed_session
from tests.unit.test_general_authoring_material_templates import template_draft


class BriefRouteCatalogViewTests(TestCase):
    def setUp(self):
        settings = replace(get_settings(), feature_general_engine=True, deep_agent_tool_runtime_enabled=True)
        resources = {'documents': [{'id': 'unselected', 'display_name': '未绑定资料', 'ready': True}],
                     'collections': [], 'capabilities': []}
        with patch.object(catalogs, 'get_settings', return_value=settings), \
             patch.object(catalogs, 'fetch_one', return_value={'role': 'admin', 'is_active': True}), \
             patch('app.services.general_workflow_v2_studio_projection.read_workflow_v2_resource_definitions', return_value=resources), \
             patch('app.services.managed_external_connection_service.build_operation_catalog', return_value={'connections': []}):
            self.full = catalogs.build_runtime_capability_catalog(MagicMock(), user_id='u1', role='admin')
            self.lean = catalogs.build_runtime_capability_catalog(MagicMock(), user_id='u1', role='admin', include_resources=False)
        self.store = _store()
        session = _seed_session(self.store)
        self.brief = make_brief('围手术期抗菌药预防用药：核对给药时机；缺少依据时待人工核对。',
            dict(object='single', source='records', result='report', multiple_steps=False,
                 template_variant='medication_review', operation=None), self.full)
        self.assertEqual(self.brief['platform_gaps'], [])
        self.store._session_update(user_id='u1', session_id='gas_test',
            mutate=lambda s: {**s, 'brief': deepcopy(self.brief), 'brief_phase': 'review'})
        self.provenance = session['authoring_model_provenance']
        self.candidate = template_draft()
        self.assertEqual(choice_errors(self.brief, self.candidate), [])

    def confirm(self, *, drift=None):
        current = deepcopy(self.full)

        def build_catalog(*args, include_resources=True, **kwargs):
            return deepcopy(current if include_resources else self.lean)

        def generate(*args, **kwargs):
            if drift:
                drift(current)
            return deepcopy(self.candidate), '已生成草稿', []

        with patch.object(catalogs, 'build_runtime_capability_catalog', side_effect=build_catalog), \
             patch.object(sessions, '_assert_route_stable', return_value=MagicMock()), \
             patch.object(sessions, 'route_provenance', return_value=self.provenance), \
             patch.object(sessions, '_run_skill_turn', side_effect=generate) as model:
            result = sessions.confirm_brief(None, session_id='gas_test',
                payload=dict(expected_revision=0, expected_brief_revision=1,
                             content_hash=self.brief['content_hash'], turn_id='brief_route_test'),
                user_id='u1', is_admin=True, store=self.store, llm_client=MagicMock())
        model.assert_called_once()
        return result

    def test_resource_and_session_views_do_not_invalidate_confirmed_medication_route(self):
        narrowed = catalogs.catalog_for_authoring_session(self.lean, {'resources': [], 'collections': []})
        other = make_brief(self.brief['raw_text'], self.brief['choices'], narrowed)
        self.assertNotEqual(self.brief['route']['catalog_revision'], other['route']['catalog_revision'])
        for field in ('object_type', 'exact_entry_refs', 'binding_refs'):
            self.assertEqual(self.brief['route'][field], other['route'][field])
        self.assertEqual(catalogs.validate_catalog_selection(self.candidate, narrowed), [])
        result = self.confirm()
        self.assertEqual(result['active_turn']['state'], 'succeeded')
        self.assertEqual(result['revision'], 1)
        self.assertEqual(result['validation']['blocking'], [])
        self.assertIn(self.brief['raw_text'], result['current']['skill_spec']['system_prompt'])
        self.assertEqual(result['coverage']['structural_check'], 'passed')

    def test_real_catalog_changes_during_generation_block_and_publish_specific_reasons(self):
        def remove_template(cat):
            cat['templates'] = []
            cat['entries'] = [e for e in cat['entries'] if e['id'] != 'template.check_one_record']

        def version_template(cat):
            for t in cat['templates']:
                if t['variant'] == 'medication_review':
                    t['catalog_entry_ref']['version'] = 2
            for e in cat['entries']:
                if e['id'] == 'template.check_one_record' and e.get('variant') == 'medication_review':
                    e['version'] = 2

        def disable_binding(cat):
            for e in cat['entries']:
                if e['id'] == 'input.encounter':
                    for b in e['bindings']:
                        if 'input_schema.fields' in b['selectable_as']:
                            b['availability']['available'] = False

        cases = [(remove_template, 'brief_template_unavailable', '样板'),
                 (version_template, 'brief_template_version_changed', '版本'),
                 (disable_binding, 'brief_binding_unavailable', '输入'),
                 (lambda cat: cat.update(catalog_revision='actual-new-revision'), 'brief_route_changed', '目录')]
        for drift, code, text in cases:
            with self.subTest(code=code):
                self.setUp()
                result = self.confirm(drift=drift)
                self.assertEqual(result['active_turn']['state'], 'failed')
                self.assertIsNone(result['current'])
                self.assertEqual(result['revision'], 0)
                published = {b['code']: b['message'] for b in result['validation']['blocking']}
                self.assertIn(code, published)
                self.assertIn(text, published[code])
