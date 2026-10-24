"""Exact wrapper versioning through real authoring owners, with in-memory I/O."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from contextlib import ExitStack
import json
import unittest
from unittest.mock import MagicMock, patch

from app.core import database
from app.core.database import dumps_json, loads_json
from app.services import authoring_table_batch_service as service
from app.services import general_authoring_service as authoring
from app.services import general_workflow_v2_service as workflow


class TableBatchVersioningTests(unittest.TestCase):
    def setUp(self):
        self.rows = {}
        self.skills = {}
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for module in (service, authoring, database):
            self.stack.enter_context(patch.object(module, 'fetch_one', side_effect=self.fetch))
            self.stack.enter_context(patch.object(module, 'execute', side_effect=self.execute))
        self.stack.enter_context(patch.object(workflow, 'fetch_one', side_effect=self.fetch))
        self.stack.enter_context(patch.object(authoring, 'fetch_all', side_effect=lambda c,q,p: [
            deepcopy(r) for r in self.rows.values() if r.get('skill_id') == p[0]]))
        self.create = self.stack.enter_context(patch.object(authoring, '_create_skill_record', side_effect=self.create_skill))
        self.stack.enter_context(patch.object(authoring, '_bind_resources'))
        self.stack.enter_context(patch.object(authoring, '_freeze_v2_definition', side_effect=self.freeze))
        self.version = self.stack.enter_context(patch('app.services.skill_service.create_skill_version', side_effect=self.create_version))
        # The platform-written shell now follows its published single version, also the first time.
        self.published = self.stack.enter_context(patch('app.services.skill_service.publish_version', side_effect=self.publish_shell))

    def single(self, version, base=None, published=True):
        intent = dict(draft_id=version+'_table')
        if base:
            intent['base_version_id'] = base
        self.rows[version] = dict(skill_id='single', skill_version_id=version,
            authoring_meta_json=dumps_json(dict(schema_version='general_authoring_apply_v1', table_batch_intent=intent)),
            input_schema_json=dumps_json(dict(fields=[dict(key='input', type='text')])),
            is_published=published, owner_user_id='owner', skill_name='合成核查')

    def fetch(self, conn, query, params):
        if 'is_published=1' in query:
            return next((deepcopy(r) for r in self.rows.values()
                if r['skill_id'] == params[0] and r.get('is_published')), None)
        if 'FROM users' in query:
            return dict(role='admin')
        if 's.skill_code' in query:
            for sid, skill in self.skills.items():
                if skill['skill_code'] == params[0]:
                    return next(deepcopy(r) for r in self.rows.values() if r['skill_id'] == sid)
            return None
        if 'FROM skills WHERE' in query:
            return deepcopy(self.skills.get(params[0]))
        row = self.rows.get(params[-1])
        if row and (len(params) == 1 or row['skill_id'] == params[0]):
            return deepcopy(row)
        return None

    def publish_shell(self, conn, skill_id, version_id, note, **kwargs):
        self.rows[version_id]['is_published'] = 1

    def execute(self, conn, query, params=None):
        if params is None and query.split()[0] in ('SAVEPOINT', 'ROLLBACK', 'RELEASE'):
            return
        row = self.rows[params[-1]]
        if 'SET authoring_meta_json' in query:
            row['authoring_meta_json'] = params[0]
        elif 'SET compiled_dsl_json' in query:
            row.update(compiled_dsl_json=params[0], validation_result='pass', is_published=0)
        else:
            raise AssertionError('unexpected persistence operation')

    def create_skill(self, conn, *, draft, user_id, skill_kind):
        sid = 'batch-'+str(len(self.skills)+1)
        self.skills[sid] = dict(skill_id=sid, skill_code=authoring._stable_skill_code(draft['draft_id']),
            owner_user_id=user_id, visibility_scope='user')
        return sid

    def freeze(self, conn, *, definition, **kwargs):
        graph = deepcopy(definition)
        child = graph['nodes'][2]['config']['body']['nodes'][1]['config']
        graph['frozen_dependencies'] = dict(skills=dict(judge=dict(
            skill_id=child['skill_id'], skill_version_id=child['skill_version_id'])))
        return graph

    def create_version(self, conn, skill_id, payload, **kwargs):
        vid = 'batch-version-'+str(self.version.call_count)
        self.rows[vid] = dict(skill_id=skill_id, skill_version_id=vid,
            authoring_meta_json=dumps_json(payload['authoring_meta']),
            compiled_dsl_json=dumps_json(payload['workflow_definition']), is_published=0)
        return vid

    def publish(self, version):
        self.rows[version]['is_published'] = True
        return service.materialize_table_batch_after_publish(None, skill_id='single', version_id=version)

    def assert_child(self, entry, version):
        graph = loads_json(self.rows[entry['skill_version_id']]['compiled_dsl_json'], {})
        child = graph['nodes'][2]['config']['body']['nodes'][1]['config']
        self.assertTrue(child['skill_version_id'] == version, 'editable child version')
        self.assertTrue(graph['frozen_dependencies']['skills']['judge']['skill_version_id'] == version, 'frozen child version')
        self.assertTrue(entry['single_version_id'] == version, 'backlink child version')

    def test_first_publish_creates_one_workflow_and_retry_is_idempotent(self):
        self.single('v1', published=False)
        with self.assertRaisesRegex(ValueError, 'not_published'):
            service.materialize_table_batch_after_publish(None, skill_id='single', version_id='v1')
        self.create.assert_not_called()
        entry = self.publish('v1')
        self.assert_child(entry, 'v1')
        # The first platform-written shell follows its single version instead of waiting for its own trial.
        self.assertTrue(self.rows[entry['skill_version_id']]['is_published'])
        self.assertEqual(self.published.call_count, 1)
        self.assertTrue(self.publish('v1') == entry)
        self.assertEqual(self.published.call_count, 1)
        self.assertEqual(self.create.call_count, 1)
        self.assertEqual(self.version.call_count, 1)

    def test_two_revisions_version_same_workflow_and_leave_old_graphs_unchanged(self):
        self.single('v1')
        first = self.publish('v1')
        old = deepcopy(self.rows[first['skill_version_id']])
        entries = [first]
        for version, base in [('v2', 'v1'), ('v3', 'v2')]:
            self.single(version, base)
            entry = self.publish(version)
            self.assert_child(entry, version)
            self.assertTrue(self.rows[entry['skill_version_id']]['is_published'])
            self.assertEqual(entry['skill_id'], first['skill_id'])
            self.assertNotEqual(entry['skill_version_id'], entries[-1]['skill_version_id'])
            self.assertTrue(self.publish(version) == entry)
            entries.append(entry)
        self.assertTrue(self.rows[first['skill_version_id']] == old, 'old wrapper untouched')
        self.assertEqual(self.create.call_count, 1)
        self.assertEqual(self.version.call_count, 3)

    def test_unpublished_intermediate_revision_follows_exact_ancestry(self):
        self.single('v1')
        first = self.publish('v1')
        self.single('v2', 'v1', published=False)
        self.single('v3', 'v2')
        entry = self.publish('v3')
        self.assertEqual(entry['skill_id'], first['skill_id'])
        self.assert_child(entry, 'v3')
        self.assertEqual(self.create.call_count, 1)

    def test_revision_before_any_publish_creates_first_workflow(self):
        self.single('v1', published=False)
        self.single('v2', 'v1')
        self.assert_child(self.publish('v2'), 'v2')
        self.assertEqual(self.create.call_count, 1)

    def test_replay_recovers_exact_revised_wrapper_without_backlink(self):
        self.single('v1')
        self.publish('v1')
        self.single('v2', 'v1')
        entry = self.publish('v2')
        meta = loads_json(self.rows['v2']['authoring_meta_json'], {})
        meta.pop('table_batch_entry')
        self.rows['v2']['authoring_meta_json'] = dumps_json(meta)
        self.assertTrue(self.publish('v2') == entry)
        self.assertEqual(self.version.call_count, 2)

    def test_foreign_or_missing_baseline_cannot_create_another_workflow(self):
        self.single('v2', 'missing')
        with self.assertRaisesRegex(ValueError, 'baseline_missing'):
            self.publish('v2')
        self.create.assert_not_called()


class TableBatchReleaseRoundtripTests(unittest.TestCase):
    def test_revision_metadata_is_host_only(self):
        from tests.unit.test_general_skill_release_codec import fixture, dependency
        from app.services.general_skill_release_codec import general_skill_content_hash
        payload = fixture()
        dependency(payload, family='general_workflow_v2', key='skill:batch')
        meta = payload['version']['authoring_meta']
        meta.update(table_batch_intent=dict(draft_id='revision', base_version_id='source-old'),
            table_batch_entry=dict(skill_id='source-batch', skill_version_id='source-batch-version', single_version_id='source-new'))
        before = general_skill_content_hash(payload)
        meta['table_batch_intent']['base_version_id'] = 'target-old'
        meta['table_batch_entry']['single_version_id'] = 'target-new'
        self.assertEqual(general_skill_content_hash(payload), before)

    def test_export_rejects_backlink_for_a_different_single_version(self):
        from tests.unit.test_content_release_general_export import GeneralExportTests
        from app.services.content_release_contract import ContentReleaseError
        source = GeneralExportTests()
        source.setUp()
        self.addCleanup(source.doCleanups)
        source.batch()
        meta = loads_json(source.version['authoring_meta_json'], {})
        meta['table_batch_entry']['single_version_id'] = 'wrong-single-version'
        source.version['authoring_meta_json'] = dumps_json(meta)
        with self.assertRaisesRegex(ContentReleaseError, 'batch_judge_mismatch'):
            source.export()

    def test_export_archive_install_and_upgrade_keep_target_child_versions(self):
        from tests.unit.test_content_release_general_export import GeneralExportTests, snapshot
        from app.services import content_release_service as exporter, content_deployment_service as installer
        from app.services.content_release_contract import build_checksums, canonical_json_bytes, validate_content_archive
        from app.services.general_skill_release_codec import general_skill_content_hash
        source = GeneralExportTests()
        source.setUp()
        self.addCleanup(source.doCleanups)
        source.batch()
        managed = None
        saved = {}
        target_meta = {}
        created_skills = []
        created_versions = []
        for generation in (1, 2):
            source.version['skill_version_id'] = 'source-version-'+str(generation)
            source.selection['skill_version_id'] = source.version['skill_version_id']
            source.version['logic_notes'] += ' revised'
            source.batch_version['skill_version_id'] = 'batch-v'+str(generation)
            graph = loads_json(source.batch_version['compiled_dsl_json'], {})
            graph['nodes'][2]['config']['body']['nodes'][1]['config']['skill_version_id'] = source.version['skill_version_id']
            graph['frozen_dependencies']['skills']['judge']['skill_version_id'] = source.version['skill_version_id']
            source.batch_version['compiled_dsl_json'] = dumps_json(graph)
            meta = loads_json(source.version['authoring_meta_json'], {})
            meta['table_batch_intent'] = dict(draft_id='revision-'+str(generation), base_version_id='source-old')
            meta['table_batch_entry'].update(skill_version_id=source.batch_version['skill_version_id'], single_version_id=source.version['skill_version_id'])
            source.version['authoring_meta_json'] = dumps_json(meta)
            snapshot(source.root, source.skill, source.version)
            snapshot(source.root, source.batch_skill, source.batch_version)
            row = dict(export_id='release', created_at='2026-10-09', source_env='source', target_env='target', git_commit_sha='8'*40,
                items_json=dumps_json([source.selection]), result_json=dumps_json({'target_schema_capabilities':['content_release_v1', 'content_release_general_skills_v1']}))
            archive_payload = exporter._serialize_release(None, row)
            entries = dict(archive_payload['files'], **{'manifest.json':canonical_json_bytes(archive_payload['manifest']),
                'CHECKSUMS.json':canonical_json_bytes(build_checksums(archive_payload['file_entries']))})
            archive = source.root / ('release-'+str(generation)+'.zip')
            exporter._write_deterministic_zip(archive, entries)
            validate_content_archive(archive)
            single = next(a for a in archive_payload['manifest']['assets'] if a['family']=='general_skill')
            batch = next(a for a in archive_payload['manifest']['assets'] if a['family']=='general_workflow_v2')
            staging = source.root / 'staging' / ('generation-'+str(generation))
            for path, data in archive_payload['files'].items():
                target = staging / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            payload = json.loads(archive_payload['files'][single['payload_prefix']+'/asset.json'])
            self.assertTrue(general_skill_content_hash(payload) == single['content_hash'], 'source roundtrip content')
            refs = dict(skill_id='target-single', skill_version_id='target-v'+str(generation), source_payload=payload)
            deployment = dict(import_id='install', job_generation=generation, archive_path=str(archive),
                target_environment_key='target', created_by='admin', result_json=dumps_json(dict(manifest=archive_payload['manifest'])))

            def fetch(conn, query, params):
                if 'content_managed_assets' in query:
                    return managed
                if 'FROM skills' in query:
                    return dict(skill_id='target-batch')
                return saved

            def create_skill(conn, value):
                created_skills.append(value)
                return 'target-batch'

            def create_version(conn, sid, value, **kwargs):
                created_versions.append((sid, deepcopy(value)))
                saved.update(compiled_dsl_json=dumps_json(value['workflow_definition']), validation_result='pass')
                return 'target-batch-v'+str(generation)

            def freeze(conn, *, workflow_definition, **kwargs):
                child = workflow_definition['nodes'][2]['config']['body']['nodes'][1]['config']
                return 'pass', [], dict(workflow_definition, frozen_dependencies=dict(skills=dict(judge=deepcopy(child))))

            with ExitStack() as stack:
                stack.enter_context(patch.object(service, 'fetch_one', side_effect=fetch))
                stack.enter_context(patch.object(service, 'execute'))
                stack.enter_context(patch.object(service, '_batch_needs_test_publish',
                    side_effect=AssertionError('content release must not follow-publish')))
                stack.enter_context(patch('app.services.skill_service.create_skill', side_effect=create_skill))
                stack.enter_context(patch('app.services.skill_service.create_skill_version', side_effect=create_version))
                stack.enter_context(patch('app.services.general_workflow_v2_service.compile_workflow_v2_for_version', side_effect=freeze))
                for name in ('_check_general_batch_target', '_check_general_batch_upgrade', '_check_general_target', '_save_general_refs', '_update_general_display_metadata'):
                    stack.enter_context(patch.object(installer, name))
                target_meta = dict(content_release=dict(schema_version='content_release_general_install/v1'))
                link = service._materialize_content_release_batch(MagicMock(), meta=target_meta,
                    deployment=deployment, single=single, single_refs=refs, batch=batch, asset=batch)
            self.assertTrue(link['skill_id']=='target-batch', 'stable target workflow')
            self.assertTrue(link['single_version_id']==refs['skill_version_id'], 'target child backlink')
            self.assertTrue(link['skill_version_id']=='target-batch-v'+str(generation), 'target workflow version')
            self.assertTrue(refs['batch_link']==link)
            installed = created_versions[-1][1]['workflow_definition']
            child = installed['nodes'][2]['config']['body']['nodes'][1]['config']
            self.assertTrue(child['skill_id']=='target-single' and child['skill_version_id']==refs['skill_version_id'], 'editable target child')
            self.assertTrue(installed['frozen_dependencies']['skills']['judge']['skill_version_id']==refs['skill_version_id'], 'frozen target child')
            managed = dict(target_refs_json=dumps_json(dict(skill_id=link['skill_id'], skill_version_id=link['skill_version_id'])), current_content_hash=batch['content_hash'])
        self.assertEqual(len(created_skills), 1)
        self.assertEqual(len(created_versions), 2)


class TableBatchFollowDispatchTests(unittest.TestCase):
    def test_follow_uses_formal_publisher_and_keeps_draft_if_another_gate_refuses(self):
        entry = dict(skill_id='batch', skill_version_id='new-batch')
        for rejected in (False, True):
            with self.subTest(rejected=rejected), \
                 patch.object(service, 'fetch_one', side_effect=[dict(compiled_dsl_json='{}'), dict(role='admin')]), \
                 patch.object(workflow, 'table_batch_follow_publish_source', return_value=dict(
                     single_version_id='single-new', replaced_batch_version_id='old-batch')), \
                 patch('app.services.skill_service.publish_version', side_effect=ValueError('gate refused') if rejected else None) as publish, \
                 patch.object(service, 'execute') as execute:
                needs_test = service._batch_needs_test_publish(MagicMock(), entry=entry,
                    single_version_id='single-new', owner='owner')
                self.assertEqual(needs_test, rejected)
                self.assertEqual(publish.call_args.args[1:4], ('batch', 'new-batch', '跟随单张版本 single-new 自动发布'))
                self.assertEqual(publish.call_args.kwargs['table_batch_follow_single_version_id'], 'single-new')
                statements = [call.args[1] for call in execute.call_args_list]
                self.assertEqual('ROLLBACK TO SAVEPOINT table_batch_follow_publish' in statements, rejected)

    def test_ineligible_batch_stays_draft_without_calling_publish(self):
        with patch.object(service, 'fetch_one', return_value=dict(compiled_dsl_json='{}')), \
             patch.object(workflow, 'table_batch_follow_publish_source', return_value=None), \
             patch('app.services.skill_service.publish_version') as publish:
            self.assertTrue(service._batch_needs_test_publish(None,
                entry=dict(skill_id='batch', skill_version_id='draft'), single_version_id='single', owner='owner'))
        publish.assert_not_called()


class TableBatchRevisionMetadataTests(unittest.TestCase):
    def test_deep_revision_carries_exact_baseline_without_completed_backlink(self):
        original = dict(authoring_meta_json=dumps_json(dict(table_batch_intent=dict(draft_id='first'),
            table_batch_entry=dict(skill_id='batch', skill_version_id='batch-old'))))
        draft = dict(draft_id='revision', request_id='request', object_type='skill', skill_spec=dict(
            system_prompt='合成检查要求', input_schema=dict(fields=[dict(key='input',type='text')]),
            check_runner=dict(version=1), output_schema=dict(result_contract=dict(schema_version='check_runner/v1'))))
        with patch.object(authoring, 'fetch_one', return_value=original), \
             patch.object(authoring, '_output_schema', return_value={}), \
             patch.object(authoring, '_draft_skill_config', return_value={}), \
             patch.object(authoring, '_stage_deep_agent_package', return_value=('package', '/tmp/synthetic-bundle')), \
             patch('app.services.skill_service.create_skill_version', return_value='new') as create, \
             patch('app.services.skill_service._run_deep_agent_preflight', return_value=('ready', None)):
            authoring._revise_deep_agent_skill(None, draft=draft, base=dict(skill_id='single', version_id='old'), user_id='owner', is_admin=True)
        meta = create.call_args.args[2]['authoring_meta']
        self.assertTrue(meta['table_batch_intent']==dict(draft_id='revision_table',base_version_id='old'), 'exact revision baseline')
        self.assertNotIn('table_batch_entry', meta)
        self.assertTrue(loads_json(original['authoring_meta_json'], {})['table_batch_entry']['skill_version_id']=='batch-old')

    def test_preserved_revision_removes_old_backlink_and_carries_baseline(self):
        original = dict(runtime_mode='default', authoring_meta_json=dumps_json(dict(
            schema_version='general_authoring_apply_v1', table_batch_intent=dict(draft_id='first'),
            table_batch_entry=dict(skill_id='batch',skill_version_id='old-batch',single_version_id='old'))))
        original['authoring_bundle_json'] = dumps_json(dict(authoring_meta=loads_json(original['authoring_meta_json'], {}), kept='original'))
        draft = dict(draft_id='revision', request_id='request', object_type='skill', skill_spec=dict(prompt_template='合成新要求'))
        with patch.object(authoring, 'fetch_one', return_value=original), \
             patch.object(authoring, '_stage_deep_agent_package', return_value=('package', '/tmp/synthetic-bundle')), \
             patch.object(authoring, 'execute') as execute:
            authoring._revise_preserved_skill(None, draft=draft, base=dict(skill_id='single',version_id='old'), user_id='owner', is_admin=True)
        query, params = execute.call_args.args[1:]
        columns = query.split('(',1)[1].split(')',1)[0].split(', ')
        meta = loads_json(params[columns.index('authoring_meta_json')], {})
        self.assertTrue(meta['table_batch_intent']==dict(draft_id='revision_table',base_version_id='old'), 'exact preserved baseline')
        self.assertNotIn('table_batch_entry', meta)

        bundle = loads_json(params[columns.index('authoring_bundle_json')], {})
        self.assertTrue(bundle['authoring_meta']['table_batch_intent']==meta['table_batch_intent'], 'pending mirror intent')
        self.assertNotIn('table_batch_entry', bundle['authoring_meta'])
        self.assertTrue(bundle['kept']=='original')
