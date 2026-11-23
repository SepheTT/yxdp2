"""Offline regression for the exact private-install read grant and run ownership."""
import sqlite3
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from app.api.v1.skills import get_skill_item, get_skill_versions
from app.schemas.auth import CurrentUser
from app.services.skill_access_policy import installed_published_version_id
from app.services import skill_service, skill_resources_service as resources


class EntryAuditPermissionsTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript('''CREATE TABLE skill_versions(
                skill_version_id TEXT, skill_id TEXT, is_published INT, version_label TEXT,
                created_at TEXT DEFAULT '2026-10-13');
            CREATE TABLE skill_installs(installed_skill_id TEXT, installed_version_id TEXT, user_id TEXT, status TEXT, installed_at TEXT);
            INSERT INTO skill_versions (skill_version_id, skill_id, is_published, version_label)
            VALUES ('installed','private',1,'installed'),('other','private',1,'other'),
                   ('draft','private',0,'draft'),('foreign','another',1,'foreign');
            INSERT INTO skill_installs VALUES ('private','installed','installer','active','2026-10-13');''')
        self.skill = {'skill_id': 'private', 'owner_user_id': 'owner', 'updated_by': 'editor', 'visibility_scope': 'user'}
        self.actor = CurrentUser(user_id='installer', role='member', display_name='synthetic', auth_method='test')
        self.grant = patch('app.services.skill_access_policy.fetch_one', side_effect=self.fetch)
        self.grant.start()
        self.addCleanup(self.grant.stop)
        self.addCleanup(self.conn.close)

    def fetch(self, _conn, query, params):
        row = self.conn.execute(query.replace('%s', '?'), params).fetchone()
        return dict(row) if row else None

    def test_install_reads_only_published_pin_and_public_fields(self):
        versions = [{'skill_id': 'private', 'skill_version_id': vid, 'is_published': vid != 'draft',
                     'version_label': vid, 'compiled_dsl': {'private': True}, 'authoring_meta': {'raw': 'private'},
                     'workflow_cards_display_snapshot': {'public': True}} for vid in ('draft', 'other', 'installed')]
        with patch('app.api.v1.skills.get_skill_detail', return_value=self.skill), patch('app.api.v1.skills.list_skill_versions', return_value=versions) as listing:
            result = get_skill_versions('private', conn=self.conn, current_user=self.actor)['data']
        self.assertEqual([v['skill_version_id'] for v in result], ['installed'])
        self.assertNotIn('compiled_dsl', result[0])
        self.assertNotIn('authoring_meta', result[0])
        self.assertEqual(result[0]['workflow_cards_display_snapshot'], {'public': True})
        self.assertEqual(listing.call_args.kwargs['version_id'], 'installed')

    def test_detail_is_projected_from_installed_version(self):
        locked = {**self.skill, 'current_version': 'installed', 'published_version': 'installed', 'agent_product_profile_json': 'private'}
        with patch('app.api.v1.skills.get_skill_detail', side_effect=[self.skill, locked]) as detail:
            result = get_skill_item('private', conn=self.conn, current_user=self.actor)['data']
        self.assertEqual(detail.call_args.kwargs, {'version_id': 'installed'})
        self.assertEqual(result['current_version'], 'installed')
        self.assertNotIn('agent_product_profile_json', result)

    def test_uninstalled_viewer_inactive_draft_missing_and_foreign_pin_denied(self):
        for name, update, role in [
            ('uninstalled', "DELETE FROM skill_installs", 'member'),
            ('inactive', "UPDATE skill_installs SET status='inactive'", 'member'),
            ('draft', "UPDATE skill_installs SET installed_version_id='draft'", 'member'),
            ('missing', "UPDATE skill_installs SET installed_version_id='missing'", 'member'),
            ('foreign', "UPDATE skill_installs SET installed_version_id='foreign'", 'member'),
            ('viewer', '', 'viewer'),
            ('other_user', "UPDATE skill_installs SET user_id='someone-else'", 'member'),
        ]:
            with self.subTest(name=name):
                self.conn.execute('SAVEPOINT scenario')
                if update: self.conn.execute(update)
                actor = CurrentUser(**{**vars(self.actor), 'role': role})
                with patch('app.api.v1.skills.get_skill_detail', return_value=self.skill):
                    for endpoint in (get_skill_item, get_skill_versions):
                        with self.assertRaises(HTTPException) as caught:
                            endpoint('private', conn=self.conn, current_user=actor)
                        self.assertEqual(caught.exception.status_code, 404)
                self.conn.execute('ROLLBACK TO scenario')
                self.conn.execute('RELEASE scenario')

    def test_owner_uses_owner_user_id_before_updated_by(self):
        owner = CurrentUser(**{**vars(self.actor), 'user_id': 'owner'})
        with patch('app.api.v1.skills.get_skill_detail', return_value=self.skill), patch('app.api.v1.skills.list_skill_versions', return_value=[]):
            self.assertEqual(get_skill_versions('private', conn=self.conn, current_user=owner)['data'], [])

    def test_sql_detail_and_versions_do_not_fallback_to_another_version(self):
        calls = []
        def fetch(_conn, query, params):
            calls.append((query, params))
            if 'FROM skills' in query: return dict(self.skill)
            return None
        with patch.object(skill_service, 'fetch_one', side_effect=fetch):
            self.assertIsNone(skill_service.get_skill_detail(self.conn, 'private', version_id='missing'))
        self.assertEqual(calls[-1][1], ('private', 'missing'))
        self.assertIn('sv.is_published = 1', calls[-1][0])
        with patch.object(skill_service, 'fetch_one', return_value={'skill_id': 'private'}), patch.object(skill_service, 'fetch_all', return_value=[]) as listing:
            self.assertEqual(skill_service.list_skill_versions(self.conn, 'private', viewer_user_id='installer', version_id='installed'), [])
        self.assertEqual(listing.call_args.args[-1], ('private', 'installed'))
        self.assertIn('sv.skill_version_id = %s AND sv.is_published = 1', listing.call_args.args[1])

    def test_published_department_version_is_visible_but_not_runnable(self):
        from app.api.v1 import skill_run
        from app.services import rule_asset_service, skill_run_service

        skill = {**self.skill, "department_id": "pharmacy", "status": "published", "skill_scope": "case",
                 "execution_profile": "general_flexible", "published_version": "installed"}
        head = CurrentUser(user_id="head", role="member", display_name="synthetic", auth_method="test",
                           department="pharmacy", is_department_head=True)

        def read_one(conn, query, params):
            return skill if "FROM skills " in query else self.fetch(conn, query, params)

        with (
            patch("app.api.v1.skills.get_skill_detail", return_value=skill),
            patch.object(skill_run_service, "fetch_one", side_effect=read_one),
            patch.object(skill_run_service, "fetch_all", return_value=[]),
            patch.object(rule_asset_service, "list_runtime_rule_collections") as list_rules,
        ):
            self.assertEqual("installed", get_skill_item("private", self.conn, head)["data"]["published_version"])
            self.assertIsNone(skill_run_service.get_run_config_v2(
                self.conn, "private", user_id=head.user_id, version_id="installed",
            ))
            for version, status in (("installed", 403), ("draft", 404)):
                with self.subTest(version=version), self.assertRaises(HTTPException) as denied:
                    skill_run.api_run_rule_collections("private", version, self.conn, head)
                self.assertEqual(status, denied.exception.status_code)
            list_rules.assert_not_called()

    def test_runtime_rule_directory_grants_only_the_installed_private_version(self):
        from app.api.v1 import skill_run
        from app.services import skill_run_service
        from app.services import rule_asset_service

        skill = {**self.skill, "status": "published", "execution_profile": "general_flexible",
                 "skill_scope": "case", "capability_type": "chart_qc", "skill_name": "合成审核"}
        def read_one(conn, query, params):
            if 'FROM skills' in query:
                return skill if params == ('private',) else None
            if 'FROM skill_versions' in query and 'SELECT *' in query:
                row = self.fetch(conn, """SELECT * FROM skill_versions
                    WHERE skill_version_id=%s AND skill_id=%s AND is_published=1""", params)
                if row:
                    row["skill_config_json"] = '{"run_contract":{"needs_rule_selector":true}}'
                return row
            return self.fetch(conn, query, params)

        with (
            patch.object(skill_run_service, "fetch_one", side_effect=read_one),
            patch.object(skill_run_service, "fetch_all", return_value=[
                {"install_user_id": "installer", "installed_version_id": "installed", "pin_version": True},
            ]),
            patch("app.services.published_version_display.published_version_numbers", return_value={}),
            patch.object(rule_asset_service, "list_runtime_rule_collections", return_value=[{"collection_id": "own"}]) as list_rules,
        ):
            config = skill_run_service.get_run_config_v2(
                self.conn, "private", user_id="installer", version_id="installed",
            )
            self.assertTrue(config["can_run"])
            self.assertEqual("installed", config["selected_version_id"])
            self.assertIsNone(skill_run_service.get_run_config_v2(
                self.conn, "private", user_id="installer", version_id="other",
            ))
            response = skill_run.api_run_rule_collections("private", "installed", self.conn, self.actor)
            self.assertEqual([{"collection_id": "own"}], response["data"]["items"])
            with self.assertRaises(HTTPException) as caught:
                skill_run.api_run_rule_collections("private", "other", self.conn, self.actor)
            self.assertEqual(404, caught.exception.status_code)
            list_rules.assert_called_once_with(self.conn, user_id="installer", is_admin=False)

    def test_resources_reject_draft_and_other_version_before_reading_files(self):
        with patch.object(resources, '_load_skill', return_value=self.skill), patch.object(resources, '_exact_file_group') as files:
            for vid in ('draft', 'other', 'foreign'):
                with self.subTest(version=vid), self.assertRaises(resources.SkillResourcesError):
                    resources.get_skill_resources(self.conn, 'private', viewer_user_id='installer', role='member', version_id=vid)
            files.assert_not_called()

    def test_installer_can_read_resource_manifest_but_not_body_or_rules(self):
        installed = {'skill_version_id': 'installed', 'version_label': 'installed', 'is_published': 1}
        self.enterContext(patch.object(resources, 'list_skill_bindings', return_value=[]))
        self.enterContext(patch.object(resources, 'fetch_all', return_value=[]))
        with patch.object(resources, '_load_skill', return_value=self.skill), patch.object(resources, 'fetch_one', return_value=installed), patch.object(resources, '_exact_file_group', return_value={'kind': 'package_file', 'state': 'empty', 'items': []}) as files, patch.object(resources, '_rule_asset_group') as rules:
            result = resources.get_skill_resources(self.conn, 'private', viewer_user_id='installer', role='member')
        self.assertEqual(result['version']['skill_version_id'], 'installed')
        self.assertFalse(files.call_args.kwargs['can_read_content'])
        rules.assert_not_called()

    def test_user_table_summary_projects_actual_owner(self):
        from app.services import table_review_service
        with patch.object(table_review_service, 'authorize', return_value=({'user_id': 'owner'}, {'kind': 'user_table_review/v1'})), patch('app.services.user_table_review.summary', return_value={'status': 'running'}):
            self.assertEqual(table_review_service.summary(self.conn, 'run', user_id='viewer')['owner_user_id'], 'owner')

    def test_batch_summary_projects_actual_owner(self):
        from app.services import batch_check_service as batch
        with patch.object(batch, 'authorized_parent', return_value=({'user_id': 'owner', 'status': 'failed'}, {'wrapper_version_id': 'version', 'inputs': {'encounters': []}})), patch('app.services.patient_record_run_context.load_user', return_value=self.actor), patch.object(batch, 'batch_parent_access', return_value=(True, None)), patch.object(batch.store, 'items', return_value=[]):
            self.assertEqual(batch.summary(self.conn, 'run', user_id='reader')['owner_user_id'], 'owner')
