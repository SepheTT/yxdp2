"""PR5 exact resource selection and API forwarding. Offline, no runtime mutation."""
from tests.support.node_test_result import assert_node_tests_passed
from tests.support import test_env  # noqa: F401
from dataclasses import replace
from pathlib import Path
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1 import skills, skill_runs
from app.schemas.auth import CurrentUser
from app.core.config import get_settings
from app.services import skill_resources_service as resources, skill_snapshot_service as snapshots
from app.services.skill_run_router_service import list_skill_runs
from tests.unit import test_content_release_general_export as fixtures


class AbilityDetailsTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.skill, self.version = fixtures.rows('deep_agent')
        self.skill.update(owner_user_id='owner', updated_by='owner', visibility_scope='shared')
        self.version.update(package_id='mutable', is_published=True, bundle_root_path=self.temp + '/live')
        settings = replace(get_settings(), storage_root=Path(self.temp))
        self.enterContext(patch.object(snapshots, 'get_settings', return_value=settings))
        self.directory = fixtures.snapshot(Path(self.temp), self.skill, self.version,
            {'SKILL.md': b'published original\r\n', 'assets/binary.md': b'UTF-8\x00container', 'assets/sample.docx': b'PK\x00'})
        self.enterContext(patch.object(resources, '_load_skill', return_value=self.skill))
        self.enterContext(patch.object(resources, 'fetch_one', return_value=self.version))
        self.enterContext(patch.object(resources, 'fetch_all', return_value=[]))
        self.enterContext(patch.object(resources, 'list_skill_bindings', return_value=[]))
        self.package = self.enterContext(patch.object(resources, 'get_skill_package', side_effect=AssertionError('published never reads mutable package')))

    def read(self, **kwargs):
        return resources.get_skill_resources(None, self.skill['skill_id'], version_id=self.version['skill_version_id'],
            viewer_user_id=kwargs.pop('user', 'owner'), role=kwargs.pop('role', 'member'), **kwargs)

    def test_snapshot_original_and_binary_manifest_only(self):
        group = self.read()['groups'][1]
        items = {f['path']: f for f in group['items']}
        self.assertEqual(items['SKILL.md']['content'], 'published original\r\n')
        self.assertIsNone(items['assets/binary.md']['content'])
        self.assertIsNone(items['assets/sample.docx']['content'])
        self.package.assert_not_called()

    def test_historical_snapshot_even_after_current_pointer_moves(self):
        self.version['is_published'] = False
        self.assertEqual(self.read()['groups'][1]['items'][0]['path'], 'SKILL.md')
        self.package.assert_not_called()

    def test_nonowner_summary_does_not_read_any_content(self):
        read_bytes = Path.read_bytes
        def manifest_only(path):
            if 'bundle' in path.parts: raise AssertionError('nonowner content read')
            return read_bytes(path)
        with patch.object(Path, 'read_bytes', manifest_only):
            group = self.read(user='other')['groups'][1]
        self.assertTrue(group['items'])
        self.assertTrue(all(item['content'] is None for item in group['items']))

    def test_missing_published_or_historical_snapshot_never_falls_back(self):
        with patch.object(snapshots, 'get_version_snapshot', return_value=None):
            for current in (True, False):
                self.version.update(is_published=current, snapshot_digest='old')
                self.assertEqual(self.read()['groups'][1]['reason_code'], 'snapshot_missing')
        self.package.assert_not_called()

    def test_foreign_version_rejected_before_file_read(self):
        with patch.object(resources, 'fetch_one', return_value=None), patch.object(snapshots, 'get_version_snapshot') as reader:
            with self.assertRaisesRegex(resources.SkillResourcesError, 'skill_version_not_found'): self.read()
            reader.assert_not_called()

    def test_exact_draft_enforces_existing_package_acl(self):
        self.version.update(is_published=False, snapshot_digest=None)
        with patch.object(snapshots, 'get_version_snapshot', return_value=None), patch.object(resources, 'get_skill_package', return_value=None):
            self.assertEqual(self.read()['groups'][1]['reason_code'], 'package_not_visible')

    def test_filters_present_in_both_count_and_page_sql_preserving_acl(self):
        conn = MagicMock()
        conn.execute.return_value.fetchall.return_value = []  # No workspace material or bound record candidates.
        with patch('app.services.skill_run_router_service.fetch_one', return_value={'total': 0}) as count, patch('app.services.skill_run_router_service.fetch_all', return_value=[]) as page:
            list_skill_runs(conn, skill_id='s', skill_version_id='v', page=3, page_size=10,
                           user_id='other', role='member', department=None, is_department_head=False)
        material_query_params = [call.args[1] for call in conn.execute.call_args_list
                                 if 'workspace_material' in call.args[0]]
        self.assertEqual(material_query_params, [('other', False, '_workspace_material_binding')])
        # The page is the first list query; the ones after it only fill the filter choices.
        for call in (count.call_args, page.call_args_list[0]):
            self.assertRegex(call.args[1], r'gr\.skill_id\s*=\s*%s')
            self.assertRegex(call.args[1], r'gr\.skill_version_id\s*=\s*%s')
            self.assertIn('encounter_run_bindings', call.args[1]); self.assertIn('gr.user_id = %s', call.args[1])
            self.assertIn('e.uploaded_by = %s', call.args[1])
            self.assertIn('v.uploaded_by = %s', call.args[1])
            self.assertIn('record_owner.department=record_reader.department', call.args[1])
            self.assertIn("record_reader.department<>''", call.args[1])
            self.assertIn('s', call.args[2]); self.assertIn('v', call.args[2])
        self.assertEqual(page.call_args_list[0].args[2][-2:], (10, 20))

    def test_resources_api_optional_version_and_404(self):
        app = FastAPI(); app.include_router(skills.router)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser('owner', 'member', 'Owner', 'test', 'standard')
        app.dependency_overrides[get_db] = lambda: None
        client = TestClient(app)
        with patch.object(skills, 'get_skill_detail', return_value=self.skill):
            with patch.object(skills, 'get_skill_resources', return_value={'groups': []}) as service:
                self.assertEqual(client.get('/skills/s/resources?version_id=v').status_code, 200)
                self.assertEqual(service.call_args.kwargs['version_id'], 'v')
                self.assertEqual(client.get('/skills/s/resources').status_code, 200)
                self.assertIsNone(service.call_args.kwargs['version_id'])
            with patch.object(skills, 'get_skill_resources', side_effect=resources.SkillResourcesError('skill_version_not_found')):
                self.assertEqual(client.get('/skills/s/resources?version_id=foreign').status_code, 404)
            app.dependency_overrides[get_current_user] = lambda: CurrentUser('other', 'member', 'Reader', 'test', 'standard')
            with patch.object(skills, 'get_skill_resources') as service:
                self.assertEqual(client.get('/skills/s/resources?version_id=v').status_code, 403)
                service.assert_not_called()

    def test_public_package_endpoints_do_not_pass_system_visibility_for_members(self):
        app = FastAPI(); app.include_router(skills.router)
        app.dependency_overrides[get_db] = lambda: None
        client = TestClient(app)
        for role in ('member', 'admin'):
            app.dependency_overrides[get_current_user] = lambda: CurrentUser('tester', role, 'Reader', 'test', 'standard')
            for suffix, method in (('', 'get_skill_package'), ('/files', 'list_skill_package_files'),
                                   ('/files/content?path=SKILL.md', 'read_skill_package_file')):
                with patch.object(skills, method, return_value={'items':[]}) as service:
                    self.assertEqual(client.get('/skills/packages/example' + suffix).status_code, 200)
                    self.assertIs(service.call_args.kwargs['include_system'], role == 'admin')

    def test_run_api_forwards_filters_and_viewer_identity(self):
        app = FastAPI(); app.include_router(skill_runs.router)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser('viewer', 'viewer', 'Viewer', 'test', 'standard')
        app.dependency_overrides[get_db] = lambda: None
        with patch.object(skill_runs, 'list_skill_runs', return_value={'items': [], 'total': 0}) as service:
            self.assertEqual(TestClient(app).get('/skill-runs?skill_id=s&skill_version_id=v&page=2').status_code, 200)
            self.assertEqual(service.call_args.kwargs['skill_id'], 's'); self.assertEqual(service.call_args.kwargs['skill_version_id'], 'v')
            self.assertEqual(service.call_args.kwargs['user_id'], 'viewer'); self.assertEqual(service.call_args.kwargs['page'], 2)


class AbilityDetailsFrontendTests(unittest.TestCase):
    def test_details_and_entry_dom(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        result = subprocess.run([str(deps / '.bin/tsx'), '--test-reporter=spec', 'src/components/skills/SkillDetailPage.dom.test.tsx'],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=60)
        assert_node_tests_passed(self, result)
