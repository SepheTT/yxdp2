from tests.support import test_env  # noqa: F401

from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.core.database import dumps_json, loads_json
from docx import Document
from openpyxl import Workbook, load_workbook

from app.schemas.report_blueprint import from_version, ReportBlueprint
from app.services import authoring_workspace_table as table
from app.services import general_task_service as tasks
from app.services.check_items_contract import COLUMNS
from app.services.report_blueprint_service import prose_basis
from app.services.table_review_entry_service import file_path, inspect_table
from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
from tests.support.authoring_e2e_path import AuthoringPathPG, Responder, tool_call
from backend.tests.unit.test_report_blueprint import template_fixture, unzip
from tests.support.packet_v2 import CAPACITY, ROUTE


class TableReportPathPG(AuthoringPathPG, unittest.TestCase):
    def setUp(self):
        super().setUp()
        route = SimpleNamespace(**ROUTE, model_capacity=CAPACITY)
        self.enterContext(patch('app.llm.registry_runtime.resolve_chat_completion_target', return_value=route))
        self.enterContext(patch('app.services.general_workflow_v2_runtime._default_conn_factory', self.connection))
        self.enterContext(patch('app.core.database.get_conn', self.connection))

    def audit_call(self, source, task_name, usage):
        super().audit_call(source, task_name or 'general_task', usage)

    @staticmethod
    def model_reply(messages, tools, **kwargs):
        for message in messages:
            if message['role'] != 'user':
                continue
            try:
                payload = json.loads(message['content'])
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict) and payload.get('table_originals'):
                break
        else:
            raise AssertionError('未收到冻结原表')
        row = payload['table_originals'][0]
        source = row['source']
        rows = [dict(cells=dict(object_id=source['object_id'], check_id=check['check_id'], conclusion_code='no_concern',
                                conclusion='未发现问题', reason='【未见可疑】依据E0001，原行已记载。\n- 合成字段: 合成原值',
                                recommendation=''),
                     basis=[dict(source_ref=source['source_ref'], quote=row['text'])])
                for check in payload['coverage_snapshot']['checks']]
        return tool_call('append_table_rows', dict(start_row=0, columns=COLUMNS, complete=True, rows=rows))

    def test_blueprint_path_uses_the_published_single_outline_and_current_table_acl(self):
        self.exercise_blueprint_path(one_shot=False)

    def test_one_shot_batch_retry_and_blueprint_use_the_same_child_ledger(self):
        self.exercise_blueprint_path(one_shot=True)

    def test_continue_table_adopts_received_and_started_repair_without_new_attempt(self):
        for stage in ('received', 'started'):
            with self.subTest(stage=stage):
                self.exercise_blueprint_path(one_shot=True, recovery=stage)

    def test_continue_table_recovers_after_batch_cancel_without_resending(self):
        self.exercise_blueprint_path(one_shot=True, interruption='batch_cancel')

    def test_continue_table_recovers_after_item_timeout_without_resending(self):
        self.exercise_blueprint_path(one_shot=True, interruption='item_timeout')

    def test_parent_detail_and_export_enforce_revoked_child_only_source(self):
        self.exercise_blueprint_path(one_shot=True, child_reference=True)

    def assert_one_shot_continues(self, path, parent_id, item_status, attempt, history, final):
        from app.services import table_review_service

        original, = history
        child_id = original['child_run_id']
        repair = original['table_one_shot']['calls']['repair']
        expired = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
        with self.connection() as conn:
            conn.execute("""UPDATE general_runs SET status='running',started_at=%s,
                last_heartbeat_at=%s,ended_at=NULL WHERE run_id=%s""", (expired, expired, parent_id))
            # The janitor settles the lost child before re-queueing the parent.
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (child_id,))
            conn.execute("""UPDATE workflow_v2_iteration_items SET status=%s,
                attempts_json=%s,result_json=%s WHERE parent_run_id=%s""",
                (item_status, dumps_json(history), dumps_json({'child_run': {'run_id': child_id}}), parent_id))
            conn.commit()
            with patch.object(tasks, '_EXECUTOR') as executor:
                resumed = table_review_service.continue_table(conn, parent_id, user_id=self.user, janitor_claimed=True)
                self.assertEqual(resumed['status'], 'queued')
                executor.submit.assert_called_once()
        resume_call = executor.submit.call_args
        resume, *resume_args = resume_call.args
        forbidden = Responder(lambda *a, **kw: self.fail('续跑重复调用模型'))
        with path.model(forbidden):
            resume(*resume_args, **resume_call.kwargs)
        self.assertEqual(forbidden.calls, [])
        with self.connection() as conn:
            recovered = conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s',
                                     (parent_id,)).fetchone()
            parent_run = conn.execute('SELECT status,error_text FROM general_runs WHERE run_id=%s', (parent_id,)).fetchone()
        self.assertEqual(parent_run['status'], 'success', parent_run['error_text'])
        self.assertEqual(recovered['attempt'], attempt)
        saved, = loads_json(recovered['attempts_json'], [])
        self.assertEqual(saved['child_run_id'], child_id)
        ledger = saved['table_one_shot']['final']['output_object']
        audit = saved['table_one_shot']['final']['trace']['table_one_shot']
        self.assertEqual(audit['calls'], 2)
        self.assertEqual(audit['attempts'][1]['status'], repair['status'])
        self.assertEqual(ledger['items'][0], final['output_object']['items'][0])
        if repair['status'] == 'started':
            reserved = repair['input_estimate'] + repair['output_reserved']
            self.assertEqual(audit['attempts'][1]['charged_tokens'], reserved)
            self.assertEqual(audit['charged_tokens'], original['table_one_shot']['calls']['first']['charged_tokens'] + reserved)
            self.assertEqual(ledger['items'][1]['conclusion_code'], 'manual_required')
        else:
            self.assertEqual(ledger['items'], final['output_object']['items'])

    def assert_interrupted_one_shot_continues(self, path, parent_id, call, reply, interruption):
        from app.services import table_one_shot_service as one_shot, user_table_review, workflow_item_dispatch

        batch_cancel = interruption == 'batch_cancel'
        received, child_cancelled = Event(), Event()
        child_settled, items_settled = Event(), Event()
        completed_results = []
        group_call, run_one_shot = one_shot._GroupCalls.call, one_shot.run
        run_skill_sync, execute_items = tasks.run_skill_sync, user_table_review.execute_items
        dispatch_items = workflow_item_dispatch.dispatch_items
        url = f'/api/v1/skill-runs/{parent_id}'

        def interrupt_after_repair(group, stage, *args, **kwargs):
            result = group_call(group, stage, *args, **kwargs)
            if stage == 'repair':
                self.assertEqual(result['status'], 'received')
                received.set()
                if batch_cancel:
                    self.assertTrue(path.ok(path.member.post(url + '/cancel'))['cancel_requested'])
                self.assertTrue(child_cancelled.wait(5), '未收到子运行取消信号')
            return result

        def observe_result(*args, **kwargs):
            result = run_one_shot(*args, **kwargs)
            completed_results.append(result)
            return result

        def settle_child(*args, **kwargs):
            result = run_skill_sync(*args, **kwargs)
            child_settled.set()
            return result

        def settle_items(ctx, callback, **kwargs):
            def after_child(index, item_ctx):
                try:
                    return callback(index, item_ctx)
                finally:
                    # Exercise the failed-item path with a terminal child when the item is persisted.
                    if received.is_set():
                        self.assertTrue(child_settled.wait(5), '子运行未落库结束')
            try:
                return execute_items(ctx, after_child, **kwargs)
            finally:
                items_settled.set()

        def dispatch_with_interruption(items, *, start, cancel, tick, **kwargs):
            active = []

            def remember(row, pool):
                task = start(row, pool)
                active.append(task)
                return task

            def expire():
                tick()
                if not batch_cancel and received.is_set():
                    for task in active:
                        task.timeout_seconds = 0

            def notify(task, timed_out):
                self.assertEqual(timed_out, not batch_cancel)
                cancel(task, timed_out)
                child_cancelled.set()

            return dispatch_items(items, start=remember, cancel=notify, tick=expire, **kwargs)

        first_run = Responder(reply)
        run, *args = call.args
        with path.model(first_run), patch.object(one_shot._GroupCalls, 'call', interrupt_after_repair), \
                patch.object(one_shot, 'run', observe_result), \
                patch.object(tasks, 'run_skill_sync', settle_child), \
                patch.object(user_table_review, 'execute_items', settle_items), \
                patch.object(workflow_item_dispatch, 'dispatch_items', dispatch_with_interruption):
            run(*args, **call.kwargs)
            self.assertTrue(items_settled.wait(10), '批次对象未落库结束')
        self.assertEqual(len(first_run.calls), 2)
        cancelled_result, = completed_results
        self.assertEqual(cancelled_result['status'], 'cancelled')
        with self.connection() as conn:
            item = conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s', (parent_id,)).fetchone()
            self.assertEqual(item['status'], 'failed')
            history = loads_json(item['attempts_json'], [])
            attempt, = history
            child_id = attempt['child_run_id']
            child = conn.execute('SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s', (child_id,)).fetchone()
            self.assertEqual(child['status'], 'cancelled')
            self.assertIsNotNone(child['cancel_requested_at'])
            state = attempt['table_one_shot']
            saved_final = state.get('final')
            if batch_cancel:
                # A checkpoint written before the fix may still contain a sealed cancellation.
                state['final'] = cancelled_result
                conn.execute('UPDATE workflow_v2_iteration_items SET attempts_json=%s WHERE parent_run_id=%s',
                             (dumps_json(history), parent_id))
                conn.commit()

        with patch.object(tasks, '_EXECUTOR') as executor:
            self.assertEqual(path.ok(path.member.post(url + '/continue'))['status'], 'queued')
            executor.submit.assert_called_once()
        resume_call = executor.submit.call_args
        resume, *resume_args = resume_call.args
        forbidden = Responder(lambda *a, **kw: self.fail('续跑重复调用模型'))
        with path.model(forbidden):
            resume(*resume_args, **resume_call.kwargs)
        self.assertEqual(forbidden.calls, [])
        with self.connection() as conn:
            parent = conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (parent_id,)).fetchone()
            child = conn.execute('SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s', (child_id,)).fetchone()
            recovered = conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s', (parent_id,)).fetchone()
        self.assertEqual(recovered['status'], 'success', recovered['safe_reason'])
        self.assertEqual(parent['status'], 'success')
        self.assertEqual(child, dict(status='success', cancel_requested_at=None))
        self.assertEqual(recovered['attempt'], item['attempt'])
        saved, = loads_json(recovered['attempts_json'], [])
        self.assertEqual(saved['child_run_id'], child_id)
        checkpoint = saved['table_one_shot']
        self.assertEqual(checkpoint['calls'], state['calls'])
        self.assertEqual(checkpoint['final']['status'], 'success')
        self.assertGreater(checkpoint['final']['trace']['table_one_shot']['charged_tokens'], 0)
        self.assertEqual(checkpoint['final']['trace']['table_one_shot']['charged_tokens'],
                         cancelled_result['trace']['table_one_shot']['charged_tokens'])
        self.assertEqual([item['conclusion_code'] for item in checkpoint['final']['output_object']['items']],
                         ['no_concern', 'no_concern'])
        self.assertIsNone(saved_final)

    def exercise_blueprint_path(self, *, one_shot, recovery=None, child_reference=False, interruption=None):
        from app.services.authoring_form_describe_service import place_sections
        from app.services import table_one_shot_service, table_review_service
        from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools

        excerpt = '只交付给子技能的合成参考原文。'

        original = '逐行核对收费类别、原行是否填写。'
        sections, skipped = place_sections(original, {'checks': ['逐行核对收费类别、', '原行是否填写。']})
        self.assertEqual(skipped, [])
        self.assertEqual(sections['checks'], original.replace('、', '、\n'))
        path = self.path(original, suggestion=dict(processing='table', multi_step=False, name='合成表格核对',
                                                   task_intent=dict(kind='checking'), sections=sections))
        sample = self.asset('output-sample.csv', '旧版\n仅作示例\n'.encode())
        path.update(form={**path.draft['form'], 'assets': [dict(file_id=sample, role='output_sample')]})
        path.identify()
        self.assertEqual(path.workspace['adapter_key'], table.KEY)
        prefilled = path.workspace['adapter_view']['check_text']
        self.assertEqual(prefilled, original)
        from app.services import general_authoring_session_service as sessions
        with patch.object(sessions, '_resolve_route', return_value=ROUTE), \
             patch.object(sessions, 'route_provenance', return_value={}), \
             patch.object(sessions, 'organize_checks', return_value=[]) as organize:
            path.act('organize_checks', {'text': prefilled})
            self.assertEqual(organize.call_args.kwargs['raw'], original)
        outline = deepcopy(path.workspace['report_blueprint'])
        outline['single']['parts'].insert(0, dict(id='source', title='原始数据', kind='source_table', source='table',
                                                columns=[dict(key='类别', title='类别原值')]))
        findings = next(part for part in outline['single']['parts'] if part['id'] == 'findings')
        findings.update(statuses=['no_concern'], columns=['object', 'status', 'conclusion', 'reason', 'basis'])
        extra_sheet = '合成状态汇总' * 8
        outline['batch']['parts'] = deepcopy(path.workspace['report_batch_defaults'])
        outline['batch']['parts'].extend([
            dict(id='status-one', title=extra_sheet, kind='metric', query=dict(group_by=[dict(field='status')])),
            dict(id='status-two', title=extra_sheet, kind='metric', query=dict(group_by=[dict(field='status')])),
            dict(id='original-groups', title='按原表分组', kind='metric',
                 query=dict(group_by=[dict(field='table:原金额')])),
        ])
        path.update(report_blueprint=outline)
        labels = dict(table.LABELS, no_concern='本列已核实')
        requirements = dict(
            checks=[dict(check_id='category', label='类别核对', instruction=original, source_quote=original)],
            policy=dict(grouping='row', check_fields={'category': ['类别']}), labels=labels,
            confirmed=True, original_grouping='row')
        path.act('save_requirements', requirements)
        self.assertEqual(path.draft['form']['assets'], [dict(file_id=sample, role='output_sample')])
        path.act('save_requirements', dict(requirements,
            report_judgment=dict(outline='single', part_id='findings', editor_id='category')))
        new_rule = '类别有内容即符合要求。'
        judgment = dict(check_id='category-present', label='类别是否有值', instruction=new_rule, source_quote=new_rule)
        requirements['checks'].append(judgment)
        requirements['policy']['check_fields']['category-present'] = ['类别']
        path.act('save_requirements', dict(requirements,
            report_judgment=dict(outline='single', part_id='findings', editor_id='category-present')))
        # Saving again without the report editor binding preserves the newly authored rule.
        path.act('save_requirements', requirements)
        outline = path.workspace['report_blueprint']
        self.assertEqual(outline['single']['parts'][2]['judgment_columns'], [
            dict(key='category', title='类别核对'), dict(key='category-present', title='类别是否有值')])
        workbook = Workbook()
        workbook.active.append(['类别', '原金额', '零值', '开关'])
        workbook.active.append(['合成收费', 9, 0, False])
        book = BytesIO()
        workbook.save(book)
        file_id = self.asset('table-report.xlsx', book.getvalue())
        with self.connection() as conn:
            mapping = inspect_table(Path(file_path(conn, file_id, self.user, False)))['mapping']
        mapping['column_mapping'] = {'类别': 'A'}
        material = dict(file_id=file_id, mapping={k: v for k, v in mapping.items() if k in table.Mapping.model_fields})
        preview = path.act('preview_material', material)
        path.act('confirm_material', dict(material, rows=[2], material_hash=preview['material_hash']))

        with patch.object(tasks, '_author_result_json') as old:
            trial = path.trial(Responder(self.model_reply))
            self.assertEqual(trial['status'], 'success', trial.get('error_text'))
            old.assert_not_called()
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (trial['run_id'],)).fetchone()
            limits = loads_json(row['skill_version_snapshot_json'], {}).get('_runtime_limits') or {}
            self.assertEqual(limits.get('model_name'), ROUTE['model_name'])
            self.assertIsNotNone(table._execution_audit(conn, row), '运行模型使用了冻结路由并留下回执')
        self.assertTrue(path.workspace['review_eligible'], (trial.get('result_completion'), path.workspace['review_blocked_reason']))
        url = f'/api/v1/general-authoring/forms/{path.root}/workspace/report/{trial["run_id"]}'
        template_url = f'/api/v1/general-authoring/forms/{path.root}/workspace/report-template'
        with patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('预览调用模型')) as model:
            self.assertEqual(path.ok(path.member.get(url))['blocks'][0]['rows'], [['合成收费']])
            batch_preview = path.ok(path.member.post(url + '/batch', json={}))
            self.assertTrue(batch_preview['can_generate'])
            self.assertIn('只试跑了单份', batch_preview['view']['note'])
            self.assertIn('table:原金额', {field['key'] for field in batch_preview['fields']})
            edited_batch = deepcopy(path.workspace['report_blueprint'])
            edited_batch['batch']['parts'] = [dict(id='grouped', title='按类别和结论', kind='metric',
                query=dict(group_by=[dict(field='table:类别'), dict(field='status')]))]
            grouped = path.ok(path.member.post(url + '/batch', json={'outline': edited_batch}))
            self.assertEqual(grouped['view']['blocks'][0]['rows'][0][0], '合成收费')
            path.draft = path.ok(path.member.post(template_url,
                params=dict(outline='single', expected_workspace_revision=path.workspace['workspace_revision']),
                files={'file': ('合成样式.dotx', template_fixture(dotx=True))}))
            edited = deepcopy(path.workspace['report_blueprint'])
            edited['single']['parts'][0]['title'] = '原表查看'
            edited['single']['parts'][0]['columns'].extend([
                dict(key='原金额', title='补充的原始列'), dict(key='零值', title='零值'), dict(key='开关', title='开关'),
            ])
            path.update(report_blueprint=edited)
            current = path.ok(path.member.get(url))
            self.assertEqual(current['blocks'][0]['title'], '原表查看')
            self.assertEqual(current['blocks'][0]['rows'], [['合成收费', '9', '0', 'False']])
            word = path.member.get(url + '/word')
            self.assertEqual(word.status_code, 200, word.text[:300])
            body = unzip(word.content)['word/document.xml'].decode()
            report_text = json.dumps(current, ensure_ascii=False)
            for medium in (body, report_text):
                for forbidden in ('E0001', 'CSV', '台账判定', '可重新生成', '对象 1', '合成字段: 合成原值', '未发现问题'):
                    self.assertNotIn(forbidden, medium)
                for visible in ('原表查看', '第 2 行', '本列已核实'):
                    self.assertIn(visible, medium)
            model.assert_not_called()

        with_analysis = deepcopy(edited)
        with_analysis['batch']['parts'] = [dict(id='analysis', title='汇总分析', kind='prose',
                                                requirement='建议后续检查方式。')]
        path.update(report_blueprint=with_analysis)
        reply = dict(content=json.dumps(dict(sentences=[dict(text='自由建议会标为待核对。建议复核填写流程。', group='')])))
        with patch.object(tasks, '_call_llm_with_tools', return_value=reply) as model:
            pending = path.ok(path.member.post(url + '/batch', json={}))
            self.assertEqual(pending['view']['blocks'][0]['note'], '本节未生成。')
            model.assert_not_called()
            ready = path.ok(path.member.post(url + '/batch',
                json={'expected_workspace_revision': path.workspace['workspace_revision']}))
            self.assertEqual(ready['view']['blocks'][0]['sentences'][0]['text'], '建议复核填写流程。')
            self.assertEqual(path.ok(path.member.post(url + '/batch', json={})), ready)
            model.assert_called_once()
            self.assertNotIn('台账判定', model.call_args.args[0][0]['content'])
            self.assertNotIn('自由建议会标为待核对', model.call_args.args[0][0]['content'])
            self.assertEqual(model.call_args.kwargs['source_context']['run_id'], trial['run_id'])
        path.update(report_blueprint=edited)

        path.hand_to_admin(trial)
        path.admin_publish()
        with self.connection() as conn:
            schema = conn.execute('SELECT output_schema_json, authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
                                  (path.version_id,)).fetchone()
            self.assertEqual(loads_json(schema['output_schema_json'], {})['report_blueprint'],
                             path.workspace['report_blueprint'])
            batch = loads_json(schema['authoring_meta_json'], {})['table_batch_entry']
            if one_shot:
                conn.execute("""UPDATE skill_versions SET skill_config_json =
                    (skill_config_json::jsonb || '{"table_execution":"one_shot/v1"}'::jsonb)::text
                    WHERE skill_version_id=%s""", (path.version_id,))
                if child_reference:
                    from tests.unit.test_document_organize_route import canonical_pages
                    ref_file, doc_id = self.reference_file(conn)
                    chunk_id, = canonical_pages(conn, ref_file, doc_id, user_id=self.user,
                                                texts=[excerpt], page_start=1)
                    conn.execute("""INSERT INTO skill_kb_bindings
                        (binding_id,skill_id,doc_id,binding_role,binding_scope,enabled,priority,created_at)
                        VALUES(%s,%s,%s,'reference','specific_skill',true,0,'test')""",
                        (str(uuid4()), path.skill_id, doc_id))
                    configured = normalize_tool_runtime_tools([table_one_shot_service.SEARCH_TOOL],
                        runtime_mode='deep_agent', execution_protocol='tool_runtime_v1')
                    conn.execute('UPDATE skill_versions SET tool_runtime_tools_json=%s WHERE skill_version_id=%s',
                                 (dumps_json(configured), path.version_id))
                conn.commit()
        formal = dict(material, skill_id=batch['skill_id'], skill_version_id=batch['skill_version_id'])
        route = '/api/v1/skill-runs/table-review'
        preview = path.ok(path.member.post(route + '/preview', json=formal))
        with patch.object(tasks, '_EXECUTOR') as executor:
            parent = path.ok(path.member.post(route + '/start', json=dict(formal, material_hash=preview['material_hash'])))
            executor.submit.assert_called_once()
        call = executor.submit.call_args
        run, *args = call.args

        def one_shot_reply(messages, tools, *, fail=False, partial=False, **kwargs):
            self.assertEqual([t['function']['name'] for t in tools], ['append_table_rows'])
            payload = dict(model=ROUTE['model_name'], messages=messages, tools=tools, max_tokens=kwargs['max_tokens'])
            kwargs['prepare_payload'](SimpleNamespace(resolved=SimpleNamespace(model_capacity=CAPACITY)), payload)
            kwargs['before_dispatch']()
            ACTIVE_TOOL_LOOP_BUDGET.get().input_sent(payload['messages'])
            if fail:
                return dict(tool_calls=[], content='无逐项结果')
            data = next(json.loads(m['content']) for m in messages if m['role'] == 'user'
                        and '"table_originals"' in m['content'])
            original = data['table_originals'][0]
            rows = [dict(cells=dict(check_id=check_id, conclusion_code='no_concern',
                conclusion='未发现问题', reason='【未见可疑】依据E0001，原行已记载。\n- 合成字段: 合成原值',
                recommendation=''), basis=[dict(source_ref=original['source_ref'], quote=original['text'])])
                for check_id in data['coverage_snapshot']['check_ids']]
            if child_reference:
                reference = next(json.loads(m['content'])['results'][0] for m in messages
                    if m['role'] == 'user' and '"source_chunk_id"' in m['content'])
                self.assertEqual(reference['content'], excerpt)
                rows[0]['basis'].append(dict(source_ref=reference['source_ref'], quote=excerpt))
            if partial and not any('"repair"' in m['content'] for m in messages if m['role'] == 'user'):
                rows.pop()
            return tool_call('append_table_rows', dict(rows_jsonl='\n'.join(
                json.dumps({**row['cells'], 'basis': row['basis']}, ensure_ascii=False) for row in rows)))

        if interruption:
            self.assert_interrupted_one_shot_continues(path, parent['run_id'], call,
                lambda *a, **kw: one_shot_reply(*a, partial=True, **kw), interruption)
            return

        if recovery:
            interrupted = Responder(lambda *a, **kw: one_shot_reply(*a, partial=True, **kw))
            with path.model(interrupted):
                run(*args, **call.kwargs)
            self.assertEqual(len(interrupted.calls), 2)
            with self.connection() as conn:
                item = conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s',
                                    (parent['run_id'],)).fetchone()
                history = loads_json(item['attempts_json'], [])
                checkpoint = history[-1]['table_one_shot']
                final = checkpoint.pop('final')
                repair = checkpoint['calls']['repair']
                self.assertEqual(repair['status'], 'received')
                if recovery == 'started':
                    checkpoint['calls']['repair'] = {key: repair[key] for key in
                        ('input_estimate', 'output_reserved', 'pairs', 'material')}
                    checkpoint['calls']['repair']['status'] = 'started'
            statuses = ('running', 'pending', 'failed') if recovery == 'started' else ('running',)
            for status in statuses:
                with self.subTest(item_status=status):
                    self.assert_one_shot_continues(path, parent['run_id'], status, item['attempt'], history, final)
            return

        if child_reference:
            gateway = table_one_shot_service.kb

            def search(conn, *, authorization_context, requested_scope, **kwargs):
                scope = gateway.resolve_retrieval_scope(conn, authorization_context, requested_scope)
                exact, = scope.canonical_scopes
                return SimpleNamespace(resolved_scope=scope, receipt={}, candidates=[
                    dict(doc_id=doc_id, chunk_id=chunk_id, exact_evidence_scope=asdict(exact))])

            responder = Responder(one_shot_reply)
            with path.model(responder), patch.object(gateway, 'search', side_effect=search):
                run(*args, **call.kwargs)
            root = f'/api/v1/skill-runs/{parent["run_id"]}/table-review'
            detail_url, export_url = root + '/items/0', root + '/export'
            self.assertIn(excerpt, path.member.get(detail_url).text)
            export = path.member.get(export_url)
            self.assertEqual(export.status_code, 200, export.text[:200])
            with self.connection() as conn:
                self.assertEqual([entry['document_id'] for entry in table_review_service.cited_sources(
                    conn, parent['run_id'])], [doc_id])
                conn.execute('UPDATE kb_documents SET owner_user_id=%s WHERE doc_id=%s', (self.admin, doc_id))
                conn.execute('UPDATE files SET owner_user_id=%s,uploaded_by=%s WHERE file_id=%s',
                             (self.admin, self.admin, ref_file))
                conn.commit()
            for endpoint in (detail_url, export_url):
                denied = path.member.get(endpoint)
                self.assertEqual(denied.status_code, 403, denied.text[:200])
                self.assertNotIn(excerpt, denied.text)
            return

        if one_shot:
            broken = Responder(lambda *a, **kw: one_shot_reply(*a, fail=True, **kw))
            with path.model(broken):
                run(*args, **call.kwargs)
            self.assertEqual(len(broken.calls), 2)
            with patch.object(tasks, '_EXECUTOR') as executor:
                restarted = path.ok(path.member.post(f'{route.rsplit("/", 1)[0]}/{parent["run_id"]}/table-review/rerun-failed'))
                self.assertEqual(restarted['status'], 'queued')
                executor.submit.assert_called_once()
            call = executor.submit.call_args
            run, *args = call.args
        responder = Responder(one_shot_reply if one_shot else self.model_reply)
        with path.model(responder), patch.object(tasks, '_author_result_json', wraps=tasks._author_result_json) as old, \
                patch.object(tasks, '_single_result_json', wraps=tasks._single_result_json) as collect:
            run(*args, **call.kwargs)
            self.assertEqual([call.args[0]['skill_version_id'] for call in collect.call_args_list
                              if from_version(call.args[0])], [path.version_id])
            self.assertFalse(any(from_version(call.args[0]) for call in old.call_args_list))
        if one_shot:
            self.assertEqual([r['tools'] for r in responder.calls], [['append_table_rows']])
            with self.connection() as conn:
                item = conn.execute('SELECT attempts_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s',
                                    (parent['run_id'],)).fetchone()
                first, reset, retry = loads_json(item['attempts_json'], [])
                self.assertEqual(reset['kind'], 'manual_rerun_failed')
                self.assertEqual(reset['previous_child_run_id'], first['child_run_id'])
                self.assertNotEqual(first['child_run_id'], retry['child_run_id'])
                audits = [a['table_one_shot']['final']['trace']['table_one_shot'] for a in (first, retry)]
                self.assertEqual([(a['calls'], a['input_tokens'], a['output_tokens']) for a in audits],
                                 [(2, 2000, 200), (1, 1000, 100)])
        self.assertFalse(any(isinstance(message['content'], str) and '"parts":' in message['content']
                             for call in responder.calls for message in call['messages'] if message['role'] == 'user'))
        with self.connection() as conn:
            current_run = conn.execute('SELECT status,error_text FROM general_runs WHERE run_id=%s',
                                       (parent['run_id'],)).fetchone()
            self.assertEqual(current_run['status'], 'success', current_run['error_text'])
        item_url = f'/api/v1/skill-runs/{parent["run_id"]}/table-review/items/0'
        with patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('重读调用模型')) as model:
            saved = path.ok(path.member.get(item_url))
            self.assertEqual(saved['report_blueprint_view'], current)
            word = path.member.get(item_url + '/report-word')
            model.assert_not_called()
        self.assertEqual(word.status_code, 200, word.text[:300])
        content = unzip(word.content)
        self.assertIn('原表查看'.encode(), content['word/document.xml'])
        self.assertIn('合成收费'.encode(), content['word/document.xml'])
        self.assertIn('合成模板样式'.encode(), content['word/styles.xml'])
        self.assertIn(b'PAGE', content['word/footer1.xml'])
        self.assertNotIn('旧正文'.encode(), content['word/document.xml'])
        self.assertNotIn('word/comments.xml', content)
        self.assertNotIn('word/embeddings/old.bin', content)
        word_table = Document(BytesIO(word.content)).tables[0]
        self.assertEqual([cell.text for cell in word_table.rows[1].cells], ['合成收费', '9', '0', 'False'])
        with self.connection() as conn:
            if one_shot:
                child = conn.execute('SELECT run_id,run_purpose FROM general_runs WHERE run_id=%s',
                                     (retry['child_run_id'],)).fetchone()
                snapshot = conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',
                                        (child['run_id'],)).fetchone()
                self.assertEqual(loads_json(snapshot['skill_version_snapshot_json'], {})['table_execution'], 'one_shot/v1')
            else:
                child = conn.execute('SELECT run_id,run_purpose FROM general_runs WHERE parent_run_id=%s',
                                     (parent['run_id'],)).fetchone()
        self.assertEqual(child['run_purpose'], 'production_review')
        child_url = f'/api/v1/skill-runs/{child["run_id"]}'
        self.assertIn('report_blueprint_view', path.ok(path.member.get(child_url)))
        self.assertEqual(path.member.get(child_url + '/report-word').status_code, 200)
        from app.api.v1 import chat
        from app.services import batch_report_service as batch_reports

        batch_url = f'/api/v1/skill-runs/{parent["run_id"]}/batch-report'
        path.member.app.include_router(chat.router, prefix='/api/v1')
        self.enterContext(patch.object(chat, 'get_conn', self.connection))
        with patch.object(batch_reports, 'get_conn', self.connection), \
                patch.object(batch_reports, 'enqueue_report', AsyncMock()), \
                patch.object(tasks, '_call_llm_with_tools', side_effect=AssertionError('确定性汇总调用模型')) as model:
            output = []
            saved_paths = []
            for _ in range(2):
                request = path.ok(path.member.post(batch_url))
                self.assertEqual(request['report_kind'], 'blueprint')
                batch_reports.run_report(parent['run_id'])
                result = path.ok(path.member.get(batch_url))
                self.assertEqual(result['status'], 'done', result)
                saved_paths.append({result['docx_path'], result['xlsx_path']})
                files = [path.member.get(f'/api/v1/chat/artifacts/{parent["run_id"]}/{result[name]}')
                         for name in ('docx_path', 'xlsx_path')]
                self.assertEqual([file.status_code for file in files], [200, 200])
                xlsx = load_workbook(BytesIO(files[1].content), read_only=True)
                self.assertIn(extra_sheet[:31], xlsx.sheetnames)
                self.assertIn(extra_sheet[:27] + ' (2)', xlsx.sheetnames)
                original = list(xlsx['原始资料明细'].values)
                self.assertEqual([row[original[0].index('原金额')] for row in original[1:]], ['9'])
                groups = list(xlsx['按原表分组'].values)
                self.assertEqual(groups[1][0], '9')
                for title in ('发现的问题', '需人工核对', '未完成的检查项'):
                    self.assertEqual(xlsx.sheetnames.count(title), 1)
                    self.assertNotIn(title + ' (2)', xlsx.sheetnames)
                for title in ('需人工核对', '未完成的检查项'):
                    self.assertEqual(list(xlsx[title].values), [('本批没有符合本节条件的检查项。',)])
                xlsx_text = '\n'.join(str(value) for sheet in xlsx for row in sheet.values for value in row if value is not None)
                xlsx.close()
                self.assertIn('本列已核实', xlsx_text)
                self.assertIn('第 2 行', xlsx_text)
                docx_text = unzip(files[0].content)['word/document.xml'].decode()
                tables = Document(BytesIO(files[0].content)).tables
                self.assertTrue(any([cell.text for cell in row.cells][0] == '9' for table in tables for row in table.rows))
                self.assertNotIn('原始资料缺少可核对的字段', docx_text)
                self.assertIn('本批没有符合本节条件的检查项。', docx_text)
                for forbidden in ('E0001', 'CSV', '台账判定', '可重新生成', '对象 1', '合成字段: 合成原值', '未发现问题'):
                    self.assertNotIn(forbidden, xlsx_text)
                    self.assertNotIn(forbidden, docx_text)
                output.append((unzip(files[0].content)['word/document.xml'], batch_reports.cells_hash(files[1].content),
                               result['snapshot_hash']))
            self.assertEqual(output[0], output[1])
            model.assert_not_called()
        with patch('app.services.table_review_entry_service.file_path', return_value=Path('/dev/null/not-a-table.xlsx')):
            for response in (path.member.get(batch_url), path.member.post(batch_url)):
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()['detail'], 'batch_report_table_missing')
        parent_url = f'/api/v1/skill-runs/{parent["run_id"]}'
        artifact_url = f'/api/v1/chat/artifacts/{parent["run_id"]}'
        batch_exports = [parent_url + '/table-review/export', parent_url + '/result-view/export',
                         parent_url + '/result-view/export?display_bucket=clear']
        for endpoint in batch_exports:
            with self.subTest(route=endpoint, revoked=False):
                response = path.member.get(endpoint)
                self.assertEqual(response.status_code, 200)
                xlsx = load_workbook(BytesIO(response.content), read_only=True)
                try:
                    cells = str([list(sheet.values) for sheet in xlsx])
                    for forbidden in ('E0001', 'CSV', '台账判定', '可重新生成', '对象 1', '合成字段: 合成原值', '未发现问题'):
                        self.assertNotIn(forbidden, cells)
                finally:
                    xlsx.close()
        with self.connection() as conn:
            run_row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (parent['run_id'],)).fetchone()
        from app.services.workspace_material_binding import requires_result_readback
        self.assertFalse(requires_result_readback(run_row))
        artifact_exports = [artifact_url + '/' + artifact['path']
                            for artifact in loads_json(run_row['output_artifacts_json'], [])
                            if artifact['path'].startswith('exports/batch-')]
        current_exports = {artifact_url + '/' + filename for filename in saved_paths[-1]}
        superseded = {artifact_url + '/' + filename for filename in saved_paths[0] - saved_paths[-1]}
        for endpoint in artifact_exports:
            with self.subTest(route=endpoint, revoked=False):
                status = path.member.get(endpoint).status_code
                if endpoint in superseded:
                    self.assertEqual(status, 404)
                else:
                    self.assertEqual(status, 200)
                    current_exports.add(endpoint)
        batch_exports.extend(current_exports)
        self.assertTrue(any('/batch-blueprint-' in endpoint for endpoint in batch_exports))
        self.assertTrue(any('/batch-' in endpoint and '/batch-blueprint-' not in endpoint for endpoint in batch_exports))
        for denied in (item_url, item_url + '/report-word'):
            self.assertIn(self.client(self.other).get(denied).status_code, (403, 404))
        newer_outline = deepcopy(edited)
        newer_outline['single']['parts'][0]['title'] = '下一版原表查看'
        path.update(report_blueprint=newer_outline)
        self.assertTrue(path.workspace['report_requires_revision'])
        revised = path.trial(Responder(self.model_reply), purpose='revision', base=trial)
        self.assertEqual(revised['status'], 'success', revised.get('error_text'))
        self.assertNotEqual(revised['skill_version_id'], path.version_id)
        self.assertEqual(path.ok(path.member.get(item_url))['report_blueprint_view'], current)

        # Exercise readback of a historical child which already has generated text.
        saved_outline = deepcopy(edited)
        saved_outline['single']['parts'][2]['statuses'] = ['no_concern']
        saved_outline['single']['parts'].append(dict(kind='prose', id='summary', title='说明', requirement='描述流程。'))
        prose_part = ReportBlueprint.model_validate(saved_outline).single.parts[-1]
        saved_text = '合成段落记录。'
        prose = {'summary': dict(basis=prose_basis(prose_part),
                                  sentences=[dict(text=saved_text, refs=[], judgments=[], note='出处待核对')])}
        with self.connection() as conn:
            row = conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',
                               (child['run_id'],)).fetchone()
            snapshot = loads_json(row['skill_version_snapshot_json'], {})
            schema_key = 'output_schema' if snapshot.get('output_schema') else 'output_schema_json'
            schema = loads_json(snapshot[schema_key], {})
            snapshot[schema_key] = {**schema, 'report_blueprint': saved_outline}
            conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s, author_result_json=%s WHERE run_id=%s',
                         (json.dumps(snapshot), json.dumps(dict(prose=prose)), child['run_id']))
            conn.commit()
        direct = path.ok(path.member.get(child_url))['report_blueprint_view']
        self.assertTrue(direct['blocks'][2]['rows'])
        self.assertEqual(direct['blocks'][-1]['sentences'][0]['text'], saved_text)
        direct_word = path.member.get(child_url + '/report-word')
        self.assertEqual(direct_word.status_code, 200)
        self.assertIn(saved_text.encode(), unzip(direct_word.content)['word/document.xml'])
        with self.connection() as conn:
            conn.execute('UPDATE general_runs SET user_id=%s WHERE run_id=%s', (self.other, parent['run_id']))
            conn.commit()
        direct_urls = (child_url, child_url + '/report-word')
        for endpoint in direct_urls:
            with self.subTest(route=endpoint, revoked='parent'):
                self.assertEqual(path.member.get(endpoint).status_code, 403)
        with self.connection() as conn:
            conn.execute('UPDATE general_runs SET user_id=%s WHERE run_id=%s', (self.user, parent['run_id']))
            conn.commit()
        self.assertEqual(path.member.get(child_url).status_code, 200)
        with self.connection() as conn:
            conn.execute('UPDATE files SET owner_user_id=%s WHERE file_id=%s', (self.other, file_id))
            conn.commit()
        for endpoint in direct_urls:
            with self.subTest(route=endpoint, revoked='source'):
                response = path.member.get(endpoint)
                self.assertEqual(response.status_code, 403)
                self.assertNotIn(saved_text, response.text)
        self.assertIn(path.member.get(item_url + '/report-word').status_code, (403, 404, 409))
        denied_summary = path.member.get(batch_url)
        self.assertEqual(denied_summary.status_code, 403)
        self.assertEqual(denied_summary.json()['detail'], 'batch_report_table_unavailable')
        for endpoint in [*batch_exports, parent_url + '/batch-check/export',
                         parent_url + '/table-review/export?format=docx']:
            with self.subTest(route=endpoint, revoked='source'):
                self.assertEqual(path.member.get(endpoint).status_code, 403)
        # An author-shaped child could otherwise leave through the skill-wide export.
        skill_export = f'/api/v1/skill-runs/export?skill_id={batch["skill_id"]}'
        self.assertEqual(path.member.get(skill_export).status_code, 403)
