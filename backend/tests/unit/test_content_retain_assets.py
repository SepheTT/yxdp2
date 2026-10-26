"""Retention decisions and real PostgreSQL activation, without model calls."""
from copy import deepcopy
import json
import tempfile
from pathlib import Path
import unittest
import uuid
from unittest.mock import MagicMock, patch

from app.core.database import dumps_json, fetch_one, loads_json
from app.services import content_deployment_service as service
from app.services.content_release_contract import ContentReleaseError
from app.services.skill_service import create_skill, create_skill_version
from tests.unit import test_content_retire_replace as decisions_fixture
from tests.unit import test_content_general_lifecycle as pg_fixture


class RetentionDecisionTests(unittest.TestCase):
    setUp = decisions_fixture.TargetDecisionTests.setUp

    def check(self, confirmed=None, retained=None):
        return service._check_target_decisions(MagicMock(), self.row,
            confirmed_removals=confirmed, retained_removals=retained, replacements=None)

    def test_knowledge_retention_and_saved_decisions(self):
        self.removals.append(decisions_fixture.managed('kb:old', 'knowledge', kb_doc_id='doc'))
        decisions, _, _ = self.check(['skill:old'], ['kb:old'])
        self.assertEqual(decisions['retained_removals'], ['kb:old'])
        self.row['result_json'] = dumps_json(dict(target_decisions=decisions))
        self.assertEqual(self.check()[0], decisions)
        with self.assertRaisesRegex(ContentReleaseError, 'confirmation_mismatch'):
            self.check(retained=[])

    def test_only_removed_knowledge_can_be_retained(self):
        for kind in ('skill', 'workflow', 'unknown'):
            self.removals = [decisions_fixture.managed(kind=kind)]
            with self.subTest(kind=kind), self.assertRaisesRegex(ContentReleaseError, 'retention_invalid'):
                self.check([], ['skill:old'])
        self.removals = []
        with self.assertRaisesRegex(ContentReleaseError, 'retention_invalid'):
            self.check([], ['kb:missing'])

    def test_duplicate_and_conflicting_decisions_rejected(self):
        self.removals = [decisions_fixture.managed('kb:old', 'knowledge')]
        for confirmed, retained in (([], ['kb:old', 'kb:old']), (['kb:old'], ['kb:old'])):
            with self.subTest(confirmed=confirmed), self.assertRaisesRegex(ContentReleaseError, 'retention_invalid'):
                self.check(confirmed, retained)

    def test_reused_knowledge_defaults_to_retention_even_for_old_clients(self):
        for refs in (dict(reused=True), dict(owned_by_deployment=False)):
            self.removals = [decisions_fixture.managed('kb:old', 'knowledge', **refs)]
            for confirmed in (None, [], ['kb:old']):
                decisions, _, _ = self.check(confirmed)
                self.assertEqual(decisions['confirmed_removals'], [])
                self.assertEqual(decisions['retained_removals'], ['kb:old'])

    def test_retained_document_is_not_blocked_by_its_other_consumers(self):
        # Retention keeps the document searchable, so other consumers are unaffected;
        # archiving it (confirmed removal) still must not strand them.
        self.removals = [decisions_fixture.managed('kb:old', 'knowledge')]
        self.blockers = [dict(code='managed_asset_in_use_by_unmanaged_consumer', asset_key='kb:old', consumer_keys=['Other'])]
        decisions, _, _ = self.check([], ['kb:old'])
        self.assertEqual(decisions['retained_removals'], ['kb:old'])
        with self.assertRaisesRegex(ContentReleaseError, 'removal_blocked'):
            self.check(['kb:old'], [])
        self.blockers = [dict(code='required_skill_removal_blocked', asset_key='kb:old')]
        with self.assertRaisesRegex(ContentReleaseError, 'removal_blocked'):
            self.check([], ['kb:old'])

    def test_preflight_forwards_and_persists_same_decisions(self):
        self.row.update(status='validation_required', result_json=dumps_json(dict(removals=[])))
        self.removals = [decisions_fixture.managed('kb:old', 'knowledge')]
        conn = MagicMock()
        with patch.object(service, '_load_deployment', return_value=self.row), \
             patch.object(service, 'get_content_deployment', return_value={}):
            service.preflight_content_deployment(conn, 'dep', retained_removals=['kb:old'])
        persisted = json.loads(conn.execute.call_args.args[1][0])
        self.assertEqual(persisted['target_decisions']['retained_removals'], ['kb:old'])

    def test_all_api_stages_forward_retention(self):
        from app.api.v1 import skill_assets as api
        values = dict(confirmed_removals=['skill:old'], retained_removals=['kb:old'], replacements={})
        with patch.object(api, 'preflight_content_deployment', return_value={}) as call:
            api.preflight_content_deployment_endpoint('dep', api.ContentDeploymentPreflightRequest(**values), conn=None, current_user={})
        call.assert_called_once_with(None, 'dep', backup_receipt=None, **values)

    def test_decisions_do_not_bypass_regular_package_preflight(self):
        with tempfile.TemporaryDirectory() as directory:
            self.row.update(status='preflight_passed', archive_path=str(Path(directory)),
                            result_json=dumps_json(dict(removals=[])))
            with patch.object(service, '_load_deployment', return_value=self.row), \
                 patch.object(service, 'validate_content_archive', side_effect=ContentReleaseError('archive_hash_mismatch')) as validate:
                with self.assertRaisesRegex(ContentReleaseError, 'archive_hash_mismatch'):
                    service.preflight_content_deployment(MagicMock(), 'dep', retained_removals=[])
            validate.assert_called_once()


class RetentionPGTests(unittest.TestCase):
    setUpClass = classmethod(pg_fixture.GeneralLifecyclePGTests.setUpClass.__func__)

    def removal_fixture(self, *, reused=False, owned=True):
        # The incoming package has a different skill and no knowledge document.
        self.payload['version']['input_schema'] = {'fields': [dict(key='input', type='text', label='Input', required=True)]}
        self.payload['version']['output_schema']['result_contract'] = {'kind': 'text'}
        dep = self.upload()
        metadata = self.knowledge()
        _, doc = self.existing_document(metadata)
        payload = deepcopy(self.payload)
        payload['skill']['skill_code'] = 'retire_' + uuid.uuid4().hex
        payload['skill']['skill_name'] = 'Old ' + uuid.uuid4().hex
        payload['version']['runtime_adapter'] = None
        old = create_skill(self.conn, payload['skill'])
        version = create_skill_version(self.conn, old, payload['version'], caller_is_admin=True)
        self.conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s", (old,))
        self.conn.execute("UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s", (version,))
        self.conn.execute("""INSERT INTO skill_kb_bindings(binding_id,skill_id,doc_id,binding_scope,enabled,created_at)
            VALUES(%s,%s,%s,'specific_skill',TRUE,'fixture')""", (str(uuid.uuid4()), old, doc['doc_id']))
        for kind, key, refs in (
            ('skill', 'skill:old', dict(skill_id=old, skill_version_id=version)),
            ('knowledge', 'kb:old', dict(kb_doc_id=doc['doc_id'], reused=reused, owned_by_deployment=owned)),
        ):
            self.conn.execute("""INSERT INTO content_managed_assets(target_environment_key,asset_type,asset_key,
                current_content_hash,target_refs_json,managed_release_id,managed_desired_state_hash,last_import_id,
                lifecycle_state,created_at,updated_at) VALUES(%s,%s,%s,'hash',%s,'fixture','hash',%s,'active','fixture','fixture')""",
                (self.target, kind, key, dumps_json(refs), dep))
        self.conn.commit()
        preflight = self.preflight(dep)
        self.assertEqual(preflight['status'], 'preflight_passed', preflight['blockers'])
        before = fetch_one(self.conn, 'SELECT * FROM kb_documents WHERE doc_id=%s', (doc['doc_id'],))
        return dep, old, version, doc['doc_id'], before

    def activate_removal(self, *, retain=False, reused=False, owned=True, replace=False):
        dep, old, version, doc_id, before = self.removal_fixture(reused=reused, owned=owned)
        confirmed = ['skill:old'] + ([] if retain or reused or not owned else ['kb:old'])
        chosen = {self.asset['asset_key']: old} if replace else {}
        values = dict(confirmed_removals=confirmed, retained_removals=['kb:old'] if retain else [], replacements=chosen)
        service.preflight_content_deployment(self.conn, dep, **values)
        self.conn.commit()
        result = self.install(dep)  # Deliberately omit decisions: use persisted preflight choices.
        self.assertEqual(result['target_decisions']['retained_removals'], ['kb:old'] if retain or reused or not owned else [])
        single = self.single(result)
        result = self.validate(dep, single, self.proof(dep, single))
        self.assertEqual(result['status'], 'ready_to_activate')
        result = service.activate_content_deployment(self.conn, dep)  # Saved install choices.
        self.assertEqual(result['status'], 'activated', result)
        self.assertEqual(fetch_one(self.conn, 'SELECT status FROM skills WHERE skill_id=%s', (old,))['status'], 'archived')
        rows = self.conn.execute("SELECT lifecycle_state FROM content_managed_assets WHERE target_environment_key=%s AND asset_key IN ('skill:old','kb:old')", (self.target,)).fetchall()
        self.assertEqual([row['lifecycle_state'] for row in rows], ['disabled', 'disabled'])
        after = fetch_one(self.conn, 'SELECT * FROM kb_documents WHERE doc_id=%s', (doc_id,))
        if retain or reused or not owned:
            self.assertEqual(after, before)
            self.assertTrue(after['is_searchable'])
            self.assertEqual(after['availability_state'], 'ready')
            self.assertEqual(result['receipt']['retained_removals'], ['kb:old'])
        else:
            self.assertFalse(after['is_searchable'])
            self.assertEqual(after['availability_state'], 'archived')
            self.assertEqual(result['receipt']['retained_removals'], [])
        self.assertEqual(result['receipt']['receipt_hash'], service._receipt_hash(result['receipt']))
        snapshot = loads_json(fetch_one(self.conn, 'SELECT activation_snapshot_json FROM skill_asset_imports WHERE import_id=%s', (dep,))['activation_snapshot_json'], {})
        self.assertEqual(snapshot['retained_removals'], result['receipt']['retained_removals'])
        if replace:
            self.assertEqual(result['receipt']['replacements'][0]['old_skill_id'], old)
        else:
            self.assertEqual(fetch_one(self.conn, 'SELECT is_published FROM skill_versions WHERE skill_version_id=%s', (version,))['is_published'], 0)

    def test_retained_document_unchanged_skill_archived_and_receipt_audited(self):
        self.activate_removal(retain=True)

    def test_reused_document_automatically_detached(self):
        self.activate_removal(reused=True)

    def test_non_owned_document_automatically_detached(self):
        self.activate_removal(owned=False)

    def test_confirmed_removal_regression(self):
        self.activate_removal()

    def test_replacement_regression_with_retained_knowledge(self):
        self.activate_removal(retain=True, replace=True)

    def test_skill_retention_rejected_at_all_stages_before_writes(self):
        dep, old, version, doc_id, before = self.removal_fixture()
        for call, kwargs in ((service.preflight_content_deployment, {}),
                             (service.install_content_deployment, dict(maintenance_confirmed=True))):
            with self.assertRaisesRegex(ContentReleaseError, 'retention_invalid'):
                call(self.conn, dep, retained_removals=['skill:old'], **kwargs)
        self.conn.execute("UPDATE skill_asset_imports SET status='ready_to_activate' WHERE import_id=%s", (dep,))
        with self.assertRaisesRegex(ContentReleaseError, 'retention_invalid'):
            service.activate_content_deployment(self.conn, dep, retained_removals=['skill:old'])
        self.assertEqual(fetch_one(self.conn, 'SELECT * FROM kb_documents WHERE doc_id=%s', (doc_id,)), before)
        self.assertEqual(fetch_one(self.conn, 'SELECT status FROM skills WHERE skill_id=%s', (old,))['status'], 'published')

    def unmanaged_consumer_fixture(self, *, reused):
        dep, old, _, doc_id, before = self.removal_fixture(reused=reused)
        # Its consumer leaves the retirement set: now an unmanaged consumer.
        self.conn.execute("UPDATE content_managed_assets SET lifecycle_state='disabled' WHERE target_environment_key=%s AND asset_type='skill'", (self.target,))
        return dep, doc_id, before

    def test_reused_document_with_unmanaged_consumer_is_detached(self):
        dep, doc_id, before = self.unmanaged_consumer_fixture(reused=True)
        result = service.install_content_deployment(self.conn, dep, maintenance_confirmed=True,
            confirmed_removals=[], retained_removals=[])
        self.assertEqual(result['target_decisions']['retained_removals'], ['kb:old'])
        self.assertEqual(fetch_one(self.conn, 'SELECT * FROM kb_documents WHERE doc_id=%s', (doc_id,)), before)

    def test_owned_document_with_unmanaged_consumer_retained_but_never_archived(self):
        dep, doc_id, before = self.unmanaged_consumer_fixture(reused=False)
        with self.assertRaisesRegex(ContentReleaseError, 'removal_blocked'):
            service.install_content_deployment(self.conn, dep, maintenance_confirmed=True,
                confirmed_removals=['kb:old'], retained_removals=[])
        result = service.install_content_deployment(self.conn, dep, maintenance_confirmed=True,
            confirmed_removals=[], retained_removals=['kb:old'])
        self.assertEqual(result['target_decisions']['retained_removals'], ['kb:old'])
        self.assertEqual(fetch_one(self.conn, 'SELECT * FROM kb_documents WHERE doc_id=%s', (doc_id,)), before)


# Only reuse builders; do not rediscover the fixture class's test methods.
for name, value in pg_fixture.GeneralLifecyclePGTests.__dict__.items():
    if not name.startswith('test_') and name not in {'setUpClass', '__module__', '__doc__'} and callable(value):
        setattr(RetentionPGTests, name, value)
