"""Table batch over one exact published reviewer, through the real workspace and runtime entries.

Only model calls are replaced (the reviewer's model answer and the summary writer). Child
execution, the workflow executor, publication and rollback run as in production.
"""
from tests.support import test_env  # noqa: F401

import asyncio
from dataclasses import replace
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.core.database import dumps_json, loads_json
from app.schemas.auth import CurrentUser
from app.services import authoring_workspace_actions as actions
from app.services import authoring_workspace_service as workspace
from app.services import authoring_workspace_workflow as workflow
from app.services import batch_report_service as reports
from app.services import general_task_service as tasks
from app.services import skill_service, workflow_published_step as published
from app.services import workflow_v2_iteration_store as ledger
from app.services import workspace_material_binding as bindings
from app.services import workspace_workflow_material as materials
from app.services.authoring_form_service import AuthoringFormError
from app.api.v1 import library, skill_test
from tests.unit import authoring_workspace_contract_pg as pg
from tests.unit.authoring_workspace_contract_fixtures import CASES

FACTS = CASES['fixed-workflow', materials.TABLE]['01']


class TableBatchLibraryHTTP(pg.FrozenWorkspacePG, unittest.TestCase):
    def test_readable_library_table_can_be_inspected_previewed_and_confirmed(self):
        self.check_library_table_access()

    def test_admin_cannot_preview_or_confirm_another_users_private_table(self):
        self.check_library_table_access(admin=True)

    def check_library_table_access(self, *, admin=False):
        readable = self.asset('library-batch-visible.csv', b'id,value\nA1,7\nA2,9\n')
        private = self.asset('library-batch-private.csv', b'id,value\nP1,5\n')
        with self.connection() as conn:
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.other, private))
            step = self.workflow_table_step(conn)
            if admin:
                conn.execute("UPDATE skills SET visibility_scope='shared' WHERE skill_id=%s", (step['skill_id'],))
                conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.admin, readable))
                conn.execute("UPDATE files SET visibility_scope='shared' WHERE file_id=%s", (private,))
        client = self.client(self.admin, 'admin') if admin else self.client()
        client.app.include_router(library.router, prefix='/api/v1')
        listing = client.get('/api/v1/library/files', params=dict(q='library-batch-', authoring_bindable_only=True))
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual({item['file_id'] for item in listing.json()['data']['items']},
                         {readable, private} if admin else {readable})

        created = client.post('/api/v1/general-authoring/forms/workspaces', json=dict(
            create_request_id=str(uuid4()), form=dict(name='批量检查', authoring_entry=dict(original_text='逐行核对表格并汇总结论。'))))
        self.assertEqual(created.status_code, 200, created.text)
        draft = created.json()['data']
        path = '/api/v1/general-authoring/forms/' + draft['form_draft_id']

        def action(name, payload, status=200):
            nonlocal draft
            response = client.post(path + '/workspace/actions', json=dict(action=name, request_id=str(uuid4()),
                expected_workspace_revision=draft['workspace']['workspace_revision'], payload=payload))
            if status != 200:
                return response
            self.assertEqual(response.status_code, status, response.text)
            data = response.json()['data']
            draft = data['draft']
            return data['result']

        def recognize(**kwargs):
            return kwargs['output_model'].model_validate(dict(name='批量检查', processing='table', multi_step=True,
                batch_plan=dict(object_kind='table', grouping='row', summary_requirement='汇总结论。'))).model_dump(), {}

        with patch('app.services.authoring_form_describe_service.LLMClient') as model:
            model.return_value.call_structured_exact.side_effect = recognize
            action('identify', {})
        self.assertEqual(draft['workspace']['adapter_view']['kind'], materials.TABLE)
        action('confirm_workflow_requirements', step)
        if admin:
            mapping = action('inspect_workflow_table', {'file_id': private})['mapping']
            selection = dict(file_id=private, mapping=mapping)
            preview = action('preview_workflow_table', selection)
            self.assertEqual(preview['counts']['objects'], 1)
            with self.connection() as conn:
                conn.execute("UPDATE files SET visibility_scope='user' WHERE file_id=%s", (private,))
            listing = client.get('/api/v1/library/files', params=dict(q='library-batch-', authoring_bindable_only=True))
            self.assertEqual([item['file_id'] for item in listing.json()['data']['items']], [readable])
            rejected = [
                action('preview_workflow_table', selection, status=409),
                action('confirm_workflow_material', dict(selection, slot='primary',
                       selection_digest=preview['selection_digest']), status=409),
            ]
            self.assertEqual([(response.status_code, response.json().get('detail')) for response in rejected],
                             [(409, 'workspace_material_unavailable')] * 2)
        rejected = action('inspect_workflow_table', {'file_id': private}, status=422)
        self.assertEqual(rejected.status_code, 422, rejected.text)
        mapping = action('inspect_workflow_table', {'file_id': readable})['mapping']
        selection = dict(file_id=readable, mapping=mapping)
        preview = action('preview_workflow_table', selection)
        self.assertEqual(preview['counts']['objects'], 2)
        confirmed = action('confirm_workflow_material', dict(selection, slot='primary', selection_digest=preview['selection_digest']))
        self.assertEqual(draft['workspace']['materials']['primary']['material_id'], confirmed['material_id'])


class TableBatchWorkspacePG(pg.FrozenWorkspacePG, unittest.TestCase):
    def setUp(self):
        super().setUp()
        from app.services import skill_run_service as streaming
        for target in (patch.object(streaming, 'get_conn', self.connection),
                       patch('app.services.general_workflow_v2_runtime._default_conn_factory', self.connection),
                       patch.object(tasks, 'get_conn', self.connection),
                       patch('app.core.database.get_conn', self.connection),
                       # The only replaced behaviour: what the reviewer model answers.
                       patch.object(tasks, '_call_llm_raw', return_value='总体结论：需人工\n1. 用法核对：需人工，该行用法需核对。'),
                       patch.object(tasks, '_call_llm_with_tools',
                                    return_value={'content': '总体结论：需人工\n1. 用法核对：需人工，该行用法需核对。', 'tool_calls': None})):
            self.enterContext(target)

    def action(self, conn, root, name, payload, *, base=None):
        _, ws, _ = workspace._owned(conn, root, self.user)
        return actions.execute_action(conn, root_id=root, action=name, request_id=str(uuid4()),
            expected_workspace_revision=ws['workspace_revision'], base=base, payload=payload,
            user_id=self.user, is_admin=False)

    def reserve(self, conn, root):
        _, ws, _ = workspace._owned(conn, root, self.user)
        return dict(root_id=root, request_key=str(uuid4()), expected_workspace_revision=ws['workspace_revision'],
                    purpose='initial')

    def run_attempt(self, conn, request):
        actor = CurrentUser(self.user, 'member', '合成作者', 'offline')
        response, run_id = asyncio.run(workspace.start_attempt(conn, actor=actor, **request))
        self.assertIsNotNone(response)

        async def drain():
            return ''.join([part async for part in response.body_iterator])

        asyncio.run(drain())
        return run_id

    def identified(self, conn):
        proposal = dict(processing='table', multi_step=True, batch_plan=dict(
            object_kind='table', grouping='row', summary_requirement='汇总每行结论。'))
        form = workflow.AuthoringFormInput(name='合成表格批量', authoring_entry={'original_text': '逐行检查处方表。汇总每行结论。'})
        root = workspace.create_workspace(conn, create_request_id=str(uuid4()), adapter_key=None, form=form,
                                          user_id=self.user, is_admin=False)['form_draft_id']
        conn.commit()
        with patch('app.services.authoring_form_describe_service.draft_form_from_text', return_value=proposal):
            view = self.action(conn, root, 'identify', {})['draft']['workspace']
        self.assertEqual(view['adapter_key'], workflow.KEY)
        self.assertEqual(view['adapter_view']['kind'], materials.TABLE)
        return root

    def trial(self, conn):
        root = self.identified(conn)
        step = self.workflow_table_step(conn)
        offered = self.action(conn, root, 'available_workflow_table_steps', {})['result']
        self.assertIn(step['version_id'], [option['version_id'] for option in offered['options']])
        self.action(conn, root, 'confirm_workflow_requirements', step)
        material = self.workflow_material(conn, materials.TABLE)
        found = self.action(conn, root, 'inspect_workflow_material', material)['result']
        self.assertEqual(len(found['objects']), 2)
        previewed = self.action(conn, root, 'preview_workflow_table', material)['result']
        self.assertTrue(previewed['ready'])
        self.assertEqual(previewed['selection_digest'], found['selection_digest'])
        self.assertEqual(previewed['counts']['objects'], 2)
        self.action(conn, root, 'confirm_workflow_material', dict(material, slot='primary',
                                                                  selection_digest=found['selection_digest']))
        request = self.reserve(conn, root)
        run_id = self.run_attempt(conn, request)
        return root, request, run_id, step, material

    def advance(self, conn, root, request, run_id):
        preview = skill_test._project_saved_version_preview(conn, run_id, user_id=self.user, is_admin=False)
        workspace._advance(conn, root, request['request_key'], preview, user_id=self.user, is_admin=False,
                           reviewable=workflow.assess_review(conn, preview['skill_id'], preview['skill_version_id'], run_id))
        conn.commit()
        return preview

    def test_trial_runs_each_group_through_bound_reviewer_and_publishes_after_confirmed_summary(self):
        with self.connection() as conn:
            root, request, run_id, step, _ = self.trial(conn)
            run = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(run['status'], 'success', run['error_text'])
            rows = ledger.items(conn, run_id)
            self.assertEqual([row['status'] for row in rows], ['success', 'success'])
            for row in rows:
                child = loads_json(row['result_json'], {})['child_run']['run_id']
                claim = loads_json(conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',
                                                (child,)).fetchone()['options_json'], {})[bindings.STEP_KEY]
                self.assertEqual((claim['node_id'], claim['object_key']), ('judge', row['item_key']))
            preview = self.advance(conn, root, request, run_id)
            self.assertEqual(preview['workspace_result']['kind'], materials.TABLE)
            self.assertTrue(preview['workspace_result']['complete'])
            from app.services.patient_record_run_context import load_user
            from app.services.report_blueprint_workspace import batch_preview

            with patch.object(tasks, '_call_llm_with_tools') as summary_model:
                report_view = batch_preview(conn, root, run_id, load_user(conn, self.user))
                self.assertTrue(report_view['can_generate'])
                overview, *groups = report_view['view']['blocks']
                self.assertIn('共 2 份', overview['text'])
                self.assertEqual([block['title'] for block in groups], ['第 1 份 · 第 2 行', '第 2 份 · 第 3 行'])
                for group in groups:
                    self.assertEqual(group['text'], '结论：待人工判断')
                    self.assertIn('这次没能整理成报告，请查看原始结果。', group['note'])
                    self.assertNotIn('submit_result', group['note'])
                summary_model.assert_not_called()
            # Before the author confirms this trial's summary, it cannot be submitted for review.
            self.assertFalse(workflow.assess_review(conn, run['skill_id'], run['skill_version_id'], run_id))
            _, ws, _ = workspace._owned(conn, root, self.user)
            self.assertFalse(ws['review_eligible'])
            with self.assertRaisesRegex(AuthoringFormError, 'workspace_review_target_changed'):
                workspace.update_workspace(conn, root_id=root, user_id=self.user,
                    expected_workspace_revision=ws['workspace_revision'], review_run_id=run_id)
            conn.rollback()
            self.confirm_table_summary(conn, run_id)
            refreshed = self.action(conn, root, 'refresh_review_eligibility', {},
                                    base=dict(version_id=run['skill_version_id'], run_id=run_id))
            self.assertTrue(refreshed['result']['review_eligible'])
            self.assertTrue(refreshed['draft']['workspace']['review_eligible'])
            saved = type('Saved', (), dict(root=root, run=run_id, skill=run['skill_id'], version=run['skill_version_id']))
            self.publish_workflow(conn, saved)
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (run['skill_version_id'],)).fetchone()
            self.assertEqual(version['is_published'], 1)
            schema = loads_json(version['output_schema_json'], {})
            self.assertNotIn('batch_report', schema)
            self.assertTrue(reports.supports_formal_report('user_table_review/v1'))
            source = conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
        # The ordinary table run page starts a formal run: preview, confirmed hash, start.
        inputs = loads_json(source['inputs_json'], {})['_table_review']['inputs']
        mapping = json.loads(inputs['mapping'])
        member = self.client()
        request = dict(skill_id=run['skill_id'], skill_version_id=run['skill_version_id'], file_id=inputs['file'], mapping=mapping)
        previewed = member.post('/api/v1/skill-runs/table-review/preview', json=request)
        self.assertEqual(previewed.status_code, 200, previewed.text)
        with patch.object(tasks, '_EXECUTOR') as executor:
            started = member.post('/api/v1/skill-runs/table-review/start',
                                  json=dict(request, material_hash=previewed.json()['data']['material_hash']))
        self.assertEqual(started.status_code, 200, started.text)
        executor.submit.assert_called_once()
        with self.connection() as conn:
            formal = bindings.saved_row(conn, started.json()['data']['run_id'])
            _, declared, binding, selection = bindings.read_binding(conn, formal, user_id=self.user)
            self.assertEqual(binding['purpose'], 'production_review')
            self.assertEqual((selection['kind'], selection['file_id']), (materials.TABLE, inputs['file']))

    def test_publish_refuses_a_group_without_its_verified_child(self):
        with self.connection() as conn:
            root, request, run_id, _, _ = self.trial(conn)
            self.advance(conn, root, request, run_id)
            self.confirm_table_summary(conn, run_id)
            row = ledger.items(conn, run_id)[1]
            saved = loads_json(row['result_json'], {})
            saved['child_run'] = {**saved['child_run'], 'run_id': str(uuid4())}
            conn.execute('UPDATE workflow_v2_iteration_items SET result_json=%s WHERE parent_run_id=%s AND item_index=1',
                         (dumps_json(saved), run_id))
            conn.commit()
            run = conn.execute('SELECT skill_id,skill_version_id FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            from app.services.general_workflow_v2_service import _workspace_workflow_has_fresh_lineage
            version = conn.execute('SELECT compiled_dsl_json FROM skill_versions WHERE skill_version_id=%s',
                                   (run['skill_version_id'],)).fetchone()
            self.assertFalse(_workspace_workflow_has_fresh_lineage(conn, run_id, loads_json(version['compiled_dsl_json'], {}),
                                                                  self.user))

    def test_lost_step_grant_mid_run_stops_the_whole_run_not_one_group(self):
        from app.services import managed_workflow
        real = managed_workflow.parent_step

        def revoked(conn, **kwargs):
            if kwargs.get('node_id') == 'judge' and kwargs.get('starting'):
                raise ValueError('workspace_workflow_step_unavailable')
            return real(conn, **kwargs)

        with self.connection() as conn, patch.object(managed_workflow, 'parent_step', side_effect=revoked):
            root = self.identified(conn)
            step = self.workflow_table_step(conn)
            self.action(conn, root, 'confirm_workflow_requirements', step)
            material = self.workflow_material(conn, materials.TABLE)
            found = self.action(conn, root, 'inspect_workflow_material', material)['result']
            self.action(conn, root, 'confirm_workflow_material', dict(material, slot='primary',
                                                                      selection_digest=found['selection_digest']))
            run_id = self.run_attempt(conn, self.reserve(conn, root))
            run = conn.execute('SELECT status,error_text FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(run['status'], 'failed')
            self.assertIn('workflow_skill_unavailable', run['error_text'] or '')
            # The whole run stopped at the first group; no later group ran on a revoked step.
            self.assertFalse(any(row['status'] == 'success' for row in ledger.items(conn, run_id)))

    def test_record_batch_step_can_be_repinned_in_revision(self):
        with self.connection() as conn:
            saved = self.freeze_workflow(conn, materials.RECORDS, CASES['fixed-workflow', materials.RECORDS]['01'])
            base = dict(version_id=saved.version, run_id=saved.run)
            replacement = self.workflow_record_step(conn)
            conn.commit()
            self.action(conn, saved.root, 'change_workflow_step', dict(skill_id=replacement['skill_id'],
                        version_id=replacement['version_id']), base=base)
            _, ws, _ = workspace._owned(conn, saved.root, self.user)
            impact = workspace.revision_impact(conn, ws, workflow, base, user_id=self.user, is_admin=False)
            request = dict(root_id=saved.root, base_version_id=saved.version, base_run_id=saved.run,
                           expected_workspace_revision=ws['workspace_revision'], purpose='revision',
                           request_key=str(uuid4()), expected_impact_digest=impact['impact_digest'])
            attempt = workspace.reserve_attempt(conn, user_id=self.user, is_admin=False, **request)
            applied = workspace._prepare_version(conn, saved.root, request['request_key'], attempt,
                                                 user_id=self.user, is_admin=False)
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (applied['version_id'],)).fetchone()
            requirements = bindings.declaration(version)['requirements']
            self.assertEqual((requirements['skill_id'], requirements['version_id']),
                             (replacement['skill_id'], replacement['version_id']))
            graph = loads_json(version['compiled_dsl_json'], {})
            self.assertEqual(graph['frozen_dependencies']['skills']['check_record']['skill_version_id'],
                             replacement['version_id'])

    def test_table_review_routes_and_exports_follow_live_table_and_cited_source_grants(self):
        with self.connection() as conn:
            root, request, run_id, _, material = self.trial(conn)
            self.advance(conn, root, request, run_id)
            self.confirm_table_summary(conn, run_id)
        path = f'/api/v1/skill-runs/{run_id}'
        owner = self.client()
        routes = ('/table-review/summary', '/table-review/items/0', '/table-review/export')
        for suffix in routes:
            self.assertEqual(owner.get(path + suffix).status_code, 200, suffix)
        with self.connection() as conn:
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.other, material['file_id']))
            conn.commit()
        for suffix in (*routes, '/batch-report'):
            self.assertIn(owner.get(path + suffix).status_code, (403, 404), suffix)
        # A cited knowledge document losing its grant also denies the table routes (kept owner check).
        with self.connection() as conn:
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.user, material['file_id']))
            file_id, doc_id = self.reference_file(conn)
            row = ledger.items(conn, run_id)[0]
            saved = loads_json(row['result_json'], {})
            saved['child_run']['source_refs'] = [{'document_id': doc_id}]
            conn.execute('UPDATE workflow_v2_iteration_items SET result_json=%s WHERE parent_run_id=%s AND item_index=0',
                         (dumps_json(saved), run_id))
            conn.commit()
            self.assertEqual(owner.get(path + '/table-review/summary').status_code, 200)
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.other, file_id))
            conn.commit()
        for suffix in routes:
            self.assertIn(owner.get(path + suffix).status_code, (403, 404), suffix)

    def test_change_step_after_old_reviewer_lost_its_references_or_table_still_revises(self):
        for broken in ('reference', 'table'):
            with self.subTest(broken=broken), self.connection() as conn:
                root, request, run_id, step, material = self.trial(conn)
                self.advance(conn, root, request, run_id)
                run = conn.execute('SELECT skill_version_id FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                base = dict(version_id=run['skill_version_id'], run_id=run_id)
                if broken == 'reference':
                    _, doc_id = self.reference_file(conn)
                    conn.execute("""INSERT INTO skill_kb_bindings(binding_id,skill_id,doc_id,binding_role,binding_scope,enabled,priority,created_at)
                        VALUES(%s,%s,%s,'reference','specific_skill',true,0,'test')""", (str(uuid4()), step['skill_id'], doc_id))
                else:
                    conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.other, material['file_id']))
                conn.commit()
                # The old trial no longer verifies; the workspace still opens with a degraded view.
                self.assertEqual(self.client().get(f'/api/v1/general-authoring/forms/{root}').status_code, 200)
                if broken == 'reference':
                    # The old reviewer no longer freezes; it cannot be kept, only replaced.
                    with self.assertRaisesRegex(AuthoringFormError, 'workspace_workflow_step_'):
                        self.action(conn, root, 'change_workflow_step', dict(skill_id=step['skill_id'],
                            version_id=step['version_id']), base=base)
                    conn.rollback()
                replacement = self.workflow_table_step(conn, name='合成替换审核')
                conn.commit()
                self.action(conn, root, 'change_workflow_step', dict(skill_id=replacement['skill_id'],
                    version_id=replacement['version_id']), base=base)
                if broken == 'table':
                    fresh = self.workflow_material(conn, materials.TABLE)
                    found = self.action(conn, root, 'inspect_workflow_material', fresh)['result']
                    self.action(conn, root, 'confirm_workflow_material', dict(fresh, slot='primary',
                                                                              selection_digest=found['selection_digest']))
                _, ws, _ = workspace._owned(conn, root, self.user)
                impact = workspace.revision_impact(conn, ws, workflow, base, user_id=self.user, is_admin=False)
                self.assertIn('检查', ''.join(impact['plan']['steps']))
                revision = dict(root_id=root, base_version_id=base['version_id'], base_run_id=run_id,
                                expected_workspace_revision=ws['workspace_revision'], purpose='revision',
                                request_key=str(uuid4()), expected_impact_digest=impact['impact_digest'])
                new_run = self.run_attempt(conn, revision)
                row = conn.execute('SELECT status,skill_version_id FROM general_runs WHERE run_id=%s', (new_run,)).fetchone()
                self.assertEqual(row['status'], 'success')
                version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (row['skill_version_id'],)).fetchone()
                self.assertEqual(bindings.declaration(version)['requirements']['skill_id'], replacement['skill_id'])
                _, ws, _ = workspace._owned(conn, root, self.user)
                self.assertEqual(workflow._step_change(ws['adapter_draft'], {'version_id': base['version_id'], 'run_id': run_id}),
                                 ws['adapter_draft'].get('step_changes'))
                conn.rollback()

    def test_trial_table_is_limited_to_two_groups_with_a_plain_notice(self):
        from pathlib import Path
        from app.services.table_review_entry_service import file_path, inspect_table
        with self.connection() as conn:
            root = self.identified(conn)
            self.action(conn, root, 'confirm_workflow_requirements', self.workflow_table_step(conn))
            file_id = self.asset('large.csv', '处方号,药品\nA,甲\nB,乙\nC,丙\n'.encode())
            material = {'file_id': file_id, 'mapping': inspect_table(Path(file_path(conn, file_id, self.user, False)))['mapping']}
            previewed = self.action(conn, root, 'preview_workflow_table', material)['result']
            self.assertFalse(previewed['ready'])
            self.assertIn('1 至 2 组', previewed['notice'])
            self.assertNotIn('selection_digest', previewed)
            with self.assertRaisesRegex(AuthoringFormError, 'workspace_workflow_table_size'):
                self.action(conn, root, 'inspect_workflow_material', material)

    def test_admission_runs_freeze_run_seal_and_trial_owners(self):
        with self.connection() as conn:
            root = self.identified(conn)
            good = self.workflow_table_step(conn)
            admitted = published.admit(conn, root_id=root, skill_id=good['skill_id'], version_id=good['version_id'],
                user_id=self.user, accepts=published.TEXT, extra=published.table_batch_eligible)
            self.assertEqual(admitted['input_key'], 'input')
            cases = {}
            unshaped = self.workflow_table_step(conn, name='合成无结果形状', output_schema={})
            sealed = self.workflow_table_step(conn, name='合成未封存')
            conn.execute("UPDATE skill_versions SET snapshot_digest=NULL WHERE skill_version_id=%s", (sealed['version_id'],))
            cases['workspace_workflow_step_unavailable'] = sealed
            cases['workspace_workflow_step_unavailable '] = self.workflow_table_step(
                conn, name='合成代码块', protocol='code_block_v1')
            cases['workspace_workflow_step_input_mismatch'] = self.workflow_table_step(conn, name='合成多输入', input_schema={
                'fields': [{'key': 'input', 'label': '甲', 'type': 'text', 'required': True},
                           {'key': 'other', 'label': '乙', 'type': 'text', 'required': True}]})
            private = self.workflow_table_step(conn, name='合成他人私有')
            conn.execute("UPDATE skills SET owner_user_id=%s, updated_by=%s, visibility_scope='user' WHERE skill_id=%s",
                         (self.other, self.other, private['skill_id']))
            cases['workspace_workflow_step_unavailable  '] = private
            conn.commit()
            for code_name, step in cases.items():
                with self.subTest(code=code_name.strip()), self.assertRaisesRegex(AuthoringFormError, code_name.strip()):
                    published.admit(conn, root_id=root, skill_id=step['skill_id'], version_id=step['version_id'],
                        user_id=self.user, accepts=published.TEXT, extra=published.table_batch_eligible)
            offered = {option['version_id'] for option in published.candidates(conn, root_id=root, user_id=self.user,
                       accepts=published.TEXT, extra=published.table_batch_eligible)}
            self.assertTrue({good['version_id'], unshaped['version_id']} <= offered)
            self.assertFalse(offered & {step['version_id'] for step in cases.values()})


class TableBatchObjectKindsReplay(pg.FrozenWorkspacePG, unittest.TestCase):
    """Zero-model replay: the same shell over medication, charge and laboratory tables."""
    TABLES = {
        '用药处方': '处方号,药品,用法\nA1,合成甲药,每日一次\nA2,合成乙药,每日两次\n',
        '医保收费': '收费编号,项目,金额\nC1,合成检查费,120\nC2,合成材料费,35\n',
        '检验结果': '标本号,项目,结果\nL1,合成血钾,5.9\nL2,合成肌酐,88\n',
    }

    def test_each_object_kind_freezes_runs_and_reads_back_two_groups(self):
        from pathlib import Path
        from app.services.table_review_entry_service import file_path, inspect_table

        for kind, data in self.TABLES.items():
            def material(test, conn, mode, data=data):
                file_id = test.asset('replay.csv', data.encode())
                return {'file_id': file_id, 'mapping': inspect_table(Path(file_path(conn, file_id, self.user, False)))['mapping']}

            with self.subTest(kind=kind), patch.object(type(self), 'workflow_material', material), self.connection() as conn:
                facts = dict(FACTS, text=f'{kind}合成结论。')
                saved = self.freeze_workflow(conn, materials.TABLE, facts)
                packet = saved.preview['workspace_result']
                self.assertEqual(packet['kind'], materials.TABLE)
                units = workflow.project_preview(saved.run, saved.preview)
                self.assertEqual(len(units), len(saved.selection['objects']))
                self.assertIn(f'{kind}合成结论。', units[0]['text'])
                first_row = data.splitlines()[1].split(',')[1]
                self.assertIn(first_row, json.dumps(packet['report']['items'][0]['rows'], ensure_ascii=False))


class TableBatchRevisionMaterialUnit(unittest.TestCase):
    """The revision's table follows the pin change; its contract must match the new reviewer."""

    def ws(self, *, previous_policy=None, change_policy=None, primary='new'):
        previous = dict(version_id='v1', run_id='r1', material={'material_id': 'old'})
        materials_saved = {'old': dict(kind=materials.TABLE, policy=previous_policy, grouping='row'),
                           'new': dict(kind=materials.TABLE, policy=change_policy, grouping='row')}
        ws = dict(materials={'primary': {'material_id': primary}} if primary else {}, adapter_materials=materials_saved,
                  adapter_draft=dict(kind=materials.TABLE, step_changes=dict(skill_id='s2', version_id='v2', policy=change_policy, grouping='row'),
                                     step_base=dict(version_id='v1', run_id='r1'), step_previous=dict(policy=previous_policy, grouping='row')))
        return ws, previous

    def test_same_contract_keeps_old_table_unless_a_new_one_was_chosen(self):
        ws, previous = self.ws(primary=None)
        self.assertEqual(workflow.revision_material(ws, previous), previous['material'])
        ws, previous = self.ws()
        self.assertEqual(workflow.revision_material(ws, previous), {'material_id': 'new'})

    def test_changed_contract_requires_a_table_confirmed_under_it(self):
        policy = {'grouping': 'row', 'check_fields': {'a': ['药品']}}
        ws, previous = self.ws(change_policy=policy, primary=None)
        self.assertIsNone(workflow.revision_material(ws, previous))
        ws, previous = self.ws(change_policy=policy)
        workflow._check_table_material(ws, workflow.revision_material(ws, previous), dict(policy=policy, grouping='row'))
        with self.assertRaisesRegex(AuthoringFormError, 'workspace_workflow_table_reselect'):
            workflow._check_table_material(ws, previous['material'], dict(policy=policy, grouping='row'))

    def test_finish_attempt_clears_only_the_pending_pin_change(self):
        ws, _ = self.ws()
        workflow.finish_attempt(ws, {})
        self.assertEqual(ws['adapter_draft'], {'kind': materials.TABLE})


if __name__ == '__main__':
    unittest.main()
