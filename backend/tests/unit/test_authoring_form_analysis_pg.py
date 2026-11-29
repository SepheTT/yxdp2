"""PR4 API + PG revision + private Redis, exact provider and checks substitutes."""
from tests.support import test_env  # noqa: F401
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1.general_authoring import router
from app.schemas.auth import CurrentUser
from app.schemas.authoring_form import AuthoringFormInput, FormAsset
from app.services import authoring_form_service as forms
from app.services import authoring_form_compile_service as compile
from app.services import general_authoring_session_service as sessions
from app.services.authoring_annotation_service import AuthoringAnnotationAnalysisService
from app.services.authoring_form_analysis_service import AuthoringFormAnalysisService
from app.services.general_authoring_draft_store import DraftConflict, DraftNotFound, DraftStoreUnavailable
from tests.unit import test_authoring_form_compile_pg as fixtures
from tests.unit.test_authoring_analysis import ROUTE, RESOLVED, response


class FormAnalysisPGTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.FormCompilePGTests.tearDownClass.__func__)
    connection = fixtures.FormCompilePGTests.connection
    create = fixtures.FormCompilePGTests.create
    prepare = fixtures.FormCompilePGTests.prepare
    generate = fixtures.FormCompilePGTests.generate
    asset = fixtures.FormCompilePGTests.asset
    row = fixtures.FormCompilePGTests.row

    def setUp(self):
        fixtures.FormCompilePGTests.setUp(self)
        self.provider = unittest.mock.MagicMock()
        self.provider.chat_tools_exact.return_value = response()
        self.engine = AuthoringAnnotationAnalysisService(store=self.store, llm_client=self.provider)
        self.enterContext(patch.object(self.engine, '_route', return_value=(RESOLVED, ROUTE)))
        self.adapter = AuthoringFormAnalysisService(analysis=self.engine)
        self.enterContext(patch.object(sessions, 'confirm_brief', side_effect=AssertionError('form must not confirm_brief')))
        self.app = FastAPI()
        self.app.include_router(router, prefix='/api/v1')
        def connection():
            with self.connection() as conn:
                yield conn
        self.app.dependency_overrides[get_db] = connection
        self.actor(self.user)
        self.client = TestClient(self.app)
        self.enterContext(patch('app.services.authoring_form_analysis_service.AuthoringFormAnalysisService', return_value=self.adapter))

    def actor(self, user, role='member'):
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser(user, role, 'test', 'test', 'standard')

    def path(self, draft, analysis=None, suffix=''):
        return '/api/v1/general-authoring/forms/' + draft['form_draft_id'] + '/analyses' + ('/' + analysis['analysis_id'] if analysis else '') + suffix

    def begin(self, draft, **payload):
        result = self.client.post(self.path(draft), json=dict(expected_revision=draft['revision'], request_id='request', **payload))
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()['data']

    def run_target(self, draft, analysis, target='purpose', attempt='a1'):
        return self.client.post(self.path(draft, analysis, '/targets'), json=dict(target_id=target, attempt_id=attempt))

    def saved(self, draft):
        with self.connection() as conn:
            return deepcopy(forms._owned(conn, draft['form_draft_id'], self.user))

    def update(self, draft, **changes):
        data = {**draft['form'], **changes}
        with self.connection() as conn:
            return forms.update_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=draft['revision'],
                form=AuthoringFormInput(**data), user_id=self.user, is_admin=True)

    def test_begin_get_are_deterministic_only_and_preserve_pg(self):
        draft = self.create()
        before = self.saved(draft)
        state = self.begin(draft)
        self.assertEqual(state['revision'], 0)
        self.assertEqual(state['scope'], ['purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes'])
        self.assertTrue(state['full_scope'])
        self.assertEqual(self.client.get(self.path(draft, state)).status_code, 200)
        self.provider.chat_tools_exact.assert_not_called()
        self.model.call_structured_exact.assert_not_called()
        after = self.saved(draft)
        self.assertEqual(before, after)
        self.assertFalse(after['generation_json'])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) n FROM skills WHERE owner_user_id=%s', (self.user,)).fetchone()['n'], 0)

    def test_owner_acl_all_four_endpoints_even_admin(self):
        draft = self.create()
        state = self.begin(draft)
        for role in ('member', 'admin'):
            self.actor('other', role)
            results = [self.client.post(self.path(draft), json=dict(expected_revision=0, request_id='x')),
                self.client.get(self.path(draft, state)), self.run_target(draft, state),
                self.client.post(self.path(draft, state, '/cancel'))]
            self.assertEqual([r.status_code for r in results], [404]*4)
        self.provider.chat_tools_exact.assert_not_called()

    def test_revision_conflict_and_request_idempotency(self):
        draft = self.create()
        state = self.begin(draft, targets=['purpose'])
        # Frozen requests return first result even if route/catalog changed.
        with patch.object(self.engine, '_route', side_effect=AssertionError('no re-resolve')):
            self.assertEqual(self.begin(draft, targets=['purpose']), state)
        for payload in (dict(expected_revision=1, request_id='request', targets=['purpose']),
                        dict(expected_revision=0, request_id='request', targets=['output'])):
            r = self.client.post(self.path(draft), json=payload)
            self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(self.client.post(self.path(draft), json=dict(expected_revision=0, request_id='other', targets=['wrong'])).status_code, 409)

    def test_target_attempt_idempotency_and_partial_scope(self):
        draft = self.create()
        state = self.begin(draft, targets=['purpose'])
        r = self.run_target(draft, state)
        self.assertEqual(r.status_code, 200, r.text)
        result = r.json()['data']
        self.assertEqual(result['status'], 'completed')
        self.assertFalse(result['full_scope'])
        self.assertEqual(result['message'], '仅分析所选栏目，没发现明显问题')
        self.assertEqual(self.run_target(draft, state).json()['data'], result)
        self.assertEqual(self.run_target(draft, state, attempt='a2').json()['data'], result)
        self.assertEqual(self.provider.chat_tools_exact.call_count, 1)
        self.assertEqual(self.run_target(draft, state, 'output').status_code, 409)

    def test_invalid_submission_fails_and_manual_retry_only_target(self):
        draft = self.create()
        state = self.begin(draft, targets=['purpose', 'output'])
        self.provider.chat_tools_exact.return_value = {**response(), 'finish_reason': 'length'}
        r = self.run_target(draft, state)
        self.assertEqual(r.json()['data']['targets'][0]['status'], 'failed')
        self.assertIsNone(r.json()['data']['message'])
        self.provider.chat_tools_exact.return_value = response()
        again = self.run_target(draft, state, attempt='a2').json()['data']
        self.assertEqual(again['targets'][0]['attempt_count'], 2)
        self.assertEqual(again['targets'][1]['status'], 'pending')
        self.run_target(draft, state, attempt='a1')
        self.assertEqual(self.provider.chat_tools_exact.call_count, 2)

    def test_cancel_is_idempotent_no_background_or_new_calls(self):
        draft = self.create()
        state = self.begin(draft)
        r = self.client.post(self.path(draft, state, '/cancel'))
        self.assertEqual(r.json()['data']['status'], 'cancelled')
        self.assertEqual(self.client.post(self.path(draft, state, '/cancel')).json(), r.json())
        self.assertEqual(self.run_target(draft, state).status_code, 409)
        self.provider.chat_tools_exact.assert_not_called()

    def test_cancel_during_provider_rejects_late_result(self):
        draft = self.create()
        state = self.begin(draft, targets=['purpose'])
        def late(**kw):
            self.assertTrue(kw['should_continue']())
            self.assertEqual(self.client.post(self.path(draft, state, '/cancel')).status_code, 200)
            self.assertFalse(kw['should_continue']())
            return response({'annotations': [dict(section='purpose', field_key='purpose', quote='用途', kind='suggestion', category='other', problem='迟到', advice='修改')]})
        self.provider.chat_tools_exact.side_effect = late
        result = self.run_target(draft, state).json()['data']
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(result['targets'][0]['envelope']['projection']['annotations'], [])
        self.assertIn('llml_test', result['targets'][0]['attempts_json'])

    def test_save_processing_and_all_file_material_changes_stale(self):
        for changes in (dict(notes='修改'), dict(processing='encounter'), dict(record_variant='medication_review'),
                        dict(assets=[dict(file_id=self.asset('sample.csv', b'age\n18'), role='input_sample')])):
            with self.subTest(changes=list(changes)):
                draft = self.create()
                state = self.begin(draft)
                updated = self.update(draft, **changes)
                result = self.client.get(self.path(draft, state)).json()['data']
                self.assertEqual((result['status'], result['message']), ('stale', '待重新分析'))
                self.assertTrue(all(t['status'] == 'stale' for t in result['targets']))
                new = self.client.post(self.path(updated), json=dict(expected_revision=updated['revision'], request_id='new'))
                self.assertEqual(new.status_code, 200, new.text)
                self.assertEqual(self.run_target(draft, state).status_code, 409)

    def test_blocked_legacy_table_transition_preserves_current_analysis(self):
        # An independent draft (a workflow child may still choose a table).
        draft = self.create('encounter')
        state = self.begin(draft)
        before = self.saved(draft)
        with self.assertRaises(forms.AuthoringFormError) as blocked:
            self.update(draft, processing='table')
        self.assertEqual((blocked.exception.code, blocked.exception.status_code), ('legacy_authoring_read_only', 409))
        self.assertEqual(self.saved(draft), before)
        self.assertEqual(self.client.get(self.path(draft, state)).json()['data'], state)

    def test_pg_revision_protects_late_reply_with_redis_invalidation_unavailable(self):
        draft = self.create()
        state = self.begin(draft, targets=['purpose'])
        def late(**kwargs):
            with self.connection() as conn:
                # Prove no PG row lock is held during the provider wait.
                conn.execute('SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s FOR UPDATE NOWAIT', (draft['form_draft_id'],))
            with patch.object(forms, 'invalidate_analyses'):
                updated = self.update(draft, purpose='全新原文')
            self.assertFalse(kwargs['should_continue']())
            new = self.client.post(self.path(updated), json=dict(expected_revision=1, request_id='new', targets=['purpose']))
            self.assertEqual(new.status_code, 200, new.text)
            return response()
        self.provider.chat_tools_exact.side_effect = late
        result = self.run_target(draft, state)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['data']['status'], 'stale')
        self.assertFalse(result.json()['data']['targets'][0]['model_analyzed'])
        self.assertEqual(self.saved(draft)['form_json']['purpose'], '全新原文')

    def test_new_analysis_same_revision_cannot_be_overwritten_by_old_reply(self):
        draft = self.create()
        old = self.begin(draft, targets=['purpose'])
        def late(**kw):
            r = self.client.post(self.path(draft), json=dict(expected_revision=0, request_id='new', targets=['output']))
            self.assertEqual(r.status_code, 200, r.text)
            return response()
        self.provider.chat_tools_exact.side_effect = late
        result = self.run_target(draft, old).json()['data']
        self.assertEqual(result['status'], 'stale')
        self.assertEqual(result['targets'][0]['envelope']['projection']['annotations'], [])

    def test_live_file_bytes_and_acl_change_make_analysis_stale(self):
        for change in ('bytes', 'acl'):
            fid = self.asset('sample.csv', b'age\n18')
            draft = self.create(assets=[FormAsset(file_id=fid, role='input_sample')])
            state = self.begin(draft)
            with self.connection() as conn:
                if change == 'acl':
                    conn.execute("UPDATE files SET owner_user_id='other' WHERE file_id=%s", (fid,))
                else:
                    path = conn.execute('SELECT stored_path FROM files WHERE file_id=%s', (fid,)).fetchone()['stored_path']
                    Path(path).write_bytes(b'changed')
            r = self.client.get(self.path(draft, state))
            self.assertEqual(r.json()['data']['status'], 'stale')
        self.provider.chat_tools_exact.assert_not_called()

    def test_expiry_is_explicit_and_keeps_original(self):
        draft = self.create()
        state = self.begin(draft)
        key, _ = self.store.analysis_keys(self.user, draft['form_draft_id'], state['analysis_id'])
        self.store._redis().delete(key)
        r = self.client.get(self.path(draft, state))
        self.assertEqual((r.status_code, r.json()['detail']), (404, 'analysis_expired'))
        self.assertEqual(self.saved(draft)['form_json'], draft['form'])

    def test_ability_workflow_boundary_and_server_owned_snapshot(self):
        draft = self.create()
        state = self.begin(draft)
        self.assertEqual(state['mode'], 'ability')
        self.assertEqual(state['available_modes'], ['ability', 'workflow'])
        self.assertTrue(state['workflow_analysis_available'])
        r = self.client.post(self.path(draft), json=dict(expected_revision=0, request_id='workflow', mode='workflow'))
        self.assertEqual((r.status_code, r.json()['detail']), (422, 'form_analysis_mode_mismatch'))
        for extra in ('snapshot', 'owner_user_id', 'platform_snapshot', 'form'):
            self.assertEqual(self.client.post(self.path(draft), json=dict(expected_revision=0, request_id='x', **{extra: {}})).status_code, 422)
        self.assertEqual(self.run_target(draft, state, 'card-1').status_code, 422)

    def test_samples_and_actual_three_processing_contracts_no_guessed_columns(self):
        fid = self.asset('sample.csv', b'age\n18')
        # Uploaded runtime paths retain the extension; the shared generic file
        # fixture uses an extensionless path, so qualify this test's own CSV.
        with self.connection() as conn:
            row = conn.execute('SELECT stored_path,storage_key FROM files WHERE file_id=%s', (fid,)).fetchone()
            Path(row['stored_path']).rename(row['stored_path'] + '.csv')
            conn.execute('UPDATE files SET stored_path=%s,storage_key=%s WHERE file_id=%s',
                (row['stored_path'] + '.csv', row['storage_key'] + '.csv', fid))
        for processing, required_type in (('material', 'textarea'), ('table', 'text'), ('encounter', 'encounter')):
            draft = self.create(processing, assets=[FormAsset(file_id=fid, role='input_sample')])
            state = self.begin(draft)
            dep = state['targets'][0]['envelope']['dependencies']
            self.assertEqual(dep['sample']['status'], 'unconfirmed')
            self.assertEqual(dep['sample']['columns'], [])
            self.assertEqual(dep['contract']['fields'][0]['type'], required_type)
            self.assertEqual(dep['contract']['required_columns'], [])
            self.assertIsNone(dep['mapping'])
            self.assertEqual(dep['values_status'], 'not_checked')

    def test_current_owner_operation_issues_are_independent_of_ai(self):
        draft = self.create(steps='自动发送报告到邮件')
        state = self.begin(draft)
        self.assertIn('form_email_unavailable', [i['code'] for i in state['platform_issues']])
        target = next(t for t in state['targets'] if t['target_id'] == 'steps')
        ann = target['envelope']['projection']['annotations'][0]
        self.assertEqual((ann['kind'], ann['source'], ann['rule_evidence']['code']), ('must_fix', 'platform', 'form_email_unavailable'))
        self.provider.chat_tools_exact.assert_not_called()
        prepared = self.prepare(draft)
        r = self.client.post('/api/v1/general-authoring/forms/' + draft['form_draft_id'] + '/generate', json=dict(expected_revision=0,
            prepared_hash=prepared['prepared_hash'], checks_review_hash=prepared['checks_review_hash']))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()['detail']['issues'], prepared['issues'])

    def test_generate_rechecks_operations_even_catalog_hash_unchanged(self):
        draft = self.create(steps='自动发送报告到邮件')
        real = sessions._brief_catalog
        def available(*args, **kwargs):
            cat = real(*args, **kwargs)
            cat['operations'] = {'connections': [dict(id='configured')]}
            return cat
        with patch.object(sessions, '_brief_catalog', side_effect=available):
            prepared = self.prepare(draft)
        self.assertEqual(prepared['issues'], [])
        with self.assertRaises(forms.AuthoringFormError) as caught:
            self.generate(draft, prepared)
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.detail['issues'][0]['code'], 'form_email_unavailable')
        self.provider.chat_tools_exact.assert_not_called()

    def test_generate_rechecks_live_contract_availability_even_hash_unchanged(self):
        draft = self.create()
        prepared = self.prepare(draft)
        real = sessions._brief_catalog
        def denied(*args, **kwargs):
            cat = real(*args, **kwargs)
            for entry in cat['entries']:
                if entry['id'].startswith('input.'):
                    for b in entry.get('bindings', []):
                        b['availability']['available'] = False
            return cat
        with patch.object(sessions, '_brief_catalog', side_effect=denied):
            with self.assertRaises(forms.AuthoringFormError) as caught:
                self.generate(draft, prepared)
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.detail['issues'][0]['code'], 'form_contract_unavailable')

    def test_generate_catalog_unavailable_is_service_error(self):
        draft = self.create()
        prepared = self.prepare(draft)
        with patch.object(sessions, '_brief_catalog', side_effect=RuntimeError('unavailable')):
            with self.assertRaises(forms.AuthoringFormError) as caught:
                self.generate(draft, prepared)
        self.assertEqual((caught.exception.code, caught.exception.status_code), ('form_catalog_unavailable', 503))

    def test_ai_failed_cancelled_unused_and_running_add_no_generation_gate(self):
        for status in ('unused', 'failed', 'cancelled', 'running'):
            with self.subTest(status=status):
                draft = self.create()
                prepared = self.prepare(draft)
                before = self.saved(draft)['generation_json']
                state = None
                if status != 'unused':
                    state = self.begin(draft, targets=['purpose'])
                    if status == 'failed':
                        self.provider.chat_tools_exact.side_effect = RuntimeError('fake failure')
                        self.assertEqual(self.run_target(draft, state).json()['data']['status'], 'failed')
                        self.provider.chat_tools_exact.side_effect = None
                    elif status == 'cancelled':
                        self.client.post(self.path(draft, state, '/cancel'))
                    elif status == 'running':
                        payload = self.store.get_analysis(user_id=self.user, form_id=draft['form_draft_id'], analysis_id=state['analysis_id'])
                        self.store.claim_analysis_target(user_id=self.user, form_id=draft['form_draft_id'], analysis_id=state['analysis_id'],
                            target_id='purpose', attempt_id='running', snapshot_hash=payload['snapshot_hash'], now=self.engine.clock())
                self.assertEqual(self.saved(draft)['generation_json'], before)
                result = self.generate(draft, prepared)
                self.assertTrue(result['version_id'])
                if status == 'running':
                    self.assertEqual(self.client.get(self.path(draft, state)).json()['data']['status'], 'cancelled')
                self.assertNotIn('annotations', json.dumps(self.saved(draft)['generation_json']))

    def test_negative_and_explanatory_operations_do_not_block_generation(self):
        for text in ('不要自动发送报告到邮件', '未来接入邮件', '示例：自动从HIS获取病历'):
            draft = self.create(steps=text)
            state = self.begin(draft)
            self.assertEqual(state['platform_issues'], [])
            self.assertTrue(self.generate(draft, self.prepare(draft))['version_id'])

    def test_archived_form_stales_existing_analysis_and_rejects_new(self):
        draft = self.create()
        state = self.begin(draft)
        with self.connection() as conn:
            forms.archive_form(conn, form_draft_id=draft['form_draft_id'], expected_revision=0, user_id=self.user)
        self.assertEqual(self.client.get(self.path(draft, state)).json()['data']['status'], 'stale')
        self.assertEqual(self.client.post(self.path(draft), json=dict(expected_revision=1, request_id='new')).status_code, 409)


    def reference(self):
        fid = self.asset('guide.md', b'guideline')
        with self.connection() as conn:
            conn.execute("""INSERT INTO kb_documents(doc_id,source_file_id,doc_title,doc_type,source_channel,
                owner_user_id,index_status,is_searchable,created_at,upload_status,parse_status)
                VALUES(%s,%s,'formal','guideline','library_upload',%s,'success',true,'test','success','success')""",
                (str(uuid4()), fid, self.user))
        return fid

    def test_basis_material_change_stales_old_analysis(self):
        draft = self.create()
        state = self.begin(draft)
        updated = self.update(draft, basis_file_ids=[self.reference()])
        self.assertEqual(self.client.get(self.path(draft, state)).json()['data']['status'], 'stale')
        r = self.client.post(self.path(updated), json=dict(expected_revision=1, request_id='new'))
        self.assertEqual(r.status_code, 200, r.text)

    def test_save_and_initialize_race_cannot_register_old_revision(self):
        draft = self.create()
        original = self.engine.begin
        def racing(*args, **kwargs):
            self.update(draft, notes='new revision')
            return original(*args, **kwargs)
        with patch.object(self.engine, 'begin', side_effect=racing):
            r = self.client.post(self.path(draft), json=dict(expected_revision=0, request_id='old'))
        self.assertEqual(r.status_code, 409, r.text)
        self.provider.chat_tools_exact.assert_not_called()
        self.assertEqual(self.saved(draft)['revision'], 1)

    def test_running_target_conflicts_and_same_attempt_is_idempotent(self):
        draft = self.create()
        state = self.begin(draft, targets=['purpose', 'output'])
        started, release = Event(), Event()
        def blocking(**kwargs):
            started.set()
            if not release.wait(10):
                raise AssertionError('test release timeout')
            return response()
        self.provider.chat_tools_exact.side_effect = blocking
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.run_target, draft, state)
            try:
                self.assertTrue(started.wait(10))
                duplicate = self.run_target(draft, state)
                self.assertEqual(duplicate.status_code, 200, duplicate.text)
                self.assertEqual(duplicate.json()['data']['status'], 'running')
                self.assertEqual(self.run_target(draft, state, attempt='other').status_code, 409)
                self.assertEqual(self.run_target(draft, state, target='output').status_code, 409)
                self.assertEqual(self.provider.chat_tools_exact.call_count, 1)
            finally:
                release.set()
            self.assertEqual(future.result().status_code, 200)

    def test_platform_fix_new_revision_releases_gate_without_ai(self):
        draft = self.create(steps='自动从HIS获取病历')
        old = self.prepare(draft)
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_platform_issues'):
            self.generate(draft, old)
        updated = self.update(draft, steps='用户上传病历')
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_revision_conflict'):
            self.generate(draft, old)
        new = self.prepare(updated)
        self.assertEqual(new['issues'], [])
        self.assertTrue(self.generate(updated, new)['version_id'])
        self.provider.chat_tools_exact.assert_not_called()

    def test_generation_rechecks_actual_file_acl_and_basis_readiness(self):
        fid = self.asset('sample.txt', b'input')
        draft = self.create(assets=[FormAsset(file_id=fid, role='input_sample')])
        prepared = self.prepare(draft)
        with self.connection() as conn:
            conn.execute("UPDATE files SET lifecycle_status='archived' WHERE file_id=%s", (fid,))
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_file_not_accessible'):
            self.generate(draft, prepared)
        fid = self.reference()
        draft = self.create(basis_file_ids=[fid])
        prepared = self.prepare(draft)
        with self.connection() as conn:
            conn.execute("UPDATE kb_documents SET index_status='pending',is_searchable=false WHERE source_file_id=%s", (fid,))
        with self.assertRaises(ValueError):
            self.generate(draft, prepared)

    def test_generate_survives_optional_analysis_store_outage(self):
        draft = self.create()
        prepared = self.prepare(draft)
        with patch('app.services.general_authoring_draft_store.GeneralAuthoringDraftStore.cancel_form_analysis',
                   side_effect=DraftStoreUnavailable('draft_store_unavailable')):
            self.assertTrue(self.generate(draft, prepared)['version_id'])

    def test_model_sees_authorized_originals_and_only_annotation_submission(self):
        draft = self.create()
        state = self.begin(draft, targets=['purpose'])
        self.assertEqual(self.run_target(draft, state).status_code, 200)
        kwargs = self.provider.chat_tools_exact.call_args.kwargs
        self.assertEqual([t['function']['name'] for t in kwargs['tools']], ['submit_annotations'])
        context = json.loads(kwargs['messages'][1]['content'])
        self.assertEqual(context['target']['fields'][0]['text'], draft['form']['purpose'])
        self.assertEqual(context['mode'], 'ability')
        self.assertEqual(kwargs['source_context']['user_id'], self.user)
        self.assertTrue(kwargs['source_context']['source_id'].startswith('general_authoring_analysis:'))
        self.assertEqual(self.saved(draft)['form_json'], draft['form'])
        self.assertFalse(self.saved(draft)['generation_json'])

    def test_route_failure_or_unknown_catalog_does_not_start_model(self):
        draft = self.create()
        with patch.object(sessions, '_brief_catalog', side_effect=RuntimeError('unknown')):
            r = self.client.post(self.path(draft), json=dict(expected_revision=0, request_id='unknown'))
        self.assertEqual((r.status_code, r.json()['detail']), (503, 'form_catalog_unavailable'))
        with patch.object(self.engine, '_route', side_effect=DraftConflict('analysis_route_changed')):
            r = self.client.post(self.path(draft), json=dict(expected_revision=0, request_id='route'))
        self.assertEqual((r.status_code, r.json()['detail']), (409, 'analysis_route_changed'))
        self.provider.chat_tools_exact.assert_not_called()
        self.assertTrue(self.generate(draft, self.prepare(draft))['version_id'])
