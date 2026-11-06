"""Synthetic PG export -> activated incremental release; no model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
import uuid
import zipfile

from psycopg import sql
from app.core.database import fetch_one, fetch_all, dumps_json, loads_json
from app.core.config import get_settings
from app.services import content_deployment_service as deployment
from app.services import content_release_service as release
from app.services.content_release_contract import ContentReleaseError
from app.services.general_skill_release_codec import (
    GENERAL_SKILL_CAPABILITY, _SKILL_CONTENT, check_general_skill_metadata_upgrade,
)
from tests.unit import test_content_general_lifecycle as lifecycle
from tests.unit.test_content_release_general_export import snapshot


class MetadataPolicyTests(unittest.TestCase):
    def test_every_projected_skill_field_uses_explicit_allowlist(self):
        for field in _SKILL_CONTENT:
            with self.subTest(field=field):
                if field == 'skill_name':
                    check_general_skill_metadata_upgrade({field: 'old'}, {field: 'new'})
                else:
                    with self.assertRaisesRegex(ContentReleaseError, 'skill_configuration_changed') as caught:
                        check_general_skill_metadata_upgrade({field: 'old'}, {field: 'new'})
                    self.assertEqual(caught.exception.detail, field)

    def test_new_or_removed_fields_fail_closed(self):
        for old, new in [({}, {'future': None}), ({'future': None}, {})]:
            with self.assertRaises(ContentReleaseError):
                check_general_skill_metadata_upgrade(old, new)


class RenameReleasePGTests(unittest.TestCase):
    setUpClass = classmethod(lifecycle.GeneralLifecyclePGTests.setUpClass.__func__)

    def exported(self, *, batch=True, single_changes=None, batch_changes=None, description=False):
        """Separate source inventory in a private PG schema, real exporter/archives.

        Shared target export/receipt tables allow real receipt import. Only source
        skills/versions/bindings are shadowed, so target rows cannot collide with
        the source codes and cannot be mistaken for source data.
        """
        self.batch_required = batch
        path = self.archive()
        with zipfile.ZipFile(path) as package:
            p = json.loads(package.read('payload/general/asset.json'))
            b = json.loads(package.read('payload/batch/workflow.json')) if batch else None
        p['skill'].update(single_changes or {})
        if b:
            b['skill'].update(batch_changes or {})
        if description:
            for payload in (p, b) if b else (p,):
                payload['version']['clinical_intent'] = '合成能力的新说明'
                payload['version']['authoring_meta']['brief'] = '合成展示说明'
                payload['version']['authoring_bundle']['authoring_meta']['brief'] = '合成展示说明'
        schema = 'rename_source_' + uuid.uuid4().hex
        self.conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        try:
            for table in ('skills', 'skill_versions', 'skill_kb_bindings', 'skill_data_tables'):
                self.conn.execute(sql.SQL('CREATE TABLE {}.{} (LIKE {}.{} INCLUDING ALL)').format(
                    sql.Identifier(schema), sql.Identifier(table), sql.Identifier(self.schema), sql.Identifier(table)))
            self.conn.execute(sql.SQL('SET search_path TO {}, {}').format(sql.Identifier(schema), sql.Identifier(self.schema)))
            source_single = self.source_skill
            source_batch = 'source-batch'
            pairs = [(p, source_single, 'source-version')]
            if b:
                pairs.append((b, source_batch, 'source-batch-version'))
            for payload, sid, vid in pairs:
                skill = self.insert_source(schema, 'skills', dict(payload['skill'], skill_id=sid,
                    created_at='fixture', updated_at='fixture', status='published', owner_user_id='pr3-owner'))
                version = deepcopy(payload['version'])
                version.update(skill_id=sid, skill_version_id=vid, is_published=1,
                               source_type='api', source_ref=None, snapshot_path=None, snapshot_digest=None,
                               created_at='fixture', version_label='source-v1')
                version['authoring_meta'].pop('content_release', None)
                if payload is b:
                    from app.services.general_workflow_v2_service import compile_workflow_v2_for_version
                    status, issues, graph = compile_workflow_v2_for_version(self.conn, parent_skill=skill,
                        workflow_definition=b['editable_definition'], user_id='pr3-owner', is_admin=True,
                        freeze_dependencies=True)
                    self.assertNotEqual(status, 'error', issues)
                    self.assertFalse(issues)
                    version['compiled_dsl'] = graph
                raw = self.insert_source(schema, 'skill_versions', version)
                directory = snapshot(get_settings().storage_root, skill, raw)
                self.conn.execute('UPDATE skill_versions SET snapshot_path=%s,snapshot_digest=%s WHERE skill_version_id=%s',
                                  (str(directory), raw['snapshot_digest'], vid))
            result = release.create_content_release(self.conn, source_environment_key='source-a',
                target_environment_key=self.target, target_git_commit_sha=deployment.current_build_git_commit(),
                target_schema_capabilities=['content_release_v1', GENERAL_SKILL_CAPABILITY],
                selections=[dict(family='general_skill', skill_id=source_single, skill_version_id='source-version')],
                created_by='pr3-owner')
            rid = result['release_id']
            result = release.preflight_content_release(self.conn, rid)
            self.assertEqual(result['status'], 'preflight_passed', result)
            result = release.export_content_release(self.conn, rid)
            self.assertEqual(result['status'], 'exported', result)
            archive = release.content_release_download_path(self.conn, rid)
        finally:
            from psycopg.pq import TransactionStatus
            if self.conn.info.transaction_status == TransactionStatus.INERROR:
                self.conn.rollback()
            self.conn.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(self.schema)))
            self.conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))
        self.conn.commit()
        return archive

    def insert_source(self, schema, table, values):
        columns = {row['column_name'] for row in fetch_all(self.conn,
            'SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s',
            (schema, table))}
        raw = {}
        for key, value in values.items():
            column = key if key in columns else key + '_json'
            if column in columns:
                raw[column] = dumps_json(value) if column.endswith('_json') and not isinstance(value, str) else value
        self.conn.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(sql.Identifier(table),
            sql.SQL(',').join(map(sql.Identifier, raw)), sql.SQL(',').join(sql.Placeholder() for _ in raw)),
            tuple(raw.values()))
        identity = 'skill_id' if table == 'skills' else 'skill_version_id'
        return fetch_one(self.conn, f'SELECT * FROM {table} WHERE {identity}=%s', (raw[identity],))

    def activate_archive(self, path, *, batch=True, backup=None):
        dep = self.upload(path)
        pre = self.preflight(dep, backup)
        self.assertEqual(pre['status'], 'preflight_passed', pre['blockers'])
        result = self.install(dep)
        self.assertEqual(result['status'], 'validation_required', result)
        single = self.single(result)
        result = self.validate(dep, single, self.proof(dep, single))
        if batch:
            result = deployment.prepare_general_batch(self.conn, dep)
            self.assertEqual(result['status'], 'validation_required', result)
            item = self.batch(result)
            result = self.validate(dep, item, self.proof(dep, item, workflow=True))
        self.assertEqual(result['status'], 'ready_to_activate', result)
        result = deployment.activate_content_deployment(self.conn, dep)
        self.conn.commit()
        self.assertEqual(result['status'], 'activated', result)
        self.assertFalse(deployment.get_content_write_fence(self.conn)['active'])
        accepted = release.import_content_target_receipt(self.conn, receipt=result['receipt'], imported_by='pr3-owner')
        self.assertTrue(accepted['accepted'])
        self.conn.commit()
        return result

    def baseline(self, batch=True):
        self.payload['version']['input_schema'] = {'fields': [dict(key='input', type='text', label='Input', required=True)]}
        self.payload['version']['output_schema']['result_contract'] = {'kind': 'text'}
        old = self.activate_archive(self.exported(batch=batch), batch=batch)
        self.backup = dict(status='verified', target_environment_key=self.target, backup_id='fixture-backup',
            manifest_hash='sha256:' + 'b' * 64, current_release_id=old['release_id'],
            current_desired_state_hash=old['desired_state_hash'], current_receipt_id=old['receipt']['receipt_id'])
        return old

    def test_real_export_incremental_rename_single_and_batch(self):
        old = self.baseline()
        name = 'PPI处方点评·' + uuid.uuid4().hex
        path = self.exported(single_changes={'skill_name': name}, batch_changes={'skill_name': name + '表格批量'})
        with zipfile.ZipFile(path) as package:
            manifest = json.loads(package.read('manifest.json'))
        self.assertEqual(manifest['based_on']['receipt_id'], old['receipt']['receipt_id'])
        new = self.activate_archive(path, backup=self.backup)
        for family, expected in [('general_skill', name), ('general_workflow_v2', name + '表格批量')]:
            before = next(i for i in old['items'] if i['family'] == family)['target_refs']
            item = next(i for i in new['items'] if i['family'] == family)
            refs = item['target_refs']
            self.assertEqual(refs['skill_id'], before['skill_id'])
            self.assertNotEqual(refs['skill_version_id'], before['skill_version_id'])
            self.assertEqual(fetch_one(self.conn, 'SELECT skill_name FROM skills WHERE skill_id=%s',
                                      (refs['skill_id'],))['skill_name'], expected)
            if family == 'general_skill':
                deployment._check_general_target(self.conn, item, refs, published=True)
            else:
                deployment._check_general_batch_target(self.conn, item, refs, published=True)

    def test_real_export_single_only_rename_and_version_descriptions(self):
        self.baseline(batch=False)
        name = '说明测试' + uuid.uuid4().hex
        new = self.activate_archive(self.exported(batch=False, single_changes={'skill_name': name}, description=True),
                                    batch=False, backup=self.backup)
        refs = self.single(new)['target_refs']
        row = fetch_one(self.conn, 'SELECT clinical_intent,authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
                        (refs['skill_version_id'],))
        self.assertEqual(row['clinical_intent'], '合成能力的新说明')
        self.assertEqual(loads_json(row['authoring_meta_json'], {})['brief'], '合成展示说明')

    def test_batch_only_rename_reproduces_the_prepare_failure_path(self):
        old = self.baseline()
        name = 'PPI处方点评·表格批量' + uuid.uuid4().hex
        new = self.activate_archive(self.exported(batch_changes={'skill_name': name}), backup=self.backup)
        before = self.batch(old)['target_refs']
        refs = self.batch(new)['target_refs']
        self.assertEqual(refs['skill_id'], before['skill_id'])
        self.assertEqual(fetch_one(self.conn, 'SELECT skill_name FROM skills WHERE skill_id=%s',
                                  (refs['skill_id'],))['skill_name'], name)

    def test_install_rechecks_name_collision_before_acquiring_maintenance(self):
        self.baseline()
        name = '晚到冲突' + uuid.uuid4().hex
        dep = self.upload(self.exported(batch_changes={'skill_name': name}))
        pre = self.preflight(dep, self.backup)
        self.assertEqual(pre['status'], 'preflight_passed', pre)
        from app.services.skill_service import create_skill
        create_skill(self.conn, dict(self.payload['skill'], skill_code='late_' + uuid.uuid4().hex, skill_name=name))
        self.conn.commit()
        versions = fetch_all(self.conn, 'SELECT skill_version_id,is_published FROM skill_versions ORDER BY skill_version_id')
        with self.assertRaisesRegex(ContentReleaseError, 'general_skill_upgrade_name_collision'):
            self.install(dep)
        self.assertFalse(deployment.get_content_write_fence(self.conn)['active'])
        self.assertEqual(versions, fetch_all(self.conn,
            'SELECT skill_version_id,is_published FROM skill_versions ORDER BY skill_version_id'))

    def test_batch_version_descriptions_survive_incremental_activation(self):
        self.baseline()
        new = self.activate_archive(self.exported(description=True), backup=self.backup)
        refs = self.batch(new)['target_refs']
        row = fetch_one(self.conn, 'SELECT clinical_intent,authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
                        (refs['skill_version_id'],))
        self.assertEqual(row['clinical_intent'], '合成能力的新说明')
        self.assertEqual(loads_json(row['authoring_meta_json'], {})['brief'], '合成展示说明')

    def test_single_and_batch_target_name_drift_still_blocks_preflight(self):
        old = self.baseline()
        path = self.exported()
        for family in ('general_skill', 'general_workflow_v2'):
            with self.subTest(family=family):
                refs = next(i for i in old['items'] if i['family'] == family)['target_refs']
                before = fetch_one(self.conn, 'SELECT skill_name FROM skills WHERE skill_id=%s', (refs['skill_id'],))
                self.conn.execute('UPDATE skills SET skill_name=%s WHERE skill_id=%s',
                                  ('drift_' + uuid.uuid4().hex, refs['skill_id']))
                self.conn.commit()
                dep = self.upload(path)
                pre = self.preflight(dep, self.backup)
                self.assertEqual(pre['status'], 'preflight_failed')
                expected = ('general_skill' if family == 'general_skill' else 'general_batch') + '_target_content_drift'
                self.assertIn(expected, [b['code'] for b in pre['blockers']])
                self.assertFalse(deployment.get_content_write_fence(self.conn)['active'])
                self.conn.execute('UPDATE skills SET skill_name=%s WHERE skill_id=%s',
                                  (before['skill_name'], refs['skill_id']))
                self.conn.commit()

    def rejected(self, changes, *, family='general_skill', collision=False):
        old = self.baseline()
        kwargs = {'single_changes' if family == 'general_skill' else 'batch_changes': changes}
        path = self.exported(**kwargs)
        if collision:
            from app.services.skill_service import create_skill
            create_skill(self.conn, dict(self.payload['skill'], skill_code='unmanaged_' + uuid.uuid4().hex,
                                       skill_name=changes['skill_name']))
            self.conn.commit()
        versions = fetch_all(self.conn, 'SELECT skill_version_id,is_published FROM skill_versions ORDER BY skill_version_id')
        dep = self.upload(path)
        pre = self.preflight(dep, self.backup)
        self.assertEqual(pre['status'], 'preflight_failed')
        expected = 'general_skill_upgrade_name_collision' if collision else 'general_skill_upgrade_skill_configuration_changed'
        self.assertIn(expected, [b['code'] for b in pre['blockers']], pre['blockers'])
        self.assertFalse(deployment.get_content_write_fence(self.conn)['active'])
        with self.assertRaises(ContentReleaseError):
            self.install(dep)
        self.assertEqual(versions, fetch_all(self.conn,
            'SELECT skill_version_id,is_published FROM skill_versions ORDER BY skill_version_id'))
        self.assertEqual(deployment.get_content_deployment(self.conn, old['deployment_id'])['status'], 'activated')

    def test_single_semantics_rejected_before_install(self):
        self.rejected({'default_launch_contract': {'changed': True}})

    def test_batch_semantics_rejected_before_single_publish(self):
        self.rejected({'default_launch_contract': {'changed': True}}, family='general_workflow_v2')

    def test_single_unmanaged_name_conflict_rejected(self):
        self.rejected({'skill_name': '冲突' + uuid.uuid4().hex}, collision=True)

    def test_batch_unmanaged_name_conflict_rejected(self):
        self.rejected({'skill_name': '冲突' + uuid.uuid4().hex}, family='general_workflow_v2', collision=True)

    def test_incoming_single_and_batch_duplicate_names_rejected_before_install(self):
        self.baseline()
        name = '包内重名' + uuid.uuid4().hex
        path = self.exported(single_changes={'skill_name': name}, batch_changes={'skill_name': name})
        dep = self.upload(path)
        pre = self.preflight(dep, self.backup)
        self.assertEqual(pre['status'], 'preflight_failed')
        self.assertIn('general_skill_upgrade_name_collision', [b['code'] for b in pre['blockers']])
        self.assertFalse(deployment.get_content_write_fence(self.conn)['active'])


# Fixture helpers only; do not rediscover the existing lifecycle test methods.
for name, value in lifecycle.GeneralLifecyclePGTests.__dict__.items():
    if not name.startswith('test_') and name not in {'setUpClass', '__module__', '__doc__'} and callable(value):
        if name not in RenameReleasePGTests.__dict__:
            setattr(RenameReleasePGTests, name, value)
