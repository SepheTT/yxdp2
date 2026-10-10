"""Walkthrough read projections: exact publication time and unnamed summaries."""
from tests.support import test_env  # noqa: F401
from datetime import datetime, timezone
import json
from pathlib import Path
import os
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from app.services import skill_service, skill_snapshot_service, authoring_form_service


class AuthoringWalkthroughProjectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        p = patch.object(skill_snapshot_service, '_snapshot_root', return_value=self.root)
        p.start(); self.addCleanup(p.stop)

    def row(self, version='one'):
        return dict(skill_id='child', skill_version_id=version, version_label=version,
            skill_name='已发布能力', skill_status='published', execution_profile='general_flexible',
            runtime_mode='prompt', is_published=1, snapshot_path=str(self.root / 'child' / version),
            input_schema_json='{}', output_schema_json='{}', rule_templates_json='[]',
            risk_mapping_rules_json='[]', compiled_dsl_json='{}', validation_messages_json='[]')

    def manifest(self, version='one', **changes):
        path = self.root / 'child' / version / 'manifest.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(skill_id='child', version_id=version,
            published_at='2026-10-01T10:00:00+00:00') | changes), encoding='utf-8')
        return path

    def test_versions_list_projects_each_exact_snapshot_timestamp(self):
        self.manifest(); self.manifest('two', published_at='2026-10-08T10:00:00+00:00')
        with patch.object(skill_service, 'fetch_one', return_value={'skill_id': 'child'}), \
                patch.object(skill_service, 'fetch_all', return_value=[self.row(), self.row('two')]):
            rows = skill_service.list_skill_versions(None, 'child', is_admin=True)
        self.assertEqual([r['published_at'] for r in rows],
            ['2026-10-01T10:00:00+00:00', '2026-10-08T10:00:00+00:00'])

    def test_missing_historical_snapshot_does_not_invent_publication_from_creation(self):
        row = self.row(); row['created_at'] = '2020-01-01'; row['updated_at'] = '2026-10-10'
        self.assertIsNone(skill_service._hydrate_version(row)['published_at'])
        row['snapshot_path'] = None
        self.assertIsNone(skill_service._hydrate_version(row)['published_at'])

    def test_wrong_version_or_missing_timestamp_is_unknown(self):
        for changes in ({'version_id': 'another'}, {'skill_id': 'another'}, {'published_at': None}, {'published_at': ''}):
            self.manifest(**changes)
            self.assertIsNone(skill_service._hydrate_version(self.row())['published_at'])

    def test_unreadable_manifest_does_not_break_version_list(self):
        self.manifest().write_text('not json', encoding='utf-8')
        self.assertIsNone(skill_service._hydrate_version(self.row())['published_at'])

    def test_blank_and_legacy_form_names_preserve_display_and_data(self):
        for mode, expected in [('ability', '未命名能力'), ('workflow', '未命名流程')]:
            for name in ['', expected, '走查名称']:
                row = dict(form_draft_id='form', schema_version='authoring_form_v1', revision=0,
                    state='editing', form_json=dict(mode=mode, name=name),
                    created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc))
                result = authoring_form_service._project(row, detail=False)
                self.assertEqual(result['name'], name or expected)
                self.assertEqual(row['form_json']['name'], name)


class AuthoringWalkthroughFrontendTests(unittest.TestCase):
    def test_handling_model_and_professional_input_projection_zero_skips(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        for name in ('src/components/skill-studio/authoring-v3/workflow-cards/workflow-form-model.test.ts',
                     'src/components/skill-editor/useSkillEditorState.workflow-input.test.ts'):
            with self.subTest(name=name):
                result = subprocess.run([str(deps / '.bin/tsx'), name], cwd=frontend,
                    env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                counts = dict(re.findall(r'ℹ (tests|pass|fail|skipped) (\d+)', result.stdout))
                self.assertGreater(int(counts.get('tests', '0')), 0, result.stdout)
                self.assertEqual(counts.get('pass'), counts['tests'], result.stdout)
                self.assertEqual(counts.get('fail'), '0', result.stdout)
                self.assertEqual(counts.get('skipped'), '0', result.stdout)


if __name__ == '__main__':
    unittest.main()
