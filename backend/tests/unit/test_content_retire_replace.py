"""Content target decisions and atomic lifecycle changes, no services or models."""
from contextlib import ExitStack
import json
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from app.services.seed_skill_policy import SeedPolicy

from app.services import content_deployment_service as service
from app.services import skill_lifecycle_service as lifecycle
from app.services.content_release_contract import ContentReleaseError


def item(key='skill:new', kind='skill', skill_id='new'):
    return dict(asset_key=key, asset_type=kind,
                family='general_skill' if kind == 'skill' else 'general_workflow_v2',
                content_hash='hash', required=True, status='validated',
                target_refs_json=json.dumps(dict(skill_id=skill_id, skill_version_id='new-v', unchanged=True)))


def managed(key='skill:old', kind='skill', skill_id='old', **refs):
    return dict(asset_key=key, asset_type=kind, target_environment_key='target',
                target_refs_json=json.dumps(dict(skill_id=skill_id, **refs)))


class TargetDecisionTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack(); self.addCleanup(self.stack.close)
        self.items = [item()]
        self.removals = [managed()]
        self.row = dict(import_id='dep', target_environment_key='target', result_json='{}')
        self.stack.enter_context(patch.object(service, '_plan_items', side_effect=lambda *a: self.items))
        self.blockers = []
        self.stack.enter_context(patch.object(service, '_removal_blockers', side_effect=lambda *a, **kw: (self.removals, self.blockers)))
        self.candidates = [dict(skill_id='old', asset_type='skill')]
        self.stack.enter_context(patch.object(service, '_replacement_candidates', side_effect=lambda *a: self.candidates))
        self.managed_rows = self.removals.copy()
        self.stack.enter_context(patch.object(service, 'fetch_all', side_effect=lambda *a: self.managed_rows))
        self.stack.enter_context(patch.object(service, 'fetch_one', return_value=dict(skill_id='old')))

    def check(self, confirmed=None, replacements=None):
        return service._check_target_decisions(MagicMock(), self.row,
            confirmed_removals=confirmed, replacements=replacements)

    def code(self, expected, confirmed=None, replacements=None):
        with self.assertRaises(ContentReleaseError) as caught:
            self.check(confirmed, replacements)
        self.assertEqual(caught.exception.code, expected)

    def test_unconfirmed_rejected(self):
        self.code('managed_asset_removal_confirmation_required')

    def test_confirmation_must_be_exact_including_no_duplicates(self):
        for keys in (['wrong'], ['skill:old', 'extra'], ['skill:old', 'skill:old']):
            self.code('managed_asset_removal_confirmation_mismatch', keys)
        self.removals = []
        self.code('managed_asset_removal_confirmation_mismatch', ['skill:old'])

    def test_blockers_are_not_overridden_by_confirmation(self):
        self.blockers = [dict(code='reused_asset_removal_blocked', asset_key='skill:old')]
        self.code('managed_asset_removal_blocked', ['skill:old'])

    def test_confirmed_managed_replacement(self):
        decisions, removed, plan = self.check(['skill:old'], {'skill:new':'old'})
        self.assertEqual(decisions['confirmed_removals'], ['skill:old'])
        self.assertEqual(len(removed), 1)
        self.assertEqual(plan, [dict(asset_key='skill:new', old_skill_id='old', new_skill_id='new')])

    def test_unmanaged_replacement_needs_no_removal(self):
        self.removals = []; self.managed_rows = []
        self.assertEqual(self.check([], {'skill:new':'old'})[2][0]['old_skill_id'], 'old')

    def test_managed_target_cannot_escape_confirmed_set(self):
        self.removals = []
        self.code('content_replacement_managed_removal_required', [], {'skill:new':'old'})
        self.removals = [managed()]
        self.managed_rows = [managed()]
        # Build cross-environment row explicitly (the target is an asset field).
        self.managed_rows[0]['target_environment_key'] = 'elsewhere'
        self.code('content_replacement_managed_removal_required', ['skill:old'], {'skill:new':'old'})

    def test_invalid_source_missing_archived_or_wrong_type_rejected(self):
        for mapping in ({'kb:doc':'old'}, {'skill:new':'missing'}, {'skill:new':'new'}):
            self.code('content_replacement_target_invalid', ['skill:old'], mapping)
        self.candidates = [dict(skill_id='old', asset_type='workflow')]
        self.code('content_replacement_target_invalid', ['skill:old'], {'skill:new':'old'})
        self.candidates = []
        self.code('content_replacement_target_invalid', ['skill:old'], {'skill:new':'old'})

    def test_duplicate_replacement_rejected(self):
        self.items.append(item('skill:second', skill_id='second'))
        self.code('content_replacement_target_duplicate', ['skill:old'], {'skill:new':'old','skill:second':'old'})

    def test_workflow_replaces_workflow(self):
        self.items = [item(kind='workflow')]
        self.candidates[0]['asset_type'] = 'workflow'
        self.assertEqual(len(self.check(['skill:old'], {'skill:new':'old'})[2]), 1)

    def test_saved_decisions_survive_reload_and_empty_is_explicit(self):
        self.row['result_json'] = json.dumps(dict(target_decisions=dict(confirmed_removals=['skill:old'], replacements={'skill:new':'old'})))
        self.assertEqual(len(self.check()[2]), 1)
        self.assertEqual(self.check(['skill:old'], {})[2], [])
        self.code('managed_asset_removal_confirmation_required', [])

    def test_activation_rechecks_changed_removal_set_before_publication_rollback(self):
        self.row.update(status='ready_to_activate')
        with patch.object(service, '_load_deployment', return_value=self.row), patch.object(service, '_rollback_general_publications') as rollback:
            with self.assertRaises(ContentReleaseError):
                service.activate_content_deployment(MagicMock(), 'dep')
        rollback.assert_not_called()

    def test_changed_confirmation_returns_latest_list_and_blockers_even_when_empty(self):
        for removals, confirmed in (([managed('skill:changed')], ['skill:old']), ([], ['skill:old']), ([managed()], [])):
            self.removals = removals
            with self.assertRaises(ContentReleaseError) as caught:
                self.check(confirmed, {})
            payload = caught.exception.as_dict()
            self.assertEqual([r['asset_key'] for r in payload['removals']], [r['asset_key'] for r in removals])

    def test_projection_distinguishes_legacy_missing_list_from_checked_empty_list(self):
        for result, expected in (({}, None), ({'removals':[]}, [])):
            with patch.object(service, '_items', return_value=[]):
                projected = service._project_deployment(None, {**self.row, 'result_json':json.dumps(result)})
            self.assertEqual(projected['removals'], expected)

    def test_second_activation_check_mismatch_keeps_prepared_publications_and_latest_payload(self):
        self.row['status'] = 'ready_to_activate'
        latest = [dict(asset_key='skill:changed', label='Changed', blockers=[])]
        error = ContentReleaseError('managed_asset_removal_confirmation_mismatch', category='remediation_required', removals=latest)
        with patch.object(service, '_load_deployment', return_value=self.row), \
             patch.object(service, '_items', return_value=[item()]), \
             patch.object(service, '_check_target_decisions'), \
             patch.object(service, '_assert_general_maintenance'), patch.object(service, '_assert_general_inactive'), \
             patch.object(service, '_activate_content_deployment', side_effect=error), \
             patch.object(service, '_rollback_general_publications') as rollback:
            with self.assertRaises(ContentReleaseError) as caught:
                service.activate_content_deployment(MagicMock(), 'dep')
        self.assertEqual(caught.exception.as_dict()['removals'], latest)
        rollback.assert_not_called()

    def test_no_removal_no_replacement_unchanged(self):
        self.removals = []
        self.assertEqual(self.check()[0], dict(confirmed_removals=[], retained_removals=[], replacements={}))


class RemovalSafetyTests(unittest.TestCase):
    def test_joint_retirement_is_allowed_but_external_consumer_blocks(self):
        rows = [managed(), managed('skill:flow', 'workflow', 'flow')]
        for external in (False, True):
            def fetch(conn, sql, params=None):
                if 'content_managed_assets' in sql: return rows
                return [dict(skill_id='flow', skill_code='flow')] + ([dict(skill_id='external', skill_code='external')] if external else [])
            with patch.object(service, 'fetch_all', side_effect=fetch), patch.object(service, 'fetch_one', return_value={'skill_code':'ordinary'}):
                removals, blockers = service._removal_blockers(None, target_environment_key='target', desired_items=[item()])
            self.assertEqual(len(removals), 2)
            self.assertEqual(bool(blockers), external)
            if external: self.assertEqual(blockers[0]['consumer_keys'], ['external（external）'])

    def test_reused_knowledge_detaches_but_required_skill_is_protected(self):
        rows = [managed('kb:doc', 'knowledge', reused=True), managed()]
        with patch.object(service, 'fetch_all', side_effect=lambda conn, sql, params=(): rows if 'content_managed_assets' in sql else []), patch.object(service, 'fetch_one', return_value={'skill_code':'system_fixture'}), patch('app.services.seed_skill_policy.seed_policy', return_value=SeedPolicy(runtime_references=('fixture',))):
            _, blockers = service._removal_blockers(None, target_environment_key='target', desired_items=[])
        self.assertEqual({b['code'] for b in blockers}, {'required_skill_removal_blocked'})

    def test_candidates_exclude_package_archived_and_required_and_classify_by_runtime(self):
        rows = [dict(skill_id='old', skill_code='old', skill_name='Old', status='published', runtime_mode='workflow'),
                dict(skill_id='new', skill_code='new', skill_name='New', status='published', runtime_mode='default'),
                dict(skill_id='system', skill_code='platform_default_agent_chat', skill_name='System', status='published', runtime_mode='default')]
        with patch.object(service, 'fetch_all', return_value=rows) as fetch, patch('app.services.seed_skill_policy.seed_policy', side_effect=lambda code: SeedPolicy(runtime_references=('fixture',)) if code == 'platform_default_agent_chat' else None):
            candidates = service._replacement_candidates(None, [item()])
        self.assertEqual(candidates, [dict(skill_id='old', label='Old', status='published', asset_type='workflow')])
        self.assertIn("s.status IN ('published','draft')", fetch.call_args.args[1])


class InstallAndPreflightTests(unittest.TestCase):
    def test_install_checks_confirmation_before_acquiring_fence(self):
        row = dict(import_id='dep', target_environment_key='target', status='preflight_passed', result_json='{}')
        conn = MagicMock()
        with patch.object(service, '_load_deployment', return_value=row), patch.object(service, 'fetch_one', return_value=None), \
             patch.object(service, '_plan_items', return_value=[item()]), \
             patch.object(service, '_removal_blockers', return_value=([managed()], [])), \
             patch.object(service, '_acquire_content_write_fence') as fence:
            with self.assertRaisesRegex(ContentReleaseError, 'confirmation_required'):
                service.install_content_deployment(conn, 'dep', maintenance_confirmed=True)
        fence.assert_not_called(); conn.execute.assert_not_called(); conn.commit.assert_not_called()

    def test_install_persists_confirmed_target_decisions(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            archive = Path(directory) / 'archive.zip'; archive.write_bytes(b'fixture')
            row = dict(import_id='dep', target_environment_key='target', status='preflight_passed',
                       result_json='{}', archive_path=str(archive), manifest_hash='hash')
            for name, value in {
                '_load_deployment':row, 'fetch_one':None, '_plan_items':[item()],
                '_removal_blockers':([managed()], []), '_replacement_candidates':[dict(skill_id='old',asset_type='skill')],
                'fetch_all':[], '_items':[], '_acquire_content_write_fence':None,
                'extract_validated_content_archive':None, '_read_json_file':{'manifest_hash':'hash'},
                'get_content_deployment':{'status':'validation_required'},
            }.items(): stack.enter_context(patch.object(service, name, return_value=value))
            conn = MagicMock(); conn.execute.return_value.rowcount = 1
            result = service.install_content_deployment(conn, 'dep', maintenance_confirmed=True,
                        confirmed_removals=['skill:old'], replacements={'skill:new':'old'})
            self.assertEqual(result['status'], 'validation_required')
            persisted = json.loads(next(call.args[1][3] for call in conn.execute.call_args_list if "SET status='installing'" in call.args[0]))
            self.assertEqual(persisted['target_decisions'], dict(confirmed_removals=['skill:old'], retained_removals=[], replacements={'skill:new':'old'}))

    def preflight(self, directory, *, current=None, base=None, removed=None, blocked=None):
        row = dict(import_id='dep', target_environment_key='target', status='uploaded', result_json='{}',
                   archive_path=directory, package_hash='archive', manifest_hash='manifest')
        manifest = dict(manifest_hash='manifest', target_environment_key='target', assets=[],
                        target_requirements=dict(git_commit_sha='build',schema_capabilities=[]), based_on=base)
        conn = MagicMock()
        with ExitStack() as stack:
            for name, value in {
                '_load_deployment':row, 'fetch_one':current, '_items':[], '_plan_items':[],
                'validate_content_archive':SimpleNamespace(manifest=manifest, archive_sha256='archive',expanded_bytes=0,archive_bytes=0),
                'get_settings':SimpleNamespace(content_environment_key='target',storage_root=directory),
                'current_build_git_commit':'build', 'manifest_hash':'manifest', '_check_general_install_plan':None,
                '_removal_blockers':(removed or [], blocked or []), '_replacement_candidates':[],
                '_project_removals':[dict(asset_key=r['asset_key']) for r in removed or []],
                'get_content_deployment':{},
            }.items(): stack.enter_context(patch.object(service,name,return_value=value))
            service.preflight_content_deployment(conn,'dep')
        return json.loads(conn.execute.call_args_list[0].args[1][1])

    def test_distinct_environment_fresh_baseline_works_without_current_state(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(self.preflight(directory)['blockers'], [])
            result = self.preflight(directory, base={'desired_state_hash':'old'})
            self.assertIn('deployment_base_missing', [b['code'] for b in result['blockers']])
            result = self.preflight(directory, current={'release_id':'previous'})
            self.assertIn('fresh_baseline_requires_empty_target', [b['code'] for b in result['blockers']])

    def test_preflight_exposes_retirements_without_requiring_confirmation_yet(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.preflight(directory, removed=[managed()])
        self.assertEqual(result['removals'], [{'asset_key':'skill:old'}])
        self.assertEqual(result['blockers'], [])

    def test_preflight_exposes_removal_blockers(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.preflight(directory, removed=[managed()], blocked=[dict(code='reused_asset_removal_blocked',asset_key='skill:old')])
        self.assertEqual(result['blockers'][0]['code'], 'reused_asset_removal_blocked')

    def test_reference_blocker_is_projected_without_preventing_later_replacement_choice(self):
        problem = dict(code='managed_asset_in_use_by_unmanaged_consumer', asset_key='skill:old', consumer_keys=['Flow（flow）'])
        with tempfile.TemporaryDirectory() as directory:
            result = self.preflight(directory, removed=[managed()], blocked=[problem])
        self.assertEqual(result['blockers'], [])

    def test_legacy_inflight_repreflight_preserves_state_and_proofs(self):
        for status in ('preflight_passed', 'install_failed', 'validation_required', 'validation_failed', 'ready_to_activate'):
            with self.subTest(status=status):
                saved = dict(preflight=dict(backup_receipt={'backup_id':'backup'}), maintenance={'write_fence_active':True},
                             target_decisions=dict(confirmed_removals=['stale'], replacements={'skill:new':'old'}))
                row = dict(import_id='dep', target_environment_key='target', status=status, result_json=json.dumps(saved))
                conn = MagicMock()
                with patch.object(service, '_load_deployment', return_value=row), \
                     patch.object(service, '_plan_items', return_value=[item()]), \
                     patch.object(service, '_removal_blockers', return_value=([managed()], [])), \
                     patch.object(service, '_replacement_candidates', return_value=[]), \
                     patch.object(service, 'fetch_one', return_value={'label':'Old'}), \
                     patch.object(service, 'get_content_deployment', return_value={'status':status}), \
                     patch.object(service, 'validate_content_archive') as archive:
                    self.assertEqual(service.preflight_content_deployment(conn, 'dep')['status'], status)
                archive.assert_not_called()
                sql, params = conn.execute.call_args.args
                self.assertNotIn('SET status=', sql)
                result = json.loads(params[0])
                self.assertEqual(result['removals'][0]['label'], 'Old')
                self.assertEqual(result['maintenance'], saved['maintenance'])
                self.assertEqual(result['preflight'], saved['preflight'])
                self.assertEqual(result['target_decisions']['confirmed_removals'], [])
                self.assertEqual(result['target_decisions']['replacements'], {'skill:new':'old'})


class RequestWiringTests(unittest.TestCase):
    def test_install_and_activate_forward_admin_decisions(self):
        from app.api.v1 import skill_assets as api
        conn = MagicMock()
        values = dict(confirmed_removals=['skill:old'], retained_removals=['kb:old'], replacements={'skill:new':'old'})
        with patch.object(api, 'install_content_deployment', return_value={}) as install:
            api.install_content_deployment_endpoint('dep', api.ContentDeploymentInstallRequest(maintenance_confirmed=True, **values),
                                                    conn=conn, current_user={})
        install.assert_called_once_with(conn, 'dep', maintenance_confirmed=True, **values)
        with patch.object(api, 'activate_content_deployment', return_value={}) as activate:
            api.activate_content_deployment_endpoint('dep', api.ContentDeploymentDecisionsRequest(**values), conn=conn,
                                                    current_user=SimpleNamespace(user_id='activating-admin'))
        activate.assert_called_once_with(conn, 'dep', activated_by='activating-admin', **values)

    def test_activation_without_body_preserves_saved_decisions(self):
        from app.api.v1 import skill_assets as api
        with patch.object(api, 'activate_content_deployment', return_value={}) as activate:
            api.activate_content_deployment_endpoint('dep', None, conn=None, current_user=SimpleNamespace(user_id='activating-admin'))
        activate.assert_called_once_with(None, 'dep', confirmed_removals=None, retained_removals=None, replacements=None, activated_by='activating-admin')

    def test_confirmation_error_http_payload_keeps_latest_removals(self):
        from app.api.v1 import skill_assets as api
        from fastapi import HTTPException
        latest = [dict(asset_key='skill:changed', label='Changed', blockers=[])]
        error = ContentReleaseError('managed_asset_removal_confirmation_mismatch', category='remediation_required', removals=latest)
        with patch.object(api, 'activate_content_deployment', side_effect=error), self.assertRaises(HTTPException) as caught:
            api.activate_content_deployment_endpoint('dep', None, conn=None, current_user=SimpleNamespace(user_id='admin'))
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(caught.exception.detail['removals'], latest)


class MemorySQL:
    """Real SQLite transactions for the shared SQL subset used by activation.

    Row locks and PostgreSQL JSON-array append use SQLite equivalents. Runtime
    publication and smoke use stubs; lifecycle writes, managed-state writes and
    rollback execute real SQL.
    """
    def __init__(self):
        self.db = sqlite3.connect(':memory:'); self.db.row_factory = sqlite3.Row
        self.db.create_function('json_array_concat', 2, lambda left, right: json.dumps(json.loads(left) + json.loads(right)))
        self.fail_activation = False; self.commit_count = 0
        self.db.executescript('''
            CREATE TABLE skills(skill_id TEXT PRIMARY KEY, skill_code TEXT, skill_name TEXT, status TEXT,
                archived_at TEXT, archived_by TEXT, archived_reason TEXT, replaced_by_skill_id TEXT,
                replaced_at TEXT, replacement_reason TEXT, updated_at TEXT,
                archived_from_status TEXT, lifecycle_history_json TEXT DEFAULT '[]');
            CREATE TABLE skill_versions(skill_id TEXT, skill_version_id TEXT, is_published INT, input_schema_json TEXT);
            CREATE TABLE skill_market_listings(listing_id TEXT PRIMARY KEY, skill_id TEXT, status TEXT, updated_at TEXT);
            CREATE TABLE scheduled_tasks(task_id TEXT PRIMARY KEY, skill_id TEXT, is_active BOOLEAN, next_run_at TEXT, updated_at TEXT);
            CREATE TABLE skill_asset_imports(import_id TEXT PRIMARY KEY, target_environment_key TEXT, is_current BOOLEAN,
                status TEXT, activation_snapshot_json TEXT, result_json TEXT, row_version INT, updated_at TEXT, error_code TEXT, error_detail TEXT);
            CREATE TABLE content_deployment_items(import_id TEXT, asset_type TEXT, asset_key TEXT, status TEXT, row_version INT, updated_at TEXT, required BOOLEAN);
            CREATE TABLE content_managed_assets(target_environment_key TEXT,asset_type TEXT,asset_key TEXT,
                current_content_hash TEXT,target_refs_json TEXT,managed_release_id TEXT,managed_desired_state_hash TEXT,
                last_import_id TEXT,lifecycle_state TEXT,row_version INT,created_at TEXT,updated_at TEXT,
                UNIQUE(target_environment_key,asset_type,asset_key));
            INSERT INTO skills(skill_id,skill_code,skill_name,status,updated_at) VALUES('old','ordinary_old','Old','published','before');
            INSERT INTO skills(skill_id,skill_code,skill_name,status,updated_at) VALUES('new','ordinary_new','New','published','before');
            INSERT INTO skill_versions VALUES('old','old-v',1,'{}');
            INSERT INTO skill_versions VALUES('new','new-v',1,'{}');
            INSERT INTO skill_market_listings VALUES('listing','old','published','before');
            INSERT INTO scheduled_tasks VALUES('task','old',1,'tomorrow','before');
            INSERT INTO skill_asset_imports(import_id,target_environment_key,is_current,status,activation_snapshot_json,result_json,row_version,updated_at) VALUES('dep','target',0,'ready_to_activate',NULL,'{}',1,'before');
            INSERT INTO content_deployment_items VALUES('dep','workflow','skill:new','validated',1,'before',1);
        ''')
        self.db.commit()

    def execute(self, sql, params=()):
        if self.fail_activation and 'INSERT INTO content_managed_assets' in sql:
            raise RuntimeError('synthetic activation failure after lifecycle writes')
        sql = sql.replace("(COALESCE(lifecycle_history_json,'[]')::jsonb || %s::jsonb)::text",
                          "json_array_concat(COALESCE(lifecycle_history_json,'[]'), %s)")
        sql = sql.replace('%s', '?').replace(' FOR UPDATE', '')
        return self.db.execute(sql, params or ())

    def commit(self):
        self.commit_count += 1; self.db.commit()

    def rollback(self): self.db.rollback()
    def one(self, sql, params=()):
        r = self.execute(sql, params).fetchone(); return dict(r) if r is not None else None
    def all(self, sql, params=()): return [dict(r) for r in self.execute(sql, params).fetchall()]


class ReplacementReferenceTests(unittest.TestCase):
    """Exercise the shared reference SQL against published workflow definitions."""
    def setUp(self):
        self.conn = MemorySQL(); self.addCleanup(self.conn.db.close)
        self.conn.execute("ALTER TABLE skill_versions ADD COLUMN compiled_dsl_json TEXT DEFAULT '{}'")
        for skill_id in ('flow', 'new-flow'):
            self.conn.execute("INSERT INTO skills(skill_id,skill_code,skill_name,status) VALUES(%s,%s,%s,'published')",
                              (skill_id, skill_id, '表格批量' if skill_id == 'flow' else '新流程'))
        self.conn.execute("INSERT INTO skill_versions(skill_id,skill_version_id,is_published,compiled_dsl_json) VALUES('flow','flow-v',1,%s)",
                          (json.dumps({'steps':[{'skill_id':'old'}]}),))
        self.conn.execute("UPDATE skills SET skill_name='逐项' WHERE skill_id='old'")
        self.stack = ExitStack(); self.addCleanup(self.stack.close)
        self.items = [item(), item('skill:new-flow', 'workflow', 'new-flow')]
        self.stack.enter_context(patch.object(service, '_plan_items', side_effect=lambda *a: self.items))
        self.stack.enter_context(patch.object(service, '_replacement_candidates', return_value=[
            dict(skill_id='old', label='逐项', asset_type='skill'), dict(skill_id='flow', label='表格批量', asset_type='workflow')]))
        self.stack.enter_context(patch.object(service, 'fetch_all', side_effect=lambda conn, sql, params=(): conn.all(sql, params)))
        self.stack.enter_context(patch.object(service, 'fetch_one', side_effect=lambda conn, sql, params=(): conn.one(sql, params)))
        self.row = dict(import_id='dep', target_environment_key='target', result_json='{}', status='ready_to_activate')
        self.stack.enter_context(patch.object(service, '_load_deployment', return_value=self.row))

    def manage(self, skill_id='old', kind='skill'):
        self.conn.execute("""INSERT INTO content_managed_assets(target_environment_key,asset_type,asset_key,target_refs_json,lifecycle_state)
            VALUES('target',%s,%s,%s,'active')""", (kind, f'skill:{skill_id}', json.dumps({'skill_id':skill_id})))

    def check(self, managed_target, replace_flow=False):
        if managed_target: self.manage()
        chosen = {'skill:new':'old'}
        if replace_flow: chosen['skill:new-flow'] = 'flow'
        return service._check_target_decisions(self.conn, self.row,
            confirmed_removals=['skill:old'] if managed_target else [], replacements=chosen)

    def reject_external_flow(self, managed_target):
        with self.assertRaises(ContentReleaseError) as caught:
            self.check(managed_target)
        self.assertEqual(caught.exception.blockers[0]['consumer_keys'], ['表格批量（flow）'])
        self.assertIn('逐项', caught.exception.detail)
        self.assertIn('表格批量', caught.exception.detail)
        self.assertIn('一起取代或下线', caught.exception.detail)

    def test_managed_replacement_rejects_external_published_workflow(self):
        self.reject_external_flow(True)

    def test_unmanaged_replacement_rejects_external_published_workflow(self):
        self.reject_external_flow(False)

    def test_managed_replacement_allows_simultaneously_replaced_workflow(self):
        self.assertEqual(len(self.check(True, replace_flow=True)[2]), 2)

    def test_unmanaged_replacement_allows_simultaneously_replaced_workflow(self):
        self.assertEqual(len(self.check(False, replace_flow=True)[2]), 2)

    def test_unmanaged_replacement_allows_simultaneously_retired_workflow(self):
        self.manage('flow', 'workflow')
        result = service._check_target_decisions(self.conn, self.row,
            confirmed_removals=['skill:flow'], replacements={'skill:new':'old'})
        self.assertEqual(len(result[2]), 1)

    def test_replacement_allows_consumer_already_in_package(self):
        self.items.append(item('skill:flow', 'workflow', 'flow'))
        self.assertEqual(len(self.check(False)[2]), 1)

    def test_archived_published_consumer_does_not_block(self):
        self.conn.execute("UPDATE skills SET status='archived' WHERE skill_id='flow'")
        self.assertEqual(len(self.check(False)[2]), 1)

    def test_install_rejects_before_fence_and_activation_rejects_before_rollback(self):
        self.row['status'] = 'preflight_passed'
        with patch.object(service, '_acquire_content_write_fence') as fence:
            with self.assertRaisesRegex(ContentReleaseError, 'content_replacement_blocked'):
                service.install_content_deployment(self.conn, 'dep', maintenance_confirmed=True,
                    confirmed_removals=[], replacements={'skill:new':'old'})
        fence.assert_not_called()
        self.row['status'] = 'ready_to_activate'
        with patch.object(service, '_rollback_general_publications') as rollback:
            with self.assertRaisesRegex(ContentReleaseError, 'content_replacement_blocked'):
                service.activate_content_deployment(self.conn, 'dep', confirmed_removals=[], replacements={'skill:new':'old'})
        rollback.assert_not_called()


class ActivationTransactionTests(unittest.TestCase):
    def setUp(self):
        self.conn = MemorySQL(); self.addCleanup(self.conn.db.close)
        self.stack = ExitStack(); self.addCleanup(self.stack.close)
        self.row = dict(import_id='dep', target_environment_key='target', status='ready_to_activate',
                        release_id='release', desired_state_hash='hash', created_by='admin', job_generation=1,
                        result_json='{}')
        self.items = [item(kind='workflow')]
        self.removals = [managed()]
        self.plan = [dict(asset_key='skill:new', old_skill_id='old', new_skill_id='new')]
        self.stack.enter_context(patch.object(service, '_load_deployment', side_effect=lambda *a, **kw: {**self.row, **self.conn.one('SELECT * FROM skill_asset_imports WHERE import_id=?', ('dep',))}))
        self.stack.enter_context(patch.object(service, '_items', side_effect=lambda *a: self.items))
        self.stack.enter_context(patch.object(service, '_check_target_decisions', side_effect=lambda *a, **kw: (dict(confirmed_removals=[r['asset_key'] for r in self.removals], replacements={c['asset_key']:c['old_skill_id'] for c in self.plan}), self.removals, self.plan)))
        for owner in (service, lifecycle):
            self.stack.enter_context(patch.object(owner, 'fetch_one', side_effect=lambda conn, sql, params=(): conn.one(sql, params)))
            self.stack.enter_context(patch.object(owner, 'fetch_all', side_effect=lambda conn, sql, params=(): conn.all(sql, params)))
        self.stack.enter_context(patch.object(lifecycle, 'execute', side_effect=lambda conn, sql, params=(): conn.execute(sql, params)))
        self.stack.enter_context(patch.object(lifecycle, 'compute_lifecycle_impact', return_value={}))
        self.stack.enter_context(patch.object(service, 'retry_content_deployment_smoke', return_value={'status':'activated'}))

    def state(self):
        return {table:self.conn.all('SELECT * FROM '+table) for table in
                ('skills','skill_versions','skill_market_listings','scheduled_tasks','content_managed_assets')}

    def test_confirmed_retirement_uses_existing_path(self):
        self.plan = []
        service.activate_content_deployment(self.conn, 'dep')
        self.assertEqual(self.conn.one("SELECT status FROM skills WHERE skill_id='old'")['status'], 'archived')
        self.assertEqual(self.conn.one("SELECT is_published FROM skill_versions WHERE skill_id='old'")['is_published'], 0)
        journal = json.loads(self.conn.one("SELECT activation_snapshot_json FROM skill_asset_imports")['activation_snapshot_json'])
        self.assertEqual(journal['removals'], ['skill:old'])

    def test_managed_replacement_atomic_and_preserves_version_for_restore(self):
        service.activate_content_deployment(self.conn, 'dep')
        old = self.conn.one("SELECT * FROM skills WHERE skill_id='old'")
        self.assertEqual((old['status'],old['replaced_by_skill_id']), ('archived','new'))
        self.assertIn('release', old['replacement_reason'])
        self.assertEqual(self.conn.one("SELECT is_published FROM skill_versions WHERE skill_id='old'")['is_published'], 1)
        self.assertEqual(self.conn.commit_count, 1)
        self.assertEqual(self.conn.one("SELECT is_active FROM scheduled_tasks")['is_active'], 0)
        saved = json.loads(self.conn.one('SELECT result_json FROM skill_asset_imports')['result_json'])
        self.assertEqual(saved['replacement_candidate_selections'], [dict(
            skill_id='old', label='Old', status='published', asset_type='workflow')])

    def test_unmanaged_replacement(self):
        self.removals = []
        service.activate_content_deployment(self.conn, 'dep')
        self.assertEqual(self.conn.one("SELECT replaced_by_skill_id FROM skills WHERE skill_id='old'")['replaced_by_skill_id'], 'new')

    def test_archive_uses_activating_admin_instead_of_deployment_creator(self):
        service.activate_content_deployment(self.conn, 'dep', activated_by='activating-admin')
        self.assertEqual(self.conn.one("SELECT archived_by FROM skills WHERE skill_id='old'")['archived_by'], 'activating-admin')

    def test_failed_activation_restores_all_lifecycle_side_effects(self):
        before = self.state(); self.conn.fail_activation = True
        with self.assertRaisesRegex(RuntimeError, 'synthetic activation'):
            service.activate_content_deployment(self.conn, 'dep')
        self.assertEqual(self.state(), before)
        self.assertEqual(self.conn.commit_count, 0)

    def test_rollback_uses_lifecycle_restore_and_restores_tasks_and_listings(self):
        before = self.state()
        service.activate_content_deployment(self.conn, 'dep')
        journal = json.loads(self.conn.one('SELECT activation_snapshot_json FROM skill_asset_imports')['activation_snapshot_json'])
        service._restore_replacements(self.conn, journal['replacements'])
        after = self.state()
        for table in ('skills','skill_versions','skill_market_listings','scheduled_tasks'):
            if table == 'skills':
                history = json.loads(after[table][0]['lifecycle_history_json'])
                self.assertEqual([event['action'] for event in history], ['archive', 'restore'])
                for row in after[table]:
                    row['lifecycle_history_json'] = '[]'  # Audit survives a successful undo.
            self.assertEqual(after[table], before[table])
        self.assertEqual(self.conn.commit_count, 1)  # Undo stays in the caller's transaction.
        service._restore_replacements(self.conn, journal['replacements'])  # Whole DB restore/retry is idempotent.

    def test_draft_target_restores_to_draft(self):
        self.conn.execute("UPDATE skills SET status='draft' WHERE skill_id='old'"); self.conn.db.commit()
        service.activate_content_deployment(self.conn, 'dep')
        journal = json.loads(self.conn.one('SELECT activation_snapshot_json FROM skill_asset_imports')['activation_snapshot_json'])
        service._restore_replacements(self.conn, journal['replacements'])
        self.assertEqual(self.conn.one("SELECT status FROM skills WHERE skill_id='old'")['status'], 'draft')

    def test_no_target_changes_keeps_old_skill_and_lifecycle_untouched(self):
        self.removals = []; self.plan = []
        before = self.state()
        service.activate_content_deployment(self.conn, 'dep')
        after = self.state()
        for table in ('skills','skill_versions','skill_market_listings','scheduled_tasks'):
            self.assertEqual(after[table],before[table])
        journal = json.loads(self.conn.one('SELECT activation_snapshot_json FROM skill_asset_imports')['activation_snapshot_json'])
        self.assertEqual(journal['removals'],[]); self.assertEqual(journal['replacements'],[])

    def test_general_activation_failure_preserves_old_skill_before_publication_recovery(self):
        self.items = [item()]
        self.conn.fail_activation = True
        before = self.state()
        with patch.object(service,'_assert_general_maintenance'), patch.object(service,'_assert_general_inactive'), \
             patch.object(service,'_general_saved_run_proof'), patch.object(service,'get_content_deployment',return_value={'status':'restore_required'}):
            result = service.activate_content_deployment(self.conn,'dep')
        self.assertEqual(result['status'],'restore_required')
        self.assertEqual(self.state(),before)

    def test_restore_drift_is_rejected(self):
        service.activate_content_deployment(self.conn, 'dep')
        journal = json.loads(self.conn.one('SELECT activation_snapshot_json FROM skill_asset_imports')['activation_snapshot_json'])
        self.conn.execute("UPDATE skills SET replaced_by_skill_id='another' WHERE skill_id='old'")
        with self.assertRaisesRegex(ContentReleaseError, 'restore_drift'):
            service._restore_replacements(self.conn, journal['replacements'])

    def test_receipt_records_retirements_and_replacements(self):
        service.activate_content_deployment(self.conn, 'dep')
        snapshot = self.conn.one('SELECT activation_snapshot_json FROM skill_asset_imports')['activation_snapshot_json']
        row = {**self.row, 'activation_snapshot_json':snapshot, 'manifest_hash':'m','package_hash':'p'}
        with patch.object(service, 'fetch_one', return_value=None):
            receipt = service._build_activated_receipt(self.conn, row, smoke={'status':'pass'})
        self.assertEqual(receipt['removals'], ['skill:old'])
        self.assertEqual(receipt['replacements'], self.plan)

    def restore_evidence(self, changes):
        handoff = dict(schema_version='yxdp2_content_restore_handoff/v1', target_environment_key='target',
                       to_backup_id='backup', backup_manifest_hash='backup-hash', to_release_id='before-release',
                       to_desired_state_hash='before-hash', to_receipt_id='before-receipt', replacements=changes)
        handoff['handoff_hash'] = service._evidence_hash(handoff, 'handoff_hash')
        backup = dict(schema_version='yxdp2_content_backup_receipt/v1',status='verified',backup_id='backup',
                      manifest_hash='backup-hash',target_environment_key='target',current_release_id='before-release',
                      current_desired_state_hash='before-hash',current_receipt_id='before-receipt')
        backup['receipt_hash'] = service._evidence_hash(backup,'receipt_hash')
        restored = dict(schema_version='yxdp2_restore_result/v1',status='success',backup_id='backup',
                        target_environment_key='target',handoff_hash=handoff['handoff_hash'],backup_manifest_hash='backup-hash')
        return handoff, backup, restored

    def reconcile_restore(self, changes, wrong_anchor=False):
        handoff, backup, restored = self.restore_evidence(changes)
        current = dict(import_id='dep',target_environment_key='target',release_id='wrong' if wrong_anchor else 'before-release',
                       desired_state_hash='before-hash',manifest_hash='m',package_hash='p',
                       result_json=json.dumps(dict(receipt=dict(receipt_id='before-receipt'))))
        def fetch(conn, sql, params=()):
            if 'FROM skill_asset_imports' in sql: return current
            return conn.one(sql, params)
        with patch.object(service,'get_settings',return_value=SimpleNamespace(content_environment_key='target')), \
             patch.object(service,'fetch_one',side_effect=fetch), \
             patch.object(service,'_post_activation_smoke',return_value={'status':'pass'}), \
             patch.object(service,'_release_content_write_fence_if_owned'), \
             patch.object(service,'_write_receipt_file'), patch.object(service,'get_content_deployment',return_value={}):
            return service.reconcile_content_restore_evidence(self.conn,target_environment_key='target',
                     handoff=handoff,backup_receipt=backup,restore_result=restored)

    def test_restore_reconciliation_calls_lifecycle_undo_after_valid_anchors(self):
        before = self.state()
        service.activate_content_deployment(self.conn, 'dep')
        journal = json.loads(self.conn.one('SELECT activation_snapshot_json FROM skill_asset_imports')['activation_snapshot_json'])
        self.reconcile_restore(journal['replacements'])
        after = self.state()
        for table in ('skills','skill_versions','skill_market_listings','scheduled_tasks'):
            if table == 'skills':
                self.assertEqual([event['action'] for event in json.loads(after[table][0]['lifecycle_history_json'])],
                                 ['archive', 'restore'])
                for row in after[table]:
                    row['lifecycle_history_json'] = '[]'
            self.assertEqual(after[table], before[table])

    def test_invalid_restore_anchor_cannot_undo_replacement(self):
        service.activate_content_deployment(self.conn, 'dep')
        journal = json.loads(self.conn.one('SELECT activation_snapshot_json FROM skill_asset_imports')['activation_snapshot_json'])
        with self.assertRaisesRegex(ContentReleaseError, 'restored_live_state_mismatch'):
            self.reconcile_restore(journal['replacements'], wrong_anchor=True)
        self.assertEqual(self.conn.one("SELECT status FROM skills WHERE skill_id='old'")['status'],'archived')

    def test_full_database_restore_restores_ordinary_retirement_and_reconciles(self):
        backup = sqlite3.connect(':memory:'); self.addCleanup(backup.close)
        self.conn.db.backup(backup)
        self.plan = []
        before = self.state()
        service.activate_content_deployment(self.conn,'dep')
        self.assertEqual(self.conn.one("SELECT is_published FROM skill_versions WHERE skill_id='old'")['is_published'],0)
        backup.backup(self.conn.db)  # Same full-data semantics as the host restore, SQL dialect aside.
        self.reconcile_restore([])
        self.assertEqual(self.state(),before)


if __name__ == '__main__':
    unittest.main()
