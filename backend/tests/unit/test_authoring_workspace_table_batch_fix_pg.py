"""Review fixes for the published-step table batch, through the real HTTP and runtime entries.

Only model calls are replaced. The executor, child runs, publication and the formal run page
entries run as in production.
"""
from tests.support import test_env  # noqa: F401

import json
import time
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from openpyxl import load_workbook

from app.core.database import loads_json
from app.services import authoring_workspace_service as workspace
from app.services import authoring_workspace_workflow as workflow
from app.services import workflow_published_step as published
from app.services import workspace_workflow_material as materials
from app.services.run_artifact_service import resolve_accessible_artifact_path
from app.services.table_review_entry_service import file_path, inspect_table
from tests.unit import test_authoring_workspace_table_batch_pg as base

REVIEW_TEXT = '该行用法需核对'
CALCULATION_LABELS = {'specification': '规格', 'quantity': '数量'}
POLICY = {'grouping': 'group', 'group_key_field': '处方号', 'group_continuation': 'previous',
          'check_fields': {'drug': ['药品']}}


class TableBatchReviewFixesPG(base.TableBatchWorkspacePG):
    def publish(self, conn, root, run_id):
        run = conn.execute('SELECT skill_id,skill_version_id FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
        self.confirm_table_summary(conn, run_id)
        saved = type('Saved', (), dict(root=root, run=run_id, skill=run['skill_id'], version=run['skill_version_id']))
        self.publish_workflow(conn, saved)
        return run

    def published_trial(self, conn):
        root, request, run_id, step, material = self.trial(conn)
        self.advance(conn, root, request, run_id)
        return root, request, run_id, step, material

    # Every raw reader exit of a run (GET unless noted). Each must pass the single read gate.
    RAW_EXITS = (
        ('get', ''), ('get', '/result-view'), ('get', '/result-view/items'), ('get', '/result-view/export'),
        ('get', '/batch-report'), ('post', '/batch-report'), ('post', '/batch-report/confirm'),
        ('get', '/item-reviews'), ('get', '/item-reviews?item_index=0'),
        ('patch', '/item-reviews'), ('get', '/progress'), ('get', '/controls'),
        ('get', '/table-review/summary'), ('get', '/table-review/items/0'),
        ('get', '/table-review/items/0?include_source=true'), ('get', '/table-review/export'),
        ('get', '/table-review/mapping'), ('get', '/batch-check'),
        ('general', ''), ('general', '/events'),
    )

    def test_only_revoked_reviewer_closes_every_raw_exit_and_the_workspace_withholds_each_group(self):
        from app.services.workspace_material_binding import WORKSPACE_STEP_UNAVAILABLE
        with self.connection() as conn:
            root, request, run_id, step, _ = self.published_trial(conn)
            self.confirm_table_summary(conn, run_id)
        path = f'/api/v1/skill-runs/{run_id}'
        owner = self.client()
        exported = owner.get(path + '/table-review/export')
        self.assertEqual(exported.status_code, 200, exported.text)
        before = {suffix: owner.get(path + suffix).status_code for method, suffix in self.RAW_EXITS if method == 'get'}
        # Not vacuous: these exits serve the result while every reviewer still verifies.
        readable = ('', '/result-view', '/result-view/items', '/result-view/export', '/batch-report', '/item-reviews',
                    '/table-review/summary', '/table-review/items/0', '/table-review/export', '/progress')
        self.assertEqual({suffix: before[suffix] for suffix in readable}, dict.fromkeys(readable, 200))
        self.assertEqual(owner.get(f'/api/v1/general-tasks/{run_id}').status_code in (200, 404), True)
        with self.connection() as conn:
            artifact = json.loads(conn.execute('SELECT output_artifacts_json FROM general_runs WHERE run_id=%s',
                                               (run_id,)).fetchone()['output_artifacts_json'])[-1]['path']
            # Only the reviewer skill is withdrawn; the table and every cited document stay readable.
            conn.execute("UPDATE skills SET status='archived', archived_at=now()::text WHERE skill_id=%s", (step['skill_id'],))
            conn.commit()
        for method, suffix in self.RAW_EXITS:
            with self.subTest(exit=(method, suffix)):
                if method == 'general':
                    response = owner.get(f'/api/v1/general-tasks/{run_id}{suffix}')
                elif method == 'patch':
                    response = owner.patch(path + suffix, json={'item_key': 'items/0', 'item_hash': '0' * 64,
                        'expected_revision': 0, 'status': 'confirmed', 'note': '不得写入'})
                else:
                    response = getattr(owner, method)(path + suffix)
                self.assertNotEqual(response.status_code, 200, response.text[:300])
                self.assertNotIn(REVIEW_TEXT, response.text)
                self.assertNotIn('不合理', response.text)
        # The detail route says why in plain words.
        detail = owner.get(path)
        self.assertIn(WORKSPACE_STEP_UNAVAILABLE, detail.text)
        with self.connection() as conn:
            with self.assertRaisesRegex(ValueError, 'ARTIFACT_(ACCESS_DENIED|RUN_NOT_FOUND)'):
                resolve_accessible_artifact_path(conn, run_id=run_id, artifact_path=artifact, user_id=self.user, role='member')
            # The MCP status tool reads through the same gate.
            from app.services.object_access_policy import check_object_read_access
            self.assertEqual(check_object_read_access(conn, table_name='general_runs', id_column='run_id', id_value=run_id,
                user_id=self.user, role='member', owner_column='user_id'), WORKSPACE_STEP_UNAVAILABLE)
        # The workspace's own projection still opens and withholds every group one by one.
        preview = owner.get(f'/api/v1/skill-editor/previews/{run_id}')
        self.assertEqual(preview.status_code, 200, preview.text[:300])
        self.assertNotIn(REVIEW_TEXT, preview.text)
        items = preview.json()['workspace_result']['report']['items']
        self.assertTrue(items and all(item['status'] == 'unavailable' for item in items))
        self.assertEqual(self.client().get(f'/api/v1/general-authoring/forms/{root}').status_code, 200)

    def every_run_route(self):
        """Mechanically: every GET route of the application whose path names one run."""
        from fastapi import FastAPI
        from fastapi.routing import APIRoute
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.main import app as application
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.router.routes.extend(route for route in application.routes if isinstance(route, APIRoute))

        def db():
            with self.connection() as conn:
                yield conn

        # Included routes resolve overrides through the application they were included in.
        saved = dict(application.dependency_overrides)
        self.addCleanup(lambda: (application.dependency_overrides.clear(), application.dependency_overrides.update(saved)))
        application.dependency_overrides[get_current_user] = lambda: CurrentUser(
            self.user, 'member', 'Workspace contract', 'offline', 'standard')
        application.dependency_overrides[get_db] = db
        for module in ('general_tasks', 'skill_test', 'skill_runs'):
            target = __import__(f'app.api.v1.{module}', fromlist=['get_settings'])
            if hasattr(target, 'get_settings'):
                self.enterContext(patch.object(target, 'get_settings', return_value=self.settings))
        routes = sorted({route.path for route in app.routes if isinstance(route, APIRoute) and 'GET' in route.methods
                         and ('{run_id}' in route.path or '{task_id}' in route.path)})
        return TestClient(app), routes

    def test_every_run_route_of_the_application_passes_the_read_gate(self):
        """Neon closure2: no route that reads one run may serve a withdrawn step's result, and none may 500."""
        import re
        with self.connection() as conn:
            root, request, run_id, step, _ = self.published_trial(conn)
            self.confirm_table_summary(conn, run_id)
            conn.execute("UPDATE skills SET status='archived', archived_at=now()::text WHERE skill_id=%s", (step['skill_id'],))
            conn.commit()
        client, routes = self.every_run_route()
        self.assertGreater(len(routes), 30)
        served, codes = [], {}
        for route in routes:
            path = route.replace('{run_id}', run_id).replace('{task_id}', run_id)
            path = re.sub(r'\{item_index[^}]*\}', '0', path)
            path = re.sub(r'\{[^}]+\}', 'x', path)
            with self.subTest(route=route):
                response = client.get(path)
                self.assertNotEqual(response.status_code, 500, (route, response.text[:200]))
                self.assertNotIn(REVIEW_TEXT, response.text)
                self.assertNotIn('不合理', response.text)
                codes[route] = response.status_code
                if response.status_code == 200:
                    served.append(route)
        # Only the workspace's own checked projection still answers; it withholds every group.
        self.assertEqual(served, ['/api/v1/skill-editor/previews/{run_id}'], codes)
        # Trial diagnosis and saving an example read the raw run: they pass the same gate.
        form = f'/api/v1/general-authoring/forms/{root}'
        diagnosed = self.client().post(form + '/trial-diagnose', json={'run_id': run_id, 'kind': 'wrong', 'text': '为什么'})
        self.assertIn(diagnosed.status_code, (403, 404, 409, 422), diagnosed.text[:200])
        example = self.client().post(form + '/examples', json={'run_id': run_id, 'label': '例', 'input': {}})
        self.assertIn(example.status_code, (403, 404, 409, 422), example.text[:200])
        self.assertNotIn(REVIEW_TEXT, diagnosed.text + example.text)

    def test_list_export_leaves_out_unreadable_runs_and_says_so(self):
        with self.connection() as conn:
            _, _, run_id, step, _ = self.published_trial(conn)
            self.confirm_table_summary(conn, run_id)
            run = conn.execute('SELECT skill_id FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            conn.execute("UPDATE skills SET status='archived', archived_at=now()::text WHERE skill_id=%s", (step['skill_id'],))
            conn.commit()
            from app.services import skill_run_router_service as router
            data = None
            try:
                data = router.export_skill_runs(conn, skill_id=run['skill_id'], user_id=self.user, role='member', department=None)
            except router.SkillRunRouteError as exc:
                self.assertIn(exc.status_code, (404,))
        if data is not None:
            book = load_workbook(BytesIO(data), read_only=True)
            try:
                self.assertNotIn(REVIEW_TEXT, str([row for sheet in book for row in sheet.values]))
            finally:
                book.close()
        response = self.client().get('/api/v1/skill-runs/export', params={'skill_id': run['skill_id']})
        self.assertNotEqual(response.status_code, 500, response.text[:200])
        self.assertNotIn(REVIEW_TEXT, response.text)

    def test_formal_run_with_calculation_columns_runs_without_freeze_drift(self):
        with self.connection() as conn:
            root = self.identified(conn)
            self.action(conn, root, 'confirm_workflow_requirements', self.workflow_table_step(conn))
            data = '处方号,药品,规格,数量,用法\nA1,合成甲药,20mg*14片,1,每日一次\nA2,合成乙药,40mg*7支,2,每日两次\n'.encode()
            file_id = self.asset('calc.csv', data)
            inspection = inspect_table(Path(file_path(conn, file_id, self.user, False)))
            mapping = inspection['mapping']
            # What the ordinary table page proposes for calculation columns (matchCalculationColumns).
            fields = {key: title for key, title in inspection['fields'].items() if mapping['column_mapping'].get(key)}
            mapping['supply_days_mapping'] = {key: next(field for field, title in fields.items() if title == label)
                                              for key, label in CALCULATION_LABELS.items()}
            material = {'file_id': file_id, 'mapping': mapping}
            found = self.action(conn, root, 'inspect_workflow_material', material)['result']
            self.action(conn, root, 'confirm_workflow_material', dict(material, slot='primary',
                                                                      selection_digest=found['selection_digest']))
            request = self.reserve(conn, root)
            run_id = self.run_attempt(conn, request)
            self.advance(conn, root, request, run_id)
            run = self.publish(conn, root, run_id)
        member = self.client()
        payload = dict(skill_id=run['skill_id'], skill_version_id=run['skill_version_id'], file_id=file_id, mapping=mapping)
        previewed = member.post('/api/v1/skill-runs/table-review/preview', json=payload)
        self.assertEqual(previewed.status_code, 200, previewed.text)
        started = member.post('/api/v1/skill-runs/table-review/start',
                              json=dict(payload, material_hash=previewed.json()['data']['material_hash']))
        self.assertEqual(started.status_code, 200, started.text)
        formal = started.json()['data']['run_id']
        deadline = time.monotonic() + 90
        while True:
            with self.connection() as conn:
                row = conn.execute('SELECT status,error_text,inputs_json FROM general_runs WHERE run_id=%s', (formal,)).fetchone()
            if row['status'] in ('success', 'failed', 'cancelled', 'partial_failed') or time.monotonic() > deadline:
                break
            time.sleep(0.5)
        self.assertEqual(row['status'], 'success', row['error_text'])
        frozen = json.loads(loads_json(row['inputs_json'], {})['_table_review']['inputs']['mapping'])
        self.assertEqual(frozen['supply_days_mapping'], mapping['supply_days_mapping'])

    def test_step_change_alone_starts_a_revision_over_http_even_when_the_old_table_is_unreadable(self):
        with self.connection() as conn:
            root, request, run_id, step, material = self.published_trial(conn)
            run = conn.execute('SELECT skill_version_id FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            replacement = self.workflow_table_step(conn, name='合成替换审核')
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.other, material['file_id']))
            conn.commit()
        client = self.client()
        form_path = f'/api/v1/general-authoring/forms/{root}'
        base_target = dict(version_id=run['skill_version_id'], run_id=run_id)

        def act(name, payload, target=base_target):
            revision = client.get(form_path).json()['data']['workspace']['workspace_revision']
            response = client.post(form_path + '/workspace/actions', json=dict(action=name, request_id=str(uuid4()),
                expected_workspace_revision=revision, base=target, payload=payload))
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()['data']

        act('change_workflow_step', dict(skill_id=replacement['skill_id'], version_id=replacement['version_id']))
        view = client.get(form_path).json()['data']['workspace']['adapter_view']
        self.assertEqual(view['step_changes']['skill_id'], replacement['skill_id'])
        fresh = None
        with self.connection() as conn:
            fresh = self.workflow_material(conn, materials.TABLE)
        found = act('inspect_workflow_material', fresh, target=None)['result']
        act('confirm_workflow_material', dict(fresh, slot='primary', selection_digest=found['selection_digest']), target=None)
        impact = act('revision_impact', {})['result']
        revision = client.get(form_path).json()['data']['workspace']['workspace_revision']
        with client.stream('POST', form_path + '/workspace/runs', json=dict(request_key=str(uuid4()),
                expected_workspace_revision=revision, purpose='revision', base_version_id=base_target['version_id'],
                base_run_id=run_id, expected_impact_digest=impact['impact_digest'])) as response:
            self.assertEqual(response.status_code, 200)
            for _ in response.iter_lines():
                pass
        with self.connection() as conn:
            latest = conn.execute('''SELECT run_id,status,skill_version_id FROM general_runs WHERE skill_id=(SELECT skill_id
                FROM general_runs WHERE run_id=%s) AND parent_run_id IS NULL ORDER BY created_at DESC LIMIT 1''',
                (run_id,)).fetchone()
            self.assertEqual(latest['status'], 'success')
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (latest['skill_version_id'],)).fetchone()
            self.assertEqual(workflow.bindings.declaration(version)['requirements']['skill_id'], replacement['skill_id'])

    def test_contract_change_keeps_the_new_reviewers_columns_after_the_revision(self):
        with self.connection() as conn:
            root, request, run_id, step, material = self.published_trial(conn)
            run = conn.execute('SELECT skill_version_id FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            base_target = dict(version_id=run['skill_version_id'], run_id=run_id)
            grouped = self.workflow_table_step(conn, name='合成按处方审核', output_schema={
                'author_shape': {'version': 1, 'kind': 'row', 'conclusion': {'label': '结论', 'options': ['合理', '不合理']},
                                 'fields': [{'key': 'reason', 'label': '理由', 'type': 'cited_text'}]},
                'table_input_policy': POLICY})
            conn.commit()
            # Another grouping is not refused: the table is simply chosen again under the new contract.
            self.action(conn, root, 'change_workflow_step', dict(skill_id=grouped['skill_id'],
                        version_id=grouped['version_id']), base=base_target)
            _, ws, _ = workspace._owned(conn, root, self.user)
            self.assertNotIn('primary', ws['materials'])
            self.assertEqual(workflow._table_settings(conn, ws), dict(policy=POLICY, grouping='group'))
            data = '处方号,药品\nA1,合成甲药\n,合成乙药\n'.encode()
            file_id = self.asset('grouped.csv', data)
            mapping = {**inspect_table(Path(file_path(conn, file_id, self.user, False)))['mapping'],
                       'column_mapping': {'处方号': 'A', '药品': 'B'}, 'group_key_field': '处方号',
                       'group_continuation': 'previous'}
            fresh = {'file_id': file_id, 'mapping': mapping}
            found = self.action(conn, root, 'inspect_workflow_material', fresh)['result']
            self.action(conn, root, 'confirm_workflow_material', dict(fresh, slot='primary',
                                                                      selection_digest=found['selection_digest']))
            _, ws, _ = workspace._owned(conn, root, self.user)
            impact = workspace.revision_impact(conn, ws, workflow, base_target, user_id=self.user, is_admin=False)
            revision = dict(root_id=root, base_version_id=base_target['version_id'], base_run_id=run_id,
                            expected_workspace_revision=ws['workspace_revision'], purpose='revision',
                            request_key=str(uuid4()), expected_impact_digest=impact['impact_digest'])
            new_run = self.run_attempt(conn, revision)
            self.advance(conn, root, revision, new_run)
            _, ws, _ = workspace._owned(conn, root, self.user)
            self.assertEqual(ws['current']['run_id'], new_run)
            self.assertNotIn('step_changes', ws['adapter_draft'])
            # The next table is chosen under the current version's contract, not the first draft's.
            self.assertEqual(workflow._table_settings(conn, ws), dict(policy=POLICY, grouping='group'))
            view = self.client().get(f'/api/v1/general-authoring/forms/{root}').json()['data']['workspace']['adapter_view']
            self.assertEqual(view['table_settings'], dict(policy=POLICY, grouping='group'))
            # A reviewer with its own column contract runs with execution settings (the ledger summary branch).
            marker = loads_json(conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (new_run,)).fetchone()
                                ['inputs_json'], {})['_table_review']
            self.assertTrue(marker.get('batch_execution_settings'))
            conn.execute("UPDATE skills SET status='archived', archived_at=now()::text WHERE skill_id=%s", (grouped['skill_id'],))
            conn.commit()
        # Its workspace projection still opens; withheld groups enter no count, completion reason or ledger total.
        preview = self.client().get(f'/api/v1/skill-editor/previews/{new_run}')
        self.assertEqual(preview.status_code, 200, preview.text[:300])
        report = preview.json()['workspace_result']['report']
        self.assertTrue(all(item['status'] == 'unavailable' for item in report['items']))
        self.assertEqual(set(report['counts']) - {'total', 'unavailable'}, set())
        self.assertNotIn('ledger_counts', report)
        self.assertIn('统计暂不显示', report['coverage_notice'])
        self.assertNotIn(REVIEW_TEXT, preview.text)

    def test_candidates_use_the_first_trial_graph_builder_for_input_shape(self):
        with self.connection() as conn:
            root = self.identified(conn)
            optional = self.workflow_table_step(conn, name='合成带可选输入', input_schema={'fields': [
                {'key': 'input', 'label': '对象', 'type': 'text', 'required': True},
                {'key': 'note', 'label': '备注', 'type': 'text', 'required': False}]})
            area = self.workflow_table_step(conn, name='合成多行输入', input_schema={'fields': [
                {'key': 'input', 'label': '对象', 'type': 'textarea', 'required': True}]})
            conn.commit()
            offered = {option['version_id'] for option in published.candidates(
                conn, root_id=root, user_id=self.user, accepts=published.TEXT, extra=published.table_batch_eligible)}
            for step in (optional, area):
                self.assertNotIn(step['version_id'], offered)
                with self.assertRaises(workflow.AuthoringFormError):
                    published.admit(conn, root_id=root, skill_id=step['skill_id'], version_id=step['version_id'],
                                    user_id=self.user, accepts=published.TEXT, extra=published.table_batch_eligible)

    def test_author_with_an_attached_sample_confirms_its_role_and_runs_the_first_trial(self):
        with self.connection() as conn:
            material = self.workflow_material(conn, materials.TABLE)
            proposal = dict(processing='table', multi_step=True, batch_plan=dict(
                object_kind='table', grouping='row', summary_requirement='汇总每行结论。'))
            form = workflow.AuthoringFormInput(name='合成表格批量', assets=[{'file_id': material['file_id'], 'role': 'input_sample'}],
                                               authoring_entry={'original_text': '逐行检查处方表。汇总每行结论。'})
            root = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key=None, form=form,
                                              user_id=self.user, is_admin=False)['form_draft_id']
            conn.commit()
            with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=proposal):
                self.action(conn, root, 'identify', {})
            self.action(conn, root, 'confirm_workflow_requirements', self.workflow_table_step(conn))
            found = self.action(conn, root, 'inspect_workflow_material', material)['result']
            with self.assertRaisesRegex(workflow.AuthoringFormError, 'workspace_workflow_attachment_roles_required'):
                self.action(conn, root, 'confirm_workflow_material', dict(material, slot='primary',
                                                                          selection_digest=found['selection_digest']))
            conn.rollback()
            self.action(conn, root, 'confirm_workflow_material', dict(material, slot='primary',
                selection_digest=found['selection_digest'], confirm_attachment_roles=True))
            run_id = self.run_attempt(conn, self.reserve(conn, root))
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()['status'],
                             'success')

    def test_repeat_trial_summary_can_be_confirmed_and_submitted_for_review(self):
        with self.connection() as conn:
            root, request, run_id, _, _ = self.published_trial(conn)
            run = conn.execute('SELECT skill_version_id FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            _, ws, _ = workspace._owned(conn, root, self.user)
            repeat = dict(root_id=root, request_key=str(uuid4()), expected_workspace_revision=ws['workspace_revision'],
                          purpose='repeat', base_run_id=run_id, base_version_id=run['skill_version_id'])
            repeat_run = self.run_attempt(conn, repeat)
        client = self.client()
        form_path = f'/api/v1/general-authoring/forms/{root}'

        def attempt():
            attempts = client.get(form_path).json()['data']['workspace']['attempts']
            return next(item for item in attempts if item['run_id'] == repeat_run)

        self.assertTrue(attempt()['complete'])
        self.assertFalse(attempt().get('review_eligible'))
        with self.connection() as conn:
            self.confirm_table_summary(conn, repeat_run)
        self.assertTrue(attempt()['review_eligible'])
        revision = client.get(form_path).json()['data']['workspace']['workspace_revision']
        reviewed = client.put(form_path + '/workspace', json=dict(expected_workspace_revision=revision,
                                                                   review_run_id=repeat_run))
        self.assertEqual(reviewed.status_code, 200, reviewed.text)
        self.assertEqual(reviewed.json()['data']['workspace']['review_target']['run_id'], repeat_run)

    def test_admin_table_export_has_no_technical_sheet(self):
        with self.connection() as conn:
            _, _, run_id, _, _ = self.published_trial(conn)
        exported = self.client(self.admin, 'admin').get(f'/api/v1/skill-runs/{run_id}/table-review/export')
        self.assertEqual(exported.status_code, 200, exported.text)
        book = load_workbook(BytesIO(exported.content), read_only=True)
        try:
            self.assertNotIn('技术明细', book.sheetnames)
        finally:
            book.close()


for name in [name for name in vars(base.TableBatchWorkspacePG) if name.startswith('test_')]:
    setattr(TableBatchReviewFixesPG, name, None)


if __name__ == '__main__':
    unittest.main()
