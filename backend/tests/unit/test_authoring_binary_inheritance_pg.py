"""BIN-PR2: formal session/PUT/apply against private PG schema and Redis."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
import json
import os
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import redis
from app.services import general_authoring_session_service as sessions
from app.services import general_authoring_service as apply_owner
from app.services import authoring_model_governance as governance
from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore
from app.services.local_skill_package_service import LocalPackageUpload, import_local_skill_package, materialize_local_skill_package
from tests.unit import test_patient_record_api as pg


class BinaryInheritancePGTests(unittest.TestCase):
    setUpClass = classmethod(pg.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(pg.PatientRecordApiTests.tearDownClass.__func__)
    connection = pg.PatientRecordApiTests.connection

    def setUp(self):
        self.user = 'binary-' + uuid4().hex
        self.store = GeneralAuthoringDraftStore(redis.Redis.from_url(os.environ['REDIS_URL'], decode_responses=True))
        route = SimpleNamespace(provider_id='offline-provider', model_id='offline-model', model_name='offline-model',
                                api_base='https://example.invalid/v1', api_base_fingerprint='offline', config_version=1)
        self.enterContext(patch.object(sessions, '_resolve_route', return_value=route))
        self.enterContext(patch.object(sessions, 'route_is_qualified', return_value=True))
        self.enterContext(patch.object(governance, 'qualification_model_configuration_fingerprint', return_value='offline-config'))
        for owner in (sessions, apply_owner):
            self.enterContext(patch.object(owner, '_runtime_model_ready', return_value=True))
        self.enterContext(patch('app.services.skill_service._run_deep_agent_preflight', return_value=('ready', None)))
        self.files = {'SKILL.md': b'---\nname: binary fixture\nexecution_profile: general_flexible\nruntime_mode: deep_agent\nexecution_protocol: code_block_v1\n---\n\nOriginal paragraph.\n',
                      'README.md': b'guide\r\n', 'templates/a.xlsx': b'PK\x03\x04xlsx', 'templates/b.docx': b'PK\x03\x04docx',
                      'references/c.pdf': b'%PDF-1.4\nfixture', 'images/d.png': b'\x89PNG\r\n\x1a\nfixture',
                      'references/large.txt': b'x' * 262145, 'references/gb.txt': '中文'.encode('gb18030')}

    def baseline(self, *, binary_only=False, protocol='code_block_v1'):
        files = dict(self.files)
        if binary_only:
            files.pop('README.md', None)
        files['SKILL.md'] = files['SKILL.md'].replace(b'code_block_v1', protocol.encode())
        with self.connection() as conn:
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at) VALUES(%s,%s,'test','admin','test','test')", (self.user, self.user))
            imported = import_local_skill_package(conn, owner_user_id=self.user, files=[LocalPackageUpload(filename=Path(p).name, relative_path=p, content=b) for p,b in files.items()])
            result = materialize_local_skill_package(conn, package_id=imported['package_id'], owner_user_id=self.user, is_admin=True,
                creation_overrides=dict(skill_code='binary_' + uuid4().hex, skill_name='binary fixture', clinical_intent='fixture',
                    runtime_mode='deep_agent', execution_protocol=protocol,
                    input_schema={'source':'prompt_editor', 'fields':[dict(key='input_text', label='输入', type='textarea', required=True)]},
                    output_schema={'source':'prompt_editor', 'fields':[], 'result_contract':{'kind':'text','description':'text','required_keys':[]}}))
            row = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (result['version_id'],)).fetchone()
        self.base = result
        self.base_row = row
        self.old_root = Path(row['bundle_root_path'])
        self.old_files = {p.relative_to(self.old_root).as_posix():p.read_bytes() for p in self.old_root.rglob('*') if p.is_file()}
        with self.connection() as conn:
            return sessions.create_session(conn, payload=dict(object_type='skill',operation='revise',base=result), user_id=self.user,is_admin=True,store=self.store)

    def edited(self, session, *, omit=False):
        candidate = deepcopy(session['current'])
        candidate['skill_spec']['system_prompt'] += '\nChanged paragraph.'
        if omit:
            candidate['skill_spec']['bundle_files'] = []
        with self.connection() as conn:
            return sessions.submit_candidate(conn, session_id=session['session_id'], expected_revision=session['revision'], candidate=candidate, user_id=self.user,is_admin=True,store=self.store)

    def apply(self, session):
        with self.connection() as conn:
            return sessions.apply_session(conn, session_id=session['session_id'], expected_revision=session['revision'], apply_request_id='apply_binary_fixture',user_id=self.user,is_admin=True,store=self.store)

    def assert_inherited(self, applied):
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (applied['apply_result']['skill_version_id'],)).fetchone()
        root = Path(row['bundle_root_path'])
        self.assertNotEqual(root, self.old_root)
        self.assertFalse(row['is_published'])
        for p,b in sorted(self.old_files.items(), key=lambda item: item[0] == "README.md"):
            if p != 'SKILL.md':
                self.assertTrue((root/p).exists(), p)
                self.assertEqual((root/p).read_bytes(), b, p)
            self.assertEqual((self.old_root/p).read_bytes(), b)
        return row

    def test_exact_baseline_text_revision_preserves_all_binary_bytes(self):
        session = self.edited(self.baseline())
        applied = self.apply(session)
        row = self.assert_inherited(applied)
        evidence_path = os.environ.get('BIN_PR2_EVIDENCE_PATH')
        if evidence_path:
            import hashlib
            root = Path(row['bundle_root_path'])
            facts = [dict(path=p, before_size=len(b), before_sha256=hashlib.sha256(b).hexdigest(),
                          after_size=(root/p).stat().st_size, after_sha256=hashlib.sha256((root/p).read_bytes()).hexdigest())
                     for p,b in sorted(self.old_files.items())]
            Path(evidence_path).write_text(json.dumps(dict(baseline_version_id=self.base['version_id'],
                result_version_id=row['skill_version_id'],baseline_package_id=self.base_row['package_id'],
                result_package_id=row['package_id'],is_published=row['is_published'],files=facts,
                bundle_assets=json.loads(row['authoring_meta_json'])['bundle_assets']),ensure_ascii=False,indent=2))

    def test_omission_keeps_baseline_and_result_inventory_matches_readback(self):
        import hashlib
        applied = self.apply(self.edited(self.baseline(), omit=True))
        row = self.assert_inherited(applied)
        meta = json.loads(row['authoring_meta_json'])['bundle_assets']
        actual = {p.relative_to(Path(row['bundle_root_path'])).as_posix(): p.read_bytes()
                  for p in Path(row['bundle_root_path']).rglob('*') if p.is_file()}
        self.assertEqual({f['path']: (f['size_bytes'], f['sha256']) for f in meta['result_files']},
                         {p: (len(b), hashlib.sha256(b).hexdigest()) for p,b in actual.items()})
        self.assertEqual(meta['baseline']['version_id'], self.base['version_id'])
        self.assertEqual(meta['operations'], [])
        self.assertEqual(self.apply(applied)['apply_result'], applied['apply_result'])

    def test_binary_only_and_skill_only_need_no_fake_auxiliary_text(self):
        for kind in ('binary', 'skill'):
            with self.subTest(kind=kind):
                self.user = 'binary-' + uuid4().hex
                if kind == 'skill':
                    self.files = {'SKILL.md': self.files['SKILL.md']}
                session = self.baseline(binary_only=True)
                self.assertEqual(session['current']['skill_spec']['bundle_files'], [])
                self.assert_inherited(self.apply(self.edited(session)))

    def test_selected_v1_is_inherited_even_with_a_newer_v2_and_both_protocols(self):
        from app.services.skill_service import create_skill_version
        for protocol in ('code_block_v1', 'tool_runtime_v1'):
            with self.subTest(protocol=protocol):
                self.user = 'binary-' + uuid4().hex
                session = self.baseline(protocol=protocol)
                with TemporaryDirectory() as tmp:
                    latest = Path(tmp).resolve()
                    (latest/'SKILL.md').write_bytes(self.old_files['SKILL.md'])
                    (latest/'latest.pdf').write_bytes(b'%PDF-latest-only')
                    with self.connection() as conn:
                        create_skill_version(conn, self.base['skill_id'], dict(version_label='newer-v2',runtime_mode='deep_agent',execution_protocol=protocol,
                            bundle_root_path=str(latest),input_schema={},output_schema={},skill_config={},rule_templates=[],risk_mapping_rules=[]),caller_is_admin=True,caller_user_id=self.user)
                    row = self.assert_inherited(self.apply(self.edited(session)))
                self.assertEqual(row['execution_protocol'], protocol)
                self.assertFalse((Path(row['bundle_root_path'])/'latest.pdf').exists())

    def test_complete_directory_drift_add_remove_inode_permission_and_bytes_fail_closed(self):
        for mutation in ('bytes', 'add', 'remove', 'inode', 'permission', 'symlink'):
            with self.subTest(mutation=mutation):
                self.user = 'binary-' + uuid4().hex
                session = self.edited(self.baseline())
                target = self.old_root/'images/d.png'
                if mutation == 'bytes': target.write_bytes(b'changed')
                if mutation == 'add': (self.old_root/'extra.pdf').write_bytes(b'new')
                if mutation == 'remove': target.unlink()
                if mutation == 'inode':
                    spare = target.with_suffix('.spare'); spare.write_bytes(target.read_bytes()); spare.replace(target)
                if mutation == 'permission': target.chmod(0)
                if mutation == 'symlink':
                    target.unlink(); target.symlink_to(self.old_root/'templates/a.xlsx')
                with self.assertRaises(sessions.AuthoringError) as ctx: self.apply(session)
                self.assertTrue(ctx.exception.reason_code.startswith("asset_"), (mutation, ctx.exception.reason_code))
                if mutation == 'permission': target.chmod(0o644)
                with self.connection() as conn:
                    self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(self.base['skill_id'],)).fetchone()['n'], 1)

    def test_candidate_put_cannot_overwrite_readonly_binary_or_forge_host_state(self):
        session = self.baseline()
        for path in ('images/d.png','references/large.txt','references/gb.txt','checksums.json','new.docx','README.md/child.txt','readme.MD'):
            with self.subTest(path=path):
                candidate = deepcopy(session['current'])
                candidate['skill_spec']['bundle_files'].append(dict(path=path,content='pretend text'))
                with self.connection() as conn, self.assertRaises(sessions.AuthoringError):
                    sessions.submit_candidate(conn,session_id=session['session_id'],expected_revision=1,candidate=candidate,user_id=self.user,is_admin=True,store=self.store)
        for field in ('bundle_assets','bundle_asset_state'):
            candidate = deepcopy(session['current']); candidate[field] = {}
            with self.connection() as conn, self.assertRaises(sessions.AuthoringError):
                sessions.submit_candidate(conn,session_id=session['session_id'],expected_revision=1,candidate=candidate,user_id=self.user,is_admin=True,store=self.store)
        candidate = deepcopy(session['current']); candidate['skill_spec'] = dict(runtime_mode='default',prompt_template='changed',input_schema=candidate['skill_spec']['input_schema'],output_schema=candidate['skill_spec']['output_schema'])
        with self.connection() as conn, self.assertRaises(sessions.AuthoringError):
            sessions.submit_candidate(conn,session_id=session['session_id'],expected_revision=1,candidate=candidate,user_id=self.user,is_admin=True,store=self.store)
        self.assertEqual(self.store.get_session(user_id=self.user,session_id=session['session_id'])['revision'],1)

    def test_old_session_is_refused_and_public_summary_has_no_private_paths(self):
        from app.services.general_authoring_draft_store import DraftConflict
        session = self.baseline()
        self.assertIn('bundle_assets', session)
        self.assertNotIn(str(self.old_root), json.dumps(session))
        current = self.store.get_session(user_id=self.user,session_id=session['session_id'])
        current.pop('bundle_asset_state')
        self.store._session_update(user_id=self.user,session_id=session['session_id'],mutate=lambda _: current)
        with self.assertRaisesRegex(DraftConflict,'asset_session_reopen_required'): self.apply(session)

    def test_readback_failure_rolls_back_version_and_removes_only_new_package(self):
        from app.core.config import get_settings
        session = self.edited(self.baseline())
        root = get_settings().uploads_dir/'skill_packages'
        before = {p.name for p in root.iterdir()}
        with patch('app.services.authoring_bundle_asset_service.verify_readback', side_effect=ValueError('disk readback failed')):
            with self.assertRaises(sessions.AuthoringError): self.apply(session)
        self.assertEqual({p.name for p in root.iterdir()},before)
        for p,b in self.old_files.items(): self.assertEqual((self.old_root/p).read_bytes(),b)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(self.base['skill_id'],)).fetchone()['n'],1)

    def test_pg_commit_then_redis_response_failure_replays_same_exact_version(self):
        from app.services.general_authoring_draft_store import DraftConflict
        session = self.edited(self.baseline())
        with patch.object(self.store,'finish_session_apply',side_effect=RuntimeError('Redis response lost')):
            with self.assertRaisesRegex(RuntimeError,'Redis response lost'): self.apply(session)
        with self.connection() as conn:
            rows = conn.execute('SELECT * FROM skill_versions WHERE skill_id=%s ORDER BY created_at',(self.base['skill_id'],)).fetchall()
        self.assertEqual(len(rows),2)
        result_row = next(r for r in rows if r['skill_version_id'] != self.base['version_id'])
        # Expire only the private test session's lease, then mutate source to
        # prove durable replay precedes drift checks and never deletes committed bytes.
        self.store._session_update(user_id=self.user,session_id=session['session_id'],mutate=lambda s: {**s,'apply_lease_expires_at':0})
        (self.old_root/'images/d.png').write_bytes(b'changed after commit')
        applied = self.apply(session)
        self.assertEqual(applied['apply_result']['skill_version_id'],result_row['skill_version_id'])
        self.assertEqual((Path(result_row['bundle_root_path'])/'images/d.png').read_bytes(),self.old_files['images/d.png'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(self.base['skill_id'],)).fetchone()['n'],2)

    def test_copy_failure_cleans_partial_package_and_preserves_old_directory(self):
        from app.core.config import get_settings
        session = self.edited(self.baseline())
        package_root = get_settings().uploads_dir/'skill_packages'
        before = {p.name for p in package_root.iterdir()}
        original = Path.write_bytes
        def fail_write(path, data):
            if package_root in path.parents and self.old_root not in path.parents and path.suffix == '.png':
                raise OSError('disk copy failed')
            return original(path,data)
        with patch.object(Path,'write_bytes',fail_write), self.assertRaises(sessions.AuthoringError):
            self.apply(session)
        self.assertEqual({p.name for p in package_root.iterdir()},before)
        for p,b in self.old_files.items(): self.assertEqual((self.old_root/p).read_bytes(),b)
        self.assert_inherited(self.apply(session))

    def test_commit_failure_cleans_uncommitted_but_keeps_ambiguous_committed_package(self):
        from app.core.config import get_settings
        for committed in (False, True):
            with self.subTest(committed=committed):
                self.user = 'binary-' + uuid4().hex
                session = self.edited(self.baseline())
                package_root = get_settings().uploads_dir/'skill_packages'
                before = {p.name for p in package_root.iterdir()}
                with self.connection() as raw:
                    class FaultConnection:
                        def transaction(self):
                            if committed:
                                return raw.transaction()
                            from contextlib import contextmanager
                            @contextmanager
                            def failed_transaction():
                                with raw.transaction():
                                    yield
                                    raise OSError('transaction commit failed')
                            return failed_transaction()
                        def __getattr__(self, attr): return getattr(raw,attr)
                        def commit(self):
                            if committed: raw.commit()
                            raise OSError('commit response lost')
                    with self.assertRaises(sessions.AuthoringError):
                        sessions.apply_session(FaultConnection(),session_id=session['session_id'],expected_revision=session['revision'],
                            apply_request_id='apply_binary_fixture',user_id=self.user,is_admin=True,store=self.store)
                after = {p.name for p in package_root.iterdir()}
                self.assertEqual(len(after-before),int(committed))
                applied = self.apply(session)
                self.assert_inherited(applied)
                with self.connection() as conn:
                    self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(self.base['skill_id'],)).fetchone()['n'],2)

    def test_published_exact_snapshot_is_used_and_corruption_never_falls_back(self):
        from app.services.skill_snapshot_service import create_version_snapshot, _version_snapshot_dir
        session = self.baseline()
        with self.connection() as conn:
            create_version_snapshot(conn,self.base['skill_id'],self.base['version_id'])
            # Only a test source-selector fixture, not publish-gate evidence.
            conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s',(self.base['version_id'],))
        (self.old_root/'images/d.png').write_bytes(b'mutable package changed')
        snapshot_root = _version_snapshot_dir(self.base['skill_id'],self.base['version_id'])/'bundle'
        with self.connection() as conn:
            new = sessions.create_session(conn,payload=dict(request_id=str(uuid4()),object_type='skill',operation='revise',base=self.base),user_id=self.user,is_admin=True,store=self.store)
        self.assertEqual(new['bundle_assets']['baseline']['source_kind'],'exact_snapshot')
        old_mutable = self.old_root
        self.old_root = snapshot_root
        row = self.assert_inherited(self.apply(self.edited(new)))
        self.old_root = old_mutable
        (snapshot_root/'images/d.png').write_bytes(b'corrupt')
        with self.connection() as conn, self.assertRaisesRegex(sessions.AuthoringError,'asset_snapshot_manifest_mismatch'):
            sessions.create_session(conn,payload=dict(request_id=str(uuid4()),object_type='skill',operation='revise',base=self.base),user_id=self.user,is_admin=True,store=self.store)

    def test_unprojected_33rd_text_and_large_total_projection_are_inherited(self):
        self.files.update({f'references/{i:02}.txt': (f'text {i}\r\n').encode() for i in range(35)})
        session = self.baseline()
        self.assertEqual(len(session['current']['skill_spec']['bundle_files']),32)
        self.assert_inherited(self.apply(self.edited(session)))

    def test_final_apply_rechecks_forged_candidate_and_late_source_drift(self):
        session = self.edited(self.baseline())
        current = self.store.get_session(user_id=self.user,session_id=session['session_id'])
        current['current_valid_snapshot']['skill_spec']['bundle_files'].append(dict(path='images/d.png',content='forged'))
        self.store._session_update(user_id=self.user,session_id=session['session_id'],mutate=lambda _: current)
        with self.assertRaises(sessions.AuthoringError): self.apply(session)
        current['current_valid_snapshot']['skill_spec']['bundle_files'].pop()
        self.store._session_update(user_id=self.user,session_id=session['session_id'],mutate=lambda _: {**current,'state':'ready','apply_lease_expires_at':None})
        from app.services.authoring_bundle_asset_service import verify_readback
        def drift_after_write(root,expected):
            verify_readback(root,expected)
            (self.old_root/'images/d.png').write_bytes(b'concurrent source changed after write')
        with patch('app.services.authoring_bundle_asset_service.verify_readback',side_effect=drift_after_write):
            with self.assertRaises(sessions.AuthoringError): self.apply(session)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(self.base['skill_id'],)).fetchone()['n'],1)

        current = self.store.get_session(user_id=self.user,session_id=session['session_id'])
        current['base']['version_id'] = 'missing-exact-version'
        self.store._session_update(user_id=self.user,session_id=session['session_id'],mutate=lambda _: current)
        with self.assertRaises(sessions.AuthoringError) as ctx:
            self.apply(session)
        self.assertEqual(ctx.exception.reason_code,'base_version_conflict')

    def test_apply_lease_and_candidate_cas_keep_one_version_and_frozen_state(self):
        from app.services.general_authoring_draft_store import DraftConflict
        session = self.baseline()
        frozen = self.store.get_session(user_id=self.user,session_id=session['session_id'])['bundle_asset_state']
        edited = self.edited(session)
        with self.connection() as conn, self.assertRaisesRegex(DraftConflict,'revision_conflict'):
            sessions.submit_candidate(conn,session_id=session['session_id'],expected_revision=1,
                candidate={**edited['current'],'description':'stale writer'},user_id=self.user,is_admin=True,store=self.store)
        self.assertEqual(self.store.get_session(user_id=self.user,session_id=session['session_id'])['bundle_asset_state'],frozen)
        def preflight(*args, **kwargs):
            with self.assertRaisesRegex(DraftConflict,'apply_in_progress'):
                self.apply(edited)
            return 'ready', None
        with patch('app.services.skill_service._run_deep_agent_preflight',side_effect=preflight):
            applied = self.apply(edited)
        self.assert_inherited(applied)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s',(self.base['skill_id'],)).fetchone()['n'],2)
