from tests.support import test_env  # noqa: F401

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.services import authoring_bundle_asset_service as assets
from app.services.authoring_form_assembler import serialize_form_skill_md
from app.services.local_skill_package_service import LocalPackageUpload, _collect_uploaded_files
from app.services.portable_method_package_contract import build_checksums_manifest, validate_checksums_manifest


def skill(body='原始正文', protocol='tool_runtime_v1'):
    # Use the merged phase-1 PR2 owner, rather than a second serializer.
    return serialize_form_skill_md('附件能力', body).replace('tool_runtime_v1', protocol).encode('utf-8')


class BundleAssetTests(unittest.TestCase):
    def setUp(self):
        # The bundle reader refuses symlinks anywhere in a path; macOS's default
        # temp dir lives under the /var -> /private/var symlink, Linux's does not.
        self.enterContext(patch.object(tempfile, 'tempdir', os.path.realpath(tempfile.gettempdir())))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'baseline'
        self.root.mkdir()
        self.write('SKILL.md', skill())

    def write(self, path, payload):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)

    def freeze(self, **kwargs):
        return assets.freeze_bundle(self.root, skill_id='s1', version_id='v1', **kwargs)

    def op(self, action, target=None, upload=None, revision=1, **kwargs):
        frozen = self.freeze()
        entry = next((f for f in frozen.files if f.path == target), None)
        return assets.AssetOperation(operation_id=f'op{revision}', action=action, actor='u1', revision=revision,
                                     target_ref=entry.asset_ref if entry else None,
                                     before_sha256=entry.sha256 if entry else None, upload=upload, **kwargs)

    def upload(self, name='模板.xlsx', role='template', payload=b'PK\x03\x04\x00\xff'):
        source = Path(self.tmp.name) / 'library-bytes'
        source.write_bytes(payload)
        return assets.freeze_upload(source, file_id='f1', original_name=name, role=role)

    def test_ai_changes_one_paragraph_binary_bytes_hashes_and_old_directory_survive(self):
        binary = {'assets/template.xlsx': b'PK\x03\x04xlsx\x00\xff', 'assets/template.docx': b'PK\x03\x04docx\x00',
                  'references/source.pdf': b'%PDF-1.7\x00\xff', 'assets/image.png': b'\x89PNG\r\n\x1a\n\x00'}
        for path, payload in binary.items():
            self.write(path, payload)
        self.write('references/guide.md', '第一段\r\n第二段'.encode())
        baseline = self.freeze()
        for protocol in ('tool_runtime_v1', 'code_block_v1'):
            # The protocol is part of SKILL.md, so use its precise baseline.
            self.write('SKILL.md', skill(protocol=protocol))
            baseline = self.freeze()
            composed = assets.compose_bundle(baseline, skill_md=skill('改了正文一段', protocol),
                                            text_files={'references/guide.md': '第一段\r\n修改第二段'})
            uploads = [LocalPackageUpload(filename=Path(p).name, relative_path=p, content=b)
                       for p, b in composed.files.items()]
            imported_map, _ = _collect_uploaded_files(uploads)
            result = Path(self.tmp.name) / protocol
            result.mkdir()
            for path, payload in imported_map.items():
                target = result / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
            assets.verify_readback(result, composed)
            self.assertEqual(set(imported_map), {f.path for f in baseline.files})
            for path, payload in binary.items():
                self.assertEqual((result / path).read_bytes(), payload)
                self.assertEqual((self.root / path).read_bytes(), payload)
                entry = next(f for f in composed.result_files if f.path == path)
                self.assertEqual(entry.sha256, hashlib.sha256(payload).hexdigest())
                self.assertEqual(entry.size_bytes, len(payload))
                self.assertFalse(os.path.samefile(result / path, self.root / path))
            self.assertEqual((self.root / 'references/guide.md').read_bytes(), '第一段\r\n第二段'.encode())
            self.assertEqual((self.root / 'SKILL.md').read_bytes(), skill(protocol=protocol))

    def test_roundtrip_bom_crlf_gb18030_large_unknown_nul_and_omitted_files(self):
        payloads = {'README.md': b'\xef\xbb\xbfline\r\nend\r\n', 'references/gb.txt': '中文'.encode('gb18030'),
                    'references/large.txt': b'a' * 262145, 'assets/unknown.blob': b'ASCII',
                    'references/nul.txt': b'a\x00b', 'assets/fake.pdf': b'ASCII',
                    'source/not-projected.bin': b'raw\xff'}
        for path, payload in payloads.items():
            self.write(path, payload)
        frozen = self.freeze()
        self.assertEqual(dict(frozen.text_projection), {'README.md': '\ufeffline\r\nend\r\n'})
        composed = assets.compose_bundle(frozen, skill_md=skill(), text_files=dict(frozen.text_projection))
        for path, payload in payloads.items():
            self.assertEqual(composed.files[path], payload)
        omitted = assets.compose_bundle(frozen, skill_md=skill(), text_files={})
        self.assertEqual(omitted.files, composed.files)

    def test_projection_count_stable_order_and_total_utf8_bytes(self):
        for i in reversed(range(35)):
            self.write(f'references/{i:02}.md', b'text')
        frozen = self.freeze()
        self.assertEqual([p for p, _ in frozen.text_projection], [f'references/{i:02}.md' for i in range(32)])
        self.assertEqual(len(assets.compose_bundle(frozen, skill_md=skill()).files), 36)
        for path in self.root.glob('references/*'):
            path.unlink()
        for i in range(5):
            self.write(f'references/{i}.md', ('中' * 87381 + 'a').encode())
        frozen = self.freeze()
        self.assertEqual(len(frozen.text_projection), 4)
        self.assertEqual(sum(len(t.encode()) for _, t in frozen.text_projection), 1048576)

    def test_skill_only_and_binary_only_auxiliary_need_no_fake_text(self):
        for extra in (False, True):
            if extra:
                self.write('assets/a.xlsx', b'PK\x00')
            frozen = self.freeze()
            self.assertEqual(frozen.text_projection, ())
            self.assertIn('SKILL.md', assets.compose_bundle(frozen, skill_md=skill('改正文')).files)

    def test_exact_baseline_digest_identity_and_public_summary(self):
        self.write('assets/a.pdf', b'%PDF')
        a = self.freeze()
        b = assets.freeze_bundle(self.root, skill_id='s1', version_id='v2')
        self.assertNotEqual(a.manifest_digest, b.manifest_digest)
        self.assertEqual(a.manifest_digest, self.freeze().manifest_digest)
        summary = a.summary()
        self.assertEqual(summary['schema_version'], 'authoring_bundle_assets/v1')
        self.assertEqual(summary['baseline']['version_id'], 'v1')
        self.assertNotIn(str(self.root), json.dumps(summary))
        self.assertNotIn('inode', json.dumps(summary))
        self.assertEqual(len({f.asset_ref for f in a.files}), len(a.files))

    def test_full_path_rejection_and_collisions(self):
        invalid = ('', '/a.md', 'a//b.md', './a.md', 'a/../b.md', 'a\\b.md', 'C:/a.md', '//server/a',
                   'a\x00.md', 'a\n.md', '.env', 'a/.cache/x', 'a/__pycache__/x', 'secrets.txt', 'id_rsa', ' a.md')
        for path in invalid:
            with self.subTest(path=path), self.assertRaises(assets.BundleAssetError):
                assets.validate_paths([path])
        for paths in (['A.md', 'a.md'], ['é.md', 'e\u0301.md'], ['a', 'a/b.md'], ['A', 'a/b.md'],
                      ['SKILL.md', 'skill.MD'], ['a.md', 'a.md'], ['assets/SKILL.md'], ['CHECKSUMS.JSON']):
            with self.subTest(paths=paths), self.assertRaises(assets.BundleAssetError):
                assets.validate_paths(paths)
        assets.validate_paths(['SKILL.md', 'README.md', 'references/中文.md', 'skill.pkg.json', 'checksums.json'])

    def test_symlink_root_ancestor_directory_file_and_special_files_rejected(self):
        outside = Path(self.tmp.name) / 'outside'
        outside.mkdir()
        (outside / 'x').write_bytes(b'x')
        for target in (outside, outside / 'x'):
            link = self.root / 'link'
            link.symlink_to(target)
            with self.assertRaises(assets.BundleAssetError):
                self.freeze()
            link.unlink()
        link = Path(self.tmp.name) / 'root-link'
        link.symlink_to(self.root)
        for root in (link, link / 'subdir'):
            with self.assertRaises(assets.BundleAssetError):
                assets.freeze_bundle(root, skill_id='s1', version_id='v1')
        fifo = self.root / 'fifo'
        os.mkfifo(fifo)
        with self.assertRaises(assets.BundleAssetError):
            self.freeze()

    def test_missing_permission_change_bytes_same_bytes_inode_add_remove_and_mid_copy_drift(self):
        self.write('assets/a.pdf', b'old')
        frozen = self.freeze()
        path = self.root / 'assets/a.pdf'
        for action in ('modify', 'replace_inode', 'remove', 'add', 'permission'):
            with self.subTest(action=action):
                frozen = self.freeze()
                old = path.read_bytes()
                if action == 'modify':
                    path.write_bytes(b'new')
                elif action == 'replace_inode':
                    staged = path.with_suffix('.swap')
                    staged.write_bytes(old)
                    staged.replace(path)
                elif action == 'remove':
                    path.unlink()
                elif action == 'add':
                    self.write('assets/extra.pdf', b'extra')
                else:
                    path.chmod(0)
                with self.assertRaises(assets.BundleAssetError):
                    assets.compose_bundle(frozen, skill_md=skill())
                path.chmod(0o600) if path.exists() else None
                path.write_bytes(old)
                (self.root / 'assets/extra.pdf').unlink(missing_ok=True)
        frozen = self.freeze()
        real = assets._read_regular
        def drift(*args):
            result = real(*args)
            if args[1] == 'assets/a.pdf':
                path.write_bytes(b'changed after read')
            return result
        with patch.object(assets, '_read_regular', side_effect=drift), self.assertRaises(assets.BundleAssetError):
            assets.compose_bundle(frozen, skill_md=skill())

    def test_full_package_count_single_total_boundaries_and_utf8(self):
        for i in range(255):
            self.write(f'assets/{i}.bin', b'')
        self.assertEqual(len(self.freeze().files), 256)
        self.write('assets/256.bin', b'')
        with self.assertRaisesRegex(assets.BundleAssetError, 'file_count'):
            self.freeze()
        (self.root / 'assets/256.bin').unlink()
        with self.assertRaisesRegex(assets.BundleAssetError, 'file_count'):
            assets.compose_bundle(self.freeze(), skill_md=skill(), text_files={'new.md': 'x'})
        # Exact actual 10/50 MiB limits; the rest of the package also counts.
        for p in self.root.glob('assets/*'):
            p.unlink()
        self.write('assets/one.bin', b'x' * assets.MAX_SINGLE_FILE_BYTES)
        frozen = self.freeze()
        self.assertEqual(frozen.files[1].size_bytes, assets.MAX_SINGLE_FILE_BYTES)
        with (self.root / 'assets/one.bin').open('ab') as f:
            f.write(b'x')
        with self.assertRaisesRegex(assets.BundleAssetError, 'single_file'):
            self.freeze()
        (self.root / 'assets/one.bin').unlink()
        remaining = assets.MAX_BUNDLE_TOTAL_BYTES - len(skill())
        for i in range(5):
            n = min(remaining, assets.MAX_SINGLE_FILE_BYTES)
            self.write(f'assets/{i}.bin', b'x' * n)
            remaining -= n
        self.assertEqual(sum(f.size_bytes for f in self.freeze().files), assets.MAX_BUNDLE_TOTAL_BYTES)
        with self.assertRaisesRegex(assets.BundleAssetError, 'total_bytes'):
            assets.compose_bundle(self.freeze(), skill_md=skill('更长的文字'))
        self.write('assets/extra.bin', b'x')
        with self.assertRaisesRegex(assets.BundleAssetError, 'total_bytes'):
            self.freeze()

    def test_stat_size_misreport_still_bounded_by_actual_read(self):
        self.write('assets/big.bin', b'x' * 20)
        real_stat = os.fstat
        def wrong_size(fd):
            result = real_stat(fd)
            if result.st_size == 20:
                fields = list(result)
                fields[6] = 1
                return os.stat_result(fields)
            return result
        with patch.object(assets, 'MAX_SINGLE_FILE_BYTES', 10), patch.object(assets.os, 'fstat', side_effect=wrong_size):
            with self.assertRaises(assets.BundleAssetError):
                assets._read_regular(self.root, 'assets/big.bin')

    def test_candidate_readonly_reserved_deleted_and_binary_creation_guards(self):
        self.write('assets/a.xlsx', b'PK')
        self.write('references/large.txt', b'x' * 262145)
        frozen = self.freeze()
        for path in ('assets/a.xlsx', 'assets/new.pdf', 'assets/new.blob', 'SKILL.md', 'skill.pkg.json',
                     'checksums.json', 'references/large.txt'):
            with self.subTest(path=path), self.assertRaises(assets.BundleAssetError):
                assets.compose_bundle(frozen, skill_md=skill(), text_files={path: 'model text'})
        for content in ('a\x00b', '中' * 87382):
            with self.assertRaises(assets.BundleAssetError):
                assets.compose_bundle(frozen, skill_md=skill(), text_files={'new.md': content})
        with self.assertRaises(assets.BundleAssetError):
            assets.compose_bundle(frozen, skill_md=skill(), text_files={f'{i}.md': 'x' for i in range(33)})
        with self.assertRaises(assets.BundleAssetError):
            assets.compose_bundle(frozen, skill_md=skill(), text_files={f'{i}.md': 'x' * 262144 for i in range(5)})
        self.write('guide.md', b'old')
        frozen = self.freeze()
        delete = self.op('delete', 'guide.md', confirmed=True)
        with self.assertRaisesRegex(assets.BundleAssetError, 'deleted'):
            assets.compose_bundle(frozen, skill_md=skill(), operations=[delete], text_files={'guide.md': 'back'})

    def test_four_library_roles_mapping_names_and_frozen_source_drift(self):
        for role, prefix in [('input_sample', 'assets/samples/input'), ('output_sample', 'assets/samples/output'),
                             ('template', 'assets/templates'), ('reference', 'references')]:
            upload = self.upload(role=role)
            self.assertEqual(upload.path, f'{prefix}/模板.xlsx')
            result = assets.compose_bundle(self.freeze(), skill_md=skill(), operations=[self.op('add', upload=upload)])
            entry = next(f for f in result.result_files if f.path == upload.path)
            self.assertEqual(entry.source_file_id, 'f1')
            self.assertEqual(result.files[upload.path], upload.source.read_bytes())
        for name in ('../a.xlsx', 'a/b.xlsx', 'a\\b.xlsx', '/a.xlsx', 'C:a.xlsx', 'a\n.xlsx', '.env',
                     'SKILL.md', 'checksums.json', 'skill.pkg.json', 'secrets.xlsx', 'config.yaml', 'skill.txt'):
            with self.subTest(name=name), self.assertRaises(assets.BundleAssetError):
                self.upload(name=name)
        for role in ('script', 'readme', 'reference_original'):
            with self.assertRaises(assets.BundleAssetError):
                self.upload(role=role)
        upload = self.upload()
        upload.source.write_bytes(b'drift')
        with self.assertRaises(assets.BundleAssetError):
            assets.compose_bundle(self.freeze(), skill_md=skill(), operations=[self.op('add', upload=upload)])

    def test_user_operations_target_hash_revision_confirm_actor_id_and_no_implicit_replace(self):
        self.write('assets/templates/模板.xlsx', b'old')
        frozen = self.freeze()
        upload = self.upload()
        with self.assertRaises(assets.BundleAssetError):
            assets.compose_bundle(frozen, skill_md=skill(), operations=[self.op('add', upload=upload)])
        op = self.op('replace', 'assets/templates/模板.xlsx', upload=upload)
        result = assets.compose_bundle(frozen, skill_md=skill(), operations=[op])
        self.assertEqual(result.files[upload.path], upload.source.read_bytes())
        self.assertEqual(result.asset_revision, 1)
        self.assertEqual(result.operations[0]['before_sha256'], op.before_sha256)
        for bad in (replace(op, before_sha256='0' * 64), replace(op, target_ref='unknown'), replace(op, revision=2),
                    replace(op, actor=''), replace(op, operation_id=''), replace(op, action='rename'),
                    replace(op, action='delete', upload=None, confirmed=False)):
            with self.subTest(bad=bad), self.assertRaises(assets.BundleAssetError):
                assets.compose_bundle(frozen, skill_md=skill(), operations=[bad])
        with self.assertRaises(assets.BundleAssetError):
            assets.compose_bundle(frozen, skill_md=skill(), operations=[op, replace(op, revision=2)])
        delete = self.op('delete', upload.path, confirmed=True)
        result = assets.compose_bundle(frozen, skill_md=skill(), operations=[delete])
        self.assertNotIn(upload.path, result.files)
        self.assertEqual((self.root / upload.path).read_bytes(), b'old')
        self.assertEqual(upload.source.read_bytes(), b'PK\x03\x04\x00\xff')

    def test_checksums_old_invalid_unknown_schema_and_new_canonical_recompute(self):
        manifest_bytes = b'{ "runtime_mode": "deep_agent", "package_hash": "old" }\n'
        self.write('skill.pkg.json', manifest_bytes)
        self.write('guide.md', b'old')
        old = {p.relative_to(self.root).as_posix(): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.write('checksums.json', json.dumps(build_checksums_manifest(old)).encode())
        frozen = self.freeze()
        self.assertFalse(next(f for f in frozen.files if f.path == 'skill.pkg.json').editable)
        result = assets.compose_bundle(frozen, skill_md=skill('new'), text_files={'guide.md': 'new'})
        self.assertEqual(result.files['skill.pkg.json'], manifest_bytes)
        self.assertEqual(validate_checksums_manifest(json.loads(result.files['checksums.json']), result.files), [])
        self.assertNotEqual(result.files['checksums.json'], (self.root / 'checksums.json').read_bytes())
        self.write('guide.md', b'changed')
        with self.assertRaisesRegex(assets.BundleAssetError, 'checksums'):
            self.freeze()
        self.write('checksums.json', b'{"files": []}')
        with self.assertRaisesRegex(assets.BundleAssetError, 'checksums'):
            self.freeze()

    def test_manifest_runtime_config_conflicts_and_unsupported_compiled_signed_formats(self):
        for manifest in ({'runtime_mode': 'default'}, {'execution_protocol': 'code_block_v1'},
                         {'suggested_runtime_mode': 'default'}, {'suggested_execution_protocol': 'code_block_v1'},
                         {'output_schema': {}}, {'agent_policy': {'max_steps': 10}},
                         {'schema_version': 'unknown/v1'}, {'pack_format': 'clinical_method_bundle'},
                         {'signature': 'signed'}, {'compiled': True}, {'package_hash': 'signed-without-checksums'}):
            self.write('skill.pkg.json', json.dumps(manifest).encode())
            with self.subTest(manifest=manifest), self.assertRaises(assets.BundleAssetError):
                self.freeze()
        self.write('skill.pkg.json', b'{"evidence_required": true}')
        with self.assertRaisesRegex(assets.BundleAssetError, 'manifest_conflict'):
            self.freeze(declarations={'evidence_required': False})
        self.freeze(declarations={'evidence_required': True})
        self.write('skill.pkg.json', b'[]')
        with self.assertRaises(assets.BundleAssetError):
            self.freeze()
        (self.root / 'skill.pkg.json').unlink()
        self.write('compiled/runtime_bundle.json', b'{}')
        with self.assertRaises(assets.BundleAssetError):
            self.freeze()

    def test_readback_missing_extra_modified_and_result_digest_provenance(self):
        self.write('guide.md', b'old')
        frozen = self.freeze()
        result = assets.compose_bundle(frozen, skill_md=skill())
        assets.verify_readback(self.root, result)
        self.assertEqual(result.result_digest, assets.compose_bundle(frozen, skill_md=skill()).result_digest)
        for change in ('missing', 'extra', 'modified'):
            with self.subTest(change=change):
                self.write('guide.md', b'old')
                if change == 'missing':
                    (self.root / 'guide.md').unlink()
                elif change == 'extra':
                    self.write('extra.md', b'extra')
                else:
                    self.write('guide.md', b'new')
                with self.assertRaisesRegex(assets.BundleAssetError, 'readback'):
                    assets.verify_readback(self.root, result)
                (self.root / 'extra.md').unlink(missing_ok=True)

    def test_exact_snapshot_requires_complete_matching_manifest_no_fallback(self):
        self.write('assets/a.pdf', b'%PDF-1.7')
        manifest = [dict(path=p.relative_to(self.root).as_posix(), size=p.stat().st_size,
                         sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in self.root.rglob('*') if p.is_file()]
        frozen = self.freeze(source_kind='exact_snapshot', snapshot_files=manifest)
        self.assertEqual(frozen.source_kind, 'exact_snapshot')
        for wrong in (None, [], manifest[:1], manifest + [manifest[0]],
                      [dict(f, sha256='0' * 64) for f in manifest], [dict(path='SKILL.md')]):
            with self.subTest(manifest=wrong), self.assertRaises(assets.BundleAssetError):
                self.freeze(source_kind='exact_snapshot', snapshot_files=wrong)
        with self.assertRaises(assets.BundleAssetError):
            self.freeze(snapshot_files=manifest)

    def test_safe_names_still_collide_with_baseline_case_unicode_and_prefix(self):
        for path, candidate in [('Guide.md', 'guide.md'), ('references/é.md', 'references/e\u0301.md'),
                                ('a.md', 'a.md/b.md')]:
            self.write(path, b'old')
            with self.subTest(path=path), self.assertRaises(assets.BundleAssetError):
                assets.compose_bundle(self.freeze(), skill_md=skill(), text_files={candidate: 'new'})
            (self.root / path).unlink()
        self.write('assets/templates/A.xlsx', b'old')
        upload = self.upload(name='a.xlsx')
        with self.assertRaises(assets.BundleAssetError):
            assets.compose_bundle(self.freeze(), skill_md=skill(), operations=[self.op('add', upload=upload)])

    def test_oversized_upload_and_disguised_binary_are_never_text(self):
        with self.assertRaises(assets.BundleAssetError):
            self.upload(payload=b'x' * (assets.MAX_SINGLE_FILE_BYTES + 1))
        self.write('references/binary.txt', b'%PDF-1.7 all ascii')
        frozen = self.freeze()
        self.assertEqual(frozen.text_projection, ())
        with self.assertRaises(assets.BundleAssetError):
            assets.compose_bundle(frozen, skill_md=skill(), text_files={'new.md': '%PDF-1.7'})

    def test_control_checksums_add_delete_and_noop_preserves_original_bytes(self):
        self.write('guide.md', b'old')
        files = {'SKILL.md': skill(), 'guide.md': b'old'}
        original = json.dumps(build_checksums_manifest(files), indent=4).encode()
        self.write('checksums.json', original)
        frozen = self.freeze()
        self.assertEqual(assets.compose_bundle(frozen, skill_md=skill()).files['checksums.json'], original)
        upload = self.upload()
        delete = self.op('delete', 'guide.md', confirmed=True)
        add = self.op('add', upload=upload, revision=2)
        composed = assets.compose_bundle(frozen, skill_md=skill(), operations=[delete, add])
        checksums = json.loads(composed.files['checksums.json'])
        self.assertEqual(validate_checksums_manifest(checksums, composed.files), [])
        self.assertNotIn('guide.md', [f['path'] for f in checksums['files']])
        self.assertIn(upload.path, [f['path'] for f in checksums['files']])
        for path in ('SKILL.md', 'checksums.json'):
            with self.subTest(path=path), self.assertRaises(assets.BundleAssetError):
                assets.compose_bundle(frozen, skill_md=skill(), operations=[self.op('delete', path, confirmed=True)])
        signed = build_checksums_manifest(files)
        signed['signature'] = 'unsupported signature'
        self.write('checksums.json', json.dumps(signed).encode())
        with self.assertRaisesRegex(assets.BundleAssetError, 'checksums_format_unsupported'):
            self.freeze()

    def test_result_contract_binds_content_baseline_semantics_not_audit_actor(self):
        self.write('guide.md', b'old')
        frozen = self.freeze()
        op = self.op('delete', 'guide.md', confirmed=True)
        a = assets.compose_bundle(frozen, skill_md=skill(), operations=[op])
        b = assets.compose_bundle(frozen, skill_md=skill(), operations=[replace(op, actor='u2', operation_id='retry')])
        self.assertEqual(a.result_digest, b.result_digest)
        self.assertEqual(a.prepared_asset_digest, b.prepared_asset_digest)
        self.assertNotEqual(a.operations, b.operations)
        other = assets.freeze_bundle(self.root, skill_id='s1', version_id='v2')
        c = assets.compose_bundle(other, skill_md=skill())
        d = assets.compose_bundle(frozen, skill_md=skill())
        self.assertEqual(c.result_digest, d.result_digest)
        self.assertNotEqual(c.prepared_asset_digest, d.prepared_asset_digest)
        summary = a.summary()
        self.assertEqual(summary['baseline']['version_id'], 'v1')
        self.assertNotIn(str(self.root), json.dumps(summary))
        self.assertNotIn('source_identity', json.dumps(summary))

    def test_missing_root_missing_skill_and_invalid_skill_are_explicit_errors(self):
        (self.root / 'SKILL.md').unlink()
        with self.assertRaisesRegex(assets.BundleAssetError, 'skill_md_missing'):
            self.freeze()
        self.write('SKILL.md', b'\xff')
        with self.assertRaisesRegex(assets.BundleAssetError, 'control_invalid'):
            self.freeze()
        self.write('SKILL.md', skill().replace(b'deep_agent', b'default'))
        with self.assertRaisesRegex(assets.BundleAssetError, 'skill_format_unsupported'):
            self.freeze()
        with self.assertRaises(assets.BundleAssetError):
            assets.freeze_bundle(self.root / 'missing', skill_id='s1', version_id='v1')


if __name__ == '__main__':
    unittest.main()
