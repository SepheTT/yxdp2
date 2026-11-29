"""Workspace lifecycle contracts through the production authoring endpoints."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import unittest
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.schemas.author_shape import AuthorShape, output_hash, shape_hash
from app.schemas.authoring_form import AuthoringFormInput, WorkflowFormInput
from app.services.authoring_workspace_adapters import ADAPTERS
from app.services.workflow_form_service import create_return_context
from tests.unit.authoring_workspace_contract_fixtures import CASES
from tests.unit import test_authoring_form_pg as fixture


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
        self.assertEqual(retry.json()['data']['form'], form)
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



def retirement_case(facts):
    def run(self):
        self.retirement(facts)
    return run


for key, adapter in ADAPTERS.items():
    for variant in getattr(adapter, 'WORKSPACE_CONTRACT_VARIANTS', (None,)):
        setattr(WorkspaceLifecycleContract, f'test_09_{key}/{variant or "default"}',
                retirement_case(CASES[key, variant]['09']))


if __name__ == '__main__':
    unittest.main()
