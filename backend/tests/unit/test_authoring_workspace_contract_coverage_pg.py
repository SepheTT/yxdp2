"""Completeness and trust-boundary contracts through the saved workspace hosts."""
from tests.support import test_env  # noqa: F401

import asyncio
import contextlib
from contextlib import closing
from copy import deepcopy
from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from openpyxl import Workbook, load_workbook

from app.core.database import fetch_one, loads_json, utc_now_iso
from app.mcp import tools as mcp_tools
from app.mcp.identity import McpIdentity
from app.services import authoring_form_service as forms
from app.services import authoring_workspace_actions as actions
from app.services import authoring_workspace_service as workspace
from app.services import authoring_workspace_table as table
from app.services import authoring_workspace_workflow as workflow
from app.services import workspace_workflow_material as materials
from app.services import patient_record_run_context as record_context
from app.services import workflow_v2_iteration_store as store
from app.services import general_task_service as tasks
from app.services import packet_v2_contract as packet_v2
from app.services import workspace_material_binding as bindings
from app.services.authoring_workspace_adapters import ADAPTERS
from app.services.check_result_completion import derive
from app.services.common_result_exit_service import verify_submission
from app.services.skill_result_view_service import run_view
from tests.support.b2_configuration import CAPACITY
from tests.unit.authoring_workspace_contract_fixtures import CASES
from tests.unit import authoring_workspace_contract_pg as pg
from tests.unit import test_record_writing_deterministic as writing
from tests.unit.test_mcp_upload_file import _FakeMCP


def check_report(text):
    return dict(schema_version='check_items/v1', completion={'expected_pairs': 2}, items=[
        dict(object_id='synthetic-alpha', check_id='same-rule', object_name='合成材料甲', check_label=text,
             conclusion_code='issue', completion_state='checked', reason='合成问题'),
        dict(object_id='synthetic-beta', check_id='same-rule', object_name='合成材料乙', check_label=text,
             conclusion_code='manual_required', completion_state='manual_required', reason='等人工核对'),
    ])


class WorkspaceCoverageContract(pg.FrozenWorkspacePG, unittest.TestCase):
    def test_record_batch_http_opens_each_child_with_its_own_record_tools_and_limits(self):
        with self.connection() as conn:
            step = self.workflow_record_step(conn)
            material = self.workflow_material(conn, materials.RECORDS)
            conn.commit()
        client = self.client()
        created = client.post('/api/v1/general-authoring/forms/workspaces', json=dict(create_request_id=str(uuid4()),
            form=dict(name='逐份登记检查', authoring_entry=dict(original_text='逐份核对登记内容，再汇总检查覆盖。'))))
        self.assertEqual(created.status_code, 200, created.text)
        draft = created.json()['data']
        path = '/api/v1/general-authoring/forms/' + draft['form_draft_id']

        def action(name, payload):
            nonlocal draft
            response = client.post(path + '/workspace/actions', json=dict(action=name, request_id=str(uuid4()),
                expected_workspace_revision=draft['workspace']['workspace_revision'], payload=payload))
            self.assertEqual(response.status_code, 200, response.text)
            data = response.json()['data']
            draft = data['draft']
            return data['result']

        def recognize(**kwargs):
            return kwargs['output_model'].model_validate(dict(name='逐份登记检查', processing='encounter', multi_step=True,
                batch_plan=dict(object_kind='encounter', child_query='逐份核对登记内容',
                                summary_requirement='汇总检查覆盖。'))).model_dump(), {}

        with patch('app.services.authoring_form_describe_service.LLMClient') as model:
            model.return_value.call_structured_exact.side_effect = recognize
            action('identify', {})
        action('confirm_workflow_requirements', step)
        inspected = action('inspect_workflow_material', material)
        action('confirm_workflow_material', dict(material, slot='primary', selection_digest=inspected['selection_digest']))

        first_tools = {}

        def respond(messages, tool_schemas, *, source_context, **kwargs):
            tools = {tool['function']['name'] for tool in tool_schemas}
            first_tools.setdefault(source_context['general_run_id'], tools)
            if 'finish_findings' in tools:
                return {'content': '', 'tool_calls': [{'id': 'finish', 'type': 'function',
                    'function': {'name': 'finish_findings', 'arguments': '{}'}}]}
            return {'content': '合成检查结论', 'tool_calls': None}

        from app.services import record_per_object_fanout as fanout
        from app.services import skill_run_service as streaming
        from app.services import general_workflow_v2_runtime as runtime
        model_route = SimpleNamespace(model_name='synthetic-approved-runtime', model_id='offline',
                                      config_version=1, model_capacity=CAPACITY)
        with (patch('app.services.patient_record_models.resolve_skill_run_model', return_value=model_route),
              patch.object(streaming, 'get_conn', self.connection), patch.object(fanout, 'get_conn', self.connection),
              patch.object(runtime, '_default_conn_factory', self.connection),
              patch.object(tasks, 'get_conn', self.connection), patch('app.core.database.get_conn', self.connection),
              patch.object(tasks, '_call_llm_with_tools', side_effect=respond),
              patch.object(tasks, '_call_llm_raw', return_value='合成检查结论'),
              client.stream('POST', path + '/workspace/runs', json=dict(request_key=str(uuid4()), purpose='initial',
                expected_workspace_revision=draft['workspace']['workspace_revision'])) as response):
            self.assertEqual(response.status_code, 200, response.read())
            response.read()
            run_id = response.headers['x-run-id']
        with self.connection() as conn:
            children = conn.execute('''SELECT run_id, status, error_stage, error_text, skill_version_snapshot_json, agent_trace_json
                FROM general_runs WHERE parent_run_id=%s''', (run_id,)).fetchall()
        self.assertEqual(len(children), 2)
        for child in children:
            self.assertIn(child['run_id'], first_tools, (child['status'], child['error_stage'], child['error_text']))
            self.assertIn('patient_record_read_original', first_tools[child['run_id']])
            capacity = loads_json(child['skill_version_snapshot_json'], {})['_runtime_limits']
            self.assertGreater(capacity['S'], 0)
            self.assertGreater(capacity['C'], 0)
            trace = loads_json(child['agent_trace_json'], {})['steps']
            self.assertTrue(any(e.get('step') == 'record_input_mode' for e in trace))

    def test_table_inspects_chosen_sheet_before_requirements_confirmation(self):
        from backend.tests.support.authoring_e2e_path import AuthoringPath

        book = Workbook()
        book.active.title = '封面'
        data_sheet = book.create_sheet('登记表')
        data_sheet.append(['编号', '测量值'])
        data_sheet.append(['A1', 7])
        data = BytesIO()
        book.save(data)
        file_id = self.asset('sheets.xlsx', data.getvalue())
        text = '逐行核对测量值。'
        path = AuthoringPath(self, text, dict(processing='table', task_intent={'kind': 'checking'}, sections={}))
        path.identify()
        self.assertEqual(path.workspace['adapter_key'], table.KEY)
        cover = path.act('inspect_material', {'file_id': file_id})
        self.assertEqual(cover['sheets'], ['封面', '登记表'])
        self.assertEqual(cover['columns'], [])
        selected = path.act('inspect_material', {'file_id': file_id, 'sheet': '登记表'})
        self.assertEqual(selected['mapping']['sheet'], '登记表')
        self.assertEqual([column['label'] for column in selected['columns']], ['编号', '测量值'])
        path.act('save_requirements', dict(policy=dict(grouping='row', check_fields={'value': ['测量值']}),
            checks=[dict(check_id='value', label='测量值', instruction=text, source_quote=text)],
            labels=table.LABELS, original_grouping='row', confirmed=True))
        mapping = {key: selected['mapping'][key] for key in ('sheet', 'header_rows', 'data_start_row', 'mapping_version')}
        mapping['column_mapping'] = {'测量值': selected['columns'][1]['column']}
        material = dict(file_id=file_id, mapping=mapping)
        preview = path.act('preview_material', material)
        self.assertEqual(preview['samples'][0]['object_rows'][0]['fields']['测量值'], '7')
        ref = path.act('confirm_material', dict(**material, material_hash=preview['material_hash'], rows=[2], slot='primary'))
        restored = path.reload()
        self.assertEqual(restored['materials']['primary']['material_id'], ref['material_id'])
        self.assertEqual(restored['adapter_view']['selected_rows']['primary'], [2])

    def test_record_trial_combined_cap_uses_frozen_children(self):
        from app.services import runtime_limits
        from app.services.tool_loop_budget import ToolLoopBudgetExceeded

        def records(conn, mode):
            selection = pg.FrozenWorkspacePG.workflow_material(self, conn, mode)
            for record in selection['encounters']:
                conn.execute("""INSERT INTO document_content_units(unit_id,parse_run_id,page_no,order_index,unit_type,full_text,
                    quality_json,usage_restrictions_json,source_json,content_json)
                    SELECT %s,parse_run_id,1,0,'paragraph',repeat('甲',150000),'{}','[]',
                    '{"collection":"blocks","method":"text_layer","index":0}','{}'
                    FROM encounter_versions WHERE version_id=%s""",
                    (str(uuid4()), record['version_id']))
            conn.commit()
            return selection

        with patch.object(self, 'workflow_material', side_effect=records), self.connection() as conn:
            run = self.freeze_workflow(conn, materials.RECORDS, CASES['fixed-workflow', materials.RECORDS]['02']).run
            children = [row['child_run_id'] for row in store.items(conn, run)]
            self.assertEqual([runtime_limits._workspace_step_allowance(conn, child) for child in children], [600000, 600000])
        payload = dict(messages=[dict(role='user', content='synthetic')], max_tokens=1000)
        first, second = [SimpleNamespace(source_context={'general_run_id': child}) for child in children]
        with patch('app.core.database.get_conn', self.connection):
            runtime_limits.reserve_workspace_trial_attempt(first, payload, 'first', input_tokens=499000)
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'budget_exhausted'):
                runtime_limits.reserve_workspace_trial_attempt(first, payload, 'object-over', input_tokens=499000)
            runtime_limits.reserve_workspace_trial_attempt(second, payload, 'second', input_tokens=459000)
            with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'budget_exhausted'):
                runtime_limits.reserve_workspace_trial_attempt(second, payload, 'over', input_tokens=1000)
        with self.connection() as conn:
            self.assertTrue(runtime_limits.workspace_trial_budget_stopped(conn, run))

    def test_record_trial_defers_the_word_report(self):
        from app.services import batch_report_service as reports

        with self.connection() as conn:
            saved = self.freeze_workflow(conn, materials.RECORDS, CASES['fixed-workflow', materials.RECORDS]['02'])
            # The frozen report generator selects this branch for an author-shaped child.
            conn.execute("""UPDATE skill_versions SET output_schema_json=%s WHERE skill_version_id=%s""",
                         (json.dumps({'author_shape': {'kind': 'row'}}), saved.step['skill_version_id']))
            conn.commit()
            path = f'/api/v1/skill-runs/{saved.run}/batch-report'
        with patch.object(reports, 'get_conn', self.connection), patch.object(reports, 'enqueue_report', new_callable=AsyncMock) as enqueue:
            reports.ensure_batch_report(saved.run)
            enqueue.assert_not_awaited()
            view = self.client().post(path)
            self.assertEqual(view.status_code, 200, view.text)
            self.assertEqual(view.json()['data']['status'], 'not_supported')
            enqueue.assert_not_awaited()
            with self.connection() as conn:
                self.assertIsNone(fetch_one(conn, 'SELECT status FROM batch_reports WHERE parent_run_id=%s', (saved.run,)))
                conn.execute("""INSERT INTO batch_reports(parent_run_id,status,trigger,started_at,requested_by)
                    VALUES (%s,'pending','auto',%s,%s)""", (saved.run, utc_now_iso(), self.user))
                conn.commit()
            reports.run_report(saved.run)
        with self.connection() as conn:
            self.assertEqual(fetch_one(conn, 'SELECT status FROM batch_reports WHERE parent_run_id=%s', (saved.run,))['status'],
                             'not_supported')

    def test_record_trial_advertises_formal_reports_for_both_version_shapes(self):
        with self.connection() as conn:
            saved = self.freeze_workflow(conn, materials.RECORDS, CASES['fixed-workflow', materials.RECORDS]['02'])
        client = self.client()
        for schema in ({}, {'author_shape': {'kind': 'row'}}):
            with self.subTest(has_shape='author_shape' in schema), self.connection() as conn:
                conn.execute('UPDATE skill_versions SET output_schema_json=%s WHERE skill_version_id=%s',
                             (json.dumps(schema), saved.step['skill_version_id']))
                conn.commit()
                response = client.get(f'/api/v1/skill-editor/previews/{saved.run}')
                self.assertEqual(response.status_code, 200, response.text)
                report = response.json()['workspace_result']['report']
                self.assertIs(report.get('supports_formal_report'), True)

    def workflow_coverage(self, variant, facts):
        with self.connection() as conn:
            saved = self.freeze_workflow(conn, variant, facts, incomplete=True)
        path = f'/api/v1/skill-runs/{saved.run}'
        client = self.client()
        if variant == materials.CHAIN:
            preview = client.get(f'/api/v1/skill-editor/previews/{saved.run}')
            self.assertEqual(preview.status_code, 200, preview.text)
            report = preview.json()['workspace_result']['report']
            self.assertEqual(len(report['steps']), facts['batch_size'])
            self.assertEqual([step['state'] for step in report['steps']],
                             ['complete'] + ['not_delivered'] * (facts['batch_size'] - 1))
            self.assertFalse(preview.json()['workspace_result']['complete'])
            self.assertNotIn(facts['text'], preview.text)
            units = workflow.project_preview(saved.run, preview.json())
            self.assertEqual(len(units), facts['batch_size'])
            self.assertIn('本次未交付', units[1]['text'])
            return
        if variant == materials.SECTIONS:
            batch_route = client.get(path + '/batch-check')
            self.assertEqual((batch_route.status_code, batch_route.json()['detail']), (409, 'BATCH_REQUIRED'))
            preview = client.get(f'/api/v1/skill-editor/previews/{saved.run}')
            self.assertEqual(preview.status_code, 200, preview.text)
            report = preview.json()['workspace_result']['report']
            self.assertEqual(len(report['sections']), facts['batch_size'])
            self.assertEqual([section['row_count'] for section in report['sections']], [1, 0])
            self.assertNotEqual(report['completion']['status'], 'complete')
            exported = client.get(path + '/result-view/export')
            self.assertEqual(exported.status_code, 200, exported.text)
            with closing(load_workbook(BytesIO(exported.content), read_only=True)) as book:
                self.assertEqual(len(list(book['逐段完成'].values)), facts['batch_size'] + 1)
            return
        if variant == materials.TABLE:
            table = client.get(path + '/table-review/summary')
            self.assertEqual(table.status_code, 200, table.text)
            report = table.json()['data']
            self.assertEqual(report['counts']['total'], facts['batch_size'])
            self.assertEqual(report['counts']['technical_failures'], 1)
            preview = client.get(f'/api/v1/skill-editor/previews/{saved.run}')
            self.assertFalse(preview.json()['workspace_result']['complete'])
            rows = client.get(path + '/result-view/items').json()['data']['rows']
            self.assertEqual([row['item_index'] for row in rows], [0, 1])
            self.assertFalse(rows[1]['result_completion']['can_claim_clear'])
            return
        summary = client.get(path + '/batch-check')
        self.assertEqual(summary.status_code, 200, summary.text)
        report = summary.json()['data']
        self.assertEqual(report['counts']['total'], facts['batch_size'])
        self.assertEqual(report['counts']['success'], 1)
        self.assertEqual(report['counts']['failed'], 1)
        view = client.get(path + '/result-view/items')
        self.assertEqual(view.status_code, 200, view.text)
        rows = view.json()['data']['rows']
        self.assertEqual([row['item_index'] for row in rows], [0, 1])
        self.assertFalse(rows[1]['result_completion']['can_claim_clear'])
        for query, expected in (({}, rows), ({'display': 'not_finished'}, rows[1:])):
            exported = client.get(path + '/result-view/export', params=query)
            self.assertEqual(exported.status_code, 200, exported.text)
            with closing(load_workbook(BytesIO(exported.content), read_only=True)) as book:
                header, *objects = list(book['逐份汇总'].values)
                self.assertEqual(header[:2], ('序号', '就诊'))
                self.assertEqual([row[:2] for row in objects],
                                 [(row['item_index'] + 1, row['label']) for row in expected])

    def workflow_delivered(self, variant, facts):
        with self.connection() as conn:
            saved = self.freeze_workflow(conn, variant, facts)
            if variant == materials.TABLE:
                conn.execute("UPDATE files SET visibility_scope='shared' WHERE file_id=%s", (saved.material['file_id'],))
        path = f'/api/v1/skill-runs/{saved.run}'
        report = saved.preview['workspace_result']['report']
        self.assertEqual(report['kind'], facts['report_schema'])
        self.assertTrue(saved.preview['workspace_result']['complete'])
        count = len(facts['shape'].get('step_quotes') or (None, None))
        self.assertEqual(len(workflow.project_preview(saved.run, saved.preview)), count)
        for client in (self.client(), self.client(self.admin, 'admin')):
            exported = client.get(path + '/result-view/export')
            self.assertEqual(exported.status_code, 200, exported.text)
            with closing(load_workbook(BytesIO(exported.content), read_only=True)) as book:
                self.assertNotIn('技术明细', book.sheetnames)
                self.assertIn(facts['text'], str([row for sheet in book for row in sheet.values]))
        with self.connection() as conn:
            child = self.workflow_first_child(conn, saved.run)
            conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s', ('{}', child))
            if variant == materials.TABLE:
                # The table ledger is host-owned; a group whose bound child no longer verifies is withheld.
                conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (child,))
            conn.commit()
        degraded = self.client().get(f'/api/v1/skill-editor/previews/{saved.run}')
        self.assertEqual(degraded.status_code, 200, degraded.text)
        self.assertFalse(degraded.json()['workspace_result']['complete'])
        self.assertNotIn(facts['text'], degraded.text)
        if variant == materials.CHAIN:
            # Later steps depend on the first and cannot be delivered without it.
            self.assertEqual([step['state'] for step in degraded.json()['workspace_result']['report']['steps']],
                             ['unavailable'] + ['not_delivered'] * (count - 1))
            self.assertIn('第一步结果无法核对', degraded.text)
        else:
            self.assertIn('合成独立第二', degraded.text)

    def workflow_host_owned(self, variant, facts, submitted, clean, private):
        with self.connection() as conn:
            saved = self.freeze_workflow(conn, variant, facts)
            if variant == materials.TABLE:
                conn.execute("UPDATE files SET visibility_scope='shared' WHERE file_id=%s", (saved.material['file_id'],))
            self.publish_workflow(conn, saved)
        run_id = self.launch_workflow(saved, inputs=submitted, options={'nested': [{'keep': facts['public_text'], **private}], **private})
        with self.connection() as conn:
            run = bindings.saved_row(conn, run_id)
            self.assertEqual(run['skill_version_id'], saved.version)
            self.assertEqual(run['run_purpose'], 'production_review')
            options = json.loads(run['options_json'])
            self.assertEqual(options['nested'], [{'keep': facts['public_text']}])
            self.assertNotIn(bindings.LEGACY_KEY, options)
            self.assertNotIn('主机私有字段', json.dumps(options, ensure_ascii=False))
            _, declaration, host, selection = bindings.read_binding(conn, run, user_id=self.user)
            self.assertEqual(declaration['kind'], variant)
            self.assertEqual(host['run_id'], run_id)
            self.assertEqual(selection, saved.selection)
            formal = self.deliver_workflow(conn, run_id, facts['text'])
            child = bindings.saved_row(conn, self.workflow_first_child(conn, run_id))
            claim = bindings.read_child_claim(conn, child, user_id=self.user)
            self.assertEqual(claim['parent_run_id'], run_id)
            self.assertEqual(claim['node_id'], formal.node)
            self.assertEqual(claim['object_key'], formal.object_key)
            for changed in ({**child, 'parent_run_id': str(uuid4())}, {**child, 'run_id': str(uuid4())},
                            {**child, 'skill_version_id': str(uuid4())}, {**child, 'run_purpose': 'studio_eval'}):
                with self.assertRaises(ValueError):
                    bindings.read_child_claim(conn, changed, user_id=self.user)
            launch = dict(run_id=str(uuid4()), user_id=self.user, run_purpose='production_review',
                          parent_run_id=run_id, node_id=formal.node, object_key=claim['object_key'],
                          inputs={'encounter': formal.selection['objects'][0]['resource']} if variant == materials.RECORDS else {},
                          input_files=[])
            for invalid in ({'object_key': 'foreign'}, {'node_id': 'unfrozen-step'},
                            {'input_files': [str(uuid4())]}):
                with self.assertRaisesRegex(ValueError, 'workspace_(material_binding_invalid|workflow_step_not_frozen)'):
                    bindings.bind_child_material(conn, formal.step, {}, **{**launch, **invalid})
            with self.assertRaisesRegex(ValueError, 'workspace_material_binding_invalid'):
                bindings.bind_formal_material(conn, self.version_for_run(conn, run), {}, run_id=str(uuid4()), user_id=self.user,
                    run_purpose='production_review', parent_run_id=run_id, input_files=[], supplementary_files=[])
        for client in (self.client(), self.client(self.admin, 'admin')):
            detail = client.get(f'/api/v1/skill-runs/{run_id}')
            self.assertEqual(detail.status_code, 200, detail.text)
            visible = detail.json()['data']['inputs']
            self.assertEqual(visible['general_input']['payload'], clean['payload'])
            self.assertEqual(visible['options']['nested'], [{'keep': facts['public_text']}])
            for name in bindings.HOST_KEYS:
                self.assertNotIn(name, detail.text)
            self.assertNotIn('主机私有字段', detail.text)

    def version_for_run(self, conn, run):
        return conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                            (run['skill_version_id'],)).fetchone()

    def workflow_route_identity(self, variant, facts, form_path):
        client = self.client()
        with self.connection() as conn:
            saved = self.freeze_workflow(conn, variant, facts)
            self.publish_workflow(conn, saved)
        self.assertEqual(client.get(form_path + '/' + saved.root).status_code, 200)
        self.assertEqual(self.client(self.other).get(form_path + '/' + saved.root).status_code, 404)
        run_id = self.launch_workflow(saved)
        with self.connection() as conn:
            self.deliver_workflow(conn, run_id, facts['text'])
            history = '/api/v1/skill-runs'
            listed = client.get(history, params={'skill_id': saved.skill})
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertIn(run_id, listed.text)
            path = '/api/v1/general-tasks/' + run_id
            formal = client.get(path)
            self.assertEqual(formal.status_code, 200, formal.text)
            self.assertIn(facts['text'], formal.text)
            tool = _FakeMCP()
            mcp_tools.register_tools(tool)
            actor = McpIdentity('binding', 'feishu', 'synthetic-external', self.user, 'member', None, 'feishu:synthetic')
            with patch.object(mcp_tools, '_get_conn', return_value=conn), \
                    patch.object(mcp_tools, 'resolve_identity', return_value=actor), \
                    patch.object(mcp_tools, 'check_tool_gate', return_value=None), \
                    patch.object(mcp_tools, 'write_audit_log_safe'), patch('app.core.database.get_pool'):
                token = mcp_tools.mcp_meta_var.set({'im_platform': 'feishu', 'im_user_id': 'synthetic-external',
                    'source_skill': 'general-task', 'tool_name': 'get_general_task_status'})
                try:
                    status = tool.tools['get_general_task_status']
                    self.assertIn(facts['text'], asyncio.run(status(run_id=run_id))['output'])
                    with self.assertRaises(ValueError) as exc:
                        asyncio.run(status(run_id=saved.run))
                    self.assertEqual(json.loads(str(exc.exception))['error_code'], 'NOT_FOUND')
                    if variant == materials.RECORDS:
                        self.revoke_workflow_material(conn, saved, index=0)
                        forbidden = saved.material['encounters'][0]
                        partial = client.get(path)
                        self.assertEqual(partial.status_code, 200, partial.text)
                        mcp_result = json.dumps(asyncio.run(status(run_id=run_id)), ensure_ascii=False)
                        for projected in (partial.text, mcp_result):
                            self.assertNotIn(forbidden['encounter_id'], projected)
                            self.assertNotIn(facts['text'], projected)
                            self.assertIn('合成独立第二份。', projected)
                    self.revoke_workflow_material(conn, saved)
                    listed = client.get(history, params={'skill_id': saved.skill})
                    self.assertEqual(listed.status_code, 200, listed.text)
                    self.assertNotIn(facts['text'], listed.text)
                    row, = [row for row in listed.json()['data']['items'] if row['run_id'] == run_id]
                    self.assertEqual(row['display_subtitle'], '主资料不可用')
                    self.assertFalse(row['final_outcome'])
                    self.assertEqual(client.get(path).status_code, 403)
                    with self.assertRaises(ValueError) as exc:
                        asyncio.run(status(run_id=run_id))
                    self.assertEqual(json.loads(str(exc.exception))['error_code'], 'FORBIDDEN')
                finally:
                    mcp_tools.mcp_meta_var.reset(token)

    def coverage_batch(self, key, variant, facts):
        if key == workflow.KEY:
            self.workflow_coverage(variant, facts)
            return
        client = self.client()
        with self.connection() as conn:
            saved = self.freeze(conn, key, variant=variant, text=facts['text'], shape=facts['shape'],
                                purpose='production_review')
            if key == 'document-file':
                # This adapter currently accepts one top-level document.
                path = f'/api/v1/skill-runs/{saved.run}'
                batch = client.get(path + '/batch-check')
                self.assertEqual((batch.status_code, batch.json()['detail']), (409, 'BATCH_REQUIRED'))
                self.assertEqual(client.get(path + '/result-view/items').json()['data']['total'], 0)
                view = client.get(path + '/result-view').json()['data']
                self.assertEqual(view['result_completion']['state'], 'complete')
                self.assertEqual(self.export_objects(client, path), [saved.run[:8]])
                return
            parent = str(uuid4())
            if key == 'table-checking':
                summary_route, objects, labels = self.freeze_table_batch(conn, parent, saved, facts)
            else:
                summary_route, objects, labels = self.freeze_encounter_batch(conn, parent, saved, key, facts)

        path = f'/api/v1/skill-runs/{parent}'
        summary = client.get(path + summary_route)
        self.assertEqual(summary.status_code, 200, summary.text)
        summary = summary.json()['data']
        self.assertEqual(summary['counts']['total'], facts['batch_size'])
        identity_fields = tuple(objects[0])
        self.assertEqual([{field: row[field] for field in identity_fields} for row in summary['items']], objects)

        full = client.get(path + '/result-view/items')
        self.assertEqual(full.status_code, 200, full.text)
        full = full.json()['data']
        self.assertEqual(full['total'], facts['batch_size'])
        self.assertEqual(sum(full['counts'].values()), facts['batch_size'])
        self.assertEqual([(r['item_index'], r['label']) for r in full['rows']], list(enumerate(labels)))
        counts = full['completion_counts']
        self.assertEqual((counts['total'], counts['incomplete'], counts['processing']), (facts['batch_size'], 1, 2))
        self.assertEqual(counts['completed'] if key == 'record-writing' else counts['coverage_unknown'], 1)
        self.assertIsNone(full['rows'][2]['child_run_id'])
        self.assertFalse(full['rows'][2]['result_completion']['can_claim_clear'])
        self.assertEqual(self.export_objects(client, path), labels)

        # Filter to the failed objects, including an object without a child.
        query = {'display': 'not_finished'}
        filtered = client.get(path + '/result-view/items', params=query)
        self.assertEqual(filtered.status_code, 200, filtered.text)
        filtered = filtered.json()['data']
        self.assertEqual(filtered['total'], facts['batch_size'])
        self.assertEqual(filtered['filtered'], 1)
        self.assertEqual([(r['item_index'], r['label']) for r in filtered['rows']], [(2, labels[2])])
        self.assertEqual(self.export_objects(client, path, query), [labels[2]])

    def export_objects(self, client, path, query=None):
        response = client.get(path + '/result-view/export', params=query)
        self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else '')
        book = load_workbook(BytesIO(response.content), read_only=True)
        try:
            rows = list(book['明细'].values)
            self.assertEqual(rows[0][0], '对象')
        finally:
            book.close()
        return [row[0] for row in rows[1:]]

    def freeze_batch_parent(self, conn, parent, saved, marker, node):
        conn.execute("""INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,
            run_purpose,created_at,inputs_json,skill_version_snapshot_json)
            VALUES(%s,%s,%s,%s,'','running','production_review','test',%s,%s)""",
            (parent, saved.skill, saved.version, self.user, json.dumps(marker),
             json.dumps({'batch_child_versions': {node: saved.version}})))

    def freeze_encounter_batch(self, conn, parent, saved, key, facts):
        objects = [self.record() for _ in range(facts['batch_size'])]
        labels = [f'病案号 synthetic-{index}' for index in range(len(objects))]
        marker = {'_batch_check': {'kind': 'encounter_batch_v1', 'wrapper_version_id': saved.version,
                                   'inputs': {'encounters': objects}}}
        self.freeze_batch_parent(conn, parent, saved, marker, 'check_record')
        for index, obj in enumerate(objects):
            conn.execute("""INSERT INTO encounter_identity_confirmations(confirmation_id,version_id,candidates_json,
                confirmed_values_json,config_version,match_result_json,confirmed_by,confirmed_at)
                VALUES(%s,%s,'[]',%s,'test','{}',%s,'2026-01-01')""",
                (str(uuid4()), obj['version_id'], json.dumps([{'field': 'medical_record_no', 'value': f'synthetic-{index}'}]),
                 self.user))
            store.insert(conn, parent, index, obj, child_run_id=saved.run if index == 0 else None,
                         error_code='workflow_batch_child_failed' if index == 2 else None)
        report = {'analysis_completion': 'completed', 'issues': [], 'encounter_ref': objects[0]}
        snapshot = {}
        if key == 'record-writing':
            host, full = writing.audited(facts['text'], candidate=facts['text'] + '[S1]')
            report = {**full['output_object'], 'encounter_ref': objects[0]}
            snapshot = host.version
        conn.execute("""UPDATE general_runs SET parent_run_id=%s, output_object_json=%s, skill_version_snapshot_json=%s
            WHERE run_id=%s""", (parent, json.dumps(report), json.dumps(snapshot), saved.run))
        record_context.bind_run(conn, saved.run, **objects[0])
        store.update(conn, store.items(conn, parent)[0], status='success', commit=False)
        return '/batch-check', objects, labels

    def freeze_table_batch(self, conn, parent, saved, facts):
        lines = ['编号,测量值', *(f'S{index},{index}' for index in range(facts['batch_size']))]
        file_id = self.asset('batch.csv', '\n'.join(lines).encode())
        policy = table.InputPolicy(grouping='row', check_fields={'measurement': ['测量值']}).model_dump(
            mode='json', exclude_none=True)
        mapping = table.confirmed_mapping({'sheet': 'CSV', 'header_rows': [1], 'data_start_row': 2,
                                           'column_mapping': {'测量值': 'B'}}, policy)
        prepared = table._read(conn, file_id, mapping, self.user)
        profile = 'user_table_review/v1'
        self.freeze_batch_parent(conn, parent, saved, {'_table_review': {'kind': profile,
            'item_count': len(prepared['objects']), 'inputs': {'file': file_id, 'mapping': mapping}}}, 'judge')
        for index, obj in enumerate(prepared['objects']):
            store.insert_table(conn, parent, index, obj, profile=profile, iteration_node_id='review_objects')
        objects = prepared['objects']
        item = store.items(conn, parent)[0]
        conn.execute('UPDATE general_runs SET parent_run_id=%s,options_json=%s WHERE run_id=%s',
                     (parent, json.dumps({bindings.LEGACY_KEY: {'item_key': objects[0]['item_key'], 'parent_run_id': parent}}),
                      saved.run))
        store.update_table(conn, item, status='success', commit=False,
                           result={'result': {'verdict': '合理', 'child_run_id': saved.run}})
        store.update_table(conn, store.items(conn, parent)[2], status='failed', commit=False)
        labels = [obj.get('group_key') or f'第 {obj["row_indices"][0]} 行' for obj in objects]
        return '/table-review/summary', [{'item_key': obj['item_key']} for obj in objects], labels

    def delivered_units(self, key, variant, facts):
        if key == workflow.KEY:
            self.workflow_delivered(variant, facts)
            return
        complete_report = check_report(facts['text']) if facts['report_schema'] == 'check_items/v1' else None
        with self.connection() as conn:
            saved = self.freeze(conn, key, variant=variant, text=facts['text'], shape=facts['shape'], report=complete_report,
                                purpose='production_review')
            view = run_view(conn, saved.run, user_id=self.user, role='member')
            self.assertEqual([section['key'] for section in view['sections']],
                             [section['key'] for section in facts['shape']['sections']])
            self.assertEqual(view['sections'][0]['text'], facts['text'])
            if key == 'document-file':
                self.assertTrue(view['sections'][0]['sources'])
                result = dict(output=conn.execute('SELECT output FROM general_runs WHERE run_id=%s',
                    (saved.run,)).fetchone()['output'], output_object=saved.report, trace=saved.trace)
                self.assertTrue(verify_submission(result, run_id=saved.run, version_id=saved.version))
                changed = deepcopy(result)
                changed['output_object']['units'].clear()
                self.assertFalse(verify_submission(changed, run_id=saved.run, version_id=saved.version))
                original_trace = deepcopy(saved.trace)
                grounding = original_trace['knowledge_grounding']['sources']
                self.assertEqual(len(grounding), 2)
                section_sources = [set(section['sources']) for section in view['sections']]
                self.assertTrue(all(section_sources))
                self.assertTrue(section_sources[0].isdisjoint(section_sources[1]))
                original_trace['knowledge_grounding']['sources'] = [
                    value for value in grounding if value['source_ref'] in section_sources[0]]
                conn.execute('UPDATE general_runs SET trace_json=%s WHERE run_id=%s',
                             (json.dumps(original_trace), saved.run))
                partial = run_view(conn, saved.run, user_id=self.user, role='member')
                self.assertEqual(partial['sections'][0], view['sections'][0])
                self.assertEqual(partial['sections'][1]['sources'], [])
                self.assertIn('待人工核对', partial['sections'][1]['text'])
                self.assertEqual(partial['result_completion']['state'], 'incomplete')
                conn.rollback()
            if complete_report:
                initial = view['result_completion']
                self.assertEqual((initial['expected'], initial['checked'], initial['manual_count']), (2, 1, 1))
                for damaged in (complete_report['items'][:-1], [complete_report['items'][0]] * 2,
                                complete_report['items'] + [complete_report['items'][0]]):
                    report = {**complete_report, 'items': damaged}
                    checked = derive(report, status='success')
                    self.assertFalse(checked['coverage_known'])
                    self.assertFalse(checked['can_claim_clear'])
        path = f'/api/v1/skill-runs/{saved.run}/result-view/export'
        for client in (self.client(), self.client(self.admin, 'admin')):
            response = client.get(path)
            self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else '')
            book = load_workbook(BytesIO(response.content), read_only=True)
            self.addCleanup(book.close)
            cells = [cell for sheet in book for row in sheet.values for cell in row if cell]
            self.assertTrue(any(facts['text'] in str(cell) for cell in cells), cells)
            self.assertNotIn('技术明细', book.sheetnames)

    def host_owned_inputs(self, key, variant, facts):
        private = {name: {'secret_note': '主机私有字段'} for name in bindings.HOST_KEYS}
        public_text = facts['public_text']
        submitted = {'payload': [{'text': public_text, **private}], **private}
        clean = {'payload': [{'text': public_text}]}
        input_files = []
        if key == workflow.KEY:
            self.workflow_host_owned(variant, facts, submitted, clean, private)
            return
        with self.connection() as conn:
            saved = self.freeze(conn, key, variant=variant, text=facts['text'], shape=facts['shape'])
            conn.execute('UPDATE skill_versions SET is_published=1 WHERE skill_version_id=%s', (saved.version,))
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                   (saved.version,)).fetchone()
            if key == 'record-checking':
                # The record the version was confirmed on, else a readable one.
                clean['encounter'] = saved.encounter or self.record()
            elif key == 'document-file':
                clean['material_file'] = saved.primary
                input_files = [saved.primary]
            elif key == 'table-checking':
                input_files = [saved.primary]
        route = SimpleNamespace(model_name='synthetic-approved-runtime', model_id='offline', provider_id='offline',
                                api_base_fingerprint='offline', config_version=1, model_capacity=CAPACITY)
        client = self.client()
        request = {'skill_id': saved.skill, 'skill_version_id': saved.version,
                   'general_input': {**clean, **submitted}, 'input_files': input_files,
                   'runtime_options': {'options': {'nested': [{'keep': public_text, **private}], **private}}}
        config = json.loads(version['skill_config_json'] or '{}')
        approval = contextlib.nullcontext()
        if pending := self.pending_packet_capabilities(config):
            # A binding still pending acceptance is refused before any run row
            # exists; the same launch passes once only that binding is approved.
            with patch.object(tasks, '_EXECUTOR') as executor, patch.object(packet_v2, 'resolve_runtime_route', return_value=route):
                refused = client.post('/api/v1/skill-runs', json=request)
            self.assertEqual((refused.status_code, refused.json()['detail']), (422, '; '.join(pending)), refused.text)
            executor.submit.assert_not_called()
            with self.connection() as conn:
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE skill_version_id=%s',
                                              (saved.version,)).fetchone()['n'], 1)
            approval = self.scoped_catalog_approval(config)
        with approval, patch.object(tasks, '_EXECUTOR') as executor, \
                patch.object(packet_v2, 'resolve_runtime_route', return_value=route):
            launched = client.post('/api/v1/skill-runs', json=request)
        self.assertEqual(launched.status_code, 200, launched.text)
        run_id = launched.json()['data']['run_id']
        self.assertNotEqual(run_id, saved.run)
        executor.submit.assert_called_once()
        self.assertEqual(executor.submit.call_args.args[1], run_id)
        with self.connection() as conn:
            run = bindings.saved_row(conn, run_id)
            self.assertEqual(run['skill_version_id'], saved.version)
            self.assertEqual(run['run_purpose'], 'production_review')
            inputs, options = (json.loads(run[field]) for field in ('inputs_json', 'options_json'))
            self.assertEqual(inputs['general_input'], clean)
            self.assertEqual(options['nested'], [{'keep': public_text}])
            if key == 'document-file':
                _, _, host, material = bindings.read_binding(conn, run, user_id=self.user, version=version)
                self.assertEqual(material.file_id, saved.primary)
                with self.assertRaisesRegex(ValueError, 'workspace_material_binding_invalid'):
                    bindings.read_binding(conn, {**run, 'parent_run_id': str(uuid4())},
                                          user_id=self.user, version=version)
                with self.assertRaisesRegex(ValueError, 'workspace_material_binding_invalid'):
                    bindings.bind_formal_material(conn, version, {}, run_id=run_id, user_id=self.user,
                        run_purpose='production_review', parent_run_id=str(uuid4()),
                        input_files=[saved.primary], supplementary_files=[], inputs={'material_file': saved.primary})
                self.assertEqual(host['run_id'], run_id)
            else:
                self.assertIsNone(bindings.read_binding(conn, run, user_id=self.user, version=version))
            if variant is not None:
                packet = options['_packet_execution']
                self.assertEqual(packet['run_id'], run_id)
                self.assert_frozen_object_unit(packet, variant, execution=packet.get('packet_spec'))
            self.assertNotIn(bindings.LEGACY_KEY, options)
            self.assertNotIn('主机私有字段', json.dumps([inputs, options], ensure_ascii=False))
        for role, user in (('member', self.user), ('admin', self.admin)):
            detail = self.client(user, role).get(f'/api/v1/skill-runs/{run_id}')
            self.assertEqual(detail.status_code, 200, detail.text)
            public_inputs = detail.json()['data']['inputs']
            self.assertEqual(public_inputs['general_input'], clean)
            self.assertEqual(public_inputs['options']['nested'], [{'keep': public_text}])
            for name in bindings.HOST_KEYS:
                self.assertNotIn(name, detail.text)
            self.assertNotIn('主机私有字段', detail.text)

    def route_identity(self, key, variant, facts):
        client = self.client()
        form_path = '/api/v1/general-authoring/forms'
        with patch.object(forms, '_owned', wraps=forms._owned) as lookup:
            for bad in facts['invalid_ids']:
                response = client.get(form_path + '/' + bad)
                self.assertEqual(response.status_code, 422, response.text)
            lookup.assert_not_called()
        self.assertEqual(client.get(form_path + '/' + str(uuid4())).status_code, 404)
        legacy_id = 'legacy-' + uuid4().hex
        if key == workflow.KEY:
            self.workflow_route_identity(variant, facts, form_path)
            return
        with self.connection() as conn:
            saved = self.freeze(conn, key, variant=variant, text=facts['text'], shape=facts['shape'],
                                purpose='production_review', run_identifier=legacy_id)
            studio = self.freeze(conn, key, variant=variant, text=facts['text'], shape=facts['shape'])
            response = client.get(form_path + '/' + studio.root)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(self.client(self.other).get(form_path + '/' + studio.root).status_code, 404)
            formal = client.get('/api/v1/general-tasks/' + legacy_id)
            self.assertEqual(formal.status_code, 200, formal.text)
            self.assertIn(facts['text'], formal.text)

            tool = _FakeMCP()
            mcp_tools.register_tools(tool)
            actor = McpIdentity('binding', 'feishu', 'synthetic-external', self.user, 'member', None, 'feishu:synthetic')
            with patch.object(mcp_tools, '_get_conn', return_value=conn),                     patch.object(mcp_tools, 'resolve_identity', return_value=actor),                     patch.object(mcp_tools, 'check_tool_gate', return_value=None),                     patch.object(mcp_tools, 'write_audit_log_safe'), patch('app.core.database.get_pool'):
                token = mcp_tools.mcp_meta_var.set({'im_platform': 'feishu', 'im_user_id': 'synthetic-external',
                    'source_skill': 'general-task', 'tool_name': 'get_general_task_status'})
                try:
                    status = tool.tools['get_general_task_status']
                    response = asyncio.run(status(run_id=legacy_id))
                    self.assertIn(facts['text'], response['output'])
                    for unavailable in (studio.run, str(uuid4())):
                        with self.assertRaises(ValueError) as exc:
                            asyncio.run(status(run_id=unavailable))
                        self.assertEqual(json.loads(str(exc.exception))['error_code'], 'NOT_FOUND')
                finally:
                    mcp_tools.mcp_meta_var.reset(token)


pg.install_cases(WorkspaceCoverageContract, ADAPTERS, CASES, {
    '03': WorkspaceCoverageContract.coverage_batch,
    '06': WorkspaceCoverageContract.delivered_units,
    '10': WorkspaceCoverageContract.host_owned_inputs,
    '11': WorkspaceCoverageContract.route_identity,
})
