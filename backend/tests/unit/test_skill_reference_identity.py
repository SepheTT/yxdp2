"""File identity compatibility, with synthetic files and SELECT-only fixtures."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import skill_reference_scope_service as refs
from app.services import content_release_service as release, content_deployment_service as deployment
from app.services.content_release_contract import ContentReleaseError, canonical_json_bytes
from app.services.general_skill_release_codec import general_skill_content_hash
from tests.unit.test_general_skill_release_codec import fixture


class ReferenceIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'reference.md'
        self.path.write_bytes('合成资料'.encode())
        self.original = dict(doc_id='doc', source_file_id='file',
            file_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(),
            active_parse_run_id='parse-1', active_retrieval_projection_id='projection-1',
            active_projection_hash='projection-hash-1')
        self.document = deepcopy(self.original)
        self.history = [deepcopy(self.original)]
        self.binding = dict(doc_id='doc', binding_role='reference', binding_scope='specific_skill',
            enabled=True, priority=0)
        self.conn = SimpleNamespace(execute=self.query)
        self.version = dict(skill_id='skill', skill_version_id='version', is_published=1,
            runtime_mode='deep_agent', execution_protocol='tool_runtime_v1')
        self.basis = self.make_basis(legacy=True)
        self.install_basis(self.basis)
        self.run = None
        for target, value in (
            ('app.services.general_authoring_service._resolve_resources', [dict(file_id='file', doc_id='doc')]),
            ('app.services.library_access_service.resolve_readable_doc_ids', ['doc']),
            ('app.core.storage.require_local_path', self.path),
            ('app.services.patient_record_run_context.load_user', SimpleNamespace(role='admin')),
        ):
            self.enterContext(patch(target, return_value=value))
        self.enterContext(patch.object(refs, 'execute', side_effect=AssertionError('unexpected write')))

    def make_basis(self, *, legacy):
        m = dict(self.binding, file_id='file', identity=(refs._legacy_identity if legacy else refs._identity)(self.original))
        members = [m]
        base = dict(skill_id='skill', version_id='version', members=deepcopy(members), hash=refs.scope_hash(members))
        return dict(schema_version=refs.SCHEMA, members=members, hash=base['hash'], baseline=base,
            source=dict(kind='content_release'))

    def install_basis(self, basis):
        self.basis = basis
        self.version['authoring_meta_json'] = json.dumps(dict(reference_basis=basis, published_reference_basis=basis))

    def query(self, sql, params=()):
        self.assertTrue(sql.lstrip().startswith('SELECT'), sql)
        if 'FROM document_retrieval_projections' in sql:
            rows = [dict(parse_run_id=h['active_parse_run_id'], projection_id=h['active_retrieval_projection_id'],
                projection_hash=h['active_projection_hash']) for h in self.history
                if (h['doc_id'], h['source_file_id'], h['file_sha256']) == params]
        elif 'FROM kb_documents d' in sql:
            rows = [deepcopy(self.document)]
        elif 'FROM kb_documents WHERE source_file_id' in sql:
            rows = [dict(doc_id='doc')]
        elif 'FROM skill_kb_bindings' in sql:
            rows = [deepcopy(self.binding)]
        elif 'FROM skills WHERE' in sql:
            rows = [dict(skill_id='skill', owner_user_id='user')]
        elif 'FROM skill_versions WHERE' in sql:
            rows = [deepcopy(self.version)]
        elif 'FROM general_runs' in sql:
            rows = [deepcopy(self.run)] if self.run else []
        else:
            self.fail('unexpected query: ' + sql)
        return SimpleNamespace(fetchone=lambda: rows[0] if rows else None, fetchall=lambda: rows)

    def rebuild(self):
        self.document.update(active_parse_run_id='parse-2', active_retrieval_projection_id='projection-2',
            active_projection_hash='projection-hash-2')

    def freeze(self):
        options = {}
        result = refs.freeze(self.conn, skill_id='skill', version=self.version, user_id='user', is_admin=True,
            run_purpose='studio_eval', options=options, run_id='run')
        options['kb_scope'] = dict(doc_ids=['doc'])
        self.run = dict(run_id='run', skill_id='skill', skill_version_id='version', user_id='user',
            run_purpose='studio_eval', options_json=json.dumps(options))
        return result

    def target_payload(self, *, published=True):
        payload = fixture()
        release_meta = dict(deployment_id='deployment')
        version = deepcopy(self.version)
        version['is_published'] = int(published)
        skill = dict(payload['skill'], skill_id='skill')
        target_version = deepcopy(payload['version'])
        target_version['authoring_meta'].update(refs.meta(version), content_release=release_meta)
        target_refs = dict(skill_id='skill', skill_version_id='version', source_payload=payload,
            document_map={'kb:reference': 'doc'}, release_metadata=release_meta)
        with patch.object(deployment, 'fetch_one', return_value=dict(skill=skill, version=version)), \
                patch.object(deployment, 'fetch_all', return_value=[self.binding]), \
                patch.object(release, '_general_configuration', return_value=(skill, target_version)):
            return deployment._general_target_payload(self.conn, target_refs)

    def export_preflight(self):
        portable = SimpleNamespace(manifest=dict(asset_key='kb:reference'))
        with patch.object(release, '_general_rows', return_value=(dict(skill_id='skill'), self.version)), \
                patch.object(release, 'fetch_one', return_value=None), \
                patch.object(release, 'fetch_all', return_value=[dict(self.binding, source_file_id='file')]), \
                patch.object(release, '_portable_uploaded_knowledge', return_value=portable), \
                patch.object(release, '_portable_general_skill', return_value=portable):
            return release._resolve_general_release_closure(self.conn, {}, exported_at='test')

    def test_new_identity_depends_only_on_file_id_and_bytes_hash(self):
        identity = refs._identity(self.document)
        self.rebuild()
        self.assertEqual(refs._identity(self.document), identity)
        for key in ('source_file_id', 'file_sha256'):
            changed = dict(self.document, **{key: 'changed'})
            self.assertNotEqual(refs._identity(changed), identity)

    def test_new_and_legacy_published_trials_survive_rebuild_without_changing_hashes(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                self.install_basis(self.make_basis(legacy=legacy))
                before = self.version['authoring_meta_json']
                self.document = deepcopy(self.original)
                self.freeze()  # Freeze a historical proof before rebuilding.
                descriptor = self.run['options_json']
                self.rebuild()
                self.assertEqual(refs.trial_doc_ids(self.conn, run_id='run', user_id='user'), ['doc'])
                self.assertEqual(self.run['options_json'], descriptor)
                self.assertEqual(self.freeze(), (['doc'], ['doc']))
                self.assertEqual(self.run['options_json'], descriptor)
                self.assertEqual(self.version['authoring_meta_json'], before)

    def test_source_and_target_release_preflight_survive_rebuild(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                self.install_basis(self.make_basis(legacy=legacy))
                self.rebuild()
                self.assertEqual(len(self.export_preflight()[0]), 2)
                self.assertEqual(self.target_payload()['bindings'][0]['asset_key'], 'kb:reference')
                self.assertEqual(self.target_payload(published=False)['bindings'][0]['asset_key'], 'kb:reference')

    def test_changed_file_rejects_trials_and_both_release_preflights(self):
        for legacy in (False, True):
            for key in ('source_file_id', 'file_sha256'):
                with self.subTest(legacy=legacy, key=key):
                    self.install_basis(self.make_basis(legacy=legacy))
                    self.document = deepcopy(self.original)
                    self.freeze()
                    self.rebuild()
                    self.document[key] = 'changed'
                    with self.assertRaisesRegex(ValueError, 'reference_document_changed'):
                        refs.trial_doc_ids(self.conn, run_id='run', user_id='user')
                    with self.assertRaisesRegex(ValueError, 'reference_document_changed'):
                        self.freeze()
                    with self.assertRaisesRegex(ContentReleaseError, 'general_skill_published_reference_drift'):
                        self.export_preflight()
                    with self.assertRaisesRegex(ContentReleaseError, 'general_skill_published_reference_drift'):
                        self.target_payload()

    def test_missing_history_and_forged_identity_fail_closed(self):
        self.rebuild()
        self.history = []
        self.assertFalse(refs.matches_current(self.conn, 'skill', self.basis))
        self.history = [self.original]
        self.basis['members'][0]['identity'] = 'forged'
        self.basis['hash'] = refs.scope_hash(self.basis['members'])
        self.assertFalse(refs.matches_current(self.conn, 'skill', self.basis))

    def test_binding_semantics_and_basis_integrity_are_preserved(self):
        self.rebuild()
        for field, value in (('enabled', False), ('priority', 1), ('binding_scope', 'other')):
            changed = deepcopy(self.basis)
            changed['members'][0][field] = value
            changed['hash'] = refs.scope_hash(changed['members'])
            self.assertFalse(refs.matches_current(self.conn, 'skill', changed))
        changed = deepcopy(self.basis)
        changed['hash'] = 'tampered'
        with self.assertRaisesRegex(ValueError, 'reference_basis_malformed'):
            refs.matches_current(self.conn, 'skill', changed)

    def test_publish_retry_and_draft_baseline_survive_rebuild(self):
        self.rebuild()
        self.assertTrue(refs.publish(self.conn, skill_id='skill', version=self.version, user_id='user', is_admin=True))
        draft = dict(form_json=dict(basis_file_ids=['file']),
            generation_json=dict(reference_baseline=self.basis['baseline']))
        self.assertFalse(refs.project_draft(self.conn, draft, user_id='user', is_admin=True)['baseline_changed'])

    def test_candidate_publish_accepts_old_baseline_without_rewriting_basis(self):
        self.rebuild()
        value = refs.meta(self.version)
        value.pop('published_reference_basis')
        self.version['authoring_meta_json'] = json.dumps(value)
        with patch.object(refs, 'validate_source'), patch.object(refs, 'replace_bindings') as replace, \
                patch.object(refs, 'execute') as write:
            self.assertFalse(refs.publish(self.conn, skill_id='skill', version=self.version,
                user_id='user', is_admin=True))
            replace.assert_called_once()
            write.assert_called_once()
        self.assertEqual(refs.published_basis(self.version), self.basis)

    def test_legacy_rollback_does_not_treat_formula_change_as_binding_change(self):
        self.rebuild()
        successor = self.make_basis(legacy=False)
        successor['baseline'] = deepcopy(self.basis['baseline'])
        successor['baseline']['version_id'] = 'legacy'
        published = dict(skill_version_id='successor',
            authoring_meta_json=json.dumps(dict(published_reference_basis=successor)))
        fetch_all = refs.fetch_all
        def read(conn, sql, params=()):
            return [published] if 'FROM skill_versions WHERE skill_id' in sql else fetch_all(conn, sql, params)
        with patch.object(refs, 'fetch_all', side_effect=read):
            self.assertTrue(refs._legacy_scope_unchanged(self.conn, skill_id='skill',
                version=dict(skill_version_id='legacy')))
            self.document['file_sha256'] = 'changed'
            self.assertFalse(refs._legacy_scope_unchanged(self.conn, skill_id='skill',
                version=dict(skill_version_id='legacy')))

    def test_restore_and_receipt_hash_use_exact_published_witness(self):
        self.rebuild()
        with patch.object(refs, 'replace_bindings') as replace:
            refs.restore(self.conn, skill_id='skill', version=self.version, user_id='user', is_admin=True)
            replace.assert_not_called()
        self.assertTrue(refs._current_hash_matches(self.conn, 'skill', self.basis['hash']))
        self.assertFalse(refs._current_hash_matches(self.conn, 'skill', 'unrelated-receipt-hash'))
        self.document['file_sha256'] = 'changed'
        self.assertFalse(refs._current_hash_matches(self.conn, 'skill', self.basis['hash']))

    def test_deployment_restore_keeps_receipt_and_anchor_hashes(self):
        self.rebuild()
        anchor = dict(deepcopy(self.basis['baseline']), deployment_id='deployment', version_id='legacy')
        publication = dict(deployment_id='deployment', generation=1, stage='published',
            after='version', after_reference_hash=self.basis['hash'])
        item = dict(target_refs_json=json.dumps(dict(restore_anchor=anchor, publication=publication)))
        fetch_one, fetch_all = refs.fetch_one, refs.fetch_all
        def one(conn, sql, params=()):
            return dict(job_generation=1) if 'FROM skill_asset_imports' in sql else fetch_one(conn, sql, params)
        def all_rows(conn, sql, params=()):
            return [item] if 'FROM content_deployment_items' in sql else fetch_all(conn, sql, params)
        original = deepcopy(item)
        with patch.object(refs, 'fetch_one', side_effect=one), \
                patch.object(refs, 'fetch_all', side_effect=all_rows), \
                patch.object(refs, 'replace_bindings') as replace:
            refs.restore_deployment(self.conn, skill_id='skill', version=dict(skill_version_id='legacy'),
                deployment_id='deployment', user_id='user', is_admin=True)
            replace.assert_called_once_with(self.conn, skill_id='skill', members=anchor['members'],
                user_id='user', is_admin=True)
        self.assertEqual(item, original)

    def test_actual_file_bytes_still_checked(self):
        self.freeze()
        self.path.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'reference_file_content_changed'):
            refs.trial_doc_ids(self.conn, run_id='run', user_id='user')

    def test_immutable_snapshot_stays_byte_exact(self):
        root = Path(self.temp.name)
        (root / 'source').mkdir()
        path = root / 'source' / 'authoring_meta.json'
        data = self.version['authoring_meta_json'].encode()
        path.write_bytes(data)
        manifest = dict(source_files=[dict(name='authoring_meta.json', size=len(data),
            sha256=hashlib.sha256(data).hexdigest())])
        self.rebuild()
        with patch('app.services.skill_snapshot_service._version_snapshot_dir', return_value=root):
            refs.verify_published_snapshot('skill', 'version', self.basis, manifest)
            changed = self.make_basis(legacy=False)
            with self.assertRaisesRegex(ValueError, 'reference_publish_snapshot_mismatch'):
                refs.verify_published_snapshot('skill', 'version', changed, manifest)
        self.assertEqual(path.read_bytes(), data)

    def test_content_hash_excludes_basis_and_historical_fingerprint_stays_stable(self):
        from app.services.decision_rules_lifecycle import version_fingerprint
        payload = fixture()
        before = general_skill_content_hash(payload)
        for legacy in (False, True):
            basis = self.make_basis(legacy=legacy)
            payload['version']['authoring_meta'].update(reference_basis=basis, published_reference_basis=basis)
            self.assertEqual(general_skill_content_hash(payload), before)
        # Historical proof fingerprints still contain the original basis hash.
        original = version_fingerprint(self.version)
        self.rebuild()
        self.assertTrue(refs.matches_current(self.conn, 'skill', self.basis))
        self.assertEqual(version_fingerprint(self.version), original)
        self.assertEqual(canonical_json_bytes(refs.candidate(self.version)), canonical_json_bytes(self.basis))
