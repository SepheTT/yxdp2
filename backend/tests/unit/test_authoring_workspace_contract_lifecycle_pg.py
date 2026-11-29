"""Workspace lifecycle contracts through the production authoring endpoints."""
from tests.support import test_env  # noqa: F401

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.schemas.author_shape import AuthorShape, output_hash, shape_hash
from app.schemas.authoring_form import AuthoringFormInput, WorkflowFormInput
from app.services import authoring_form_service as forms
from app.services import authoring_runtime_bridge as bridge
from app.services import authoring_workspace_identity as identity
from app.services import authoring_workspace_service as workspace
from app.services import skill_service
from app.services.authoring_workspace_adapters import ADAPTERS
from app.services.workflow_form_service import create_return_context
from tests.unit.authoring_workspace_contract_fixtures import CASES
from tests.unit import authoring_workspace_contract_pg as pg
from tests.unit import test_authoring_form_pg as fixture
from tests.unit.test_decision_authoring import rules


class WorkspaceLifecycleContract(unittest.TestCase):
    setUpClass = classmethod(fixture.AuthoringFormPGTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.AuthoringFormPGTests.tearDownClass.__func__)
    setUp = fixture.AuthoringFormPGTests.setUp
    connection = fixture.AuthoringFormPGTests.connection
    client = fixture.AuthoringFormPGTests.client
    create = fixture.AuthoringFormPGTests.create
    path = fixture.AuthoringFormPGTests.path

    def retirement(self, facts):
        raw = deepcopy(facts['form'])
        if 'author_shape' in raw:
            raw['author_shape_confirmation'] = {
                'shape_hash': shape_hash(AuthorShape.model_validate(raw['author_shape'])),
                'output_hash': output_hash(raw['output']),
            }
        form = AuthoringFormInput.model_validate(raw).model_dump(mode='json')
        client = self.client()
        endpoint = '/api/v1/general-authoring/forms'
        error = {'code': facts['code'], 'message': facts['message']}
        post = client.post(endpoint, json={'create_request_id': str(uuid4()), 'form': form})
        self.assertEqual((post.status_code, post.json().get('detail')), (409, error), post.text)

        # Historical row existed before the retirement gate. The user's
        # original fields survive GET and a retry of the original create key.
        saved = self.create(request_id=self.request_id)
        with self.connection() as conn:
            conn.execute('UPDATE authoring_form_drafts SET form_json=%s WHERE form_draft_id=%s',
                         (Jsonb(form), saved['form_draft_id']))
        path = self.path(saved)
        loaded = client.get(path).json()['data']
        self.assertTrue(loaded[facts['code']])
        self.assertEqual(loaded['form'], form)
        retry = client.post(endpoint, json={'create_request_id': self.request_id, 'form': {}})
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(retry.json()['data'], loaded)
        for response in (
            client.put(path, json={'expected_revision': 0, 'form': {}}),
            client.post(path + '/prepare', json={'expected_revision': 0}),
            client.post(path + '/generate', json={'expected_revision': 0, 'prepared_hash': 'synthetic',
                                                 'checks_review_hash': 'synthetic'}),
        ):
            self.assertEqual((response.status_code, response.json().get('detail')), (409, error), response.text)
        self.assertEqual(client.get(path).json()['data'], loaded)

        # The parent is an actual workflow draft with a pending return context,
        # created through its owner. The same form can be updated on that child.
        parent = self.create(WorkflowFormInput(mode='workflow', cards={
            'schema_version': 'workflow_cards/v1', 'form_revision': 0,
            'steps': [{'step_id': 'synthetic', 'description': '合成步骤'}],
        }).model_dump(mode='json'), request_id=str(uuid4()))
        with self.connection() as conn:
            context = create_return_context(conn, form_draft_id=parent['form_draft_id'],
                expected_revision=parent['revision'], request_id=str(uuid4()), step_id='synthetic', user_id=self.owner)
        child_path = self.path({'form_draft_id': context['child_form_draft_id']})
        child = client.get(child_path).json()['data']
        updated = client.put(child_path, json={'expected_revision': child['revision'], 'form': form})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertNotIn(facts['code'], client.get(child_path).json()['data'])
        self.assertEqual(client.get(child_path).json()['data']['form']['processing'], form['processing'])

        # A stored child id alone cannot authorize a draft after the parent
        # leaves the pending workflow path.
        with self.connection() as conn:
            # Public PUT clears a client-provided shape receipt. Use the
            # previously confirmed historical form for the parent-state test.
            conn.execute('UPDATE authoring_form_drafts SET form_json=%s WHERE form_draft_id=%s',
                         (Jsonb(form), context['child_form_draft_id']))
            conn.execute("UPDATE authoring_form_drafts SET state='archived' WHERE form_draft_id=%s",
                         (parent['form_draft_id'],))
        child = client.get(child_path).json()['data']
        self.assertTrue(child[facts['code']])
        blocked = client.put(child_path, json={'expected_revision': child['revision'], 'form': {}})
        self.assertEqual((blocked.status_code, blocked.json().get('detail')), (409, error))

    def test_record_check_waiting_draft_resumes_and_imports_its_first_rule_package(self):
        facts = CASES['record-checking', 'source_row']['09']
        historical_form = AuthoringFormInput.model_validate(facts['form']).model_dump(mode='json')
        waiting, retired = (self.create(request_id=str(uuid4())) for _ in range(2))
        with self.connection() as conn:
            for saved, assist in ((waiting, {'decision_package_wait': {'revision': 0, 'downloaded': True}}),
                                  (retired, {})):
                conn.execute('UPDATE authoring_form_drafts SET form_json=%s,assist_json=%s WHERE form_draft_id=%s',
                             (Jsonb(historical_form), Jsonb(assist), saved['form_draft_id']))

        client = self.client()
        waiting_path, retired_path = self.path(waiting), self.path(retired)
        before = client.get(waiting_path).json()['data']
        self.assertTrue(before['waiting_for_rule_package'])
        self.assertNotIn(facts['code'], before)
        self.assertIsNone(before['form'].get('decision'))
        invalid = client.post(waiting_path + '/decision/import', json={'expected_revision': 0, 'package': {}})
        self.assertEqual(invalid.status_code, 422, invalid.text)
        self.assertEqual(client.get(waiting_path).json()['data'], before)

        payload = {'expected_revision': 0, 'package': rules()}
        imported = client.post(waiting_path + '/decision/import', json=payload)
        self.assertEqual(imported.status_code, 200, imported.text)
        after = client.get(waiting_path).json()['data']
        self.assertEqual(after['revision'], 1)
        self.assertFalse(after['waiting_for_rule_package'])
        self.assertNotIn('decision_package_wait', after['assist'])
        self.assertEqual(after['assist']['decision_package']['revision'], 1)
        self.assertTrue(after['decision_validation']['valid'])
        self.assertNotIn(facts['code'], after)

        control = client.get(retired_path).json()['data']
        self.assertEqual(control['form'], before['form'])
        self.assertTrue(control[facts['code']])
        blocked = client.post(retired_path + '/decision/import', json=payload)
        self.assertEqual((blocked.status_code, blocked.json()['detail']['code']), (409, facts['code']))
        self.assertEqual(client.get(retired_path).json()['data'], control)

        retained_body = '保留的合成技能正文。'
        retained = self.create({**historical_form, 'body': retained_body}, request_id=str(uuid4()))
        retained = client.get(self.path(retained)).json()['data']
        self.assertEqual(retained['form']['body'], retained_body)
        self.assertNotIn(facts['code'], retained)



def retirement_case(facts):
    def run(self):
        self.retirement(facts)
    return run


for key, adapter in ADAPTERS.items():
    for variant in getattr(adapter, 'WORKSPACE_CONTRACT_VARIANTS', (None,)):
        setattr(WorkspaceLifecycleContract, f'test_09_{key}/{variant or "default"}',
                retirement_case(CASES[key, variant]['09']))


class WorkspaceFrozenLifecycleContract(pg.FrozenWorkspacePG, unittest.TestCase):
    def test_copied_source_row_facts_cannot_exercise_calculation_segment(self):
        key, variant = 'record-checking', 'calculation_segment'
        copied = deepcopy(CASES[key, 'source_row'])

        class CopiedCase:
            pass

        class DeclaredMode:
            WORKSPACE_CONTRACT_VARIANTS = (variant,)

        pg.install_cases(CopiedCase, {key: DeclaredMode}, {(key, variant): copied},
                         {'04': WorkspaceFrozenLifecycleContract.frozen_source})
        compile_bridge = bridge.compile_bridge

        def misrouted(checkpoint, confirmation, capabilities, **kwargs):
            self.assertEqual(confirmation['object_unit'], variant)
            # Route the real compile to original rows: the bridge itself
            # rejects a plan or a segment request on a source_row confirmation.
            declarations = {k: v for k, v in checkpoint['declarations'].items() if k != 'object_unit'}
            return compile_bridge({**checkpoint, 'declarations': declarations},
                                  {**confirmation, 'object_unit': 'source_row', 'calculation_plan': None},
                                  capabilities, **kwargs)

        with patch.object(bridge, 'compile_bridge', side_effect=misrouted):
            with self.assertRaisesRegex(AssertionError, 'frozen runtime object_unit'):
                getattr(CopiedCase, f'test_04_{key}/{variant}')(self)

    def version_row(self, conn, saved):
        return conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (saved.version,)).fetchone()

    def frozen_source(self, key, variant, facts):
        with self.connection() as conn:
            saved = self.freeze(conn, key, variant=variant, text=facts['text'], shape=facts['shape'], reference=True)
            version = self.version_row(conn, saved)
            root = identity.version_root(conn, version)
            attempt = root['attempts'][0]
            original, basis = workspace._exact_source(conn, root['workspace'], attempt,
                                                      user_id=self.user, is_admin=False)
            self.assertEqual(original.authoring_entry.original_text, facts['text'])
            self.assertEqual([member['file_id'] for member in basis['members']], [saved.reference])
            conn.execute("""UPDATE authoring_form_drafts
                SET form_json=jsonb_set(form_json,'{authoring_entry,original_text}',to_jsonb(%s::text))
                WHERE form_draft_id=%s""", ('合成修改后的要求。', saved.root))
            self.assertEqual(workspace._exact_source(conn, root['workspace'], attempt,
                             user_id=self.user, is_admin=False), (original, basis))
            conn.execute("""UPDATE authoring_form_drafts
                SET form_json=jsonb_set(form_json,'{authoring_entry,original_text}',to_jsonb(%s::text))
                WHERE form_draft_id=%s""", ('合成篡改的冻结来源。', saved.source))
            with self.assertRaisesRegex(forms.AuthoringFormError, facts['error']):
                workspace._exact_source(conn, root['workspace'], attempt, user_id=self.user, is_admin=False)
            self.assertEqual(self.version_row(conn, saved), version)
            self.assertEqual(identity.version_root(conn, version), {})

    def release_anchor(self, key, variant, facts):
        with self.connection() as conn:
            saved = self.freeze(conn, key, variant=variant, text=facts['text'], shape=facts['shape'])
            basis = self.version_row(conn, saved)
            row = forms._owned(conn, saved.root, self.user, for_update=True)
            ws = row['assist_json']['workspace']
            ws['review_target'] = {'run_id': saved.run, 'version_id': saved.version}
            workspace._write(conn, row, ws)
            conn.commit()
            self.assertEqual(identity.allowed_review(conn, basis, run_id=saved.run), (True, saved.run))
            unrelated = str(uuid4())
            self.assertFalse(identity.allowed_review(conn, basis, run_id=unrelated)[0])
            with self.assertRaisesRegex(ValueError, facts['publish_error']):
                skill_service.publish_version(conn, saved.skill, saved.version, '合成发布',
                    user_id=self.admin, is_admin=True, workspace_review_run_id=unrelated)
            conn.rollback()
            self.assertEqual(self.version_row(conn, saved), basis)
            with self.assertRaisesRegex(ValueError, facts['rollback_error']):
                skill_service.rollback_skill(conn, saved.skill, saved.version, user_id=self.admin, is_admin=True)
            conn.rollback()
            self.assertEqual(self.version_row(conn, saved), basis)
            if key == 'document-file':
                self.assertTrue(ADAPTERS[key].assess_review(conn, saved.skill, saved.version, saved.run))
                self.assertFalse(ADAPTERS[key].assess_review(conn, saved.skill, saved.version, unrelated))

    def resume_reservation(self, key, variant, facts):
        with self.connection() as conn:
            saved = self.freeze(conn, key, variant=variant, text=facts['text'], shape=facts['shape'])
            row = forms._owned(conn, saved.root, self.user, for_update=True)
            ws = row['assist_json']['workspace']
            ws['current'] = None
            workspace._write(conn, row, ws)
            conn.execute('DELETE FROM general_runs WHERE run_id=%s', (saved.run,))
            conn.commit()
            before = forms.get_form(conn, form_draft_id=saved.root, user_id=self.user)['workspace']
            self.assertEqual(before['attempts'][0]['status'], facts['resume_status'])
            self.assertTrue(before['attempts'][0]['reserved'])
            self.assertTrue(before['attempts'][0]['active'])
            self.assertEqual(before['attempts'][0]['request_key'], saved.request_key)

        args = dict(root_id=saved.root, user_id=self.user, is_admin=False, request_key=saved.request_key,
                    expected_workspace_revision=0, purpose='initial')
        both = Barrier(2)

        def resume():
            with self.connection() as conn:
                both.wait(timeout=10)
                return workspace.reserve_attempt(conn, **args)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(resume) for _ in range(2)]
            first, second = [future.result(timeout=15) for future in futures]
        self.assertEqual(first, second)
        self.assertEqual((first['source_draft_id'], first['version_id'], first['run_id']),
                         (saved.source, saved.version, saved.run))
        with self.connection() as conn:
            after = forms.get_form(conn, form_draft_id=saved.root, user_id=self.user)['workspace']
            self.assertEqual(after, before)
            with self.assertRaisesRegex(forms.AuthoringFormError, 'workspace_request_conflict'):
                workspace.reserve_attempt(conn, **{**args, 'expected_workspace_revision': 1})
            conn.rollback()
            cancelled = workspace.update_workspace(conn, root_id=saved.root, user_id=self.user,
                expected_workspace_revision=after['workspace_revision'], cancel_reserved_key=saved.request_key)['workspace']
            self.assertEqual(cancelled['attempts'][0]['status'], 'cancelled')
            self.assertFalse(cancelled['attempts'][0]['active'])
            self.assertIsNone(cancelled['current'])
            with self.assertRaisesRegex(forms.AuthoringFormError, 'workspace_attempt_superseded'):
                workspace.reserve_attempt(conn, **args)
            conn.rollback()
            late = workspace._advance(conn, saved.root, saved.request_key, {}, user_id=self.user, is_admin=False)
            self.assertIsNone(late['current'])
            self.assertEqual(len(late['attempts']), 1)


pg.install_cases(WorkspaceFrozenLifecycleContract, ADAPTERS, CASES, {
    '04': WorkspaceFrozenLifecycleContract.frozen_source,
    '05': WorkspaceFrozenLifecycleContract.release_anchor,
    '08': WorkspaceFrozenLifecycleContract.resume_reservation,
})


if __name__ == '__main__':
    unittest.main()
