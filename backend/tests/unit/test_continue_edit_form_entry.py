"""Editor routing is version-scoped, independent of input/category labels."""
from tests.support import test_env  # noqa: F401

import json
import unittest
from unittest.mock import patch

from app.services.capability_library_service import derive_editor_contract


class ContinueEditFormEntryTests(unittest.TestCase):
    def contract(self, *, meta=None, skill=None, version=None, owner=True, role='admin'):
        row = dict(skill_id='s', execution_profile='general_flexible', skill_scope='case', skill_category='record')
        row.update(skill or {})
        v = dict(skill_version_id='v', runtime_adapter='prompt', authoring_meta_json=json.dumps(meta or {}))
        v.update(version or {})
        return derive_editor_contract(row, ability_kind='skill', editable_version=v, can_manage=owner, role=role)

    def test_old_form_versions_run_but_are_not_edited_in_a_form(self):
        # Retirement batch 3: only versions made in 新建技能 reopen; old-way versions say so.
        for processing in ['material', 'encounter', 'table']:
            for published in [0, 1]:
                with self.subTest(processing=processing, published=published):
                    result = self.contract(meta={'schema_version': 'general_authoring_apply_v1',
                        'form_source': {'form_draft_id': 'form-one', 'source_revision': 0, 'processing': processing}},
                        version={'is_published': published})
                    self.assertEqual(result, {'editor_kind': 'none', 'editor_url': None,
                                              'blocked_reason': 'legacy_authoring_read_only'})

    def test_workspace_versions_reopen_in_new_authoring(self):
        result = self.contract(meta={'schema_version': 'general_authoring_apply_v1',
            'form_source': {'form_draft_id': 'source', 'source_revision': 0, 'workspace_root_id': 'root'}})
        self.assertEqual(result['editor_kind'], 'form')
        self.assertEqual(result['editor_url'], '/skill-studio/create?skill_id=s&version_id=v')
        row = dict(skill_id='s', execution_profile='general_flexible')
        version = dict(skill_version_id='v', is_published=1, authoring_meta={'schema_version': 'general_authoring_apply_v1',
            'form_source': {'form_draft_id': 'f', 'source_revision': 0, 'workspace_root_id': 'root'}})
        result = derive_editor_contract(row, ability_kind='skill', editable_version=None, runnable_version=version,
                                        can_manage=True, role='member')
        self.assertEqual(result['editor_kind'], 'form')

    def test_imported_general_version_body_is_read_only(self):
        # A general version without form provenance is an imported body: change it by importing a new package.
        for role in ('admin', 'member'):
            self.assertEqual(self.contract(role=role)['blocked_reason'], 'imported_read_only')
            self.assertIsNone(self.contract(role=role)['editor_url'])

    def test_non_general_or_workflow_runtime_never_uses_the_preserved_form(self):
        self.assertEqual(self.contract(skill={'execution_profile': 'medical_strict'})['editor_kind'], 'none')
        self.assertEqual(self.contract(version={'runtime_mode': 'workflow'})['editor_kind'], 'none')

    def test_retired_clinical_metadata_has_no_online_editor(self):
        for adapter in ['clinical_case', 'clinical_event', 'clinical_table_batch']:
            result = self.contract(skill={'execution_profile': 'medical_strict'}, version={'runtime_adapter': adapter})
            self.assertEqual(result['editor_kind'], 'none')
            self.assertIsNone(result['editor_url'])
            self.assertEqual(result['blocked_reason'], 'non_form_authoring_unsupported')

    def test_form_never_offered_to_nonadmin_nonowner(self):
        result = self.contract(owner=False, role='member', meta={'schema_version': 'general_authoring_apply_v1',
            'form_source': {'form_draft_id': 'f'}})
        self.assertIsNone(result['editor_url'])

    def test_managed_content_explains_source_environment_edit(self):
        result = self.contract(skill={'content_edit_managed': True})
        self.assertIsNone(result['editor_url'])
        self.assertEqual(result['blocked_reason'], 'content_release_managed')

    def test_workflow_keeps_canvas(self):
        result = derive_editor_contract({'skill_id': 's'}, ability_kind='workflow',
            editable_version={'skill_version_id': 'v', 'compiled_dsl': {'format': 'general_workflow_v2', 'nodes': [], 'edges': []}},
            can_manage=True, role='member')
        self.assertEqual(result['editor_kind'], 'workflow_v2')


if __name__ == '__main__':
    unittest.main()
