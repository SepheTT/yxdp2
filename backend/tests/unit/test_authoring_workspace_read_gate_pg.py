"""PR1 closure3: the single read gate, proved on real entries for trial and formal runs, member and admin.

Every route is collected from the router modules themselves (feature flags do not hide one), path and
query run ids alike. Only model calls are replaced; the executor, child runs and publication are real.
"""
from tests.support import test_env  # noqa: F401

from dataclasses import replace
import importlib
import pkgutil
import re
import sys
import time
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.services import authoring_workspace_service as workspace
from app.services.workspace_material_binding import WORKSPACE_STEP_UNAVAILABLE
from tests.unit import test_authoring_workspace_table_batch_fix_pg as fixes

REVIEW_TEXT = fixes.REVIEW_TEXT
# Routes that take a run id but never serve a skill run's result, each for a stated reason. Anything else
# answering 200 after the step is withdrawn fails the test.
NOT_RESULT_READERS = {
    # Admin audit log filtered by run id: who opened which source, no result body.
    '/api/v1/audits/document-access': 'audit metadata',
    # Admin runtime diagnostic: a strict whitelist without result text or source text.
    '/api/v1/platform/runtime-diagnostics/{run_id}': 'whitelisted diagnostic',
}
# Document distillation "runs" are distillation directories on disk, a different id space from skill runs.
OTHER_RUN_SPACES = ('/api/v1/document-distillation/',)


def all_routes():
    """Every APIRoute of every v1 router module, including ones a feature flag leaves unmounted."""
    import app.api.v1 as package
    routes = []
    for info in pkgutil.iter_modules(package.__path__):
        module = importlib.import_module(f'app.api.v1.{info.name}')
        router = getattr(module, 'router', None)
        if router is not None:
            routes.append((module, router))
    return routes


def route_client(case, user_id, role):
    """A client over every v1 route (feature flags all on), as this user and role."""
    app = FastAPI()
    base = get_settings()
    # Every feature switch on, so no reader route hides behind a flag.
    settings = replace(base, **{name: True for name, value in vars(base).items()
                                if name.startswith('feature_') and isinstance(value, bool)})
    for module, router in all_routes():
        app.include_router(router, prefix='/api/v1')
        if hasattr(module, 'get_settings'):
            case.enterContext(patch.object(module, 'get_settings', return_value=settings))
    # Code that opens its own connection reads the test database too.
    # (Another fixture may already have replaced a module's opener, so replace every one.)
    for name, module in list(sys.modules.items()):
        if name.startswith('app.') and callable(getattr(module, 'get_conn', None)):
            case.enterContext(patch.object(module, 'get_conn', case.connection))
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id, role, 'Read gate', 'offline', 'standard')

    def db():
        with case.connection() as conn:
            yield conn

    app.dependency_overrides[get_db] = db
    return TestClient(app)


def run_routes(app):
    """GET routes that read one run: by path (run_id, task_id, external_run_id) or by a run_id query."""
    found = []
    for route in app.routes:
        if not isinstance(route, APIRoute) or 'GET' not in route.methods or route.path.startswith(OTHER_RUN_SPACES):
            continue
        query = {param.name for param in route.dependant.query_params}
        if re.search(r'\{(run_id|task_id|external_run_id)[^}]*\}', route.path) or 'run_id' in query:
            found.append((route.path, query))
    return sorted(found)


def probe(client, routes, run_id):
    """Each route's (status, body) for this run."""
    codes = {}
    for path, query in routes:
        url = re.sub(r'\{(run_id|task_id|external_run_id)[^}]*\}', run_id, path)
        url = re.sub(r'\{item_index[^}]*\}', '0', url)
        url = re.sub(r'\{[^}]+\}', 'x', url)
        params = {'run_id': run_id} if 'run_id' in query else {}
        if 'node_id' in query:
            params['node_id'] = 'judge'
        response = client.get(url, params=params)
        codes[path] = (response.status_code, response.text)
    return codes


def served_after_withdrawal(case, codes):
    """Routes still answering 200 that are result readers."""
    return sorted(path for path, (code, _) in codes.items() if code == 200 and path not in NOT_RESULT_READERS)


class ReadGateClosurePG(fixes.TableBatchReviewFixesPG):
    def formal_run(self, conn, *, share_table=False):
        """Publish the trial and run it formally from the ordinary table page, executor untouched."""
        root, request, run_id, step, material = self.published_trial(conn)
        run = self.publish(conn, root, run_id)
        if share_table:
            conn.execute("UPDATE files SET visibility_scope='shared' WHERE file_id=%s", (material['file_id'],))
        conn.commit()
        member = self.client()
        payload = dict(skill_id=run['skill_id'], skill_version_id=run['skill_version_id'], file_id=material['file_id'],
                       mapping=material['mapping'])
        previewed = member.post('/api/v1/skill-runs/table-review/preview', json=payload)
        started = member.post('/api/v1/skill-runs/table-review/start',
                              json=dict(payload, material_hash=previewed.json()['data']['material_hash']))
        self.assertEqual(started.status_code, 200, started.text)
        formal = started.json()['data']['run_id']
        deadline = time.monotonic() + 90
        while True:
            with self.connection() as reader:
                row = reader.execute('SELECT status,error_text FROM general_runs WHERE run_id=%s', (formal,)).fetchone()
            if row['status'] in ('success', 'failed', 'cancelled', 'partial_failed') or time.monotonic() > deadline:
                break
            time.sleep(0.5)
        self.assertEqual(row['status'], 'success', row['error_text'])
        return root, run_id, formal, step, run

    def test_every_run_route_for_trial_and_formal_runs_as_member_and_admin(self):
        with self.connection() as conn:
            root, trial, formal, step, _ = self.formal_run(conn, share_table=True)
        clients = {'member': route_client(self, self.user, 'member'), 'admin': route_client(self, self.admin, 'admin')}
        routes = run_routes(clients['member'].app)
        paths = {path for path, _ in routes}
        self.assertGreaterEqual(len(paths), 35)
        self.assertNotIn('/api/v1/workflow-v2/skills/{skill_id}/versions/{version_id}/resume-plan',
                         {route.path for route in clients['member'].app.routes})
        # Mechanically complete: chat routes behind a flag and run ids passed as a query are included.
        for expected in ('/api/v1/chat/artifacts/{run_id}/{filename:path}', '/api/v1/library/files/saved-artifacts',
                         '/api/v1/skills/{skill_id}/versions/{version_id}/encounter-trial-readiness',
                         '/api/v1/general-tasks/{run_id}', '/api/v1/skill-runs/{run_id}/events',
                         '/api/v1/chat/sessions/{session_id}/skill-runs/{run_id}/card',
                         '/api/v1/external/skill-runs/{external_run_id}',
                         '/api/v1/workflow-v2/test-runs/{run_id}/events', *NOT_RESULT_READERS):
            self.assertIn(expected, paths)
        before = {(who, kind): probe(client, routes, run_id)
                  for who, client in clients.items() for kind, run_id in (('trial', trial), ('formal', formal))}
        # Not vacuous: as admin and member these exits serve each run while the reviewer still verifies.
        expected_ok = {
            ('member', 'formal'): ('/api/v1/skill-runs/{run_id}', '/api/v1/skill-runs/{run_id}/table-review/summary',
                                   '/api/v1/skill-runs/{run_id}/result-view', '/api/v1/general-tasks/{run_id}'),
            ('admin', 'formal'): ('/api/v1/skill-runs/{run_id}/events', '/api/v1/general-tasks/{run_id}/events',
                                  '/api/v1/general-tasks/{run_id}', '/api/v1/skill-runs/{run_id}/table-review/summary'),
            ('member', 'trial'): ('/api/v1/skill-runs/{run_id}', '/api/v1/skill-editor/previews/{run_id}',
                                  '/api/v1/skill-runs/{run_id}/table-review/summary'),
            ('admin', 'trial'): ('/api/v1/skill-runs/{run_id}/events', '/api/v1/skill-runs/{run_id}/table-review/summary'),
        }
        for combo, paths_ok in expected_ok.items():
            for path in paths_ok:
                self.assertEqual(before[combo][path][0], 200, (combo, path, before[combo][path][1][:200]))
        with self.connection() as conn:
            conn.execute("UPDATE skills SET status='archived', archived_at=now()::text WHERE skill_id=%s", (step['skill_id'],))
            conn.commit()
        for (who, kind), run_id in (((who, kind), run_id) for who in clients for kind, run_id in
                                    (('trial', trial), ('formal', formal))):
            after = probe(clients[who], routes, run_id)
            for path, (code, text) in after.items():
                with self.subTest(who=who, run=kind, route=path):
                    self.assertNotEqual(code, 500, text[:200])
                    self.assertNotIn(REVIEW_TEXT, text)
                    self.assertNotIn('不合理', text)
                    if code == 200 and path not in NOT_RESULT_READERS:
                        # Only the workspace's own checked projection still answers for a trial run.
                        self.assertEqual((kind, path), ('trial', '/api/v1/skill-editor/previews/{run_id}'))
            # Each previously served raw exit now says why in plain words.
            for path in expected_ok[(who, kind)]:
                if path != '/api/v1/skill-editor/previews/{run_id}' and 'events' not in path:
                    with self.subTest(who=who, run=kind, reason=path):
                        self.assertIn(after[path][0], (403, 404))

        detail = clients['member'].get(f'/api/v1/skill-runs/{formal}')
        self.assertIn(WORKSPACE_STEP_UNAVAILABLE, detail.text)

    def test_trial_diagnosis_and_examples_really_reach_the_gate(self):
        """Every caller of a draft's trial row (diagnosis, examples, assist rounds, decision trials) goes
        through draft_trial_row. Over HTTP a workspace's source drafts are hidden and its root has no
        generated version, so the gate is reached on the source draft through the services themselves."""
        from app.services import authoring_examples_service as examples
        from app.services import authoring_form_service as forms
        from app.services import authoring_trial_diagnose_service as diagnosis

        with self.connection() as conn:
            root, request, run_id, step, _ = self.published_trial(conn)
            _, ws, _ = workspace._owned(conn, root, self.user)
            source_id = workspace._attempt_for_run(ws, run_id)['source_draft_id']
            draft = forms._owned(conn, source_id, self.user)
            # Before: the trial is this draft's own and readable.
            self.assertEqual(diagnosis.draft_trial_row(conn, draft, run_id, user_id=self.user, is_admin=False)['run_id'], run_id)
            conn.execute("UPDATE skills SET status='archived', archived_at=now()::text WHERE skill_id=%s", (step['skill_id'],))
            conn.commit()
            for is_admin in (False, True):
                with self.subTest(admin=is_admin), self.assertRaisesRegex(forms.AuthoringFormError, 'trial_run_not_found'):
                    diagnosis.draft_trial_row(conn, draft, run_id, user_id=self.user, is_admin=is_admin)
            with self.assertRaisesRegex(forms.AuthoringFormError, 'trial_run_not_found'):
                examples.save_example(conn, form_draft_id=source_id, user_id=self.user, is_admin=False, run_id=run_id,
                                      label='例', input={'a': 1}, conclusion='合理')
            conn.rollback()
        client = self.client()
        for draft_id in (root, source_id):
            form = f'/api/v1/general-authoring/forms/{draft_id}'
            for response in (client.post(form + '/examples', json={'run_id': run_id, 'label': '例', 'input': {'a': 1}}),
                             client.post(form + '/trial-diagnose', json={'run_id': run_id, 'kind': 'conclusion', 'text': '结论不对'})):
                with self.subTest(url=str(response.url)):
                    # The examples route and the old diagnosis body retired with the old form (batch 3).
                    self.assertIn(response.status_code, (404, 409, 422), response.text[:200])
                    self.assertNotIn(REVIEW_TEXT, response.text)

    def test_list_export_of_formal_runs_skips_withdrawn_batches_and_never_500s(self):
        from io import BytesIO
        from openpyxl import load_workbook

        with self.connection() as conn:
            root, trial, formal, step, run = self.formal_run(conn)
        client = self.client()
        exported = client.get('/api/v1/skill-runs/export', params={'skill_id': run['skill_id']})
        self.assertEqual(exported.status_code, 200, exported.text[:200])
        book = load_workbook(BytesIO(exported.content), read_only=True)
        try:
            # Not vacuous: the formal batch run is in the export before the step is withdrawn.
            self.assertIn('批量', str([row for sheet in book for row in sheet.values]))
        finally:
            book.close()
        with self.connection() as conn:
            conn.execute("UPDATE skills SET status='archived', archived_at=now()::text WHERE skill_id=%s", (step['skill_id'],))
            conn.commit()
        page = client.get('/api/v1/skill-runs')
        self.assertEqual(page.status_code, 200)
        row, = [row for row in page.json()['data']['items'] if row['run_id'] == formal]
        self.assertEqual(row['display_subtitle'], '主资料不可用')
        self.assertIsNone(row['result_status_facts'])
        self.assertEqual(row['result_completion']['state'], 'coverage_unknown')
        refused = client.get('/api/v1/skill-runs/export', params={'skill_id': run['skill_id']})
        self.assertNotEqual(refused.status_code, 500, refused.text[:200])
        self.assertEqual(refused.status_code, 404, refused.text[:200])
        self.assertIn('export_runs_not_readable', refused.text)
        self.assertNotIn(REVIEW_TEXT, refused.text)


for name in [name for name in vars(fixes.TableBatchReviewFixesPG) if name.startswith('test_')]:
    setattr(ReadGateClosurePG, name, None)


if __name__ == '__main__':
    unittest.main()
