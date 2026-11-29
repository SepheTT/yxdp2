import json
import unittest
from contextlib import ExitStack
from copy import deepcopy
from unittest.mock import MagicMock, patch

from fastapi import HTTPException, Response

from app.api.v1 import general_tasks, skill_test
from app.schemas.auth import CurrentUser
from app.services import skill_run_router_service as runs
from app.services.common_result_exit_service import seal_submission, verify_submission
from app.services.run_answer_projection import project_run_answer


SEARCH = '- `search_skill_kb` 工具对“合成收费说明”多次检索，均因知识库检索服务超时（`retrieval_deadline_exceeded`）返回空结果，未能命中原文片段；'
READ = '- `read_reference_file` 读取的合成汇编全文（约 2000KB）在返回时被截断于文件前部（仅含目录），尚未到达条款正文位置，因此未能取得条款原文。'
EXPLICIT = '调用工具：search_skill_kb · `retrieval_deadline_exceeded`'
GROUNDING = {
    'status': 'used', 'scope': 'skill_kb', 'sources': [{
        'source_ref': 's1', 'source_kind': 'kb', 'document_id': 'd1', 'document_name': '合成来源',
        'chunk_id': 'c1', 'page_no': 3, 'locator_kind': 'chunk', 'excerpt': '合成原文',
        'usage': 'citation', 'runtime_owner': 'general_prompt', 'origin_run_id': 'r',
    }],
}
TRACE = {'steps': [
    {'tool': 'search_skill_kb', 'result_preview': ('{"ok": false, "error": "知识库检索超时，请稍后重新提问。", '
                                                   '"error_code": "retrieval_deadline_exceeded", "details": [')},
    {'tool': 'read_reference_file', 'result_preview': '{"truncated": true, "file_name": "合成汇编", "content": "未闭合'},
]}
START = '## 检索情况说明\n\n**已找到适用条件。**（《合成来源》第3页）\n\n'
END = '\n请按已核对的条款办理。示例代码中 `search_skill_kb` 是合法函数名。\n'
MIXED = START + f'{SEARCH}\n{READ}\n{EXPLICIT}\n' + END
CLEAN = START + END


class TestRunAnswerProjection(unittest.TestCase):
    def project(self, output, *, trace=TRACE, status='success', output_object=None, admin=False, error=None):
        result = dict(output=output, trace=trace, output_object=output_object, error=error)
        payload = dict(output=output, status=status, run_id='r', skill_version_id='v')
        project_run_answer(payload, result, trace=trace, technical_access=admin)
        return payload

    def test_saved_citation_notice_is_projected_once_and_quotes_are_unchanged(self):
        from app.services.tool_runtime.kb_citation_audit import KB_CITATION_UNVERIFIED_NOTICE, KB_CITATION_UNVERIFIED_WARNING

        old = '⚠️ 原回答包含未核验出处，系统已移除相关引用；以下内容需人工核实。'
        saved = f'{old}\n\n报告正文\n\n> {old}'
        actual = self.project(saved, trace={})['output']
        self.assertEqual(actual, f'{KB_CITATION_UNVERIFIED_NOTICE}\n\n报告正文\n\n> {old}')
        self.assertEqual(self.project(actual, trace={})['output'], actual)
        self.assertEqual(self.project(f'> {old}', trace={})['output'], f'> {old}')
        warnings = [KB_CITATION_UNVERIFIED_WARNING, '其他提醒']
        result = dict(output=saved, warnings=warnings)
        for visible_output in (saved, '其他正文'):
            payload = dict(status='success', warnings=warnings)
            analysis = dict(output=visible_output, warnings=warnings)
            project_run_answer(payload, result, trace={}, technical_access=False, analysis=analysis)
            expected = ['其他提醒'] if visible_output == saved else warnings
            self.assertEqual(payload['warnings'], expected)
            self.assertEqual(analysis['warnings'], expected)
        self.assertEqual(result['warnings'], warnings)

    def test_keep_markdown_sources_and_body_between_diagnostics(self):
        member = self.project(MIXED)
        admin = self.project(MIXED, admin=True)
        self.assertEqual(member['output'], CLEAN)
        self.assertEqual(admin['output'], CLEAN)
        self.assertEqual(member['answer_notice'], '附加资料没能核对，可稍后重试。')
        self.assertNotIn('answer_diagnostics', member)
        self.assertEqual(admin['answer_diagnostics'], [SEARCH, READ, EXPLICIT])
        gated = self.project(START + f'【需人工】{SEARCH}\n' + END)
        self.assertEqual(gated['output'], CLEAN)

    def test_keep_code_quotes_links_and_unconfirmed_diagnostic(self):
        content = '\n'.join([
            '## 调用工具和错误说明',
            f'```text\n{EXPLICIT}\n```',
            f'    {EXPLICIT}',
            f'> {EXPLICIT}',
            f'逐字引文是“原文。{EXPLICIT}。”',
            f'[资料页。{EXPLICIT}。](https://example.test)',
            '`retrieval_deadline_exceeded` 是业务测试的变量名。',
            '调用工具：another_tool · retrieval_deadline_exceeded',
        ])
        self.assertEqual(self.project(content)['output'], content)
        self.assertEqual(self.project(MIXED, trace={})['output'], MIXED)
        self.assertEqual(self.project(READ, trace={'tool_calls': [
            {'tool': 'read_reference_file', 'result_preview': json.dumps({
                'file_name': '旧格式', 'content': '文件本身刚好到这里\n...[内容已截断]',
            })},
        ]})['output'], READ)

    def test_drop_only_bounded_diagnostic_sentence(self):
        mixed = f'先核对资料。{EXPLICIT}。随后按[原文](https://example.test)办理。'
        self.assertEqual(self.project(mixed)['output'], '先核对资料。随后按[原文](https://example.test)办理。')
        no_answer = self.project(f'## 检索情况说明\n{EXPLICIT}\n', admin=True)
        self.assertIsNone(no_answer['output'])
        self.assertEqual(no_answer['answer_notice'], '这次没有可查看的答复，请核对任务要求后重试。')
        self.assertEqual(no_answer['answer_diagnostics'], [EXPLICIT])

    def test_partial_answers_require_matching_host_seal(self):
        trace = deepcopy(TRACE)
        saved = seal_submission({'output': MIXED, 'trace': trace}, run_id='r', version={'skill_version_id': 'v'})
        self.assertEqual(self.project(MIXED, trace=trace, status='failed')['output'], CLEAN)
        self.assertEqual(self.project(MIXED, trace=trace, status='partial_failed')['output'], CLEAN)
        self.assertIsNone(self.project(MIXED, trace=trace, status='failed', error=MIXED)['output'])
        self.assertIsNone(self.project(MIXED + '未发布草稿', trace=trace, status='cancelled')['output'])
        self.assertIsNone(self.project(MIXED, status='failed')['output'])
        self.assertTrue(verify_submission(saved, run_id='r', version_id='v'))

    def test_structured_result_uses_its_own_existing_projection(self):
        report = {'schema_version': 'check_items/v1', 'items': []}
        self.assertEqual(self.project(MIXED, output_object=report)['output'], MIXED)

    def test_project_legacy_workflow_step_error(self):
        code = 'retrieval_deadline_exceeded'
        steps = [{'node_id': 'test-step', 'status': 'failed', 'error': code}]
        member = dict(status='failed', workflow_trace=steps)
        project_run_answer(member, {}, trace={}, technical_access=False)
        self.assertEqual(member['workflow_trace'][0]['error'], '知识库检索超时，请稍后重新提问。')
        self.assertEqual(steps[0]['error'], code)

    def test_same_saved_content_at_three_authorized_read_boundaries(self):
        floor = {'schema_version': 'evidence_floor/v1', 'output': MIXED, 'original_output': MIXED,
                 'findings': [{'conclusion': '已找到适用条件。', 'reason': MIXED,
                               'basis': [{'quote': '必须保留的来源逐字摘录'}]}],
                 'derived_sections': [{'text': EXPLICIT}], 'manual_review': {'items': [{'label': SEARCH}]}}
        trace = {**TRACE, 'evidence_floor': floor}
        detail = {'run_id': 'r', 'skill_id': 's', 'skill_version_id': 'v', 'status': 'success', 'output': MIXED,
                  'output_object': floor, 'trace': trace, 'knowledge_grounding': GROUNDING, 'warnings': [SEARCH]}
        row = dict(run_id='r', skill_id='s', skill_version_id='v', user_id='u', status='success', output=MIXED,
                   run_purpose='studio_eval', output_object_json=json.dumps(floor), warnings_json=json.dumps([SEARCH]),
                   trace_json=json.dumps({'agent_trace': trace, 'knowledge_grounding': GROUNDING}))
        before = deepcopy((detail, row))
        conn = MagicMock()
        with ExitStack() as stack:
            def stub(path, value=None):
                return stack.enter_context(patch(path, return_value=value))
            for name, value in {'fetch_one': {'run_id': 'r'}, '_ensure_general_engine_enabled': None,
                                'get_general_task': detail, '_load_skill_route_meta': {},
                                '_run_display_metadata': {}, 'read_business_progress': []}.items():
                stub(f'app.services.skill_run_router_service.{name}', value)
            formal_acl = stub('app.services.skill_run_router_service._run_reader_error')
            trial_acl = stub('app.services.skill_run_router_service.studio_run_read_error')
            stub('app.services.patient_record_access.saved_writing_excerpt_reader')
            stub('app.services.patient_record_run_access.bound_run_version_status')
            stub('app.services.skill_result_view_service.result_view_source')
            stub('app.services.packet_v2_progress.read_progress')
            stub('app.api.v1.skill_test.fetch_one', row)
            stub('app.services.object_access_policy.check_object_read_access')
            compat_task = stub('app.api.v1.general_tasks.get_general_task')
            compat_task.side_effect = lambda _conn, _run_id, *, reader_user_id: deepcopy(detail)

            def formal(role):
                return runs.get_skill_run_detail(conn, 'r', user_id='u', role=role, department=None,
                                                 is_department_head=False)

            def trial(role):
                return skill_test._project_saved_version_preview(conn, 'r', user_id='u', is_admin=role == 'admin')

            def compat(role):
                user = CurrentUser('u', role, '合成用户', 'test')
                result = general_tasks.get_task_endpoint('r', Response(), conn, user)['data']
                compat_task.assert_called_with(conn, 'r', reader_user_id=user.user_id)
                return result

            for read in (formal, trial, compat):
                for role in ('member', 'admin'):
                    with self.subTest(read=read.__name__, role=role):
                        value = read(role)
                        analysis = value.get('analysis_result', value)
                        self.assertEqual(analysis['output'], CLEAN)
                        if read == formal:
                            self.assertEqual(analysis['output_object'], analysis['evidence_floor'])
                        public_floor = analysis['output_object']
                        self.assertEqual(public_floor['output'], CLEAN)
                        self.assertEqual(public_floor['findings'][0]['reason'], CLEAN)
                        self.assertEqual(public_floor['findings'][0]['basis'], floor['findings'][0]['basis'])
                        self.assertNotIn('original_output', public_floor)
                        self.assertIsNone(public_floor['derived_sections'][0]['text'])
                        self.assertIsNone(public_floor['manual_review']['items'][0]['label'])
                        self.assertEqual(value['knowledge_grounding'], GROUNDING)
                        if role == 'admin':
                            self.assertEqual(value['answer_diagnostics'], [SEARCH, READ, EXPLICIT])
                        else:
                            self.assertNotIn('answer_diagnostics', value)
                            self.assertNotIn('retrieval_deadline_exceeded', json.dumps(value))

            code = 'retrieval_deadline_exceeded'
            business = '缺少签章页，无法核对这份申请。'
            workflow_code = 'workflow_source_unreadable'
            workflow_reason = '这一步缺少用于检查的原文。'
            workflow = {'format': 'general_workflow_v2', 'schema_version': 1, 'nodes': [
                {'node_id': 'ready', 'type': 'input', 'status': 'success', 'label': '已读资料'},
                {'node_id': 'test-step', 'type': 'output', 'status': 'failed', 'error_code': workflow_code,
                 'error_message': f'{workflow_code}: {workflow_reason}'},
            ]}
            for raw_error, reader_error in (
                (f'{business}{EXPLICIT}。', business),
                (f'这份申请缺少签章页 · {code}', '这份申请缺少签章页'),
                (code, '知识库检索超时，请稍后重新提问。'),
                ('authoring_result_file_missing', '该版本声明输出文件，但本次运行没有产生任何文件。'),
                ('authoring_result_text_empty', '运行结束但没有产生任何文本输出。'),
                ('authoring_result_json_missing_keys:summary,decisions', '答复缺少必填内容：summary、decisions。'),
                ('authoring_result_json_missing_keys:小结,decision_items', '答复缺少必填内容：小结、decision_items。'),
            ):
                warnings = [code, EXPLICIT, f'依据资料暂时读不到（{code}）。']
                if raw_error.startswith('authoring_result_json_missing_keys:'):
                    warnings.append(raw_error)
                detail.update(status='failed', error=raw_error, error_stage='execution',
                              warnings=warnings, workflow_trace=workflow)
                row.update(status='failed', error_text=raw_error, error_stage='execution',
                           warnings_json=json.dumps(warnings), trace_json=json.dumps({
                               'agent_trace': trace, 'workflow_trace': workflow}))
                failed_storage = deepcopy((detail, row))
                for read in (formal, trial, compat):
                    for role in ('member', 'admin'):
                        with self.subTest(read=read.__name__, role=role, error=raw_error):
                            value = read(role)
                            if read == trial and role == 'admin':
                                self.assertEqual(value['error_text'], raw_error)
                                self.assertEqual(value['reader_error_text'], reader_error)
                            else:
                                self.assertEqual(value.get('error', value.get('error_text')), reader_error)
                                self.assertNotIn('reader_error_text', value)
                            self.assertFalse(value.get('answer_notice'))
                            analysis = value.get('analysis_result', value)
                            self.assertIsNone(analysis['output'])
                            self.assertIsNone(analysis['output_object'])
                            self.assertEqual(value['workflow_trace']['nodes'][0], workflow['nodes'][0])
                            if role == 'admin':
                                self.assertIn(raw_error, value['answer_diagnostics'])
                                self.assertEqual(value['workflow_trace'], workflow)
                            else:
                                member_json = json.dumps(value)
                                self.assertNotIn(code, member_json)
                                self.assertNotIn(workflow_code, member_json)
                                if raw_error.startswith('authoring_result_'):
                                    self.assertNotIn(raw_error.partition(':')[0], member_json)
                                self.assertNotIn('search_skill_kb', member_json)
                                self.assertNotIn('answer_diagnostics', value)
                                self.assertNotIn('error_stage', value)
                                self.assertEqual(value['workflow_trace']['nodes'][1]['error_message'], workflow_reason)
                                self.assertIn('依据资料暂时读不到。', value['warnings'])
                self.assertEqual((detail, row), failed_storage)
            detail.clear()
            detail.update(before[0])
            row.clear()
            row.update(before[1])
            formal_acl.return_value = 'forbidden'
            trial_acl.return_value = 'forbidden'
            with self.assertRaises(runs.SkillRunRouteError):
                formal('admin')
            with self.assertRaises(HTTPException):
                trial('admin')
        self.assertEqual((detail, row), before)
