"""BIN-PR4: exact file facts at snapshot/resources/codec/adapter boundaries."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.core.config import get_settings
from app.services import authoring_bundle_asset_service as assets
from app.services import skill_snapshot_service as snapshots
from app.services import skill_resources_service as resources
from app.services import general_skill_release_codec as codec
from app.services.content_release_contract import ContentReleaseError, sha256_uri
from tests.support.binary_bundle_fixture import binary_bundle_fixture, write_bundle
from tests.unit.test_general_skill_release_codec import fixture


class SnapshotResourcesTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory()); self.root = Path(self.temp).resolve()
        self.files = binary_bundle_fixture(); self.bundle = self.root / 'draft'
        write_bundle(self.bundle, self.files)
        self.meta = assets.rebuild_imported_bundle_assets(self.bundle, skill_id='s', version_id='v')
        self.meta['result_files'][0]['source_file_id'] = 'audit-only-file'
        self.version = dict(skill_version_id='v', skill_id='s', bundle_root_path=str(self.bundle),
                            authoring_meta_json=json.dumps({'bundle_assets': self.meta}))
        self.settings = replace(get_settings(), storage_root=self.root)
        self.enterContext(patch.object(snapshots, 'get_settings', return_value=self.settings))
        self.enterContext(patch.object(snapshots, 'fetch_one', side_effect=lambda c,q,p: self.version if 'skill_versions' in q else {'skill_name':'Fixture'}))
        self.db_write = self.enterContext(patch.object(snapshots, 'execute'))

    def create(self):
        return snapshots.create_version_snapshot(None, 's', 'v')

    def test_snapshot_bytes_manifest_and_retry_identical(self):
        manifest = self.create()
        self.assertEqual(self.create(), manifest)
        root = self.root / 'skill-snapshots/s/v/bundle'
        self.assertEqual({p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob('*') if p.is_file()}, self.files)
        self.assertEqual({f['path']:(f['size'],f['sha256']) for f in manifest['bundle_files']},
                         {f['path']:(f['size_bytes'],f['sha256']) for f in self.meta['result_files']})

    def test_draft_missing_extra_changed_fail_before_snapshot_write(self):
        for change in ('missing', 'extra', 'changed'):
            with self.subTest(change=change):
                write_bundle(self.bundle, self.files)
                p = self.bundle / 'images/d.png'
                if change == 'missing': p.unlink()
                elif change == 'extra': (self.bundle/'extra.txt').write_bytes(b'extra')
                else: p.write_bytes(b'changed')
                with self.assertRaises(ValueError): self.create()
                self.assertFalse((self.root / 'skill-snapshots/s/v').exists())
                (self.bundle/'extra.txt').unlink(missing_ok=True)
        self.db_write.assert_not_called()

    def test_copy_manifest_missing_extra_changed_cleanup_then_retry(self):
        original = snapshots._copy_bundle_files
        for change in ('missing', 'extra', 'changed'):
            with self.subTest(change=change):
                def damaged(root, source):
                    entries = original(root, source)
                    if change == 'missing': entries.pop()
                    elif change == 'extra': (root/'bundle/extra.txt').write_bytes(b'extra')
                    else: (root/'bundle/images/d.png').write_bytes(b'changed')
                    return entries
                with patch.object(snapshots, '_copy_bundle_files', side_effect=damaged), self.assertRaises(ValueError): self.create()
                self.assertFalse((self.root/'skill-snapshots/s/v').exists())
        self.create()

    def test_existing_corrupted_snapshot_never_overwritten_or_resynced(self):
        self.create(); root = self.root/'skill-snapshots/s/v'
        for path in ('bundle/images/d.png', 'source/authoring_meta.json'):
            old = (root/path).read_bytes(); (root/path).write_bytes(b'corrupt')
            self.db_write.reset_mock()
            with self.assertRaises(ValueError): self.create()
            self.assertEqual((root/path).read_bytes(), b'corrupt')
            self.db_write.assert_not_called(); (root/path).write_bytes(old)
        (root/'manifest.json').unlink()
        with self.assertRaises(ValueError): self.create()
        self.assertTrue((root/'bundle/images/d.png').exists())

    def group(self, content=True):
        return resources._exact_file_group(None, 's', self.version, viewer_user_id='owner', can_read_content=content, is_admin=True)

    def test_exact_draft_and_snapshot_hash_source_acl_and_binary_preview(self):
        for published in (False, True):
            if published: self.create()
            result = self.group(); self.assertEqual(result['state'], 'ready')
            items = {f['path']:f for f in result['items']}
            for path,data in self.files.items():
                self.assertEqual(items[path]['sha256'],sha256_uri(data)[7:])
                self.assertEqual(items[path]['source'],'snapshot_bundle' if published else 'version_bundle')
            for path in ('images/d.png','references/gb.txt','assets/templates/a.xlsx'):
                self.assertIsNone(items[path]['content'])
            summary = self.group(False)
            self.assertTrue(all(f['content'] is None and 'source_file_id' not in f for f in summary['items']))
        (self.root/'skill-snapshots/s/v/bundle/images/d.png').write_bytes(b'drift')
        self.assertEqual(self.group()['reason_code'], 'bundle_integrity_mismatch')

    def test_draft_package_acl_before_file_facts(self):
        self.version['package_id']='private'
        with patch.object(resources,'get_skill_package',return_value=None):
            self.assertEqual(self.group()['reason_code'],'package_not_visible')


class CodecAssetsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.files = binary_bundle_fixture(); write_bundle(self.root, self.files)
        self.meta = assets.rebuild_imported_bundle_assets(self.root, skill_id='s',version_id='v')
        self.payload = fixture()
        self.payload['skill']['skill_kind']='package'
        self.payload['version'].update(runtime_mode='deep_agent',runtime_adapter='deep_agent')
        self.payload['version']['authoring_meta']['bundle_assets']=self.meta
        self.payload['bundle_files']=[dict(path=p,size_bytes=len(b),sha256=sha256_uri(b)) for p,b in sorted(self.files.items())]

    def test_provenance_changes_do_not_change_content_but_byte_facts_do(self):
        before = codec.general_skill_content_hash(self.payload)
        self.meta['baseline']['version_id']='other'
        self.meta['result_files'][0]['source_file_id']='disconnected-source'
        self.assertEqual(codec.general_skill_content_hash(self.payload),before)
        self.payload['bundle_files'][0]['sha256']=sha256_uri(b'drift')
        with self.assertRaisesRegex(ContentReleaseError,'bundle_assets_mismatch'):
            codec.general_skill_content_hash(self.payload)

    def test_form_source_business_text_retained_source_ids_and_confirmation_excluded(self):
        source = dict(assembler_version='authoring-form-assembler/v1', processing='material',
                      source_text='Public form text', choices={}, table_checks=[], form_draft_id='source-form',
                      source_revision=1, candidate_hash='source-hash', confirmed=True,
                      external_assets=[{'file_id':'disconnected'}], prepared_asset_digest='source-digest')
        self.payload['version']['authoring_meta']['form_source']=source
        before=codec.general_skill_content_hash(self.payload)
        source['form_draft_id']='other';source['confirmed']=False
        self.assertEqual(codec.general_skill_content_hash(self.payload),before)
        source['source_text']='Changed text'
        self.assertNotEqual(codec.general_skill_content_hash(self.payload),before)
        source['future_field']=False
        with self.assertRaisesRegex(ContentReleaseError,'unknown_field'):codec.general_skill_content_hash(self.payload)

    def test_only_exact_empty_general_import_marker_is_compatible(self):
        from tests.unit.test_content_release_general_export import rows
        from app.services.content_release_service import _general_configuration
        skill, version=rows('deep_agent')
        version['compiled_dsl_json']=json.dumps({'rules':[], 'compile_meta':{'general_skill':True}})
        self.assertNotIn('compiled_dsl',_general_configuration(skill,version)[1])
        for value in ({'rules':[{'id':'business'}], 'compile_meta':{'general_skill':True}},
                      {'rules':[], 'compile_meta':{'general_skill':True,'future_field':False}}):
            version['compiled_dsl_json']=json.dumps(value)
            with self.assertRaisesRegex(ContentReleaseError,'dependency_unsupported'):_general_configuration(skill,version)

    def test_unknown_nested_field_and_invalid_digest_fail(self):
        for target in (self.meta,self.meta['baseline'],self.meta['result_files'][0]):
            target['future_business_field']=False
            with self.assertRaisesRegex(ContentReleaseError,'unknown_field'): codec.general_skill_content_hash(self.payload)
            target.pop('future_business_field')
        self.meta['result_digest']='0'*64
        with self.assertRaisesRegex(ContentReleaseError,'bundle_assets_invalid'): codec.general_skill_content_hash(self.payload)

    def test_frozen_non_utf8_bytes_transport_and_legacy_rejection(self):
        self.payload['content_hash']=codec.general_skill_content_hash(self.payload)
        asset=dict(asset_type='skill',family='general_skill',asset_key='skill:'+self.payload['skill']['skill_code'],content_hash=self.payload['content_hash'],dependencies=[])
        codec.validate_general_skill_payload(self.payload,asset=asset,manifest_assets=[],bundle_bytes=self.files)
        self.payload['version']['authoring_meta'].pop('bundle_assets')
        self.payload['content_hash']=asset['content_hash']=codec.general_skill_content_hash(self.payload)
        with self.assertRaisesRegex(ContentReleaseError,'bundle_text_invalid'):
            codec.validate_general_skill_payload(self.payload,asset=asset,manifest_assets=[],bundle_bytes=self.files)


class AdapterContractTests(unittest.TestCase):
    def test_both_protocol_call_sites_reach_exact_readonly_docker_mount(self):
        from app.services import general_agent_runtime_service as code
        from app.services import deep_agent_tool_runtime_service as tool
        from app.services import sandbox_backend_adapter as adapter
        class Boundary(BaseException): pass
        class EagerForContract(tool.LazySandboxSessionManager):
            def __enter__(self): self.ensure('contract_read'); return self
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        bundle = root/'skill-snapshots/s/exact-v/bundle'; write_bundle(bundle,binary_bundle_fixture())
        settings=replace(get_settings(),sandbox_backend='docker',sandbox_host_storage_root='',
                         sandbox_staged_dir=str(root),deep_agent_planning=False)
        for runtime in (code,tool):
            with self.subTest(protocol=runtime.__name__), patch.object(runtime,'get_settings',return_value=settings), patch('app.core.config.get_settings',return_value=settings), patch.object(runtime,'stage_input_files',return_value=root), patch.object(tool,'LazySandboxSessionManager',EagerForContract), patch.object(adapter,'resolve_effective_backend',return_value='docker'), patch.object(adapter.subprocess,'run',side_effect=Boundary) as call:
                entry=code.run_deep_agent if runtime is code else tool.run_tool_runtime_agent
                with self.assertRaises(Boundary):
                    entry(run_id='contract',system_prompt='fixture',user_input='public',bound_files=[],agent_policy={},version_meta={'bundle_root_path':str(bundle)})
                command=call.call_args.args[0]
                self.assertIn(str(bundle)+':/skill:ro',command)
                self.assertIn('--network',command)
