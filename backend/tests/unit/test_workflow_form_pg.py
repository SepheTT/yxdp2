"""PR3 real isolated PG + Redis, offline routes; no real model or service restart."""
from tests.support import test_env  # noqa: F401
from tests.support.shape_gate import lift_shape_gate
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4
from app.schemas.authoring_form import parse_form
from app.services import authoring_form_service as forms
from app.services import authoring_form_compile_service as compile
from app.services import workflow_form_service as workflows
from app.services import workflow_cards_draft_service as drafts
from app.services import general_workflow_v2_service as v2
from app.services import general_authoring_session_service as sessions
from app.services.general_authoring_draft_store import DraftConflict
from tests.unit import test_authoring_form_compile_pg as fixture
from tests.unit import test_workflow_cards_pg as child_fixture
from tests.unit.test_workflow_cards import draft


class WorkflowFormPG(unittest.TestCase):
    setUpClass = classmethod(fixture.FormCompilePGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FormCompilePGTests.tearDownClass.__func__)
    connection = fixture.FormCompilePGTests.connection
    prepare = fixture.FormCompilePGTests.prepare
    generate = fixture.FormCompilePGTests.generate
    row = fixture.FormCompilePGTests.row

    def setUp(self):
        lift_shape_gate(self)
        fixture.FormCompilePGTests.setUp(self)
        child_fixture.CardsPG.setUp(self)

    def create(self, value=None):
        form = parse_form(dict(mode='workflow', name='合成流程', purpose='用途原文\r\n ', input='输入说明',
            output='输出原文', cards=value or draft()))
        with self.connection() as conn:
            return forms.create_form(conn, create_request_id=str(uuid4()), form=form, user_id=self.user)

    def read(self, result):
        with self.connection() as conn:
            return drafts.read_cards(conn, skill_id=result['skill_id'], version_id=result['version_id'], user_id=self.user)

    def save(self, result, projection, value=None):
        with self.connection() as conn:
            return drafts.save_cards(conn, skill_id=result['skill_id'], version_id=result['version_id'],
                expected_draft_etag_hash=projection['draft_etag_hash'], expected_cards_hash=projection['cards_hash'],
                cards=value or projection['cards'], user_id=self.user)

    def update(self, form, value):
        with self.connection() as conn:
            return forms.update_form(conn, form_draft_id=form['form_draft_id'], expected_revision=form['revision'],
                form=parse_form(value), user_id=self.user)

    def context(self, form, step_id='a', request_id=None):
        with self.connection() as conn:
            return workflows.create_return_context(conn, form_draft_id=form['form_draft_id'], expected_revision=form['revision'],
                step_id=step_id, request_id=request_id or str(uuid4()), user_id=self.user)

    def complete(self, form, context, version_id=None, action='complete'):
        with self.connection() as conn:
            return workflows.complete_return_context(conn, form_draft_id=form['form_draft_id'], context_id=context['context_id'],
                expected_revision=form['revision'], version_id=version_id, action=action, user_id=self.user)

    def child(self, context):
        with self.connection() as conn:
            child = forms.get_form(conn, form_draft_id=context['child_form_draft_id'], user_id=self.user)
        child['form'].update(name='新建子能力', purpose='子用途', input='输入', output='输出')
        child = self.update(child, child['form'])
        prepared = self.prepare(child)
        result = self.generate(child, prepared)
        # Synthetic published fixture; publish gates themselves are unchanged.
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s", (result['version_id'],))
            conn.execute("UPDATE skills SET status='published' WHERE skill_id=%s", (result['skill_id'],))
        return result

    def test_shared_prepare_generate_apply_metadata_exact_pins_and_no_model(self):
        form = self.create();prepared = self.prepare(form)
        self.assertFalse(prepared['issues'], prepared)
        result = self.generate(form, prepared)
        row = self.row(result)
        meta = json.loads(row['authoring_meta_json'])
        self.assertEqual(meta['workflow_cards'], prepared['workflow_cards'])
        self.assertEqual(meta['form_source']['source_text'], prepared['preview']['body'])
        self.assertEqual(row['is_published'], 0)
        self.assertEqual(result['editor_kind'], 'workflow_v2')
        frozen = json.loads(row['compiled_dsl_json'])['frozen_dependencies']['skills']
        self.assertEqual({v['skill_version_id'] for v in frozen.values()}, {'version_a', 'version_b'})
        self.assertTrue(self.read(result)['reversible'])
        self.assertEqual(self.generate(form, prepared), result)
        self.model.call_structured_exact.assert_not_called()
        with self.connection() as conn:
            count = conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s', (result['skill_id'],)).fetchone()['n']
            self.assertEqual(count, 1)

    def test_ability_trial_pointer_cannot_modify_workflow_generation(self):
        form = self.create()
        prepared = self.prepare(form)
        self.generate(form, prepared)
        with self.connection() as conn:
            before = forms.get_form(conn, form_draft_id=form['form_draft_id'], user_id=self.user)
            with self.assertRaisesRegex(forms.AuthoringFormError, 'form_preview_ability_required'):
                forms.update_form(conn, form_draft_id=form['form_draft_id'], expected_revision=form['revision'],
                    form=parse_form(form['form']), user_id=self.user, preview_run_id='ability-trial')
            after = forms.get_form(conn, form_draft_id=form['form_draft_id'], user_id=self.user)
        self.assertEqual(after, before)
        self.assertIsNone(after['generation'].get('preview_run_id'))
        self.assertEqual(after['generation']['workflow_cards'], prepared['workflow_cards'])

    def test_cross_connection_restore_revision_acl_and_incomplete_save(self):
        value = draft();value['steps'][0]['skill_ref'] = None
        form = self.create(value)
        self.assertIn('cards_skill_missing', [i['code'] for i in self.prepare(form)['issues']])
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_prepare_required'):
            self.generate(form, self.prepare(form))
        with self.connection() as conn:
            restored = forms.get_form(conn, form_draft_id=form['form_draft_id'], user_id=self.user)
            self.assertEqual(restored['form'], form['form'])
            with self.assertRaisesRegex(forms.AuthoringFormError, 'form_not_found'):
                forms.get_form(conn, form_draft_id=form['form_draft_id'], user_id='other')
        form['form']['notes'] = '修改'
        self.update(form, form['form'])
        with self.assertRaisesRegex(forms.AuthoringFormError, 'form_revision_conflict'):
            self.prepare(form)

    def test_live_pin_acl_readiness_and_qualification_rechecked_at_generate(self):
        for sql in ("UPDATE skill_versions SET is_published=0 WHERE skill_version_id='version_a'",
                    "UPDATE skill_versions SET runtime_status='pending' WHERE skill_version_id='version_a'"):
            form = self.create();prepared = self.prepare(form)
            with self.connection() as conn:
                conn.execute(sql)
            with self.assertRaisesRegex(forms.AuthoringFormError, 'form_source_changed'):
                self.generate(form, prepared)
            with self.connection() as conn:
                conn.execute("UPDATE skill_versions SET is_published=1,runtime_status='ready' WHERE skill_version_id='version_a'")
        form = self.create();prepared = self.prepare(form)
        with patch.object(sessions, 'route_is_available', return_value=False):
            with self.assertRaisesRegex(sessions.AuthoringError, 'route_unavailable'):
                self.generate(form, prepared)

    def test_apply_ttl_and_commit_then_redis_failure_recover_one_version(self):
        form = self.create();prepared = self.prepare(form)
        with patch.object(self.store, 'finish_session_apply', side_effect=RuntimeError('lost Redis response')):
            with self.assertRaises(RuntimeError):
                self.generate(form, prepared)
        with self.connection() as conn:
            g = compile._generation(forms._owned(conn, form['form_draft_id'], self.user), 0)
        self.store._redis().delete(self.store.session_key(g['session_id']))
        result = self.generate(form, prepared)
        with self.connection() as conn:
            saved = forms.get_form(conn, form_draft_id=form['form_draft_id'], user_id=self.user)
            self.assertEqual(saved['generation']['apply_result'], result)
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM skill_versions WHERE skill_id=%s', (result['skill_id'],)).fetchone()['n'], 1)

    def test_concurrent_prepare_and_generate_share_stable_identity(self):
        form = self.create();barrier = Barrier(2)
        def prepare(_):
            barrier.wait();return self.prepare(form)
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(prepare, range(2)))
        self.assertEqual(values[0]['prepared_hash'], values[1]['prepared_hash'])
        barrier = Barrier(2)
        def generate(_):
            barrier.wait()
            try:
                return self.generate(form, values[0])
            except DraftConflict:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(generate, range(2)))
        result = self.generate(form, values[0])
        self.assertTrue(any(r == result for r in results))
        self.assertTrue(all(r is None or r == result for r in results))

    def test_atomic_cards_save_meta_preserved_position_and_dual_cas(self):
        form = self.create();result = self.generate(form, self.prepare(form))
        before = self.read(result)
        value = deepcopy(before['cards']);value['steps'][0]['description'] = '新卡片说明'
        saved = self.save(result, before, value)
        current = self.read(result)
        self.assertEqual(current['cards_hash'], saved['cards_hash'])
        self.assertEqual(current['cards']['steps'][0]['description'], '新卡片说明')
        self.assertIn('form_source', json.loads(self.row(result)['authoring_meta_json']))
        with self.assertRaises(v2.WorkflowV2Error) as caught:
            self.save(result, before)
        self.assertEqual(caught.exception.code, 'cards_revision_conflict')
        forged = {**current, 'cards_hash': 'forged'}
        with self.assertRaises(v2.WorkflowV2Error) as caught:
            self.save(result, forged)
        self.assertEqual(caught.exception.code, 'cards_revision_conflict')
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s", (result['version_id'],))
        with self.assertRaises(v2.WorkflowV2Error) as caught:
            self.save(result, current)
        self.assertEqual(caught.exception.code, 'version_immutable')

    def test_canvas_live_projection_and_complex_refuses_cards_without_overwrite(self):
        form = self.create();result = self.generate(form, self.prepare(form))
        definition = json.loads(self.row(result)['compiled_dsl_json'])
        definition['nodes'][1]['label'] = '来自画布'
        definition['nodes'][1]['position'] = dict(x=333, y=444)
        with self.connection() as conn:
            v2.autosave_workflow_v2_draft(conn, skill_id=result['skill_id'], version_id=result['version_id'], workflow_definition=definition,
                expected_draft_etag_hash=self.read(result)['draft_etag_hash'], user_id=self.user, is_admin=False)
        projected = self.read(result)
        self.assertEqual(projected['cards']['steps'][0]['description'], '来自画布')
        self.save(result, projected)
        self.assertEqual(json.loads(self.row(result)['compiled_dsl_json'])['nodes'][1]['position'], dict(x=333, y=444))
        definition = json.loads(self.row(result)['compiled_dsl_json']);definition['nodes'][1]['error_policy']['max_attempts'] = 2
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s', (json.dumps(definition), result['version_id']))
        projected = self.read(result)
        self.assertFalse(projected['reversible'])
        with self.assertRaises(v2.WorkflowV2Error) as caught:
            self.save(result, projected, draft())
        self.assertEqual(caught.exception.code, 'cards_projection_read_only')
        self.assertEqual(json.loads(self.row(result)['compiled_dsl_json']), definition)

    def test_revise_exact_baseline_and_drift_refusal(self):
        form = self.create();first = self.generate(form, self.prepare(form))
        original = self.row(first)
        form['form']['notes'] = '修改稿'
        updated = self.update(form, form['form']);prepared = self.prepare(updated)
        with self.connection() as conn:
            definition = json.loads(original['compiled_dsl_json']);definition['nodes'][1]['label'] = '并发画布修改'
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s', (json.dumps(definition), first['version_id']))
        with self.assertRaisesRegex(forms.AuthoringFormError, 'base_version_conflict'):
            self.generate(updated, prepared)
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s', (original['compiled_dsl_json'], first['version_id']))
        second = self.generate(updated, prepared)
        self.assertEqual(second['skill_id'], first['skill_id'])
        self.assertNotEqual(second['version_id'], first['version_id'])
        self.assertEqual(self.row(first)['compiled_dsl_json'], original['compiled_dsl_json'])

    def test_return_host_link_exact_published_version_and_duplicate(self):
        form = self.create();request_id = str(uuid4());context = self.context(form, request_id=request_id)
        self.assertEqual(self.context(form, request_id=request_id), context)
        with self.connection() as conn:
            self.assertEqual(forms.get_form(conn, form_draft_id=form['form_draft_id'], user_id=self.user)['workflow_return_contexts'][context['context_id']], context)
        with self.assertRaisesRegex(forms.AuthoringFormError, 'workflow_return_version_unrelated'):
            self.complete(form, context, 'version_a')
        child = self.child(context)
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET is_published=0 WHERE skill_version_id=%s", (child['version_id'],))
        with self.assertRaisesRegex(forms.AuthoringFormError, 'workflow_skill_unavailable'):
            self.complete(form, context, child['version_id'])
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s", (child['version_id'],))
            # Newest unrelated-to-context published pin must never replace exact selected result.
            conn.execute("UPDATE skill_versions SET created_at='2000' WHERE skill_version_id=%s", (child['version_id'],))
        returned = self.complete(form, context, child['version_id'])
        self.assertEqual(returned['form']['revision'], 1)
        self.assertEqual(returned['form']['form']['cards']['steps'][0]['skill_ref'], dict(skill_id=child['skill_id'], skill_version_id=child['version_id']))
        self.assertEqual(self.complete(form, context, child['version_id']), returned)

    def test_return_cancel_deleted_changed_step_owner_and_parallel_callback(self):
        form = self.create();context = self.context(form)
        cancelled = self.complete(form, context, action='cancel')
        self.assertEqual(cancelled['form']['revision'], 0)
        self.assertEqual(self.complete(form, context, action='cancel'), cancelled)
        with self.assertRaisesRegex(forms.AuthoringFormError, 'workflow_return_conflict'):
            self.complete(form, context, 'version_a')
        for deleted in (False, True):
            form = self.create();context = self.context(form);child = self.child(context)
            value = deepcopy(form['form'])
            if deleted:
                value['cards']['steps'].pop(0)
            else:
                value['cards']['steps'][0]['description'] = '用户改写'
            changed = self.update(form, value)
            with self.assertRaisesRegex(forms.AuthoringFormError, 'form_revision_conflict'):
                self.complete(form, context, child['version_id'])
            with self.assertRaisesRegex(forms.AuthoringFormError, 'workflow_return_step_changed'):
                self.complete(changed, context, child['version_id'])
        form = self.create();context = self.context(form);child = self.child(context)
        with self.connection() as conn:
            with self.assertRaisesRegex(forms.AuthoringFormError, 'form_not_found'):
                workflows.complete_return_context(conn, form_draft_id=form['form_draft_id'], context_id=context['context_id'],
                    expected_revision=0, action='complete', version_id=child['version_id'], user_id='other', is_admin=True)
        barrier = Barrier(2)
        def callback(_):
            barrier.wait();return self.complete(form, context, child['version_id'])
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(callback, range(2)))
        self.assertEqual(values[0], values[1])
        self.assertEqual(values[0]['form']['revision'], 1)

    def test_legacy_json_without_mode_uses_original_ability_chain(self):
        # Independent single-file drafts are retired; the mode-less JSON stays on the workflow-child path.
        form = fixture.FormCompilePGTests.create_input(self, parse_form(dict(name='旧能力',purpose='用途',input='输入',output='输出')))
        with self.connection() as conn:
            conn.execute("UPDATE authoring_form_drafts SET form_json=form_json-'mode' WHERE form_draft_id=%s", (form['form_draft_id'],))
        prepared = self.prepare(form);result = self.generate(form, prepared)
        self.assertEqual(self.row(result)['runtime_mode'], 'deep_agent')
        with self.connection() as conn:
            self.assertEqual(forms.get_form(conn, form_draft_id=form['form_draft_id'], user_id=self.user)['form']['mode'], 'ability')

    def test_save_graph_and_meta_rollback_together_and_concurrent_edit_wins_once(self):
        form = self.create();result = self.generate(form, self.prepare(form));projection = self.read(result)
        original = self.row(result)
        value = deepcopy(projection['cards']);value['steps'][0]['description'] = '应回滚'
        real_dump = drafts.dumps_json
        def fail_metadata(value):
            if 'workflow_cards' in value:
                raise RuntimeError('metadata serialization failed')
            return real_dump(value)
        with patch.object(drafts, 'dumps_json', side_effect=fail_metadata):
            with self.assertRaisesRegex(RuntimeError, 'metadata serialization failed'):
                self.save(result, projection, value)
        self.assertEqual(self.row(result)['compiled_dsl_json'], original['compiled_dsl_json'])
        self.assertEqual(self.row(result)['authoring_meta_json'], original['authoring_meta_json'])
        barrier = Barrier(2)
        def save(index):
            updated = deepcopy(projection['cards']);updated['steps'][0]['description'] = str(index)
            barrier.wait()
            try:
                return self.save(result, projection, updated)
            except v2.WorkflowV2Error as exc:
                self.assertEqual(exc.code, 'cards_revision_conflict');return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(save, range(2)))
        self.assertEqual(sum(v is not None for v in values), 1)
        self.assertTrue(self.read(result)['reversible'])
        with self.connection() as conn:
            with self.assertRaises(v2.WorkflowV2Error) as caught:
                drafts.read_cards(conn, skill_id=result['skill_id'], version_id=result['version_id'], user_id='other')
            self.assertEqual(caught.exception.code, 'resource_access_denied')

    def test_form_candidate_and_sidecar_cannot_be_forged_at_formal_owner(self):
        form = self.create();prepared = self.prepare(form)
        with patch.object(sessions, 'apply_session', side_effect=RuntimeError('paused')):
            with self.assertRaises(RuntimeError):
                self.generate(form, prepared)
        with self.connection() as conn:
            g = compile._generation(forms._owned(conn, form['form_draft_id'], self.user), 0)
            state = self.store.get_session(user_id=self.user, session_id=g['session_id'])
            candidate = deepcopy(state['current_valid_snapshot'])
            candidate['workflow_spec']['workflow_definition']['nodes'][1]['label'] = '伪造'
            with self.assertRaises(sessions.AuthoringError) as caught:
                sessions.submit_candidate(conn, session_id=g['session_id'], expected_revision=state['revision'], candidate=candidate,
                    user_id=self.user, is_admin=True, store=self.store)
            self.assertIn('form_source_changed', caught.exception.detail)
            forged = deepcopy(state);forged['form_source']['workflow_cards']['step_node_map'] = {}
            self.assertIn('form_source_changed', sessions.validate_candidate_for_session(conn, session=forged,
                candidate=state['current_valid_snapshot'], user_id=self.user, is_admin=True))

    def test_save_during_workflow_apply_preserves_anchor_and_revises(self):
        form = self.create();prepared = self.prepare(form);original = sessions.apply_session;changed = None
        def concurrent_save(conn, **kwargs):
            nonlocal changed
            value = deepcopy(form['form']);value['notes'] = '并发保存'
            changed = self.update(form, value)
            return original(conn, **kwargs)
        with patch.object(sessions, 'apply_session', side_effect=concurrent_save):
            result = self.generate(form, prepared)
        with self.connection() as conn:
            row = forms._owned(conn, form['form_draft_id'], self.user)
            self.assertEqual(row['state'], 'editing')
            self.assertEqual(compile._generation(row, 0)['apply_result'], result)
            self.assertIsNone(compile._generation(row, 1))
        next_result = self.generate(changed, self.prepare(changed))
        self.assertEqual(next_result['skill_id'], result['skill_id'])
        self.assertNotEqual(next_result['version_id'], result['version_id'])

    def test_reject_old_version_after_child_revision_and_concurrent_registration(self):
        form = self.create();request_id = str(uuid4());barrier = Barrier(2)
        def register(_):
            barrier.wait();return self.context(form, request_id=request_id)
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(register, range(2)))
        self.assertEqual(values[0], values[1]);context = values[0]
        first = self.child(context)
        with self.connection() as conn:
            child = forms.get_form(conn, form_draft_id=context['child_form_draft_id'], user_id=self.user)
        value = deepcopy(child['form']);value['notes'] = '子能力新版'
        child = self.update(child, value)
        with self.assertRaisesRegex(forms.AuthoringFormError, 'workflow_return_version_unrelated'):
            self.complete(form, context, first['version_id'])
        second = self.generate(child, self.prepare(child))
        with self.assertRaisesRegex(forms.AuthoringFormError, 'workflow_return_version_unrelated'):
            self.complete(form, context, first['version_id'])
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s', (second['version_id'],))
        returned = self.complete(form, context, second['version_id'])
        self.assertEqual(returned['form']['form']['cards']['steps'][0]['skill_ref']['skill_version_id'], second['version_id'])

    def test_forms_and_cards_routes_acl_forgery_and_conflict_status(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.general_authoring import router
        from app.api.v1.workflow_v2_studio import router as card_router
        from app.schemas.auth import CurrentUser
        app = FastAPI();app.include_router(router, prefix='/api/v1');app.include_router(card_router, prefix='/api/v1')
        def connection():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = connection
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(self.user, 'admin', 'test', 'test', 'standard')
        client = TestClient(app);value = draft()
        response = client.post('/api/v1/general-authoring/forms', json=dict(create_request_id=str(uuid4()), form=dict(mode='workflow',name='API流程',purpose='API用途',cards=value)))
        self.assertEqual(response.status_code, 200, response.text)
        form = response.json()['data'];path = '/api/v1/general-authoring/forms/' + form['form_draft_id']
        prepared = client.post(path+'/prepare', json=dict(expected_revision=0)).json()['data']
        request = dict(expected_revision=0,prepared_hash=prepared['prepared_hash'],checks_review_hash=prepared['checks_review_hash'])
        self.assertEqual(client.post(path+'/generate',json={**request,'workflow_cards':{}}).status_code, 422)
        result_response = client.post(path+'/generate',json=request)
        self.assertEqual(result_response.status_code, 200, result_response.text)
        result = result_response.json()['data']
        cards_path = '/api/v1/workflow-v2/skills/'+result['skill_id']+'/versions/'+result['version_id']+'/cards'
        projected = client.get(cards_path).json()['data']
        payload = dict(expected_cards_hash=projected['cards_hash'],expected_draft_etag_hash=projected['draft_etag_hash'],cards=projected['cards'])
        payload['cards']['steps'][0]['description'] = 'API修改'
        self.assertEqual(client.put(cards_path,json=payload).status_code, 200)
        self.assertEqual(client.put(cards_path,json=payload).status_code, 409)
        self.assertEqual(client.put(cards_path,json={**payload,'authoring_meta':{}}).status_code, 422)
        context_request = dict(expected_revision=0,request_id=str(uuid4()),step_id='a')
        context_response = client.post(path+'/workflow-return-context',json=context_request)
        self.assertEqual(context_response.status_code, 200, context_response.text)
        context = context_response.json()['data'];complete_path = path+'/workflow-return-context/'+context['context_id']+'/complete'
        self.assertEqual(client.post(complete_path,json=dict(expected_revision=0,action='complete',version_id='version_a')).status_code,409)
        self.assertEqual(client.post(complete_path,json=dict(expected_revision=0,action='cancel',child_form_draft_id='forged')).status_code,422)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser('other','member','test','test','standard')
        self.assertEqual(client.get(path).status_code,404)
        self.assertEqual(client.post(path+'/prepare',json={'expected_revision':0}).status_code,404)
        self.assertEqual(client.get(cards_path).status_code,403)
        self.assertEqual(client.post(complete_path,json=dict(expected_revision=0,action='cancel')).status_code,404)

    def test_old_form_cannot_replace_canvas_edits_when_starting_revise(self):
        form = self.create();result = self.generate(form, self.prepare(form));projected = self.read(result)
        value = deepcopy(projected['cards']);value['steps'][0]['description'] = '新画布卡片'
        self.save(result, projected, value)
        form['form']['notes'] = '旧原稿更新'
        updated = self.update(form, form['form'])
        with self.assertRaisesRegex(forms.AuthoringFormError, 'base_version_conflict'):
            self.prepare(updated)
        self.assertEqual(self.read(result)['cards']['steps'][0]['description'], '新画布卡片')

    def test_legacy_without_sidecar_edit_preserves_actual_ids_and_positions(self):
        form = self.create();result = self.generate(form, self.prepare(form));row = self.row(result)
        graph = json.loads(row['compiled_dsl_json'])
        rename = {n['id']: 'legacy_' + str(i) for i,n in enumerate(graph['nodes'])}
        def rewrite(obj):
            if isinstance(obj, dict):
                for key in ('id','node_id','source','target'):
                    if isinstance(obj.get(key),str) and obj[key] in rename:obj[key]=rename[obj[key]]
                for item in obj.values():rewrite(item)
            elif isinstance(obj,list):
                for item in obj:rewrite(item)
        rewrite(graph);graph['nodes'][1]['position'] = dict(x=100,y=200)
        meta = json.loads(row['authoring_meta_json']);meta.pop('workflow_cards')
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s,authoring_meta_json=%s WHERE skill_version_id=%s',
                (json.dumps(graph),json.dumps(meta),result['version_id']))
        projected = self.read(result)
        self.assertTrue(projected['reversible'],projected)
        self.save(result,projected)
        saved = json.loads(self.row(result)['compiled_dsl_json'])
        self.assertEqual({n['id'] for n in saved['nodes']},set(rename.values()))
        self.assertEqual(saved['edges'],graph['edges'])
        self.assertEqual(saved['nodes'][1]['position'],dict(x=100,y=200))
        self.assertTrue(self.read(result)['reversible'])

    def test_return_create_retry_after_parent_edit_and_cancel_after_deleted_step(self):
        form = self.create();request_id=str(uuid4());context=self.context(form,request_id=request_id)
        value=deepcopy(form['form']);value['cards']['steps'].pop(0)
        changed=self.update(form,value)
        self.assertEqual(self.context(form,request_id=request_id),context)
        returned=self.complete(changed,context,action='cancel')
        self.assertEqual(returned['form']['revision'],1)
        self.assertEqual(returned['context']['state'],'cancelled')

    def test_return_parent_revision_conflict_includes_current_form_and_verified_pin(self):
        form=self.create();context=self.context(form);child=self.child(context)
        value=deepcopy(form['form']);value['notes']='另一个标签修改了说明'
        changed=self.update(form,value)
        with self.assertRaises(workflows.WorkflowReturnConflict) as caught:
            self.complete(changed,context,child['version_id'])
        self.assertEqual(caught.exception.code,'workflow_return_parent_changed')
        self.assertEqual(caught.exception.detail['current_form']['revision'],1)
        self.assertEqual(caught.exception.detail['available_version']['version_id'],child['version_id'])
        with self.connection() as conn:
            saved=forms.get_form(conn,form_draft_id=form['form_draft_id'],user_id=self.user)
        self.assertEqual(saved['form']['cards']['steps'][0]['skill_ref'],form['form']['cards']['steps'][0]['skill_ref'])
