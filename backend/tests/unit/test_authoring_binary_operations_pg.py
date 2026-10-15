"""BIN-PR3: real PG/Redis/form/package/ACL with private file storage, no models."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import subprocess
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4
from app.schemas.authoring_form import AuthoringFormInput, FormAsset, FormAssetOperation
from app.schemas.general_authoring import BundleAssetOperationRequest
from app.services import authoring_form_service as forms
from app.services import authoring_form_compile_service as compile
from app.services import general_authoring_session_service as sessions
from app.services.general_authoring_draft_store import DraftConflict, DraftAccessDenied
from tests.unit import test_authoring_form_compile_pg as fixture


class BinaryFormOperationsPGTests(unittest.TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection
    setUp = fixture.FormCompilePGTests.setUp
    create = fixture.FormCompilePGTests.create
    prepare = fixture.FormCompilePGTests.prepare
    generate = fixture.FormCompilePGTests.generate
    asset = fixture.FormCompilePGTests.asset
    row = fixture.FormCompilePGTests.row

    def update(self, draft, **fields):
        form = AuthoringFormInput(**{**draft['form'], **fields})
        with self.connection() as conn:
            return forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                                     form=form, user_id=self.user, is_admin=True)

    def test_four_binary_roles_original_bytes_metadata_and_no_knowledge_binding(self):
        payloads = [('input.xlsx', b'PK\x03\x04xlsx', 'input_sample', 'assets/samples/input/input.xlsx'),
                    ('output.docx', b'PK\x03\x04docx', 'output_sample', 'assets/samples/output/output.docx'),
                    ('template.png', b'\x89PNG\r\n\x1a\nfixture', 'template', 'assets/templates/template.png'),
                    ('reference.pdf', b'%PDF-1.4\nfixture', 'reference', 'references/reference.pdf')]
        ids = [self.asset(name, data) for name, data, _, _ in payloads]
        draft = self.create(assets=[FormAsset(file_id=fid, role=p[2]) for fid, p in zip(ids, payloads)])
        prepared = self.prepare(draft)
        self.assertFalse(prepared['external_assets'])
        self.assertNotIn('root', json.dumps(prepared))
        result = self.generate(draft, prepared)
        row = self.row(result)
        files = json.loads(row['authoring_meta_json'])['bundle_assets']['result_files']
        from hashlib import sha256
        for fid, (_, data, _, path) in zip(ids, payloads):
            entry = next(f for f in files if f['path'] == path)
            self.assertEqual(entry['source_file_id'], fid)
            self.assertEqual(entry['size_bytes'], len(data))
            self.assertEqual(entry['sha256'], sha256(data).hexdigest())
            self.assertEqual((Path(row['bundle_root_path']) / path).read_bytes(), data)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_kb_bindings WHERE skill_id=%s', (result['skill_id'],)).fetchone()['n'], 0)

    def test_prepare_binary_bytes_role_drift_and_redis_recovery_same_generation(self):
        fid = self.asset('fixture.pdf', b'%PDF-old')
        draft = self.create(assets=[FormAsset(file_id=fid, role='reference')])
        prepared = self.prepare(draft)
        with self.connection() as conn:
            row = conn.execute('SELECT stored_path FROM files WHERE file_id=%s', (fid,)).fetchone()
        Path(row['stored_path']).write_bytes(b'%PDF-new')
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_source_changed'):
            self.generate(draft, prepared)
        rechecked = self.prepare(draft)
        with self.connection() as conn:
            g = compile._generation(forms._owned(conn, draft['form_draft_id'], self.user), 0)
        with patch.object(sessions, 'apply_session', side_effect=RuntimeError('response paused')):
            with self.assertRaises(RuntimeError): self.generate(draft, rechecked)
        self.store._redis().delete(self.store.session_key(g['session_id']))
        result = self.generate(draft, rechecked)
        self.assertEqual(json.loads(self.row(result)['authoring_meta_json'])['general_authoring_session_id'], g['session_id'])
        Path(row['stored_path']).write_bytes(b'%PDF-after-commit')
        self.store._redis().delete(self.store.session_key(g['session_id']))
        self.assertEqual(self.generate(draft, rechecked), result)
        changed = self.update(draft, assets=[dict(file_id=fid, role='template')])
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_prepare_required'):
            self.generate(changed, rechecked)

    def test_role_change_requires_confirmed_old_target_then_new_role_add(self):
        fid = self.asset('sample.pdf', b'%PDF-sample')
        draft = self.create(assets=[FormAsset(file_id=fid, role='reference')])
        prepared = self.prepare(draft)
        first = self.generate(draft, prepared)
        target = next(f for f in prepared['bundle_assets']['files'] if f.get('source_file_id') == fid)
        changed = self.update(draft, assets=[dict(file_id=fid, role='template')])
        with self.assertRaisesRegex(forms.AuthoringFormError, 'asset_role_change_requires_explicit_operation'):
            self.prepare(changed)
        approved = self.update(changed, asset_operations=[dict(operation_id=uuid4().hex, action='delete',
            target_ref=target['asset_ref'], before_sha256=target['sha256'], confirmed=True)])
        second = self.generate(approved, self.prepare(approved))
        root = Path(self.row(second)['bundle_root_path'])
        self.assertFalse((root / 'references/sample.pdf').exists())
        self.assertEqual((root / 'assets/templates/sample.pdf').read_bytes(), b'%PDF-sample')
        self.assertEqual((Path(self.row(first)['bundle_root_path']) / 'references/sample.pdf').read_bytes(), b'%PDF-sample')

    def test_explicit_replace_delete_preserve_library_and_old_version(self):
        first_id = self.asset('same.xlsx', b'PK\x03\x04old')
        draft = self.create(assets=[FormAsset(file_id=first_id, role='template')])
        first_prepared = self.prepare(draft)
        first = self.generate(draft, first_prepared)
        target = next(f for f in first_prepared['bundle_assets']['files'] if f.get('source_file_id') == first_id)
        next_id = self.asset('same.xlsx', b'PK\x03\x04new')
        changed = self.update(draft, assets=[dict(file_id=next_id, role='template')])
        with self.assertRaisesRegex(forms.AuthoringFormError, 'asset_path_collision'): self.prepare(changed)
        op = dict(operation_id=uuid4().hex, action='replace', file_id=next_id, target_ref=target['asset_ref'], before_sha256=target['sha256'], confirmed=True)
        replaced = self.update(changed, asset_operations=[op])
        prepared = self.prepare(replaced)
        second = self.generate(replaced, prepared)
        path = 'assets/templates/same.xlsx'
        self.assertEqual((Path(self.row(first)['bundle_root_path']) / path).read_bytes(), b'PK\x03\x04old')
        self.assertEqual((Path(self.row(second)['bundle_root_path']) / path).read_bytes(), b'PK\x03\x04new')
        target = next(f for f in prepared['bundle_assets']['files'] if f.get('source_file_id') == next_id)
        removed = self.update(replaced, assets=[])
        with self.assertRaisesRegex(forms.AuthoringFormError, 'asset_delete_confirmation_required') as raised: self.prepare(removed)
        # The refusal names the exact pending target so the page can confirm it in place.
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail, dict(code='asset_delete_confirmation_required',
            files=[{k: target[k] for k in ('asset_ref', 'path', 'sha256')}]))
        pending = raised.exception.detail['files'][0]
        delete = dict(operation_id=uuid4().hex, action='delete', target_ref=pending['asset_ref'], before_sha256=pending['sha256'], confirmed=True)
        deleted = self.update(removed, assets=[], asset_operations=[op, delete])
        final = self.generate(deleted, self.prepare(deleted))
        self.assertFalse((Path(self.row(final)['bundle_root_path']) / path).exists())
        self.assertTrue((Path(self.row(second)['bundle_root_path']) / path).exists())
        with self.connection() as conn:
            rows = conn.execute('SELECT stored_path,lifecycle_status FROM files WHERE file_id=ANY(%s)', ([first_id,next_id],)).fetchall()
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row['lifecycle_status'], 'active'); self.assertTrue(Path(row['stored_path']).is_file())

    def test_old_external_form_does_not_backfill_without_explicit_add(self):
        # Model a historical generation: a real version with no binary in its directory,
        # but the old form/external projection references the library file.
        draft = self.create()
        first = self.generate(draft, self.prepare(draft))
        fid = self.asset('historical.pdf', b'%PDF-history')
        with self.connection() as conn:
            row = forms._owned(conn, draft['form_draft_id'], self.user)
            g = compile._generation(row, 0)
            g['source_form']['assets'] = [dict(file_id=fid, role='reference')]
            g['external_assets'] = [dict(file_id=fid, role='reference', name='historical.pdf', status='library_only')]
            compile._persist(conn, form_draft_id=draft['form_draft_id'], user_id=self.user, generation=g)
        changed = self.update(draft, notes='改文字', assets=[dict(file_id=fid, role='reference')])
        p = self.prepare(changed)
        self.assertEqual(p['external_assets'][0]['file_id'], fid)
        second = self.generate(changed, p)
        self.assertFalse((Path(self.row(second)['bundle_root_path']) / 'references/historical.pdf').exists())
        added = self.update(changed, asset_operations=[dict(operation_id=uuid4().hex, action='add', file_id=fid)])
        third = self.generate(added, self.prepare(added))
        self.assertEqual((Path(self.row(third)['bundle_root_path']) / 'references/historical.pdf').read_bytes(), b'%PDF-history')
        self.assertFalse((Path(self.row(first)['bundle_root_path']) / 'references/historical.pdf').exists())

    def test_unapplied_restore_rechecks_sources_but_committed_restore_keeps_version(self):
        fid = self.asset('source.xlsx', b'PK\x03\x04old')
        draft = self.create(assets=[FormAsset(file_id=fid, role='template')])
        prepared = self.prepare(draft)
        with self.connection() as conn:
            original = forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.user, is_admin=True)
            self.assertEqual(original['generation']['prepared_hash'], prepared['prepared_hash'])
            path = Path(conn.execute('SELECT stored_path FROM files WHERE file_id=%s', (fid,)).fetchone()['stored_path'])
        path.write_bytes(b'PK\x03\x04changed')
        with self.connection() as conn:
            stale = forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.user, is_admin=True)
            self.assertNotIn('generation', stale)
            self.assertEqual(stale['recovery_reason'], 'form_source_changed')
            before = compile._generation(forms._owned(conn, draft['form_draft_id'], self.user), 0)['session_id']
        fresh = self.prepare(draft)
        applied = self.generate(draft, fresh)
        path.write_bytes(b'PK\x03\x04after')
        with self.connection() as conn:
            recovered = forms.get_form(conn, form_draft_id=draft['form_draft_id'], user_id=self.user, is_admin=True)
            self.assertEqual(recovered['generation']['apply_result'], applied)
            self.assertEqual(compile._generation(forms._owned(conn, draft['form_draft_id'], self.user), 0)['session_id'], before)

    def test_session_active_turn_and_apply_reject_asset_cas_and_old_undo(self):
        session, _ = self.session_fixture()
        fid = self.asset('extra.pdf', b'%PDF-extra')
        self.store.begin_turn(user_id=self.user, session_id=session['session_id'], turn_id='active', expected_revision=session['revision'])
        with self.assertRaises(DraftConflict): self.operate(session, action='add', file_id=fid, role='reference')
        self.store.cancel_turn(user_id=self.user, session_id=session['session_id'], turn_id='active')
        added, _ = self.operate(session, action='add', file_id=fid, role='reference')
        with self.assertRaises(DraftConflict): self.store.undo_session(user_id=self.user, session_id=added['session_id'], expected_revision=added['revision'])
        with self.connection() as conn:
            checked = sessions.submit_candidate(conn, session_id=added['session_id'], expected_revision=added['revision'], candidate=added['current'], user_id=self.user, is_admin=True, store=self.store)
        self.store.acquire_session_apply(user_id=self.user, session_id=checked['session_id'], expected_revision=checked['revision'], apply_request_id='active')
        with self.assertRaises(DraftConflict): self.operate(checked, action='add', file_id=fid, role='reference')

    def test_live_acl_archived_and_private_sources_are_refused_even_admin(self):
        for channel in ('library_upload', 'external_facade', 'patient_record_upload', 'patient_record_snapshot'):
            fid = self.asset('private.pdf', b'%PDF-private')
            with self.connection() as conn:
                conn.execute('UPDATE files SET source_channel=%s WHERE file_id=%s', (channel, fid))
                from app.services.authoring_bundle_asset_service import authorized_upload, BundleAssetError
                if channel == 'library_upload':
                    conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s", (fid,))
                with self.assertRaises(BundleAssetError):
                    authorized_upload(conn, file_id=fid, role='reference', user_id=self.user, is_admin=True)
        fid = self.asset('other.pdf', b'%PDF-other')
        with self.connection() as conn:
            from app.services.authoring_bundle_asset_service import authorized_upload, BundleAssetError
            with self.assertRaises(BundleAssetError): authorized_upload(conn, file_id=fid, role='template', user_id='other', is_admin=False)

    def test_six_roles_text_script_readme_and_binary_restrictions(self):
        for role, name, payload, expected in [('script','run.py',b'print(1)\r\n','scripts/run.py'),('readme','说明.md',b'guide\r\n','README.md')]:
            fid = self.asset(name, payload)
            draft = self.create(assets=[FormAsset(file_id=fid, role=role)])
            prepared = self.prepare(draft)
            # These fixtures verify persisted script/readme bytes, not execution
            # in a locally installed image. Keep the real policy/bundle preflight
            # and stub only the external Docker image availability boundary.
            run = subprocess.run
            def available_image(args, **kwargs):
                if args == ["docker", "image", "inspect", "skill-runtime:latest"]:
                    return subprocess.CompletedProcess(args, 0, stdout=b"[]", stderr=b"")
                return run(args, **kwargs)
            with patch('app.services.sandbox_backend_adapter.resolve_effective_backend', return_value='docker'), \
                 patch('subprocess.run', side_effect=available_image) as image_probe:
                result = self.generate(draft, prepared)
            if role == 'script':
                image_probe.assert_called_once_with(["docker", "image", "inspect", "skill-runtime:latest"],
                                                    capture_output=True, timeout=15)
            self.assertEqual((Path(self.row(result)['bundle_root_path']) / expected).read_bytes(), payload)
        for role, name, payload in [('script','run.py',b'\0binary'),('script','run.bin',b'text'),('readme','guide.pdf',b'%PDF-1.4')]:
            fid=self.asset(name,payload)
            with self.assertRaises(forms.AuthoringFormError): self.prepare(self.create(assets=[FormAsset(file_id=fid,role=role)]))

    def session_fixture(self):
        fid = self.asset('fixture.xlsx', b'PK\x03\x04old')
        draft = self.create(assets=[FormAsset(file_id=fid, role='template')])
        result = self.generate(draft, self.prepare(draft))
        with self.connection() as conn:
            session = sessions.create_session(conn, payload=dict(object_type='skill', operation='revise', base={k:result[k] for k in ('skill_id','version_id')}),
                user_id=self.user, is_admin=True, store=self.store)
        return session, result

    def operate(self, session, **payload):
        request = BundleAssetOperationRequest(expected_revision=session['revision'], operation_id=uuid4().hex, **payload).model_dump()
        with self.connection() as conn:
            return sessions.operate_bundle_asset(conn, session_id=session['session_id'], payload=request, user_id=self.user, is_admin=True, store=self.store), request

    def test_session_cas_hash_confirm_replay_active_and_candidate_tool_boundaries(self):
        session, base = self.session_fixture()
        target = next(f for f in session['bundle_assets']['files'] if f['path'].endswith('.xlsx'))
        bad = deepcopy(session)
        bad['revision'] -= 1
        with self.assertRaises(DraftConflict): self.operate(bad, action='delete',target_ref=target['asset_ref'],before_sha256=target['sha256'],confirmed=True)
        with self.assertRaises(sessions.AuthoringError): self.operate(session,action='delete',target_ref=target['asset_ref'],before_sha256='0'*64,confirmed=True)
        with self.assertRaises(ValueError): BundleAssetOperationRequest(expected_revision=1,operation_id='bad', action='delete',target_ref='x',before_sha256='0'*64)
        deleted, request = self.operate(session,action='delete',target_ref=target['asset_ref'],before_sha256=target['sha256'],confirmed=True)
        self.assertFalse(deleted['can_undo'])
        with self.connection() as conn:
            replay = sessions.operate_bundle_asset(conn,session_id=session['session_id'],payload=request,user_id=self.user,is_admin=True,store=self.store)
            self.assertEqual(replay, deleted)
            with self.assertRaises(DraftConflict): sessions.operate_bundle_asset(conn,session_id=session['session_id'],payload={**request,'before_sha256':'1'*64},user_id=self.user,is_admin=True,store=self.store)
            with self.assertRaises(DraftAccessDenied): sessions.operate_bundle_asset(conn,session_id=session['session_id'],payload=request,user_id='other',store=self.store)
            with self.assertRaisesRegex(DraftConflict,'asset_review_required'): sessions.apply_session(conn,session_id=session['session_id'],expected_revision=deleted['revision'],apply_request_id='bad',user_id=self.user,is_admin=True,store=self.store)
            forged=deepcopy(deleted['current']); forged['operations']=[request]
            with self.assertRaises(sessions.AuthoringError): sessions.submit_candidate(conn,session_id=session['session_id'],expected_revision=deleted['revision'],candidate=forged,user_id=self.user,is_admin=True,store=self.store)
            restored=deepcopy(deleted['current']); restored['skill_spec']['bundle_files'].append(dict(path=target['path'],content='forged'))
            with self.assertRaises(sessions.AuthoringError): sessions.submit_candidate(conn,session_id=session['session_id'],expected_revision=deleted['revision'],candidate=restored,user_id=self.user,is_admin=True,store=self.store)
            checked=sessions.submit_candidate(conn,session_id=session['session_id'],expected_revision=deleted['revision'],candidate=deleted['current'],user_id=self.user,is_admin=True,store=self.store)
            applied=sessions.apply_session(conn,session_id=session['session_id'],expected_revision=checked['revision'],apply_request_id='good',user_id=self.user,is_admin=True,store=self.store)
            self.assertEqual(sessions.operate_bundle_asset(conn,session_id=session['session_id'],payload=request,user_id=self.user,is_admin=True,store=self.store), deleted)
        new=self.row(dict(version_id=applied['apply_result']['skill_version_id']))
        self.assertFalse((Path(new['bundle_root_path'])/target['path']).exists())
        self.assertTrue((Path(self.row(base)['bundle_root_path'])/target['path']).is_file())

    def test_session_add_same_name_replace_preserved_path_source_drift_and_apply(self):
        session,base=self.session_fixture()
        target=next(f for f in session['bundle_assets']['files'] if f['path'].endswith('.xlsx'))
        fid=self.asset('fixture.xlsx',b'PK\x03\x04replacement')
        with self.assertRaises(sessions.AuthoringError): self.operate(session,action='add',file_id=fid,role='template')
        replaced,_=self.operate(session,action='replace',target_ref=target['asset_ref'],before_sha256=target['sha256'],file_id=fid,confirmed=True)
        extra=self.asset('more.pdf',b'%PDF-more')
        added,_=self.operate(replaced,action='add',file_id=extra,role='reference')
        with self.connection() as conn:
            checked=sessions.submit_candidate(conn,session_id=added['session_id'],expected_revision=added['revision'],candidate=added['current'],user_id=self.user,is_admin=True,store=self.store)
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s", (fid,)); conn.commit()
            with self.assertRaisesRegex(sessions.AuthoringError,'asset_file_not_accessible'): sessions.apply_session(conn,session_id=checked['session_id'],expected_revision=checked['revision'],apply_request_id='drift',user_id=self.user,is_admin=True,store=self.store)
            conn.rollback(); conn.execute("UPDATE files SET lifecycle_status='active' WHERE file_id=%s", (fid,)); conn.commit()
            applied=sessions.apply_session(conn,session_id=checked['session_id'],expected_revision=checked['revision'],apply_request_id='fixed',user_id=self.user,is_admin=True,store=self.store)
        result_row = self.row(dict(version_id=applied['apply_result']['skill_version_id']))
        self.assertEqual(json.loads(result_row['authoring_meta_json'])['bundle_assets']['operations'][0]['role'], 'template')
        root=Path(result_row['bundle_root_path'])
        self.assertEqual((root/target['path']).read_bytes(), b'PK\x03\x04replacement')
        self.assertEqual((root/'references/more.pdf').read_bytes(),b'%PDF-more')

    def test_pending_text_hash_does_not_replace_host_operation_target_hash(self):
        session, base = self.session_fixture()
        target = next(f for f in session['bundle_assets']['files'] if f['path'] == 'README.md')
        candidate = deepcopy(session['current'])
        next(f for f in candidate['skill_spec']['bundle_files'] if f['path'] == 'README.md')['content'] = 'Pending changed guide.'
        with self.connection() as conn:
            edited = sessions.submit_candidate(conn, session_id=session['session_id'], expected_revision=session['revision'],
                candidate=candidate, user_id=self.user, is_admin=True, store=self.store)
        fid = self.asset('extra.pdf', b'%PDF-extra')
        added, _ = self.operate(edited, action='add', file_id=fid, role='reference')
        visible = next(f for f in added['bundle_assets']['files'] if f['path'] == 'README.md')
        self.assertEqual(visible['sha256'], target['sha256'])
        deleted, _ = self.operate(added, action='delete', target_ref=visible['asset_ref'], before_sha256=visible['sha256'], confirmed=True)
        with self.connection() as conn:
            checked = sessions.submit_candidate(conn, session_id=deleted['session_id'], expected_revision=deleted['revision'],
                candidate=deleted['current'], user_id=self.user, is_admin=True, store=self.store)
            applied = sessions.apply_session(conn, session_id=checked['session_id'], expected_revision=checked['revision'],
                apply_request_id='text-delete', user_id=self.user, is_admin=True, store=self.store)
        root = Path(self.row(dict(version_id=applied['apply_result']['skill_version_id']))['bundle_root_path'])
        self.assertFalse((root / 'README.md').exists())
        self.assertTrue((Path(self.row(base)['bundle_root_path']) / 'README.md').is_file())

    def test_api_strict_user_request_and_model_tool_has_no_operation(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_db,get_current_user
        from app.api.v1.general_authoring import router
        from app.schemas.auth import CurrentUser
        app=FastAPI();app.include_router(router,prefix='/api/v1')
        def connection():
            with self.connection() as conn: yield conn
        app.dependency_overrides[get_db]=connection
        app.dependency_overrides[get_current_user]=lambda:CurrentUser(self.user,'admin','test','test','standard')
        session,_=self.session_fixture(); target=next(f for f in session['bundle_assets']['files'] if f['path'].endswith('.xlsx'))
        payload=dict(operation_id='api-delete',action='delete',expected_revision=session['revision'],target_ref=target['asset_ref'],before_sha256=target['sha256'],confirmed=True)
        client=TestClient(app);url='/api/v1/general-authoring/sessions/'+session['session_id']+'/bundle-assets/operations'
        for field in ('actor','path','sha256','bundle_asset_state'):
            self.assertEqual(client.post(url,json={**payload,field:'forged'}).status_code,422)
        self.assertEqual(client.post(url,json={**payload,'confirmed':False}).status_code,422)
        self.assertEqual(client.post(url,json=payload).status_code,200)
        self.assertEqual(client.post(url,json=payload).json(),client.post(url,json=payload).json())
        from app.services.general_authoring_agent_service import _SKILL_TOOL_SCHEMAS
        self.assertNotIn('operate_bundle_asset', _SKILL_TOOL_SCHEMAS)
        self.assertNotIn('bundle-assets/operations', json.dumps(_SKILL_TOOL_SCHEMAS))
